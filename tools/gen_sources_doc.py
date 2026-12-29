#!/usr/bin/env python3
"""Render docs/sources.md from source reports or a checked dual-exit snapshot.

Usage: python3 tools/gen_sources_doc.py --census reports/warp-on/sources.json \
           [--census reports/warp-off/sources.json] --write docs/sources.md

The raw probes are kept intact. Disabled or unconfigured sources are marked SKIP.
Sources that need a free API key stay unavailable with zero keys configured,
so they produce no probe result — but PRD success criterion 4 requires every
retained source to appear with a status. This generator cross-checks the
report against the retained source modules and lists the missing ones as
NOT PROBED with the secret reference that would enable them.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

RANK = {"PASS": 2, "WARN": 1, "FAIL": 0, "SKIP": -1}

_PROVIDERS = Path(__file__).resolve().parents[1] / "src/souwen/providers"
_NAMESPACES = ("information_sources", "fetch_sources")


def load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def merge_best(*reports: dict) -> dict[str, dict]:
    from scripts.census import source_statuses

    best: dict[str, dict] = {}
    for report in reports:
        for verdict in source_statuses(report):
            label = verdict["label"]
            cur = best.get(label)
            if cur is None or RANK[verdict["outcome"]] > RANK[cur["outcome"]]:
                entry = dict(verdict)
                entry["leg"] = report.get("label", "")
                best[label] = entry
    return best


def declared_sources() -> dict[str, tuple[str, ...]]:
    """Map every retained source id to its declared secret references.

    Parsed statically so the generator stays offline and does not import the
    runtime (a source module may require optional extras). The id comes from
    the manifest builder or dictionary literal. For example, `builtin/`
    declares `builtin-fetch`.
    """
    declared: dict[str, tuple[str, ...]] = {}
    for namespace in _NAMESPACES:
        for module in sorted((_PROVIDERS / namespace).glob("*/source.py")):
            refs: tuple[str, ...] = ()
            manifest_id: str | None = None
            for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id
                    in {"provider_manifest", "search_manifest", "scraper_search_manifest"}
                ):
                    options = {kw.arg: kw.value for kw in node.keywords}
                    identity = node.args[0] if node.args else options.get("provider_id")
                    if not isinstance(identity, ast.Constant) or not isinstance(
                        identity.value, str
                    ):
                        raise ValueError(f"{module}: expected a literal provider ID")
                    manifest_id = identity.value
                    required = options.get("required_secrets")
                    if required is not None:
                        names = ast.literal_eval(required)
                        if not isinstance(names, (list, tuple)) or not all(
                            isinstance(name, str) for name in names
                        ):
                            raise ValueError(f"{module}: expected literal secret references")
                        refs = tuple(names)
                    break
                if not isinstance(node, ast.Dict):
                    continue
                keys = [
                    key.value
                    if isinstance(key, ast.Constant) and isinstance(key.value, str)
                    else None
                    for key in node.keys
                ]
                # Only the manifest literal carries schema_version; adapter
                # declarations also have an "id" (e.g. "arxiv-search").
                if "schema_version" in keys and "id" in keys:
                    value = node.values[keys.index("id")]
                    if isinstance(value, ast.Constant) and isinstance(value.value, str):
                        manifest_id = value.value
                if "secrets" not in keys:
                    continue
                value = node.values[keys.index("secrets")]
                if not isinstance(value, ast.Dict):
                    continue
                names = [
                    key.value
                    if isinstance(key, ast.Constant) and isinstance(key.value, str)
                    else None
                    for key in value.keys
                ]
                if "references" not in names:
                    continue
                entries = value.values[names.index("references")]
                if isinstance(entries, ast.List):
                    refs = tuple(
                        entry.value
                        for entry in entries.elts
                        if isinstance(entry, ast.Constant) and isinstance(entry.value, str)
                    )
            declared[manifest_id or module.parent.name] = refs
    return declared


def _score(row: dict) -> str:
    if row["total"]:
        return f"{row['valid_count']}/{row['total']}"
    return {"disabled": "已禁用", "missing_configuration": "缺配置", "not_eligible": "不适用"}[
        row["detail"]
    ]


def _reason(row: dict) -> str:
    # 公开表只列允许的错误码。日志中的上游原文和本地路径不能随表发布。
    from scripts.census import PROVIDER_ERROR_CODES

    if row["total"] == row["valid_count"]:
        return ""
    codes = [f"`{code}`" for code in row["detail"].split("; ") if code in PROVIDER_ERROR_CODES]
    return "、".join(codes) or "样本未达标"


def render(
    best: dict[str, dict],
    declared: dict[str, tuple[str, ...]],
    provenance: list[str] | None = None,
    *,
    exits: dict[str, dict[str, dict]] | None = None,
) -> str:
    unprobed = {sid: refs for sid, refs in declared.items() if sid not in best}
    lines = [
        "# Source census",
        "",
        "> 由 `tools/gen_sources_doc.py` 生成。结果对应下列体检运行。",
        "> 每个受测来源有 3 个固定样本。至少 2 个有效为 PASS，1 个为 WARN，0 个为 FAIL。汇总按每个来源表现较好的一侧计算。",
        "> SKIP 表示缺少配置或未启用。NOT PROBED 表示报告没有覆盖该源。",
    ]
    if provenance:
        lines.extend(f"> {line}" for line in provenance)
    table_at = len(lines) + 1
    if exits:
        lines.extend(
            [
                "",
                "| 来源 | 较好结果 | WARP 开启 | WARP 关闭 | 未达标样本 |",
                "|---|---|---:|---:|---|",
            ]
        )
    else:
        lines.extend(["", "| 源 | 结果 | 有效/总数 | 备注 |", "|---|---|---|---|"])
    order = {"PASS": 0, "WARN": 1, "FAIL": 2, "SKIP": 3}
    for label, verdict in sorted(best.items(), key=lambda kv: (order[kv[1]["outcome"]], kv[0])):
        if exits:
            on, off = exits["on"][label], exits["off"][label]
            notes = [
                f"{name}：{reason}"
                for name, row in (("开", on), ("关", off))
                if (reason := _reason(row))
            ]
            lines.append(
                f"| `{label}` | {verdict['outcome']} | {_score(on)} | {_score(off)} | {'；'.join(notes) or '—'} |"
            )
            continue
        note = verdict.get("detail", "") or ""
        if verdict.get("leg"):
            note = f"[{verdict['leg']}] {note}".strip()
        score = f"{verdict['valid_count']}/{verdict['total']}" if verdict["total"] else "–"
        lines.append(f"| `{label}` | {verdict['outcome']} | {score} | {note} |")
    for label, refs in sorted(unprobed.items()):
        note = "needs free key: " + ", ".join(refs) if refs else "not covered by this run"
        lines.append(f"| `{label}` | NOT PROBED | – | {note} |")
    counts: dict[str, int] = {}
    for verdict in best.values():
        counts[verdict["outcome"]] = counts.get(verdict["outcome"], 0) + 1
    summary = " · ".join(f"{k} {v}" for k, v in sorted(counts.items()))
    if unprobed:
        summary = f"{summary} · NOT PROBED {len(unprobed)}"
    total = len(best) + len(unprobed)
    # 汇总行紧跟注释块，位于表格前。
    tested = len(best) - counts.get("SKIP", 0)
    lines.insert(table_at, f"汇总：{summary}，共 {total} 源（其中 {tested} 源有体检结果）。")
    lines.insert(table_at + 1, "")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument(
        "--census",
        action="append",
        help="census sources.json（可传多次，取各 leg 较优）",
    )
    inputs.add_argument("--snapshot", help="由 tools/source_history.py 生成的一次双出口记录")
    parser.add_argument("--write", default=None, help="输出路径（默认 stdout）")
    parser.add_argument("--run-id", default=None, help="Actions run id（写入来源信息）")
    parser.add_argument("--source-sha", default=None, help="被测源码 SHA（写入来源信息）")
    parser.add_argument(
        "--warp-status",
        default=None,
        help="WARP 状态文件内容（如 'warp=on verified after 1 attempts'）",
    )
    args = parser.parse_args(argv)
    declared = declared_sources()
    provenance: list[str] = []
    exits = None
    if args.snapshot:
        from tools.source_history import LEGS, validate

        if args.run_id or args.source_sha or args.warp_status:
            parser.error("快照已包含运行信息，不能另行指定")
        snapshot = load(args.snapshot)
        validate(snapshot)
        args.run_id = snapshot["run_id"]
        args.source_sha = snapshot["sha"]
        reports = [snapshot[leg] for leg in LEGS]
        exits = {leg: {v["label"]: v for v in snapshot[leg]["verdicts"]} for leg in LEGS}
        if set(exits["on"]) != set(declared):
            parser.error("快照与当前来源清单不一致，请使用与代码对应的体检记录")
        provenance.append(
            f"运行开始时间（UTC）：{snapshot['created_at']}，第 {snapshot['attempt']} 次尝试。两侧均经过核验，表中数字为有效样本数 / 总样本数。"
        )
    else:
        reports = [load(path) for path in args.census]
        compared = list(dict.fromkeys(r["label"] for r in reports if r.get("label")))
        if compared:
            provenance.append(
                f"来源报告 leg：{', '.join(compared)}（逐源取较优者，备注里保留该源实际来自哪条 leg）。"
            )
    if args.run_id:
        provenance.append(
            f"run：[{args.run_id}](https://github.com/BlueSkyXN/SouWen/actions/runs/{args.run_id})"
        )
    if args.source_sha:
        provenance.append(f"源码 SHA：`{args.source_sha}`")
    if args.warp_status:
        provenance.append(f"WARP：`{args.warp_status}`")
    text = render(merge_best(*reports), declared, provenance, exits=exits)
    if args.write:
        Path(args.write).write_text(text, encoding="utf-8")
        print(f"written {args.write}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
