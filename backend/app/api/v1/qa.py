"""知识库问答助手接口（RAG QA）。

- 会话粒度：消息、引用与附件全部落库，可事后复核；标题由 AI 依据对话主题自动生成；
- 证据来源：文献库片段 + 会话附件 + （库内无据时自动触发）联网官方学术检索；
- 越权保护：会话与附件仅创建者可见（含管理员），越权按 404 处理；
- 诚实性：未配置大模型、三处来源均无据、联网失败时都明确说明，不返回编造内容。
"""

import json
import logging
import uuid
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.user import User
from app.schemas.qa import (
    CitationContext,
    QAAskRequest,
    QAAskResponse,
    QAAttachmentPublic,
    QACapabilities,
    QADeleteResult,
    QAMessagePublic,
    QASessionCreate,
    QASessionDetail,
    QASessionPublic,
)
from app.services import citation_context as citation_context_service
from app.services import qa as qa_service
from app.services import qa_attachments, storage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/qa", tags=["知识库问答助手"])


@router.get("/capabilities", response_model=QACapabilities, summary="问答能力自述")
def capabilities(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """前端首屏展示：模型状态、检索后端、附件类型、联网检索源与提示词版本。"""
    return qa_service.capabilities(db, actor=current_user)


@router.post(
    "/sessions",
    response_model=QASessionDetail,
    status_code=status.HTTP_201_CREATED,
    summary="新建问答会话（标题与范围可不填，标题由 AI 自动生成）",
)
def create_session(
    payload: QASessionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session = qa_service.create_session(
        db,
        actor=current_user,
        title=payload.title,
        scope=payload.scope.model_dump(),
    )
    return {**QASessionPublic.model_validate(session).model_dump(), "messages": [], "attachments": []}


@router.get("/sessions", response_model=list[QASessionPublic], summary="我的会话列表")
def list_sessions(
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    return qa_service.list_sessions(db, actor=current_user, limit=limit)


@router.get(
    "/sessions/{session_id}", response_model=QASessionDetail, summary="会话详情（含消息与附件）"
)
def get_session(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session = qa_service.get_session(db, actor=current_user, session_id=session_id)
    messages = qa_service.list_messages(db, session_id=session.id)
    attachments = qa_attachments.list_attachments(db, session=session)
    return {
        **QASessionPublic.model_validate(session).model_dump(),
        "messages": messages,
        "attachments": attachments,
    }


@router.delete("/sessions/{session_id}", response_model=QADeleteResult, summary="删除会话")
def delete_session(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QADeleteResult:
    data = qa_service.delete_session(db, actor=current_user, session_id=session_id)
    return QADeleteResult(message="会话已删除", detail=dict(data))


@router.post(
    "/sessions/{session_id}/attachments",
    response_model=QAAttachmentPublic,
    status_code=status.HTTP_201_CREATED,
    summary="上传会话附件（基于文件内容作答，支持 PDF 与文本类文件）",
)
def upload_attachment(
    session_id: uuid.UUID,
    file: Annotated[UploadFile, File(description="附件：PDF 或文本类文件（.txt/.md/.csv/.json 等）")],
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    """抽取附件文本并分块，随后的提问即可依据该文件作答（引用可回溯到文件内字符区间）。"""
    session = qa_service.get_session(db, actor=current_user, session_id=session_id)
    try:
        return qa_attachments.upload_attachment(
            db,
            session=session,
            actor=current_user,
            filename=file.filename or "未命名文件",
            stream=file.file,
            mime_type=file.content_type,
        )
    except storage.FileTooLargeError as exc:
        raise ApiError(413, "FILE_TOO_LARGE", str(exc)) from exc
    except storage.StorageError as exc:
        raise ApiError(500, "STORAGE_ERROR", str(exc)) from exc


@router.get(
    "/sessions/{session_id}/attachments",
    response_model=list[QAAttachmentPublic],
    summary="会话附件列表",
)
def list_attachments(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    session = qa_service.get_session(db, actor=current_user, session_id=session_id)
    return qa_attachments.list_attachments(db, session=session)


@router.delete("/attachments/{attachment_id}", response_model=QADeleteResult, summary="删除附件")
def delete_attachment(
    attachment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QADeleteResult:
    data = qa_attachments.delete_attachment(db, actor=current_user, attachment_id=attachment_id)
    return QADeleteResult(message="附件已删除", detail=dict(data))


@router.post(
    "/sessions/{session_id}/ask",
    response_model=QAAskResponse,
    summary="在会话中提问（文献库 + 附件 + 联网兜底，返回引用溯源）",
)
def ask(
    session_id: uuid.UUID,
    payload: QAAskRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """回答只依据检索到的片段；三处来源都无据或未配置大模型时明确说明，不编造内容。"""
    session = qa_service.get_session(db, actor=current_user, session_id=session_id)
    scope_override = payload.scope.model_dump() if payload.scope is not None else None
    user_message, assistant_message = qa_service.ask(
        db,
        actor=current_user,
        session=session,
        question=payload.question,
        top_k=payload.top_k,
        scope_override=scope_override,
        web_search=payload.web_search,
    )
    return {
        "session": QASessionPublic.model_validate(session),
        "user_message": user_message,
        "assistant_message": assistant_message,
    }


def _sse(events: Iterator[dict]) -> Iterator[str]:
    """把服务层事件序列化为 SSE（每行一个 data: JSON，`type` 标识事件种类）。

    ## 为什么必须包一层 try/except

    `answer_question_stream` 是生成器：模型超时、连接中断、解析失败都会在**迭代中途**抛出。
    不兜底的话，Starlette 会直接掐断连接，前端收不到 `done` 事件，于是：

    - 前端气泡永远停在「模型思考中」（它只靠 `done` 判断结束）；
    - 更糟的是数据不一致：用户消息在 `qa.py` 里已 `commit`，助手消息还没写，
      刷新会话会看到"只有提问没有回答"。

    因此这里捕获一切异常，转成一条 `error` 事件下发。这是流式接口唯一能做的降级——
    响应头早已发出，改不了状态码了。
    """
    from app.services.llm import LLMError

    try:
        yield from _iter_sse_events(events)
    except LLMError as exc:
        logger.warning("流式问答因模型错误中断：kind=%s", getattr(exc, "kind", "?"), exc_info=True)
        message = f"模型调用失败：{exc}"
        yield _sse_error(message)
    except Exception:
        logger.exception("流式问答中断（未预期错误）")
        yield _sse_error("回答生成中断，请重试。若反复出现，请检查后端日志。")


def _sse_error(message: str) -> str:
    """构造一条错误事件。与正常事件同构，前端只需多认一个 type。"""
    payload = {"type": "error", "message": message}
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _iter_sse_events(events: Iterator[dict]) -> Iterator[str]:
    """把服务层事件逐条序列化（原 `_sse` 的主体，抽出来便于在上层统一兜底）。"""
    for event in events:
        payload: dict = {"type": event["type"]}
        if "text" in event:
            payload["text"] = event["text"]
        if "message" in event:
            payload["message"] = event["message"]
            payload["reset"] = bool(event.get("reset"))
        if "user_message" in event:
            payload["user_message"] = QAMessagePublic.model_validate(
                event["user_message"]
            ).model_dump(mode="json")
        if "assistant_message" in event:
            payload["assistant_message"] = QAMessagePublic.model_validate(
                event["assistant_message"]
            ).model_dump(mode="json")
        if "session" in event:
            payload["session"] = QASessionPublic.model_validate(event["session"]).model_dump(
                mode="json"
            )
        yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post(
    "/sessions/{session_id}/ask/stream",
    summary="流式提问（SSE：先出提问气泡，回答边生成边显示）",
)
def ask_stream(
    session_id: uuid.UUID,
    payload: QAAskRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """SSE 事件流：`user`（用户消息已落库）→ `delta`* →（`status`）→ `done` →（`title`）。

    越权仍按 404 处理（在开始推流前抛出，返回标准 JSON 错误）。
    """
    session = qa_service.get_session(db, actor=current_user, session_id=session_id)
    scope_override = payload.scope.model_dump() if payload.scope is not None else None
    events = qa_service.ask_stream(
        db,
        actor=current_user,
        session=session,
        question=payload.question,
        top_k=payload.top_k,
        scope_override=scope_override,
        web_search=payload.web_search,
    )
    return StreamingResponse(
        _sse(events),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # 反向代理（nginx）下关闭缓冲，保证增量实时到达浏览器
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/citations/{chunk_id}/context",
    response_model=CitationContext,
    summary="引用片段的原文回溯（B-1）",
)
def citation_context(
    chunk_id: str,
    origin: str = Query(default="library", pattern="^(library|attachment)$"),
    snippet: str | None = Query(default=None, max_length=1000),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CitationContext:
    """返回某条引用对应片段的完整文本，并尽力定位引用在片段内的位置。

    定位失败时 `highlight` 为 null、note 说明原因，不猜测位置。
    """
    result = citation_context_service.resolve(
        db, user=current_user, chunk_id=chunk_id, origin=origin, snippet=snippet
    )
    return CitationContext.model_validate(result)
