from __future__ import annotations

import argparse
import html
import json
import re
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable
from xml.etree import ElementTree as ET

if __package__ in {None, ""}:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.common.paths import BOOK_ROOT

DEFAULT_EPUB_PATH = BOOK_ROOT / "20260321.epub" / "20260321.epub.epub"
XHTML_NS = {"xhtml": "http://www.w3.org/1999/xhtml"}
OPF_NS = {"opf": "http://www.idpf.org/2007/opf"}
PUNCT_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
    }
)
DATE_RE = re.compile(
    r"""
    ^
    (?:
        [A-Z][a-z]{2,9}\s+\d{1,2}(?:st|nd|rd|th)?(?:,\s*|\s+)\d{4}(?:\s+\d{1,2}:\d{2}(?:\s*[ap]\.?m\.?)?)?
        |
        \d{1,2}月\s*\d{1,2},\s*\d{4}(?:\s+\d{1,2}:\d{2}\s*(?:上午|下午|am|pm)?)?
        |
        \d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2})?
    )
    $
    """,
    re.IGNORECASE | re.VERBOSE,
)


@dataclass
class Article:
    source_file: str
    kicker: str
    title: str
    subtitle: str
    published_at: str
    paragraphs: list[str]

    @property
    def aliases(self) -> tuple[str, ...]:
        values = [self.kicker, self.title, self.subtitle]
        return tuple(value for value in values if value)

    @property
    def content(self) -> str:
        return "\n\n".join(self.paragraphs)


def normalize_text(text: str) -> str:
    text = html.unescape(text or "")
    text = text.replace("\xa0", " ")
    text = text.translate(PUNCT_TRANSLATION)
    text = re.sub(r"\s+", " ", text)
    return text.strip().casefold()


def text_content(element: ET.Element) -> str:
    raw = "".join(element.itertext())
    raw = html.unescape(raw).replace("\xa0", " ")
    return re.sub(r"\s+", " ", raw).strip()


def tag_name(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1].lower()


def is_noise_text(text: str) -> bool:
    lowered = normalize_text(text)
    if not lowered:
        return True
    if "this article was downloaded by calibre from" in lowered:
        return True
    if "绔犺妭鑿滃崟" in text or "涓昏彍鍗?" in text:
        return True
    return False


def looks_like_date(text: str) -> bool:
    text = re.sub(r"\s+", " ", html.unescape(text or "").replace("\xa0", " ")).strip()
    if not text or len(text) > 80:
        return False
    candidate = text.split("|", 1)[0].strip()
    return bool(DATE_RE.match(candidate))


def select_content_nodes(body: ET.Element) -> list[ET.Element]:
    children = list(body)
    hr_index = next((i for i, child in enumerate(children) if tag_name(child) == "hr"), -1)
    content_nodes = children[hr_index + 1 :] if hr_index >= 0 else children

    for node in content_nodes:
        if any(tag_name(child) == "h1" for child in list(node)):
            return list(node)

    return content_nodes


def parse_structured_article(nodes: list[ET.Element]) -> tuple[list[str], str, list[str]]:
    metadata: list[str] = []
    date_text = ""
    paragraphs: list[str] = []

    for node in nodes:
        text = text_content(node)
        if not text or text == "|" or is_noise_text(text):
            continue

        if date_text:
            paragraphs.append(text)
            continue

        if looks_like_date(text):
            date_text = text
            continue

        metadata.append(text)

    return metadata, date_text, paragraphs


def iter_spine_documents(zf: zipfile.ZipFile) -> Iterable[str]:
    root = ET.fromstring(zf.read("content.opf"))
    manifest: dict[str, str] = {}
    for item in root.findall(".//opf:manifest/opf:item", OPF_NS):
        item_id = item.attrib.get("id")
        href = item.attrib.get("href")
        media_type = item.attrib.get("media-type", "")
        if item_id and href and media_type == "application/xhtml+xml":
            manifest[item_id] = href

    for itemref in root.findall(".//opf:spine/opf:itemref", OPF_NS):
        href = manifest.get(itemref.attrib.get("idref", ""))
        if href and href.lower().endswith((".html", ".xhtml")):
            yield href


def parse_article(name: str, raw_bytes: bytes) -> Article | None:
    try:
        root = ET.fromstring(raw_bytes)
    except ET.ParseError:
        return None

    body = root.find("xhtml:body", XHTML_NS)
    if body is None:
        return None

    texts, date_text, paragraphs = parse_structured_article(select_content_nodes(body))
    if not date_text or len(texts) < 2 or not paragraphs:
        return None

    kicker = texts[0]
    title = texts[1]
    subtitle = " ".join(texts[2:]) if len(texts) >= 3 else ""
    return Article(
        source_file=name,
        kicker=kicker,
        title=title,
        subtitle=subtitle,
        published_at=date_text,
        paragraphs=paragraphs,
    )


def load_articles(epub_path: Path = DEFAULT_EPUB_PATH) -> list[Article]:
    with zipfile.ZipFile(epub_path) as zf:
        articles: list[Article] = []
        for name in iter_spine_documents(zf):
            article = parse_article(name, zf.read(name))
            if article is not None:
                articles.append(article)
        return articles


def find_article_by_title(title: str, epub_path: Path = DEFAULT_EPUB_PATH) -> Article:
    wanted = normalize_text(title)
    if not wanted:
        raise ValueError("title 不能为空")

    articles = load_articles(epub_path)
    for article in articles:
        if any(normalize_text(alias) == wanted for alias in article.aliases):
            return article

    raise LookupError(f"没有找到标题: {title}")


def get_article_content(title: str, epub_path: Path = DEFAULT_EPUB_PATH) -> str:
    return find_article_by_title(title, epub_path).content


def build_output(article: Article) -> str:
    parts = [article.kicker, article.title]
    if article.subtitle:
        parts.append(article.subtitle)
    if article.published_at:
        parts.append(article.published_at)
    parts.append("")
    parts.append(article.content)
    return "\n".join(parts).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="按标题从 Economist EPUB 中提取文章正文")
    parser.add_argument("title", nargs="?", help="可输入标题、小标题或副标题")
    parser.add_argument(
        "--epub",
        type=Path,
        default=DEFAULT_EPUB_PATH,
        help=f"EPUB 路径，默认: {DEFAULT_EPUB_PATH}",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 输出完整文章信息",
    )
    args = parser.parse_args()

    title = args.title or input("title: ").strip()
    article = find_article_by_title(title, args.epub)

    if args.json:
        print(json.dumps(asdict(article), ensure_ascii=False, indent=2))
        return

    print(build_output(article))


if __name__ == "__main__":
    main()
