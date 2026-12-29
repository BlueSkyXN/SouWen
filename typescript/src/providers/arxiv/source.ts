import type { SearchProviderDeclaration } from '../provider.js'
import { date, digits, get, hit, id, invalid, page } from '../records.js'
import { xml } from '../xml.js'

export const arxivId = /^(?:\d{4}\.\d{4,5}|[A-Za-z][A-Za-z0-9.-]*\/\d{7})(?:v[1-9]\d*)?$/

export const arxivProvider: SearchProviderDeclaration = {
  id: 'arxiv', domains: ['paper'], defaultPriority: 13, optInOnly: true, reportsTotals: true,
  buildRequest: ({ query, limit }) => get('https://export.arxiv.org/api/query', {
    search_query: query, start: 0, max_results: limit,
  }, 'xml'),
  parseReply(reply, limit) {
    const feed = xml(reply, 'feed')
    const entries = feed.all('entry')
    const total = digits(feed.value('totalResults'))
    if (!entries.length && total !== 0) invalid()
    return page(entries, limit, entry => {
      const key = id(/^https?:\/\/(?:www\.)?arxiv\.org\/abs\/(.+)$/.exec(entry.value('id'))?.[1], arxivId)
      if (entry.value('title') === 'Error') invalid()
      const alternate = entry.all('link').find(link => link.attrs.rel === 'alternate')?.attrs.href
      if (alternate && !['https://arxiv.org/abs/', 'http://arxiv.org/abs/',
        'https://www.arxiv.org/abs/', 'http://www.arxiv.org/abs/'].some(prefix => alternate === prefix + key)) invalid()
      return hit('arxiv', key, {
        title: entry.value('title').replace(/\s+/g, ' '), url: alternate || 'https://arxiv.org/abs/' + key,
        snippet: entry.value('summary').replace(/\s+/g, ' '), doi: entry.value('doi'),
        authors: entry.all('author').map(author => author.value('name')),
        metadata: { publishedDate: date(entry.value('published')) },
      })
    }, total)
  },
}
