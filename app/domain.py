"""领域配置：安全与 Agent 的数据源、术语、CCF 目录与基线模板。

核心代码只读这里暴露的摘要，不硬编码任何具体 venue 或领域字段。
"""
from __future__ import annotations

import json
from pathlib import Path


class DomainError(Exception):
    """领域配置不合法。"""


class DomainProfile:
    def __init__(self, document, catalog, source_path):
        self.document = document
        self.catalog = catalog
        self.source_path = Path(source_path)
        self._validate()

    @classmethod
    def load(cls, path):
        path = Path(path)
        if not path.is_file():
            raise DomainError("domain config missing: %s" % path)
        try:
            document = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            raise DomainError("%s: invalid JSON: %s" % (path.name, exc)) from exc
        catalog_ref = (document.get("catalog") or {}).get("file")
        if not catalog_ref:
            raise DomainError("domain config must reference catalog.file")
        catalog_path = path.parent / catalog_ref
        if not catalog_path.is_file():
            raise DomainError("venue catalog missing: %s" % catalog_path)
        catalog = json.loads(catalog_path.read_text(encoding="utf-8-sig"))
        return cls(document, catalog, path)

    def _validate(self):
        document = self.document
        for key in ("schema", "id", "name", "catalog", "sources", "terms", "rankingPolicy"):
            if key not in document:
                raise DomainError("domain config missing %r" % key)
        if not isinstance(document["sources"], list) or not document["sources"]:
            raise DomainError("domain sources must be a non-empty list")
        for source in document["sources"]:
            for key in ("id", "kind", "auth"):
                if not source.get(key):
                    raise DomainError("source missing %r: %r" % (key, source))
        catalog = self.catalog
        for key in ("id", "version", "fullPaperOnly", "completeness", "venues"):
            if key not in catalog:
                raise DomainError("catalog missing %r" % key)
        if catalog["completeness"] not in ("seed", "full"):
            raise DomainError("catalog completeness must be seed or full")
        if not isinstance(catalog["venues"], list) or not catalog["venues"]:
            raise DomainError("catalog venues must be a non-empty list")
        for venue in catalog["venues"]:
            for key in ("name", "rank", "area", "type"):
                if not venue.get(key):
                    raise DomainError("venue missing %r: %r" % (key, venue))
            if venue["rank"] not in ("A", "B", "C"):
                raise DomainError("venue rank must be A/B/C: %r" % venue)

    def summary(self):
        catalog = self.catalog
        return {
            "id": self.document["id"],
            "name": self.document["name"],
            "version": self.document.get("version", ""),
            "sources": [{"id": item["id"], "kind": item["kind"], "auth": item["auth"]}
                        for item in self.document["sources"]],
            "termCount": sum(len(values) for values in (self.document.get("terms") or {}).values()),
            "catalog": {
                "id": catalog["id"],
                "version": catalog["version"],
                "completeness": catalog["completeness"],
                "fullPaperOnly": bool(catalog["fullPaperOnly"]),
                "venueCount": len(catalog["venues"]),
            },
            "rankingPolicy": self.document["rankingPolicy"],
            "catalogReady": catalog["completeness"] == "full",
            "processTemplates": [
                {"id": item.get("id"), "name": item.get("name"),
                 "stageCount": len(item.get("stages") or []),
                 "reviewerRoles": item.get("reviewerRoles") or []}
                for item in (self.document.get("processTemplates") or [])
            ],
        }

    def venue_catalog(self):
        return self.catalog
