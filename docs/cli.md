# 使用 SouWen 命令行

3.1 起，命令行直接调用本地运行时。搜索和抓取会访问公开来源，无需启动后台服务。

## 安装

### 单文件 CLI

从 [GitHub Releases](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.4.0) 选择一个文件。单文件包含 Python 运行时、TLS 客户端和正文提取器。首次运行会解包到当前用户的缓存目录，后续启动复用同一构建的文件。使用可写、允许执行程序的本地缓存目录。

| 平台 | 文件 |
|---|---|
| macOS，Apple 芯片 | `souwen-darwin-arm64` |
| macOS，Intel | `souwen-darwin-amd64` |
| Linux，x86-64 | `souwen-linux-amd64` |
| Linux，ARM64 | `souwen-linux-arm64` |
| Windows，x86-64 | `souwen-windows-amd64.exe` |

在 macOS 或 Linux 上，把下载的文件改名为 `souwen`，运行 `chmod +x souwen` 和 `./souwen --version`。Windows 上把文件改名为 `souwen.exe`，运行 `.\souwen.exe --version`。将文件放到 PATH 中的固定目录，再安装 Skill。

Linux 构建使用 Ubuntu 22.04 和 glibc。macOS 和 Windows 构建未使用开发者证书签名，系统可能提示来源未经验证。发布页提供 `SHA256SUMS`。使用 `souwen --licenses` 可离线查看解释器和 Python 包附带的许可声明。如组织只允许安装签名应用，可选下方的 Python 方式。单文件不带 MCP、HTTP 服务、浏览器或 WARP。

### Python 包与可选服务

在仓库根目录创建 Python 3.10+ 虚拟环境并激活，然后选择一种安装方式。

| 用途 | 命令 |
|---|---|
| CLI 和 Python 基础安装 | `python -m pip install .` |
| 经常搜索普通网页，建议加入 TLS 客户端 | `python -m pip install ".[tls]"` |
| 额外的 TLS 客户端和网页正文提取 | `python -m pip install ".[tls,web]"` |
| 另需 stdio MCP | `python -m pip install ".[mcp,tls,web]"` |
| 另需 HTTP 服务和 `/mcp` | `python -m pip install ".[server,tls,web,robots,scraper]"` |

已取得 wheel 时，也可以用 `python -m pip install /path/to/souwen-3.4.0-py3-none-any.whl` 安装基础包。运行 `souwen --version` 核对版本。若 PATH 中还有同名的单文件 CLI，可在已激活的虚拟环境中执行 `python -m souwen mcp` 或 `python -m souwen serve --host 127.0.0.1 --port 8000`，直接使用该环境安装的包。详见 [MCP 接入](../README.md#接入-mcp)和 [HTTP 服务与鉴权](../README.md#http-api)。

已使用 uv 的用户也可以在 wheel 所在目录运行 `uv tool install "./souwen-3.4.0-py3-none-any.whl[tls,web]"`。
uv 会为该命令单独管理 Python 环境。将 uv 的可执行文件目录加入 PATH 后即可直接运行 `souwen`。

### 让 Agent 使用 CLI

```bash
souwen skill path
souwen skill install --dry-run
souwen skill install
```

默认安装到 `~/.agents/skills/souwen`。要安装到其他宿主，使用 `souwen skill install --dir DIR`，
其中 `DIR` 是该宿主的 skills 父目录。安装器会在目标下新建 `souwen`，检测到内容不同的已有文件时停止。
文件相同时可重复执行。CLI 和 Skill 可分别使用。

单文件和常规虚拟环境中的安装器会把当前 `souwen` 可执行文件的路径记在安装目录的 `cli-path.txt` 中，
供未继承终端 PATH 的 Agent 使用。移动可执行文件或虚拟环境后要同步更新此路径。按宿主要求重新加载 Skill。

## 找资料并核对原文

```bash
souwen sources --domain paper
souwen sources arxiv --json
souwen search "ethernet" --domain paper --limit 5 --json
souwen search "ethernet" --provider arxiv,crossref --limit 3 --stats --json
souwen search "ethernet" --domain news --limit 3
souwen fetch "https://arxiv.org/stats/monthly_submissions" --max-chars 200 --json
```

- `sources` 只看本机配置。`available` 说明配置允许调用，实时可用性由网络和上游决定。
  缺少凭据的源会列出 `missing_fields`，`supports_stats` 表示至少支持一种统计，`stats_modes` 中的 `corpus` 和 `query` 分别表示收录量和命中量。
- 不指定源时，`search` 默认使用 `web`，按领域选源，满足结果数后可能提前结束。
  领域还有 `paper`、`news`、`patent`、`book`、`code`、`community`、`wiki` 和 `videos`。
  点名源时自动推断领域。可重复 `--provider` 或用逗号分隔同领域的源，最多 10 个。
- `--limit` 默认 8，范围 1 到 50。`results` 中每条记录保留主来源 `provider`、
  合并前的来源 `sources` 和上游提供的作者、年份、标识符及引用量等。`partial` 为真时，
  同时检查 `failed` 和 `succeeded`。成功返回空列表与所有来源调用失败需分开处理。
- `fetch` 默认取 20,000 个字符，`--max-chars` 最大为 200,000。按返回的 `next_start` 传入
  `--start` 续读。每次 CLI 调用是独立进程，续读时可能重新抓取。`truncated` 表示抓到的原文
  本身可能不完整。`sources` 出现 `wayback` 时，当前正文来自存档。
- `fetch URL --output FILE` 仅向新文件写入本页 UTF-8 正文。配合 `--json` 时，标准输出只含
  元数据、保存路径和写入字符数。需要指定抓取源时使用 `--provider ID`。

各来源的用途、默认候选、免 Key 情况、凭据申请和网络实测见[内置来源说明](source-guide.md)。

## 预览查询与按编号查找

先用 `souwen search --help` 确认已安装版本支持以下选项。用 `--explain` 可离线检查候选来源和排除原因，再决定是否发送检索词。

```bash
souwen search "optics" --domain paper --year-from 2023 --open-access --explain --json
souwen search "optics" --domain paper --year-from 2023 --open-access --detailed
souwen search "RFC 8200" --match rfc --detailed
```

`--match` 支持 `doi`、`rfc` 和 `arxiv`，默认按关键词查询。明确查号时不能附加文献筛选。筛选查询只交付能核实的匹配记录，详细模式显示排除原因和数量。见[预览和编号示例](search-fetch.md#查一个编号或先预览选源)。

## 读取详细 JSON

以下选项需要从当前源码安装。使用 `--detailed` 时自动输出 JSON，一次检索就能拿到合并前的条数、去重和截取统计、单条记录的来源和附加消息。

```bash
souwen sources openalex --json
souwen search "optics" --provider crossref,openalex --limit 2 --detailed
souwen search "optics" --provider openalex --year-from 2020 --year-to 2025 --language en --open-access --resource-type article --detailed
souwen fetch "https://arxiv.org/abs/1706.03762" --max-chars 1000 --detailed
```

查看 `sources` 中的 `search_filters` 再选择筛选条件。当前支持这些条件的是 OpenAlex。`--open-access` 限定开放获取，`--no-open-access` 限定非开放获取。省略该选项时不限制开放获取状态。点名多个来源时，每个来源都必须支持全部条件。

详细搜索读 `items`、`meta`、`counts`、`stats` 和 `messages`。原有 `--json` 仍读 `results`。详细抓取保留原有正文和续读字段，增加 `meta`、`stats` 和 `messages`。配合 `--output` 时，正文只写入新文件，标准输出保留 `output`、`written_chars` 和其余字段。参见[结果字段、统计和消息码](search-fetch.md)。

## 查收录量和命中量

```bash
souwen stats
souwen stats arxiv --refresh --json
souwen stats ietf --json
souwen stats github --query "ethernet" --json
souwen stats --domain paper --query "ethernet" --json
souwen sources --domain paper --stats --json
```

| 读数 | 含义 |
|---|---|
| `stats` 的 `corpus_count` | 原站收录量，附单位、统计地址和观察时间 |
| `stats --query` 或 `search --stats` 的 `matched` | 源站对本次查询报告的总命中数 |
| `search --stats` 中各源的 `returned` | 本页实际参与合并的记录数 |
| `search` 顶层的 `returned` | 合并去重、排序并按 `--limit` 截取后的条数 |

查看[完整能力表](data-sources.md)。统计只使用原站提供的数字，区分索引规模、可下载全文和本地已有文件。每个来源独立展示，不跨库相加。

| 来源 | 统计范围 |
|---|---|
| `arxiv` | [当前可用文章](https://arxiv.org/stats/monthly_submissions)，不含重复投稿次数 |
| `openalex`、`crossref`、`openaire` | 各自索引的作品或研究成果，包含多种类型 |
| `datacite` | 公开可发现的 DOI |
| `pubmed`、`europepmc`、`eric`、`hal`、`doaj` | 数据库记录或文章，部分来源之间有重叠 |
| `internet_archive`、`library_of_congress` | 分别限于 `mediatype:texts` 和 `/books/` |
| `wikipedia` | 中文维基百科条目，排除其他类型的页面 |
| `ietf` | RFC 和 Internet-Draft 文档。`breakdown` 分别给出 RFC、草案及草案修订事件，修订次数不可与文档数相加 |
| `github`、`open_library`、`osti`、`zenodo` | 只提供查询命中量，分别按仓库、作品、记录、出版物计数 |

`relation` 为 `eq` 时按原站给出的值引用，`gte` 表示下界，`estimate` 表示估算。GitHub 标记搜索不完整时，保留结果并返回未知命中数。

用 `souwen search "RFC 8200" --provider ietf --stats --json` 按编号查询。也支持英文标题片段和不含修订号的完整草案名。用 `souwen fetch https://www.rfc-editor.org/rfc/rfc8200.txt` 读取原文。IETF 可在 `paper` 领域点名使用，保留原有论文默认搜索顺序。

`stats` 默认只查支持计数的源。`sources --stats` 会列出筛选范围内所有源。
全库数字通过 `builtin-fetch` 访问固定的公开页面或 API，成功后在 `<data_dir>/stats/`
按源缓存 24 小时。`--refresh` 强制更新。查询词和结果正文不写入这份缓存。
`stats --query` 每源查询一条记录并读取响应中的总数。`search --stats` 直接使用本次搜索的响应。

| `status` | 处理方式 |
|---|---|
| `reported` | 可引用原站报告值。检查 `observed_at`、`cached` 和 `age_seconds` |
| `stale` | 刷新失败，保留原观察时间和旧值。用 `error` 查看原因 |
| `unknown` | 查询成功，但缺少可用的总数 |
| `unsupported` | 此源没有声明计数能力 |
| `unavailable` | 此源已禁用或缺少配置 |
| `failed` | 请求或解析失败，且无可用历史记录 |

缺少数字时 JSON 为 `null`。上游明确报告 0 时保留 0。`search --stats` 也会将每个成功源的计数状态
标为 `reported`、`unknown` 或 `unsupported`。搜索调用失败的源单列在 `failed`。

## 配置与诊断

```bash
souwen config path
souwen config init
souwen config show --json
souwen config check
souwen --config ./souwen.example.yaml doctor --json
souwen doctor --live --only arxiv --level direct --json
```

`config init` 在没有配置文件时创建模板，已有文件会保留。`config path` 显示选中的 YAML 路径。`--config FILE` 可放在子命令前后，优先于 `SOUWEN_CONFIG_FILE`。显式指定的 YAML 缺失或无法解析时会报错。未指定路径时依次查找 `./souwen.yaml` 和 `~/.config/souwen/config.yaml`，只读取找到的第一份文件。

配置值的优先级从高到低为命令行选项、进程环境变量、选中的 YAML、当前目录的 `.env` 和默认值。首次启动 HTTP 服务时，如果没有 YAML，服务会尝试生成默认模板。重启后，模板中的字段会覆盖本地 `.env` 中的同名设置。使用 [Docker Compose](../docker-compose.yml) 时，`env_file` 会将 `.env` 中的值注入容器进程，优先级高于容器内的 YAML。

`config check` 检查配置格式、候选源、频道字段和本机网络绑定。核对访问权限时，请在与服务相同的环境中运行 `souwen config show --json`，查看 `user_auth`。`set` 表示需要密码，`unset (access denied)` 表示拒绝访问，`open` 表示允许匿名调用。若从以前的[环境变量示例](../.env.example)复制过 `SOUWEN_USER_PASSWORD=`，请检查这一行。需要鉴权时设置非空密码，打算沿用 YAML 时去掉该变量，并重启服务。

`doctor` 默认仅检查本地运行时。`optional_packages` 列出本机能找到的可选 Python 包，例如 `curl_cffi` 对应 `[tls]`，`trafilatura` 对应 `[web]`。加 `--live` 才会联网，`--only`、`--level` 和 `--json-file` 仅用于联网模式。探测完成后检查报告内各源的 `outcome`。

浏览器出口还需要与当前 Playwright 版本匹配的 Chromium。升级后如果出现 `Executable doesn't exist`，在同一个 Python 环境中用 `python -m playwright install chromium` 安装匹配版本，再用 `souwen doctor --live --level browser --only baidu --json` 核对 `used_level` 和有效样本数。

升级后如果 `config check` 提示未知字段，先用 `config path` 定位实际读取的文件，备份后对照当前版本的 [YAML 模板](../souwen.example.yaml) 检查。只注释确认不再使用的字段，保留自定义候选顺序和凭据，再执行 `config check`。普通命令可能忽略旧字段，严格检查会单独指出配置问题。

## 指定出站网卡、源 IP、DNS 和 Hosts

在同时使用有线网、无线网或隧道的设备上，可以单独为 SouWen 选择出站线路。先运行 `souwen search --help` 确认当前版本列出了 `--interface`。四项设置都可留空，按需组合。它们只影响当前 SouWen 进程，不修改操作系统的路由、DNS 或 Hosts 文件。

| 用途 | 命令行 | YAML 的 `general` 字段 | 环境变量 |
|---|---|---|---|
| 选择出站网卡 | `--interface NAME` | `interface` | `SOUWEN_INTERFACE` |
| 绑定本机已有的源 IP | `--egress-ip IP` | `egress_ip` | `SOUWEN_EGRESS_IP` |
| 指定 DNS 服务器，可重复 | `--dns-server IP` | `dns_servers` | `SOUWEN_DNS_SERVERS`，逗号分隔或 JSON 数组 |
| 固定一个域名的解析结果，可重复 | `--hosts HOST=IP` | `hosts` | `SOUWEN_HOSTS`，JSON 对象 |

例如，在 macOS 上用 `networksetup -listallhardwareports` 核对雷电网桥的设备名，用 `ifconfig bridge0` 和 `scutil --dns` 核对其地址和 DNS。Linux 可用 `ip address` 查网卡，Windows 可用 PowerShell 的 `Get-NetIPConfiguration` 查接口别名和索引。将下面的示例地址替换成本机实际值。

```bash
souwen config check --interface bridge0 --egress-ip 192.0.2.10 --dns-server 192.0.2.1
souwen search "ethernet" --provider crossref --interface bridge0 --egress-ip 192.0.2.10 --dns-server 192.0.2.1
souwen doctor --live --only arxiv,crossref --level direct --interface bridge0 --dns-server 192.0.2.1
```

也可以把设置写入单独的 YAML，用 `souwen --config ./network.yaml search "ethernet" --provider crossref` 复用。接口索引用字符串，例如 `"12"`。

```yaml
general:
  interface: bridge0
  egress_ip: 192.0.2.10
  dns_servers: [192.0.2.1, 192.0.2.2]
  hosts:
    api.example.org: 203.0.113.5
```

**网卡和源地址。** `egress_ip` 必须是本机可绑定的地址。经路由器或代理后，对方看到的公网 IP 可能不同。两项同时设置时都要生效。Linux 可能需要绑定设备的权限。用 `config check` 检查本机能否绑定，用 `config show --json` 查看是否设置及条目数。绑定失败时请核对网卡、地址族和权限。

**解析顺序。** 精确匹配 Hosts 后直接使用指定 IP，其余域名按指定的 DNS 服务器顺序解析。没有指定 DNS 时沿用系统解析器。指定服务器全部失败时，查询失败。若系统隧道返回仅隧道可用的虚拟 IP，切换网卡时也要指定该线路使用的 DNS。指定源 IP 时，至少一个 DNS 服务器须与它同为 IPv4 或同为 IPv6。抓取仍检查解析出的全部地址，按校验后的 IP 建连，保留原域名的 Host、TLS SNI 和证书校验。

**代理和浏览器。** 网卡绑定作用于本机发起的连接。显式使用上游代理时，绑定的是到代理的连接，代理再往外使用的线路由代理决定。普通 API 经代理时，目标域名可由代理解析。抓取和浏览器仍在本机校验并固定目标 IP。设置网络选项后，指纹请求经限制目标来源的本机回环代理发出，跨站重定向可能受限，显式代理级别改用 HTTPX。浏览器上游仍限 SOCKS5。要比较两条本机线路，关闭 WARP 和用户代理，并在两组测试中使用相同查询和抓取地址。

## 脚本调用

`--json` 和 `--detailed` 将命令结果写到标准输出，诊断写到标准错误。搜索和抓取失败时根据 `code` 处理。限流时可读 `retry_after_seconds`，目标文件已存在时返回 `file_exists`。一次性命令退出码如下。

| 退出码 | 含义 |
|---|---|
| `0` | 命令完成。搜索可能部分成功，统计可能包含标明时间的旧值 |
| `1` | 上游请求失败、无可报告的统计数字或文件操作失败 |
| `2` | 参数、配置、依赖选项或目标文件冲突 |
| `130` | 用户中断 |

`stats` 在没有可报告数字时也会输出状态，脚本应同时读取 JSON 和退出码。
`mcp` 与 `serve` 为长驻入口，分别保留 stdio 协议和 HTTP 服务的原有行为。
