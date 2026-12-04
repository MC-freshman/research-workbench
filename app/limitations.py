"""共享局限聚合：同一局限被多篇论文重复提出时，升级为领域级问题（规则可复算）。"""
from __future__ import annotations

import re


def _tokens(text):
    value = (text or "").lower()
    words = re.findall(r"[a-z][a-z0-9-]{2,}", value)
    tokens = set(words)
    for run in re.findall(r"[\u4e00-\u9fff]+", value):
        if len(run) == 1:
            tokens.add(run)
        else:
            tokens.update(run[index:index + 2] for index in range(len(run) - 1))
    return tokens


def _similarity(left, right):
    if not left or not right:
        return 0.0
    inter = len(left & right)
    union = len(left | right)
    return inter / union if union else 0.0


def aggregate_limitations(claims, min_count=3, threshold=0.35):
    """按文本相似度聚合 limitation 主张；只返回出现次数达到 min_count 的簇。"""
    items = []
    for claim in claims:
        payload = claim.get("payload") or claim
        if payload.get("kind") != "limitation":
            continue
        text = str(payload.get("text") or "").strip()
        if not text:
            continue
        items.append({"claimId": claim.get("id") or payload.get("id"),
                      "paperId": payload.get("paperId"), "text": text,
                      "tokens": _tokens(text)})
    clusters = []
    for item in items:
        best, best_score = None, 0.0
        for cluster in clusters:
            score = _similarity(item["tokens"], cluster["tokens"])
            if score > best_score:
                best, best_score = cluster, score
        if best is not None and best_score >= threshold:
            best["items"].append(item)
        else:
            clusters.append({"items": [item], "tokens": set(item["tokens"])})
    shared = []
    for cluster in clusters:
        if len(cluster["items"]) < max(1, int(min_count)):
            continue
        papers = {row.get("paperId") for row in cluster["items"] if row.get("paperId")}
        shared.append({
            "text": cluster["items"][0]["text"],
            "count": len(cluster["items"]),
            "paperCount": len(papers),
            "claimIds": [row["claimId"] for row in cluster["items"]],
            "papers": sorted(papers),
        })
    shared.sort(key=lambda row: (-row["count"], -row["paperCount"], row["text"]))
    return shared
