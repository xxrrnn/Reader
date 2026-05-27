"""
文章-MP3 匹配工具

独立可运行的脚本，用于根据文章内容找到对应的 MP3 文件。
支持多轮渐进式搜索策略。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import TYPE_CHECKING

try:
    from rapidfuzz import fuzz
except ImportError:
    fuzz = None

if TYPE_CHECKING:
    from new_economist.epub_parser import Article


@dataclass(frozen=True)
class Track:
    """音轨信息"""
    path: Path
    number: int | None
    stem: str
    section: str
    label: str


@dataclass
class MatchResult:
    """匹配结果"""
    track: Track
    score: float
    method: str  # "filename" | "intro" | "ending" | "keywords" | "fuzzy"
    matched_text: str


STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "from", "as", "is", "was", "are", "were", "been",
    "be", "have", "has", "had", "do", "does", "did", "will", "would",
    "could", "should", "may", "might", "must", "shall", "can", "need",
    "that", "this", "these", "those", "it", "its", "they", "them", "their",
    "he", "she", "him", "her", "his", "we", "us", "our", "you", "your",
    "i", "me", "my", "who", "which", "what", "when", "where", "why", "how",
    "all", "each", "every", "both", "few", "more", "most", "other", "some",
    "such", "no", "not", "only", "same", "so", "than", "too", "very",
    "about", "after", "before", "between", "into", "through", "during",
    "above", "below", "under", "again", "further", "then", "once",
}


def normalize_text(text: str) -> str:
    """归一化文本用于比较"""
    import html
    text = html.unescape(text or "")
    text = text.replace("\xa0", " ")
    text = text.replace("'", "'").replace("'", "'")
    text = text.replace(""", '"').replace(""", '"')
    text = text.replace("–", "-").replace("—", "-")
    text = re.sub(r"\s+", " ", text)
    return text.strip().casefold()


def extract_keywords(text: str, top_n: int = 20) -> list[str]:
    """提取文本关键词，去除停用词"""
    words = re.findall(r"[a-z]+", text.lower())
    word_freq: dict[str, int] = {}
    for w in words:
        if len(w) > 2 and w not in STOPWORDS:
            word_freq[w] = word_freq.get(w, 0) + 1
    
    sorted_words = sorted(word_freq.items(), key=lambda x: -x[1])
    return [w for w, _ in sorted_words[:top_n]]


def parse_track(path: Path) -> Track:
    """解析 MP3 文件路径为 Track 对象"""
    match = re.match(r"^(?P<number>\d+)\s+(?P<rest>.+)$", path.stem)
    number = int(match.group("number")) if match else None
    stem = match.group("rest") if match else path.stem
    section = ""
    label = stem
    stem_parts = stem.split(" - ", 1)
    if len(stem_parts) == 2:
        section, label = stem_parts
    return Track(
        path=path,
        number=number,
        stem=stem,
        section=section.strip(),
        label=label.strip()
    )


def discover_tracks(audio_dir: Path) -> list[Track]:
    """发现目录下的所有 MP3 文件"""
    files = [parse_track(path) for path in audio_dir.rglob("*.mp3")]
    files.sort(key=lambda item: (item.number is None, item.number or 9999, item.path.name))
    return files


class ArticleTrackFinder:
    """文章-MP3 匹配器"""
    
    def __init__(self, tracks: list[Track], verbose: bool = False):
        self.tracks = tracks
        self.verbose = verbose
        self._transcript_cache: dict[Path, dict] = {}
    
    def find(self, article: "Article") -> MatchResult | None:
        """
        多轮搜索，返回最佳匹配结果
        
        搜索顺序：
        1. 文件名精确匹配
        2. Whisper 转写开头匹配
        3. 文章最后一段匹配
        4. 关键词密度匹配
        5. 模糊匹配兜底
        """
        # Round 1: 文件名精确匹配
        result = self._match_by_filename(article)
        if result and result.score >= 85:
            if self.verbose:
                print(f"  [Round 1] Filename match: SUCCESS (score: {result.score:.1f})")
            return result
        if self.verbose:
            best1 = f"{result.score:.1f}" if result else "0"
            print(f"  [Round 1] Filename match: FAILED (best: {best1})")
        
        # Round 2: 转写开头匹配
        result = self._match_by_intro(article)
        if result and result.score >= 80:
            if self.verbose:
                print(f"  [Round 2] Intro match: SUCCESS (score: {result.score:.1f})")
            return result
        if self.verbose:
            best2 = f"{result.score:.1f}" if result else "0"
            print(f"  [Round 2] Intro match: FAILED (best: {best2})")
        
        # Round 3: 文章最后一段匹配
        result = self._match_by_ending(article)
        if result and result.score >= 75:
            if self.verbose:
                print(f"  [Round 3] Ending match: SUCCESS (score: {result.score:.1f})")
            return result
        if self.verbose:
            best3 = f"{result.score:.1f}" if result else "0"
            print(f"  [Round 3] Ending match: FAILED (best: {best3})")
        
        # Round 4: 关键词密度匹配
        result = self._match_by_keywords(article)
        if result and result.score >= 60:
            if self.verbose:
                print(f"  [Round 4] Keywords match: SUCCESS (score: {result.score:.1f})")
            return result
        if self.verbose:
            best4 = f"{result.score:.1f}" if result else "0"
            print(f"  [Round 4] Keywords match: FAILED (best: {best4})")
        
        # Round 5: 模糊匹配兜底
        result = self._match_by_fuzzy(article)
        if result and result.score >= 70:
            if self.verbose:
                print(f"  [Round 5] Fuzzy match: SUCCESS (score: {result.score:.1f})")
            return result
        if self.verbose:
            best5 = f"{result.score:.1f}" if result else "0"
            print(f"  [Round 5] Fuzzy match: FAILED (best: {best5})")
        
        return None
    
    def _match_by_filename(self, article: "Article") -> MatchResult | None:
        """通过文件名匹配"""
        phrases = self._get_article_phrases(article)
        
        best: MatchResult | None = None
        for track in self.tracks:
            track_text = normalize_text(track.label)
            if not track_text:
                continue
            
            for phrase in phrases:
                phrase_norm = normalize_text(phrase)
                if not phrase_norm:
                    continue
                
                # 检查包含关系
                if phrase_norm in track_text or track_text in phrase_norm:
                    score = 100.0
                else:
                    # 计算相似度
                    score = SequenceMatcher(None, phrase_norm, track_text).ratio() * 100
                
                if best is None or score > best.score:
                    best = MatchResult(
                        track=track,
                        score=score,
                        method="filename",
                        matched_text=phrase[:100]
                    )
        
        return best
    
    def _match_by_intro(self, article: "Article") -> MatchResult | None:
        """通过转写开头匹配"""
        phrases = self._get_article_phrases(article)
        
        best: MatchResult | None = None
        for track in self.tracks:
            intro_text = self._load_intro_transcript(track)
            if not intro_text:
                continue
            
            intro_norm = normalize_text(intro_text)
            
            for phrase in phrases:
                phrase_norm = normalize_text(phrase)
                if not phrase_norm:
                    continue
                
                if phrase_norm in intro_norm:
                    score = 100.0
                elif fuzz:
                    score = fuzz.partial_ratio(phrase_norm, intro_norm)
                else:
                    score = SequenceMatcher(None, phrase_norm, intro_norm).ratio() * 100
                
                if best is None or score > best.score:
                    best = MatchResult(
                        track=track,
                        score=score,
                        method="intro",
                        matched_text=phrase[:100]
                    )
        
        return best
    
    def _match_by_ending(self, article: "Article") -> MatchResult | None:
        """
        使用文章最后一段话进行匹配
        
        原理：播音员一定会读正文，最后一段通常是结论性语句，辨识度高
        """
        if not hasattr(article, 'paragraphs') or not article.paragraphs:
            return None
        
        # 取最后 1-3 段作为查询
        ending_paragraphs = article.paragraphs[-3:]
        ending_text = " ".join(ending_paragraphs)
        ending_norm = normalize_text(ending_text)
        
        if len(ending_norm) < 50:
            return None
        
        best: MatchResult | None = None
        for track in self.tracks:
            transcript = self._load_full_transcript(track)
            if not transcript:
                continue
            
            full_text = normalize_text(transcript)
            
            # 检查最后一段是否出现在转写中
            if ending_norm in full_text:
                score = 100.0
            elif fuzz:
                score = fuzz.partial_ratio(ending_norm[:500], full_text)
            else:
                score = SequenceMatcher(None, ending_norm[:500], full_text).ratio() * 100
            
            if best is None or score > best.score:
                best = MatchResult(
                    track=track,
                    score=score,
                    method="ending",
                    matched_text=ending_text[:100]
                )
        
        return best
    
    def _match_by_keywords(self, article: "Article") -> MatchResult | None:
        """通过关键词密度匹配"""
        # 提取关键词
        all_text = " ".join([
            article.title or "",
            getattr(article, 'subtitle', "") or "",
            *getattr(article, 'paragraphs', [])
        ])
        keywords = extract_keywords(all_text, top_n=20)
        
        if len(keywords) < 5:
            return None
        
        best: MatchResult | None = None
        for track in self.tracks:
            transcript = self._load_full_transcript(track)
            if not transcript:
                continue
            
            transcript_norm = normalize_text(transcript)
            hits = sum(1 for kw in keywords if kw in transcript_norm)
            score = (hits / len(keywords)) * 100
            
            if best is None or score > best.score:
                best = MatchResult(
                    track=track,
                    score=score,
                    method="keywords",
                    matched_text=f"{hits}/{len(keywords)} keywords"
                )
        
        return best
    
    def _match_by_fuzzy(self, article: "Article") -> MatchResult | None:
        """模糊匹配兜底"""
        if not hasattr(article, 'paragraphs') or not article.paragraphs:
            return None
        
        # 使用多个段落进行匹配
        sample_paragraphs = article.paragraphs[:3] + article.paragraphs[-2:]
        sample_text = " ".join(sample_paragraphs)
        sample_norm = normalize_text(sample_text)[:1000]
        
        if len(sample_norm) < 100:
            return None
        
        best: MatchResult | None = None
        for track in self.tracks:
            transcript = self._load_full_transcript(track)
            if not transcript:
                continue
            
            full_text = normalize_text(transcript)
            
            if fuzz:
                score = fuzz.partial_ratio(sample_norm, full_text)
            else:
                score = SequenceMatcher(None, sample_norm, full_text).ratio() * 100
            
            if best is None or score > best.score:
                best = MatchResult(
                    track=track,
                    score=score,
                    method="fuzzy",
                    matched_text=sample_text[:100]
                )
        
        return best
    
    def _get_article_phrases(self, article: "Article") -> list[str]:
        """获取文章的标题短语列表"""
        raw_values = [
            getattr(article, 'kicker', "") or "",
            article.title or "",
            getattr(article, 'subtitle', "") or "",
        ]
        
        # 组合短语
        kicker = getattr(article, 'kicker', "") or ""
        title = article.title or ""
        subtitle = getattr(article, 'subtitle', "") or ""
        
        if kicker and title:
            raw_values.append(f"{kicker} {title}")
        if title and subtitle:
            raw_values.append(f"{title} {subtitle}")
        
        phrases: list[str] = []
        seen: set[str] = set()
        for value in raw_values:
            text = value.strip()
            key = normalize_text(text)
            if text and key and key not in seen:
                seen.add(key)
                phrases.append(text)
        
        return phrases
    
    def _load_intro_transcript(self, track: Track, segment_limit: int = 8) -> str:
        """加载 MP3 转写的开头部分"""
        cache_path = track.path.with_suffix(track.path.suffix + ".whisper.json")
        if not cache_path.exists():
            return ""
        
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            segments = data.get("segments") or []
            early_text = " ".join(
                (seg.get("text") or "").strip()
                for seg in segments[:segment_limit]
            )
            return early_text
        except (OSError, json.JSONDecodeError):
            return ""
    
    def _load_full_transcript(self, track: Track) -> str:
        """加载 MP3 的完整转写文本"""
        if track.path in self._transcript_cache:
            return self._transcript_cache[track.path].get("full_text", "")
        
        cache_path = track.path.with_suffix(track.path.suffix + ".whisper.json")
        if not cache_path.exists():
            return ""
        
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            segments = data.get("segments") or []
            full_text = " ".join(
                (seg.get("text") or "").strip()
                for seg in segments
            )
            self._transcript_cache[track.path] = {"full_text": full_text, "data": data}
            return full_text
        except (OSError, json.JSONDecodeError):
            return ""


def find_track_for_article(
    article: "Article",
    tracks: list[Track],
    verbose: bool = False,
) -> MatchResult | None:
    """
    为单篇文章找到对应的 MP3
    
    Args:
        article: 文章对象
        tracks: 音轨列表
        verbose: 是否输出详细信息
        
    Returns:
        匹配结果或 None
    """
    finder = ArticleTrackFinder(tracks, verbose=verbose)
    return finder.find(article)


if __name__ == "__main__":
    import argparse
    import sys
    
    # 允许直接执行
    if __package__ in {None, ""}:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    
    from new_economist.epub_parser import load_articles, find_article_by_title
    
    parser = argparse.ArgumentParser(
        description="根据文章标题找到对应的 MP3 文件"
    )
    parser.add_argument("--epub", type=Path, required=True, help="EPUB 文件路径")
    parser.add_argument("--title", type=str, help="文章标题（可选，不指定则匹配所有文章）")
    parser.add_argument("--audio-dir", type=Path, help="音频目录（默认为 EPUB 所在目录）")
    parser.add_argument("--verbose", "-v", action="store_true", help="输出详细信息")
    
    args = parser.parse_args()
    
    if not args.epub.exists():
        print(f"EPUB not found: {args.epub}")
        sys.exit(1)
    
    audio_dir = args.audio_dir or args.epub.parent
    tracks = discover_tracks(audio_dir)
    
    if not tracks:
        print(f"No MP3 files found in {audio_dir}")
        sys.exit(1)
    
    print(f"Found {len(tracks)} MP3 files")
    
    if args.title:
        # 匹配单篇文章
        try:
            article = find_article_by_title(args.title, args.epub)
        except LookupError as e:
            print(f"Article not found: {e}")
            sys.exit(1)
        
        print(f"\nMatching: {article.title}")
        result = find_track_for_article(article, tracks, verbose=args.verbose)
        
        if result:
            print(f"\n✓ Found match:")
            print(f"  Track: {result.track.path.name}")
            print(f"  Method: {result.method}")
            print(f"  Score: {result.score:.1f}")
            print(f"  Matched: {result.matched_text[:80]}...")
        else:
            print("\n✗ No match found")
    else:
        # 匹配所有文章
        articles = load_articles(args.epub)
        print(f"Found {len(articles)} articles\n")
        
        finder = ArticleTrackFinder(tracks, verbose=args.verbose)
        matched = 0
        
        for i, article in enumerate(articles):
            result = finder.find(article)
            status = "✓" if result else "✗"
            track_info = f"-> {result.track.number:02d}" if result and result.track.number else "-> ???"
            print(f"  [{i+1:3d}] {status} {article.title[:50]:<50} {track_info if result else ''}")
            if result:
                matched += 1
        
        print(f"\nMatched: {matched}/{len(articles)} ({matched/len(articles)*100:.1f}%)")
