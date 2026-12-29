import type { SearchProviderDeclaration } from '../provider.js'
import { get } from '../records.js'
import { feed } from '../news.js'

export const googleNewsProvider: SearchProviderDeclaration = {
  id: 'google_news', domains: ['news'], defaultPriority: 1, optInOnly: false, reportsTotals: false,
  buildRequest({ query }) {
    const locale = /[\u3400-\u9fff]/u.test(query)
      ? { hl: 'zh-CN', gl: 'CN', ceid: 'CN:zh-Hans' } : { hl: 'en-US', gl: 'US', ceid: 'US:en' }
    return get('https://news.google.com/rss/search', { q: query, ...locale }, 'xml')
  },
  parseReply: (reply, limit) => feed('google_news', reply, limit),
}
