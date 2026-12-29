import { type SearchProviderDeclaration, jsonObject, requireRecord } from '../provider.js'
import { first, get, hit, id, link, page, strings } from '../records.js'

const fields = ['halId_s', 'title_s', 'authFullName_s', 'abstract_s', 'doiId_s', 'producedDateY_i',
  'submittedDate_s', 'linkExtUrl_s', 'fileMain_s', 'uri_s', 'docType_s', 'journalTitle_s']

export const halProvider: SearchProviderDeclaration = {
  id: 'hal', domains: ['paper'], defaultPriority: 10, optInOnly: true, reportsTotals: true,
  buildRequest: ({ query, limit }) => get('https://api.archives-ouvertes.fr/search/', {
    q: query, fl: fields.join(','), rows: limit, wt: 'json', sort: 'score desc',
  }),
  parseReply(reply, limit) {
    const r = requireRecord(jsonObject(reply).response)
    return page(r.docs, limit, row => {
      const key = id(first(row.halId_s), /^[a-z]+-\d+$/)
      return hit('hal', key, {
        title: first(row.title_s), url: link(first(row.uri_s) || 'https://hal.science/' + key,
          ['hal.science', 'hal.archives-ouvertes.fr']),
        authors: strings(row.authFullName_s), snippet: first(row.abstract_s), doi: first(row.doiId_s),
        year: row.producedDateY_i,
        metadata: { journal: first(row.journalTitle_s) || null, resourceType: first(row.docType_s) || null },
      })
    }, (r.numFoundExact ?? true) === true ? r.numFound : null)
  },
}
