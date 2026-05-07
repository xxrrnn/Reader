"""
MP3 + Whisper 缓存 → 按句子/词定位时间 → 可选 ffmpeg 导出。对外只需 clip_from_mp3。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

# 允许直接执行 `python code/new_economist/clip_from_mp3.py`
if __package__ in {None, ""}:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.common.paths import NEW_ECONOMIST_DATA_DIR

_DIR = Path(__file__).resolve().parent
_MODEL_CACHE: dict[tuple[str, str, str], Any] = {}
_FFMPEG_SRC_CACHE = NEW_ECONOMIST_DATA_DIR / "_ffmpeg_src"


def _resolve_compute_type(device: str) -> str:
    return "float16" if device == "cuda" else "int8"


def _get_whisper_model(model_name: str, device: str, compute_type: str) -> Any:
    from faster_whisper import WhisperModel

    key = (model_name, device, compute_type)
    model = _MODEL_CACHE.get(key)
    if model is not None:
        return model

    model = WhisperModel(model_name, device=device, compute_type=compute_type)
    _MODEL_CACHE[key] = model
    return model


def clip_from_mp3(
    mp3: Path | str,
    text: str,
    out: Path | str | None = None,
    *,
    word_only: bool = False,
    must_contain: str | None = None,
    model: str = "base",
    device: str = "auto",
    refresh: bool = False,
    pad: float = 0.2,
) -> Optional[Dict[str, Any]]:
    """
    在 mp3 的 Whisper 转写里找 text（句子或 word_only=True 时为单词），可选导出片段。

    返回 {"start","end","score","matched","mp3","out"}；未匹配返回 None。
    out 给定且成功导出时 out 为路径字符串，否则为 None。
    """
    from rapidfuzz import fuzz

    path = Path(mp3).resolve()
    cache = path.with_suffix(path.suffix + ".whisper.json")
    mtime = path.stat().st_mtime

    def norm(s: str) -> str:
        return re.sub(r"[^\w\s]", "", (s or "").lower()).strip()

    def load_tr() -> Dict[str, Any]:
        if not refresh and cache.is_file():
            try:
                d = json.loads(cache.read_text(encoding="utf-8"))
                if d.get("source_mtime") == mtime and d.get("segments"):
                    return d
            except (json.JSONDecodeError, OSError):
                pass

        ct = _resolve_compute_type(device)
        m = _get_whisper_model(model, device, ct)
        segs, info = m.transcribe(
            str(path), language="en", word_timestamps=True, vad_filter=True
        )
        segments, words = [], []
        for seg in segs:
            sw = []
            if seg.words:
                for w in seg.words:
                    item = {
                        "start": float(w.start),
                        "end": float(w.end),
                        "word": (w.word or "").strip(),
                    }
                    sw.append(item)
                    words.append(item)
            segments.append(
                {
                    "start": float(seg.start),
                    "end": float(seg.end),
                    "text": (seg.text or "").strip(),
                    "words": sw,
                }
            )
        payload = {
            "segments": segments,
            "words": words,
            "model": model,
            "language": getattr(info, "language", None),
            "source_mtime": mtime,
        }
        try:
            cache.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        return payload

    def whole(hay: str, needle: str) -> bool:
        for m in re.finditer(re.escape(needle), hay, re.I):
            a, b = m.span()
            if (a == 0 or not hay[a - 1].isalnum()) and (
                b >= len(hay) or not hay[b].isalnum()
            ):
                return True
        return False

    def refine_with_words(t0: float, t1: float) -> tuple[float, float]:
        query_tokens = re.findall(r"\w+", q)
        if not query_tokens or not flat_w:
            return t0, t1

        local_tokens: list[str] = []
        local_spans: list[tuple[float, float]] = []
        for item in flat_w:
            ws = float(item.get("start", 0.0))
            we = float(item.get("end", 0.0))
            if ws < t0 - 0.05 or we > t1 + 0.05:
                continue
            pieces = re.findall(r"\w+", norm(str(item.get("word", ""))))
            for piece in pieces:
                if piece:
                    local_tokens.append(piece)
                    local_spans.append((ws, we))

        qn = len(query_tokens)
        ln = len(local_tokens)
        if qn == 0 or ln < qn:
            return t0, t1

        for start in range(ln - qn + 1):
            if local_tokens[start : start + qn] == query_tokens:
                return local_spans[start][0], local_spans[start + qn - 1][1]
        return t0, t1

    def window_text(i0: int, i1: int) -> tuple[str, str]:
        raw = " ".join(segments[j].get("text", "") for j in range(i0, i1 + 1)).strip()
        return raw, norm(raw)

    def refine_window(i0: int, i1: int) -> tuple[int, int, str, str, float]:
        left_min = max(0, i0 - 6)
        right_max = min(n - 1, i1 + 6)
        best_local: Optional[tuple] = None
        for left in range(left_min, i0 + 1):
            for right in range(i1, right_max + 1):
                raw, ch = window_text(left, right)
                if not ch:
                    continue
                if mc and mc not in ch:
                    continue
                score = (
                    int(q in ch),
                    -abs(len(ch) - len(q)),
                    float(fuzz.ratio(q, ch)),
                    float(fuzz.partial_ratio(q, ch)),
                    -(right - left),
                )
                if best_local is None or score > best_local[0]:
                    best_local = (score, left, right, raw, ch)
        if best_local is None:
            raw, ch = window_text(i0, i1)
            return i0, i1, raw, ch, 0.0
        _, left, right, raw, ch = best_local
        return left, right, raw, ch, float(fuzz.partial_ratio(q, ch))

    tr = load_tr()
    segments: List[Dict[str, Any]] = tr["segments"]
    flat_w: List[Dict[str, Any]] = tr.get("words") or []

    if word_only:
        wn = norm(text)
        if not wn:
            return None
        t0 = t1 = None
        for w in flat_w:
            frag = norm(str(w.get("word", "")))
            if frag and (frag == wn or whole(frag, wn)):
                t0, t1 = float(w["start"]), float(w["end"])
                break
        if t0 is None:
            for seg in segments:
                st = norm(seg.get("text", ""))
                if wn in st or whole(st, wn):
                    t0, t1 = float(seg["start"]), float(seg["end"])
                    break
        if t0 is None:
            return None
        res: Dict[str, Any] = {
            "start": t0,
            "end": t1,
            "score": 100.0,
            "matched": text.strip(),
            "mp3": str(path),
            "out": None,
        }
        if out:
            ok = _ffmpeg_cut(path, t0, t1, Path(out), pad)
            res["out"] = str(Path(out).resolve()) if ok else None
        return res

    sentence = text
    if not sentence:
        return None
    q = norm(sentence)
    if not q:
        return None
    mc = norm(must_contain) if must_contain else ""

    n = len(segments)
    for w in range(1, min(25, n) + 1):
        for i in range(n - w + 1):
            raw, ch = window_text(i, i + w - 1)
            if not ch:
                continue
            if q in ch:
                if mc and mc not in ch:
                    continue
                t0, t1 = float(segments[i]["start"]), float(segments[i + w - 1]["end"])
                t0, t1 = refine_with_words(t0, t1)
                matched, score = raw.strip(), 100.0
                break
        else:
            continue
        break
    else:
        qn = len(q)
        min_ch = max(18, int(0.28 * qn)) if qn >= 24 else max(8, int(0.5 * qn))
        best: Optional[tuple] = None
        for w in range(1, min(25, n) + 1):
            for i in range(n - w + 1):
                _, ch = window_text(i, i + w - 1)
                if len(ch) < min_ch:
                    continue
                sc = float(fuzz.partial_ratio(q, ch))
                if best is None or sc > best[2]:
                    best = (i, i + w - 1, sc)
        if not best or best[2] < 82.0:
            return None
        i0, i1, score = best
        i0, i1, raw, ch, score = refine_window(i0, i1)
        if mc and mc not in ch:
            return None
        t0, t1 = float(segments[i0]["start"]), float(segments[i1]["end"])
        t0, t1 = refine_with_words(t0, t1)
        matched = raw.strip()

    res = {
        "start": t0,
        "end": t1,
        "score": score,
        "matched": matched,
        "mp3": str(path),
        "out": None,
    }
    if out:
        ok = _ffmpeg_cut(path, t0, t1, Path(out), pad)
        res["out"] = str(Path(out).resolve()) if ok else None
    return res


def _probe_duration(p: Path) -> Optional[float]:
    p = _ffmpeg_safe_path(p)
    try:
        r = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(p),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        return float(r.stdout.strip())
    except (FileNotFoundError, subprocess.CalledProcessError, ValueError, TimeoutError):
        return None


def _ffmpeg_safe_path(src: Path) -> Path:
    if all(ord(ch) < 128 for ch in str(src)):
        return src

    _FFMPEG_SRC_CACHE.mkdir(parents=True, exist_ok=True)
    proxy = _FFMPEG_SRC_CACHE / f"{hashlib.md5(str(src).encode('utf-8')).hexdigest()}{src.suffix.lower()}"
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


def _ffmpeg_cut(src: Path, t0: float, t1: float, dest: Path, pad: float) -> bool:
    safe_src = _ffmpeg_safe_path(src)
    lim = _probe_duration(safe_src)
    s, e = max(0.0, t0 - pad), t1 + pad
    if lim is not None:
        e = min(e, lim)
    dur = max(0.5, e - s)
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(safe_src),
                "-ss",
                f"{s:.3f}",
                "-t",
                f"{dur:.3f}",
                "-vn",
                "-acodec",
                "libmp3lame",
                "-ab",
                "192k",
                "-ar",
                "44100",
                str(dest),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        return False


def _cli() -> None:
    ap = argparse.ArgumentParser(
        description="在 MP3 上用 Whisper（faster-whisper）转写并定位句子或单词时间，可选 ffmpeg 导出切片。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
用法说明：
  - 仅 -s：按整句/多句在转写中匹配（模糊匹配阈值约 82 分）。
  - 仅 -w：在词级时间戳中找该词；找不到则退化为所在片段的时间范围。
  - -s 与 -w 同时：仍按句子匹配，但匹配的连续片段规范化文本中必须包含 -w（额外约束）。

MP3 选择：
  未指定 --mp3 时，若 --dir 下只有一个 .mp3 则自动使用；否则必须用 --mp3 指定
  （可写完整路径、文件名或不含扩展名的 stem）。

缓存：
  同目录下会生成「原文件名.whisper.json」；加 --refresh 可强制重新转写。

依赖：
  导出需本机可用 ffmpeg（及 ffprobe）；仅打印起止时间则不需要。
""".strip(),
    )
    ap.add_argument(
        "--dir",
        type=Path,
        default=_DIR,
        help="存放/搜索 MP3 的目录（默认：本脚本所在目录）",
    )
    ap.add_argument(
        "--list",
        action="store_true",
        help="列出 --dir 下所有 .mp3 文件名后退出",
    )
    ap.add_argument(
        "--mp3",
        type=str,
        default=None,
        metavar="PATH_OR_NAME",
        help="目标 MP3：绝对/相对路径，或相对于 --dir 的文件名；也可只写 stem 与目录中文件匹配",
    )
    ap.add_argument(
        "-s",
        "--sentence",
        type=str,
        default=None,
        metavar="TEXT",
        help="要在转写中定位的句子（可与 -w 联用作 must_contain）",
    )
    ap.add_argument(
        "-w",
        "--word",
        type=str,
        default=None,
        metavar="TEXT",
        help="单独使用时按「单词」定位；与 -s 同时出现时，匹配片段须包含该词",
    )
    ap.add_argument(
        "--model",
        type=str,
        default="base",
        help="faster-whisper 模型名（默认：base，如 tiny/base/small/medium/large-v3 等）",
    )
    ap.add_argument(
        "--device",
        type=str,
        default="auto",
        help="推理设备：auto / cuda / cpu（非 cuda 时内部多用 int8）",
    )
    ap.add_argument(
        "--refresh",
        action="store_true",
        help="忽略已有 .whisper.json，重新对 MP3 做转写并覆盖缓存",
    )
    ap.add_argument(
        "--extract",
        type=Path,
        default=None,
        metavar="OUT.mp3",
        help="将匹配区间导出为 MP3 的路径（需 ffmpeg）",
    )
    ap.add_argument(
        "--pad",
        type=float,
        default=0.2,
        metavar="SEC",
        help="导出时在起止时间前后各延长多少秒（默认 0.2），并受文件时长裁剪",
    )
    a = ap.parse_args()
    root = a.dir.resolve()
    if a.list:
        for p in sorted(root.glob("*.mp3")):
            print(p.name)
        return
    files = sorted(root.glob("*.mp3"))
    if not files:
        raise SystemExit("目录下没有 MP3")
    mp3 = None
    if a.mp3:
        cand = Path(a.mp3)
        mp3 = cand if cand.is_file() else (root / a.mp3)
        mp3 = mp3 if mp3.is_file() else None
        if not mp3:
            for f in files:
                if f.name == a.mp3 or f.stem == a.mp3:
                    mp3 = f
                    break
    else:
        mp3 = files[0] if len(files) == 1 else None
    if not mp3:
        raise SystemExit("请用 --mp3 指定文件，或保证目录里只有一个 MP3")
    if not a.sentence and not a.word:
        raise SystemExit("请提供 -s 句子 或 -w 单词")
    word_only = bool(a.word and not a.sentence)
    text = (a.word if word_only else a.sentence) or ""
    r = clip_from_mp3(
        mp3,
        text,
        a.extract,
        word_only=word_only,
        must_contain=a.word if a.sentence and a.word else None,
        model=a.model,
        device=a.device,
        refresh=a.refresh,
        pad=a.pad,
    )
    if not r:
        raise SystemExit("未匹配")
    print(f"{r['start']:.2f}s – {r['end']:.2f}s  score={r['score']:.1f}")
    print(r["matched"][:240] + ("…" if len(r["matched"]) > 240 else ""))
    if a.extract:
        print("导出:", r["out"] or "失败（检查 ffmpeg）")


if __name__ == "__main__":
    _cli()
