"""Keep repository Markdown usable both on GitHub and on the docs site."""
from pathlib import Path
import re
from urllib.parse import quote, urlsplit


def on_config(config):
    root = Path(config["docs_dir"])
    featured = [
        ("行情架构与缓存", "market-data-architecture.md"),
        ("实时行情与指标", "market-data-realtime-flow.md"),
        ("日线与分钟 K 线", "market-data-kline-flow.md"),
        ("关联聚合分析", "market-data-analysis-flow.md"),
    ]
    research = [
        ("资料导航与完成状态", "market-data-research/README.md"),
        ("调研清单", "market-data-research-checklist.md"),
        ("项目架构与字段血缘", "market-data-research/architecture.md"),
        ("物理存储与字段字典", "market-data-research/storage.md"),
        ("DuckDB 视图与查询", "market-data-research/views.md"),
        ("Provider 与 gxquotes 转换", "market-data-research/provider-contracts.md"),
        ("实时、历史与前端消费", "market-data-research/runtime-flows.md"),
        ("缓存、版本与故障恢复", "market-data-research/cache-consistency.md"),
        ("研究引擎 SQLite 索引", "market-data-research/research-index.md"),
        ("研究原生结构与快照", "market-data-research/research-contracts.md"),
        ("数据样例与复现", "market-data-research/examples.md"),
        ("Archify 详细流程图", "market-data-research/diagrams/README.md"),
        ("验收与运行观测", "market-data-research/validation.md"),
        ("GXQuotes 接入实施计划", "gxquotes-integration-plan.md"),
    ]
    used = {"README.md", *(path for _, path in featured + research)}
    others = []
    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        if relative in used or "zhihu" in path.parts:
            continue
        heading = re.search(r"^#\s+(.+)$", path.read_text(encoding="utf-8"), re.M)
        others.append({heading[1] if heading else path.stem: relative})
    config["nav"] = [
        {"文档首页": "README.md"},
        {"行情数据专题": [{title: path} for title, path in featured]},
        {"行情调研资料": [{title: path} for title, path in research]},
        {"使用与开发文档": others},
    ]
    return config


def on_page_markdown(markdown, page, config, **kwargs):
    """Resolve links outside docs to GitHub, without changing code examples."""
    root = Path(config["docs_dir"]).resolve()
    repo = root.parent
    base = "https://github.com/seuzxh/tick-stock-panel/blob/docs/market-data-architecture/"
    raw = "https://raw.githubusercontent.com/seuzxh/tick-stock-panel/docs/market-data-architecture/"

    def replace(match):
        image, label, target = match.groups()
        parts = urlsplit(target)
        if parts.scheme or parts.netloc or not parts.path or parts.path.startswith("/"):
            return match[0]
        resolved = (Path(page.file.abs_src_path).parent / parts.path).resolve()
        try:
            resolved.relative_to(root)
            return match[0]
        except ValueError:
            pass
        try:
            relative = resolved.relative_to(repo).as_posix()
        except ValueError:
            return match[0]
        url = (raw if image else base) + quote(relative, safe="/")
        if parts.fragment:
            url += "#" + parts.fragment
        return f"{image}[{label}]({url})"

    pieces = re.split(r"(^```[^\n]*\n.*?^```[^\n]*$)", markdown, flags=re.M | re.S)
    for index in range(0, len(pieces), 2):
        pieces[index] = re.sub(r"(!?)\[([^\]]+)\]\(([^\s)]+)\)", replace, pieces[index])
    return "".join(pieces)
