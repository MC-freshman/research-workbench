"""G1 facet 重组：复用阶段二最近邻的 facet 分数生成草案候选。

不新增分组层：``taxonomy`` 与 ``distance`` 直接来自阶段二结果；不调用模型，
生成物固定为 ``status=draft``，阈值与问题陈述仍需研究者核对。
"""
from __future__ import annotations

from . import checkpoint

FACETS = ("purpose", "mechanism", "evaluation", "application")
DISTANCE_ORDER = ("near", "far", "very-far", "unknown", "input")


class RecombineError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _load_stage2(store, project_id, run_id):
    if run_id:
        data = checkpoint.load(store, project_id, run_id, "stage2")
        if not data:
            raise RecombineError("NOT_FOUND", "阶段二运行不存在：%s" % run_id)
        return data
    directory = checkpoint.runs_dir(store, project_id)
    paths = sorted(directory.glob("stage2-*.json"),
                   key=lambda item: item.stat().st_mtime, reverse=True)
    for path in paths:
        candidate_id = path.stem.split("stage2-", 1)[-1]
        data = checkpoint.load(store, project_id, candidate_id, "stage2")
        pool = (data or {}).get("neighbors") or {}
        if pool.get("neighbors"):
            return data
    return None


def latest_pool(store, project_id, run_id=None):
    """取最近一次含邻居池的阶段二运行；没有则返回空池并如实说明。"""
    data = _load_stage2(store, project_id, run_id)
    if not data:
        return {"runId": None, "query": "", "rerankStatus": "not-run",
                "taxonomy": [], "neighbors": [],
                "caveats": ["没有可用的阶段二最近邻池；先运行 stage2 生成候选与 facet 分数。"]}
    pool = data.get("neighbors") or {}
    neighbors = [row for row in (pool.get("neighbors") or [])
                 if isinstance(row, dict) and row.get("neighborId")]
    caveats = []
    if pool.get("rerankStatus") != "ok":
        caveats.append("facet 重排状态为 %s，facet 分数不可作为可靠依据。"
                       % (pool.get("rerankStatus") or "unknown"))
    if not neighbors:
        caveats.append("本次阶段二没有返回最近邻，无法做 facet 重组。")
    return {"runId": data.get("runId"), "query": pool.get("query") or "",
            "rerankStatus": pool.get("rerankStatus") or "not-run",
            "taxonomy": pool.get("taxonomy") or [], "neighbors": neighbors,
            "caveats": caveats}


def pool_view(pool):
    """GET 视图：只读投影现有 facet 数据，不重新分组。"""
    neighbors = []
    for row in pool.get("neighbors") or []:
        neighbors.append({
            "neighborId": row.get("neighborId"), "title": row.get("title") or "",
            "abstract": (row.get("abstract") or "")[:600],
            "source": row.get("source"), "kind": row.get("kind"),
            "year": row.get("year"), "venue": row.get("venue") or "",
            "distance": row.get("distance") or "unknown",
            "facetScore": row.get("facetScore"),
            "facetBreakdown": row.get("facetBreakdown") or {},
            "matchedQuery": row.get("matchedQuery") or "",
        })
    return {"runId": pool.get("runId"), "query": pool.get("query") or "",
            "rerankStatus": pool.get("rerankStatus"),
            "taxonomy": pool.get("taxonomy") or [], "neighbors": neighbors,
            "caveats": pool.get("caveats") or []}


def _score(row, facet):
    try:
        return float((row.get("facetBreakdown") or {}).get(facet) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _pick(rows, facet, exclude=None, preferred=()):
    exclude = set(exclude or [])
    pool = [row for row in rows if row.get("neighborId") not in exclude]
    for distance in preferred:
        narrowed = [row for row in pool if row.get("distance") == distance]
        if narrowed:
            pool = narrowed
            break
    if not pool:
        return None
    return max(pool, key=lambda row: (_score(row, facet), row.get("neighborId")))


def _titles(rows, limit=2):
    names = [str(row.get("title") or row.get("neighborId"))[:80] for row in rows]
    return "；".join(names[:limit])


def _venues(rows, catalog):
    names = []
    for row in rows:
        venue = str(row.get("venue") or "").strip()
        if venue and venue not in names:
            names.append(venue[:300])
    if not names:
        for venue in (catalog or {}).get("venues") or []:
            name = venue.get("name") if isinstance(venue, dict) else venue
            if name and name not in names:
                names.append(str(name)[:300])
    return names[:2] or ["待研究者补填"]


def _as_ids(value):
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise RecombineError("INVALID_SELECTION", "purpose/mechanism 必须是 neighborId 数组")
    return list(dict.fromkeys(str(item) for item in value if str(item).strip()))


def recombine(pool, gap, purpose_ids=None, mechanism_ids=None, catalog=None):
    """按勾选的目的/机制邻居重组一个草案候选；三种模式与 Scideator 对齐。"""
    rows = [row for row in pool.get("neighbors") or [] if row.get("neighborId")]
    if not rows:
        raise RecombineError("NO_POOL", "没有阶段二最近邻池，无法重组候选")
    by_id = {row["neighborId"]: row for row in rows}
    purpose_ids = _as_ids(purpose_ids)
    mechanism_ids = _as_ids(mechanism_ids)
    unknown = sorted({item for item in purpose_ids + mechanism_ids if item not in by_id})
    if unknown:
        raise RecombineError("INVALID_SELECTION", "未知 neighborId：%s" % ", ".join(unknown))

    if purpose_ids and mechanism_ids:
        mode = "both"
    elif purpose_ids:
        mode = "purpose-only"
    elif mechanism_ids:
        mode = "mechanism-only"
    else:
        mode = "auto-diverse"

    if not purpose_ids:
        chosen = _pick(rows, "purpose", exclude=mechanism_ids,
                       preferred=("near", "far"))
        chosen = chosen or _pick(rows, "purpose", exclude=mechanism_ids)
        purpose_ids = [chosen["neighborId"]] if chosen else []
    if not mechanism_ids:
        chosen = _pick(rows, "mechanism", exclude=purpose_ids,
                       preferred=("far", "very-far"))
        chosen = chosen or _pick(rows, "mechanism", exclude=purpose_ids)
        mechanism_ids = [chosen["neighborId"]] if chosen else []
    if not purpose_ids or not mechanism_ids:
        raise RecombineError("NO_POOL", "最近邻池不足以补齐目的与机制两面")

    purpose_rows = [by_id[item] for item in purpose_ids]
    mechanism_rows = [by_id[item] for item in mechanism_ids]
    gap_payload = gap.get("payload") or gap
    gap_statement = str(gap_payload.get("statement") or "")[:300]
    purpose_text, mechanism_text = _titles(purpose_rows), _titles(mechanism_rows)

    candidate = {
        "gapId": gap.get("id") or gap_payload.get("id"),
        "problemStatement": ("facet 重组：以「%s」的研究目的为问题锚点，引入「%s」的机制，"
                             "在「%s」这一空白上构造可检验方案。"
                             % (purpose_text, mechanism_text, gap_statement))[:2000],
        "nearestNeighborIds": sorted(set(purpose_ids + mechanism_ids)),
        "contributionType": ("system" if any(row.get("source") == "github"
                                             or row.get("kind") == "repo" for row in
                                             purpose_rows + mechanism_rows) else "method"),
        "falsifiableHypothesis": ("在同一数据集与同一指标口径下，将「%s」的机制用于「%s」的目标，"
                                  "相比其原始设定，预登记主指标应朝预期方向变化并通过阈值；"
                                  "若未达到阈值或方向相反则证伪。"
                                  % (mechanism_text, purpose_text))[:2000],
        "successCriteria": ["主指标达到预登记阈值（阈值需在实验设计中补全，"
                            "并用 metricSpecs 机械判定）"],
        "failureCriteria": ["主指标未达到预登记阈值，或方向与假设相反"],
        "ccfTarget": {
            "minRank": "B",
            "venues": _venues(purpose_rows + mechanism_rows, catalog),
            "rationale": ("facet 重组草案，沿用领域 CCF 目录目标，未做 venue 匹配；"
                          "目录 %s/%s 只作 provisional 目标。"
                          % ((catalog or {}).get("id", "-"),
                             (catalog or {}).get("version", "-")))[:2000],
            "catalogId": (catalog or {}).get("id") or "unknown",
            "catalogVersion": (catalog or {}).get("version") or "unknown",
        },
        "risks": ["该候选由 facet 数据确定性重组，未调用模型；问题陈述、阈值与 CCF 目标需研究者核对。"],
        "status": "draft",
        "notes": ("facet 重组（G1）：runId=%s；模式=%s；purpose=%s；mechanism=%s；"
                  "复用阶段二 facet 数据，未新增分组层，未调用模型。"
                  % (pool.get("runId"), mode, ",".join(purpose_ids),
                     ",".join(mechanism_ids)))[:2000],
    }
    caveats = list(pool.get("caveats") or [])
    caveats.append("候选为草案：成功/失败阈值与问题陈述需研究者补全后才能进入实验。")
    return {"candidate": candidate, "mode": mode,
            "selections": {"purpose": purpose_ids, "mechanism": mechanism_ids},
            "runId": pool.get("runId"), "caveats": caveats}
