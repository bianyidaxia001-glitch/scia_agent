"""通用本体（B9-3）：任何学科都能用的最小结构。

## 为什么必须「固定 6 个类型」

这是 B9 最容易被做错的地方。直觉上「让模型按文献自己归纳类型」更贴合内容，
但那样会毁掉图谱：

    200 篇文献 → 200 套类型名（「政策工具」「政策措施」「调控手段」各算一类）
    → 图谱按类型聚合时聚不起来 → 图上全是孤立点

所以**类型集必须是常量**。代价是抽象度高（「企业」和「肺癌患者」都叫「研究对象」），
收益是任何学科都能聚合出结构。专用本体（B9-14）再把这个粗集细化。

## 6 个类型是怎么定的

按**实证研究论文的通用骨架**倒推 —— 任何学科的一篇论文都在说：

    我研究【什么对象】，用了【什么方法】，基于【什么数据】，
    测了【什么指标】，发现【什么结论】，受【什么因素】影响。

六个空正好六个类型。少于 6 个抽不出结构（3 个只能得到「概念→概念」）；
多于 6 个模型会乱选（实测经验：类型越多，边界越模糊，同一实体被归到不同类的比例越高）。

## 5 个谓词怎么定的

谓词只连**语义明确的方向**，不做任意两两共现 —— 后者正是改造前关系抽取的弱点
（`graph.py` 的同句共现会连出一堆假关系）。每个谓词都限定了源类型与目标类型，
不符合的关系由调用方丢弃。
"""

from __future__ import annotations

from app.services.domain.ontology_registry import (
    EntityTypeSpec,
    OntologySpec,
    PredicateSpec,
)

# ---------------------------------------------------------------- 6 个类型

ENTITY_RESEARCH_OBJECT = "research_object"
ENTITY_METHOD = "method"
ENTITY_DATA = "data"
ENTITY_FINDING = "finding"
ENTITY_METRIC = "metric"
ENTITY_FACTOR = "factor"

ENTITY_TYPES: tuple[EntityTypeSpec, ...] = (
    EntityTypeSpec(
        id=ENTITY_RESEARCH_OBJECT,
        label="研究对象",
        description=(
            "论文研究的具体对象或主体。可以是物质（铝合金、土壤样本）、"
            "生物体（非小细胞肺癌患者、小鼠）、组织（上市公司、制造业企业）、"
            "系统或模型（YOLOv8、SIR 模型）、区域（长三角城市群）等。"
            "**不算**：研究方法、测量指标、结论。"
        ),
    ),
    EntityTypeSpec(
        id=ENTITY_METHOD,
        label="方法",
        description=(
            "研究采用的方法、技术、算法或实验设计。包括实验方法"
            "（激光选区熔化、随机对照试验、四点弯曲试验）、"
            "分析方法（双重差分、有限元分析、分子动力学模拟）、"
            "算法模型（注意力机制、Transformer、YOLO）。"
            "**不算**：研究要解决的科学问题、测出来的指标。"
        ),
    ),
    EntityTypeSpec(
        id=ENTITY_DATA,
        label="数据",
        description=(
            "研究依据的数据来源或样本。包括数据集（VisDrone、ImageNet）、"
            "样本集（860 名八年级学生、214 例患者、3847 个企业年度观测）、"
            "语料（某省 12 所初中）。"
            "**不算**：方法、指标名称。"
        ),
    ),
    EntityTypeSpec(
        id=ENTITY_FINDING,
        label="结论",
        description=(
            "论文得到的具体结论或发现。必须是**有方向的判断**，"
            "如「实验组后测成绩显著高于对照组」「激光功率 250 W 时致密度最高」"
            "「政策显著提升企业创新产出」。"
            "**不算**：模糊表述（「进行了研究」「具有重要意义」）、单纯的数值。"
        ),
    ),
    EntityTypeSpec(
        id=ENTITY_METRIC,
        label="指标",
        description=(
            "用来衡量结果的量化指标。包括性能指标（mAP、FPS、抗拉强度、致密度）、"
            "临床终点（无进展生存期、客观缓解率）、"
            "经济变量（企业绩效、创新产出、投融资期限错配）、"
            "教育测量（学业成绩、学习动机）。"
            "**不算**：具体数值（「3.2 个百分点」是指标的值，不是指标本身）、方法名。"
        ),
    ),
    EntityTypeSpec(
        id=ENTITY_FACTOR,
        label="影响因素",
        description=(
            "研究中被考察的自变量、调节变量或外部条件。包括材料参数"
            "（激光功率、扫描速度）、临床变量（用药方案、病理分期）、"
            "制度变量（产权性质、政策实施）、个体变量（家庭背景、学习动机）。"
            "**不算**：研究对象的固有属性、结论。"
        ),
    ),
)

# ---------------------------------------------------------------- 5 个谓词

PRED_USES = "uses"
PRED_PRODUCES = "produces"
PRED_SUPPORTS = "supports"
PRED_MEASURES = "measures"
PRED_AFFECTS = "affects"

PREDICATES: tuple[PredicateSpec, ...] = (
    PredicateSpec(
        id=PRED_USES,
        label="使用",
        subject_types=(ENTITY_RESEARCH_OBJECT, ENTITY_METHOD),
        object_types=(ENTITY_METHOD,),
        description="研究对象或上层方法使用了某个方法/技术/算法。",
    ),
    PredicateSpec(
        id=PRED_PRODUCES,
        label="产生",
        subject_types=(ENTITY_METHOD,),
        object_types=(ENTITY_FINDING, ENTITY_DATA),
        description="方法产生了某个结论或数据集。",
    ),
    PredicateSpec(
        id=PRED_SUPPORTS,
        label="支持",
        subject_types=(ENTITY_DATA, ENTITY_FINDING, ENTITY_METRIC),
        object_types=(ENTITY_FINDING,),
        description="数据或已有结论支持某个结论（证据关系）。",
    ),
    PredicateSpec(
        id=PRED_MEASURES,
        label="测量",
        subject_types=(ENTITY_METHOD, ENTITY_DATA, ENTITY_RESEARCH_OBJECT),
        object_types=(ENTITY_METRIC,),
        description="方法、数据或对象被用来测量某个指标。",
    ),
    PredicateSpec(
        id=PRED_AFFECTS,
        label="影响",
        subject_types=(ENTITY_FACTOR, ENTITY_METHOD),
        object_types=(ENTITY_METRIC, ENTITY_FINDING, ENTITY_RESEARCH_OBJECT),
        description="影响因素（或方法）对指标/结论/对象产生了影响。方向由原文决定。",
    ),
)

GENERIC_ONTOLOGY = OntologySpec(
    id="generic",
    name="通用",
    extractor_kind="llm",
    entity_types=ENTITY_TYPES,
    predicates=PREDICATES,
    subject_tags=(),          # 空 = 兜底（见 ontology_registry 的取舍③）
    term_count=0,             # 无词典，纯 LLM
    lexicon_extract=None,
    notes=(
        "任何学科都能用的最小结构，靠 LLM 抽取。"
        "抽象度高是刻意的代价：类型固定才能跨文献聚合。"
        "专用本体（B9-14）把这个粗集细化成学科特有的类型。"
    ),
)

#: 给 LLM 提示词用的类型清单（中英对照）。顺序与 ENTITY_TYPES 一致。
TYPE_LINES: tuple[str, ...] = tuple(
    f"- {e.id}（{e.label}）：{e.description}" for e in ENTITY_TYPES
)

#: 给 LLM 提示词用的谓词清单。
PREDICATE_LINES: tuple[str, ...] = tuple(
    f"- {p.id}（{p.label}）：{p.description}"
    f"  [源类型 {', '.join(p.subject_types)} → 目标类型 {', '.join(p.object_types)}]"
    for p in PREDICATES
)
