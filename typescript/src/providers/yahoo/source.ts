import { attr, find, organic, text } from '../html.js'

export const yahooProvider = organic('yahoo', 5, 'https://search.yahoo.com/search', 'p', '.algo', card => {
  let url = attr(find(find(card, '.compTitle'), 'a'), 'href')
  const encoded = /\/RU=([^/]+)\/RK=/.exec(url)?.[1]
  if (encoded) {
    try { url = decodeURIComponent(encoded) } catch { url = '' }
  }
  return [text(find(card, 'h3')), url, text(find(card, '.compText'))]
}, /we did not find results/i, true)
