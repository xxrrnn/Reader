"""
主流程编排模块

串联 CSV 处理 -> 文章匹配 -> 音频提取 -> Anki 导入 的完整流程。
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

from shared.common.paths import BOOK_ROOT, NEW_ECONOMIST_DATA_DIR

from new_economist.csv_loader import (
    Highlight,
    load_highlights_grouped,
    normalize_text,
)
from new_economist.state import State, build_record_entry
from new_economist.book_track_cache import (
    BookTrackCache,
    get_or_create_cache,
    validate_order_consistency,
)
from new_economist.article_track_finder import Track, discover_tracks
from new_economist.track_matcher import build_and_cache_book_mapping
from new_economist.audio_extractor import (
    extract_sentence_clip,
    generate_clip_filename,
    AUDIO_CACHE_DIR,
)
from new_economist.anki_exporter import (
    DECK_NAME,
    store_media_file,
    build_example_html,
    build_blanked_example,
    add_or_update_word_to_anki,
    build_anki_tags,
    get_word_info_cached,
    ensure_anki_ready,
)

if TYPE_CHECKING:
    from new_economist.epub_parser import Article

CSV_DIR = NEW_ECONOMIST_DATA_DIR / "csv"

MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def issue_code_from_book_name(book_name: str) -> str | None:
    """从书名提取期刊代码"""
    match = re.search(r"\[([A-Za-z]{3})\s+(\d{1,2})(?:st|nd|rd|th)?\s+(\d{4})\]", book_name)
    if match:
        month = MONTH_MAP.get(match.group(1).lower())
        if month is None:
            return None
        day = int(match.group(2))
        year = int(match.group(3))
        return f"{year:04d}{month:02d}{day:02d}"
    
    numeric_match = re.search(r"(\d{4})[._-](\d{2})[._-](\d{2})", book_name)
    if numeric_match:
        year = int(numeric_match.group(1))
        month = int(numeric_match.group(2))
        day = int(numeric_match.group(3))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"{year:04d}{month:02d}{day:02d}"
    
    return None


def issue_code_from_export_date(export_date: str) -> str | None:
    """从导出日期提取期刊代码"""
    if not export_date:
        return None
    digits = re.sub(r"[^\d]", "", export_date)
    return digits[:8] if len(digits) >= 8 else None


def discover_issue_dir(book_name: str, export_date: str) -> tuple[str, Path]:
    """发现期刊目录"""
    issue_code = issue_code_from_book_name(book_name) or issue_code_from_export_date(export_date)
    if not issue_code:
        raise FileNotFoundError(f"Cannot derive issue code from: {book_name!r} / {export_date!r}")
    
    candidates = [
        BOOK_ROOT / f"{issue_code}.epub",
        *sorted(BOOK_ROOT.glob(f"{issue_code}*")),
    ]
    
    for candidate in candidates:
        if candidate.exists() and candidate.is_dir():
            return issue_code, candidate
    
    raise FileNotFoundError(f"Issue directory not found for {book_name}")


def discover_epub_path(issue_dir: Path, issue_code: str) -> Path:
    """发现 EPUB 文件"""
    preferred = issue_dir / f"{issue_code}.epub.epub"
    if preferred.exists():
        return preferred
    
    epub_files = sorted(issue_dir.glob("*.epub"))
    if epub_files:
        return epub_files[0]
    
    raise FileNotFoundError(f"No EPUB file found in {issue_dir}")


class IssueContext:
    """期刊上下文"""
    
    def __init__(
        self,
        book_name: str,
        issue_code: str,
        issue_dir: Path,
        epub_path: Path,
        tracks: list[Track],
        articles: list["Article"],
        track_cache: BookTrackCache,
    ):
        self.book_name = book_name
        self.issue_code = issue_code
        self.issue_dir = issue_dir
        self.epub_path = epub_path
        self.tracks = tracks
        self.articles = articles
        self.track_cache = track_cache
        
        # 构建查找表
        self._article_by_source: dict[str, "Article"] = {
            a.source_file: a for a in articles
        }
        self._article_by_title: dict[str, "Article"] = {}
        for a in articles:
            self._article_by_title[normalize_text(a.title)] = a
            if hasattr(a, 'kicker') and a.kicker:
                self._article_by_title[normalize_text(a.kicker)] = a
            if hasattr(a, 'subtitle') and a.subtitle:
                self._article_by_title[normalize_text(a.subtitle)] = a
    
    def find_article(self, highlight: Highlight) -> "Article | None":
        """根据高亮找到对应的文章"""
        # 优先使用 chapter_href
        if highlight.chapter_href and highlight.chapter_href in self._article_by_source:
            return self._article_by_source[highlight.chapter_href]
        
        # 使用标题匹配
        title_norm = normalize_text(highlight.chapter_title)
        if title_norm in self._article_by_title:
            return self._article_by_title[title_norm]
        
        # 模糊匹配
        for article in self.articles:
            if normalize_text(article.title) == title_norm:
                return article
        
        return None
    
    def get_track_for_article(self, article: "Article") -> Track | None:
        """获取文章对应的音轨"""
        track_path = self.track_cache.get_track_for_article(article.source_file)
        if track_path:
            for track in self.tracks:
                if str(track.path) == track_path:
                    return track
        return None


def build_issue_context(
    book_name: str,
    export_date: str,
    cache: dict[str, IssueContext],
    verbose: bool = False,
) -> IssueContext:
    """构建期刊上下文"""
    from new_economist.epub_parser import load_articles
    
    issue_code = issue_code_from_book_name(book_name) or issue_code_from_export_date(export_date)
    if not issue_code:
        raise FileNotFoundError(f"Cannot build issue context for {book_name}")
    
    if issue_code in cache:
        return cache[issue_code]
    
    issue_code, issue_dir = discover_issue_dir(book_name, export_date)
    epub_path = discover_epub_path(issue_dir, issue_code)
    tracks = discover_tracks(issue_dir)
    articles = load_articles(epub_path)
    
    # 获取或构建匹配缓存
    track_cache, is_new = get_or_create_cache(issue_code, book_name, epub_path, issue_dir)
    
    if is_new or not track_cache.articles:
        # 需要构建匹配
        if verbose:
            print(f"[Pipeline] Building track mapping for {book_name}...")
        track_cache = build_and_cache_book_mapping(
            issue_code, book_name, epub_path, articles, tracks, verbose
        )
    
    context = IssueContext(
        book_name=book_name,
        issue_code=issue_code,
        issue_dir=issue_dir,
        epub_path=epub_path,
        tracks=tracks,
        articles=articles,
        track_cache=track_cache,
    )
    
    cache[issue_code] = context
    return context


def find_sentence_for_highlight(
    highlight: Highlight,
    article: "Article",
) -> str:
    """为高亮找到完整的句子"""
    from new_economist.epub_parser import normalize_text as epub_normalize
    
    needle = normalize_text(highlight.text)
    if not needle:
        raise LookupError(f"Empty highlight text")
    
    # 构建候选句子
    candidates: list[tuple[str, str]] = []  # (原文, 归一化)
    
    # 标题等
    for text in [article.title, getattr(article, 'subtitle', ''), getattr(article, 'kicker', '')]:
        if text:
            candidates.append((text, normalize_text(text)))
    
    # 段落中的句子
    for para in getattr(article, 'paragraphs', []):
        sentences = split_into_sentences(para)
        for sent in sentences:
            candidates.append((sent, normalize_text(sent)))
    
    # 精确匹配
    for original, normalized in candidates:
        if needle in normalized:
            return original
    
    # 模糊匹配
    try:
        from rapidfuzz import fuzz
        best_score = 0
        best_sentence = ""
        for original, normalized in candidates:
            score = fuzz.partial_ratio(needle, normalized)
            if score > best_score:
                best_score = score
                best_sentence = original
        
        if best_score >= 70:
            return best_sentence
    except ImportError:
        pass
    
    raise LookupError(f"Cannot find sentence for: {highlight.text}")


def split_into_sentences(text: str) -> list[str]:
    """将文本分割为句子"""
    import re
    
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return []
    
    ABBREVIATIONS = {
        "mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.", "st.",
        "vs.", "etc.", "e.g.", "i.e.", "u.s.", "u.k.", "no.",
    }
    
    sentences: list[str] = []
    start = 0
    idx = 0
    
    while idx < len(text):
        char = text[idx]
        if char not in ".?!":
            idx += 1
            continue
        
        end = idx + 1
        while end < len(text) and text[end] in "\"'\u2019\u2018)]}":
            end += 1
        
        fragment = text[start:end].strip()
        last_token = fragment.split()[-1].lower() if fragment.split() else ""
        
        next_index = end
        while next_index < len(text) and text[next_index].isspace():
            next_index += 1
        next_char = text[next_index] if next_index < len(text) else ""
        
        should_break = False
        if char in "?!":
            should_break = True
        elif next_char == "":
            should_break = True
        elif last_token not in ABBREVIATIONS and (
            next_char.isupper() or next_char.isdigit() or next_char in "\"\u2018\u2019(["
        ):
            should_break = True
        
        if should_break:
            sentences.append(fragment)
            start = next_index
            idx = next_index
            continue
        
        idx = end
    
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    
    return sentences or [text]


class EconomistPipeline:
    """经济学人导入流水线"""
    
    def __init__(
        self,
        csv_path: Path | None = None,
        deck_name: str = DECK_NAME,
        use_tts_fallback: bool = True,
        verbose: bool = False,
        limit: int | None = None,
    ):
        self.csv_path = csv_path
        self.deck_name = deck_name
        self.use_tts_fallback = use_tts_fallback
        self.verbose = verbose
        self.limit = limit
        
        self.state = State.load()
        self.issue_cache: dict[str, IssueContext] = {}
        self.word_cache: dict[str, dict] = self.state.word_info_cache
        self.stored_clips: set[str] = set()
        
        self._tts = None
    
    @property
    def tts(self):
        """懒加载 TTS"""
        if self._tts is None and self.use_tts_fallback:
            from new_economist.tts_fallback import create_tts_fallback
            self._tts = create_tts_fallback()
        return self._tts
    
    def run(self, csv_path: Path | None = None) -> dict:
        """
        运行完整流水线
        
        Args:
            csv_path: CSV 文件路径（可选，覆盖初始化时的路径）
            
        Returns:
            统计信息
        """
        csv_path = csv_path or self.csv_path
        if csv_path is None:
            # 使用默认 CSV 目录中的最新文件
            csv_files = sorted(CSV_DIR.glob("*.csv"))
            if not csv_files:
                raise FileNotFoundError(f"No CSV files found in {CSV_DIR}")
            csv_path = csv_files[-1]
        
        if not csv_path.exists():
            raise FileNotFoundError(f"CSV not found: {csv_path}")
        
        # 确保 Anki 准备就绪
        if not ensure_anki_ready(self.deck_name):
            raise RuntimeError("Anki is not ready")
        
        # 加载高亮
        highlights_by_book = load_highlights_grouped(csv_path)
        
        stats = {
            "total_highlights": 0,
            "new_highlights": 0,
            "imported": 0,
            "skipped": 0,
            "failed": 0,
            "tts_fallback": 0,
        }
        
        for book_name, highlights in highlights_by_book.items():
            if self.limit is not None and stats["imported"] >= self.limit:
                break
            
            stats["total_highlights"] += len(highlights)
            
            # 过滤已导入的
            new_highlights = [
                h for h in highlights
                if not self.state.is_imported(h.fingerprint, h.chapter_href, h.text)
            ]
            stats["new_highlights"] += len(new_highlights)
            
            if not new_highlights:
                continue
            
            print(f"\n[Book] {book_name}: {len(new_highlights)} new highlights")
            
            try:
                issue = build_issue_context(
                    book_name,
                    new_highlights[0].export_date,
                    self.issue_cache,
                    self.verbose,
                )
            except (FileNotFoundError, Exception) as e:
                print(f"[Skip] {type(e).__name__}: {e}")
                stats["skipped"] += len(new_highlights)
                continue
            
            # 按单词分组
            by_word: dict[str, list[tuple[Highlight, "Article", str]]] = defaultdict(list)
            
            for highlight in new_highlights:
                article = issue.find_article(highlight)
                if article is None:
                    print(f"[Skip] Article not found: {highlight.chapter_title}")
                    stats["skipped"] += 1
                    continue
                
                try:
                    sentence = find_sentence_for_highlight(highlight, article)
                except LookupError as e:
                    print(f"[Skip] {e}")
                    stats["skipped"] += 1
                    continue
                
                by_word[(highlight.text, book_name)].append((highlight, article, sentence))
            
            # 处理每个单词
            for (word, _), items in by_word.items():
                if self.limit is not None and stats["imported"] >= self.limit:
                    break
                success = self._process_word(word, items, issue)
                if success:
                    stats["imported"] += len(items)
                else:
                    stats["failed"] += len(items)
        
        self.state.save()
        return stats
    
    def _process_word(
        self,
        word: str,
        items: list[tuple[Highlight, "Article", str]],
        issue: IssueContext,
    ) -> bool:
        """处理单个单词的所有高亮"""
        sample_highlight, sample_article, sample_sentence = items[0]
        
        # 获取单词信息（带超时保护）
        try:
            word_info = get_word_info_cached(word, sample_sentence, self.word_cache)
        except Exception as e:
            print(f"[Dict] Failed to get word info for {word!r}: {e}")
            word_info = {"word": word, "partOfSpeech": [{"wordPrototype": word, "type": "", "pronunciationUK": {"phonetic": "", "pronUrl": ""}, "pronunciationUS": {"phonetic": "", "pronUrl": ""}, "definitions": [], "phrases": [], "phraseDefinitions": []}]}
        prototype = (
            (word_info.get("partOfSpeech") or [{}])[0].get("wordPrototype")
            or word_info.get("word")
            or word
        )
        
        examples_html_parts: list[str] = []
        blanked_html_parts: list[str] = []
        successful: list[tuple[Highlight, "Article", str, str, Track | None]] = []
        
        for highlight, article, sentence in items:
            # 提取音频
            clip_name, track = self._extract_audio(highlight, article, sentence, issue)
            
            # 构建 HTML
            meta_name = f"{highlight.book_name} - {highlight.chapter_title}"
            
            examples_html_parts.append(build_example_html(
                sentence,
                word,
                highlight.book_name,
                highlight.chapter_title,
                clip_name or "",
            ))
            
            blanked_html_parts.append(build_blanked_example(
                sentence,
                word,
                meta_name,
            ))
            
            successful.append((highlight, article, sentence, clip_name or "", track))
        
        if not successful:
            return False
        
        # 构建 tag
        anki_tags = build_anki_tags(issue.issue_code, prototype)
        
        # 添加到 Anki
        ok = add_or_update_word_to_anki(
            self.deck_name,
            word_info,
            "".join(examples_html_parts),
            "".join(blanked_html_parts),
            "",
            sample_sentence,
            sample_highlight.book_name,
            anki_tags=anki_tags,
        )
        
        if not ok:
            print(f"[Skip] Anki update failed for {word}")
            return False
        
        # 记录导入，立即保存（防止崩溃时数据丢失）
        for highlight, article, sentence, clip_name, track in successful:
            record = build_record_entry(
                highlight.csv_file,
                highlight.source_key,
                highlight.book_name,
                highlight.chapter_title,
                highlight.chapter_href,
                highlight.text,
                sentence,
                prototype,
                issue.issue_code,
                article.source_file,
                article.title,
                clip_name,
                str(track.path) if track else "",
            )
            self.state.mark_imported(highlight.fingerprint, record, auto_save=True)
        
        return True
    
    def _extract_audio(
        self,
        highlight: Highlight,
        article: "Article",
        sentence: str,
        issue: IssueContext,
    ) -> tuple[str | None, Track | None]:
        """提取音频片段"""
        track = issue.get_track_for_article(article)
        
        if track is None:
            if self.verbose:
                print(f"[Audio] No track for: {article.title[:40]}")
            return self._try_tts_fallback(sentence, highlight)
        
        # 生成文件名
        clip_name = generate_clip_filename(highlight.fingerprint, sentence)
        clip_path = AUDIO_CACHE_DIR / clip_name
        
        # 检查缓存
        if clip_path.exists():
            if clip_name not in self.stored_clips:
                if store_media_file(clip_path, clip_name):
                    self.stored_clips.add(clip_name)
            return clip_name, track
        
        # 提取音频
        try:
            result = extract_sentence_clip(
                track.path,
                sentence,
                clip_path,
                highlight.text,
            )
        except Exception as e:
            if self.verbose:
                print(f"[Audio] Exception: {e}")
            result = None
        
        if result is None or not clip_path.exists():
            if self.verbose:
                print(f"[Audio] Extraction failed: {highlight.text[:30]}")
            return self._try_tts_fallback(sentence, highlight)
        
        # 存储到 Anki
        if store_media_file(clip_path, clip_name):
            self.stored_clips.add(clip_name)
            return clip_name, track
        
        return None, track
    
    def _try_tts_fallback(
        self,
        sentence: str,
        highlight: Highlight,
    ) -> tuple[str | None, None]:
        """尝试 TTS 兜底"""
        if not self.use_tts_fallback or self.tts is None:
            return None, None
        
        clip_name = f"tts_{generate_clip_filename(highlight.fingerprint, sentence)}"
        clip_path = AUDIO_CACHE_DIR / clip_name
        
        try:
            if clip_path.exists() or self.tts.synthesize_to_mp3(sentence, clip_path):
                if store_media_file(clip_path, clip_name):
                    self.stored_clips.add(clip_name)
                    return clip_name, None
        except Exception as e:
            print(f"[TTS] Error: {e}")
        
        return None, None


def main():
    """主入口"""
    import argparse
    
    parser = argparse.ArgumentParser(
        description="经济学人高亮导入 Anki"
    )
    parser.add_argument("--csv", type=Path, help="CSV 文件路径")
    parser.add_argument("--deck", type=str, default=DECK_NAME, help="Anki 牌组名称")
    parser.add_argument("--no-tts", action="store_true", help="禁用 TTS 兜底")
    parser.add_argument("--limit", type=int, default=None, help="最多导入的单词数量")
    parser.add_argument("--verbose", "-v", action="store_true", help="详细输出")
    
    args = parser.parse_args()
    
    pipeline = EconomistPipeline(
        csv_path=args.csv,
        deck_name=args.deck,
        use_tts_fallback=not args.no_tts,
        verbose=args.verbose,
        limit=args.limit,
    )
    
    stats = pipeline.run()
    
    print(f"\n{'='*50}")
    print(f"Total highlights: {stats['total_highlights']}")
    print(f"New highlights: {stats['new_highlights']}")
    print(f"Imported: {stats['imported']}")
    print(f"Skipped: {stats['skipped']}")
    print(f"Failed: {stats['failed']}")


if __name__ == "__main__":
    main()
