"""项目存储：每项目一个目录（project.json + db.sqlite），实体 JSON 文档 + 审计。

只做存储与完整性，不做业务判断；契约校验由调用方（API/CLI）先行完成。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ID_RE = re.compile(r"^prj-[0-9a-f]{8}$")
ENTITY_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{2,63}$")
REPORT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.(md|json)$")

ID_PREFIX = {
    "source": "src",
    "paper": "pap",
    "claim": "clm",
    "evidence_span": "spn",
    "gap": "gap",
    "candidate": "cnd",
    "experiment": "exp",
    "decision": "dec",
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS entities (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  payload TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(type);
CREATE TABLE IF NOT EXISTS audit (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  action TEXT NOT NULL,
  detail TEXT NOT NULL
);
"""


class StoreError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def payload_hash(payload):
    return hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()


class ProjectStore:
    def __init__(self, root, contracts):
        self.root = Path(root)
        self.contracts = contracts
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------- 项目 ----------
    def _project_dir(self, project_id):
        if not isinstance(project_id, str) or not PROJECT_ID_RE.match(project_id):
            raise StoreError("NOT_FOUND", "invalid project id: %r" % (project_id,))
        directory = (self.root / project_id).resolve()
        if directory.parent != self.root.resolve():
            raise StoreError("NOT_FOUND", "project escapes data root")
        if not directory.is_dir():
            raise StoreError("NOT_FOUND", "project not found: " + project_id)
        return directory

    def _connect(self, directory):
        connection = sqlite3.connect(str(directory / "db.sqlite"), timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def create_project(self, name, domain="security-agent", description=""):
        name = (name or "").strip()
        if not name:
            raise StoreError("INVALID_PROJECT", "name is required")
        if len(name) > 200:
            raise StoreError("INVALID_PROJECT", "name too long")
        if len(description or "") > 2000:
            raise StoreError("INVALID_PROJECT", "description too long")
        project_id = "prj-" + uuid.uuid4().hex[:8]
        directory = self.root / project_id
        directory.mkdir(parents=True, exist_ok=False)
        stamp = utc_now()
        meta = {
            "schema": "research-project/v1",
            "id": project_id,
            "name": name,
            "domain": (domain or "security-agent").strip(),
            "description": (description or "").strip(),
            "contractsVersion": "1.0.0",
            "createdAt": stamp,
            "updatedAt": stamp,
        }
        (directory / "project.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        connection = self._connect(directory)
        try:
            with connection:
                connection.executescript(SCHEMA_SQL)
                self._audit(connection, "project.create", {"name": name, "domain": meta["domain"]})
        finally:
            connection.close()
        return meta

    def list_projects(self):
        rows = []
        for path in sorted(self.root.glob("prj-*")):
            meta_file = path / "project.json"
            if not meta_file.is_file():
                continue
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8-sig"))
            except ValueError:
                continue
            rows.append(meta)
        rows.sort(key=lambda item: item.get("createdAt") or "", reverse=True)
        return rows

    def get_project(self, project_id):
        return json.loads((self._project_dir(project_id) / "project.json").read_text(encoding="utf-8-sig"))

    def project_dir(self, project_id):
        return self._project_dir(project_id)

    # ---------- 阶段报告 ----------
    def list_reports(self, project_id):
        reports_dir = self._project_dir(project_id) / "reports"
        if not reports_dir.is_dir():
            return []
        rows = []
        for path in sorted(reports_dir.iterdir(), key=lambda item: item.stat().st_mtime, reverse=True):
            if not path.is_file() or not REPORT_NAME_RE.match(path.name):
                continue
            stat = path.stat()
            prefix = path.name.split("-", 1)[0]
            rows.append({
                "name": path.name,
                "kind": prefix if prefix in ("stage1", "stage2") else "other",
                "bytes": stat.st_size,
                "modifiedAt": datetime.fromtimestamp(stat.st_mtime, timezone.utc)
                .strftime("%Y-%m-%dT%H:%M:%SZ"),
            })
        return rows

    def read_report(self, project_id, name):
        if not isinstance(name, str) or not REPORT_NAME_RE.match(name):
            raise StoreError("NOT_FOUND", "invalid report name: %r" % (name,))
        reports_dir = (self._project_dir(project_id) / "reports").resolve()
        path = (reports_dir / name).resolve()
        if path.parent != reports_dir or not path.is_file():
            raise StoreError("NOT_FOUND", "report not found: " + name)
        raw = path.read_bytes()
        prefix = name.split("-", 1)[0]
        return {
            "name": name,
            "kind": prefix if prefix in ("stage1", "stage2") else "other",
            "mediaType": ("application/json; charset=utf-8" if path.suffix == ".json"
                          else "text/markdown; charset=utf-8"),
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "modifiedAt": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%SZ"),
            "content": raw.decode("utf-8-sig", "replace"),
        }

    def audit_event(self, project_id, action, detail):
        directory = self._project_dir(project_id)
        connection = self._connect(directory)
        try:
            with connection:
                self._audit(connection, action, detail)
        finally:
            connection.close()
        return {"action": action, "detail": detail}

    # ---------- 实体 ----------
    def _require_type(self, entity_type):
        try:
            self.contracts.require(entity_type)
        except KeyError as exc:
            raise StoreError("NOT_FOUND", "unknown entity type: " + str(entity_type)) from exc

    def _audit(self, connection, action, detail):
        connection.execute(
            "INSERT INTO audit (at, action, detail) VALUES (?, ?, ?)",
            (utc_now(), action, json.dumps(detail, ensure_ascii=False, sort_keys=True)))

    def _new_id(self, entity_type):
        prefix = ID_PREFIX.get(entity_type, entity_type[:3])
        for _ in range(20):
            candidate = "%s-%s" % (prefix, uuid.uuid4().hex[:8])
            if ENTITY_ID_RE.match(candidate):
                return candidate
        raise StoreError("INTERNAL", "cannot generate entity id")

    def _row_to_record(self, row):
        return {
            "id": row["id"],
            "type": row["type"],
            "sha256": row["sha256"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
            "payload": json.loads(row["payload"]),
        }

    def create_entity(self, project_id, entity_type, payload):
        self._require_type(entity_type)
        if not isinstance(payload, dict):
            raise StoreError("INVALID_PAYLOAD", "entity payload must be an object")
        directory = self._project_dir(project_id)
        entity_id = payload.get("id") or self._new_id(entity_type)
        if not ENTITY_ID_RE.match(str(entity_id)):
            raise StoreError("INVALID_PAYLOAD", "invalid entity id: %r" % (entity_id,))
        stored = dict(payload)
        stored["id"] = entity_id
        stamp = utc_now()
        digest = payload_hash(stored)
        connection = self._connect(directory)
        try:
            with connection:
                exists = connection.execute("SELECT 1 FROM entities WHERE id = ?", (entity_id,)).fetchone()
                if exists:
                    raise StoreError("CONFLICT", "entity id already exists: " + entity_id)
                connection.execute(
                    "INSERT INTO entities (id, type, payload, sha256, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (entity_id, entity_type, canonical(stored), digest, stamp, stamp))
                self._audit(connection, "entity.create",
                            {"type": entity_type, "id": entity_id, "sha256": digest})
        finally:
            connection.close()
        return {"id": entity_id, "type": entity_type, "sha256": digest,
                "createdAt": stamp, "updatedAt": stamp, "payload": stored}

    def get_entity(self, project_id, entity_type, entity_id):
        self._require_type(entity_type)
        if not ENTITY_ID_RE.match(str(entity_id)):
            raise StoreError("NOT_FOUND", "entity not found: " + str(entity_id))
        directory = self._project_dir(project_id)
        connection = self._connect(directory)
        try:
            row = connection.execute(
                "SELECT * FROM entities WHERE id = ? AND type = ?", (entity_id, entity_type)).fetchone()
        finally:
            connection.close()
        if row is None:
            raise StoreError("NOT_FOUND", "entity not found: " + entity_id)
        return self._row_to_record(row)

    def list_entities(self, project_id, entity_type, limit=100, offset=0):
        self._require_type(entity_type)
        directory = self._project_dir(project_id)
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        connection = self._connect(directory)
        try:
            rows = connection.execute(
                "SELECT * FROM entities WHERE type = ? ORDER BY created_at DESC, id LIMIT ? OFFSET ?",
                (entity_type, limit, offset)).fetchall()
        finally:
            connection.close()
        return [self._row_to_record(row) for row in rows]

    def update_entity(self, project_id, entity_type, entity_id, payload):
        self._require_type(entity_type)
        if not isinstance(payload, dict):
            raise StoreError("INVALID_PAYLOAD", "entity payload must be an object")
        if not ENTITY_ID_RE.match(str(entity_id)):
            raise StoreError("NOT_FOUND", "entity not found: " + str(entity_id))
        directory = self._project_dir(project_id)
        stored = dict(payload)
        if stored.get("id") and stored["id"] != entity_id:
            raise StoreError("INVALID_PAYLOAD", "payload id must match path id")
        stored["id"] = entity_id
        stamp = utc_now()
        digest = payload_hash(stored)
        connection = self._connect(directory)
        try:
            with connection:
                exists = connection.execute(
                    "SELECT created_at FROM entities WHERE id = ? AND type = ?",
                    (entity_id, entity_type)).fetchone()
                if exists is None:
                    raise StoreError("NOT_FOUND", "entity not found: " + entity_id)
                connection.execute(
                    "UPDATE entities SET payload = ?, sha256 = ?, updated_at = ? WHERE id = ?",
                    (canonical(stored), digest, stamp, entity_id))
                self._audit(connection, "entity.update",
                            {"type": entity_type, "id": entity_id, "sha256": digest})
                created = exists["created_at"]
        finally:
            connection.close()
        return {"id": entity_id, "type": entity_type, "sha256": digest,
                "createdAt": created, "updatedAt": stamp, "payload": stored}

    def delete_entity(self, project_id, entity_type, entity_id):
        self._require_type(entity_type)
        directory = self._project_dir(project_id)
        connection = self._connect(directory)
        try:
            with connection:
                row = connection.execute(
                    "SELECT * FROM entities WHERE id = ? AND type = ?", (entity_id, entity_type)).fetchone()
                if row is None:
                    raise StoreError("NOT_FOUND", "entity not found: " + entity_id)
                connection.execute("DELETE FROM entities WHERE id = ?", (entity_id,))
                self._audit(connection, "entity.delete",
                            {"type": entity_type, "id": entity_id, "sha256": row["sha256"]})
        finally:
            connection.close()
        return {"deleted": entity_id, "type": entity_type}

    # ---------- 统计与审计 ----------
    def stats(self, project_id):
        directory = self._project_dir(project_id)
        connection = self._connect(directory)
        try:
            rows = connection.execute(
                "SELECT type, COUNT(*) AS n FROM entities GROUP BY type ORDER BY type").fetchall()
            total = connection.execute("SELECT COUNT(*) AS n FROM entities").fetchone()["n"]
            audit_count = connection.execute("SELECT COUNT(*) AS n FROM audit").fetchone()["n"]
        finally:
            connection.close()
        return {"projectId": project_id, "total": total, "byType": {row["type"]: row["n"] for row in rows},
                "auditEntries": audit_count}

    def audit(self, project_id, limit=50):
        directory = self._project_dir(project_id)
        limit = max(1, min(int(limit), 500))
        connection = self._connect(directory)
        try:
            rows = connection.execute(
                "SELECT seq, at, action, detail FROM audit ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
        finally:
            connection.close()
        return [{"seq": row["seq"], "at": row["at"], "action": row["action"],
                 "detail": json.loads(row["detail"])} for row in rows]

    # ---------- 导出 ----------
    def export_bundle(self, project_id):
        meta = self.get_project(project_id)
        directory = self._project_dir(project_id)
        connection = self._connect(directory)
        try:
            rows = connection.execute("SELECT * FROM entities ORDER BY type, id").fetchall()
        finally:
            connection.close()
        entities = [self._row_to_record(row) for row in rows]
        manifest = {row["type"]: sum(1 for item in entities if item["type"] == row["type"])
                    for row in entities}
        body = {"schema": "research-bundle/v1", "project": meta, "counts": manifest,
                "entities": entities,
                "bundleSha256": hashlib.sha256(
                    canonical([{"id": item["id"], "type": item["type"], "sha256": item["sha256"]}
                               for item in entities]).encode("utf-8")).hexdigest()}
        return body
