import { type SearchProviderDeclaration, jsonObject, isRecord, requireRecord } from '../provider.js'
import { date, get, hit, id, names, obj, page } from '../records.js'
import { optionalText } from '../text.js'

export const zenodoProvider: SearchProviderDeclaration = {
  id: 'zenodo', domains: ['paper'], defaultPriority: 5, optInOnly: true, reportsTotals: true,
  buildRequest: ({ query, limit }) => get('https://zenodo.org/api/records', {
    q: query, size: limit, sort: 'mostrecent', type: 'publication',
  }),
  parseReply(reply, limit) {
    const { hits, total } = requireRecord(jsonObject(reply).hits)
    const relation = isRecord(total) ? total.relation ?? 'eq' : 'eq'
    const count = isRecord(total) ? total.value : total
    return page(hits, limit, row => {
      const m = requireRecord(row.metadata)
      const key = id(row.id, /^[1-9]\d*$/)
      return hit('zenodo', key, {
        title: m.title, url: 'https://zenodo.org/records/' + key, authors: names(m.creators),
        snippet: m.description, doi: m.doi ?? row.doi,
        metadata: { publishedDate: date(m.publication_date), resourceType: optionalText(obj(m.resource_type).subtype, 64) },
      })
    }, relation === 'eq' || relation === 'gte' ? count : null, relation === 'gte' ? 'gte' : 'eq')
  },
}
