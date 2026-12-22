// 仅清理由本包生成的 dist/；不触碰仓库其他目录。
import { rmSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

const packageRoot = dirname(dirname(fileURLToPath(import.meta.url)))
rmSync(join(packageRoot, 'dist'), { recursive: true, force: true })
