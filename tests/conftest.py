from __future__ import annotations

import sys
from pathlib import Path


# Keep test imports stable when pytest is started either from this repository
# or from its parent workspace directory.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
project_root = str(PROJECT_ROOT)
if project_root not in sys.path:
    sys.path.insert(0, project_root)
