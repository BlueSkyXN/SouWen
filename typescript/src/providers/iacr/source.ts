import type { SearchProviderDeclaration } from '../provider.js'
import { attr, cards, find, text } from '../html.js'
import { get, hit, invalid, page } from '../records.js'

export const iacrProvider: SearchProviderDeclaration = {
  id: 'iacr', domains: ['paper'], defaultPriority: 12, optInOnly: true, reportsTotals: false,
  buildRequest: ({ query }) => get('https://eprint.iacr.org/search', { q: query }, 'html'),
  async parseReply(reply, limit) {
    const rows = await cards(reply, 'div.mb-4', /no (?:matching )?(?:papers|results)/i)
    return page(rows, limit, card => {
      const anchor = find(card, 'a.paperlink') ?? find(card, 'a')
      const key = /\/(\d{4}\/\d+)(?:$|[?#])/.exec(attr(anchor, 'href'))?.[1] ?? invalid()
      return hit('iacr', key, {
        title: text(find(card, 'strong') ?? anchor), url: 'https://eprint.iacr.org/' + key, year: key.slice(0, 4),
        snippet: text(find(card, 'p.search-abstract')), metadata: { resourceType: 'preprint' },
        authors: text(find(card, 'span.fst-italic')).split(/,|\s+and\s+/i).map(name => name.trim()),
      })
    })
  },
}
