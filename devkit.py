#!/usr/bin/env python3
"""Universal Dev Kit CLI: project hooks, auto-checks, GC, opt-in OpenSpec, and bundled guides."""

import sys

sys.dont_write_bytecode = True

if __name__ == "__main__" and sys.argv[1:2] == ["hook"]:
    # Hooks run on every tool call: skip argparse and the rest of the CLI.
    from udk import hookcli

    raise SystemExit(hookcli.main(sys.argv[2:]))

import argparse  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
from pathlib import Path  # noqa: E402

from udk import bootstrap, catalog, checks, gc, openspec, registry, routes, userlevel  # noqa: E402

KIT = Path(__file__).resolve().parent


def _json(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _project(path: Path | None = None) -> Path:
    return bootstrap.root_from(path)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    user = commands.add_parser("install-user", help="Install or remove user-level hooks and instructions.")
    user.add_argument("--hosts", default="claude,codex,antigravity",
                      help="Comma-separated: claude, codex, antigravity (default: all three).")
    user.add_argument("--remove", action="store_true", help="Remove user-level UDK entries.")

    settings = commands.add_parser("config", help="Show or update user-level settings.")
    settings.add_argument("--owner", action="append", default=[], help="GitHub owner (preserved in config).")
    settings.add_argument("--disable-repo", action="append", default=[], type=Path)
    settings.add_argument("--enable-repo", action="append", default=[], type=Path)
    settings.add_argument("--node-runner", choices=(*bootstrap.NODE_RUNNERS, "auto"),
                          help="Package manager for auto-detected Node checks.")

    init = commands.add_parser("init", help="Auto-detect project checks and write .udk.json at repository root.")
    init.add_argument("--project", type=Path)
    init.add_argument("--force", action="store_true", help="Overwrite an existing .udk.json.")
    init.add_argument("--json", action="store_true")

    check = commands.add_parser("check", help="Run project verification checks from .udk.json (or auto-detect).")
    check.add_argument("--project", type=Path)
    check.add_argument("--full", action="store_true", help="Run both on_stop and on_demand checks.")
    check.add_argument("--id", dest="only_id", help="Run a single named check ID.")
    check.add_argument("--json", action="store_true")

    clean = commands.add_parser("clean", help="Delete transient UDK state, caches, and legacy leftovers.")
    clean.add_argument("--project", type=Path)
    clean.add_argument("--repo-only", action="store_true", help="Clean only the repository state, skip UDK_HOME.")
    clean.add_argument("--json", action="store_true")

    spec = commands.add_parser("spec", help="Opt-in OpenSpec workflow for new modules and large changes.")
    spec_sub = spec.add_subparsers(dest="spec_action", required=True)
    for action in ("new", "validate", "archive", "list"):
        sub = spec_sub.add_parser(action)
        sub.add_argument("--project", type=Path)
        sub.add_argument("--json", action="store_true")
        if action in ("new", "validate", "archive"):
            sub.add_argument("change_id", metavar="ID")
        if action == "archive":
            sub.add_argument("--delete", action="store_true",
                             help="Delete openspec/changes/ID after merging instead of moving to archive/.")

    commands.add_parser("doctor", help="Check local runtimes, verify vendor SHA-256 integrity, and self-test hooks.")

    route = commands.add_parser("route", help="List curated vendor guides for a stage.")
    route.add_argument("stage", choices=routes.ROUTES)

    search = commands.add_parser("search", help="Rank bundled and local skills for a query.")
    search.add_argument("query")
    search.add_argument("--stage", choices=routes.ROUTES)
    search.add_argument("--limit", type=int, default=5)

    read = commands.add_parser("read-skill", help="Read a skill by ID from route or search.")
    read.add_argument("reference")
    for command in (search, read):
        command.add_argument("--project", type=Path)
        command.add_argument("--skill-root", type=Path, action="append", default=[])

    return parser


def _config(args: argparse.Namespace) -> None:
    value = bootstrap.config()
    owners = [owner for owner in value.get("owners", []) if isinstance(owner, str)]
    owners.extend(owner for owner in args.owner if owner not in owners)
    disabled = [item for item in value.get("disabled_repos", []) if isinstance(item, str)]
    disabled.extend(str(path.resolve()) for path in args.disable_repo if str(path.resolve()) not in disabled)
    enabled = {str(path.resolve()) for path in args.enable_repo}
    value.update(owners=owners, disabled_repos=[item for item in disabled if item not in enabled])
    if args.node_runner == "auto":
        value.pop("node_runner", None)
    elif args.node_runner:
        value["node_runner"] = args.node_runner
    if args.owner or args.disable_repo or args.enable_repo or args.node_runner:
        bootstrap.save_config(value)
    _json({"config": str(gc.home() / "config.json"), **value})


def _init(args: argparse.Namespace) -> int:
    root = _project(args.project)
    path, proposal, written = checks.write_init_config(root, force=args.force)
    payload = {"path": str(path), "written": written, **proposal}
    if args.json:
        _json(payload)
        return 0
    if written:
        print(f"Wrote {path}")
    else:
        print(f"{path} already exists (pass --force to overwrite).")
    for note in proposal.get("notes", ()):
        print(f"Note: {note}")
    return 0


def _check(args: argparse.Namespace) -> int:
    root = _project(args.project)
    mode = "full" if args.full else "stop"
    report = checks.run_checks(root, mode=mode, only_id=args.only_id, use_cache=False)
    if args.json:
        _json(report)
        return 0 if report["ok"] else 1
    if not report["results"]:
        print("No checks configured for this mode. Run 'devkit.py init' to configure .udk.json.")
        return 0
    for item in report["results"]:
        status = "PASS" if item["ok"] else ("TIMEOUT" if item.get("timed_out") else f"FAIL ({item.get('exit_code')})")
        print(f"[{status}] {item['id']} ({item['duration']}s): {' '.join(item['cmd'])}")
        if not item["ok"] and item.get("output"):
            print(checks.tail_lines(item["output"]))
    return 0 if report["ok"] else 1


def _clean(args: argparse.Namespace) -> int:
    root = bootstrap.find_repository((args.project or Path.cwd()).resolve())
    result = gc.clean(root, include_home=not args.repo_only)
    if args.json:
        _json(result)
    else:
        print(f"Cleaned repo items: {result['repo']}, home items: {result['home']}.")
    return 0


def _spec(args: argparse.Namespace) -> int:
    root = _project(args.project)
    if args.spec_action == "list":
        changes = openspec.list_changes(root)
        if args.json:
            _json({"changes": changes})
        else:
            print("\n".join(changes) if changes else "No active OpenSpec changes.")
        return 0
    if args.spec_action == "new":
        result = openspec.scaffold(KIT, root, args.change_id)
        if args.json:
            _json(result)
        else:
            print(f"Created {result['path']}: {', '.join(result['files'])}")
            print("Note: Keep OpenSpec headings and keywords in English (## Why, ## What Changes, ## Impact, "
                  "## Context, ## Goals / Non-Goals, ## Decisions, ## Risks / Trade-offs, SHALL/MUST, WHEN/THEN).")
        return 0
    if args.spec_action == "validate":
        result = openspec.validate(root, args.change_id)
        if args.json:
            _json(result)
        else:
            print(f"{'VALID' if result['valid'] else 'INVALID'}  {result['path']}")
            for issue in result["issues"]:
                print(f"- {issue}")
        return 0 if result["valid"] else 1
    result = openspec.archive(root, args.change_id, delete_change=args.delete)
    if args.json:
        _json(result)
    else:
        merged = ", ".join(result["merged"]) or "no deltas"
        where = "deleted" if result["deleted"] else f"archived to {result['archived_to']}"
        print(f"Archived {result['id']} ({merged}; {where}).")
    return 0


def _doctor() -> int:
    hooks_report = userlevel.self_test()
    _json({
        "python": sys.executable,
        "git": shutil.which("git"),
        "cli_on_path": {
            name: shutil.which(name) for name in ("codex", "claude", "agy", "antigravity-ide", "node", *bootstrap.NODE_RUNNERS)
        },
        "user_home": str(gc.home()),
        "verified_sources": catalog.check_sources(KIT),
        "apps": hooks_report["hosts"],
        "antigravity_version": hooks_report["antigravity_version"],
        "apps_ok": hooks_report["ok"],
    })
    if not hooks_report["ok"]:
        failing = [name for name, item in hooks_report["hosts"].items() if item["ok"] is False]
        print(f"Universal Dev Kit: hooks failing for {', '.join(failing)}. Reinstall with install-user and restart.",
              file=sys.stderr)
        return 1
    return 0


def main() -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = _parser().parse_args()
    try:
        command = args.command
        if command == "install-user":
            hosts = tuple(dict.fromkeys(name.strip().lower() for name in args.hosts.split(",")))
            _json(userlevel.install(KIT, hosts, remove=args.remove))
        elif command == "config":
            _config(args)
        elif command == "init":
            return _init(args)
        elif command == "check":
            return _check(args)
        elif command == "clean":
            return _clean(args)
        elif command == "spec":
            return _spec(args)
        elif command == "doctor":
            return _doctor()
        elif command == "route":
            description, guides = routes.ROUTES[args.stage]
            print(description)
            for source, path in guides:
                print(f"{source}:{path}")
        elif command in {"search", "read-skill"}:
            target = _project(args.project)
            if command == "read-skill":
                _json(registry.read_skill(KIT, target, args.reference, skill_roots=args.skill_root))
            else:
                _json(registry.search(KIT, target, args.query, stage=args.stage, limit=args.limit,
                                      skill_roots=args.skill_root, candidates=routes.candidates(args.stage)))
    except (bootstrap.BootstrapError, checks.CheckError, openspec.OpenSpecError,
            registry.RegistryError, userlevel.UserLevelError, ValueError, *catalog.ERRORS) as exc:
        if getattr(args, "json", False):
            _json({"error": str(exc)})
        else:
            print(f"Universal Dev Kit: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
