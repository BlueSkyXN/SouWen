import {
  InvalidUpstreamError,
  jsonObject,
  reportedCount,
  requireRecord,
  type ProviderItem,
  type SearchProviderDeclaration,
} from '../provider.js'
import { plainText, truncate } from '../text.js'

const ORIGIN = 'https://datatracker.ietf.org'
const DRAFT = /^draft-[a-z0-9][a-z0-9._-]{0,235}$/

function project(row: unknown, index: number): ProviderItem {
  const { name, title, type, rev, abstract } = requireRecord(row)
  if (typeof name !== 'string' || typeof title !== 'string') {
    throw new InvalidUpstreamError('invalid IETF document')
  }
  // 只从校验后的名称和修订号构造链接，忽略响应内的外部 URL。
  let url: string
  if (type === '/api/v1/name/doctypename/rfc/' && /^rfc[0-9]{1,6}$/.test(name)) {
    url = `https://www.rfc-editor.org/rfc/${name}.txt`
  } else if (type === '/api/v1/name/doctypename/draft/' && DRAFT.test(name)) {
    url = typeof rev === 'string' && /^[0-9]{2,3}$/.test(rev)
      ? `https://www.ietf.org/archive/id/${name}-${rev}.txt`
      : `${ORIGIN}/doc/${name}/`
  } else {
    throw new InvalidUpstreamError('invalid IETF identifier')
  }
  const text = plainText(title)
  if (!text) throw new InvalidUpstreamError('missing IETF title')
  return {
    id: `ietf:${name}`,
    title: truncate(`${name} · ${text}`, 2048),
    url,
    snippet: typeof abstract === 'string' ? truncate(plainText(abstract), 2000) : '',
    rank: index + 1,
    provider: 'ietf',
    identifiers: [{ scheme: 'ietf', value: name }],
    authors: [],
    year: null,
    metadata: { resourceType: name.startsWith('rfc') ? 'rfc' : 'internet-draft', openAccess: true },
  }
}

export const ietfProvider: SearchProviderDeclaration = {
  id: 'ietf',
  searchMatches: ['rfc'],
  domains: ['paper'],
  defaultPriority: 3,
  optInOnly: true,
  reportsTotals: true,
  buildRequest({ query, limit }) {
    const params = new URLSearchParams({ format: 'json', limit: String(limit), type__slug__in: 'draft,rfc' })
    const rfc = /^rfc[ -]?([0-9]{1,6})$/i.exec(query)
    if (rfc) params.set('name', `rfc${Number(rfc[1])}`)
    else if (DRAFT.test(query.toLowerCase())) params.set('name', query.toLowerCase())
    else params.set('title__icontains', query)
    return { url: `${ORIGIN}/api/v1/doc/document/?${params}`, headers: {}, mediaType: 'json' }
  },
  parseReply(reply, limit) {
    const { objects, meta = {} } = jsonObject(reply)
    const total = reportedCount(requireRecord(meta).total_count)
    if (!Array.isArray(objects) || objects.length > limit || (total !== null && total < objects.length)) {
      throw new InvalidUpstreamError('invalid IETF response')
    }
    return { items: objects.map(project), total, totalRelation: null }
  },
}
