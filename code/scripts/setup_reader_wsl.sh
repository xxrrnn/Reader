#!/usr/bin/env bash
# 在 WSL 中创建/更新 conda 环境 reader，并安装 CosyVoice + Reader 依赖。
set -euo pipefail

CONDA_SH="${CONDA_SH:-$HOME/miniconda3/etc/profile.d/conda.sh}"
REPO_ROOT="${REPO_ROOT:-/mnt/g/Code/Python/Project/Reader}"
PROXY_PORT="${PROXY_PORT:-7890}"

if [[ ! -f "$CONDA_SH" ]]; then
  echo "找不到 conda.sh: $CONDA_SH" >&2
  exit 1
fi
# shellcheck source=/dev/null
source "$CONDA_SH"

if [[ -z "${http_proxy:-}" ]]; then
  HOSTIP="$(grep nameserver /etc/resolv.conf | awk '{print $2}')"
  export http_proxy="http://${HOSTIP}:${PROXY_PORT}"
  export https_proxy="$http_proxy"
  echo "使用代理: $http_proxy"
fi

if ! conda env list | awk '{print $1}' | grep -qx reader; then
  conda create -n reader -y python=3.10
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bash "$SCRIPT_DIR/install_cosyvoice_deps.sh"

echo ""
echo "完成。使用方式:"
echo "  conda activate reader"
echo "  cd $REPO_ROOT/code"
echo "  python -m new_economist --help"
