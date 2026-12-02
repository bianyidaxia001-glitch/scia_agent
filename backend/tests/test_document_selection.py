"""按主题选文献（`rag.select_documents(topic=...)`，2026-12-02）。

## 这一组守的是一个真实的 confusion

修复前的行为：生成 IDR / 综述时先按**入库时间倒序**取前 N 篇，再在这 N 篇里检索主题。
等于「先按时间圈一个范围，再指望主题恰好落在里面」。

实测后果（演示库，198 篇文献）：
最近入库的 8 篇全是金融文献，用户输入「增材制造缺陷在线监测」生成 IDR，得到

    基于金融资源错配视角的增材制造缺陷监测设备融资约束与合规性研究

标题里两个领域并列，可行性段落写着「数据来源于 CSMAR、Wind 等金融数据库」。

检索本身没问题 —— 同一主题跨全库检索，top 命中全是增材制造论文（29.71 分）。
问题出在检索被限制在那 8 篇金融文献里。

## 四条判据

1. 给了 topic 就按主题选，不按时间选（**核心**）
2. 库里没有相关文献时返回空 —— 让调用方报「没有相关文献」，
   而不是拿不相关的文献硬生成
3. 不给 topic 时保持旧行为（最近入库），预览类调用依赖它
4. doc_ids 优先级最高（用户明确指定时不该被主题改写）
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import get_settings
from app.models.document import Document
from app.services import rag


@pytest.fixture
def small_chunks(monkeypatch):
    """缩小分块尺寸，让短摘要也能切出片段（否则检索无片段可选）。

    与 test_ideas.py 里的同名夹具一致 —— 那边是模块内定义，
    不是全局夹具，所以这里要自带一份。
    """
    settings = get_settings()
    monkeypatch.setattr(settings, "CHUNK_SIZE", 140)
    monkeypatch.setattr(settings, "CHUNK_OVERLAP", 20)
    return settings

MATERIALS_TEXT = (
    "激光选区熔化过程中，熔池温度梯度导致残余应力累积，进而诱发亚表面孔隙缺陷。"
    "采用同轴高速摄像与红外热像仪同步采集熔池辐射信号，可实现缺陷的逐层原位监测。"
    "实验表明，当扫描速度超过 800 mm/s 时球化缺陷显著增加，致密度由 99.2% 降至 97.5%。"
)

FINANCE_TEXT = (
    "金融市场一体化背景下，企业违规行为治理与金融风险化解成为资本市场高质量发展的内在要求。"
    "以票据市场一体化作为准自然实验，考察其对企业违规行为的抑制作用。"
    "结果显示，应收票据占总资产比例较高的企业，违规行为次数显著下降。"
)


def _make(build, *, owner, title: str, text: str, created_at: datetime) -> Document:
    """造一篇文献并把 created_at 显式设成给定值。

    `make_document` 的 created_at 由数据库默认值给（等于现在），
    这里要构造「谁更新」的顺序，所以造完再改。
    """
    document = build(owner=owner, title=title, abstract=text, paragraphs=1)
    document.created_at = created_at
    return document


def test_topic_selects_relevant_not_recent(db, make_user, make_document, small_chunks):
    """核心用例：金融文献更新，但按材料主题选，必须选到材料那篇。"""
    user = make_user(email="select-topic@example.com")
    now = datetime.now(timezone.utc)

    materials = _make(
        make_document,
        owner=user,
        title="激光选区熔化亚表面缺陷原位监测",
        text=MATERIALS_TEXT,
        created_at=now - timedelta(days=30),
    )
    finance = _make(
        make_document,
        owner=user,
        title="金融市场一体化对企业违规行为的影响",
        text=FINANCE_TEXT,
        created_at=now,  # 更新
    )
    db.commit()

    # 不给 topic：旧行为，选最近入库的（金融）
    by_time = rag.select_documents(db, user=user, limit=1)
    assert [d.id for d in by_time] == [finance.id]

    # 给 topic：按相关性，选材料的
    by_topic = rag.select_documents(db, user=user, limit=1, topic="增材制造缺陷监测")
    assert [d.id for d in by_topic] == [materials.id]


def test_topic_with_no_match_returns_empty(db, make_user, make_document, small_chunks):
    """库里没有相关文献时返回空，让调用方报「没有相关文献」。

    这是刻意的：宁可让用户看到「换个方向或先导入文献」，
    也不要拿不相关文献生成一段看似合理的内容。
    """
    user = make_user(email="select-nomatch@example.com")
    make_document(owner=user, title="金融市场一体化", abstract=FINANCE_TEXT, paragraphs=1)
    db.commit()

    picked = rag.select_documents(db, user=user, limit=5, topic="量子纠缠拓扑量子计算")
    assert picked == []


def test_no_topic_keeps_old_behavior(db, make_user, make_document, small_chunks):
    """不传 topic 时仍是「最近入库倒序」，预览类调用依赖这个行为。"""
    user = make_user(email="select-old@example.com")
    now = datetime.now(timezone.utc)

    older = _make(
        make_document,
        owner=user,
        title="较旧的文献",
        text=MATERIALS_TEXT,
        created_at=now - timedelta(days=10),
    )
    newer = _make(
        make_document,
        owner=user,
        title="较新的文献",
        text=FINANCE_TEXT,
        created_at=now,
    )
    db.commit()

    picked = rag.select_documents(db, user=user, limit=2)
    assert [d.id for d in picked] == [newer.id, older.id]
    # older 变量参与构造，避免 linter 认为未使用
    assert older.id != newer.id


def test_doc_ids_win_over_topic(db, make_user, make_document, small_chunks):
    """用户明确指定文献时，不该被主题改写。"""
    user = make_user(email="select-explicit@example.com")
    now = datetime.now(timezone.utc)

    materials = _make(
        make_document,
        owner=user,
        title="激光选区熔化缺陷监测",
        text=MATERIALS_TEXT,
        created_at=now - timedelta(days=5),
    )
    finance = _make(
        make_document,
        owner=user,
        title="金融市场一体化",
        text=FINANCE_TEXT,
        created_at=now,
    )
    db.commit()

    # 主题指向材料，但显式指定了金融那篇 —— 应该照用户说的来
    picked = rag.select_documents(
        db, user=user, doc_ids=[finance.id], limit=5, topic="增材制造缺陷监测"
    )
    assert [d.id for d in picked] == [finance.id]
    assert materials.id not in [d.id for d in picked]
