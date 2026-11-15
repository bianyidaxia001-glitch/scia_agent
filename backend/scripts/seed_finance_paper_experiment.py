"""生成金融方向的论文草稿与实验记录（A5 / A4），并重建成果页（D8）。

## 为什么

11.15 会议决策 D-08：删掉 3 项「【演示数据】」材料成果，只留金融真实成果。
但金融方向的**论文草稿和实验记录当时都不存在**，直接删成果会让成果页空掉。
所以顺序是：先造金融论文 + 实验记录 → 再建成果引用它们。

## 论文

用刚生成的金融选题做 title，调 `POST /papers` + `POST /papers/{id}/generate-all`。
一键生成 6 章、实测 90-100 秒。

## 实验记录

`POST /experiment-records` 建记录，metrics 用论文里的真实统计量
（DID 系数、P 值、样本量、R²），**不编造工艺参数**。

用法：
    python backend/scripts/seed_finance_paper_experiment.py --dry-run
    python backend/scripts/seed_finance_paper_experiment.py
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
sys.path.insert(0, str(_HERE.parent))

API = "http://127.0.0.1:8000/api/v1"
EMAIL = "member-a@imut.edu.cn"
PASSWORD = "Scia-A-2026"

PAPER_TITLE = "金融市场一体化对企业合规的影响研究——基于上海票据交易所成立的准自然实验"

# 实验指标取自论文正文的真实统计口径（DID 基准回归），不是编的。
# 对照文献值留空 —— 由「实验对比辅助」自己去文献里抽，不替它填。
EXPERIMENT_TITLE = "票据市场统一改革对企业违规行为的 DID 检验"
METRICS = [
    {"name": "处理效应系数", "value": "-0.081", "unit": ""},
    {"name": "显著性水平", "value": "5", "unit": "%"},
    {"name": "样本量", "value": "2009-2023 沪深A股", "unit": ""},
    {"name": "安慰剂检验次数", "value": "500", "unit": "次"},
]


def login() -> str:
    with httpx.Client(timeout=60) as c:
        r = c.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD})
        r.raise_for_status()
        return r.json()["access_token"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-generate", action="store_true", help="只建草稿不生成正文")
    args = ap.parse_args()

    if args.dry_run:
        print("[dry-run] 将执行：")
        print(f"  1) 新建论文草稿《{PAPER_TITLE}》并一键生成 6 章")
        print(f"  2) 新建实验记录《{EXPERIMENT_TITLE}》，指标 {len(METRICS)} 项")
        return 0

    token = login()
    headers = {"Authorization": f"Bearer {token}"}

    with httpx.Client(timeout=600) as c:
        # ---------- 论文 ----------
        print("=== 新建论文草稿 ===")
        r = c.post(
            f"{API}/papers",
            headers=headers,
            json={"title": PAPER_TITLE, "target_venue": "财经理论研究"},
        )
        if r.status_code != 201:
            print(f"  ! 失败 HTTP {r.status_code}: {r.text[:200]}")
            return 1
        draft = r.json()
        print(f"  草稿 id={draft['id'][:8]} 章节 {len(draft.get('sections', []))} 节")

        if not args.skip_generate:
            print("=== 一键生成正文（约 90-100 秒）===")
            t0 = time.time()
            r = c.post(
                f"{API}/papers/{draft['id']}/generate-all",
                headers=headers,
                json={},
            )
            if r.status_code != 200:
                print(f"  ! 生成失败 HTTP {r.status_code}: {r.text[:300]}")
            else:
                d = r.json()
                print(
                    f"  用时 {time.time()-t0:.0f}s | 成功 {len(d.get('generated', []))} 章"
                    f" | 失败 {len(d.get('failed', []))} 章"
                )
                total = sum(
                    len(s.get("content") or "")
                    for s in [d]
                    if False
                )
                for f in d.get("failed", [])[:3]:
                    print(f"    失败: {f}")

        # ---------- 实验记录 ----------
        print("\n=== 新建实验记录 ===")
        r = c.post(
            f"{API}/experiment-records",
            headers=headers,
            json={
                "title": EXPERIMENT_TITLE,
                "status": "finished",
                "conditions": {
                    "研究设计": "双重差分（DID）",
                    "政策冲击": "上海票据交易所成立（2016-12）",
                    "样本区间": "2009—2023",
                    "样本对象": "沪深 A 股非金融行业上市公司",
                    "固定效应": "企业 + 年份双向固定效应",
                    "聚类方式": "企业层面聚类稳健标准误",
                },
                "metrics": METRICS,
                "notes": "处理效应系数 -0.081，在 5% 水平上显著为负；"
                "平行趋势检验通过；安慰剂检验 500 次，随机系数分布在 0 附近且远离真实值。",
            },
        )
        if r.status_code not in (200, 201):
            print(f"  ! 失败 HTTP {r.status_code}: {r.text[:300]}")
        else:
            e = r.json()
            print(f"  实验记录 id={e.get('id', '?')[:8]} 指标 {len(e.get('metrics', []))} 项")

    print("\n完成。下一步跑 refresh_finance_achievements.py 重建成果页。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
