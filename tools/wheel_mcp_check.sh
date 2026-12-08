#!/usr/bin/env bash
# Layer 5 with an installed copy of the tool, against the fake MCP servers on loopback.
#
#   tools/wheel_mcp_check.sh /path/to/venv/bin
#
# For each platform: a list-only run (no profile: no tool may be called), then a run with the
# shipped profile by name, which must make exactly the calls its expected table says. The calls
# are counted at the fake server, not read from the tool's own report.
set -euo pipefail
bin="$1"
root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'kill $(jobs -p) 2>/dev/null || true; rm -rf "$work"' EXIT
check() {  # platform profile-name expected-calls
  python3 "$root/tools/fixture_portal.py" "$1" 0 mcp >"$work/$1-portal.txt" &
  portal=$!
  base=""
  for _ in $(seq 100); do
    base="$(sed -n 's#.* fixture portal at \(http://127\.0\.0\.1:[0-9]*\)/.*#\1#p' "$work/$1-portal.txt")"
    [ -n "$base" ] && break
    kill -0 "$portal" 2>/dev/null || { echo "the $1 fixture portal did not start" >&2; exit 1; }
    sleep 0.1
  done
  [ -n "$base" ] || { echo "the $1 fixture portal did not say where it is" >&2; exit 1; }
  received() { "$bin/python" -c 'import json, sys, urllib.request; print(len(json.load(urllib.request.urlopen(sys.argv[1] + "/__calls", timeout=10))["calls"]))' "$base"; }
  (cd "$work" && "$bin/opendata-agent-check" check "$base/" --allow-private --interval 0 --sample 7 \
      --mcp "$base/mcp" --out "$work/$1-list" >/dev/null)
  [ "$(received)" = 0 ] || { echo "$1: the list-only run called a tool" >&2; exit 1; }
  # The walk asks about the first two sampled datasets: the list-only run's sample is reused with the two
  # the expected tables are written for put first, so the calls do not depend on the seed's order.
  "$bin/python" - "$work/$1-list/results.json" "$work/$1-sample.json" <<'PY'
import json, sys
document = json.load(open(sys.argv[1]))
wanted = ("00000001-0000-4000-8000-000000000001", "00000002-0000-4000-8000-000000000002")
document["sample"]["datasets"].sort(key=lambda entry: (entry["key"] not in wanted, entry["key"]))
assert [entry["key"] for entry in document["sample"]["datasets"][:2]] == list(wanted)
json.dump(document, open(sys.argv[2], "w"))
PY
  (cd "$work" && "$bin/opendata-agent-check" check "$base/" --allow-private --interval 0 --same-sample "$work/$1-sample.json" \
      --mcp "$base/mcp" --profile "$2" --out "$work/$1-walk" >/dev/null)
  got="$(received)"
  [ "$got" = "$3" ] || { echo "$1: the server received $got tool calls, not $3" >&2; exit 1; }
  "$bin/python" - "$work/$1-list/results.json" "$work/$1-walk/results.json" "$2" "$3" <<'PY'
import json, sys
from opendata_agent_check.results import load_schema, validate
listed, walked = (json.load(open(path)) for path in sys.argv[1:3])
name, calls = sys.argv[3], int(sys.argv[4])
for document in (listed, walked):
    assert validate(document, load_schema()) == [], "results do not match the packaged schema"
status = lambda document: {f["id"]: f["status"] for f in document["findings"] if f["layer"] == 5}
assert listed["mcp"]["mode"] == "list-only" and listed["mcp"]["walk"] is None, listed["mcp"]
assert status(listed)["mcp.tools"] == "pass" and status(listed)["mcp.profile"] == "not-applicable", status(listed)
assert status(listed)["mcp.rows"] == "not-applicable", status(listed)
assert (walked["mcp"]["mode"], walked["mcp"]["walk"]["calls_sent"]) == ("walk", calls), walked["mcp"]
assert walked["mcp"]["profile"]["name"] == name, walked["mcp"]["profile"]
assert status(walked)["mcp.profile"] == "pass", status(walked)
for finding in ("mcp.rows", "mcp.paging", "mcp.consistent-total", "mcp.consistent-fields", "mcp.consistent-rows"):
    assert status(walked)[finding] == "pass", (finding, status(walked)[finding])
PY
  kill "$portal" 2>/dev/null || true
  wait "$portal" 2>/dev/null || true
}
check dkan dkan_mcp_server 16
check ckan ckan-mcp-server 13
echo "layer 5: list-only and both shipped profiles as expected"
