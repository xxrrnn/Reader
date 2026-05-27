from __future__ import annotations

import os
from pathlib import Path


CODE_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = CODE_ROOT.parent
DATA_ROOT = REPO_ROOT / "data"
ARCHIVE_ROOT = REPO_ROOT / "archive"

MOVIE_SOURCE_ROOT = DATA_ROOT / "source" / "movie"
ECONOMIST_SOURCE_ROOT = DATA_ROOT / "source" / "economist"
NEW_ECONOMIST_DATA_DIR = DATA_ROOT / "new_economist"

DEFAULT_BOOK_ROOT = Path(r"G:\Book\Economist")
BOOK_ROOT = Path(os.environ.get("READER_BOOK_ROOT", str(DEFAULT_BOOK_ROOT)))
