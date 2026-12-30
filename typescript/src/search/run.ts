import { allFailedMessage, singleSourceMessage, SouWenError } from '../errors.js'
import {
  InvalidUpstreamError,
  type ApiRequestSpec,
  type ProviderPage,
  type SearchProviderDeclaration,
} from '../providers/provider.js'
import { parseRetryAfter, replyHeaders } from '../transport/headers.js'
import { mergeProviderPages, uniqueCount, type MergePage, type MergedItem } from './merge.js'
import { resolveSearch, normalizeSearchInput, type NormalizedSearchInput } from './validate.js'
import type {
  ApiRequest,
  ApiReply,
  ApiTransport,
  DetailedSearchInput,
  DetailedSearchResult,
  IdentifierInput,
  ErrorCode,
  Failure,
  Message,
  SearchInput,
  SearchItem,
  SearchResult,
  SourceId,
} from '../types.js'

/**
 * 搜索编排：选源、调度、合并与计数。
 * 行为对照 `src/souwen/modules/search/application/orchestration.py`：
 * 默认按健康顺序每批最多 3 个；去重后不足才补下一批；够数时本批最多再等
 * 0.5 秒；点名多源时等全部或截止。每源独立计时，取消信号传到 HTTP 层，
 * 超时后不得继续占用连接。
 */

const DEFAULT_BATCH_SIZE = 3
export const DEFAULT_REQUEST_BUDGET_MS = 25_000
export const DEFAULT_PROVIDER_TIMEOUT_MS = 10_000
const SATISFIED_GRACE_MS = 500
const DEFERRED_HEAD_START_MS = 1_000
const FAILURE_THRESHOLD = 3
const DEMOTION_MS = 600_000
const MAX_TIMER_MS = 2_147_483_647

/** 响应体解压后实际字节的初始上限；该值属 TS 初值，按真实样本调整。 */
export const DEFAULT_MAX_BYTES = 4 * 1024 * 1024

export interface SearchRunConfig {
  budgetMs: number
  providerTimeoutMs: number
  transport: ApiTransport
  maxBytes: number
  now(): number
}

/** 每实例保存的短期失败、限流与降级状态。 */
export interface ProviderHealthState {
  retryAt: Map<SourceId, number>
  consecutiveFailures: Map<SourceId, number>
  demotedUntil: Map<SourceId, number>
}

export function createProviderHealthState(): ProviderHealthState {
  return { retryAt: new Map(), consecutiveFailures: new Map(), demotedUntil: new Map() }
}

interface ProviderFailure {
  code: ErrorCode
  retryAfterSeconds?: number
}

type Outcome =
  | { provider: SearchProviderDeclaration, page: ProviderPage }
  | { provider: SearchProviderDeclaration, error: ProviderFailure }

/** 注入传输可以报告公共错误，但不能把宿主消息、失败明细或未知错误码带出边界。 */
function transportFailure(error: unknown): ProviderFailure {
  if (error instanceof SouWenError) {
    const { code, retryAfterSeconds } = error
    switch (code) {
      case 'rate_limited':
        return retryAfterSeconds !== undefined && Number.isFinite(retryAfterSeconds) && retryAfterSeconds >= 0
          ? { code, retryAfterSeconds }
          : { code }
      case 'policy_blocked':
      case 'payload_too_large':
      case 'unsupported_media_type':
      case 'invalid_upstream_response':
      case 'provider_timeout':
      case 'deadline_exceeded':
      case 'cancelled':
      case 'invalid_request':
      case 'unsupported_capability':
        return { code }
    }
  }
  return { code: 'provider_unavailable' }
}

/** Python `_canonical_failure_code` 的镜像；未列出的代码按 provider_unavailable 兜底。 */
function canonicalFailureCode(code: ErrorCode): ErrorCode {
  switch (code) {
    case 'invalid_request':
      return 'invalid_request'
    case 'cancelled':
    case 'deadline_exceeded':
    case 'provider_timeout':
      return 'provider_timeout'
    case 'rate_limited':
      return 'rate_limited'
    case 'provider_unavailable':
      return 'provider_unavailable'
    case 'invalid_upstream_response':
      return 'provider_unavailable'
    case 'policy_blocked':
      return 'policy_blocked'
    default:
      return 'provider_unavailable'
  }
}

/** Python `_all_fail_error` 的镜像；单源保留原始分类，不携带失败列表。 */
function allFailError(errors: readonly ProviderFailure[], providers: readonly SourceId[], detailed: boolean): never {
  if (errors.length === 1) {
    const error = errors[0]!
    const provider = providers[0]!
    throw new SouWenError(error.code, singleSourceMessage(provider, error.code), {
      provider,
      retryAfterSeconds: error.retryAfterSeconds,
    })
  }
  const failures: Failure[] = providers.map((provider, index) => ({
    provider,
    code: canonicalFailureCode(errors[index]!.code),
    ...(detailed && errors[index]!.retryAfterSeconds !== undefined
      ? { retryAfterSeconds: errors[index]!.retryAfterSeconds } : {}),
  }))
  if (errors.every((error) => error.code === 'rate_limited')) {
    const waits = errors
      .map((error) => error.retryAfterSeconds)
      .filter((wait): wait is number => wait !== undefined && Number.isFinite(wait))
    throw new SouWenError('rate_limited', allFailedMessage(failures), {
      retryAfterSeconds: waits.length > 0 ? Math.max(...waits) : undefined,
      failures,
    })
  }
  if (errors.every((error) => error.code === 'policy_blocked')) {
    throw new SouWenError('policy_blocked', allFailedMessage(failures), { failures })
  }
  if (failures.every((failure) => failure.code === 'provider_timeout')) {
    throw new SouWenError('deadline_exceeded', allFailedMessage(failures), { failures })
  }
  throw new SouWenError('provider_unavailable', allFailedMessage(failures), { failures })
}

interface BatchEntry {
  provider: SearchProviderDeclaration
  deferred: boolean
}

interface BatchContext {
  input: NormalizedSearchInput
  config: SearchRunConfig
  deadline: number
  state: ProviderHealthState
  cancelled: SourceId[]
  attempted: SourceId[]
}

/** Node 会把超出有符号 32 位范围的延时改成 1 ms。按单调时钟分段，保留当前定时器供清理。 */
function startTimer(controller: AbortController, config: SearchRunConfig, deadline: number): () => void {
  let timer: ReturnType<typeof setTimeout>
  function schedule(): void {
    const delay = Math.ceil(deadline - config.now())
    timer = delay > MAX_TIMER_MS
      ? setTimeout(schedule, MAX_TIMER_MS)
      : setTimeout(() => controller.abort(), delay)
  }
  schedule()
  return () => clearTimeout(timer)
}

/** 单源执行：构造固定请求、经传输出网、状态映射与解析。 */
async function executeSelection(
  provider: SearchProviderDeclaration,
  ctx: BatchContext,
  controller: AbortController,
): Promise<Outcome> {
  // 限流冷却中的源不再出网。
  const remainingMs = (ctx.state.retryAt.get(provider.id) ?? 0) - ctx.config.now()
  if (remainingMs > 0) {
    return {
      provider,
      error: { code: 'rate_limited', retryAfterSeconds: remainingMs / 1000 },
    }
  }

  const signal = ctx.input.signal
    ? AbortSignal.any([ctx.input.signal, controller.signal])
    : controller.signal
  const deadline = Math.min(ctx.config.now() + ctx.config.providerTimeoutMs, ctx.deadline)
  const expired = () => signal.aborted || ctx.config.now() >= deadline
  const timeout = (): Outcome => {
    controller.abort()
    return { provider, error: { code: 'deadline_exceeded' } }
  }
  if (expired()) return timeout()
  ctx.attempted.push(provider.id)

  // 先监听中止，再调用可能同步抛错或忽略 signal 的宿主。迟到的响应不进入解析和健康统计。
  let onAbort!: () => void
  const aborted = new Promise<null>((resolve) => {
    onAbort = () => resolve(null)
    signal.addEventListener('abort', onAbort, { once: true })
  })
  async function requestPage(spec: ApiRequestSpec): Promise<Outcome> {
    if (expired()) return timeout()
    const request: ApiRequest = {
      provider: provider.id,
      url: spec.url,
      method: 'GET',
      headers: spec.headers,
      signal,
      maxBytes: ctx.config.maxBytes,
    }
    const response = await Promise.race([ctx.config.transport(request), aborted])
    if (response === null || expired()) return timeout()
    return parseResponse(provider, ctx, {
      status: response.status,
      headers: replyHeaders(Object.entries(response.headers)),
      body: response.body,
    })
  }
  const stopTimer = startTimer(controller, ctx.config, deadline)
  let outcome: Outcome
  try {
    outcome = await requestPage(provider.buildRequest(ctx.input))
    // 协议允许的一次补查和首个请求共用信号、时限及所有传输检查。
    if ('page' in outcome && outcome.page.followUp) {
      const incomplete = outcome.page.incompleteResults
      outcome = await requestPage(outcome.page.followUp)
      if (incomplete && 'page' in outcome) outcome.page.incompleteResults = true
    }
  } catch (error) {
    outcome = { provider, error: transportFailure(error) }
  } finally {
    stopTimer()
    signal.removeEventListener('abort', onAbort)
  }
  // 同步解析、大响应或宿主抛错时，计时器回调可能仍在排队。
  if (expired()) return timeout()
  // 从实际收到限流响应时开始冷却，避免其他慢源拖延生效或延长等待。
  if ('error' in outcome && outcome.error.code === 'rate_limited') {
    const wait = outcome.error.retryAfterSeconds
    if (wait && Number.isFinite(wait)) {
      const until = ctx.config.now() + wait * 1000
      ctx.state.retryAt.set(provider.id, Math.max(ctx.state.retryAt.get(provider.id) ?? 0, until))
    }
  }
  return outcome
}

function verifiedPage(input: NormalizedSearchInput, page: ProviderPage): ProviderPage {
  const { match, query, yearFrom, yearTo, language, openAccess, resourceType } = input
  if (match !== 'text') {
    const scheme = match === 'rfc' ? 'ietf' : 'doi'
    const first = page.items[0]
    const valid = first
      ? page.items.length === 1 && (page.total === null || page.total === 1) && first.identifiers.some(key =>
        key.scheme === scheme && key.value.toLowerCase() === query.toLowerCase())
      : !page.total && !page.droppedRecords && !page.incompleteResults
    if (!valid) throw new InvalidUpstreamError('identifier does not match the requested record')
    return page
  }
  if ([yearFrom, yearTo, language, openAccess, resourceType].every(v => v === undefined)) return page
  const exclusions: NonNullable<ProviderPage['exclusions']> = {}
  const items = page.items.filter(({ year, metadata }) => {
    const checks = [
      [yearFrom, year, yearFrom === undefined || (year !== null && year >= yearFrom)],
      [yearTo, year, yearTo === undefined || (year !== null && year <= yearTo)],
      [language, metadata?.language, language === metadata?.language?.toLowerCase()],
      [resourceType, metadata?.resourceType, resourceType === metadata?.resourceType],
      [openAccess, metadata?.openAccess, openAccess === metadata?.openAccess],
    ].filter(([expected]) => expected !== undefined)
    const mismatch = checks.some(([, actual, ok]) => actual != null && !ok)
    if (!mismatch && checks.every(([, actual]) => actual != null)) return true
    const code = mismatch ? 'filter_mismatch' : 'filter_unverified'
    exclusions[code] = (exclusions[code] ?? 0) + 1
    return false
  })
  return { ...page, items, exclusions }
}

function parseResponse(provider: SearchProviderDeclaration, ctx: BatchContext, reply: ApiReply): Outcome {
  // Python HttpTransport._check_response 的状态映射；404 与 Python 一致地继续解析。
  if (reply.status === 429 || reply.status === 403) {
    const now = Date.now()
    const retryAfter = parseRetryAfter(reply.headers['retry-after'], now)
    const limit = provider.rateLimit?.(reply, retryAfter, now)
    if (limit || reply.status === 429) {
      return {
        provider,
        error: { code: 'rate_limited', retryAfterSeconds: limit?.retryAfterSeconds ?? retryAfter },
      }
    }
  }
  if (reply.status === 401 || reply.status === 403) {
    // Python 将鉴权失败归为 INVALID_CONFIG；TS 公共代码表映射为 provider_unavailable。
    return { provider, error: { code: 'provider_unavailable' } }
  }
  if (reply.status >= 500) {
    return { provider, error: { code: 'provider_unavailable' } }
  }
  if (reply.status >= 300 && reply.status !== 404) {
    return { provider, error: { code: 'invalid_upstream_response' } }
  }

  if (ctx.input.match === 'doi' && reply.status === 404) {
    return { provider, page: { items: [], total: null, totalRelation: null } }
  }
  // 媒体类型与大小在运行时层复核，注入式传输与默认传输行为一致。
  const contentType = reply.headers['content-type']
  const mediaType = contentType === undefined ? '' : contentType.split(';')[0]!.trim().toLowerCase()
  if (mediaType !== 'application/json' && !mediaType.endsWith('+json')) {
    return { provider, error: { code: 'unsupported_media_type' } }
  }
  if (reply.body.byteLength > ctx.config.maxBytes) {
    return { provider, error: { code: 'payload_too_large' } }
  }

  try {
    const page = provider.parseReply(reply, ctx.input.limit, ctx.input.query, ctx.input.match)
    return { provider, page: verifiedPage(ctx.input, page) }
  } catch (error) {
    if (error instanceof InvalidUpstreamError) {
      return { provider, error: { code: 'invalid_upstream_response' } }
    }
    return { provider, error: { code: 'provider_unavailable' } }
  }
}

async function runBatch(
  batch: readonly BatchEntry[],
  ctx: BatchContext,
  previous: readonly MergePage[],
): Promise<Outcome[]> {
  // 同批既有健康源又有降级源时，先给健康源一秒独占时间。
  const ready = batch.findIndex((entry) => entry.deferred)
  const initialCount = ready > 0 ? ready : batch.length
  const initial = batch.slice(0, initialCount)
  let reserve = batch.slice(initialCount)

  const pages = new Map<SourceId, ProviderPage>()
  const failures = new Map<SourceId, ProviderFailure>()
  const controllers = new Map<SourceId, AbortController>()
  let satisfied = false
  let localDeadline = ctx.deadline
  const launchAt =
    ctx.config.now() + Math.min(DEFERRED_HEAD_START_MS, ctx.config.providerTimeoutMs / 3)

  let notifyCompletion: (() => void) | undefined

  const start = (entry: BatchEntry): void => {
    const id = entry.provider.id
    const controller = new AbortController()
    controllers.set(id, controller)
    executeSelection(entry.provider, ctx, controller)
      .then((outcome) => {
        if (!controllers.delete(id)) return
        if ('page' in outcome) pages.set(id, outcome.page)
        else failures.set(id, outcome.error)
        notifyCompletion?.()
      })
      .catch(() => {
        if (!controllers.delete(id)) return
        failures.set(id, { code: 'provider_unavailable' })
        notifyCompletion?.()
      })
  }

  for (const entry of initial) start(entry)
  while (controllers.size > 0 || reserve.length > 0) {
    if (ctx.input.signal?.aborted) break
    if (reserve.length > 0 && (controllers.size === 0 || ctx.config.now() >= launchAt)) {
      if (ctx.config.now() >= localDeadline) break
      for (const entry of reserve) start(entry)
      reserve = []
    }
    const waitUntil = reserve.length > 0 ? Math.min(launchAt, localDeadline) : localDeadline
    // 每个请求已受总预算和单源时限约束，只有提前唤醒才需要额外计时器。
    let timer: ReturnType<typeof setTimeout> | undefined
    await new Promise<void>((resolve) => {
      notifyCompletion = resolve
      if (waitUntil < ctx.deadline) {
        timer = setTimeout(resolve, Math.ceil(waitUntil - ctx.config.now()))
      }
    })
    clearTimeout(timer)
    notifyCompletion = undefined
    if (ctx.input.signal?.aborted || ctx.config.now() >= localDeadline) break
    // 默认补源：去重后的唯一结果数足够时，本批最多再等 0.5 秒。
    if (!satisfied && ctx.input.providers === null && (controllers.size || reserve.length)) {
      const got = uniqueCount([...previous, ...collectedPages(pages, batch)])
      if (got >= ctx.input.limit) {
        satisfied = true
        reserve = []
        localDeadline = Math.min(localDeadline, ctx.config.now() + SATISFIED_GRACE_MS)
      }
    }
  }

  // 未完成任务：取消请求并释放连接；提前满足时不算失败，其余按截止处理。
  if (satisfied) ctx.cancelled.push(...controllers.keys())
  for (const controller of controllers.values()) controller.abort()
  controllers.clear()
  const outcomes: Outcome[] = []
  for (const entry of batch) {
    const id = entry.provider.id
    const page = pages.get(id)
    if (page !== undefined) {
      outcomes.push({ provider: entry.provider, page })
      continue
    }
    const failure = failures.get(id)
    if (failure !== undefined) {
      outcomes.push({ provider: entry.provider, error: failure })
      continue
    }
    if (!satisfied) {
      outcomes.push({ provider: entry.provider, error: { code: 'deadline_exceeded' } })
    }
  }
  return outcomes
}

function collectedPages(
  pages: ReadonlyMap<SourceId, ProviderPage>,
  batch: readonly BatchEntry[],
): MergePage[] {
  const collected: MergePage[] = []
  for (const entry of batch) {
    const page = pages.get(entry.provider.id)
    if (page !== undefined) collected.push({ priority: entry.provider.defaultPriority, page })
  }
  return collected
}

/** Python `_remember` 的镜像：空页不累计也不重置；限流单独记录等待时间。 */
function rememberHealth(
  outcomes: readonly Outcome[],
  state: ProviderHealthState,
  nowMs: number,
): void {
  for (const outcome of outcomes) {
    const id = outcome.provider.id
    if ('page' in outcome) {
      if (outcome.page.items.length === 0) continue
      state.consecutiveFailures.delete(id)
      state.demotedUntil.delete(id)
      continue
    }
    if (outcome.error.code === 'cancelled' || outcome.error.code === 'rate_limited') continue
    const failures = (state.consecutiveFailures.get(id) ?? 0) + 1
    state.consecutiveFailures.set(id, failures)
    if (failures >= FAILURE_THRESHOLD) {
      state.demotedUntil.set(id, nowMs + DEMOTION_MS)
      state.consecutiveFailures.set(id, 0)
    }
  }
}

function toSearchItem(item: MergedItem, compact = false): SearchItem {
  const snippet = item.snippet.trim()
  return {
    id: item.id,
    title: item.title,
    url: sanitizeUrl(item.url),
    snippet: snippet === '' ? null : snippet,
    rank: item.rank,
    sources: [...item.providers],
    identifiers: item.identifiers.map((identifier) => ({ ...identifier })),
    authors: [...item.authors],
    year: item.year ?? (compact ? item.legacyYear ?? null : null),
  }
}

/** 只保留可用的 HTTP(S) 链接，不透传上游脚本或带凭据的 URL。 */
function sanitizeUrl(url: string | null): string | null {
  if (url === null) return null
  try {
    const parsed = new URL(url)
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null
    if (parsed.username || parsed.password) return null
    return parsed.toString()
  } catch {
    return null
  }
}

export async function runSearch(
  input: SearchInput | DetailedSearchInput | IdentifierInput,
  config: SearchRunConfig & { state: ProviderHealthState },
): Promise<SearchResult> {
  return runNormalized(normalizeSearchInput(input), config)
}

export async function runNormalized(
  input: NormalizedSearchInput,
  config: SearchRunConfig & { state: ProviderHealthState },
): Promise<SearchResult> {
  if (input.signal?.aborted === true) {
    throw new SouWenError('cancelled', 'search was cancelled before any request')
  }

  // 默认按领域顺序；显式数组保持调用顺序（Python select_explicit 语义）。
  const { plan: { eligible: requested }, selections } = resolveSearch(input)
  if (!requested.length) throw new SouWenError('unsupported_capability', 'no eligible provider')

  // 降级源排在健康源后面，仍共用每批的并发名额。
  const now = config.now()
  const demoted = new Set(
    selections.filter((selection) => (config.state.demotedUntil.get(selection.id) ?? 0) > now).map(
      (selection) => selection.id,
    ),
  )
  const ordered =
    input.providers === null
      ? [
          ...selections.filter((selection) => !demoted.has(selection.id)),
          ...selections.filter((selection) => demoted.has(selection.id)),
        ]
      : selections

  const batches: BatchEntry[][] = []
  if (input.providers !== null) {
    // 点名多源时等全部或截止，单批执行。
    batches.push(ordered.map((provider) => ({ provider, deferred: false })))
  } else {
    for (let index = 0; index < ordered.length; index += DEFAULT_BATCH_SIZE) {
      batches.push(
        ordered.slice(index, index + DEFAULT_BATCH_SIZE).map((provider) => ({
          provider,
          deferred: demoted.has(provider.id),
        })),
      )
    }
  }

  const deadline = config.now() + config.budgetMs
  const ctx: BatchContext = { input, config, deadline, state: config.state, cancelled: [], attempted: [] }
  const callerAborted = (): boolean => input.signal?.aborted === true
  const outcomes: Outcome[] = []
  const pages: MergePage[] = []
  for (const batch of batches) {
    if (callerAborted()) {
      throw new SouWenError('cancelled', 'search was cancelled by the caller')
    }
    if (config.now() >= deadline) {
      // 截止后未执行的源按截止处理，不算成功也不静默丢弃。
      for (const entry of batch) {
        outcomes.push({ provider: entry.provider, error: { code: 'deadline_exceeded' } })
      }
      continue
    }
    const current = await runBatch(batch, ctx, pages)
    if (callerAborted()) {
      throw new SouWenError('cancelled', 'search was cancelled by the caller')
    }
    outcomes.push(...current)
    rememberHealth(current, config.state, config.now())
    for (const result of current) {
      if ('page' in result) pages.push({ priority: result.provider.defaultPriority, page: result.page })
    }
    if (batches.length === 1 || uniqueCount(pages) >= input.limit) break
  }

  const successes: { selection: SearchProviderDeclaration, page: ProviderPage }[] = []
  const errors: ProviderFailure[] = []
  const errorProviders: SourceId[] = []
  for (const outcome of outcomes) {
    if ('page' in outcome) {
      successes.push({ selection: outcome.provider, page: outcome.page })
      continue
    }
    errors.push(outcome.error)
    errorProviders.push(outcome.provider.id)
  }

  if (successes.length === 0) {
    allFailError(errors, errorProviders, input.detailed)
  }

  // 按原先选源顺序合并，不按网络返回先后排序；合并后才截取 limit。
  const merged = mergeProviderPages(pages)
  const delivered = merged.slice(0, input.limit)

  // counts 只列成功源；returned 是合并前的本页条数，不能跨源相加。
  const counts = successes.map(({ selection, page }) => {
    if (!selection.reportsTotals) {
      return {
        provider: selection.id,
        returned: page.items.length,
        matched: null,
        status: 'unsupported' as const,
        relation: null,
      }
    }
    const matched = page.total
    return {
      provider: selection.id,
      returned: page.items.length,
      matched,
      status: (matched === null ? 'unknown' : 'reported') as 'unknown' | 'reported',
      relation: matched === null ? null : (page.totalRelation ?? 'eq'),
    }
  })

  const failed: Failure[] = errors.map((error, index) => ({
    provider: errorProviders[index]!,
    code: canonicalFailureCode(error.code),
  }))

  const succeeded = successes.map(({ selection }) => selection.id)
  const meta = { requested, succeeded, failed, partial: failed.length > 0 }
  if (!input.detailed) return { items: delivered.map(item => toSearchItem(item, true)), meta, counts }

  const received = counts.reduce((n, row) => n + row.returned, 0)
  const reported = new Set([...succeeded, ...errorProviders, ...ctx.cancelled])
  const skipped = requested.filter(id => !reported.has(id))
  const messages: Message[] = []
  if (meta.partial) messages.push({ code: 'partial_results', level: 'warning', message: '部分来源失败，请查看 meta.failed。' })
  if (skipped.length || ctx.cancelled.length) {
    messages.push({ code: 'early_stop', level: 'info', message: '结果已足够，部分候选来源未执行或已取消。' })
  }
  for (const { selection: { id }, page } of successes) {
    if (page.incompleteResults) {
      messages.push({ code: 'incomplete_results', level: 'warning', message: `${id} 明确报告检索结果不完整。` })
    }
  }
  for (const { selection: { id }, page } of successes) {
    if (page.droppedRecords) {
      messages.push({ code: 'records_dropped', level: 'warning', message: `${id} 有 ${page.droppedRecords} 条记录未能解析。` })
    }
  }
  for (const { selection: { id }, page } of successes) {
    for (const code of ['filter_mismatch', 'filter_unverified'] as const) {
      const count = page.exclusions?.[code]
      if (!count) continue
      const why = code === 'filter_mismatch' ? '不符合筛选条件' : '缺少核对筛选条件的字段'
      messages.push({ code, provider: id, count, level: 'warning', message: `${id} 有 ${count} 条记录${why}，已排除。` })
    }
  }
  if (counts.some((row, i) => {
    const { droppedRecords, exclusions } = successes[i]!.page
    const excluded = (exclusions?.filter_mismatch ?? 0) + (exclusions?.filter_unverified ?? 0)
    return row.matched !== null && row.matched > row.returned + (droppedRecords ?? 0) + excluded
  })) {
    messages.push({ code: 'more_matches', level: 'info', message: '有来源报告的命中量高于本页取得的条数，请查看 counts。' })
  }
  if (merged.length > delivered.length) {
    messages.push({ code: 'result_limit', level: 'info', message: '部分去重后的记录超出本次返回上限。' })
  }
  if (!delivered.length && !successes.some(({ page }) => page.incompleteResults || page.droppedRecords || Object.keys(page.exclusions ?? {}).length)) {
    messages.push({ code: 'no_results', level: 'info', message: '成功响应的来源未返回记录。' })
  }
  const result: DetailedSearchResult = {
    items: delivered.map(item => ({
      ...toSearchItem(item), metadata: item.metadata,
      fieldSources: item.fieldSources, citationCounts: item.citationCounts,
    })),
    meta: {
      ...meta, domain: input.domain, limit: input.limit, skipped, cancelled: ctx.cancelled, attempted: ctx.attempted,
      failed: failed.map((failure, i) => ({
        ...failure, retryAfterSeconds: errors[i]!.retryAfterSeconds ?? null,
      })),
    },
    counts,
    stats: {
      received, unique: merged.length, duplicates: received - merged.length,
      returned: delivered.length, omitted: merged.length - delivered.length,
      durationMs: Math.max(0, Math.trunc(config.now() - now)),
    },
    messages,
  }
  return result
}
