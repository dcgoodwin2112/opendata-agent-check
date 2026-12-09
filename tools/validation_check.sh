#!/usr/bin/env bash
# The commands of docs/validation.md with an installed copy of the tool, on the DKAN fixture in its states.
#
#   tools/validation_check.sh /path/to/venv/bin
#
# `check` on each state (one finding differs from `bare`), one questions file (and each state's own, which must be
# the same questions), then the same scripted task run on
# bare, llms, home and bare again; `compare --common-with` over the four; the exposure reader on each.
# What is printed must be tests/fixtures_expected/validation.txt.
# A scripted model cannot react to what it reads: this shows the commands and the lines, not an effect.
set -euo pipefail
bin="$1"
root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'kill $(jobs -p) 2>/dev/null || true; rm -rf "$work"' EXIT
port=0
base=""
portal=""
serve() {  # state: the portal in that state, on the port the first one was given
  if [ -n "$portal" ]; then kill "$portal" 2>/dev/null || true; wait "$portal" 2>/dev/null || true; fi
  : >"$work/portal.txt"
  python3 "$root/tools/fixture_portal.py" dkan "$port" mcp "$1" >"$work/portal.txt" &
  portal=$!
  base=""
  for _ in $(seq 100); do
    base="$(sed -n 's#.* fixture portal ([a-z]*) at \(http://127\.0\.0\.1:[0-9]*\)/.*#\1#p' "$work/portal.txt")"
    [ -n "$base" ] && break
    kill -0 "$portal" 2>/dev/null || { echo "the fixture portal ($1) did not start" >&2; exit 1; }
    sleep 0.1
  done
  [ -n "$base" ] || { echo "the fixture portal ($1) did not say where it is" >&2; exit 1; }
  port="${base##*:}"
}
tool() { (cd "$work" && "$bin/opendata-agent-check" "$@"); }
ask() {  # name, MCP call cap: the task run on the portal as it now is. What it printed is kept, less the port.
  tool tasks "$base/" --allow-private --interval 0 --questions "$work/questions/questions.json" \
      --provider scripted --model "$work/script.json" --trials 2 --max-requests 1000 --mcp-max-calls "$2" --mcp-max-requests 480 \
      --mcp "$base/mcp" --profile dkan_mcp_server --out "$work/$1" | sed -e "s#$base#PORTAL#g" -e "s#$work#WORK#g" >"$work/$1.txt"
}
run() {  # name: check, the questions this state gives, then the task run
  tool questions "$base/" --allow-private --interval 0 --out "$work/questions-$1" >/dev/null
  tool check "$base/" --allow-private --interval 0 --out "$work/check-$1" >/dev/null || true  # findings fail; that is not an error here
  ask "$1" 448
}
serve bare
tool questions "$base/" --allow-private --interval 0 --out "$work/questions" >/dev/null
# The model's script: the expected-table script, and in every `fetch` trial a request for the two things that change.
"$bin/python" "$root/tools/tasks_table.py" script "$work/questions/questions.json" dkan >"$work/table-script.json"
"$bin/python" - "$work/table-script.json" "$work/script.json" <<'PY'
import json, sys
script = json.load(open(sys.argv[1]))
for conditions in script["trials"].values():
    conditions["fetch"][0]["calls"] += [{"name": "fetch", "arguments": {"url": "/llms.txt"}}, {"name": "fetch", "arguments": {"url": "/"}}]
json.dump(script, open(sys.argv[2], "w"))
PY
run bare-1
serve llms
run llms
serve home
run home
serve bare
run bare-2
# A run that could not finish one condition: its cap on MCP calls is under what two attempts make (84). Named with
# --common-with, it takes pairs out of the comparison, and the lines must say which run closed and why.
ask capped 50
{
  for state in llms home; do
    echo "== check: bare-1 against $state"
    tool compare "$work/check-bare-1" "$work/check-$state" | grep -E "^Findings that changed|^  access\."
  done
  echo "== check: bare-1 against bare-2"
  tool compare "$work/check-bare-1" "$work/check-bare-2" | grep -E "^Findings that changed"
  echo "== tasks: bare-1 against llms, over the pairs all four runs completed"
  tool compare "$work/bare-1" "$work/llms" --common-with "$work/home" --common-with "$work/bare-2" | sed -n '/^Task results/,$p'
  echo "== tasks: what a run prints before it asks anything (bare-1, then the capped run)"
  sed -n 2p "$work/bare-1.txt"
  sed -n 2p "$work/capped.txt"
  grep "^mcp:" "$work/capped.txt"
  echo "== tasks: bare-1 against home, with the capped run named: the mcp condition only"
  tool compare "$work/bare-1" "$work/home" --common-with "$work/capped" | awk '/^Task results/ {print} /^  mcp:/ {on=1} on && /^  - / {on=0} on {print} /^  - / {print}'
  echo "== tasks: bare-1 against bare-2, over the same pairs"
  tool compare "$work/bare-1" "$work/bare-2" --common-with "$work/llms" --common-with "$work/home" | sed -n '/^Task results/,$p'
  for state in bare-1 llms home; do
    echo "== exposure: $state, /llms.txt"
    "$bin/python" -m opendata_agent_check.tasks.exposure "$work/$state" /llms.txt
  done
  echo "== exposure: home, the home page"
  "$bin/python" -m opendata_agent_check.tasks.exposure "$work/home" /
} >"$work/said.txt"
if [ "${2:-}" = "--write" ]; then cp "$work/said.txt" "$root/tests/fixtures_expected/validation.txt"; fi
diff -u "$root/tests/fixtures_expected/validation.txt" "$work/said.txt" >&2 \
  || { echo "validation: what the commands printed is not tests/fixtures_expected/validation.txt" >&2; exit 1; }
"$bin/python" - "$work" <<'PY'
import json, sys
ids = None
for name in ("bare-1", "llms", "home", "bare-2"):
    tasks = json.load(open(f"{sys.argv[1]}/{name}/results.json"))["tasks"]
    asked = sorted((q["id"], q["fingerprint"]) for q in tasks["questions"] if q["status"] == "asked")
    assert asked and (ids is None or asked == ids), f"{name}: the questions asked are not those of the first run"
    ids = asked
    assert not tasks["skipped"] and tasks["ended"] is None, f"{name}: the run did not finish"
    # The questions each state gives when asked afresh are the first state's: no data differs between them.
    fresh = json.load(open(f"{sys.argv[1]}/questions-{name}/questions.json"))["questions"]
    assert sorted((q["id"], q["fingerprint"]) for q in fresh) == ids, f"{name}: this state gives other questions"
PY
echo "validation: the protocol's commands printed the expected lines"
