import type { DefaultTreeAdapterTypes as Tree } from 'parse5' with { 'resolution-mode': 'import' }
import { SouWenError } from '../errors.js'
import type { HtmlExtractor } from '../types.js'
import { publicUrl } from './target.js'

type PageText = { title: string | null, content: string }
type Article = PageText & {
  format: 'text' | 'markdown' | null
  language?: string
  author?: string
  siteName?: string
  publishedDate?: string
}
const MAX_EXTRACTED_BYTES = 4 * 1024 * 1024

function unreadable(): never {
  throw new SouWenError('invalid_upstream_response', 'Choose a page with readable public static content.')
}

// 对照 Python is_interstitial，提醒和登录提示只查标题及页首，避免误伤正文中的引用。
const notices = [
  /^(?:just a moment(?:[ .…!]|$)|checking your browser|verify (?:that )?you are (?:a )?human|are you a robot|attention required[! |]|request blocked|(?:please )?(?:complete|solve) (?:the )?captcha|robot policy|sorry, you have been blocked)/i,
  /^(?:(?:sign|log) in to continue|(?:sign in|log ?in|please log in|authentication required|verification required)(?:$|[.!| -])|(?:enable|please enable) javascript|(?:javascript is not available\.\s+)?we['’]ve detected that javascript is disabled)/i,
  /^(?:(?:微信公众平台[\s#*]+)?(?:环境异常[\s#*]+)?当前环境异常[，,\s]+完成验证|请完成安全验证|请验证您是真人|请先登录|登录后(?:可|继续)|访问受限|安全验证$|用户登录$|登录$)/,
  /^(?:page not found(?:$|[.!|])|error page$|sorry\s+something went wrong on our end|there was a problem providing the content you requested|(?:our systems have|we have) detected unusual traffic)/i,
  /^(?:click the button below to continue shopping|to continue,\s+please click the [“"]continue shopping[”"] button below)/i,
]
const blockDetail = /you (?:do not|don't) have permission|permission to access|cloudflare ray id|the requested (?:url|page) was not found|(?:complete|solve) (?:the )?captcha|captcha (?:required|challenge|verification)|verify (?:that )?you are (?:a )?human|(?:^|[\s-])(?:nginx|apache)(?:\/\d|$)/i

function explainsHeading(content: string, heading: string): boolean {
  const text = content.slice(0, 6000).replace(/\]\([^)]*\)/g, ']').toLowerCase()
  const paragraphs = new Set(text.split(/\r?\n/).map((line) => line.trim()).filter((line) => line.length >= 80))
  const term = /^\d/.test(heading) ? heading.split(' ')[0]! : heading.toLowerCase()
  return paragraphs.size >= 2 && [...paragraphs].some((line) => line.includes(term))
}

function checkPage(content: string, title: string | null, normalizedPlainText = false): void {
  const trimmed = content.trim()
  // 详细纯文本已按分页规则去掉首尾空白。再次 trim 会把仅含 U+FEFF 的正文判空。
  const empty = normalizedPlainText ? content.length === 0 : trimmed.length === 0
  if (empty || /^show more posts from @?[\w.]{1,30}$/i.test(trimmed)) unreadable()
  for (const value of [title, content]) {
    const head = value?.slice(0, 600).replace(/^[\s#*]+/, '').trim()
    if (!head) continue
    if (notices.some((notice) => notice.test(head))) unreadable()
    const match = /^(?:403 forbidden|404 not found|access denied|captcha)\b/i.exec(head)
    if (!match) continue
    const suffix = head.slice(match[0].length).split('\n')[0]!.replace(/^[ #*.:!–—-]+|[ #*.:!–—-]+$/g, '')
    if (trimmed.length < 200 || suffix.startsWith('|') || blockDetail.test(head)
      || blockDetail.test(content.slice(0, 600)) || (!suffix && !explainsHeading(content, match[0]))) unreadable()
  }
}

const skip = new Set([
  'script', 'style', 'noscript', 'template', 'svg', 'canvas', 'iframe', 'object', 'embed',
  'nav', 'footer', 'aside', 'button', 'select', 'textarea',
])
const block = new Set([
  'article', 'main', 'section', 'div', 'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'br',
  'blockquote', 'li', 'ul', 'ol', 'pre', 'tr', 'dt', 'dd',
])

function attribute(node: Tree.Element, name: string): string | undefined {
  return node.attrs.find((attr) => attr.name === name)?.value
}

function hidden(node: Tree.Element): boolean {
  return skip.has(node.tagName) || attribute(node, 'hidden') !== undefined
    || attribute(node, 'aria-hidden') === 'true' || attribute(node, 'role') === 'navigation'
    || /(?:display\s*:\s*none|visibility\s*:\s*hidden)/i.test(attribute(node, 'style') ?? '')
}

function safeLink(value: string | undefined, base: URL): string | null {
  if (!value || value.startsWith('#')) return null
  try {
    return publicUrl(value, base).href.replaceAll('(', '%28').replaceAll(')', '%29')
  } catch {
    return null
  }
}

function render(root: Tree.Element, url: URL): string {
  const parts: string[] = []
  let length = 0
  function append(text: string): void {
    length += Buffer.byteLength(text)
    if (length > MAX_EXTRACTED_BYTES) throw new SouWenError('payload_too_large', 'Extracted page is too large.')
    parts.push(text)
  }
  function visit(node: Tree.ChildNode): void {
    if ('value' in node) return append(node.value.replace(/\s+/g, ' '))
    if (!('tagName' in node) || hidden(node) || node.tagName === 'form') return
    const tag = node.tagName
    if (block.has(tag)) append('\n')
    if (tag === 'li') append('- ')
    const link = tag === 'a' ? safeLink(attribute(node, 'href'), url) : null
    if (link) append('[')
    for (const child of node.childNodes) visit(child)
    if (link) append('](' + link + ')')
    if (block.has(tag)) append('\n')
    if (tag === 'td' || tag === 'th') append(' ')
  }
  visit(root)
  return parts.join('').split('\n').map((line) => line.trim().replace(/ +/g, ' ')).filter(Boolean).join('\n')
}

function checkHtmlContent({ content, title }: PageText): void {
  if (/^(?:loading[.… ]*|正在加载[.… ]*|please wait[.… ]*|you need to enable javascript.*)$/i.test(content.trim())) unreadable()
  checkPage(content, title)
}

/** 只复制约定字段，宿主异常、属性访问错误及其详细信息均不向调用方透传。 */
async function enhance(
  extractor: HtmlExtractor,
  input: Parameters<HtmlExtractor>[0],
  fallback: PageText,
): Promise<PageText> {
  let page: PageText
  try {
    const result = await extractor(input)
    if (input.signal.aborted || result === null) return fallback
    if (typeof result !== 'object' || Array.isArray(result)) unreadable()
    const { title = fallback.title, content } = result
    if ((title !== null && typeof title !== 'string') || typeof content !== 'string') unreadable()
    page = { title, content }
  } catch {
    throw new SouWenError('invalid_upstream_response', 'The HTML extractor did not return usable text.')
  }
  if (Buffer.byteLength(page.title ?? '') + Buffer.byteLength(page.content) > MAX_EXTRACTED_BYTES) {
    throw new SouWenError('payload_too_large', 'Extracted page is too large.')
  }
  if (/[\x00-\x08\x0b\x0e-\x1f]/.test(page.title ?? '') || /[\x00-\x08\x0b\x0e-\x1f]/.test(page.content)) unreadable()
  checkHtmlContent(page)
  return page
}

export async function extract(
  { text, html, url }: { text: string, html: boolean, url: URL },
  signal: AbortSignal,
  checkTime: () => void,
  htmlExtractor?: HtmlExtractor,
  normalizedPlainText = false,
): Promise<Article> {
  if (!html) {
    checkPage(text, null, normalizedPlainText)
    return { title: null, content: text, format: 'text' }
  }
  const { parse, defaultTreeAdapter } = await import('parse5')
  checkTime()
  // 4 MiB 也能容纳大量短标签；在建树期间限制资源，避免解析完成后才发现嵌套过深。
  let depth = 0
  let elements = 0
  const document = parse(text, {
    treeAdapter: {
      ...defaultTreeAdapter,
      createElement(tagName, namespace, attrs) {
        if (++elements > 100_000) throw new SouWenError('payload_too_large', 'Too many HTML elements.')
        return defaultTreeAdapter.createElement(tagName, namespace, attrs)
      },
      onItemPush() { if (++depth > 256) unreadable() },
      onItemPop() { depth-- },
    },
  })
  const parts = new Map<string, Tree.Element>()
  const metadata: Pick<Article, 'author' | 'siteName' | 'publishedDate' | 'language'> = {}
  function find(node: Tree.ChildNode, depth: number): void {
    if (!('tagName' in node) || hidden(node)) return
    if (depth > 256) unreadable()
    if (node.tagName === 'input' && attribute(node, 'type')?.toLowerCase() === 'password') unreadable()
    if (node.tagName === 'html') metadata.language = attribute(node, 'lang')?.trim().slice(0, 35) || undefined
    if (node.tagName === 'meta') {
      const key = (attribute(node, 'property') || attribute(node, 'name'))?.toLowerCase()
      const value = attribute(node, 'content')?.trim().slice(0, 512) || undefined
      if (key === 'author') metadata.author ??= value
      if (key === 'og:site_name') metadata.siteName ??= value
      if (key === 'article:published_time') metadata.publishedDate ??= value
    }
    if (!parts.has(node.tagName)) parts.set(node.tagName, node)
    for (const child of node.childNodes) find(child, depth + 1)
  }
  for (const child of document.childNodes) find(child, 0)
  const heading = parts.get('title') ?? parts.get('h1')
  const title = (heading && render(heading, url)) || null
  const root = parts.get('article') ?? parts.get('main') ?? parts.get('body')
  if (!root) unreadable()
  const fallback = { title, content: render(root, url) }
  checkHtmlContent(fallback)
  if (!htmlExtractor) return { ...fallback, ...metadata, format: 'markdown' }
  checkTime()
  const page = await enhance(htmlExtractor, { html: text, url: url.href, signal }, fallback)
  return { ...page, ...metadata, format: page === fallback ? 'markdown' : null }
}
