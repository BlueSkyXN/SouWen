// 类型消费者（import 条件）：验证 ESM 声明分支可解析。
// `SouWen` 既是可 new 的构造函数，也是实例类型别名。
import { SouWen, SouWenError, createFetchTransport } from 'souwen'
import type { DetailedFetchResult, DetailedSearchInput, DetailedSearchResult, SourceId } from 'souwen'
import type { ApiFetch, ApiReply, ApiTransport, ExtractedArticle, HtmlExtractor, SearchInput, SearchResult } from 'souwen'
import { createProxyTransport, createImpitTransport, createImpersTransport, createHtmlExtractor } from 'souwen/optional'

async function checkOptional(proxyUrl: string): Promise<void> {
  const proxy = await createProxyTransport(proxyUrl)
  const transports: ApiTransport[] = [proxy.apiTransport, await createImpitTransport(), await createImpersTransport()]
  const extractor: HtmlExtractor = await createHtmlExtractor('readability')
  new SouWen({ apiTransport: transports[0], htmlExtractor: extractor })
  await proxy.close()
}

const fetcher: ApiFetch = async (url, init) => fetch(url, init)
const article: ExtractedArticle = { content: 'Synthetic summary' }
const htmlExtractor: HtmlExtractor = async ({ signal }) => signal.aborted ? null : article
let client: SouWen = new SouWen({
  fetchDnsServers: ['2001:db8::53'] as const,
  timeoutMs: 8000, apiTransport: createFetchTransport(fetcher), htmlExtractor,
})

const transport: ApiTransport = async (request) => {
  const probe: SourceId = request.provider
  const bounded: number = request.maxBytes
  void probe
  void bounded
  const reply: ApiReply = {
    status: 200,
    headers: { 'content-type': 'application/json' },
    body: new Uint8Array(0),
  }
  return reply
}

client = new SouWen({ apiTransport: transport })

const input: SearchInput = {
  domain: 'paper',
  query: 'retrieval augmented generation',
  providers: ['crossref'],
  limit: 5,
}
const result: Promise<SearchResult> = client.search(input)
const details: DetailedSearchInput = { ...input, detailed: true }
const searchDetails: Promise<DetailedSearchResult> = client.search(details)
const pageDetails: Promise<DetailedFetchResult> = client.fetch({ url: 'https://example.org/', detailed: true })
void searchDetails
void pageDetails

function checkError(error: unknown): string {
  if (error instanceof SouWenError) {
    const source: SourceId | undefined = error.provider
    return `${error.code}:${source ?? error.fetchProvider}:${error.failures.length}`
  }
  return 'unknown'
}

void result
void checkError(new SouWenError('rate_limited', 'unused', { fetchProvider: 'builtin-fetch', retryAfterSeconds: 1 }))
void checkError(new SouWenError('invalid_request', 'unused'))
console.log('consumer.mts type-checked')
