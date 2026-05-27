"""
CSV 高亮加载器

从 KoodoReader 导出的 CSV 文件中加载高亮，按 bookName 分组。
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator


@dataclass(frozen=True)
class Highlight:
    """单条高亮记录"""
    csv_file: str
    source_key: str
    fingerprint: str
    text: str
    chapter_title: str
    chapter_index: int
    chapter_href: str
    preview_text: str
    range_start: int
    range_end: int
    book_name: str
    export_date: str


def clean(value) -> str:
    """清理字符串值"""
    return "" if value is None else str(value).strip()


def normalize_text(text: str) -> str:
    """归一化文本用于比较"""
    import html
    text = html.unescape(text or "")
    text = text.replace("\xa0", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip().casefold()


def parse_json_field(raw: str) -> dict:
    """解析 JSON 字段"""
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}


def build_highlight_fingerprint(
    source_key: str,
    book_name: str,
    chapter_title: str,
    chapter_href: str,
    range_start: int,
    range_end: int,
    text: str,
) -> str:
    """构建高亮的唯一指纹"""
    payload = "|".join([
        clean(source_key),
        normalize_text(book_name),
        normalize_text(chapter_title),
        clean(chapter_href),
        str(range_start),
        str(range_end),
        normalize_text(text),
    ])
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def parse_highlight_row(row: dict, csv_file: str) -> Highlight | None:
    """解析单行 CSV 数据为 Highlight 对象"""
    text = clean(row.get("text"))
    book_name = clean(row.get("bookName"))
    chapter_title = clean(row.get("chapterTitle") or row.get("chapter"))
    
    if not text or not chapter_title or not book_name:
        return None
    
    cfi = parse_json_field(row.get("cfi"))
    char_range = parse_json_field(row.get("range")).get("characterRange") or {}
    chapter_href = clean(cfi.get("chapterHref"))
    range_start = int(char_range.get("start") or 0)
    range_end = int(char_range.get("end") or 0)
    source_key = clean(row.get("key"))
    
    fingerprint = build_highlight_fingerprint(
        source_key,
        book_name,
        chapter_title,
        chapter_href,
        range_start,
        range_end,
        text,
    )
    
    return Highlight(
        csv_file=csv_file,
        source_key=source_key,
        fingerprint=fingerprint,
        text=text.strip(),
        chapter_title=chapter_title,
        chapter_index=int(clean(row.get("chapterIndex")) or 0),
        chapter_href=chapter_href,
        preview_text=clean(cfi.get("text")),
        range_start=range_start,
        range_end=range_end,
        book_name=book_name,
        export_date=clean(row.get("date")),
    )


def iter_highlights(csv_path: Path) -> Iterator[Highlight]:
    """迭代 CSV 文件中的所有高亮"""
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            highlight = parse_highlight_row(row, csv_path.name)
            if highlight is not None:
                yield highlight


def load_highlights_grouped(csv_path: Path) -> dict[str, list[Highlight]]:
    """
    加载 CSV 文件中的高亮，按 bookName 分组
    
    Args:
        csv_path: CSV 文件路径
        
    Returns:
        {bookName: [Highlight, ...]} 的字典
    """
    grouped: dict[str, list[Highlight]] = {}
    
    for highlight in iter_highlights(csv_path):
        if highlight.book_name not in grouped:
            grouped[highlight.book_name] = []
        grouped[highlight.book_name].append(highlight)
    
    return grouped


def load_all_highlights(csv_path: Path) -> list[Highlight]:
    """
    加载 CSV 文件中的所有高亮（不分组）
    
    Args:
        csv_path: CSV 文件路径
        
    Returns:
        Highlight 列表
    """
    return list(iter_highlights(csv_path))


def get_book_names(csv_path: Path) -> list[str]:
    """
    获取 CSV 文件中所有不重复的 bookName
    
    Args:
        csv_path: CSV 文件路径
        
    Returns:
        bookName 列表（按首次出现顺序）
    """
    seen: set[str] = set()
    names: list[str] = []
    
    for highlight in iter_highlights(csv_path):
        if highlight.book_name not in seen:
            seen.add(highlight.book_name)
            names.append(highlight.book_name)
    
    return names


if __name__ == "__main__":
    import sys
    from pathlib import Path
    
    if len(sys.argv) < 2:
        print("Usage: python -m new_economist.csv_loader <csv_path>")
        sys.exit(1)
    
    csv_path = Path(sys.argv[1])
    if not csv_path.exists():
        print(f"File not found: {csv_path}")
        sys.exit(1)
    
    grouped = load_highlights_grouped(csv_path)
    
    print(f"Loaded {sum(len(v) for v in grouped.values())} highlights from {len(grouped)} books:\n")
    
    for book_name, highlights in grouped.items():
        print(f"  [{len(highlights):3d}] {book_name}")
