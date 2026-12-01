"""User consent captured by the host, signed so a hand-edited state file is rejected.

The host's prompt hook sees the text the user typed. When a request is pending, a
reply made only of approval words grants it; any other reply leaves it pending. Records are signed with a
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
# A reply counts as approval only when every word in it comes from these lists and at least one is a
# phrase of agreement. The text is compared after case folding and removing Vietnamese diacritics.
AGREE = (
    "duyet", "dong y", "chap nhan", "xac nhan", "ok", "oke", "okay", "okie", "yes", "approve", "approved",
    "lgtm", "accept", "accepted", "confirm", "confirmed", "tien hanh", "trien khai", "lam theo de xuat",
    "lam di", "go ahead",
)
FILLER = ("di", "nhe", "nha", "luon", "a", "roi", "em", "ban", "minh", "toi", "nhe ban", "please")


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


def _words(text: str) -> list[str]:
    value = unicodedata.normalize("NFKD", text.casefold()).replace("đ", "d")
    value = "".join(char for char in value if not unicodedata.combining(char))
    return re.sub(r"[^\w]+", " ", value).split()


PHRASES = sorted({tuple(item.split()) for item in AGREE + FILLER}, key=len, reverse=True)
MAX_REPLY = 80
# Notes the host app adds to the user's message (for example "a session finished a turn").
HOST_NOTE = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)


def affirmative(prompt: object, code: str | None = None) -> bool:
    """True when the whole message is an approval and nothing else.

    "duyet", "ok duyet nhe", or "dong y K3F9A2" count. "Minh se duyet sau", "duyet phan nao?",
    "khong duyet", and anything containing a question mark do not: any word outside the fixed
    vocabulary makes the message something other than an approval. A code, when given, must match.
    Notes the host adds are removed first; their own text never counts as the reply.
    """
    if not isinstance(prompt, str):
        return False
    prompt = HOST_NOTE.sub(" ", prompt)
    if not prompt.strip() or len(prompt.strip()) > MAX_REPLY or "?" in prompt:
        return False
    words = _words(prompt)
    agreed = False
    index = 0
    while index < len(words):
        if code and words[index].upper() == code.upper():
            index += 1
            continue
        for phrase in PHRASES:
            if tuple(words[index:index + len(phrase)]) == phrase:
                agreed = agreed or " ".join(phrase) in AGREE
                index += len(phrase)
                break
        else:
            return False
    return agreed


def code(token: str) -> str:
    return token[:6].upper()


def now() -> int:
    return int(time.time())
