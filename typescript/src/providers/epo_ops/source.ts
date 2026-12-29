import type { SearchProviderDeclaration } from '../provider.js'
import { date, digits, get, hit, id, invalid, page } from '../records.js'
import { xml, type Element } from '../xml.js'

function descendants(node: Element, name: string): Element[] {
  return node.children.flatMap(child => child.name === name ? [child] : descendants(child, name))
}

function preferred(doc: Element, name: string) {
  const nodes = descendants(doc, name)
  return (nodes.find(node => node.attrs.lang === 'en') ?? nodes[0])?.text()
}

export const epoOpsProvider: SearchProviderDeclaration = {
  id: 'epo_ops', domains: ['patent'], defaultPriority: 1, optInOnly: true, reportsTotals: false,
  requiresTransport: true,
  buildRequest: ({ query, limit }) => ({
    ...get('https://ops.epo.org/3.2/rest-services/published-data/search', { q: query, Range: '1-' + limit }, 'xml'),
    headers: { accept: 'application/xml' },
  }),
  parseReply(reply, limit) {
    const root = xml(reply, 'world-patent-data')
    const search = descendants(root, 'biblio-search')[0] ?? invalid()
    const total = digits(search.attrs['total-result-count']) ?? invalid()
    const docs = descendants(search, 'exchange-document')
    if (!docs.length && total) invalid()
    return page(docs, limit, doc => {
      const key = id(['country', 'doc-number', 'kind'].map(name => doc.attrs[name] ?? '').join(''), /^[A-Z]{2}\d+[A-Z0-9]*$/)
      const publication = descendants(doc, 'publication-reference')[0]
      const raw = publication && descendants(publication, 'date')[0]?.text()
      return hit('epo_ops', key, {
        title: preferred(doc, 'invention-title'), snippet: preferred(doc, 'abstract'),
        url: 'https://worldwide.espacenet.com/patent/search?q=' + key,
        metadata: { resourceType: 'patent', publishedDate: date(raw?.replace(/^(\d{4})(\d{2})(\d{2})$/, '$1-$2-$3')) },
      })
    }, total)
  },
}
