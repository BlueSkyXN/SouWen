import type { ErrorCode, Failure, FetchInput, SourceId } from './types.js'

export interface SouWenErrorOptions {
  provider?: SourceId
  fetchProvider?: NonNullable<FetchInput['provider']>
  retryAfterSeconds?: number
  failures?: readonly Failure[]
  cause?: unknown
}

/**
 * 中立错误对象。消息不含完整 URL、请求参数、凭据、响应正文或 SDK 内部堆栈。
 * 同一实现同时服务 CommonJS 与 ESM 入口，两个入口拿到同一构造函数。
 */
export class SouWenError extends Error {
  readonly code: ErrorCode
  readonly provider: SourceId | undefined
  readonly fetchProvider?: FetchInput['provider']
  readonly retryAfterSeconds: number | undefined
  readonly failures: readonly Failure[]
  readonly retryable: boolean

  constructor(code: ErrorCode, message: string, options: SouWenErrorOptions = {}) {
    super(message, options.cause === undefined ? undefined : { cause: options.cause })
    this.name = 'SouWenError'
    this.code = code
    this.provider = options.provider
    this.fetchProvider = options.fetchProvider
    this.retryAfterSeconds = options.retryAfterSeconds
    this.failures = options.failures ?? []
    this.retryable = ['deadline_exceeded', 'provider_timeout', 'rate_limited', 'provider_unavailable'].includes(code)
    // 使 Object.setPrototypeOf 之外的现场（如继承后再收窄）保持 instanceof 可用。
    Object.setPrototypeOf(this, new.target.prototype)
  }
}

/** 部分失败列表的可读形式：`crossref: provider_timeout, openalex: rate_limited`。 */
export function describeFailures(failures: readonly Failure[]): string {
  return failures.map((failure) => `${failure.provider}: ${failure.code}`).join(', ')
}

/** 单源全败时的错误消息；调用方不需要也不应解析该文本。 */
export function singleSourceMessage(provider: SourceId, code: ErrorCode): string {
  return `${provider} search failed (${code}). To proceed: retry, or narrow the request.`
}

/** 多源全败时的错误消息，只命名来源与失败类别。 */
export function allFailedMessage(failures: readonly Failure[]): string {
  return `Search failed on every candidate (${describeFailures(failures)}). To proceed: retry later or choose another domain.`
}
