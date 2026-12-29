import { createHash } from 'node:crypto'
import {
  InvalidUpstreamError,
  isRecord,
  jsonObject,
  reportedCount,
  type ApiRequestSpec,
  type ProviderItem,
  type SearchProviderDeclaration,
} from '../provider.js'
import { optionalText, plainText, truncate } from '../text.js'

const EXPANSION = ' in:name,description,readme'
const CJK = /[㐀-鿿]/

function plainMultiword(query: string): boolean {
  return !query.includes(':') && /\S\s+\S/.test(query)
}

function request(query: string, limit: number): ApiRequestSpec {
  const params = new URLSearchParams({ q: query, per_page: String(Math.min(limit, 100)) })
  return {
    url: `https://api.github.com/search/repositories?${params}`,
    headers: { accept: 'application/vnd.github+json', 'x-github-api-version': '2022-11-28' },
    mediaType: 'json',
  }
}

/** 对照 canonical_public_url，先移除片段、规范主机，再对原始路径和查询计算标识。 */
function repositoryUrl(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const raw = value.trim()
  const parts = /^(https?):\/\/([^/?#]+)([^?#]*)(\?[^#]*)?/i.exec(raw)
  if (!parts || parts[2]!.includes('@') || parts[2]!.includes('\\')) return null
  let parsed: URL
  try {
    parsed = new URL(raw)
  } catch {
    return null
  }
  if (!parsed.hostname || parsed.username || parsed.password) return null
  // URL 会省略默认端口，Python 在计算标识时仍保留显式给出的端口。
  const port = /:(\d+)$/.exec(parts[2]!)
  const host = parsed.hostname + (port ? ':' + Number(port[1]) : '')
  const query = parts[4] && parts[4] !== '?' ? parts[4] : ''
  return `${parsed.protocol}//${host}${parts[3] || '/'}${query}`
}

function project(row: unknown, rank: number): ProviderItem | null {
  if (!isRecord(row) || typeof row.full_name !== 'string') return null
  const name = row.full_name.trim()
  if (!name || truncate(name, 2048) !== name) return null
  const url = repositoryUrl(row.html_url)
  if (!url) return null
  const title = plainText(name)
  if (!title) return null
  const key = createHash('sha256').update(url).digest('hex')
  return {
    id: `github:${key}`,
    title,
    url,
    snippet: typeof row.description === 'string' ? truncate(plainText(row.description), 500) : '',
    rank,
    provider: 'github',
    identifiers: [{ scheme: 'github', value: key }],
    authors: [],
    year: null,
    metadata: {
      repository: {
        stars: reportedCount(row.stargazers_count), forks: reportedCount(row.forks_count),
        programmingLanguage: optionalText(row.language), updatedAt: optionalText(row.updated_at),
        license: isRecord(row.license) ? optionalText(row.license.spdx_id) : null,
        topics: Array.isArray(row.topics)
          ? row.topics.slice(0, 100).map(item => optionalText(item)).filter((t): t is string => !!t)
          : [],
        archived: typeof row.archived === 'boolean' ? row.archived : null,
      },
    },
  }
}

export const githubProvider: SearchProviderDeclaration = {
  id: 'github',
  domains: ['code'],
  defaultPriority: 1,
  optInOnly: false,
  reportsTotals: true,
  buildRequest({ query, limit }) {
    return request(plainMultiword(query) && CJK.test(query) ? query + EXPANSION : query, limit)
  },
  rateLimit(reply, retryAfterSeconds, nowMs) {
    if (reply.status !== 403 && reply.status !== 429) return undefined
    const exhausted = reply.headers['x-ratelimit-remaining'] === '0'
    if (!exhausted && retryAfterSeconds === undefined) return undefined
    const reset = reply.headers['x-ratelimit-reset']
    if (exhausted && reset && /^\d+$/.test(reset) && Number.isFinite(Number(reset))) {
      retryAfterSeconds = Math.max(retryAfterSeconds ?? 0, Number(reset) - nowMs / 1000)
    }
    return { retryAfterSeconds }
  },
  parseReply(reply, limit, query = '') {
    const data = jsonObject(reply)
    if (!Array.isArray(data.items)) throw new InvalidUpstreamError('missing GitHub repository list')
    const total = data.incomplete_results === false ? reportedCount(data.total_count) : null
    const incompleteResults = data.incomplete_results === true
    // 仅在首查原始数组为空时扩展普通多词查询，不因条目过滤或请求失败而补查。
    if (!data.items.length && plainMultiword(query) && !CJK.test(query)) {
      return { items: [], total, totalRelation: null, incompleteResults, followUp: request(query + EXPANSION, limit) }
    }
    const items: ProviderItem[] = []
    let droppedRecords = 0
    for (const row of data.items) {
      const item = project(row, items.length + 1)
      if (item) items.push(item)
      else droppedRecords++
      if (items.length === limit) break
    }
    if (total !== null && total < items.length) throw new InvalidUpstreamError('invalid GitHub total')
    return { items, total, totalRelation: null, incompleteResults, droppedRecords }
  },
}
