"""领域配置：安全与 Agent 的数据源、术语、CCF 目录与基线模板。

核心代码只读这里暴露的摘要，不硬编码任何具体 venue 或领域字段。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DIMENSION_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{2,63}$")
LOCK_FIELDS = ("schema", "id", "version", "scope", "catalog", "sources",
               "evidenceTiers", "rankingPolicy", "terms", "synonymGroups",
               "negativeTerms", "evaluationDimensions", "constraints")


class DomainError(Exception):
    """领域配置不合法。"""


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _text_list(value, field, allow_empty=False):
    if not isinstance(value, list) or (not value and not allow_empty):
        raise DomainError("%s must be a %slist" % (field, "possibly empty " if allow_empty else "non-empty "))
    for item in value:
        if not _text(item):
            raise DomainError("%s contains empty item" % field)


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
        for key in ("schema", "id", "name", "catalog", "sources", "terms", "rankingPolicy",
                    "scope", "negativeTerms", "evaluationDimensions", "budgets", "constraints"):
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
        self._validate_scope()
        self._validate_negative_terms()
        self._validate_dimensions()
        self._validate_budgets()
        self._validate_constraints()

    def _validate_scope(self):
        scope = self.document.get("scope")
        if not isinstance(scope, dict):
            raise DomainError("scope must be an object")
        for key in ("question", "threatModel"):
            if not _text(scope.get(key)):
                raise DomainError("scope.%s is required" % key)
        _text_list(scope.get("inScope"), "scope.inScope")
        _text_list(scope.get("outOfScope"), "scope.outOfScope", allow_empty=True)
        window = scope.get("timeWindow")
        if not isinstance(window, dict):
            raise DomainError("scope.timeWindow is required")
        if not isinstance(window.get("from"), str) or not _DATE_RE.match(window["from"]):
            raise DomainError("scope.timeWindow.from must be YYYY-MM-DD")
        if window.get("to") is not None:
            if not isinstance(window["to"], str) or not _DATE_RE.match(window["to"]):
                raise DomainError("scope.timeWindow.to must be YYYY-MM-DD or null")
        if not _text(window.get("rule")):
            raise DomainError("scope.timeWindow.rule is required")
        _text_list(scope.get("languages"), "scope.languages")

    def _validate_negative_terms(self):
        terms = self.document.get("negativeTerms")
        if not isinstance(terms, list):
            raise DomainError("negativeTerms must be a list")
        for term in terms:
            if not _text(term):
                raise DomainError("negativeTerms contains empty item")

    def _validate_dimensions(self):
        dimensions = self.document.get("evaluationDimensions")
        if not isinstance(dimensions, list) or len(dimensions) < 3:
            raise DomainError("evaluationDimensions must contain at least 3 items")
        seen = set()
        for dimension in dimensions:
            if not isinstance(dimension, dict):
                raise DomainError("evaluationDimensions item must be an object")
            for key in ("id", "name", "definition", "supports", "opposes", "howToJudge"):
                if not _text(dimension.get(key)):
                    raise DomainError("evaluationDimensions item missing %r" % key)
            if not _DIMENSION_ID_RE.match(dimension["id"]):
                raise DomainError("invalid evaluationDimensions id: %r" % dimension["id"])
            if dimension["id"] in seen:
                raise DomainError("duplicate evaluationDimensions id: %r" % dimension["id"])
            seen.add(dimension["id"])

    def _validate_budgets(self):
        budgets = self.document.get("budgets")
        if not isinstance(budgets, dict):
            raise DomainError("budgets must be an object")
        for key in ("maxQueriesPerSource", "maxResultsPerQuery", "maxPapersDownload",
                    "maxLlmCalls", "maxWallMinutes"):
            value = budgets.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise DomainError("budgets.%s must be a positive integer" % key)

    def _validate_constraints(self):
        constraints = self.document.get("constraints")
        if not isinstance(constraints, dict):
            raise DomainError("constraints must be an object")
        _text_list(constraints.get("languages"), "constraints.languages")
        years = constraints.get("defaultWindowYears")
        if not isinstance(years, int) or isinstance(years, bool) or years <= 0:
            raise DomainError("constraints.defaultWindowYears must be a positive integer")
        min_works = constraints.get("minRepresentativeWorks")
        if not isinstance(min_works, int) or isinstance(min_works, bool) or min_works < 2:
            raise DomainError("constraints.minRepresentativeWorks must be >= 2")
        for key in ("requireCounterexampleSearch", "requireNearestNeighborCheck"):
            if not isinstance(constraints.get(key), bool):
                raise DomainError("constraints.%s must be boolean" % key)

    def lock_sha256(self):
        body = {key: self.document.get(key) for key in LOCK_FIELDS}
        return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()

    def catalog_sha256(self):
        return hashlib.sha256(_canonical(self.catalog).encode("utf-8")).hexdigest()

    def lock_payload(self):
        return {
            "schema": "research-domain-lock/v1",
            "domainId": self.document["id"],
            "domainVersion": self.document.get("version", ""),
            "domainSha256": self.lock_sha256(),
            "catalog": {
                "id": self.catalog.get("id"),
                "version": self.catalog.get("version"),
                "completeness": self.catalog.get("completeness"),
                "sha256": self.catalog_sha256(),
            },
        }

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
            "evaluationDimensionCount": len(self.document.get("evaluationDimensions") or []),
            "budgets": self.document.get("budgets") or {},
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
