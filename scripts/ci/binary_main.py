"""单文件入口，服务命令仅由可选 Python 扩展提供。"""

import sys

from souwen.cli import main

if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main(standalone=True))
