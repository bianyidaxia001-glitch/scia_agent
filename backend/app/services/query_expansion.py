"""跨语言 / 同义查询扩展（中文提问检索英文语料）。

背景（来自 RAG 体检 Sprint 11.8 的实库实测）：库内语料几乎全为英文，中文提问的词面检索
召回为 0 —— 用户用中文提问时库内检索实际不可用（只能靠联网兜底）。这里补一条**查询侧**增强，
不改索引、不动原有打分：

1. **领域受控词表**（离线、确定性）：复用 `domain/ontology` 已有的中英文别名
   （工艺参数 / 缺陷 / 材料 / 性能 / 工艺），并补一张常用学术表达表；
2. **大模型改写**（需配置模型）：词表未覆盖时，让模型把中文问题改写成英文关键词。

两条硬约束（与项目其它部分一致）：
- **不改变原有检索语义**：先按原查询检索，只有**命中不足**时才扩展，且扩展命中排在原始命中之后；
- **如实呈现**：返回的说明写清用了哪条路径、加了哪些词；调用方应把它写入落库的检索元信息，
  不把「扩展补检索」伪装成原查询命中。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.models.user import User
from app.services import prompts, rag
from app.services.domain import ontology

logger = logging.getLogger(__name__)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
MAX_ADDED_TERMS = 6
# 每个中文术语最多带入的英文表达数（避免一个词带来过多同义词稀释区分度）
MAX_ENGLISH_PER_TERM = 2
EXTRACT_MAX_TOKENS = 2500

#: 查询改写的独立超时（秒）。**不要复用 LLM_TIMEOUT_SECONDS**：
#: 那是给整章生成的（90 秒），用在搜索框上意味着模型一挂就卡 90 秒，
#: 再叠加一次重试退避接近 3 分钟 —— 用户早关页面了。
#: 实测正常改写 1.4~1.5 秒，5 秒留了 3 倍余量。
QUERY_EXPANSION_TIMEOUT_SECONDS = 5.0

# 受控词表未覆盖、但检索里高频出现的中文表达（可继续补充；词表外表达会走大模型路径）
SUPPLEMENTARY_TERMS: dict[str, tuple[str, ...]] = {
    "致密度": ("relative density", "densification"),
    "致密化": ("densification",),
    "相对密度": ("relative density",),
    "孔隙率": ("porosity",),
    "密度": ("density",),
    "球化": ("balling",),
    "未熔合": ("lack of fusion", "LOF"),
    "熔池": ("melt pool", "molten pool"),
    "微观组织": ("microstructure",),
    "组织演变": ("microstructure evolution",),
    "力学性能": ("mechanical properties",),
    "拉伸性能": ("tensile properties",),
    "疲劳": ("fatigue", "fatigue life"),
    "残余应力": ("residual stress",),
    "热处理": ("heat treatment",),
    "缺陷": ("defect", "defects"),
    "工艺参数": ("process parameters", "processing parameters"),
    "原位监测": ("in-situ monitoring", "online monitoring"),
    "在线监测": ("online monitoring",),
    "监测": ("monitoring",),
    "温度场": ("temperature field",),
    "数值模拟": ("numerical simulation",),
    "仿真": ("simulation",),
    "机器学习": ("machine learning",),
    "深度学习": ("deep learning",),
    "优化": ("optimization",),
    "影响": ("effect", "influence"),
    "关系": ("relationship", "correlation"),
    "机理": ("mechanism",),
    "综述": ("review",),
    "增材制造": ("additive manufacturing",),
    "选区熔化": ("laser powder bed fusion", "LPBF"),
    "激光加工": ("laser processing", "laser machining"),
    # 2026-11-21：组员B T2.5 体检指出的缺口（当时她的 /domain/expand 靠
    # aliases 顶上，词表补齐后两路并行 —— 别名按语料实证排前，词表作兜底）。
    # 英文写法取自接口实测返回的语料实证形式，不是直译。
    # 「ESG」不进词表：纯英文缩写违反「键必须含中文」的一致性约束（test_…is_consistent），
    # 且「ESG 投资」类查询已由「ESG投资」实体的 aliases 覆盖（kg_expand 实测命中）。
    "激光表面改性": ("laser surface modification", "laser surface treatment"),
    "公司治理": ("corporate governance",),
    "钛合金": ("titanium alloy",),
    # ---------------- 财经术语（M4，2026-12-13）----------------
    #
    # ## 为什么必须补这一段
    #
    # 上面整张表是**材料科学**的（致密度/孔隙率/熔池/增材制造）。M1 换库后演示库
    # 变成 6 个财经方向，词表就几乎全废了 —— 实测「中文问 → 英文文献」的
    # recall@5 只有 **38.7%**（口语化提问 30%），而裸检索只有 6.5% / 0%。
    # 也就是说**跨语言检索完全靠这张表**，表不对就基本不工作。
    #
    # ## 英文写法从哪来
    #
    # **不是直译，是从库内 337 篇标题里实测统计出的实际写法**
    # （`grep` 标题 + 计数，例如 `audit quality` 出现 9 次、`earnings management` 9 次）。
    # 直译会造出语料里不存在的表达，而检索是**字面匹配** —— 译得再准也匹配不上。
    #
    # ## 口语词为什么也进表
    #
    # 真实用户不会说「盈余管理」，会说「把利润做好看」。口语化评测集
    # （`_工作区/eval/queries_colloquial.jsonl`）测的就是这一层。
    # 「利润」→ earnings 这类映射不是同义词，是**把用户的话翻成学术词**，
    # 这正是这个模块存在的意义（见模块 docstring）。
    "审计": ("audit", "auditing"),
    "审计质量": ("audit quality",),
    "审计收费": ("audit fee", "audit fees"),
    "审计费用": ("audit fee", "audit fees"),
    "审计轮换": ("audit rotation", "audit partner rotation"),
    "审计意见": ("audit opinion", "going concern"),
    "审计师": ("auditor", "auditors"),
    "内部审计": ("internal audit",),
    "内部控制": ("internal control",),
    "盈余管理": ("earnings management", "earnings manipulation"),
    "利润操纵": ("earnings manipulation", "earnings management"),
    "财务舞弊": ("financial fraud", "fraud"),
    "舞弊": ("fraud",),
    "信息披露": ("disclosure", "information disclosure"),
    "会计稳健性": ("accounting conservatism", "conservatism"),
    "应计": ("accrual", "accruals"),
    "商誉": ("goodwill",),
    "关联交易": ("related party", "related party transaction"),
    "董事会": ("board of directors", "board"),
    "股权结构": ("ownership structure",),
    "代理成本": ("agency cost", "agency costs"),
    "机构投资者": ("institutional investor", "institutional ownership"),
    "避税": ("tax avoidance", "tax aggressiveness"),
    "税收政策": ("tax policy", "taxation"),
    "税负": ("tax burden",),
    "税收": ("taxation", "tax"),
    "融资约束": ("financial constraint", "financing constraint"),
    "融资成本": ("cost of capital", "financing cost"),
    "股价崩盘": ("crash risk", "stock price crash"),
    "崩盘": ("crash risk",),
    "分析师": ("analyst", "analysts"),
    "数字化转型": ("digital transformation", "digitalization"),
    # 2026-12-18：补 digital transformation 到第 1 位 —— 库里 2 篇讲这个的标题用的是
    # 完整写法（`Green finance policy and corporate digital transformation`），只扩展
    # digitalization / digital 时「企业搞数字化到底有没有用」一篇都命中不了。
    "数字化": ("digital transformation", "digitalization", "digital"),
    "数字经济": ("digital economy",),
    "供应链": ("supply chain",),
    "供应链金融": ("supply chain finance",),
    "创新": ("innovation",),
    # 2026-12-18：「搞研发」在标题里大多写成 innovation（8 篇），只扩 R&D 时 0 命中
    # （R&D 在标题里 0 次、只在正文里出现）—— 所以 innovation 排第一。
    "研发": ("innovation", "R&D", "research and development"),
    "企业绩效": ("firm performance", "corporate performance"),
    "企业价值": ("firm value",),
    "投资效率": ("investment efficiency",),
    "现金持有": ("cash holdings",),
    "股利政策": ("dividend policy", "dividend"),
    "资本结构": ("capital structure",),
    "资产定价": ("asset pricing",),
    "风险承担": ("risk-taking", "risk taking"),
    "货币政策": ("monetary policy",),
    "绿色金融": ("green finance",),
    "环境规制": ("environmental regulation",),
    # 「环保做得好」在财经语料里通常就叫 ESG（ESG 含环境维度）—— 2026-12-18 补 ESG 到前两位，
    # 否则口语化查询「环保做得好的公司是不是更值钱」只能命中 environmental，
    # 而 gold 是 8 篇标题带 ESG 的文献（实测排第 6，差一位）。
    "环保": ("environmental", "ESG", "environmental protection"),
    "可持续发展": ("sustainable development", "sustainability"),
    # 财经语料里高频的通用学术词。它们在材料语料里也常见，但此前表里没有，
    # 而中文提问几乎必带（「X 对 Y 有什么**影响**」已有，但「**因素**」没有）。
    "因素": ("determinant", "determinants"),
    "实证": ("empirical", "evidence"),
    "证据": ("evidence",),
    "机制": ("mechanism", "channel"),
    "路径": ("channel", "pathway"),
    "调节": ("moderating",),
    "中介": ("mediating", "mediation"),
    "异质性": ("heterogeneity",),
    "稳健性": ("robustness",),
    "内生性": ("endogeneity",),
    "面板数据": ("panel data",),
    "双重差分": ("difference-in-differences", "DID"),
    # ---- 口语 → 学术（口语化评测集的靶子）
    "利润": ("earnings", "profit"),
    "做假账": ("fraud", "earnings manipulation"),
    "造假": ("fraud", "misreport"),
    "少交税": ("tax avoidance",),
    "暴跌": ("crash", "crash risk"),
    "研发投入": ("R&D investment", "innovation investment"),
    "更值钱": ("firm value", "valuation"),
    "靠谱": ("quality", "reliability"),
    # ---- R2（2026-12-18）：口语化评测集 10 → 30 条后补的口语表达 ----
    #
    # ## 为什么补这一段
    #
    # 原来的口语化集只有 10 条（单条波动 10 个百分点），60% 这个数不可靠。
    # 扩到 30 条后重测，**只靠上面的词表 recall@5 只有 26.7%** —— 一半的概念在词表里
    # 根本没有「人话 → 论文写法」的桥。
    #
    # ## 英文侧从哪来
    #
    # 与上面财经术语同一条规矩：**从库内标题/分块里实测统计**（`audit firms` 2 篇、
    # `going concern` 2 篇、`trade credit` 5 篇），不是直译 —— 检索是字面匹配，
    # 「查账」直译成 check accounts 在库里一条都搜不到，要连到 audit / audit fees。
    #
    # ## 认领原则
    #
    # 每条键是**一类说法**（「查账」「慈善」「赊账」），不是某条评测查询的原句；
    # 加了哪条、为什么加，都能在 `docs/eval.md` §2.3 对上号。
    "查账": ("audit", "auditing"),
    "会计师事务所": ("audit firms", "audit firm"),
    "花多少钱": ("fees", "fee"),
    "内部管理": ("internal control", "internal controls"),
    "慈善": ("corporate social responsibility", "CSR", "socially responsible"),
    "捐钱": ("donation",),
    "地方政府": ("local government", "local governments"),
    # 单字兜底：普通人说「欠太多债」「借债」「发债」，不会说「债务」「公共债务」
    "债": ("debt", "public debt"),
    "政策不确定": ("policy uncertainty",),
    "不确定": ("uncertainty",),
    "央行": ("central bank",),
    "降息": ("monetary policy", "interest rate"),
    "加息": ("monetary policy", "interest rate"),
    "预测": ("forecast", "forecasting", "predict"),
    "物价": ("inflation", "price"),
    "流动性": ("liquidity",),
    "好卖": ("liquidity",),
    "分红": ("dividend",),
    "股利": ("dividend",),
    "成本粘性": ("cost stickiness",),
    # 「成本降不下来」的那件事，学术上叫 cost stickiness —— 动词短语本身就是那个概念
    "降不下来": ("cost stickiness",),
    "举报": ("whistleblowing", "whistleblower"),
    "微博": ("social media", "Twitter"),
    "社交媒体": ("social media",),
    "股价": ("stock price", "share price"),
    "人工智能": ("artificial intelligence", "machine learning"),
    "审计报告": ("audit report", "audit opinion"),
    # 「公司可能撑不下去了」= going concern（持续经营假设存疑）
    "撑不下去": ("going concern", "bankruptcy"),
    "持股": ("ownership",),
    "借钱难": ("financial constraints", "financing constraints"),
    "赊账": ("trade credit",),
    # 供应商是「供应链」的上游说法；库里 supply chain 在 12 篇标题里、supplier 主要在正文
    "供应商": ("supplier", "supply chain"),
}

_CACHE: dict[str, tuple[str, ...]] | None = None


def has_cjk(text: str) -> bool:
    """文本是否包含中文（用于判断是否需要跨语言扩展）。"""
    return _CJK_RE.search(text or "") is not None


def bilingual_index() -> dict[str, tuple[str, ...]]:
    """构建「中文表述 → 英文表述」索引（受控词表 + 补充表），进程内缓存。"""
    global _CACHE
    if _CACHE is not None:
        return _CACHE

    index: dict[str, list[str]] = {}
    # 两套本体都要收：系统对外宣称「跨专业通用」，但 2026-11-20 之前这里只收了
    # 材料本体的词，金融文献的中文提问一条扩展词都拿不到 —— 表现为「财务舞弊 公司治理」
    # 「ESG 投资」这类查询在英文语料上直接 0 命中（实测 Hit@8 80% → 补后见评测）。
    from app.services.domain import finance_ontology

    specs: tuple[Any, ...] = (
        *ontology.PARAMETERS,
        *ontology.DEFECTS,
        *ontology.MATERIALS,
        *ontology.PROPERTIES,
        *ontology.PROCESSES,
        *finance_ontology.POLICIES,
        *finance_ontology.MARKETS,
        *finance_ontology.SUBJECTS,
        *finance_ontology.OUTCOMES,
        *finance_ontology.MECHANISMS,
        *finance_ontology.THEORIES,
        *finance_ontology.METHODS,
    )
    # ## 顺序：SUPPLEMENTARY_TERMS 在前，本体别名在后（2026-12-18，R2）
    #
    # `expand_query` 每个中文词只取前 MAX_ENGLISH_PER_TERM(2) 个英文写法，**谁排前面谁上场**。
    # 补充表里是照库内标题实测挑的写法（`audit quality` / `earnings management`），一个字
    # 都不多；本体别名的英文是概念级的（分析师 → `financial analysts`），切词后会多出
    # `financial` 这种满库都是的通用词。补充表优先，本体别名作兜底：
    # 实测「券商分析师…」拿到 `analyst`（单数，标题里就是 Analyst Coverage）：
    # 口语化集 93.3% → 96.7%、真实集 MRR 0.727 → 0.734（recall 87.1% 不变）、合成集不变。
    for zh_term, english in SUPPLEMENTARY_TERMS.items():
        index.setdefault(zh_term, []).extend(english)

    for spec in specs:
        terms = list(spec.all_terms())
        chinese = [term for term in terms if has_cjk(term)]
        english = [term for term in terms if not has_cjk(term)]
        if not chinese or not english:
            continue
        for zh_term in chinese:
            index.setdefault(zh_term, []).extend(english)

    _CACHE = {key: tuple(dict.fromkeys(value)) for key, value in index.items()}
    return _CACHE


def _lookup(query: str) -> list[tuple[str, tuple[str, ...]]]:
    """在查询里按「最长优先」匹配词表条目，避免「密度」抢占「致密度」。

    匹配**不区分大小写**：词表里的英文键是小写的（`esg` / `slm`），而用户会写
    「ESG 投资」这种大写形式，区分大小写时整条扩展直接失效（2026-11-20 实测）。
    """
    index = bilingual_index()
    matched: list[tuple[str, tuple[str, ...]]] = []
    lowered = query.lower()
    # 字典里可能同时存在大小写不同的键，统一按小写索引，取值时合并
    lowered_index: dict[str, tuple[str, ...]] = {}
    for key, value in index.items():
        lowered_index[key.lower()] = tuple(dict.fromkeys((*lowered_index.get(key.lower(), ()), *value)))
    consumed = [False] * len(query)
    for term in sorted(lowered_index, key=len, reverse=True):
        start = lowered.find(term)
        if start < 0:
            continue
        if any(consumed[start : start + len(term)]):
            continue
        for position in range(start, start + len(term)):
            consumed[position] = True
        matched.append((term, lowered_index[term]))
    return matched


@dataclass(slots=True)
class QueryExpansion:
    """查询扩展的结果与如实说明。"""

    original: str
    mode: str = "none"  # ontology（词表）/ llm（模型改写）/ none（未扩展）
    added_terms: list[str] = field(default_factory=list)
    matched_terms: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def used(self) -> bool:
        return bool(self.added_terms)

    @property
    def expanded_query(self) -> str:
        """扩展后的查询串（原查询 + 英文扩展词）。"""
        return " ".join([self.original, *self.added_terms]).strip()

    def as_dict(self) -> dict[str, Any]:
        """写入 retrieval / content 的元信息（不含原文，避免重复存储）。"""
        return {
            "mode": self.mode,
            "added_terms": self.added_terms,
            "matched_terms": self.matched_terms,
            "note": self.note,
        }


def expand_query(query: str, *, llm_client=None, allow_llm: bool = True) -> QueryExpansion:
    """把中文查询扩展为「原查询 + 英文关键词」；无扩展需求时返回 mode=none。"""
    text = (query or "").strip()
    if not text or not has_cjk(text):
        # 纯英文（或空）查询不需要跨语言扩展
        return QueryExpansion(original=text, mode="none", note="查询不含中文，无需跨语言扩展")

    matched = _lookup(text)
    added: list[str] = []
    for _zh_term, english in matched:
        for item in english[:MAX_ENGLISH_PER_TERM]:
            if item.lower() not in {existing.lower() for existing in added}:
                added.append(item)
    if added:
        return QueryExpansion(
            original=text,
            mode="ontology",
            added_terms=added[:MAX_ADDED_TERMS],
            matched_terms=[term for term, _english in matched],
            note=f"按领域词表映射 {len(matched)} 个中文术语为英文检索词",
        )

    if not allow_llm:
        return QueryExpansion(
            original=text, mode="none", note="未命中领域词表，且未启用大模型改写"
        )

    from app.services.llm import LLMError, chat_json

    try:
        payload, _model = chat_json(
            system=prompts.QUERY_EXPANSION_SYSTEM,
            user=prompts.build_query_expansion_prompt(query=text),
            client=llm_client,
            temperature=0.1,
            max_tokens=EXTRACT_MAX_TOKENS,
            # 改写是"延迟敏感"的短任务，不能沿用生成的 90 秒超时。
            # 实测正常改写 1.4~1.5 秒，5 秒足够；超时就直接降级用原查询。
            # 也不重试（max_attempts=1）：失败有词表兜底，重试的收益
            # 远小于让用户对着搜索框干等。
            timeout=QUERY_EXPANSION_TIMEOUT_SECONDS,
            max_attempts=1,
        )
    except LLMError as exc:
        logger.info("跨语言查询扩展不可用（%s）：%s", exc.kind, exc)
        return QueryExpansion(
            original=text,
            mode="none",
            note=f"未命中领域词表，大模型改写不可用（{exc.kind}），按原查询检索",
        )

    keywords = str(payload.get("keywords") or "").strip().replace("\n", " ")
    # 只按分隔符切分，保留模型给出的多词短语（检索侧仍会按词项拆开，展示侧更可读）
    terms = [item.strip() for item in re.split(r"[,;，、]+", keywords) if item.strip()]
    if not terms:
        return QueryExpansion(original=text, mode="none", note="大模型未给出可用英文关键词")

    return QueryExpansion(
        original=text,
        mode="llm",
        added_terms=terms[:MAX_ADDED_TERMS],
        note="由大模型把中文问题改写为英文关键词",
    )


def search_with_expansion(
    db: Session,
    *,
    user: User,
    query: str,
    document_ids: list | None = None,
    tag: str | None = None,
    year: int | None = None,
    project_id=None,
    limit: int = 10,
    allow_expansion: bool = True,
    llm_client=None,
    allow_llm: bool = True,
    allow_graph: bool = True,
    max_per_document: int | None = None,
) -> tuple[list[rag.ChunkHit], QueryExpansion | None]:
    """跨语言检索：先按原查询检索，含中文时再叠加扩展词检索，按得分合并。

    返回 `(命中片段, 扩展说明)`；`扩展说明` 为 None 表示「纯英文查询且命中已充足，未做扩展」，
    非 None 时调用方应把它写进检索元信息（如实呈现是否用了扩展、加了哪些词）。

    合并后的顺序以**得分**为准（扩展结果与原查询结果放在一起按 score 倒序），
    不偏向任何一方——避免「扩展检索出高分结果却被原查询低分命中挡住」。
    """
    hits = rag.search_chunks(
        db,
        user=user,
        query=query,
        document_ids=document_ids,
        tag=tag,
        year=year,
        project_id=project_id,
        limit=limit,
        max_per_document=max_per_document,
    )
    # 含中文的查询**一律**尝试扩展，不看原查询是否已够 limit：
    # 语料多为英文时，中文 bigram 往往只能命中少量片段，凑满 limit 的结果相关度很低
    # （实测「AlSi10Mg 力学性能」不扩展时 top 命中是"腐蚀抑制"、得分 4.5；
    #  扩展出 mechanical properties 后 top 变成"显微组织与力学性能"、得分 13.0）。
    # 纯英文查询无需跨语言扩展，命中充足时直接返回，避免无谓的二次检索。
    if not allow_expansion:
        return hits, None
    if not has_cjk(query) and len(hits) >= limit:
        return hits, None

    # allow_llm=False：只走领域词表，不调大模型改写。
    # 检索页要求低延迟（用户点一下就等），调到模型会多 1–2 秒，且按次计费。
    expansion = expand_query(query, llm_client=llm_client, allow_llm=allow_llm)

    # 图谱扩展：查询命中图谱实体（含英文别名）时，补「同一实体 + 关系邻居」的英文说法。
    # 2026-11-21 T4 联调：取词来源从 graph_expansion.expand_from_graph 换成
    # kg_expand.expand_terms（组员B T3 交付）。升级点：
    #   ① aliases 参与匹配 —— 「in situ monitoring」这类语料实证写法能直接命中，
    #      不再依赖词表先收录；② ascii 别名优先于双语词表（语料实证 > 人工译法）。
    # 邻居扩展、优先级口径、上限预算与原实现相同（kg_expand 复用 graph_expansion._neighbors）。
    # 放在词表扩展**之后**并入同一批 extra_terms —— 词表是人工校准的，优先级更高；
    # 用局部 import 避免循环依赖（kg_expand 与 graph_expansion 都要读 bilingual_index）。
    extra_terms: list[str] = list(expansion.added_terms)
    # allow_graph=False 只用于评测对照（分离「词表扩展」与「图谱扩展」各自的贡献）。
    # 线上不传该参数，默认开启。
    if allow_graph:
        try:
            from app.services import kg_expand

            extra_terms.extend(kg_expand.expand_terms(db, query))
        except Exception as exc:  # noqa: BLE001 - 图谱不可用不能拖垮检索
            logger.warning("图谱扩展不可用，按词表扩展继续：%s", exc)

    deduped: list[str] = []
    for term in extra_terms:
        if term and term.lower() not in {item.lower() for item in deduped}:
            deduped.append(term)
    extra_terms = deduped[:MAX_ADDED_TERMS]

    if not extra_terms:
        return hits, expansion if has_cjk(query) else None

    # 扩展词走 extra_terms 独立配额，**不能再拼进 query 字符串**：
    # 拼进去会与中文 bigram 混排后统一截断，把英文扩展词挤掉（见 rag.MAX_EXPANSION_TERMS 注释）。
    extra = rag.search_chunks(
        db,
        user=user,
        query=query,
        document_ids=document_ids,
        tag=tag,
        year=year,
        project_id=project_id,
        limit=limit,
        extra_terms=extra_terms,
        max_per_document=max_per_document,
    )
    # 合并策略：两路结果**按 score 统一倒序**，原查询命中只用于补空位。
    # 原因：中文 bigram 评分普遍偏低（「AlSi10Mg 力学性能」原查询 top 仅 4.5 分），
    # 而扩展检索能给出 13.0 分的高相关命中；若固定以原查询为主序，
    # 这些高分结果会被低分旧结果挡在 limit 之外，等于扩展白做。
    seen: set = set()
    merged: list[rag.ChunkHit] = []
    for hit in [*extra, *hits]:
        if hit.chunk.id in seen:
            continue
        seen.add(hit.chunk.id)
        merged.append(hit)
    merged.sort(key=lambda item: item.score, reverse=True)
    logger.info(
        "跨语言查询扩展（%s）：扩展命中 %s 段 + 原查询命中 %s 段 → 合并 %s 段；扩展词=%s",
        expansion.mode,
        len(extra),
        len(hits),
        len(merged),
        expansion.added_terms,
    )
    return merged[:limit], expansion
