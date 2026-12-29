import { type SearchProviderDeclaration, jsonObject } from '../provider.js'
import { date, hit, id, page, post } from '../records.js'

const fields = ['patent_id', 'patent_title', 'patent_abstract', 'patent_date', 'patent_num_claims', 'patent_type',
  'application_number', 'application_filing_date', 'assignees', 'inventors', 'cpcs', 'ipcs']

export const patentsviewProvider: SearchProviderDeclaration = {
  id: 'patentsview', domains: ['patent'], defaultPriority: 3, optInOnly: true, reportsTotals: false,
  requiresTransport: true,
  buildRequest: ({ query, limit }) => post('https://search.patentsview.org/api/v1/patent/', {
    q: { _contains: { patent_title: query } }, f: fields, o: { size: limit, from: 0 },
  }),
  parseReply(reply, limit) {
    const root = jsonObject(reply)
    return page(root.patents, limit, row => {
      const key = id(row.patent_id, /^[A-Z0-9]+$/)
      return hit('patentsview', key, {
        title: row.patent_title, url: 'https://search.patentsview.org/patent/' + key, snippet: row.patent_abstract,
        metadata: { resourceType: 'patent', publishedDate: date(row.patent_date) },
      })
    }, root.total_patent_count ?? root.total_hits)
  },
}
