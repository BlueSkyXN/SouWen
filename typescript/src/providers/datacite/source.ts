import { type SearchProviderDeclaration, jsonObject } from '../provider.js'
import { date, doi, first, hit, invalid, list, names, obj, page, str, get, year } from '../records.js'
import { languageTag, optionalText } from '../text.js'

export const dataciteProvider: SearchProviderDeclaration = {
  id: 'datacite', domains: ['paper'], defaultPriority: 4, optInOnly: true, reportsTotals: true,
  buildRequest({ query, limit }) {
    return get('https://api.datacite.org/dois', {
      query, 'page[size]': limit, 'page[number]': 1, sort: 'relevance', 'disable-facets': 'true',
    })
  },
  parseReply(reply, limit) {
    const root = jsonObject(reply)
    return page(root.data, limit, row => {
      const a = obj(row.attributes)
      const key = doi(a.doi || row.id) || invalid()
      const issued = list(a.dates).map(obj).find(d => /^(issued|published)$/i.test(str(d.dateType)))
      const abstract = list(a.descriptions).map(obj).find(d => /^abstract$/i.test(str(d.descriptionType)))
      const record = hit('datacite', key, {
        title: first(names(a.titles, 'title')), url: str(a.url) || 'https://doi.org/' + key,
        snippet: abstract?.description, authors: names(a.creators), year: year(a.publicationYear), doi: key,
        metadata: { language: languageTag(a.language), publishedDate: date(issued?.date),
          publisher: optionalText(obj(a.publisher).name ?? a.publisher),
          resourceType: optionalText(obj(a.types).resourceTypeGeneral || obj(a.types).resourceType, 64) },
      })
      const seen = new Set(record.identifiers.map(i => i.scheme + '\0' + i.value))
      for (const raw of [...list(a.identifiers), ...list(a.alternateIdentifiers)].map(obj)) {
        const scheme = str(raw.identifierType).toLowerCase() || 'other'
        const value = str(raw.identifier)
        const identity = scheme + '\0' + value
        if (/^[a-z][a-z0-9_.-]{0,31}$/.test(scheme) && value && value.length <= 512 &&
            (scheme !== 'doi' || doi(value)) && !seen.has(identity)) {
          seen.add(identity)
          record.identifiers.push({ scheme, value })
        }
      }
      return record
    }, obj(root.meta).total)
  },
}
