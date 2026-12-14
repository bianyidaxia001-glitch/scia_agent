"""用金融文献生成金融方向的选题方案、IDR（A2 / A3）。

## 为什么必须生成

11.15 会议决策 D-02：材料选题保留、金融追加。但库里 30 条选题**全是激光粉末方向**，
而演示主线是金融论文 —— 一进选题页就是「致密度」「熔速」，与论文割裂。

## 做法

直接用现成接口，不绕过业务逻辑：
- `POST /topics/plan` —— 传金融 doc_ids + 研究方向，返回 3 个方案并落库
- `POST /ideas/generate` —— 基于选题生成科研 IDR

每个方案调用一次大模型（15-40 秒/次），所以分多次跑、每次之间 sleep。

用法：
    python backend/scripts/seed_finance_topics.py --plans 3 --ideas 1
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent

API = "http://127.0.0.1:8000/api/v1"
EMAIL = "member-a@imut.edu.cn"
PASSWORD = "Scia-A-2026"

# 三条研究方向，都落在需求方指定的「金融理论与政策分析」里。
# 分别对应：制度效应、信息机制、数字化 —— 覆盖论文的三个机制（信息透明度/代理成本/资金融通）。
DIRECTIONS = [
    "金融市场一体化与企业合规：基于票据市场统一改革的准自然实验",
    "信息透明度、代理成本与企业违规行为的传导机制",
    "数字金融发展对中小企业融资约束与合规经营的协同影响",
]


def login() -> str:
    with httpx.Client(timeout=60) as c:
        r = c.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD})
        r.raise_for_status()
        return r.json()["access_token"]


def finance_doc_ids(client: httpx.Client, headers: dict, limit: int = 12) -> list[str]:
    r = client.get(
        f"{API}/library/documents",
        headers=headers,
        params={"tag": "金融经济", "page_size": limit},
    )
    r.raise_for_status()
    return [it["id"] for it in r.json()["items"]]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plans", type=int, default=3, help="生成几个方向的选题")
    ap.add_argument("--ideas", type=int, default=1, help="生成几份 IDR")
    args = ap.parse_args()

    token = login()
    headers = {"Authorization": f"Bearer {token}"}

    with httpx.Client(timeout=300) as c:
        ids = finance_doc_ids(c, headers)
        print(f"金融文献可用 {len(ids)} 篇作为选题依据")

        print("\n=== 生成选题方案 ===")
        for i, direction in enumerate(DIRECTIONS[: args.plans]):
            t0 = time.time()
            r = c.post(
                f"{API}/topics/plan",
                headers=headers,
                json={"direction": direction, "doc_ids": ids[:10]},
            )
            if r.status_code != 200:
                print(f"  ! 第 {i+1} 批失败 HTTP {r.status_code}: {r.text[:160]}")
                continue
            d = r.json()
            print(f"  第 {i+1} 批 {time.time()-t0:.0f}s → {len(d.get('plans', []))} 个方案")
            for p in d.get("plans", []):
                print(f"    · {p.get('title', '')[:48]}")
            time.sleep(2)

        if args.ideas:
            print("\n=== 生成科研 IDR ===")
            # 找一个刚生成的选题方案作为输入
            r = c.get(f"{API}/topics/plans", headers=headers)
            plans = []
            if r.status_code == 200:
                data = r.json()
                for batch in data.get("batches", []):
                    for p in batch.get("plans", []):
                        plans.append(p)
            finance_plans = [
                p for p in plans if "金融" in (p.get("title") or "") or "合规" in (p.get("title") or "") or "票据" in (p.get("title") or "")
            ]
            print(f"  可用金融选题 {len(finance_plans)} 个")
            for i, p in enumerate(finance_plans[: args.ideas]):
                t0 = time.time()
                # 接口要的是 topic 文本 + doc_ids，不是 plan_id
                body = {"topic": p["title"], "doc_ids": ids[:10]}
                r = c.post(f"{API}/ideas", headers=headers, json=body)
                if r.status_code not in (200, 201):
                    print(f"  ! IDR {i+1} 失败 HTTP {r.status_code}: {r.text[:200]}")
                    continue
                d = r.json()
                print(f"  IDR {i+1} {time.time()-t0:.0f}s → {d.get('title', '')[:44]}")
                time.sleep(2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
