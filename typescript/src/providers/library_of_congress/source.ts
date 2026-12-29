import { type SearchProviderDeclaration, jsonObject } from '../provider.js'
import { first, get, hit, id, link, obj, page, str, strings } from '../records.js'
import { bookIds } from '../books.js'

export const libraryOfCongressProvider: SearchProviderDeclaration = {
  id: 'library_of_congress', domains: ['book'], defaultPriority: 1, optInOnly: false, reportsTotals: true,
  buildRequest: ({ query, limit }) => get('https://www.loc.gov/books/', { q: query, fo: 'json', c: limit, sp: 1 }),
  parseReply(reply, limit) {
    const r = jsonObject(reply)
    return page(r.results, limit, row => {
      const url = link(str(row.id).replace(/^http:/, 'https:'), ['www.loc.gov', 'loc.gov'])
      const key = id(new URL(url).pathname.split('/').filter(Boolean).at(-1))
      const dates = [str(row.date), ...strings(row.created_published)]
      const ids = bookIds('source_record_id', key, undefined, row.number_lccn)
      ids.push(...bookIds('source_record_id', key, row.number_isbn).slice(1))
      return hit('library_of_congress', key, {
        title: row.title, url, authors: strings(row.contributors), identifiers: ids,
        year: /(?<!\d)\d{4}(?!\d)/.exec(dates.join(' '))?.[0],
        metadata: { resourceType: 'book', language: first(row.language) || null,
          openAccess: row.access_restricted === true ? false : null },
      })
    }, obj(r.pagination).total)
  },
}
