"""Discover local capabilities without installing, starting, or enabling them."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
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
    "agy", "antigravity", "claude", "codex", "dotnet", "gemini", "git", "gsd", "node",
    "openspec", "pnpm", "python", "python3", "skillrouter", "specify", "unity", "uv",
)
MAX_FILE = 2 * 1024 * 1024
BACKEND = "skillrouter-lexical"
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
        "receiving-code-review", "requesting-code-review", "systematic-debugging", "test-driven-development",
        "verification-before-completion",
    },
    "matt-pocock": {
        "code-review", "codebase-design", "diagnosing-bugs", "domain-modeling", "grilling",
        "improve-codebase-architecture", "research", "tdd", "writing-for-agents",
    },
    "ponytail": {"ponytail", "ponytail-audit", "ponytail-debt", "ponytail-review"},
}


def _entry(kind, name, source, path, relative, status, hosts, policy):
    return {
        "id": f"{source}:{relative}", "kind": kind, "name": name, "source": source,
        "path": str(path) if path else None, "relative": relative, "status": status,
        "hosts": list(hosts), "policy": policy,
    }


def _config(path, warnings):
    if not path.is_file():
        return {}
    try:
        if path.stat().st_size > MAX_FILE:
            raise ValueError
        content = path.read_text(encoding="utf-8-sig")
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
        entries.append(_entry(kind, name, source, path, f"{key}/{name}", record_status, hosts, "reference"))


def _plugins(entries, data, manifest, source, relative, status, hosts):
    name = data.get("name")
    if isinstance(name, str) and name.strip():
        entries.append(_entry("plugin", name, source, manifest, relative, status, hosts, "reference"))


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
    return {"entries": sorted(entries, key=lambda entry: (entry["kind"], entry["id"])),
            "warnings": warnings, "preferred": preferred}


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
              "preferred": listing["preferred"]}
    key = query.casefold()
    named = [item for item in chosen if key in {item["name"].casefold(), f"{item['source']}:{item['name']}".casefold()}]
    curated = [item for item in named if permitted and (item["source"], item["relative"]) in permitted]
    if len(curated or named) == 1:
        query = (curated or named)[0]["id"]
    elif len(named) > 1:
        result["warnings"].append(f"Several skills match {query!r}. Use one of: {', '.join(item['id'] for item in named)}.")
    try:
        response = _route(kit, {"action": "search", "entries": chosen, "query": query, "limit": limit,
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
