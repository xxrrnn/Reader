#!/usr/bin/env bash
set -euo pipefail
source "$HOME/miniconda3/etc/profile.d/conda.sh"

REPO_ROOT="${REPO_ROOT:-/mnt/g/Code/Python/Project/Reader}"
COSY_REQ="$REPO_ROOT/code/ref/CosyVoice/requirements.txt"
READER_REQ="$REPO_ROOT/code/requirements-reader.txt"
TMP_REQ="$(mktemp)"

if [[ -z "${http_proxy:-}" ]]; then
  HOSTIP="$(grep nameserver /etc/resolv.conf | awk '{print $2}')"
  export http_proxy="http://${HOSTIP}:7890"
  export https_proxy="$http_proxy"
fi

PIP_TRUST="--trusted-host pypi.org --trusted-host files.pythonhosted.org \
  --trusted-host download.pytorch.org --trusted-host aiinfra.pkgs.visualstudio.com"

conda run -n reader --no-capture-output pip install -U pip wheel
conda run -n reader --no-capture-output pip install "setuptools>=65,<81"

# openai-whisper 在 pip 隔离构建里会因 pkg_resources 失败
conda run -n reader --no-capture-output pip install --no-build-isolation openai-whisper==20231117

grep -v '^openai-whisper' "$COSY_REQ" > "$TMP_REQ"
conda run -n reader --no-capture-output pip install -r "$TMP_REQ" $PIP_TRUST
rm -f "$TMP_REQ"

# Matcha-TTS 仅作 CosyVoice 子模块通过 PYTHONPATH 使用，勿 pip install -e（会拉低 diffusers 等版本）

if [[ -f "$READER_REQ" ]]; then
  conda run -n reader --no-capture-output pip install -r "$READER_REQ"
fi

conda run -n reader --no-capture-output python -m spacy download en_core_web_sm

echo "VERIFY:"
conda run -n reader python -c "import torch; print('torch', torch.__version__)"
conda run -n reader python -c "import sys; sys.path.insert(0, '$REPO_ROOT/code/ref/CosyVoice'); from cosyvoice.cli.cosyvoice import CosyVoice3; print('CosyVoice3 OK')"
conda run -n reader python -c "import requests, bs4; print('reader deps OK')"

echo ""
echo "完成。conda activate reader && cd $REPO_ROOT/code"
