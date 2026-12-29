import type { SearchProviderDeclaration } from '../provider.js'
import { digits, get, hit, id, invalid, page } from '../records.js'
import { publicationDate } from '../text.js'
import { xml, type Element } from '../xml.js'

const base = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/'
const months = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ')

function published(node?: Element) {
  if (!node) return null
  const y = node.value('Year')
  const m = node.value('Month')
  const month = String(digits(m) ?? months.indexOf(m.slice(0, 3)) + 1).padStart(2, '0')
  const day = node.value('Day').padStart(2, '0')
  return publicationDate([y, month, day].join('-')) ?? publicationDate(y + '-' + month) ?? publicationDate(y)
}

export const pubmedProvider: SearchProviderDeclaration = {
  id: 'pubmed', domains: ['paper'], defaultPriority: 7, optInOnly: true, reportsTotals: true,
  followUpEndpoint: base + 'efetch.fcgi',
  buildRequest: ({ query, limit }) => get(base + 'esearch.fcgi', {
    db: 'pubmed', term: query, retmax: limit, retstart: 0, retmode: 'xml',
  }, 'xml'),
  parseReply(reply, limit) {
    const search = xml(reply, 'eSearchResult', true)
    if (search.child('ERROR') || search.child('ErrorList')) invalid()
    const total = digits(search.value('Count'))
    const ids = search.child('IdList')?.all('Id').map(item => id(item.text(), /^\d+$/)) ?? []
    if (ids.length > limit || total === null || total < ids.length || (!ids.length && total)) invalid()
    if (!ids.length) return { items: [], total, totalRelation: null }
    return { items: [], total, totalRelation: null, followUp: {
      ...get(base + 'efetch.fcgi', { db: 'pubmed', id: ids.join(','), retmode: 'xml', rettype: 'abstract' }, 'xml'),
      parse(response) {
        const articles = xml(response, 'PubmedArticleSet', true).all('PubmedArticle')
        if (!articles.length) invalid()
        const result = page(articles, limit, record => {
          const citation = record.child('MedlineCitation') ?? invalid()
          const article = citation.child('Article') ?? invalid()
          const key = citation.value('PMID')
          if (!ids.includes(key)) invalid()
          const journal = article.child('Journal')
          const item = hit('pubmed', key, {
            title: article.value('ArticleTitle'), scheme: 'pmid', url: 'https://pubmed.ncbi.nlm.nih.gov/' + key + '/',
            snippet: article.child('Abstract')?.all('AbstractText').map(t =>
              (t.attrs.Label ? t.attrs.Label + ': ' : '') + t.text()).join(' '),
            authors: article.child('AuthorList')?.all('Author').map(a =>
              [a.value('ForeName'), a.value('LastName')].filter(Boolean).join(' ')),
            doi: record.child('PubmedData')?.child('ArticleIdList')?.all('ArticleId')
              .find(a => a.attrs.IdType === 'doi')?.text(),
            metadata: { journal: journal?.value('Title') || null,
              publishedDate: published(journal?.child('JournalIssue')?.child('PubDate')) },
          })
          item.id = 'pmid:' + key
          return item
        }, total)
        result.incompleteResults = result.items.length < ids.length
        return result
      },
    } }
  },
}
