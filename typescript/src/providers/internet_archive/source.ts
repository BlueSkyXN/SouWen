import { type SearchProviderDeclaration, jsonObject, requireRecord } from '../provider.js'
import { first, get, hit, id, page, str, strings, year } from '../records.js'

const fields = ['identifier', 'title', 'creator', 'date', 'year', 'language', 'subject', 'collection',
  'description', 'rights', 'licenseurl', 'access-restricted', 'loans__status', 'lending___', 'mediatype', 'publisher']

export const internetArchiveProvider: SearchProviderDeclaration = {
  id: 'internet_archive', domains: ['book'], defaultPriority: 3, optInOnly: false, reportsTotals: true,
  buildRequest({ query, limit }) {
    const spec = get('https://archive.org/advancedsearch.php', {
      q: 'mediatype:texts AND (' + query + ')', rows: limit, page: 1, output: 'json',
    })
    const url = new URL(spec.url)
    for (const field of fields) url.searchParams.append('fl[]', field)
    return { ...spec, url: url.href }
  },
  parseReply(reply, limit) {
    const body = requireRecord(jsonObject(reply).response)
    return page(body.docs, limit, row => {
      const key = id(row.identifier, /^[^/\\\x00-\x1f\x7f]+$/)
      const restricted = /^(?:1|true|yes)$/i.test(String(row['access-restricted']))
      const openAccess = restricted || row.loans__status || row.lending___ ? false :
        /creativecommons\.org\/(?:publicdomain|licenses)\//i.test(str(row.licenseurl)) ? true : null
      return hit('internet_archive', key, {
        scheme: 'source_record_id', title: row.title, url: 'https://archive.org/details/' + encodeURIComponent(key),
        authors: strings(row.creator), snippet: str(row.description), year: year(row.year) ?? str(row.date).slice(0, 4),
        metadata: { resourceType: 'book', openAccess, language: first(row.language) || null, publisher: first(row.publisher) || null },
      })
    }, (body.numFoundExact ?? true) === true ? body.numFound : null)
  },
}
