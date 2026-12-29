/** 只把解析和限流需要的字段交给来源，过滤 Cookie、跳转地址和宿主内部字段。 */
export function replyHeaders(entries: Iterable<[string, string]>): Record<string, string> {
  const headers: Record<string, string> = {}
  for (const [name, value] of entries) {
    const key = name.toLowerCase()
    switch (key) {
      case 'content-type':
      case 'retry-after':
      case 'x-ratelimit-remaining':
      case 'x-ratelimit-reset':
      case 'x-total-count':
        headers[key] = value
    }
  }
  return headers
}

/** 与 Python 的 HttpTransport 一致，保留非负秒数，按收到响应的时间换算 HTTP-date。 */
export function parseRetryAfter(value: string | undefined, nowMs: number): number | undefined {
  const text = value?.trim()
  if (!text) return undefined
  if (/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(text)) {
    const seconds = Number(text)
    return Number.isFinite(seconds) && seconds >= 0 ? Math.max(0, seconds) : undefined
  }
  // HTTP 日期省略时区时仍按 GMT 解释。Date.parse 会把 2 月 30 日顺延到 3 月，需核对日号。
  const local = text.replace(/ (?:GMT|UTC|[+-]\d{4})$/i, '')
  const day = /^(?:[a-z]+, *)?(\d{1,2})[ -][a-z]{3}[ -](?:\d{2}|\d{4}) \d\d:\d\d:\d\d$/i.exec(local)?.[1]
    ?? /^[a-z]{3} [a-z]{3} +(\d{1,2}) \d\d:\d\d:\d\d \d{4}$/i.exec(local)?.[1]
  if (day === undefined) return undefined
  const utc = Date.parse(local + ' GMT')
  if (new Date(utc).getUTCDate() !== Number(day)) return undefined
  const at = local === text ? utc : Date.parse(text)
  return Number.isFinite(at) ? Math.max(0, (at - nowMs) / 1000) : undefined
}
