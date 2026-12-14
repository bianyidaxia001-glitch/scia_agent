"""实验对比（菜单 #6 右栏）：语义方向校验、空结果处理、越权。

核心原则是「宁可空，不可编」，所以这里重点钉三件事：
1. 抽不到数值时返回空行 + 说明原因的 notes，不能返回假数据；
2. 原文写「误差 2.5%」不能被当成「准确率 2.5%」；
3. 别人的实验记录不能拿来对比。
"""

from __future__ import annotations

import pytest

from app.services import experiment_compare
from app.services.experiment_compare import _has_direction_conflict


# --------------------------------------------------------------------------
# 语义方向校验
# --------------------------------------------------------------------------


def test_direction_conflict_error_vs_accuracy() -> None:
    """原文写「误差小于 2.5%」，指标词命中 accuracy，必须判为冲突。

    这是实测踩到的真实误匹配，语义完全相反：
    误差小是好事，被当成准确率 2.5% 就变成坏结果了。
    """
    quote = (
        "The prediction showed reasonable accuracy in predicting peak temperature. "
        "The prediction error of peak temperature is less than 2.5%."
    )
    assert _has_direction_conflict("准确率", quote) is True


def test_direction_conflict_chinese_error_word() -> None:
    assert _has_direction_conflict("准确率", "预测误差小于 2.5%") is True
    assert _has_direction_conflict("精度", "测量偏差为 0.5 mm") is True


def test_no_conflict_when_quote_is_clean() -> None:
    """原文确实在讲准确率本身时不能误杀。"""
    quote = "The model achieved an accuracy of 96.5% on the test set."
    assert _has_direction_conflict("准确率", quote) is False


def test_non_positive_metric_never_conflicts() -> None:
    """「误差」本身就是负向指标，不该被这条规则误伤。"""
    quote = "The prediction error is less than 2.5%."
    assert _has_direction_conflict("误差", quote) is False
    assert _has_direction_conflict("致密度", quote) is False


# --------------------------------------------------------------------------
# 接口
# --------------------------------------------------------------------------


def _make_record(client, bearer, user, metrics, title="对比测试"):
    r = client.post(
        "/api/v1/experiment-records",
        json={
            "title": title,
            "status": "finished",
            "conditions": {},
            "metrics": metrics,
        },
        headers=bearer(user),
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_compare_requires_login(client, make_user, bearer) -> None:
    user = make_user(email="cmp1@imut.edu.cn")
    rec = _make_record(client, bearer, user, [{"name": "致密度", "value": 99.2, "unit": "%"}])

    r = client.post(f"/api/v1/experiment-records/{rec['id']}/compare", json={})
    assert r.status_code == 401


def test_compare_other_users_record_returns_404(client, make_user, bearer) -> None:
    owner = make_user(email="cmp2-owner@imut.edu.cn")
    other = make_user(email="cmp2-other@imut.edu.cn")
    rec = _make_record(client, bearer, owner, [{"name": "致密度", "value": 99.2, "unit": "%"}])

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/compare",
        json={},
        headers=bearer(other),
    )
    assert r.status_code == 404


def test_compare_without_numeric_metrics_returns_empty_with_note(
    client, make_user, bearer
) -> None:
    """全是文本指标时不该硬算，直接说明原因。"""
    user = make_user(email="cmp3@imut.edu.cn")
    rec = _make_record(
        client, bearer, user, [{"name": "表面粗糙度", "value": "未测", "unit": None}]
    )

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/compare",
        json={},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rows"] == []
    assert any("数值指标" in n for n in body["notes"])


def test_no_metric_note_distinguishes_fulltext_from_abstract_only(
    client, db, make_user, make_document, bearer
) -> None:
    """抽不到数值时要分清两种原因：有全文但词表不覆盖 vs 真的只有摘要。

    实测背景（2026-11-16）：需求方那篇金融论文入库后有全文、里面也确实有数值
    （系数 -0.081、P 值 0.1、随机抽样 500 次），但抽取词表只有材料类指标，
    一条都抽不到。此时仍提示「库里多数文献只有摘要」是错的 ——
    演示时讲不通，也掩盖了真正的原因。
    """
    user = make_user(email="cmp-fulltext@imut.edu.cn")
    document = make_document(owner=user)
    # 造一条「有全文」的标记：只要 file_key 非空，前端/后端就都认为挂过原文
    document.file_key = "documents/fake/fake.pdf"
    db.commit()

    rec = _make_record(client, bearer, user, [{"name": "处理效应系数", "value": -0.081, "unit": None}])

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/compare",
        json={"document_ids": [str(document.id)]},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    notes = " ".join(r.json()["notes"])
    assert "词表" in notes, f"有全文时必须说明是词表不覆盖：{notes}"
    assert "材料类指标" in notes
    assert "没有全文数值" not in notes, "有全文时不能再说「没有全文」"


def test_compare_returns_rows_for_each_metric(client, make_user, bearer) -> None:
    """每项数值指标都应出现一行；文献没找到时 literature 为空、delta 为 null。"""
    user = make_user(email="cmp4@imut.edu.cn")
    rec = _make_record(
        client,
        bearer,
        user,
        [
            {"name": "致密度", "value": 99.2, "unit": "%"},
            {"name": "抗拉强度", "value": 420, "unit": "MPa"},
        ],
    )

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/compare",
        json={"document_ids": []},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["rows"]) == 2
    for row in body["rows"]:
        assert row["mine"] is not None
        # 文献没抽到值时必须是 null，不能是 0（0 会被读成「文献值就是 0」）
        assert row["delta"] is None
    assert body["notes"]


def test_compare_skips_invisible_document(client, db, make_user, bearer, make_document) -> None:
    """指定别人的私有文献时不报错、也不该出现在参与对比的列表里。"""
    from app.models.document import DocumentVisibility

    owner = make_user(email="cmp5-owner@imut.edu.cn")
    user = make_user(email="cmp5-user@imut.edu.cn")
    doc = make_document(owner=owner, title="别人的私有文献")
    doc.visibility = DocumentVisibility.private
    db.commit()

    rec = _make_record(client, bearer, user, [{"name": "致密度", "value": 99.2, "unit": "%"}])

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/compare",
        json={"document_ids": [str(doc.id)]},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    ids = [d["id"] for d in r.json()["documents"]]
    assert str(doc.id) not in ids


def test_compare_direction_conflict_is_dropped(
    client, db, make_user, bearer, make_document, monkeypatch
) -> None:
    """抽到语义冲突的值时剔除，并在 notes 里说明，不静默丢掉。"""
    user = make_user(email="cmp6@imut.edu.cn")
    make_document(owner=user, title="带 accuracy 与 error 的文献")

    def _fake_extract(chunks):  # noqa: ANN001
        from app.services.extract import ExtractedMetric

        return [
            ExtractedMetric(
                metric="准确率",
                matched_term="accuracy",
                value=2.5,
                unit="%",
                chunk_id="c1",
                chunk_index=0,
                quote="The prediction error of peak temperature is less than 2.5%.",
            )
        ]

    monkeypatch.setattr(experiment_compare.extract, "extract_metrics", _fake_extract)

    rec = _make_record(client, bearer, user, [{"name": "准确率", "value": 96, "unit": "%"}])

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/compare",
        json={},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["documents"] == []
    assert any("剔除" in n for n in body["notes"])


def test_compare_keeps_quote_for_traceability(
    client, db, make_user, bearer, make_document, monkeypatch
) -> None:
    """文献值必须带原文片段，供人工核对——这是这个功能可信的前提。"""
    user = make_user(email="cmp7@imut.edu.cn")
    make_document(owner=user, title="致密度文献")

    def _fake_extract(chunks):  # noqa: ANN001
        from app.services.extract import ExtractedMetric

        return [
            ExtractedMetric(
                metric="致密度",
                matched_term="relative density",
                value=99.2,
                unit="%",
                chunk_id="c1",
                chunk_index=0,
                quote="A volumetric energy density produced samples with 99.2 percent relative density.",
            )
        ]

    monkeypatch.setattr(experiment_compare.extract, "extract_metrics", _fake_extract)

    rec = _make_record(client, bearer, user, [{"name": "致密度", "value": 98.5, "unit": "%"}])

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/compare",
        json={},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    # 「致密度」两侧都归一到规范名「相对密度」，必须合并成同一行
    row = next(x for x in rows if x["metric"] == "相对密度")
    assert row["mine"] == pytest.approx(98.5)
    assert row["literature_best"] == 99.2
    assert row["delta"] == pytest.approx(-0.7)
    assert row["literature"][0]["quote"]
    assert "99.2" in row["literature"][0]["quote"]


def test_compare_normalizes_metric_synonyms() -> None:
    """「致密度」与「相对密度」必须视为同一指标，否则左栏填的和文献写的对不上。"""
    from app.services.experiment_compare import _canonical_metric

    assert _canonical_metric("致密度") == "相对密度"
    assert _canonical_metric("相对密度") == "相对密度"
    assert _canonical_metric("Relative Density") == "相对密度"
    # 认不出的保持原样，不能吞掉用户自定义的指标名
    assert _canonical_metric("我自己的指标") == "我自己的指标"


# --------------------------------------------------------------------------
# 单位与指标名归一（B05 落地时踩到的两个真实缺口）
# --------------------------------------------------------------------------


def test_percent_word_is_recognized_as_unit() -> None:
    """英文文献写 "99.5 percent" 而不是 "99.5%"，必须能抽到。

    这是实测踩到的缺口：原词表只认 `%`，导致一篇讲相对密度 99.5 percent、
    孔隙率 0.5 percent 的摘要一条都抽不出来，B05 功能形同虚设。
    """
    from app.services.extract import extract_metrics

    text = (
        "The relative density reached 99.5 percent at a volumetric energy density of 55 J/mm3. "
        "The porosity was 0.5 percent. The tensile strength was 385 MPa."
    )
    found = extract_metrics([{"id": "c1", "chunk_index": 0, "text": text}])
    by_metric = {m.metric: m for m in found}

    assert "相对密度" in by_metric
    assert by_metric["相对密度"].value == pytest.approx(99.5)
    assert by_metric["孔隙率"].value == pytest.approx(0.5)
    assert by_metric["抗拉强度"].value == pytest.approx(385.0)


def test_percent_unit_is_normalized_for_display() -> None:
    """percent / pct 展示时统一成 %，避免同一数值出现两种写法。"""
    from app.services.extract import _norm_unit, extract_metrics

    assert _norm_unit("percent") == "%"
    assert _norm_unit("PCT") == "%"
    assert _norm_unit("%") == "%"

    found = extract_metrics(
        [{"id": "c1", "chunk_index": 0, "text": "The porosity was 1.2 percent."}]
    )
    assert found and found[0].unit == "%"


def test_densification_synonym_maps_to_relative_density() -> None:
    """「致密度」是增材制造最常用说法，必须能匹配 relative density。"""
    from app.services.extract import extract_metrics
    from app.services.experiment_compare import _canonical_metric

    assert _canonical_metric("致密度") == "相对密度"

    found = extract_metrics(
        [{"id": "c1", "chunk_index": 0, "text": "The relative density was 99.5 percent."}]
    )
    metrics = {m.metric for m in found}
    assert "相对密度" in metrics


def test_extraction_accuracy_is_disclosed() -> None:
    """B07 验收要求「准确率低了就在页面上注明」。

    规则抽取一定会有抽错，必须让用户看见实测数字，而不是只写一句「仅供参考」。
    """
    from app.services.experiment_compare import EXTRACTION_ACCURACY, _EXTRACTION_CAVEAT

    # 数字本身要能解析出百分比，且与文档一致（DG-02 重跑后为 94.9%）
    assert "%" in EXTRACTION_ACCURACY
    assert "94.9" in EXTRACTION_ACCURACY

    # 提示文案里必须出现准确率数字，且说明要核对
    assert EXTRACTION_ACCURACY in _EXTRACTION_CAVEAT
    assert "核对" in _EXTRACTION_CAVEAT


def test_compare_notes_include_accuracy(client, make_user, bearer) -> None:
    """对比接口的 notes 里必须带准确率提示，前端才能展示出来。"""
    user = make_user(email="cmp9@imut.edu.cn")
    rec = _make_record(client, bearer, user, [{"name": "致密度", "value": 99.2, "unit": "%"}])

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/compare",
        json={},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    notes = " ".join(r.json()["notes"])
    assert "94.9" in notes
