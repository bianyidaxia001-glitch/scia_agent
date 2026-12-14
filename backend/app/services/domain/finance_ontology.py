"""金融经济领域本体（FR5.1 的第二个受控词表）。

## 为什么要单独一套

原有 `ontology.py` 建在**材料学**本体上（工艺参数 / 缺陷 / 材料 / 性能 / 工艺）。
2026-11-15 实测：同一套抽取器跑 5 篇金融文献，**五类实体全部为 0**——
「激光功率」「球化」「孔隙」这些词在金融文本里根本不存在。

而演示语料已经切成金融为主（106/197 篇）。如果图谱只认材料，
切到金融方向时图谱页是空的，与「已通过验收的图谱」自相矛盾。

## 与材料本体的关系

**并行，不替代**：
- 材料文献走原 `ontology.py` 路径，**一行不改**（需求方已认可其效果，不能动）
- 金融文献走本模块
- 分流依据是文献的 `tags_text` 里有没有 `金融经济`

## 结构：制度 → 市场 → 主体 → 结果，机制与理论做解释层

金融实证研究的基本范式是「某个外生制度冲击，通过某个机制，影响某个企业结果」。
所以实体类型按这个链条设计，关系谓词也照着它来：

```
policy ──affects──→ outcome          （政策影响结果，论文的核心结论）
   │                    ↑
   ├──through──→ mechanism ──────────┘（机制是中介/调节）
   ├──applies_to──→ subject
   └──evaluated_by──→ method          （用什么方法识别因果）

theory ──explains──→ mechanism        （理论解释机制）
subject ──in_market──→ market         （主体参与哪个市场）
```

## 词表来源

不是凭空编的：106 篇金融文献里 32 篇中文标题全部人工读过，
英文部分读了 Crossref 摘要。词表覆盖其中反复出现的制度名与结果变量。
覆盖不到的表达会漏抽——这是受控词表方案的固有代价，如实记录、不假装全能。
"""

from __future__ import annotations

from dataclasses import dataclass

from .ontology import Term, alias_regex

# ---------------------------------------------------------------- 实体类型

# 新增类型（不复用材料的 material/process/parameter，避免语义污染）
ENTITY_POLICY = "policy"
ENTITY_MARKET = "market"
ENTITY_SUBJECT = "subject"
ENTITY_OUTCOME = "outcome"
ENTITY_MECHANISM = "mechanism"
ENTITY_THEORY = "theory"
ENTITY_METHOD = "method"

ENTITY_TYPE_LABELS = {
    ENTITY_POLICY: "制度/政策",
    ENTITY_MARKET: "市场",
    ENTITY_SUBJECT: "主体",
    ENTITY_OUTCOME: "结果变量",
    ENTITY_MECHANISM: "机制",
    ENTITY_THEORY: "理论",
    ENTITY_METHOD: "方法",
}

# ---------------------------------------------------------------- 关系谓词

PRED_AFFECTS = "affects"          # 政策/市场 → 结果
PRED_THROUGH = "through"          # 政策 → 机制
PRED_APPLIES_TO = "applies_to"    # 政策 → 主体
PRED_EXPLAINS = "explains"        # 理论 → 机制
PRED_EVALUATED_BY = "evaluated_by"  # 政策 → 方法
PRED_IN_MARKET = "in_market"      # 主体 → 市场

PREDICATE_LABELS = {
    PRED_AFFECTS: "影响",
    PRED_THROUGH: "通过机制",
    PRED_APPLIES_TO: "作用于",
    PRED_EXPLAINS: "解释",
    PRED_EVALUATED_BY: "识别方法",
    PRED_IN_MARKET: "参与市场",
}


@dataclass(frozen=True, slots=True)
class FinanceTerm(Term):
    """金融本体条目：规范名 + 中英别名 + 类别。"""

    category: str = ""


# ---------------------------------------------------------------- 制度 / 政策

POLICIES: tuple[FinanceTerm, ...] = (
    FinanceTerm(
        "票据市场统一",
        ("上海票据交易所成立", "上海票据交易所", "票据数字化", "统一票据市场",
         "全国统一票据市场建设", "打破票据市场分割", "票据市场一体化",
         "bill market integration", "shanghai commercial paper exchange"),
        "以票交所成立为标志的票据市场一体化改革",
        category="市场一体化",
    ),
    FinanceTerm(
        "全国统一大市场建设",
        ("统一大市场建设", "全国统一大市场", "统一大市场", "国内市场一体化",
         "national unified market", "domestic market integration"),
        "2022 年起推进的全国统一大市场战略",
        category="市场一体化",
    ),
    FinanceTerm(
        "债券市场统一",
        ("打破债券市场分割", "债券市场一体化", "bond market integration"),
        "债券市场分割的破除",
        category="市场一体化",
    ),
    FinanceTerm(
        "资本市场开放",
        ("沪港通", "深港通", "债券通", "资本市场对外开放", "股票市场开放",
         "shareholding reform", "capital market liberalization",
         "stock market liberalization", "shanghai-hong kong stock connect"),
        "以互联互通机制为代表的资本市场开放",
        category="对外开放",
    ),
    FinanceTerm(
        "卖空机制",
        ("融资融券", "融券", "卖空管制放松", "short selling", "securities lending"),
        "卖空交易制度的引入与放松",
        category="交易制度",
    ),
    FinanceTerm(
        "司法体制改革",
        ("司法独立性", "法院人财物省级统管", "地方法院统管", "司法独立",
         "judicial reform", "judicial independence", "judicial system reform"),
        "法院人财物省级统管等司法改革",
        category="制度环境",
    ),
    FinanceTerm(
        "绿色信贷政策",
        ("绿色金融政策", "绿色信贷", "green credit policy", "green finance policy"),
        "以信贷为抓手的绿色金融政策",
        category="产业政策",
    ),
    FinanceTerm(
        "重点产业政策",
        ("产业政策", "选择性产业政策", "industrial policy",
         "industrial policies", "targeted industrial policy"),
        "政府对重点产业的扶持政策",
        category="产业政策",
    ),
    FinanceTerm(
        "金融监管",
        ("金融监管改革", "监管距离", "监管强度", "准入管制", "监管处罚",
         "financial regulation", "financial regulations",
         "financial market regulation", "financial market regulations",
         "regulatory reform", "supervision", "regulatory distance"),
        "金融监管制度与执行强度",
        category="监管",
    ),
    FinanceTerm(
        "利率市场化",
        ("利率市场化改革", "lpr 改革", "interest rate liberalization",
         "interest rate marketization"),
        "存贷款利率的市场化定价改革",
        category="金融改革",
    ),
    FinanceTerm(
        "资管新规",
        ("资产管理新规", "理财新规", "asset management regulation"),
        "规范资管业务的监管规则",
        category="监管",
    ),
    FinanceTerm(
        "政务服务一体化",
        ("政务一体化", "一网通办", "e-government integration",
         "government service integration"),
        "跨区域政务服务整合",
        category="制度环境",
    ),
    FinanceTerm(
        "数字化转型政策",
        ("数字化转型", "数字经济政策", "digital transformation",
         "digitalization", "digital finance"),
        "推动企业或金融体系数字化的政策与技术变迁",
        category="技术变迁",
    ),
)

# ---------------------------------------------------------------- 市场

MARKETS: tuple[FinanceTerm, ...] = (
    FinanceTerm("票据市场", ("商业汇票市场", "bill market", "commercial paper market",
                          "commercial bill market"), "票据（商业汇票）交易市场", category="货币市场"),
    FinanceTerm("债券市场", ("bond market", "corporate bond market", "credit bond market"),
                "债券发行与交易市场", category="资本市场"),
    FinanceTerm("信贷市场", ("银行信贷市场", "credit market", "loan market", "bank lending"),
                "银行信贷投放市场", category="间接融资"),
    FinanceTerm("股票市场", ("资本市场", "a 股市场", "stock market", "equity market",
                          "capital market"), "股票发行与交易市场", category="资本市场"),
    FinanceTerm("货币市场", ("同业拆借市场", "money market", "interbank market"),
                "短期资金融通市场", category="货币市场"),
    FinanceTerm("外汇市场", ("foreign exchange market", "forex market"),
                "外汇交易市场", category="国际市场"),
    FinanceTerm("供应链", ("供应链上下游", "supply chain"), "企业所处供应链网络", category="产业组织"),
)

# ---------------------------------------------------------------- 主体

SUBJECTS: tuple[FinanceTerm, ...] = (
    FinanceTerm("上市公司", ("a 股上市公司", "listed firms",
                          "listed companies", "public firms"), "公开上市交易的企业", category="企业"),
    FinanceTerm("企业", ("公司", "firms", "corporations", "enterprises"), "一般企业主体", category="企业"),
    FinanceTerm("商业银行", ("银行", "commercial banks", "banks"), "商业银行", category="金融机构"),
    FinanceTerm("机构投资者", ("投资者", "institutional investors", "investors",
                          "asset managers", "asset manager"),
                "参与市场的投资主体", category="金融机构"),
    FinanceTerm("监管机构", ("监管部门", "regulators", "supervisors"), "负责监管的政府机构", category="政府"),
    FinanceTerm("中小企业", ("小微企业", "smes", "small and medium enterprises"),
                "规模较小的企业", category="企业"),
    FinanceTerm("国有企业", ("国企", "state-owned enterprises", "soes"),
                "国有控股企业", category="企业"),
    FinanceTerm("民营企业", ("民企", "private enterprises", "privately owned firms"),
                "民营控股企业", category="企业"),
    FinanceTerm("制造业企业", ("制造企业", "manufacturing firms", "manufacturing enterprises"),
                "制造业企业", category="企业"),
    FinanceTerm("出口企业", ("出口商", "exporters", "exporting firms"), "从事出口的企业", category="企业"),
    FinanceTerm("控股股东", ("大股东", "controlling shareholders", "large shareholders"),
                "持股比例足以控制公司的股东", category="治理"),
    FinanceTerm("分析师", ("证券分析师", "analysts", "financial analysts"),
                "卖方研究分析师", category="中介机构"),
)

# ---------------------------------------------------------------- 结果变量（被解释变量）

OUTCOMES: tuple[FinanceTerm, ...] = (
    FinanceTerm("企业违规", ("公司违规", "上市公司违规", "违规行为", "财务舞弊", "财务造假",
                          "corporate fraud", "corporate misconduct", "fraud",
                          "financial fraud", "misconduct"), "企业违反法规或披露造假", category="合规"),
    FinanceTerm("信息披露质量", ("信息透明度", "披露质量", "information disclosure quality",
                            "disclosure quality", "information transparency",
                            "transparency"), "企业信息披露的充分与真实程度", category="信息"),
    FinanceTerm("融资约束", ("融资难", "financing constraints", "financial constraints"),
                "企业外部融资受限程度", category="融资"),
    FinanceTerm("投融资期限错配", ("期限错配", "短贷长投", "maturity mismatch",
                            "investment maturity mismatch"), "融资期限与投资期限不匹配", category="融资"),
    FinanceTerm("创新产出", ("技术创新产出", "企业创新", "创新持续性", "创新水平",
                          "innovation output", "innovation", "r&d output",
                          "technological innovation"), "企业创新成果", category="创新"),
    FinanceTerm("出口产品质量", ("产品质量升级", "export quality", "product quality"),
                "出口产品的质量水平", category="贸易"),
    FinanceTerm("供应链韧性", ("供应链稳定", "supply chain resilience", "supply chain stability"),
                "供应链抗冲击与恢复能力", category="贸易"),
    FinanceTerm("现金股利分配", ("股利分配", "现金分红", "dividend payout", "cash dividends"),
                "企业现金股利政策", category="财务政策"),
    FinanceTerm("投资效率", ("企业投资效率", "investment efficiency", "investment distortion"),
                "投资是否偏离最优水平", category="效率"),
    FinanceTerm("信贷资金使用效率", ("资金使用效率", "信贷效率", "credit allocation efficiency"),
                "信贷资金配置与使用效率", category="效率"),
    FinanceTerm("股价同步性", ("股价特质信息", "stock price synchronicity", "price synchronicity"),
                "个股与市场同涨同跌的程度", category="市场表现"),
    FinanceTerm("企业社会责任", ("社会责任", "esg", "esg 评级", "corporate social responsibility",
                            "csr", "esg rating", "esg performance"),
                "企业社会责任与 ESG 表现", category="可持续"),
    FinanceTerm("费用粘性", ("成本粘性", "cost stickiness", "expense stickiness"),
                "成本随业务量变动的不对称性", category="成本"),
    FinanceTerm("就业", ("稳就业", "劳动雇佣", "employment", "labor demand", "hiring"),
                "企业或地区就业水平", category="社会"),
    FinanceTerm("高质量发展", ("企业高质量发展", "high-quality development"),
                "企业全要素生产率与可持续增长", category="发展"),
    FinanceTerm("收入分配", ("劳动收入份额", "income distribution", "labor income share"),
                "企业或地区收入分配格局", category="社会"),
    FinanceTerm("资本流动", ("资本配置", "capital flow", "capital allocation", "cross-region investment"),
                "资本跨地区或跨部门流动", category="要素"),
    FinanceTerm("制造业集聚", ("产业集聚", "agglomeration", "industrial agglomeration"),
                "制造业的空间集聚程度", category="产业组织"),
    FinanceTerm("企业绩效", ("经营绩效", "firm performance", "profitability", "roe"),
                "企业盈利与经营表现", category="财务"),
    FinanceTerm("股价崩盘风险", ("崩盘风险", "stock price crash risk", "crash risk"),
                "股价大幅下跌的风险", category="市场表现"),
    FinanceTerm("风险承担", ("银行风险承担", "risk taking", "risk-taking"),
                "主体主动承担风险的倾向", category="风险"),
)

# ---------------------------------------------------------------- 机制（中介 / 调节）

MECHANISMS: tuple[FinanceTerm, ...] = (
    FinanceTerm("信息不对称", ("信息不对称程度", "information asymmetry"),
                "交易双方信息掌握不均", category="信息"),
    FinanceTerm("代理成本", ("委托代理问题", "agency cost", "agency costs", "agency problem",
                          "principal-agent"), "所有者与经营者目标不一致的成本", category="治理"),
    FinanceTerm("监督效应", ("外部监督", "监督作用", "monitoring effect", "monitoring role",
                          "external monitoring"), "外部主体对企业的约束作用", category="治理"),
    FinanceTerm("资源配置效率", ("资源错配", "资本配置效率", "resource allocation efficiency",
                            "capital allocation efficiency", "misallocation"),
                "资源流向高生产率部门的程度", category="效率"),
    FinanceTerm("信贷配给", ("信贷歧视", "credit rationing", "credit discrimination"),
                "银行在同等条件下区别放贷", category="融资"),
    FinanceTerm("融资能力", ("融资效率", "financing capacity", "financing efficiency"),
                "企业获取外部资金的能力", category="融资"),
    FinanceTerm("信息效应", ("信息渠道", "information effect", "information channel"),
                "通过信息环境起作用的路径", category="信息"),
    FinanceTerm("资源效应", ("资源渠道", "resource effect", "resource channel"),
                "通过资源获取起作用的路径", category="资源"),
    FinanceTerm("中介效应", ("中介作用", "mediation effect", "mediating effect"),
                "X 通过 M 影响 Y 的统计结构", category="方法"),
    FinanceTerm("调节效应", ("调节作用", "moderating effect", "moderation effect"),
                "第三个变量改变 X→Y 强度", category="方法"),
    FinanceTerm("交易成本", ("transaction cost", "transaction costs"),
                "搜寻、谈判与履约成本", category="制度"),
    FinanceTerm("风险传染", ("传染效应", "risk contagion", "contagion"),
                "风险在机构间的扩散", category="风险"),
)

# ---------------------------------------------------------------- 理论

THEORIES: tuple[FinanceTerm, ...] = (
    FinanceTerm("委托代理理论", ("代理理论", "agency theory", "principal-agent theory"),
                "分析所有者与代理人利益冲突的理论", category="公司治理"),
    FinanceTerm("信息不对称理论", ("asymmetric information theory", "information asymmetry theory"),
                "分析信息分布不均后果的理论", category="信息经济学"),
    FinanceTerm("交易成本理论", ("transaction cost theory", "transaction cost economics"),
                "以交易成本解释制度安排的理论", category="新制度经济学"),
    FinanceTerm("优序融资理论", ("啄食顺序理论", "pecking order theory"),
                "企业融资偏好的顺序假说", category="公司金融"),
    FinanceTerm("信号理论", ("signaling theory", "signalling theory"),
                "以可观察信号传递私有信息的理论", category="信息经济学"),
    FinanceTerm("制度经济学", ("新制度经济学", "institutional economics",
                          "new institutional economics"), "以制度解释经济绩效的理论", category="制度"),
    FinanceTerm("有效市场假说", ("efficient market hypothesis", "emh"),
                "价格充分反映信息的假说", category="市场微观结构"),
)

# ---------------------------------------------------------------- 方法（识别策略）

METHODS: tuple[FinanceTerm, ...] = (
    FinanceTerm("双重差分", ("did", "difference-in-differences", "双重差分法",
                          "difference in differences", "dd"), "处理组与对照组的前后比较", category="因果识别"),
    FinanceTerm("准自然实验", ("自然实验", "quasi-natural experiment", "natural experiment"),
                "利用外生冲击构造的类实验", category="因果识别"),
    FinanceTerm("工具变量", ("iv", "instrumental variable", "instrumental variables"),
                "用外生变量处理内生性", category="因果识别"),
    FinanceTerm("倾向得分匹配", ("psm", "propensity score matching"), "按倾向得分匹配样本", category="因果识别"),
    FinanceTerm("断点回归", ("rdd", "regression discontinuity"),
                "利用临界值识别因果效应", category="因果识别"),
    FinanceTerm("事件研究", ("event study", "事件研究法"), "以事件窗口考察市场反应", category="因果识别"),
    FinanceTerm("固定效应模型", ("双向固定效应", "fixed effects", "two-way fixed effects"),
                "控制个体与时间不可观测异质性", category="计量模型"),
)


# ---------------------------------------------------------------- 索引与匹配

def _index(specs: tuple[FinanceTerm, ...]) -> dict[str, FinanceTerm]:
    """别名（小写）→ 条目；同名冲突保留先出现者。"""
    table: dict[str, FinanceTerm] = {}
    for spec in specs:
        for term in spec.all_terms():
            table.setdefault(term.strip().lower(), spec)
    return table


POLICY_INDEX = _index(POLICIES)
MARKET_INDEX = _index(MARKETS)
SUBJECT_INDEX = _index(SUBJECTS)
OUTCOME_INDEX = _index(OUTCOMES)
MECHANISM_INDEX = _index(MECHANISMS)
THEORY_INDEX = _index(THEORIES)
METHOD_INDEX = _index(METHODS)

#: 类型 → （索引, 正则）。顺序即抽取顺序，也决定同类型内部的最长匹配优先级。
FINANCE_PATTERNS: dict[str, tuple[dict[str, FinanceTerm], "object"]] = {
    ENTITY_POLICY: (POLICY_INDEX, alias_regex(sorted(POLICY_INDEX, key=len, reverse=True))),
    ENTITY_MARKET: (MARKET_INDEX, alias_regex(sorted(MARKET_INDEX, key=len, reverse=True))),
    ENTITY_SUBJECT: (SUBJECT_INDEX, alias_regex(sorted(SUBJECT_INDEX, key=len, reverse=True))),
    ENTITY_OUTCOME: (OUTCOME_INDEX, alias_regex(sorted(OUTCOME_INDEX, key=len, reverse=True))),
    ENTITY_MECHANISM: (MECHANISM_INDEX, alias_regex(sorted(MECHANISM_INDEX, key=len, reverse=True))),
    ENTITY_THEORY: (THEORY_INDEX, alias_regex(sorted(THEORY_INDEX, key=len, reverse=True))),
    ENTITY_METHOD: (METHOD_INDEX, alias_regex(sorted(METHOD_INDEX, key=len, reverse=True))),
}

FINANCE_ONTOLOGY_STATS = {
    ENTITY_POLICY: len(POLICIES),
    ENTITY_MARKET: len(MARKETS),
    ENTITY_SUBJECT: len(SUBJECTS),
    ENTITY_OUTCOME: len(OUTCOMES),
    ENTITY_MECHANISM: len(MECHANISMS),
    ENTITY_THEORY: len(THEORIES),
    ENTITY_METHOD: len(METHODS),
}


def ontology_overview() -> dict[str, list[dict[str, object]]]:
    """金融本体总览（供接口展示词表范围）。"""

    def dump(specs: tuple[FinanceTerm, ...]) -> list[dict[str, object]]:
        return [
            {
                "canonical": item.canonical,
                "aliases": list(item.aliases),
                "note": item.note,
                "category": item.category,
            }
            for item in specs
        ]

    return {
        "policies": dump(POLICIES),
        "markets": dump(MARKETS),
        "subjects": dump(SUBJECTS),
        "outcomes": dump(OUTCOMES),
        "mechanisms": dump(MECHANISMS),
        "theories": dump(THEORIES),
        "methods": dump(METHODS),
    }
