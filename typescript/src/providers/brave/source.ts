import { attr, find, organic, text } from '../html.js'

export const braveProvider = organic('brave', 4, 'https://search.brave.com/search', 'q', '.snippet', card => [
  text(find(card, '.title')), attr(find(card, 'a'), 'href'),
  text(find(card, '.snippet-description') ?? find(card, '.snippet-content') ?? find(card, '.description')),
], /no results found/i)
