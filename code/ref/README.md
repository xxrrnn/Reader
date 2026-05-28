# CosyVoice（TTS 兜底）

`new_economist` 在无法从 MP3 剪出例句时，会使用 **CosyVoice3** 合成兜底音频。代码会从本目录加载 CosyVoice 源码包（`cosyvoice`），并从本地模型目录加载权重。

推荐在 **WSL2** 里用 Conda 环境 **`reader`**（Python 3.10）同时安装 CosyVoice 与 Reader 依赖，替代仓库根目录的 `.venv`（CosyVoice 与 Python 3.13 的 venv 不兼容）。

## 1. 克隆官方仓库到本目录

在 **WSL** 中（仓库在 `/mnt/...` 下时）：

```bash
cd /mnt/g/Code/Python/Project/Reader/code/ref   # 按你的盘符调整
git clone --recursive https://github.com/FunAudioLLM/CosyVoice.git CosyVoice
cd CosyVoice
git submodule update --init --recursive
```

在 **Windows** 下等价路径：

```powershell
cd G:\Code\Python\Project\Reader\code\ref
git clone --recursive https://github.com/FunAudioLLM/CosyVoice.git CosyVoice
cd CosyVoice
git submodule update --init --recursive
```

若子模块拉取失败，重复执行最后一行直到成功。

官方说明：<https://github.com/FunAudioLLM/CosyVoice>

## 2. WSL：Conda 环境 `reader` + 依赖

在 WSL 里需走代理时，先把流量指到 **Windows 主机** 上的代理端口（示例端口 `7890`；WSL2 下主机 IP 一般是 `/etc/resolv.conf` 里的 `nameserver`）：

```bash
export HOSTIP=$(grep nameserver /etc/resolv.conf | awk '{print $2}')
export http_proxy="http://${HOSTIP}:7890"
export https_proxy="http://${HOSTIP}:7890"
```

创建环境并安装（**先 CosyVoice，再 Reader 补充包**）：

```bash
source "$HOME/miniconda3/etc/profile.d/conda.sh"   # 若 conda 路径不同请改这里
conda create -n reader -y python=3.10
conda activate reader

REPO_ROOT="/mnt/g/Code/Python/Project/Reader"      # 按你的盘符改
pip install -r "$REPO_ROOT/code/ref/CosyVoice/requirements.txt" \
  --trusted-host pypi.org --trusted-host files.pythonhosted.org \
  --trusted-host download.pytorch.org --trusted-host aiinfra.pkgs.visualstudio.com

pip install -r "$REPO_ROOT/code/requirements-reader.txt"
python -m spacy download en_core_web_sm
```

一键安装（含 CosyVoice + Reader 依赖，自动走 WSL 代理）：

```bash
bash /mnt/g/Code/Python/Project/Reader/code/scripts/setup_reader_wsl.sh
```

下载 CosyVoice3 模型（目标目录：`code/ref/CosyVoice/pretrained_models/Fun-CosyVoice3-0.5B/`）：

```bash
bash /mnt/g/Code/Python/Project/Reader/code/scripts/download_cosyvoice3_model.sh
```

若曾在错误路径 `Reader/ref/CosyVoice/pretrained_models/` 下过模型，可建符号链接复用：

```bash
ln -sfn /mnt/g/Code/Python/Project/Reader/ref/CosyVoice/pretrained_models/Fun-CosyVoice3-0.5B \
  /mnt/g/Code/Python/Project/Reader/code/ref/CosyVoice/pretrained_models/Fun-CosyVoice3-0.5B
```

CosyVoice 依赖 **Matcha-TTS** 子模块（`third_party/Matcha-TTS`），安装脚本不会 `pip install -e` 它（避免与 `diffusers==0.29.0` 冲突）；`tts_fallback` 会自动把该目录加入 `sys.path`。

之后在本仓库 **`code` 目录** 下运行（保证能 import `shared`、`new_economist`）：

```bash
conda activate reader
cd /mnt/g/Code/Python/Project/Reader/code
python -m new_economist --help
```

若 `whisperx` 与 CosyVoice 的 `torch/transformers` 版本冲突，可优先用 `--no-whisperx` / `faster-whisper` 路径做转写，或单独查两项目兼容矩阵再固定版本。

## 3. 下载 CosyVoice3 模型

模型目录内必须包含 **`cosyvoice3.yaml`**（CosyVoice3）。推荐下载 `Fun-CosyVoice3-0.5B` 系列到 CosyVoice 仓库下的 `pretrained_models`，例如：

`CosyVoice/pretrained_models/Fun-CosyVoice3-0.5B/`

官方 README 中有 ModelScope / Hugging Face 的 `snapshot_download` 示例：<https://github.com/FunAudioLLM/CosyVoice>

## 4. 指定模型目录（可选）

若模型不在默认扫描路径下，可设置环境变量：

```powershell
# Windows PowerShell
$env:READER_COSYVOICE_MODEL_DIR = "D:\models\Fun-CosyVoice3-0.5B"
```

```bash
# WSL bash
export READER_COSYVOICE_MODEL_DIR="/mnt/g/models/Fun-CosyVoice3-0.5B"
```

或在运行流水线时传入 `--tts-model-dir`（见 `python -m new_economist --help`）。

## 5. 不需要 TTS 时

```bash
python -m new_economist --no-tts
```

此时不会加载 CosyVoice。
