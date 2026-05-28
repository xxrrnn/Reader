# Reader

Active project layout:

- `code/movie`: movie workflow
- `code/new_economist`: Economist workflow
- `code/shared`: shared libraries used by both workflows
- `code/shared/anki`: Anki integration
- `code/shared/dictionary`: Cambridge lookup
- `code/shared/NLP`: lightweight NLP helpers
- `code/shared/common`: shared paths and runtime helpers
- `data/source/movie`: active movie source data
- `data/source/economist`: active Economist source data
- `data/new_economist`: Economist runtime state, cached clips, imported csv files
- `archive/`: retired code and legacy data

Recommended entry points:

- `python run_movie.py`
- `python run_new_economist.py`

### Python 环境（WSL + Conda，替代 `.venv`）

CosyVoice 需要 **Python 3.10** 级别栈，与仓库内 Windows `.venv`（若曾为 3.13）不宜混用。推荐在 **WSL2** 中建 Conda 环境 **`reader`**，一次安装 CosyVoice + Reader 依赖，在 WSL 里从 `code/` 目录运行上述入口。步骤与代理写法见 [`code/ref/README.md`](code/ref/README.md) 与 [`code/requirements-reader.txt`](code/requirements-reader.txt)。

Notes:

- The active workflows now depend on `code/shared/` for common code.
- Older pipelines and notebooks were moved into `archive/`.
- Generated media and local caches should stay under `data/`, not under `code/`.
