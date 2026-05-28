"""
TTS 兜底模块

当 MP3 中找不到句子时，使用 CosyVoice3 生成音频。
支持 zero-shot 克隆经济学人播音员的声音。
"""
from __future__ import annotations

import hashlib
import importlib
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from shared.common.paths import CODE_ROOT, REPO_ROOT, NEW_ECONOMIST_DATA_DIR

TTS_CACHE_DIR = NEW_ECONOMIST_DATA_DIR / "tts_audio"
DEFAULT_PROMPT_WAV = NEW_ECONOMIST_DATA_DIR / "economist_speaker_prompt.wav"

# 与本项目约定的 CosyVoice 源码位置（内含 cosyvoice 包）
COSYVOICE_VENDOR_DIR = CODE_ROOT / "ref" / "CosyVoice"

_COSYVOICE_MODEL: Any = None
_COSYVOICE3_CLASS: type[Any] | None = None

_COSYVOICE_SETUP_HINT = f"""
未找到 CosyVoice Python 包。请把官方仓库克隆到：

  {COSYVOICE_VENDOR_DIR}

并安装其 requirements（官方推荐 Python 3.10），详见：

  {REPO_ROOT / "code" / "ref" / "README.md"}

仓库地址: https://github.com/FunAudioLLM/CosyVoice
""".strip()


def _ensure_cosyvoice_repo_on_path() -> None:
    """若本地存在 CosyVoice 仓库，则将其根目录与 Matcha-TTS 加入 sys.path。"""
    root = COSYVOICE_VENDOR_DIR.resolve()
    if not root.is_dir():
        return
    for sub in (root, root / "third_party" / "Matcha-TTS"):
        if not sub.is_dir():
            continue
        s = str(sub)
        if s not in sys.path:
            sys.path.insert(0, s)


def _load_cosyvoice3_class() -> type[Any]:
    global _COSYVOICE3_CLASS
    if _COSYVOICE3_CLASS is not None:
        return _COSYVOICE3_CLASS
    _ensure_cosyvoice_repo_on_path()
    spec = importlib.util.find_spec("cosyvoice.cli.cosyvoice")
    if spec is None:
        raise RuntimeError(_COSYVOICE_SETUP_HINT)
    mod = importlib.import_module("cosyvoice.cli.cosyvoice")
    _COSYVOICE3_CLASS = mod.CosyVoice3
    return _COSYVOICE3_CLASS


def _is_cosyvoice3_model_dir(d: Path) -> bool:
    return d.is_dir() and (d / "cosyvoice3.yaml").is_file()


def _collect_cosyvoice3_dirs_under(pretrained_root: Path) -> list[Path]:
    if not pretrained_root.is_dir():
        return []
    found: list[Path] = []
    for child in pretrained_root.iterdir():
        if _is_cosyvoice3_model_dir(child):
            found.append(child)

    def sort_key(p: Path) -> tuple[int, str]:
        name = p.name.lower()
        if "fun-cosyvoice3" in name or "cosyvoice3" in name:
            return (0, p.name)
        return (1, p.name)

    return sorted(found, key=sort_key)


def resolve_cosyvoice3_model_dir(model_dir: str | Path | None) -> Path:
    """
    解析 CosyVoice3 模型目录（必须包含 cosyvoice3.yaml）。

    优先级：参数 model_dir > 环境变量 READER_COSYVOICE_MODEL_DIR > 常见目录扫描。
    """
    def _use_explicit(p: Path) -> Path:
        p = p.expanduser().resolve()
        if not _is_cosyvoice3_model_dir(p):
            raise FileNotFoundError(
                f"不是 CosyVoice3 模型目录（缺少 cosyvoice3.yaml）: {p}"
            )
        return p

    if model_dir is not None and str(model_dir).strip():
        return _use_explicit(Path(model_dir))

    env_dir = (os.environ.get("READER_COSYVOICE_MODEL_DIR") or "").strip()
    if env_dir:
        return _use_explicit(Path(env_dir))

    search_roots = [
        COSYVOICE_VENDOR_DIR / "pretrained_models",
        REPO_ROOT / "pretrained_models",
        Path.cwd() / "pretrained_models",
        Path.home() / ".cache" / "cosyvoice",
    ]

    for root in search_roots:
        candidates = _collect_cosyvoice3_dirs_under(root)
        if candidates:
            return candidates[0].resolve()

    raise FileNotFoundError(
        "未找到 CosyVoice3 模型（需含 cosyvoice3.yaml）。"
        f"请将模型放到 {COSYVOICE_VENDOR_DIR / 'pretrained_models'} 下，"
        "或设置环境变量 READER_COSYVOICE_MODEL_DIR 指向模型目录。"
        "下载说明见 code/ref/README.md 与 https://github.com/FunAudioLLM/CosyVoice"
    )


def get_cosyvoice_model(model_dir: str | Path | None = None):
    """获取或加载 CosyVoice3 模型（单例）。"""
    global _COSYVOICE_MODEL
    if _COSYVOICE_MODEL is not None:
        return _COSYVOICE_MODEL
    resolved = resolve_cosyvoice3_model_dir(model_dir)
    CosyVoice3 = _load_cosyvoice3_class()
    _COSYVOICE_MODEL = CosyVoice3(str(resolved))
    return _COSYVOICE_MODEL


class TTSFallback:
    """TTS 兜底生成器"""

    def __init__(
        self,
        model_dir: str | Path | None = None,
        prompt_wav: Path | None = None,
        prompt_text: str = "The Economist",
        cache_dir: Path = TTS_CACHE_DIR,
    ):
        """
        初始化 TTS 兜底生成器

        Args:
            model_dir: CosyVoice3 模型目录（含 cosyvoice3.yaml）
            prompt_wav: 参考音频路径（用于 zero-shot 克隆）
            prompt_text: 参考音频对应的文本
            cache_dir: 生成音频的缓存目录
        """
        self.model_dir = model_dir
        self.prompt_wav = prompt_wav or DEFAULT_PROMPT_WAV
        self.prompt_text = prompt_text
        self.cache_dir = cache_dir
        self._model = None

    @property
    def model(self):
        """懒加载模型"""
        if self._model is None:
            self._model = get_cosyvoice_model(self.model_dir)
        return self._model

    @property
    def sample_rate(self) -> int:
        """采样率"""
        return self.model.sample_rate

    def warmup(self) -> None:
        """在流水线开始时调用，尽早暴露依赖/模型缺失问题。"""
        _ = self.sample_rate

    def synthesize(
        self,
        text: str,
        output_path: Path | None = None,
        use_zero_shot: bool = True,
    ) -> Path | None:
        """
        合成语音

        Args:
            text: 要合成的文本
            output_path: 输出路径（可选，不指定则自动生成）
            use_zero_shot: 是否使用 zero-shot 克隆

        Returns:
            生成的音频文件路径，或 None（仅当无可合成内容时）
        """
        import torchaudio

        if output_path is None:
            text_hash = hashlib.md5(text.encode("utf-8")).hexdigest()[:10]
            output_path = self.cache_dir / f"tts_{text_hash}.wav"

        output_path.parent.mkdir(parents=True, exist_ok=True)

        if output_path.exists():
            return output_path

        if use_zero_shot and self.prompt_wav.exists():
            for output in self.model.inference_zero_shot(
                tts_text=text,
                prompt_text=self.prompt_text,
                prompt_wav=str(self.prompt_wav),
            ):
                torchaudio.save(
                    str(output_path),
                    output["tts_speech"],
                    self.sample_rate,
                )
                return output_path
            return None

        spks = self.model.list_available_spks()
        if not spks:
            raise RuntimeError("[TTS] 当前模型没有可用预设音色（list_available_spks 为空）")

        spk_id = spks[0]
        for spk in spks:
            if "english" in spk.lower() or "en" in spk.lower():
                spk_id = spk
                break

        for output in self.model.inference_sft(
            tts_text=text,
            spk_id=spk_id,
        ):
            torchaudio.save(
                str(output_path),
                output["tts_speech"],
                self.sample_rate,
            )
            return output_path

        return None

    def synthesize_to_mp3(
        self,
        text: str,
        output_path: Path,
        use_zero_shot: bool = True,
    ) -> bool:
        """
        合成语音并转换为 MP3

        Args:
            text: 要合成的文本
            output_path: 输出 MP3 路径
            use_zero_shot: 是否使用 zero-shot 克隆

        Returns:
            是否成功
        """
        wav_path = output_path.with_suffix(".wav")
        result = self.synthesize(text, wav_path, use_zero_shot)
        if result is None:
            return False

        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(wav_path),
                "-acodec",
                "libmp3lame",
                "-ab",
                "192k",
                "-ar",
                "44100",
                str(output_path),
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"ffmpeg 转 MP3 失败 (exit {proc.returncode}): {err}")

        wav_path.unlink(missing_ok=True)
        return True


def build_tts_fallback(
    model_dir: str | Path | None = None,
    prompt_wav: Path | None = None,
) -> TTSFallback:
    """构造 TTS 兜底器；依赖或模型缺失时直接抛错，由调用方用 --no-tts 关闭。"""
    return TTSFallback(model_dir, prompt_wav)


def synthesize_sentence(
    text: str,
    output_path: Path,
    model_dir: str | Path | None = None,
    prompt_wav: Path | None = None,
) -> bool:
    """
    合成单个句子（便捷函数）

    Args:
        text: 要合成的文本
        output_path: 输出路径
        model_dir: CosyVoice3 模型目录
        prompt_wav: 参考音频路径

    Returns:
        是否成功
    """
    tts = build_tts_fallback(model_dir, prompt_wav)
    if output_path.suffix.lower() == ".mp3":
        return tts.synthesize_to_mp3(text, output_path)
    result = tts.synthesize(text, output_path)
    return result is not None


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        description="使用 CosyVoice3 合成语音"
    )
    parser.add_argument("text", type=str, help="要合成的文本")
    parser.add_argument("--output", "-o", type=Path, required=True, help="输出路径")
    parser.add_argument("--model-dir", type=Path, help="CosyVoice3 模型目录（含 cosyvoice3.yaml）")
    parser.add_argument("--prompt-wav", type=Path, help="参考音频路径")
    parser.add_argument("--no-zero-shot", action="store_true", help="不使用 zero-shot 克隆")

    args = parser.parse_args()

    tts = build_tts_fallback(args.model_dir, args.prompt_wav)

    if args.output.suffix.lower() == ".mp3":
        success = tts.synthesize_to_mp3(args.text, args.output, not args.no_zero_shot)
    else:
        result = tts.synthesize(args.text, args.output, not args.no_zero_shot)
        success = result is not None

    if success:
        print(f"Output: {args.output}")
    else:
        print("Synthesis failed")
        sys.exit(1)
