#!/usr/bin/env python3
"""In how many trials of a task run did the model ask the portal for one path? (docs/validation.md)

    python tools/exposure.py RUN_DIRECTORY /llms.txt
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from opendata_agent_check.tasks import exposure  # noqa: E402

if __name__ == "__main__":
    sys.exit(exposure.main(sys.argv[1:]))
