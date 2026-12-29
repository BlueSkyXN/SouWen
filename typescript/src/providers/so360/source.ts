import { attr, find, organic, text } from '../html.js'

export const so360Provider = organic('so360', 2, 'https://www.so.com/s', 'q', '.res-list', card => {
  const anchor = find(find(card, 'h3.res-title'), 'a')
  return [text(anchor), attr(anchor, 'data-mdurl'), text(find(card, '.res-desc') ?? find(card, '.res-comm-con'))]
})
