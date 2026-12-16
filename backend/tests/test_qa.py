"""知识库问答助手（RAG QA）用例。

覆盖点：
- 会话生命周期：新建（无需标题/范围）/ 列表 / 详情（含附件）/ 删除（级联删附件）；
- 越权：他人会话与附件一律 404（含管理员），列表按本人过滤；
- 附件：上传即分块、**基于上传文件内容作答**（引用 origin=attachment 且带字符区间）、
  Word（.docx，含段落与表格）可抽取、类型不支持 415、损坏/无文本 422、他人不可读删、能力自述含附件类型；
- 联网兜底：库内+附件无命中 → 联网检索后作答（引用 origin=web 且带 URL）；
  模型判定「资料不足」且未联网 → 联网后**重新作答一次**；关闭联网或无任何来源时如实「资料不足」；
- 自动标题：由大模型依据首问生成；模型不可用时回退为首问截断并如实标注来源；
- 引用校验：不存在的引用编号被剔除并如实统计；
- 诚实性：未配置大模型 → 如实报错不编造；无命中不调用模型；
- 能力自述：如实说明附件类型、联网检索源与「非向量语义检索」；
- Agent 集成：多智能体目录包含「文档问答 Agent」且可独立调用。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.user import UserRole
from app.services import qa as qa_service
from app.services import rag
from app.services.qa_websearch import WebHit

QA = "/api/v1/qa"

# 长摘要：分块大小 800 字符，因此这段文本会被切成 2 块以上，用于验证「多引用可溯源」
_LONG_ABSTRACT = "\n\n".join(
    [
        "第 1 段：激光选区熔化（LPBF）中，扫描速度是决定熔池形貌与致密度的关键工艺参数。"
        "扫描速度过低会导致能量输入过大、熔池过热与飞溅；扫描速度过高则会造成球化与未熔合缺陷。",
        "第 2 段：试验表明，扫描速度由 600 mm/s 提高到 1400 mm/s 时，球化现象明显加剧，"
        "试样致密度由 99.5% 下降到 97.2%，同时未熔合孔洞的体积分数上升。",
        "第 3 段：激光功率与扫描速度存在协同关系，提高激光功率可在一定程度上补偿高速扫描带来的"
        "能量不足，从而抑制未熔合并改善致密度，但过高的功率又会引入匙孔型气孔。",
        "第 4 段：综上，扫描速度与球化、致密度之间并非单调关系，需要结合能量密度窗口进行协同优化，"
        "并针对不同粉末材料开展系统的工艺实验。",
    ]
    * 3
)

_ATTACHMENT_TEXT = (
    "# 内部实验记录\n\n"
    "本次实验采用 LPBF 工艺，材料 Ti-6Al-4V，扫描速度 1200 mm/s，激光功率 280 W。\n\n"
    "测得试样编号 SPEC-7701 的孔隙率为 0.8%，致密度 99.2%，未发现未熔合缺陷。\n\n"
    "结论：在当前能量密度窗口内提高扫描速度会略微增加孔隙率，但幅度小于 0.5 个百分点。\n"
)


def _stub_llm(monkeypatch, payload: dict, model: str = "stub-qa") -> list[dict]:
    """把 app.services.llm.chat_json 换成桩，记录调用次数并返回固定 JSON。"""
    calls: list[dict] = []

    def fake_chat_json(*, system, user, client=None, temperature=0.2, max_tokens=3000, **kwargs):
        calls.append({"system": system, "user": user, "max_tokens": max_tokens})
        return payload, model

    monkeypatch.setattr("app.services.llm.chat_json", fake_chat_json)
    return calls


def _stub_llm_sequence(monkeypatch, payloads: list[dict], model: str = "stub-qa") -> list[dict]:
    """按顺序返回多个桩响应（最后一个会重复），用于「先答、后起标题」等多轮场景。"""
    calls: list[dict] = []
    queue = list(payloads)

    def fake_chat_json(*, system, user, client=None, temperature=0.2, max_tokens=3000, **kwargs):
        calls.append({"system": system, "user": user})
        payload = queue.pop(0) if len(queue) > 1 else queue[0]
        return payload, model

    monkeypatch.setattr("app.services.llm.chat_json", fake_chat_json)
    return calls


def _stub_llm_stream(monkeypatch, payloads: list[dict], chunks: int = 5) -> list[dict]:
    """把 chat_stream 换成桩：把 JSON 文本切成多块逐块产出，模拟真实流式增量。"""
    calls: list[dict] = []
    queue = list(payloads)

    def fake_chat_stream(*, system, user, client=None, temperature=0.2, max_tokens=3000):
        calls.append({"system": system, "user": user})
        payload = queue.pop(0) if len(queue) > 1 else queue[0]
        import json as _json

        text = _json.dumps(payload, ensure_ascii=False)
        size = max(1, len(text) // max(1, chunks))
        for index in range(0, len(text), size):
            yield text[index : index + size]

    monkeypatch.setattr("app.services.llm.chat_stream", fake_chat_stream)
    return calls


def _read_sse(response) -> list[dict]:
    """把 SSE 响应体解析为事件列表。"""
    events: list[dict] = []
    for line in response.text.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line[len("data: ") :]))
    return events


@pytest.fixture(autouse=True)
def stub_web_sources(monkeypatch):
    """默认把各联网源适配器桩成「无结果」，避免单测依赖外网；需要联网的用例自行覆盖。

    刻意只替换最底层的 `get_adapter`（而非 `web_search`），这样相关性过滤/去重/重排
    等真实逻辑在单测中同样被执行。
    """

    class _EmptyAdapter:
        class META:  # noqa: N801 - 与适配器契约一致
            name = "stub"
            label = "Stub"

        @staticmethod
        def search(query, *, client=None):  # noqa: ANN001, ARG004
            return []

    monkeypatch.setattr("app.services.qa_websearch.get_adapter", lambda name: _EmptyAdapter)


def _hit_web_search(monkeypatch, hits: list[WebHit], attempts: list[dict] | None = None) -> list[dict]:
    """覆盖联网检索桩，返回指定命中。"""
    calls: list[dict] = []

    def fake_web_search(query, **kwargs):
        calls.append({"query": query})
        return hits, (attempts if attempts is not None else [{"source": "arxiv", "status": "ok"}])

    monkeypatch.setattr("app.services.qa_websearch.web_search", fake_web_search)
    return calls


@pytest.fixture
def enable_llm(monkeypatch):
    """让 settings 认为大模型已配置，并默认装一个「空响应」桩避免真实网络调用。

    - 需要特定模型响应的用例，在本 fixture 之后调用 `_stub_llm` / `_stub_llm_sequence` 覆盖即可
      （后设置的 monkeypatch 生效）；
    - 不装桩的用例（如「库内无据 → 资料不足」）会顺带走到查询扩展的大模型改写，
      若打真实端点会因连接超时拖慢用例（Windows 下 SYN 被丢弃可等 ~18s），故默认桩为空对象。
    """
    settings = get_settings()
    monkeypatch.setattr(settings, "LLM_BASE_URL", "http://127.0.0.1:9/v1", raising=False)
    monkeypatch.setattr(settings, "LLM_MODEL", "stub-qa", raising=False)

    def empty_chat_json(*, system, user, client=None, temperature=0.2, max_tokens=3000, **kwargs):
        return {}, "stub-qa"

    monkeypatch.setattr("app.services.llm.chat_json", empty_chat_json)
    return settings


def _upload(client, headers, session_id, name: str, content: str, content_type: str = "text/plain"):
    """上传会话附件。"""
    return _upload_bytes(client, headers, session_id, name, content.encode("utf-8"), content_type)


def _upload_bytes(client, headers, session_id, name: str, content: bytes, content_type: str):
    """上传会话附件（二进制内容，用于 .docx 等）。"""
    return client.post(
        f"{QA}/sessions/{session_id}/attachments",
        headers=headers,
        files={"file": (name, content, content_type)},
    )


def _docx_bytes(tmp_path, paragraphs: list[str], table: list[list[str]] | None = None) -> bytes:
    """用 python-docx 生成一个真实的 .docx 字节流（供附件用例使用）。"""
    from docx import Document as DocxDocument

    document = DocxDocument()
    for text in paragraphs:
        document.add_paragraph(text)
    if table:
        created = document.add_table(rows=len(table), cols=len(table[0]))
        for row_index, row in enumerate(table):
            for column_index, value in enumerate(row):
                created.cell(row_index, column_index).text = value
    path = tmp_path / "sample.docx"
    document.save(str(path))
    return path.read_bytes()


DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


# ---------------- 会话生命周期（无需标题/范围） ----------------


def test_new_session_needs_no_title_scope_or_documents(client, make_user, bearer):
    """用户只需点「新建会话」：不填标题、不选范围、不指定文献。"""
    user = make_user()
    created = client.post(f"{QA}/sessions", headers=bearer(user), json={})
    assert created.status_code == 201
    session = created.json()
    assert session["title"] == "新会话"
    assert session["title_source"] == "pending"  # 等首问后由 AI 生成
    assert session["scope"] == {"doc_ids": []}
    assert session["messages"] == []
    assert session["attachments"] == []


def test_session_lifecycle(client, make_user, bearer):
    user = make_user()
    headers = bearer(user)

    created = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    assert created["message_count"] == 0

    listed = client.get(f"{QA}/sessions", headers=headers).json()
    assert [item["id"] for item in listed] == [created["id"]]

    detail = client.get(f"{QA}/sessions/{created['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["messages"] == []

    removed = client.delete(f"{QA}/sessions/{created['id']}", headers=headers)
    assert removed.status_code == 200
    assert client.get(f"{QA}/sessions/{created['id']}", headers=headers).status_code == 404


def test_session_scope_is_persisted_when_provided(client, make_user, bearer):
    """范围仍可通过接口显式指定（供程序化调用），但前端不再要求用户填写。"""
    user = make_user()
    created = client.post(
        f"{QA}/sessions",
        headers=bearer(user),
        json={"scope": {"tag": "LPBF", "year": 2024}},
    ).json()
    assert created["scope"] == {"doc_ids": [], "tag": "LPBF", "year": 2024}


def test_other_user_session_is_not_visible_even_for_admin(client, make_user, bearer):
    owner = make_user(email="qa-owner@imut.edu.cn")
    other = make_user(email="qa-other@imut.edu.cn")
    admin = make_user(email="qa-admin@imut.edu.cn", role=UserRole.admin)

    session = client.post(f"{QA}/sessions", headers=bearer(owner), json={}).json()

    assert client.get(f"{QA}/sessions/{session['id']}", headers=bearer(other)).status_code == 404
    assert client.get(f"{QA}/sessions/{session['id']}", headers=bearer(admin)).status_code == 404
    assert client.delete(f"{QA}/sessions/{session['id']}", headers=bearer(other)).status_code == 404
    assert client.get(f"{QA}/sessions", headers=bearer(other)).json() == []


# ---------------- 会话标题自动生成 ----------------


def test_conversation_title_is_auto_generated_by_model(
    client, make_user, bearer, make_document, enable_llm, monkeypatch
):
    """首次提问后由大模型依据对话主题自动生成标题。"""
    owner = make_user()
    headers = bearer(owner)
    make_document(owner=owner, abstract=_LONG_ABSTRACT)

    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    _stub_llm_sequence(
        monkeypatch,
        [
            {
                "answer": "扫描速度提高会加剧球化并降低致密度 [K1]。",
                "citation_keys": ["K1"],
                "insufficient": False,
                "insufficient_reason": None,
                "supplements": ["该结论适用于 600—1400 mm/s 区间。"],
                "followups": ["如何用激光功率补偿？"],
            },
            {"title": "扫描速度与致密度关系"},
        ],
    )

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "扫描速度对球化与致密度有什么影响？"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["session"]["title"] == "扫描速度与致密度关系"
    assert body["session"]["title_source"] == "llm"
    assert body["assistant_message"]["retrieval"]["supplements"] == [
        "该结论适用于 600—1400 mm/s 区间。"
    ]

    listed = client.get(f"{QA}/sessions", headers=headers).json()
    assert listed[0]["title"] == "扫描速度与致密度关系"


def test_conversation_title_falls_back_when_model_unavailable(
    client, make_user, bearer, make_document
):
    """未配置大模型时标题回退为首问截断，并如实标注来源（不伪装成 AI 生成）。"""
    owner = make_user()
    headers = bearer(owner)
    make_document(owner=owner, abstract=_LONG_ABSTRACT)

    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "扫描速度对球化与致密度有什么影响？"},
    )

    detail = client.get(f"{QA}/sessions/{session['id']}", headers=headers).json()
    assert detail["title"] == "扫描速度对球化与致密度有什么影响？"[:20]
    assert detail["title_source"] == "fallback"


# ---------------- 提问：回答与引用校验 ----------------


def test_ask_persists_answer_with_traceable_citations(
    client, make_user, bearer, make_document, enable_llm, monkeypatch
):
    owner = make_user()
    headers = bearer(owner)
    make_document(owner=owner, abstract=_LONG_ABSTRACT)

    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    calls = _stub_llm(
        monkeypatch,
        {
            # K9 不存在于检索片段中，应被剔除并计入 untraceable
            "answer": "扫描速度提高会增加球化与未熔合风险 [K1]，致密度随之下降 [K2]，另有说法 [K9]。",
            "citation_keys": ["K1", "K2", "K9"],
            "insufficient": False,
            "insufficient_reason": None,
            "supplements": [],
            "followups": ["可以继续问：如何通过激光功率补偿？", "球化与致密度的定量关系？"],
        },
    )

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "扫描速度对球化与致密度有什么影响？", "top_k": 5},
    )
    assert response.status_code == 200
    body = response.json()

    assistant = body["assistant_message"]
    assert calls, "应调用一次大模型"
    assert "片段" in calls[0]["user"]  # 提示词里带上了资料片段
    assert assistant["model"] == "stub-qa"
    assert assistant["prompt_version"] == "qa-v3"
    assert assistant["error"] is None
    assert assistant["retrieval"]["hit_count"] >= 1
    assert assistant["retrieval"]["sources"] == ["library"]
    assert assistant["retrieval"]["web_search_rounds"] == 0  # 库内有据，不触发联网
    assert assistant["retrieval"]["followups"] == [
        "可以继续问：如何通过激光功率补偿？",
        "球化与致密度的定量关系？",
    ]

    keys = [item["key"] for item in assistant["citations"]]
    assert keys == ["K1", "K2"], "只保留真实存在的引用编号"
    assert assistant["retrieval"]["untraceable_marks"] == ["K9"]
    assert assistant["retrieval"]["untraceable_count"] == 1

    # 论断级审计（R9，2026-12-03）
    # 结构自洽即可 —— 判定逻辑的 14 条用例在 tests/test_citation_audit.py
    audit = assistant["retrieval"]["claim_audit"]
    assert audit is not None
    assert audit["total_sentences"] >= 1
    assert audit["invalid_keys"] == ["K9"], "编造的编号要单独列出来"
    assert len(audit["problems"]) == (
        audit["orphan_sentences"] + audit["unsupported_sentences"]
    )
    assert {item["origin"] for item in assistant["citations"]} == {"library"}

    for item in assistant["citations"]:
        assert item["document_title"] == "激光选区熔化工艺参数与致密度关系研究"
        assert item["chunk_id"] and item["document_id"]
        assert item["char_start"] is not None and item["char_end"] is not None
        assert item["snippet"]

    assert body["user_message"]["role"] == "user"
    assert body["session"]["message_count"] == 2

    detail = client.get(f"{QA}/sessions/{session['id']}", headers=headers).json()
    assert [item["role"] for item in detail["messages"]] == ["user", "assistant"]


def test_ask_reports_error_when_model_not_configured(client, make_user, bearer, make_document):
    """未配置大模型时必须如实报错（不返回编造答案），检索结果仍保留便于定位问题。"""
    owner = make_user()
    headers = bearer(owner)
    make_document(owner=owner, abstract=_LONG_ABSTRACT)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "激光选区熔化的致密度与扫描速度关系如何？"},
    )
    assert response.status_code == 200
    assistant = response.json()["assistant_message"]
    assert assistant["error"] and "not_configured" in assistant["error"]
    assert assistant["content"] == ""
    assert assistant["citations"] == []
    assert assistant["retrieval"]["hit_count"] >= 1


def test_ask_requires_min_question_length(client, make_user, bearer):
    owner = make_user()
    session = client.post(f"{QA}/sessions", headers=bearer(owner), json={}).json()
    response = client.post(
        f"{QA}/sessions/{session['id']}/ask", headers=bearer(owner), json={"question": "问"}
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


# ---------------- 附件上传与「基于文件作答」 ----------------


def test_attachment_upload_and_answer_uses_file_content(
    client, make_user, bearer, enable_llm, monkeypatch
):
    """上传附件后，提问应能基于该文件内容作答，引用标记来源为附件且可回溯字符区间。"""
    owner = make_user()
    headers = bearer(owner)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()

    uploaded = _upload(client, headers, session["id"], "SPEC-7701-实验记录.md", _ATTACHMENT_TEXT)
    assert uploaded.status_code == 201
    attachment = uploaded.json()
    assert attachment["file_name"] == "SPEC-7701-实验记录.md"
    assert attachment["status"] == "ready"
    assert attachment["chunk_count"] >= 1
    assert attachment["text_source"] == "text"
    assert attachment["char_count"] == len(_ATTACHMENT_TEXT)

    listed = client.get(f"{QA}/sessions/{session['id']}/attachments", headers=headers).json()
    assert [item["id"] for item in listed] == [attachment["id"]]
    detail = client.get(f"{QA}/sessions/{session['id']}", headers=headers).json()
    assert [item["id"] for item in detail["attachments"]] == [attachment["id"]]

    _stub_llm(
        monkeypatch,
        {
            "answer": "试样 SPEC-7701 的孔隙率为 0.8%，致密度 99.2% [K1]。",
            "citation_keys": ["K1"],
            "insufficient": False,
            "insufficient_reason": None,
            "supplements": [],
            "followups": [],
        },
    )
    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "SPEC-7701 的孔隙率和致密度是多少？"},
    )
    assert response.status_code == 200
    assistant = response.json()["assistant_message"]
    assert assistant["retrieval"]["attachment_hit_count"] >= 1
    assert assistant["retrieval"]["attachment_chunk_total"] >= 1

    citations = assistant["citations"]
    assert citations
    assert {item["origin"] for item in citations} == {"attachment"}
    assert citations[0]["attachment_id"] == attachment["id"]
    assert citations[0]["attachment_name"] == "SPEC-7701-实验记录.md"
    assert citations[0]["char_start"] is not None and citations[0]["char_end"] is not None
    assert citations[0]["document_id"] is None


def test_attachment_is_guaranteed_to_be_cited_when_uploaded(
    client, make_user, bearer, make_document, enable_llm, monkeypatch
):
    """上传的附件至少保留 1 个片段（不被文献库高分片段全部挤掉）。"""
    owner = make_user()
    headers = bearer(owner)
    make_document(owner=owner, abstract=_LONG_ABSTRACT)  # 文献库里有大量同主题片段
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    _upload(client, headers, session["id"], "记录.md", _ATTACHMENT_TEXT)

    _stub_llm(
        monkeypatch,
        {
            "answer": "见附件记录 [K1]。",
            "citation_keys": ["K1"],
            "insufficient": False,
            "insufficient_reason": None,
            "supplements": [],
            "followups": [],
        },
    )
    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "扫描速度对球化与致密度有什么影响？", "top_k": 3},
    )
    assistant = response.json()["assistant_message"]
    assert "attachment" in assistant["retrieval"]["sources"]


def test_attachment_accepts_docx_and_answers_from_it(
    client, db, make_user, bearer, enable_llm, monkeypatch, tmp_path
):
    """Word（.docx）附件：抽取段落与表格 → 可基于文档内容作答（引用 origin=attachment）。"""
    owner = make_user()
    headers = bearer(owner)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()

    data = _docx_bytes(
        tmp_path,
        paragraphs=[
            "内部实验记录：Ti-6Al-4V 选区熔化工艺",
            "试样编号 SPEC-8802，扫描速度 1200 mm/s，激光功率 280 W。",
            "结论：提高扫描速度会略微增加孔隙率。",
        ],
        table=[["指标", "数值"], ["孔隙率", "0.8%"], ["致密度", "99.2%"]],
    )
    uploaded = _upload_bytes(client, headers, session["id"], "实验记录.docx", data, DOCX_MIME)
    assert uploaded.status_code == 201
    attachment = uploaded.json()
    assert attachment["status"] == "ready"
    assert attachment["text_source"] == "docx"
    assert attachment["chunk_count"] >= 1
    assert attachment["char_count"] > 0

    _stub_llm(
        monkeypatch,
        {
            "answer": "试样 SPEC-8802 的孔隙率 0.8%、致密度 99.2% [K1]。",
            "citation_keys": ["K1"],
            "insufficient": False,
            "insufficient_reason": None,
            "supplements": [],
            "followups": [],
        },
    )
    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "SPEC-8802 的孔隙率和致密度是多少？"},
    )
    assert response.status_code == 200
    assistant = response.json()["assistant_message"]
    assert assistant["retrieval"]["attachment_hit_count"] >= 1
    citations = assistant["citations"]
    assert citations
    assert {item["origin"] for item in citations} == {"attachment"}
    assert citations[0]["attachment_name"] == "实验记录.docx"

    # 段落与表格都应被抽取（表格以「[表格 n]」标注，便于模型区分正文与表格）
    from app.models.qa import QAAttachmentChunk

    chunks = list(
        db.scalars(
            select(QAAttachmentChunk).where(
                QAAttachmentChunk.session_id == uuid.UUID(session["id"])
            )
        ).all()
    )
    joined = "\n".join(chunk.text for chunk in chunks)
    assert "[表格 1]" in joined
    assert "0.8%" in joined and "99.2%" in joined
    assert "SPEC-8802" in joined


def test_attachment_rejects_docx_without_text(client, make_user, bearer, tmp_path):
    """纯图片/空 Word 抽不出文本 → 422（明确说明原因，不留残留文件）。"""
    owner = make_user()
    headers = bearer(owner)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    data = _docx_bytes(tmp_path, paragraphs=[])
    response = _upload_bytes(client, headers, session["id"], "空文档.docx", data, DOCX_MIME)
    assert response.status_code == 422
    assert response.json()["code"] == "ATTACHMENT_TEXT_EMPTY"
    assert client.get(f"{QA}/sessions/{session['id']}/attachments", headers=headers).json() == []


def test_attachment_rejects_corrupted_docx(client, make_user, bearer):
    """损坏的 .docx 解析失败 → 422 ATTACHMENT_PARSE_FAILED（不静默入库）。"""
    owner = make_user()
    headers = bearer(owner)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    response = _upload_bytes(client, headers, session["id"], "坏文件.docx", b"not-a-zip", DOCX_MIME)
    assert response.status_code == 422
    assert response.json()["code"] == "ATTACHMENT_PARSE_FAILED"
    assert client.get(f"{QA}/sessions/{session['id']}/attachments", headers=headers).json() == []


def test_attachment_rejects_legacy_doc(client, make_user, bearer):
    """旧版二进制 .doc 不在支持范围内 → 415，并在提示中列出支持的类型。"""
    owner = make_user()
    headers = bearer(owner)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    response = _upload_bytes(
        client, headers, session["id"], "旧版文档.doc", b"\xd0\xcf\x11\xe0", "application/msword"
    )
    assert response.status_code == 415
    body = response.json()
    assert body["code"] == "UNSUPPORTED_FILE_TYPE"
    assert ".docx" in body["message"]


def test_attachment_rejects_unsupported_type(client, make_user, bearer):
    owner = make_user()
    headers = bearer(owner)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    response = _upload(client, headers, session["id"], "malware.exe", "MZ binary", "application/octet-stream")
    assert response.status_code == 415
    assert response.json()["code"] == "UNSUPPORTED_FILE_TYPE"
    assert client.get(f"{QA}/sessions/{session['id']}/attachments", headers=headers).json() == []


def test_attachment_rejects_file_without_text(client, make_user, bearer):
    owner = make_user()
    headers = bearer(owner)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    response = _upload(client, headers, session["id"], "empty.txt", "   \n\n   ")
    assert response.status_code == 422
    assert response.json()["code"] == "ATTACHMENT_TEXT_EMPTY"


def test_attachment_belongs_to_session_owner(client, make_user, bearer):
    owner = make_user(email="qa-att-owner@imut.edu.cn")
    intruder = make_user(email="qa-att-other@imut.edu.cn")
    session = client.post(f"{QA}/sessions", headers=bearer(owner), json={}).json()
    attachment = _upload(client, bearer(owner), session["id"], "记录.md", _ATTACHMENT_TEXT).json()

    other = bearer(intruder)
    assert client.get(f"{QA}/sessions/{session['id']}/attachments", headers=other).status_code == 404
    assert _upload(client, other, session["id"], "x.md", _ATTACHMENT_TEXT).status_code == 404
    assert client.delete(f"{QA}/attachments/{attachment['id']}", headers=other).status_code == 404

    deleted = client.delete(f"{QA}/attachments/{attachment['id']}", headers=bearer(owner))
    assert deleted.status_code == 200
    assert client.get(f"{QA}/sessions/{session['id']}/attachments", headers=bearer(owner)).json() == []


def test_delete_session_cascades_attachments(client, make_user, bearer):
    owner = make_user()
    headers = bearer(owner)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    attachment = _upload(client, headers, session["id"], "记录.md", _ATTACHMENT_TEXT).json()

    assert client.delete(f"{QA}/sessions/{session['id']}", headers=headers).status_code == 200
    assert client.delete(f"{QA}/attachments/{attachment['id']}", headers=headers).status_code == 404


# ---------------- 联网兜底 ----------------


def test_ask_without_any_local_hit_uses_web_search(
    client, make_user, bearer, enable_llm, monkeypatch
):
    """库内与附件都没有命中时，应联网检索并据此作答，而不是直接「资料不足」。"""
    owner = make_user()
    headers = bearer(owner)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()

    web_hits = [
        WebHit(
            source="arxiv",
            source_label="arXiv",
            title="Ablation of metals with ultrashort laser pulses",
            authors=["A. Researcher"],
            year=2024,
            venue="arXiv",
            url="https://arxiv.org/abs/2401.00001",
            abstract="We report surface ablation thresholds for copper under femtosecond pulses.",
        ),
        WebHit(
            source="crossref",
            source_label="Crossref",
            title="Ultrashort pulse laser ablation: a review",
            authors=["B. Reviewer"],
            year=2023,
            venue="Optics Express",
            url="https://doi.org/10.1000/xyz123",
            abstract="A review of ablation mechanisms and threshold fluence models.",
        ),
    ]
    web_calls = _hit_web_search(monkeypatch, web_hits)
    _stub_llm(
        monkeypatch,
        {
            "answer": "超短脉冲烧蚀阈值与材料相关 [K1][K2]。",
            "citation_keys": ["K1", "K2"],
            "insufficient": False,
            "insufficient_reason": None,
            "supplements": ["联网结果为摘要级证据，建议核对原文。"],
            "followups": [],
        },
    )

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "超短脉冲激光烧蚀金属的阈值是多少？"},
    )
    assert response.status_code == 200
    assistant = response.json()["assistant_message"]
    assert web_calls, "库内无据时应发起联网检索"
    assert assistant["retrieval"]["web_search_rounds"] == 1
    assert assistant["retrieval"]["web_hit_count"] == 2
    assert assistant["retrieval"]["sources"] == ["web"]
    assert assistant["retrieval"]["hit_count"] == 0

    citations = assistant["citations"]
    assert [item["origin"] for item in citations] == ["web", "web"]
    assert citations[0]["url"] == "https://arxiv.org/abs/2401.00001"
    assert citations[0]["source"] == "arxiv"
    assert citations[0]["venue"] == "arXiv"
    assert citations[0]["document_id"] is None
    assert citations[0]["chunk_id"] is None


def test_web_search_is_triggered_after_model_reports_insufficient(
    client, make_user, bearer, make_document, enable_llm, monkeypatch
):
    """库内有命中但模型判定依据不足时，联网补充后**重新作答一次**。"""
    owner = make_user()
    headers = bearer(owner)
    make_document(owner=owner, abstract=_LONG_ABSTRACT)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()

    web_calls = _hit_web_search(
        monkeypatch,
        [
            WebHit(
                source="semantic_scholar",
                source_label="Semantic Scholar",
                title="Femtosecond ablation threshold scaling",
                authors=["C. Author"],
                year=2022,
                venue="Applied Physics",
                url="https://www.semanticscholar.org/paper/abc",
                abstract="Threshold fluence scales with pulse duration as a power law.",
            )
        ],
    )
    calls = _stub_llm_sequence(
        monkeypatch,
        [
            {
                "answer": "## 资料不足\n现有片段未给出阈值数据。",
                "citation_keys": [],
                "insufficient": True,
                "insufficient_reason": "缺少阈值数据",
                "supplements": [],
                "followups": [],
            },
            # 中文问题 → 联网检索前需要把问题改写成英文关键词（一次辅助调用）
            {"query": "femtosecond ablation threshold pulse duration"},
            {
                "answer": "阈值通量与脉宽呈幂律关系 [K1]。",
                "citation_keys": ["K1"],
                "insufficient": False,
                "insufficient_reason": None,
                "supplements": [],
                "followups": [],
            },
            {"title": "烧蚀阈值与脉宽关系"},
        ],
    )

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "飞秒激光烧蚀阈值与脉宽的关系是什么？"},
    )
    assistant = response.json()["assistant_message"]
    assert web_calls, "模型判定资料不足后应联网补充"
    assert assistant["retrieval"]["web_search_rounds"] == 2
    assert "web" in assistant["retrieval"]["sources"]
    assert assistant["retrieval"]["insufficient"] is False
    assert assistant["retrieval"]["web_hit_count"] == 1
    assert assistant["retrieval"]["web_query"] == "femtosecond ablation threshold pulse duration"
    assert assistant["retrieval"]["web_query_source"] == "llm"
    # 第二次作答的上下文里应带上联网片段（来源标签 + 检索到的标题），即「联网补充后重新作答」
    second_prompt = calls[2]["user"]
    assert "来源：联网检索" in second_prompt
    assert "Femtosecond ablation threshold scaling" in second_prompt


def test_web_search_filters_irrelevant_hits(monkeypatch):
    """联网结果需按查询词项过滤噪声（arXiv 宽召回会掺入「ablation study」类无关论文）。"""
    from app.services import qa_websearch
    from app.services.sources import SourceRecord

    class FakeAdapter:
        class META:  # noqa: N801 - 与适配器契约一致
            name = "arxiv"
            label = "arXiv"

        @staticmethod
        def search(query, *, client=None):
            return [
                SourceRecord(
                    external_id="relevant",
                    title="Femtosecond laser ablation of copper at high laser fluence",
                    abstract="We compare modeling and experimental threshold fluence of copper.",
                    year=2016,
                    url="https://doi.org/10.1016/example",
                ),
                SourceRecord(
                    external_id="noise",
                    title="SoftCache: Adaptive Step Size Caching",
                    abstract="We present an ablation study for diffusion transformers.",
                    year=2026,
                    url="http://arxiv.org/abs/2610.00001",
                ),
            ]

    monkeypatch.setattr("app.services.qa_websearch.get_adapter", lambda name: FakeAdapter)

    hits, attempts = qa_websearch.web_search(
        "femtosecond laser ablation copper threshold fluence", sources=["arxiv"]
    )
    assert [hit.title for hit in hits] == [
        "Femtosecond laser ablation of copper at high laser fluence"
    ]
    assert hits[0].year == 2016
    assert attempts == [{"source": "arxiv", "status": "ok", "result_count": 2}]


def test_no_web_search_when_disabled(client, make_user, bearer, enable_llm, monkeypatch, db):
    """显式关闭联网时，库内无据即如实「资料不足」，且不调用大模型。"""
    owner = make_user()
    session = client.post(f"{QA}/sessions", headers=bearer(owner), json={}).json()
    web_calls = _hit_web_search(monkeypatch, [])
    result = qa_service.answer_question(
        db,
        actor=owner,
        question="超短脉冲激光烧蚀金属的阈值是多少",
        scope={},
        top_k=5,
        session_id=uuid.UUID(session["id"]),
        web_search=False,
    )
    assert web_calls == []
    assert result["insufficient"] is True
    assert "资料不足" in result["answer"]
    assert result["retrieval"]["web_search_enabled"] is False
    assert result["retrieval"]["web_search_rounds"] == 0
    assert result["model"] is None


def test_insufficient_reports_web_failure_honestly(client, make_user, bearer, enable_llm, monkeypatch):
    """联网全部失败时如实记录失败原因，而不是伪装成「没有相关资料」。"""
    owner = make_user()
    headers = bearer(owner)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()
    _hit_web_search(
        monkeypatch,
        [],
        attempts=[{"source": "arxiv", "status": "failed", "reason": "[network] 请求超时"}],
    )

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "超短脉冲激光烧蚀金属的阈值是多少？"},
    )
    assert response.status_code == 200
    assistant = response.json()["assistant_message"]
    assert assistant["retrieval"]["insufficient"] is True
    assert "资料不足" in assistant["content"]
    assert "联网检索未成功" in assistant["content"]
    assert "请求超时" in assistant["content"]
    assert assistant["error"] is None


def test_ask_without_hits_reports_insufficient_without_calling_model(db, make_user, monkeypatch):
    """三处来源都无据时必须明确「资料不足」，且不调用大模型（不编造内容）。

    未配置大模型（本用例不启用）时，联网检索词的改写也不可用，因此全程不会发起任何模型调用。
    """
    owner = make_user()
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - 不应被触发
        calls.append(1)
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    result = qa_service.answer_question(
        db,
        actor=owner,
        question="量子纠缠在激光熔池中的调控机理是什么",
        scope={},
        top_k=5,
        llm_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    assert result["insufficient"] is True
    assert "资料不足" in result["answer"]
    assert result["citations"] == []
    assert result["retrieval"]["hit_count"] == 0
    assert calls == [], "无命中时不应发起模型调用"
    assert result["error"] is None


# ---------------- 范围与可见性 ----------------


def test_scope_doc_ids_limits_retrieval(client, make_user, bearer, make_document, enable_llm, monkeypatch):
    owner = make_user()
    headers = bearer(owner)
    target = make_document(owner=owner, title="目标文献：球化与未熔合成因", abstract=_LONG_ABSTRACT)
    other = make_document(owner=owner, title="无关文献：热处理工艺参数", abstract=_LONG_ABSTRACT)

    session = client.post(
        f"{QA}/sessions", headers=headers, json={"scope": {"doc_ids": [str(target.id)]}}
    ).json()
    assert session["scope"]["doc_ids"] == [str(target.id)]

    _stub_llm(
        monkeypatch,
        {
            "answer": "范围内回答 [K1]",
            "citation_keys": ["K1"],
            "insufficient": False,
            "insufficient_reason": None,
            "supplements": [],
            "followups": [],
        },
    )

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "球化与未熔合是怎么形成的？"},
    )
    assert response.status_code == 200
    citations = response.json()["assistant_message"]["citations"]
    assert citations
    assert {item["document_id"] for item in citations} == {str(target.id)}
    assert str(other.id) not in {item["document_id"] for item in citations}


def test_ask_rejects_invalid_doc_id(client, make_user, bearer):
    owner = make_user()
    session = client.post(f"{QA}/sessions", headers=bearer(owner), json={}).json()
    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=bearer(owner),
        json={"question": "任意问题内容", "scope": {"doc_ids": [str(uuid.uuid4()), "not-a-uuid"]}},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_DOC_ID"


def test_private_document_of_others_is_not_retrievable(
    client, make_user, bearer, make_document, enable_llm
):
    """他人私有文献不得被检索到（范围与可见性双重约束）。"""
    owner = make_user(email="qa-priv-owner@imut.edu.cn")
    intruder = make_user(email="qa-priv-other@imut.edu.cn")
    private_doc = make_document(owner=owner, visibility="private", title="他人私有：熔池监测方法")

    session = client.post(
        f"{QA}/sessions",
        headers=bearer(intruder),
        json={"scope": {"doc_ids": [str(private_doc.id)]}},
    ).json()
    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=bearer(intruder),
        json={"question": "熔池监测方法有哪些？"},
    )
    assert response.status_code == 200
    assistant = response.json()["assistant_message"]
    assert assistant["retrieval"]["hit_count"] == 0
    assert "资料不足" in assistant["content"]
    assert assistant["citations"] == []


# ---------------- 流式作答（SSE） ----------------


def test_partial_answer_extraction_handles_incomplete_json():
    """流式增量里提取正文：需容忍未闭合的 JSON、转义符与 \\uXXXX 只到一半。"""
    from app.services.llm import extract_partial_answer

    assert extract_partial_answer('{"citation_keys": ["K1"]') == ""
    assert extract_partial_answer('{"answer": "孔隙率 0.8%') == "孔隙率 0.8%"
    # 未完成的转义序列不应产出半个字符
    assert extract_partial_answer('{"answer": "第一行\\n第二行') == "第一行\n第二行"
    assert extract_partial_answer('{"answer": "换行\\') == "换行"
    assert extract_partial_answer('{"answer": "\\u5b5') == ""  # \\uXXXX 只到一半
    assert extract_partial_answer('{"answer": "\\u5b54') == "孔"
    assert extract_partial_answer('{"answer": "\\u5b54隙率"}') == "孔隙率"
    assert extract_partial_answer('{"answer": "含 \\"引号\\" 的句子"}') == '含 "引号" 的句子'
    assert extract_partial_answer('{"answer": "完整", "insufficient": false}') == "完整"


def test_ask_stream_emits_user_deltas_and_done(
    client, make_user, bearer, make_document, enable_llm, monkeypatch
):
    """SSE 顺序：user（消息已落库）→ delta* → done（含引用）→ title（AI 生成后补发）。"""
    owner = make_user()
    headers = bearer(owner)
    make_document(owner=owner, abstract=_LONG_ABSTRACT)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()

    answer_text = "第一段：扫描速度提高会加剧球化 [K1]。\n\n第二段：致密度随之下降 [K2]。"
    _stub_llm_stream(
        monkeypatch,
        [
            {
                "answer": answer_text,
                "citation_keys": ["K1", "K2"],
                "insufficient": False,
                "insufficient_reason": None,
                "supplements": ["适用于 600—1400 mm/s 区间。"],
                "followups": ["如何用激光功率补偿？"],
            }
        ],
    )
    title_calls = _stub_llm_sequence(monkeypatch, [{"title": "扫描速度与致密度"}])

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask/stream",
        headers=headers,
        json={"question": "扫描速度对球化与致密度有什么影响？"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events = _read_sse(response)
    kinds = [item["type"] for item in events]
    assert kinds[0] == "user", "用户消息必须最先下发（提问气泡立刻出现）"
    assert "delta" in kinds and kinds[-1] == "title" and "done" in kinds
    assert kinds.index("done") < kinds.index("title"), "标题在回答之后补发，不阻塞首字"

    first = events[0]
    assert first["user_message"]["role"] == "user"
    assert first["user_message"]["content"] == "扫描速度对球化与致密度有什么影响？"

    streamed = "".join(item["text"] for item in events if item["type"] == "delta")
    assert streamed == answer_text, "增量拼接应等于完整正文（不含 JSON 片段）"

    done = next(item for item in events if item["type"] == "done")
    assistant = done["assistant_message"]
    assert [item["key"] for item in assistant["citations"]] == ["K1", "K2"]
    assert assistant["retrieval"]["hit_count"] >= 1
    assert assistant["retrieval"]["supplements"] == ["适用于 600—1400 mm/s 区间。"]
    assert assistant["error"] is None

    assert events[-1]["session"]["title"] == "扫描速度与致密度"
    assert events[-1]["session"]["title_source"] == "llm"
    assert title_calls, "标题由大模型生成"

    detail = client.get(f"{QA}/sessions/{session['id']}", headers=headers).json()
    assert [item["role"] for item in detail["messages"]] == ["user", "assistant"]


def test_ask_stream_reports_insufficient_without_deltas(client, make_user, bearer):
    """三处来源都无据时：不产出 delta，done 直接给出「资料不足」的助手消息。"""
    owner = make_user()
    headers = bearer(owner)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask/stream",
        headers=headers,
        json={"question": "量子纠缠在激光熔池中的调控机理是什么？"},
    )
    events = _read_sse(response)
    kinds = [item["type"] for item in events]
    assert kinds[:2] == ["user", "done"]
    assert "delta" not in kinds, "无依据时不应流式输出任何正文"
    assistant = next(item for item in events if item["type"] == "done")["assistant_message"]
    assert assistant["retrieval"]["insufficient"] is True
    assert "资料不足" in assistant["content"]
    assert assistant["citations"] == []


def test_ask_stream_reports_error_when_model_unavailable(client, make_user, bearer, make_document):
    """未配置大模型时：不产出 delta，done 明确报错（不编造内容）。"""
    owner = make_user()
    headers = bearer(owner)
    make_document(owner=owner, abstract=_LONG_ABSTRACT)
    session = client.post(f"{QA}/sessions", headers=headers, json={}).json()

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask/stream",
        headers=headers,
        json={"question": "扫描速度对球化与致密度有什么影响？"},
    )
    events = _read_sse(response)
    kinds = [item["type"] for item in events]
    assert kinds[:2] == ["user", "done"]
    assert "delta" not in kinds
    assistant = next(item for item in events if item["type"] == "done")["assistant_message"]
    assert "not_configured" in assistant["error"]
    assert assistant["content"] == ""
    assert assistant["retrieval"]["hit_count"] >= 1


def test_ask_stream_requires_authentication(client):
    response = client.post(f"{QA}/sessions/{uuid.uuid4()}/ask/stream", json={"question": "任意问题"})
    assert response.status_code == 401


def test_ask_stream_other_user_session_returns_404(client, make_user, bearer):
    owner = make_user(email="qa-stream-owner@imut.edu.cn")
    intruder = make_user(email="qa-stream-other@imut.edu.cn")
    session = client.post(f"{QA}/sessions", headers=bearer(owner), json={}).json()

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask/stream",
        headers=bearer(intruder),
        json={"question": "任意问题内容"},
    )
    assert response.status_code == 404


# ---------------- 能力自述与 Agent 集成 ----------------


def test_capabilities_reports_attachment_and_web_capabilities(client, make_user, bearer, make_document):
    owner = make_user()
    make_document(owner=owner)

    capabilities = client.get(f"{QA}/capabilities", headers=bearer(owner)).json()
    assert capabilities["llm_configured"] is False  # 测试环境未配置模型
    assert capabilities["model"] is None
    assert capabilities["prompt_version"] == "qa-v3"
    assert capabilities["default_top_k"] == 8
    assert capabilities["max_top_k"] == 20
    assert capabilities["auto_title"] is True
    assert ".pdf" in capabilities["attachment_suffixes"]
    assert ".docx" in capabilities["attachment_suffixes"]
    assert capabilities["attachment_max_bytes"] > 0
    assert "arXiv" in capabilities["web_search_sources"]
    assert capabilities["web_search_enabled"] is True
    assert "非向量语义检索" in capabilities["note"]
    assert "不做网页抓取" in capabilities["note"]


def test_capabilities_reports_actual_provider_model_not_legacy(
    client, make_user, bearer, make_document, monkeypatch
):
    """自述的模型名 = **实际会被调用的** provider 模型，不是旧单模型配置。

    2026-11-24 实测：`.env` 里遗留 `LLM_MODEL=deepseek-flash`，
    但 `LLM_PROVIDERS` 第一个是 qwen-cloud（`get_provider(None)` 返回它），
    于是 `/qa/capabilities` 自述 deepseek-flash、真实答复却标 qwen3.7-plus。
    """
    from app.services import llm_providers

    monkeypatch.setattr(
        llm_providers,
        "_env_map",
        lambda: {
            "LLM_BASE_URL": "https://api.deepseek.com",
            "LLM_MODEL": "old-legacy-model",  # 旧配置，实际不会被调用
            "LLM_API_KEY": "sk-legacy",
            "LLM_PROVIDERS": "qwen",
            "LLM_QWEN_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "LLM_QWEN_MODEL": "qwen3.7-plus",
            "LLM_QWEN_API_KEY": "sk-qwen",
        },
    )

    owner = make_user()
    make_document(owner=owner)

    capabilities = client.get(f"{QA}/capabilities", headers=bearer(owner)).json()
    assert capabilities["model"] == "qwen3.7-plus"
    assert llm_providers.get_provider(None).model == capabilities["model"]


def test_qa_agent_is_registered_and_callable(client, make_user, bearer, make_document):
    owner = make_user()
    headers = bearer(owner)
    make_document(owner=owner)

    catalog = client.get("/api/v1/agents/catalog", headers=headers).json()
    assert "qa" in {item["key"] for item in catalog}
    assert any(item["name"] == "文档问答 Agent" for item in catalog)

    run = client.post(
        "/api/v1/agents/run",
        headers=headers,
        json={"task": "什么是激光选区熔化的能量密度？", "agent": "qa"},
    )
    assert run.status_code == 201
    body = run.json()
    # 未配置大模型：Agent 必须如实失败，不产出编造答案
    assert body["status"] == "failed"
    assert body["result"] is None
    assert "问答失败" in body["error"]


def test_qa_endpoints_require_authentication(client):
    assert client.get(f"{QA}/capabilities").status_code == 401
    assert client.post(f"{QA}/sessions", json={}).status_code == 401
    assert client.get(f"{QA}/sessions").status_code == 401
    assert client.post(f"{QA}/sessions/{uuid.uuid4()}/attachments").status_code == 401
    assert client.delete(f"{QA}/attachments/{uuid.uuid4()}").status_code == 401


def test_qa_json_payload_is_utf8_json(client, make_user, bearer):
    """会话标题含中文时应原样返回（不依赖客户端编码假设）。"""
    owner = make_user()
    session = client.post(
        f"{QA}/sessions", headers=bearer(owner), json={"title": "中文标题：熔池监测"}
    ).json()
    assert session["title"] == "中文标题：熔池监测"
    assert session["title_source"] == "fallback"
    assert json.dumps(session, ensure_ascii=False)


# --------------------------------------------------------------------------------------
# 会话范围解析与预补建分块
#
# 回归背景：`_resolve_scope_documents` 的 else 分支里有一句提前 `return []`，把刚拼好的
# tag/year 条件丢掉了 —— 于是「按标签设范围的会话」永远走不到预补建分块，新导入、
# 尚未分块的文献在**部分命中**时静默缺席（零命中时反而有兜底能救）。这组用例锁住修复。
# --------------------------------------------------------------------------------------


def test_scope_narrowed_requires_doc_ids_tag_or_year():
    """空 scope 不触发预补建，否则每一问都会给全库前 N 篇建块。"""
    assert qa_service._scope_narrowed({}) is False
    assert qa_service._scope_narrowed({"doc_ids": []}) is False
    assert qa_service._scope_narrowed({"doc_ids": [], "tag": ""}) is False
    assert qa_service._scope_narrowed({"doc_ids": [str(uuid.uuid4())]}) is True
    assert qa_service._scope_narrowed({"tag": "LPBF"}) is True
    assert qa_service._scope_narrowed({"year": 2024}) is True


def test_pending_chunks_intersect_doc_ids_and_tag(db, make_user, make_document):
    """doc_ids 与 tag 取交集：范围内的补，范围外（同 tag）不许越界。"""
    owner = make_user()
    a = make_document(owner=owner, title="范围 A", tags=["LPBF"])
    b = make_document(owner=owner, title="范围 B", tags=["LPBF"])
    c = make_document(owner=owner, title="范围外 C", tags=["LPBF"])

    scope = {"doc_ids": [str(a.id), str(b.id)], "tag": "LPBF"}
    pending = qa_service._pending_chunk_documents(db, actor=owner, scope=scope, limit=50)

    got = {doc.id for doc in pending}
    assert got == {a.id, b.id}
    # C 同 tag 但不在 doc_ids 里：交集语义必须把它排除
    assert c.id not in got


def test_pending_chunks_window_advances(db, make_user, make_document):
    """连问两次时窗口单调推进：第二次补到的是上次剩下的，不是同一批。

    必须显式造不同的 `created_at` —— 三篇同秒会让「取前 N 篇」的顺序不确定，
    断言就会偶发失败（反例见下一条用例）。
    """
    owner = make_user()
    docs = [make_document(owner=owner, title=f"窗口 {i}", tags=["LPBF"]) for i in range(3)]
    now = datetime.now(timezone.utc)
    for offset, doc in enumerate(docs):
        doc.created_at = now - timedelta(days=3 - offset)  # docs[0] 最旧、docs[2] 最新
        db.commit()

    scope = {"tag": "LPBF"}
    first = qa_service._pending_chunk_documents(db, actor=owner, scope=scope, limit=2)
    assert len(first) == 2
    assert {doc.id for doc in first} == {docs[2].id, docs[1].id}  # 按入库时间倒序
    rag.ensure_chunks(db, first)

    second = qa_service._pending_chunk_documents(db, actor=owner, scope=scope, limit=2)
    assert {doc.id for doc in second} == {docs[0].id}
    assert {doc.id for doc in first}.isdisjoint({doc.id for doc in second})


def test_pending_chunks_same_created_at_covers_all(db, make_user, make_document):
    """`created_at` 完全相同时截断顺序不确定，但两轮并集必须覆盖全部（防 flaky 写法）。"""
    owner = make_user()
    docs = [make_document(owner=owner, title=f"同刻 {i}", tags=["LPBF"]) for i in range(3)]
    same = datetime.now(timezone.utc)
    for doc in docs:
        doc.created_at = same
        db.commit()

    scope = {"tag": "LPBF"}
    first = qa_service._pending_chunk_documents(db, actor=owner, scope=scope, limit=2)
    rag.ensure_chunks(db, first)
    second = qa_service._pending_chunk_documents(db, actor=owner, scope=scope, limit=2)

    # 不断言「取到哪两篇」，只断言窗口在推进：并集覆盖全部
    assert {doc.id for doc in first} | {doc.id for doc in second} == {doc.id for doc in docs}


def test_pending_chunks_rejects_invalid_doc_id(db, make_user):
    """非法 id 仍须 400 INVALID_DOC_ID（抽函数时别把校验丢掉，否则会变成 500）。"""
    owner = make_user()
    with pytest.raises(ApiError) as excinfo:
        qa_service._pending_chunk_documents(
            db, actor=owner, scope={"doc_ids": ["not-a-uuid"]}, limit=10
        )
    assert excinfo.value.code == "INVALID_DOC_ID"
    assert excinfo.value.status_code == 400


# ---------------- 课题范围（B4-23）----------------
#
# 三种失败模式各写一条，因为它们对用户的表现完全不同：
#   1. 选了课题但检索没被限制 → 答案引用了别的课题的文献（**最严重**，用户看不出来）
#   2. 课题 id 不合法 → 500（应该是 400）
#   3. 课题不存在 → 会话建成了但之后永远答「资料不足」（应该是当场 404）


def test_scope_project_id_limits_retrieval(
    client, db, make_user, bearer, make_document, enable_llm, monkeypatch
):
    """选中某课题后，答案只引用该课题的文献。"""
    from app.models.project import ResearchProject

    owner = make_user()
    headers = bearer(owner)
    project = ResearchProject(owner_id=owner.id, name="激光增材")
    other_project = ResearchProject(owner_id=owner.id, name="财务")
    db.add_all([project, other_project])
    db.commit()

    inside = make_document(owner=owner, title="课题内文献：球化成因", abstract=_LONG_ABSTRACT)
    outside = make_document(owner=owner, title="课题外文献：热处理", abstract=_LONG_ABSTRACT)
    inside.project_id = project.id
    outside.project_id = other_project.id
    db.commit()

    session = client.post(
        f"{QA}/sessions", headers=headers, json={"scope": {"project_id": str(project.id)}}
    ).json()
    assert session["scope"]["project_id"] == str(project.id)

    _stub_llm(
        monkeypatch,
        {
            "answer": "课题内回答 [K1]",
            "citation_keys": ["K1"],
            "insufficient": False,
            "insufficient_reason": None,
            "supplements": [],
            "followups": [],
        },
    )

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={"question": "球化与未熔合是怎么形成的？"},
    )
    assert response.status_code == 200, response.text
    citations = response.json()["assistant_message"]["citations"]
    assert citations, "课题内应有可引用文献"
    assert {item["document_id"] for item in citations} == {str(inside.id)}
    assert str(outside.id) not in {item["document_id"] for item in citations}


def test_scope_project_id_invalid_uuid_is_400(client, make_user, bearer):
    """非法 id 报 400，不是 500。"""
    owner = make_user()
    response = client.post(
        f"{QA}/sessions", headers=bearer(owner), json={"scope": {"project_id": "not-a-uuid"}}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_PROJECT_ID"


def test_scope_project_id_unknown_is_404(client, make_user, bearer):
    """课题不存在时**当场**报错。

    不报的话：会话建成了，之后问什么都答「资料不足」——
    用户会以为文献没导入，而真正的原因是那个课题已经被删了。
    """
    owner = make_user()
    response = client.post(
        f"{QA}/sessions", headers=bearer(owner), json={"scope": {"project_id": str(uuid.uuid4())}}
    )
    assert response.status_code == 404
    assert response.json()["code"] == "PROJECT_NOT_FOUND"


def test_scope_project_and_doc_ids_are_intersected(
    client, db, make_user, bearer, make_document
):
    """课题与 doc_ids 是**交集**，不是替换。

    用户可能想「在这个课题里挑这几篇」。若按替换处理，选了两篇却把
    整个课题都算进范围，答案会引用他没选的那几篇。
    """
    from app.models.project import ResearchProject

    owner = make_user()
    project = ResearchProject(owner_id=owner.id, name="激光增材")
    db.add(project)
    db.commit()

    kept = make_document(owner=owner, title="留：球化", abstract=_LONG_ABSTRACT)
    dropped = make_document(owner=owner, title="去：热处理", abstract=_LONG_ABSTRACT)
    kept.project_id = project.id
    dropped.project_id = project.id
    db.commit()

    session = client.post(
        f"{QA}/sessions",
        headers=bearer(owner),
        json={"scope": {"project_id": str(project.id), "doc_ids": [str(kept.id)]}},
    ).json()
    assert session["scope"]["doc_ids"] == [str(kept.id)]
    assert session["scope"]["project_id"] == str(project.id)


def test_scope_without_project_covers_whole_library(client, make_user, bearer):
    """不传 project_id 时 scope 里就不该出现这个键（保持旧数据形状）。"""
    owner = make_user()
    session = client.post(f"{QA}/sessions", headers=bearer(owner), json={}).json()
    assert "project_id" not in session["scope"]

def test_reader_single_doc_ask_carries_chunk_index(
    client, make_user, bearer, make_document, enable_llm, monkeypatch
):
    """「问这篇」（P4）的调用形状：会话 scope 只有这一篇 + 提问显式带 scope、不联网。

    与 `test_scope_doc_ids_limits_retrieval` 的分工：那条只判「范围对不对」；
    这条判**引用带 `chunk_index`** —— 阅读器右栏的「第 N 段」就是它 + 1，
    没有这个字段，答案只能显示一条没有出处的引用。
    """
    owner = make_user()
    headers = bearer(owner)
    target = make_document(owner=owner, title="目标文献：扫描速度与致密度", abstract=_LONG_ABSTRACT)
    other = make_document(owner=owner, title="无关文献：热处理", abstract=_LONG_ABSTRACT)

    session = client.post(
        f"{QA}/sessions", headers=headers, json={"scope": {"doc_ids": [str(target.id)]}}
    ).json()

    _stub_llm(
        monkeypatch,
        {
            "answer": "扫描速度过高会造成球化与未熔合 [K1]。",
            "citation_keys": ["K1"],
            "insufficient": False,
            "insufficient_reason": None,
            "supplements": [],
            "followups": [],
        },
    )

    response = client.post(
        f"{QA}/sessions/{session['id']}/ask",
        headers=headers,
        json={
            "question": "这篇的扫描速度怎样影响致密度？",
            "scope": {"doc_ids": [str(target.id)]},
            "web_search": False,
        },
    )
    assert response.status_code == 200
    citations = response.json()["assistant_message"]["citations"]
    assert citations, "应该有引用"
    assert {item["document_id"] for item in citations} == {str(target.id)}
    assert all(item["origin"] == "library" for item in citations)
    assert all(isinstance(item["chunk_index"], int) for item in citations)
    assert str(other.id) not in {item["document_id"] for item in citations}
