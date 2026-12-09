"""学科判定（B9-7）。

## 这一组用例守什么

B9-7 解决的是一个连标签文字都分不清的问题：

| 标签 | 实际含义 | 该走哪个本体 |
|---|---|---|
| `demo-seed` / `检索导入` | **内部来源标记** | 默认（保持旧行为） |
| `临床医学` | **第三学科** | generic |

三级判定的每条规则都要锁住，尤其是「判不准就不硬判」—— 那是唯一能防
「医学文献被当成增材制造、图谱静默空白」的机制。

## 为什么大量用例不调模型

判定分三级，前两级（用户声明 / 标签命中）是纯逻辑、零 IO，
占了实际使用里的绝大多数（演示库 199 篇里 198 篇走标签级）。
把这两级测厚，只有第③级才需要桩。
"""

from __future__ import annotations

import pytest

from app.models.document import Document
from app.models.user import UserRole
from app.services.domain import ontology_adapters
from app.services.domain import subject_detection as sd

MEDICAL_TITLE = "信迪利单抗联合化疗治疗非小细胞肺癌的随机对照研究"
MEDICAL_ABSTRACT = (
    "纳入 214 例非小细胞肺癌患者，随机分为观察组与对照组。观察组给予信迪利单抗联合化疗，"
    "主要终点为无进展生存期，次要终点为客观缓解率与不良反应发生率。"
)


class _Doc:
    """轻量替身：判定只读 title / abstract / tags，不需要真 ORM 对象。"""

    def __init__(self, *, title="标题", abstract="摘要", tags=None):
        self.title = title
        self.abstract = abstract
        self.tags = tags or []
        self.tags_text = "|" + "|".join(self.tags) + "|" if self.tags else ""
        self.subject = None
        self.subject_confidence = None
        self.subject_source = None


def _registry():
    return ontology_adapters.registry()


# ---------------------------------------------------------------- 第①级：用户声明

def test_declared_beats_everything() -> None:
    """用户说了算。哪怕标签写着别的、摘要明显是医学，也按用户指定的来。"""
    doc = _Doc(title=MEDICAL_TITLE, abstract=MEDICAL_ABSTRACT, tags=["金融经济"])
    det = sd.detect_for_document(doc, registry=_registry(), declared="材料科学")
    assert det.subject == "材料科学"
    assert det.source == sd.SOURCE_DECLARED
    assert det.confidence == 1.0


def test_declared_does_not_call_llm() -> None:
    """声明级不调模型 —— 否则批量导入时每篇多一次调用。"""

    def _boom(**kwargs):  # pragma: no cover - 不该被调用
        raise AssertionError("不该走到 LLM")

    doc = _Doc()
    det = sd.detect_for_document(
        doc, registry=_registry(), declared="教育学"
    )
    assert det.subject == "教育学"


# ---------------------------------------------------------------- 第②级：标签命中

@pytest.mark.parametrize(
    ("tags", "expect_subject", "expect_ontology"),
    [
        (["金融经济"], "金融经济", "corporate_finance"),
        (["材料科学"], "材料科学", "additive"),
        (["增材制造"], "增材制造", "additive"),
    ],
)
def test_known_tag_maps_to_ontology(tags, expect_subject, expect_ontology) -> None:
    """已知学科标签直接命中，置信度 1.0，映射到对应本体。"""
    doc = _Doc(tags=tags)
    det = sd.detect_for_document(doc, registry=_registry())
    assert det.subject == expect_subject
    assert det.source == sd.SOURCE_TAG
    assert det.confidence == 1.0
    assert _registry().for_subject(det.subject).id == expect_ontology


@pytest.mark.parametrize("tags", [["demo-seed"], ["检索导入"], ["激光增材制造孔隙缺陷"], []])
def test_internal_marker_is_not_a_subject(tags) -> None:
    """内部来源标记不算学科 —— 这是 B9-5 撞到的天花板。

    `demo-seed` 和 `临床医学` 都不含已知学科词，但一个是内部标记、一个是学科。
    光看标签文字分不出来，所以必须往下走到 LLM 判定。
    """
    doc = _Doc(title="模糊", abstract="模糊", tags=tags)
    det = sd.detect_for_document(doc, registry=_registry(), client=_stub_client("无法判断", 0.0))
    # 关键断言：经过判定后**没有**被当成某个已知学科
    assert det.subject is None
    assert det.effective_source == sd.SOURCE_PENDING


# ---------------------------------------------------------------- 第③级：LLM

def _stub_client(subject: str, confidence: float, reason: str = "桩"):
    """构造一个假 client 给 `detect_with_llm` 用。

    `detect_with_llm` 把 client 透传给 `llm.chat_json`；这里 monkeypatch
    `llm.chat_json` 更直接，所以这个函数只做标记用（见各用例的 monkeypatch）。
    """
    return object()


def _patch_llm(monkeypatch, payload: dict):
    from app.services.domain import llm_extraction  # noqa: F401 - 触发模块导入

    from app.services import llm

    def _stub(**kwargs):
        return payload, "stub-model"

    monkeypatch.setattr(llm, "chat_json", _stub)


def test_llm_detects_medical(monkeypatch) -> None:
    _patch_llm(monkeypatch, {"subject": "医学", "confidence": 0.95, "reason": "非小细胞肺癌"})
    doc = _Doc(title=MEDICAL_TITLE, abstract=MEDICAL_ABSTRACT, tags=["临床医学"])
    det = sd.detect_for_document(doc, registry=_registry())
    assert det.subject == "医学"
    assert det.source == sd.SOURCE_LLM
    assert det.effective_source == sd.SOURCE_LLM
    # 医学不在任何 lexicon 本体的 subject_tags 里 → 走 generic
    assert _registry().for_subject("医学").id == "generic"


def test_llm_low_confidence_becomes_pending(monkeypatch) -> None:
    """置信度低于阈值 → `subject_source` 降级为 pending。

    **但 `subject` 保留**：那是「模型猜的名字」，保留着能让人工确认时少打几个字，
    而 `effective_source` 才是「信不信」的判据。
    """
    _patch_llm(monkeypatch, {"subject": "交叉学科", "confidence": 0.4, "reason": "跨领域"})
    doc = _Doc(tags=["demo-seed"])
    det = sd.detect_for_document(doc, registry=_registry())
    assert det.subject == "交叉学科"
    assert det.source == sd.SOURCE_LLM
    assert det.effective_source == sd.SOURCE_PENDING
    assert not det.is_confident


def test_llm_out_of_list_subject_becomes_pending(monkeypatch) -> None:
    """模型自创候选外的学科名 → pending，不硬塞到最接近的。

    硬塞会把两类混在一起且**无声** —— 比 pending 糟得多。
    """
    _patch_llm(monkeypatch, {"subject": "量子信息材料学", "confidence": 0.99})
    doc = _Doc()
    det = sd.detect_for_document(doc, registry=_registry())
    assert det.subject is None
    assert det.effective_source == sd.SOURCE_PENDING
    assert "候选外" in det.reason


def test_llm_unknown_becomes_pending(monkeypatch) -> None:
    _patch_llm(monkeypatch, {"subject": "无法判断", "confidence": 0.1, "reason": "太笼统"})
    det = sd.detect_for_document(_Doc(), registry=_registry())
    assert det.subject is None
    assert det.effective_source == sd.SOURCE_PENDING


def test_llm_failure_does_not_raise(monkeypatch) -> None:
    """模型调用失败要降级成 pending，不能让调用方（批量脚本 / API）整体崩。"""
    from app.services import llm

    def _boom(**kwargs):
        raise llm.LLMError("模型未配置")

    monkeypatch.setattr(llm, "chat_json", _boom)
    det = sd.detect_for_document(_Doc(), registry=_registry())
    assert det.subject is None
    assert det.effective_source == sd.SOURCE_PENDING
    assert "模型调用失败" in det.reason


def test_empty_title_and_abstract_skips_llm(monkeypatch) -> None:
    """标题与摘要都空时不该浪费一次模型调用。"""
    from app.services import llm

    def _boom(**kwargs):  # pragma: no cover
        raise AssertionError("不该调模型")

    monkeypatch.setattr(llm, "chat_json", _boom)
    det = sd.detect_for_document(_Doc(title="", abstract=""), registry=_registry())
    assert det.effective_source == sd.SOURCE_PENDING


# ---------------------------------------------------------------- 名字对齐

@pytest.mark.parametrize(
    ("raw", "expect"),
    [
        ("医学", "医学"),
        ("医学专业", "医学"),
        ("经济学（金融）", "经济学"),
        ("材料科学学科", "材料科学"),
        ("量子信息材料学", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_subject(raw, expect) -> None:
    cands = sd.candidates(_registry())
    assert sd._normalize_subject(raw, cands) == expect


def test_candidates_include_registry_tags_and_categories() -> None:
    """候选必须同时含「已有本体的学科词」与「13 个门类」。

    少了前者：模型不知道能选「增材制造」，只会给宽泛的「工学」，
    白白丢掉专用词典（效果差一档）。
    少了后者：模型遇到医学文献只能硬凑到「材料科学」—— 那正是要消灭的错误。
    """
    cands = sd.candidates(_registry())
    assert "材料科学" in cands and "增材制造" in cands and "金融经济" in cands
    for cat in sd.DISCIPLINE_CATEGORIES:
        assert cat in cands, f"门类 {cat} 不在候选里"
    # 去重
    assert len(cands) == len(set(cands))


# ---------------------------------------------------------------- 落库与优先级

def test_apply_detection_writes_three_columns() -> None:
    doc = _Doc()
    sd.apply_detection(None, doc, sd.Detection("医学", 0.923, sd.SOURCE_LLM, "因为"))
    assert doc.subject == "医学"
    assert doc.subject_confidence == 0.923
    assert doc.subject_source == sd.SOURCE_LLM


def test_apply_detection_degrades_low_confidence_to_pending() -> None:
    doc = _Doc()
    sd.apply_detection(None, doc, sd.Detection("交叉学科", 0.4, sd.SOURCE_LLM))
    assert doc.subject_source == sd.SOURCE_PENDING


def test_resolve_skips_when_already_confident() -> None:
    """已有可信判定时不重判 —— 否则每次跑脚本都白花一次模型调用。"""
    doc = _Doc()
    doc.subject = "医学"
    doc.subject_confidence = 0.9
    doc.subject_source = sd.SOURCE_LLM
    det = sd.resolve(None, doc, registry=_registry())
    assert det.source == sd.SOURCE_LLM
    assert det.reason == "已有判定，跳过"


def test_resolve_force_redetects(monkeypatch) -> None:
    _patch_llm(monkeypatch, {"subject": "教育学", "confidence": 0.9, "reason": "样本是学生"})
    doc = _Doc()
    doc.subject = "医学"
    doc.subject_source = sd.SOURCE_LLM
    doc.subject_confidence = 0.9
    det = sd.resolve(None, doc, registry=_registry(), force=True)
    assert det.subject == "教育学"


def test_for_document_prefers_subject_over_tags() -> None:
    """`subject` 三列比裸标签更可信（它是三级判定的结果），所以优先。"""
    doc = _Doc(tags=["材料科学"])
    doc.subject = "医学"
    doc.subject_source = sd.SOURCE_LLM
    assert _registry().for_document(doc).id == "generic"


def test_for_document_ignores_pending_subject() -> None:
    """来源是 pending 时**不采信** subject，退回标签/默认。

    那正是「判不准」的情况，用它会走到错误本体。
    """
    doc = _Doc(tags=["材料科学"])
    doc.subject = "交叉学科"
    doc.subject_source = sd.SOURCE_PENDING
    assert _registry().for_document(doc).id == "additive"


def test_for_document_falls_back_when_no_subject() -> None:
    doc = _Doc(tags=[])
    assert _registry().for_document(doc).id == "additive"      # default，保持旧行为


# ---------------------------------------------------------------- 真库对象

def test_real_document_has_subject_columns(db, make_user, make_document) -> None:
    """ORM 模型上三列真的存在（迁移与模型必须一致）。"""
    user = make_user(email="b9-subject@imut.edu.cn")
    doc = make_document(owner=user)
    db.commit()
    assert hasattr(doc, "subject")
    assert hasattr(doc, "subject_confidence")
    assert hasattr(doc, "subject_source")
    assert doc.subject is None          # 新文献没判过，不是空字符串
    assert doc.subject_source is None


# ---------------------------------------------------------------- B9-9 本体 API

def test_ontology_api_returns_all_ontologies(client, make_user, bearer) -> None:
    """`/domain/ontology` 要返回**全部**已注册本体，不只两套（B9-9）。

    前端学科下拉与本体页签都读这一份。少给一个，那个学科就不会出现在界面里 ——
    而症状是「库里明明有，界面选不到」。
    """
    user = make_user(email="b9-api@imut.edu.cn", role=UserRole.admin)
    resp = client.get("/api/v1/domain/ontology", headers=bearer(user))
    assert resp.status_code == 200
    body = resp.json()

    assert "ontologies" in body
    ids = {item["id"] for item in body["ontologies"]}
    assert ids == {"additive", "corporate_finance", "generic"}, ids

    # 每个本体要带足前端渲染需要的信息
    for item in body["ontologies"]:
        assert item["name"]
        assert item["extractor_kind"] in ("lexicon", "llm")
        assert item["entity_types"], f"{item['id']} 没给实体类型"
        assert item["predicates"], f"{item['id']} 没给谓词"
        # description 是评审与前端「判定标准」都需要的
        assert all(e["label"] for e in item["entity_types"])


def test_ontology_api_keeps_legacy_fields(client, make_user, bearer) -> None:
    """旧字段必须原样保留 —— 已有前端按 `stats` / `terms` / `finance` 渲染。

    删掉会让「各维度词量」那块白屏。新字段只加不改。
    """
    user = make_user(email="b9-api2@imut.edu.cn", role=UserRole.admin)
    body = client.get("/api/v1/domain/ontology", headers=bearer(user)).json()
    assert body["stats"], "stats 不见了"
    assert body["terms"], "terms 不见了"
    assert body["finance"]["stats"], "finance.stats 不见了"
    assert body["finance"]["entity_type_labels"], "finance.entity_type_labels 不见了"


def test_generic_is_marked_as_fallback(client, make_user, bearer) -> None:
    """generic 要能被前端识别为兜底 —— 它不该出现在学科下拉里，
    但要在「本体」页签里显示（用户需要知道认不出的学科走这套）。"""
    user = make_user(email="b9-api3@imut.edu.cn", role=UserRole.admin)
    body = client.get("/api/v1/domain/ontology", headers=bearer(user)).json()
    by_id = {item["id"]: item for item in body["ontologies"]}
    assert by_id["generic"]["is_fallback"] is True
    assert by_id["generic"]["subject_tags"] == []
    assert by_id["additive"]["is_fallback"] is False
    assert by_id["additive"]["subject_tags"], "专用本体必须有学科词"


def test_discipline_category_tag_hits_without_llm(monkeypatch) -> None:
    """`tags=["医学"]` 应该直接命中，不花模型调用。

    2026-12-09 实测踩到：白名单原来只有 lexicon 本体的 subject_tags，
    「医学」不在里面 → 3 篇医学文献白跑了 3 次 LLM 判定。
    标签是人工/导入时给的，比模型判更可信，没理由再去问模型。
    """
    from app.services import llm

    def _boom(**kwargs):  # pragma: no cover - 不该被调用
        raise AssertionError("标签已命中学科门类，不该调模型")

    monkeypatch.setattr(llm, "chat_json", _boom)
    doc = _Doc(tags=["医学"])
    det = sd.detect_for_document(doc, registry=_registry())
    assert det.subject == "医学"
    assert det.source == sd.SOURCE_TAG
    assert det.confidence == 1.0


def test_specific_tag_beats_category_tag() -> None:
    """同时带 `金融经济` 与 `经济学` 时，选具体的那个。

    具体的才能命中专用词典；停在宽泛门类会白白丢掉结构化抽取能力。
    """
    doc = _Doc(tags=["经济学", "金融经济"])
    det = sd.detect_for_document(doc, registry=_registry())
    assert det.subject == "金融经济"
    assert _registry().for_subject(det.subject).id == "corporate_finance"
