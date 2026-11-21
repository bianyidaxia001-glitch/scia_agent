"""`/domain/expand` 扩展词接口测试（KG 任务书第 5 步）。

覆盖三条验收口径 + 命中/去重/上限/边界：
1. 「熔池几何 在线监测」必须给 in situ monitoring（文献实际写法）与 melt pool 一类；
2. 「ESG 投资」至少 1 个可直接检索的英文词；
3. 「TC21 钛合金 激光表面改性」返回 TC21 与 laser surface modification；
4. 中文别名变体可命中（选区激光熔化 → SLM）；
5. 未命中查询返回空数组，中文绝不原样混进扩展词；
6. limit 上限生效；连字符变体去重（in-situ == in situ）；
7. API 层：路由可访问、结构是 {"terms": [...]}、未登录 401。
"""

from __future__ import annotations

import pytest

from app.models.domain import GraphEntity
from app.models.user import User, UserRole
from app.services.kg_expand import expand_terms

EXPAND = "/api/v1/domain/expand"


def _add_entity(
    db,
    *,
    entity_type: str,
    name: str,
    display: str | None = None,
    aliases: list[str] | None = None,
) -> GraphEntity:
    entity = GraphEntity(
        entity_type=entity_type,
        canonical_name=name,
        normalized_name=" ".join(name.lower().split()),
        display_name=display or name,
        attributes={"aliases": aliases} if aliases else {},
        mention_count=1,
        document_count=1,
        locked=True,
    )
    db.add(entity)
    db.commit()
    db.refresh(entity)
    return entity


@pytest.fixture
def kg(db):
    """最小图谱：AM 与金融各几个实体，别名按真实补录数据。"""
    return {
        "melt_pool": _add_entity(db, entity_type="mechanism", name="熔池",
                                 aliases=["melt pool", "molten pool"]),
        "in_situ": _add_entity(db, entity_type="method", name="在线监测",
                               aliases=["in situ monitoring", "in-situ monitoring", "原位监测"]),
        "tc21": _add_entity(db, entity_type="material", name="TC21"),
        "ti_alloy": _add_entity(db, entity_type="material", name="钛合金",
                                aliases=["titanium alloy"]),
        "lsm": _add_entity(db, entity_type="process", name="激光表面改性",
                           aliases=["laser surface modification", "laser surface treatment"]),
        "slm": _add_entity(db, entity_type="process", name="激光选区熔化",
                           aliases=["SLM", "selective laser melting", "选区激光熔化"]),
        "esg": _add_entity(db, entity_type="outcome", name="ESG投资",
                           aliases=["ESG investment", "ESG investing"]),
    }


def test_melt_pool_in_situ_monitoring(db, kg):
    """验收第 1 条：必须含 in situ monitoring（语料实际写法）+ melt pool 一类。"""
    terms = expand_terms(db, "熔池几何 在线监测")
    assert terms, "扩展词不能为空"
    assert any("in situ monitoring" == t.lower() for t in terms), terms
    assert any("melt pool" in t.lower() for t in terms), terms


def test_esg_at_least_one_english_term(db, kg):
    """验收第 2 条：ESG 投资至少 1 个可直接检索的英文词。"""
    terms = expand_terms(db, "ESG 投资")
    english = [t for t in terms if t.isascii()]
    assert english, terms
    assert any("esg" in t.lower() for t in english), terms


def test_tc21_titanium_laser_surface(db, kg):
    """验收第 3 条：TC21 与 laser surface modification 都要给。"""
    terms = expand_terms(db, "TC21 钛合金 激光表面改性")
    assert "TC21" in terms, terms
    assert any(t.lower() == "laser surface modification" for t in terms), terms


def test_chinese_alias_variant_matches(db, kg):
    """中文语序变体（选区激光熔化）命中已入库实体（激光选区熔化）。"""
    terms = expand_terms(db, "选区激光熔化 工艺参数 致密度")
    assert any(t.lower() in ("slm", "selective laser melting") for t in terms), terms


def test_unknown_query_returns_empty(db, kg):
    """查不到实体就给空数组——不瞎扩展。"""
    assert expand_terms(db, "量子纠缠 时空曲率") == []
    assert expand_terms(db, "") == []


def test_no_chinese_passthrough(db, kg):
    """没有英文说法的实体不允许把中文原样塞进扩展词。"""
    _add_entity(db, entity_type="defect", name="气孔集聚")
    terms = expand_terms(db, "气孔集聚 成因")
    assert all(not any("\u4e00" <= ch <= "\u9fff" for ch in t) for t in terms), terms


def test_limit_respected(db, kg):
    _add_entity(db, entity_type="material", name="混合实体",
                aliases=["alpha one", "alpha two", "alpha three", "alpha four", "alpha five"])
    terms = expand_terms(db, "混合实体", limit=3)
    assert len(terms) <= 3


def test_hyphen_variant_dedup(db, kg):
    """in-situ monitoring 与 in situ monitoring 归一化后只留一个，不浪费预算。"""
    terms = expand_terms(db, "熔池 几何 在线监测")
    lowered = [t.lower().replace("-", " ") for t in terms]
    assert len(lowered) == len(set(lowered)), terms


def test_api_contract(client, db, kg, make_user, bearer):
    """API 层：登录可访问、返回 {"terms": [...]}；未登录 401。"""
    user = make_user(email="kg-member@imut.edu.cn", role=UserRole.member)
    headers = bearer(user)
    resp = client.get(EXPAND, params={"q": "熔池几何 在线监测"}, headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"terms"}
    assert isinstance(body["terms"], list)
    assert any("in situ monitoring" == t.lower() for t in body["terms"])

    anon = client.get(EXPAND, params={"q": "熔池"})
    assert anon.status_code == 401


def test_api_empty_query_rejected(client, db, kg, make_user, bearer):
    user = make_user(email="kg-member2@imut.edu.cn", role=UserRole.member)
    resp = client.get(EXPAND, params={"q": ""}, headers=bearer(user))
    assert resp.status_code == 422
