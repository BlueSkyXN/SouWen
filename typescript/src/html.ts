import { SouWenError } from './errors.js'

export async function parseHtml(text: string, checkTime: () => void = () => {}) {
  const { parse, defaultTreeAdapter } = await import('parse5')
  checkTime()
  // 4 MiB 也能容纳大量短标签；在建树期间限制资源，避免解析完成后才发现嵌套过深。
  let depth = 0
  let elements = 0
  return parse(text, {
    treeAdapter: {
      ...defaultTreeAdapter,
      createElement(tagName, namespace, attrs) {
        if (++elements > 100_000) throw new SouWenError('payload_too_large', 'Too many HTML elements.')
        return defaultTreeAdapter.createElement(tagName, namespace, attrs)
      },
      onItemPush() { if (++depth > 256) throw new SouWenError('invalid_upstream_response', 'HTML is too deeply nested.') },
      onItemPop() { depth-- },
    },
  })
}
