"""阶段二 · 最小实验设计（默认不执行）。"""
from __future__ import annotations

import json

SYSTEM = """你是严谨的实验设计师。只输出 JSON，不输出解释或 Markdown。
为给定候选设计一个最小可区分实验，目标是先判断想法是否成立，而不是做完整论文实验。
要求：
1. baseline / treatment 用中文写清楚对照与处理，必须是可执行的。
2. ablations 1-3 条；metrics 1-5 条且可计算；stoppingRule 写清楚何时停止；repetitions 1-20 的整数。
3. threatModel 用中文写安全/Agent 方向的威胁模型（非安全方向写“不适用”并说明）。
4. negativeTests 列出 1-3 条预期失败的负例测试。
5. scriptHint 用一句话说明最小实验脚本应该做什么（不写代码）。
输出格式：{"baseline":"...","treatment":"...","ablations":["..."],"metrics":["..."],
"stoppingRule":"...","repetitions":2,"threatModel":"...","negativeTests":["..."],"scriptHint":"..."}"""


class ExperimentDesignError(Exception):
    pass


def design_experiment(client, candidate, ccf):
    user = json.dumps({
        "candidate": {
            "problemStatement": candidate.get("problemStatement"),
            "contributionType": candidate.get("contributionType"),
            "falsifiableHypothesis": candidate.get("falsifiableHypothesis"),
            "successCriteria": candidate.get("successCriteria"),
            "failureCriteria": candidate.get("failureCriteria"),
        },
        "ccf": {"rank": ccf.get("rank"), "shortfalls": ccf.get("shortfalls")},
    }, ensure_ascii=False)
    payload, usage = client.complete_json(SYSTEM, user, temperature=0.3, max_tokens=2000)
    if not isinstance(payload, dict):
        raise ExperimentDesignError("experiment design is not an object")
    baseline = str(payload.get("baseline") or "").strip()
    treatment = str(payload.get("treatment") or "").strip()
    metrics = [str(item).strip() for item in (payload.get("metrics") or []) if str(item).strip()]
    stopping = str(payload.get("stoppingRule") or "").strip()
    if not baseline or not treatment or not metrics or not stopping:
        raise ExperimentDesignError("baseline/treatment/metrics/stoppingRule are required")
    try:
        repetitions = int(payload.get("repetitions") or 1)
    except (TypeError, ValueError):
        repetitions = 1
    repetitions = max(1, min(repetitions, 20))
    ablations = [str(item).strip() for item in (payload.get("ablations") or []) if str(item).strip()][:3]
    negative_tests = [str(item).strip() for item in (payload.get("negativeTests") or []) if str(item).strip()][:3]
    design = {
        "baseline": baseline[:1000],
        "treatment": treatment[:1000],
        "ablations": [item[:500] for item in ablations],
        "metrics": [item[:300] for item in metrics[:5]],
        "stoppingRule": stopping[:1000],
        "repetitions": repetitions,
    }
    notes = "威胁模型：%s；负面测试：%s；脚本提示：%s" % (
        str(payload.get("threatModel") or "未提供")[:500],
        "；".join(negative_tests) if negative_tests else "未提供",
        str(payload.get("scriptHint") or "")[:300],
    )
    return design, notes, usage
