"""主题聚类（A-3）的用例。

重点验证三件事：
- 共现关系真的被用来分簇（不是简单按词频切）；
- 低频标签与孤立词被正确排除，且总数能对上；
- 可见性隔离：别人的私有文献不参与统计。
"""

from __future__ import annotations

from app.services import topic_cluster


def test_no_tags_returns_explanation(db, make_document, make_user):
    """全无标签时给出可执行的说明，而不是空数组让人猜。"""
    user = make_user(email="topic-empty@example.com")
    make_document(owner=user, title="无标签文献")

    result = topic_cluster.cluster_topics(db, user=user)

    assert result["clusters"] == []
    assert "标签" in result["note"]
    assert result["unlabeled"] == 1


def test_groups_by_cooccurrence(db, make_document, make_user):
    """两组互不共现的标签应分成两个簇，而不是并成一坨。"""
    user = make_user(email="topic-two@example.com")
    # 组一：激光 + 熔池
    make_document(owner=user, title="A1", tags=["激光", "熔池"])
    make_document(owner=user, title="A2", tags=["激光", "熔池"])
    # 组二：缺陷 + 孔隙率
    make_document(owner=user, title="B1", tags=["缺陷", "孔隙率"])
    make_document(owner=user, title="B2", tags=["缺陷", "孔隙率"])

    result = topic_cluster.cluster_topics(db, user=user)

    assert len(result["clusters"]) == 2
    # label 取簇内最高频词，同频时按稳定的字典序决胜，因此不硬编码字面，
    # 改为校验两个簇的成员集合是否就是这两组标签
    groups = {frozenset(c["all_terms"]) for c in result["clusters"]}
    assert groups == {frozenset({"激光", "熔池"}), frozenset({"缺陷", "孔隙率"})}
    for cluster in result["clusters"]:
        assert cluster["doc_count"] == 2
        # heat 的口径就是 doc_count，必须一致
        assert cluster["heat"] == cluster["doc_count"]


def test_low_frequency_tags_are_filtered(db, make_document, make_user):
    """只出现一次的标签不构成主题。"""
    user = make_user(email="topic-rare@example.com")
    make_document(owner=user, title="A1", tags=["激光", "熔池"])
    make_document(owner=user, title="A2", tags=["激光", "熔池"])
    make_document(owner=user, title="A3", tags=["一次性标签"])

    result = topic_cluster.cluster_topics(db, user=user)

    all_terms = {term for c in result["clusters"] for term in c["all_terms"]}
    assert "一次性标签" not in all_terms
    assert "激光" in all_terms


def test_isolated_terms_reported_separately(db, make_document, make_user):
    """孤立词不成簇，但覆盖的文献数要单独交代，保证总数对得上。"""
    user = make_user(email="topic-isolated@example.com")
    make_document(owner=user, title="A1", tags=["激光", "熔池"])
    make_document(owner=user, title="A2", tags=["激光", "熔池"])
    # 「退火」出现两次但从不与其他词共现 → 孤立词
    make_document(owner=user, title="C1", tags=["退火"])
    make_document(owner=user, title="C2", tags=["退火"])

    result = topic_cluster.cluster_topics(db, user=user)

    labels = [c["label"] for c in result["clusters"]]
    assert "退火" not in labels
    assert result["isolated_documents"] == 2


def test_visibility_isolation(db, make_document, make_user):
    """他人私有文献的标签不得进入我的聚类结果。"""
    me = make_user(email="topic-me@example.com")
    other = make_user(email="topic-other@example.com")
    make_document(owner=me, title="Mine1", tags=["激光", "熔池"])
    make_document(owner=me, title="Mine2", tags=["激光", "熔池"])
    make_document(owner=other, title="Other1", tags=["别人的标签"], visibility="private")
    make_document(owner=other, title="Other2", tags=["别人的标签"], visibility="private")

    result = topic_cluster.cluster_topics(db, user=me)

    all_terms = {term for c in result["clusters"] for term in c["all_terms"]}
    assert "别人的标签" not in all_terms
    assert result["documents"] == 2


def test_single_term_mass_returns_note(db, make_document, make_user):
    """高频标签不足 2 个时给出明确说明而非空对象。"""
    user = make_user(email="topic-single@example.com")
    make_document(owner=user, title="A1", tags=["激光"])
    make_document(owner=user, title="A2", tags=["激光"])

    result = topic_cluster.cluster_topics(db, user=user)

    assert result["clusters"] == []
    assert "标签" in result["note"]
