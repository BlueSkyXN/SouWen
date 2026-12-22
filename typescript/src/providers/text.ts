import { InvalidUpstreamError } from './provider.js'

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
