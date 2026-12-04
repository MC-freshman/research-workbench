"""PDF 文本抽取与分块：保留页码定位，供主张级证据绑定使用。"""
from __future__ import annotations

import re
from pathlib import Path


class PdfError(Exception):
    pass


def clean_text(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_pages(pdf_path):
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - 环境缺依赖时的明确报错
        raise PdfError("pypdf is not installed; run: .venv\\Scripts\\python -m pip install -r requirements.txt") from exc
    try:
        reader = PdfReader(str(pdf_path))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:  # noqa: BLE001
                raise PdfError("encrypted PDF: %s" % pdf_path) from exc
        pages = []
        for index, page in enumerate(reader.pages, 1):
            try:
                text = page.extract_text() or ""
            except Exception:  # noqa: BLE001 - 单页解析失败不拖垮整篇
                text = ""
            text = clean_text(text)
            if text:
                pages.append({"page": index, "text": text})
    except PdfError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise PdfError("cannot read PDF %s: %r" % (pdf_path, exc)) from exc
    if not pages:
        raise PdfError("no extractable text (possibly scanned): %s" % pdf_path)
    return pages


def _hard_split(text, max_chars):
    return [text[index:index + max_chars] for index in range(0, len(text), max_chars)]


def _split_text(text, max_chars):
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    pieces = []
    for paragraph in paragraphs:
        if len(paragraph) <= max_chars:
            pieces.append(paragraph)
            continue
        buffer = []
        size = 0
        for sentence in re.split(r"(?<=[.?!。？！])\s+", paragraph):
            if not sentence:
                continue
            if len(sentence) > max_chars:
                if buffer:
                    pieces.append(" ".join(buffer))
                    buffer, size = [], 0
                pieces.extend(_hard_split(sentence, max_chars))
                continue
            if size + len(sentence) > max_chars and buffer:
                pieces.append(" ".join(buffer))
                buffer, size = [], 0
            buffer.append(sentence)
            size += len(sentence)
        if buffer:
            pieces.append(" ".join(buffer))
    return pieces or [text[:max_chars]]


def chunk_pages(pages, max_chars=6000, page_limit=12):
    """把页文本切成块，每块带 [[PAGE n]] 标记；返回 startPage/endPage/pages/text。"""
    selected = [p for p in pages if p.get("text")][:max(1, int(page_limit))]
    chunks = []
    buffer, size = [], 0

    def flush():
        nonlocal buffer, size
        if not buffer:
            return
        chunks.append({
            "startPage": buffer[0]["page"],
            "endPage": buffer[-1]["page"],
            "pages": [item["page"] for item in buffer],
            "text": "\n".join("[[PAGE %d]]\n%s" % (item["page"], item["text"]) for item in buffer),
        })
        buffer, size = [], 0

    for page in selected:
        for piece in _split_text(page["text"], max_chars):
            if size + len(piece) > max_chars and buffer:
                flush()
            buffer.append({"page": page["page"], "text": piece})
            size += len(piece)
    flush()
    return chunks
