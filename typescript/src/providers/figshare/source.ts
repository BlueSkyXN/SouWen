import type { SearchProviderDeclaration } from '../provider.js'
import { date, hit, id, identifier, json, names, page, post, str } from '../records.js'

const types = new Map(Object.entries({
  book: 'Book', 'book chapter': 'BookChapter', dataset: 'Dataset', figure: 'Image', fileset: 'Collection',
  'journal contribution': 'JournalArticle', media: 'Audiovisual', 'online resource': 'InteractiveResource',
  poster: 'Poster', presentation: 'Presentation', preprint: 'Preprint', software: 'Software', thesis: 'Dissertation',
}))

export const figshareProvider: SearchProviderDeclaration = {
  id: 'figshare', domains: ['paper'], defaultPriority: 8, optInOnly: true, reportsTotals: false,
  buildRequest: ({ query, limit }) => post('https://api.figshare.com/v2/articles/search', {
    search_for: query, page: 1, page_size: limit,
  }),
  parseReply(reply, limit) {
    return page(json(reply), limit, row => {
      const key = id(row.id, /^[1-9]\d*$/)
      const type = str(row.defined_type_name).toLowerCase()
      const record = hit('figshare', key, {
        title: row.title, snippet: row.description, doi: row.doi, authors: names(row.authors, 'full_name'),
        url: str(row.url_public_html) || str(row.url_public_api) || 'https://api.figshare.com/v2/articles/' + key,
        metadata: { publishedDate: date(row.published_date), resourceType: type ? types.get(type) ?? 'Other' : null },
      })
      record.identifiers.push(identifier('figshare_article_id', key))
      return record
    })
  },
}
