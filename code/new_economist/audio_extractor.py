"""
音频提取模块

使用 WhisperX 进行转写和 forced alignment，
然后定位句子时间戳并用 ffmpeg 剪切音频片段。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from shared.common.paths import NEW_ECONOMIST_DATA_DIR

AUDIO_CACHE_DIR = NEW_ECONOMIST_DATA_DIR / "audio"
FFMPEG_SRC_CACHE = NEW_ECONOMIST_DATA_DIR / "_ffmpeg_src"

# WhisperX 模型缓存
_WHISPERX_MODEL_CACHE: dict[tuple[str, str], Any] = {}
_ALIGN_MODEL_CACHE: dict[tuple[str, str], Any] = {}


def normalize_text(text: str) -> str:
    """归一化文本用于比较"""
    import html
    text = html.unescape(text or "")
    text = text.replace("\xa0", " ")
    text = text.replace("'", "'").replace("'", "'")
    text = text.replace(""", '"').replace(""", '"')
    text = text.replace("–", "-").replace("—", "-")
    text = re.sub(r"[^\w\s]", "", text.lower())
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def get_whisperx_model(model_name: str = "large-v3", device: str = "cuda"):
    """获取或加载 WhisperX 模型"""
    import whisperx
    
    key = (model_name, device)
    if key not in _WHISPERX_MODEL_CACHE:
        compute_type = "float16" if device == "cuda" else "int8"
        _WHISPERX_MODEL_CACHE[key] = whisperx.load_model(
            model_name, device, compute_type=compute_type
        )
    return _WHISPERX_MODEL_CACHE[key]


def get_align_model(language: str = "en", device: str = "cuda"):
    """获取或加载对齐模型"""
    import whisperx
    
    key = (language, device)
    if key not in _ALIGN_MODEL_CACHE:
        model, metadata = whisperx.load_align_model(language, device)
        _ALIGN_MODEL_CACHE[key] = (model, metadata)
    return _ALIGN_MODEL_CACHE[key]


def transcribe_with_whisperx(
    mp3_path: Path,
    model_name: str = "large-v3",
    device: str = "cuda",
    language: str = "en",
    refresh: bool = False,
) -> dict:
    """
    使用 WhisperX 进行转写 + forced alignment
    
    Args:
        mp3_path: MP3 文件路径
        model_name: Whisper 模型名称
        device: 计算设备 (cuda/cpu)
        language: 语言代码
        refresh: 是否强制重新转写
        
    Returns:
        包含 segments 和 word_segments 的字典
    """
    import whisperx
    
    cache_path = mp3_path.with_suffix(mp3_path.suffix + ".whisperx.json")
    mtime = mp3_path.stat().st_mtime
    
    # 检查缓存
    if not refresh and cache_path.exists():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if data.get("source_mtime") == mtime and data.get("segments"):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    
    # 加载音频
    audio = whisperx.load_audio(str(mp3_path))
    
    # 转写
    model = get_whisperx_model(model_name, device)
    result = model.transcribe(audio, language=language)
    
    # Forced alignment
    align_model, metadata = get_align_model(language, device)
    result = whisperx.align(
        result["segments"],
        align_model,
        metadata,
        audio,
        device,
        return_char_alignments=False,
    )
    
    # 构建缓存数据
    segments = []
    words = []
    
    for seg in result.get("segments", []):
        seg_words = []
        for w in seg.get("words", []):
            word_item = {
                "start": float(w.get("start", 0)),
                "end": float(w.get("end", 0)),
                "word": (w.get("word") or "").strip(),
                "score": float(w.get("score", 0)),
            }
            seg_words.append(word_item)
            words.append(word_item)
        
        segments.append({
            "start": float(seg.get("start", 0)),
            "end": float(seg.get("end", 0)),
            "text": (seg.get("text") or "").strip(),
            "words": seg_words,
        })
    
    payload = {
        "segments": segments,
        "word_segments": words,
        "model": model_name,
        "language": language,
        "source_mtime": mtime,
    }
    
    # 保存缓存
    try:
        cache_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
    except OSError:
        pass
    
    return payload


def transcribe_with_faster_whisper(
    mp3_path: Path,
    model_name: str = "base",
    device: str = "auto",
    refresh: bool = False,
) -> dict:
    """
    使用 faster-whisper 进行转写（备用方案）
    
    Args:
        mp3_path: MP3 文件路径
        model_name: Whisper 模型名称
        device: 计算设备
        refresh: 是否强制重新转写
        
    Returns:
        包含 segments 和 words 的字典
    """
    from faster_whisper import WhisperModel
    
    cache_path = mp3_path.with_suffix(mp3_path.suffix + ".whisper.json")
    mtime = mp3_path.stat().st_mtime
    
    # 检查缓存
    if not refresh and cache_path.exists():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if data.get("source_mtime") == mtime and data.get("segments"):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    
    # 加载模型
    compute_type = "float16" if device == "cuda" else "int8"
    model = WhisperModel(model_name, device=device, compute_type=compute_type)
    
    # 转写
    segs, info = model.transcribe(
        str(mp3_path), language="en", word_timestamps=True, vad_filter=True
    )
    
    segments = []
    words = []
    
    for seg in segs:
        seg_words = []
        if seg.words:
            for w in seg.words:
                word_item = {
                    "start": float(w.start),
                    "end": float(w.end),
                    "word": (w.word or "").strip(),
                }
                seg_words.append(word_item)
                words.append(word_item)
        
        segments.append({
            "start": float(seg.start),
            "end": float(seg.end),
            "text": (seg.text or "").strip(),
            "words": seg_words,
        })
    
    payload = {
        "segments": segments,
        "words": words,
        "model": model_name,
        "language": getattr(info, "language", None),
        "source_mtime": mtime,
    }
    
    # 保存缓存
    try:
        cache_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
    except OSError:
        pass
    
    return payload


def load_transcript(mp3_path: Path) -> dict | None:
    """加载已有的转写结果"""
    # 优先加载 WhisperX 结果
    whisperx_cache = mp3_path.with_suffix(mp3_path.suffix + ".whisperx.json")
    if whisperx_cache.exists():
        try:
            return json.loads(whisperx_cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    
    # 回退到 faster-whisper 结果
    whisper_cache = mp3_path.with_suffix(mp3_path.suffix + ".whisper.json")
    if whisper_cache.exists():
        try:
            return json.loads(whisper_cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    
    return None


def find_sentence_in_transcript(
    transcript: dict,
    sentence: str,
    must_contain: str = "",
) -> tuple[float, float, str] | None:
    """
    在转写结果中定位句子
    
    Args:
        transcript: 转写结果
        sentence: 要查找的句子
        must_contain: 必须包含的文本
        
    Returns:
        (start_time, end_time, matched_text) 或 None
    """
    try:
        from rapidfuzz import fuzz
        use_rapidfuzz = True
    except ImportError:
        from difflib import SequenceMatcher
        use_rapidfuzz = False
    
    segments = transcript.get("segments") or []
    if not segments:
        return None
    
    query = normalize_text(sentence)
    must_contain_norm = normalize_text(must_contain) if must_contain else ""
    
    if not query:
        return None
    
    def window_text(i0: int, i1: int) -> tuple[str, str]:
        raw = " ".join(segments[j].get("text", "") for j in range(i0, i1 + 1)).strip()
        return raw, normalize_text(raw)
    
    n = len(segments)
    
    # 精确匹配
    for w in range(1, min(25, n) + 1):
        for i in range(n - w + 1):
            raw, ch = window_text(i, i + w - 1)
            if not ch:
                continue
            if query in ch:
                if must_contain_norm and must_contain_norm not in ch:
                    continue
                t0 = float(segments[i]["start"])
                t1 = float(segments[i + w - 1]["end"])
                return t0, t1, raw.strip()
    
    # 模糊匹配
    qn = len(query)
    min_ch = max(18, int(0.28 * qn)) if qn >= 24 else max(8, int(0.5 * qn))
    best: tuple[float, int, int] | None = None
    
    for w in range(1, min(25, n) + 1):
        for i in range(n - w + 1):
            _, ch = window_text(i, i + w - 1)
            if len(ch) < min_ch:
                continue
            
            if use_rapidfuzz:
                sc = float(fuzz.partial_ratio(query, ch))
            else:
                sc = SequenceMatcher(None, query, ch).ratio() * 100
            
            if best is None or sc > best[0]:
                best = (sc, i, i + w - 1)
    
    if not best or best[0] < 82.0:
        return None
    
    _, i0, i1 = best
    raw, ch = window_text(i0, i1)
    
    if must_contain_norm and must_contain_norm not in ch:
        return None
    
    t0 = float(segments[i0]["start"])
    t1 = float(segments[i1]["end"])
    return t0, t1, raw.strip()


def refine_timestamps_with_words(
    transcript: dict,
    t0: float,
    t1: float,
    sentence: str,
) -> tuple[float, float]:
    """使用词级时间戳精确化句子边界"""
    words = transcript.get("word_segments") or transcript.get("words") or []
    if not words:
        return t0, t1
    
    query_tokens = re.findall(r"\w+", normalize_text(sentence))
    if not query_tokens:
        return t0, t1
    
    # 找到时间范围内的词
    local_tokens: list[str] = []
    local_spans: list[tuple[float, float]] = []
    
    for w in words:
        ws = float(w.get("start", 0))
        we = float(w.get("end", 0))
        if ws < t0 - 0.05 or we > t1 + 0.05:
            continue
        
        word_text = normalize_text(str(w.get("word", "")))
        pieces = re.findall(r"\w+", word_text)
        for piece in pieces:
            if piece:
                local_tokens.append(piece)
                local_spans.append((ws, we))
    
    qn = len(query_tokens)
    ln = len(local_tokens)
    
    if qn == 0 or ln < qn:
        return t0, t1
    
    # 滑动窗口匹配
    for start in range(ln - qn + 1):
        if local_tokens[start:start + qn] == query_tokens:
            return local_spans[start][0], local_spans[start + qn - 1][1]
    
    return t0, t1


def ffmpeg_safe_path(src: Path) -> Path:
    """处理包含非 ASCII 字符的路径"""
    if all(ord(ch) < 128 for ch in str(src)):
        return src
    
    FFMPEG_SRC_CACHE.mkdir(parents=True, exist_ok=True)
    proxy = FFMPEG_SRC_CACHE / f"{hashlib.md5(str(src).encode('utf-8')).hexdigest()}{src.suffix.lower()}"
    
    if proxy.exists():
        return proxy
    
    try:
        os.link(src, proxy)
        return proxy
    except OSError:
        pass
    
    try:
        shutil.copy2(src, proxy)
        return proxy
    except OSError:
        return src


def probe_duration(path: Path) -> float | None:
    """获取音频时长"""
    safe_path = ffmpeg_safe_path(path)
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(safe_path),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        return float(result.stdout.strip())
    except (FileNotFoundError, subprocess.CalledProcessError, ValueError, TimeoutError):
        return None


def ffmpeg_cut(
    src: Path,
    t0: float,
    t1: float,
    dest: Path,
    pad: float = 0.2,
) -> bool:
    """使用 ffmpeg 剪切音频片段"""
    safe_src = ffmpeg_safe_path(src)
    duration = probe_duration(safe_src)
    
    start = max(0.0, t0 - pad)
    end = t1 + pad
    if duration is not None:
        end = min(end, duration)
    
    dur = max(0.5, end - start)
    
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(safe_src),
                "-ss", f"{start:.3f}",
                "-t", f"{dur:.3f}",
                "-vn",
                "-acodec", "libmp3lame",
                "-ab", "192k",
                "-ar", "44100",
                str(dest),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        return False


def extract_sentence_clip(
    mp3_path: Path,
    sentence: str,
    output_path: Path | None = None,
    must_contain: str = "",
    pad: float = 0.2,
    use_whisperx: bool = True,
    model: str = "large-v3",
    device: str = "cuda",
) -> dict | None:
    """
    从 MP3 中提取包含指定句子的音频片段
    
    Args:
        mp3_path: MP3 文件路径
        sentence: 要查找的句子
        output_path: 输出路径（可选）
        must_contain: 必须包含的文本
        pad: 前后填充时间（秒）
        use_whisperx: 是否使用 WhisperX
        model: Whisper 模型名称
        device: 计算设备
        
    Returns:
        包含 start, end, matched, out 的字典，或 None
    """
    # 加载或生成转写
    transcript = load_transcript(mp3_path)
    
    if transcript is None:
        if use_whisperx:
            try:
                transcript = transcribe_with_whisperx(mp3_path, model, device)
            except ImportError:
                transcript = transcribe_with_faster_whisper(mp3_path, "base", device)
        else:
            transcript = transcribe_with_faster_whisper(mp3_path, model, device)
    
    # 定位句子
    result = find_sentence_in_transcript(transcript, sentence, must_contain)
    
    if result is None:
        # 重试不带 must_contain
        if must_contain:
            result = find_sentence_in_transcript(transcript, sentence, "")
    
    if result is None:
        return None
    
    t0, t1, matched = result
    
    # 精确化时间戳
    t0, t1 = refine_timestamps_with_words(transcript, t0, t1, sentence)
    
    output = {
        "start": t0,
        "end": t1,
        "matched": matched,
        "mp3": str(mp3_path),
        "out": None,
    }
    
    # 导出音频片段
    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if ffmpeg_cut(mp3_path, t0, t1, output_path, pad):
            output["out"] = str(output_path)
    
    return output


def generate_clip_filename(fingerprint: str, sentence: str) -> str:
    """生成音频片段文件名"""
    key = f"{fingerprint}|{sentence}"
    return f"econ_{hashlib.md5(key.encode('utf-8')).hexdigest()[:10]}.mp3"


if __name__ == "__main__":
    import argparse
    import sys
    
    parser = argparse.ArgumentParser(
        description="从 MP3 中提取包含指定句子的音频片段"
    )
    parser.add_argument("mp3", type=Path, help="MP3 文件路径")
    parser.add_argument("sentence", type=str, help="要查找的句子")
    parser.add_argument("--output", "-o", type=Path, help="输出路径")
    parser.add_argument("--must-contain", type=str, default="", help="必须包含的文本")
    parser.add_argument("--pad", type=float, default=0.2, help="前后填充时间（秒）")
    parser.add_argument("--model", type=str, default="large-v3", help="Whisper 模型")
    parser.add_argument("--device", type=str, default="cuda", help="计算设备")
    parser.add_argument("--no-whisperx", action="store_true", help="不使用 WhisperX")
    
    args = parser.parse_args()
    
    if not args.mp3.exists():
        print(f"MP3 not found: {args.mp3}")
        sys.exit(1)
    
    result = extract_sentence_clip(
        args.mp3,
        args.sentence,
        args.output,
        args.must_contain,
        args.pad,
        not args.no_whisperx,
        args.model,
        args.device,
    )
    
    if result:
        print(f"Found: {result['start']:.2f}s - {result['end']:.2f}s")
        print(f"Matched: {result['matched'][:100]}...")
        if result['out']:
            print(f"Output: {result['out']}")
    else:
        print("Not found")
        sys.exit(1)
