import type { ApiReply } from '../types.js'
import { decode, invalid } from './records.js'

/** 只保留来源投影需要的元素和文本。禁止内部 DTD 和实体定义，不解析外部引用。 */
export class Element {
  readonly children: Element[] = []
  readonly parts: (Element | string)[] = []
  constructor(readonly name: string, readonly attrs: Record<string, string>) {}
  all(name: string) { return this.children.filter(child => child.name === name) }
  child(name: string) { return this.children.find(child => child.name === name) }
  value(name: string) { return this.child(name)?.text() ?? '' }
  text(): string {
    return this.parts.map(part => typeof part === 'string' ? part : part.text()).join('').trim()
  }
}

export function xml(reply: ApiReply, root: string, pubmed = false): Element {
  const stack = [new Element('', {})]
  // 延迟加载，普通 JSON 搜索和文本读取无需初始化 XML 解析器。
  const { SaxesParser } = require('saxes') as typeof import('saxes')
  const parser = new SaxesParser({ xmlns: true })
  let count = 0
  parser.on('doctype', declaration => {
    // NCBI 返回标准 PUBLIC/SYSTEM 声明。saxes 不加载它，只允许无内部子集的声明。
    if (!pubmed || declaration.includes('[') || !declaration.trim().startsWith(root + ' ')) invalid()
  })
  parser.on('opentag', tag => {
    if (++count > 60_000 || stack.length > 64) invalid()
    const node = new Element(tag.local, Object.fromEntries(Object.values(tag.attributes).map(a => [a.name, a.value])))
    stack.at(-1)!.children.push(node)
    stack.at(-1)!.parts.push(node)
    stack.push(node)
  })
  parser.on('closetag', () => { stack.pop() })
  const append = (part: string) => { stack.at(-1)!.parts.push(part) }
  parser.on('text', append)
  parser.on('cdata', append)
  try { parser.write(decode(reply)).close() } catch { invalid() }
  return stack[0]!.child(root) ?? invalid()
}
