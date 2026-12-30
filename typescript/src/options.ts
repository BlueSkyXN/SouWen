export const FILTERS = ['language', 'yearFrom', 'yearTo', 'openAccess', 'resourceType'] as const
const inputs = {
  search: new Set(['query', 'providers', 'domain', 'match', 'limit', 'signal', 'detailed', ...FILTERS]),
  fetch: new Set(['url', 'start', 'maxChars', 'signal', 'provider', 'detailed']),
}

// 仅用于辨认跨入口参数和已知错拼，不把错误拼写自动改为有效选项。
const optionName = (key: string) => key.replace(/[_-]/g, '').toLowerCase()
const reserved = new Set([
  ...inputs.search, ...inputs.fetch, 'diagnostics', 'explain', 'cursor', 'page', 'filter', 'filters',
  'detaled', 'yearForm', 'maxChar',
].map(optionName))

export function hasInvalidOption(action: keyof typeof inputs, input: object, detailed: boolean): boolean {
  return Object.keys(input).some(key => !inputs[action].has(key) && (detailed || reserved.has(optionName(key))))
}
