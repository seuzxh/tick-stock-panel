"""Keep repository Markdown usable both on GitHub and on the docs site."""
from pathlib import Path
from html import escape
import json
import os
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


def on_post_build(config, **kwargs):
    """Keep published URLs working after source documents change categories."""
    from mkdocs.structure.files import File

    redirects = json.loads(Path(__file__).with_name("redirects.json").read_text(encoding="utf-8"))
    site = Path(config["site_dir"]).resolve()
    for old, new in redirects.items():
        outputs = []
        for source in (old, new):
            path = Path(source)
            if path.is_absolute() or ".." in path.parts or path.suffix != ".md":
                raise ValueError(f"Invalid documentation redirect: {source}")
            page = File(source, config["docs_dir"], config["site_dir"], config["use_directory_urls"])
            outputs.append(site / page.dest_uri)
        previous, current = outputs
        if previous == current:
            continue
        if not current.is_file():
            raise ValueError(f"Missing documentation redirect destination: {new}")
        if previous.exists():
            raise ValueError(f"Documentation redirect would overwrite a page: {old}")
        url = quote(os.path.relpath(current, previous.parent).replace(os.sep, "/"), safe="/")
        target = escape(url, quote=True)
        previous.parent.mkdir(parents=True, exist_ok=True)
        previous.write_text(
            '<!doctype html><html lang="zh"><meta charset="utf-8">'
            f'<script>location.replace({json.dumps(url)} + location.search + location.hash);</script>'
            f'<meta http-equiv="refresh" content="0; url={target}">'
            '<meta name="robots" content="noindex">'
            f'<title>文档已迁移</title><p>文档已分类迁移，请访问<a href="{target}">新页面</a>。</p></html>',
            encoding="utf-8",
        )
