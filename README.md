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

Notes:

- The active workflows now depend on `code/shared/` for common code.
- Older pipelines and notebooks were moved into `archive/`.
- Generated media and local caches should stay under `data/`, not under `code/`.
