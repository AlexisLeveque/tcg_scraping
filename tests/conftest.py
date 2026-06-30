"""Make the project root importable so `import scraper` / `import sites` work."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
