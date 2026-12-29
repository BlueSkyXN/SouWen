import { type SearchProviderDeclaration, requireRecord } from '../provider.js'
import { date, get, hit, id, json, names, page } from '../records.js'

export const huggingfaceProvider: SearchProviderDeclaration = {
  id: 'huggingface', domains: ['paper'], defaultPriority: 1, optInOnly: true, reportsTotals: false,
  buildRequest: ({ query }) => get('https://huggingface.co/api/papers/search', { q: query }),
  parseReply(reply, limit) {
    return page(json(reply), limit, row => {
      const paper = requireRecord(row.paper ?? row)
      const key = id(paper.id, /^[a-z0-9._-]+$/i)
      return hit('huggingface', key, {
        scheme: 'arxiv', title: paper.title, url: 'https://huggingface.co/papers/' + key,
        snippet: paper.summary, authors: names(paper.authors), metadata: { publishedDate: date(paper.publishedAt) },
      })
    })
  },
}
