"""契约注册表：加载 JSON Schema 2020-12 的严格子集，并在加载期拒绝未知关键字。

设计要点：
- 只支持本系统实际用到的关键字；出现未支持关键字时在加载期报错，避免“写了却不校验”。
- 校验返回结构化错误列表，不抛异常（除契约缺失外）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SUPPORTED_KEYWORDS = {
    "$schema", "$id", "$comment", "title", "description",
    "type", "required", "properties", "additionalProperties", "items",
    "enum", "const", "minItems", "maxItems", "minLength", "maxLength",
    "pattern", "minimum", "maximum", "format",
    "$defs", "$ref",
}

REF_PREFIX = "#/$defs/"

_DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


class ContractError(Exception):
    """契约文件本身不合法或缺失。"""


def _type_of(value):
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "null"


def _matches_type(value, expected):
    actual = _type_of(value)
    if expected == "number":
        return actual in ("number", "integer")
    if expected == "integer":
        return actual == "integer"
    return actual == expected


def _check_keywords(node, file_name, path):
    if not isinstance(node, dict):
        return
    for key, value in node.items():
        if key not in SUPPORTED_KEYWORDS:
            raise ContractError("%s: unsupported schema keyword %r at %s" % (file_name, key, path))
        if key == "properties":
            if not isinstance(value, dict):
                raise ContractError("%s: properties must be an object at %s" % (file_name, path))
            for prop, sub in value.items():
                _check_keywords(sub, file_name, path + ".properties." + prop)
        elif key == "$defs":
            if not isinstance(value, dict):
                raise ContractError("%s: $defs must be an object at %s" % (file_name, path))
            for name, sub in value.items():
                if not isinstance(sub, dict):
                    raise ContractError("%s: $defs.%s must be an object at %s"
                                        % (file_name, name, path))
                _check_keywords(sub, file_name, path + ".$defs." + name)
        elif key == "$ref":
            if not isinstance(value, str):
                raise ContractError("%s: $ref must be a string at %s" % (file_name, path))
        elif key in ("items",):
            if isinstance(value, dict):
                _check_keywords(value, file_name, path + ".items")
        elif key == "additionalProperties":
            if isinstance(value, dict):
                _check_keywords(value, file_name, path + ".additionalProperties")
        elif isinstance(value, dict):
            _check_keywords(value, file_name, path + "." + key)


def _ref_name(ref, file_name, path):
    """只接受本地 #/$defs/<name> 引用；外部文件与嵌套指针一律拒绝。"""
    if not isinstance(ref, str) or not ref.startswith(REF_PREFIX):
        raise ContractError("%s: only local %s* refs are supported at %s: %r"
                            % (file_name, REF_PREFIX, path, ref))
    name = ref[len(REF_PREFIX):]
    if not name or "/" in name:
        raise ContractError("%s: invalid $defs ref at %s: %r" % (file_name, path, ref))
    return name


def _check_refs(node, root, file_name, path, stack=()):
    """加载期校验所有 $ref 可解析，并拒绝外部引用与循环引用。"""
    if not isinstance(node, dict):
        return
    ref = node.get("$ref")
    if ref is not None:
        name = _ref_name(ref, file_name, path)
        definitions = root.get("$defs") if isinstance(root.get("$defs"), dict) else {}
        if name not in definitions:
            raise ContractError("%s: unknown $defs %r at %s" % (file_name, name, path))
        if name in stack:
            raise ContractError("%s: cyclic $ref %r at %s" % (file_name, name, path))
        _check_refs(definitions[name], root, file_name, path + ".$ref:" + name, stack + (name,))
    for key, value in node.items():
        if key in ("properties", "$defs") and isinstance(value, dict):
            for name, sub in value.items():
                _check_refs(sub, root, file_name, path + "." + key + "." + name, stack)
        elif key in ("items", "additionalProperties") and isinstance(value, dict):
            _check_refs(value, root, file_name, path + "." + key, stack)


def _validate(schema, value, path, errors, root=None, ref_stack=()):
    if root is None:
        root = schema
    if isinstance(schema, dict) and "$ref" in schema:
        name = _ref_name(schema["$ref"], "<contract>", path)
        if name in ref_stack:
            raise ContractError("cyclic $ref %r at %s" % (name, path))
        definitions = root.get("$defs") if isinstance(root.get("$defs"), dict) else {}
        target = definitions.get(name)
        if target is None:
            raise ContractError("unknown $defs %r at %s" % (name, path))
        merged = dict(target)
        for key, extra in schema.items():
            if key not in ("$ref", "$defs"):
                merged[key] = extra
        return _validate(merged, value, path, errors, root, ref_stack + (name,))
    if "const" in schema and value != schema["const"]:
        errors.append({"path": path, "rule": "const", "detail": "must equal %r" % (schema["const"],)})
        return
    if "enum" in schema and value not in schema["enum"]:
        errors.append({"path": path, "rule": "enum", "detail": "must be one of %r" % (schema["enum"],)})
        return
    expected = schema.get("type")
    if expected and not _matches_type(value, expected):
        errors.append({"path": path, "rule": "type", "detail": "expected %s, got %s" % (expected, _type_of(value))})
        return
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append({"path": path, "rule": "minLength", "detail": "shorter than %d" % schema["minLength"]})
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append({"path": path, "rule": "maxLength", "detail": "longer than %d" % schema["maxLength"]})
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append({"path": path, "rule": "pattern", "detail": "does not match %s" % schema["pattern"]})
        if schema.get("format") == "date-time" and not _DATE_TIME.match(value):
            errors.append({"path": path, "rule": "format", "detail": "expected ISO-8601 date-time"})
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append({"path": path, "rule": "minimum", "detail": "below %s" % schema["minimum"]})
        if "maximum" in schema and value > schema["maximum"]:
            errors.append({"path": path, "rule": "maximum", "detail": "above %s" % schema["maximum"]})
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append({"path": path, "rule": "minItems", "detail": "fewer than %d" % schema["minItems"]})
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append({"path": path, "rule": "maxItems", "detail": "more than %d" % schema["maxItems"]})
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                _validate(item_schema, item, "%s[%d]" % (path, index), errors, root, ref_stack)
    if isinstance(value, dict):
        for name in schema.get("required") or []:
            if name not in value:
                errors.append({"path": path, "rule": "required", "detail": "missing %r" % (name,)})
        properties = schema.get("properties") or {}
        for name, sub in properties.items():
            if name in value:
                _validate(sub, value[name], path + "." + name, errors, root, ref_stack)
        extra = [key for key in value if key not in properties]
        allowed = schema.get("additionalProperties", True)
        if allowed is False and extra:
            for key in extra:
                errors.append({"path": path, "rule": "additionalProperties",
                               "detail": "unexpected property %r" % (key,)})
        elif isinstance(allowed, dict):
            for key in extra:
                _validate(allowed, value[key], path + "." + key, errors, root, ref_stack)


class ContractSet:
    """一组已加载的实体契约，键为实体类型（文件名去掉 .schema.json）。"""

    def __init__(self, directory):
        self.directory = Path(directory)
        self._contracts = {}
        self._load()

    def _load(self):
        if not self.directory.is_dir():
            raise ContractError("contracts directory missing: %s" % self.directory)
        for path in sorted(self.directory.glob("*.schema.json")):
            try:
                schema = json.loads(path.read_text(encoding="utf-8-sig"))
            except ValueError as exc:
                raise ContractError("%s: invalid JSON: %s" % (path.name, exc)) from exc
            if not isinstance(schema, dict):
                raise ContractError("%s: schema must be an object" % path.name)
            _check_keywords(schema, path.name, "$")
            _check_refs(schema, schema, path.name, "$")
            entity_type = path.name[: -len(".schema.json")]
            self._contracts[entity_type] = {
                "type": entity_type,
                "title": schema.get("title") or entity_type,
                "file": path.name,
                "schema": schema,
            }
        if not self._contracts:
            raise ContractError("no *.schema.json found in %s" % self.directory)

    def types(self):
        return sorted(self._contracts)

    def list_types(self):
        return [
            {"type": row["type"], "title": row["title"], "file": row["file"]}
            for row in (self._contracts[key] for key in sorted(self._contracts))
        ]

    def require(self, entity_type):
        contract = self._contracts.get(entity_type)
        if contract is None:
            raise KeyError(entity_type)
        return contract

    def validate(self, entity_type, payload):
        contract = self.require(entity_type)
        errors = []
        _validate(contract["schema"], payload, "$", errors)
        return errors
