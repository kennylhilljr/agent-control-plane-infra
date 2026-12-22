"""Tests for the OpenClaw, repository and orchestrator sources of the dependency scanner."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_scan_agent_engineers_deps import ScannerTestCase, fail, ok  # noqa: E402

CRON = ("openclaw", "cron", "list", "--all", "--json", "--timeout", "15000")


class FileScanTestCase(ScannerTestCase):
    def repo(self, name: str) -> Path:
        path = self.github / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def put(self, path: Path, text: str | bytes, mode: int | None = None) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        if mode is not None:
            path.chmod(mode)
        return path

    def by_id(self, report: dict[str, Any], kind: str) -> dict[str, dict[str, Any]]:
        return {item["identifier"]: item for item in self.consumers(report, kind)}


class RepositoryTests(FileScanTestCase):
    def test_executable_in_this_repository_counts_and_scanner_files_are_reference(self) -> None:
        repo = self.repo("agent-control-plane-infra")
        self.put(repo / "tools" / "run.sh", "cd ../agent-engineers\n", 0o755)
        for relative in (
            "scripts/scan_agent_engineers_deps.py",
            "tests/test_scan_agent_engineers_deps.py",
            "tests/test_scan_agent_engineers_files.py",
            "tests/test_scan_agent_engineers_github.py",
            "tests/test_agent_engineers_dependency_evidence.py",
        ):
            self.put(repo / relative, "agent-engineers\n")
        self.put(repo / "src" / "other.py", "AGENT_ENGINEERS = 1\n")
        report = self.scan()
        found = self.by_id(report, "repository-reference")
        self.assertEqual(found["agent-control-plane-infra/tools/run.sh"]["activity"], "active")
        self.assertEqual(found["agent-control-plane-infra/tools/run.sh"]["proposed_action"], "remove-reference")
        self.assertEqual(found["agent-control-plane-infra/src/other.py"]["activity"], "active")
        self.assertEqual(found["agent-control-plane-infra/scripts/scan_agent_engineers_deps.py"]["activity"], "reference")
        self.assertIn(
            "the dependency scanner itself",
            found["agent-control-plane-infra/tests/test_scan_agent_engineers_files.py"]["evidence"],
        )
        self.assertEqual(report["active_consumer_count"], 2)
        self.assert_clean_file(report)

    def test_classification_by_file_type(self) -> None:
        repo = self.repo("other")
        self.put(repo / "README.md", "Formerly part of agent-engineers.\n")
        self.put(repo / "config.yaml", "upstream: agent-engineers\n")
        self.put(repo / "AGENTS.md", "Call agent-engineers for routing.\n")
        self.put(repo / "inventories" / "x.json", '{"r": "agent-engineers"}')
        self.put(repo / ".github" / "workflows" / "ci.yml", "uses: kennylhilljr/agent-engineers@main\n")
        self.put(repo / "data.bin", b"\x00\x01agent-engineers\x00")
        self.put(repo / "notes.weird", "agent-engineers\n")
        found = self.by_id(self.scan(), "repository-reference")
        self.assertEqual(found["other/README.md"]["activity"], "reference")
        self.assertEqual(found["other/README.md"]["proposed_action"], "leave")
        self.assertEqual(found["other/config.yaml"]["activity"], "possibly-active")
        self.assertEqual(found["other/AGENTS.md"]["activity"], "possibly-active")
        self.assertEqual(found["other/inventories/x.json"]["activity"], "reference")
        self.assertEqual(found["other/.github/workflows/ci.yml"]["activity"], "active")
        self.assertEqual(found["other/data.bin"]["activity"], "possibly-active")
        self.assertIn("binary file", found["other/data.bin"]["evidence"])
        self.assertEqual(found["other/notes.weird"]["activity"], "possibly-active")

    def test_git_config_is_read_but_other_git_files_are_not(self) -> None:
        repo = self.repo("consumer")
        self.put(repo / ".git" / "config", '[remote "legacy"]\n\turl = git@github.com:kennylhilljr/Agent-Engineers.git\n')
        self.put(repo / ".git" / "objects" / "aa", "agent-engineers")
        self.put(repo / ".gitmodules", '[submodule "x"]\n\tpath = agent-engineers\n')
        report = self.scan()
        found = self.by_id(report, "repository-reference")
        self.assertEqual(found["consumer/.git/config"]["activity"], "active")
        self.assertEqual(found["consumer/.gitmodules"]["activity"], "active")
        self.assertNotIn("consumer/.git/objects/aa", found)
        self.assertIn(
            {"path": ".git", "reason": "history; .git/config, .git/modules/**/config and .gitmodules scanned"}, report["excluded"]
        )

    def test_git_config_undo_does_not_rely_on_a_revert(self) -> None:
        remote = '[remote "legacy"]\n\turl = git@github.com:kennylhilljr/Agent-Engineers.git\n'
        submodule = '[submodule "x"]\n\turl = https://github.com/kennylhilljr/Agent-Engineers.git\n'
        self.put(self.repo("remote") / ".git" / "config", remote)
        self.put(self.repo("submodule") / ".git" / "config", submodule)
        self.put(self.repo("outer") / "nested" / ".git" / "config", remote)
        tracked = self.repo("tracked")
        self.put(tracked / ".gitmodules", submodule)
        self.put(tracked / "main.py", "AGENT_ENGINEERS = 1\n")
        self.put(tracked / "docs" / "git" / "config", "agent-engineers\n")
        report = self.scan()
        found = self.by_id(report, "repository-reference")
        for identifier in ("remote/.git/config", "submodule/.git/config", "outer/nested/.git/config"):
            with self.subTest(identifier=identifier):
                self.assertEqual(
                    found[identifier]["checkpoint"],
                    "output of git remote -v and git config --get-regexp '^(remote|submodule)\\.' "
                    "and a copy of .git/config, saved outside the repository in files only you can read (mode 0600; "
                    "URLs can hold credentials)",
                )
                self.assertEqual(
                    found[identifier]["undo"],
                    "from the saved output, git remote add <name> <url> or git config submodule.<name>.url <url>; "
                    "for any other setting, restore it from the saved copy",
                )
                self.assertEqual(found[identifier]["proposed_action"], "remove-reference")
        self.assertEqual(found["remote/.git/config"]["activity"], "active")
        self.assertEqual(found["submodule/.git/config"]["activity"], "active")
        for identifier in ("tracked/.gitmodules", "tracked/main.py", "tracked/docs/git/config"):
            with self.subTest(identifier=identifier):
                self.assertEqual(found[identifier]["checkpoint"], "none (the change is a git commit)")
                self.assertEqual(found[identifier]["undo"], "git revert the commit that removed the reference")
        self.assert_clean_file(report)

    def test_submodule_git_config_under_git_modules_is_read(self) -> None:
        remote = '[remote "origin"]\n\turl = git@github.com:kennylhilljr/Agent-Engineers.git\n'
        repo = self.repo("consumer")
        self.put(repo / ".git" / "config", "[core]\n\tbare = false\n")
        self.put(repo / ".git" / "HEAD", "ref: refs/heads/main\n")
        for gitdir in ("modules/x", "modules/x/modules/y", "modules/a/b"):
            self.put(repo / ".git" / gitdir / "HEAD", "ref: refs/heads/main\n")
            self.put(repo / ".git" / gitdir / "config", remote)
        self.put(repo / ".git" / "modules" / "x" / "objects" / "aa", "agent-engineers")
        self.put(repo / ".git" / "modules" / "x" / "refs" / "config", "agent-engineers")
        self.put(repo / ".git" / "modules" / "broken" / "HEAD", "ref: refs/heads/main\n")
        self.put(repo / ".git" / "modules" / "broken" / "refs" / "remotes" / "origin" / "HEAD", "ref: refs/remotes/origin/main\n")
        self.put(repo / ".git" / "modules" / "broken" / "refs" / "remotes" / "origin" / "config", "agent-engineers")
        report = self.scan()
        found = self.by_id(report, "repository-reference")
        for identifier in (
            "consumer/.git/modules/x/config",
            "consumer/.git/modules/x/modules/y/config",
            "consumer/.git/modules/a/b/config",
        ):
            with self.subTest(identifier=identifier):
                self.assertIn(identifier, found)
                self.assertEqual(found[identifier]["activity"], "active")
                self.assertEqual(found[identifier]["proposed_action"], "remove-reference")
                self.assertEqual(
                    found[identifier]["checkpoint"],
                    "output of git config --file <this config file> --get-regexp '^(remote|submodule)\\.' "
                    "and a copy of this config file, saved outside the repository in files only you can read "
                    "(mode 0600; URLs can hold credentials)",
                )
                self.assertEqual(
                    found[identifier]["undo"],
                    "from the saved output, git config --file <this config file> remote.<name>.url <url>; "
                    "for any other setting, restore this config file from the saved copy",
                )
                self.assertNotIn("git remote add", found[identifier]["undo"])
        self.assertNotIn("consumer/.git/modules/x/objects/aa", found)
        self.assertNotIn("consumer/.git/modules/x/refs/config", found)
        self.assertNotIn("consumer/.git/modules/broken/refs/remotes/origin/config", found)
        self.assertNotIn("consumer/.git/config", found)
        self.assertIn(
            "read ~/Documents/GitHub/*/** (plus .git/config, .git/modules/**/config and .gitmodules of each repository)",
            report["commands"],
        )
        self.assert_clean_file(report)

    def test_symlinked_git_modules_folder_is_not_followed(self) -> None:
        repo = self.repo("linked")
        self.put(repo / ".git" / "HEAD", "ref: refs/heads/main\n")
        outside = self.home / "outside-modules"
        self.put(outside / "x" / "HEAD", "ref: refs/heads/main\n")
        self.put(outside / "x" / "config", '[remote "origin"]\n\turl = git@github.com:kennylhilljr/Agent-Engineers.git\n')
        os.symlink(outside, repo / ".git" / "modules")
        report = self.scan()
        found = self.by_id(report, "repository-reference")
        self.assertEqual([identifier for identifier in found if identifier.startswith("linked/.git/modules/")], [])
        self.assertIn(
            {"path": "~/Documents/GitHub/linked/.git/modules", "reason": "symlinked submodule folder; not followed"},
            self.record(report, "repositories")["skipped"],
        )

    def test_symlinked_folder_inside_git_modules_is_not_followed(self) -> None:
        repo = self.repo("inner")
        self.put(repo / ".git" / "HEAD", "ref: refs/heads/main\n")
        outside = self.home / "outside-gitdir"
        self.put(outside / "HEAD", "ref: refs/heads/main\n")
        self.put(outside / "config", '[remote "origin"]\n\turl = git@github.com:kennylhilljr/Agent-Engineers.git\n')
        (repo / ".git" / "modules").mkdir()
        os.symlink(outside, repo / ".git" / "modules" / "x")
        report = self.scan()
        found = self.by_id(report, "repository-reference")
        self.assertEqual([identifier for identifier in found if identifier.startswith("inner/.git/modules/")], [])
        self.assertIn(
            {"path": "~/Documents/GitHub/inner/.git/modules/x", "reason": "symlinked submodule folder; not followed"},
            self.record(report, "repositories")["skipped"],
        )

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can read any folder")
    def test_unreadable_git_modules_folder_is_reported_as_skipped(self) -> None:
        repo = self.repo("locked")
        self.put(repo / ".git" / "HEAD", "ref: refs/heads/main\n")
        locked = repo / ".git" / "modules" / "x"
        self.put(locked / "config", '[remote "origin"]\n\turl = git@github.com:kennylhilljr/Agent-Engineers.git\n')
        locked.chmod(0o000)
        self.addCleanup(locked.chmod, 0o755)
        report = self.scan()
        self.assertIn(
            {"path": "~/Documents/GitHub/locked/.git/modules/x", "reason": "unreadable folder"},
            self.record(report, "repositories")["skipped"],
        )

    def test_legacy_checkout_is_excluded(self) -> None:
        self.put(self.legacy / "main.py", "agent_engineers = True\n")
        report = self.scan()
        self.assertEqual(self.consumers(report, "repository-reference"), [])
        self.assertIn(
            {"path": "~/Documents/GitHub/agent-engineers", "reason": "the repository being retired"}, report["excluded"]
        )

    def test_dependency_folders_are_skipped_and_listed(self) -> None:
        repo = self.repo("deps")
        self.put(repo / "node_modules" / "x" / "index.js", "agent-engineers")
        self.put(repo / ".venv" / "lib.py", "agent-engineers")
        report = self.scan()
        self.assertEqual(self.consumers(report, "repository-reference"), [])
        self.assertIn(
            {"path": "node_modules", "reason": "dependency folder; links and install metadata scanned"}, report["excluded"]
        )

    def test_dependency_links_and_install_metadata_are_checked(self) -> None:
        repo = self.repo("linked")
        (repo / "node_modules" / "@scope").mkdir(parents=True)
        os.symlink(self.legacy, repo / "node_modules" / "legacy-pkg")
        os.symlink(self.legacy, repo / "node_modules" / "@scope" / "legacy")
        os.symlink(self.system, repo / "node_modules" / "unrelated")
        site = repo / ".venv" / "lib" / "python3.11" / "site-packages"
        self.put(site / "__editable__.legacy.pth", str(self.legacy) + "\n")
        self.put(site / "legacy-0.1.dist-info" / "direct_url.json", '{"url": "file:///x/agent-engineers"}')
        self.put(site / "big" / "module.py", "agent-engineers")
        report = self.scan()
        found = self.by_id(report, "repository-reference")
        self.assertIn("dependency link", found["linked/node_modules/legacy-pkg"]["evidence"])
        self.assertIn("linked/node_modules/@scope/legacy", found)
        self.assertNotIn("linked/node_modules/unrelated", found)
        self.assertEqual(
            found["linked/.venv/lib/python3.11/site-packages/__editable__.legacy.pth"]["activity"], "possibly-active"
        )
        self.assertIn("linked/.venv/lib/python3.11/site-packages/legacy-0.1.dist-info/direct_url.json", found)
        self.assertNotIn("linked/.venv/lib/python3.11/site-packages/big/module.py", found)

    def test_symlinked_dependency_folder_target_is_checked(self) -> None:
        repo = self.repo("shared")
        (self.legacy / "node_modules").mkdir()
        os.symlink(self.legacy / "node_modules", repo / "node_modules")
        indirect = self.system / "alias"
        os.symlink(self.legacy, indirect)
        venv = self.repo("viaalias") / ".venv"
        os.symlink(indirect, venv)
        found = self.by_id(self.scan(), "repository-reference")
        self.assertIn("dependency link", found["shared/node_modules"]["evidence"])
        self.assertIn("viaalias/.venv", found)

    def test_links_inside_a_symlinked_dependency_folder_are_checked(self) -> None:
        shared = self.system / "shared"
        (shared / "nm").mkdir(parents=True)
        os.symlink(self.legacy, shared / "nm" / "dep")
        self.put(shared / "env" / "lib" / "python3.11" / "site-packages" / "x.pth", str(self.legacy) + "\n")
        repo = self.repo("hoisted")
        os.symlink(shared / "nm", repo / "node_modules")
        os.symlink(shared / "env", repo / ".venv")
        os.symlink(shared / "nm", self.repo("hoisted2") / "node_modules")
        report = self.scan()
        found = self.by_id(report, "repository-reference")
        self.assertIn("hoisted/node_modules/dep", found)
        self.assertIn("hoisted/.venv/lib/python3.11/site-packages/x.pth", found)
        self.assertNotIn("hoisted/node_modules", found)
        self.assertIn("hoisted2/node_modules/dep", found)

    def test_unrelated_ancestor_output_argument_is_not_stripped(self) -> None:
        strip = self.module._strip_scanner_invocation
        self.assertEqual(strip("tool --output ~/agent-engineers/x"), "tool --output ~/agent-engineers/x")
        self.assertNotIn("agent-engineers", strip("python3 scan_agent_engineers_deps.py --output inv/agent-engineers-d.json"))

    def test_symlink_to_folder_above_a_scanned_root_is_partial(self) -> None:
        os.symlink(self.home, self.repo("loop") / "home-link")
        report = self.scan()
        self.assertEqual(self.status(report, "repositories"), "partial")
        self.assertIn(
            {"path": "~/Documents/GitHub/loop/home-link", "reason": "symlink to a folder above a scanned root"},
            self.record(report, "repositories")["skipped"],
        )

    def test_oversized_file_makes_source_partial(self) -> None:
        self.put(self.repo("big") / "blob.txt", "x" * 64)
        with mock.patch.object(self.module, "MAX_FILE_BYTES", 10):
            report = self.scan()
        self.assertEqual(self.status(report, "repositories"), "partial")
        self.assertIn(
            {"path": "~/Documents/GitHub/big/blob.txt", "reason": "over size limit"},
            self.record(report, "repositories")["skipped"],
        )
        self.assertFalse(report["coverage_complete"])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can read mode 000 files")
    def test_unreadable_file_and_folder_make_source_partial(self) -> None:
        locked = self.put(self.repo("locked") / "secret.txt", "agent-engineers", 0)
        self.addCleanup(locked.chmod, 0o600)
        folder = self.repo("locked") / "closed"
        folder.mkdir()
        folder.chmod(0)
        self.addCleanup(folder.chmod, 0o700)
        report = self.scan()
        skipped = self.record(report, "repositories")["skipped"]
        self.assertEqual(self.status(report, "repositories"), "partial")
        self.assertIn({"path": "~/Documents/GitHub/locked/secret.txt", "reason": "unreadable"}, skipped)
        self.assertIn({"path": "~/Documents/GitHub/locked/closed", "reason": "unreadable folder"}, skipped)

    def test_match_across_chunk_boundary_is_found(self) -> None:
        self.put(self.repo("chunks") / "long.txt", "x" * 13 + "agent-engineers" + "y" * 20)
        with mock.patch.object(self.module, "CHUNK_BYTES", 16):
            found = self.by_id(self.scan(), "repository-reference")
        self.assertIn("chunks/long.txt", found)

    def test_symlink_target_text_is_reported_and_external_folder_is_scanned_once(self) -> None:
        repo = self.repo("links")
        os.symlink("/nowhere/agent-engineers/bin", repo / "legacy-link")
        outside = self.system / "shared-skills"
        self.put(outside / "SKILL.md", "Use agent-engineers.\n")
        os.symlink(outside, repo / "skills")
        os.symlink(outside, self.repo("links2") / "skills")
        os.symlink(self.legacy, repo / "into-legacy")
        report = self.scan()
        found = self.by_id(report, "repository-reference")
        self.assertIn("symlink target", found["links/legacy-link"]["evidence"])
        self.assertIn("links/into-legacy", found)
        skill_hits = [name for name in found if name.endswith("SKILL.md")]
        self.assertEqual(skill_hits, ["links/skills/SKILL.md"])
        self.assertEqual(self.status(report, "repositories"), "scanned")

    def test_symlinked_external_file_is_read(self) -> None:
        target = self.put(self.system / "outside.sh", "agent-engineers\n")
        os.symlink(target, self.repo("filelink") / "run.sh")
        found = self.by_id(self.scan(), "repository-reference")
        self.assertIn("symlinked file", found["filelink/run.sh"]["evidence"])

    def test_symlinked_repository_root_is_walked(self) -> None:
        real = self.system / "real-repo"
        self.put(real / "main.py", "import agent_engineers\n")
        os.symlink(real, self.github / "aliased")
        found = self.by_id(self.scan(), "repository-reference")
        self.assertEqual(found["aliased/main.py"]["activity"], "active")

    def test_broken_symlinked_repository_root_is_partial(self) -> None:
        os.symlink(self.system / "gone", self.github / "dangling")
        report = self.scan()
        self.assertEqual(self.status(report, "repositories"), "partial")

    def test_top_level_file_in_github_folder_is_scanned(self) -> None:
        self.put(self.github / "notes.patch", "agent-engineers\n")
        self.assertIn("notes.patch", self.by_id(self.scan(), "repository-reference"))

    def test_missing_github_folder_is_unavailable(self) -> None:
        report = self.scan(home=self.tmp / "emptyhome")
        self.assertEqual(self.status(report, "repositories"), "not scanned (unavailable)")
        self.assertEqual(self.status(report, "orchestrator-checkout"), "not scanned (unavailable)")


class OrchestratorTests(FileScanTestCase):
    def test_missing_orchestrator_is_incomplete_and_clean_one_is_scanned(self) -> None:
        self.assertEqual(self.status(self.scan(), "orchestrator-checkout"), "scanned")
        orchestrator = self.github / "openclaw-ecc-orchestrator"
        for child in orchestrator.iterdir():
            child.unlink()
        orchestrator.rmdir()
        report = self.scan()
        self.assertEqual(self.status(report, "orchestrator-checkout"), "not scanned (unavailable)")
        self.assertIn("checkout not found", self.record(report, "orchestrator-checkout")["notes"])
        self.assertFalse(report["coverage_complete"])

    def test_orchestrator_with_skipped_file_is_partial(self) -> None:
        self.put(self.github / "openclaw-ecc-orchestrator" / "big.txt", "x" * 64)
        with mock.patch.object(self.module, "MAX_FILE_BYTES", 32):
            report = self.scan()
        self.assertEqual(self.status(report, "orchestrator-checkout"), "partial")

    def test_orchestrator_references_are_reported(self) -> None:
        self.put(self.github / "openclaw-ecc-orchestrator" / "route.py", "LEGACY = 'agent-engineers'\n")
        found = self.by_id(self.scan(), "repository-reference")
        self.assertEqual(found["openclaw-ecc-orchestrator/route.py"]["activity"], "active")


class OpenClawTests(FileScanTestCase):
    def test_hook_instruction_transcript_and_config_classification(self) -> None:
        self.put(self.openclaw / "hooks" / "notify" / "handler.md", "agent-engineers\n")
        self.put(self.openclaw / "workspace" / "AGENTS.md", "Ask agent-engineers.\n")
        self.put(self.openclaw / "workspace" / "memory" / "notes.md", "agent-engineers once\n")
        self.put(self.openclaw / "agents" / "main" / "sessions" / "a.jsonl", '{"t": "agent-engineers"}\n')
        self.put(self.openclaw / "openclaw.json", '{"x": "agent-engineers"}')
        self.put(self.openclaw / "bin" / "tool", "agent-engineers", 0o755)
        self.put(self.openclaw / "skills" / "x" / "notes.txt", "agent-engineers")
        report = self.scan()
        hooks = self.by_id(report, "openclaw-hook")
        config = self.by_id(report, "openclaw-config")
        self.assertEqual(hooks["~/.openclaw/hooks/notify/handler.md"]["activity"], "possibly-active")
        self.assertEqual(config["~/.openclaw/workspace/AGENTS.md"]["activity"], "possibly-active")
        self.assertEqual(config["~/.openclaw/workspace/memory/notes.md"]["activity"], "reference")
        self.assertEqual(config["~/.openclaw/agents/main/sessions/a.jsonl"]["activity"], "reference")
        self.assertEqual(config["~/.openclaw/openclaw.json"]["activity"], "possibly-active")
        self.assertEqual(config["~/.openclaw/bin/tool"]["activity"], "possibly-active")
        self.assertEqual(config["~/.openclaw/skills/x/notes.txt"]["activity"], "possibly-active")
        self.assertIn("backup", config["~/.openclaw/openclaw.json"]["checkpoint"])
        self.assert_clean_file(report)

    def test_logs_tmp_and_backups_are_excluded(self) -> None:
        for relative in ("logs/a.log", "tmp/b.txt", "agents/backups/c.json"):
            self.put(self.openclaw / relative, "agent-engineers")
        report = self.scan()
        self.assertEqual(self.consumers(report, "openclaw-config"), [])
        paths = {entry["path"] for entry in report["excluded"]}
        self.assertTrue({"~/.openclaw/logs", "~/.openclaw/tmp", "~/.openclaw/agents/backups"} <= paths)

    def test_missing_openclaw_folder_is_unavailable(self) -> None:
        (self.openclaw / "openclaw.json").unlink()
        self.openclaw.rmdir()
        self.assertEqual(self.status(self.scan(), "openclaw-files"), "not scanned (unavailable)")

    def test_cron_jobs_map_enabled_state(self) -> None:
        jobs = [
            {"id": "a1", "name": "nightly", "enabled": True, "payload": {"message": "run agent-engineers sync"}},
            {"id": "b2", "name": "old", "enabled": False, "payload": {"message": "agent_engineers"}},
            {"id": "c3", "payload": {"message": "agent-engineers"}},
            {"id": "d4", "enabled": True, "payload": {"message": "unrelated"}},
        ]
        self.answers[CRON] = ok(json.dumps({"jobs": jobs}))
        report = self.scan()
        found = self.by_id(report, "openclaw-cron-job")
        self.assertEqual(found["job a1 nightly"]["activity"], "active")
        self.assertEqual(found["job a1 nightly"]["proposed_action"], "disable")
        self.assertEqual(found["job b2 old"]["activity"], "inactive")
        self.assertEqual(found["job c3"]["activity"], "possibly-active")
        self.assertEqual(len(found), 3)
        self.assertNotIn("sync", json.dumps(report["consumers"]))

    def test_cron_total_larger_than_returned_jobs_is_partial(self) -> None:
        self.answers[CRON] = ok(json.dumps({"jobs": [{"id": "a", "enabled": True}], "total": 5, "limit": 1}))
        report = self.scan()
        self.assertEqual(self.status(report, "openclaw-cron"), "partial")
        self.assertFalse(report["coverage_complete"])

    def test_malformed_cron_payload_or_missing_openclaw_is_unavailable(self) -> None:
        for answer in (ok("[]"), ok("not json"), ok(json.dumps({"jobs": [1]})), fail("gateway down")):
            self.answers[CRON] = answer
            self.assertEqual(self.status(self.scan(), "openclaw-cron"), "not scanned (unavailable)")
        self.answers[CRON] = ok(json.dumps({"jobs": []}))
        self.tools.discard("openclaw")
        report = self.scan()
        self.assertEqual(self.status(report, "openclaw-cron"), "not scanned (unavailable)")
        self.assertFalse(any(call[0] == "openclaw" for call in self.fake.calls))


if __name__ == "__main__":
    unittest.main()
