"""Fast entry for native hooks: `devkit.py hook --host H --event E [--project P]`.

Hooks run on every tool call, so this path avoids argparse and the CLI's other modules.
A hook must always answer: an edit check that crashes denies the edit.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import hooks

EVENTS = ("session-start", "prompt", "pre-tool-use", "step", "post-tool-use", "stop")


def _options(argv: list[str]) -> dict:
    options = {}
    items = iter(argv)
    for item in items:
        if item in ("--host", "--event", "--project"):
            options[item[2:]] = next(items, None)
        elif item.startswith(("--host=", "--event=", "--project=")):
            key, value = item[2:].split("=", 1)
            options[key] = value
    return options


def _payload() -> object:
    try:
        stream = getattr(sys.stdin, "buffer", None)  # Tests may replace stdin with a text stream.
        raw = stream.read().decode("utf-8-sig") if stream else sys.stdin.read().lstrip("﻿")
        return json.loads(raw or "{}")
    except (UnicodeDecodeError, ValueError):
        return None


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    options = _options(argv)
    host, event = options.get("host"), options.get("event")
    if host not in hooks.HOSTS or event not in EVENTS:
        print(f"Universal Dev Kit: hook needs --host {'|'.join(hooks.HOSTS)} and --event {'|'.join(EVENTS)}.",
              file=sys.stderr)
        return 2
    payload = _payload()
    try:
        where = options.get("project") or hooks._context(payload if isinstance(payload, dict) else {}, Path.cwd())
        reply = hooks.handle(host, event, hooks.repository(Path(where)), payload)
    except Exception as error:  # A hook must answer; an edit check that crashed denies the edit.
        print(f"Universal Dev Kit hook error: {error!r}", file=sys.stderr)
        reply = hooks._deny(host, f"Universal Dev Kit could not check this action: {error}") \
            if event == "pre-tool-use" else {}
    print(json.dumps(reply, indent=2, ensure_ascii=False))
    return 0
