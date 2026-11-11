"""激光加工 / 增材制造领域本体（FR5.1—FR5.4 的受控词表）。

设计取舍：本体是**受控词表 + 同义词 + 单位规范**，不做「任意识别」——
- 好处：抽取结果可解释、可复核，且不会因模型幻觉引入不存在的参数或缺陷；
- 代价：词表外的表达漏抽（登记为已知缺口，需人工补充词表，见风险 R35）。

所有条目均给出中英文别名；抽取时按别名最长匹配，避免「激光功率」被「激光」抢占。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Term:
    """本体条目：规范名 + 别名 + 说明。"""

    canonical: str
    aliases: tuple[str, ...]
    note: str = ""

    def all_terms(self) -> tuple[str, ...]:
        """规范名与全部别名（去重，保持顺序）。"""
        return tuple(dict.fromkeys((self.canonical, *self.aliases)))


@dataclass(frozen=True, slots=True)
class ParameterSpec(Term):
    """工艺参数：规范名、别名、标准单位、可选单位换算、合理区间（用于异常值提示）。"""

    unit: str = ""
    conversions: dict[str, float] = field(default_factory=dict)
    value_range: tuple[float, float] | None = None
    # 数值型 / 文本型（如「气氛」「材料」「扫描策略」无数值）
    numeric: bool = True


@dataclass(frozen=True, slots=True)
class DefectSpec(Term):
    """缺陷：规范名、别名、类别、描述。"""

    category: str = "其他"
    description: str = ""


@dataclass(frozen=True, slots=True)
class PropertySpec(Term):
    """性能指标：规范名、别名、单位、方向（越高越好 / 越低越好）。"""

    unit: str = ""
    direction: str = "higher_better"


@dataclass(frozen=True, slots=True)
class ProcessSpec(Term):
    """成形工艺：规范名、别名、工艺族。"""

    family: str = ""


@dataclass(frozen=True, slots=True)
class MaterialSpec(Term):
    """材料：规范名、别名、材料类别、基体元素。"""

    category: str = "金属"
    base: str = ""


# --------------------------------------------------------------------------------------
# 工艺参数（需求明确要求：激光功率、波长、脉宽、频率、扫描速度、粉末材料、层厚、气氛等）
# --------------------------------------------------------------------------------------

PARAMETERS: tuple[ParameterSpec, ...] = (
    ParameterSpec(
        canonical="激光功率",
        aliases=("laser power", "输出功率", "功率"),
        unit="W",
        conversions={"kw": 1000.0, "w": 1.0},
        value_range=(1.0, 20000.0),
        note="连续或脉冲激光的平均/峰值功率，按原文单位归一化到 W",
    ),
    ParameterSpec(
        canonical="激光波长",
        aliases=("wavelength", "波长"),
        unit="nm",
        conversions={"nm": 1.0, "μm": 1000.0, "um": 1000.0},
        value_range=(100.0, 12000.0),
    ),
    ParameterSpec(
        canonical="脉宽",
        aliases=("pulse width", "pulse duration", "脉冲宽度"),
        unit="ns",
        conversions={"s": 1e9, "ms": 1e6, "us": 1000.0, "µs": 1000.0, "μs": 1000.0, "ns": 1.0, "ps": 0.001, "fs": 1e-6},
        value_range=(1e-6, 1e9),
    ),
    ParameterSpec(
        canonical="脉冲频率",
        aliases=("重复频率", "frequency", "repetition rate", "频率"),
        unit="Hz",
        conversions={"hz": 1.0, "khz": 1000.0, "mhz": 1e6},
        value_range=(1.0, 1e9),
    ),
    ParameterSpec(
        canonical="扫描速度",
        aliases=("scan speed", "scanning speed", "激光扫描速率", "扫描速率"),
        unit="mm/s",
        conversions={"mm/s": 1.0, "mm/s ": 1.0, "m/s": 1000.0, "cm/s": 10.0, "μm/s": 0.001, "um/s": 0.001},
        value_range=(1.0, 20000.0),
        note="熔池移动速度，按原文单位归一化到 mm/s",
    ),
    ParameterSpec(
        canonical="层厚",
        aliases=("layer thickness", "铺粉层厚", "分层厚度", "切片层厚"),
        unit="μm",
        conversions={"μm": 1.0, "um": 1.0, "µm": 1.0, "mm": 1000.0, "nm": 0.001},
        value_range=(1.0, 20000.0),
    ),
    ParameterSpec(
        canonical="扫描间距",
        aliases=("hatch spacing", "hatching distance", "道间距", "搭接距离"),
        unit="μm",
        conversions={"μm": 1.0, "um": 1.0, "mm": 1000.0},
        value_range=(1.0, 20000.0),
    ),
    ParameterSpec(
        canonical="光斑直径",
        aliases=("spot size", "laser spot diameter", "光斑尺寸", "焦点直径"),
        unit="μm",
        conversions={"μm": 1.0, "um": 1.0, "mm": 1000.0},
        value_range=(1.0, 100000.0),
    ),
    ParameterSpec(
        canonical="体能量密度",
        # 英文摘要里的标准写法是 **volumetric** energy density（而非 volume energy density），
        # 且常带连字符写成 volumetric-energy-density。只收 volume 会漏掉绝大多数真实语料。
        aliases=(
            "volumetric energy density",
            "volumetric-energy-density",
            "volume energy density",
            "VED",
            "体积能量密度",
            "能量密度",
        ),
        unit="J/mm^3",
        conversions={"j/mm^3": 1.0, "j/mm3": 1.0, "j·mm-3": 1.0},
        value_range=(0.1, 10000.0),
    ),
    ParameterSpec(
        canonical="粉末粒径",
        aliases=("particle size", "powder size", "粒径分布", "粒度", "粒径"),
        unit="μm",
        conversions={"μm": 1.0, "um": 1.0, "mm": 1000.0, "nm": 0.001},
        value_range=(1.0, 1000.0),
    ),
    ParameterSpec(
        canonical="基板预热温度",
        aliases=("substrate preheating temperature", "预热温度", "基板温度"),
        unit="℃",
        conversions={"℃": 1.0, "°c": 1.0, "c": 1.0, "k": 1.0},
        value_range=(20.0, 2000.0),
    ),
    ParameterSpec(
        canonical="氧含量",
        aliases=("oxygen content", "氧浓度"),
        unit="ppm",
        conversions={"ppm": 1.0, "%": 10000.0},
        value_range=(0.0, 210000.0),
    ),
    ParameterSpec(
        canonical="气氛",
        aliases=("保护气氛", "atmosphere", "shield gas", "shielding gas", "保护气体", "成形气氛"),
        unit="",
        numeric=False,
        note="文本型参数（氩气/氮气/真空/空气）",
    ),
    ParameterSpec(
        canonical="粉末材料",
        aliases=("材料", "粉末", "material", "powder", "合金粉末", "基体材料"),
        unit="",
        numeric=False,
        note="文本型参数，取值由材料本体规范化",
    ),
    ParameterSpec(
        canonical="扫描策略",
        aliases=("scan strategy", "扫描方式", "扫描图案", "层间旋转角"),
        unit="",
        numeric=False,
        note="文本型参数；取值（条纹/棋盘/螺旋/层间旋转等）见 SCAN_STRATEGY_TERMS",
    ),
)


# --------------------------------------------------------------------------------------
# 缺陷本体（需求明确要求：球化、孔隙、裂纹、飞溅、未熔合等）
# --------------------------------------------------------------------------------------

DEFECTS: tuple[DefectSpec, ...] = (
    DefectSpec(
        canonical="球化",
        aliases=("balling", "球化现象", "球形化"),
        category="几何缺陷",
        description="熔道因流动不充分而断裂成球，导致表面粗糙与层间结合不良",
    ),
    DefectSpec(
        canonical="孔隙",
        aliases=("气孔", "孔隙缺陷", "porosity", "pore", "孔洞", "缩孔"),
        category="内部缺陷",
        description="气孔（气体滞留）与未熔孔（能量不足）形成的内部空洞，常以致密度表征",
    ),
    DefectSpec(
        canonical="裂纹",
        aliases=("cracking", "crack", "热裂纹", "冷裂纹", "微裂纹", "开裂"),
        category="冶金缺陷",
        description="热应力与凝固裂纹敏感性导致的裂纹",
    ),
    DefectSpec(
        canonical="飞溅",
        aliases=("spatter", "spattering", "溅射"),
        category="工艺缺陷",
        description="熔池剧烈气化喷射带走粉末/熔滴，造成表面缺陷与粉末浪费",
    ),
    DefectSpec(
        canonical="未熔合",
        aliases=("lack of fusion", "LOF", "未熔合缺陷", "熔合不良", "未熔透"),
        category="内部缺陷",
        description="能量密度不足导致层间/道间未完全冶金结合",
    ),
    DefectSpec(
        canonical="翘曲变形",
        aliases=("warping", "distortion", "变形", "翘曲", "残余变形"),
        category="几何缺陷",
        description="温度梯度引起的热应力导致零件几何偏离设计",
    ),
    DefectSpec(
        canonical="分层",
        aliases=("delamination", "层间分离", "剥离"),
        category="内部缺陷",
    ),
    DefectSpec(
        canonical="氧化",
        aliases=("oxidation", "氧化物夹杂", "氧化夹杂"),
        category="冶金缺陷",
    ),
    DefectSpec(
        canonical="表面粗糙",
        aliases=("surface roughness", "粗糙度超标", "粘粉", "粉末粘附"),
        category="表面缺陷",
    ),
    DefectSpec(
        canonical="夹渣",
        aliases=("slag inclusion", "夹杂", "夹杂物"),
        category="冶金缺陷",
    ),
)


# --------------------------------------------------------------------------------------
# 材料本体（覆盖激光加工 / 增材制造主流粉末体系）
# --------------------------------------------------------------------------------------

MATERIALS: tuple[MaterialSpec, ...] = (
    MaterialSpec(canonical="Ti-6Al-4V", aliases=("TC4", "Ti6Al4V", "Ti64", "钛合金 TC4"), category="钛合金", base="Ti"),
    MaterialSpec(canonical="纯钛", aliases=("CP-Ti", "TA1", "TA2", "工业纯钛"), category="钛合金", base="Ti"),
    MaterialSpec(canonical="Ti-6Al-4V ELI", aliases=("TC4 ELI", "Ti64 ELI"), category="钛合金", base="Ti"),
    MaterialSpec(canonical="316L", aliases=("SS316L", "AISI 316L", "316L 不锈钢"), category="不锈钢", base="Fe"),
    MaterialSpec(canonical="304 不锈钢", aliases=("304不锈钢", "SS304"), category="不锈钢", base="Fe"),
    MaterialSpec(canonical="17-4PH", aliases=("17-4 PH", "630不锈钢", "0Cr17Ni4Cu4Nb"), category="不锈钢", base="Fe"),
    MaterialSpec(canonical="H13", aliases=("H13模具钢", "4Cr5MoSiV1"), category="工具钢", base="Fe"),
    MaterialSpec(canonical="18Ni300", aliases=("1.2709", "MS1", "18Ni-300"), category="马氏体时效钢", base="Fe"),
    MaterialSpec(canonical="AlSi10Mg", aliases=("Al-Si10-Mg", "AlSi10Mg 铝合金", "铝硅镁合金"), category="铝合金", base="Al"),
    MaterialSpec(canonical="AlSi7Mg", aliases=("Al-7Si-Mg", "A356"), category="铝合金", base="Al"),
    MaterialSpec(canonical="6061 铝合金", aliases=("6061铝合金", "Al6061", "6061-T6"), category="铝合金", base="Al"),
    MaterialSpec(canonical="7075 铝合金", aliases=("7075铝合金", "Al7075"), category="铝合金", base="Al"),
    MaterialSpec(canonical="2024 铝合金", aliases=("2024铝合金", "Al2024"), category="铝合金", base="Al"),
    MaterialSpec(canonical="IN718", aliases=("Inconel 718", "GH4169", "In718"), category="镍基高温合金", base="Ni"),
    MaterialSpec(canonical="IN625", aliases=("Inconel 625", "GH3625"), category="镍基高温合金", base="Ni"),
    MaterialSpec(canonical="Hastelloy X", aliases=("GH3536", "HX合金"), category="镍基高温合金", base="Ni"),
    MaterialSpec(canonical="CoCrMo", aliases=("Co-Cr-Mo", "钴铬钼", "CoCrW"), category="钴基合金", base="Co"),
    MaterialSpec(canonical="CuCrZr", aliases=("Cu-Cr-Zr", "铬锆铜", "GRCop-84"), category="铜合金", base="Cu"),
    MaterialSpec(canonical="纯铜", aliases=("copper", "T2紫铜", "铜合金"), category="铜合金", base="Cu"),
    MaterialSpec(canonical="纯钨", aliases=("tungsten", "钨合金"), category="难熔金属", base="W"),
    MaterialSpec(canonical="纯钼", aliases=("molybdenum", "钼合金"), category="难熔金属", base="Mo"),
    MaterialSpec(canonical="AZ91D", aliases=("AZ91", "镁合金 AZ91D"), category="镁合金", base="Mg"),
    MaterialSpec(canonical="WE43", aliases=("WE43 镁合金", "WE54"), category="镁合金", base="Mg"),
    MaterialSpec(canonical="TiC", aliases=("碳化钛",), category="陶瓷增强相", base="Ti"),
    MaterialSpec(canonical="WC", aliases=("碳化钨", "tungsten carbide"), category="陶瓷增强相", base="W"),
    MaterialSpec(canonical="SiC", aliases=("碳化硅",), category="陶瓷增强相", base="Si"),
    MaterialSpec(canonical="Al2O3", aliases=("氧化铝", "alumina"), category="陶瓷", base="Al"),
    MaterialSpec(canonical="ZrO2", aliases=("氧化锆", "zirconia"), category="陶瓷", base="Zr"),
    MaterialSpec(canonical="TiB2", aliases=("二硼化钛",), category="陶瓷增强相", base="Ti"),
    MaterialSpec(canonical="石墨烯", aliases=("graphene", "GNPs", "石墨烯纳米片"), category="碳材料", base="C"),
    MaterialSpec(canonical="碳纤维", aliases=("carbon fiber", "碳纤维增强"), category="碳材料", base="C"),
)


# --------------------------------------------------------------------------------------
# 性能指标（FR5.4「按目标性能推荐参数组合」的目标量）
# --------------------------------------------------------------------------------------

PROPERTIES: tuple[PropertySpec, ...] = (
    PropertySpec(canonical="致密度", aliases=("相对密度", "relative density", "致密化程度"), unit="%", direction="higher_better"),
    PropertySpec(canonical="孔隙率", aliases=("porosity", "孔隙度"), unit="%", direction="lower_better"),
    PropertySpec(canonical="抗拉强度", aliases=("tensile strength", "UTS", "极限抗拉强度"), unit="MPa", direction="higher_better"),
    PropertySpec(canonical="屈服强度", aliases=("yield strength", "YS", "0.2% 屈服强度"), unit="MPa", direction="higher_better"),
    PropertySpec(canonical="延伸率", aliases=("elongation", "断后伸长率", "伸长率"), unit="%", direction="higher_better"),
    PropertySpec(canonical="显微硬度", aliases=("hardness", "硬度", "维氏硬度", "HV"), unit="HV", direction="higher_better"),
    PropertySpec(canonical="残余应力", aliases=("residual stress",), unit="MPa", direction="lower_better"),
    PropertySpec(canonical="表面粗糙度", aliases=("roughness", "Ra"), unit="μm", direction="lower_better"),
    PropertySpec(canonical="耐磨性", aliases=("wear resistance", "磨损率"), unit="", direction="higher_better"),
    PropertySpec(canonical="疲劳寿命", aliases=("fatigue life", "疲劳强度"), unit="cycles", direction="higher_better"),
    PropertySpec(canonical="热导率", aliases=("thermal conductivity",), unit="W/(m·K)", direction="higher_better"),
    PropertySpec(canonical="尺寸精度", aliases=("dimensional accuracy", "几何精度"), unit="mm", direction="lower_better"),
)


# --------------------------------------------------------------------------------------
# 成形工艺
# --------------------------------------------------------------------------------------

PROCESSES: tuple[ProcessSpec, ...] = (
    ProcessSpec(canonical="激光选区熔化", aliases=("SLM", "LPBF", "选择性激光熔化", "激光粉末床熔融", "选区激光熔化"), family="粉末床熔融"),
    ProcessSpec(canonical="电子束选区熔化", aliases=("EBM", "SEBM", "电子束熔化"), family="粉末床熔融"),
    ProcessSpec(canonical="激光定向能量沉积", aliases=("DED", "LMD", "激光熔覆", "激光近净成形", "LENS"), family="定向能量沉积"),
    ProcessSpec(canonical="电弧增材制造", aliases=("WAAM", "电弧增材"), family="定向能量沉积"),
    ProcessSpec(canonical="粘结剂喷射", aliases=("BJT", "binder jetting", "3DP"), family="粘结剂喷射"),
    ProcessSpec(canonical="激光抛光", aliases=("laser polishing",), family="后处理"),
    ProcessSpec(canonical="激光冲击强化", aliases=("LSP", "laser shock peening"), family="后处理"),
    ProcessSpec(canonical="热处理", aliases=("heat treatment", "退火", "固溶时效", "HIP", "热等静压"), family="后处理"),
)


# --------------------------------------------------------------------------------------
# 气氛取值（文本型参数的受控取值）
# --------------------------------------------------------------------------------------

ATMOSPHERES: dict[str, tuple[str, ...]] = {
    "氩气": ("argon", "Ar", "氩"),
    "氮气": ("nitrogen", "N2", "氮"),
    "真空": ("vacuum",),
    "空气": ("air",),
    "氦气": ("helium", "He"),
}


# --------------------------------------------------------------------------------------
# 关系词表（用于参数/缺陷/性能之间的影响极性判定）
# --------------------------------------------------------------------------------------

INCREASE_CUES: tuple[str, ...] = (
    "提高", "增加", "升高", "加剧", "增大", "上升", "促进", "加重", "增多", "提升",
    "increase", "increased", "higher", "enhance", "promote", "aggravate", "raise",
)
DECREASE_CUES: tuple[str, ...] = (
    "降低", "减少", "减小", "下降", "抑制", "缓解", "削弱", "减轻", "减少到", "削弱了",
    "decrease", "decreased", "reduce", "reduced", "lower", "suppress", "mitigate", "inhibit",
)
NEGATION_CUES: tuple[str, ...] = (
    "未", "无", "没有", "不存在", "不含", "未发现", "未观察到", "未见", "避免", "消除", "抑制", "防止",
    "no ", "not ", "without", "absence", "free of", "avoid", "eliminat",
)
# 「整句级」的缺失表述（左窗口放宽到 64 字符再判断，例如英文并列列举
# "the absence of cracking and balling defects" 中第二个缺陷词离 absence 较远）
CLAUSE_ABSENCE_CUES: tuple[str, ...] = (
    "absence", "free of", "no evidence of", "无缺陷", "缺陷较少", "未发现缺陷", "避免了", "successfully avoided",
)
# 高质量证据线索（含数值/实验动词的句子更可能是「实测」而非泛泛而谈）
MEASUREMENT_CUES: tuple[str, ...] = (
    "测得", "结果为", "达到", "获得了", "实测", "测量", "测试", "表征", "优于", "分别为",
    "measured", "achieved", "obtained", "reported", "resulted in", "reached",
)


def _build_index(specs) -> dict[str, object]:
    """别名（小写）→ 本体条目；同名冲突时保留先出现者。"""
    index: dict[str, object] = {}
    for spec in specs:
        for term in spec.all_terms():
            key = term.strip().lower()
            index.setdefault(key, spec)
    return index


PARAMETER_INDEX = _build_index(PARAMETERS)
DEFECT_INDEX = _build_index(DEFECTS)
MATERIAL_INDEX = _build_index(MATERIALS)
PROPERTY_INDEX = _build_index(PROPERTIES)
PROCESS_INDEX = _build_index(PROCESSES)
ATMOSPHERE_INDEX = {
    alias.strip().lower(): canonical
    for canonical, aliases in ATMOSPHERES.items()
    for alias in (canonical, *aliases)
}

# 最长别名优先匹配（例如「激光功率」不应被「功率」以外的错误项抢占）
PARAMETER_PATTERNS = sorted(PARAMETER_INDEX.keys(), key=len, reverse=True)
DEFECT_PATTERNS = sorted(DEFECT_INDEX.keys(), key=len, reverse=True)
MATERIAL_PATTERNS = sorted(MATERIAL_INDEX.keys(), key=len, reverse=True)
PROPERTY_PATTERNS = sorted(PROPERTY_INDEX.keys(), key=len, reverse=True)
PROCESS_PATTERNS = sorted(PROCESS_INDEX.keys(), key=len, reverse=True)
ATMOSPHERE_PATTERNS = sorted(ATMOSPHERE_INDEX.keys(), key=len, reverse=True)


def alias_regex(terms: tuple[str, ...] | list[str]) -> re.Pattern[str]:
    """把别名列表编译成「单词边界友好」的正则（中文无边界，故用非字母数字做前置断言）。"""
    escaped = [re.escape(term) for term in terms]
    return re.compile(r"(?<![A-Za-z0-9])(" + "|".join(escaped) + r")(?![A-Za-z0-9])", re.IGNORECASE)


ONTOLOGY_STATS = {
    "parameter": len(PARAMETERS),
    "defect": len(DEFECTS),
    "material": len(MATERIALS),
    "property": len(PROPERTIES),
    "process": len(PROCESSES),
    "atmosphere_value": len(ATMOSPHERES),
}


def ontology_overview() -> dict[str, list[dict[str, object]]]:
    """本体总览（供接口与前端展示，也便于甲方核对词表范围）。"""

    def dump(specs) -> list[dict[str, object]]:
        return [
            {
                "canonical": item.canonical,
                "aliases": list(item.aliases),
                "note": getattr(item, "note", ""),
                "unit": getattr(item, "unit", ""),
                "category": getattr(item, "category", "") or getattr(item, "family", ""),
                "direction": getattr(item, "direction", ""),
            }
            for item in specs
        ]

    return {
        "parameters": dump(PARAMETERS),
        "defects": dump(DEFECTS),
        "materials": dump(MATERIALS),
        "properties": dump(PROPERTIES),
        "processes": dump(PROCESSES),
        "atmospheres": [{"canonical": name, "aliases": list(aliases), "note": "", "unit": "", "category": "", "direction": ""} for name, aliases in ATMOSPHERES.items()],
    }
