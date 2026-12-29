import { type SearchProviderDeclaration, jsonObject } from '../provider.js'
import { digits, get, id, invalid, names, obj, page, str, webHit } from '../records.js'

export const juejinProvider: SearchProviderDeclaration = {
  id: 'juejin', domains: ['community'], defaultPriority: 1, optInOnly: false, reportsTotals: false,
  buildRequest({ query, limit }) {
    const spec = get('https://api.juejin.cn/search_api/v1/search', {
      aid: '2608', uuid: '7259393293459605051', query, id_type: 0, cursor: 0, limit: Math.min(limit, 20),
      search_type: 0, sort_type: 0, version: 1,
    })
    spec.headers = { accept: 'application/json, text/plain, */*', 'content-type': 'application/json',
      referer: 'https://juejin.cn/', origin: 'https://juejin.cn' }
    return spec
  },
  parseReply(reply, limit) {
    const root = jsonObject(reply)
    if (root.err_no !== 0) invalid()
    const result = page(root.data, limit, row => {
      const model = obj(row.result_model)
      const article = obj(model.article_info)
      const key = id(model.article_id, /^\d+$/)
      const author = str(obj(model.author_user_info).user_name)
      const tags = names(model.tags, 'tag_name').join(', ')
      const category = str(obj(model.category).category_name)
      const likes = digits(article.digg_count) ?? 0
      const views = digits(article.view_count) ?? 0
      const snippet = [str(row.content_highlight || article.brief_content), category && '分类: ' + category,
        tags && '标签: ' + tags, author && '作者: ' + author, (likes || views) && '👍' + likes + ' 👀' + views]
      return webHit('juejin', row.title_highlight || article.title, 'https://juejin.cn/post/' + key,
        snippet.filter(Boolean).join(' | '))
    })
    result.incompleteResults = root.has_more === true && result.items.length < limit
    return result
  },
}
