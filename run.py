"""Repository-local launcher for Windows' ``py`` command.

Usage:
    py run.py SOURCE_DIR RUN_DIR --provider deepseek

The project uses a ``src`` layout.  Adding ``src`` here lets a fresh checkout run
without requiring an editable installation first.
"""

from __future__ import annotations

import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
SRC = PROJECT_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from infrared_extraction.workflow.__main__ import main  # noqa: E402


if __name__ == "__main__":
    main()
