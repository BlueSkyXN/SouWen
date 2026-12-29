import type { DefaultTreeAdapterTypes as Tree } from 'parse5' with { 'resolution-mode': 'import' }
import type { ApiReply, SourceId } from '../types.js'
import { parseHtml } from '../html.js'
import { decode, get, invalid, webHit } from './records.js'
import { InvalidUpstreamError, type ProviderItem, type SearchProviderDeclaration } from './provider.js'

type Node = Tree.Document | Tree.Element
export type Card = Tree.Element
export const attr = (el: Card | undefined, name: string) => el?.attrs.find(a => a.name === name)?.value ?? ''
const skipped = new Set(['script', 'style', 'noscript', 'svg', 'template'])

function* walk(node: Node, depth = 0): Generator<Tree.ChildNode> {
  if (depth > 128) invalid()
  for (const child of node.childNodes) {
    if ('tagName' in child && skipped.has(child.tagName)) continue
    yield child
    if ('tagName' in child) yield* walk(child, depth + 1)
  }
}

export function text(node?: Node): string {
  if (!node) return ''
  const parts: string[] = []
  for (const child of walk(node)) if ('value' in child) parts.push(child.value)
  return parts.join('').replace(/\s+/g, ' ').trim()
}

// 选择器只支持来源内固定的 tag.class，属性和父子关系由各自适配器检查。
function* select(node: Node, selector: string) {
  const [tag, ...classes] = selector.split('.')
  for (const el of walk(node)) {
    if (!('tagName' in el) || (tag && tag !== el.tagName)) continue
    const tokens = attr(el, 'class').split(/\s+/)
    if (classes.every(c => tokens.includes(c))) yield el
  }
}

export function find(node: Node | undefined, selector: string): Card | undefined {
  return node && select(node, selector).next().value || undefined
}

export async function cards(reply: ApiReply, selector: string, empty?: RegExp) {
  const doc = await parseHtml(decode(reply))
  const results = [...select(doc, selector)]
  if (!results.length && !empty?.test(text(doc))) invalid()
  return results
}

export function organic(source: SourceId, priority: number, base: string, param: string, selector: string,
  project: (card: Card) => [string, string, string], empty?: RegExp, optInOnly = false): SearchProviderDeclaration {
  return {
    id: source, domains: ['web'], defaultPriority: priority, optInOnly, reportsTotals: false,
    buildRequest: ({ query }) => get(base, { [param]: query }, 'html'),
    async parseReply(reply, limit) {
      const rows = await cards(reply, selector, empty)
      const seen = new Set<string>()
      const items: ProviderItem[] = []
      for (const card of rows) {
        if (items.length >= limit) break
        const [title, url, snippet] = project(card)
        if (!title || !URL.canParse(url) || new URL(url).hostname === new URL(base).hostname) continue
        try {
          const item = webHit(source, title, url, snippet)
          if (seen.has(item.id)) continue
          seen.add(item.id)
          items.push({ ...item, rank: items.length + 1 })
        } catch (error) {
          if (!(error instanceof InvalidUpstreamError)) throw error
        }
      }
      if (rows.length && !items.length) invalid()
      return { items, total: null, totalRelation: null }
    },
  }
}
