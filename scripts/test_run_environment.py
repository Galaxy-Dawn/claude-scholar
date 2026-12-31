"""Exercise run environment recording and comparison offline."""

import getpass
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "skills/results-analysis/scripts/run_environment.py"
GIT_STRIP_KEYS = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
}


def clean_env(extra=None):
    env = {k: v for k, v in os.environ.items() if k not in GIT_STRIP_KEYS}
    if extra:
        env.update(extra)
    return env


class RunEnvironmentTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp_base = Path(temporary.name).resolve()
        self.work = self.tmp_base / "workspace"
        self.work.mkdir()
        self.gitconfig = self.tmp_base / "gitconfig"
        self.gitconfig.write_text("[user]\n\tname = Test User\n\temail = test@example.com\n", encoding="utf-8")

    def invoke(self, args, cwd=None, expected=0, env=None):
        result = subprocess.run(
            [sys.executable, "-B", str(TOOL), *args],
            cwd=cwd or self.work,
            env=env if env is not None else clean_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def run_git_cmd(self, git_args, cwd):
        env = clean_env({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(self.gitconfig)})
        result = subprocess.run(
            ["git", *git_args],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def init_repo(self, name="repo"):
        repo = self.work / name
        repo.mkdir()
        self.run_git_cmd(["init"], repo)
        self.run_git_cmd(["symbolic-ref", "HEAD", "refs/heads/main"], repo)
        (repo / "train.py").write_text("print('v1')\n", encoding="utf-8")
        self.run_git_cmd(["add", "train.py"], repo)
        self.run_git_cmd(["commit", "-m", "initial"], repo)
        commit = self.run_git_cmd(["rev-parse", "HEAD"], repo)
        return repo, commit

    def test_record_non_git_directory(self):
        out = self.work / "env.json"
        self.invoke(["record", str(out)])
        data = json.loads(out.read_text(encoding="utf-8"))

        self.assertEqual(data["schema"], 1)
        self.assertIn("recorded_at", data)
        self.assertEqual(data["python"]["version"], ".".join(map(str, sys.version_info[:3])))
        self.assertTrue(data["python"]["implementation"])
        self.assertEqual(
            set(data["platform"]),
            {"system", "release", "machine"},
        )
        self.assertIsInstance(data["packages"], dict)
        self.assertTrue(data["packages"])
        self.assertEqual(list(data["packages"]), sorted(data["packages"]))
        self.assertNotIn("git", data)
        self.assertNotIn("env", data)
        self.assertNotIn("command", data)

    def test_record_git_clean_untracked_modified_and_detached(self):
        repo, first_commit = self.init_repo()
        clean_out = self.work / "clean.json"
        self.invoke(["record", str(clean_out)], cwd=repo)
        clean_data = json.loads(clean_out.read_text(encoding="utf-8"))
        self.assertEqual(clean_data["git"], {"commit": first_commit, "dirty": False, "branch": "main"})

        (repo / "scratch.txt").write_text("untracked\n", encoding="utf-8")
        untracked_out = self.work / "untracked.json"
        self.invoke(["record", str(untracked_out)], cwd=repo)
        untracked_data = json.loads(untracked_out.read_text(encoding="utf-8"))
        self.assertEqual(
            untracked_data["git"],
            {"commit": first_commit, "dirty": True, "branch": "main"},
        )

        (repo / "scratch.txt").unlink()
        (repo / "train.py").write_text("print('edited')\n", encoding="utf-8")
        modified_out = self.work / "modified.json"
        self.invoke(["record", str(modified_out)], cwd=repo)
        modified_data = json.loads(modified_out.read_text(encoding="utf-8"))
        self.assertEqual(
            modified_data["git"],
            {"commit": first_commit, "dirty": True, "branch": "main"},
        )

        self.run_git_cmd(["checkout", "--", "train.py"], repo)
        self.run_git_cmd(["checkout", "--detach", "HEAD"], repo)
        detached_out = self.work / "detached.json"
        self.invoke(["record", str(detached_out)], cwd=repo)
        detached_data = json.loads(detached_out.read_text(encoding="utf-8"))
        self.assertEqual(
            detached_data["git"],
            {"commit": first_commit, "dirty": False, "branch": None},
        )

    def test_refusal_to_overwrite_and_atomic_cleanup(self):
        out = self.work / "env.json"
        self.invoke(["record", str(out)])
        original = out.read_bytes()

        res = self.invoke(["record", str(out)], expected=2)
        self.assertTrue(res.stderr.strip())
        self.assertEqual(out.read_bytes(), original)
        self.assertEqual(list(self.work.glob("*.tmp")), [])

    @unittest.skipUnless(os.name == "posix", "Requires file size limits")
    def test_failed_write_leaves_no_partial_file_or_temp_file(self):
        import resource

        def limit_file_size():
            resource.setrlimit(resource.RLIMIT_FSIZE, (50, 50))

        out = self.work / "limited.json"
        result = subprocess.run(
            [sys.executable, "-B", str(TOOL), "record", str(out)],
            cwd=self.work,
            env=clean_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=15,
            preexec_fn=limit_file_size,
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertFalse(out.exists())
        self.assertEqual([p for p in self.work.iterdir() if p.name.startswith(".")], [])

        self.invoke(["record", str(out)])
        self.assertTrue(out.is_file())

    def test_env_allowlist_and_command(self):
        out = self.work / "allowlist.json"
        extra_env = {
            "RUN_ENV_ALLOWED": "cuda-0",
            "RUN_ENV_SECRET": "super-secret-token-999",
        }
        self.invoke(
            [
                "record",
                str(out),
                "--env",
                "RUN_ENV_ALLOWED",
                "RUN_ENV_MISSING",
                "--command",
                "python train.py --epochs 3",
            ],
            env=clean_env(extra_env),
        )
        raw = out.read_text(encoding="utf-8")
        data = json.loads(raw)
        self.assertEqual(
            data["env"],
            {"RUN_ENV_ALLOWED": "cuda-0", "RUN_ENV_MISSING": None},
        )
        self.assertEqual(data["command"], "python train.py --epochs 3")
        self.assertNotIn("RUN_ENV_SECRET", raw)
        self.assertNotIn("super-secret-token-999", raw)

        no_env_out = self.work / "no_env.json"
        self.invoke(["record", str(no_env_out)], env=clean_env(extra_env))
        no_env_raw = no_env_out.read_text(encoding="utf-8")
        self.assertNotIn("env", json.loads(no_env_raw))
        self.assertNotIn("RUN_ENV_ALLOWED", no_env_raw)
        self.assertNotIn("RUN_ENV_SECRET", no_env_raw)
        self.assertNotIn("super-secret-token-999", no_env_raw)

    def test_privacy_no_path_user_or_hostname(self):
        repo, _ = self.init_repo("private_repo")
        self.run_git_cmd(["remote", "add", "origin", "https://secret-remote.example/org/private.git"], repo)
        out = self.work / "privacy.json"
        sentinels = {
            "USER": "sentinel-user-value",
            "LOGNAME": "sentinel-logname-value",
            "HOME": str(self.tmp_base / "fake-home"),
            "HOSTNAME": "sentinel-host-value",
            "PWD": str(repo),
        }
        self.invoke(["record", str(out)], cwd=repo, env=clean_env(sentinels))
        raw = out.read_text(encoding="utf-8")

        self.assertNotIn(str(self.tmp_base), raw)
        self.assertNotIn(str(self.work), raw)
        self.assertNotIn(str(repo), raw)
        self.assertNotIn("secret-remote.example", raw)
        for value in sentinels.values():
            self.assertNotIn(value, raw)

        user = getpass.getuser()
        if user:
            self.assertNotIn(user, raw)
        try:
            login = os.getlogin()
        except OSError:
            login = None
        if login:
            self.assertNotIn(login, raw)

        host = socket.gethostname()
        if host:
            self.assertNotIn(host, raw)

    def test_diff_git_presence_and_duplicate_package_versions(self):
        old = self.work / "git_old.json"
        new = self.work / "git_new.json"
        self.invoke(["record", str(old)])
        base = json.loads(old.read_text(encoding="utf-8"))
        base["packages"] = {"demo": "1.0"}
        base["git"] = {"commit": "a" * 40, "dirty": False, "branch": "main"}
        old.write_text(json.dumps(base, indent=2) + "\n", encoding="utf-8")

        updated = json.loads(json.dumps(base))
        updated["packages"] = {"demo": ["1.0", "2.0"]}
        del updated["git"]
        new.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")

        human = self.invoke(["diff", str(old), str(new)], expected=1)
        self.assertIn("demo: 1.0 -> 1.0, 2.0", human.stdout)
        self.assertIn("not in a git work tree", human.stdout)

        structured = self.invoke(["diff", str(old), str(new), "--json"], expected=1)
        payload = json.loads(structured.stdout)
        self.assertEqual(payload["packages"]["changed"], {"demo": {"old": "1.0", "new": ["1.0", "2.0"]}})
        self.assertEqual(
            payload["git"],
            {"old": {"commit": "a" * 40, "dirty": False}, "new": None},
        )

    def test_invalid_env_and_command_flags_rejected(self):
        out = self.work / "bad_flags.json"
        self.invoke(["record", str(out), "--env", "BAD=NAME"], expected=2)
        self.invoke(["record", str(out), "--command", "   "], expected=2)
        self.assertFalse(out.exists())

    def test_pep503_normalization_and_duplicate_versions(self):
        site = self.tmp_base / "fake_site"
        site.mkdir()
        for folder, name, version in [
            ("Foo_Bar-1.0.dist-info", "Foo_Bar", "1.0"),
            ("foo.bar-2.0.dist-info", "foo.bar", "2.0"),
            ("foo-bar-2.0.dist-info", "FOO---BAR", "2.0"),
            ("My__Tool-0.3.dist-info", "My__Tool", "0.3"),
        ]:
            dist_dir = site / folder
            dist_dir.mkdir(exist_ok=True)
            (dist_dir / "METADATA").write_text(
                f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
                encoding="utf-8",
            )

        out = self.work / "pep503.json"
        existing_pp = os.environ.get("PYTHONPATH", "")
        pp = f"{site}{os.pathsep}{existing_pp}" if existing_pp else str(site)
        self.invoke(["record", str(out)], env=clean_env({"PYTHONPATH": pp}))
        pkgs = json.loads(out.read_text(encoding="utf-8"))["packages"]
        self.assertEqual(pkgs["foo-bar"], ["1.0", "2.0"])
        self.assertEqual(pkgs["my-tool"], "0.3")
        self.assertEqual(list(pkgs), sorted(pkgs))

    def test_diff_identical_ignores_recorded_at_command_and_branch(self):
        old = self.work / "old.json"
        new = self.work / "new.json"
        self.invoke(["record", str(old), "--env", "RUN_ENV_FLAG", "--command", "python a.py"], env=clean_env({"RUN_ENV_FLAG": "1"}))

        data = json.loads(old.read_text(encoding="utf-8"))
        data["recorded_at"] = "2026-12-01T00:00:00+00:00"
        data["command"] = "python b.py --seed 2"
        data["git"] = {"commit": "a" * 40, "dirty": False, "branch": "branch-old"}
        old.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

        data["recorded_at"] = "2026-12-31T12:34:56Z"
        data["command"] = "python c.py --seed 3"
        data["git"]["branch"] = "branch-new"
        new.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

        human = self.invoke(["diff", str(old), str(new)], expected=0)
        self.assertIn("identical", human.stdout.lower())

        structured = self.invoke(["diff", str(old), str(new), "--json"], expected=0)
        payload = json.loads(structured.stdout)
        self.assertTrue(payload["identical"])
        self.assertIsNone(payload["git"])
        self.assertEqual(payload["packages"], {"added": {}, "removed": {}, "changed": {}})
        self.assertEqual(payload["env"], {"added": {}, "removed": {}, "changed": {}})

    def test_diff_reports_package_git_python_platform_and_env_changes(self):
        old = self.work / "old.json"
        new = self.work / "new.json"
        self.invoke(["record", str(old), "--env", "CUDA_VISIBLE_DEVICES", "OLD_ONLY"], env=clean_env({"CUDA_VISIBLE_DEVICES": "0", "OLD_ONLY": "yes"}))
        base = json.loads(old.read_text(encoding="utf-8"))
        base["packages"] = {"numpy": "1.26.4", "oldpkg": "0.1.0", "unchanged": "1.0.0"}
        base["git"] = {"commit": "1" * 40, "dirty": False, "branch": "main"}
        old.write_text(json.dumps(base, indent=2) + "\n", encoding="utf-8")

        updated = json.loads(json.dumps(base))
        updated["recorded_at"] = "2026-12-31T23:59:59+00:00"
        updated["python"]["version"] = "3.12.7"
        updated["platform"]["machine"] = "arm64"
        updated["packages"] = {"numpy": "2.0.0", "addedpkg": "3.1.0", "unchanged": "1.0.0"}
        updated["git"] = {"commit": "2" * 40, "dirty": True, "branch": "rerun"}
        updated["env"] = {"CUDA_VISIBLE_DEVICES": "1", "NEW_ONLY": "enabled"}
        new.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")

        human = self.invoke(["diff", str(old), str(new)], expected=1)
        for expected_token in [
            "3.10" if sys.version_info[:2] == (3, 10) else base["python"]["version"],
            "3.12.7",
            "arm64",
            "1" * 40,
            "2" * 40,
            "dirty: false -> true",
            "addedpkg==3.1.0",
            "oldpkg==0.1.0",
            "numpy: 1.26.4 -> 2.0.0",
            "CUDA_VISIBLE_DEVICES: 0 -> 1",
            "OLD_ONLY",
            "NEW_ONLY",
        ]:
            self.assertIn(expected_token, human.stdout)
        self.assertNotIn("unchanged", human.stdout)

        structured = self.invoke(["diff", str(old), str(new), "--json"], expected=1)
        payload = json.loads(structured.stdout)
        self.assertFalse(payload["identical"])
        self.assertEqual(payload["python"], {"version": {"old": base["python"]["version"], "new": "3.12.7"}})
        self.assertEqual(
            payload["platform"],
            {"machine": {"old": base["platform"]["machine"], "new": "arm64"}},
        )
        self.assertEqual(
            payload["git"],
            {
                "old": {"commit": "1" * 40, "dirty": False},
                "new": {"commit": "2" * 40, "dirty": True},
            },
        )
        self.assertEqual(payload["packages"]["added"], {"addedpkg": "3.1.0"})
        self.assertEqual(payload["packages"]["removed"], {"oldpkg": "0.1.0"})
        self.assertEqual(payload["packages"]["changed"], {"numpy": {"old": "1.26.4", "new": "2.0.0"}})
        self.assertEqual(payload["env"]["added"], {"NEW_ONLY": "enabled"})
        self.assertEqual(payload["env"]["removed"], {"OLD_ONLY": "yes"})
        self.assertEqual(payload["env"]["changed"], {"CUDA_VISIBLE_DEVICES": {"old": "0", "new": "1"}})

    def test_diff_real_git_commit_change(self):
        repo, first_commit = self.init_repo("commit_diff_repo")
        old = self.work / "commit_old.json"
        self.invoke(["record", str(old)], cwd=repo)

        (repo / "train.py").write_text("print('v2')\n", encoding="utf-8")
        self.run_git_cmd(["add", "train.py"], repo)
        self.run_git_cmd(["commit", "-m", "second"], repo)
        second_commit = self.run_git_cmd(["rev-parse", "HEAD"], repo)
        self.assertNotEqual(first_commit, second_commit)

        new = self.work / "commit_new.json"
        self.invoke(["record", str(new)], cwd=repo)

        res = self.invoke(["diff", str(old), str(new), "--json"], expected=1)
        payload = json.loads(res.stdout)
        self.assertEqual(
            payload["git"],
            {
                "old": {"commit": first_commit, "dirty": False},
                "new": {"commit": second_commit, "dirty": False},
            },
        )

    def test_diff_invalid_json_and_missing_files_exit_2(self):
        valid = self.work / "valid.json"
        self.invoke(["record", str(valid)])

        missing = self.work / "does_not_exist.json"
        self.invoke(["diff", str(missing), str(valid)], expected=2)
        self.invoke(["diff", str(valid), str(missing)], expected=2)
        self.invoke(["diff", str(self.work), str(valid)], expected=2)

        broken = self.work / "broken.json"
        for bad_text in [
            "{not json",
            "[]",
            '{"schema": 1, "schema": 1}',
            json.dumps({"schema": 1, "recorded_at": "not-a-date", "python": {}, "platform": {}, "packages": {}}),
            json.dumps({
                "schema": 1,
                "recorded_at": "2026-12-31T00:00:00+00:00",
                "python": {"version": "3.10.12", "implementation": "CPython"},
                "platform": {"system": "Linux", "release": "6.0", "machine": "x86_64"},
                "packages": {"empty_list": []},
            }),
        ]:
            with self.subTest(bad_text=bad_text[:40]):
                broken.write_text(bad_text, encoding="utf-8")
                self.invoke(["diff", str(valid), str(broken)], expected=2)
                self.invoke(["diff", str(broken), str(valid)], expected=2)

    def test_diff_schema_mismatch_exits_2(self):
        valid = self.work / "valid.json"
        self.invoke(["record", str(valid)])
        base = json.loads(valid.read_text(encoding="utf-8"))

        mismatch = self.work / "mismatch.json"
        for bad_schema in [2, 0, "1", True, None]:
            with self.subTest(bad_schema=bad_schema):
                item = dict(base, schema=bad_schema)
                mismatch.write_text(json.dumps(item) + "\n", encoding="utf-8")
                res = self.invoke(["diff", str(valid), str(mismatch)], expected=2)
                self.assertTrue(res.stderr.strip())

        missing_schema = dict(base)
        del missing_schema["schema"]
        mismatch.write_text(json.dumps(missing_schema) + "\n", encoding="utf-8")
        self.invoke(["diff", str(valid), str(mismatch)], expected=2)

    def test_record_without_git_on_path(self):
        repo, _ = self.init_repo("no_git_path_repo")
        empty_bin = self.tmp_base / "empty_bin"
        empty_bin.mkdir()
        out = self.work / "no_git.json"

        env = clean_env({"PATH": str(empty_bin)})
        self.invoke(["record", str(out)], cwd=repo, env=env)
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], 1)
        self.assertTrue(data["packages"])
        self.assertNotIn("git", data)


if __name__ == "__main__":
    unittest.main()
