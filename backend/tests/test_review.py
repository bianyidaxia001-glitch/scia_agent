"""综述生成与引用校验的测试（FR2.5）。

重点验证「引用可溯源」这一硬约束：
- 引用能对应到真实片段 → 计入可溯源；引用不存在的编号 → 计入不可溯源；
- 章节内容与所引片段的词面支撑度过低 → 标记为不可溯源章节，供人工复核；
- 未配置大模型时**明确拒绝**，绝不用规则拼凑内容冒充模型输出。
"""

import json
import re

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.audit import AuditLog
from app.models.review import Review, ReviewStatus
from app.models.user import UserRole
from app.services import chunking, llm, prompts, review as review_service

REVIEWS = "/api/v1/reviews"
RAG = "/api/v1/rag"


@pytest.fixture
def small_chunks(monkeypatch):
    """把分块尺寸调小，使测试文献产生多个片段（便于构造多引用场景）。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "CHUNK_SIZE", 140)
    monkeypatch.setattr(settings, "CHUNK_OVERLAP", 20)
    return settings


@pytest.fixture
def llm_stub(monkeypatch):
    """替换大模型调用：从提示词中读出可用引用编号，并「基于被引用片段」写作。

    这样既能验证「提示词确实带编号资料块」，又能构造「引用不存在编号」等边界场景；
    章节内容取自被引用片段本身，符合真实模型「依据片段作答」的行为，使支撑度检查有意义。
    """

    def _block_text(user_prompt: str, key: str) -> str:
        pattern = rf"\[{key}\][^\n]*\n正文片段：(.+?)(?:\n\n|\Z)"
        match = re.search(pattern, user_prompt, re.S)
        return (match.group(1) if match else "").strip()

    def _install(*, sections: int = 2, invalid_key: bool = False):
        captured: dict = {}

        def _stub(*, system, user, client=None, temperature=0.2, max_tokens=3000):  # noqa: ANN001, ANN202
            # 抽取表（B4-1）走的是同一个 chat_json，但提示词不同、返回结构不同。
            # 按 system 里有没有「信息抽取」分流 —— 否则抽取那一步会拿到综述的
            # payload（没有 rows），表永远 unavailable，这条链路等于没测。
            # 分节撰写（B4-4）：每节一个请求，返回 {content, used_rows, research_gaps}
            if "只写一节" in system:
                captured.setdefault("system", system)
                captured.setdefault("user", user)
                keys = sorted(
                    set(re.findall(r"\[(K\d+)\]", user)), key=lambda item: int(item[1:])
                )
                if not keys:
                    return (
                        {"content": "资料不足，待补充。", "used_rows": [], "research_gaps": []},
                        "stub-model",
                    )
                # 必须**锚到行首**：提示词的 JSON 示例里也写着 `[K1] 形式的引用标记`，
                # 不锚会先匹配到那一行，正文就变成「形式的引用标记」，
                # 支撑度算出 0、整节判成不可溯源（实测踩过）
                snippet = re.search(rf"(?m)^\[{keys[0]}\] (.+)$", user)
                text = (snippet.group(1) if snippet else "").strip()
                wants_gaps = "是否顺带产出 research_gaps：是" in user
                body = f"{text[:80]}（依据片段 [{keys[0]}]）"
                # 只让**第一节**整节失效：它只引用了一个不存在的编号，没有一个有效来源。
                # 五节各插一条会让「不可溯源章节 = 1」失去意义（要测的是
                # 「坏的那一节被单独标出来，其余四节照常可溯源」）
                if invalid_key and "研究背景与问题" in user:
                    body = "该结论引用了不存在的片段 [K99]。"
                payload = {
                    "content": body,
                    "used_rows": [1],
                    "research_gaps": [f"{text[:40]}（待补充）"] if wants_gaps else [],
                }
                return payload, "stub-model"

            if "信息抽取" in system:
                rows = []
                for line in user.splitlines():
                    match = re.match(r"^(\d+)\. .*?可用编号：(.+)$", line)
                    if not match:
                        continue
                    keys = re.findall(r"K\d+", match.group(2))
                    rows.append(
                        {
                            "document": int(match.group(1)),
                            "cells": {
                                "方法": f"激光粉末床熔融 [{keys[0]}]",
                                # 样本必须有内容：否则「数据、样本与指标口径」那节
                                # 选不到任何行、天然没有引用，会多出一个不可溯源章节，
                                # 与本用例要测的「坏的那一节被单独标出」无关
                                "样本": f"316L 不锈钢试样 [{keys[0]}]",
                                "结论": f"致密度随能量密度上升 [{keys[-1]}]",
                                "局限": "未讨论批量一致性 [K1]",
                            },
                        }
                    )
                return {"rows": rows}, "stub-model"

            captured["system"] = system
            captured["user"] = user
            keys = sorted(set(re.findall(r"\[(K\d+)\]", user)), key=lambda item: int(item[1:]))
            assert keys, "提示词中必须包含带编号的资料块"
            first = keys[0]
            second = keys[1] if len(keys) > 1 else keys[0]

            body = [
                {
                    "heading": "研究背景与问题",
                    "content": f"{_block_text(user, first)[:80]}（依据片段 [{first}]）",
                },
                {
                    "heading": "主要方法路线",
                    "content": f"{_block_text(user, second)[:80]}（依据片段 [{second}]）",
                },
            ][:sections]
            if invalid_key:
                body.append({"heading": "不存在的引用", "content": "该结论引用了不存在的片段 [K99]。"})

            payload = {
                "sections": body,
                "comparison_table": {
                    "columns": ["维度", "研究A"],
                    "rows": [["扫描速度", f"提高则致密度下降 [{first}]"]],
                },
                "timeline": [{"year": 2024, "event": f"原位质量预测研究 [{second}]"}],
                "research_gaps": [f"{_block_text(user, first)[:40]}（待补充 [{first}]）"],
            }
            return payload, "stub-model"

        # **三个模块都要换**：抽表、分节撰写各自 import 了 chat_json，
        # 只换 review 那个等于让另外两步去打真模型（会被 not_configured 兜成
        # 「抽取表 unavailable」，测试照绿不误 —— 但断言的内容是假的）
        for module in ("review", "review_extract", "review_sections"):
            monkeypatch.setattr(f"app.services.{module}.chat_json", _stub)
        return captured

    return _install


def _actions(db) -> list[str]:
    db.expire_all()
    return [row.action for row in db.scalars(select(AuditLog).order_by(AuditLog.created_at)).all()]


# --------------------------------------------------------------------------------------
# 大模型客户端
# --------------------------------------------------------------------------------------


def test_chat_json_without_model_configuration_fails_explicitly() -> None:
    """未配置模型时必须明确报错（而不是返回伪造内容）。"""
    with pytest.raises(llm.LLMError) as excinfo:
        llm.chat_json(system="s", user="u")

    assert excinfo.value.kind == "not_configured"
    assert "LLM_BASE_URL" in str(excinfo.value)


def test_chat_json_parses_openai_compatible_response(monkeypatch) -> None:
    """能解析 OpenAI 兼容响应（含 ```json 围栏）。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://llm.local/v1")
    monkeypatch.setattr(settings, "LLM_MODEL", "test-model")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        body = json_loads(request.content)
        assert body["model"] == "test-model"
        assert body["response_format"] == {"type": "json_object"}
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [{"message": {"content": '```json\n{"ok": true}\n```'}}],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    payload, model_name = llm.chat_json(system="s", user="u", client=client)

    assert payload == {"ok": True}
    assert model_name == "test-model"


def test_chat_json_reports_invalid_response(monkeypatch) -> None:
    """响应不是合法 JSON 时归为 invalid_response。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://llm.local/v1")
    monkeypatch.setattr(settings, "LLM_MODEL", "test-model")

    handler = lambda _request: httpx.Response(  # noqa: E731
        200, json={"choices": [{"message": {"content": "这不是 JSON"}}]}
    )

    with pytest.raises(llm.LLMError) as excinfo:
        llm.chat_json(system="s", user="u", client=httpx.Client(transport=httpx.MockTransport(handler)))

    assert excinfo.value.kind == "invalid_response"


def test_chat_json_reports_network_error(monkeypatch) -> None:
    """HTTP 500 归为 network（可重试）。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://llm.local/v1")
    monkeypatch.setattr(settings, "LLM_MODEL", "test-model")

    handler = lambda _request: httpx.Response(500, text="boom")  # noqa: E731

    with pytest.raises(llm.LLMError) as excinfo:
        llm.chat_json(system="s", user="u", client=httpx.Client(transport=httpx.MockTransport(handler)))

    assert excinfo.value.kind == "network"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('前置说明 {"a": 1} 后置说明', {"a": 1}),
    ],
)
def test_parse_json_content_tolerates_wrappers(raw: str, expected: dict) -> None:
    """容忍代码围栏与前后说明文字。"""
    assert llm.parse_json_content(raw) == expected


def test_parse_json_content_rejects_non_object() -> None:
    """返回数组等非对象结构视为无效。"""
    with pytest.raises(llm.LLMError):
        llm.parse_json_content("[1, 2, 3]")


def json_loads(content: bytes) -> dict:
    """解析请求体（MockTransport 里用）。"""
    return json.loads(content.decode("utf-8"))


# --------------------------------------------------------------------------------------
# 引用校验（核心）
# --------------------------------------------------------------------------------------


def _registry(count: int = 3) -> dict[str, dict]:
    """构造引用注册表：每个键的片段内容与其被引用的章节主题一致（模拟真实检索片段）。"""
    snippets = {
        1: "激光选区熔化中扫描速度与激光功率共同决定熔池形貌，并直接影响致密度。",
        2: "通过高速摄像监测熔池辐射强度，可用于预测孔隙率与成形质量。",
        3: "缺少面向不同粉末材料的系统实验，需要更多工艺验证与数据积累。",
    }
    return {
        f"K{index}": {
            "chunk_id": f"chunk-{index}",
            "document_id": f"doc-{index}",
            "document_title": "激光选区熔化工艺参数与致密度关系研究",
            "authors": ["San Zhang"],
            "year": 2024,
            "venue": "Additive Manufacturing",
            "chunk_index": index,
            "char_start": index * 100,
            "char_end": index * 100 + 100,
            "snippet": snippets.get(index, snippets[1]),
        }
        for index in range(1, count + 1)
    }


def test_validate_citations_all_traceable() -> None:
    """全部引用都能对应到真实片段、且内容有词面支撑时，可溯源率为 1。"""
    content = {
        "sections": [
            {"heading": "背景", "content": "扫描速度与激光功率共同决定熔池形貌 [K1]。"},
            {"heading": "方法", "content": "高速摄像监测熔池辐射强度可用于预测孔隙率 [K2]。"},
        ],
        "research_gaps": ["缺少面向不同粉末材料的系统实验 [K3]"],
    }

    report = review_service.validate_citations(content, _registry())

    assert report.total == 3
    assert report.traceable == 3
    assert report.rate == 1.0
    assert report.untraceable_sections == 0
    assert all(item.traceable for item in report.sections)


def test_validate_citations_flags_missing_key() -> None:
    """引用了不存在的编号时，可溯源率下降（必须能识别出来）。"""
    content = {
        "sections": [
            {"heading": "背景", "content": "扫描速度影响熔池形貌 [K1]。"},
            {"heading": "存疑", "content": "另一条无法核实的结论 [K99]。"},
        ]
    }

    report = review_service.validate_citations(content, _registry())

    assert report.total == 2
    assert report.traceable == 1
    assert report.rate == 0.5
    assert report.untraceable_sections == 1
    assert report.sections[1].valid_keys == []


def test_validate_citations_flags_low_lexical_support() -> None:
    """引用了真实片段、但内容与该片段词面几乎无重合 → 判为不可溯源章节。"""
    content = {
        "sections": [
            {
                "heading": "跑偏的章节",
                "content": "量子计算与分子动力学模拟完全无关的内容描述 [K1]。",
            }
        ]
    }

    report = review_service.validate_citations(content, _registry())

    assert report.traceable == 1  # 引用编号本身是有效的
    assert report.untraceable_sections == 1  # 但章节支撑度不足
    assert report.sections[0].traceable is False
    assert report.sections[0].unsupported_terms


def test_validate_citations_without_citations() -> None:
    """没有任何引用标记时，可溯源率为 None（不虚构数值）。"""
    report = review_service.validate_citations({"sections": [{"heading": "x", "content": "无引用"}]}, _registry())

    assert report.total == 0
    assert report.traceable == 0
    assert report.rate is None


# --------------------------------------------------------------------------------------
# 生成流程
# --------------------------------------------------------------------------------------


def test_generate_review_without_model_configured(db, make_user, make_document, small_chunks) -> None:
    """未配置模型：明确拒绝并留下失败记录（可排查），不产出任何内容。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)

    with pytest.raises(ApiError) as excinfo:
        review_service.generate_review(db, actor=user, topic="激光选区熔化致密度")

    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"

    db.expire_all()
    failed = db.scalars(select(Review)).all()
    assert len(failed) == 1
    assert failed[0].status == ReviewStatus.failed.value
    assert "LLM_BASE_URL" in (failed[0].error or "")
    assert "review.generate" in _actions(db)


def test_generate_review_success_with_citations(
    db, make_user, make_document, small_chunks, llm_stub
) -> None:
    """正常生成：内容结构化、引用可定位（含字符区间）、可溯源率为 1。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    captured = llm_stub()

    review = review_service.generate_review(db, actor=user, topic="激光选区熔化致密度")

    assert review.status == ReviewStatus.completed.value
    assert review.model == "stub-model"
    # 单字段记两套提示词：家族版本 + 实际写正文的版本（B4-4）
    assert review.prompt_version.startswith(prompts.PROMPT_VERSION)
    assert "review-section" in review.prompt_version
    assert review.document_count == 1
    assert review.chunk_count >= 1
    assert review.generation_ms is not None
    assert review.citation_total >= 3
    assert review.citation_traceable == review.citation_total
    assert review.traceable_rate == 1.0

    content = review.content or {}
    assert content["retrieval_mode"] in {"relevance", "fallback_first_chunks"}
    assert content["sections"]
    # B4-4：一次调用改成五节分写，旧的 comparison_table / timeline 不再产出
    assert content["generation_mode"] == "per_section"
    assert len(content["sections"]) == 5
    assert content["sections"][0]["heading"] == "研究背景与问题"
    assert content["extraction_table"]["status"] == "ok"
    assert content["research_gaps"], "最后一节要产出研究空白"

    citations = content["citations"]
    assert citations
    for item in citations:
        assert item["document_id"]
        assert item["chunk_id"]
        assert item["char_end"] > item["char_start"]
        assert item["document_title"] == "激光选区熔化工艺参数与致密度关系研究"

    # 提示词必须包含编号资料块与硬约束说明（B4-4 之后看的是**分节**提示词）
    assert "[K1]" in captured["user"]
    assert "只写一节" in captured["system"]
    assert "只输出 JSON" in captured["system"]
    assert "禁止引入资料之外" in captured["system"]

    assert "review.generate" in _actions(db)
    db.expire_all()
    audits = db.scalars(select(AuditLog).where(AuditLog.action == "review.generate")).all()
    assert audits[-1].detail["traceable_rate"] == 1.0


def test_generate_review_marks_untraceable_citations(
    db, make_user, make_document, small_chunks, llm_stub
) -> None:
    """模型引用了不存在的编号时，可溯源率下降且不可溯源章节被记录。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    llm_stub(invalid_key=True)

    review = review_service.generate_review(db, actor=user, topic="激光选区熔化致密度")

    assert review.citation_total == review.citation_traceable + 1
    assert review.traceable_rate is not None and review.traceable_rate < 1
    check = (review.content or {})["citation_check"]
    assert check["untraceable_sections"] == 1
    # B4-4：坏的是第一节，其余四节仍可溯源 —— 分节之后能定位到**哪一节**引错了
    marked = [item for item in check["sections"] if not item["traceable"]]
    assert [item["heading"] for item in marked] == ["研究背景与问题"]


def test_generate_review_reports_llm_failure(db, make_user, make_document, small_chunks, monkeypatch) -> None:
    """模型调用失败：返回 502 并保留失败记录（不静默、不兜底编造）。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)

    def _boom(**_kwargs):
        raise llm.LLMError("连接被拒绝", kind="network")

    # 三个模块都打桩：抽表那一步会自己吞 LLMError（记 unavailable），
    # 只打 review 的话本节走的是真模型 → not_configured(422)，
    # 断言 502 就会失败，而失败原因与「正文写不出来」无关
    for module in ("review", "review_extract", "review_sections"):
        monkeypatch.setattr(f"app.services.{module}.chat_json", _boom)

    with pytest.raises(ApiError) as excinfo:
        review_service.generate_review(db, actor=user, topic="激光选区熔化致密度")

    assert excinfo.value.status_code == 502
    assert excinfo.value.code == "LLM_CALL_FAILED"
    db.expire_all()
    failed = db.scalars(select(Review)).all()
    assert failed[-1].status == ReviewStatus.failed.value


def test_generate_review_falls_back_when_topic_not_retrieved(
    db, make_user, make_document, small_chunks, llm_stub
) -> None:
    """**用户明确指定了文献**时，主题词不命中片段也照样生成，并如实标注 retrieval_mode。

    2026-12-02 改：这个退路原来对「按主题选文献」的路径也生效 ——
    于是「库里没有这个方向」会退化成「拿任意片段生成一篇顶着用户主题的综述」，
    正是串领域 confusion 的成因（实测生成过「金融 + 增材制造」两领域并列的 IDR）。

    现在退路只在显式 `doc_ids` 时生效：用户已经点名了这几篇，
    主题词对不上就按序取块是合理的（他要的就是"就这几篇"）。
    按主题选文献时若选不出来，直接报 NO_DOCUMENTS（见下一条用例）。
    """
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user)
    llm_stub()

    review = review_service.generate_review(
        db, actor=user, topic="完全不相关的主题词xyz", doc_ids=[document.id]
    )

    content = review.content or {}
    assert content["retrieval_mode"] == "fallback_first_chunks"
    assert review.status == ReviewStatus.completed.value


def test_generate_review_rejects_topic_without_literature(
    db, make_user, make_document, small_chunks, llm_stub
) -> None:
    """没有显式指定文献、且库里没有该方向的文献时如实拒绝，不硬凑。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    llm_stub()

    with pytest.raises(ApiError) as excinfo:
        review_service.generate_review(db, actor=user, topic="完全不相关的主题词xyz")

    assert excinfo.value.code == "NO_DOCUMENTS"


def test_generate_review_requires_documents(db, make_user) -> None:
    """没有可用文献时给出可操作错误。"""
    user = make_user(email="member@imut.edu.cn")

    with pytest.raises(ApiError) as excinfo:
        review_service.generate_review(db, actor=user, topic="激光")

    assert excinfo.value.code == "NO_DOCUMENTS"


def test_generate_review_rejects_foreign_documents(db, make_user, make_document, llm_stub, small_chunks) -> None:
    """不能用他人的私有文献生成综述。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    document = make_document(owner=owner, visibility="private")
    llm_stub()

    with pytest.raises(ApiError) as excinfo:
        review_service.generate_review(db, actor=other, topic="激光", doc_ids=[document.id])

    assert excinfo.value.status_code == 404


def test_generate_review_builds_chunks_automatically(
    db, make_user, make_document, small_chunks, llm_stub
) -> None:
    """综述前会自动补齐分块（用户无需手动重建）。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user)
    llm_stub()

    review = review_service.generate_review(db, actor=user, topic="激光选区熔化致密度")

    assert chunking.chunk_count(db, document.id) > 0
    assert review.status == ReviewStatus.completed.value


# --------------------------------------------------------------------------------------
# 接口层
# --------------------------------------------------------------------------------------


def test_api_generate_review_without_model_returns_422(client, db, make_user, bearer, make_document) -> None:
    """接口层：未配置模型返回 422 且带可操作提示。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)

    resp = client.post(REVIEWS, headers=bearer(user), json={"topic": "激光选区熔化致密度"})

    assert resp.status_code == 422
    assert resp.json()["code"] == "MODEL_NOT_CONFIGURED"
    assert "LLM_BASE_URL" in resp.json()["message"]


def test_api_model_status_endpoint(client, make_user, bearer) -> None:
    """模型状态接口应如实告知是否可生成，并给出提示词版本。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.get(f"{REVIEWS}/meta/model", headers=bearer(user))

    assert resp.status_code == 200
    body = resp.json()
    assert body["llm_configured"] is False
    assert body["prompt_version"].startswith(prompts.PROMPT_VERSION)
    assert "未配置大模型" in body["message"]


def test_api_generate_and_read_review(
    client, db, make_user, bearer, make_document, small_chunks, llm_stub
) -> None:
    """接口层：生成 → 详情（含章节/引用/校验）→ 列表 → 删除。"""
    user = make_user(email="member@imut.edu.cn", full_name="张同学")
    make_document(owner=user)
    llm_stub()

    created = client.post(
        REVIEWS, headers=bearer(user), json={"topic": "激光选区熔化致密度", "max_chunks": 6}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "completed"
    assert body["owner_display_name"] == "张同学"
    assert body["traceable_rate"] == 1.0
    assert body["prompt_version"].startswith(prompts.PROMPT_VERSION)
    assert body["sections"] and body["sections"][0]["citations"]
    assert body["citations"] and body["citations"][0]["char_end"] > 0
    assert body["citation_check"]["traceable_citations"] == body["citation_check"]["total_citations"]
    assert body["retrieval_mode"] in {"relevance", "fallback_first_chunks"}

    # 论断级审计（R9，2026-12-03）：章节级之外多一层逐句判定。
    #
    # 这里**不断言 orphan == 0** —— stub 生成的是「两句正文 + 一个句末括号注解」，
    # 其中第一句确实没有引用标记。按提示词要求（「每个论断后必须标注」）
    # 它就该被判 orphan。断言「没有 orphan」等于把测试写成迎合实现。
    # 只验结构与自洽性；判定逻辑的正确性由 tests/test_citation_audit.py 的 14 条覆盖。
    claim = body["claim_audit"]
    assert claim is not None
    assert claim["total_sentences"] >= 1
    assert claim["cited_sentences"] + claim["orphan_sentences"] <= claim["total_sentences"]
    assert claim["traceable_rate"] is None or 0.0 <= claim["traceable_rate"] <= 1.0
    # problems 只含有问题的句子，且条数与两个计数一致
    assert len(claim["problems"]) == (
        claim["orphan_sentences"] + claim["unsupported_sentences"]
    )
    assert all(item["status"] in {"orphan", "unsupported"} for item in claim["problems"])

    detail = client.get(f"{REVIEWS}/{body['id']}", headers=bearer(user))
    assert detail.status_code == 200
    assert detail.json()["extraction_table"]["status"] == "ok"

    listing = client.get(f"{REVIEWS}?mine=true", headers=bearer(user)).json()
    assert listing["total"] == 1

    assert client.delete(f"{REVIEWS}/{body['id']}", headers=bearer(user)).status_code == 204
    assert client.get(f"{REVIEWS}/{body['id']}", headers=bearer(user)).status_code == 404


def test_api_review_visibility(client, make_user, bearer, make_document, small_chunks, llm_stub) -> None:
    """综述仅本人与管理员可见。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    make_document(owner=owner)
    llm_stub()

    review = client.post(REVIEWS, headers=bearer(owner), json={"topic": "激光选区熔化致密度"}).json()

    assert client.get(f"{REVIEWS}/{review['id']}", headers=bearer(other)).status_code == 404
    assert client.get(f"{REVIEWS}/{review['id']}", headers=bearer(admin)).status_code == 200
    assert client.get(f"{REVIEWS}?mine=true", headers=bearer(other)).json()["total"] == 0


def test_api_rag_capabilities_is_honest(client, make_user, bearer) -> None:
    """能力说明接口必须如实标注：关键词可用、向量与混合检索未实现。

    2026-12-03（B1-3）：原先断言 `"R28" in notes`，但 R28 是内部风险编号，
    出现在界面上用户只会困惑。改成断言「说清了未启用」，而不是断言内部编号。
    """
    user = make_user(email="member@imut.edu.cn")

    body = client.get(f"{RAG}/capabilities", headers=bearer(user)).json()

    assert body["backend"] == "keyword"
    assert body["keyword_search"] is True
    assert body["vector_search"] is False
    assert body["hybrid_search"] is False
    assert "未启用" in body["notes"]
    # 内部编号不得出现在给用户看的说明里
    assert "R28" not in body["notes"]


def test_api_rag_search_reindex_and_chunks(client, db, make_user, bearer, make_document) -> None:
    """接口层：重建分块 → 查看分块 → 片段检索（可见性与可定位性）。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user)
    headers = bearer(user)

    reindexed = client.post(f"{RAG}/documents/{document.id}/reindex", headers=headers)
    assert reindexed.status_code == 200, reindexed.text
    assert reindexed.json()["chunks"] >= 1

    chunks = client.get(f"{RAG}/documents/{document.id}/chunks", headers=headers).json()
    assert chunks["count"] == reindexed.json()["chunks"]
    assert chunks["source"] == "metadata"
    assert chunks["items"][0]["char_start"] >= 0

    found = client.post(
        f"{RAG}/search", headers=headers, json={"query": "扫描速度 致密度", "limit": 5}
    )
    assert found.status_code == 200
    body = found.json()
    assert body["total"] >= 1
    assert body["items"][0]["document_id"] == str(document.id)
    assert body["items"][0]["citation_key"].startswith(str(document.id))
    assert body["items"][0]["char_end"] > body["items"][0]["char_start"]
    assert "rag.search" in _actions(db)


def test_api_rag_search_is_visibility_scoped(client, make_user, bearer, make_document) -> None:
    """他人私有文献的片段不会出现在检索结果中。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    document = make_document(owner=owner, visibility="private")
    client.post(f"{RAG}/documents/{document.id}/reindex", headers=bearer(owner))

    body = client.post(
        f"{RAG}/search", headers=bearer(other), json={"query": "激光选区熔化", "limit": 5}
    ).json()

    assert body["total"] == 0


def test_generate_reports_per_section_progress(db, make_user, make_document, small_chunks, llm_stub) -> None:
    """进度要按节报，不是「写正文」一格走完（B4-4）。

    浮窗上显示「7/10 · 正在写第 3/5 节：数据、样本与指标口径」——
    用户才知道卡在哪一节，而不是对着一根不动的进度条干等。
    """
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    llm_stub()

    steps: list[tuple[str, int, int]] = []
    review_service.generate_review(
        db, actor=user, topic="激光选区熔化致密度", on_progress=lambda s, c, t: steps.append((s, c, t))
    )

    labels = [stage for stage, _current, _total in steps]
    assert any("正在写第 1/5 节：研究背景与问题" in label for label in labels)
    assert any("正在写第 5/5 节：研究空白与建议" in label for label in labels)
    # 步数单调递增且以总步数收尾
    currents = [current for _stage, current, _total in steps]
    assert currents == sorted(currents)
    assert all(total == review_service.progress_total() for _stage, _current, total in steps)
    assert currents[-1] == review_service.progress_total()
    assert review_service.progress_total() == len(review_service.STAGES) - 1 + 5
