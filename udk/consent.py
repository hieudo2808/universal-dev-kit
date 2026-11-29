"""User consent captured by the host, signed so a hand-edited state file is rejected.

The host's prompt hook sees the text the user typed. When a request is pending,
an affirmative reply in the very next prompt grants it. Records are signed with a
per-user key kept outside every repository. This raises the cost of forging an
approval and makes tampering detectable; it does not stop a process that can run
arbitrary code as the same user. The shell gate and the audit log cover that gap.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
import unicodedata
from pathlib import Path

SOURCES = ("chat", "terminal", "self")
AFFIRMATIVE = (
    "duyet", "dong y", "chap nhan", "xac nhan", "approve", "approved", "yes", "lgtm", "accept",
    "confirm", "confirmed",
)
NEGATION = r"(?:khong|chua|dung|ko|kg|not|don'?t|never|no)"


def home() -> Path:
    configured = os.environ.get("UDK_HOME")
    return Path(configured).expanduser() if configured else Path.home() / ".universal-dev-kit"


def _key() -> bytes:
    path = home() / "secret"
    try:
        value = path.read_bytes().strip()
        if len(value) >= 32:
            return value
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    value = secrets.token_hex(32).encode("ascii")
    temporary = path.with_name(f".secret-{os.getpid()}")
    temporary.write_bytes(value)
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    try:
        # Keep the first key when two processes race to create it.
        os.link(temporary, path)
    except FileExistsError:
        pass
    except OSError:
        if not path.exists():
            temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return path.read_bytes().strip()


def _mac(body: dict) -> str:
    payload = json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hmac.new(_key(), payload, hashlib.sha256).hexdigest()


def sign(body: dict) -> dict:
    body = {key: value for key, value in body.items() if key != "mac"}
    return {**body, "mac": _mac(body)}


def valid(record: object, **expected) -> bool:
    if not isinstance(record, dict) or not isinstance(record.get("mac"), str):
        return False
    body = {key: value for key, value in record.items() if key != "mac"}
    if any(body.get(key) != value for key, value in expected.items()):
        return False
    return hmac.compare_digest(record["mac"], _mac(body))


def _plain(text: str) -> str:
    value = unicodedata.normalize("NFKD", text.casefold()).replace("đ", "d")
    value = "".join(char for char in value if not unicodedata.combining(char))
    return re.sub(r"\s+", " ", value).strip()


MAX_REPLY = 200
# Text that another session, a scheduled task, or the app itself inserts into the prompt stream.
RELAYED = re.compile(
    r"<\s*/?\s*[A-Za-z][\w:-]*(?:\s[^>]*)?>|\[(?:system|automated|tool|task)[^\]]*\]|"
    r"\b(?:message from|sent by|on behalf of|forwarded|relayed|side-session|task-notification|"
    r"teammate|subagent|another session|scheduled task)\b",
    re.IGNORECASE,
)


def relayed(prompt: str) -> bool:
    """A prompt that looks inserted by an agent, another session, or automation rather than typed."""
    return bool(RELAYED.search(prompt))


def affirmative(prompt: object) -> bool:
    """True when the user's own short, typed message grants the pending request."""
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_REPLY or relayed(prompt):
        return False
    text = _plain(prompt)
    found = False
    for word in AFFIRMATIVE:
        for match in re.finditer(rf"(?<![\w'])({re.escape(word)})(?![\w'])", text):
            before = [token.strip(",.;:!?") for token in text[:match.start()].split()[-2:]]
            if any(re.fullmatch(NEGATION, token) for token in before):
                return False
            found = True
    return found


def code(token: str) -> str:
    return token[:6].upper()


def now() -> int:
    return int(time.time())
