# 使用 SouWen 命令行

3.1 起，命令行直接调用本地运行时。搜索和抓取会访问公开来源，无需启动后台服务。

## 安装

### 单文件 CLI

从 [GitHub Releases](https://github.com/BlueSkyXN/SouWen/releases/tag/v3.2.0) 选择一个文件。单文件包含 Python 运行时、TLS 客户端和正文提取器。首次运行会解包到当前用户的缓存目录，后续启动复用同一构建的文件。使用可写、允许执行程序的本地缓存目录。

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

已取得 wheel 时，也可以用 `python -m pip install /path/to/souwen-3.2.0-py3-none-any.whl`
安装基础包。运行 `souwen --version` 核对版本。虚拟环境没有加入 PATH 时，可用该环境的
`python -m souwen` 代替 `souwen`。

已使用 uv 的用户也可以在 wheel 所在目录运行 `uv tool install "./souwen-3.2.0-py3-none-any.whl[tls,web]"`。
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

`config init` 在没有配置文件时创建模板，已有文件会保留。`config show` 只列出安全摘要。
`config check` 检查 YAML、环境变量、候选源和频道字段。`--config FILE` 可放在子命令前后，
也可设置 `SOUWEN_CONFIG_FILE`。优先使用命令行指定的路径。显式指定的 YAML 缺失或无法解析时会报错。

配置值的优先级从高到低为环境变量、选中的 YAML、当前目录 `.env` 和默认值。
未指定路径时优先读取 `./souwen.yaml`，其次是 `~/.config/souwen/config.yaml`。
`doctor` 默认仅检查本地运行时。`optional_packages` 表示本机能找到哪些可选 Python 包。
例如，`curl_cffi` 对应 `[tls]`，`trafilatura` 对应 `[web]`。能找到 Playwright 包时，
浏览器出口仍需要可用的 Chromium。`--live` 才执行联网探测，`--only`、`--level` 和
`--json-file` 仅用于联网模式。探测完成后检查报告内各源的 `outcome`。

## 脚本调用

`--json` 将命令结果写到标准输出，诊断写到标准错误。一次性命令退出码如下。

| 退出码 | 含义 |
|---|---|
| `0` | 命令完成。搜索可能部分成功，统计可能包含标明时间的旧值 |
| `1` | 上游请求失败、无可报告的统计数字或文件操作失败 |
| `2` | 参数、配置、依赖选项或目标文件冲突 |
| `130` | 用户中断 |

`stats` 在没有可报告数字时也会输出状态，脚本应同时读取 JSON 和退出码。
`mcp` 与 `serve` 为长驻入口，分别保留 stdio 协议和 HTTP 服务的原有行为。
