"""
Anki 导出模块

将单词和例句导出到 Anki，包括音频片段。
"""
from __future__ import annotations

import base64
import html as _html
import re
from pathlib import Path
from typing import Any

from shared.anki.anki import (
    invoke,
    MODEL_NAME,
    ensure_model_and_deck,
    ensure_pronunciation_audio,
    build_html_from_word_info,
)
from shared.dictionary.dict import get_word_info

DECK_NAME = "NEW_ECONOMIST"

# ── Tag 格式设计 ──────────────────────────────────────────────
# Anki 系统 tag，使用 :: 分隔层级（Anki Browser 会自动展开为树）
#
#   econ::2026-03          ← 期刊年月
#   econ::word             ← 词类型：word / phrase
#   econ::pos::verb        ← 词性（可选）
#
# 示例：['econ::2026-03', 'econ::word', 'econ::pos::verb']
# ────────────────────────────────────────────────────────────


def build_anki_tags(
    issue_code: str,
    word_prototype: str,
) -> list[str]:
    """
    构建 Anki 系统 tag 列表
    
    格式：
        econ::2026-03-21   ← 期刊日期（年-月-日）
        econ::word         ← 词类型：word / phrase
    
    示例：['econ::2026-03-21', 'econ::word']
    """
    tags: list[str] = []
    
    # 期刊日期 tag：YYYY-MM-DD
    if len(issue_code) == 8 and issue_code.isdigit():
        year  = issue_code[:4]
        month = issue_code[4:6]
        day   = issue_code[6:8]
        tags.append(f"econ::{year}-{month}-{day}")
    
    # 词类型 tag
    if " " in (word_prototype or ""):
        tags.append("econ::phrase")
    else:
        tags.append("econ::word")
    
    return tags



def store_media_file(file_path: str | Path, filename: str) -> bool:
    """
    将文件存储到 Anki 媒体库
    
    Args:
        file_path: 本地文件路径
        filename: Anki 中的文件名
        
    Returns:
        是否成功
    """
    path = Path(file_path)
    if not path.exists():
        print(f"[Anki] File not found: {path}")
        return False
    
    try:
        data = base64.b64encode(path.read_bytes()).decode("utf-8")
        result = invoke("storeMediaFile", filename=filename, data=data)
        
        if result is None or result.get("error"):
            print(f"[Anki] Store failed: {result.get('error') if result else 'no response'}")
            return False
        
        return True
    except Exception as e:
        print(f"[Anki] Store error: {e}")
        return False


def highlight_example_text(sentence: str, target_text: str) -> str:
    """
    在例句中高亮目标词
    
    Args:
        sentence: 例句
        target_text: 要高亮的词
        
    Returns:
        带 <strong> 标签的 HTML
    """
    sentence = (sentence or "").strip()
    target_text = (target_text or "").strip()
    
    if not sentence or not target_text:
        return _html.escape(sentence)
    
    if " " in target_text:
        pattern = re.compile(re.escape(target_text), re.IGNORECASE)
    else:
        pattern = re.compile(r"\b" + re.escape(target_text) + r"\b", re.IGNORECASE)
    
    parts: list[str] = []
    last_end = 0
    
    for match in pattern.finditer(sentence):
        start, end = match.span()
        parts.append(_html.escape(sentence[last_end:start]))
        parts.append(f"<strong>{_html.escape(sentence[start:end])}</strong>")
        last_end = end
    
    if not parts:
        return _html.escape(sentence)
    
    parts.append(_html.escape(sentence[last_end:]))
    return "".join(parts)


def build_blanked_example(
    sentence: str,
    target_text: str,
    book_name: str = "",
    timestamp: str = "",
) -> str:
    """
    构建填空例句 HTML
    
    Args:
        sentence: 例句
        target_text: 要挖空的词
        book_name: 书名
        timestamp: 时间戳
        
    Returns:
        HTML 字符串
    """
    sentence = (sentence or "").strip()
    target_text = (target_text or "").strip()
    
    if not sentence:
        return ""
    
    # 将目标词替换为下划线
    escaped_target = _html.escape(target_text)
    if " " in target_text:
        pattern = re.compile(re.escape(escaped_target), re.IGNORECASE)
    else:
        pattern = re.compile(r"\b" + re.escape(escaped_target) + r"\b", re.IGNORECASE)
    
    def replace_with_blanks(match):
        word = match.group(0)
        return "".join("_" if c.isalnum() else c for c in word)
    
    blanked = pattern.sub(replace_with_blanks, sentence)
    escaped_blanked = _html.escape(blanked)
    
    meta = f" — {_html.escape(book_name)}" if book_name else ""
    
    return (
        f"<div class='example'>"
        f"<div class='example-text'>{escaped_blanked}</div>"
        f"<div class='example-meta'>{meta}</div>"
        f"</div>"
    )


def build_example_html(
    sentence: str,
    target_text: str,
    book_name: str = "",
    chapter_title: str = "",
    audio_filename: str = "",
) -> str:
    """
    构建例句 HTML
    
    Args:
        sentence: 例句
        target_text: 目标词
        book_name: 书名
        chapter_title: 章节标题
        audio_filename: 音频文件名
        
    Returns:
        HTML 字符串
    """
    highlighted = highlight_example_text(sentence, target_text)
    
    meta_name = f"{book_name} - {chapter_title}" if book_name and chapter_title else book_name or chapter_title
    meta = f" — {_html.escape(meta_name)}" if meta_name else ""
    
    audio_html = ""
    if audio_filename:
        audio_html = (
            f"<div style='margin-top: 10px; text-align: left;'>"
            f"<audio controls src='{_html.escape(audio_filename)}'></audio>"
            f"</div>"
        )
    
    return (
        f"<div class='example'>"
        f"<div class='example-text' style='text-align: left; margin-top: 10px;'>{highlighted}</div>"
        f"<div class='example-meta' style='text-align: right; margin-top: 5px;'>{meta}</div>"
        f"{audio_html}"
        f"</div>"
    )


def add_or_update_word_to_anki(
    deck_name: str,
    word_info: dict[str, Any],
    examples_html: str,
    blanked_html: str,
    audio_filename: str = "",
    sentence: str = "",
    book_name: str = "",
    anki_tags: list[str] | None = None,
) -> bool:
    """
    添加或更新单词到 Anki
    
    Args:
        deck_name: 牌组名称
        word_info: 单词信息
        examples_html: 例句 HTML
        blanked_html: 填空例句 HTML
        audio_filename: 音频文件名
        sentence: 例句文本
        book_name: 书名
        anki_tags: Anki 系统 tag 列表，如 ['econ::2026-03', 'econ::word']
        
    Returns:
        是否成功
    """
    pos_list = word_info.get("partOfSpeech") or []
    primary_pos = pos_list[0] if pos_list else {}
    word_prototype = (
        primary_pos.get("wordPrototype")
        or word_info.get("word")
        or ""
    ).strip()
    
    if not word_prototype:
        print("[Anki] No word prototype")
        return False
    
    # 查找已有笔记
    query = f'deck:"{deck_name}" "Word:{word_prototype}"'
    try:
        note_ids = invoke("findNotes", query=query).get("result", [])
    except Exception:
        note_ids = []
    
    if note_ids:
        # 更新已有笔记
        note_id = note_ids[0]
        try:
            info_res = invoke("notesInfo", notes=[note_id])
        except Exception:
            info_res = None
        
        if info_res and info_res.get("result"):
            note_info = info_res["result"][0]
            existing_examples = note_info.get("fields", {}).get("Examples", {}).get("value", "")
            existing_blanked = note_info.get("fields", {}).get("Blanked_Examples", {}).get("value", "")
            
            new_examples = existing_examples + examples_html
            new_blanked = existing_blanked + blanked_html
            
            try:
                invoke("updateNoteFields", note={
                    "id": note_id,
                    "fields": {
                        "Examples": new_examples,
                        "Blanked_Examples": new_blanked,
                    }
                })
            except Exception:
                pass
            
            # 追加 tag（已有 tag 不覆盖，只补充缺失的）
            if anki_tags:
                try:
                    invoke("addTags", notes=[note_id], tags=" ".join(anki_tags))
                except Exception:
                    pass
            
            print(f"[Anki] Updated: {word_prototype}")
            return True
    
    # 创建新笔记
    fields = build_html_from_word_info(word_info)
    audio_markup = ensure_pronunciation_audio(word_info)
    
    if audio_markup:
        pronunciation_field = fields.get("Pronunciation", "")
        fields["Pronunciation"] = f"{audio_markup}\n{pronunciation_field}" if pronunciation_field else audio_markup
        pos_def_field = fields.get("POS_Definitions", "")
        fields["POS_Definitions"] = f"{audio_markup}\n{pos_def_field}" if pos_def_field else audio_markup
    
    # 词类型写入 Tags 字段（卡片内显示）
    tags_field = "phrase" if " " in word_prototype else "word"
    
    note = {
        "deckName": deck_name,
        "modelName": MODEL_NAME,
        "fields": {
            "Word": word_prototype,
            "Pronunciation": fields.get("Pronunciation", ""),
            "Definition": fields.get("Definition", ""),
            "POS_Definitions": fields.get("POS_Definitions", ""),
            "Examples": examples_html,
            "Blanked_Examples": blanked_html,
            "Tags": tags_field,
        },
        "options": {"allowDuplicate": True},
        "tags": anki_tags or [],
    }
    
    try:
        result = invoke("addNote", note=note)
    except Exception as e:
        print(f"[Anki] Add error: {e}")
        return False
    
    if result and not result.get("error") and result.get("result"):
        print(f"[Anki] Added: {word_prototype}")
        return True
    else:
        print(f"[Anki] Failed to add: {word_prototype}")
        return False

def get_word_info_cached(
    word: str,
    sentence: str,
    cache: dict[str, dict],
) -> dict[str, Any]:
    """
    获取单词信息（带缓存）
    
    Args:
        word: 单词
        sentence: 例句（用于分析词形）
        cache: 缓存字典
        
    Returns:
        单词信息
    """
    cache_key = word.strip().lower()
    
    if cache_key in cache:
        return cache[cache_key]
    
    # 分析词形
    prototype = word.strip()
    try:
        from shared.NLP.NLP import analyze_word
        if " " not in word:
            analyzed = analyze_word(sentence, word)
            if analyzed:
                prototype = analyzed
    except Exception:
        pass
    
    # 获取词典信息
    try:
        word_info = get_word_info(prototype, sleep=0)
    except Exception:
        word_info = {}
    
    if not word_info or not word_info.get("partOfSpeech"):
        word_info = {
            "word": prototype,
            "wordUrl": "",
            "partOfSpeech": [{
                "type": "",
                "wordPrototype": prototype,
                "pronunciationUK": {"phonetic": "", "pronUrl": ""},
                "pronunciationUS": {"phonetic": "", "pronUrl": ""},
                "definitions": [],
                "phrases": [],
                "phraseDefinitions": [],
            }],
        }
    else:
        word_info["word"] = prototype
    
    cache[cache_key] = word_info
    return word_info


def ensure_anki_ready(deck_name: str = DECK_NAME) -> bool:
    """
    确保 Anki 准备就绪
    
    Args:
        deck_name: 牌组名称
        
    Returns:
        是否成功
    """
    try:
        ensure_model_and_deck(deck_name, MODEL_NAME)
        return True
    except Exception as e:
        print(f"[Anki] Not ready: {e}")
        return False


if __name__ == "__main__":
    import sys
    
    if not ensure_anki_ready():
        print("Please start Anki with AnkiConnect enabled")
        sys.exit(1)
    
    print("Anki is ready")
    
    # 测试添加单词
    test_word_info = {
        "word": "test",
        "partOfSpeech": [{
            "type": "Noun",
            "wordPrototype": "test",
            "pronunciationUK": {"phonetic": "/test/", "pronUrl": ""},
            "pronunciationUS": {"phonetic": "/test/", "pronUrl": ""},
            "definitions": [{"enMeaning": "a procedure", "chMeaning": "测试"}],
            "phrases": [],
            "phraseDefinitions": [],
        }],
    }
    
    example_html = build_example_html(
        "This is a test sentence.",
        "test",
        "Test Book",
        "Chapter 1",
    )
    
    blanked_html = build_blanked_example(
        "This is a test sentence.",
        "test",
        "Test Book",
    )
    
    print(f"Example HTML:\n{example_html}\n")
    print(f"Blanked HTML:\n{blanked_html}")
