// 类型消费者（require 条件）：验证 CJS 声明分支可解析、类型可用。
import { SouWen, SouWenError, createFetchTransport } from 'souwen'
import type { ApiFetch, ApiTransport, HtmlExtractor, SearchResult, SouWenOptions, SourceId } from 'souwen'
import * as optional from 'souwen/optional'
import type { DetailedFetchResult, DetailedSearchResult, SearchHit } from 'souwen'

optional satisfies {
  createProxyTransport(url: string): Promise<{ apiTransport: ApiTransport, close(): Promise<void> }>
  createImpitTransport(): Promise<ApiTransport>
  createImpersTransport(): Promise<ApiTransport>
  createHtmlExtractor(name: 'defuddle' | 'readability' | 'trafilatura'): Promise<HtmlExtractor>
}

const fetcher: ApiFetch = fetch
const htmlExtractor: HtmlExtractor = ({ html, url, signal }) =>
  signal.aborted || !html ? null : { title: url, content: 'Synthetic text' }
const options: SouWenOptions = {
  fetchDnsServers: ['192.0.2.53'] as const,
  timeoutMs: 8000,
  providerTimeoutMs: 4000,
  apiTransport: createFetchTransport(fetcher),
  htmlExtractor,
}
const client: SouWen = new SouWen(options)

const sourceIds: readonly SourceId[] = client.capabilities.search
const hostInput = {
  domain: 'paper',
  query: 'retrieval augmented generation',
  providers: ['crossref'],
  limit: 5,
  requestId: 'host-only',
} as const
const pending: Promise<SearchResult> = client.search(hostInput)

async function checkTypes(): Promise<void> {
  const full: DetailedSearchResult = await client.search({ query: 'sample', providers: ['openalex'], detailed: true })
  const hit: SearchHit | undefined = full.items[0]
  const page: DetailedFetchResult = await client.fetch({ url: 'https://example.org/', detailed: true })
  console.log(hit?.metadata.citationCount, full.stats.unique, page.meta.quality)
  const result = await pending
  const first = result.items[0]
  if (first !== undefined) {
    const rank: number = first.rank
    const year: number | null = first.year
    const sources: SourceId[] = first.sources
    console.log(rank, year, sources.length)
  }
  if (result.meta.partial) {
    const failures = result.meta.failed
    for (const failure of failures) {
      console.log(failure.provider, failure.code)
    }
  }
}

function checkErrorNarrowing(error: unknown): string {
  if (error instanceof SouWenError) {
    const searchProvider: SourceId | undefined = error.provider
    if (error.fetchProvider === 'builtin-fetch') return 'fetch'
    void searchProvider
    const code = error.code
    const retryAfter = error.retryAfterSeconds
    return `${code}:${retryAfter === undefined ? 'none' : Math.ceil(retryAfter)}`
  }
  return 'unknown'
}

void checkTypes()
void checkErrorNarrowing(new SouWenError('cancelled', 'unused'))
console.log('consumer.ts type-checked')
