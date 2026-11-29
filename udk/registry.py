"""Discover local capabilities without installing, starting, or enabling them."""

from __future__ import annotations

import json
import hashlib
import os
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from . import catalog, policy

try:
    import tomllib
except ImportError:  # Python 3.10 deployments may already have tomli.
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None


class RegistryError(Exception):
    """An ambiguous, unavailable, or invalid capability."""


HOSTS = ("codex", "claude", "antigravity")
PLUGIN_MANIFESTS = {
    ".codex-plugin": ("codex",), ".claude-plugin": ("claude",),
    ".antigravity-plugin": ("antigravity",),
}
SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", "dist", "test", "tests", "fixtures"}
CLI_TOOLS = (
    "agy", "antigravity", "claude", "codex", "dotnet", "gemini", "git", "node",
    "openspec", "pnpm", "python", "python3", "skillrouter", "specify", "unity", "uv",
)
MAX_FILE = 2 * 1024 * 1024
BACKEND = "skillrouter-lexical"
CAPABILITY_BACKEND = "registry-lexical"
UNITY_PLAYTEST = "bmad-game-dev:src/workflows/gametest/gds-playtest-plan/SKILL.md"
PROFILE_DEFAULTS = {
    "unity": (
        UNITY_PLAYTEST, "unity-test", "unity-build-pipeline",
    ),
    "web": ("web-perf", "ui-styling"),
    "ai": ("openai-docs", "agents-sdk"),
}
BUNDLED_GUIDES = {
    "superpowers": {
        "brainstorming", "executing-plans", "receiving-code-review", "requesting-code-review",
        "systematic-debugging", "test-driven-development", "verification-before-completion", "writing-plans",
    },
    "matt-pocock": {
        "code-review", "codebase-design", "diagnosing-bugs", "domain-modeling", "grilling", "handoff",
        "improve-codebase-architecture", "research", "tdd", "writing-for-agents",
    },
    "ponytail": {"ponytail", "ponytail-audit", "ponytail-debt", "ponytail-review"},
    "bmad-game-dev": {"gds-playtest-plan", "gds-test-framework", "gds-performance-test"},
}

VIETNAMESE_ALIASES = {
    "lam ro": "clarify requirements decisions grilling",
    "yeu cau": "requirements acceptance criteria",
    "dac ta": "specification",
    "kiem thu": "test verification",
    "sua loi": "debug bugfix",
    "loi": "bug failure",
    "danh gia ma": "code review",
    "xem lai ma": "code review",
    "trien khai": "implement deployment",
    "thiet ke": "design architecture",
    "luong lam viec": "workflow",
    "tro choi": "game unity",
    "nhiem vu": "quest system game design unity gameplay",
    "phan thuong": "rewards progression",
    "giao dien": "ui interface",
    "trinh duyet": "browser",
    "tri tue nhan tao": "ai evaluation",
}

CAPABILITY_ALIASES = {
    "grilling": ("grill", "grill-me", "clarify", "requirements"),
    "systematic-debugging": ("debug", "bugfix", "diagnose"),
    "verification-before-completion": ("verify", "verification", "done"),
    "web-perf": ("web", "performance", "browser"),
    "unity-test": ("unity", "editmode", "playtest"),
    "openai-docs": ("ai", "agent", "openai"),
}


def _ascii_words(value):
    value = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in value if not unicodedata.combining(char)).replace("đ", "d")


def normalize_query(query: str) -> str:
    """Add small Vietnamese and domain aliases before lexical routing."""
    if not isinstance(query, str):
        return ""
    ascii_query = _ascii_words(query)
    aliases = []
    for phrase, expansion in VIETNAMESE_ALIASES.items():
        if re.search(rf"\b{re.escape(phrase)}\b", ascii_query):
            aliases.append(expansion)
    for name, values in CAPABILITY_ALIASES.items():
        if any(re.search(rf"\b{re.escape(value)}\b", ascii_query) for value in (name, *values)):
            aliases.append(" ".join((name, *values)))
    return " ".join((query, ascii_query, *aliases)).strip()


def _entry(kind, name, source, path, relative, status, hosts, policy, *, availability=None):
    return {
        "id": f"{source}:{relative}", "kind": kind, "name": name, "source": source,
        "path": str(path) if path else None, "relative": relative, "status": status,
        "hosts": list(hosts), "policy": policy,
        "aliases": list(CAPABILITY_ALIASES.get(str(name).casefold(), ())),
        "availability": availability or _availability(status, path),
    }


def _availability(status, path, *, dependencies=(), host_ok=True):
    evidence = []
    if status == "bundled":
        evidence.append("bundled-file")
    elif status in {"configured", "disabled"}:
        evidence.append("configuration-file")
    elif status == "discovered":
        evidence.append("manifest-file")
    elif status == "available":
        evidence.append("executable-on-path")
    elif status == "missing":
        evidence.append("executable-not-on-path")
    if path and isinstance(path, Path) and path.is_file():
        evidence.append("path-exists")
    dependency_records = []
    for dependency in dependencies:
        name = str(dependency)
        executable = name[5:] if name.startswith("path:") else name
        present = bool(shutil.which(executable))
        dependency_records.append({"id": hashlib.sha256(executable.encode("utf-8")).hexdigest()[:12],
                                   "present": present})
        evidence.append("dependency-present" if present else "dependency-missing")
    if not host_ok:
        evidence.append("host-incompatible")
    return {
        "ok": status not in {"disabled", "missing"} and all(item["present"] for item in dependency_records) and host_ok,
        "evidence": list(dict.fromkeys(evidence)),
        "dependencies": {"ok": all(item["present"] for item in dependency_records), "items": dependency_records},
        "host_compatible": host_ok,
    }


def _dependencies(config):
    if not isinstance(config, dict):
        return ()
    values = config.get("requires", config.get("dependencies", ()))
    if isinstance(values, str):
        values = (values,)
    if not isinstance(values, (list, tuple)):
        values = ()
    result = [value for value in values if _dependency_candidate(value)]
    command = config.get("command")
    if isinstance(command, str) and command.strip() and not config.get("url"):
        value = command.strip()
        if _dependency_candidate(value):
            result.append(value)
    elif isinstance(command, list) and command and _dependency_candidate(command[0]):
        result.append(command[0])
    return tuple(dict.fromkeys(result))


def _dependency_candidate(value):
    if not isinstance(value, str):
        return False
    name = value.removeprefix("path:")
    return bool(re.fullmatch(r"[A-Za-z0-9_.+-]+", name) or Path(name).is_absolute())


def _config(path, warnings):
    if not path.is_file():
        return {}
    try:
        if path.stat().st_size > MAX_FILE:
            raise ValueError
        content = path.read_text(encoding="utf-8-sig")
        if not content.strip():
            return {}
        if path.suffix == ".toml":
            if tomllib is None:
                warnings.append(f"TOML discovery requires Python 3.11+ or tomli: {path}")
                return {}
            value = tomllib.loads(content)
        else:
            value = json.loads(content)
        if not isinstance(value, dict):
            raise ValueError
    except (OSError, ValueError):
        warnings.append(f"Capability discovery skipped unreadable or malformed config: {path}")
        return {}
    return value


def _skill_name(path):
    with path.open(encoding="utf-8-sig") as stream:
        header = re.match(r"^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)", stream.read(8192))
    name = re.search(r"^name:[ \t]*([^\r\n]+)", header[1], re.M) if header else None
    return (name[1].strip().strip("'\"") if name else "") or path.parent.name


def _skill(path, source, relative, status, hosts, policy, warnings):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE:
            raise ValueError
        return _entry("skill", _skill_name(path), source, path, relative, status, hosts, policy)
    except (OSError, ValueError):
        warnings.append(f"Capability discovery skipped unreadable skill: {path}")
        return None


def _bundle_policy(source, relative):
    path = PurePosixPath(relative)
    parts = path.parts
    if set(parts[:-1]) & {"tests", "fixtures", "eval"}:
        return "fixture"
    if set(parts[:-1]) & {"v6-shims", "package-skills"}:
        return "compatibility"
    return "guide" if path.parent.name in BUNDLED_GUIDES.get(source, ()) else "reference"


def _named_records(value):
    if isinstance(value, dict):
        for name, config in value.items():
            if isinstance(name, str) and name.strip():
                yield name, config


def _configured(entries, data, key, kind, source, path, hosts, status="configured"):
    for name, config in _named_records(data.get(key)):
        enabled = config.get("enabled", True) if isinstance(config, dict) else config
        if isinstance(config, dict) and config.get("disabled") is True:
            enabled = False
        record_status = "disabled" if status == "configured" and enabled is False else status
        entries.append(_entry(kind, name, source, path, f"{key}/{name}", record_status, hosts, "reference",
                              availability=_availability(record_status, path, dependencies=_dependencies(config))))


def _plugins(entries, data, manifest, source, relative, status, hosts):
    name = data.get("name")
    if isinstance(name, str) and name.strip():
        entries.append(_entry("plugin", name, source, manifest, relative, status, hosts, "reference",
                              availability=_availability(status, manifest, dependencies=_dependencies(data))))


def _bundled(kit, entries, warnings):
    for item in catalog.inventory(kit, kind="all"):
        source, relative, kind = item["source"], item["path"], item["kind"]
        path = kit / "vendor" / source / relative
        parts = PurePosixPath(relative).parts
        policy = _bundle_policy(source, relative)
        if kind == "skill":
            item = _skill(path, source, relative, "bundled", HOSTS, policy, warnings)
            if item:
                entries.append(item)
        elif kind in {"command", "workflow", "hook"}:
            entries.append(_entry(kind, path.stem, source, path, relative, "bundled", HOSTS, "reference"))
        elif path.name == "plugin.json" and len(parts) <= 3 and policy != "fixture":
            _plugins(entries, _config(path, warnings), path, source, relative, "bundled", PLUGIN_MANIFESTS.get(path.parent.name, ()))
        elif len(parts) == 1 and path.name in {".mcp.json", "package.json", "pyproject.toml"}:
            data = _config(path, warnings)
            if path.name == ".mcp.json":
                _configured(entries, data, "mcpServers", "mcp", source, path, (), "bundled")
            elif path.name == "package.json":
                declared = data.get("bin")
                names = [data.get("name", "").split("/")[-1]] if isinstance(declared, str) else dict(_named_records(declared))
                for name in filter(None, names):
                    entries.append(_entry("cli", name, source, path, f"bin/{name}", "bundled", (), "reference"))
            elif isinstance(data.get("project"), dict):
                for name, _ in _named_records(data["project"].get("scripts")):
                    entries.append(_entry("cli", name, source, path, f"scripts/{name}", "bundled", (), "reference"))


def _scan_skills(root, source, hosts, entries, warnings, seen):
    if not root.is_dir():
        return
    for directory, folders, files in os.walk(root, followlinks=False):
        local = Path(directory)
        depth = len(local.relative_to(root).parts)
        folders[:] = sorted(name for name in folders if not name.startswith(".") and name not in SKIP_DIRS and depth < 7)
        candidates = [local / "SKILL.md"] if "SKILL.md" in files else []
        # Skill managers often link individual skill folders into a host's skill directory.
        if depth == 0:
            candidates.extend(local / name / "SKILL.md" for name in folders if (local / name).is_symlink())
        for candidate in candidates:
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                actual = candidate.resolve(strict=True)
            except (OSError, RuntimeError):
                continue
            if actual in seen:
                item = seen[actual]
                item["hosts"] = list(dict.fromkeys([*item["hosts"], *hosts]))
                continue
            item = _skill(actual, source, candidate.relative_to(root).as_posix(), "discovered", hosts, "external", warnings)
            if item:
                entries.append(item)
                seen[actual] = item


def _scan_plugin_root(root, source, hosts, entries, warnings, seen):
    if not root.is_dir():
        return
    for depth in range(4):
        for folder in sorted(root.glob("*/" * depth)) if depth else [root]:
            if not folder.is_dir() or folder.is_symlink():
                continue
            manifests = [folder / "plugin.json", *(folder / scope / "plugin.json" for scope in PLUGIN_MANIFESTS),
                         folder / "gemini-extension.json"]
            manifest = next((path for path in manifests if path.is_file()), None)
            if not manifest:
                continue
            relative = manifest.relative_to(root).as_posix()
            data = _config(manifest, warnings)
            _plugins(entries, data, manifest, source, relative, "discovered", hosts)
            paths = data.get("skills", [])
            paths = [paths] if isinstance(paths, str) else paths
            paths = paths if isinstance(paths, list) else []
            for location in dict.fromkeys(["skills", *(value for value in paths if isinstance(value, str))]):
                try:
                    skill_root = (folder / location).resolve()
                    if Path(location).is_absolute() or not skill_root.is_relative_to(folder.resolve()):
                        continue
                except (OSError, RuntimeError, ValueError):
                    continue
                identifier = f"{source}:{relative}:{location}"
                _scan_skills(skill_root, identifier, hosts, entries, warnings, seen)


def _capability_preferences(project, warnings):
    config = _config(project / policy.CHECKS, warnings).get("capabilities", {})
    if not isinstance(config, dict):
        warnings.append("Profile capabilities must map profile names to capability IDs or names in checks.json.")
        return {}
    result = {}
    for profile, selectors in config.items():
        if profile not in policy.PROFILES or not isinstance(selectors, list) or any(
            not isinstance(item, str) or not item.strip() or item != item.strip() for item in selectors
        ):
            warnings.append("Profile capabilities contain an invalid profile or capability list in checks.json.")
            continue
        result[profile] = list(dict.fromkeys(selectors))
    return result


def _preferred(entries, selectors, warnings, *, explicit):
    result = []
    for selector in selectors:
        key = selector.casefold()
        exact = [entry for entry in entries if entry["id"].casefold() == key]
        matches = exact or [entry for entry in entries if entry["name"].casefold() == key
                            and (explicit or entry["status"] != "bundled")]
        matches = [entry for entry in matches if entry["status"] not in {"disabled", "missing"}
                   and entry["policy"] not in {"fixture", "compatibility"}]
        if len(matches) == 1:
            if matches[0] not in result:
                result.append(matches[0])
        elif explicit:
            detail = "ambiguous, use a registry ID" if matches else "unavailable"
            warnings.append(f"Configured profile capability {selector!r} is {detail}.")
    return result


def _conflicts(entries):
    grouped = {}
    for entry in entries:
        if entry["kind"] not in {"mcp", "plugin", "cli"}:
            continue
        grouped.setdefault((entry["kind"], entry["name"].casefold()), []).append(entry)
    conflicts = []
    for (kind, name), matches in grouped.items():
        unique = {entry["id"] for entry in matches}
        if len(unique) < 2:
            continue
        hosts = sorted({host for entry in matches for host in entry["hosts"]})
        conflicts.append({"kind": kind, "name": name, "ids": sorted(unique), "hosts": hosts,
                          "reason": "same capability name is declared by multiple sources"})
    return conflicts


def discover(kit, project, *, home=None, skill_roots=(), cli_tools=(), profile=None):
    kit, project = Path(kit).resolve(), Path(project).resolve()
    environment = os.environ if home is None else {}
    home = Path.home() if home is None else Path(home).resolve()
    codex = Path(environment.get("CODEX_HOME") or (home / ".codex")).resolve()
    claude = Path(environment.get("CLAUDE_CONFIG_DIR") or (home / ".claude")).resolve()
    entries, warnings, seen = [], [], {}
    _bundled(kit, entries, warnings)

    configs = (
        ("user-codex", codex / "config.toml", "codex", "mcp_servers", "plugins"),
        ("project-codex", project / ".codex/config.toml", "codex", "mcp_servers", "plugins"),
        ("user-claude", home / ".claude.json", "claude", "mcpServers", "enabledPlugins"),
        ("user-claude-settings", claude / "settings.json", "claude", "mcpServers", "enabledPlugins"),
        ("project-claude", project / ".claude/settings.json", "claude", "mcpServers", "enabledPlugins"),
        ("project-claude-local", project / ".claude/settings.local.json", "claude", "mcpServers", "enabledPlugins"),
        ("project-mcp", project / ".mcp.json", "claude", "mcpServers", "enabledPlugins"),
        ("user-antigravity", home / ".gemini/config/mcp_config.json", "antigravity", "mcpServers", "plugins"),
        ("user-antigravity-legacy", home / ".gemini/antigravity/mcp_config.json", "antigravity", "mcpServers", "plugins"),
        ("user-antigravity-ide-legacy", home / ".gemini/antigravity-ide/mcp_config.json", "antigravity", "mcpServers", "plugins"),
        ("project-antigravity", project / ".agents/mcp_config.json", "antigravity", "mcpServers", "plugins"),
    )
    for source, path, host, mcp, plugins in configs:
        data = _config(path, warnings)
        _configured(entries, data, mcp, "mcp", source, path, (host,))
        _configured(entries, data, plugins, "plugin", source, path, (host,))
        projects = data.get("projects")
        if source == "user-claude" and isinstance(projects, dict):
            for name, config in _named_records(projects):
                if isinstance(config, dict) and os.path.normcase(os.path.normpath(name)) == os.path.normcase(str(project)):
                    _configured(entries, config, mcp, "mcp", "project-claude-user-config", path, (host,))

    for source, root, hosts in (
        ("project-shared", project / ".agents/skills", ("codex", "antigravity")),
        ("project-codex", project / ".codex/skills", ("codex",)),
        ("project-claude", project / ".claude/skills", ("claude",)),
        ("project-antigravity", project / ".agent/skills", ("antigravity",)),
        ("project-gemini", project / ".gemini/skills", ("antigravity",)),
        ("user-shared", home / ".agents/skills", ("codex", "antigravity")),
        ("user-codex", codex / "skills", ("codex",)),
        ("user-codex-system", codex / "skills/.system", ("codex",)),
        ("user-claude", claude / "skills", ("claude",)),
        ("user-antigravity-current", home / ".gemini/config/skills", ("antigravity",)),
        ("user-antigravity", home / ".gemini/antigravity/skills", ("antigravity",)),
        ("user-gemini", home / ".gemini/skills", ("antigravity",)),
        ("user-legacy", home / ".skills", ()),
        ("user-skillrouter", home / ".skillrouter/library", ()),
        *((f"extra-{number}", Path(root).expanduser().resolve(), ()) for number, root in enumerate(skill_roots, 1)),
    ):
        _scan_skills(root, source, hosts, entries, warnings, seen)

    for source, root, hosts in (
        ("project-codex-plugins", project / ".codex/plugins", ("codex",)),
        ("project-claude-plugins", project / ".claude/plugins", ("claude",)),
        ("project-shared-plugins", project / ".agents/plugins", ("codex", "antigravity")),
        ("user-codex-plugins", codex / "plugins/cache", ("codex",)),
        ("user-claude-plugins", claude / "plugins/cache", ("claude",)),
        ("user-antigravity-plugins", home / ".gemini/config/plugins", ("antigravity",)),
        ("user-antigravity-legacy-plugins", home / ".gemini/antigravity/plugins", ("antigravity",)),
    ):
        _scan_plugin_root(root, source, hosts, entries, warnings, seen)

    preferences = _capability_preferences(project, warnings)
    configured_clis = [selector[5:] for selectors in preferences.values() for selector in selectors if selector.startswith("path:")]
    existing_tools = set()
    for tool in (*CLI_TOOLS, *cli_tools, *configured_clis):
        if not isinstance(tool, str) or not re.fullmatch(r"[\w.+-]+", tool) or not tool.strip("."):
            warnings.append("Capability discovery skipped an invalid executable name.")
            continue
        if tool in existing_tools:
            continue
        existing_tools.add(tool)
        executable = shutil.which(tool)
        entries.append(_entry("cli", tool, "path", executable, tool, "available" if executable else "missing", (), "external"))
    configured = profile in preferences
    preferred = _preferred(entries, preferences.get(profile, PROFILE_DEFAULTS.get(profile, ())), warnings, explicit=configured)
    entries = sorted(entries, key=lambda entry: (entry["kind"], entry["id"]))
    conflicts = _conflicts(entries)
    if conflicts:
        warnings.extend(f"Capability conflict for {item['kind']} {item['name']!r}; use a source-qualified ID."
                        for item in conflicts)
    return {"entries": entries, "warnings": warnings, "preferred": preferred, "conflicts": conflicts}


def _route(kit, request):
    node = shutil.which("node")
    if not node:
        raise RegistryError("SkillRouter requires Node.js 20 or newer on PATH.")
    bridge = Path(kit).resolve() / "udk/router.mjs"
    try:
        with TemporaryDirectory(prefix="udk-skillrouter-") as temporary:
            environment = {
                name: value for name, value in os.environ.items()
                if not name.upper().startswith("SKILLROUTER_") and name.upper() != "NODE_OPTIONS"
            }
            environment["SKILLROUTER_HOME"] = temporary
            result = subprocess.run(
                [node, str(bridge)], input=json.dumps(request), encoding="utf-8", capture_output=True,
                env=environment, cwd=bridge.parent, timeout=30, check=True,
            )
            return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise RegistryError(f"Bundled SkillRouter could not run ({type(exc).__name__}).") from exc


def search(kit, project, query, *, stage=None, profile=None, limit=5, candidates=None, home=None, skill_roots=()):
    query = query.strip()
    if not query:
        raise RegistryError("Enter a skill name, source-qualified ID, or search query.")
    if not 1 <= limit <= 20:
        raise RegistryError("Skill search limit must be between 1 and 20.")
    normalized_query = normalize_query(query)
    listing = discover(kit, project, home=home, skill_roots=skill_roots, profile=profile)
    permitted = None if candidates is None else set(candidates)
    preferred = {item["id"] for item in listing["preferred"]}
    chosen = [
        item for item in listing["entries"] if item["kind"] == "skill" and item["name"] != "universal-dev-kit"
        and item["policy"] not in {"fixture", "compatibility"}
        and (
            item["status"] == "discovered"
            or permitted is None and item["policy"] == "guide"
            or permitted is not None and (item["source"], item["relative"]) in permitted
            or item["id"] in preferred and (item["policy"] == "guide" or item["id"] == UNITY_PLAYTEST)
        )
    ]
    result = {"backend": BACKEND, "hits": [], "warnings": listing["warnings"], "stage": stage, "profile": profile,
              "preferred": listing["preferred"], "normalized_query": normalized_query,
              "conflicts": listing.get("conflicts", [])}
    key = query.casefold()
    named = [item for item in chosen if key in {item["name"].casefold(), f"{item['source']}:{item['name']}".casefold()}
             or key in {alias.casefold() for alias in item.get("aliases", ())}]
    curated = [item for item in named if permitted and (item["source"], item["relative"]) in permitted]
    if len(curated or named) == 1:
        normalized_query = (curated or named)[0]["id"]
    elif len(named) > 1:
        result["warnings"].append(f"Several skills match {query!r}. Use one of: {', '.join(item['id'] for item in named)}.")
    try:
        response = _route(kit, {"action": "search", "entries": chosen, "query": normalized_query, "limit": limit,
                                "preferred": sorted(preferred)})
    except RegistryError as exc:
        result["backend"] = "unavailable"
        result["warnings"].append(str(exc))
        return result
    by_id = {item["id"]: item for item in chosen}
    result["hits"] = [{**by_id[hit["id"]], "score": hit["score"], "weak": hit["weak"]} for hit in response["hits"]]
    if response["skipped"]:
        result["warnings"].append(f"SkillRouter skipped {response['skipped']} skill files that changed or became unreadable.")
    return result


def _capability_tokens(entry):
    values = [entry.get("name", ""), entry.get("id", ""), entry.get("relative", ""),
              *entry.get("aliases", ())]
    return set(re.findall(r"[a-z0-9]+", _ascii_words(" ".join(values))))


def select(kit, project, query, *, host=None, profile=None, kinds=("mcp", "plugin", "cli", "skill"),
           home=None, skill_roots=(), limit=5, requirements=()):
    """Select available task capabilities without starting or mutating them.

    Report local selection and alternatives without probing a host runtime.
    """
    if not isinstance(query, str) or not query.strip():
        raise RegistryError("Enter a task capability query.")
    if host is not None and host not in HOSTS:
        raise RegistryError(f"Unknown host {host!r}. Choose one of {', '.join(HOSTS)}.")
    if not 1 <= limit <= 20:
        raise RegistryError("Capability selection limit must be between 1 and 20.")
    allowed = set(kinds)
    if not allowed or not allowed <= {"mcp", "plugin", "cli", "skill"}:
        raise RegistryError("Capability kinds must be mcp, plugin, cli, or skill.")
    listing = discover(kit, project, home=home, skill_roots=skill_roots, profile=profile)
    requirement_text = " ".join(requirements) if requirements else ""
    requirement_words = set(re.findall(r"[a-z0-9]+", _ascii_words(requirement_text + " " + query)))
    query_words = set(re.findall(r"[a-z0-9]+", normalize_query(" ".join((query, requirement_text))).casefold()))
    candidates = []
    unavailable = []
    preferred = {entry["id"] for entry in listing["preferred"]}
    conflicts = {id_: conflict for conflict in listing["conflicts"] for id_ in conflict["ids"]}
    for entry in listing["entries"]:
        if entry["kind"] not in allowed:
            continue
        if entry["status"] == "bundled" and entry["policy"] != "guide" and entry["id"] != UNITY_PLAYTEST:
            continue
        host_ok = not host or not entry["hosts"] or host in entry["hosts"]
        tokens = _capability_tokens(entry)
        score = len(query_words & tokens)
        if query.casefold() == entry["name"].casefold() or query.casefold() == entry["id"].casefold():
            score += 10
        if not score:
            continue
        score += 2 if entry["id"] in preferred else 0
        if requirements and entry["status"] == "discovered":
            score += 20
            if entry["source"].startswith("project-"):
                score += 50
        if requirements:
            score += 12 * len(requirement_words & tokens)
            score += 8 if entry["status"] == "discovered" else 0
            if entry["status"] == "discovered" and requirement_words & tokens:
                score += 20
        conflict = conflicts.get(entry["id"])
        if conflict and host:
            compatible_ids = {item["id"] for item in listing["entries"]
                              if item["id"] in conflict["ids"] and (not item["hosts"] or host in item["hosts"])}
            if len(compatible_ids) < 2:
                conflict = None
        ambiguous = bool(conflict and query.casefold() != entry["id"].casefold() and entry["id"] not in preferred)
        if entry["status"] == "missing":
            state = "missing"
        elif entry["availability"].get("ok") and host_ok:
            state = "host-available"
        elif entry["availability"].get("ok"):
            state = "locally-available"
        else:
            state = entry["status"]
        if requirements and entry["source"].startswith("project-"):
            state = "host-available" if host_ok and entry["availability"].get("ok") else state
        requirement_overlap = len(requirement_words & tokens) if requirements else 0
        requirement_match = bool(requirements and requirement_overlap)
        if requirements and entry["status"] == "discovered" and entry["source"].startswith("project-") and entry["kind"] == "skill":
            requirement_match = True
        candidate = {**entry, "score": score, "host_compatible": host_ok, "state": state,
                     "requirement_overlap": requirement_overlap,
                     "requirement_match": requirement_match,
                     "locally_eligible": bool(entry["availability"]["ok"]) and host_ok and not ambiguous,
                     "runtime_verified": False, "conflict": conflict if ambiguous else None}
        (candidates if candidate["locally_eligible"] else unavailable).append(candidate)
    priority = {"mcp": 4, "plugin": 3, "cli": 2, "skill": 1}
    ordering = lambda item: (-(item.get("requirement_overlap", 0) if requirements else 0),
                             -item["score"], -priority[item["kind"]], item["id"])
    candidates.sort(key=ordering)
    unavailable.sort(key=ordering)
    if requirements:
        matched = [item for item in candidates if item["requirement_match"]]
        project_candidates = [item for item in matched if item["source"].startswith("project-")]
        selected = (project_candidates or candidates)[:1]
    else:
        selected = candidates[:1]
    return {
        "backend": CAPABILITY_BACKEND,
        "query": query,
        "requirements": list(requirements),
        "normalized_query": normalize_query(query),
        "host": host,
        "profile": profile,
        "selected": selected,
        "candidates": candidates[:limit] + unavailable[:limit],
        "fallbacks": [item for item in candidates if not selected or item["id"] != selected[0]["id"]][:limit],
        "unavailable": unavailable[:limit],
        "conflicts": listing.get("conflicts", []),
        "warnings": listing.get("warnings", []),
    }


def read_skill(kit, project, reference, *, home=None, skill_roots=()):
    listing = discover(kit, project, home=home, skill_roots=skill_roots)
    query = reference.strip().casefold()
    skills = [item for item in listing["entries"] if item["kind"] == "skill"]
    exact = [item for item in skills if item["id"].casefold() == query]
    matches = exact or [
        item for item in skills if query in {item["name"].casefold(), f"{item['source']}:{item['name']}".casefold()}
    ]
    if len(matches) != 1:
        choices = ", ".join(item["id"] for item in matches)
        if choices:
            raise RegistryError(f"Ambiguous skill {reference!r}. Choose one of {choices}.")
        raise RegistryError(f"Unknown skill {reference!r}. Use the capability registry or search first.")
    entry = matches[0]
    response = _route(kit, {"action": "read", "entries": [entry], "reference": entry["id"]})
    if not isinstance(response.get("content"), str):
        raise RegistryError(f"SkillRouter could not read {entry['id']}.")
    return {"entry": entry, "content": response["content"], "backend": BACKEND}
