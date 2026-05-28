"""Download Fun-CosyVoice3-0.5B model into code/ref/CosyVoice/pretrained_models."""
from __future__ import annotations

from pathlib import Path

from modelscope import snapshot_download

CODE_ROOT = Path(__file__).resolve().parents[1]  # .../Reader/code
MODEL_DIR = CODE_ROOT / "ref" / "CosyVoice" / "pretrained_models" / "Fun-CosyVoice3-0.5B"

if __name__ == "__main__":
    MODEL_DIR.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading to {MODEL_DIR} ...")
    snapshot_download(
        "FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
        local_dir=str(MODEL_DIR),
    )
    yaml_path = MODEL_DIR / "cosyvoice3.yaml"
    if not yaml_path.is_file():
        raise SystemExit(f"Missing cosyvoice3.yaml after download: {yaml_path}")
    print("Done:", yaml_path)
