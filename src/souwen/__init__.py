"""SouWen: free search and fetch for AI agents."""

from typing import TYPE_CHECKING

__version__ = "3.4.0"
__all__ = [
    "__version__",
    "fetch",
    "get_agent_runtime",
    "search",
    "SouWen",
    "SouWenError",
    "SouWenConfig",
    "SearchResult",
    "SearchPlan",
    "FetchResult",
    "SearchHit",
    "Message",
    "SourceStat",
    "AgentSourceStatus",
]

if TYPE_CHECKING:
    from souwen.agent import AgentSourceStatus, fetch, get_agent_runtime, search
    from souwen.config import SouWenConfig
    from souwen.inputs import SearchPlan
    from souwen.results import FetchResult, Message, SearchHit, SearchResult
    from souwen.sdk import SouWen, SouWenError
    from souwen.stats import SourceStat


def __getattr__(name: str):
    """解析公共函数时才加载运行时，让版本、帮助和安装 Skill 保持轻量。"""
    if name in {"fetch", "get_agent_runtime", "search", "AgentSourceStatus"}:
        from souwen import agent as module
    elif name in {"SouWen", "SouWenError"}:
        from souwen import sdk as module
    elif name in {"SearchResult", "FetchResult", "SearchHit", "Message"}:
        from souwen import results as module
    elif name == "SearchPlan":
        from souwen import inputs as module
    elif name == "SouWenConfig":
        from souwen import config as module
    elif name == "SourceStat":
        from souwen import stats as module
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(module, name)
    globals()[name] = value
    return value
