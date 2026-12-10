#!/usr/bin/env python3
"""Serve one of the test suite's fixture portals on loopback, for trying the tool by hand.

    python tools/fixture_portal.py dkan 8765
    opendata-agent-check check http://127.0.0.1:8765/ --allow-private --out results

Port 0 takes a free port; the address is in the line printed at start.

With a third word, `mcp`, the portal also serves at /mcp the fake of the MCP
server that goes with the platform (`dkan_mcp_server` or `ckan-mcp-server`),
built from that server's own tool list:

    python tools/fixture_portal.py ckan 8766 mcp
    opendata-agent-check check http://127.0.0.1:8766/ --allow-private \
        --mcp http://127.0.0.1:8766/mcp --profile ckan-mcp-server --out results

A last word, for dkan only, picks one of the states the validation protocol compares (docs/validation.md):
`bare` (no llms.txt; no link to the API), `llms` (an llms.txt that names the API), `home` (the home page links to
the API description with RFC 8631's relation), `anchor` (the home page links to it with an ordinary link),
`home-compact` (`home`, with a fuller description of the API at /api/1), `home-dkan` (`home`, with the body a DKAN
install serves at /api/1). Nothing else differs between them: the
data and the API are the same.

    python tools/fixture_portal.py dkan 8765 mcp bare

The fixtures are doubles written from the platforms' and servers' source, not the real things.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests import fixtures  # noqa: E402
from tests.support import Portal, _Server, _Handler  # noqa: E402


STATES = tuple(state for state in fixtures.DKAN_STATES if state)


def main(argv):
    words = argv[2:]
    state = words.pop() if words and words[-1] in STATES else None
    if len(argv) < 2 or argv[0] not in ("dkan", "ckan") or not argv[1].isdigit() or words not in ([], ["mcp"]) or (
            state and argv[0] != "dkan"):
        print(f"usage: fixture_portal.py dkan|ckan PORT [mcp] [{'|'.join(STATES)}]   (a state is for dkan only)")
        return 2
    portal = Portal.__new__(Portal)
    portal.routes, portal.hits = {}, []
    portal.server = _Server(("127.0.0.1", int(argv[1])), _Handler)
    portal.server.portal = portal
    base = f"http://127.0.0.1:{portal.server.server_address[1]}"  # port 0 asks the system for a free one
    portal.routes.update(getattr(fixtures, f"{argv[0]}_routes")(base, **({"state": state} if state else {})))
    if words:
        from tests.mcp_fake import McpFake
        from tests import test_mcp_profiles
        tools = getattr(test_mcp_profiles, f"{argv[0]}_tools")()
        tools[0].pop("seen", None)
        fake = McpFake(tools=tools)
        portal.routes["/mcp"] = fake.route

        def calls(handler):
            # For a check that counts what the server itself received: the tool calls so far, then forgotten.
            names = [name for name, _ in fake.calls()]
            fake.received.clear()
            fixtures.send(handler, 200, {"calls": names})
        portal.routes["/__calls"] = calls
    print(f"{argv[0]} fixture portal{f' ({state})' if state else ''} at {base}/ (Ctrl-C to stop)", flush=True)
    try:
        portal.server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
