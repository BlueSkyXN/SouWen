import { type SearchProviderDeclaration, jsonObject, requireRecord } from '../provider.js'
import { get, hit, id, list, names, obj, page, str, year } from '../records.js'
import { optionalText, publicationDate } from '../text.js'

export const doajProvider: SearchProviderDeclaration = {
  id: 'doaj', domains: ['paper'], defaultPriority: 11, optInOnly: true, reportsTotals: true,
  acceptsPath: url => url.origin === 'https://doaj.org' && !url.username && !url.password &&
    /^\/api\/search\/articles\/[^/]+$/.test(url.pathname),
  buildRequest: ({ query, limit }) => get('https://doaj.org/api/search/articles/' + encodeURIComponent(query), {
    page: 1, pageSize: limit,
  }),
  parseReply(reply, limit) {
    const root = jsonObject(reply)
    return page(root.results, limit, row => {
      const key = id(row.id, /^[\w-]+$/)
      const b = requireRecord(row.bibjson)
      const y = year(b.year)
      const month = String(b.month ?? '').padStart(2, '0')
      return hit('doaj', key, {
        title: b.title, url: 'https://doaj.org/article/' + key, authors: names(b.author), year: y,
        snippet: obj(b.abstract).text ?? b.abstract,
        doi: list(b.identifier).map(obj).find(i => str(i.type).toLowerCase() === 'doi')?.id,
        metadata: { journal: optionalText(obj(b.journal).title, 512),
          publishedDate: publicationDate(y + '-' + month) ?? publicationDate(String(y)) },
      })
    }, root.total)
  },
}
