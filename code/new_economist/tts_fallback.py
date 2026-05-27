"""
TTS 兜底模块

当 MP3 中找不到句子时，使用 CosyVoice3 生成音频。
支持 zero-shot 克隆经济学人播音员的声音。
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from shared.common.paths import NEW_ECONOMIST_DATA_DIR

TTS_CACHE_DIR = NEW_ECONOMIST_DATA_DIR / "tts_audio"
DEFAULT_PROMPT_WAV = NEW_ECONOMIST_DATA_DIR / "economist_speaker_prompt.wav"

# CosyVoice 模型缓存
_COSYVOICE_MODEL: Any = None


def get_cosyvoice_model(model_dir: str | Path | None = None):
    """获取或加载 CosyVoice3 模型"""
    global _COSYVOICE_MODEL
    
    if _COSYVOICE_MODEL is not None:
        return _COSYVOICE_MODEL
    
    try:
        from cosyvoice.cli.cosyvoice import CosyVoice3
    except ImportError:
        raise ImportError(
            "CosyVoice not installed. Please install from code/ref/CosyVoice"
        )
    
    if model_dir is None:
        # 尝试常见的模型路径
        possible_paths = [
            Path("pretrained_models/CosyVoice-300M"),
            Path("pretrained_models/CosyVoice2-0.5B"),
            Path.home() / ".cache/cosyvoice/CosyVoice-300M",
        ]
        for p in possible_paths:
            if p.exists():
                model_dir = p
                break
        
        if model_dir is None:
            raise FileNotFoundError(
                "CosyVoice model not found. Please specify model_dir or download the model."
            )
    
    _COSYVOICE_MODEL = CosyVoice3(str(model_dir))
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
            model_dir: CosyVoice 模型目录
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
            生成的音频文件路径，或 None（失败时）
        """
        import torchaudio
        
        # 生成输出路径
        if output_path is None:
            text_hash = hashlib.md5(text.encode("utf-8")).hexdigest()[:10]
            output_path = self.cache_dir / f"tts_{text_hash}.wav"
        
        output_path.parent.mkdir(parents=True, exist_ok=True)
        
        # 检查缓存
        if output_path.exists():
            return output_path
        
        try:
            if use_zero_shot and self.prompt_wav.exists():
                # Zero-shot 克隆
                for output in self.model.inference_zero_shot(
                    tts_text=text,
                    prompt_text=self.prompt_text,
                    prompt_wav=str(self.prompt_wav),
                ):
                    torchaudio.save(
                        str(output_path),
                        output["tts_speech"],
                        self.sample_rate
                    )
                    return output_path
            else:
                # 使用预设音色
                spks = self.model.list_available_spks()
                if not spks:
                    print("[TTS] No available speakers")
                    return None
                
                # 选择一个英文音色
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
                        self.sample_rate
                    )
                    return output_path
        
        except Exception as e:
            print(f"[TTS] Synthesis failed: {e}")
            return None
        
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
        import subprocess
        
        # 先生成 WAV
        wav_path = output_path.with_suffix(".wav")
        result = self.synthesize(text, wav_path, use_zero_shot)
        
        if result is None:
            return False
        
        # 转换为 MP3
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(wav_path),
                    "-acodec", "libmp3lame",
                    "-ab", "192k",
                    "-ar", "44100",
                    str(output_path),
                ],
                check=True,
                capture_output=True,
            )
            
            # 删除临时 WAV 文件
            wav_path.unlink(missing_ok=True)
            return True
        
        except (FileNotFoundError, subprocess.CalledProcessError) as e:
            print(f"[TTS] MP3 conversion failed: {e}")
            return False


def create_tts_fallback(
    model_dir: str | Path | None = None,
    prompt_wav: Path | None = None,
) -> TTSFallback | None:
    """
    创建 TTS 兜底生成器（安全版本）
    
    如果 CosyVoice 不可用，返回 None
    """
    try:
        return TTSFallback(model_dir, prompt_wav)
    except (ImportError, FileNotFoundError) as e:
        print(f"[TTS] Fallback not available: {e}")
        return None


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
        model_dir: CosyVoice 模型目录
        prompt_wav: 参考音频路径
        
    Returns:
        是否成功
    """
    tts = create_tts_fallback(model_dir, prompt_wav)
    if tts is None:
        return False
    
    if output_path.suffix.lower() == ".mp3":
        return tts.synthesize_to_mp3(text, output_path)
    else:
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
    parser.add_argument("--model-dir", type=Path, help="CosyVoice 模型目录")
    parser.add_argument("--prompt-wav", type=Path, help="参考音频路径")
    parser.add_argument("--no-zero-shot", action="store_true", help="不使用 zero-shot 克隆")
    
    args = parser.parse_args()
    
    tts = create_tts_fallback(args.model_dir, args.prompt_wav)
    if tts is None:
        print("TTS not available")
        sys.exit(1)
    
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
