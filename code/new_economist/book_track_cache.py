"""
书籍级别匹配缓存

为每本书保存文章-MP3的匹配结果，后续高亮可直接复用。
缓存保存在 data/new_economist/book_track_mappings/ 目录下。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, TYPE_CHECKING

from shared.common.paths import NEW_ECONOMIST_DATA_DIR

if TYPE_CHECKING:
    from new_economist.epub_parser import Article

CACHE_DIR = NEW_ECONOMIST_DATA_DIR / "book_track_mappings"


@dataclass
class ArticleTrackMapping:
    """单篇文章的匹配结果"""
    index: int
    source_file: str
    title: str
    kicker: str
    track_number: int | None
    track_path: str | None
    track_label: str | None
    match_method: str | None
    match_score: float | None


@dataclass
class UnmatchedArticle:
    """未匹配的文章"""
    index: int
    source_file: str
    title: str
    kicker: str
    reason: str


@dataclass
class BookTrackCache:
    """书籍级别的匹配缓存"""
    issue_code: str
    book_name: str
    epub_path: str
    audio_dir: str
    created_at: str
    updated_at: str
    articles: list[ArticleTrackMapping] = field(default_factory=list)
    unmatched_articles: list[UnmatchedArticle] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    
    @classmethod
    def load(cls, issue_code: str) -> "BookTrackCache | None":
        """从缓存加载书籍匹配结果"""
        cache_path = CACHE_DIR / f"{issue_code}.json"
        if not cache_path.exists():
            return None
        
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            
            articles = [
                ArticleTrackMapping(**a) for a in data.get("articles", [])
            ]
            unmatched = [
                UnmatchedArticle(**u) for u in data.get("unmatched_articles", [])
            ]
            
            return cls(
                issue_code=data["issue_code"],
                book_name=data["book_name"],
                epub_path=data["epub_path"],
                audio_dir=data["audio_dir"],
                created_at=data["created_at"],
                updated_at=data["updated_at"],
                articles=articles,
                unmatched_articles=unmatched,
                stats=data.get("stats", {}),
            )
        except (OSError, json.JSONDecodeError, TypeError, KeyError) as e:
            print(f"[cache] 加载缓存失败 {issue_code}: {e}")
            return None
    
    def save(self) -> None:
        """保存匹配结果到缓存"""
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.updated_at = datetime.now().isoformat(timespec="seconds")
        
        data = {
            "issue_code": self.issue_code,
            "book_name": self.book_name,
            "epub_path": self.epub_path,
            "audio_dir": self.audio_dir,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "articles": [asdict(a) for a in self.articles],
            "unmatched_articles": [asdict(u) for u in self.unmatched_articles],
            "stats": self.stats,
        }
        
        cache_path = CACHE_DIR / f"{self.issue_code}.json"
        cache_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
        print(f"[cache] 已保存: {cache_path}")
    
    def get_track_for_article(self, source_file: str) -> str | None:
        """根据 source_file 获取对应的 track_path"""
        for article in self.articles:
            if article.source_file == source_file:
                return article.track_path
        return None
    
    def get_track_by_title(self, title: str) -> str | None:
        """根据 title 获取对应的 track_path"""
        title_lower = title.strip().lower()
        for article in self.articles:
            if article.title.strip().lower() == title_lower:
                return article.track_path
        return None
    
    def is_matched(self, source_file: str) -> bool:
        """检查文章是否已匹配"""
        return any(a.source_file == source_file for a in self.articles)
    
    @property
    def match_rate(self) -> float:
        """匹配率"""
        total = len(self.articles) + len(self.unmatched_articles)
        if total == 0:
            return 0.0
        return len(self.articles) / total


def validate_order_consistency(mappings: list[ArticleTrackMapping]) -> list[str]:
    """
    验证匹配结果的顺序一致性
    
    MP3 序号应该与文章顺序大致一致，如果出现严重倒序，说明可能匹配错误。
    
    Returns:
        可能有问题的匹配警告列表
    """
    warnings: list[str] = []
    sorted_by_article = sorted(mappings, key=lambda m: m.index)
    
    prev_track_num = -1
    for mapping in sorted_by_article:
        if mapping.track_number is None:
            continue
        if mapping.track_number < prev_track_num - 3:  # 允许小幅度的顺序偏差
            warnings.append(
                f"顺序异常: 文章 {mapping.index} ({mapping.title[:30]}...) "
                f"匹配到 track {mapping.track_number}，但前一篇匹配到 {prev_track_num}"
            )
        prev_track_num = mapping.track_number
    
    return warnings


def create_book_cache(
    issue_code: str,
    book_name: str,
    epub_path: Path,
    audio_dir: Path,
) -> BookTrackCache:
    """创建新的书籍缓存对象（不含匹配结果）"""
    now = datetime.now().isoformat(timespec="seconds")
    return BookTrackCache(
        issue_code=issue_code,
        book_name=book_name,
        epub_path=str(epub_path),
        audio_dir=str(audio_dir),
        created_at=now,
        updated_at=now,
        articles=[],
        unmatched_articles=[],
        stats={},
    )


def get_or_create_cache(
    issue_code: str,
    book_name: str,
    epub_path: Path,
    audio_dir: Path,
) -> tuple[BookTrackCache, bool]:
    """
    获取或创建书籍缓存
    
    Returns:
        (cache, is_new) - 缓存对象和是否为新创建
    """
    cache = BookTrackCache.load(issue_code)
    if cache is not None:
        print(f"[cache] 使用已有缓存: {issue_code} "
              f"({len(cache.articles)}/{len(cache.articles) + len(cache.unmatched_articles)} matched)")
        return cache, False
    
    print(f"[cache] 为新书创建缓存: {book_name}")
    return create_book_cache(issue_code, book_name, epub_path, audio_dir), True


def list_cached_books() -> list[str]:
    """列出所有已缓存的书籍 issue_code"""
    if not CACHE_DIR.exists():
        return []
    return [p.stem for p in CACHE_DIR.glob("*.json")]


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1:
        issue_code = sys.argv[1]
        cache = BookTrackCache.load(issue_code)
        if cache:
            print(f"Book: {cache.book_name}")
            print(f"Issue: {cache.issue_code}")
            print(f"Matched: {len(cache.articles)}")
            print(f"Unmatched: {len(cache.unmatched_articles)}")
            print(f"Match rate: {cache.match_rate:.1%}")
            
            warnings = validate_order_consistency(cache.articles)
            if warnings:
                print("\nWarnings:")
                for w in warnings:
                    print(f"  - {w}")
        else:
            print(f"No cache found for {issue_code}")
    else:
        cached = list_cached_books()
        print(f"Cached books ({len(cached)}):")
        for code in sorted(cached):
            cache = BookTrackCache.load(code)
            if cache:
                print(f"  {code}: {cache.book_name} ({cache.match_rate:.0%})")
