"""三套学术 PPT 模板（B5-26，2026-12-08）。

## 「模板」在这里指什么

**不是换个封面**，而是**节结构与建议条目数不同**。三场汇报的听众、
时长、被追问的方向都不一样，节骨架必须不同：

| 模板 | 场景 | 时长 | 听众关心什么 |
|---|---|---|---|
| `group-meeting` | 每周组会 | 10–15 分钟 | 这周做了什么、卡在哪、下周干什么 |
| `proposal` | 开题/中期 | 20–30 分钟 | 为什么值得做、别人做到哪、你怎么做 |
| `defense` | 毕业答辩 | 15–20 分钟 | 做成了什么、凭什么可信、有什么不足 |

把组会模板拿去答辩，会缺「创新点」与「不足」；把答辩模板拿去组会，
会显得每周都在「总结研究成果」。

## 为什么模板只给骨架、不填内容

填内容要靠成果看板的数据。而「开题」阶段用户往往一条成果都没有 ——
这时该给的是**该写哪几节 + 每节大概几条**，让他照着补。
自作主张凑内容会生成一页「研究背景：近年来，随着……蓬勃发展」的废话
（模型最擅长写这个，而它对答辩毫无帮助）。

所以骨架里的条目是**占位提示**（「（这一节写什么）」，带括号），
一眼能看出「这里要我自己填」，不会被误认为已经写好了。

## 条目数为什么是一个区间而不是固定值

`min_items` / `max_items` 是给用户看的建议（「这节 2–4 条」），
不是硬约束 —— 用户的实际情况优先。写成固定值会让人为了凑数硬编。

## 模板与大纲的关系

用户**填了大纲就按大纲走**，模板只提供「缺哪些节」的提示；
用户没填大纲才按模板生成完整骨架。

这个优先级不能反：用户写了 5 节，系统按模板覆盖成 6 节，
等于把他写的东西丢了。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class TemplateSection:
    """模板里的一节。"""

    title: str
    #: 建议条目数下限 / 上限（给人看的提示，不是硬约束）
    min_items: int
    max_items: int
    #: 这一节该写什么（骨架里的占位提示 + 界面上的说明）
    hint: str
    #: 条目占位文本。几条就显示几行「（待补充：…）」
    placeholders: tuple[str, ...] = field(default=())


@dataclass(frozen=True, slots=True)
class Template:
    """一套模板。"""

    id: str
    label: str
    #: 一句话说明用在哪
    hint: str
    #: 建议总时长（分钟），显示在界面上帮用户判断内容够不够
    minutes: int
    sections: tuple[TemplateSection, ...]


GROUP_MEETING = Template(
    id="group-meeting",
    label="组会汇报",
    hint="每周进展，10–15 分钟：做了什么、卡在哪、下周干什么",
    minutes=15,
    sections=(
        TemplateSection(
            title="本周工作",
            min_items=2,
            max_items=4,
            hint="这周实际推进的事，按重要性排，不要写「查阅文献」这种日常动作",
            placeholders=("（待补充：这周推进的主要工作）", "（待补充：完成到什么程度）"),
        ),
        TemplateSection(
            title="实验与数据",
            min_items=1,
            max_items=4,
            hint="有数据就放图，没有就说「本周未产出数据」——比硬凑一张图好",
            placeholders=("（待补充：本周的实验/数据结果）",),
        ),
        TemplateSection(
            title="遇到的问题",
            min_items=1,
            max_items=3,
            hint="卡住的点要具体到「哪个步骤、什么现象」，否则讨论不起来",
            placeholders=("（待补充：当前阻塞的问题）",),
        ),
        TemplateSection(
            title="下一步计划",
            min_items=2,
            max_items=4,
            hint="下周能验证的、可交付的动作，不写「继续研究」",
            placeholders=("（待补充：下周计划做的事）", "（待补充：预计产出）"),
        ),
    ),
)

PROPOSAL = Template(
    id="proposal",
    label="开题 / 中期",
    hint="20–30 分钟：为什么值得做、别人做到哪、你怎么做",
    minutes=25,
    sections=(
        TemplateSection(
            title="研究背景与意义",
            min_items=2,
            max_items=4,
            hint="从领域痛点切入，不写「随着科技发展」这类开场",
            placeholders=("（待补充：领域现状与痛点）", "（待补充：为什么现在必须解决）"),
        ),
        TemplateSection(
            title="国内外研究现状",
            min_items=3,
            max_items=6,
            hint="按「做到了什么 / 还缺什么」组织，不是文献罗列",
            placeholders=(
                "（待补充：已有工作的主要路线）",
                "（待补充：现有方法的局限）",
            ),
        ),
        TemplateSection(
            title="研究内容与目标",
            min_items=2,
            max_items=4,
            hint="拆成 2–4 个子问题，每个都能独立验证",
            placeholders=("（待补充：要解决的子问题）", "（待补充：达到什么指标算完成）"),
        ),
        TemplateSection(
            title="研究方法与技术路线",
            min_items=2,
            max_items=5,
            hint="说清数据从哪来、方法怎么组合、每一步的判据",
            placeholders=("（待补充：总体技术路线）", "（待补充：关键方法与数据来源）"),
        ),
        TemplateSection(
            title="创新点",
            min_items=2,
            max_items=3,
            hint="写「与谁相比、新在哪、带来什么」，不写「首次提出」除非真的查过",
            placeholders=("（待补充：创新点一）", "（待补充：创新点二）"),
        ),
        TemplateSection(
            title="预期成果与进度",
            min_items=2,
            max_items=4,
            hint="成果要可验收（论文/专利/系统），进度按季度给里程碑",
            placeholders=("（待补充：预期产出）", "（待补充：时间节点）"),
        ),
    ),
)

DEFENSE = Template(
    id="defense",
    label="毕业答辩",
    hint="15–20 分钟：做成了什么、凭什么可信、有什么不足",
    minutes=18,
    sections=(
        TemplateSection(
            title="研究背景与问题",
            min_items=1,
            max_items=3,
            hint="三句话交代清楚，评委已经看过摘要",
            placeholders=("（待补充：要解决的问题）",),
        ),
        TemplateSection(
            title="研究方法",
            min_items=2,
            max_items=4,
            hint="只讲方法与判据，不讲实现细节",
            placeholders=("（待补充：技术路线）", "（待补充：验证方式）"),
        ),
        TemplateSection(
            title="主要结果",
            min_items=3,
            max_items=6,
            hint="每张图配一句结论，数据要有对照（不只有最优那一组）",
            placeholders=(
                "（待补充：结果一，含数据）",
                "（待补充：结果二，含对照）",
            ),
        ),
        TemplateSection(
            title="结论与创新点",
            min_items=2,
            max_items=4,
            hint="结论只写被数据支持的；创新点要与开题时的承诺对齐",
            placeholders=("（待补充：主要结论）", "（待补充：创新点）"),
        ),
        TemplateSection(
            title="不足与展望",
            min_items=1,
            max_items=3,
            hint="主动说出局限，比被评委问出来好；每条局限配一句改进方向",
            placeholders=("（待补充：本研究的局限）",),
        ),
    ),
)


#: 全部模板。顺序即前端下拉顺序。
TEMPLATES: tuple[Template, ...] = (GROUP_MEETING, PROPOSAL, DEFENSE)


def resolve(template_id: str | None) -> Template | None:
    """按 id 取模板；空 / 未知 id 返回 `None`（表示「自由大纲，不套模板」）。

    ## 为什么未知 id 返回 None 而不是报 400

    返回 None 的后果是「按用户自己的大纲走」，那是安全降级；
    报 400 会让一次本可以成功的导出因为「模板名拼错」直接失败。
    接口层会把实际用的模板写进审计，排查时能查到。
    """
    wanted = (template_id or "").strip().lower()
    if wanted == "":
        return None
    for template in TEMPLATES:
        if template.id == wanted:
            return template
    return None


def skeleton_sections(template: Template) -> list[tuple[str, list[str]]]:
    """把模板展开成 `[(节标题, 占位条目)]`，供「空大纲生成骨架」用。

    占位条目带中文括号：用户一眼能看出这是待填的，不会误以为已完成。
    """
    return [(section.title, list(section.placeholders)) for section in template.sections]


def merge_missing(
    template: Template, existing_titles: list[str]
) -> list[tuple[str, list[str]]]:
    """返回模板里**用户还没写**的节（用于「补全缺失章节」提示）。

    ## 标题匹配用「包含」而不是「相等」

    用户会把「研究背景与意义」写成「研究背景」或「一、研究背景及意义」。
    精确相等会把它们全判成「缺」，于是提示「缺 6 节」——而用户其实写了 5 节。
    用「模板标题的前 4 个字出现在用户标题里」判断，比模糊匹配稳。

    4 字是按中文节标题的常见长度取的经验值：「研究背景」4 字、
    「研究方法」4 字。取 2 字会误判（「研究」到处都是）。
    """
    normalized = [t.strip() for t in existing_titles if t.strip()]
    missing: list[tuple[str, list[str]]] = []
    for section in template.sections:
        key = section.title[:4]
        if any(key in title for title in normalized):
            continue
        missing.append((section.title, list(section.placeholders)))
    return missing


def options() -> list[dict[str, object]]:
    """给前端的模板清单（含节结构预览）。"""
    return [
        {
            "id": t.id,
            "label": t.label,
            "hint": t.hint,
            "minutes": t.minutes,
            "sections": [
                {
                    "title": s.title,
                    "min_items": s.min_items,
                    "max_items": s.max_items,
                    "hint": s.hint,
                }
                for s in t.sections
            ],
        }
        for t in TEMPLATES
    ]
