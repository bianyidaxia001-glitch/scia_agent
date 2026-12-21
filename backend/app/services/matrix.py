"""文献矩阵（P1，2026-12-16）。

## 它是什么

用户勾 10 篇文献 → 一张表（**7 列**）：**文献 | 作者（年份）| 研究对象 | 数据 | 方法 |
结论 | 不足**。写综述前手抄的那张表，由它代替。

## 与综述抽取表（`review_extract`）的区别

| | 综述抽取表（B4-1） | 文献矩阵（这里） |
|---|---|---|
| 入口 | 生成综述的副产物 | 独立入口，只勾文献 |
| 原料 | RAG 检索到的**片段**（带 [K] 编号） | 只有**摘要**（+ 已入库的全文首段，如果有的用） |
| 列 | 用户配的 4–6 个维度 | 固定 5 个内容列 + 2 个题录列（文献、作者（年份）） |
| 耗时 | 1–2 分钟（要生成综述正文） | 一次模型调用（≤ 20 篇一批） |

不复用它的原因：抽取表依赖片段的编号登记表，而「只勾文献、不检索」是这里
的核心诉求 —— 不该为了借一张表把整个 RAG 链路拖进来。

## 不编造的三条硬约束（验收口径）

1. **没有摘要的文献不进模型**：`documents.abstract` 为空（演示库 56/337 篇）→
   整行 `status=no_source`、单元格空，`note` 写明「这篇只有题录、没有摘要」。
   不是「模型说没提」，是「我们没给它材料」—— 两种状态**分开**（`no_source`
   vs `not_reported`），读表的人分得清。
2. **模型说「资料不足」就是空**：归一成 `{"text": "", "status": "not_reported"}`，
   界面显示「—」，不把「资料不足」四个字当内容填进格子里。
3. **模型漏返回的行**：整行 `not_reported` + `note` 说明「模型未返回这篇」，
   不补、不猜。

## 排序：行的顺序 = 用户勾的顺序

`doc_ids` 传进来的顺序就是行序（`library.get_visible` 按传入顺序逐个取）。
用户按「最重要那篇放最上面」勾过，别擅自改成按年份或按标题。

## 超长摘要

摘要超过 `MAX_ABSTRACT_CHARS` 截断（尾部加「…」）。20 篇 × 1200 字 ≈ 2.4 万字，
对一次 4000 token 输出的 `chat_json` 是合理输入；不截的话一篇 1 万字的摘要
就能把整批挤爆 context。
"""

from __future__ import annotations

import io
import logging
import re
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.chunk import DocumentChunk
from app.models.document import Document
from app.models.matrix import (
    MATRIX_FAILED,
    MATRIX_GENERATING,
    MATRIX_READY,
    DocMatrix,
    new_row,
)
from app.models.user import User, utcnow
from app.services import library, prompt_store
from app.services.llm import LLMError, chat_json

logger = logging.getLogger(__name__)

#: 5 个内容维度。顺序即列序（题录三列在 `to_docx` / 前端里排在这 5 列之前）。
DIMENSIONS: tuple[str, ...] = ("研究对象", "数据", "方法", "结论", "不足")

#: 一份矩阵最多几篇。再多一次模型调用会被截断（`chat_json` max_tokens=4000），
#: 且表格在屏幕上也不横向可读。
MAX_DOCS = 20

#: 单元格正文上限。提示词要求 40 字，这里留 5 倍余量接住不听话的输出。
MAX_CELL_CHARS = 200

#: 单篇摘要进提示词时的上限（字符）。
MAX_ABSTRACT_CHARS = 1200

#: 单元格状态（唯一词汇表，前后端与导出一致）。
CELL_OK = "ok"
CELL_NOT_REPORTED = "not_reported"
CELL_NO_SOURCE = "no_source"
CELL_EDITED = "edited"

#: 「这篇没写」的各种说法（模型会漂移：资料不足 → 未提及 → 不详）。
_NOT_REPORTED_MARKERS = ("资料不足", "未提及", "没有提及", "未报告", "未说明", "未涉及", "不详")
_NOT_REPORTED_EXACT = {"无", "—", "-", "N/A", "n/a", "NA", "未知", "不详"}


# ---------------------------------------------------------------------------
# 单元格规整
# ---------------------------------------------------------------------------


def _is_not_reported(text: str) -> bool:
    """单元格是否表示「这篇摘要没写这个维度」。

    长句里出现「未提及」不算（「该文未提及温度场，但给出了应力分布」是一句
    有内容的结论），只有**短句**才当空值 —— 与 review_extract 同一判据。
    """
    bare = text.strip(" 　，,。.;；:：")
    if bare == "":
        return True
    if bare in _NOT_REPORTED_EXACT:
        return True
    return len(bare) <= 8 and any(marker in bare for marker in _NOT_REPORTED_MARKERS)


def _normalize_cell(raw: Any) -> dict[str, str]:
    """把模型（或用户）给的一个值规整成 `{text, status}`。"""
    text = raw if isinstance(raw, str) else ("" if raw is None else str(raw))
    text = re.sub(r"\s+", " ", text).strip()
    if _is_not_reported(text):
        return {"text": "", "status": CELL_NOT_REPORTED}
    if len(text) > MAX_CELL_CHARS:
        text = text[:MAX_CELL_CHARS] + "…"
    return {"text": text, "status": CELL_OK}


def _blank_cells(dimensions: list[str], status: str) -> dict[str, dict[str, str]]:
    return {dim: {"text": "", "status": status} for dim in dimensions}


# ---------------------------------------------------------------------------
# 创建 / 填充
# ---------------------------------------------------------------------------


def _compose_document_text(
    abstract_raw: Any, first_chunk_raw: Any
) -> tuple[str, str]:
    """把「摘要原文 + 首块原文」拼成 (材料, 来源标记)。纯函数，不碰库。

    来源标记：`abstract` / `abstract+fulltext` / `""`（都没有）。
    """
    abstract = str(abstract_raw or "").strip()
    chunk = str(first_chunk_raw or "").strip()
    if abstract and chunk:
        material = f"{abstract}\n【全文开头】{chunk}"
        source = "abstract+fulltext"
    elif abstract:
        material = abstract
        source = "abstract"
    else:
        material = chunk
        source = "fulltext" if chunk else ""
    if len(material) > MAX_ABSTRACT_CHARS:
        material = material[:MAX_ABSTRACT_CHARS] + "…"
    return material, source


def _first_chunks(db: Session, document_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """批量取每篇文献的首个全文分块（`chunk_index` 最小的一条）。

    2026-12-21（全面检查 P3-8）：原来 `_document_text` 里每篇一条
    `SELECT text ... ORDER BY chunk_index LIMIT 1`，20 篇矩阵就是 20 条查询
    （建矩阵 + 填矩阵各一遍）。改成一条分组子查询取回全部首块。
    """
    if not document_ids:
        return {}
    first = (
        select(
            DocumentChunk.document_id.label("document_id"),
            func.min(DocumentChunk.chunk_index).label("min_index"),
        )
        .where(DocumentChunk.document_id.in_(document_ids))
        .group_by(DocumentChunk.document_id)
        .subquery()
    )
    rows = db.execute(
        select(DocumentChunk.document_id, DocumentChunk.text).join(
            first,
            (DocumentChunk.document_id == first.c.document_id)
            & (DocumentChunk.chunk_index == first.c.min_index),
        )
    ).all()
    return {row[0]: (row[1] or "") for row in rows}


def _document_text(db: Session, document: Document) -> tuple[str, str]:
    """单个文献的 (材料, 来源标记)。批量场景请用 `_compose_document_text` + `_first_chunks`。"""
    first_chunk = db.scalar(
        select(DocumentChunk.text)
        .where(DocumentChunk.document_id == document.id)
        .order_by(DocumentChunk.chunk_index.asc())
        .limit(1)
    )
    return _compose_document_text(document.abstract, first_chunk)


def _collect_documents(db: Session, owner: User, doc_ids: list[str]) -> list[Document]:
    """按传入顺序取文献（去重）。不可见按 `library.get_visible` 的口径 → 404。"""
    if not doc_ids:
        raise ApiError(400, "NO_DOCUMENTS", "请至少选择 1 篇文献")
    if len(doc_ids) > MAX_DOCS:
        raise ApiError(422, "TOO_MANY_DOCUMENTS", f"一次最多 {MAX_DOCS} 篇文献")
    seen: set[str] = set()
    keys: list[uuid.UUID] = []
    for raw_id in doc_ids:
        key = str(raw_id)
        if key in seen:
            continue
        seen.add(key)
        try:
            keys.append(uuid.UUID(key))
        except (ValueError, AttributeError):
            raise ApiError(404, "DOCUMENT_NOT_FOUND", "文献不存在或您无权访问") from None
    # 2026-12-21（P3-8）：一次 in_() 取回全部，再按传入顺序做可见性判定，
    # 不再逐篇 db.get（原 `library.get_visible` 在循环里 → 20 篇 20 次查询）。
    # 不可见 / 不存在的处理口径与原逐个 get_visible 完全一致：按 404 处理。
    found = {
        doc.id: doc
        for doc in db.scalars(
            select(Document).where(Document.id.in_(keys))
        ).all()
    }
    docs: list[Document] = []
    for doc_uuid in keys:
        doc = found.get(doc_uuid)
        if doc is None or not library.is_visible(owner, doc):
            raise ApiError(404, "DOCUMENT_NOT_FOUND", "文献不存在或您无权访问")
        docs.append(doc)
    return docs


def create_matrix(
    db: Session,
    *,
    owner: User,
    doc_ids: list[str],
    title: str | None = None,
) -> DocMatrix:
    """建一条 generating 状态的矩阵（空壳 + 行的题录），等 `fill_matrix` 填格。"""
    docs = _collect_documents(db, owner, doc_ids)
    dims = list(DIMENSIONS)
    chunks = _first_chunks(db, [doc.id for doc in docs])
    rows: list[dict[str, Any]] = []
    for doc in docs:
        material, source = _compose_document_text(doc.abstract, chunks.get(doc.id))
        row = new_row(
            document_id=str(doc.id),
            title=doc.title,
            authors=list(doc.authors or []),
            year=doc.year,
            venue=doc.venue,
            has_abstract=source != "",
        )
        row["material_source"] = source
        row["text_len"] = len(material)
        row["cells"] = _blank_cells(dims, CELL_NO_SOURCE if source == "" else CELL_NOT_REPORTED)
        if source == "":
            row["note"] = "这篇只有题录、没有摘要，未参与抽取（格子留空，不是模型没写）"
        rows.append(row)

    name = (title or "").strip()
    if not name:
        if len(docs) == 1:
            name = f"矩阵：{docs[0].title[:40]}"
        else:
            name = f"矩阵：{docs[0].title[:24]} 等 {len(docs)} 篇"

    matrix = DocMatrix(
        owner_id=owner.id,
        title=name[:256],
        doc_count=len(docs),
        dimensions=dims,
        rows=rows,
        status=MATRIX_GENERATING,
    )
    db.add(matrix)
    db.commit()
    db.refresh(matrix)
    return matrix


def _build_documents_block(rows: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for number, row in enumerate(rows, start=1):
        year = f"（{row.get('year')}）" if row.get("year") else ""
        lines.append(f"{number}. {row.get('title') or ''}{year}")
    return "\n".join(lines)


def _build_abstracts_block(rows: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    for number, (row, material) in enumerate(rows, start=1):
        blocks.append(f"### 文献 {number}：{row.get('title') or ''}\n{material}")
    blocks.append("")
    return "\n\n".join(blocks).strip()


def fill_matrix(db: Session, matrix: DocMatrix, *, llm_client=None) -> DocMatrix:
    """调一次模型填格；没有摘要的行保持 `no_source` 不动。

    失败（模型未配置 / 调用报错 / 返回不可解析）→ `status=failed` + `error`，
    然后抛 `ApiError`（500 或 502），由调用方（job 或同步 API）处理。
    """
    dims = list(matrix.dimensions or DIMENSIONS)
    rows = [dict(row) for row in (matrix.rows or [])]

    # 2026-12-21（P3-8）：先把本批行的文献与首块各自一次批量取回（原来是循环里
    # 逐行 db.get(Document) + _document_text 再查一次分块 → 每行 2 条查询）。
    row_ids: list[uuid.UUID] = []
    for row in rows:
        if not row.get("has_abstract"):
            continue
        try:
            row_ids.append(uuid.UUID(str(row["document_id"])))
        except (ValueError, TypeError):
            continue
    docs_by_id = (
        {
            doc.id: doc
            for doc in db.scalars(
                select(Document).where(Document.id.in_(row_ids))
            ).all()
        }
        if row_ids
        else {}
    )
    chunks_by_id = _first_chunks(db, row_ids)

    pending: list[tuple[int, dict[str, Any], str]] = []
    for index, row in enumerate(rows):
        if not row.get("has_abstract"):
            continue
        try:
            doc_id = uuid.UUID(str(row["document_id"]))
        except (ValueError, TypeError):
            continue
        document = docs_by_id.get(doc_id)
        if document is None:
            continue
        material, _source = _compose_document_text(
            document.abstract, chunks_by_id.get(doc_id)
        )
        if material.strip() == "":
            row["has_abstract"] = False
            row["note"] = "这篇的摘要为空，未参与抽取（格子留空，不是模型没写）"
            row["cells"] = _blank_cells(dims, CELL_NO_SOURCE)
            continue
        pending.append((index, row, material))

    if not pending:
        # 全是无摘要文献：不调模型（没必要花 token，也没有可抽的东西）
        matrix.rows = rows
        matrix.status = MATRIX_READY
        matrix.error = None
        matrix.updated_at = utcnow()
        db.commit()
        db.refresh(matrix)
        return matrix

    system = prompt_store.load("matrix-extract", "system")
    user = prompt_store.load("matrix-extract", "user").format(
        dimensions="、".join(dims),
        documents=_build_documents_block([item[1] for item in pending]),
        abstracts=_build_abstracts_block([(item[1], item[2]) for item in pending]),
    )

    try:
        payload, model_name = chat_json(
            system=system, user=user, client=llm_client, max_tokens=4000
        )
    except LLMError as exc:
        matrix.status = MATRIX_FAILED
        matrix.error = f"模型调用失败：{exc}"
        matrix.updated_at = utcnow()
        db.commit()
        raise ApiError(502, "LLM_FAILED", f"模型调用失败：{exc}") from exc
    except Exception as exc:  # noqa: BLE001 - 任何模型侧异常都落到 failed，不留半截
        logger.exception("文献矩阵抽取失败 id=%s", matrix.id)
        matrix.status = MATRIX_FAILED
        matrix.error = f"抽取过程出错：{exc}"
        matrix.updated_at = utcnow()
        db.commit()
        raise ApiError(500, "MATRIX_FAILED", f"抽取过程出错：{exc}") from exc

    by_index: dict[int, dict[str, Any]] = {}
    raw_rows = payload.get("rows") if isinstance(payload, dict) else None
    for item in raw_rows if isinstance(raw_rows, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            number = int(item.get("document"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        cells = item.get("cells")
        if isinstance(cells, dict):
            by_index[number] = cells

    for number, (index, row, _material) in enumerate(pending, start=1):
        returned = by_index.get(number)
        cells: dict[str, dict[str, str]] = {}
        for dim in dims:
            if returned is None:
                cells[dim] = {"text": "", "status": CELL_NOT_REPORTED}
            else:
                cells[dim] = _normalize_cell(returned.get(dim))
        row["cells"] = cells
        if returned is None:
            row["note"] = row.get("note") or "模型未返回这篇的抽取结果，可重新生成"
        elif all(cell["status"] == CELL_NOT_REPORTED for cell in cells.values()) and not row.get("note"):
            # 模型读到了材料但一格都没抽出来 —— 实测有一种情况：这篇的「全文」
            # 只是一个 163 字的题录块（标题 + 作者 + 期刊 + 年份），没有摘要。
            # 给一句话说清，免得用户以为是模型坏了。
            row["note"] = "这篇的材料里只有题录信息，没有可抽的摘要或正文"
        rows[index] = row

    matrix.rows = rows
    matrix.model = model_name
    matrix.prompt_version = prompt_store.version_of("matrix-extract")
    matrix.status = MATRIX_READY
    matrix.error = None
    matrix.updated_at = utcnow()
    db.commit()
    db.refresh(matrix)
    return matrix


# ---------------------------------------------------------------------------
# 编辑 / 序列化 / 导出
# ---------------------------------------------------------------------------


def update_cell(
    db: Session, matrix: DocMatrix, *, document_id: str, dimension: str, text: str
) -> DocMatrix:
    """人工改一格（覆盖语义）。空串 → status=edited + 空文本（界面显示「—」）。"""
    dims = list(matrix.dimensions or [])
    if dimension not in dims:
        raise ApiError(422, "UNKNOWN_DIMENSION", f"没有这一列：{dimension}")
    rows = [dict(row) for row in (matrix.rows or [])]
    target = next((row for row in rows if str(row.get("document_id")) == str(document_id)), None)
    if target is None:
        raise ApiError(404, "ROW_NOT_FOUND", "这篇文献不在矩阵里")
    cells = dict(target.get("cells") or {})
    value = re.sub(r"\s+", " ", text or "").strip()
    if len(value) > MAX_CELL_CHARS:
        value = value[:MAX_CELL_CHARS] + "…"
    cells[dimension] = {"text": value, "status": CELL_EDITED}
    target["cells"] = cells
    matrix.rows = rows
    matrix.updated_at = utcnow()
    db.commit()
    db.refresh(matrix)
    return matrix


def _serialize_row(row: dict[str, Any], dims: list[str]) -> dict[str, Any]:
    cells = row.get("cells") or {}
    return {
        "document_id": str(row.get("document_id") or ""),
        "title": str(row.get("title") or ""),
        "authors": list(row.get("authors") or []),
        "year": row.get("year"),
        "venue": row.get("venue"),
        "has_source": bool(row.get("has_abstract")),
        "note": str(row.get("note") or ""),
        "cells": {dim: (cells.get(dim) or {"text": "", "status": CELL_NOT_REPORTED}) for dim in dims},
    }


def serialize(matrix: DocMatrix) -> dict[str, Any]:
    """给 API 的详情字典。"""
    dims = list(matrix.dimensions or DIMENSIONS)
    rows = [_serialize_row(row, dims) for row in (matrix.rows or []) if isinstance(row, dict)]
    return {
        "id": str(matrix.id),
        "title": matrix.title,
        "doc_count": matrix.doc_count,
        "dimensions": dims,
        "rows": rows,
        "status": matrix.status,
        "error": matrix.error,
        "model": matrix.model,
        "prompt_version": matrix.prompt_version,
        "created_at": matrix.created_at,
        "updated_at": matrix.updated_at,
    }


def summary_of(matrix: DocMatrix) -> dict[str, Any]:
    return {
        "id": str(matrix.id),
        "title": matrix.title,
        "doc_count": matrix.doc_count,
        "status": matrix.status,
        "model": matrix.model,
        "created_at": matrix.created_at,
        "updated_at": matrix.updated_at,
    }


def _docx_set_east_asian(style, font_name: str) -> None:
    from docx.oxml.ns import qn

    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), font_name)


def _cell_text(cell: dict[str, Any] | None) -> str:
    text = str((cell or {}).get("text") or "").strip()
    return text if text else "—"


def _authors_of(row: dict[str, Any]) -> str:
    authors = [str(item) for item in (row.get("authors") or []) if str(item).strip()]
    if not authors:
        return "—"
    if len(authors) <= 2:
        return "，".join(authors)
    return f"{authors[0]} 等"


def _author_year_of(row: dict[str, Any]) -> str:
    """「作者（年份）」一列：张三 等（2021）。没作者只有年份时只写年份。"""
    who = _authors_of(row)
    year = row.get("year")
    if who == "—":
        return str(year) if year else "—"
    return f"{who}（{year}）" if year else who


def to_docx(matrix: DocMatrix) -> bytes:
    """导出 Word：一行题注 + 一张表（题录 3 列 + 内容 5 列）。

    表格样式用 `Table Grid`（Word 默认细线框）—— 不定义自定义样式，
    在 WPS / Word / LibreOffice 里打开一致。
    """
    from docx import Document as DocxDocument
    from docx.shared import Pt

    dims = list(matrix.dimensions or DIMENSIONS)
    rows = [row for row in (matrix.rows or []) if isinstance(row, dict)]

    document = DocxDocument()
    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(10.5)
    _docx_set_east_asian(normal, "宋体")

    document.add_heading(str(matrix.title), level=0)
    meta = f"文献 {matrix.doc_count} 篇"
    if matrix.model:
        meta += f"｜模型 {matrix.model}"
    if matrix.prompt_version:
        meta += f"｜提示词 {matrix.prompt_version}"
    document.add_paragraph(meta)
    document.add_paragraph(
        "说明：单元格来自各篇摘要（或全文开头）的抽取；「—」表示摘要未提及或该篇无摘要。"
    )

    # 7 列：文献 | 作者（年份）| 5 个内容列。
    # 第一列放**标题**而不是「作者 + 年份」分开两列 —— 没有标题的话，
    # 导出到 Word 的每一行只认得作者，读的人不知道是哪一篇。
    headers = ["文献", "作者（年份）", *dims]
    table = document.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    for index, header in enumerate(headers):
        table.rows[0].cells[index].text = header

    for row in rows:
        cells = row.get("cells") or {}
        values = [
            str(row.get("title") or "—"),
            _author_year_of(row),
            *[_cell_text(cells.get(dim)) for dim in dims],
        ]
        new_row_cells = table.add_row().cells
        for index, value in enumerate(values):
            new_row_cells[index].text = value

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
