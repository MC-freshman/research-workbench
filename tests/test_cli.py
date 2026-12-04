import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_cli(*args, data_dir):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = [sys.executable, "-B", str(ROOT / "entry.py"), "--data-dir", str(data_dir)] + list(args)
    done = subprocess.run(command, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", env=env)
    return done


class CliTests(unittest.TestCase):
    def test_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = run_cli("health", data_dir=tmp)
            self.assertEqual(done.returncode, 0, done.stderr)
            payload = json.loads(done.stdout)
            self.assertEqual(payload["status"], "ok")
            self.assertEqual(payload["contractsLoaded"], 8)

    def test_init_put_get(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = run_cli("init-project", "--name", "CLI 项目", "--description", "smoke", data_dir=tmp)
            self.assertEqual(done.returncode, 0, done.stderr)
            project = json.loads(done.stdout)
            self.assertTrue(project["id"].startswith("prj-"))

            source = json.dumps({"kind": "code", "title": "repo", "retrievedAt": "2026-12-03T00:00:00Z"})
            done = run_cli("put", "--project", project["id"], "--type", "source", "--json", source, data_dir=tmp)
            self.assertEqual(done.returncode, 0, done.stderr)
            created = json.loads(done.stdout)

            done = run_cli("get", "--project", project["id"], "--type", "source",
                           "--id", created["id"], data_dir=tmp)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout)["payload"]["title"], "repo")

    def test_put_invalid_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = run_cli("init-project", "--name", "CLI 反例", data_dir=tmp)
            project = json.loads(done.stdout)
            done = run_cli("put", "--project", project["id"], "--type", "claim",
                           "--json", "{\"text\": \"缺 paperId\"}", data_dir=tmp)
            self.assertEqual(done.returncode, 2)
            payload = json.loads(done.stdout)
            self.assertEqual(payload["error"]["code"], "SCHEMA_INVALID")

    def test_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = run_cli("init-project", "--name", "CLI 导出", data_dir=tmp)
            project = json.loads(done.stdout)
            out = Path(tmp) / "bundle.json"
            done = run_cli("export", "--project", project["id"], "--out", str(out), data_dir=tmp)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(out.is_file())
            bundle = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(bundle["schema"], "research-bundle/v1")

    def test_run_experiment_requires_authorization_then_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = json.loads(run_cli("init-project", "--name", "CLI 实验", data_dir=tmp).stdout)
            experiment = json.dumps({
                "candidateId": "cnd-00000000",
                "design": {"baseline": "b", "treatment": "t", "metrics": ["m"],
                           "stoppingRule": "s"},
                "sandbox": {"isolation": "local-restricted-process(not-a-security-boundary)",
                            "permissions": "read-only", "authorizedBy": "none",
                            "authorizedAt": "2026-12-03T00:00:00Z"},
                "result": {"state": "not-run", "summary": "未授权"},
            })
            done = run_cli("put", "--project", project["id"], "--type", "experiment",
                           "--json", experiment, data_dir=tmp)
            self.assertEqual(done.returncode, 0, done.stdout)
            experiment_id = json.loads(done.stdout)["id"]
            script = Path(tmp) / project["id"] / "experiments" / "exp.py"
            script.parent.mkdir(parents=True)
            script.write_text("print('ok')\n", encoding="utf-8")

            denied = run_cli("run-experiment", "--project", project["id"],
                             "--experiment", experiment_id, "--script", str(script),
                             data_dir=tmp)
            self.assertEqual(denied.returncode, 2)
            self.assertEqual(json.loads(denied.stdout)["error"]["code"], "NEED_AUTHORIZATION")

            done = run_cli("run-experiment", "--project", project["id"],
                           "--experiment", experiment_id, "--script", str(script),
                           "--authorize", "--summary", "CLI 冒烟通过",
                           "--isolation", "local", "--consent-local", data_dir=tmp)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            payload = json.loads(done.stdout)
            self.assertEqual(payload["state"], "passed")
            self.assertEqual(len(payload["logsSha256"]), 64)

            done = run_cli("get", "--project", project["id"], "--type", "experiment",
                           "--id", experiment_id, data_dir=tmp)
            stored = json.loads(done.stdout)["payload"]
            self.assertEqual(stored["result"]["state"], "passed")
            self.assertEqual(stored["result"]["summary"], "CLI 冒烟通过")
            self.assertEqual(stored["sandbox"]["authorizedBy"], "user:cli")


if __name__ == "__main__":
    unittest.main()
