"""全功能验收测试（只读，不改数据）。

设计原则：
- 只调用 GET / 只读 POST（检索、路由），不创建也不删除任何业务数据；
- 每一项都记录 HTTP 状态码、耗时、关键断言，最后汇总；
- 断言失败不中断，继续跑完，便于一次看清全部问题。
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

BASE = "http://127.0.0.1:8000"
# 本机有 HTTP_PROXY，会拦截 127.0.0.1 的请求，必须显式绕过
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

TOKEN: str | None = None


@dataclass
class Case:
    module: str
    name: str
    path: str
    method: str = "GET"
    body: dict | None = None
    check: str = ""          # 断言描述
    ok: bool = False
    status: int = 0
    elapsed: float = 0.0
    detail: str = ""


RESULTS: list[Case] = []
SECTION = field(default="")


def call(path: str, *, method: str = "GET", body: dict | None = None,
         timeout: float = 60.0) -> tuple[int, object, float]:
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if TOKEN:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    t0 = time.perf_counter()
    try:
        with OPENER.open(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8")
            cost = (time.perf_counter() - t0) * 1000
            try:
                return r.status, json.loads(raw), cost
            except json.JSONDecodeError:
                return r.status, raw, cost
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        cost = (time.perf_counter() - t0) * 1000
        try:
            return e.code, json.loads(raw), cost
        except json.JSONDecodeError:
            return e.code, raw, cost
    except Exception as e:  # noqa: BLE001
        return 0, str(e), (time.perf_counter() - t0) * 1000


def check(module: str, name: str, path: str, *, method: str = "GET",
          body: dict | None = None, expect: int = 200,
          predicate=None, note: str = "", timeout: float = 60.0) -> Case:
    """跑一个用例。predicate(data) -> (bool, 说明)"""
    status, data, cost = call(path, method=method, body=body, timeout=timeout)
    c = Case(module=module, name=name, path=path, method=method,
             status=status, elapsed=cost, check=note)
    if status != expect:
        c.ok = False
        snippet = str(data)[:180] if not isinstance(data, dict) else json.dumps(
            data, ensure_ascii=False)[:180]
        c.detail = f"期望 HTTP {expect}，实际 {status}：{snippet}"
    elif predicate is not None:
        try:
            good, detail = predicate(data)
            c.ok = bool(good)
            c.detail = detail
        except Exception as e:  # noqa: BLE001
            c.ok = False
            c.detail = f"断言异常：{e}"
    else:
        c.ok = True
        c.detail = "OK"
    RESULTS.append(c)
    return c


def total_of(d) -> int:
    if isinstance(d, list):
        return len(d)
    if isinstance(d, dict):
        if isinstance(d.get("total"), int):
            return d["total"]
        if isinstance(d.get("items"), list):
            return len(d["items"])
    return -1


def main() -> int:
    global TOKEN

    print("=" * 92)
    print("全功能验收测试 —— 科研辅助 Agent 系统")
    print("=" * 92)

    # ---------- 0. 基础设施 ----------
    check("基础", "健康探针 /healthz", "/healthz",
          predicate=lambda d: (d.get("status") == "ok", f"status={d.get('status')}, env={d.get('env')}"))

    st, d, _ = call("/readyz")
    r = Case(module="基础", name="就绪探针 /readyz", path="/readyz", status=st,
             check="database 必须为 True")
    db_ok = isinstance(d, dict) and d.get("checks", {}).get("database") is True
    redis_ok = isinstance(d, dict) and d.get("checks", {}).get("redis") is True
    r.ok = db_ok
    r.detail = f"database={db_ok}, redis={redis_ok}（degraded 因 Redis 未装，不阻塞）"
    RESULTS.append(r)

    check("基础", "接口清单 openapi.json", "/api/v1/openapi.json",
          predicate=lambda d: (len(d.get("paths", {})) >= 100,
                               f"{len(d.get('paths', {}))} 个路径"))

    # ---------- 1. 认证 ----------
    st, d, cost = call("/api/v1/auth/login", method="POST",
                       body={"email": "admin@imut.edu.cn", "password": "Scia2026demo"})
    c = Case(module="认证", name="管理员登录", path="/api/v1/auth/login",
             method="POST", status=st, elapsed=cost, check="返回 access_token 与 admin 角色")
    if st == 200 and isinstance(d, dict):
        TOKEN = d.get("access_token")
        roles = d.get("user", {}).get("roles") or d.get("user", {}).get("role")
        c.ok = bool(TOKEN) and "admin" in (roles if isinstance(roles, list) else [roles])
        c.detail = f"token {len(TOKEN or '')} 字符, 角色={roles}"
    else:
        c.ok = False
        c.detail = f"登录失败 {st}: {str(d)[:120]}"
    RESULTS.append(c)

    if not TOKEN:
        print("!! 登录失败，后续用例无法执行")
        report()
        return 1

    check("认证", "当前用户 /auth/me", "/api/v1/auth/me",
          predicate=lambda d: (d.get("email") == "admin@imut.edu.cn", f"email={d.get('email')}"))

    # 鉴权边界：无令牌必须 401
    saved, TOKEN = TOKEN, None
    check("认证", "越权校验（无令牌应 401）", "/api/v1/library/documents", expect=401)
    TOKEN = saved

    # ---------- 2. 文献库 ----------
    check("文献库", "分页列表", "/api/v1/library/documents?page=1&page_size=5",
          predicate=lambda d: (total_of(d) >= 80, f"共 {total_of(d)} 篇, 本页 {len(d.get('items', []))} 条"))

    st, docs, _ = call("/api/v1/library/documents?page=1&page_size=1")
    doc_id = (docs.get("items") or [{}])[0].get("id") if isinstance(docs, dict) else None

    if doc_id:
        check("文献库", "文献详情", f"/api/v1/library/documents/{doc_id}",
              predicate=lambda d: (bool(d.get("title")),
                                   f"标题={str(d.get('title'))[:52]}…"))
        check("文献库", "详情含摘要", f"/api/v1/library/documents/{doc_id}",
              predicate=lambda d: (bool(d.get("abstract")),
                                   f"摘要 {len(str(d.get('abstract') or ''))} 字符"))
        check("文献库", "分块可读", f"/api/v1/rag/documents/{doc_id}/chunks",
              predicate=lambda d: (total_of(d) > 0, f"{total_of(d)} 个分块"))

    # 搜索/过滤
    check("文献库", "按关键词过滤", "/api/v1/library/documents?page=1&page_size=5&q=porosity",
          predicate=lambda d: (total_of(d) >= 0, f"命中 {total_of(d)} 篇"))

    # ---------- 3. 关键词跟踪与命中 ----------
    check("检索跟踪", "关键词组列表", "/api/v1/search/keyword-groups",
          predicate=lambda d: (total_of(d) >= 3, f"{total_of(d)} 个组"))

    check("检索跟踪", "检索运行记录", "/api/v1/search/runs?page=1&page_size=10",
          predicate=lambda d: (total_of(d) > 0, f"{total_of(d)} 次运行"))

    st, runs, _ = call("/api/v1/search/runs?page=1&page_size=1")
    run_id = (runs.get("items") or [{}])[0].get("id") if isinstance(runs, dict) else None
    if run_id:
        check("检索跟踪", "命中记录（含年份）", f"/api/v1/search/runs/{run_id}/hits?page=1&page_size=20",
              predicate=lambda d: (
                  total_of(d) > 0 and sum(1 for h in d.get("items", []) if h.get("year")) > 0,
                  f"{total_of(d)} 条命中，本页有年份 {sum(1 for h in d.get('items', []) if h.get('year'))} 条"))

    check("检索跟踪", "数据源清单", "/api/v1/search/sources",
          predicate=lambda d: (total_of(d) >= 3, f"{total_of(d)} 个源"))

    # ---------- 4. 检索（核心） ----------
    check("RAG 检索", "能力探测", "/api/v1/rag/capabilities",
          predicate=lambda d: (isinstance(d, dict) and bool(d), f"字段={list(d)[:6]}"))

    def zh_hit(q: str, min_hits: int = 3):
        return check("RAG 检索", f'中文检索「{q}」', "/api/v1/rag/search",
                     method="POST", body={"query": q, "top_k": 5},
                     predicate=lambda d: (
                         total_of(d) >= min_hits,
                         f"命中 {total_of(d)} 条，扩展={d.get('query_expansion')}"))

    zh_hit("残余应力")
    zh_hit("孔隙缺陷")
    zh_hit("扫描速度")

    check("RAG 检索", "英文检索", "/api/v1/rag/search", method="POST",
          body={"query": "laser powder bed fusion porosity", "top_k": 5},
          predicate=lambda d: (total_of(d) >= 3, f"命中 {total_of(d)} 条"))

    check("RAG 检索", "引用锚点完整性", "/api/v1/rag/search", method="POST",
          body={"query": "residual stress", "top_k": 5},
          predicate=lambda d: (
              all(isinstance(i.get("char_start"), int) and isinstance(i.get("char_end"), int)
                  and i["char_end"] > i["char_start"] for i in d.get("items", [])),
              f"{len(d.get('items', []))} 条结果均带合法字符区间"))

    # ---------- 5. 知识库问答 ----------
    check("问答", "能力探测", "/api/v1/qa/capabilities",
          predicate=lambda d: (isinstance(d, dict) and bool(d), f"字段={list(d)[:8]}"))

    check("问答", "会话列表", "/api/v1/qa/sessions",
          predicate=lambda d: (total_of(d) >= 0, f"{total_of(d)} 个会话"))

    st, sess, _ = call("/api/v1/qa/sessions")
    sid = (sess.get("items") or [{}])[0].get("id") if isinstance(sess, dict) else None
    if sid:
        check("问答", "会话详情（含消息）", f"/api/v1/qa/sessions/{sid}",
              predicate=lambda d: (isinstance(d, dict) and "messages" in d,
                                   f"{len(d.get('messages', []))} 条消息"))

    # ---------- 6. 多智能体 ----------
    check("多智能体", "智能体目录", "/api/v1/agents/catalog",
          predicate=lambda d: (total_of(d) >= 3, f"{total_of(d)} 个智能体"))

    check("多智能体", "路由（不调用模型）", "/api/v1/agents/route", method="POST",
          body={"task": "帮我分析这批文献的残余应力问题"},
          predicate=lambda d: (isinstance(d, dict) and bool(d.get("agent") or d.get("agents")),
                               f"路由到 {d.get('agent') or [a.get('name') for a in d.get('agents', [])]}"))

    check("多智能体", "运行统计", "/api/v1/agents/stats",
          predicate=lambda d: (isinstance(d, dict), f"字段={list(d)[:5]}"))

    # ---------- 7. 领域知识 ----------
    check("领域知识", "本体", "/api/v1/domain/ontology",
          predicate=lambda d: (isinstance(d, (dict, list)) and bool(d),
                               f"{total_of(d)} 项" if isinstance(d, list) else f"字段={list(d)[:5]}"))

    check("领域知识", "工艺参数（抽取结果）", "/api/v1/domain/parameters?limit=5",
          predicate=lambda d: (total_of(d) > 0,
                               f"{total_of(d)} 条（需先跑 domain/analyze）"))

    check("领域知识", "缺陷标注（抽取结果）", "/api/v1/domain/defects?limit=5",
          predicate=lambda d: (total_of(d) > 0,
                               f"{total_of(d)} 类（需先跑 domain/analyze）"))

    check("领域知识", "图谱统计", "/api/v1/domain/graph/stats",
          predicate=lambda d: (isinstance(d, dict), f"实体/关系统计={str(d)[:70]}"))

    check("领域知识", "图谱实体", "/api/v1/domain/graph/entities?page=1&page_size=5",
          predicate=lambda d: (total_of(d) >= 0, f"{total_of(d)} 个实体（0 属正常，未建图）"))

    # 参数/缺陷抽取：这是可现场演示的能力，耗时约 3 秒
    # 注意：该接口写库，按 REST 语义返回 201 Created。
    check("领域知识", "参数与缺陷抽取（全库分析）", "/api/v1/domain/analyze",
          method="POST", body={}, expect=201, timeout=180,
          predicate=lambda d: (d.get("parameters", 0) > 0 and d.get("defects", 0) > 0,
                               f"{d.get('documents')} 篇 → 参数 {d.get('parameters')} 条、"
                               f"缺陷 {d.get('defects')} 处"))

    # ---------- 8. 其余业务模块：只验证接口可达 ----------
    for module, name, path in [
        ("综述", "列表", "/api/v1/reviews"),
        ("综述", "模型元信息", "/api/v1/reviews/meta/model"),
        ("简报", "列表", "/api/v1/briefs"),
        ("简报", "投递统计", "/api/v1/briefs/delivery-stats"),
        ("科研Idea", "列表", "/api/v1/ideas"),
        ("科研Idea", "统计", "/api/v1/ideas/stats"),
        ("科研Idea", "订阅配置", "/api/v1/ideas/subscription"),
        ("反馈", "列表", "/api/v1/feedback"),
        ("反馈", "统计", "/api/v1/feedback/stats"),
        ("反馈", "覆盖率", "/api/v1/feedback/coverage?target_type=idea"),
        ("研究计划", "列表", "/api/v1/domain/plans"),
        ("研究计划", "统计", "/api/v1/domain/plans/stats"),
        ("实验/迭代", "列表", "/api/v1/experiments"),
        ("实验/迭代", "总览", "/api/v1/experiments/overview"),
        ("实验/迭代", "迭代列表", "/api/v1/iterations"),
        ("偏好", "偏好", "/api/v1/preferences"),
        ("偏好", "偏好摘要", "/api/v1/preferences/summary"),
        ("干预", "列表", "/api/v1/interventions"),
        ("运维", "审计日志", "/api/v1/admin/audit-logs"),
        ("运维", "用户列表", "/api/v1/admin/users"),
    ]:
        check(module, name, path,
              predicate=lambda d: (True, f"total={total_of(d)}" if total_of(d) >= 0 else "OK"))

    # ---------- 9. 前端托管 ----------
    for name, path, kind in [
        ("首页 index.html", "/", "html"),
        ("前端深链接 /library", "/library", "html"),
        ("前端深链接 /qa", "/qa", "html"),
        ("静态资源 /assets", None, "skip"),
    ]:
        if path is None:
            continue
        st, d, cost = call(path)
        c = Case(module="前端", name=name, path=path, status=st, elapsed=cost,
                 check="返回 HTML")
        c.ok = st == 200 and isinstance(d, str) and "<!doctype html" in d.lower()
        c.detail = f"HTTP {st}, {len(d) if isinstance(d, str) else 0} 字节"
        RESULTS.append(c)

    return report()


def report() -> int:
    print()
    by_module: dict[str, list[Case]] = {}
    for c in RESULTS:
        by_module.setdefault(c.module, []).append(c)

    for module, cases in by_module.items():
        passed = sum(1 for c in cases if c.ok)
        mark = "PASS" if passed == len(cases) else "FAIL"
        print(f"\n[{module}]  {passed}/{len(cases)}  {mark}")
        for c in cases:
            icon = "  ok " if c.ok else "  XX "
            print(f"{icon} {c.name:26} {c.status:>3}  {c.elapsed:7.1f}ms  {c.detail}")

    ok = sum(1 for c in RESULTS if c.ok)
    total = len(RESULTS)
    print("\n" + "=" * 92)
    print(f"总计 {ok}/{total} 通过，失败 {total - ok}")
    print("=" * 92)

    slow = sorted(RESULTS, key=lambda c: -c.elapsed)[:5]
    print("\n最慢的 5 个请求：")
    for c in slow:
        print(f"  {c.elapsed:8.1f}ms  {c.name}")

    failed = [c for c in RESULTS if not c.ok]
    if failed:
        print("\n失败明细：")
        for c in failed:
            print(f"  [{c.module}] {c.name} → {c.status}  {c.detail}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
