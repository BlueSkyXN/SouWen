import { type SearchProviderDeclaration, jsonObject } from '../provider.js'
import { first, get, hit, id, page, str, strings } from '../records.js'
import { bookIds } from '../books.js'

const fields = ['key', 'title', 'author_name', 'first_publish_year', 'publisher', 'language', 'subject',
  'isbn', 'lccn', 'oclc', 'cover_i', 'ia', 'public_scan_b', 'edition_count']

export const openLibraryProvider: SearchProviderDeclaration = {
  id: 'open_library', domains: ['book'], defaultPriority: 2, optInOnly: false, reportsTotals: true,
  buildRequest: ({ query, limit }) => get('https://openlibrary.org/search.json', {
    q: query, limit, page: 1, fields: fields.join(','),
  }),
  parseReply(reply, limit) {
    const r = jsonObject(reply)
    return page(r.docs, limit, row => {
      const key = id(str(row.key).replace(/^\/works\//, ''), /^OL\d+W$/)
      return hit('open_library', key, {
        title: row.title, url: 'https://openlibrary.org/works/' + key, year: row.first_publish_year,
        authors: strings(row.author_name), identifiers: bookIds('olid', key, row.isbn, row.lccn, row.oclc),
        metadata: { resourceType: 'book', language: first(row.language) || null, publisher: first(row.publisher) || null },
      })
    }, r.numFound, r.numFoundExact === true ? 'eq' : 'estimate')
  },
}
