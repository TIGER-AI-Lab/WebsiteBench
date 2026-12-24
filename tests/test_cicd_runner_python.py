"""Regression tests for CI runner Python interpreter resolution (Issue #32)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _write_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


class CicdRunnerPythonTests(unittest.TestCase):
    def test_no_fixture_shell_script_probes_parent_venv(self) -> None:
        offenders: list[str] = []
        for script in sorted(REPO_ROOT.glob("tasks/*/tests/fixtures/**/*.sh")):
            text = script.read_text(encoding="utf-8")
            if ".venv" in text or "../" in text:
                offenders.append(script.relative_to(REPO_ROOT).as_posix())
        self.assertEqual(offenders, [])

    def test_all_cicd_runner_scripts_are_executable_and_valid_sh(self) -> None:
        scripts = sorted(REPO_ROOT.glob("tasks/*/tests/fixtures/**/cicd/*.sh"))
        self.assertGreater(len(scripts), 0)
        for script in scripts:
            rel = script.relative_to(REPO_ROOT).as_posix()
            self.assertTrue(os.access(script, os.X_OK), f"not executable: {rel}")
            result = subprocess.run(
                ["sh", "-n", str(script)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                result.returncode, 0, f"sh -n failed for {rel}: {result.stderr}"
            )

    def test_runners_ignore_parent_venv_and_use_path_python3(self) -> None:
        cases = [
            (
                "tasks/1password-web/tests/fixtures/cicd/run-check.sh",
                ["-m", "websitebench.harbor.trusted_check", "--site", "1password"],
            ),
            (
                "tasks/etsy/tests/fixtures/v2/cicd/run-check.sh",
                ["-m", "websitebench.harbor.trusted_check", "--site", "etsy"],
            ),
            (
                "tasks/blinkist/tests/fixtures/cicd/run-payment-check.sh",
                None,
            ),
            (
                "tasks/leetcode/tests/fixtures/cicd/run-catalog.sh",
                ["-m", "websitebench.harbor.leetcode_catalog", "--site", "leetcode"],
            ),
        ]
        for rel_script, expected_args in cases:
            with self.subTest(script=rel_script), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                copied = root / "repo" / rel_script
                copied.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO_ROOT / rel_script, copied)

                _write_executable(
                    root / ".venv/bin/python",
                    "#!/bin/sh\necho DECOY_PARENT_VENV\nexit 99\n",
                )
                bin_dir = root / "bin"
                _write_executable(
                    bin_dir / "python3",
                    '#!/bin/sh\nprintf "STUB_PY3\\n"\nfor arg in "$@"; do printf "%s\\n" "$arg"; done\n',
                )
                # Ensure dirname is available alongside stub python3 without leaking system python3.
                dirname_bin = shutil.which("dirname")
                if dirname_bin is not None:
                    (bin_dir / "dirname").symlink_to(dirname_bin)

                env = {"PATH": str(bin_dir)}
                pass_args = (
                    ["--site", expected_args[-1]]
                    if expected_args is not None
                    else ["--site", "blinkist"]
                )
                result = subprocess.run(
                    ["/bin/sh", str(copied), *pass_args],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                lines = result.stdout.splitlines()
                self.assertEqual(lines[0], "STUB_PY3")
                if expected_args is not None:
                    self.assertEqual(lines[1:], expected_args)
                else:
                    self.assertEqual(
                        lines[1:],
                        [
                            str(copied.parent / "blinkist-payment-check.py"),
                            "--site",
                            "blinkist",
                        ],
                    )

    def test_runner_falls_back_to_python_when_python3_absent(self) -> None:
        rel_script = "tasks/1password-web/tests/fixtures/cicd/run-check.sh"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copied = root / "repo" / rel_script
            copied.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / rel_script, copied)

            _write_executable(
                root / ".venv/bin/python",
                "#!/bin/sh\necho DECOY_PARENT_VENV\nexit 99\n",
            )
            bin_dir = root / "bin"
            _write_executable(
                bin_dir / "python",
                '#!/bin/sh\nprintf "STUB_PY\\n"\nfor arg in "$@"; do printf "%s\\n" "$arg"; done\n',
            )
            dirname_bin = shutil.which("dirname")
            if dirname_bin is not None:
                (bin_dir / "dirname").symlink_to(dirname_bin)

            result = subprocess.run(
                ["/bin/sh", str(copied), "--flag", "ok"],
                env={"PATH": str(bin_dir)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(
                result.stdout.splitlines(),
                ["STUB_PY", "-m", "websitebench.harbor.trusted_check", "--flag", "ok"],
            )
