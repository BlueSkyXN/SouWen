import { type SearchProviderDeclaration, jsonObject } from '../provider.js'
import { digits, get, link, page, strings, webHit } from '../records.js'

const terms = new Map(Object.entries({
  装饰器: 'decorator', 组合式: 'composition', 索引: 'index', 优化: 'optimization', 原理: 'internals',
  实现: 'implementation', 实战: 'example', 示例: 'example', 入门: 'beginner', 用法: 'usage', 配置: 'configuration',
  教程: 'tutorial', 依赖注入: 'dependency injection', 泛型: 'generics', 并发: 'concurrency', 线程池: 'thread pool',
  异步: 'async', 协程: 'coroutine', 容器: 'container', 网络: 'networking', 连接池: 'connection pool',
  分布式锁: 'distributed lock', 内存泄漏: 'memory leak', 超时: 'timeout', 报错: 'error', 异常: 'exception',
  缓存: 'cache', 事务: 'transaction', 性能: 'performance', 死锁: 'deadlock',
}))

function english(query: string): string {
  if (!/[a-z]/i.test(query) || /["'\[\]:\x60]/.test(query)) return query
  const parts = query.split(/([\u3400-\u9fff]+)/)
  if (parts.length < 2 || parts.some((part, i) => i % 2 && !terms.has(part))) return query
  return parts.map((part, i) => i % 2 ? terms.get(part) : part.trim()).filter(Boolean).join(' ')
}

export const stackoverflowProvider: SearchProviderDeclaration = {
  id: 'stackoverflow', domains: ['code'], defaultPriority: 1, optInOnly: true, reportsTotals: false,
  buildRequest: ({ query, limit }) => get('https://api.stackexchange.com/2.3/search/advanced', {
    q: english(query), site: 'stackoverflow', pagesize: limit, sort: 'relevance', order: 'desc', filter: 'default',
  }),
  parseReply(reply, limit) {
    const root = jsonObject(reply)
    const result = page(root.items, limit, row => {
      const tags = strings(row.tags).join(', ')
      const score = typeof row.score === 'number' ? row.score : 0
      const snippet = (tags ? '[' + tags + '] ' : '') + 'score=' + score + ', answers=' +
        (digits(row.answer_count) ?? 0) + (row.is_answered ? ' ✓' : ' ·')
      return webHit('stackoverflow', row.title, link(row.link, ['stackoverflow.com', 'www.stackoverflow.com']), snippet)
    })
    result.backoffSeconds = digits(root.backoff) ?? undefined
    return result
  },
}
