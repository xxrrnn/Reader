"""
状态管理模块

管理 imported_words.json 和相关缓存状态。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from shared.common.paths import NEW_ECONOMIST_DATA_DIR

STATE_PATH = NEW_ECONOMIST_DATA_DIR / "imported_words.json"


@dataclass
class State:
    """应用状态管理"""
    
    version: int = 1
    records: dict[str, dict] = field(default_factory=dict)
    article_track_cache: dict[str, dict[str, str]] = field(default_factory=dict)
    word_info_cache: dict[str, dict] = field(default_factory=dict)
    
    _path: Path = field(default=STATE_PATH, repr=False)
    # (chapter_href, text_lower) -> True，用于内容级去重，不受 source_key 变化影响
    _content_index: set[tuple[str, str]] = field(default_factory=set, repr=False)
    
    def _rebuild_content_index(self) -> None:
        """从 records 重建内容去重索引"""
        self._content_index = {
            (v.get("chapter_href", ""), v.get("text", "").strip().lower())
            for v in self.records.values()
            if v.get("text")
        }
    
    @classmethod
    def load(cls, path: Path = STATE_PATH) -> "State":
        """从文件加载状态"""
        default_state = cls(_path=path)
        
        if not path.exists():
            return default_state
        
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return default_state
        
        state = cls(
            version=data.get("version", 1),
            records=data.get("records", {}),
            article_track_cache=data.get("article_track_cache", {}),
            word_info_cache=data.get("word_info_cache", {}),
            _path=path,
        )
        state._rebuild_content_index()
        return state
    
    def save(self) -> None:
        """保存状态到文件"""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        
        data = {
            "version": self.version,
            "records": self.records,
            "article_track_cache": self.article_track_cache,
            "word_info_cache": self.word_info_cache,
        }
        
        self._path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
    
    def is_imported(self, fingerprint: str, chapter_href: str = "", text: str = "") -> bool:
        """
        检查高亮是否已导入
        
        同时检查 fingerprint 和 (chapter_href, text) 内容索引，
        防止同一条高亮因 CSV 重新导出后 key 变化而重复导入。
        """
        if fingerprint in self.records:
            return True
        if text:
            content_key = (chapter_href, text.strip().lower())
            if content_key in self._content_index:
                return True
        return False
    
    def mark_imported(
        self,
        fingerprint: str,
        record: dict[str, Any],
        auto_save: bool = True,
    ) -> None:
        """标记高亮为已导入"""
        self.records[fingerprint] = record
        # 同步更新内容索引
        text = record.get("text", "")
        chapter_href = record.get("chapter_href", "")
        if text:
            self._content_index.add((chapter_href, text.strip().lower()))
        if auto_save:
            self.save()
    
    def get_record(self, fingerprint: str) -> dict | None:
        """获取导入记录"""
        return self.records.get(fingerprint)
    
    def get_track_for_article(
        self,
        issue_code: str,
        source_file: str,
    ) -> str | None:
        """获取文章对应的音轨路径（从缓存）"""
        issue_cache = self.article_track_cache.get(issue_code, {})
        return issue_cache.get(source_file)
    
    def set_track_for_article(
        self,
        issue_code: str,
        source_file: str,
        track_path: str,
        auto_save: bool = False,
    ) -> None:
        """设置文章对应的音轨路径"""
        if issue_code not in self.article_track_cache:
            self.article_track_cache[issue_code] = {}
        self.article_track_cache[issue_code][source_file] = track_path
        if auto_save:
            self.save()
    
    def get_word_info(self, word: str) -> dict | None:
        """获取单词信息（从缓存）"""
        key = word.strip().lower()
        return self.word_info_cache.get(key)
    
    def set_word_info(
        self,
        word: str,
        info: dict,
        auto_save: bool = False,
    ) -> None:
        """缓存单词信息"""
        key = word.strip().lower()
        self.word_info_cache[key] = info
        if auto_save:
            self.save()
    
    @property
    def imported_count(self) -> int:
        """已导入的高亮数量"""
        return len(self.records)
    
    def get_stats(self) -> dict[str, Any]:
        """获取统计信息"""
        return {
            "version": self.version,
            "imported_count": self.imported_count,
            "cached_tracks": sum(
                len(v) for v in self.article_track_cache.values()
            ),
            "cached_words": len(self.word_info_cache),
        }


def build_record_entry(
    csv_file: str,
    source_key: str,
    book_name: str,
    chapter_title: str,
    chapter_href: str,
    text: str,
    sentence: str,
    prototype: str,
    issue_code: str,
    article_source: str,
    article_title: str,
    clip_name: str,
    track_path: str,
) -> dict:
    """构建导入记录条目"""
    return {
        "csv_file": csv_file,
        "source_key": source_key,
        "book_name": book_name,
        "chapter_title": chapter_title,
        "chapter_href": chapter_href,
        "text": text,
        "sentence": sentence,
        "prototype": prototype,
        "issue_code": issue_code,
        "article_source": article_source,
        "article_title": article_title,
        "clip_name": clip_name,
        "track_path": track_path,
        "imported_at": datetime.now().isoformat(timespec="seconds"),
    }


if __name__ == "__main__":
    state = State.load()
    stats = state.get_stats()
    
    print("State Statistics:")
    print(f"  Version: {stats['version']}")
    print(f"  Imported highlights: {stats['imported_count']}")
    print(f"  Cached track mappings: {stats['cached_tracks']}")
    print(f"  Cached word info: {stats['cached_words']}")
