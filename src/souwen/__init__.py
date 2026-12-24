"""SouWen: free search and fetch for AI agents."""

from typing import TYPE_CHECKING

__version__ = "3.4.0"
__all__ = ["__version__", "fetch", "get_agent_runtime", "search"]

if TYPE_CHECKING:
    from souwen.agent import fetch, get_agent_runtime, search


def __getattr__(name: str):
    """解析公共函数时才加载运行时，让版本、帮助和安装 Skill 保持轻量。"""
    if name in {"fetch", "get_agent_runtime", "search"}:
        from souwen import agent

        value = getattr(agent, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
