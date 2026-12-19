#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 Markdown / HTML / TXT / DOCX 文章转换成 Pelican 可识别的文章格式。

特点：
1. 自动从文件名提取日期（YYYYMMDD-xxx）；
2. 自动提取标题、生成 slug、摘要、标签和 Pelican metadata；
3. HTML 会先去脚本/样式，再转 Markdown（保留表格、代码块、图片链接）；
4. 支持增量导入：已经导入且源文件未变化的文章默认跳过；
5. 支持 --dry-run、--force、--status draft 等安全选项。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Iterable

try:
    from pelican.utils import slugify as _pelican_slugify
except Exception:  # pragma: no cover - 允许在没装 Pelican 时用降级逻辑
    _pelican_slugify = None

from content_sanitizer import sanitize_text

SUPPORTED_EXTENSIONS = {".md", ".markdown", ".html", ".htm", ".txt", ".docx"}
EXCLUDED_DIRS = {
    ".git", ".venv", "__pycache__", "backup", "node_modules", "share",
    ".cache", ".idea", ".vscode",
}
DEFAULT_SOURCE = Path(os.environ.get("PELICAN_IMPORT_SOURCE", "."))
DEFAULT_AUTHOR = os.environ.get("PELICAN_AUTHOR", "Author")


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def clean_inline_markdown(text: str) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_~`>#]+", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def normalize_title(text: str) -> str:
    text = clean_inline_markdown(text)
    text = re.sub(r"^\d{4}[-_./年]?\d{1,2}[-_./月]?\d{1,2}[日]?\s*[-_ ]*", "", text)
    return text.strip(" \t-—|丨_:：")


def title_from_filename(path: Path) -> str:
    stem = re.sub(r"^\d{8}[-_ ]*", "", path.stem)
    stem = stem.replace("_", " ").replace("-", " ")
    stem = re.sub(r"\s+", " ", stem).strip()
    return normalize_title(stem) or path.stem


def extract_date_from_filename(path: Path) -> datetime | None:
    m = re.match(r"^(?P<y>\d{4})(?P<m>\d{2})(?P<d>\d{2})(?:[-_ ]|$)", path.stem)
    if not m:
        return None
    try:
        return datetime(int(m.group("y")), int(m.group("m")), int(m.group("d")), 12, 0, 0)
    except ValueError:
        return None


def parse_simple_yaml_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """解析 --- ... --- 形式的前置 metadata；不是 metadata 就原样返回。"""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = None
    for i in range(1, min(len(lines), 80)):
        if lines[i].strip() in {"---", "..."}:
            end = i
            break
    if end is None:
        return {}, text
    block = lines[1:end]
    if not any(re.match(r"^[A-Za-z][\w-]*\s*:", line) for line in block):
        return {}, text
    meta: dict[str, str] = {}
    for line in block:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip().strip('"\'')
        if key and value:
            meta[key] = value
    return meta, "\n".join(lines[end + 1 :]).lstrip("\n")


def parse_pelican_metadata(text: str) -> tuple[dict[str, str], str]:
    """解析 Pelican 常见的 Title: ... 头部 metadata。"""
    lines = text.splitlines()
    if not lines:
        return {}, text
    # 只在前 30 行、且以 Title:/Date:/Slug: 开头时才认为是 metadata
    if not re.match(r"^(title|date|slug|category|tags|summary)\s*:", lines[0], re.I):
        return {}, text
    meta: dict[str, str] = {}
    i = 0
    while i < min(len(lines), 40):
        line = lines[i]
        if not line.strip():
            i += 1
            break
        m = re.match(r"^([A-Za-z][\w-]*)\s*:\s*(.*)$", line)
        if not m:
            break
        meta[m.group(1).lower()] = m.group(2).strip().strip('"\'')
        i += 1
    return meta, "\n".join(lines[i:]).lstrip("\n")


def extract_markdown_title_and_body(text: str) -> tuple[str | None, str, dict[str, str]]:
    meta, body = parse_simple_yaml_frontmatter(text)
    if not meta:
        meta, body = parse_pelican_metadata(body)

    title = meta.get("title")
    if not title:
        m = re.search(r"^#\s+(.+?)\s*$", body, re.MULTILINE)
        if m:
            title = m.group(1).strip()

    # 去掉开头作为页面大标题的一级标题，避免 Pelican 标题重复
    body = body.lstrip("\ufeff \t\r\n")
    lines = body.splitlines()
    for idx, line in enumerate(lines):
        if not line.strip():
            continue
        if re.match(r"^#\s+", line):
            lines.pop(idx)
            body = "\n".join(lines).lstrip("\n")
        break

    return title, body, meta


def html_to_markdown(raw_html: str, source: Path) -> tuple[str, str, dict[str, str]]:
    from bs4 import BeautifulSoup
    import html2text

    soup = BeautifulSoup(raw_html, "html.parser")
    title = ""
    if soup.title and soup.title.get_text(strip=True):
        title = soup.title.get_text(" ", strip=True)
    if not title:
        h1 = soup.find("h1")
        if h1:
            title = h1.get_text(" ", strip=True)
    if not title:
        title = title_from_filename(source)

    for tag in soup(["script", "style", "noscript", "svg", "button", "input"]):
        tag.decompose()

    body = soup.body or soup
    # 若 body 存在一个与 <title> 同名的 h1，则移除，避免重复
    first_h1 = body.find("h1")
    if first_h1 and normalize_title(first_h1.get_text(" ", strip=True)) == normalize_title(title):
        first_h1.decompose()
    for tag in body.find_all(class_=re.compile(r"(^|\s)(btn|button|footer|nav)(\s|$)", re.I)):
        tag.decompose()

    html = str(body)
    converter = html2text.HTML2Text()
    converter.body_width = 0
    converter.ignore_links = False
    converter.ignore_images = False
    converter.ignore_emphasis = False
    converter.protect_links = True
    converter.unicode_snob = True
    converter.single_line_break = True
    converter.skip_internal_links = True
    converter.inline_links = True
    converter.pad_tables = True
    md = converter.handle(html)
    md = normalize_markdown(md)
    return title, md, {}


def docx_to_markdown(path: Path) -> tuple[str, str, dict[str, str]]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(str(path))
    title = (document.core_properties.title or "").strip() or title_from_filename(path)
    blocks: list[str] = []

    def render_paragraph(paragraph: Paragraph) -> str:
        style = (paragraph.style.name or "").lower() if paragraph.style else ""
        text = paragraph.text.strip()
        if not text:
            return ""
        if style.startswith("heading"):
            try:
                level = int(re.search(r"(\d+)", style).group(1))
            except Exception:
                level = 2
            return "#" * min(max(level, 1), 6) + " " + text
        if "list bullet" in style:
            return "- " + text
        if "list number" in style:
            return "1. " + text
        return text

    def render_table(table: Table) -> str:
        rows = []
        for row in table.rows:
            cells = []
            for cell in row.cells:
                cells.append(cell.text.replace("\n", "<br>").strip())
            if cells:
                rows.append(cells)
        if not rows:
            return ""
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
        lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        return "\n".join(lines)

    for child in document.element.body.iterchildren():
        if child.tag.endswith("}p"):
            paragraph = Paragraph(child, document)
            rendered = render_paragraph(paragraph)
            if rendered:
                blocks.append(rendered)
        elif child.tag.endswith("}tbl"):
            table = Table(child, document)
            rendered = render_table(table)
            if rendered:
                blocks.append(rendered)

    return title, "\n\n".join(blocks).strip(), {}


TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")


def ensure_blank_lines_around_tables(text: str) -> str:
    """确保 Markdown 表格前后有空行。

    html2text 经常输出“段落下一行直接接表格”的结果，Python-Markdown 会把表格
    当成段落的一部分，导致表格不渲染。这里在不破坏代码块的前提下补齐空行。
    """
    lines = text.splitlines()
    output: list[str] = []
    in_fence = False

    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            output.append(line)
            continue

        if not in_fence and TABLE_ROW_RE.match(line):
            if output and output[-1].strip() and not TABLE_ROW_RE.match(output[-1]):
                output.append("")
            output.append(line)
            next_line = lines[index + 1] if index + 1 < len(lines) else ""
            if next_line.strip() and not TABLE_ROW_RE.match(next_line):
                output.append("")
        else:
            output.append(line)

    return "\n".join(output)


def normalize_markdown(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = ensure_blank_lines_around_tables(text)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text.strip() + "\n"


def infer_category_tags(path: Path, title: str, body: str = "") -> tuple[str, list[str]]:
    strong = f"{path.stem} {title}".lower()
    haystack = strong
    has_signal = bool(re.search(
        r"机器人|具身|机器狗|人形|yushu|绝影|go2|x30|bumi|g1|灵巧手|"
        r"ai|gpu|算力|大模型|agent|模型|nvidia|a100|h20|4090|"
        r"ceph|openstack|kubernetes|k8s|存储|服务器|数据中心|公有云|私有云|网络|运维|sre|"
        r"招聘|面试|简历|jd|候选人|职业|"
        r"客户|需求|方案|调研|售前|合作|产品规划|路线图|"
        r"复盘|思考|决策|方法论|实践", strong, re.I))
    if not has_signal:
        haystack = f"{strong} {body[:1200]}".lower()
    tags: list[str] = []
    rules = [
        (r"机器人|具身|机器狗|人形|yushu|绝影|go2|x30|bumi|g1|灵巧手", ["机器人", "具身智能"]),
        (r"ai|gpu|算力|大模型|agent|模型|推理|训练|nvidia|a100|h20|4090", ["AI", "算力"]),
        (r"ceph|openstack|kubernetes|k8s|存储|服务器|数据中心|公有云|私有云|网络|运维|sre", ["云计算", "基础设施"]),
        (r"招聘|面试|简历|jd|候选人|职业", ["招聘", "职业发展"]),
        (r"客户|需求|方案|调研|售前|合作|产品规划|路线图", ["解决方案", "售前"]),
        (r"复盘|思考|决策|方法论|实践", ["方法论", "复盘"]),
    ]
    for pattern, matched_tags in rules:
        if re.search(pattern, haystack, re.I):
            for tag in matched_tags:
                if tag not in tags:
                    tags.append(tag)

    if re.search(r"机器人|具身|机器狗|人形", haystack):
        category = "具身智能"
    elif re.search(r"ai|gpu|算力|大模型|agent|模型", haystack):
        category = "AI 基础设施"
    elif re.search(r"ceph|openstack|kubernetes|k8s|存储|数据中心|公有云|运维", haystack):
        category = "云原生与基础设施"
    elif re.search(r"招聘|面试|简历|jd|职业", haystack):
        category = "职业发展"
    else:
        category = "技术文章"
    return category, (tags or ["技术文章"])[:6]


def make_slug(path: Path, title: str, date: datetime | None, include_date: bool = True) -> str:
    stem = re.sub(r"^\d{8}[-_ ]*", "", path.stem)
    source = stem or title
    if _pelican_slugify is not None:
        slug = _pelican_slugify(source)
    else:
        slug = source.lower()
    slug = slug.replace("_", "-")
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", slug, flags=re.UNICODE)
    slug = re.sub(r"-{2,}", "-", slug).strip("-_").lower()
    if not slug:
        slug = "article-" + hashlib.md5(source.encode("utf-8")).hexdigest()[:8]
    if date and include_date:
        date_prefix = date.strftime("%Y%m%d")
        if not slug.startswith(date_prefix):
            slug = f"{date_prefix}-{slug}"
    return slug[:110].rstrip("-")


def local_image_to_data_uri(src: str, base_dir: Path) -> str | None:
    try:
        src_path = Path(src)
        if src.startswith("file://"):
            src_path = Path(src[7:])
        if not src_path.is_absolute():
            src_path = base_dir / src_path
        if not src_path.is_file():
            return None
        mime = mimetypes.guess_type(src_path.name)[0] or "application/octet-stream"
        encoded = base64.b64encode(src_path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{encoded}"
    except Exception:
        return None


def copy_local_images(markdown: str, source: Path, slug: str, project_root: Path) -> str:
    """复制相对路径图片到 content/images/<slug>/，并改写为站点绝对路径。"""
    targets_dir = project_root / "content" / "images" / slug

    def repl(match: re.Match[str]) -> str:
        alt, src = match.group(1), match.group(2)
        if re.match(r"^(https?:|data:|mailto:|#|/)", src, re.I):
            return match.group(0)
        src_clean = src.split("?", 1)[0].split("#", 1)[0]
        candidate = (source.parent / src_clean).resolve()
        if not candidate.is_file():
            # HTML 中有时图片是相对于项目根目录 / 共享目录
            candidate = (source.parent.parent / src_clean).resolve()
        if not candidate.is_file():
            return match.group(0)
        targets_dir.mkdir(parents=True, exist_ok=True)
        target = targets_dir / candidate.name
        if not target.exists():
            target.write_bytes(candidate.read_bytes())
        return f"![{alt}](/images/{slug}/{candidate.name})"

    return re.sub(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)", repl, markdown)


def generate_summary(markdown: str, limit: int = 180) -> str:
    text = markdown
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\|[^\n]*\|", " ", text)
    text = clean_inline_markdown(text)
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


def build_metadata(
    *, title: str, slug: str, date: datetime, category: str, tags: Iterable[str],
    summary: str, status: str, kind: str,
) -> str:
    lines = [
        f"Title: {title}",
        f"Slug: {slug}",
        f"Date: {date.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Authors: {DEFAULT_AUTHOR}",
        f"Status: {status}",
    ]
    if kind == "article":
        lines.append(f"Category: {category}")
        tag_text = ", ".join(dict.fromkeys(t for t in tags if t.strip()))
        lines.append(f"Tags: {tag_text}")
    if summary:
        lines.append(f"Summary: {summary}")
    return "\n".join(lines) + "\n\n"


def read_source(path: Path) -> tuple[str, str, dict[str, str]]:
    suffix = path.suffix.lower()
    if suffix in {".md", ".markdown"}:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        return extract_markdown_title_and_body(raw)
    if suffix in {".html", ".htm"}:
        raw = path.read_text(encoding="utf-8", errors="replace")
        return html_to_markdown(raw, path)
    if suffix == ".txt":
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        title, body, meta = extract_markdown_title_and_body(raw)
        return title or title_from_filename(path), body, meta
    if suffix == ".docx":
        return docx_to_markdown(path)
    raise ValueError(f"不支持的文件类型：{path.suffix}")


def collect_sources(source: Path, recursive: bool) -> list[Path]:
    if not source.exists():
        raise FileNotFoundError(f"源目录不存在：{source}")
    iterator = source.rglob("*") if recursive else source.glob("*")
    files = []
    for path in iterator:
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        if any(part in EXCLUDED_DIRS or part.startswith(".") for part in path.relative_to(source).parts):
            continue
        files.append(path)
    return sorted(files)


def parse_tags(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [x.strip() for x in re.split(r"[,，;；]", raw) if x.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="把文章转换成 Pelican Markdown 格式（自动生成 metadata、slug、摘要和标签）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  scripts/import_article.py 文章A.md 文章B.html\n"
            "  scripts/import_article.py --all --source ~/Documents/sqlAI\n"
            "  scripts/import_article.py --all --status draft --dry-run\n"
            "  scripts/import_article.py --kind page --output content/pages 简历.md\n"
        ),
    )
    parser.add_argument("files", nargs="*", type=Path, help="要导入的文件；也可以配合 --all")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE, help=f"源目录（默认：{DEFAULT_SOURCE}）")
    parser.add_argument("--output", type=Path, help="输出目录；默认 article: content/articles, page: content/pages")
    parser.add_argument("--kind", choices=["article", "page"], default="article", help="导入为文章或独立页面")
    parser.add_argument("--all", action="store_true", help="导入 --source 下的全部受支持文件（默认不递归）")
    parser.add_argument("--recursive", action="store_true", help="配合 --all 递归扫描子目录")
    parser.add_argument("--category", help="覆盖自动分类")
    parser.add_argument("--tags", help="覆盖自动标签，逗号分隔，例如：机器人,具身智能")
    parser.add_argument("--status", choices=["published", "draft"], default="published", help="Pelican 状态（默认 published）")
    parser.add_argument("--slug", help="覆盖自动生成的 slug")
    parser.add_argument("--date", help="覆盖日期，格式 YYYY-MM-DD")
    parser.add_argument("--force", action="store_true", help="即使目标文件已存在也覆盖")
    parser.add_argument("--dry-run", action="store_true", help="只显示将要执行的操作，不写文件")
    parser.add_argument("--list", action="store_true", help="只列出可导入文件")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent.parent
    output_dir = args.output or (project_root / "content" / ("articles" if args.kind == "article" else "pages"))
    state_path = project_root / "content" / ".import-state.json"

    sources: list[Path] = []
    if args.all:
        sources.extend(collect_sources(args.source.resolve(), args.recursive))
    sources.extend(p.resolve() for p in args.files)
    # 去重并保持顺序
    sources = list(dict.fromkeys(sources))

    if not sources:
        parser.print_help()
        return 2

    if args.list:
        for src in sources:
            print(src)
        return 0

    state: dict[str, dict[str, str]] = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            state = {}

    imported = skipped = failed = 0
    for src in sources:
        try:
            if not src.exists() or not src.is_file():
                raise FileNotFoundError(src)
            if src.suffix.lower() not in SUPPORTED_EXTENSIONS:
                raise ValueError(f"不支持的文件类型：{src.suffix}")

            digest = sha256_file(src)
            old = state.get(str(src), {})
            old_output = Path(old.get("output", "")) if old.get("output") else None
            if old.get("sha256") == digest and old_output and old_output.exists() and not args.force:
                skipped += 1
                print(f"[跳过] {src.name}（未变化）")
                continue

            title, body, meta = read_source(src)
            title = sanitize_text(normalize_title(title or title_from_filename(src)))
            body = sanitize_text(body)
            meta = {key: sanitize_text(value) for key, value in meta.items()}
            date = extract_date_from_filename(src)
            if args.date:
                try:
                    date = datetime.strptime(args.date, "%Y-%m-%d")
                except ValueError:
                    raise ValueError(f"--date 格式应为 YYYY-MM-DD：{args.date}")
            if not date and meta.get("date"):
                try:
                    date = datetime.fromisoformat(meta["date"].replace("Z", "+00:00")).replace(tzinfo=None)
                except ValueError:
                    date = None
            if not date:
                date = datetime.fromtimestamp(src.stat().st_mtime)

            default_category, default_tags = infer_category_tags(src, title, body)
            category = sanitize_text(args.category or meta.get("category") or default_category)
            tags = [sanitize_text(tag) for tag in (parse_tags(args.tags) or parse_tags(meta.get("tags")) or default_tags)]
            slug = args.slug or make_slug(src, title, date, include_date=(args.kind == "article"))
            summary = sanitize_text(clean_inline_markdown(meta.get("summary", "")) or generate_summary(body))

            # 本地相对路径图片复制到 content/images/<slug>/
            if args.kind == "article":
                body = copy_local_images(body, src, slug, project_root)

            metadata = build_metadata(
                title=title, slug=slug, date=date, category=category, tags=tags,
                summary=summary, status=args.status, kind=args.kind,
            )
            output_path = output_dir / f"{slug}.md"
            content = metadata + normalize_markdown(body)

            print(f"[{'预览' if args.dry_run else '导入'}] {src.name} -> {output_path.relative_to(project_root)}")
            print(f"        标题：{title}")
            print(f"        标签：{', '.join(tags)} | 分类：{category} | 日期：{date:%Y-%m-%d}")

            if not args.dry_run:
                output_dir.mkdir(parents=True, exist_ok=True)
                output_path.write_text(content, encoding="utf-8")
                state[str(src)] = {
                    "sha256": digest,
                    "output": str(output_path),
                    "imported_at": datetime.now().isoformat(timespec="seconds"),
                    "title": title,
                }
            imported += 1
        except Exception as exc:
            failed += 1
            eprint(f"[失败] {src}: {exc}")

    if not args.dry_run:
        content_root = project_root / "content"
        content_root.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n完成：导入 {imported} 篇，跳过 {skipped} 篇，失败 {failed} 篇。")
    if args.dry_run:
        print("这是 --dry-run，未写入任何文件。")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
