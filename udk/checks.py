"""Project-specific verification config (.udk.json) and hash-cached check runner."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from . import bootstrap, gc

CONFIG_FILE = ".udk.json"
DEFAULT_GUARD = {"max_files": 5, "max_lines": 150}
DEFAULT_MAX_RETRIES = 2
DEFAULT_STOP_TIMEOUT = 45
DEFAULT_DEMAND_TIMEOUT = 300
TAIL_LINES = 30


class CheckError(Exception):
    """Invalid .udk.json configuration or check execution error."""


def _normalize_command(item: object, index: int, default_timeout: int) -> dict:
    if not isinstance(item, dict):
        raise CheckError(f"Check entry #{index} must be an object with 'id' and 'cmd'.")
    name = item.get("id")
    if not isinstance(name, str) or not name.strip():
        raise CheckError(f"Check entry #{index} needs a nonempty string 'id'.")
    cmd = item.get("cmd", item.get("argv"))
    if not isinstance(cmd, list) or not cmd or any(not isinstance(part, str) or "\0" in part for part in cmd) \
            or not cmd[0].strip():
        raise CheckError(f"Check {name!r} needs a nonempty list of command strings in 'cmd'.")
    timeout = item.get("timeout", default_timeout)
    if type(timeout) is not int or timeout < 1:
        raise CheckError(f"Check {name!r} timeout must be a positive integer (seconds).")
    match = item.get("match")
    if match is not None:
        if not isinstance(match, list) or any(not isinstance(pat, str) or not pat.strip() for pat in match):
            raise CheckError(f"Check {name!r} 'match' must be a list of glob strings.")
    cwd = item.get("cwd")
    if cwd is not None and (not isinstance(cwd, str) or not cwd.strip()):
        raise CheckError(f"Check {name!r} 'cwd' must be a nonempty relative path string.")
    return {"id": name.strip(), "cmd": list(cmd), "timeout": timeout, "match": match, "cwd": cwd}


def _normalize_guard(raw: object) -> dict:
    if raw is False:
        return {"enabled": False, "max_files": 0, "max_lines": 0}
    if raw is None or raw is True:
        return {"enabled": True, **DEFAULT_GUARD}
    if not isinstance(raw, dict):
        raise CheckError("'guard' must be false or an object with max_files / max_lines.")
    max_files = raw.get("max_files", DEFAULT_GUARD["max_files"])
    max_lines = raw.get("max_lines", DEFAULT_GUARD["max_lines"])
    if type(max_files) is not int or max_files < 0 or type(max_lines) is not int or max_lines < 0:
        raise CheckError("'guard.max_files' and 'guard.max_lines' must be non-negative integers.")
    enabled = bool(max_files or max_lines)
    return {"enabled": enabled, "max_files": max_files, "max_lines": max_lines}


def parse_config(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise CheckError(f"{CONFIG_FILE} must contain a JSON object.")
    probe_paths = raw.get("probe_paths", [])
    if not isinstance(probe_paths, list) or any(not isinstance(p, str) or not p.strip() for p in probe_paths):
        raise CheckError("'probe_paths' must be a list of path/glob strings.")
    on_stop_raw = raw.get("on_stop", [])
    on_demand_raw = raw.get("on_demand", [])
    if not isinstance(on_stop_raw, list) or not isinstance(on_demand_raw, list):
        raise CheckError("'on_stop' and 'on_demand' must be lists.")
    on_stop = [_normalize_command(item, idx, DEFAULT_STOP_TIMEOUT) for idx, item in enumerate(on_stop_raw, 1)]
    on_demand = [_normalize_command(item, idx, DEFAULT_DEMAND_TIMEOUT) for idx, item in enumerate(on_demand_raw, 1)]
    seen = set()
    for entry in (*on_stop, *on_demand):
        if entry["id"] in seen:
            raise CheckError(f"Duplicate check id: {entry['id']!r}.")
        seen.add(entry["id"])
    max_retries = raw.get("max_retries", DEFAULT_MAX_RETRIES)
    if type(max_retries) is not int or max_retries < 0:
        raise CheckError("'max_retries' must be a non-negative integer.")
    return {
        "probe_paths": [p.replace("\\", "/") for p in probe_paths],
        "guard": _normalize_guard(raw.get("guard")),
        "max_retries": max_retries,
        "on_stop": on_stop,
        "on_demand": on_demand,
        "source": CONFIG_FILE,
    }


def load_config(root: Path) -> dict | None:
    """Load .udk.json from repository root, or return None if absent."""
    path = root / CONFIG_FILE
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise CheckError(f"Invalid JSON in {CONFIG_FILE}: {error}") from error
    return parse_config(raw)


def _matches_any(files: list[str], patterns: list[str] | None) -> bool:
    if not patterns:
        return True
    for name in files:
        norm = name.replace("\\", "/")
        for pat in patterns:
            if fnmatch.fnmatch(norm, pat):
                return True
            if pat.startswith("**/") and fnmatch.fnmatch(norm, pat[3:]):
                return True
    return False


def matches_probe(relative: str, probe_paths: list[str]) -> bool:
    norm = relative.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    for pattern in probe_paths:
        pat = pattern.replace("\\", "/")
        while pat.startswith("./"):
            pat = pat[2:]
        if pat.endswith("/**"):
            prefix = pat[:-3].rstrip("/")
            if norm == prefix or norm.startswith(prefix + "/"):
                return True
        elif pat.endswith("/"):
            prefix = pat.rstrip("/")
            if norm == prefix or norm.startswith(prefix + "/"):
                return True
        if fnmatch.fnmatch(norm, pat):
            return True
    return False


def detect_config(root: Path) -> dict:
    """Propose a universal .udk.json configuration from standard project entry points."""
    on_stop: list[dict] = []
    on_demand: list[dict] = []
    notes: list[str] = []
    seen: set[str] = set()

    def add(bucket: list[dict], name: str, cmd: list[str], timeout: int, match: list[str] | None = None) -> None:
        if name in seen:
            return
        seen.add(name)
        entry: dict = {"id": name, "cmd": cmd, "timeout": timeout}
        if match:
            entry["match"] = match
        bucket.append(entry)

    # Node / TypeScript / JavaScript
    package_file = root / "package.json"
    if package_file.is_file():
        try:
            package = json.loads(package_file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            package = {}
        if isinstance(package, dict):
            scripts = package.get("scripts") if isinstance(package.get("scripts"), dict) else {}
            runner = bootstrap.node_runner(root, package)
            fast_scripts = (("typecheck", "typecheck", 30), ("lint", "lint", 30))
            slow_scripts = (("test", "test", 300), ("build", "build", 300), ("test:smoke", "smoke", 180),
                            ("test:e2e", "e2e", 600))
            has_any = any(s in scripts for s, _, _ in (*fast_scripts, *slow_scripts))
            if has_any and runner is None:
                notes.append("Node project without lockfile or packageManager: set a runner with "
                             "'devkit.py config --node-runner NAME' or edit .udk.json directly.")
            elif runner:
                for script, cid, timeout in fast_scripts:
                    if script in scripts:
                        add(on_stop, cid, [runner, "run", script], timeout)
                for script, cid, timeout in slow_scripts:
                    if script in scripts and not str(scripts[script]).startswith('echo "Error: no test'):
                        add(on_demand, cid, [runner, "run", script], timeout)

    # Python
    pyproject = root / "pyproject.toml"
    has_python = pyproject.is_file() or (root / "setup.cfg").is_file() or (root / "pytest.ini").is_file() \
        or ((root / "tests").is_dir() and any((root / "tests").glob("test_*.py")))
    if has_python:
        text = pyproject.read_text(encoding="utf-8", errors="replace") if pyproject.is_file() else ""
        if "ruff" in text:
            add(on_stop, "lint", ["ruff", "check", "."], 30, ["**/*.py"])
        if "mypy" in text:
            add(on_stop, "typecheck", ["mypy", "."], 45, ["**/*.py"])
        if "pytest" in text or (root / "pytest.ini").is_file() or (root / "conftest.py").is_file():
            add(on_demand, "test", ["python", "-m", "pytest", "-q"], 300)
        elif (root / "tests").is_dir() and any((root / "tests").glob("test_*.py")):
            add(on_demand, "test", ["python", "-B", "-m", "unittest", "discover", "-s", "tests"], 300)

    # Rust
    if (root / "Cargo.toml").is_file():
        add(on_stop, "check", ["cargo", "check"], 45, ["**/*.rs", "Cargo.toml"])
        add(on_demand, "test", ["cargo", "test"], 300)
        add(on_demand, "build", ["cargo", "build"], 300)

    # Go
    if (root / "go.mod").is_file():
        add(on_stop, "vet", ["go", "vet", "./..."], 30, ["**/*.go", "go.mod"])
        add(on_demand, "test", ["go", "test", "./..."], 300)
        add(on_demand, "build", ["go", "build", "./..."], 300)

    # .NET (non-Unity)
    solutions = sorted(root.glob("*.sln")) + sorted(root.glob("*.slnx"))
    if solutions and not (root / "ProjectSettings").is_dir():
        add(on_demand, "build", ["dotnet", "build", solutions[0].name], 300)
        add(on_demand, "test", ["dotnet", "test", solutions[0].name], 300)

    if not on_stop and not on_demand:
        notes.append("No standard check entry points detected. Add your project's fast checks to 'on_stop' "
                     "and heavier test/build commands to 'on_demand' in .udk.json.")

    return {
        "probe_paths": [".udk-probe/**"],
        "guard": dict(DEFAULT_GUARD),
        "on_stop": on_stop,
        "on_demand": on_demand,
        "notes": notes,
    }


def write_init_config(root: Path, *, force: bool = False) -> tuple[Path, dict, bool]:
    """Write .udk.json at repository root. Returns (path, proposal, written)."""
    path = root / CONFIG_FILE
    proposal = detect_config(root)
    if path.exists() and not force:
        return path, proposal, False
    document = {
        "probe_paths": proposal["probe_paths"],
        "guard": proposal["guard"],
        "on_stop": proposal["on_stop"],
        "on_demand": proposal["on_demand"],
    }
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path, proposal, True


def effective_config(root: Path, changed_files: list[str] | None = None) -> dict:
    """Configured .udk.json, or a safe minimal fast-only auto-detected fallback."""
    configured = load_config(root)
    if configured is not None:
        return configured
    detected = detect_config(root)
    # Without .udk.json, only auto-run fast checks whose executable is actually installed on PATH.
    safe_stop = [
        _normalize_command(item, idx, DEFAULT_STOP_TIMEOUT)
        for idx, item in enumerate(detected["on_stop"], 1)
        if shutil.which(item["cmd"][0]) is not None
    ]
    # Lightweight syntax check for changed Python files when no linter is configured.
    if not safe_stop and changed_files:
        py_files = [f for f in changed_files if f.endswith(".py") and (root / f).is_file()]
        if py_files:
            python = shutil.which("python") or shutil.which("python3")
            if python:
                safe_stop.append({
                    "id": "py-compile",
                    "cmd": [python, "-B", "-m", "py_compile", *py_files[:40]],
                    "timeout": 20,
                    "match": ["**/*.py"],
                    "cwd": None,
                })
    return {
        "probe_paths": [],
        "guard": {"enabled": True, **DEFAULT_GUARD},
        "max_retries": DEFAULT_MAX_RETRIES,
        "on_stop": safe_stop,
        "on_demand": [
            _normalize_command(item, idx, DEFAULT_DEMAND_TIMEOUT)
            for idx, item in enumerate(detected["on_demand"], 1)
        ],
        "source": "auto",
    }


def _fingerprint(root: Path, files: list[str], commands: list[dict]) -> str:
    digest = hashlib.sha256()
    digest.update(json.dumps(commands, sort_keys=True).encode("utf-8"))
    for name in sorted(set(files)):
        digest.update(b"\0" + name.encode("utf-8") + b"\0")
        path = root / name
        if path.is_file() and not path.is_symlink():
            try:
                digest.update(hashlib.sha256(path.read_bytes()).digest())
            except OSError:
                digest.update(b"unreadable")
        else:
            digest.update(b"missing")
    return digest.hexdigest()


def _cache_path(root: Path) -> Path | None:
    if not (root / ".git").exists():
        return None
    try:
        return gc.repo_dir(root) / "last-check.json"
    except (bootstrap.BootstrapError, OSError):
        return None


def _read_cache(root: Path) -> dict:
    path = _cache_path(root)
    if path is None or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_cache(root: Path, record: dict) -> None:
    path = _cache_path(root)
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _truncate_output(raw: bytes, max_bytes: int = gc.MAX_CHECK_OUTPUT_BYTES) -> str:
    if len(raw) > max_bytes:
        raw = b"... [truncated]\n" + raw[-max_bytes:]
    return raw.decode("utf-8", errors="replace")


def tail_lines(text: str, limit: int = TAIL_LINES) -> str:
    lines = text.strip().splitlines()
    if len(lines) <= limit:
        return "\n".join(lines)
    return "\n".join(lines[-limit:])


def _run_one(root: Path, entry: dict) -> dict:
    cmd = list(entry["cmd"])
    executable = shutil.which(cmd[0]) if os.name == "nt" else None
    argv = [executable or cmd[0], *cmd[1:]]
    workdir = (root / entry["cwd"]).resolve() if entry.get("cwd") else root
    started = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            cwd=workdir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=entry["timeout"],
            check=False,
        )
        duration = round(time.monotonic() - started, 2)
        output = _truncate_output(proc.stdout or b"")
        return {
            "id": entry["id"],
            "cmd": cmd,
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "timed_out": False,
            "duration": duration,
            "output": output,
        }
    except subprocess.TimeoutExpired as exc:
        duration = round(time.monotonic() - started, 2)
        raw = exc.stdout if isinstance(exc.stdout, bytes) else (exc.stdout or "").encode("utf-8", "replace")
        return {
            "id": entry["id"],
            "cmd": cmd,
            "ok": False,
            "exit_code": None,
            "timed_out": True,
            "duration": duration,
            "output": _truncate_output(raw) + f"\nTimed out after {entry['timeout']}s.",
        }
    except OSError as exc:
        return {
            "id": entry["id"],
            "cmd": cmd,
            "ok": False,
            "exit_code": None,
            "timed_out": False,
            "duration": 0.0,
            "output": f"Could not start {cmd[0]!r}: {exc}",
        }


def run_checks(root: Path, *, mode: str = "stop", changed_files: list[str] | None = None,
               only_id: str | None = None, use_cache: bool = False) -> dict:
    """Run configured checks. mode='stop' runs on_stop; mode='full' runs on_stop + on_demand."""
    cfg = effective_config(root, changed_files=changed_files)
    if only_id:
        pool = [*cfg["on_stop"], *cfg["on_demand"]]
        selected = [entry for entry in pool if entry["id"] == only_id]
        if not selected:
            known = ", ".join(entry["id"] for entry in pool) or "none"
            raise CheckError(f"Unknown check id {only_id!r}. Configured: {known}.")
    elif mode == "full":
        selected = [*cfg["on_stop"], *cfg["on_demand"]]
    else:
        selected = [
            entry for entry in cfg["on_stop"]
            if changed_files is None or _matches_any(changed_files, entry.get("match"))
        ]

    if not selected:
        return {"ok": True, "cached": False, "source": cfg["source"], "results": []}

    fp = _fingerprint(root, changed_files or [], selected) if use_cache else None
    if use_cache and fp:
        cached = _read_cache(root)
        if cached.get("fingerprint") == fp and cached.get("ok") is True:
            return {"ok": True, "cached": True, "source": cfg["source"], "results": cached.get("results", [])}

    results = []
    overall_ok = True
    for entry in selected:
        res = _run_one(root, entry)
        results.append(res)
        if not res["ok"]:
            overall_ok = False
            if mode == "stop":
                break  # Fail fast on Stop hook so agent fixes the first concrete failure quickly.

    record = {
        "at": int(time.time()),
        "mode": mode,
        "source": cfg["source"],
        "fingerprint": fp,
        "ok": overall_ok,
        "results": results,
    }
    _write_cache(root, record)
    return {"ok": overall_ok, "cached": False, "source": cfg["source"], "results": results}
