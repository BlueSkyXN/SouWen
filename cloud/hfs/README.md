---
title: SouWen 搜文
emoji: 🔍
colorFrom: blue
colorTo: purple
sdk: docker
app_port: 49265
pinned: false
---

# 在 Hugging Face Spaces 部署 SouWen

SouWen 3.x 在一个服务进程中提供 [HTTP API](../../README.md#http-api) 和 MCP Streamable HTTP。浏览器默认打开 Swagger UI，适合查看接口和试发请求。搜索和抓取由客户端调用，服务配置由环境变量或 YAML 提供。

## 配置 Space

选择 Docker SDK，应用端口设为 `49265`。镜像已包含 Chromium 和 WARP 组件。浏览器渲染由服务进程按需调用，WARP 默认关闭。

| 位置 | 配置项 | 用途 |
|---|---|---|
| Space Secret | `SOUWEN_USER_PASSWORD` | 给数据接口和 `/mcp` 设置非空密码。也可在下方的 YAML 中设置 `server.user_password` |
| Space Secret | `SOUWEN_CONFIG_B64` | 可选。将 [YAML 配置](../../souwen.example.yaml)按 UTF-8 编码后转成 Base64，启动脚本会解码为 `/app/souwen.yaml`，文件权限为 `0600` |
| Space Variable | `SOUWEN_EXPOSE_DOCS` | 默认开启接口文档。设为 `false` 可关闭 `/docs`、`/redoc` 和 `/openapi.json` |
| GitHub Actions Secret | `HFS_TOKEN` | 供部署工作流写入目标 Space 并请求重启 |
| GitHub Actions Variable | `HFS_SPACE` | 目标 Space 的 `所有者/仓库名` |

进程环境变量优先于 YAML。未配置密码时，`/search`、`/fetch`、`/sources` 和 `/mcp` 返回 401。**将密码显式设为空字符串会允许匿名调用这四个入口。** 要沿用 YAML 中的密码，请省略对应的环境变量。Base64 只改变编码，含凭据的配置应存入 Secret。

Space 的访问控制与 SouWen 的密码分开校验。若外层代理占用 `Authorization` 请求头，使用 `X-SouWen-Token` 传递 SouWen 密码。两种请求头同时存在时，SouWen 优先读取 `X-SouWen-Token`。部署用的 `HFS_TOKEN` 不用于调用搜索接口。

## 从指定提交部署

1. 先确认目标 Space、可回退的源码提交和本次要部署的 40 位 Git 提交 SHA。选中的提交必须能从项目仓库获取。推送主分支和发布 GitHub Release 都不会自动部署 Space。
2. 在 GitHub Actions 中手动运行 [image 工作流](../../.github/workflows/image.yml)，将提交 SHA 填入 `souwen_ref`。留空时使用本次工作流所选分支或标签对应的提交。此操作可能更新并重启目标 Space。
3. 工作流先用根目录的 Dockerfile 构建镜像、检查 `/healthz` 并保存镜像附件。若缺少 `HFS_SPACE` 或 `HFS_TOKEN`，工作流会跳过同步和重启。检查日志中的同步结果，再到 Space 查看构建状态。

同步时，工作流将[本目录的 Dockerfile](Dockerfile)和[仓库根目录的启动脚本](../../entrypoint.sh)写入 Space，另行生成 Space 首页。工作流把选定的 SHA 写入 `ARG SOUWEN_REF`，Space 构建时按该提交获取源码并核对版本。仓库里全零的默认值会使构建失败，手动构建时也需要提供有效的提交。

[CI 的 `hfs-image` 作业](../../.github/workflows/ci.yml)在独立容器中检查镜像、鉴权、HTTP、MCP、浏览器和 WARP，无需写入线上 Space。

## 部署后核对

先确认 Space 已运行新构建，并核对 Space 中 Dockerfile 的 `SOUWEN_REF` 与目标提交。应用返回的版本号可以相同，区分同版本的多次构建需要使用提交 SHA。

| 入口 | 预期结果 |
|---|---|
| `GET /healthz` | 返回 `status: ok` 和版本号。仅检查进程存活，来源能否访问需另测 |
| `GET /` | 默认跳转到 `/docs`。关闭接口文档时返回 JSON 服务信息 |
| `GET /sources` | 设置非空密码后，不带应用凭据应返回 401，携带正确凭据应返回来源清单 |
| `POST /search` | 用 `{"domain":"paper","providers":["ietf"],"query":"RFC 8200"}` 检查返回条目的标题和链接 |
| `POST /fetch` | 用 `{"url":"https://www.rfc-editor.org/rfc/rfc8200.txt","max_chars":1000}` 检查正文，按 `next_start` 续读 |
| `/mcp` | 用 MCP 客户端初始化连接，列出 `search` 和 `fetch` 两个工具，再读取 `souwen://sources` 资源 |

若 `/mcp` 返回 421，核对代理转发的 Host 和平台注入的 `SPACE_HOST`。自定义 `server.mcp_allowed_hosts` 会替换默认列表，包括回环地址。浏览器请求携带 Origin 时，还需在 `server.mcp_allowed_origins` 中列出完整来源。

若需要回退，选择上一次验证过的源码 SHA 重新运行部署流程，逐项复核。该流程只同步构建文件和首页，Space 的设置与 Secret 需要单独核对。
