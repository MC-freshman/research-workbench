import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import isolation, runner  # noqa: E402
from app.contracts import ContractSet  # noqa: E402

NO_ISOLATION = {
    "probedAt": "2026-12-04T00:00:00Z",
    "host": "test",
    "docker": {"present": False, "usable": False, "serverVersion": None},
    "windowsSandbox": {"present": False},
    "wsl": {"present": False, "distros": [], "distro": None, "rootUnshare": False},
    "availableTier": None,
}


class ProbeTests(unittest.TestCase):
    def tearDown(self):
        isolation._PROBE_CACHE.clear()

    def test_probe_shape_without_backends(self):
        with mock.patch.object(isolation, "_wsl_distros", return_value=[]), \
                mock.patch.object(isolation, "_docker_status",
                                  return_value={"present": False, "usable": False,
                                                "serverVersion": None}), \
                mock.patch.object(isolation, "_windows_sandbox_present", return_value=False):
            value = isolation.probe(force=True)
        self.assertIsNone(value["availableTier"])
        self.assertIn("docker", value)
        self.assertIn("wsl", value)
        self.assertIn("windowsSandbox", value)

    def test_probe_selects_wsl_when_root_unshare_works(self):
        with mock.patch.object(isolation, "_wsl_distros", return_value=["Ubuntu2204"]), \
                mock.patch.object(isolation, "_docker_status",
                                  return_value={"present": False, "usable": False,
                                                "serverVersion": None}), \
                mock.patch.object(isolation, "_windows_sandbox_present", return_value=False), \
                mock.patch.object(isolation, "_run_capture", return_value=(0, b"", b"")):
            value = isolation.probe(force=True)
        self.assertEqual(value["availableTier"], isolation.TIER_WSL)
        self.assertEqual(value["wsl"]["distro"], "Ubuntu2204")


class FailClosedTests(unittest.TestCase):
    def test_no_isolation_without_consent_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            script = project / "exp.py"
            script.write_text("print('ok')\n", encoding="utf-8")
            with mock.patch.object(isolation, "probe", return_value=NO_ISOLATION):
                with self.assertRaises(isolation.IsolationUnavailable) as ctx:
                    runner.run_experiment(project, script, True, timeout=10)
            self.assertEqual(ctx.exception.code, "ISOLATION_UNAVAILABLE")
            experiments = project / "experiments"
            self.assertFalse(experiments.exists() and list(experiments.iterdir()),
                             "fail-closed 不得留下 run 目录")

    def test_explicit_wsl_refuses_when_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            script = project / "exp.py"
            script.write_text("print('ok')\n", encoding="utf-8")
            with mock.patch.object(isolation, "probe", return_value=NO_ISOLATION):
                with self.assertRaises(isolation.IsolationUnavailable):
                    runner.run_experiment(project, script, True, timeout=10,
                                          isolation="wsl", consent=True)

    def test_consent_runs_local_and_records_tier_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            script = project / "exp.py"
            script.write_text("print('ok')\n", encoding="utf-8")
            with mock.patch.object(isolation, "probe", return_value=NO_ISOLATION):
                result = runner.run_experiment(project, script, True, timeout=30,
                                               isolation="auto", consent=True)
            self.assertEqual(result["state"], "passed")
            self.assertEqual(result["isolationTier"], isolation.TIER_LOCAL)
            self.assertEqual(len(result["isolationEvidenceSha256"]), 64)
            self.assertEqual(result["isolationConsent"], isolation.CONSENT_LABEL)
            self.assertIn("not-a-security-boundary", result["sandbox"]["isolation"])
            evidence_path = Path(result["isolationEvidencePath"])
            self.assertTrue(evidence_path.is_file())
            evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
            self.assertEqual(evidence["tier"], isolation.TIER_LOCAL)
            self.assertEqual(evidence["network"], "host")
            self.assertEqual(evidence["consent"], isolation.CONSENT_LABEL)
            expected = hashlib.sha256(
                isolation._canonical(evidence).encode("utf-8")).hexdigest()
            self.assertEqual(result["isolationEvidenceSha256"], expected)

            payload = {
                "candidateId": "cnd-00000000",
                "design": {"baseline": "b", "treatment": "t", "metrics": ["m"],
                           "stoppingRule": "s"},
                "sandbox": result["sandbox"],
                "result": {"state": result["state"], "summary": result["summary"],
                           "isolationTier": result["isolationTier"],
                           "isolationEvidenceSha256": result["isolationEvidenceSha256"],
                           "isolationConsent": result["isolationConsent"]},
            }
            errors = ContractSet(ROOT / "contracts").validate("experiment", payload)
            self.assertEqual(errors, [])

    def test_unauthorized_has_no_isolation_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = runner.run_experiment(Path(tmp), Path(tmp) / "x.py", False)
            self.assertEqual(result["isolationTier"], isolation.TIER_NOT_RUN)
            self.assertIsNone(result["isolationEvidenceSha256"])


@unittest.skipUnless(os.environ.get("RESEARCH_TEST_WSL") == "1",
                     "设置 RESEARCH_TEST_WSL=1 才跑真实 WSL 隔离")
class WslIsolationTests(unittest.TestCase):
    def test_wsl_run_is_read_only_and_networkless(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "prj-wsl"
            project.mkdir()
            (project / "keep.txt").write_text("original\n", encoding="utf-8")
            script = project / "exp.py"
            script.write_text(
                "import os, pathlib\n"
                "pathlib.Path(os.environ['RESEARCH_METRICS_PATH']).write_text('ok')\n"
                "print('ran')\n", encoding="utf-8")
            out = project / "experiments" / "run-manual"
            out.mkdir(parents=True)
            metrics = out / "metrics.json"
            isolation._PROBE_CACHE.clear()
            isolation.probe(force=True)
            session = isolation.Session(project, out, isolation="wsl", timeout=60)
            try:
                session.prepare()
                self.assertEqual(session.tier, isolation.TIER_WSL)
                unit = session.run(script, 60,
                                   {"RESEARCH_METRICS_PATH": str(metrics)},
                                   out / "stdout.log", out / "stderr.log")
            finally:
                session.close()
            self.assertTrue(unit["selfCheckOk"], unit["evidence"])
            self.assertEqual(unit["exitCode"], 0)
            self.assertTrue(metrics.is_file())
            self.assertEqual(unit["evidence"]["selfCheck"]["project_mount"], "read-only")
            self.assertEqual(unit["evidence"]["selfCheck"]["net_interfaces"], "lo,")
            self.assertEqual(unit["evidence"]["selfCheck"]["net_probe"], "blocked")
            self.assertEqual((project / "keep.txt").read_text(encoding="utf-8"), "original\n")
            self.assertFalse((project / ".rsw-probe").exists())


if __name__ == "__main__":
    unittest.main()
