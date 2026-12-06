"""文献标注接口（B3-14）：高亮 / 下划线 / 删除线 / 区域框 / 便签。

## 权限口径（与文献本身分开）

| 动作 | 要求 |
|---|---|
| 读这篇文献 | `library.get_visible`（自己的 + 团队可见 + 公开） |
| 看标注 | 只看**自己的** |
| 建 / 改 / 删标注 | 文献可见即可 —— 别人的文献上也能做我自己的批注 |

第三条是有意的：读别人的论文时划线做笔记是最正常的用法。
但**标注只属于我**：别人的标注不会出现在我的页面上，我不会因为「别人高亮过」
就看到一堆陌生标记，也看不到别人的想法。

「文献不可见」统一 404（与文献详情同口径），「标注不是我的」也 404 而不是 403 ——
403 等于告诉对方「这个 id 存在」，而标注 id 是可枚举的 uuid，没必要确认它的存在。
"""

from __future__ import annotations

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.annotation import DocumentAnnotation
from app.models.audit import AuditAction
from app.models.user import User
from app.schemas.annotation import (
    AnnotationCreate,
    AnnotationList,
    AnnotationNoteResult,
    AnnotationPublic,
    AnnotationUpdate,
)
from app.schemas.note import NotePublic
from app.services import annotation_export, library, notes
from app.services.audit import record_audit

router = APIRouter(prefix="/library", tags=["文献标注"])


def _own(db: Session, user: User, annotation_id: uuid.UUID) -> DocumentAnnotation:
    """取一条**我自己的**标注。别人的一律 404（理由见模块 docstring）。"""
    row = db.get(DocumentAnnotation, annotation_id)
    if row is None or row.owner_id != user.id:
        raise ApiError(404, "ANNOTATION_NOT_FOUND", "标注不存在")
    return row


def _my_annotations(
    db: Session, user: User, document_id: uuid.UUID, *, page: int | None = None
) -> list[DocumentAnnotation]:
    """某篇文献下**我的**标注，按页升序、同页按创建时间。

    列表与导出共用同一口径：两处各写一份 `order_by` 的话，
    导出文件的顺序迟早和侧栏不一致（侧栏改了排序，文件没跟上）。
    """
    conditions = [
        DocumentAnnotation.document_id == document_id,
        DocumentAnnotation.owner_id == user.id,
    ]
    if page is not None:
        conditions.append(DocumentAnnotation.page == page)
    return list(
        db.scalars(
            select(DocumentAnnotation)
            .where(*conditions)
            .order_by(DocumentAnnotation.page.asc(), DocumentAnnotation.created_at.asc())
        ).all()
    )


@router.get(
    "/documents/{document_id}/annotations",
    response_model=AnnotationList,
    summary="某篇文献下我的标注（B3-14）",
)
def list_annotations(
    document_id: uuid.UUID,
    page: int | None = Query(default=None, ge=1, description="只看某一页；不传返回全部"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnnotationList:
    """按页升序返回。**不返回别人的标注**（标注是个人批注）。"""
    library.get_visible(db, current_user, document_id)

    conditions = [
        DocumentAnnotation.document_id == document_id,
        DocumentAnnotation.owner_id == current_user.id,
    ]
    if page is not None:
        conditions.append(DocumentAnnotation.page == page)

    total = db.scalar(select(func.count()).select_from(DocumentAnnotation).where(*conditions)) or 0
    rows = _my_annotations(db, current_user, document_id, page=page)
    return AnnotationList(
        items=[AnnotationPublic.model_validate(row) for row in rows], total=total
    )


@router.post(
    "/documents/{document_id}/annotations",
    response_model=AnnotationPublic,
    status_code=201,
    summary="新建标注（B3-14）",
)
def create_annotation(
    document_id: uuid.UUID,
    payload: AnnotationCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnnotationPublic:
    """在**可见**的文献上建一条自己的标注。

    页码上界不按 PDF 实际页数校验：那要读一次文件（几 MB），
    而标注是「凭记忆回到原文」的辅助物，页码错了最多是点不开，
    为它付一次文件解析不值得。真要校验放在前端（它手里已有 pageCount）。
    """
    library.get_visible(db, current_user, document_id)

    row = DocumentAnnotation(
        document_id=document_id,
        owner_id=current_user.id,
        page=payload.page,
        kind=payload.kind.value,
        color=payload.color.value,
        rects=[rect.model_dump() for rect in payload.rects],
        text=payload.text,
        comment=payload.comment,
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    record_audit(
        db,
        action=AuditAction.document_annotation_create,
        actor=current_user,
        target_type="document",
        target_id=document_id,
        detail={"annotation_id": str(row.id), "page": row.page, "kind": row.kind},
        request=request,
    )
    return AnnotationPublic.model_validate(row)


@router.patch(
    "/annotations/{annotation_id}",
    response_model=AnnotationPublic,
    summary="改标注的颜色 / 备注（B3-14）",
)
def update_annotation(
    annotation_id: uuid.UUID,
    payload: AnnotationUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnnotationPublic:
    """只允许改颜色与备注。

    位置 / 页码 / 形态不可改：拖一下矩形就静默改锚点，会让侧栏的「第 3 页」
    与图上位置对不上。要挪就删掉重画。

    `exclude_unset` 而不是「None 就跳过」：`comment: null` 是**清空备注**这个
    明确意图，而「没传」是「不改」。两者在 pydantic 里都是 `None`，只靠值分不开。
    """
    row = _own(db, current_user, annotation_id)
    changes = payload.model_dump(exclude_unset=True)
    if "color" in changes and changes["color"] is not None:
        row.color = changes["color"].value if hasattr(changes["color"], "value") else changes["color"]
    if "comment" in changes:
        row.comment = (changes["comment"] or "").strip() or None
    db.commit()
    db.refresh(row)

    record_audit(
        db,
        action=AuditAction.document_annotation_update,
        actor=current_user,
        target_type="document",
        target_id=row.document_id,
        detail={"annotation_id": str(row.id), "fields": sorted(changes)},
        request=request,
    )
    return AnnotationPublic.model_validate(row)


@router.get(
    "/documents/{document_id}/annotations/export",
    summary="导出标注为 Markdown（B3-16）",
    response_class=Response,
)
def export_annotations(
    document_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """把这篇文献下**我的**标注导成 `.md` 文件。

    - 文件名走 RFC 5987（`filename*=UTF-8''...`），否则中文标题在部分浏览器下乱码；
    - 只导出自己的标注：标注是个人批注，别人的高亮不在我的页面上，也不该进我的文件；
    - **一条都没有时 422 而不是回一个空文件**：空文件下载下来是一个 0 字节日志，
      用户会以为导出坏了（真正的原因是他还没划任何东西）。
    """
    document = library.get_visible(db, current_user, document_id)
    rows = _my_annotations(db, current_user, document_id)
    if not rows:
        raise ApiError(422, "NO_ANNOTATIONS", "这篇文献还没有标注，先在原文里划一段再来导出")

    markdown = annotation_export.build_markdown(document, rows)
    filename = annotation_export.export_filename(document)

    record_audit(
        db,
        action=AuditAction.document_annotation_export,
        actor=current_user,
        target_type="document",
        target_id=document_id,
        detail={"count": len(rows), "chars": len(markdown), "format": "markdown"},
        request=request,
    )

    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}"},
    )


@router.post(
    "/documents/{document_id}/annotations/to-note",
    response_model=AnnotationNoteResult,
    status_code=201,
    summary="把标注汇总存为文献笔记（B3-16）",
)
def save_annotations_as_note(
    document_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnnotationNoteResult:
    """把与「导出 MD」**完全相同**的 Markdown 存成一条 `DocumentNote`。

    ## 为什么不设 `paragraph_index`

    `DocumentNote` 靠 `paragraph_index` 区分「阅读摘录」与「问答沉淀」。
    标注汇总是**跨页**的，没有唯一段落号；随便填一个会让这条笔记
    在「我的痕迹」里显示成「第 N 段」，点定位时跳到一段毫不相干的正文。
    所以它按「笔记」存（`paragraph_index` 为空），不伪装成摘录。

    ## 超长时按整条截断

    见 `services.annotation_export.clamp_for_note`：笔记有 20000 字上限，
    丢的是整条标注并在文末写明，不切半条。
    """
    document = library.get_visible(db, current_user, document_id)
    rows = _my_annotations(db, current_user, document_id)
    if not rows:
        raise ApiError(422, "NO_ANNOTATIONS", "这篇文献还没有标注，先在原文里划一段再来存档")

    digest = annotation_export.render(document, rows)
    content, included = annotation_export.clamp_for_note(digest)
    note = notes.create_note(
        db,
        user=current_user,
        document_id=document.id,
        content=content,
        title=annotation_export.note_title(document),
    )

    record_audit(
        db,
        action=AuditAction.document_annotation_to_note,
        actor=current_user,
        target_type="document",
        target_id=document_id,
        detail={
            "note_id": str(note.id),
            "total": digest.total,
            "included": included,
            "truncated": included < digest.total,
        },
        request=request,
    )

    return AnnotationNoteResult(
        note=NotePublic.model_validate(note),
        total=digest.total,
        included=included,
        truncated=included < digest.total,
    )


@router.delete(
    "/annotations/{annotation_id}",
    status_code=204,
    summary="删除标注（B3-14）",
)
def delete_annotation(
    annotation_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    row = _own(db, current_user, annotation_id)
    document_id = row.document_id
    page = row.page
    kind = row.kind
    db.delete(row)
    db.commit()

    record_audit(
        db,
        action=AuditAction.document_annotation_delete,
        actor=current_user,
        target_type="document",
        target_id=document_id,
        detail={"annotation_id": str(annotation_id), "page": page, "kind": kind},
        request=request,
    )
