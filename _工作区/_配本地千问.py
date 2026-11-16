"""把本地 Ollama 千问配进 backend/.env，并做静态自检。

## 什么时候跑

**先 `ollama pull` 完成、`ollama list` 能看到模型之后**再跑这个。
模型没拉就配进 .env，`/llm/compare` 会报 model not found ——
而那时你以为「配置错了」，实际是顺序反了。

## 为什么单独一个脚本（而不是手改 .env）

三处容易出错的地方，脚本一次性处理掉：

1. **`LLM_PROVIDERS` 的插入位置**。`/vision/ask` 取「列表里第一个支持视觉的
   provider」。本地模型虽然也能识图，但它慢十几倍（首次加载 6 GB 进显存要十几秒），
   所以 `local-qwen` 必须排在 `qwen-cloud` **之后**、不能抢走识图。
   和 B1 的要求正好相反 —— B1 要把 qwen-cloud 排第一，B2 要把 local-qwen 排第二。

2. **`BASE_URL` 必须带 `/v1`**。Ollama 的 OpenAI 兼容层在 `/v1` 下，
   填 `http://127.0.0.1:11434` 会 404。

3. **幂等**。重复跑只覆盖那四行，不会重复追加。

## 用法

```bash
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_配本地千问.py
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_配本地千问.py --model qwen3:8b
```

`--model` 不传则用默认的 `qwen3-vl:8b-instruct`。
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / "backend" / ".env"

PROVIDER_ID = "local-qwen"
PREFIX = "LLM_LOCAL_QWEN"
BASE_URL = "http://127.0.0.1:11434/v1"
LABEL = "千问（本地 Ollama）"
OLLAMA = "http://127.0.0.1:11434"

# 期望顺序：云端千问第一（负责识图），本地第二（参与对比但不抢识图）
WANT_ORDER = ["qwen-cloud", PROVIDER_ID, "deepseek-flash", "deepseek-pro"]


def probe_ollama() -> tuple[bool, list[str]]:
    """确认 Ollama 在跑，并列出已下载的模型。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{OLLAMA}/api/tags", timeout=8) as resp:
            data = __import__("json").loads(resp.read().decode())
        names = [m.get("name", "") for m in data.get("models", [])]
        return True, names
    except (urllib.error.URLError, OSError) as exc:
        print(f"✗ 连不上 Ollama（{OLLAMA}）：{exc}")
        print("  检查：托盘里有没有羊驼图标 / 浏览器开 http://127.0.0.1:11434 应显示 Ollama is running")
        return False, []
    except ValueError:
        print("✗ Ollama 有响应但不是预期 JSON，版本可能太老")
        return False, []


def update_providers(text: str) -> str:
    """把 local-qwen 插到 qwen-cloud 之后。"""
    match = re.search(r"^LLM_PROVIDERS=(.*)$", text, re.MULTILINE)
    if match is None:
        raise SystemExit("✗ .env 里没有 LLM_PROVIDERS 行，先确认 B1 配过")

    others = [p.strip() for p in match.group(1).split(",") if p.strip()]
    ordered = [p for p in WANT_ORDER if p in others or p == PROVIDER_ID]
    for item in others:
        if item not in ordered:
            ordered.append(item)

    start, end = match.start(1), match.end(1)
    return text[:start] + ",".join(ordered) + text[end:]


def upsert_block(text: str, model: str) -> str:
    block = (
        f"# ---- 本地千问（Ollama，B2）----\n"
        f"# 模型 {model}：12 GB 显存能全量上卡。用 -instruct 后缀，\n"
        f"# 因为 Ollama 上不带后缀的 qwen3-vl:8b 会解析成 Thinking 变体，\n"
        f"# 会先吐一大段推理，对比表里那栏又慢又长。\n"
        f"{PREFIX}_BASE_URL={BASE_URL}\n"
        f"{PREFIX}_MODEL={model}\n"
        f"{PREFIX}_API_KEY=ollama\n"
        f"{PREFIX}_LABEL={LABEL}\n"
    )
    pattern = re.compile(
        rf"(?:^# ---- 本地千问[^\n]*\n)?"
        rf"(?:^#.*\n)*?"
        rf"^{PREFIX}_BASE_URL=.*?\n"
        rf"^{PREFIX}_MODEL=.*?\n"
        rf"^{PREFIX}_API_KEY=.*?\n"
        rf"^{PREFIX}_LABEL=.*?\n",
        re.MULTILINE,
    )
    if pattern.search(text):
        return pattern.sub(block, text, count=1)
    return text.rstrip("\n") + "\n\n" + block


def static_check(env_text: str, model: str) -> bool:
    sys.path.insert(0, str(ROOT / "backend"))
    values: dict[str, str] = {}
    for raw in env_text.splitlines():
        line = raw.strip()
        if not raw or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        values.setdefault(k.strip(), v.strip())

    import app.services.llm_providers as lp

    original = lp._env_map
    lp._env_map = lambda: values
    try:
        providers = lp.list_providers()
        ids = [p.id for p in providers]
        ok = True
        print("\n--- 静态自检 ---")

        if PROVIDER_ID not in ids:
            print(f"✗ {PROVIDER_ID} 没被解析出来（检查 BASE_URL / MODEL 是否为空）")
            return False
        print(f"✓ {PROVIDER_ID} 已入选，顺序：{' → '.join(ids)}")

        mine = next(p for p in providers if p.id == PROVIDER_ID)
        if not mine.is_local:
            print("✗ 没被判成本地模型 —— `个本地` 计数会是 0，「不花钱」标记也不显示")
            ok = False
        else:
            print("✓ 判成本地（is_local=true），对比表会显示「本地」与「不花钱」")

        # 顺序检查：local-qwen 必须在 qwen-cloud 之后
        if "qwen-cloud" in ids:
            if ids.index(PROVIDER_ID) < ids.index("qwen-cloud"):
                print("⚠ local-qwen 排在 qwen-cloud 前面 —— 识图会被本地模型接管，慢十几倍")
            else:
                print("✓ 排在云端千问之后，识图仍走云端")
        return ok
    finally:
        lp._env_map = original


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen3-vl:8b-instruct", help="Ollama 里的模型名")
    args = ap.parse_args()
    model = args.model

    print("=" * 58)
    print("配置本地千问（Ollama）")
    print("=" * 58)

    running, names = probe_ollama()
    if not running:
        sys.exit(1)

    print(f"\nOllama 在跑，已下载 {len(names)} 个模型：")
    for n in names:
        print(f"  - {n}")

    # 模型名匹配：允许省略 :latest 之类的 tag
    base = model.split(":")[0]
    hit = [n for n in names if n == model or n.startswith(base + ":") or n == f"{base}:latest"]
    if not hit:
        print(f"\n✗ 没找到 {model}")
        print(f"  先跑：ollama pull {model}")
        sys.exit(1)
    print(f"\n✓ 找到目标模型：{hit[0]}")

    if not ENV.exists():
        sys.exit(f"✗ 找不到 {ENV}")

    text = ENV.read_text(encoding="utf-8")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = ENV.with_name(f".env.bak-{stamp}")
    backup.write_text(text, encoding="utf-8")
    print(f"已备份 → {backup.name}")

    new_text = update_providers(upsert_block(text, hit[0]))
    ENV.write_text(new_text, encoding="utf-8")
    print(f"✓ 已写入 {ENV.relative_to(ROOT)}")

    if not static_check(new_text, hit[0]):
        print(f"\n✗ 自检未通过，可还原：copy backend\\.env.bak-{stamp} backend\\.env")
        sys.exit(1)

    print("\n" + "=" * 58)
    print("✓ 配置完成。下一步由 AI 做：重启后端 + 四项验证")
    print("=" * 58)


if __name__ == "__main__":
    main()
