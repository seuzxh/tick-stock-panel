"""Keep repository Markdown usable both on GitHub and on the docs site."""
from pathlib import Path
import re
from urllib.parse import quote, urlsplit


def on_config(config):
    root = Path(config["docs_dir"])
    nav = config.setdefault("nav", [])

    def page_paths(items):
        for item in items:
            if isinstance(item, str):
                yield item
                continue
            for value in item.values():
                if isinstance(value, list):
                    yield from page_paths(value)
                else:
                    yield value

    used = set(page_paths(nav))
    others = []
    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        if relative in used or "zhihu" in path.parts:
            continue
        heading = re.search(r"^#\s+(.+)$", path.read_text(encoding="utf-8"), re.M)
        # Preserve directory hierarchy for pages not yet placed in the curated nav.
        branch = others
        for directory in path.relative_to(root).parts[:-1]:
            children = next((item[directory] for item in branch
                             if directory in item and isinstance(item[directory], list)), None)
            if children is None:
                children = []
                branch.append({directory: children})
            branch = children
        branch.append({heading[1] if heading else path.stem: relative})
    if others:
        nav.append({"其他文档": others})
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
