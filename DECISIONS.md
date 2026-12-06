# Decisions

Choices made without the owner, newest last. Each: date, choice, reason, how to reverse. Owner decisions are in `PLAN.md`.

## Log

- **2026-12-06. Build backend: setuptools (>=77).** Needed to produce a wheel; build-time only, not a runtime dependency. PSF-style licence. Reverse: change `[build-system]` in `pyproject.toml`.
- **2026-12-06. Tests use `unittest`; no linter or formatter yet.** Keeps the project free of development dependencies. Reverse: add one to CI.
- **2026-12-06. CI uses `actions/checkout` and `actions/setup-python`, Python 3.11 to 3.14.** 3.11 is the floor the plan names. Reverse: edit `.github/workflows/ci.yml`.
- **2026-12-06. NAT64, 6to4 and Teredo addresses are refused outright,** instead of judged by the IPv4 address inside them as the phase plan first said. Python versions disagree on whether these prefixes are global, and a portal reachable only that way is unlikely. Reverse: remove the prefixes from `_NON_PUBLIC` in `netpolicy.py`.
- **2026-12-06. Query values for `id`, `resource_id` and `q` are redacted by default.** They are free-form, so a portal-supplied URL could carry a credential in them. Code that builds a URL itself passes them as `extra_safe`. Reverse: add them to `SAFE_QUERY` in `redact.py`.

## Parked for the owner

None.
