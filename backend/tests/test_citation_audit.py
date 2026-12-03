"""论断级引用审计（R9，2026-12-03）。

对应风险清单 R9：「LLM 生成内容无法映射回原文段落」，
需求 FR2.5 要求「可溯源率 ≥95%」。

## 这些用例在防什么

三种幻觉形态各有一组：

1. **有引用但引错**（`unsupported`）—— 角标在那，内容对不上
2. **没引用就下结论**（`orphan`）—— 最典型，key 级校验完全查不出来
3. **引用了不存在的编号**（`invalid_keys`）—— 模型编了个 `[K99]`

第 2 类是本模块存在的理由：只查「引用对不对」会漏掉它。
"""

from app.services.citation_audit import audit_answer

REGISTRY = {
    "K1": {"snippet": "激光粉末床熔融成形件的残余应力随扫描速度提高而降低"},
    "K2": {"snippet": "增材制造缺陷在线监测主要依赖声发射与高速摄像两种手段"},
    "K3": {"snippet": "AlSi10Mg 在扫描速度超过 1200 mm/s 时出现匙孔孔隙"},
}


class TestOrphanClaims:
    """没有引用就下结论 —— key 级校验查不出来的那一类。"""

    def test_claim_without_citation_is_orphan(self):
        audit = audit_answer("增材制造技术已经非常成熟并广泛应用于航空航天领域。", REGISTRY)
        assert audit.total_sentences == 1
        assert audit.orphan_sentences == 1
        assert audit.claims[0].status == "orphan"

    def test_transition_sentences_are_exempt(self):
        """过渡句不该算成「无来源」，否则整篇都是红字。"""
        text = "结论如下。\n如下表所示。\n研究方法分为三步。"
        audit = audit_answer(text, REGISTRY)
        # 「研究方法分为三步」有实质内容 → 算论断；前两句过短 → 豁免
        assert audit.orphan_sentences == 1

    def test_short_sentences_are_exempt(self):
        audit = audit_answer("如下。", REGISTRY)
        assert audit.total_sentences == 0

    def test_questions_are_exempt(self):
        """疑问句不是事实陈述，不需要引用。"""
        audit = audit_answer("那么孔隙缺陷是如何形成的呢？", REGISTRY)
        assert audit.total_sentences == 0

    def test_exemption_prefixes(self):
        text = "说明：本条为模型推演，需人工核实。"
        audit = audit_answer(text, REGISTRY)
        assert audit.total_sentences == 0


class TestUnsupportedClaims:
    """有引用，但内容与被引片段对不上。"""

    def test_citation_not_supporting_content(self):
        """引了 K2（声发射监测），却在说 AlSi10Mg 的孔隙 —— 引错了。"""
        text = "AlSi10Mg 的孔隙率在 1200 mm/s 以上急剧上升，微观组织明显恶化。[K2]"
        audit = audit_answer(text, REGISTRY)
        assert audit.unsupported_sentences == 1
        assert audit.claims[0].status == "unsupported"
        assert audit.claims[0].support_ratio is not None
        assert audit.claims[0].support_ratio < 0.5

    def test_citation_supporting_content(self):
        """引用与内容一致 → supported。"""
        text = "激光粉末床熔融成形件的残余应力随扫描速度提高而降低。[K1]"
        audit = audit_answer(text, REGISTRY)
        assert audit.claims[0].status == "supported"
        assert audit.claims[0].support_ratio is not None
        assert audit.claims[0].support_ratio >= 0.5

    def test_unknown_key_marks_unsupported_and_records_it(self):
        """[K99] 不存在于 registry —— 等同于没引用，但要能区分原因。"""
        audit = audit_answer("这个方法在工业界已经大规模落地并产生显著效益。[K99]", REGISTRY)
        assert audit.claims[0].status == "unsupported"
        assert audit.invalid_keys == ["K99"]

    def test_lowercase_key_is_recognized(self):
        """模型偶尔输出小写 [k1]，不能因为大小写就判成无效。"""
        audit = audit_answer("残余应力随扫描速度提高而降低。[k1]", REGISTRY)
        assert audit.claims[0].status == "supported"
        assert audit.invalid_keys == []


class TestAggregate:
    def test_traceable_rate_counts_only_claims(self):
        text = (
            "残余应力随扫描速度提高而降低。[K1] "
            "增材制造已经彻底取代传统铸造工艺。 "
            "缺陷监测依赖声发射与高速摄像。[K2]"
        )
        audit = audit_answer(text, REGISTRY)
        assert audit.total_sentences == 3
        assert audit.cited_sentences == 2
        assert audit.orphan_sentences == 1
        # 3 句里 2 句有来源 → 0.6667
        assert audit.traceable_rate == round(2 / 3, 4)

    def test_empty_text_is_safe(self):
        audit = audit_answer("", REGISTRY)
        assert audit.total_sentences == 0
        assert audit.traceable_rate is None

    def test_no_registry_means_all_cited_are_unsupported(self):
        """检索没命中任何片段时，带引用的句子全部不可溯源。"""
        audit = audit_answer("残余应力随扫描速度提高而降低。[K1]", {})
        assert audit.unsupported_sentences == 1
        assert audit.invalid_keys == ["K1"]

    def test_as_dict_only_returns_problems(self):
        """回传只带有问题的句子 —— 整篇答案不必再传一份给前端。"""
        text = "残余应力随扫描速度提高而降低。[K1] 增材制造已彻底取代传统铸造。"
        payload = audit_answer(text, REGISTRY).as_dict()
        assert payload["orphan_sentences"] == 1
        assert len(payload["problems"]) == 1
        assert payload["problems"][0]["status"] == "orphan"
        # 正常句不出现在 problems 里
        assert all("[K1]" not in item["sentence"] for item in payload["problems"])

    def test_threshold_is_configurable(self):
        """阈值可调：严格模式下原本通过的句子会变成 unsupported。"""
        text = "激光粉末床熔融残余应力随扫描速度降低。[K1]"
        loose = audit_answer(text, REGISTRY, threshold=0.1)
        strict = audit_answer(text, REGISTRY, threshold=0.99)
        assert loose.claims[0].status == "supported"
        assert strict.claims[0].status == "unsupported"
