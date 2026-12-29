import { attr, find, organic, text } from '../html.js'

export const baiduProvider = organic('baidu', 3, 'https://www.baidu.com/s', 'wd', 'div.c-container', card => {
  const title = find(find(card, '.t'), 'a')
  const snippet = find(card, '.c-abstract') ?? find(card, '.c-span-last') ?? find(card, 'p')
  return [text(title), attr(card, 'mu') || attr(title, 'href'), text(snippet)]
}, /没有找到与/)
