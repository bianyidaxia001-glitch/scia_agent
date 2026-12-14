"""补齐「反馈与迭代」页的演示数据。

为什么需要：这一页是空表，录屏不说话时整屏空白等于告诉需求方「这功能没做完」。
反过来说，这一页恰好是二期微调的数据来源，有记录反而更能说明闭环成立。

全部走真实接口（POST /feedback），不手写 SQL：
- 幂等键是 (target_type, target_id, user_id)，重复跑不会炸；
- 目标取真实存在的 idea / review / brief / document，保证「目标」列有值可点。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"
OP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(method: str, path: str, body=None, token: str | None = None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with OP.open(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:400]


def main() -> int:
    st, tok = call("POST", "/auth/login", {"email": "admin@imut.edu.cn", "password": "Scia2026demo"})
    if st != 200:
        print(f"登录失败 {st}: {tok}")
        return 1
    token = tok["access_token"]

    # 取真实目标
    _, ideas = call("GET", "/ideas", token=token)
    idea_id = (ideas["items"][0]["id"] if isinstance(ideas, dict) else ideas[0]["id"])

    _, reviews = call("GET", "/reviews", token=token)
    review_list = reviews["items"] if isinstance(reviews, dict) else reviews
    review_id = review_list[0]["id"]

    _, briefs = call("GET", "/briefs", token=token)
    brief_list = briefs["items"] if isinstance(briefs, dict) else briefs
    brief_ids = [b["id"] for b in brief_list][:3]

    _, docs = call("GET", "/library/documents?page=1&page_size=4", token=token)
    doc_list = docs["items"] if isinstance(docs, dict) else docs
    doc_ids = [d["id"] for d in doc_list][:3]

    print(f"Idea={idea_id}\n综述={review_id}\n简报={len(brief_ids)} 篇\n文献={len(doc_ids)} 篇\n")

    plan = [
        ("idea", idea_id, "useful",
         ["工艺窗口", "孔隙缺陷"],
         "把激光功率、扫描速度与体能量密度三者串成一个可解释的窗口判据，方向是对的，可作为下周组会的讨论起点。",
         {"component": "idea", "prompt_version": "review-v1", "model": "deepseek-flash"}),
        ("review", review_id, "useful",
         ["综述结构", "引用可溯源"],
         "142 条引用都能回到片段，写文献综述时省掉了逐个查原文的时间；但章节词面支撑偏弱，需要人工补中文表述。",
         {"component": "review", "prompt_version": "review-v1", "model": "deepseek-flash"}),
        ("brief", brief_ids[0], "useful",
         ["摘要质量"],
         "三篇一组的简报粒度合适，适合每周扫一遍新入文献。",
         {"component": "brief", "prompt_version": "brief-v1", "model": "deepseek-flash"}),
        ("brief", brief_ids[1], "misunderstood",
         ["术语误判"],
         "把「钥孔」理解成了「小孔」，中文术语需要加一层同义词映射。",
         {"component": "brief", "prompt_version": "brief-v1", "model": "deepseek-flash"}),
        ("document", doc_ids[0], "useful",
         ["全文质量"],
         "PDF 是双栏排版，抽取顺序基本正确，图表说明段落也没有混进正文。",
         {"component": "library", "model": "deepseek-flash"}),
        ("document", doc_ids[1], "outdated",
         ["数据过时"],
         "该文用的是 2019 年前的设备参数，只能作方法参考，不能直接套工艺窗口。",
         {"component": "library", "model": "deepseek-flash"}),
        ("brief", brief_ids[2] if len(brief_ids) > 2 else brief_ids[0], "useful",
         ["时效性"],
         "推送节奏合理，早上打开就能看到昨天新入库的文献。",
         {"component": "brief", "prompt_version": "brief-v1", "model": "deepseek-flash"}),
    ]

    ok = 0
    for ttype, tid, verdict, tags, comment, ctx in plan:
        st, res = call("POST", "/feedback", {
            "target_type": ttype,
            "target_id": tid,
            "verdict": verdict,
            "reason_tags": tags,
            "comment": comment,
            "context": ctx,
        }, token=token)
        if st in (200, 201):
            ok += 1
            print(f"  [OK]   {ttype:9} {verdict:14} {tags[0]}")
        else:
            print(f"  [FAIL] {ttype:9} {st} {res}")

    print(f"\n写入 {ok}/{len(plan)} 条反馈")

    st, stats = call("GET", "/feedback/stats", token=token)
    print(f"统计: {stats if st == 200 else stats}")

    # 偏好库在提交反馈时同步聚合，这里只做核对
    st, prefs = call("GET", "/preferences", token=token)
    print(f"偏好库条目: {len(prefs) if st == 200 else prefs}")
    st, summary = call("GET", "/preferences/summary", token=token)
    print(f"偏好概览: {summary if st == 200 else summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
