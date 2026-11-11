"""向演示库补两条业务数据：成果页 + 投稿页（D03）。

## 为什么只补两张表

19 张空表里，绝大多数不产生「白页」：

- `topic_plans` / `experiment_records`：对应前端还是 18 行占位页，
  页面本身不读数据 —— 塞进去没有任何可见效果，等组员交货再说。
- `ab_*` / `graph_merge_mappings` / `runtime_overrides` / `iteration_logs` 等：
  没有对应菜单，属后台表。
- `qa_attachments` / `document_notes`：是「有则显示」的附属能力，空态是正常的。

真正会让菜单打开变白页的只有两处：

| 表 | 页面 | 现在 |
|---|---|---|
| `achievements` | 成果展示（11 个菜单之一，820 行真实页面） | 空 |
| `submission_records` | 投稿台账（11 个菜单之一，654 行真实页面） | 空 |

## 为什么走 API 而不是直接 INSERT

service 层有一堆业务规则（状态机、display_order 排序、owner 归属校验）。
直插 SQL 绕过去，轻则字段组合非法、页面渲染报错，重则造出线上不可能出现的脏数据。
走接口等于让后端自己校验一遍，造出来的数据一定读得回去。

## 诚实性

两条记录的文本里都带「演示数据」字样。演示时点开能立刻看出这是样例，
不会被误当成真实科研成果 —— 这个项目的原则是宁可显得数据少，也不装作有数据。
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
EMAIL = "admin@imut.edu.cn"
PASSWORD = "Scia2026demo"

TOKEN = ""
FAILED: list[str] = []


def call(method: str, path: str, body: dict | None = None) -> tuple[int, object]:
    """发一个请求，返回 (状态码, 解析后的 body)。不抛异常，由调用方判定。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if TOKEN:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, raw


def login() -> bool:
    global TOKEN
    code, body = call("POST", "/auth/login", {"email": EMAIL, "password": PASSWORD})
    if code != 200 or not isinstance(body, dict):
        print(f"FAIL 登录失败 HTTP {code}: {body}")
        return False
    TOKEN = body["access_token"]
    print(f"PASS 登录成功（{EMAIL}）")
    return True


# ---- 成果页 ----
# highlights 是结构化对象 {label, value, source}，不是字符串数组：
# PPT 导出时要把「指标名 / 值 / 出处」分别填进表格，纯文本没法拆。

ACHIEVEMENTS = [
    {
        "kind": "paper",
        "title": "【演示数据】激光粉末床熔融孔隙缺陷的文献综述",
        "description": (
            "演示用样例，非真实成果。展示「从文献库综述一键提名成果」的效果："
            "综述含 140 条引用，全部可回溯到原文片段。"
        ),
        "highlights": [
            {"label": "引用条数", "value": "140 条", "source": "演示数据"},
            {"label": "可溯源率", "value": "140/140（100%）", "source": "演示数据"},
            {"label": "覆盖文献", "value": "7 篇", "source": "演示数据"},
        ],
        "include_in_ppt": True,
    },
    {
        "kind": "figure",
        "title": "【演示数据】工艺参数—致密度关系图",
        "description": (
            "演示用样例，非真实数据。用于展示成果页的「图表类」成果"
            "与「是否进 PPT」筛选。"
        ),
        "highlights": [
            {"label": "分析因素", "value": "激光功率 / 扫描速度", "source": "演示数据"},
            {"label": "最优区间", "value": "待实验确认", "source": "演示数据"},
        ],
        "include_in_ppt": False,
    },
    {
        "kind": "experiment",
        "title": "【演示数据】扫描速度梯度对比实验",
        "description": (
            "演示用样例，非真实实验。展示实验类成果在成果页的呈现方式。"
        ),
        "highlights": [
            {"label": "实验组数", "value": "5 组", "source": "演示数据"},
            {"label": "记录指标", "value": "孔隙率、致密度", "source": "演示数据"},
        ],
        "include_in_ppt": True,
    },
]


def seed_achievements() -> None:
    # 幂等：先读现有标题，已存在就跳过 —— 补数据脚本被跑第二次不该变成双份
    code, existing = call("GET", "/achievements")
    have = {x.get("title") for x in existing} if code == 200 and isinstance(existing, list) else set()

    for item in ACHIEVEMENTS:
        if item["title"] in have:
            print(f"SKIP 成果已存在：{item['title'][:28]}")
            continue
        code, body = call("POST", "/achievements", item)
        if code == 201:
            print(f"PASS 成果创建：{item['title'][:28]}")
        else:
            print(f"FAIL 成果创建 HTTP {code}: {str(body)[:200]}")
            FAILED.append(f"achievement:{item['title'][:20]}")


# ---- 投稿页 ----

SUBMISSIONS = [
    {
        "paper_title": "【演示数据】激光粉末床熔融孔隙缺陷的文献综述",
        "venue": "《中国激光》（演示占位，非真实投稿）",
        "venue_type": "journal",
        "status": "under_review",
        "notes": "演示用样例，非真实投稿记录。用于展示「投稿台账」的状态跟踪与状态历史。",
    },
    {
        "paper_title": "【演示数据】扫描速度对致密度影响的实验研究",
        "venue": "《激光与光电子学进展》（演示占位，非真实投稿）",
        "venue_type": "journal",
        "status": "draft",
        "notes": "演示用样例，非真实投稿记录。用于展示「草稿」状态。",
    },
]


def seed_submissions() -> None:
    code, existing = call("GET", "/submissions?page_size=100")
    have: set[str] = set()
    if code == 200 and isinstance(existing, dict):
        have = {x.get("paper_title") for x in (existing.get("items") or [])}

    for item in SUBMISSIONS:
        if item["paper_title"] in have:
            print(f"SKIP 投稿已存在：{item['paper_title'][:28]}")
            continue
        code, body = call("POST", "/submissions", item)
        if code == 201:
            print(f"PASS 投稿创建：{item['paper_title'][:28]}")
        else:
            print(f"FAIL 投稿创建 HTTP {code}: {str(body)[:200]}")
            FAILED.append(f"submission:{item['paper_title'][:20]}")


# ---- 校验：读得回来才算成功 ----

def verify() -> None:
    code, body = call("GET", "/achievements")
    if code == 200 and isinstance(body, list):
        demo = [x for x in body if "演示数据" in (x.get("title") or "")]
        print(f"{'PASS' if len(demo) >= 3 else 'FAIL'} 成果列表读回 "
              f"{len(body)} 条，其中演示数据 {len(demo)} 条")
        if len(demo) < 3:
            FAILED.append("verify:achievements")
    else:
        print(f"FAIL 成果列表 HTTP {code}: {str(body)[:200]}")
        FAILED.append("verify:achievements")

    code, body = call("GET", "/submissions")
    if code == 200 and isinstance(body, dict):
        items = body.get("items") or []
        demo = [x for x in items if "演示数据" in (x.get("paper_title") or "")]
        print(f"{'PASS' if len(demo) >= 2 else 'FAIL'} 投稿列表读回 "
              f"{body.get('total')} 条，其中演示数据 {len(demo)} 条")
        if len(demo) < 2:
            FAILED.append("verify:submissions")
    else:
        print(f"FAIL 投稿列表 HTTP {code}: {str(body)[:200]}")
        FAILED.append("verify:submissions")


def main() -> int:
    if not login():
        return 1
    print("\n---- 补成果页数据 ----")
    seed_achievements()
    print("\n---- 补投稿页数据 ----")
    seed_submissions()
    print("\n---- 校验 ----")
    verify()

    print("\n" + "=" * 40)
    if FAILED:
        print(f"有 {len(FAILED)} 项失败：{FAILED}")
        return 1
    print("全部完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
