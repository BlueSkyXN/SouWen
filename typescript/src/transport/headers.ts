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
        headers[key] = value
    }
  }
  return headers
}
