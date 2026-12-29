import { type SearchProviderDeclaration, jsonObject } from '../provider.js'
import { page, str, webHit } from '../records.js'

/** 自建实例的地址和访问策略只由宿主传输持有。搜索输入不能设置它们。 */
export const searxngProvider: SearchProviderDeclaration = {
  id: 'searxng', domains: ['web'], defaultPriority: 6, optInOnly: true, reportsTotals: false,
  requiresTransport: true,
  buildRequest: ({ query }) => ({
    url: '/search?' + new URLSearchParams({ q: query, format: 'json', language: 'auto' }),
    headers: {}, mediaType: 'json',
  }),
  parseReply(reply, limit) {
    const root = jsonObject(reply)
    return page(root.results, limit, row => webHit('searxng', row.title, str(row.url), row.content))
  },
}
