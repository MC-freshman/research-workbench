"""arXiv 开放接口：检索元数据与下载 PDF（免 key，低频使用）。"""
from __future__ import annotations

import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ATOM = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
API = "https://export.arxiv.org/api/query"
USER_AGENT = "research-workbench/0.2 (local; contact: user)"
MAX_PDF_BYTES = 40 * 1024 * 1024
STOPWORDS = {"a", "an", "the", "for", "of", "to", "in", "on", "with", "and", "or", "via", "using"}
_last_call = [0.0]


def build_query(topic, categories=None):
    """普通主题转成 AND 语义的 all: 查询，支持双引号短语；可限定 arXiv 分类。"""
    topic = (topic or "").strip()
    if not topic:
        return ""
    if re.match(r"^(all|ti|abs|au|cat|co|id):", topic):
        return topic
    phrases = [phrase.strip() for phrase in re.findall(r'"([^"]+)"', topic) if phrase.strip()]
    remainder = re.sub(r'"[^"]+"', " ", topic)
    terms = []
    for token in re.split(r"\s+", remainder):
        token = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]", "", token)
        if not token or token.lower() in STOPWORDS:
            continue
        if token not in terms:
            terms.append(token)
    if not phrases and not terms:
        return "all:" + topic
    clauses = ['all:"%s"' % phrase for phrase in phrases] + ["all:" + term for term in terms[:8]]
    clause = " AND ".join(clauses)
    if categories:
        category_clause = " OR ".join("cat:" + category for category in categories[:6])
        return "(%s) AND (%s)" % (clause, category_clause)
    return clause


class ArxivError(Exception):
    pass


def _text(node, path, default=""):
    found = node.findtext(path, default=default, namespaces=ATOM)
    return " ".join(found.split()) if found else default


def parse_feed(raw):
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ArxivError("invalid arXiv feed: %s" % exc) from exc
    entries = []
    for entry in root.findall("atom:entry", ATOM):
        abs_url = _text(entry, "atom:id")
        match = re.search(r"abs/([^v]+)(v\d+)?$", abs_url)
        if not match:
            continue
        arxiv_id = match.group(1)
        pdf_url = ""
        for link in entry.findall("atom:link", ATOM):
            if link.get("title") == "pdf" or link.get("type") == "application/pdf":
                pdf_url = link.get("href") or ""
        if not pdf_url:
            pdf_url = "https://arxiv.org/pdf/%s" % arxiv_id
        authors = [_text(author, "atom:name") for author in entry.findall("atom:author", ATOM)]
        categories = [category.get("term") for category in entry.findall("atom:category", ATOM)]
        entries.append({
            "arxivId": arxiv_id,
            "title": _text(entry, "atom:title"),
            "abstract": _text(entry, "atom:summary"),
            "authors": [name for name in authors if name],
            "published": _text(entry, "atom:published"),
            "updated": _text(entry, "atom:updated"),
            "absUrl": abs_url,
            "pdfUrl": pdf_url,
            "categories": [c for c in categories if c],
        })
    total = root.find("{http://a9.com/-/spec/opensearch/1.1/}totalResults")
    return entries, (int(total.text) if total is not None and total.text.isdigit() else len(entries))


def search(query, max_results=10, start=0, categories=None):
    search_query = build_query(query, categories)
    params = {
        "search_query": search_query,
        "start": str(max(0, int(start))),
        "max_results": str(max(1, min(int(max_results), 50))),
        "sortBy": "relevance",
        "sortOrder": "descending",
    }
    url = API + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
    except Exception as exc:  # noqa: BLE001
        raise ArxivError("arXiv search failed: %r" % (exc,)) from exc
    entries, total = parse_feed(raw)
    return {"query": params["search_query"], "url": url, "total": total, "entries": entries}


def _throttle(min_interval=3.0):
    """arXiv 官方要求低频；结构化查询两次调用之间至少间隔 3s。"""
    wait = min_interval - (time.time() - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    _last_call[0] = time.time()


def get_by_id(arxiv_id, timeout=60):
    """按 arXiv id 直查单条（结构化查询的一支）；不存在返回 None。"""
    arxiv_id = str(arxiv_id or "").strip()
    if not arxiv_id:
        return None
    _throttle()
    url = API + "?" + urllib.parse.urlencode({"id_list": arxiv_id, "max_results": "1"})
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except Exception as exc:  # noqa: BLE001
        raise ArxivError("arXiv id lookup failed: %r" % (exc,)) from exc
    entries, _ = parse_feed(raw)
    return entries[0] if entries else None


def search_by_title(title, max_results=5):
    """标题短语查询（结构化查询的一支）。"""
    phrase = str(title or "").strip().replace('"', " ")
    if not phrase:
        return {"entries": []}
    _throttle()
    return search('ti:"%s"' % phrase, max_results=max_results)


def search_by_author(author, max_results=10):
    """作者查询（arXiv 无年份字段，结构化查询的一支）。"""
    phrase = str(author or "").strip().replace('"', " ")
    if not phrase:
        return {"entries": []}
    _throttle()
    return search('au:"%s"' % phrase, max_results=max_results)


def safe_name(arxiv_id):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", arxiv_id)


def download_pdf(pdf_url, destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(pdf_url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            data = response.read(MAX_PDF_BYTES + 1)
    except Exception as exc:  # noqa: BLE001
        raise ArxivError("PDF download failed for %s: %r" % (pdf_url, exc)) from exc
    if len(data) > MAX_PDF_BYTES:
        raise ArxivError("PDF too large (> %d bytes): %s" % (MAX_PDF_BYTES, pdf_url))
    if not data.startswith(b"%PDF"):
        raise ArxivError("response is not a PDF: %s" % pdf_url)
    destination.write_bytes(data)
    return destination
