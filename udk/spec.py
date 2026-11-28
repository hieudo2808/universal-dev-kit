"""Create drafts from the bundled OpenSpec schema templates."""

from pathlib import Path
from tempfile import TemporaryDirectory

from . import catalog, workflow

TEMPLATES = {
    "proposal.md": "proposal",
    "design.md": "design",
    "tasks.md": "tasks",
    "specs/{task}/spec.md": "spec",
}


def _starter(kit: Path, name: str) -> str:
    filename = f"schemas/spec-driven/templates/{name}.md"
    text = catalog.read_asset(kit, "openspec", filename)
    return (
        "<!-- OpenSpec template by Fission AI and contributors. MIT license, see "
        "the bundled OpenSpec LICENSE in Universal Dev Kit. -->\n" + text.replace("\r\n", "\n")
    )


def scaffold(kit: Path, root: Path, task: str, relative: str) -> None:
    destination = root / relative
    if destination.exists():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".udk-spec-", dir=destination.parent) as temp:
        stage = Path(temp) / "draft"
        stage.mkdir()
        for relative, template in TEMPLATES.items():
            path = stage / relative.format(task=task)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_starter(kit, template), encoding="utf-8")
        stage.rename(destination)


def require_filled_draft(kit: Path, root: Path, task: str) -> None:
    draft = root / "openspec" / "changes" / task
    for relative, template in TEMPLATES.items():
        path = draft / relative.format(task=task)
        if path.is_file() and path.read_text(encoding="utf-8").strip() == _starter(kit, template).strip():
            raise workflow.WorkflowError(f"Fill in the specification draft before approving: {path.relative_to(root)}")
