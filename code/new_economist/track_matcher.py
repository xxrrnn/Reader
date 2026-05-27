"""
批量文章-音轨对齐模块

结合 DP 对齐算法和 ArticleTrackFinder 的多轮搜索，
为一本书的所有文章构建 source_file -> Track 的映射。
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from datetime import datetime
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from new_economist.article_track_finder import (
    ArticleTrackFinder,
    Track,
    MatchResult,
    discover_tracks,
    normalize_text,
    extract_keywords,
)
from new_economist.book_track_cache import (
    BookTrackCache,
    ArticleTrackMapping,
    UnmatchedArticle,
    get_or_create_cache,
    validate_order_consistency,
)

if TYPE_CHECKING:
    from new_economist.epub_parser import Article


def keyword_tokens(text: str) -> set[str]:
    """提取关键词 token 集合"""
    return set(extract_keywords(text, top_n=50))


def score_track_by_phrases(track: Track, phrases: list[str]) -> tuple[int, int, float, float]:
    """
    计算音轨与短语列表的匹配分数
    
    Returns:
        (contains, overlap, ratio, partial) 四元组
    """
    best = (0, 0, 0.0, 0.0)
    track_texts = [normalize_text(track.label), normalize_text(track.stem)]
    track_tokens = keyword_tokens(track.label) | keyword_tokens(track.stem)
    
    for phrase in phrases:
        phrase_norm = normalize_text(phrase)
        if not phrase_norm:
            continue
        phrase_tokens = keyword_tokens(phrase)
        
        contains = 1 if any(
            phrase_norm in track_text or track_text in phrase_norm
            for track_text in track_texts if track_text
        ) else 0
        
        overlap = len(phrase_tokens & track_tokens)
        
        ratio = max(
            SequenceMatcher(None, phrase_norm, track_text).ratio()
            for track_text in track_texts if track_text
        ) if any(track_texts) else 0.0
        
        partial = max(
            SequenceMatcher(
                None,
                phrase_norm[:min(len(phrase_norm), len(track_text))],
                track_text[:min(len(phrase_norm), len(track_text))]
            ).ratio()
            for track_text in track_texts if track_text
        ) if any(track_texts) else 0.0
        
        score = (contains, overlap, ratio, partial)
        if score > best:
            best = score
    
    return best


def article_track_score(article: "Article", track: Track, intro_text: str = "") -> float:
    """计算文章与音轨的匹配分数"""
    phrases = [
        getattr(article, 'kicker', "") or "",
        article.title or "",
        getattr(article, 'subtitle', "") or "",
    ]
    phrases = [p for p in phrases if p.strip()]
    
    contains, overlap, ratio, partial = score_track_by_phrases(track, phrases)
    base = contains * 20 + overlap * 6 + ratio * 4 + partial * 2
    
    # 如果有转写开头文本，额外加分
    if intro_text:
        intro_tokens = keyword_tokens(intro_text)
        for phrase in phrases:
            phrase_norm = normalize_text(phrase)
            if not phrase_norm:
                continue
            phrase_tokens = keyword_tokens(phrase)
            intro_contains = 1 if phrase_norm in intro_text else 0
            intro_overlap = len(phrase_tokens & intro_tokens)
            intro_similarity = SequenceMatcher(
                None, phrase_norm, intro_text[:max(len(phrase_norm), 1) * 2]
            ).ratio()
            base += intro_contains * 24 + intro_overlap * 8 + intro_similarity * 4
    
    return base


def align_articles_to_tracks_dp(
    articles: list["Article"],
    tracks: list[Track],
    intro_by_track: dict[Path, str] | None = None,
    skip_penalty: float = 2.5,
) -> tuple[float, dict[str, Track]]:
    """
    使用动态规划对齐文章和音轨
    
    假设文章和音轨的顺序大致一致。
    
    Args:
        articles: 文章列表
        tracks: 音轨列表
        intro_by_track: 音轨开头转写文本的映射
        skip_penalty: 跳过惩罚
        
    Returns:
        (总分, {source_file: Track} 映射)
    """
    intro_by_track = intro_by_track or {}
    
    @lru_cache(maxsize=None)
    def dp(article_index: int, track_index: int) -> float:
        if article_index >= len(articles):
            return -skip_penalty * (len(tracks) - track_index)
        if track_index >= len(tracks):
            return -skip_penalty * (len(articles) - article_index)
        
        article = articles[article_index]
        track = tracks[track_index]
        pair = article_track_score(article, track, intro_by_track.get(track.path, ""))
        
        return max(
            pair + dp(article_index + 1, track_index + 1),
            -skip_penalty + dp(article_index + 1, track_index),
            -skip_penalty + dp(article_index, track_index + 1),
        )
    
    # 回溯找到最优匹配
    mapping: dict[str, Track] = {}
    article_index = 0
    track_index = 0
    
    while article_index < len(articles) and track_index < len(tracks):
        current = dp(article_index, track_index)
        article = articles[article_index]
        track = tracks[track_index]
        pair = article_track_score(article, track, intro_by_track.get(track.path, ""))
        
        if abs(current - (pair + dp(article_index + 1, track_index + 1))) < 1e-9:
            mapping[article.source_file] = track
            article_index += 1
            track_index += 1
            continue
        if abs(current - (-skip_penalty + dp(article_index + 1, track_index))) < 1e-9:
            article_index += 1
            continue
        track_index += 1
    
    return dp(0, 0), mapping


def build_preferred_track_lookup(
    articles: list["Article"],
    tracks: list[Track],
    verbose: bool = False,
) -> dict[str, Track]:
    """
    为所有文章构建 source_file -> Track 的映射
    
    结合 DP 对齐 + ArticleTrackFinder 的多轮搜索
    
    Args:
        articles: 文章列表
        tracks: 音轨列表
        verbose: 是否输出详细信息
        
    Returns:
        {source_file: Track} 映射
    """
    # 加载转写开头文本
    intro_by_track: dict[Path, str] = {}
    for track in tracks:
        cache_path = track.path.with_suffix(track.path.suffix + ".whisper.json")
        if cache_path.exists():
            try:
                import json
                data = json.loads(cache_path.read_text(encoding="utf-8"))
                segments = data.get("segments") or []
                intro_text = " ".join(
                    (seg.get("text") or "").strip()
                    for seg in segments[:8]
                )
                intro_by_track[track.path] = normalize_text(intro_text)
            except (OSError, json.JSONDecodeError):
                pass
    
    # 先用 DP 对齐获得初步映射
    _, dp_mapping = align_articles_to_tracks_dp(articles, tracks, intro_by_track)
    
    if verbose:
        print(f"[DP] Initial mapping: {len(dp_mapping)}/{len(articles)}")
    
    # 对于 DP 未匹配的文章，使用 ArticleTrackFinder 逐个搜索
    finder = ArticleTrackFinder(tracks, verbose=verbose)
    
    for article in articles:
        if article.source_file in dp_mapping:
            continue
        
        result = finder.find(article)
        if result:
            dp_mapping[article.source_file] = result.track
            if verbose:
                print(f"[Finder] Matched: {article.title[:40]} -> {result.track.path.name}")
    
    return dp_mapping


def build_and_cache_book_mapping(
    issue_code: str,
    book_name: str,
    epub_path: Path,
    articles: list["Article"],
    tracks: list[Track],
    verbose: bool = False,
) -> BookTrackCache:
    """
    为新书构建完整的文章-音轨映射并缓存
    
    Args:
        issue_code: 期刊代码
        book_name: 书名
        epub_path: EPUB 路径
        articles: 文章列表
        tracks: 音轨列表
        verbose: 是否输出详细信息
        
    Returns:
        BookTrackCache 对象
    """
    # 构建映射
    mapping = build_preferred_track_lookup(articles, tracks, verbose=verbose)
    
    # 转换为缓存格式
    cache, _ = get_or_create_cache(issue_code, book_name, epub_path, epub_path.parent)
    
    matched_articles: list[ArticleTrackMapping] = []
    unmatched_articles: list[UnmatchedArticle] = []
    
    for idx, article in enumerate(articles):
        track = mapping.get(article.source_file)
        
        if track:
            matched_articles.append(ArticleTrackMapping(
                index=idx,
                source_file=article.source_file,
                title=article.title,
                kicker=getattr(article, 'kicker', "") or "",
                track_number=track.number,
                track_path=str(track.path),
                track_label=track.label,
                match_method="dp+finder",
                match_score=None,
            ))
        else:
            unmatched_articles.append(UnmatchedArticle(
                index=idx,
                source_file=article.source_file,
                title=article.title,
                kicker=getattr(article, 'kicker', "") or "",
                reason="no_match_found",
            ))
    
    cache.articles = matched_articles
    cache.unmatched_articles = unmatched_articles
    cache.stats = {
        "total_articles": len(articles),
        "matched": len(matched_articles),
        "unmatched": len(unmatched_articles),
        "match_rate": len(matched_articles) / len(articles) if articles else 0,
    }
    
    # 验证顺序一致性
    warnings = validate_order_consistency(matched_articles)
    if warnings:
        print(f"[Warning] Order consistency issues found:")
        for w in warnings[:5]:
            print(f"  - {w}")
    
    cache.save()
    return cache


def get_track_for_article_cached(
    issue_code: str,
    book_name: str,
    epub_path: Path,
    articles: list["Article"],
    tracks: list[Track],
    source_file: str,
    verbose: bool = False,
) -> Track | None:
    """
    获取文章对应的音轨（优先使用缓存）
    
    Args:
        issue_code: 期刊代码
        book_name: 书名
        epub_path: EPUB 路径
        articles: 文章列表
        tracks: 音轨列表
        source_file: 文章的 source_file
        verbose: 是否输出详细信息
        
    Returns:
        Track 对象或 None
    """
    # 尝试从缓存加载
    cache = BookTrackCache.load(issue_code)
    
    if cache is None:
        # 构建新缓存
        cache = build_and_cache_book_mapping(
            issue_code, book_name, epub_path, articles, tracks, verbose
        )
    
    # 从缓存获取
    track_path = cache.get_track_for_article(source_file)
    if track_path:
        for track in tracks:
            if str(track.path) == track_path:
                return track
    
    return None


if __name__ == "__main__":
    import argparse
    import sys
    
    if __package__ in {None, ""}:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    
    from new_economist.epub_parser import load_articles
    
    parser = argparse.ArgumentParser(
        description="批量匹配文章和 MP3 并缓存结果"
    )
    parser.add_argument("--epub", type=Path, required=True, help="EPUB 文件路径")
    parser.add_argument("--audio-dir", type=Path, help="音频目录（默认为 EPUB 所在目录）")
    parser.add_argument("--issue-code", type=str, help="期刊代码（默认从路径推断）")
    parser.add_argument("--verbose", "-v", action="store_true", help="输出详细信息")
    parser.add_argument("--force", "-f", action="store_true", help="强制重新匹配（忽略缓存）")
    
    args = parser.parse_args()
    
    if not args.epub.exists():
        print(f"EPUB not found: {args.epub}")
        sys.exit(1)
    
    audio_dir = args.audio_dir or args.epub.parent
    tracks = discover_tracks(audio_dir)
    
    if not tracks:
        print(f"No MP3 files found in {audio_dir}")
        sys.exit(1)
    
    articles = load_articles(args.epub)
    issue_code = args.issue_code or args.epub.parent.stem.replace(".epub", "")
    book_name = f"The Economist [{issue_code}]"
    
    print(f"Issue: {issue_code}")
    print(f"Articles: {len(articles)}")
    print(f"Tracks: {len(tracks)}")
    
    if not args.force:
        cache = BookTrackCache.load(issue_code)
        if cache:
            print(f"\nUsing cached mapping:")
            print(f"  Matched: {len(cache.articles)}")
            print(f"  Unmatched: {len(cache.unmatched_articles)}")
            print(f"  Match rate: {cache.match_rate:.1%}")
            sys.exit(0)
    
    print("\nBuilding mapping...")
    cache = build_and_cache_book_mapping(
        issue_code, book_name, args.epub, articles, tracks, args.verbose
    )
    
    print(f"\nResult:")
    print(f"  Matched: {len(cache.articles)}")
    print(f"  Unmatched: {len(cache.unmatched_articles)}")
    print(f"  Match rate: {cache.match_rate:.1%}")
    
    if cache.unmatched_articles:
        print(f"\nUnmatched articles:")
        for u in cache.unmatched_articles[:10]:
            print(f"  [{u.index:3d}] {u.title[:60]}")
