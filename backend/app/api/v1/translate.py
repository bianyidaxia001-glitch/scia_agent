import logging
import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.db.session import get_db
from app.models.user import User
from app.services import chunking, library
from app.services.translate import (
    DEFAULT_DIRECTION,
    MAX_SEGMENTS_PER_REQUEST,
    split_segments,
    translate_segments,
    translate_text,
    translate_document,
    extract_keywords,
)
from app.schemas.translate import (
    BilingualExportRequest,
    DocumentSegment,
    DocumentSegmentsResponse,
    SegmentsTranslateRequest,
    SegmentsTranslateResponse,
    TranslatedSegment,
)
from app.services.bilingual_docx import BilingualPair, build_bilingual_docx
from app.services.lang_detect import cjk_ratio, detect_language, suggest_direction

router = APIRouter()
logger = logging.getLogger(__name__)

class DocumentRequest(BaseModel):
    document_id: uuid.UUID

class TranslateRequest(DocumentRequest):
    """翻译请求。direction 缺省是 en2zh，保证只传 document_id 的老调用行为不变。"""
    direction: str = Field(
        default=DEFAULT_DIRECTION,
        description="翻译方向：en2zh（英译中，默认）/ zh2en（中译英）",
    )

def _content(db: Session, user: User, document_id: uuid.UUID) -> str:
    document = library.get_visible(db, user, document_id)
    text = (document.abstract or "").strip()
    if not text:
        raise ApiError(400, "NO_CONTENT", "这篇文献没有可用的正文或摘要")
    return text

@router.post("/text")
def api_translate_text(
    req: TranslateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return translate_text(_content(db, current_user, req.document_id), direction=req.direction)

@router.post("/summary")
def api_summarize(
    req: DocumentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return translate_document(_content(db, current_user, req.document_id))

@router.post("/keywords")
def api_keywords(
    req: DocumentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return extract_keywords(_content(db, current_user, req.document_id))


# ============================================================
# 逐段对照翻译（2026-11-15）
#
# 与上面三个接口的区别：上面读的是 `document.abstract`（只有摘要），
# 这里读**分块**——挂了 PDF 的文献能拿到全文，一段段对照才真正有价值。
# ============================================================


def _join_chunks(chunks: list) -> str:
    """把分块拼回全文，**按字符区间精确去重**。

    `chunking` 给每块都存了 `char_start / char_end`（归一化文本里的位置），
    相邻块按 CHUNK_OVERLAP（默认 120 字）重叠。所以拼接不用猜：
    后块从 `char_start` 开始，若它早于已拼到的位置（`prev_end`），
    就跳过前 `prev_end - char_start` 个字符再接。

    ## 为什么不用字符串找最长公共前后缀

    先试过两层启发式（句子级 + 字符级），仍会漏：实测切点常落在词中间
    （"…components" / "l implants"），也出现过整句重复（"Closed-loop quality
    assurance architectures, digital twin inte"）——启发式总能找到反例。
    有了精确区间就不该留这种不确定性。

    区间不可用时（老数据把 char_start 全存成 0）退回纯拼接：
    宁可出现重复，也不要因为去重把正文吃掉。
    """
    if not chunks:
        return ""

    items = [c for c in chunks if c.text and c.text.strip()]
    if not items:
        return ""

    starts = [c.char_start for c in items]
    # 全 0 说明这批分块没记区间（历史数据），无从去重
    if max(starts) == 0 and len(items) > 1:
        return "\n\n".join(c.text.strip() for c in items)

    ordered = sorted(items, key=lambda c: c.char_start)
    out = ""
    prev_end = 0
    gaps = 0
    for chunk in ordered:
        if chunk.char_start > prev_end:
            # 区间有间隙：说明分块不连续（正常不该发生），如实补一个空行
            out = f"{out}\n\n{chunk.text}" if out else chunk.text
            gaps += 1
        elif chunk.char_start == prev_end:
            # 严丝合缝，直接接。**不能加 `\n\n`**——区间连续说明它们本来就是
            # 同一段文本的两截，加分隔符会把词切开（实测把 "skeletal implants"
            # 变成 "skeleta" + "l implants"，右栏出现半句残片）。
            out += chunk.text
        else:
            # 与前块重叠：跳过已拼过的部分
            skip = prev_end - chunk.char_start
            out += chunk.text[skip:]
        prev_end = max(prev_end, chunk.char_start + len(chunk.text))

    if gaps:
        logger.warning("分块区间不连续 %s 处，拼接后可能出现缺句", gaps)

    # 拼完可能出现三个以上连续换行，压回两个，避免切分时产生空段
    import re as _re

    return _re.sub(r"\n{3,}", "\n\n", out)


def _dedup_tail(prev: str, nxt: str) -> str:
    """返回 `nxt` 去掉与 `prev` 尾部重叠后的部分。"""
    import re as _re

    head = nxt[: min(len(nxt), 400)]

    # ---- 第 1 层：句子级 ----
    # 在后块开头找句末；取第一句的**前 12 个字符**去前块尾部找，
    # 找到则说明这句是重叠内容，从它的句末之后开始接。
    # 只比对开头一小段而不是整句：重叠点可能切在词中间，
    # 后块的开头与原文并不完全一致（"…components" → "l implants"）。
    sentence_end = None
    for match in _re.finditer(r"[。！？]|(?<=[.!?])\s", head):
        sentence_end = match.end()
        break

    if sentence_end is not None and sentence_end > 8:
        probe = head[: min(12, sentence_end)].strip()
        if probe and probe in prev[-600:]:
            return nxt[sentence_end:].strip()

    # ---- 第 2 层：字符级最长后缀 ----
    cap = min(len(prev), len(nxt), len(nxt) // 2)
    for size in range(cap, 12, -1):
        if prev.endswith(nxt[:size]):
            return nxt[size:].strip()

    return nxt


def _segments_content(db: Session, user: User, document_id: uuid.UUID) -> tuple[str, str, list[str]]:
    """返回 (标题, 来源, 段落列表)。

    来源如实标注：`pdf` = 分块来自原文全文；`metadata` = 只有题录与摘要。
    前端据此提示「这篇只有摘要，对照内容较短」，而不是让用户纳闷为什么这么少。
    """
    document = library.get_visible(db, user, document_id)
    chunks = chunking.list_chunks(db, document.id, limit=200)
    if not chunks:
        raise ApiError(400, "NO_CONTENT", "这篇文献还没有分块，请先上传原文或重建分块")

    source = chunks[0].source or "metadata"
    return document.title, source, split_segments(_join_chunks(chunks))


@router.get(
    "/segments/{document_id}",
    response_model=DocumentSegmentsResponse,
    summary="取文献的对照段落（逐段对照翻译左栏）",
)
def api_document_segments(
    document_id: uuid.UUID,
    limit: int = Query(default=200, ge=1, le=400, description="最多返回多少段"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentSegmentsResponse:
    """把文献正文切成适合左右对照的段落。

    为什么在后端切而不是前端切：切分规则（短句合并、超长段再切）要和
    `split_segments` 共用一套，否则前后端各切一次会出现「同一篇文献
    两种段落划分」，翻译缓存也就无法按序号复用了。
    """
    title, source, segments = _segments_content(db, current_user, document_id)
    picked = segments[:limit]

    # 用**整篇**判语言，不用 picked：前几段可能全是英文术语表或参考文献，
    # 拿局部判会把结论带偏。判语言的成本只是一次字符串遍历，不心疼。
    full_text = "".join(segments)
    language = detect_language(full_text)

    return DocumentSegmentsResponse(
        document_id=document_id,
        document_title=title,
        source=source,
        total_segments=len(segments),
        total_chars=sum(len(item) for item in segments),
        detected_language=language,
        suggested_direction=suggest_direction(full_text),
        cjk_ratio=cjk_ratio(full_text),
        items=[
            DocumentSegment(index=i, text=text, char_count=len(text))
            for i, text in enumerate(picked)
        ],
    )


@router.post(
    "/segments",
    response_model=SegmentsTranslateResponse,
    summary="批量翻译若干段（逐段对照翻译右栏）",
)
def api_translate_segments(
    req: SegmentsTranslateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SegmentsTranslateResponse:
    """一次翻最多 8 段，返回与输入同序同数的译文。

    为什么要校验 `document_id` 的可见性：段落文本由前端回传，
    如果不校验，任何人都能拿这个接口当免费翻译机（且与文献库脱钩）。
    """
    library.get_visible(db, current_user, req.document_id)
    result = translate_segments(
        [{"index": item.index, "text": item.text} for item in req.segments],
        direction=req.direction,
    )
    return SegmentsTranslateResponse(
        translations=[
            TranslatedSegment(index=item["index"], text=item["text"])
            for item in result["translations"]
        ]
    )


@router.post(
    "/bilingual-docx",
    summary="导出双语对照 Word（左原文右译文）",
    response_class=StreamingResponse,
)
def api_export_bilingual_docx(
    req: BilingualExportRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """把已翻好的段对排成两列表格 Word。

    ## 为什么译文由前端传，而不是后端重翻

    译文在浏览器里逐段生成，用户可能只翻了 8 段。后端重翻会：
    1. 偷偷多烧一遍额度
    2. 覆盖掉用户屏幕上已经看到的译文（模型每次输出不同）

    所以这里只做排版，不碰模型。

    ## 权限

    与 `/segments` 一致：先 `get_visible` 校验这篇文献对当前用户可见。
    段落文本虽是前端回传的，但挂上一个无权访问的 document_id 会被拦下。
    """
    document = library.get_visible(db, current_user, req.document_id)
    pairs = [
        BilingualPair(index=item.index, source=item.source, target=item.target)
        for item in req.pairs
    ]
    buffer = build_bilingual_docx(document.title or "未命名文献", pairs)
    filename = f"bilingual-{req.document_id.hex[:8]}.docx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
