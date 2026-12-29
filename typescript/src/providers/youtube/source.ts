import { type SearchProviderDeclaration, jsonObject } from '../provider.js'
import { get, id, obj, page, webHit } from '../records.js'

export const youtubeProvider: SearchProviderDeclaration = {
  id: 'youtube', domains: ['videos'], defaultPriority: 1, optInOnly: true, reportsTotals: false,
  requiresTransport: true,
  buildRequest: ({ query, limit }) => get('https://www.googleapis.com/youtube/v3/search', {
    part: 'snippet', q: query, type: 'video', order: 'relevance', maxResults: Math.min(limit, 50),
  }),
  parseReply(reply, limit) {
    const root = jsonObject(reply)
    const result = page(root.items, limit, row => {
      const key = id(obj(row.id).videoId, /^[\w-]{11}$/)
      const snippet = obj(row.snippet)
      return webHit('youtube', snippet.title, 'https://www.youtube.com/watch?v=' + key, snippet.description)
    })
    result.incompleteResults = Boolean(root.nextPageToken) && result.items.length < limit
    return result
  },
}
