import type { SearchProviderDeclaration } from '../provider.js'
import { get, invalid } from '../records.js'
import { feed } from '../news.js'

export const bingNewsProvider: SearchProviderDeclaration = {
  id: 'bing_news', domains: ['news'], defaultPriority: 2, optInOnly: false, reportsTotals: false,
  buildRequest: ({ query }) => get('https://www.bing.com/news/search', { q: query, format: 'rss' }, 'xml'),
  parseReply: (reply, limit) => feed('bing_news', reply, limit, url => {
    if (!['bing.com', 'www.bing.com'].includes(url.hostname)) return url.href
    const links = url.searchParams.getAll('url')
    if (url.pathname.toLowerCase() !== '/news/apiclick.aspx' || links.length !== 1) invalid()
    return links[0]!
  }),
}
