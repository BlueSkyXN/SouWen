import { attr, find, organic, text } from '../html.js'

export const yahooJapanProvider = organic('yahoo_japan', 1, 'https://search.yahoo.co.jp/search', 'p', '.sw-Card.Algo', card => {
  const anchor = find(card, 'a.sw-Card__titleInner')
  return [text(find(anchor, 'h3')), attr(anchor, 'href'), text(find(card, '.sw-Card__summary'))]
})
