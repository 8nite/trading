"""Env-hygiene guard (fm2-env-hygiene).

Fails hard when an .env file contains duplicate active keys. Under
last-occurrence-wins dotenv semantics a duplicated key is a silent
override hazard (the CHAN_MIN_GAIN 0.10 -> 0.05 silent revert). Reports
key names and line numbers only -- values are never printed, so secrets
stay redacted even in error output.

Usage:
  python env_guard.py [PATH]   # exit 0 clean, 1 duplicates/missing

Wired into main.cmd_run() as a fast no-network preflight so a silently
re-introduced duplicate key blocks the 13:00 ET trading pass.
"""

import re
import sys
from pathlib import Path

_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=")


def _active_key_lines(path: Path):
    """Yield (lineno, key) for each active (non-comment) KEY= line."""
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _LINE_RE.match(stripped)
        if match:
            yield lineno, match.group(1)


def find_duplicates(path: Path):
    """Return {key: [first_lineno, ...dup_linenos]} for duplicated keys."""
    first_seen = {}
    dups = {}
    for lineno, key in _active_key_lines(path):
        if key in first_seen:
            dups.setdefault(key, [first_seen[key]]).append(lineno)
        else:
            first_seen[key] = lineno
    return dups


def guard_or_raise(path=None) -> dict:
    """Raise RuntimeError naming duplicated keys; return {} when clean."""
    env_path = Path(path) if path else Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        raise RuntimeError(f"env guard: missing .env at {env_path}")
    dups = find_duplicates(env_path)
    if dups:
        detail = "; ".join(
            f"{key} at lines {','.join(map(str, linenos))}"
            for key, linenos in sorted(dups.items())
        )
        raise RuntimeError(f"env guard: duplicate keys in {env_path} -> {detail}")
    return dups


def main(argv) -> int:
    try:
        guard_or_raise(argv[1] if len(argv) > 1 else None)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    print("env guard: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
