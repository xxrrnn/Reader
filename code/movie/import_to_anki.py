# -*- coding: utf-8 -*-
"""
将Tenet电影单词导入Anki
- 使用图片替代例句（点击图片播放音频）
- 爬虫Cambridge Dictionary获取中英文翻译
- 使用NLP获取单词原型和词性
- 如果单词已存在，则在同一个界面添加例句
"""
import os
import base64
import sys
import html
import re
import requests
from pathlib import Path
from typing import Dict, Any, List, Tuple, Optional

# 允许直接执行 `python code/movie/import_to_anki.py`
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.common.paths import REPO_ROOT
from shared.anki.anki import invoke, MODEL_NAME, MODEL_CSS, ensure_pronunciation_audio, build_html_from_word_info, ensure_model_and_deck
from shared.dictionary.dict import get_word_info_by_word
try:
    from shared.NLP.NLP import nlp
except Exception:
    nlp = None

# ==================== 配置项 ====================
DECK_NAME = "Media"  # 牌组名称
REQUEST_TIMEOUT = 2.0
# ================================================


def parse_words_file(file_path: str) -> List[Tuple[str, str]]:
    """
    解析单词文件，返回(单词, 例句)列表
    """
    words_sentences = []
    with open(file_path, 'r', encoding='utf-8') as f:
        lines = f.readlines()
    
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line:  # 非空行
            word = line
            # 下一行应该是例句
            if i + 1 < len(lines):
                sentence = lines[i + 1].strip()
                if sentence:
                    words_sentences.append((word, sentence))
                    i += 2
                else:
                    i += 1
            else:
                i += 1
        else:
            i += 1
    
    return words_sentences


def detect_file_encoding(file_path: str) -> str:
    """
    检测文件编码
    
    Args:
        file_path: 文件路径
        
    Returns:
        编码名称
    """
    encodings = ['utf-8', 'utf-8-sig', 'gbk', 'gb2312', 'gb18030', 
                 'utf-16-le', 'utf-16-be', 'latin-1', 'cp1252']
    
    for encoding in encodings:
        try:
            with open(file_path, 'r', encoding=encoding) as f:
                f.read()
            return encoding
        except (UnicodeDecodeError, UnicodeError):
            continue
    
    # 如果都失败，返回utf-8（让调用者处理错误）
    return 'utf-8'


def parse_ass_file(file_path: str) -> dict:
    """
    解析ASS或SRT字幕文件，返回英文到中文的映射
    """
    from pathlib import Path
    file_ext = Path(file_path).suffix.lower()
    
    dialogues_map = {}
    
    if file_ext == '.srt':
        # 解析SRT文件
        encoding = detect_file_encoding(file_path)
        with open(file_path, 'r', encoding=encoding) as f:
            content = f.read()
        
        # SRT格式解析
        pattern = r'(\d+)\s*\n(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*\n(.*?)(?=\n\d+\s*\n|\Z)'
        matches = re.finditer(pattern, content, re.MULTILINE | re.DOTALL)
        
        for match in matches:
            text = match.group(4).strip()
            lines = [line.strip() for line in text.split('\n') if line.strip()]
            chinese_text = ""
            english_text = ""
            
            for line in lines:
                # 去除HTML标签
                line = re.sub(r'<[^>]+>', '', line)
                if any('\u4e00' <= char <= '\u9fff' for char in line):
                    if chinese_text:
                        chinese_text += " " + line
                    else:
                        chinese_text = line
                else:
                    if english_text:
                        english_text += " " + line
                    else:
                        english_text = line
            
            if english_text:
                english_clean = re.sub(r'[^\w\s]', '', english_text.lower())
                dialogues_map[english_clean] = (chinese_text, english_text)
    
    elif file_ext == '.ass':
        # 解析ASS文件
        encoding = detect_file_encoding(file_path)
        with open(file_path, 'r', encoding=encoding) as f:
            lines = f.readlines()
        
        for line in lines:
            if line.startswith('Dialogue:'):
                parts = line.split(',', 9)
                if len(parts) >= 10:
                    text = parts[9].strip()
                    
                    chinese_text = ""
                    english_text = ""
                    
                    if '\\N' in text:
                        parts_text = text.split('\\N', 1)
                        chinese_text = parts_text[0].strip()
                        if len(parts_text) > 1:
                            english_text = parts_text[1]
                    else:
                        english_text = text
                    
                    # 去除ASS样式标签
                    chinese_text = re.sub(r'\{[^}]*\}', '', chinese_text).strip()
                    english_text = re.sub(r'\{[^}]*\}', '', english_text).strip()
                    
                    if english_text:
                        # 清理英文文本用于匹配
                        english_clean = re.sub(r'[^\w\s]', '', english_text.lower())
                        dialogues_map[english_clean] = (chinese_text, english_text)
    
    return dialogues_map


def find_chinese_for_sentence(sentence: str, dialogues_map: dict) -> str:
    """在字幕映射中查找对应的中文"""
    sentence_clean = re.sub(r'[^\w\s]', '', sentence.lower())
    
    # 精确匹配
    if sentence_clean in dialogues_map:
        return dialogues_map[sentence_clean][0]
    
    # 模糊匹配
    for key, (chinese, english) in dialogues_map.items():
        if sentence_clean in key or key in sentence_clean:
            return chinese
    
    return ""


def store_media_file(file_path: str, filename: str) -> bool:
    """
    将文件存储到Anki媒体库
    包含完善的错误处理和验证，确保文件真正存储成功
    """
    try:
        # 1. 先删除Anki中可能存在的同名文件（确保更新）
        try:
            delete_result = invoke("deleteMediaFile", filename=filename)
            # 不管删除是否成功都继续，因为文件可能本来就不存在
        except:
            pass  # 忽略删除错误
        
        # 2. 读取文件
        with open(file_path, 'rb') as f:
            file_data = f.read()
        
        if not file_data:
            print(f"  [错误] 文件为空: {file_path}")
            return False
        
        # 3. 编码并存储
        encoded = base64.b64encode(file_data).decode('utf-8')
        result = invoke("storeMediaFile", filename=filename, data=encoded)
        
        # 4. 验证存储结果
        if result is None:
            print(f"  [错误] 存储媒体文件失败: 无响应 (文件: {filename})")
            return False
        
        if result.get("error"):
            error_msg = result.get("error", "未知错误")
            print(f"  [错误] 存储媒体文件失败: {error_msg} (文件: {filename})")
            return False
        
        # 5. 验证 result 字段
        result_value = result.get("result")
        if result_value is False:
            print(f"  [错误] 存储媒体文件失败: result 为 False (文件: {filename})")
            return False
        
        # 6. 所有验证通过
        print(f"  [成功] 存储媒体文件: {filename} ({len(file_data)} 字节)")
        return True
        
    except FileNotFoundError:
        print(f"  [错误] 文件不存在: {file_path}")
        return False
    except PermissionError:
        print(f"  [错误] 无权限读取文件: {file_path}")
        return False
    except requests.RequestException as e:
        print(f"  [错误] 网络错误，无法连接 AnkiConnect: {e}")
        return False
    except Exception as e:
        print(f"  [错误] 存储媒体文件异常 {file_path}: {e}")
        import traceback
        traceback.print_exc()
        return False


def find_media_files(word: str, sentence: str, audio_dir: Path) -> Tuple[Optional[Path], Optional[Path]]:
    """查找对应的图片和音频文件（仅新格式：数字_单词.jpg）"""
    safe_word = re.sub(r'[^\w\s-]', '', word).strip().replace(' ', '_')
    word_variants = [word, word.capitalize(), word.title(), safe_word]
    
    for variant in word_variants:
        # 检查新格式：数字_单词.jpg
        pattern_new = f"*_{variant}.jpg"
        matches = list(audio_dir.glob(pattern_new))
        
        if matches:
            image_file = matches[0]
            audio_file = audio_dir / image_file.name.replace('.jpg', '.mp3')
            if audio_file.exists():
                return image_file, audio_file
    
    return None, None


def format_timestamp(time_str: str) -> str:
    """
    将ASS时间格式转换为显示格式
    输入: 0:03:16.55 (小时:分钟:秒.百分秒)
    输出: 0:03:16:55 (小时:分钟:秒:百分秒)
    """
    if not time_str:
        return ""
    
    parts = time_str.split(':')
    if len(parts) == 3:
        hours = parts[0]
        minutes = parts[1]
        seconds_parts = parts[2].split('.')
        seconds = seconds_parts[0]
        centiseconds = seconds_parts[1] if len(seconds_parts) > 1 else "00"
        # 只保留前两位
        if len(centiseconds) > 2:
            centiseconds = centiseconds[:2]
        elif len(centiseconds) == 1:
            centiseconds = centiseconds + "0"
        return f"{hours}:{minutes}:{seconds}:{centiseconds}"
    return time_str


def build_example_with_image(image_filename: str, audio_filename: str, 
                            sentence: str, chinese: str, book_name: str = "Tenet",
                            timestamp: str = "") -> str:
    """构建包含图片的例句HTML"""
    escaped_sentence = html.escape(sentence)
    escaped_chinese = html.escape(chinese) if chinese else ""
    
    # 格式化时间戳
    formatted_timestamp = format_timestamp(timestamp) if timestamp else ""
    meta_text = f" — 《{html.escape(book_name)}》"
    if formatted_timestamp:
        meta_text += f" {formatted_timestamp}"
    
    example_html = f"""
    <div class='example'>
        <div style="text-align: center; margin: 15px 0;">
            <a href="javascript:void(0);" onclick="
                (function() {{
                    var audioId = 'audio-' + '{image_filename}'.replace(/[^a-zA-Z0-9]/g, '');
                    var audioEl = document.getElementById(audioId);
                    if (!audioEl) {{
                        audioEl = document.createElement('audio');
                        audioEl.id = audioId;
                        audioEl.src = '{audio_filename}';
                        document.body.appendChild(audioEl);
                    }}
                    audioEl.play();
                }})();
                return false;
            ">
                <img src="{image_filename}" style="max-width: 100%; cursor: pointer; border: 2px solid #ddd; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.1);" />
            </a>
        </div>
        <div class='example-text' style="text-align: center; margin-top: 10px;">
            {escaped_sentence}
        </div>
        {f'<div class="definition-ch" style="text-align: center; margin-top: 5px;">{escaped_chinese}</div>' if escaped_chinese else ''}
        <div class='example-meta'>{meta_text}</div>
    </div>
    """
    return example_html


def build_blanked_example(sentence: str, target_word: str, book_name: str = "Movie", timestamp: str = "") -> str:
    """构建Blanked_Examples字段"""
    from shared.anki.anki import replace_alnum_with_underscores
    
    escaped_sentence = html.escape(sentence)
    escaped_target = html.escape(target_word.strip())
    
    if " " in target_word:
        pattern = re.compile(re.escape(escaped_target), re.IGNORECASE)
    else:
        pattern = re.compile(r'\b' + re.escape(escaped_target) + r'\b', re.IGNORECASE)
    
    blanked_sentence = pattern.sub(replace_alnum_with_underscores, sentence)
    escaped_blanked = html.escape(blanked_sentence)
    
    # 格式化时间戳
    formatted_timestamp = format_timestamp(timestamp) if timestamp else ""
    meta_text = f" — 《{html.escape(book_name)}》"
    if formatted_timestamp:
        meta_text += f" {formatted_timestamp}"
    
    return (
        "<div class='example'>"
        f"<div class='example-text' style='text-align: left;'>{escaped_blanked}</div>"
        f"<div class='example-meta' style='text-align: right;'>{meta_text}</div>"
        "</div>"
    )


def normalize_verb(word: str) -> str:
    """
    一般规范化规则：处理常见的动词形式
    返回: 规范化后的单词
    """
    word_lower = word.lower()
    
    # 规则1: -ing 结尾的动词
    if word_lower.endswith('ing') and len(word_lower) > 3:
        base = word_lower[:-3]  # 去掉 'ing'
        
        # 如果以 'e' 结尾，去掉 'e'（如 unspooling -> unspool）
        if base.endswith('e'):
            return base[:-1]
        # 如果以双辅音结尾，去掉一个（如 running -> run）
        elif len(base) > 2 and base[-1] == base[-2] and base[-1] in 'bcdfghjklmnpqrstvwxz':
            return base[:-1]
        else:
            return base
    
    # 规则2: -ed 结尾的动词
    if word_lower.endswith('ed') and len(word_lower) > 2:
        base = word_lower[:-2]
        if base.endswith('e'):
            return base[:-1]
        # 如果以双辅音结尾，去掉一个
        elif len(base) > 2 and base[-1] == base[-2] and base[-1] in 'bcdfghjklmnpqrstvwxz':
            return base[:-1]
        return base
    
    # 规则3: -s 结尾（第三人称单数）
    if word_lower.endswith('s') and len(word_lower) > 1:
        base = word_lower[:-1]
        if base.endswith('e'):
            return base[:-1]
        return base
    
    # 规则4: -es 结尾
    if word_lower.endswith('es') and len(word_lower) > 2:
        base = word_lower[:-2]
        return base
    
    return word_lower


def lemmatize_with_nltk_spacy(sentence: str, target_word: str) -> Optional[Tuple[str, str]]:
    """
    方法1: 使用 NLTK WordNetLemmatizer + spaCy 词性标注
    返回: (prototype, pos) 或 None
    """
    try:
        from nltk.stem import WordNetLemmatizer
        from nltk.corpus import wordnet
        
        # 初始化 lemmatizer（可以缓存）
        if not hasattr(lemmatize_with_nltk_spacy, 'lemmatizer'):
            try:
                lemmatize_with_nltk_spacy.lemmatizer = WordNetLemmatizer()
            except LookupError:
                # WordNet 数据未下载
                import nltk
                try:
                    nltk.download('wordnet', quiet=True)
                    lemmatize_with_nltk_spacy.lemmatizer = WordNetLemmatizer()
                except Exception as e:
                    print(f"  [警告] NLTK WordNet 未安装: {e}")
                    return None
        
        lemmatizer = lemmatize_with_nltk_spacy.lemmatizer
        
        # 词性映射
        def convert_spacy_pos_to_wordnet(spacy_pos: str) -> str:
            mapping = {
                'VERB': wordnet.VERB,
                'NOUN': wordnet.NOUN,
                'ADJ': wordnet.ADJ,
                'ADV': wordnet.ADV,
            }
            return mapping.get(spacy_pos, wordnet.NOUN)
        
        # 使用 spaCy 获取词性
        doc = nlp(sentence)
        for token in doc:
            if token.text.lower() == target_word.lower():
                pos = token.pos_
                
                # 如果是动词，使用 WordNetLemmatizer
                if pos == "VERB":
                    wordnet_pos = convert_spacy_pos_to_wordnet(pos)
                    prototype = lemmatizer.lemmatize(target_word.lower(), pos=wordnet_pos)
                    
                    # 如果 WordNet 返回原词（可能不在词典中），认为失败
                    if prototype != target_word.lower():
                        return prototype, pos
                else:
                    # 非动词，直接返回原词
                    return token.text, pos
        
        return None
    except ImportError:
        print(f"  [警告] NLTK 未安装，跳过 NLTK+spaCy 方法")
        return None
    except Exception as e:
        print(f"  [警告] NLTK+spaCy 方法失败: {e}")
        return None


def lemmatize_with_spacy(sentence: str, target_word: str) -> Optional[Tuple[str, str]]:
    """
    方法2: 使用纯 spaCy 词形还原
    返回: (prototype, pos) 或 None
    """
    try:
        doc = nlp(sentence)
        for token in doc:
            if token.text.lower() == target_word.lower():
                pos = token.pos_
                if pos == "VERB":
                    prototype = token.lemma_
                    # 修正常见的错误：-ing 结尾的动词，lemma 以 e 结尾
                    if target_word.lower().endswith('ing') and prototype.lower().endswith('e'):
                        base = target_word.lower()[:-3]  # 去掉 'ing'
                        if base == prototype.lower()[:-1]:  # 去掉 'e'
                            prototype = base
                    return prototype, pos
                else:
                    return token.text, pos
        return None
    except Exception as e:
        print(f"  [警告] spaCy 方法失败: {e}")
        return None


def lemmatize_with_normalization(sentence: str, target_word: str) -> Optional[Tuple[str, str]]:
    """
    方法3: 使用一般规范化规则
    返回: (prototype, pos) 或 None
    """
    try:
        # 先尝试用 spaCy 获取词性
        doc = nlp(sentence)
        pos = None
        for token in doc:
            if token.text.lower() == target_word.lower():
                pos = token.pos_
                break
        
        # 如果是动词，使用规范化规则
        if pos == "VERB":
            prototype = normalize_verb(target_word)
            # 如果规范化后与原词不同，认为成功
            if prototype != target_word.lower():
                return prototype, pos
        
        # 非动词或规范化失败，返回 None
        return None
    except Exception as e:
        print(f"  [警告] 规范化方法失败: {e}")
        return None


def get_word_prototype_and_pos(sentence: str, target_word: str, 
                               methods: List[str] = None) -> Tuple[str, str]:
    """
    使用多种方法获取单词的原型和词性
    按配置顺序依次尝试，成功一个后停止
    
    Args:
        sentence: 包含目标词的句子
        target_word: 目标单词
        methods: 方法列表，可选。如果为 None，使用默认顺序
    
    Returns:
        (prototype, pos)
    """
    if methods is None:
        methods = ["nltk_spacy", "spacy", "normalization"]
    
    # 方法映射
    method_map = {
        "nltk_spacy": lemmatize_with_nltk_spacy,
        "spacy": lemmatize_with_spacy,
        "normalization": lemmatize_with_normalization,
    }
    
    # 依次尝试每种方法
    for method_name in methods:
        if method_name not in method_map:
            print(f"  [警告] 未知的方法: {method_name}，跳过")
            continue
        
        method_func = method_map[method_name]
        result = method_func(sentence, target_word)
        
        if result is not None:
            prototype, pos = result
            print(f"  [成功] 使用方法 '{method_name}': {prototype}, 词性: {pos}")
            return prototype, pos
    
    # 所有方法都失败，回退到原始单词
    print(f"  [回退] 所有方法失败，使用原始单词: {target_word}")
    return target_word, ""


def find_note_ids_by_word(deck_name: str, word_prototype: str) -> List[int]:
    """只在目标牌组里查找已有笔记。"""
    prototype = (word_prototype or "").strip()
    if not prototype:
        return []

    escaped = prototype.replace('"', '\\"')
    queries = [
        f'deck:"{deck_name}" Word:"{escaped}"',
        f'deck:"{deck_name}" "Word:{prototype}"',
    ]

    note_ids: List[int] = []
    seen: set[int] = set()
    for query in queries:
        result = invoke("findNotes", query=query).get("result", [])
        for note_id in result:
            if note_id not in seen:
                seen.add(note_id)
                note_ids.append(note_id)
    return note_ids


def normalize_anki_tag(book_name: str) -> str:
    raw = (book_name or "").strip()
    if not raw:
        return ""

    raw_spaced = raw.replace("_", " ")

    economist_bracket = re.search(r"The\s*Economist\s*\[([A-Za-z]{3})\s+(\d{1,2})(?:st|nd|rd|th)?\s+(\d{4})\]", raw_spaced, re.I)
    if economist_bracket:
        month_map = {
            "jan": 1,
            "feb": 2,
            "mar": 3,
            "apr": 4,
            "may": 5,
            "jun": 6,
            "jul": 7,
            "aug": 8,
            "sep": 9,
            "oct": 10,
            "nov": 11,
            "dec": 12,
        }
        month = month_map.get(economist_bracket.group(1).lower())
        if month is not None:
            day = int(economist_bracket.group(2))
            year = int(economist_bracket.group(3))
            return f"the_economist_{year:04d}_{month:02d}_{day:02d}"

    economist_numeric = re.search(r"The\s*Economist[._\s-]*(\d{4})[._-](\d{2})[._-](\d{2})", raw_spaced, re.I)
    if economist_numeric:
        year = int(economist_numeric.group(1))
        month = int(economist_numeric.group(2))
        day = int(economist_numeric.group(3))
        return f"the_economist_{year:04d}_{month:02d}_{day:02d}"

    sanitized = re.sub(r"[^A-Za-z0-9]+", "_", raw).strip("_").lower()
    return re.sub(r"_+", "_", sanitized)


def ensure_note_tags(note_ids: List[int], book_name: str) -> None:
    tag = normalize_anki_tag(book_name)
    if not note_ids or not tag:
        return
    invoke("addTags", notes=note_ids, tags=tag)


def check_if_example_exists(deck_name: str, word_prototype: str, image_filename: str, sentence: str) -> bool:
    """
    检查单词和例句是否已存在
    返回: True表示已存在，False表示不存在
    """
    note_ids = find_note_ids_by_word(deck_name, word_prototype)
    
    if not note_ids:
        return False  # 单词不存在
    
    # 单词存在，检查例句
    note_info = invoke("notesInfo", notes=note_ids).get("result", [])
    if note_info:
        existing_examples_field = note_info[0].get("fields", {}).get("Examples", {}).get("value", "")
        
        # 检查图片文件名是否已存在
        if image_filename and image_filename in existing_examples_field:
            return True
        
        # 检查句子文本是否已存在
        if sentence and sentence in existing_examples_field:
            return True
    
    return False  # 例句不存在


def is_word_info_valid(word_info: Dict[str, Any]) -> Tuple[bool, str]:
    """
    检查 word_info 是否有效
    返回: (is_valid, error_message)
    """
    if not word_info:
        return False, "word_info 为空（None 或空字典）"
    
    if not isinstance(word_info, dict):
        return False, f"word_info 类型错误: {type(word_info)}"
    
    pos_list = word_info.get("partOfSpeech") or []
    if not pos_list:
        return False, "word_info 中没有 partOfSpeech 字段或为空"
    
    # 检查是否有有效的 partOfSpeech（至少有一个包含 wordPrototype、definitions 或 phrases）
    has_valid_pos = False
    for pos in pos_list:
        if pos.get("wordPrototype") or pos.get("definitions") or pos.get("phrases"):
            has_valid_pos = True
            break
    
    if not has_valid_pos:
        # 检查是否有 word 字段
        word = word_info.get("word", "").strip()
        if not word:
            return False, "word_info 无效：partOfSpeech 中没有任何有效内容（wordPrototype、definitions、phrases 都为空），且没有 word 字段"
        # 如果有 word 字段，至少可以创建基本笔记
        return True, ""
    
    return True, ""


def handle_failed_word_with_media(word: str, file_number: int, audio_dir_path: str, reason: str = "Cambridge Dictionary lookup failed"):
    """
    处理获取失败的单词，记录到失败文件并删除对应的媒体文件
    
    Args:
        word: 失败的单词
        file_number: 文件序号  
        audio_dir_path: 音频目录路径
        reason: 失败原因
    """
    from pathlib import Path
    import re
    from datetime import datetime
    
    try:
        audio_dir = Path(audio_dir_path)
        if not audio_dir.exists():
            print(f"  [错误] 音频目录不存在: {audio_dir}")
            return
        
        # 失败单词记录文件
        failed_words_file = audio_dir / "failed_words.txt"
        
        # 清理单词名称（与原代码逻辑保持一致）
        safe_word = re.sub(r'[^\w\s-]', '', word).strip().replace(' ', '_')
        
        # 构建文件路径（格式：数字_单词.扩展名）
        mp3_path = audio_dir / f"{file_number:03d}_{safe_word}.mp3"
        jpg_path = audio_dir / f"{file_number:03d}_{safe_word}.jpg"
        
        # 记录失败信息
        if not failed_words_file.exists():
            with open(failed_words_file, 'w', encoding='utf-8') as f:
                f.write("# 失败的单词记录\n")
                f.write("# 格式：序号\t单词\t失败原因\t时间戳\n")
                f.write("# ================================================\n\n")
        
        # 追加失败记录
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(failed_words_file, 'a', encoding='utf-8') as f:
            f.write(f"{file_number:03d}\t{word}\t{reason}\t{timestamp}\n")
        
        print(f"  [记录] 已记录失败单词到: {failed_words_file.name}")
        
        # 删除媒体文件
        files_deleted = []
        
        if mp3_path.exists():
            try:
                mp3_path.unlink()
                files_deleted.append(f"音频文件: {mp3_path.name}")
                print(f"  [删除] 已删除音频文件: {mp3_path.name}")
            except Exception as e:
                print(f"  [错误] 删除音频文件失败: {e}")
        
        if jpg_path.exists():
            try:
                jpg_path.unlink()
                files_deleted.append(f"图片文件: {jpg_path.name}")
                print(f"  [删除] 已删除图片文件: {jpg_path.name}")
            except Exception as e:
                print(f"  [错误] 删除图片文件失败: {e}")
        
        if files_deleted:
            print(f"  [清理] 共删除 {len(files_deleted)} 个文件")
        else:
            print(f"  [跳过] 没有找到对应的媒体文件")
            
    except Exception as e:
        print(f"  [错误] 处理失败单词异常: {e}")
        import traceback
        traceback.print_exc()


def extract_sequence_number_from_filename(image_filename: str) -> Optional[int]:
    """
    从文件名中提取序号
    例如: "196_dufus.jpg" -> 196
    """
    import re
    match = re.match(r'^(\d+)_', image_filename)
    if match:
        return int(match.group(1))
    return None


def add_or_update_word_to_anki(deck_name: str, word_info: Dict[str, Any], 
                               image_html: str, blanked_html: str, audio_filename: str,
                               sentence: str = None, book_name: str = "Movie"):
    """
    添加或更新单词到Anki
    如果单词已存在，则添加例句；否则创建新笔记
    """
    # 首先检查 word_info 是否有效
    is_valid, error_msg = is_word_info_valid(word_info)
    if not is_valid:
        print(f"  [错误] word_info 无效: {error_msg}")
        print(f"  [错误] 跳过导入，请检查单词 '{sentence.split()[0] if sentence else 'unknown'}' 是否正确")
        return False
    
    # 获取单词原型
    pos_list = word_info.get("partOfSpeech") or []
    primary_pos = pos_list[0] if pos_list else {}
    word_prototype = (primary_pos.get("wordPrototype") or word_info.get("word") or "").strip()
    
    # 如果 word_prototype 为空，尝试从 sentence 中提取单词
    if not word_prototype and sentence:
        # 从句子中提取第一个单词作为原型
        first_word = sentence.split()[0] if sentence.split() else ""
        word_prototype = re.sub(r'[^\w\s-]', '', first_word).strip()
    
    # 如果仍然为空，报错
    if not word_prototype:
        print(f"  [错误] 无法确定单词原型，跳过导入")
        print(f"  [错误] word_info: {word_info}")
        return False
    
    # 构建字段
    fields = build_html_from_word_info(word_info)
    audio_markup = ensure_pronunciation_audio(word_info)
    
    if audio_markup:
        pronunciation_field = fields.get("Pronunciation", "")
        fields["Pronunciation"] = f"{audio_markup}\n{pronunciation_field}" if pronunciation_field else audio_markup
        pos_def_field = fields.get("POS_Definitions", "")
        fields["POS_Definitions"] = f"{audio_markup}\n{pos_def_field}" if pos_def_field else audio_markup
    
    # 添加图片例句到Examples字段
    existing_examples = fields.get("Examples", "")
    if existing_examples:
        fields["Examples"] = existing_examples + image_html
    else:
        fields["Examples"] = image_html
    
    # 添加Blanked_Examples
    existing_blanked = fields.get("Blanked_Examples", "")
    if existing_blanked:
        fields["Blanked_Examples"] = existing_blanked + blanked_html
    else:
        fields["Blanked_Examples"] = blanked_html
    
    # 检查单词是否已存在
    note_ids = find_note_ids_by_word(deck_name, word_prototype)
    
    if note_ids:
        # 单词已存在，直接添加新例句（不检测重复）
        print(f"  [更新] 单词 '{word_prototype}' 已存在，添加新例句...")
        note_info = invoke("notesInfo", notes=note_ids).get("result", [])
        if note_info:
            existing_examples_field = note_info[0].get("fields", {}).get("Examples", {}).get("value", "")
            existing_blanked = note_info[0].get("fields", {}).get("Blanked_Examples", {}).get("value", "")
            
            # 直接添加新例句
            new_examples = existing_examples_field + image_html
            new_blanked = existing_blanked + blanked_html
            
            result = invoke("updateNoteFields", 
                          note={"id": note_ids[0], 
                               "fields": {"Examples": new_examples, "Blanked_Examples": new_blanked}})
            if result and not result.get("error"):
                ensure_note_tags([note_ids[0]], book_name)
                print(f"  [成功] 已添加例句到 '{word_prototype}'")
                return True
            else:
                print(f"  [失败] 更新失败: {result.get('error', '未知错误')}")
                return False
        return False
    else:
        # 单词不存在，创建新笔记
        if " " in word_prototype:
            tags = "phrase"
        else:
            tags = "word"
        
        # 检查必填字段是否为空
        if not word_prototype:
            print(f"  [错误] Word 字段为空，无法创建笔记")
            return False
        
        # 确保至少有一个非空字段（除了 Word）
        has_content = any([
            fields.get("Pronunciation", ""),
            fields.get("Definition", ""),
            fields.get("POS_Definitions", ""),
            fields.get("Examples", ""),
            fields.get("Blanked_Examples", "")
        ])
        
        if not has_content:
            print(f"  [错误] 所有字段都为空，无法创建笔记")
            return False
        
        note = {
            "deckName": deck_name,
            "modelName": MODEL_NAME,
            "fields": {
                "Word": word_prototype,
                "Pronunciation": fields.get("Pronunciation", ""),
                "Definition": fields.get("Definition", ""),
                "POS_Definitions": fields.get("POS_Definitions", ""),
                "Examples": fields.get("Examples", ""),
                "Blanked_Examples": fields.get("Blanked_Examples", ""),
                "Tags": tags
            },
            # 允许与其他牌组中的同词并存；同牌组内重复由上面的 deck 级查重处理。
            "options": {"allowDuplicate": True},
            "tags": [normalize_anki_tag(book_name)]
        }
        
        result = invoke("addNote", note=note)
        if result and not result.get("error") and result.get("result"):
            ensure_note_tags([result.get("result")], book_name)
            print(f"  [成功] 添加笔记 '{word_prototype}', Note ID: {result.get('result')}")
            return True
        else:
            error_msg = result.get("error", "未知错误") if result else "无响应"
            if "duplicate" in error_msg.lower():
                note_ids = find_note_ids_by_word(deck_name, word_prototype)
                if note_ids:
                    print(f"  [更新] 单词 '{word_prototype}' 已存在，追加新例句...")
                    note_info = invoke("notesInfo", notes=note_ids).get("result", [])
                    if note_info:
                        existing_examples_field = note_info[0].get("fields", {}).get("Examples", {}).get("value", "")
                        existing_blanked = note_info[0].get("fields", {}).get("Blanked_Examples", {}).get("value", "")
                        new_examples = existing_examples_field + image_html
                        new_blanked = existing_blanked + blanked_html
                        update_result = invoke(
                            "updateNoteFields",
                            note={
                                "id": note_ids[0],
                                "fields": {"Examples": new_examples, "Blanked_Examples": new_blanked},
                            },
                        )
                        if update_result and not update_result.get("error"):
                            ensure_note_tags([note_ids[0]], book_name)
                            print(f"  [成功] 已添加例句到 '{word_prototype}'")
                            return True
                        update_error = update_result.get("error", "未知错误") if update_result else "无响应"
                        print(f"  [失败] 重复笔记回退更新失败: {update_error}")
                        return False
            print(f"  [失败] 添加笔记 '{word_prototype}' 失败: {error_msg}")
            return False


def main():
    # 文件路径
    base_dir = REPO_ROOT
    words_file = base_dir / 'data' / 'source' / 'Tenet' / 'Tenet.txt'
    ass_file = base_dir / 'data' / 'source' / 'Tenet' / 'Tenet.2020.IMAX.1080p.BluRay.x264.DTS-HD.MA.5.1-FGT.简体&英文.ass'
    audio_dir = base_dir / 'data' / 'source' / 'Tenet' / 'audio'
    
    # 从路径中提取 book_name
    book_name = words_file.parent.name
    
    # 解析文件
    print("正在解析单词文件...")
    words_sentences = parse_words_file(str(words_file))
    print(f"找到 {len(words_sentences)} 个单词")
    
    print("正在解析字幕文件...")
    dialogues_map = parse_ass_file(str(ass_file))
    print(f"找到 {len(dialogues_map)} 条字幕")
    
    # 确保牌组和模型存在
    if not ensure_model_and_deck(DECK_NAME, MODEL_NAME):
        print("错误: 无法继续，请先创建模型")
        return
    
    # 处理每个单词
    print(f"\n开始导入单词到Anki牌组 '{DECK_NAME}'...")
    success_count = 0
    fail_count = 0
    
    for i, (word, sentence) in enumerate(words_sentences, 1):
        print(f"\n[{i}/{len(words_sentences)}] 处理单词: {word}")
        print(f"  例句: {sentence}")
        
        try:
            # 1. 使用NLP获取单词原型和词性
            prototype, pos = get_word_prototype_and_pos(sentence, word)
            print(f"  原型: {prototype}, 词性: {pos}")
            
            # 2. 查找媒体文件（需要先找到文件名才能检查重复）
            image_file, audio_file = find_media_files(word, sentence, audio_dir)
            if not image_file or not audio_file:
                print(f"  [跳过] 未找到对应的图片或音频文件")
                fail_count += 1
                continue
            
            image_filename = image_file.name
            audio_filename = audio_file.name
            
            # 3. 不再检查重复性，直接处理所有内容
            
            # 4. 从Cambridge Dictionary获取单词信息（只有在需要时才爬虫）
            print(f"  正在从Cambridge Dictionary获取信息...")
            word_info = get_word_info_by_word(prototype, sleep=0.5)
            
            # 检查获取的单词信息是否有效
            is_valid, error_msg = is_word_info_valid(word_info)
            
            if not is_valid:
                print(f"  [错误] 无法获取单词信息: {error_msg}")
                print(f"  [错误] 单词 '{prototype}' 可能不存在于 Cambridge Dictionary 或网络请求失败")
                
                # 从文件名提取序号
                file_number = extract_sequence_number_from_filename(image_filename)
                if file_number is not None:
                    # 处理失败的单词：记录到失败文件并删除媒体文件
                    handle_failed_word_with_media(word, file_number, str(audio_dir), error_msg)
                    fail_count += 1
                    continue
                else:
                    print(f"  [错误] 无法从文件名 {image_filename} 提取序号")
                    fail_count += 1
                    continue
            
            if not word_info or not word_info.get("partOfSpeech"):
                print(f"  [警告] 未获取到单词信息，使用基本信息")
                word_info = {
                    "word": prototype,
                    "wordUrl": "",
                    "partOfSpeech": [{
                        "type": pos,
                        "wordPrototype": prototype,
                        "pronunciationUK": {"phonetic": "", "pronUrl": ""},
                        "pronunciationUS": {"phonetic": "", "pronUrl": ""},
                        "definitions": [],
                        "phrases": [],
                        "phraseDefinitions": []
                    }]
                }
            
            # 5. 从ASS文件获取中文翻译
            chinese_text = find_chinese_for_sentence(sentence, dialogues_map)
            
            # 6. 存储媒体文件到Anki
            print(f"  图片: {image_filename}")
            print(f"  音频: {audio_filename}")
            
            if not store_media_file(str(image_file), image_filename):
                print(f"  [失败] 存储图片失败")
                fail_count += 1
                continue
            
            if not store_media_file(str(audio_file), audio_filename):
                print(f"  [失败] 存储音频失败")
                fail_count += 1
                continue
            
            # 7. 构建图片例句HTML和Blanked_Examples
            image_html = build_example_with_image(image_filename, audio_filename, sentence, chinese_text, book_name=book_name)
            blanked_html = build_blanked_example(sentence, word, book_name=book_name)
            
            # 8. 添加或更新到Anki
            add_or_update_word_to_anki(DECK_NAME, word_info, image_html, blanked_html, audio_filename, sentence)
            success_count += 1
            
        except Exception as e:
            print(f"  [错误] 处理失败: {e}")
            import traceback
            traceback.print_exc()
            fail_count += 1
    
    print(f"\n{'='*50}")
    print(f"导入完成!")
    print(f"成功: {success_count} 个")
    print(f"失败: {fail_count} 个")
    print(f"{'='*50}")


if __name__ == '__main__':
    main()
