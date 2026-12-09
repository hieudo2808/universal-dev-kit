import udk_test_env  # noqa: F401
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from udk import checks, gc, openspec, userlevel

KIT = Path(__file__).resolve().parents[1]
DEVKIT = KIT / "devkit.py"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _cli(cwd: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(DEVKIT), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env or os.environ.copy(),
        check=False,
    )


class ChecksAndInitTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="udk-checks-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        _git(self.root, "init", "-q")

    def test_detect_and_init_node_and_python_projects(self):
        (self.root / "package.json").write_text(json.dumps({
            "packageManager": "pnpm@9.0.0",
            "scripts": {"typecheck": "tsc --noEmit", "lint": "eslint .", "test": "vitest", "build": "vite build"},
        }), encoding="utf-8")
        proposal = checks.detect_config(self.root)
        self.assertEqual([c["id"] for c in proposal["on_stop"]], ["typecheck", "lint"])
        self.assertEqual([c["id"] for c in proposal["on_demand"]], ["test", "build"])
        self.assertEqual(proposal["on_stop"][0]["cmd"], ["pnpm", "run", "typecheck"])

        res = _cli(self.root, "init", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(data["written"])
        self.assertTrue((self.root / ".udk.json").is_file())
        # Without --force, init does not overwrite.
        res2 = _cli(self.root, "init", "--json")
        self.assertFalse(json.loads(res2.stdout)["written"])

    def test_check_cli_runs_on_stop_full_and_single_id_and_caches(self):
        marker = self.root / "runs.txt"
        (self.root / "a.py").write_text("x = 1\n", encoding="utf-8")
        (self.root / ".udk.json").write_text(json.dumps({
            "on_stop": [{
                "id": "fast",
                "cmd": [sys.executable, "-c",
                        "from pathlib import Path; p=Path('runs.txt'); p.write_text((p.read_text() if p.exists() else '') + '1\\n')"],
                "match": ["**/*.py"],
                "timeout": 15,
            }],
            "on_demand": [{
                "id": "heavy",
                "cmd": [sys.executable, "-c", "print('heavy ok')"],
                "timeout": 30,
            }],
        }), encoding="utf-8")

        # Stop check with hash cache runs once for unchanged file content.
        r1 = checks.run_checks(self.root, mode="stop", changed_files=["a.py"], use_cache=True)
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["cached"])
        r2 = checks.run_checks(self.root, mode="stop", changed_files=["a.py"], use_cache=True)
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["cached"])
        self.assertEqual(len(marker.read_text(encoding="utf-8").splitlines()), 1)

        # Non-matching changed file skips the command.
        r3 = checks.run_checks(self.root, mode="stop", changed_files=["README.md"], use_cache=True)
        self.assertEqual(r3["results"], [])

        # CLI --full runs both on_stop and on_demand.
        full = _cli(self.root, "check", "--full", "--json")
        self.assertEqual(full.returncode, 0, full.stderr)
        ids = [item["id"] for item in json.loads(full.stdout)["results"]]
        self.assertEqual(ids, ["fast", "heavy"])

        # CLI --id runs only the named check.
        single = _cli(self.root, "check", "--id", "heavy", "--json")
        self.assertEqual(single.returncode, 0)
        self.assertEqual([item["id"] for item in json.loads(single.stdout)["results"]], ["heavy"])

    def test_timeout_and_output_truncation(self):
        (self.root / ".udk.json").write_text(json.dumps({
            "on_stop": [
                {"id": "noisy", "cmd": [sys.executable, "-c", "print('x' * 60000); import sys; sys.exit(1)"], "timeout": 10},
            ],
            "on_demand": [
                {"id": "slow", "cmd": [sys.executable, "-c", "import time; time.sleep(5)"], "timeout": 1},
            ],
        }), encoding="utf-8")
        r_noisy = checks.run_checks(self.root, mode="stop")
        self.assertFalse(r_noisy["ok"])
        self.assertLessEqual(len(r_noisy["results"][0]["output"]), gc.MAX_CHECK_OUTPUT_BYTES + 100)

        r_slow = checks.run_checks(self.root, only_id="slow")
        self.assertFalse(r_slow["ok"])
        self.assertTrue(r_slow["results"][0]["timed_out"])


class GcTests(unittest.TestCase):
    def test_sweep_prunes_expired_and_clean_purges_legacy_state(self):
        with tempfile.TemporaryDirectory(prefix="udk-gc-") as temp:
            base = Path(temp)
            repo = base / "repo"
            home = base / "home"
            repo.mkdir()
            home.mkdir()
            _git(repo, "init", "-q")

            rdir = gc.repo_dir(repo)
            old_turn = rdir / "turns" / "old.json"
            fresh_turn = rdir / "turns" / "fresh.json"
            # Legacy v1 files with brand-new mtime must STILL be purged immediately by sweep.
            legacy_task = rdir / "tasks" / "checks" / "abc" / "1.log"
            legacy_audit = rdir / "audit.jsonl"
            legacy_notes = rdir / "notes.jsonl"
            legacy_starters = rdir / "starters" / "x.md"
            legacy_secret = home / "secret"
            old_session = home / "sessions" / "old.json"
            for p in (old_turn, fresh_turn, legacy_task, legacy_audit, legacy_notes, legacy_starters, legacy_secret, old_session):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("{}", encoding="utf-8")
            ancient = time.time() - 10 * 24 * 3600
            for p in (old_turn, old_session):
                os.utime(p, (ancient, ancient))

            with patch.dict(os.environ, {"UDK_HOME": str(home)}):
                result = gc.sweep(repo, force=True)
                self.assertGreaterEqual(result["repo"], 4)
                self.assertGreaterEqual(result["home"], 2)
                self.assertFalse(old_turn.exists())
                self.assertFalse((rdir / "tasks").exists())
                self.assertFalse(legacy_audit.exists())
                self.assertFalse(legacy_notes.exists())
                self.assertFalse((rdir / "starters").exists())
                self.assertFalse(legacy_secret.exists())
                self.assertFalse(old_session.exists())
                self.assertTrue(fresh_turn.exists())

                cleaned = gc.clean(repo, include_home=True)
                self.assertGreaterEqual(cleaned["repo"], 1)
                self.assertFalse(fresh_turn.exists())


class OptInOpenSpecTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="udk-spec-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        _git(self.root, "init", "-q")

    def test_new_validate_list_and_archive_opt_in_openspec(self):
        created = _cli(self.root, "spec", "new", "billing-core", "--json")
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertEqual(openspec.list_changes(self.root), ["billing-core"])

        # Unfilled template fails validation.
        invalid = _cli(self.root, "spec", "validate", "billing-core", "--json")
        self.assertEqual(invalid.returncode, 1)
        self.assertFalse(json.loads(invalid.stdout)["valid"])

        change = self.root / "openspec" / "changes" / "billing-core"
        (change / "proposal.md").write_text("# Proposal\n\n## Why\nNeed billing.\n\n## What Changes\nAdd module.\n\n## Impact\nBilling.\n", encoding="utf-8")
        (change / "design.md").write_text("# Design\n\n## Context\nNew.\n\n## Goals / Non-Goals\nKeep lean.\n\n## Decisions\nLedger.\n\n## Risks / Trade-offs\nLow.\n", encoding="utf-8")
        (change / "tasks.md").write_text("- [x] 1.1 Implement billing ledger\n", encoding="utf-8")
        (change / "specs" / "billing-core" / "spec.md").write_text(
            "## Purpose\nManage billing records.\n\n"
            "## ADDED Requirements\n\n"
            "### Requirement: Record invoice\nThe system SHALL persist invoices.\n\n"
            "#### Scenario: Valid invoice\n- **WHEN** an invoice is created\n- **THEN** it is saved.\n",
            encoding="utf-8",
        )

        valid = _cli(self.root, "spec", "validate", "billing-core", "--json")
        self.assertEqual(valid.returncode, 0, valid.stdout)
        self.assertTrue(json.loads(valid.stdout)["valid"])

        archived = _cli(self.root, "spec", "archive", "billing-core", "--json")
        self.assertEqual(archived.returncode, 0, archived.stderr)
        archive_data = json.loads(archived.stdout)
        self.assertEqual(archive_data["merged"], ["openspec/specs/billing-core/spec.md"])
        self.assertTrue((self.root / "openspec" / "specs" / "billing-core" / "spec.md").is_file())
        self.assertEqual(openspec.list_changes(self.root), [])


class UserLevelInstallAndDoctorTests(unittest.TestCase):
    def test_install_self_test_and_remove_all_three_hosts(self):
        with tempfile.TemporaryDirectory(prefix="udk-user-") as temp:
            home = Path(temp)
            # Pre-existing unmanaged user skill must never be overwritten or removed.
            custom = home / ".agents" / "skills" / "ponytail" / "SKILL.md"
            custom.parent.mkdir(parents=True, exist_ok=True)
            custom.write_text("---\nname: ponytail\n---\nMy custom skill\n", encoding="utf-8")

            installed = userlevel.install(KIT, ("claude", "codex", "antigravity"), home=home)
            self.assertEqual(set(installed["hosts"]), {"claude", "codex", "antigravity"})
            # No duplicate SessionStart hook on Claude or Codex.
            self.assertNotIn("SessionStart", json.loads((home / ".codex" / "hooks.json").read_text(encoding="utf-8"))["hooks"])
            self.assertNotIn("SessionStart", json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"])
            # Curated vendor skills installed natively in both ~/.agents/skills and ~/.claude/skills.
            for name in ("grilling", "brainstorming", "writing-plans", "systematic-debugging",
                         "verification-before-completion", "ponytail-review"):
                self.assertTrue((home / ".agents" / "skills" / name / "SKILL.md").is_file(), name)
                self.assertTrue((home / ".claude" / "skills" / name / "SKILL.md").is_file(), name)
            self.assertEqual(custom.read_text(encoding="utf-8"), "---\nname: ponytail\n---\nMy custom skill\n")

            report = userlevel.self_test(home=home)
            self.assertTrue(report["ok"], json.dumps(report, indent=2))
            for host in ("claude", "codex", "antigravity"):
                self.assertTrue(report["hosts"][host]["installed"])
                self.assertTrue(report["hosts"][host]["ok"], report["hosts"][host])

            # Removing Claude removes ~/.claude/skills/ managed entries but keeps shared ~/.agents/skills/.
            userlevel.install(KIT, ("claude",), remove=True, home=home)
            self.assertTrue((home / ".agents" / "skills" / "grilling" / "SKILL.md").is_file())
            self.assertFalse((home / ".claude" / "skills" / "grilling").exists())

            # Removing remaining hosts cleans all managed skills while keeping the user's custom skill intact.
            userlevel.install(KIT, ("codex", "antigravity"), remove=True, home=home)
            self.assertFalse((home / ".agents" / "skills" / "universal-dev-kit").exists())
            self.assertFalse((home / ".agents" / "skills" / "grilling").exists())
            self.assertTrue(custom.is_file())
            self.assertFalse((home / ".gemini" / "config" / "plugins" / "universal-dev-kit").exists())

    def test_route_prints_direct_id_and_read_skill_accepts_slash_shorthand(self):
        route = _cli(KIT, "route", "clarify")
        self.assertEqual(route.returncode, 0, route.stderr)
        self.assertIn("matt-pocock:skills/productivity/grilling/SKILL.md", route.stdout)
        read = _cli(KIT, "read-skill", "matt-pocock/grilling")
        self.assertEqual(read.returncode, 0, read.stderr)
        data = json.loads(read.stdout)
        self.assertEqual(data["entry"]["id"], "matt-pocock:skills/productivity/grilling/SKILL.md")
        self.assertIn("design tree", data["content"])


if __name__ == "__main__":
    unittest.main()
