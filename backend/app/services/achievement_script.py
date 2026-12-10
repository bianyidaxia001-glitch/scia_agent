"""组会讲解稿生成（AC-01）。

## 为什么单独一个模块

生成讲解稿要先把一批分散的记录（综述 / 实验 / 图表 / 论文）压成一段
「有上下文的材料」再喂给模型，这一步有明确的取舍（见下方 `build_material`）。
塞进 `achievement.py`（原本只管增删改查与排序）会让那个模块变得难以测试。

## 诚实性要求（与项目其他生成功能一致）

1. **素材不足就明说**：一项成果都没有时直接拒绝，不生成一篇空话稿；
2. **不许编数字**：prompt 里明确禁止补充素材中没有的数值、期刊名、指标；
3. **标注每条讲了什么**：返回里带 `highlights`，说明这段稿子覆盖了哪几项成果，
   用户能一眼看出有没有漏讲；
4. **时长按中文语速估算**：组会汇报按 220 字/分钟，返回预估时长供排期用。
   不写成「约 3 分钟」这种笼统说法——用户排 5 分钟发言时需要一个能算的数。
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.achievement_script import AchievementScript
from app.models.user import User, UserRole
from app.services import project_scope
from app.services.llm_json import LLMJsonError, extract_structured

logger = logging.getLogger(__name__)

#: 中文口头汇报语速。220 字/分钟是偏慢的正式汇报速度（日常说话约 260-300）。
CHARS_PER_MINUTE = 220

#: 喂给模型的单项成果描述上限。太长会挤占上下文，且组会稿用不到细节。
_MAX_ITEM_CHARS = 400

#: 最多取多少项。组会汇报讲不完几十项，多了模型也会开始注水。
MAX_ITEMS = 12

_SCHEMA = {
    "type": "object",
    "properties": {
        "script": {
            "type": "string",
            "description": "完整的讲解稿正文，口语化，可直接照读；分段用换行分隔",
        },
        "highlights": {
            "type": "array",
            "items": {"type": "string"},
            "description": "这份稿子依次讲了哪几块内容，每条 8 字以内",
        },
        "opening": {
            "type": "string",
            "description": "开场那一句，单独给出，便于用户快速调整",
        },
    },
    "required": ["script", "highlights"],
}

_INSTRUCTION = (
    "你是帮研究生准备组会汇报的助手。根据给出的科研成果清单，写一份可以直接照读的"
    "中文讲解稿。要求：\n"
    "1. 口语化，用「我们」「这个实验」这类说法，不要书面报告的腔调；\n"
    "2. **只能使用清单里出现的数字和事实**。清单没给的数值、期刊、指标一律不许编，"
    "宁可少讲一句也不要补充没依据的内容；\n"
    "3. 按「为什么做 → 做了什么 → 得到什么 → 下一步」的顺序组织，"
    "但不要把这四个词写进稿子；\n"
    "4. 篇幅控制在 400-700 字，讲完约 2-3 分钟；\n"
    "5. highlights 按顺序列出稿子讲了哪几块，每条不超过 8 个字；\n"
    "6. opening 单独给出开场那一句。"
)


class ScriptError(Exception):
    """讲解稿生成失败的统一异常，由接口层翻译成 HTTP 状态码。"""

    def __init__(self, message: str, *, kind: str = "unknown") -> None:
        super().__init__(message)
        self.kind = kind


#: 阶段名（job 浮窗显示「2/3 · 生成讲解稿」）。三步都是真实存在的步骤，
#: 不是为了凑进度条：准备素材要查库、写稿要调模型、保存要落新行。
SCRIPT_STAGES = ["准备成果素材", "生成讲解稿", "保存版本"]

#: ScriptError.kind → 业务错误码。job 与同步接口共用这一份，
#: 两边码不一致的话，前端「去配置模型」的分支只会在其中一条链路上生效。
_KIND_TO_CODE: dict[str, str] = {
    "empty": "NO_ACHIEVEMENT",
    "not_configured": "MODEL_NOT_CONFIGURED",
    "network": "LLM_CALL_FAILED",
}


def error_code(kind: str) -> str:
    """ScriptError.kind → 业务错误码（未知一律 SCRIPT_FAILED）。"""
    return _KIND_TO_CODE.get(kind, "SCRIPT_FAILED")


#: 业务错误码 → HTTP 状态码
_CODE_TO_STATUS: dict[str, int] = {
    "NO_ACHIEVEMENT": 400,
    "MODEL_NOT_CONFIGURED": 503,
    "LLM_CALL_FAILED": 504,
    "SCRIPT_FAILED": 502,
}


def error_status(code: str) -> int:
    """业务错误码 → HTTP 状态码。未知一律 500（不伪装成 4xx）。"""
    return _CODE_TO_STATUS.get(code, 500)


def as_api_error(exc: ScriptError):
    """ScriptError → ApiError。接口层与 job handler 都走这一个翻译。"""
    from app.core.errors import ApiError

    code = error_code(exc.kind)
    return ApiError(error_status(code), code, str(exc))


def estimate_minutes(script: str) -> float:
    """按字数估算口播时长（分钟），保留一位小数。

    只数非空白字符：换行和缩进不占说话时间。
    """
    chars = len("".join(script.split()))
    return round(chars / CHARS_PER_MINUTE, 1)


def build_material(items: list[dict]) -> list[dict]:
    """把成果清单压成喂给模型的结构。

    只保留「讲得出来」的字段：标题、类型、说明、关键指标。
    `figure_key` / `display_order` 这类实现细节不进去——模型看到会试图描述文件路径。
    """
    material: list[dict] = []
    for item in items[:MAX_ITEMS]:
        description = (item.get("description") or "").strip()
        row = {
            "类型": item.get("kind_label") or item.get("kind") or "成果",
            "标题": (item.get("title") or "").strip(),
            "说明": description[:_MAX_ITEM_CHARS],
        }
        highlights = item.get("highlights") or []
        if highlights:
            # 指标是汇报里最容易被追问的部分，原样带上，不让模型自己算
            row["关键指标"] = [
                f"{h.get('label', '')}:{h.get('value', '')}"
                + (f"（出处：{h['source']}）" if h.get("source") else "")
                for h in highlights
                if isinstance(h, dict)
            ][:6]
        material.append(row)
    return material


def generate_script(items: list[dict], *, focus: str = "") -> tuple[str, list[str], str, str]:
    """生成讲解稿。

    Returns:
        (script, highlights, opening, model_name)

    Raises:
        ScriptError: 素材为空 / 模型未配置 / 网络失败 / 输出不合规
    """
    if not items:
        raise ScriptError(
            "还没有可讲的成果。先在成果页添加论文、实验或图表，再来生成讲解稿。",
            kind="empty",
        )

    material = build_material(items)
    payload: dict = {"科研成果清单": material}
    if focus.strip():
        payload["本次汇报重点"] = focus.strip()[:200]

    try:
        data, model = extract_structured(
            instruction=_INSTRUCTION,
            payload=payload,
            schema=_SCHEMA,
            # 讲解稿要一点变化，0.2 会写出三段几乎一样的开头
            temperature=0.4,
        )
    except LLMJsonError as exc:
        raise ScriptError(f"讲解稿生成失败：{exc}", kind=exc.kind) from exc

    script = str(data.get("script") or "").strip()
    if not script:
        raise ScriptError("模型返回了空稿子，请重试", kind="empty_output")

    highlights = [str(h).strip() for h in data.get("highlights") or [] if str(h).strip()]

    # opening 是正文第一段开头那句话，模型会把同一句再说一遍。
    # 若原样返回，前端既在「开场」框显示一次、又在正文里显示一次，
    # 用户照读时会把开场白念两遍。这里把它从正文里剥掉。
    raw_opening = str(data.get("opening") or "").strip()
    opening = raw_opening
    if opening:
        body_lines = script.split("\n", 1)
        first, rest = body_lines[0].strip(), (body_lines[1] if len(body_lines) > 1 else "")
        if first.startswith(opening):
            # 第一行以开场句开头 → 把开场句从第一行切掉，剩下的当正文
            remainder = first[len(opening):].lstrip("，,。.；; ")
            script = ("\n" + rest.lstrip("\n")) if not remainder else (remainder + "\n" + rest.lstrip("\n"))
            script = script.strip()
        elif opening.startswith(first) and first:
            # 开场句比第一行还长（模型把整段塞进 opening）→ 只留第一段之后的
            script = rest.strip() or script

    logger.info(
        "讲解稿生成完成 素材=%d 项 字数=%d 模型=%s", len(material), len(script), model
    )
    return script, highlights[:MAX_ITEMS], opening, model


# ---------------------------------------------------------------------------
# 落库（B5-25）
# ---------------------------------------------------------------------------


def material_from_achievements(items: list) -> list[dict]:
    """ORM 成果 → 喂给 `build_material` 的中间形态。

    抽成函数是因为它有两个调用方（同步接口与 job handler）。留在接口层里
    各写一份的话，两边字段迟早漂移 —— 而漂移的症状是「后台生成的稿子
    比同步生成的少讲了指标」，用户很难察觉。
    """
    from app.services import achievement as achievement_service

    return [
        {
            "kind": item.kind,
            "kind_label": achievement_service.KIND_LABELS.get(item.kind, item.kind),
            "title": item.title,
            "description": item.description,
            "highlights": item.highlights or [],
        }
        for item in items
    ]


def make_title(covered_count: int) -> str:
    """生成一句能区分版本的标题。

    **刻意不带时间**：后端只有 UTC，写进标题会变成「20:20 生成的稿子
    显示 12:20」，用户第一反应是「这不是我那次」。时间由前端按本地时区
    用 `created_at` 渲染（`relativeTime`），口径与全站其他列表一致。
    """
    return f"组会讲解稿 · {covered_count} 项成果"


def save_script(
    db: Session,
    *,
    owner: User,
    project_id: uuid.UUID | None,
    focus: str,
    only_include_in_ppt: bool,
    script: str,
    highlights: list[str],
    opening: str,
    model: str,
    covered_count: int,
    sources: list[str] | None = None,
) -> AchievementScript:
    """把一次生成结果落成新的一行（**不覆盖旧版本**）。

    一次生成 = 一行，这是「3 版并存」的全部实现。旧实现里前端只留一个
    `scriptResult` ref，换一版就丢上一版。
    """
    row = AchievementScript(
        owner_id=owner.id,
        project_id=project_id,
        title=make_title(covered_count),
        focus=(focus or "").strip()[:200],
        only_include_in_ppt=only_include_in_ppt,
        script=script,
        opening=opening,
        highlights=highlights,
        char_count=len("".join(script.split())),
        estimated_minutes=estimate_minutes(script),
        covered_count=covered_count,
        model=model or None,
        # `sources=None` → 旧路径（从看板取），这一版没有"用户勾选的材料"可记。
        # 传了列表就原样存（哪怕是空列表：那是"勾了但装配后为空"这种异常态的痕迹）。
        sources=sources,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _visible_condition(user: User):
    """可见范围：管理员全部，其余仅本人（与综述同一口径）。"""
    if user.role == UserRole.admin.value:
        return None
    return AchievementScript.owner_id == user.id


def list_scripts(
    db: Session,
    user: User,
    *,
    project_id: uuid.UUID | None = None,
    uncategorized: bool = False,
    limit: int = 50,
) -> list[AchievementScript]:
    """我的稿子，按创建时间倒序。支持课题三态过滤。"""
    stmt = select(AchievementScript)
    condition = _visible_condition(user)
    if condition is not None:
        stmt = stmt.where(condition)

    pid, only_unc = project_scope.resolve_project_scope(
        project_id=project_id, uncategorized=uncategorized
    )
    if pid is not None:
        stmt = stmt.where(AchievementScript.project_id == pid)
    elif only_unc:
        stmt = stmt.where(AchievementScript.project_id.is_(None))

    return list(
        db.scalars(stmt.order_by(AchievementScript.created_at.desc()).limit(limit)).all()
    )


def get_script(
    db: Session, script_id: uuid.UUID, user: User
) -> AchievementScript | None:
    """按 id 取，**只返回可见的**。别人的返回 None（不区分「不存在」）。

    **读**：只取展示用的版本，写路径是 `create_script`。
    """
    stmt = select(AchievementScript).where(AchievementScript.id == script_id)
    condition = _visible_condition(user)
    if condition is not None:
        stmt = stmt.where(condition)
    return db.scalar(stmt)


def delete_script(db: Session, row: AchievementScript) -> None:
    """删除一个版本。删掉就是删掉 —— 稿子是生成产物，不做软删除。"""
    db.delete(row)
    db.commit()
