import type { ApiReply } from '../types.js'
import { invalid, link, page, webHit } from './records.js'
import { xml } from './xml.js'

export function feed(provider: 'google_news' | 'bing_news', reply: ApiReply, limit: number,
  unwrap: (url: URL) => string = url => url.href) {
  const channel = xml(reply, 'rss').child('channel') ?? invalid()
  const seen = new Set<string>()
  return page(channel.all('item'), limit, item => {
    const url = link(unwrap(new URL(link(item.value('link')))))
    if (seen.has(url)) invalid()
    const publisher = (item.value('source') || item.value('Source')).slice(0, 200)
    const timestamp = Date.parse(item.value('pubDate'))
    const published = Number.isFinite(timestamp) ? new Date(timestamp).toISOString().slice(0, 10) : ''
    const record = webHit(provider, item.value('title'), url, [publisher, published].filter(Boolean).join(' | '))
    record.metadata = { publisher: publisher || null, publishedDate: published || null }
    seen.add(url)
    return record
  })
}
