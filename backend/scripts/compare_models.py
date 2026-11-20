"""四个模型在同一批任务上的横向对比（P7）。

## 为什么写成脚本

对比表要么可复跑，要么三个月后没人敢信。这里固定 3 类任务、固定 prompt、固定 4 个
provider，跑完直接落一份 markdown 表 —— 换模型或改提示词后重跑即可对比新旧。

## 三类任务怎么选

| 类 | 考什么 | 怎么判 |
|---|---|---|
| `qa` 事实问答 | 领域知识是否准确、是否瞎编 | 人工看（脚本只记耗时与 token） |
| `extract` 结构化抽取 | 能不能守住 JSON 格式与字段 | **自动校验**：能否解析 + 字段是否齐全 |
| `rewrite` 中文改写 | 是否按条数与长度要求输出 | 半自动：条数可数，语气人工看 |

## 用法

```bash
cd backend
D:/WEIA/venvs/scia-backend/Scripts/python.exe scripts/compare_models.py
D:/WEIA/venvs/scia-backend/Scripts/python.exe scripts/compare_models.py --md out.md
```

前置：后端已在 8000 端口运行（脚本走 HTTP，不走内部函数——这样测的是用户真实路径）。
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

import httpx

BASE_URL = "http://127.0.0.1:8000"
EMAIL, PASSWORD = "member-a@imut.edu.cn", "Scia-A-2026"
PROVIDERS = ["qwen-cloud", "local-qwen", "deepseek-flash", "deepseek-pro"]

ABSTRACT = (
    "Laser powder bed fusion of AlSi10Mg was investigated with laser power 200-300 W, "
    "scan speed 800-1300 mm/s and hatch spacing 100-190 um. Porosity decreased from 2.1% "
    "to 0.4% when volumetric energy density exceeded 55 J/mm3, while ultimate tensile "
    "strength reached 620 MPa after direct aging."
)

TASKS = [
    {
        "key": "qa",
        "title": "事实问答",
        "prompt": "增材制造中残余应力主要来自哪里？用一句话回答，不超过 60 字。",
        "check": None,
    },
    {
        "key": "extract",
        "title": "结构化抽取（JSON）",
        "prompt": (
            "从下面这段摘要里抽取结构化信息，只输出 JSON，不要任何解释文字。\n"
            "字段：material（材料）、process（工艺）、parameters（参数数组，每项 {name, range}）、"
            "properties（性能数组，每项 {name, value}）。\n\n" + ABSTRACT
        ),
        "check": "json",
    },
    {
        "key": "rewrite",
        "title": "中文改写（3 条要点）",
        "prompt": (
            "把下面这段摘要改写成给导师看的 3 条中文要点，每条不超过 40 字，"
            "按 1./2./3. 编号，不要额外说明。\n\n" + ABSTRACT
        ),
        "check": "bullets",
    },
]


def login(client: httpx.Client) -> str:
    resp = client.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
    resp.raise_for_status()
    return resp.json()["access_token"]


def check_json(text: str) -> tuple[bool, str]:
    """能不能解析 + 四个字段是否齐全。模型常在 JSON 外面套 ```json 围栏，先剥掉。"""
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        return False, "无法解析为 JSON"
    missing = [key for key in ("material", "process", "parameters", "properties") if key not in payload]
    return (not missing), ("字段齐全" if not missing else f"缺字段：{'/'.join(missing)}")


def check_bullets(text: str) -> tuple[bool, str]:
    lines = [line for line in text.splitlines() if re.match(r"^\s*[1-3][.、)]", line)]
    return len(lines) == 3, f"识别到 {len(lines)} 条编号"


def run(client: httpx.Client, token: str, task: dict) -> list[dict]:
    resp = client.post(
        "/api/v1/llm/compare",
        headers={"Authorization": f"Bearer {token}"},
        json={"prompt": task["prompt"], "provider_ids": PROVIDERS},
    )
    resp.raise_for_status()
    rows = []
    for item in resp.json()["items"]:
        ok, verdict = item["ok"], ""
        if ok and task["check"] == "json":
            ok, verdict = check_json(item["text"])
        elif ok and task["check"] == "bullets":
            ok, verdict = check_bullets(item["text"])
        rows.append({
            "provider": item["label"],
            "ok": item["ok"],
            "passed": ok,
            "verdict": verdict,
            "latency_ms": item["latency_ms"],
            "prompt_tokens": item["prompt_tokens"],
            "completion_tokens": item["completion_tokens"],
            "chars": len(item["text"] or ""),
            "text": item["text"],
            "error": item["error"],
        })
    return rows


def to_markdown(results: dict[str, list[dict]]) -> str:
    lines = [
        "# 四个模型横向对比（自动生成）",
        "",
        f"生成时间：{datetime.now():%Y-%m-%d %H:%M}　"
        "链路：`POST /api/v1/llm/compare`（与用户在「大模型对比」页点的同一条路）",
        "",
    ]
    for task in TASKS:
        rows = results[task["key"]]
        lines += [f"## {task['title']}", "", f"> {task['prompt'].splitlines()[0][:70]}", ""]
        lines.append("| 模型 | 结果 | 耗时 | 输入/输出 tokens | 判定 |")
        lines.append("|---|---|---|---|---|")
        for row in rows:
            status = "成功" if row["ok"] else "失败"
            latency = f"{row['latency_ms']} ms" if row["latency_ms"] else "—"
            tokens = f"{row['prompt_tokens']}/{row['completion_tokens']}"
            if row["ok"]:
                verdict = ("通过" if row["passed"] else "不通过") + (f"（{row['verdict']}）" if row["verdict"] else "")
            else:
                verdict = f"错误：{row['error'][:40]}"
            lines.append(f"| {row['provider']} | {status} | {latency} | {tokens} | {verdict} |")
        lines.append("")
        lines.append("样例输出（首个成功模型，截断 160 字）：")
        sample = next((row for row in rows if row["ok"]), None)
        lines += ["```", (sample["text"][:160] if sample else "（全部失败）"), "```", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="四模型横向对比")
    ap.add_argument("--md", help="把 markdown 报告写到该路径")
    args = ap.parse_args()

    with httpx.Client(base_url=BASE_URL, trust_env=False, timeout=300) as client:
        token = login(client)
        results: dict[str, list[dict]] = {}
        for task in TASKS:
            print(f"跑 {task['title']} …")
            results[task["key"]] = run(client, token, task)

    report = to_markdown(results)
    print()
    print(report)

    if args.md:
        out = Path(args.md)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report + "\n", encoding="utf-8")
        print(f"\n已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
