"""E:\\ai 调用入口：命令行读写工作台数据。

用法：
  python entry.py health
  python entry.py init-project --name demo --domain security-agent
  python entry.py list-projects
  python entry.py put --project prj-xxxxxxxx --type source --file source.json
  python entry.py get --project prj-xxxxxxxx --type source --id src-xxxxxxxx
  python entry.py export --project prj-xxxxxxxx --out bundle.json
  python entry.py handoff --project prj-xxxxxxxx --confirm-continue
  python entry.py run-experiment --project prj-xxxxxxxx --experiment exp-xxxxxxxx \
      --script projects/prj-xxxxxxxx/experiments/min.py --authorize
  python entry.py audit --project prj-xxxxxxxx --limit 20
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import conflict, runner
from .handoff import build_handoff, write_handoff
from .llm import ChatClient, probe as probe_llm
from .outline import build_outline, write_outline
from .prereg import PreregError, now_iso, preregister, verify_authorization
from .server import ROOT, build_api


def _print(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=1))


def main(argv=None):
    parser = argparse.ArgumentParser(description="科研研究工作台 CLI（E:\\ai 调用入口）")
    parser.add_argument("--data-dir", default=str(ROOT / "projects"))
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("health")

    init = sub.add_parser("init-project")
    init.add_argument("--name", required=True)
    init.add_argument("--domain", default="security-agent")
    init.add_argument("--description", default="")

    sub.add_parser("list-projects")

    put = sub.add_parser("put")
    put.add_argument("--project", required=True)
    put.add_argument("--type", required=True, dest="entity_type")
    put.add_argument("--file")
    put.add_argument("--json", dest="inline")

    get = sub.add_parser("get")
    get.add_argument("--project", required=True)
    get.add_argument("--type", required=True, dest="entity_type")
    get.add_argument("--id", required=True, dest="entity_id")

    export = sub.add_parser("export")
    export.add_argument("--project", required=True)
    export.add_argument("--out")

    handoff = sub.add_parser("handoff")
    handoff.add_argument("--project", required=True)
    handoff.add_argument("--decision")
    handoff.add_argument("--out")
    handoff.add_argument("--confirm-continue", action="store_true",
                         help="研究者确认继续写作后才导出（必需）")

    outline = sub.add_parser("outline")
    outline.add_argument("--project", required=True)
    outline.add_argument("--decision")

    run_exp = sub.add_parser("run-experiment")
    run_exp.add_argument("--project", required=True)
    run_exp.add_argument("--experiment", required=True, dest="experiment_id")
    run_exp.add_argument("--script", required=True)
    run_exp.add_argument("--authorize", action="store_true",
                         help="研究者授权执行；缺失则拒绝运行")
    run_exp.add_argument("--timeout", type=int, default=120)
    run_exp.add_argument("--summary", help="覆盖结果摘要（结果状态仍由退出码与隔离自检判定）")
    run_exp.add_argument("--isolation", choices=("auto", "wsl", "local"), default="auto",
                         help="auto=优先 WSL 真隔离；wsl=强制真隔离；local=本机受限进程")
    run_exp.add_argument("--consent-local", action="store_true",
                         help="当次显式同意在本机受限进程运行（标注 not-a-security-boundary）")

    audit = sub.add_parser("audit")
    audit.add_argument("--project", required=True)
    audit.add_argument("--limit", type=int, default=20)

    conflicts = sub.add_parser("conflicts")
    conflicts.add_argument("--project", required=True)
    conflicts.add_argument("--pairs-only", action="store_true",
                           help="只按同子问题/同指标规则列出可比 claim 对，不调用模型")
    conflicts.add_argument("--max-pairs", type=int, default=50)

    llm_probe = sub.add_parser("llm-probe")
    llm_probe.add_argument("--base-url", default=None)
    llm_probe.add_argument("--model", default=None)
    llm_probe.add_argument("--api-key", default=None)
    llm_probe.add_argument("--no-key", action="store_true",
                           help="本地端点：强制不发送 Authorization")
    llm_probe.add_argument("--timeout", type=int, default=30)

    args = parser.parse_args(argv)
    try:
        api = build_api(Path(args.data_dir))
    except Exception as exc:  # noqa: BLE001
        _print({"error": {"code": "BOOTSTRAP_FAILED", "message": str(exc)}})
        return 2

    try:
        if args.command == "health":
            payload = api.health()
            _print(payload)
            return 0 if payload["status"] == "ok" else 2
        if args.command == "llm-probe":
            result = probe_llm(args.base_url, args.model, args.api_key,
                               args.timeout, no_key=args.no_key)
            _print(result)
            return 0 if result.get("ok") else 2
        if args.command == "init-project":
            _print(api.store.create_project(args.name, args.domain, args.description))
            return 0
        if args.command == "list-projects":
            _print({"projects": api.store.list_projects()})
            return 0
        if args.command == "put":
            if bool(args.file) == bool(args.inline):
                _print({"error": {"code": "INVALID_INPUT", "message": "use exactly one of --file or --json"}})
                return 2
            if args.file:
                text = Path(args.file).read_text(encoding="utf-8-sig")
            else:
                text = args.inline
            payload = json.loads(text)
            if args.entity_type == "experiment":
                try:
                    payload = preregister(payload, registered_by="user:cli")
                except PreregError as exc:
                    _print({"error": {"code": exc.code, "message": exc.message}})
                    return 2
            errors = api.contracts.validate(args.entity_type, payload)
            if errors:
                _print({"error": {"code": "SCHEMA_INVALID", "message": "payload violates contract",
                                  "details": errors}})
                return 2
            record = api.store.create_entity(args.project, args.entity_type, payload)
            if args.entity_type == "experiment":
                api.store.audit_event(args.project, "experiment.preregister", {
                    "experimentId": record["id"],
                    "registeredAt": payload["design"]["prereg"]["registeredAt"],
                    "designSha256": payload["design"]["prereg"]["designSha256"]})
            _print(record)
            return 0
        if args.command == "get":
            _print(api.store.get_entity(args.project, args.entity_type, args.entity_id))
            return 0
        if args.command == "export":
            bundle = api.store.export_bundle(args.project)
            text = json.dumps(bundle, ensure_ascii=False, indent=1) + "\n"
            if args.out:
                target = Path(args.out)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8", newline="\n")
                _print({"exported": str(target), "counts": bundle["counts"],
                        "bundleSha256": bundle["bundleSha256"]})
            else:
                print(text, end="")
            return 0
        if args.command == "handoff":
            if not args.confirm_continue:
                _print({"error": {"code": "NEED_CONFIRMATION",
                                  "message": "论文交接需要研究者确认继续：加 --confirm-continue"}})
                return 2
            bundle = build_handoff(api.store, args.project, args.decision)
            path = write_handoff(api.store, args.project, bundle)
            api.store.audit_event(args.project, "handoff.export",
                                  {"decisionId": bundle["decision"]["id"], "path": str(path),
                                   "bundleSha256": bundle["bundleSha256"]})
            if args.out:
                target = Path(args.out)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(bundle, ensure_ascii=False, indent=1) + "\n",
                                  encoding="utf-8", newline="\n")
            _print({"handoffPath": str(path), "out": args.out,
                    "decisionId": bundle["decision"]["id"],
                    "bundleSha256": bundle["bundleSha256"], "checks": bundle["checks"]})
            return 0
        if args.command == "outline":
            outline = build_outline(api.store, args.project, args.decision)
            md_path, json_path = write_outline(api.store, args.project, outline)
            api.store.audit_event(args.project, "outline.generate",
                                  {"decisionId": outline.get("decisionId"),
                                   "path": str(md_path), "jsonPath": str(json_path),
                                   "outlineSha256": outline.get("outlineSha256"),
                                   "counts": outline.get("counts")})
            _print({"path": str(md_path), "jsonPath": str(json_path),
                    "decisionId": outline.get("decisionId"),
                    "outlineSha256": outline.get("outlineSha256"),
                    "counts": outline.get("counts"), "caveats": outline.get("caveats")})
            return 0
        if args.command == "run-experiment":
            if not args.authorize:
                _print({"error": {"code": "NEED_AUTHORIZATION",
                                  "message": "实验默认 not-run；执行需研究者加 --authorize"}})
                return 2
            experiment = api.store.get_entity(args.project, "experiment", args.experiment_id)
            try:
                verify_authorization(experiment["payload"], now_iso(), authorized_by="user:cli")
            except PreregError as exc:
                _print({"error": {"code": exc.code, "message": exc.message}})
                return 2
            run = runner.run_experiment(
                api.store.project_dir(args.project), args.script, True, args.timeout,
                design=experiment["payload"].get("design"),
                experiment_id=args.experiment_id,
                design_sha256=((experiment["payload"].get("design") or {}).get("prereg") or {}
                               ).get("designSha256"),
                isolation=args.isolation, consent=args.consent_local)
            payload = dict(experiment["payload"])
            payload["sandbox"] = run["sandbox"]
            result = {"state": run["state"], "summary": (args.summary or run["summary"])[:2000]}
            if run.get("evidence"):
                result["evidence"] = [str(item)[:500] for item in run["evidence"]]
            if run.get("logsSha256"):
                result["logsSha256"] = run["logsSha256"]
            if run.get("hypothesis"):
                result["hypothesis"] = run["hypothesis"]
            if run.get("metricsPath"):
                result["metricsPath"] = str(run["metricsPath"])
                result["metricsSha256"] = run.get("metricsSha256")
            if run.get("isolationTier"):
                result["isolationTier"] = str(run["isolationTier"])[:300]
            if run.get("isolationEvidenceSha256"):
                result["isolationEvidenceSha256"] = run["isolationEvidenceSha256"]
            if run.get("isolationConsent"):
                result["isolationConsent"] = run["isolationConsent"]
            payload["result"] = result
            errors = api.contracts.validate("experiment", payload)
            if errors:
                _print({"error": {"code": "SCHEMA_INVALID",
                                  "message": "experiment payload violates contract",
                                  "details": errors}})
                return 2
            updated = api.store.update_entity(args.project, "experiment", args.experiment_id, payload)
            api.store.audit_event(args.project, "experiment.run",
                                  {"experimentId": args.experiment_id, "state": run["state"],
                                   "exitCode": run.get("exitCode"),
                                   "logsSha256": run.get("logsSha256"),
                                   "runDir": run.get("runDir"), "script": args.script})
            _print({"experimentId": updated["id"], "state": run["state"],
                    "summary": result["summary"], "exitCode": run.get("exitCode"),
                    "durationSeconds": run.get("durationSeconds"),
                    "logsSha256": run.get("logsSha256"), "runDir": run.get("runDir"),
                    "hypothesis": result.get("hypothesis"),
                    "metricsPath": result.get("metricsPath"),
                    "metricsSha256": result.get("metricsSha256"),
                    "isolationTier": result.get("isolationTier"),
                    "isolationEvidenceSha256": result.get("isolationEvidenceSha256"),
                    "evidence": result.get("evidence")})
            return 0
        if args.command == "audit":
            _print({"audit": api.store.audit(args.project, args.limit)})
            return 0
        if args.command == "conflicts":
            claims = api.store.list_entities(args.project, "claim", limit=500)
            found = conflict.find_pairs(claims, api.domain.document,
                                        max_pairs=args.max_pairs)
            if args.pairs_only:
                _print(found)
                return 0
            client = ChatClient()
            report = conflict.judge_pairs(client, api.store, args.project, found["pairs"])
            report.update({"claimsScanned": found["claimsScanned"],
                           "eligibleClaims": found["eligibleClaims"],
                           "truncated": found["truncated"]})
            _print(report)
            return 0
        _print({"error": {"code": "UNKNOWN_COMMAND", "message": args.command}})
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI 需要可读错误
        code = getattr(exc, "code", "ERROR")
        _print({"error": {"code": code, "message": str(exc)}})
        return 2


if __name__ == "__main__":
    sys.exit(main())
