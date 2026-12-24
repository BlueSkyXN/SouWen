import { lookup, NODATA, Resolver } from 'node:dns/promises'
import { BlockList, isIP } from 'node:net'
import { SouWenError } from '../errors.js'

// 与 Python fetch_target 对齐，并对 DNS 和字面量统一排除基准测试、保留和转换地址。
const special = new BlockList()
for (const [network, prefix] of [
  ['0.0.0.0', 8], ['10.0.0.0', 8], ['100.64.0.0', 10], ['127.0.0.0', 8],
  ['169.254.0.0', 16], ['172.16.0.0', 12], ['192.0.0.0', 24], ['192.0.2.0', 24],
  ['192.31.196.0', 24], ['192.52.193.0', 24], ['192.88.99.0', 24], ['192.168.0.0', 16],
  ['192.175.48.0', 24], ['198.18.0.0', 15], ['198.51.100.0', 24], ['203.0.113.0', 24],
  ['224.0.0.0', 3],
] as const) special.addSubnet(network, prefix)

const globalIPv6 = new BlockList()
globalIPv6.addSubnet('2000::', 3, 'ipv6')
for (const [network, prefix] of [
  ['2001::', 23], ['2001:db8::', 32], ['2002::', 16], ['3fff::', 20],
] as const) special.addSubnet(network, prefix, 'ipv6')

function blocked(): never {
  throw new SouWenError('policy_blocked', 'Choose a public HTTP or HTTPS URL on its default port.')
}

function publicAddress(address: string): boolean {
  if (typeof address !== 'string' || address.includes('%')) return false
  const family = isIP(address)
  if (family === 4) return !special.check(address, 'ipv4')
  return family === 6 && globalIPv6.check(address, 'ipv6') && !special.check(address, 'ipv6')
}

function hostName(url: URL): string {
  return url.hostname.startsWith('[') ? url.hostname.slice(1, -1) : url.hostname
}

/** 在 URL 规范化之前检查原始主机和端口，避免数字主机、空用户信息等被折叠。 */
export function publicUrl(value: string, base?: URL): URL {
  if (!value || /[\u0000-\u0020\u007f\\]/.test(value)) blocked()
  const absolute = /^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(value)
  const authority = /^(?:https?:)?\/\/([^/?#]+)/i.exec(value)?.[1]
  if ((!base || absolute) && !authority) blocked()
  if (authority && /[%@]|:$/.test(authority)) blocked()
  let url: URL
  try {
    url = new URL(value, base)
  } catch {
    return blocked()
  }
  if (!['https:', 'http:'].includes(url.protocol) || url.port || url.username || url.password) blocked()
  const explicitPort = authority?.match(/:(\d+)$/)?.[1]
  if (explicitPort && explicitPort !== (url.protocol === 'https:' ? '443' : '80')) blocked()
  const host = hostName(url)
  if (isIP(host)) {
    if (!publicAddress(host)) blocked()
    if (isIP(host) === 4 && authority && authority.split(':')[0] !== host) blocked()
  } else {
    if (host.length > 253 || !host.includes('.') || /(?:^|\.)(?:localhost[46]?|localdomain|local|internal|home\.arpa|onion)$/i.test(host)) blocked()
    if (!host.split('.').every((label) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(label))) blocked()
  }
  url.hash = ''
  return url
}

// 没有某一地址族的记录是正常情况。查询失败时不能只校验另一半结果。
function noData(error: NodeJS.ErrnoException): string[] {
  if (error.code === NODATA) return []
  throw error
}

async function queryAddresses(host: string, servers: readonly string[], signal: AbortSignal) {
  // 每跳独立解析。取消一次读取不会中断其他请求，也不修改进程的默认 DNS。
  const resolver = new Resolver()
  resolver.setServers(servers)
  const cancel = () => resolver.cancel()
  signal.addEventListener('abort', cancel, { once: true })
  try {
    const [v4, v6] = await Promise.all([
      resolver.resolve4(host).catch(noData),
      resolver.resolve6(host).catch(noData),
    ])
    return [
      ...v4.map(address => ({ address, family: 4 })),
      ...v6.map(address => ({ address, family: 6 })),
    ]
  } finally {
    signal.removeEventListener('abort', cancel)
    if (!signal.aborted) resolver.cancel()
  }
}

export async function resolveTarget(
  url: URL, signal: AbortSignal, dnsServers?: readonly string[],
): Promise<{ host: string, address: string }> {
  const host = hostName(url)
  if (isIP(host)) return { host, address: host }
  const answers = dnsServers
    ? await queryAddresses(host, dnsServers, signal)
    : await lookup(host, { all: true, verbatim: true })
  if (!answers.length) throw new SouWenError('provider_unavailable', 'No address for this site.')
  for (const answer of answers) {
    if (!publicAddress(answer.address) || isIP(answer.address) !== answer.family) {
      const hint = !dnsServers && typeof answer.address === 'string' && /^198\.(?:18|19)\./.test(answer.address)
        ? 'DNS returned a benchmark address. For Fake-IP networks, configure fetchDnsServers with a trusted resolver that returns public addresses.'
        : 'Check that every A and AAAA record from the DNS server is a valid public address.'
      throw new SouWenError('policy_blocked', hint)
    }
  }
  const selected = answers.find((answer) => answer.family === 4) ?? answers[0]!
  return { host, address: selected.address }
}
