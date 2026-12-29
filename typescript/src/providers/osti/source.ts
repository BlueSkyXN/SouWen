import type { SearchProviderDeclaration } from '../provider.js'
import { date, digits, get, hit, id, json, list, obj, page, str } from '../records.js'
import { optionalText } from '../text.js'

export const ostiProvider: SearchProviderDeclaration = {
  id: 'osti', domains: ['paper'], defaultPriority: 15, optInOnly: true, reportsTotals: true,
  buildRequest: ({ query, limit }) => get('https://www.osti.gov/api/v1/records', { q: query, rows: limit, page: 1 }),
  parseReply(reply, limit) {
    return page(json(reply), limit, row => {
      const key = id(row.osti_id, /^(?:code-)?\d+$/)
      return hit('osti', key, {
        title: row.title, url: 'https://www.osti.gov/biblio/' + key, snippet: row.description,
        doi: row.doi, year: str(row.publication_date).slice(0, 4),
        authors: list(row.authors).map(a => {
          const person = obj(a)
          return str(a) || str(person.name) || [person.first_name, person.middle_name, person.last_name].map(str).filter(Boolean).join(' ')
        }),
        metadata: { publishedDate: date(row.publication_date), resourceType: optionalText(row.product_type, 64) },
      })
    }, digits(reply.headers['x-total-count']))
  },
}
