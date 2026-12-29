import { type SearchProviderDeclaration, jsonObject, requireRecord } from '../provider.js'
import { date, digits, get, hit, id, list, obj, page, str } from '../records.js'
import { optionalText } from '../text.js'

export const europepmcProvider: SearchProviderDeclaration = {
  id: 'europepmc', domains: ['paper'], defaultPriority: 9, optInOnly: true, reportsTotals: true,
  buildRequest: ({ query, limit }) => get('https://www.ebi.ac.uk/europepmc/webservices/rest/search', {
    query, pageSize: limit, format: 'json', resultType: 'core', cursorMark: '*',
  }),
  parseReply(reply, limit) {
    const root = jsonObject(reply)
    return page(requireRecord(root.resultList).result, limit, row => {
      const key = id(row.id)
      const path = row.pmcid ? 'PMC/' + id(row.pmcid) : row.pmid ? 'MED/' + id(row.pmid) : id(row.source) + '/' + key
      const access = str(row.isOpenAccess).toUpperCase()
      return hit('europepmc', key, {
        title: row.title, url: 'https://europepmc.org/article/' + path, doi: row.doi || row.doiId,
        snippet: row.abstractText, year: row.pubYear,
        authors: list(obj(row.authorList).author).map(a => str(obj(a).fullName || obj(a).collectiveName || a)),
        metadata: { publishedDate: date(row.firstPublicationDate || row.electronicPublicationDate),
          citationCount: digits(row.citedByCount), journal: optionalText(row.journalTitle, 512),
          openAccess: access === 'Y' ? true : access === 'N' ? false : null },
      })
    }, root.hitCount)
  },
}
