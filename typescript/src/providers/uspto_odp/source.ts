import { type SearchProviderDeclaration, jsonObject } from '../provider.js'
import { date, get, hit, id, page } from '../records.js'

export const usptoOdpProvider: SearchProviderDeclaration = {
  id: 'uspto_odp', domains: ['patent'], defaultPriority: 2, optInOnly: true, reportsTotals: false,
  requiresTransport: true,
  buildRequest: ({ query, limit }) => get('https://data.uspto.gov/api/v1/patent/applications', {
    q: query, rows: limit, start: 0,
  }),
  parseReply(reply, limit) {
    const root = jsonObject(reply)
    return page(root.results ?? root.patents, limit, row => {
      const key = id(row.patentNumber ?? row.publicationNumber ?? row.applicationNumber, /^[a-z0-9.-]+$/i)
      return hit('uspto_odp', key, {
        title: row.inventionTitle ?? row.title, url: 'https://data.uspto.gov/patent/' + key, snippet: row.abstract,
        metadata: { resourceType: 'patent', publishedDate: date(row.publicationDate) },
      })
    }, root.recordTotalQuantity ?? root.totalCount)
  },
}
