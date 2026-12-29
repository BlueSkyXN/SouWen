import { type SearchProviderDeclaration, jsonObject } from '../provider.js'
import { date, doi, first, get, hit, id, identifier, list, names, obj, page, str } from '../records.js'
import { languageTag, optionalText } from '../text.js'

export const openaireProvider: SearchProviderDeclaration = {
  id: 'openaire', domains: ['paper'], defaultPriority: 14, optInOnly: true, reportsTotals: true,
  buildRequest: ({ query, limit }) => get('https://api.openaire.eu/graph/v4/research-products', {
    search: query, page: 1, page_size: limit,
  }),
  parseReply(reply, limit) {
    const root = jsonObject(reply)
    return page(root.results, limit, row => {
      const key = doi(list(row.pids).map(obj).find(pid => str(pid.scheme).toLowerCase() === 'doi')?.value)
      const native = str(row.id)
      const identifiers = key ? [identifier('doi', key)] : []
      if (native) identifiers.push(identifier('openaire', id(native)))
      const result = hit('openaire', key || id(native), {
        identifiers, title: row.mainTitle, snippet: first(row.descriptions), authors: names(row.authors, 'fullName'),
        url: key ? 'https://doi.org/' + key : 'https://explore.openaire.eu/search/publication?pid=' + native,
        metadata: { resourceType: optionalText(row.type, 64), language: languageTag(obj(row.language).code),
          publishedDate: date(row.publicationDate) },
      })
      if (key) result.id = 'doi:' + key.toLowerCase()
      return result
    }, obj(root.header).numFound)
  },
}
