"""实验追溯链（B5-23，2026-12-08）。

## 守什么

「这张图是怎么来的」有四个可能的答案，每个都要能追：

    图 ← 实验记录 ← 选题方案 ← 文献

数据侧每一跳都有落点，但散在四张表里。这个模块把链拼起来，
所以用例要守两件事：

1. **链路真的连得上**（图 → 记录 → 方案 → 文献，每一跳都有值）；
2. **接不上的时候如实说**（文献被删/不可见时少给并给 note，
   不编占位标题、不静默丢）。

第 2 条比第 1 条更容易漏：正常路径写对了就过，异常路径没人测。
而追溯的价值恰恰在异常时 —— 三个月后回来看，某篇文献没了，
你需要知道「它曾经在」。

## 为什么直接调服务层

接口层只是透传（`return experiment_lineage.build(...)`）。
在服务层测能少一层 HTTP 噪音，也让失败信息直接指向拼链逻辑。
"""
from __future__ import annotations

import uuid

import pytest

from app.core.errors import ApiError
from app.models.document import Document
from app.models.experiment import ExperimentRecord
from app.models.research import TopicPlan
from app.models.user import UserRole
from app.services import experiment_lineage


def _png() -> bytes:
    pillow = pytest.importorskip("PIL.Image", reason="未安装 Pillow")
    import io

    buf = io.BytesIO()
    pillow.new("RGB", (30, 20), (120, 160, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _make_doc(db, owner, title: str) -> Document:
    doc = Document(
        title=title,
        authors=[],
        authors_text="",
        keywords=[],
        keywords_text="",
        tags=[],
        tags_text="",
        owner_id=owner.id,
        visibility="private",
        source_type="manual",
        dedup_key=f"k-{uuid.uuid4()}",
        title_key=f"t-{uuid.uuid4()}",
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def _make_plan(db, owner, *, title: str, doc_ids: list[uuid.UUID]) -> TopicPlan:
    plan = TopicPlan(
        owner_id=owner.id,
        batch_id=uuid.uuid4(),
        seq=1,
        research_direction="测试方向",
        title=title,
        summary="",
        evidence=[{"document_id": str(i), "title": f"文献{i}"} for i in doc_ids],
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def _make_record(db, owner, *, title: str, topic_plan_id=None) -> ExperimentRecord:
    record = ExperimentRecord(
        owner_id=owner.id,
        title=title,
        status="finished",
        topic_plan_id=topic_plan_id,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def _lineage_after_client(db, owner, record):
    """上传图之后拼链。

    ## 必须 `expire_all`

    `client` 的请求走 `_override_get_db` 建的新 session，而 `db` fixture 是
    另一个 session —— 两边连同一个内存库，但 `db` 的 identity map 里
    还缓存着上传前的 `record`（`figure_refs=[]`）。
    不刷新的话 `db.get()` 直接返回那个旧对象，表现为「上传成功了但链里没图」。

    生产环境每次请求都是新 session，不会有这个问题 —— 纯粹是测试写法。
    """
    db.expire_all()
    return experiment_lineage.build(db, user=owner, record_id=record.id)


# ---------------------------------------------------------------------------
# 一、正常链路：每一跳都有值
# ---------------------------------------------------------------------------


def test_lineage_connects_figure_to_documents_via_plan(db, make_user, client, bearer):
    """完整链路：图 → 记录 → 方案 → 文献，一条不缺。

    这是 B5-23 的交付标准原文：「从图能追到实验记录，再追到文献」。
    """
    owner = make_user()
    doc_a = _make_doc(db, owner, "激光选区熔化成形缺陷研究")
    doc_b = _make_doc(db, owner, "残余应力中子衍射测量")
    plan = _make_plan(db, owner, title="缺陷在线监测方案", doc_ids=[doc_a.id, doc_b.id])
    record = _make_record(db, owner, title="Ti64 孔隙率实验", topic_plan_id=plan.id)

    # 上传一张图（不带 source_doc_ids —— 走服务端从方案推导的兜底路径）
    resp = client.post(
        f"/api/v1/experiment-records/{record.id}/figures",
        files={"file": ("fig.png", _png(), "image/png")},
        headers=bearer(owner),
    )
    assert resp.status_code == 200, resp.text

    lineage = _lineage_after_client(db, owner, record)

    assert lineage.record_title == "Ti64 孔隙率实验"
    assert lineage.topic_plan_title == "缺陷在线监测方案"
    # 文献按方案 evidence 推导出来，两篇都在
    assert {d.title for d in lineage.documents} == {
        "激光选区熔化成形缺陷研究",
        "残余应力中子衍射测量",
    }
    # 图上记着它是哪个记录的
    assert len(lineage.figures) == 1
    assert lineage.figures[0].derived_from["record_id"] == str(record.id)


def test_lineage_prefers_explicit_source_doc_ids(db, make_user, client, bearer):
    """前端传了 `source_doc_ids` 就**用传的**，不覆盖成方案里的那批。

    ## 为什么要支持覆盖

    用户可以在对比页手选文献。他看的是 B 和 C，方案里引用的是 A 和 B ——
    追溯要回答「我出这张图时看的是哪几篇」，记成方案那批会指向没看过的文章。
    """
    owner = make_user()
    doc_a = _make_doc(db, owner, "方案引用的文献A")
    doc_b = _make_doc(db, owner, "方案引用的文献B")
    doc_c = _make_doc(db, owner, "用户手选的文献C")
    plan = _make_plan(db, owner, title="方案", doc_ids=[doc_a.id, doc_b.id])
    record = _make_record(db, owner, title="记录", topic_plan_id=plan.id)

    resp = client.post(
        f"/api/v1/experiment-records/{record.id}/figures",
        files={"file": ("fig.png", _png(), "image/png")},
        data={"source_doc_ids": str(doc_c.id)},
        headers=bearer(owner),
    )
    assert resp.status_code == 200, resp.text

    lineage = _lineage_after_client(db, owner, record)
    # 只有 C：传了就完全替代方案的推导，不做并集
    assert [d.title for d in lineage.documents] == ["用户手选的文献C"]


def test_lineage_records_draft_key_and_compare_at(db, make_user, client, bearer):
    """`figure_draft_key` / `compare_at` 原样存下（前端出图时确定的那两个值）。"""
    owner = make_user()
    record = _make_record(db, owner, title="记录")

    resp = client.post(
        f"/api/v1/experiment-records/{record.id}/figures",
        files={"file": ("fig.png", _png(), "image/png")},
        data={
            "figure_draft_key": "draft-2026-12-08-001",
            "compare_at": "2026-12-08T10:30:00",
        },
        headers=bearer(owner),
    )
    assert resp.status_code == 200, resp.text

    lineage = _lineage_after_client(db, owner, record)
    derived = lineage.figures[0].derived_from
    assert derived["figure_draft_key"] == "draft-2026-12-08-001"
    # 传了就原样用，不覆盖成上传时刻
    assert derived["compare_at"] == "2026-12-08T10:30:00"


def test_lineage_fills_compare_at_when_absent(db, make_user, client, bearer):
    """没传 `compare_at` 时用当前时间，字段不留空。

    留空会让前端要么显示「未知」、要么自己造一个 —— 两种都不如服务端给。
    """
    owner = make_user()
    record = _make_record(db, owner, title="记录")

    client.post(
        f"/api/v1/experiment-records/{record.id}/figures",
        files={"file": ("fig.png", _png(), "image/png")},
        headers=bearer(owner),
    )

    lineage = _lineage_after_client(db, owner, record)
    assert lineage.figures[0].derived_from["compare_at"]


# ---------------------------------------------------------------------------
# 二、异常路径：如实少给，不编
# ---------------------------------------------------------------------------


def test_lineage_omits_invisible_documents_and_explains(db, make_user, client, bearer):
    """别人的私有文献查不到时：**不返回**它，但给一条 note 说明少了几篇。

    ## 为什么不返回占位

    用户看到「3 篇里只有 2 篇」才会去查第三篇怎么了。补个「（已删除）」
    占位标题会让他以为记录还在、只是暂时打不开 —— 掩盖了「它真的没了」。
    """
    owner = make_user(email="lineage-owner@imut.edu.cn")
    other = make_user(email="lineage-other@imut.edu.cn")

    mine = _make_doc(db, owner, "我自己的文献")
    theirs = _make_doc(db, other, "别人的私有文献")
    plan = _make_plan(db, owner, title="方案", doc_ids=[mine.id, theirs.id])
    record = _make_record(db, owner, title="记录", topic_plan_id=plan.id)

    # 直接把两篇都写进 derived_from（模拟「当时看得见、后来变了」）
    client.post(
        f"/api/v1/experiment-records/{record.id}/figures",
        files={"file": ("fig.png", _png(), "image/png")},
        data={"source_doc_ids": f"{mine.id},{theirs.id}"},
        headers=bearer(owner),
    )

    lineage = experiment_lineage.build(db, user=owner, record_id=record.id)

    titles = [d.title for d in lineage.documents]
    assert "我自己的文献" in titles
    assert "别人的私有文献" not in titles
    # 少了一篇要说出来
    assert any("1 篇来源文献已不可见" in note for note in lineage.notes)


def test_lineage_handles_record_without_plan(db, make_user):
    """记录没关联方案时：`topic_plan_id` 为空，但不报错、不编标题。"""
    owner = make_user()
    record = _make_record(db, owner, title="独立实验")

    lineage = experiment_lineage.build(db, user=owner, record_id=record.id)

    assert lineage.topic_plan_id is None
    assert lineage.topic_plan_title is None
    assert lineage.documents == []
    assert any("还没有图表" in note for note in lineage.notes)


def test_lineage_hides_others_plan(db, make_user):
    """方案属于别人 → 不显示标题，给 note。

    ## 为什么改掉「方案被删」这个场景

    `topic_plan_id` 的外键是 `ondelete="SET NULL"`，所以「方案没了但 id 还指着」
    在正常流程下**不可能发生** —— 删方案会把 id 一起置空。
    硬造那种数据要先关 SQLite 外键，测的是不存在的状态。

    真实会发生的是这一条：别人的方案。数据迁移、共享记录、
    或早期没有 owner 校验的写入都可能留下这种指向。
    """
    owner = make_user(email="lp-own@imut.edu.cn")
    other = make_user(email="lp-other@imut.edu.cn")
    plan = _make_plan(db, other, title="别人的方案", doc_ids=[])
    record = _make_record(db, owner, title="记录", topic_plan_id=plan.id)

    lineage = experiment_lineage.build(db, user=owner, record_id=record.id)

    assert lineage.topic_plan_title is None
    assert any("不属于你" in note for note in lineage.notes)


def test_lineage_skips_malformed_document_id(db, make_user):
    """老数据里存了非 UUID 的 document_id → 跳过它，其余照常返回。

    不因为一条脏数据让整条追溯链打不开 —— 追溯恰恰是用来查问题的，
    它自己先崩掉就没什么可查了。
    """
    owner = make_user()
    doc = _make_doc(db, owner, "正常文献")
    record = _make_record(db, owner, title="记录")

    # 手工塞一条脏 derived_from
    record.figure_refs = [
        {
            "key": "x/y.png",
            "name": "fig.png",
            "derived_from": {
                "record_id": str(record.id),
                "source_doc_ids": [str(doc.id), "not-a-uuid"],
            },
        }
    ]
    db.commit()

    lineage = experiment_lineage.build(db, user=owner, record_id=record.id)
    assert [d.title for d in lineage.documents] == ["正常文献"]


def test_lineage_requires_ownership(db, make_user):
    """别人的记录 → 404（越权不泄露存在性）。"""
    owner = make_user(email="l-own@imut.edu.cn")
    other = make_user(email="l-other@imut.edu.cn")
    record = _make_record(db, owner, title="别人的实验")

    from app.core.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        experiment_lineage.build(db, user=other, record_id=record.id)
    assert excinfo.value.status_code == 404


def test_lineage_handles_legacy_figure_without_derived_from(db, make_user):
    """B5-23 之前上传的图（没有 derived_from 键）→ 空 dict，不崩。"""
    owner = make_user()
    record = _make_record(db, owner, title="记录")
    record.figure_refs = [{"key": "old/fig.png", "name": "老图.png", "size": 100}]
    db.commit()

    lineage = experiment_lineage.build(db, user=owner, record_id=record.id)
    assert lineage.figures[0].derived_from == {}
    assert lineage.figures[0].name == "老图.png"


# ---------------------------------------------------------------------------
# 二、可见性：admin 能读别人的链，普通用户不能
# ---------------------------------------------------------------------------


def test_admin_can_read_other_users_lineage(db, make_user, client, bearer):
    """admin 要看别人实验记录的来源链，必须能拿到。

    ## 这条守的是 2026-12-09 修掉的错位

    `build()` 原来调 `experiment_service.get_record` —— 那是**写**路径函数，
    按 owner 严格判定、连 admin 都不例外（见它的 docstring：
    「读路径请用 `get_visible_record`」）。

    后果：admin 在实验记录列表能看到别人的记录、点开详情也能看
    （详情用 `get_visible_record`），**但点「来源链」就 404**。
    同一张卡片上，一个按钮能点、一个不能。

    这个 bug 单测抓不到，因为已有用例全是「自己读自己」。
    """
    alice = make_user(email="lineage-alice@imut.edu.cn")
    admin = make_user(email="lineage-admin@imut.edu.cn", role=UserRole.admin)
    record = _make_record(db, alice, title="别人的实验")

    # 服务层：admin 传自己的 user 对象，读 alice 的记录
    lineage = experiment_lineage.build(db, user=admin, record_id=record.id)
    # schema 里 record_id 是字符串（UUID 序列化后的形态），不是 UUID 对象
    assert lineage.record_id == str(record.id)

    # 接口层也要能过（避免"服务层修了、端点还传错 user"）
    r = client.get(
        f"/api/v1/experiment-records/{record.id}/lineage", headers=bearer(admin)
    )
    assert r.status_code == 200, r.text[:200]


def test_normal_user_cannot_read_other_users_lineage(db, make_user, client, bearer):
    """普通用户读别人的链仍是 404 —— 修 admin 例外不能顺手放开所有人。"""
    alice = make_user(email="lineage-alice2@imut.edu.cn")
    bob = make_user(email="lineage-bob2@imut.edu.cn")
    record = _make_record(db, alice, title="alice 的实验")

    with pytest.raises(ApiError) as exc:
        experiment_lineage.build(db, user=bob, record_id=record.id)
    assert exc.value.status_code == 404

    r = client.get(
        f"/api/v1/experiment-records/{record.id}/lineage", headers=bearer(bob)
    )
    assert r.status_code == 404
