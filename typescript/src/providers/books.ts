import { identifier, strings } from './records.js'

export function bookIds(scheme: 'olid' | 'source_record_id', key: string, isbn?: unknown, lccn?: unknown, oclc?: unknown) {
  const ids = [identifier(scheme, key)]
  for (const value of strings(isbn)) {
    const length = value.replaceAll('-', '').length
    if (length === 10 || length === 13) ids.push(identifier('isbn' + length, value))
  }
  for (const value of strings(lccn)) ids.push(identifier('lccn', value))
  for (const value of strings(oclc)) ids.push(identifier('oclc', value))
  return ids
}
