"""Regression tests for task Dockerfile hygiene and digest pinning (Issue #31)."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FROM_RE = re.compile(r"^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)", re.IGNORECASE)
STAGE_AS_RE = re.compile(r"\s+AS\s+(\S+)\s*$", re.IGNORECASE)


class TaskDockerfileTests(unittest.TestCase):
    def test_reference_dockerfiles_have_single_healthcheck_and_cmd(self) -> None:
        ref_files = sorted(REPO_ROOT.glob("tasks/*/environment/reference/Dockerfile"))
        self.assertEqual(len(ref_files), 70)
        offenders: list[str] = []
        for dockerfile in ref_files:
            lines = dockerfile.read_text(encoding="utf-8").splitlines()
            healthchecks = [line for line in lines if line.startswith("HEALTHCHECK ")]
            cmds = [line for line in lines if line.startswith("CMD ")]
            if len(healthchecks) != 1 or len(cmds) != 1:
                rel = dockerfile.relative_to(REPO_ROOT).as_posix()
                offenders.append(
                    f"{rel} (HEALTHCHECK={len(healthchecks)}, CMD={len(cmds)})"
                )
        self.assertEqual(offenders, [])

    def test_unused_oracle_runtime_dockerfiles_are_absent(self) -> None:
        leftover = sorted(
            path.relative_to(REPO_ROOT).as_posix()
            for path in REPO_ROOT.glob("tasks/*/tests/oracle-runtime/Dockerfile")
        )
        self.assertEqual(leftover, [])

    def test_all_task_dockerfiles_pin_external_from_images_by_digest(self) -> None:
        unpinned: list[str] = []
        for dockerfile in sorted(REPO_ROOT.glob("tasks/**/Dockerfile")):
            stages: set[str] = set()
            for lineno, line in enumerate(
                dockerfile.read_text(encoding="utf-8").splitlines(), start=1
            ):
                match = FROM_RE.match(line)
                if not match:
                    continue
                image = match.group(1)
                stage_match = STAGE_AS_RE.search(line)
                if (
                    image not in stages
                    and image != "scratch"
                    and "@sha256:" not in image
                ):
                    rel = dockerfile.relative_to(REPO_ROOT).as_posix()
                    unpinned.append(f"{rel}:{lineno}: {line.strip()}")
                if stage_match:
                    stages.add(stage_match.group(1))
        self.assertEqual(unpinned, [])
