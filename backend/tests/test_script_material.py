"""从材料起稿（A5，2026-12-10）。

## 这一层要守的是什么

A5 的验收点是三句话：

1. 入口可选「从本周实验记录起稿」；
2. 生成的稿子里**每条都带来源**（记录 id / 文献 id）；
3. **无来源的内容有明确标注，不静默编造**。

第 1 条是前端的事；第 2、3 条落在这里 —— 来源是素材装配器写进去的，
如果装配器没写 `source_ref`，第 2 条就无从谈起，而**它不会报错**：
稿子照样生成，只是三个月后没人知道它从哪来。

## 三个具体的错法

| 错法 | 后果 |
|---|---|
| 指标字段名原样传给模型（`{name,value,unit}`） | 模型照抄字段名，稿子里出现「name: 致密度」 |
| 装配时不校验可见性 | 能拿别人的实验记录起稿 —— 越权读，且不报错 |
| `sources` 存 `[]` 而不是 `None` | 旧版本被假装成「当时有来源、只是没记」，看不出历史 |

## 为什么不用「自动挑已读文献」来测

系统里没有"已读"这个概念（无 `read_at`、笔记与标注表在演示库都是 0 行）。
所以这一组用例全部走"用户勾选"，这也是实现的选择 —— 理由见
`app/services/script_material.py` 头注释。
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.errors import ApiError
from app.models.experiment import ExperimentRecord
from app.models.user import UserRole
from app.services import script_material


def _record(db, owner, *, title: str, status: str = "finished", notes: str | None = None, metrics=None):
    row = ExperimentRecord(
        owner_id=owner.id,
        title=title,
        status=status,
        notes=notes,
        conditions={},
        metrics=metrics or [],
        metrics_key={},
        figure_refs=[],
        steps=[],
        sections=[],
        revisions=[],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _doc(make_document, owner, **kwargs):
    """造一篇文献。

    **不自己 new `Document`**：它有 10+ 个 NOT NULL 字段（`source_type` /
    `dedup_key` / `metadata_confidence` …），自己拼会一行行撞约束 ——
    第一次写这个测试时就撞在 `source_type` 上。用 conftest 的 fixture，
    它与生产代码的建文献路径保持一致。
    """
    return make_document(owner=owner, **kwargs)


# ---------------------------------------------------------------------------
# 一、装配：形状与来源
# ---------------------------------------------------------------------------


def test_record_item_carries_source_and_converts_metrics(db, make_user):
    """实验记录 → item：指标转成 `{label,value,source}`，且带 `source_ref`。

    ## 为什么这条值得单独写

    `metrics` 的原始结构是 `{name, value, unit}`，而 `build_material` 要
    `{label, value, source}`。**这层转换漏了的症状很隐蔽**：模型照样能看懂
    `{name, value, unit}`，但它输出的"关键指标"会照抄字段名，
    稿子里就出现「name: 致密度」这种只有开发者看得懂的东西。
    """
    owner = make_user()
    record = _record(
        db,
        owner,
        title="LPBF 致密度试验",
        notes="对照 200W / 800mm/s",
        metrics=[
            {"name": "致密度", "value": 99.2, "unit": "%"},
            {"name": "抗拉强度", "value": 420, "unit": "MPa"},
        ],
    )

    items = script_material.build_from_picks(
        db, user=owner, record_ids=[record.id], document_ids=[]
    )
    assert len(items) == 1
    item = items[0]

    assert item["kind_label"] == "实验记录"
    assert item["title"] == "LPBF 致密度试验"
    assert "已完成" in item["description"], "状态要写进说明，否则模型不知道这是做完了还是计划中"
    assert "对照 200W / 800mm/s" in item["description"]

    # 关键：指标已被转换，不是原始 shape
    assert item["highlights"][0] == {
        "label": "致密度",
        "value": "99.2%",
        "source": "本条实验记录",
    }
    assert "name" not in item["highlights"][0], "原始字段名漏出来了，模型会照抄"

    # 验收点 ②：来源可追
    assert item["source_ref"] == "实验记录「LPBF 致密度试验」"


def test_document_item_has_no_fake_metrics(db, make_user, make_document):
    """文献 → item：highlights 留空，**不硬凑指标**。

    文献没有结构化的"关键指标"。若为了凑满 highlights 而让模型去摘要里
    抠数字，那就成了"猜"。宁可空着 —— `build_material` 对空 highlights
    是容忍的（`if highlights:` 才拼）。
    """
    owner = make_user()
    doc = _doc(make_document, owner, title="激光选区熔化工艺参数", abstract="研究了功率与扫描速度的影响。", year=2024)

    items = script_material.build_from_picks(
        db, user=owner, record_ids=[], document_ids=[doc.id]
    )
    assert len(items) == 1
    item = items[0]
    assert item["highlights"] == []
    assert item["kind_label"] == "文献"
    assert item["title"] == "激光选区熔化工艺参数"
    assert "2024" in item["description"]
    assert "研究了功率与扫描速度的影响。" in item["description"]
    assert item["source_ref"] == "文献「激光选区熔化工艺参数」"


def test_document_without_abstract_says_so(db, make_user, make_document):
    """没有摘要的文献：明说"没有摘要，不要推测结论"，而不是留空。

    留空的话模型会从标题硬编一段"本文提出了…"—— 那是编造，
    正是验收点 ③ 要防的。
    """
    owner = make_user()
    # ⚠ fixture 里 `abstract=""` 是 falsy，会被它自己的 `text = abstract or 默认段落`
    # 兜掉 —— 造出来的文献还是有摘要。必须造完再清空。
    doc = make_document(owner=owner, title="某篇没有摘要的文献")
    doc.abstract = None
    db.commit()
    db.refresh(doc)
    assert doc.abstract is None, "前置条件没成立，这条测试就证明不了任何事"

    items = script_material.build_from_picks(
        db, user=owner, record_ids=[], document_ids=[doc.id]
    )
    assert "没有摘要" in items[0]["description"]
    assert "不要推测" in items[0]["description"]


def test_order_is_records_then_documents(db, make_user, make_document):
    """顺序：先实验记录、后文献，各自保持传入顺序。

    不做自动排序 —— 「我想先讲实验再讲文献」是用户的意图，自动排序会打乱它。
    """
    owner = make_user()
    r1 = _record(db, owner, title="实验一")
    r2 = _record(db, owner, title="实验二")
    d1 = _doc(make_document, owner, title="文献一")

    items = script_material.build_from_picks(
        db, user=owner, record_ids=[r2.id, r1.id], document_ids=[d1.id]
    )
    assert [i["title"] for i in items] == ["实验二", "实验一", "文献一"]


# ---------------------------------------------------------------------------
# 二、权限：不能用别人的材料起稿
# ---------------------------------------------------------------------------


def test_cannot_pick_other_users_record(db, make_user):
    """别人的实验记录 → 不出现在素材里，且如实报缺。

    ## 口径

    走 `experiment.get_visible_record`（读口径）—— 与详情/来源链一致。
    **不能用写口径** `get_record`：admin 本来就能在列表里看到别人的记录，
    用写口径会让 admin 从别人的实验起稿时 404，就是那种
    「同一张卡片一个能点一个不能」的错位。
    """
    alice = make_user(email="a5-alice@imut.edu.cn")
    bob = make_user(email="a5-bob@imut.edu.cn")
    hers = _record(db, alice, title="alice 的实验")

    with pytest.raises(ApiError) as exc:
        script_material.build_from_picks(
            db, user=bob, record_ids=[hers.id], document_ids=[]
        )
    assert exc.value.status_code == 404
    assert exc.value.code == "MATERIAL_NOT_FOUND"


def test_admin_can_pick_other_users_record(db, make_user):
    """admin 能读别人的实验记录 → 也就能从它起稿（读口径一致）。"""
    alice = make_user(email="a5-alice2@imut.edu.cn")
    admin = make_user(email="a5-admin@imut.edu.cn", role=UserRole.admin)
    hers = _record(db, alice, title="alice 的实验")

    items = script_material.build_from_picks(
        db, user=admin, record_ids=[hers.id], document_ids=[]
    )
    assert items[0]["title"] == "alice 的实验"


def test_cannot_pick_other_users_private_document(db, make_user, make_document):
    """别人的 private 文献 → 404，与详情页口径一致（不泄露存在性）。"""
    alice = make_user(email="a5-alice3@imut.edu.cn")
    bob = make_user(email="a5-bob3@imut.edu.cn")
    hers = _doc(make_document, alice, title="alice 的私有文献")

    with pytest.raises(ApiError) as exc:
        script_material.build_from_picks(
            db, user=bob, record_ids=[], document_ids=[hers.id]
        )
    assert exc.value.status_code == 404


def test_partial_missing_does_not_block(db, make_user):
    """12 条里 1 条被删了：剩下的照讲，不整体失败。

    全失败会让用户被迫重新勾一遍；而"缺的那条讲不了"完全可以降级成
    「这份稿子没包含它」。
    """
    owner = make_user()
    ok = _record(db, owner, title="还在的实验")
    gone = uuid.uuid4()

    items = script_material.build_from_picks(
        db, user=owner, record_ids=[ok.id, gone], document_ids=[]
    )
    assert len(items) == 1
    assert items[0]["title"] == "还在的实验"


# ---------------------------------------------------------------------------
# 三、拒绝空选
# ---------------------------------------------------------------------------


def test_empty_pick_is_rejected_with_actionable_message(db, make_user):
    """一条都没勾 → 422，文案要能指导下一步。

    不能让它走到模型那一步：那会生成一段"没有材料"的稿子，
    而用户以为自己勾过了。
    """
    owner = make_user()
    with pytest.raises(ApiError) as exc:
        script_material.build_from_picks(
            db, user=owner, record_ids=[], document_ids=[]
        )
    assert exc.value.status_code == 422
    assert exc.value.code == "NO_MATERIAL_PICKED"
    assert "勾选" in exc.value.message, "提示里要有动作，不能只说'缺少材料'"


# ---------------------------------------------------------------------------
# 四、sources 快照
# ---------------------------------------------------------------------------


def test_sources_of_returns_readable_refs(db, make_user, make_document):
    """`sources_of` 输出人可读的来源串，不是 uuid。"""
    owner = make_user()
    r = _record(db, owner, title="实验甲")
    d = _doc(make_document, owner, title="文献乙")

    items = script_material.build_from_picks(
        db, user=owner, record_ids=[r.id], document_ids=[d.id]
    )
    refs = script_material.sources_of(items)
    assert refs == ["实验记录「实验甲」", "文献「文献乙」"]
    # 不许出现 uuid —— 组会上没人念 uuid，回看时也没人认得
    for ref in refs:
        assert str(r.id) not in ref


def test_old_path_leaves_sources_null(client: TestClient, db, make_user, bearer):
    """旧路径（不传 material）：`sources` 必须是 `null`，不是 `[]`。

    ## 这条守的是"历史的诚实"

    给 `[]` 会假装"这一版当时确实有来源、只是没记下来"。
    `null` 才是真话：A5 之前没有"用户勾选"这条路径，也就没有来源可记。

    读取侧据此三分支：`null` → 不显示来源区块；`[]` → "来源未记录"；非空 → 逐条列。
    """
    from app.models.achievement_script import AchievementScript
    from app.services import achievement as achievement_service
    from app.services import achievement_script

    owner = make_user(email="a5-null@imut.edu.cn")
    row = achievement_script.save_script(
        db,
        owner=owner,
        project_id=None,
        focus="",
        only_include_in_ppt=False,
        script="这是一段稿子。",
        highlights=["开场"],
        opening="开场",
        model="test-model",
        covered_count=3,
    )
    assert row.sources is None, "旧路径存了 [] 就会假装'有来源但没记'"

    # 显式传列表时原样保存
    row2 = achievement_script.save_script(
        db,
        owner=owner,
        project_id=None,
        focus="",
        only_include_in_ppt=False,
        script="另一段。",
        highlights=[],
        opening="",
        model="test-model",
        covered_count=1,
        sources=["实验记录「X」"],
    )
    assert row2.sources == ["实验记录「X」"]
