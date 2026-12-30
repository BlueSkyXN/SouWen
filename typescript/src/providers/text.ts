import { InvalidUpstreamError } from './provider.js'

/** 只读解析器链接的路径。由调用方区分输入错误与上游响应错误。 */
export function doiFromLink(value: string): string | undefined {
  const link = /^https?:\/\/(?:dx\.)?doi\.org\/([^?#]*)/i.exec(value)
  return link ? decodeURIComponent(link[1]!) : undefined
}

/** 校验已解码的单个查询编号。裸 DOI 中的百分号按字面保留。 */
export function validDoiQuery(value: string): boolean {
  return /^10\.[0-9]{4,9}\/[^\s\\\x00-\x1f\x7f]+$/.test(value)
    && Array.from(value).length <= 500 && !value.split('/').some(s => !s || s === '.' || s === '..')
}

/** 从裸编号生成链接。字面百分号必须在问号和井号之前转义。 */
export function doiUrl(doi: string): string {
  return 'https://doi.org/' + doi.replaceAll('%', '%25').replaceAll('?', '%3F').replaceAll('#', '%23')
}

/** 可选元数据不覆盖正文，也不将原始响应对象传给调用方。 */
export function optionalText(value: unknown, limit = 256): string | null {
  return typeof value === 'string' ? truncate(value.trim(), limit) || null : null
}

export function languageTag(value: unknown): string | null {
  if (typeof value !== 'string' || value.length > 70) return null
  const length = Array.from(value).length
  return length >= 2 && length <= 35 ? value : null
}

/** 只为校验补齐月和日，对外返回上游提供的精度。 */
export function publicationDate(value: unknown): string | null {
  if (typeof value !== 'string' || !/^\d{4}(-\d{2}){0,2}$/.test(value) || value.startsWith('0000')) return null
  const full = (value + '-01-01').slice(0, 10)
  return !Number.isNaN(Date.parse(full)) && new Date(full).toISOString().startsWith(full) ? value : null
}

/** 只遍历截断范围，避免为长描述构造完整的码点数组。 */
export function truncate(value: string, max: number): string {
  if (value.length <= max) return value
  let offset = 0
  for (const char of value) {
    if (max-- === 0) break
    offset += char.length
  }
  return value.slice(0, offset)
}

/** 从标签名后单向扫描，属性引号中的 > 不结束标签。 */
function tagEnd(text: string, offset: number): number {
  let quote = ''
  for (let i = offset; i < text.length; i++) {
    const char = text[i]!
    if (quote) {
      if (char === quote) quote = ''
    } else if (char === '"' || char === "'") quote = char
    else if (char === '>') return i + 1
    else if (char === '<') return i
  }
  return text.length
}

// 只找完整的标签，不把 p<0.05、x < y 和历史 DOI 中的 <数字:...> 当成标记。
function* markup(text: string) {
  const tags = /<!--|<[!?]|<(\/?)([a-z][\w:.-]*)(?=[\s/>])/gi
  let tag: RegExpExecArray | null
  while ((tag = tags.exec(text))) {
    const start = tag.index
    const name = tag[2]?.toLowerCase().split(':').pop()
    if (tag[0] === '<!--') {
      const close = text.indexOf('-->', tags.lastIndex)
      tags.lastIndex = close === -1 ? text.length : close + 3
    } else {
      const attributes = tags.lastIndex
      tags.lastIndex = tagEnd(text, attributes)
      if (text[tags.lastIndex - 1] !== '>') continue
      // 两个变量之间的 <b and c> 也可能来自 a<b and c>d 这样的比较式。
      if (
        tag[2]?.length === 1 &&
        /[a-z0-9]/i.test(text[start - 1] ?? '') &&
        /[a-z0-9]/i.test(text[tags.lastIndex] ?? '')
      ) {
        const rest = text.slice(attributes, tags.lastIndex - 1).trim()
        if (/^(?:and|or)\s+[a-z0-9]+$/i.test(rest)) continue
      }
      if (!tag[1] && (name === 'script' || name === 'style')) {
        // 脚本和样式里可能包含任意比较表达式，直接跳到结束标签。
        const closing = name === 'script'
          ? /<\/(?:[\w.-]+:)?script(?=[\s/>])/gi
          : /<\/(?:[\w.-]+:)?style(?=[\s/>])/gi
        closing.lastIndex = tags.lastIndex
        tags.lastIndex = closing.test(text) ? tagEnd(text, closing.lastIndex) : text.length
      }
    }
    yield { start, end: tags.lastIndex, name }
  }
}

export function hasMarkup(value: string): boolean {
  return value.includes('<') && !markup(value).next().done
}

/** 将上游的 JATS/HTML 片段投影为文本。调用方仍应使用文本节点渲染。 */
export function plainText(value: string): string {
  const text = value.replaceAll('&lt;', '<').replaceAll('&gt;', '>').replaceAll('&amp;', '&')
  if (!text.includes('<')) return text.trim()
  const chunks: string[] = []
  let cursor = 0
  for (const { start, end, name } of markup(text)) {
    chunks.push(text.slice(cursor, start))
    if (name === 'br' || name === 'p' || name === 'div') chunks.push(' ')
    cursor = end
  }
  if (!cursor) return text.trim()
  chunks.push(text.slice(cursor))
  const result = chunks.join('').trim()
  // 移除标签后，相邻片段也可能拼出新标签。
  if (hasMarkup(result)) throw new InvalidUpstreamError('ambiguous markup in upstream text')
  return result
}
