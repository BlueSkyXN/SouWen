import { type SearchProviderDeclaration, jsonObject, requireRecord } from '../provider.js'
import { first, get, hit, id, page, str, strings } from '../records.js'
import { languageTag, optionalText } from '../text.js'

export const ericProvider: SearchProviderDeclaration = {
  id: 'eric', domains: ['paper'], defaultPriority: 6, optInOnly: true, reportsTotals: true,
  buildRequest: ({ query, limit }) => ({
    ...get('https://api.ies.ed.gov/eric/', { search: query, format: 'json', start: 0, rows: limit }),
    allowPlainJson: true,
  }),
  parseReply(reply, limit) {
    const r = requireRecord(jsonObject(reply).response)
    return page(r.docs, limit, row => {
      const key = id(str(row.id).toUpperCase(), /^[A-Z]{2}\d+$/)
      return hit('eric', key, {
        title: row.title, url: 'https://eric.ed.gov/?id=' + key, snippet: row.description,
        authors: strings(row.author), year: row.publicationdateyear,
        metadata: { resourceType: optionalText(first(row.publicationtype), 64), language: languageTag(first(row.language)),
          openAccess: row.e_fulltextauth === 1 || row.e_fulltextauth === '1', journal: optionalText(row.source, 512) },
      })
    }, (r.numFoundExact ?? true) === true ? r.numFound : null)
  },
}
