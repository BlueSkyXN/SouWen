import type { SearchProviderDeclaration } from '../provider.js'
import { attr, cards, find, text } from '../html.js'
import { invalid, link, page, webHit } from '../records.js'

export const coolapkProvider: SearchProviderDeclaration = {
  id: 'coolapk', domains: ['community'], defaultPriority: 2, optInOnly: false, reportsTotals: false,
  buildRequest: ({ query }) => ({
    url: 'https://html.duckduckgo.com/html/', method: 'POST', mediaType: 'html',
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ q: 'site:coolapk.com ' + query, b: '', kl: 'wt-wt' }).toString(),
  }),
  async parseReply(reply, limit) {
    const rows = await cards(reply, '.result', /no results/i)
    return page(rows, limit, card => {
      const anchor = find(card, 'a.result__a')
      const url = new URL(attr(anchor, 'href'), 'https://duckduckgo.com')
      const target = url.hostname === 'duckduckgo.com' ? url.searchParams.get('uddg') : url.href
      const href = link(target)
      if (!/(^|\.)coolapk\.com$/i.test(new URL(href).hostname)) invalid()
      return webHit('coolapk', text(anchor), href, text(find(card, '.result__snippet')))
    })
  },
}
