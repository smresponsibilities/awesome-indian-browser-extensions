"""Execute the committed read-only workflow shell against disposable local Git remotes."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import test_trusted_git as fixture_module
import validate as v


class TrustedWorkflowTests(unittest.TestCase):
    def test_exact_workflow_command_and_failure_paths(self):
        source = v.ROOT / ".github/workflows/trusted-contributor.yml"
        lines = source.read_text(encoding="utf-8").splitlines()
        start = lines.index("        run: |") + 1
        end = next((i for i in range(start, len(lines)) if lines[i].strip() and not lines[i].startswith("          ")), len(lines))
        command = "\n".join(line[10:] for line in lines[start:end] if line.strip()) + "\n"
        self.assertIn("pull-requests: write", "\n".join(lines[end:]))
        self.assertNotIn("pull-requests: write", "\n".join(lines[:end]))
        self.assertNotIn("GITHUB_TOKEN:", "\n".join(lines[:end]))
        self.assertNotIn("git fetch", "\n".join(lines[end:]))
        fixture = fixture_module.TrustedGitTests("test_clean_append")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for name in ("validate.py", "generate.py", "trusted_submission.py"):
            shutil.copyfile(v.ROOT / "scripts" / name, fixture.repo / "scripts" / name)
        base = fixture.commit("trusted code")
        fixture.git("switch", "-qc", "contribution")
        fixture.save_catalog([fixture.fixture(0), fixture.fixture(1)])
        head = fixture.commit("valid contribution")
        fixture.git("switch", "main")
        fixture.git("merge", "--no-ff", "-m", "fixture merge candidate", "contribution")
        merge = fixture.git("rev-parse", "HEAD").stdout.strip()
        fixture.git("update-ref", "refs/pull/1/merge", merge)
        fixture.git("reset", "--hard", base)
        with tempfile.TemporaryDirectory() as td:
            clone = Path(td) / "checkout"
            r = subprocess.run(["git", "clone", "-q", "--depth=1", fixture.repo.as_uri(), str(clone)],
                               env=fixture.env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            output = Path(td) / "review-output"
            def run(number="1", expected_base=base, expected_head=head):
                output.write_text("", encoding="utf-8")
                env = dict(fixture.env, PR_NUMBER=number, BASE_SHA=expected_base, HEAD_SHA=expected_head, GITHUB_OUTPUT=str(output))
                return subprocess.run(["bash", "-c", command], cwd=clone, env=env,
                                      capture_output=True, text=True, timeout=30)
            good = run()
            self.assertEqual(good.returncode, 0, good.stderr + good.stdout)
            self.assertIn('"additions": 1', good.stdout)
            self.assertEqual(output.read_text().splitlines(), ["status=catalog-validated", "code="])
            for label, result in (
                ("missing merge ref", run(number="999")),
                ("malformed PR number", run(number="1; false")),
                ("stale head SHA", run(expected_head=base)),
                ("wrong base SHA", run(expected_base=head)),
            ):
                with self.subTest(label=label):
                    self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertEqual(run().returncode, 0)
            # Simulate remote candidate changing after the event to include an
            # untrusted script; actual merge-ref parents no longer match old event.
            fixture.git("switch", "contribution")
            fixture.write("scripts/validate.py", "raise RuntimeError('CANDIDATE_EXECUTED')\n")
            bad_head = fixture.commit("malicious contribution")
            fixture.git("switch", "main")
            fixture.git("merge", "--no-ff", "-m", "malicious merge candidate", "contribution")
            bad_merge = fixture.git("rev-parse", "HEAD").stdout.strip()
            fixture.git("update-ref", "refs/pull/1/merge", bad_merge)
            fixture.git("reset", "--hard", base)
            stale = run()
            self.assertNotEqual(stale.returncode, 0)
            bad = run(expected_head=bad_head)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("cannot modify infrastructure", bad.stderr + bad.stdout)
            self.assertEqual(output.read_text().splitlines(), ["status=rejected", "code=TRUST004"])
            self.assertNotIn("CANDIDATE_EXECUTED", bad.stderr + bad.stdout)
            current = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            self.assertEqual(current, base)
            self.assertEqual((clone / "scripts/validate.py").read_bytes(),
                             (v.ROOT / "scripts/validate.py").read_bytes())
            self.assertEqual(json.loads((clone / "data/entries.json").read_text()), [fixture.fixture(0)])
            print("TRUSTED_WORKFLOW: exact shell, good merge, missing ref, malformed input, stale head, wrong base, updated ref, malicious code rejected; checkout untouched")


if __name__ == "__main__":
    unittest.main()
