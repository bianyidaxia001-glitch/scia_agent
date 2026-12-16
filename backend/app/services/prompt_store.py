"""提示词文件加载（S4-1）。

## 为什么把提示词搬出代码

换模型 / 换学科方向时调提示词，改一行文案就得改 `.py` 再重启。演示现场更难受：
需求方说「把这段改成更强调可复现性」，改代码、重启、等 20 秒。

现在模板正文放在 `backend/app/prompts/*.md`，**按文件 mtime 判断是否重读** ——
编辑器一保存，下一次请求就用新文案，不用重启、不用 reload。

## 两条约定

1. **文件名即坐标**：`{task}.{role}.md`（如 `qa.system.md`），按「任务 + 角色」定位；
2. **按模型覆写**：`{task}.{role}.{model}.md`（如 `qa.system.qwen2.5-3b.md`）优先于基础文件。

模型名里 `/` `:` `.` 这些字符会进文件名，统一 slug 成 `-`，保证跨平台可读。

## 文件格式

```
---
task: qa
role: system
version: qa-v3
---
提示词正文……
```

front-matter 只用来给 `/llm/prompts` 报「这一版是什么版本」，正文才是模板本身。
**front-matter 不会参与格式化**，所以 `{{ }}` 的转义照旧由 `str.format()` 处理。
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

#: 提示词目录。`SCIA_PROMPT_DIR` 可指向别处（异地部署 / 现场临时换一套文案）。
PROMPT_DIR = Path(
    os.environ.get("SCIA_PROMPT_DIR")
    or (Path(__file__).resolve().parent.parent / "prompts")
)


@dataclass(frozen=True, slots=True)
class TaskSpec:
    """一个提示词任务：标签 + 有哪些角色。"""

    task: str
    label: str
    roles: tuple[str, ...]
    note: str = ""


#: 全部任务。新增任务要同时加 md 文件，`test_prompts.py` 会校验文件是否齐。
TASKS: dict[str, TaskSpec] = {
    "review": TaskSpec("review", "文献综述生成", ("system", "user")),
    "review-extract": TaskSpec("review-extract", "综述抽取表（文献 × 维度）", ("system", "user")),
    # P1：文献矩阵（独立于综述，只读摘要；5 个内容维度）
    "matrix-extract": TaskSpec("matrix-extract", "文献矩阵（文献 × 维度）", ("system", "user")),
    # P2：答辩模拟（按论文/综述内容推演 15 个答辩问题）
    "defense": TaskSpec("defense", "答辩模拟（推演答辩问题）", ("system", "user")),
    "review-section": TaskSpec("review-section", "综述分节撰写（B4-4）", ("system", "user")),
    "idea": TaskSpec("idea", "选题 Idea 生成", ("system", "user")),
    "query-expansion": TaskSpec("query-expansion", "中文提问→英文关键词", ("system", "user")),
    "qa": TaskSpec("qa", "知识库问答", ("system", "user")),
    "qa-title": TaskSpec("qa-title", "会话标题生成", ("system", "user")),
    "qa-search-query": TaskSpec("qa-search-query", "联网检索词改写", ("system", "user")),
    "qa-resolve-reference": TaskSpec("qa-resolve-reference", "多轮指代消解", ("system", "user")),
    # B9-4：通用本体抽取（任何学科，靠 LLM）。类型与谓词清单由代码注入，
    # 不在 md 里复制一份 —— 两处维护必然分叉。
    "generic-extract": TaskSpec("generic-extract", "通用实体关系抽取（B9）", ("system", "user")),
    # B9-7：学科判定。候选清单同样由代码注入。
    "subject-detect": TaskSpec("subject-detect", "文献学科判定（B9-7）", ("system", "user")),
}

#: 路径 → (mtime_ns, 字节数, (front-matter, 正文))。文件没变就不重读。
_CACHE: dict[Path, tuple[int, int, tuple[dict[str, str], str]]] = {}


class PromptNotFound(Exception):
    """模板文件不存在。**不静默兜底成代码里的旧文案** —— 那样改了文件没生效很难发现。"""


def _slug(model: str) -> str:
    """模型名 → 文件名片段：`qwen2.5:3b` → `qwen2-5-3b`。"""
    return re.sub(r"[^0-9a-zA-Z._-]+", "-", model.strip()).strip("-").lower()


def file_of(task: str, role: str, model: str | None = None) -> Path:
    """算出模板文件路径（不判断存在）。"""
    if task not in TASKS:
        raise KeyError(f"未知提示词任务：{task}")
    if role not in TASKS[task].roles:
        raise KeyError(f"任务 {task} 没有角色 {role}")
    stem = f"{task}.{role}"
    if model:
        stem = f"{stem}.{_slug(model)}"
    return PROMPT_DIR / f"{stem}.md"


def _split_front_matter(text: str) -> tuple[dict[str, str], str]:
    """拆 front-matter。没写就不拆 —— 整份文件都当正文。"""
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    meta: dict[str, str] = {}
    for line in parts[1].splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    return meta, parts[2].lstrip("\r\n")


def _read(path: Path) -> tuple[dict[str, str], str] | None:
    """读文件并带 mtime 缓存。文件不存在返回 None。"""
    try:
        stat = path.stat()
    except OSError:
        _CACHE.pop(path, None)
        return None
    hit = _CACHE.get(path)
    if hit and hit[0] == stat.st_mtime_ns and hit[1] == stat.st_size:
        return hit[2]
    text = path.read_text(encoding="utf-8")
    meta, body = _split_front_matter(text)
    payload = (meta, body)
    _CACHE[path] = (stat.st_mtime_ns, stat.st_size, payload)
    return payload


def load(task: str, role: str, *, model: str | None = None) -> str:
    """取模板正文。优先 `task.role.model.md`，其次 `task.role.md`。

    每次调用都 stat 一次文件：这就是热加载的全部实现 —— 不做定时器、不做文件监听，
    因为提示词读取本来就在「发一次 LLM 请求」的链路上，多一次 stat 可以忽略。
    """
    if model:
        override = _read(file_of(task, role, model))
        if override is not None:
            logger.debug("提示词使用模型覆写：%s / %s / %s", task, role, model)
            return override[1]
    payload = _read(file_of(task, role))
    if payload is None:
        raise PromptNotFound(f"提示词文件缺失：{file_of(task, role)}")
    return payload[1]


def meta_of(task: str, role: str, *, model: str | None = None) -> dict[str, str]:
    payload = _read(file_of(task, role, model))
    return payload[0] if payload else {}


def version_of(task: str) -> str:
    """任务版本号（写在 system 模板的 front-matter 里）。缺失时返回 `unknown`。"""
    meta = meta_of(task, "system")
    return meta.get("version") or meta_of(task, "user").get("version") or "unknown"


def _describe(task: str, role: str) -> dict[str, object]:
    path = file_of(task, role)
    payload = _read(path)
    if payload is None:
        return {"role": role, "file": path.name, "exists": False, "chars": 0, "updated_at": None}
    stat = path.stat()
    return {
        "role": role,
        "file": path.name,
        "exists": True,
        "chars": len(payload[1]),
        "updated_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
    }


def overrides_of(task: str) -> list[dict[str, object]]:
    """该任务下所有「按模型覆写」的文件（`task.role.<model>.md`）。"""
    pattern = re.compile(rf"^{re.escape(task)}\.({'|'.join(TASKS[task].roles)})\.(.+)\.md$")
    found: list[dict[str, object]] = []
    if not PROMPT_DIR.is_dir():
        return found
    for path in sorted(PROMPT_DIR.glob(f"{task}.*.md")):
        match = pattern.match(path.name)
        if not match:
            continue
        found.append(
            {
                "role": match.group(1),
                "model": match.group(2),
                "file": path.name,
                "chars": len(path.read_text(encoding="utf-8")),
            }
        )
    return found


def entries() -> list[dict[str, object]]:
    """给 `GET /llm/prompts` 用的清单。"""
    out: list[dict[str, object]] = []
    for spec in TASKS.values():
        out.append(
            {
                "task": spec.task,
                "label": spec.label,
                "version": version_of(spec.task),
                "files": [_describe(spec.task, role) for role in spec.roles],
                "overrides": overrides_of(spec.task),
            }
        )
    return out


def reload() -> int:
    """清空缓存，返回清掉的条目数。文件被删/换目录后用它，不必重启。"""
    count = len(_CACHE)
    _CACHE.clear()
    logger.info("提示词缓存已清空（%d 条）", count)
    return count
