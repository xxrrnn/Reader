#!/usr/bin/env bash
set -euo pipefail
source "$HOME/miniconda3/etc/profile.d/conda.sh"

REPO_ROOT="${REPO_ROOT:-/mnt/g/Code/Python/Project/Reader}"
PROXY_PORT="${PROXY_PORT:-7890}"

if [[ -z "${http_proxy:-}" ]]; then
  HOSTIP="$(grep nameserver /etc/resolv.conf | awk '{print $2}')"
  export http_proxy="http://${HOSTIP}:${PROXY_PORT}"
  export https_proxy="$http_proxy"
fi

conda run -n reader --no-capture-output python "$REPO_ROOT/code/scripts/download_cosyvoice3_model.py"
