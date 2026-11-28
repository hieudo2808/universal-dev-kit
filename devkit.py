#!/usr/bin/env python3
"""One local entrypoint for the Universal Dev Kit."""

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from udk import adapters, catalog, hooks, routes, spec, workflow

KIT = Path(__file__).resolve().parent


def _project(path: Path | None = None) -> Path:
    # Native hooks may start in a nested directory. Copied commands also work from elsewhere.
    if path is None and KIT.name == ".universal-dev-kit":
        path = KIT.parent
    return workflow.root_from(path or Path.cwd())


def _confirm(action: str, task: str) -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise workflow.WorkflowError(f"Run {action} interactively in your own terminal.")
    if input(f"Type {task} to confirm {action}: ").strip() != task:
        raise workflow.WorkflowError("Confirmation did not match the task.")


def _json(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _state(data: dict, as_json: bool) -> None:
    if as_json:
        _json(data)
        return
    print(f"{data['phase'].upper()}  {data.get('task') or '(no task)'}")
    print(data["message"])
    if data.get("spec"):
        print(f"Spec: {data['spec']}")
    if data.get("pending_manual"):
        print(f"Pending manual checks: {', '.join(data['pending_manual'])}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("init", help="Install project-local adapters and the shared skill.")
    setup.add_argument("project", type=Path)
    setup.add_argument("--hosts", default=",".join(hooks.HOSTS), help="Comma-separated host IDs.")
    setup.add_argument("--no-hooks", action="store_true", help="Install shared instructions without native hooks.")
    teardown = commands.add_parser("uninstall", help="Remove the Dev Kit's managed project entries.")
    teardown.add_argument("project", type=Path)

    for name in ("start", "status", "approve", "verify", "complete", "cancel"):
        command = commands.add_parser(name)
        command.add_argument("--project", type=Path)
        command.add_argument("--json", action="store_true")
        if name in {"start", "approve", "cancel"}:
            command.add_argument("task")
        if name == "start":
            command.add_argument("--spec", help="Project-relative path to a spec file or OpenSpec change directory.")
        elif name == "status":
            command.add_argument("--require-done", action="store_true", help="Return nonzero unless current state is DONE.")
        elif name == "complete":
            command.add_argument("--accept", action="append", default=[], metavar="NAME",
                                 help="Attest to a configured manual check from your own terminal.")

    commands.add_parser("doctor", help="Show local runtimes and verify bundled source integrity.")
    commands.add_parser("sources", help="List pinned upstream packages.")
    check = commands.add_parser("source-check", help="Verify the SHA and ZIP integrity of bundled source.")
    check.add_argument("source", nargs="?")
    skills = commands.add_parser("skills", help="List bundled SKILL.md files.")
    skills.add_argument("source", nargs="?")
    assets = commands.add_parser("assets", help="List bundled files of a specific kind.")
    assets.add_argument("source")
    assets.add_argument("--kind", choices=("skill", "workflow", "hook", "command", "all"), default="all")
    for name in ("skill", "read"):
        show = commands.add_parser(name, help="Read a bundled skill or other UTF-8 asset.")
        show.add_argument("source")
        show.add_argument("path")
    extract = commands.add_parser("unpack", help="Extract a complete bundled upstream snapshot to a new directory.")
    extract.add_argument("source")
    extract.add_argument("destination", type=Path)
    route = commands.add_parser("route", help="Find bundled guides for the current workflow stage.")
    route.add_argument("stage", choices=routes.ROUTES)
    hook = commands.add_parser("hook", help=argparse.SUPPRESS)
    hook.add_argument("--host", choices=hooks.HOSTS, required=True)
    hook.add_argument("--event", choices=("pre-tool-use", "stop"), required=True)
    hook.add_argument("--project", type=Path)
    return parser


def _workflow_command(args: argparse.Namespace) -> int:
    project = _project(args.project)
    if args.command == "start":
        result = workflow.start(project, args.task, args.spec or f"openspec/changes/{args.task}")
        if args.spec is None and result["phase"] == "clarify":
            spec.scaffold(KIT, project, result["task"], result["spec"])
            result = workflow.status(project)
    elif args.command == "approve":
        current = workflow.status(project)
        if current.get("task") == args.task and current.get("spec") == f"openspec/changes/{args.task}":
            spec.require_filled_draft(KIT, project, args.task)
        digest = workflow.pending_approval(project, args.task)
        _confirm(f"approval of {current['spec']} ({digest[:12]})", args.task)
        result = workflow.approve(project, args.task, expected=digest)
    elif args.command == "cancel":
        _confirm("cancellation (project files will be kept)", args.task)
        result = workflow.cancel(project, args.task)
    elif args.command == "verify":
        result = workflow.verify(project)
    elif args.command == "complete":
        if args.accept:
            current = workflow.status(project)
            _confirm(f"manual checks ({', '.join(args.accept)})", current["task"])
        result = workflow.complete(project, tuple(args.accept))
    else:
        result = workflow.status(project)
    _state(result, args.json)
    return int(
        args.command == "status" and args.require_done and result["phase"] != "done"
    )


def main() -> int:
    args = _parser().parse_args()
    try:
        command = args.command
        if command in {"start", "status", "approve", "verify", "complete", "cancel"}:
            return _workflow_command(args)
        if command == "init":
            hosts = tuple(dict.fromkeys(name.strip().lower() for name in args.hosts.split(",")))
            if not hosts or any(name not in hooks.HOSTS for name in hosts):
                raise adapters.AdapterError(f"Valid hosts: {', '.join(hooks.HOSTS)}.")
            _json(adapters.install(_project(args.project), KIT, hosts, not args.no_hooks))
        elif command == "uninstall":
            _json(adapters.uninstall(_project(args.project)))
        elif command == "hook":
            payload = json.load(sys.stdin)
            path = args.project or hooks._context(payload, KIT.parent)
            _json(hooks.handle(args.host, args.event, _project(path), payload))
        elif command == "doctor":
            _json({
                "python": sys.executable,
                "git": shutil.which("git"),
                "cli_on_path": {
                    name: shutil.which(name) for name in ("codex", "claude", "agy", "antigravity-ide", "pnpm")
                },
                "verified_sources": catalog.check_sources(KIT),
            })
        elif command == "sources":
            for item in catalog.sources(KIT):
                print(f"{item['id']}\t{item['revision'][:8]}\t{item['summary']}")
        elif command == "source-check":
            for source_id in catalog.check_sources(KIT, args.source):
                print(f"OK {source_id}")
        elif command in {"assets", "skills"}:
            for entry in catalog.inventory(KIT, args.source, getattr(args, "kind", "skill")):
                print(f"{entry['source']}\t{entry['path']}")
        elif command in {"read", "skill"}:
            print(catalog.read_asset(KIT, args.source, args.path, skill=command == "skill"), end="")
        elif command == "unpack":
            print(catalog.unpack(KIT, args.source, args.destination))
        elif command == "route":
            description, guides = routes.ROUTES[args.stage]
            print(description)
            for source, path in guides:
                print(f"{source}\t{path}")
    except (workflow.WorkflowError, adapters.AdapterError, ValueError, *catalog.ERRORS) as exc:
        print(f"Universal Dev Kit: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
