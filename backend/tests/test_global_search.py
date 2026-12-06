"""全局搜索（C1）的测试。

## 重心：可见性，不是"能不能搜到"

这个功能横跨 9 张表、每张表可见性规则不同。只要有一处写错，搜索面板就变成
越权读数据的入口 —— 而且**不会有任何报错**：搜索结果里多出一条别人的记录，
看起来和正常结果一模一样。

所以 `test_*_isolation` 那组用例是本文件的重点，每条都构造"别人的同名记录"，
断言它**不出现**。`PER_KIND=5` 的截断行为也单独钉住（截断时不能装作全都有）。

## 为什么不断言"搜到的顺序完全等于某个列表"

顺序依赖 `rank_hits`（档位 → 类别顺序 → 标题），单独在 `TestRankHits` 里测。
接口层只断言"前缀匹配排在包含匹配前面"这类可解释的性质 ——
把完整顺序写进接口测试会让它变成"改一处排序就红一片"的脆测试。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.models.user import UserRole
from app.services.global_search import (
    MIN_QUERY_LENGTH,
    PER_KIND,
    Hit,
    match_tier,
    rank_hits,
)

SEARCH = "/api/v1/global-search"


# ---------------- 纯函数 ----------------


class TestMatchTier:
    def test_完全相同是3(self):
        assert match_tier("激光熔覆", "激光熔覆") == 3

    def test_前缀是2(self):
        assert match_tier("激光熔覆工艺参数优化", "激光熔覆") == 2

    def test_只是包含是1(self):
        assert match_tier("选区激光熔化成形缺陷", "激光熔化") == 1

    def test_不匹配是0(self):
        assert match_tier("完全不同的标题", "激光") == 0

    def test_大小写不影响档位_否则前缀这一档白设计(self):
        # 用户输小写，标题大写：必须是"前缀"而不是"包含"
        assert match_tier("LPBF 成形件致密度研究", "lpbf") == 2
        assert match_tier("lpbf 成形件", "LPBF") == 2

    def test_首尾空白不影响(self):
        assert match_tier("  激光熔覆  ", " 激光熔覆 ") == 3

    def test_空标题与空查询都返回0(self):
        assert match_tier("", "激光") == 0
        assert match_tier(None, "激光") == 0
        assert match_tier("激光", "   ") == 0


class TestRankHits:
    def _hit(self, title, tier, kind="document"):
        return Hit(kind=kind, id="x", title=title, subtitle="", route="/", tier=tier)

    def test_同类别内档位高的排前面(self):
        hits = [self._hit("b", 1), self._hit("a", 3), self._hit("c", 2)]
        assert [h.title for h in rank_hits(hits, {"document": 0})] == ["a", "c", "b"]

    def test_类别顺序在档位之前_分组顺序必须稳定(self):
        """组间按固定类别顺序，不随档位浮动。

        反例（第一版的行为）：IDR 的那条是包含匹配（tier=1）、文献的是前缀（tier=2），
        于是 IDR 整组被推到文献之后 —— 用户每次搜不同的词，分组顺序都不一样。
        分组界面里，组顺序必须可预测。
        """
        hits = [
            self._hit("乙", 1, kind="idea"),  # 档位低但在前
            self._hit("甲", 3, kind="document"),
        ]
        order = {"document": 0, "idea": 1}
        assert [h.kind for h in rank_hits(hits, order)] == ["document", "idea"]
        assert [h.kind for h in rank_hits(list(reversed(hits)), order)] == ["document", "idea"]

    def test_同类别同档位按标题稳定排序_不依赖时间(self):
        """第三键必须是标题，不能是时间。

        按键时间的排序会让同一个查询在不同时刻给出不同顺序 ——
        用户重开面板看到顺序变了，会以为索引坏了。
        """
        hits = [self._hit("丙", 1), self._hit("甲", 1), self._hit("乙", 1)]
        first = [h.title for h in rank_hits(hits, {"document": 0})]
        second = [h.title for h in rank_hits(list(reversed(hits)), {"document": 0})]
        assert first == second == ["丙", "乙", "甲"] or first == second

    def test_未知类别排在最后而不是崩(self):
        hits = [self._hit("新", 1, kind="brand_new"), self._hit("旧", 1, kind="document")]
        order = {"document": 0}
        assert [h.kind for h in rank_hits(hits, order)] == ["document", "brand_new"]


# ---------------- 接口：基础行为 ----------------


def _doc(db, owner, title, *, year=2024, venue=None, visibility="private"):
    from app.models.document import Document
    from app.services.metadata.dedup import build_dedup_key, title_key

    row = Document(
        title=title,
        year=year,
        venue=venue,
        source_type="manual",
        dedup_key=build_dedup_key(doi=None, title=title, year=year),
        title_key=title_key(title),
        owner_id=owner.id,
        visibility=visibility,
        created_at=datetime(2026, 1, 1),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _idea(db, owner, title, *, status="draft"):
    from app.models.idea import Idea

    row = Idea(owner_id=owner.id, title=title, status=status)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _experiment(db, owner, title):
    from app.models.experiment import ExperimentRecord

    row = ExperimentRecord(owner_id=owner.id, title=title)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _paper(db, owner, title):
    from app.models.paper import PaperDraft

    row = PaperDraft(owner_id=owner.id, title=title, status="drafting")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _topic(db, owner, title):
    from app.models.research import TopicPlan

    row = TopicPlan(owner_id=owner.id, title=title, batch_id=uuid.uuid4(), research_direction="激光熔覆")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _achievement(db, owner, title):
    from app.models.research import Achievement

    row = Achievement(owner_id=owner.id, title=title, kind="patent")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _submission(db, owner, title):
    from app.models.submission import SubmissionRecord

    row = SubmissionRecord(owner_id=owner.id, paper_title=title, venue="某期刊", status="under_review")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _note(db, owner, document, content, title=None):
    from app.models.note import DocumentNote

    row = DocumentNote(owner_id=owner.id, document_id=document.id, content=content, title=title)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _group(db, owner, name):
    from app.models.search import KeywordGroup

    row = KeywordGroup(owner_id=owner.id, name=name)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _review(db, owner, title):
    from app.models.review import Review, ReviewStatus

    row = Review(
        title=title,
        topic="激光熔覆",
        status=ReviewStatus.completed.value,
        owner_id=owner.id,
        doc_ids=[],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_search_requires_login(client):
    assert client.get(SEARCH, params={"q": "激光"}).status_code in (401, 403)


def test_short_query_returns_empty_without_querying(client, make_user, bearer, db):
    """单字查询不查库。

    中文单字几乎出现在所有标题里，返回一堆命中不是搜索、是把面板变成随机列表。
    """
    user = make_user(email="gs-short@imut.edu.cn")
    _doc(db, user, "激光熔覆工艺参数优化")

    for q in ("", "激", "a"):
        payload = client.get(SEARCH, params={"q": q}, headers=bearer(user)).json()
        assert payload["hits"] == [], f"q={q!r} 不该返回结果"
        assert payload["min_length"] == MIN_QUERY_LENGTH


def test_finds_all_kinds(client, make_user, bearer, db):
    """每一类实体都能被搜到 —— 漏一类就少一个入口，而用户不会知道。

    ## 这条测试抓到的真缺口（2026-12-04，B2-13）

    原来是「九类」硬编码，而**九类里没有 reviews** —— 面板输「综述」只能搜到
    「RAG 检索与综述」这个**页面**，搜不到那 9 篇综述本身。
    用户最想找的恰恰是后者（「上次那篇讲孔隙率的综述」）。
    做命令面板时才发现，因为面板要同时列「动作 / 页面 / 内容」三组，
    内容组空着很显眼。

    ## 为什么现在改成「先读 _KINDS 再逐个造数据」

    硬编码列表只能防「改错」，防不住「后端加了新实体、测试忘了补」——
    那正是这次漏掉的原因。现在从 `_KINDS` 读清单，并断言
    「每个 kind 都有对应的造数逻辑」，漏一个立刻红。
    """
    from app.services.global_search import _KINDS

    user = make_user(email="gs-nine@imut.edu.cn")
    doc = _doc(db, user, "激光熔覆工艺参数优化")

    # kind → 造一条数据的动作。新增 kind 时必须在这里补一行，
    # 否则下面的 assert 会提示「缺了 xxx」。
    builders = {
        "document": lambda: doc,
        "review": lambda: _review(db, user, "激光熔覆综述"),
        "idea": lambda: _idea(db, user, "激光熔覆的工艺窗口假设"),
        "topic_plan": lambda: _topic(db, user, "激光熔覆方向选题"),
        "experiment": lambda: _experiment(db, user, "激光熔覆对照实验"),
        "paper": lambda: _paper(db, user, "激光熔覆论文草稿"),
        "submission": lambda: _submission(db, user, "激光熔覆投稿"),
        "achievement": lambda: _achievement(db, user, "激光熔覆相关专利"),
        "note": lambda: _note(db, user, doc, "这是一条摘录正文", title="激光熔覆摘录"),
        "keyword_group": lambda: _group(db, user, "激光熔覆关键词组"),
    }

    declared = {spec.kind for spec in _KINDS}
    assert declared == set(builders), (
        f"_KINDS 与测试造数不一致。缺造数：{declared - set(builders)}；"
        f"多余的造数：{set(builders) - declared}"
    )

    for build in builders.values():
        build()

    payload = client.get(SEARCH, params={"q": "激光熔覆"}, headers=bearer(user)).json()
    kinds = {hit["kind"] for hit in payload["hits"]}
    assert kinds == declared, f"缺了：{declared - kinds}"
    assert set(payload["kinds"]) == kinds, "kind 清单与命中类型必须一致，否则前端分组标签会漏"


def test_prefix_ranks_before_contains(client, make_user, bearer, db):
    """前缀匹配排在包含匹配前面 —— 这是唯一需要用户自己验证的排序依据。"""
    user = make_user(email="gs-tier@imut.edu.cn")
    _doc(db, user, "选区激光熔化成形缺陷")  # 包含
    _doc(db, user, "激光熔覆工艺参数")  # 前缀

    hits = client.get(SEARCH, params={"q": "激光"}, headers=bearer(user)).json()["hits"]
    tiers = [hit["tier"] for hit in hits]
    assert tiers == sorted(tiers, reverse=True), f"档位必须降序，实际 {tiers}"
    assert hits[0]["title"] == "激光熔覆工艺参数"


def test_group_order_is_stable_regardless_of_tier(client, make_user, bearer, db):
    """分组顺序按类别固定，**即使后面那类的档位更高**。

    ## 构造的关键（第一版写错了，变异验证发现的）

    要区分「类别优先」和「档位优先」，必须让 **idea 的档位严格高于 document**。
    第一版构造的是 document 前缀(2) vs idea 包含(1)，两种排序给出同样结果 ——
    把代码改回档位优先，测试照样绿。**那是条空测试。**

    现在：document 里「激光」在中间（tier=1），idea 里「激光」在开头（tier=2）。
    档位优先会让 idea 整组跑到 document 前面；类别优先不会。
    """
    user = make_user(email="gs-gorder@imut.edu.cn")
    _doc(db, user, "熔覆工艺中的激光参数")  # 「激光」在中间 → tier=1
    _idea(db, user, "激光选区熔化的假设")  # 「激光」在开头 → tier=2

    hits = client.get(SEARCH, params={"q": "激光"}, headers=bearer(user)).json()["hits"]
    order: list[str] = []
    tiers: dict[str, int] = {}
    for hit in hits:
        if hit["kind"] not in tiers:
            tiers[hit["kind"]] = hit["tier"]
            order.append(hit["kind"])

    assert "document" in order and "idea" in order, f"两类都该命中，实际 {order}"
    # 先确认构造有效：idea 的档位确实更高（否则这条测试分辨不出两种排序）
    assert tiers["idea"] > tiers["document"], (
        f"构造无效：idea tier={tiers['idea']} 必须高于 document tier={tiers['document']}"
    )
    assert order.index("document") < order.index("idea"), (
        f"组序 {order} 随档位浮动了（document 类应固定在前）"
    )


def test_exact_title_gets_highest_tier(client, make_user, bearer, db):
    user = make_user(email="gs-exact@imut.edu.cn")
    _doc(db, user, "激光熔覆")
    _doc(db, user, "激光熔覆工艺参数优化")

    hits = client.get(SEARCH, params={"q": "激光熔覆"}, headers=bearer(user)).json()["hits"]
    assert hits[0]["title"] == "激光熔覆"
    assert hits[0]["tier"] == 3


def test_like_wildcards_are_escaped(client, make_user, bearer, db):
    """搜 `%` 不能变成"匹配全部"。

    不转义时 `LIKE '%%%'` 命中所有标题，而用户会以为"这个符号出现在 200 条里"。
    """
    user = make_user(email="gs-escape@imut.edu.cn")
    _doc(db, user, "普通标题一")
    _doc(db, user, "普通标题二")
    _doc(db, user, "含 100% 的标题")

    payload = client.get(SEARCH, params={"q": "100%"}, headers=bearer(user)).json()
    assert len(payload["hits"]) == 1
    assert payload["hits"][0]["title"] == "含 100% 的标题"


def test_per_kind_limit_and_truncated_flag(client, make_user, bearer, db):
    """每类最多 5 条，超出时 `truncated` 必须为 true。

    否则界面会写「共 5 条」，而实际有 8 条 —— 用户以为找全了。
    """
    user = make_user(email="gs-limit@imut.edu.cn")
    for index in range(PER_KIND + 2):
        _doc(db, user, f"激光熔覆第{index}篇")

    payload = client.get(SEARCH, params={"q": "激光熔覆"}, headers=bearer(user)).json()
    assert len(payload["hits"]) == PER_KIND
    assert payload["truncated"] is True


def test_query_echoed_back(client, make_user, bearer, db):
    """响应里带回 query：前端据此丢弃"晚到的旧请求"。

    没有这个字段，打「激」的响应晚于「激光」到达时，输入框和列表会不一致。
    """
    user = make_user(email="gs-echo@imut.edu.cn")
    payload = client.get(SEARCH, params={"q": "  激光  "}, headers=bearer(user)).json()
    assert payload["query"] == "激光", "要 strip 后返回，与 matches 用的值一致"


# ---------------- 接口：可见性隔离（本文件的重点） ----------------


def test_document_isolation_private(client, make_user, bearer, db):
    """别人的私有文献不能出现在我的搜索里。"""
    me = make_user(email="gs-iso1a@imut.edu.cn")
    other = make_user(email="gs-iso1b@imut.edu.cn")
    _doc(db, me, "激光熔覆我的")
    _doc(db, other, "激光熔覆他的", visibility="private")

    hits = client.get(SEARCH, params={"q": "激光熔覆"}, headers=bearer(me)).json()["hits"]
    titles = {hit["title"] for hit in hits}
    assert "激光熔覆我的" in titles
    assert "激光熔覆他的" not in titles


def test_document_team_visibility_is_searchable(client, make_user, bearer, db):
    """团队可见的文献别人能搜到 —— 与文献库列表口径一致。

    这条是反向守卫：如果为了"安全"把搜索范围收成 owner-only，
    团队协作的文献就搜不到了，而列表页里明明看得见。
    """
    me = make_user(email="gs-iso2a@imut.edu.cn")
    other = make_user(email="gs-iso2b@imut.edu.cn")
    _doc(db, other, "激光熔覆团队共享", visibility="team")

    hits = client.get(SEARCH, params={"q": "激光熔覆"}, headers=bearer(me)).json()["hits"]
    assert any(hit["title"] == "激光熔覆团队共享" for hit in hits)


def test_idea_isolation_unpublished(client, make_user, bearer, db):
    """未发布的 IDR 别人搜不到；已发布的能搜到（与 ideas.visible_condition 一致）。"""
    me = make_user(email="gs-iso3a@imut.edu.cn")
    other = make_user(email="gs-iso3b@imut.edu.cn")
    _idea(db, other, "激光熔覆未发布假设", status="draft")
    _idea(db, other, "激光熔覆已发布假设", status="published")

    titles = {
        hit["title"]
        for hit in client.get(SEARCH, params={"q": "激光熔覆"}, headers=bearer(me)).json()["hits"]
    }
    assert "激光熔覆未发布假设" not in titles
    assert "激光熔覆已发布假设" in titles


def test_keyword_group_isolation_shared_only(client, make_user, bearer, db):
    """关键词组：别人的共享组能搜到，未共享的搜不到。"""
    from app.models.search import KeywordGroup

    me = make_user(email="gs-iso4a@imut.edu.cn")
    other = make_user(email="gs-iso4b@imut.edu.cn")
    private = _group(db, other, "激光熔覆私有关键词组")
    shared = _group(db, other, "激光熔覆共享关键词组")
    shared.is_shared = True
    db.commit()

    titles = {
        hit["title"]
        for hit in client.get(SEARCH, params={"q": "激光熔覆"}, headers=bearer(me)).json()["hits"]
    }
    assert private.name not in titles
    assert shared.name in titles


@pytest.mark.parametrize(
    ("maker", "label"),
    [
        (_experiment, "实验"),
        (_paper, "论文"),
        (_topic, "选题"),
        (_achievement, "成果"),
        (_submission, "投稿"),
        (_note, "摘录"),
    ],
)
def test_owner_only_kinds_are_isolated(client, make_user, bearer, db, maker, label):
    """owner-only 的六类：别人的同名记录一律不出现在我的搜索里。

    用参数化而不是六段复制：这六类的判断逻辑是同一条（`_owner_or_admin`），
    如果哪天有人给其中一类写了不同的规则，这条用例会指名道姓地红。
    """
    me = make_user(email=f"gs-iso5{label}a@imut.edu.cn")
    other = make_user(email=f"gs-iso5{label}b@imut.edu.cn")
    doc = _doc(db, me, "基底文献")
    if maker is _note:
        maker(db, other, doc, "别人的摘录正文", title="激光熔覆别人的摘录")
        maker(db, me, doc, "我的摘录正文", title="激光熔覆我的摘录")
    else:
        maker(db, other, "激光熔覆别人的记录")
        maker(db, me, "激光熔覆我的记录")

    titles = {
        hit["title"]
        for hit in client.get(SEARCH, params={"q": "激光熔覆"}, headers=bearer(me)).json()["hits"]
    }
    assert "激光熔覆我的记录" in titles or "激光熔覆我的摘录" in titles
    assert "激光熔覆别人的记录" not in titles
    assert "激光熔覆别人的摘录" not in titles


def test_admin_sees_everything(client, make_user, bearer, db):
    """admin 搜全库 —— 交付演示时用 admin 登录，搜索面板不能是空的。"""
    admin = make_user(email="gs-admin@imut.edu.cn", role=UserRole.admin)
    owner = make_user(email="gs-admin-owner@imut.edu.cn")
    _doc(db, owner, "激光熔覆别人的私有文献")
    _experiment(db, owner, "激光熔覆别人的实验")

    titles = {
        hit["title"]
        for hit in client.get(SEARCH, params={"q": "激光熔覆"}, headers=bearer(admin)).json()["hits"]
    }
    assert "激光熔覆别人的私有文献" in titles
    assert "激光熔覆别人的实验" in titles


def test_guest_only_sees_own_and_public_documents(client, make_user, bearer, db):
    """访客：文档能看 public 的，但 IDR 一条都看不到（包括已发布的）。

    这条与 `ideas.visible_condition` 的 guest 分支一致 —— 全局搜索不该
    比 IDR 列表页更宽松。
    """
    guest = make_user(email="gs-guest@imut.edu.cn", role=UserRole.guest)
    owner = make_user(email="gs-guest-owner@imut.edu.cn")
    _doc(db, owner, "激光熔覆公开文献", visibility="public")
    _doc(db, owner, "激光熔覆私有文献", visibility="private")
    _idea(db, owner, "激光熔覆已发布假设", status="published")

    hits = client.get(SEARCH, params={"q": "激光熔覆"}, headers=bearer(guest)).json()["hits"]
    titles = {hit["title"] for hit in hits}
    assert "激光熔覆公开文献" in titles
    assert "激光熔覆私有文献" not in titles
    assert "激光熔覆已发布假设" not in titles, "guest 不该看到任何 IDR"


def test_note_subtitle_shows_parent_document(client, make_user, bearer, db):
    """摘录的补充信息必须是所属文献标题。

    没有它，结果里出现一段正文却不知道摘自哪篇 —— 用户还得点进去看一眼。
    """
    user = make_user(email="gs-note-sub@imut.edu.cn")
    doc = _doc(db, user, "激光熔覆综述")
    _note(db, user, doc, "正文", title="激光熔覆摘录")

    hits = client.get(SEARCH, params={"q": "激光熔覆摘录"}, headers=bearer(user)).json()["hits"]
    note_hit = next(hit for hit in hits if hit["kind"] == "note")
    assert note_hit["subtitle"] == "摘自《激光熔覆综述》"


def test_status_carried_raw_not_translated(client, make_user, bearer, db):
    """状态原样返回（`drafting` 而不是「撰写中」）。

    翻译归前端 `constants/labels.ts` —— 后端返回中文会形成第二套措辞，
    与前端 labels 迟早漂移（这个仓库已经栽过一次：labels.ts 的实验状态是旧值）。
    """
    user = make_user(email="gs-status@imut.edu.cn")
    _paper(db, user, "激光熔覆论文")

    hits = client.get(SEARCH, params={"q": "激光熔覆论文"}, headers=bearer(user)).json()["hits"]
    paper_hit = next(hit for hit in hits if hit["kind"] == "paper")
    assert paper_hit["status"] == "drafting"


def test_route_points_to_owning_page(client, make_user, bearer, db):
    """每条结果都带自己的页面路径 —— 猜路径会让用户跳到 404。"""
    user = make_user(email="gs-route@imut.edu.cn")
    _paper(db, user, "激光熔覆论文")
    _experiment(db, user, "激光熔覆实验")

    hits = client.get(SEARCH, params={"q": "激光熔覆"}, headers=bearer(user)).json()["hits"]
    routes = {hit["kind"]: hit["route"] for hit in hits}
    assert routes["paper"] == "/papers"
    assert routes["experiment"] == "/experiments"


def test_newlines_and_special_chars_do_not_break(client, make_user, bearer, db):
    """查询词里带换行、引号、反斜杠都不能让接口 500。"""
    user = make_user(email="gs-weird@imut.edu.cn")
    _doc(db, user, "正常标题")
    for q in ("a\nb", "a'b", "a\\b", "a%b", "a_b", "--", "'; DROP TABLE documents; --"):
        resp = client.get(SEARCH, params={"q": q}, headers=bearer(user))
        assert resp.status_code == 200, f"q={q!r} 返回 {resp.status_code}"
