"""各领域的默认候选顺序。单源体检记录见 docs/sources.md。"""

CENSUS_CANDIDATE_ORDER: dict[str, tuple[str, ...]] = {
    "web": ("yahoo_japan", "so360", "baidu", "brave"),
    "news": ("google_news", "bing_news", "duckduckgo_news"),
    "paper": (
        "huggingface",
        "crossref",
        "openalex",
        "datacite",
        "zenodo",
        "eric",
        "pubmed",
        "figshare",
        "europepmc",
        "hal",
        "doaj",
        "iacr",
        "arxiv",
        "openaire",
        "osti",
    ),
    "patent": (),
    "book": ("library_of_congress", "open_library", "internet_archive"),
    "code": ("stackoverflow", "github"),
    "community": ("juejin", "coolapk"),
    "wiki": ("wikipedia",),
    "videos": (),
}
