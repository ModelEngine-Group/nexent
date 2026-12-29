# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Isolated POC PDF and Word fixtures. Run with a fresh AIDP_MOCK_STATE_FILE."""

from __future__ import annotations

import io
import json
import os
import uuid
from typing import Annotated

from docx import Document
from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from reportlab.pdfgen.canvas import Canvas

from test.ext_components.aidp.mock_servers import aidp_mgmt_mock_server as base

app = FastAPI()
ROOT = base._KB_PREFIX
Auth = Annotated[str | None, Header()]
FORMATS = {1: "pdf", 2: "pdf", 3: "pdf", 4: "docx", 5: "doc", 6: "docx"}
PAGES = [
    "Overview", "Scope", "Roles", "Source files", "Document layout", "Headings",
    "Tables", "Ingestion", "Quality checks", "Search", "Review", "Version history",
]


def _pdf() -> bytes:
    buffer = io.BytesIO()
    doc = Canvas(buffer, pagesize=(595, 842), invariant=True)
    for i, title in enumerate(PAGES):
        doc.setFillColorRGB(0, 0.32, 0.64)
        doc.setFont("Helvetica-Bold", 15)
        doc.drawString(55, 782, "Knowledge Base Handbook")
        doc.drawRightString(540, 782, f"Page {i+1}")
        doc.line(55, 760, 540, 760)
        doc.setFillColorRGB(0.1, 0.1, 0.1)
        doc.setFont("Helvetica-Bold", 24)
        doc.drawString(55, 705, f"{i+1}. {title}")
        for part in range(4):
            if i == 5 and part == 2:
                doc.setFont("Helvetica-Bold", 19)
                doc.drawString(55, 408, "6.2 Subheadings")
            doc.setFont("Helvetica", 14)
            doc.drawString(55, 650 - part * 142, _text(i, part))
            doc.drawString(55, 624 - part * 142, "Check the original page and its associated document section.")
        doc.showPage()
    doc.save()
    return buffer.getvalue()


def _text(page, part):
    return f"{PAGES[page]} / Example {page*4+part+1}: source paragraph {part+1} on page {page+1}."


def _word_text(index: int, part: int) -> str:
    return f"{PAGES[index]} / Example {index*4+part+1}: Check the original section and its supporting material."


def _docx() -> bytes:
    buffer = io.BytesIO()
    document = Document()
    for index, title in enumerate(PAGES):
        if index:
            document.add_page_break()
        document.add_heading(title, level=1)
        for part in range(4):
            if index == 5 and part == 2:
                document.add_heading("Subheadings", level=2)
            document.add_paragraph(_word_text(index, part))
    document.add_heading("Appendix", level=1)
    document.save(buffer)
    return buffer.getvalue()


def _anchors(index: int, kind: int, offset: int) -> dict:
    page, part = divmod(offset, 4)
    node = "6b" if page == 5 and part >= 2 else f"n{page+1}"
    word = FORMATS[kind] != "pdf"
    pages = [page] if kind in (1, 2) else []
    metadata = {"node_ids": [] if kind in (2, 6) else [node]}
    if word and offset == 39:
        # A missing node association tests fallback to the direct ID range.
        metadata = {}
    if pages:
        metadata["page_index"] = pages
    return {
        "file_uuid": str(uuid.UUID(int=kind)),
        "chunk_id": index + offset * 3,
        "chunk_text": _word_text(page, part) if word else _text(page, part) + " Check the original page and its associated document section.",
        "file_name": f"handbook-{kind}.{FORMATS[kind]}", "file_url": "null", "chunk_type": "text",
        "page_ids": pages, "metadata_json": {}, "tag": [],
        "metadata": metadata,
    }


@app.put(ROOT)
def create(body: base.CreateKbBody, authorization: Auth = None):
    """Provide the fixtures in a run-owned numeric knowledge base."""
    base._check_auth(authorization)
    result = base.create_knowledge_base(body, authorization)
    if result.status_code != 200:
        return result
    old = json.loads(result.body)["kds_id"]
    kds_id = str(uuid.uuid4().int % 1000000000 + 1)
    kb = base._KNOWLEDGE_BASES.pop(old)
    kb.update(kds_id=kds_id, summary_enable=True, summary_preview=True)
    base._KNOWLEDGE_BASES[kds_id] = kb
    docs = base._DOCUMENTS_BY_KB[kds_id] = base._DOCUMENTS_BY_KB.pop(old)
    chunks = base._DOCUMENT_CHUNKS_BY_KB[kds_id] = []
    pdf, docx = _pdf(), _docx()
    for kind, extension in FORMATS.items():
        file_id = str(uuid.UUID(int=kind))
        # The base mock serves converted PDF bytes for legacy .doc previews.
        payload = pdf if extension == "pdf" else docx
        base._DOCUMENT_PAYLOADS[file_id] = payload
        docs.append({
            "file_uuid": file_id, "file_name": f"handbook-{kind}.{extension}", "file_type": extension,
            "file_ino_no": kind, "file_size": len(payload), "file_status": 4,
            "create_time": kb["create_time"], "_summary_status": "success",
            "_summary_text": "This document describes how to prepare and review a knowledge base.",
        })
        base._DOCUMENT_CHUNK_GENERATED_FILES.add(f"{kds_id}:{file_id}")
        chunks.extend(_anchors(kind * 1000, kind, i) for i in range(len(PAGES)*4))
        if kind == 4:
            chunks.append({**chunks[-1], "chunk_id": 4144, "chunk_text": "Manually appended note.", "metadata": {}})
    base._save_state()
    return kb


@app.get(f"{ROOT}/{{kds_id}}/KnowledgeFiles/{{file_uuid}}/Structure")
def structure(kds_id: str, file_uuid: uuid.UUID, authorization: Auth = None):
    base._check_auth(authorization)
    rows = base._file_chunks(kds_id, str(file_uuid))
    if not rows:
        return JSONResponse({"error": {"code": 1001, "message": "Query document structure failed", "details": []}}, 500)
    pages = file_uuid.int in (1, 2)
    if file_uuid.int in (2, 6):
        return {"page_available": pages, "nodes": []}
    nodes = []

    def add(key, parent, title, level, first, last):
        nodes.append({
            "node_id": key, "parent_id": parent, "title": title, "level": level,
            "node_type": ["", "chapter", "section", "article"][level],
            "page_index": first // 4 if pages else None, "page_end_index": last // 4 if pages else None,
            "first_chunk_id": rows[first]["chunk_id"] if level == 3 else None,
            "last_chunk_id": rows[last]["chunk_id"] if level == 3 else None,
            "subtree_first_chunk_id": rows[first]["chunk_id"], "subtree_last_chunk_id": rows[last]["chunk_id"],
        })

    for i, title in enumerate(PAGES):
        if i % 6 == 0:
            add(f"c{i//6}", None, ["Preparation", "Publishing"][i//6], 1, i*4, i*4+23)
        if i % 3 == 0:
            add(f"s{i//3}", f"c{i//6}", ["Basics", "Structure", "Processing", "Retrieval"][i//3], 2, i*4, i*4+11)
        add(f"n{i+1}", f"s{i//3}", title, 3, i*4, i*4 + (1 if i == 5 else 3))
        if i == 5:
            add("6b", "s1", "Subheadings", 3, 22, 23)
    if file_uuid.int in (4, 5):
        nodes.append({
            "node_id": "empty", "parent_id": None, "title": "Appendix", "level": 1,
            "node_type": "chapter", "page_index": None, "page_end_index": None,
            "first_chunk_id": None, "last_chunk_id": None,
            "subtree_first_chunk_id": None, "subtree_last_chunk_id": None,
        })
    return {"page_available": pages, "nodes": nodes}


class Locator(BaseModel):
    file_uuid: uuid.UUID
    page_id: int = Field(strict=True, gt=0)


@app.post(f"{ROOT}/{{kds_id}}/Chunks/Locate")
def locate(kds_id: str, body: Locator, authorization: Auth = None):
    base._check_auth(authorization)
    rows = base._file_chunks(kds_id, str(body.file_uuid))
    if not rows:
        return JSONResponse({"error": {"code": 1012, "message": "File not found", "details": []}}, 404)
    for offset, chunk in enumerate(rows):
        if body.page_id - 1 in chunk["page_ids"]:
            return {"value": {**base._public_chunk(chunk), "offset": offset}}
    return {"value": None}


@app.get(f"{ROOT}/{{kds_id}}/Chunks/{{chunk_id:int}}")
def detail(kds_id: str, chunk_id: int, authorization: Auth = None):
    base._check_auth(authorization)
    for chunk in base._DOCUMENT_CHUNKS_BY_KB.get(kds_id, []):
        if chunk["chunk_id"] == chunk_id:
            rows = base._file_chunks(kds_id, chunk["file_uuid"])
            return {**base._public_chunk(chunk), "offset": rows.index(chunk)}
    return JSONResponse({"error": {"code": 1012, "message": "Chunk not found", "details": []}}, 404)


app.mount("/", base.app)

if __name__ == "__main__":
    import uvicorn

    if not os.environ.get("AIDP_MOCK_STATE_FILE"):
        raise SystemExit("Set an isolated AIDP_MOCK_STATE_FILE")
    uvicorn.run(app, host="127.0.0.1", port=30081)
