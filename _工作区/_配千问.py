"""把阿里云百炼（云端千问）配进 backend/.env 并做静态自检。

## 为什么要有这个脚本

三个原因，都不是为了省事：

1. **不能让配置停在「半截」状态**。实测：只要 `BASE_URL` 和 `MODEL` 有值，
   provider 就会被列进 `list_providers()` —— **`API_KEY` 是空的不影响它入选**。
   而 `/vision/ask` 取「列表里第一个支持视觉的」，所以把 qwen-cloud 排第一位
   但 Key 留空，识图会走它然后 401，**比不配更糟**。
   这个脚本一次性写完四行，不留中间态。

2. **Key 不该出现在对话记录里**。用 getpass 从键盘读，不显示、不落盘到日志、
   不进 shell 历史。比「把 Key 贴给 AI」安全。

3. **必须把 qwen-cloud 排在第一位**。`/vision/ask` 没有 `provider_id` 参数，
   它取「`LLM_PROVIDERS` 里第一个支持视觉的」。`deepseek-flash` 也支持视觉，
   排在前面的话千问永远用不上，且接口不会给任何提示。

## 用法

```bash
cd C:/Users/Huajixia-Li/Desktop/IMUFE_SR_Agent
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_配千问.py
```

跑完它会告诉你「下一步找谁」——重启后端与联网验证由 AI 做，
脚本只负责改配置 + 静态自检（不联网，不需要 Key 真的有效）。

## 幂等

重复跑会覆盖上次写的四行，不会重复追加。改之前自动备份成
`backend/.env.bak-<日期时间>`。
"""

from __future__ import annotations

import getpass
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / "backend" / ".env"

# 云端千问的四行配置。模型选型理由见 _待办_三项操作清单.md 的「2b」节：
# qwen3.7-plus 视觉能力强于 Flash 档、非预览版、一次识图几分钱。
BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
MODEL = "qwen3.7-plus"
LABEL = "千问（云端百炼）"
PROVIDER_ID = "qwen-cloud"
PREFIX = "LLM_QWEN_CLOUD"

# 期望的 provider 顺序：千问必须第一（识图才会用它）
WANT_ORDER = ["qwen-cloud", "deepseek-flash", "deepseek-pro"]


def read_env() -> str:
    if not ENV.exists():
        print(f"✗ 找不到 {ENV}")
        print("  先跑一次 start-demo.bat，它会根据 .env.example 生成 .env")
        sys.exit(1)
    return ENV.read_text(encoding="utf-8")


def update_providers(text: str) -> tuple[str, str]:
    """把 LLM_PROVIDERS 改成期望顺序，保留原有的其它 provider。"""
    match = re.search(r"^LLM_PROVIDERS=(.*)$", text, re.MULTILINE)
    if match is None:
        # 没有这一行：在 legacy LLM_MODEL 块之后插入
        anchor = re.search(r"^LLM_MODEL=.*$", text, re.MULTILINE)
        line = "LLM_PROVIDERS=" + ",".join(WANT_ORDER)
        if anchor is None:
            return text + "\n" + line + "\n", line
        pos = anchor.end()
        return text[:pos] + "\n" + line + text[pos:], line

    old = match.group(1).strip()
    others = [p.strip() for p in old.split(",") if p.strip()]
    # 期望顺序在前，其余保持原顺序追加在后
    ordered = list(WANT_ORDER)
    for item in others:
        if item not in ordered:
            ordered.append(item)
    line = "LLM_PROVIDERS=" + ",".join(ordered)
    # 只替换这一行的值，不动其它行
    start = match.start(1)
    end = match.end(1)
    return text[:start] + ",".join(ordered) + text[end:], line


def upsert_block(text: str, api_key: str) -> str:
    """写入/覆盖 qwen-cloud 的配置块。已存在则整块替换。"""
    block = (
        f"# ---- 云端千问（百炼，B1）----\n"
        f"# 模型 {MODEL}：官方 2026-11 起 Plus/Max/Flash 三档都收图像输入，\n"
        f"# 不必再为识图专门选 VL 模型。选型理由见 _工作区/_待办_三项操作清单.md 2b 节。\n"
        f"{PREFIX}_BASE_URL={BASE_URL}\n"
        f"{PREFIX}_MODEL={MODEL}\n"
        f"{PREFIX}_API_KEY={api_key}\n"
        f"{PREFIX}_LABEL={LABEL}\n"
    )

    # 已在文件里就整块替换（从注释行到 LABEL 行）
    pattern = re.compile(
        rf"(?:^# ---- 云端千问[^\n]*\n)?"
        rf"(?:^#.*\n)*?"
        rf"^{PREFIX}_BASE_URL=.*?\n"
        rf"^{PREFIX}_MODEL=.*?\n"
        rf"^{PREFIX}_API_KEY=.*?\n"
        rf"^{PREFIX}_LABEL=.*?\n",
        re.MULTILINE,
    )
    if pattern.search(text):
        return pattern.sub(block, text, count=1)
    sep = "" if text.endswith("\n") else "\n"
    return text.rstrip("\n") + "\n\n" + block


def static_check(env_text: str) -> bool:
    """改完后用真实解析逻辑自检：provider 是否入选、视觉是否判定支持、顺序对不对。

    不联网 —— 这里只验「配置写对了没」，Key 是否有效要靠后面的真调用。
    """
    sys.path.insert(0, str(ROOT / "backend"))

    # 解析 .env 成 dict，喂给 provider 解析器。
    # 不能用 os.environ：pydantic-settings 不会把 .env 写回环境变量。
    values: dict[str, str] = {}
    for raw in env_text.splitlines():
        line = raw.strip()
        if not raw or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values.setdefault(key.strip(), value.strip())

    import app.services.llm_providers as lp

    original = lp._env_map
    lp._env_map = lambda: values
    try:
        providers = lp.list_providers()
        ids = [p.id for p in providers]
        print("\n--- 静态自检 ---")
        ok = True

        if PROVIDER_ID not in ids:
            print(f"✗ {PROVIDER_ID} 没被解析出来（检查 BASE_URL / MODEL 是否为空）")
            return False
        print(f"✓ {PROVIDER_ID} 已入选模型列表")
        print(f"  模型顺序：{' → '.join(ids)}")

        if ids[0] != PROVIDER_ID:
            print(f"✗ {PROVIDER_ID} 不在第一位 —— 识图会被 {ids[0]} 抢走")
            ok = False
        else:
            print(f"✓ {PROVIDER_ID} 在第一位，识图会用它")

        mine = next(p for p in providers if p.id == PROVIDER_ID)
        if not mine.api_key:
            print("✗ API_KEY 是空的 —— 调用会 401，且它已排在第一位，识图会直接失败")
            ok = False
        else:
            masked = mine.api_key[:6] + "..." + mine.api_key[-4:] if len(mine.api_key) > 12 else "***"
            print(f"✓ API_KEY 已写入（{masked}）")

        if not mine.supports_vision:
            print("✗ 被判成不支持视觉 —— 模型名是不是填错了？")
            ok = False
        else:
            print(f"✓ 视觉能力判定为支持（{mine.model}）")

        if lp.get_vision_provider(None).id != PROVIDER_ID:
            print("✗ 识图实际不会用千问，仍有别的 provider 排在前面")
            ok = False
        return ok
    finally:
        lp._env_map = original


def check_key_shape(api_key: str) -> str | None:
    """写入前先看 Key 的形态对不对。返回 None 表示通过，否则返回错误说明。

    ## 为什么必须有这一步（实测踩过）

    第一次配的时候，粘进来的是一段 **808 字符**、`sk-ws-` 开头、
    内含 7 处 `sk-` 和大量 `.` 的内容 —— 明显不是 Key，但脚本照写不误，
    结果是「配置成功 + 自检通过 + 真调用 401」。自检只查了「有没有值」，
    没查「像不像」。

    ## 百炼 Key 的实际形态（2026-11 官方文档）

    | 前缀 | 套餐 | 长度 |
    |---|---|---|
    | `sk-` | 按量付费（**我们用这个**） | 约 35（`sk-` + 32 位字母数字） |
    | `sk-sp-` | Token Plan / Coding Plan | 更长，且**必须配专属 Base URL** |

    `sk-ws-` 不在任何官方格式里。
    """
    if not api_key.startswith("sk-"):
        return (
            f"不是 sk- 开头（实际以 {api_key[:6]!r} 开头）。\n"
            "  百炼的 API Key 一定以 sk- 开头。可能复制到了别的东西（AccessKey、URL、页面文字）。"
        )
    if api_key.startswith("sk-sp-"):
        return (
            "这是 Token Plan / Coding Plan 的专属 Key（sk-sp- 开头），\n"
            "  它必须配 https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1\n"
            "  而不是按量付费的 dashscope.aliyuncs.com。\n"
            "  本项目按「按量付费」配置 —— 请换成 sk- 开头的通用 Key，\n"
            "  或者告诉我，我把 BASE_URL 一起改掉。"
        )
    # 长度：官方约 35。放宽到 30—64 容错，超出就是粘错了
    if not 30 <= len(api_key) <= 64:
        hint = ""
        if len(api_key) > 64:
            hint = (
                f"\n  粘了 {len(api_key)} 个字符，正常只有一个 Key（约 35 个）。\n"
                "  多半是复制时多选了页面上的其它文字。"
            )
        return f"长度异常：{len(api_key)} 个字符（正常 30—64，约 35）。{hint}"
    bad = sorted({c for c in api_key if not (c.isalnum() or c in "-_")})
    if bad:
        shown = " ".join(repr(c) for c in bad[:6])
        return (
            f"含不该出现的字符：{shown}\n"
            "  正常 Key 只有字母、数字、`-`。出现 `.`、空格、中文都说明粘错了。"
        )
    return None


def mask(key: str) -> str:
    """只露头尾，用于回显确认「是不是这一把」。"""
    if len(key) <= 12:
        return "***"
    return f"{key[:6]}...{key[-4:]}"


def main() -> None:
    print("=" * 58)
    print("配置阿里云百炼 · 云端千问")
    print("=" * 58)

    text = read_env()

    print("\n请粘贴百炼 API Key（sk- 开头，约 35 个字符）。直接回车取消。")
    print("从这拿：https://bailian.console.aliyun.com → 右上头像 → API-KEY 管理")
    print("  注意：要「API-KEY」页里的那一条，不是 AccessKey，也不是订阅页的 sk-sp-")
    api_key = getpass.getpass("API Key: ").strip()

    if not api_key:
        print("已取消，未改动任何文件。")
        return

    problem = check_key_shape(api_key)
    if problem:
        print(f"\n✗ Key 形态不对，**未写入任何文件**。\n  {problem}")
        print("\n正确做法：回到「API-KEY 管理」页，只选中 sk- 之后那一串（约 32 个字符），")
        print("          不要带上任何标签、说明文字或换行。")
        sys.exit(1)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = ENV.with_name(f".env.bak-{stamp}")
    backup.write_text(text, encoding="utf-8")
    print(f"\n已备份 → {backup.name}")

    new_text, providers_line = update_providers(text)
    new_text = upsert_block(new_text, api_key)
    ENV.write_text(new_text, encoding="utf-8")

    print(f"✓ 已写入 {ENV.relative_to(ROOT)}")
    print(f"  {providers_line}")
    print(f"  {PREFIX}_MODEL={MODEL}")

    if not static_check(new_text):
        print("\n" + "=" * 58)
        print("✗ 自检未通过。原文件已备份，可随时还原：")
        print(f"  copy backend\\.env.bak-{stamp} backend\\.env")
        sys.exit(1)

    print("\n" + "=" * 58)
    print("✓ 配置完成且静态自检通过")
    print("=" * 58)
    print("\n下一步（由 AI 做，你只要说一声「配好了」）：")
    print("  1. 重启后端（改 .env 不重启不生效）")
    print("  2. 联网验证：模型列表 / 文本对比 / 真发一张图识图")
    print("\n想自己先看一眼也有一条命令：")
    print("  浏览器打开 http://127.0.0.1:8000/llm-compare ，模型下拉里应出现「千问（云端百炼）」")


if __name__ == "__main__":
    main()
