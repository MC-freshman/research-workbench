"""阶段计划：在检索/模型调用前登记来源、步骤、预期产物与高风险动作。"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def build_plan(stage, project_id, inputs, steps, expected_artifacts, risky_actions, notes=None):
    calls = sum(int(step.get("estimatedCalls") or 0) for step in steps)
    sources = []
    for step in steps:
        source = step.get("source")
        if source and source not in sources:
            sources.append(source)
    return {
        "stage": stage,
        "projectId": project_id,
        "createdAt": _now(),
        "inputs": inputs,
        "sources": sources,
        "steps": steps,
        "expectedArtifacts": expected_artifacts,
        "riskyActions": risky_actions,
        "estimatedCalls": calls,
        "notes": notes or [],
    }


def write_plan(store, project_id, plan):
    reports_dir = store.project_dir(project_id) / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    name = "plan-%s-%s.json" % (plan["stage"], _ts())
    path = reports_dir / name
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=1) + "\n",
                    encoding="utf-8", newline="\n")
    return path


def stage1_plan(project_id, topic, query, max_papers, pages, max_chunks, use_llm):
    calls = (max(0, int(max_papers)) * max(0, int(max_chunks)) + (1 if use_llm else 0)) if use_llm else 0
    steps = [
        {"name": "arXiv 检索", "source": "arxiv", "detail": query,
         "estimatedCalls": 0, "network": True},
        {"name": "PDF 下载与解析", "source": "arxiv",
         "detail": "每篇最多 %d 页；已缓存的 PDF 跳过下载" % int(pages),
         "estimatedCalls": 0, "network": True},
        {"name": "主张抽取与逐字回核", "source": None,
         "detail": "每篇最多 %d 块；回核失败即丢弃" % int(max_chunks),
         "estimatedCalls": calls - (1 if use_llm and calls else 0), "network": False},
    ]
    if use_llm:
        steps.append({"name": "空白归纳", "source": None,
                      "detail": "对已回核主张做覆盖与空白归纳",
                      "estimatedCalls": 1, "network": False})
    return build_plan(
        "stage1", project_id,
        {"topic": topic, "query": query, "maxPapers": int(max_papers),
         "pages": int(pages), "maxChunks": int(max_chunks), "useLlm": bool(use_llm)},
        steps,
        ["stage1-<ts>.md", "stage1-<ts>.json"],
        ["访问 arXiv（网络）", "下载并解析 PDF", "LLM 抽取主张"],
        ["本计划不创建 paper/claim/gap 实体；--dry-run 只写计划。"],
    )


def stage2_plan(project_id, inputs, need_candidate, search_v2=False, max_queries=2,
                citation_expansion=False):
    steps = [
        {"name": "多源最近邻检索", "source": "openalex/arxiv/semanticscholar/github",
         "detail": ("贡献结构检索：最多 %d 条检索式，facet 重排" % int(max_queries))
                   if search_v2 else "六源检索，不可用来源显式降级",
         "estimatedCalls": 0, "network": True},
        {"name": "差异表", "source": None,
         "detail": "逐条比较并标注 compareLevel", "estimatedCalls": 1, "network": False},
        {"name": "对抗反证", "source": None,
         "detail": "检查阻断项与过度主张", "estimatedCalls": 1, "network": False},
        {"name": "CCF 适配", "source": None,
         "detail": "provisional 评估，不宣称达标", "estimatedCalls": 1, "network": False},
        {"name": "实验设计", "source": None,
         "detail": "只设计，不执行；默认 not-run", "estimatedCalls": 1, "network": False},
    ]
    if need_candidate:
        steps.insert(0, {"name": "生成候选", "source": None,
                         "detail": "从空白生成候选研究点", "estimatedCalls": 1,
                         "network": False})
    if search_v2:
        search_index = next(index for index, step in enumerate(steps)
                            if step["name"] == "多源最近邻检索")
        steps[search_index:search_index] = [
            {"name": "贡献三元组分解", "source": None,
             "detail": "problem / method / innovation，失败显式降级",
             "estimatedCalls": 1, "network": False},
            {"name": "五维概念扩展", "source": None,
             "detail": "静态同义词优先，LLM 补充；最多 %d 条检索式" % int(max_queries),
             "estimatedCalls": 1, "network": False},
            {"name": "facet 重排", "source": None,
             "detail": "purpose / mechanism / evaluation / application 四面打分",
             "estimatedCalls": 1, "network": False},
        ]
    if citation_expansion:
        search_index = next(index for index, step in enumerate(steps)
                            if step["name"] == "多源最近邻检索")
        steps.insert(search_index + 1, {
            "name": "引文网络一跳扩展", "source": "openalex",
            "detail": "前向引用 + 后向参考；只做一跳，失败显式降级",
            "estimatedCalls": 0, "network": True})
    return build_plan(
        "stage2", project_id, inputs, steps,
        ["stage2-<ts>.md", "stage2-<ts>.json", "experiment（not-run）", "decision"],
        ["访问 OpenAlex/arXiv/S2/GitHub（网络）", "LLM 生成候选与评估"],
        ["实验默认不执行；只有 --authorize-experiment 且脚本在项目目录内才运行。",
         "执行器为 local-restricted-process(not-a-security-boundary)，不是安全沙箱，不能运行不可信代码。"],
    )
