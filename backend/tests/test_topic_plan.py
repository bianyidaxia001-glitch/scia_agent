"""科研选题（菜单 #1）：三维度解析、防造假校验、接口鉴权与落库。

这里钉的是「错了也不会报错、但会骗人」的地方：
1. 模型把 source 返回成对象时，里面的 document_id 必须能被取出来，
   否则真实文献依据会被防造假校验误降级成「模型推演」；
2. 标了 literature 却指不出本次材料里的文献，必须强制降级——
   答辩被问「这条哪来的」要能答上来；
3. 接口必须登录，否则任何人不带 token 就能烧大模型额度；
4. 生成的方案必须落库，否则「选定/放弃」「换一批」「带入实验」都做不了。
"""

from __future__ import annotations

import uuid

import pytest

from app.services import topic_planning
from app.services.topic_planning import _parse_dimensions


# --------------------------------------------------------------------------
# 三维度解析
# --------------------------------------------------------------------------


def test_parse_dimensions_standard_object() -> None:
    """标准形态：三个维度都是 {text, source, document_id}。"""
    dims, needs_verify = _parse_dimensions(
        {
            "policy": {
                "text": "政策导向支持",
                "source": "model_inferred",
                "document_id": "",
            },
            "market": {"text": "市场需求明确", "source": "model_inferred"},
            "social": {
                "text": "孔隙缺陷影响疲劳寿命",
                "source": "literature",
                "document_id": "doc-1",
            },
        },
        {"doc-1"},
    )

    assert set(dims) == {"policy", "market", "pain_point"}
    assert dims["pain_point"].source == "literature"
    assert dims["pain_point"].document_id == "doc-1"
    assert dims["policy"].source == "model_inferred"
    # 有推演内容 → 必须标需人工核实
    assert needs_verify is True


def test_parse_dimensions_source_as_dict_keeps_document_id() -> None:
    """source 是对象时，必须从对象里取出 document_id，不能误降级。

    这是实测遇到的坑：模型返回
    {"source": {"type": "literature", "document_id": "doc-1"}}，
    顶层没有 document_id，防造假校验把它当成「指不出文献」降级成了推演，
    页面上真实的文献依据就变成了「模型推演」。
    """
    dims, _ = _parse_dimensions(
        {
            "social": {
                "text": "扫描速度过快导致未熔合缺陷",
                "source": {"type": "literature", "document_id": "doc-1"},
            }
        },
        {"doc-1"},
    )

    assert dims["pain_point"].source == "literature"
    assert dims["pain_point"].document_id == "doc-1"


def test_parse_dimensions_source_dict_with_value_key() -> None:
    """source 对象里用 value/kind 而不是 type，也要能认。"""
    dims, _ = _parse_dimensions(
        {
            "policy": {"text": "政策", "source": {"value": "model_inferred"}},
            "market": {"text": "市场", "source": {"kind": "model_inferred"}},
            "social": {"text": "痛点", "source": {"label": "model_inferred"}},
        },
        set(),
    )

    assert len(dims) == 3
    assert all(d.source == "model_inferred" for d in dims.values())


def test_parse_dimensions_doc_ids_list_is_accepted() -> None:
    """模型把 document_ids 给成数组时取首个。"""
    dims, _ = _parse_dimensions(
        {
            "social": {
                "text": "缺陷",
                "source": "literature",
                "document_ids": ["doc-2", "doc-3"],
            }
        },
        {"doc-2", "doc-3"},
    )

    assert dims["pain_point"].source == "literature"
    assert dims["pain_point"].document_id == "doc-2"


def test_parse_dimensions_downgrades_fake_literature() -> None:
    """标 literature 但 document_id 为空 → 强制降级。"""
    dims, needs_verify = _parse_dimensions(
        {
            "social": {"text": "痛点", "source": "literature", "document_id": ""},
        },
        {"doc-1"},
    )

    assert dims["pain_point"].source == "model_inferred"
    assert dims["pain_point"].document_id is None
    assert needs_verify is True


def test_parse_dimensions_downgrades_unknown_document_id() -> None:
    """指向不在这批材料里的文献 → 也算编的，降级。"""
    dims, _ = _parse_dimensions(
        {
            "social": {"text": "痛点", "source": "literature", "document_id": "doc-999"},
        },
        {"doc-1"},
    )

    assert dims["pain_point"].source == "model_inferred"


def test_parse_dimensions_unknown_source_treated_as_inferred() -> None:
    """无法识别的 source 一律按推演处理（宁保守不夸大）。"""
    dims, _ = _parse_dimensions(
        {"policy": {"text": "政策", "source": "文献支持"}},
        {"doc-1"},
    )

    assert dims["policy"].source == "model_inferred"


def test_parse_dimensions_accepts_chinese_keys() -> None:
    """模型用中文 key 也要能归一化。"""
    dims, _ = _parse_dimensions(
        {
            "政策分析": {"text": "政策", "source": "model_inferred"},
            "市场分析": {"text": "市场", "source": "model_inferred"},
            "社会痛点分析": {"text": "痛点", "source": "model_inferred"},
        },
        set(),
    )

    assert set(dims) == {"policy", "market", "pain_point"}


def test_parse_dimensions_accepts_plain_string_value() -> None:
    """value 直接是字符串时也能用，按推演处理。"""
    dims, needs_verify = _parse_dimensions(
        {"policy": "纯文字政策分析", "market": "纯文字市场分析", "social": "纯文字痛点"},
        set(),
    )

    assert dims["policy"].text == "纯文字政策分析"
    assert dims["policy"].source == "model_inferred"
    assert needs_verify is True


def test_parse_dimensions_missing_dimension_flags_verification() -> None:
    """只给两个维度时必须标需核实，不能静默通过。"""
    dims, needs_verify = _parse_dimensions(
        {
            "policy": {"text": "政策", "source": "model_inferred"},
            "market": {"text": "市场", "source": "model_inferred"},
        },
        set(),
    )

    assert len(dims) == 2
    assert needs_verify is True


def test_parse_dimensions_empty_input_still_flags_verification() -> None:
    """完全没给维度 → 空结果 + 需核实。"""
    dims, needs_verify = _parse_dimensions(None, set())

    assert dims == {}
    assert needs_verify is True


def test_parse_dimensions_all_literature_needs_no_verification() -> None:
    """三条全部能溯源到本次材料时，不应标「需人工核实」。"""
    dims, needs_verify = _parse_dimensions(
        {
            "policy": {"text": "政策", "source": "literature", "document_id": "doc-1"},
            "market": {"text": "市场", "source": "literature", "document_id": "doc-1"},
            "social": {"text": "痛点", "source": "literature", "document_id": "doc-1"},
        },
        {"doc-1"},
    )

    assert len(dims) == 3
    assert all(d.source == "literature" for d in dims.values())
    assert needs_verify is False


# --------------------------------------------------------------------------
# 接口层：鉴权、落库
# --------------------------------------------------------------------------


def _stub_llm(monkeypatch, *, plans: list[dict]) -> None:
    """替换模型调用，避免测试真的打外部接口。"""

    def _fake(**_: object) -> tuple[dict, str]:
        return {"plans": plans}, "stub-model"

    monkeypatch.setattr(topic_planning, "extract_structured", _fake)


def _sample_plans() -> list[dict]:
    return [
        {
            "title": f"方案{i}",
            "reason": "理由",
            "tag": "激光选区熔化",
            "doc_ids": [],
            "policy": {"text": "政策推演", "source": "model_inferred"},
            "market": {"text": "市场推演", "source": "model_inferred"},
            "social": {"text": "痛点推演", "source": "model_inferred"},
        }
        for i in range(1, 4)
    ]


def test_plan_requires_login(client) -> None:
    """不带 token 必须 401，不能让人白烧模型额度。"""
    r = client.post(
        "/api/v1/topics/plan",
        json={"direction": "激光选区熔化", "doc_ids": []},
    )

    assert r.status_code == 401


def test_plan_persists_rows_and_returns_real_ids(
    client, db, make_user, bearer, monkeypatch
) -> None:
    """生成后必须落库，且返回的 id 是数据库真 id。"""
    from app.models.research import TopicPlan

    user = make_user(email="topic1@imut.edu.cn")
    _stub_llm(monkeypatch, plans=_sample_plans())

    before = db.query(TopicPlan).count()
    r = client.post(
        "/api/v1/topics/plan",
        json={"direction": "激光选区熔化工艺参数", "doc_ids": []},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["plans"]) == 3
    assert body["batch_id"]

    after_rows = (
        db.query(TopicPlan).filter(TopicPlan.owner_id == user.id).all()
    )
    assert len(after_rows) == 3
    assert db.query(TopicPlan).count() == before + 3

    # 同一批共享 batch_id，seq 从 1 递增
    assert {row.batch_id for row in after_rows} == {uuid.UUID(body["batch_id"])}
    assert sorted(row.seq for row in after_rows) == [1, 2, 3]

    # 返回的 id 必须是库里存在的真 id
    returned = {p["id"] for p in body["plans"]}
    assert returned == {str(row.id) for row in after_rows}
    assert all(p["status"] == "generated" for p in body["plans"])


def test_plan_persists_dimensions_as_json(
    client, db, make_user, bearer, monkeypatch
) -> None:
    """三维度必须落进 dimensions 字段，而不是只作为接口响应返回。"""
    from app.models.research import TopicPlan

    user = make_user(email="topic2@imut.edu.cn")
    _stub_llm(monkeypatch, plans=_sample_plans())

    r = client.post(
        "/api/v1/topics/plan",
        json={"direction": "激光选区熔化", "doc_ids": []},
        headers=bearer(user),
    )
    assert r.status_code == 200, r.text

    rows = db.query(TopicPlan).filter(TopicPlan.owner_id == user.id).all()
    assert len(rows) == 3
    for row in rows:
        assert set(row.dimensions) == {"policy", "market", "pain_point"}
        assert row.needs_verification is True
        assert row.dimensions["policy"]["source"] == "model_inferred"


def test_plan_rejects_empty_direction(client, make_user, bearer) -> None:
    """空研究方向在参数校验阶段就该拦掉，不应进到模型调用。"""
    user = make_user(email="topic3@imut.edu.cn")
    r = client.post(
        "/api/v1/topics/plan",
        json={"direction": "", "doc_ids": []},
        headers=bearer(user),
    )

    assert r.status_code == 422


def test_plan_uses_selected_documents(
    client, db, make_user, bearer, make_document, monkeypatch
) -> None:
    """勾选文献后，标题和摘要必须进到模型输入，否则「依据出处」只能靠编。"""
    user = make_user(email="topic4@imut.edu.cn")
    doc = make_document(owner=user, title="AlSi10Mg 选区激光熔化致密度研究")

    captured: dict[str, object] = {}

    def _fake(*, instruction, payload, schema, **kwargs):  # noqa: ANN001
        captured["payload"] = payload
        captured["instruction"] = instruction
        return {"plans": _sample_plans()}, "stub-model"

    monkeypatch.setattr(topic_planning, "extract_structured", _fake)

    r = client.post(
        "/api/v1/topics/plan",
        json={"direction": "激光选区熔化", "doc_ids": [str(doc.id)]},
        headers=bearer(user),
    )
    assert r.status_code == 200, r.text

    materials = captured["payload"]["文献材料"]  # type: ignore[index]
    assert len(materials) == 1
    assert materials[0]["id"] == str(doc.id)
    assert "AlSi10Mg" in materials[0]["标题"]


def test_plan_skips_documents_of_other_users(
    client, db, make_user, bearer, make_document, monkeypatch
) -> None:
    """别人的私有文献不能被引用，也不能让整次生成失败。

    越权 id 会被 library.get_visible 抛 404，接口层捕获后跳过。
    注意：库里 documents 默认 visibility 可能是 team，这里显式设成 private
    才能验证越权拦截。
    """
    from app.models.document import DocumentVisibility

    owner = make_user(email="topic5-owner@imut.edu.cn")
    other = make_user(email="topic5-other@imut.edu.cn")
    doc = make_document(owner=owner, title="别人的私有文献")
    doc.visibility = DocumentVisibility.private
    db.commit()

    captured: dict[str, object] = {}

    def _fake(*, instruction, payload, schema, **kwargs):  # noqa: ANN001
        captured["payload"] = payload
        return {"plans": _sample_plans()}, "stub-model"

    monkeypatch.setattr(topic_planning, "extract_structured", _fake)

    r = client.post(
        "/api/v1/topics/plan",
        json={"direction": "激光选区熔化", "doc_ids": [str(doc.id)]},
        headers=bearer(other),
    )

    # 不能因为一篇越权文献就整体失败
    assert r.status_code == 200, r.text
    assert captured["payload"]["文献材料"] == []  # type: ignore[index]


def test_plan_invalid_doc_id_is_skipped(
    client, make_user, bearer, monkeypatch
) -> None:
    """非法 id 不能让整次生成失败。"""
    user = make_user(email="topic6@imut.edu.cn")
    _stub_llm(monkeypatch, plans=_sample_plans())

    r = client.post(
        "/api/v1/topics/plan",
        json={"direction": "激光选区熔化", "doc_ids": ["not-a-uuid"]},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    assert len(r.json()["plans"]) == 3


def test_plan_llm_not_configured_returns_503(client, make_user, bearer, monkeypatch) -> None:
    """模型未配置时给 503，而不是 500。"""
    from app.services.llm_json import LLMJsonError

    user = make_user(email="topic7@imut.edu.cn")

    def _raise(**_: object) -> tuple[dict, str]:
        raise LLMJsonError("未配置", kind="not_configured")

    monkeypatch.setattr(topic_planning, "extract_structured", _raise)

    r = client.post(
        "/api/v1/topics/plan",
        json={"direction": "激光选区熔化", "doc_ids": []},
        headers=bearer(user),
    )

    assert r.status_code == 503


# --------------------------------------------------------------------------
# 历史方案（GET /topics/plans）
#
# 补这个接口的直接原因：方案一直是落库的，但只有 POST /plan 一个出口，
# 前端取不回历史。页面写着「结果会自动保存，刷新页面不会丢」，
# 刷新前那 15-40 秒的生成结果实际会消失。以下测试守着这句承诺。
# --------------------------------------------------------------------------


def test_history_requires_login(client) -> None:
    """不带 token 必须 401。"""
    r = client.get("/api/v1/topics/plans")

    assert r.status_code == 401


def test_history_empty_for_new_user(client, make_user, bearer) -> None:
    """没生成过方案的用户拿到空列表，而不是 404 或报错。"""
    user = make_user(email="topic-empty@imut.edu.cn")

    r = client.get("/api/v1/topics/plans", headers=bearer(user))

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_batches"] == 0
    assert body["batches"] == []


def test_history_groups_by_batch_and_restores_fields(
    client, db, make_user, bearer, monkeypatch
) -> None:
    """两次生成 → 两个批次，字段要能从库里完整还原。

    `row_to_item` 是从数据库字段反解的（生成时的原始 item 已经不在），
    这条测试就是钉死这个反解不能丢字段：标题/理由/标签/年份/引用文献/维度。
    """
    from app.models.research import TopicPlan

    user = make_user(email="topic-hist@imut.edu.cn")
    _stub_llm(monkeypatch, plans=_sample_plans())

    for direction in ("激光选区熔化工艺参数", "残余应力在线监测"):
        r = client.post(
            "/api/v1/topics/plan",
            json={"direction": direction, "doc_ids": []},
            headers=bearer(user),
        )
        assert r.status_code == 200, r.text

    rows = db.query(TopicPlan).filter(TopicPlan.owner_id == user.id).all()
    assert len(rows) == 6  # 2 批 × 3 条

    r = client.get("/api/v1/topics/plans", headers=bearer(user))
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["total_batches"] == 2
    assert len(body["batches"]) == 2

    # 最新在前：第二次生成的方向排第一
    assert body["batches"][0]["direction"] == "残余应力在线监测"
    assert body["batches"][1]["direction"] == "激光选区熔化工艺参数"

    for batch in body["batches"]:
        assert len(batch["plans"]) == 3
        for plan in batch["plans"]:
            assert plan["id"]  # 必须是数据库真 id，不能是 null
            assert plan["title"]
            assert plan["reason"]
            assert plan["tag"]
            # 样例里没给 year，字段存在且允许为 null（模型没给就是 null，不能丢键）
            assert "year" in plan
            assert isinstance(plan["doc_ids"], list)
            assert plan["dimensions"]  # 三维度不能丢
            assert "policy" in plan["dimensions"] or "market" in plan["dimensions"]


def test_row_to_item_restores_attributes_and_evidence(db, make_user) -> None:
    """`row_to_item` 必须把 attributes / evidence 反解回 schema 字段。

    这条不用接口，直接喂一条「字段填满」的落库记录：
    生成时 item.tag / item.year 被拆进 attributes，item.doc_ids 被拆进 evidence，
    反解时丢了任何一项，历史里就会看到空白标签或空的依据出处。
    """
    from app.models.research import TopicPlan
    from app.services.topic_planning import row_to_item

    user = make_user(email="topic-restore@imut.edu.cn")
    row = TopicPlan(
        owner_id=user.id,
        batch_id=uuid.uuid4(),
        seq=1,
        research_direction="激光选区熔化",
        title="基于熔池监测的致密度闭环控制",
        summary="理由若干",
        dimensions={
            "policy": {"text": "政策支持", "source": "model_inferred", "document_id": None},
            "market": {"text": "需求明确", "source": "literature", "document_id": "doc-9"},
        },
        evidence=[
            {"document_id": "doc-1", "title": "文献一", "chunk_id": None, "snippet": ""},
            {"document_id": "doc-2", "title": "文献二", "chunk_id": None, "snippet": ""},
            {"document_id": "doc-1", "title": "文献一（重复）", "chunk_id": None, "snippet": ""},
        ],
        attributes={"tag": "增材制造；过程监测", "year": 2026},
        needs_verification=False,
        status="chosen",
        generation_meta={},
    )
    db.add(row)
    db.commit()

    item = row_to_item(row)

    assert item.id == str(row.id)
    assert item.status == "chosen"          # 状态跟库走，不是写回 generated
    assert item.title == row.title
    assert item.reason == row.summary       # summary -> reason
    assert item.tag == "增材制造；过程监测"  # attributes.tag -> tag
    assert item.year == 2026                # attributes.year -> year
    assert item.doc_ids == ["doc-1", "doc-2"]  # evidence 去重保序
    assert item.needs_verification is False
    assert set(item.dimensions) == {"policy", "market"}
    assert item.dimensions["market"].source == "literature"
    assert item.dimensions["market"].document_id == "doc-9"


def test_history_isolates_users(client, db, make_user, bearer, monkeypatch) -> None:
    """A 生成的方案，B 查不到。"""
    from app.models.research import TopicPlan

    owner = make_user(email="topic-a@imut.edu.cn")
    other = make_user(email="topic-b@imut.edu.cn")
    _stub_llm(monkeypatch, plans=_sample_plans())

    r = client.post(
        "/api/v1/topics/plan",
        json={"direction": "激光选区熔化", "doc_ids": []},
        headers=bearer(owner),
    )
    assert r.status_code == 200, r.text

    r = client.get("/api/v1/topics/plans", headers=bearer(other))
    assert r.status_code == 200, r.text
    assert r.json()["total_batches"] == 0

    r = client.get("/api/v1/topics/plans", headers=bearer(owner))
    assert r.json()["total_batches"] == 1

    # 库里确实只有 owner 名下的行
    assert db.query(TopicPlan).filter(TopicPlan.owner_id == other.id).count() == 0


def test_history_limit_counts_batches_not_plans(
    client, make_user, bearer, monkeypatch
) -> None:
    """limit 的单位是批次。limit=1 返回 1 批（3 个方案），不是 1 个方案。"""
    user = make_user(email="topic-limit@imut.edu.cn")
    _stub_llm(monkeypatch, plans=_sample_plans())

    for i in range(3):
        r = client.post(
            "/api/v1/topics/plan",
            json={"direction": f"方向 {i}", "doc_ids": []},
            headers=bearer(user),
        )
        assert r.status_code == 200, r.text

    r = client.get("/api/v1/topics/plans?limit=1", headers=bearer(user))
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["total_batches"] == 3  # 总数仍是 3 批
    assert len(body["batches"]) == 1   # 但只返回 1 批
    assert len(body["batches"][0]["plans"]) == 3
