#!/usr/bin/env python3
"""One local entrypoint for the Universal Dev Kit."""

import sys

sys.dont_write_bytecode = True

if __name__ == "__main__" and sys.argv[1:2] == ["hook"]:
    # Hooks run on every tool call: skip argparse and the rest of the CLI.
    from udk import hookcli

    raise SystemExit(hookcli.main(sys.argv[2:]))

import argparse  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

from udk import adapters, archive, bootstrap, catalog, consent, hooks, policy, registry, routes, spec, userlevel, workflow

KIT = Path(__file__).resolve().parent
WORKFLOW_COMMANDS = ("start", "status", "validate", "approve", "request-approval", "self-approve", "baseline",
                     "verify", "evidence", "complete", "archive", "cancel", "takeover")
PENDING_EXIT = 3


class Pending(Exception):
    """The user's confirmation in chat is needed before the command can finish."""


def _project(path: Path | None = None) -> Path:
    # Native hooks may start in a nested directory. Copied commands also work from elsewhere.
    if path is None and KIT.name == ".universal-dev-kit":
        path = KIT.parent
    return workflow.root_from(path or Path.cwd())


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stderr.isatty()


def _confirm(project: Path, action: str, task: str, token: str, *, any_session: bool = False) -> str:
    """Return the confirmation source, or ask for it in chat and stop."""
    if _interactive():
        print(f"Type {task} to confirm {action}: ", end="", file=sys.stderr, flush=True)
        if sys.stdin.readline().strip() != task:
            raise workflow.WorkflowError("Confirmation did not match the task.")
        return "terminal"
    if workflow.confirmed(project, token):
        return "chat"
    workflow.request_confirmation(project, token, action, any_session=any_session)
    raise Pending(f"Show the user exactly what {action} covers and ask them to confirm it in chat "
                  f"(code {consent.code(token)}). Their next message must agree. Then rerun this command.")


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
    if data.get("approval_source"):
        print(f"Approved via: {data['approval_source']}")
    if data.get("pending_request"):
        pending = data["pending_request"]
        print(f"Waiting for the user to confirm {pending['label']} (code {pending['code']}).")
    if data.get("pending_manual"):
        print(f"Pending manual checks: {', '.join(data['pending_manual'])}")
    for issue in dict.fromkeys([*data.get("issues", ()), *data.get("pending_evidence", ())]):
        print(f"- {issue}")
    for note in data.get("notes", ()):
        print(f"Note: {note}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("init", help="Install project-local adapters (legacy per-project mode).")
    setup.add_argument("project", type=Path)
    setup.add_argument("--hosts", default=",".join(hooks.HOSTS), help="Comma-separated host IDs.")
    setup.add_argument("--no-hooks", action="store_true", help="Install shared instructions without native hooks.")
    setup.add_argument("--mode", choices=("shared", "standalone"),
                       help="Keep the existing mode or default to shared for a new project.")
    teardown = commands.add_parser("uninstall", help="Remove the Dev Kit's managed project entries.")
    teardown.add_argument("project", type=Path)
    migrate = commands.add_parser("migrate", help="Move a per-project install to the user-level install.")
    migrate.add_argument("project", type=Path)
    user = commands.add_parser("install-user", help="Install user-level hooks and instructions for a host.")
    user.add_argument("--hosts", default="claude,codex,antigravity",
                      help="Comma-separated: claude, codex, antigravity (default: all three).")
    user.add_argument("--remove", action="store_true", help="Remove the user-level entries instead.")
    settings = commands.add_parser("config", help="Show or change the user-level settings.")
    settings.add_argument("--owner", action="append", default=[], help="GitHub owner whose repositories you own.")
    settings.add_argument("--disable-repo", action="append", default=[], type=Path)
    settings.add_argument("--enable-repo", action="append", default=[], type=Path)
    settings.add_argument("--node-runner", choices=(*bootstrap.NODE_RUNNERS, "auto"),
                          help="Package manager for proposed Node checks; auto follows the project (default pnpm).")
    detect = commands.add_parser("detect-checks", help="Propose verification commands for the repository.")
    detect.add_argument("--project", type=Path)
    detect.add_argument("--write", action="store_true", help="Write them when checks.json has no commands.")

    for name in WORKFLOW_COMMANDS:
        command = commands.add_parser(name)
        command.add_argument("--project", type=Path)
        command.add_argument("--json", action="store_true")
        if name in {"start", "approve", "request-approval", "self-approve", "cancel", "takeover"}:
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
            command.add_argument("--carry-changes", action="store_true",
                                 help="Carry uncommitted changes into the task branch (only after the user agreed).")
            command.add_argument("--no-branch", action="store_true", help="Stay on the current branch.")
        elif name == "self-approve":
            command.add_argument("--reason", required=True, help="Why this change fits the Fast Track scope.")
        elif name == "status":
            command.add_argument("--require-done", action="store_true", help="Return nonzero unless current state is DONE.")
        elif name == "verify":
            command.add_argument("--allow-dirty", action="store_true",
                                 help="Verify uncommitted changes (only when the user asked for it).")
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
                                 help="A configured manual check the user confirmed.")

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
    hook.add_argument("--event", choices=("session-start", "prompt", "pre-tool-use", "post-tool-use", "stop"),
                      required=True)
    hook.add_argument("--project", type=Path)
    return parser


def _approval_summary(project: Path, data: dict) -> dict:
    """What the user is approving, for the agent to show verbatim before asking."""
    location = project / data["spec"]
    files = sorted(path.relative_to(project).as_posix() for path in location.rglob("*") if path.is_file()) \
        if location.is_dir() else [data["spec"]]
    try:
        checks = json.loads((project / policy.CHECKS).read_text(encoding="utf-8-sig")).get("commands", [])
    except (OSError, ValueError):
        checks = []
    return {"kind": data.get("kind"), "risk": data.get("risk"), "profile": data.get("profile"),
            "files": files, "checks": checks}


def _start(args: argparse.Namespace, project: Path) -> dict:
    current = workflow.status(project)
    notes = []
    if current["phase"] in ("idle", "done"):
        try:
            if bootstrap.keep_local(project):
                notes.append("This repository is not yours: UDK files are kept local via .git/info/exclude.")
            branch = bootstrap.prepare_branch(project, args.task, carry=args.carry_changes,
                                              enabled=not args.no_branch)
            if branch:
                notes.append(f"Working on branch {branch}.")
            proposal = bootstrap.detect_checks(project)
            if bootstrap.write_checks(project, proposal):
                notes.append("Proposed verification commands were written to .universal-dev-kit/checks.json. "
                             "They are part of the approval package.")
            notes.extend(proposal["notes"])
            if proposal["profile_hint"] != "default" and args.profile is None:
                notes.append(f"This looks like a {proposal['profile_hint']} project: consider --profile "
                             f"{proposal['profile_hint']}.")
        except bootstrap.BootstrapError as error:
            raise workflow.WorkflowError(str(error)) from error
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
    return {**result, "notes": notes}


def _require_committed(project: Path) -> None:
    """The handoff is the committed task branch, so verification checks committed work."""
    state = workflow.status(project)
    if state.get("kind") in ("research", "review"):
        return  # Read-only tasks keep the product unchanged; their reports live in Git metadata.
    output = subprocess.run(["git", "-C", str(project), "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all"],
                            capture_output=True, check=True).stdout
    names = [os.fsdecode(entry[3:]) for entry in output.split(b"\0") if len(entry) > 3]
    if names:
        shown = ", ".join(names[:8]) + (" ..." if len(names) > 8 else "")
        raise workflow.WorkflowError(f"Commit the work before verify (git add -A, then git commit): {shown}. "
                                     "Use --allow-dirty only if the user asked to verify uncommitted changes.")


def _tamper_acknowledged(project: Path, task: str) -> None:
    events = workflow.tamper_events(project)
    if not events:
        return
    token = hashlib.sha256(json.dumps(events, sort_keys=True).encode("utf-8")).hexdigest()
    shown = "; ".join(str(event.get("command") or event.get("path"))[:80] for event in events[:3])
    _confirm(project, f"{len(events)} blocked attempt(s) to touch UDK internals during this task ({shown})",
             task, token)


def _workflow_command(args: argparse.Namespace) -> int:
    project = _project(args.project)
    if args.command == "start":
        result = _start(args, project)
    elif args.command in ("approve", "request-approval"):
        digest, task, path = workflow.pending_approval(project, args.task, with_context=True)
        if args.command == "approve" and _interactive():
            _confirm(project, f"approval of {path} and its verification policy ({digest[:12]})", task, digest)
            result = workflow.approve(project, args.task, expected=digest, source="terminal")
        else:
            result = workflow.request_approval(project, args.task)
            if result["phase"] == "clarify":
                result["approval_package"] = _approval_summary(project, result)
                result["message"] = (
                    "Show the user the approval package (spec files, plan, checks) and ask them to approve it in "
                    f"chat (code {result['pending_request']['code']}). Stop and wait: their next message decides."
                )
                _state(result, args.json)
                if not args.json:
                    _json(result["approval_package"])
                return PENDING_EXIT
    elif args.command == "self-approve":
        result = workflow.approve(project, args.task, source="self", detail=args.reason)
    elif args.command == "takeover":
        state = workflow.status(project)
        if state["task"] != args.task:
            raise workflow.WorkflowError(f"Active task is {state['task']}, not {args.task}.")
        token = hashlib.sha256(f"takeover:{args.task}:{state.get('session')}".encode("utf-8")).hexdigest()
        _confirm(project, f"moving task {args.task} from another chat to this one", args.task, token,
                 any_session=True)
        result = workflow.release(project, args.task)
        result["message"] = "The task is released. The next devkit command from this chat takes it over."
    elif args.command == "cancel":
        state = workflow.status(project)
        if state["phase"] in ("approved", "verified"):
            # Dropping approved work is the user's call. A draft in clarify can be dropped by the agent.
            _confirm(project, f"cancellation of task {args.task} (project files will be kept)", args.task,
                     hashlib.sha256(f"cancel:{args.task}:{state.get('spec')}".encode()).hexdigest())
        result = workflow.cancel(project, args.task)
    elif args.command == "verify":
        if not args.allow_dirty:
            _require_committed(project)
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
            _confirm(project, f"that a human reviewed {args.review} for {args.requirement}", task, token)
            fields["expected"] = token
            fields["human_confirmed"] = True
        result = workflow.record_evidence(project, args.requirement, **fields)
    elif args.command == "complete":
        state = workflow.status(project)
        if state.get("task"):
            _tamper_acknowledged(project, state["task"])
        attestations = tuple(args.accept)
        if args.accept:
            token, task, _ = workflow.pending_completion(project, attestations, with_context=True)
            _confirm(project, f"the manual checks {', '.join(args.accept)}", task, token)
            result = workflow.complete(project, attestations, expected=token)
        else:
            result = workflow.complete(project)
    elif args.command == "archive":
        result = archive.archive(project)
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


def _hook(args: argparse.Namespace) -> None:
    from udk import hookcli

    argv = ["--host", args.host, "--event", args.event]
    if args.project:
        argv += ["--project", str(args.project)]
    hookcli.main(argv)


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
    _json({"config": str(consent.home() / "config.json"), **value})


def main() -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = _parser().parse_args()
    try:
        command = args.command
        if command == "hook":
            _hook(args)
        elif command in WORKFLOW_COMMANDS:
            return _workflow_command(args)
        elif command == "init":
            hosts = tuple(dict.fromkeys(name.strip().lower() for name in args.hosts.split(",")))
            if not hosts or any(name not in hooks.HOSTS for name in hosts):
                raise adapters.AdapterError(f"Valid hosts: {', '.join(hooks.HOSTS)}.")
            _json(adapters.install(_project(args.project), KIT, hosts, not args.no_hooks, mode=args.mode))
        elif command == "uninstall":
            _json(adapters.uninstall(_project(args.project)))
        elif command == "migrate":
            result = adapters.uninstall(_project(args.project))
            _json({**result, "message": "Per-project adapters removed. Specs, task state, and checks.json were kept. "
                                        "The user-level plugin or install-user hooks now handle this repository."})
        elif command == "install-user":
            hosts = tuple(dict.fromkeys(name.strip().lower() for name in args.hosts.split(",")))
            _json(userlevel.install(KIT, hosts, remove=args.remove))
        elif command == "config":
            _config(args)
        elif command == "detect-checks":
            project = _project(args.project)
            proposal = bootstrap.detect_checks(project)
            proposal["written"] = bootstrap.write_checks(project, proposal) if args.write else False
            _json(proposal)
        elif command == "doctor":
            _json({
                "python": sys.executable,
                "git": shutil.which("git"),
                "cli_on_path": {
                    name: shutil.which(name) for name in ("codex", "claude", "agy", "antigravity-ide", "node", "pnpm")
                },
                "user_home": str(consent.home()),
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
    except Pending as pending:
        if getattr(args, "json", False):
            _json({"pending": str(pending)})
        else:
            print(f"Universal Dev Kit: {pending}", file=sys.stderr)
        return PENDING_EXIT
    except (workflow.WorkflowError, adapters.AdapterError, registry.RegistryError, userlevel.UserLevelError,
            ValueError, *catalog.ERRORS) as exc:
        if getattr(args, "json", False):
            _json({"error": str(exc)})
        else:
            print(f"Universal Dev Kit: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
