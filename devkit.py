#!/usr/bin/env python3
"""One local entrypoint for the Universal Dev Kit."""

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from udk import adapters, catalog, hooks, policy, registry, routes, spec, workflow

KIT = Path(__file__).resolve().parent
WORKFLOW_COMMANDS = ("start", "status", "validate", "approve", "baseline", "verify", "evidence", "complete", "cancel")


def _project(path: Path | None = None) -> Path:
    # Native hooks may start in a nested directory. Copied commands also work from elsewhere.
    if path is None and KIT.name == ".universal-dev-kit":
        path = KIT.parent
    return workflow.root_from(path or Path.cwd())


def _confirm(action: str, task: str) -> None:
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise workflow.WorkflowError(f"Run {action} interactively in your own terminal.")
    print(f"Type {task} to confirm {action}: ", end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip() != task:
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
    for issue in dict.fromkeys([*data.get("issues", ()), *data.get("pending_evidence", ())]):
        print(f"- {issue}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("init", help="Install project-local adapters and the shared skill.")
    setup.add_argument("project", type=Path)
    setup.add_argument("--hosts", default=",".join(hooks.HOSTS), help="Comma-separated host IDs.")
    setup.add_argument("--no-hooks", action="store_true", help="Install shared instructions without native hooks.")
    setup.add_argument("--mode", choices=("shared", "standalone"),
                       help="Keep the existing mode or default to shared for a new project.")
    teardown = commands.add_parser("uninstall", help="Remove the Dev Kit's managed project entries.")
    teardown.add_argument("project", type=Path)

    for name in WORKFLOW_COMMANDS:
        command = commands.add_parser(name)
        command.add_argument("--project", type=Path)
        command.add_argument("--json", action="store_true")
        if name in {"start", "approve", "cancel"}:
            command.add_argument("task")
        if name == "start":
            command.add_argument("--spec", help="Project-relative path to a spec file or OpenSpec change directory.")
            command.add_argument("--kind", choices=policy.KINDS, help="Task kind (default: feature).")
            command.add_argument("--risk", choices=policy.RISKS, help="Task risk (default: normal).")
            command.add_argument("--profile", choices=policy.PROFILES, help="Verification profile (default: default).")
            command.add_argument("--component", action="append", default=[],
                                 choices=policy.COMPONENTS,
                                 help="Affected component. Repeat for multiple components.")
            command.add_argument("--fast-track", action="store_true", default=None,
                                 help="Use the lightweight low-risk workflow with mandatory verification.")
        elif name == "status":
            command.add_argument("--require-done", action="store_true", help="Return nonzero unless current state is DONE.")
        elif name == "evidence":
            command.add_argument("requirement", help="Requirement ID from the trace, or @task for overall review.")
            command.add_argument("--implementation", action="append", default=[], metavar="PATH")
            command.add_argument("--check", action="append", default=[], metavar="ID")
            command.add_argument("--review", metavar="PATH")
            command.add_argument("--reviewer", metavar="NAME")
            command.add_argument("--review-source", choices=("human", "session"))
            command.add_argument("--manual", action="append", default=[], metavar="NAME")
        elif name == "complete":
            command.add_argument("--accept", action="append", default=[], metavar="NAME",
                                 help="Attest to a configured manual check from your own terminal.")

    commands.add_parser("doctor", help="Show local runtimes and verify bundled source integrity.")
    commands.add_parser("sources", help="List pinned upstream packages.")
    check = commands.add_parser("source-check", help="Verify the SHA-256 of each bundled source directory.")
    check.add_argument("source", nargs="?")
    skills = commands.add_parser("skills", help="List bundled SKILL.md files.")
    skills.add_argument("source", nargs="?")
    assets = commands.add_parser("assets", help="List bundled files of a specific kind.")
    assets.add_argument("source")
    assets.add_argument("--kind", choices=("skill", "workflow", "hook", "command", "script", "all"), default="all")
    for name in ("skill", "read"):
        show = commands.add_parser(name, help="Read a bundled skill or other UTF-8 asset.")
        show.add_argument("source")
        show.add_argument("path")
    extract = commands.add_parser("unpack", help="Copy a bundled source directory to a new location.")
    extract.add_argument("source")
    extract.add_argument("destination", type=Path)
    route = commands.add_parser("route", help="Find bundled guides for the current workflow stage.")
    route.add_argument("stage", choices=routes.ROUTES)
    for name in ("discover", "search", "select", "read-skill"):
        capability = commands.add_parser(name, help={
            "discover": "List bundled and locally discovered capabilities.",
            "search": "Rank local skill candidates using the pinned SkillRouter engine.",
            "select": "Select an available task capability with fallbacks.",
            "read-skill": "Read a skill by ID from discover or search.",
        }[name])
        capability.add_argument("--project", type=Path)
        capability.add_argument("--skill-root", type=Path, action="append", default=[])
        if name != "read-skill":
            capability.add_argument("--profile", choices=policy.PROFILES)
        if name == "search":
            capability.add_argument("query")
            capability.add_argument("--stage", choices=routes.ROUTES)
            capability.add_argument("--limit", type=int, default=5)
            capability.add_argument("--requirement", action="append", default=[],
                                    help="Task requirement or affected capability. Repeat as needed.")
        elif name == "select":
            capability.add_argument("query")
            capability.add_argument("--host", choices=hooks.HOSTS)
            capability.add_argument("--kind", action="append",
                                    choices=("mcp", "plugin", "cli", "skill"),
                                    dest="kinds")
            capability.add_argument("--limit", type=int, default=5)
            capability.add_argument("--requirement", action="append", default=[],
                                    help="Task requirement or affected capability. Repeat as needed.")
        elif name == "read-skill":
            capability.add_argument("reference")
    hook = commands.add_parser("hook", help=argparse.SUPPRESS)
    hook.add_argument("--host", choices=hooks.HOSTS, required=True)
    hook.add_argument("--event", choices=("prompt", "pre-tool-use", "stop"), required=True)
    hook.add_argument("--project", type=Path)
    return parser


def _workflow_command(args: argparse.Namespace) -> int:
    project = _project(args.project)
    if args.command == "start":
        relative_spec = args.spec or (
            f"fast-track/{args.task}" if args.fast_track else f"openspec/changes/{args.task}"
        )
        result = workflow.start(project, args.task, relative_spec,
                                kind=args.kind, risk=args.risk, profile=args.profile,
                                components=args.component,
                                fast_track=args.fast_track)
        if args.spec is None and result["phase"] == "clarify":
            if args.fast_track:
                spec.scaffold_fast_track(project, result["task"], result["spec"])
            else:
                spec.scaffold(KIT, project, result["task"], result["spec"])
            result = workflow.status(project)
    elif args.command == "approve":
        digest, task, path = workflow.pending_approval(project, args.task, with_context=True)
        _confirm(f"approval of {path} and its verification policy ({digest[:12]})", task)
        result = workflow.approve(project, args.task, expected=digest)
    elif args.command == "cancel":
        _confirm("cancellation (project files will be kept)", args.task)
        result = workflow.cancel(project, args.task)
    elif args.command == "verify":
        result = workflow.verify(project, log_output=sys.stderr if args.json else None)
    elif args.command == "baseline":
        result = workflow.capture_baseline(project, log_output=sys.stderr if args.json else None)
    elif args.command == "validate":
        result = workflow.validate(project)
    elif args.command == "evidence":
        fields = dict(implementation=args.implementation, checks=args.check, review=args.review,
                      reviewer=args.reviewer, manual=args.manual, review_source=args.review_source)
        if args.review_source == "human":
            token, task, _ = workflow.pending_evidence(project, args.requirement, with_context=True, **fields)
            _confirm(f"review evidence {args.review} ({token[:12]})", task)
            fields["expected"] = token
            fields["human_confirmed"] = True
        result = workflow.record_evidence(project, args.requirement, **fields)
    elif args.command == "complete":
        attestations = tuple(args.accept)
        if args.accept:
            token, task, _ = workflow.pending_completion(project, attestations, with_context=True)
            _confirm(f"manual checks ({', '.join(args.accept)}) for verification {token[:12]}", task)
            result = workflow.complete(project, attestations, expected=token)
        else:
            result = workflow.complete(project)
    else:
        result = workflow.status(project)
    _state(result, args.json)
    return int((args.command == "status" and args.require_done and result["phase"] != "done") or
               (args.command == "validate" and bool(result.get("issues"))))


def _capability_command(args: argparse.Namespace) -> dict:
    target = _project(args.project)
    roots = args.skill_root
    if args.command == "discover":
        return registry.discover(KIT, target, skill_roots=roots, profile=args.profile)
    if args.command == "read-skill":
        return registry.read_skill(KIT, target, args.reference, skill_roots=roots)
    if args.command == "select":
        return registry.select(KIT, target, args.query, host=args.host, profile=args.profile,
                               kinds=tuple(args.kinds or ("mcp", "plugin", "cli", "skill")),
                               limit=args.limit, skill_roots=roots, requirements=args.requirement)
    return registry.search(KIT, target, args.query, stage=args.stage, profile=args.profile,
                           limit=args.limit, skill_roots=roots, candidates=routes.candidates(args.stage))


def main() -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = _parser().parse_args()
    try:
        command = args.command
        if command in WORKFLOW_COMMANDS:
            return _workflow_command(args)
        if command == "init":
            hosts = tuple(dict.fromkeys(name.strip().lower() for name in args.hosts.split(",")))
            if not hosts or any(name not in hooks.HOSTS for name in hosts):
                raise adapters.AdapterError(f"Valid hosts: {', '.join(hooks.HOSTS)}.")
            _json(adapters.install(_project(args.project), KIT, hosts, not args.no_hooks, mode=args.mode))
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
                    name: shutil.which(name) for name in ("codex", "claude", "agy", "antigravity-ide", "node", "pnpm")
                },
                "verified_sources": catalog.check_sources(KIT),
            })
        elif command in {"discover", "search", "select", "read-skill"}:
            _json(_capability_command(args))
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
    except (workflow.WorkflowError, adapters.AdapterError, registry.RegistryError, ValueError, *catalog.ERRORS) as exc:
        if getattr(args, "json", False):
            _json({"error": str(exc)})
        else:
            print(f"Universal Dev Kit: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
