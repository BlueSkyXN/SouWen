import { type SearchProviderDeclaration, jsonObject } from '../provider.js'
import { decode, digits, get, invalid, page, str, webHit } from '../records.js'

const endpoint = 'https://duckduckgo.com/news.js'
const headers = { referer: 'https://duckduckgo.com/' }

export const duckduckgoNewsProvider: SearchProviderDeclaration = {
  id: 'duckduckgo_news', domains: ['news'], defaultPriority: 3, optInOnly: false, reportsTotals: false,
  followUpEndpoint: endpoint,
  buildRequest: ({ query }) => ({ ...get('https://duckduckgo.com/', { q: query }, 'html'), headers: { ...headers } }),
  parseReply(reply, limit, query) {
    const value = /(?:\bvqd=|["']vqd["']\s*:\s*)["']?([a-z0-9._-]{1,256})(?=["'&])/i.exec(decode(reply))?.[1]
    if (!value || !query) invalid()
    return { items: [], total: null, totalRelation: null, followUp: {
      ...get(endpoint, { l: 'wt-wt', o: 'json', noamp: 1, q: query, vqd: value, p: -1 }), headers: { ...headers },
      parse(response) {
        const root = jsonObject(response)
        const result = page(root.results, limit, row => {
          const seconds = digits(row.date)
          const date = seconds && seconds < 253402300800 ? new Date(seconds * 1000).toISOString().slice(0, 10) : ''
          const publisher = str(row.source)
          const snippet = [publisher && '📰 ' + publisher, date, str(row.excerpt)].filter(Boolean).join(' | ')
          return webHit('duckduckgo_news', row.title, str(row.url), snippet)
        })
        result.incompleteResults = Boolean(root.next) && result.items.length < limit
        return result
      },
    } }
  },
}
