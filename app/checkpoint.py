"""阶段运行检查点：把可恢复的中间结果写到项目 runs/，供 --resume 续跑。"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_run_id(stage):
    return ("s1-" if stage == "stage1" else "s2-") + uuid.uuid4().hex[:8]


def runs_dir(store, project_id):
    path = store.project_dir(project_id) / "runs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_path(store, project_id, stage, run_id):
    return runs_dir(store, project_id) / ("%s-%s.json" % (stage, run_id))


def save(store, project_id, data):
    data = dict(data)
    data["projectId"] = project_id
    data["updatedAt"] = _now()
    data.setdefault("createdAt", data["updatedAt"])
    path = run_path(store, project_id, data["stage"], data["runId"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8", newline="\n")
    tmp.replace(path)
    return path


def load(store, project_id, run_id, stage=None):
    directory = runs_dir(store, project_id)
    if stage:
        path = run_path(store, project_id, stage, run_id)
        candidates = [path]
    else:
        candidates = sorted(directory.glob("*-%s.json" % run_id),
                            key=lambda item: item.stat().st_mtime, reverse=True)
    for path in candidates:
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("runId") == run_id:
                return data
    return None


def latest_incomplete(store, project_id, stage):
    directory = runs_dir(store, project_id)
    paths = sorted(directory.glob("%s-*.json" % stage),
                   key=lambda item: item.stat().st_mtime, reverse=True)
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("stage") == stage and not data.get("complete"):
            return data
    return None
