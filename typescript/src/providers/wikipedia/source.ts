import { type SearchProviderDeclaration, jsonObject, requireRecord } from '../provider.js'
import { get, obj, page, str, webHit } from '../records.js'

export const wikipediaProvider: SearchProviderDeclaration = {
  id: 'wikipedia', domains: ['wiki'], defaultPriority: 1, optInOnly: false, reportsTotals: true,
  buildRequest({ query, limit }) {
    const spec = get('https://zh.wikipedia.org/w/api.php', {
      action: 'query', list: 'search', srsearch: query, srlimit: Math.min(50, limit), format: 'json',
      srprop: 'snippet|titlesnippet|timestamp|wordcount|size', utf8: 1,
    })
    spec.headers['user-agent'] = 'SouWen/1.0 (Academic & Patent Search Tool; +https://github.com/BlueSkyXN/SouWen)'
    return spec
  },
  parseReply(reply, limit) {
    const query = requireRecord(jsonObject(reply).query)
    return page(query.search, limit, row => {
      const title = str(row.title)
      const slug = encodeURIComponent(title.replaceAll(' ', '_')).replaceAll('%2F', '/').replaceAll('%3A', ':')
      return webHit('wikipedia', title, 'https://zh.wikipedia.org/wiki/' + slug, row.snippet)
    }, obj(query.searchinfo).totalhits)
  },
}
