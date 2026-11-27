"""全库疑似重复扫描（B3）的测试。

## 为什么这批用例的重心在"不报"而不是"报"

一个只报假阳性的扫描器，比没有这个功能更坏：用户合掉两组之后发现合错了，
就再也不会信第二次。所以每条"应该报"的用例旁边，都配了一条"不该报"——
同系列的两篇不同论文、标题相近但年份相近的不同研究，都必须留在外面。

## 这批用例为什么能跑起来（真实数据里一条重复都没有）

演示库 198 篇是干净的（实测：同 owner 同 title_key 0 组、同指纹 0 组），
所以不能靠种子数据触发扫描 —— 必须自己造。造的时候**绕过 ORM 直接写库**
不行（唯一索引会挡住同 dedup_key 的插入，而这正是要测的边界之一），
只能用不同年份/不同文件指纹来构造"真实可能存在的重复"。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.models.user import UserRole
from app.services.dedup_scan import (
    ScanDoc,
    build_groups,
    find_pairs,
    pick_primary,
    scan,
)
from app.services.metadata import dedup as dedup_mod
from app.services.metadata.dedup import title_overlap


def _doc(
    *,
    title: str,
    year: int | None = 2024,
    doi: str | None = None,
    sha: str | None = None,
    has_file: bool = False,
    venue: str | None = "某期刊",
    created: datetime | None = None,
    doc_id: uuid.UUID | None = None,
) -> ScanDoc:
    return ScanDoc(
        id=doc_id or uuid.uuid4(),
        owner_id=uuid.uuid4(),
        title=title,
        title_key_value=dedup_mod.title_key(title),
        year=year,
        doi=doi,
        file_sha256=sha,
        file_size=1024 if has_file else None,
        has_file=has_file,
        venue=venue,
        created_at=created or datetime(2026, 1, 1, tzinfo=UTC),
        owner_name="测试用户",
    )


# ---------------- 标题包含度 ----------------


class TestTitleOverlap:
    def test_完全相同为1(self):
        assert title_overlap("激光熔覆工艺参数优化", "激光熔覆工艺参数优化") == 1.0

    def test_忽略标点与大小写(self):
        # 归一化后再比：全角/半角、空格、大小写都不该影响结论
        assert title_overlap("LPBF 成形件致密度研究", "lpbf成形件致密度研究") == 1.0

    def test_多一个后缀必须满分_这是最该抓到的一类(self):
        # 现实中反复出现：同一篇，标题结尾多「研究」「初探」，或加副标题。
        # 这类必须 ≥0.95，否则最常见的重复形态会被漏掉。
        assert title_overlap("激光熔覆工艺参数优化", "激光熔覆工艺参数优化研究") >= 0.95
        assert title_overlap("选区激光熔化温度场数值模拟", "选区激光熔化温度场数值模拟与实验验证") >= 0.95
        assert (
            title_overlap(
                "Selective laser melting of Cu-Cr alloys",
                "Selective laser melting of Cu-Cr alloys: microstructure and properties",
            )
            >= 0.95
        )

    def test_同系列但不同主题的两篇要远低于阈值(self):
        # 「激光熔覆」开头的论文在一个实验室里能有几十篇，前几个字相同是常态
        score = title_overlap(
            "激光熔覆工艺参数对裂纹的影响",
            "激光熔覆涂层组织与耐腐蚀性能",
        )
        assert score < 0.5, f"不同主题不该被判成重复，实际 {score}"

    def test_共享工艺套话尾巴的三篇不能互判重复_真实误报回归(self):
        """演示库里真实发生过的误报：三篇不同材料、共享同一串工艺套话。

        换成 Dice 相似度时它们是 0.857 / 0.838（都超过 0.85 阈值，被判成同一组）。
        包含度把区别词（Cu-Cr / titanium / HEAs）的权重保住了 ——
        虽然仍到 0.85~0.89，但配合长度护栏与 0.95 阈值不会报出来。
        """
        cu_cr = (
            "Microstructures and electrical and mechanical properties of Cu-Cr alloys "
            "fabricated by selective laser melting"
        )
        titanium = (
            "Microstructure and mechanical properties of pure titanium models "
            "fabricated by selective laser melting"
        )
        hea = (
            "Microstructure and mechanical properties of AlCoCrFeMnNi HEAs "
            "fabricated by selective laser melting"
        )
        # 两个断言缺一不可：
        # 1) 低于 0.95 阈值 —— 报不出来；
        # 2) **大于 Dice 相似度**（0.857 / 0.838）—— 钉住"量的是包含度"这件事。
        #    只写第 1 条的话，把指标改回 Dice 也照样通过（Dice 更低，更"安全"），
        #    而真正的问题是 Dice 在阈值 0.85 下会把它们报出来。
        #    第 2 条让"改回 Dice"这个变异立刻变红。
        assert title_overlap(cu_cr, titanium) < 0.95
        assert title_overlap(titanium, hea) < 0.95
        assert title_overlap(cu_cr, titanium) > 0.87, "若这里失败，说明量的是 Dice 而不是包含度"
        assert title_overlap(titanium, hea) > 0.84

    def test_词序与单复数变化仍判为重复_预印本与正刊(self):
        """真实的一对：SSRN 预印本与期刊正刊，标题词序、单复数、大小写都变了。"""
        preprint = (
            "Corporate Governance, Fraud Learning Cycle and Detection of Financial Fraud: "
            "Evidence from Chinese Listed Firms"
        )
        published = (
            "Corporate governance, fraud learning cycles, and financial fraud detection: "
            "Evidence from Chinese listed firms"
        )
        assert title_overlap(preprint, published) >= 0.95

    def test_空标题返回0而不是抛错(self):
        assert title_overlap(None, "某标题") == 0.0
        assert title_overlap("", "") == 0.0

    def test_单字标题也能比(self):
        # 单字切不出二元组，早期版本会得到空集、与任何标题都「完全不同」
        assert title_overlap("钢", "钢") == 1.0
        assert title_overlap("钢", "铁") == 0.0


# ---------------- 成对线索 ----------------


class TestFindPairs:
    def test_文件指纹相同必须报_而且这是最强证据(self):
        docs = [_doc(title="甲", sha="abc"), _doc(title="完全不同乙", sha="abc")]
        pairs = find_pairs(docs, 0.95)
        assert len(pairs) == 1
        codes = {item.code for item in pairs[0][2]}
        assert codes == {"file_hash"}, "指纹相同时不该再报『标题相似』等弱证据"

    def test_标题相同年份不同要报_并说明年份差异(self):
        docs = [_doc(title="选区激光熔化", year=2023), _doc(title="选区激光熔化", year=2024)]
        pairs = find_pairs(docs, 0.95)
        assert len(pairs) == 1
        code = pairs[0][2][0].code
        detail = pairs[0][2][0].detail
        assert code == "same_title"
        assert "年份不同" in detail and "2023" in detail and "2024" in detail

    def test_标题只是像但没到包含度阈值时不报(self):
        docs = [
            _doc(title="激光熔覆工艺参数对裂纹的影响"),
            _doc(title="激光熔覆涂层组织与耐腐蚀性能"),
        ]
        assert find_pairs(docs, 0.95) == []

    def test_标题在完全不同的桶里也不报_分桶的边界(self):
        # 前 4 字不同 → 连比较都不会发生。这是分桶换来的性能，代价是漏报，
        # 所以这条用例记录的是"已知边界"，不是"期望行为"。
        docs = [_doc(title="激光熔覆工艺优化"), _doc(title="激光熔覆工艺优化研究")]
        assert find_pairs(docs, 0.95) != [], "前 4 字相同，应当能比到"
        docs2 = [_doc(title="激光熔覆工艺优化"), _doc(title="选区熔覆工艺优化")]
        assert find_pairs(docs2, 0.95) == [], "前 4 字不同 → 不进同一桶（已知漏报面）"

    def test_没有任何线索时返回空列表(self):
        assert find_pairs([_doc(title="甲"), _doc(title="乙")], 0.95) == []
        assert find_pairs([], 0.95) == []
        assert find_pairs([_doc(title="只有一篇")], 0.95) == []

    def test_长度差太大的不算加副标题_真实误报回归(self):
        """短标题与两倍多长的标题不算同一篇。

        真实案例：「Corporate Governance and Agency Cost」(35 字) 与
        「Corporate Governance, Debt and Dividend, and Agency Costs: …」(约 90 字)
        包含度 1.00，但它们是两篇不同论文 —— 副标题不会比正题长一倍半。
        """
        docs = [
            _doc(title="Corporate Governance and Agency Cost", year=2011),
            _doc(
                title=(
                    "Corporate Governance, Debt and Dividend, and Agency Costs: "
                    "A Cross-Country Comparison of Listed Manufacturing Firms"
                ),
                year=2026,
            ),
        ]
        assert find_pairs(docs, 0.95) == [], "长度比 2.5 倍，不该判成加副标题"

    def test_太短的标题不参与包含度判定(self):
        # 三五个字的标题能"被包含"进太多东西（「公司治理」出现在任何相关标题里）
        docs = [_doc(title="公司治理"), _doc(title="公司治理与代理成本研究")]
        assert find_pairs(docs, 0.95) == []

    def test_三条线索同时命中只报最强的一条(self):
        docs = [
            _doc(title="同一篇", year=2023, sha="xyz", doi="10.1/a"),
            _doc(title="同一篇", year=2024, sha="xyz", doi="10.1/a"),
        ]
        pairs = find_pairs(docs, 0.95)
        assert len(pairs) == 1
        assert [item.code for item in pairs[0][2]] == ["file_hash"]


# ---------------- 分组与推荐 ----------------


class TestBuildGroups:
    def test_传递闭包_三篇连成一组(self):
        # A-B 指纹相同、B-C 标题相同 → 三篇是同一堆。
        # 若不传递，同一篇会同时出现在两个组里，合完一组另一组指向已删的 id。
        a = _doc(title="甲研究", year=2023, sha="s1")
        b = _doc(title="乙研究", year=2023, sha="s1")
        c = _doc(title="乙研究", year=2024)
        docs = [a, b, c]
        groups = build_groups(docs, find_pairs(docs, 0.95))
        assert len(groups) == 1
        assert {doc.id for doc in groups[0].documents} == {a.id, b.id, c.id}

    def test_互不相关的文献不并组(self):
        docs = [_doc(title="甲"), _doc(title="乙"), _doc(title="丙")]
        assert build_groups(docs, []) == []

    def test_推荐保留项优先选有原文的(self):
        bare = _doc(title="同一篇", year=2023)
        with_file = _doc(title="同一篇", year=2024, has_file=True)
        docs = [bare, with_file]
        group = build_groups(docs, find_pairs(docs, 0.95))[0]
        assert group.keep_id == with_file.id

    def test_都有原文时优先选有DOI的(self):
        plain = _doc(title="同一篇", year=2024, has_file=True)
        with_doi = _doc(title="同一篇", year=2023, has_file=True, doi="10.1/x")
        docs = [plain, with_doi]
        group = build_groups(docs, find_pairs(docs, 0.95))[0]
        assert group.keep_id == with_doi.id

    def test_其余条件相同时选更早入库的(self):
        early = _doc(title="同一篇", year=2023, created=datetime(2025, 1, 1, tzinfo=UTC))
        late = _doc(title="同一篇", year=2024, created=datetime(2026, 6, 1, tzinfo=UTC))
        docs = [late, early]
        group = build_groups(docs, find_pairs(docs, 0.95))[0]
        assert group.keep_id == early.id, "先入库的通常是正本，后补的往往是重复导入"

    def test_推荐结果可复现_同样输入两次结果相同(self):
        docs = [_doc(title="同一篇", year=2023), _doc(title="同一篇", year=2024)]
        first = build_groups(docs, find_pairs(docs, 0.95))[0].keep_id
        second = build_groups(docs, find_pairs(docs, 0.95))[0].keep_id
        assert first == second

    def test_组_key稳定_等于组内最小id(self):
        docs = [_doc(title="同一篇", year=2023), _doc(title="同一篇", year=2024)]
        group = build_groups(docs, find_pairs(docs, 0.95))[0]
        assert group.key == str(min(doc.id for doc in docs))

    def test_证据去重_同一句话不重复出现(self):
        docs = [
            _doc(title="同一篇", year=2023),
            _doc(title="同一篇", year=2024),
            _doc(title="同一篇", year=2025),
        ]
        group = build_groups(docs, find_pairs(docs, 0.95))[0]
        details = [item.detail for item in group.evidence]
        assert len(details) == len(set(details))

    def test_pick_primary_对空列表抛错而不是返回None(self):
        with pytest.raises(ValueError):
            pick_primary([])


# ---------------- 接口层 ----------------


SCAN = "/api/v1/library/duplicates/scan"


def _make_document(db, owner, *, title, year, sha=None, has_file=False):
    from app.models.document import Document
    from app.services.metadata.dedup import build_dedup_key, title_key

    doc = Document(
        title=title,
        year=year,
        source_type="manual",
        dedup_key=build_dedup_key(doi=None, title=title, year=year),
        title_key=title_key(title),
        file_sha256=sha,
        file_key="k" if has_file else None,
        file_size=2048 if has_file else None,
        owner_id=owner.id,
        created_at=datetime(2026, 1, 1),
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def test_scan_requires_login(client):
    assert client.get(SCAN).status_code in (401, 403)


def test_scan_finds_title_duplicate_with_different_year(client, make_user, bearer, db):
    """数据库唯一索引挡不住的那一类：标题相同、年份不同。

    `dedup_key` 是 `title:<标题>|<年份>`，年份放进键里了，所以「同一篇写成
    2023 和 2024」能同时存在 —— 这正是全库扫描要收拾的脏数据。
    """
    user = make_user(email="scan1@imut.edu.cn", role=UserRole.member)
    _make_document(db, user, title="选区激光熔化温度场模拟", year=2023)
    _make_document(db, user, title="选区激光熔化温度场模拟", year=2024)

    r = client.get(SCAN, headers=bearer(user))

    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["scanned"] == 2
    assert len(payload["groups"]) == 1
    group = payload["groups"][0]
    assert len(group["documents"]) == 2
    assert group["evidence"][0]["code"] == "same_title"
    assert sum(1 for doc in group["documents"] if doc["recommended"]) == 1, "必须恰好一条推荐"


def test_scan_finds_file_hash_duplicate(client, make_user, bearer, db):
    """指纹相同：标题被抽成完全不同的两条（2026-11-22 那个漏洞的形态）。"""
    user = make_user(email="scan2@imut.edu.cn", role=UserRole.member)
    _make_document(db, user, title="某篇论文的正文标题", year=2024, sha="deadbeef", has_file=True)
    _make_document(db, user, title="国家社会科学基金重大项目", year=2024, sha="deadbeef", has_file=True)

    r = client.get(SCAN, headers=bearer(user))

    group = r.json()["groups"][0]
    assert group["evidence"][0]["code"] == "file_hash"
    # 两条都有原文、都可能带 DOI，此时选更早入库的；这里都没有 DOI，
    # 所以推荐项应稳定落在先插入的那条
    assert sum(1 for doc in group["documents"] if doc["recommended"]) == 1


def test_scan_does_not_cross_owners(client, make_user, bearer, db):
    """不跨上传者：两个人各存一份不是重复（合并会删掉别人的条目）。"""
    me = make_user(email="scan3@imut.edu.cn", role=UserRole.member)
    other = make_user(email="scan3b@imut.edu.cn", role=UserRole.member)
    _make_document(db, me, title="共享标题的论文", year=2023)
    _make_document(db, other, title="共享标题的论文", year=2024)

    r = client.get(SCAN, headers=bearer(me))

    assert r.json()["groups"] == [], "别人的同名文献不该被我扫成重复"
    assert r.json()["scanned"] == 1, "只扫自己的库"


def test_scan_clean_library_returns_empty(client, make_user, bearer, db):
    """干净的库返回空组，但仍然要说清楚扫了多少条（否则"没报"没有意义）。"""
    user = make_user(email="scan4@imut.edu.cn", role=UserRole.member)
    _make_document(db, user, title="激光熔覆工艺参数对裂纹的影响", year=2023)
    _make_document(db, user, title="激光熔覆涂层组织与耐腐蚀性能", year=2024)

    payload = client.get(SCAN, headers=bearer(user)).json()

    assert payload["groups"] == []
    assert payload["scanned"] == 2
    assert payload["truncated"] is False


def test_scan_threshold_is_clamped(client, make_user, bearer, db):
    """阈值夹取：路由层的 ge/le 挡住越界值，服务层再夹一次。

    两层都留，是因为服务层的 `scan()` 会被将来别的入口直接调用
    （比如定时体检），那时没有 FastAPI 的参数校验兜着。
    """
    user = make_user(email="scan5@imut.edu.cn", role=UserRole.member)
    _make_document(db, user, title="标题甲", year=2023)
    _make_document(db, user, title="标题乙", year=2024)

    assert client.get(f"{SCAN}?threshold=0.1", headers=bearer(user)).status_code == 422
    assert client.get(f"{SCAN}?threshold=1.5", headers=bearer(user)).status_code == 422
    ok = client.get(f"{SCAN}?threshold=1.0", headers=bearer(user))
    assert ok.status_code == 200
    assert ok.json()["threshold"] == 1.0


def test_scan_admin_sees_all_but_still_groups_per_owner(client, make_user, bearer, db):
    """admin 扫全库，但分组仍按 owner 分开 —— 权限够不等于应该跨人删。"""
    admin = make_user(email="scan6admin@imut.edu.cn", role=UserRole.admin)
    a = make_user(email="scan6a@imut.edu.cn", role=UserRole.member)
    b = make_user(email="scan6b@imut.edu.cn", role=UserRole.member)
    _make_document(db, a, title="同一个题目", year=2023)
    _make_document(db, a, title="同一个题目", year=2024)
    _make_document(db, b, title="同一个题目", year=2023)
    _make_document(db, b, title="同一个题目", year=2024)

    payload = client.get(SCAN, headers=bearer(admin)).json()

    assert payload["scanned"] == 4, "admin 扫全库"
    assert len(payload["groups"]) == 2, "两个 owner 各自成一组，不是横跨四篇的大组"
    for group in payload["groups"]:
        owners = {doc["owner_display_name"] for doc in group["documents"]}
        assert len(owners) == 1


def test_scan_does_not_leak_content(client, make_user, bearer, db):
    """响应里只有书目字段，没有摘要/正文 —— 与导师视图同一条边界。"""
    user = make_user(email="scan7@imut.edu.cn", role=UserRole.member)
    _make_document(db, user, title="扫描边界", year=2023)
    _make_document(db, user, title="扫描边界", year=2024)

    group = client.get(SCAN, headers=bearer(user)).json()["groups"][0]
    allowed = {
        "id",
        "title",
        "year",
        "venue",
        "doi",
        "has_file",
        "file_size",
        "created_at",
        "owner_display_name",
        "recommended",
    }
    assert set(group["documents"][0].keys()) == allowed
