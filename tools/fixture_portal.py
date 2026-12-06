#!/usr/bin/env python3
"""Serve one of the test suite's fixture portals on loopback, for trying the tool by hand.

    python tools/fixture_portal.py dkan 8765
    opendata-agent-check check http://127.0.0.1:8765/ --allow-private --out results

The fixtures are doubles written from the platforms' source, not the platforms.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests import fixtures  # noqa: E402
from tests.support import Portal, _Server, _Handler  # noqa: E402


def main(argv):
    if len(argv) != 2 or argv[0] not in ("dkan", "ckan") or not argv[1].isdigit():
        print("usage: fixture_portal.py dkan|ckan PORT")
        return 2
    portal = Portal.__new__(Portal)
    portal.routes, portal.hits = {}, []
    portal.server = _Server(("127.0.0.1", int(argv[1])), _Handler)
    portal.server.portal = portal
    base = f"http://127.0.0.1:{argv[1]}"
    portal.routes.update(getattr(fixtures, f"{argv[0]}_routes")(base))
    print(f"{argv[0]} fixture portal at {base}/ (Ctrl-C to stop)", flush=True)
    try:
        portal.server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
