// 仅供手动 CI 使用。在独立消费项目内从已验收的安装包调用，不接受任意 URL 或检索词。
import { appendFileSync, readFileSync, writeFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

export async function probe(client, samples) {
  const rows = []
  async function run(name, check) {
    const start = performance.now()
    try {
      const ok = await check()
      rows.push({ name, outcome: ok ? 'PASS' : 'FAIL', reason: ok ? 'ok' : 'incomplete_result' })
    } catch (err) {
      // 只记录公共错误分类，绝不输出网络异常原文或响应正文。
      const reason = ['rate_limited', 'deadline_exceeded', 'provider_unavailable', 'policy_blocked',
        'invalid_upstream_response', 'unsupported_media_type', 'payload_too_large'].includes(err?.code)
        ? err.code : 'request_failed'
      rows.push({ name, outcome: 'FAIL', reason })
    }
    rows.at(-1).ms = Math.round(performance.now() - start)
  }
  for (const id of client.capabilities.search) {
    await run(id, async () => {
      const { domain, probes } = samples.sources[id]
      const query = (probes ?? samples.domains[domain])[0]
      const result = await client.search({ domain, query, providers: [id], limit: samples.search_page_limit })
      return result.meta.succeeded.includes(id) && !result.meta.partial &&
        result.items.filter(item => item.title?.trim() && item.sources.includes(id)).length >= samples.min_valid_results
    })
  }
  for (const id of client.capabilities.fetch) {
    await run(id, async () => {
      const url = samples.fetch_source_probes[id][0]
      const page = await client.fetch({ url, provider: id, maxChars: 2000 })
      return page.sources.includes(id) && page.content.trim().length >= samples.min_fetch_chars
    })
  }
  return rows
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (process.argv.length !== 3 || process.argv[2] !== '--live') throw new Error('Pass --live to run public probes.')
  const { SouWen } = await import('souwen')
  const samples = JSON.parse(readFileSync('queries.json', 'utf8'))
  const client = new SouWen({ allowPublicFetch: true, additionalReaders: ['arxiv_fulltext', 'jina_reader', 'wayback'] })
  const rows = await probe(client, samples)
  const report = { sha: process.env.GITHUB_SHA, node: process.version, rows }
  writeFileSync('sdk-live.json', JSON.stringify(report, null, 2) + '\n')
  const summary = [
    '### Node SDK public source checks', '', '| Source | Result | Reason | ms |', '|---|---|---|---:|',
    ...rows.map(r => '| ' + [r.name, r.outcome, r.reason, r.ms].join(' | ') + ' |'), '',
  ].join('\n')
  console.log(summary)
  if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, summary)
  if (rows.some(row => row.outcome !== 'PASS')) process.exitCode = 1
}
