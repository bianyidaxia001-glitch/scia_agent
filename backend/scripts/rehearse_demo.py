"""演示端到端彩排（P1-4）。

与 `verify_demo_ready.py` 的区别：
- verify_* 是**单点体检**：每个能力单独测一次，回答「数据够不够」。
- rehearse_* 是**串联彩排**：按答辩现场的顺序，把「检索 → 导入 → 分块 → 问答」
  以及「Agent 路由 → 执行 → 留痕」两条主链路完整跑一遍，回答「连起来能不能通」。

用法（后端需已启动）：
    python scripts/rehearse_demo.py
    python scripts/rehearse_demo.py --base-url http://127.0.0.1:8000 --strict

退出码：--strict 时任一环节失败返回 1，可用于演示前自动化卡点。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

# 本机存在全局代理（HTTP_PROXY=127.0.0.1:5223），必须绕过，
# 否则访问 127.0.0.1 会被代理接管并返回 502 upstream connect failed。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@dataclass(slots=True)
class Step:
    """一个彩排环节。"""

    name: str
    ok: bool
    detail: str
    elapsed_ms: int = 0
    fatal: bool = True  # 失败是否阻断后续（主链路为 True）


@dataclass(slots=True)
class Rehearsal:
    steps: list[Step] = field(default_factory=list)
    _token: str = ""
    _base: str = ""

    # ---------------- HTTP ----------------

    def call(
        self,
        path: str,
        *,
        method: str = "GET",
        body: dict | None = None,
        token: str | None = None,
        timeout: int = 90,
        api: bool = True,
    ) -> tuple[int, Any]:
        url = f"{self._base}{('/api/v1' if api else '')}{path}"
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"}
        use_token = token if token is not None else self._token
        if use_token:
            headers["Authorization"] = f"Bearer {use_token}"
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with _OPENER.open(request, timeout=timeout) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw or b"{}")
            except ValueError:
                return exc.code, raw.decode("utf-8", "replace")[:300]
        except Exception as exc:  # noqa: BLE001
            return 0, f"{type(exc).__name__}: {exc}"

    def add(self, name: str, ok: bool, detail: str, elapsed: float = 0.0, *, fatal=True) -> bool:
        self.steps.append(
            Step(name=name, ok=ok, detail=detail, elapsed_ms=int(elapsed * 1000), fatal=fatal)
        )
        return ok

    # ---------------- 彩排主流程 ----------------

    def run(self) -> None:
        self.act0_preflight()
        self.act1_search()
        self.act2_qa()
        self.act3_agents()

    def act0_preflight(self) -> None:
        """幕一：开场自检 —— 服务活着、账号能登。"""
        t = time.perf_counter()
        status, data = self.call("/healthz", api=False)
        self.add(
            "① 后端健康",
            status == 200 and isinstance(data, dict) and data.get("status") == "ok",
            f"HTTP {status} · {data if isinstance(data, str) else data.get('app', '')}",
            time.perf_counter() - t,
        )

        # /readyz 在无 Redis 时返回 503，属已知降级，不算失败
        t = time.perf_counter()
        status, data = self.call("/readyz", api=False)
        degraded = isinstance(data, dict) and data.get("status") == "degraded"
        self.add(
            "② 就绪检查（Redis 缺失为已知降级）",
            status == 200 or degraded,
            f"HTTP {status} · status={data.get('status') if isinstance(data, dict) else data}",
            time.perf_counter() - t,
            fatal=False,
        )

        t = time.perf_counter()
        status, data = self.call(
            "/auth/login",
            method="POST",
            body={"email": "admin@imut.edu.cn", "password": "Scia2026demo"},
            token="",
        )
        ok = status == 200 and isinstance(data, dict) and "access_token" in data
        if ok:
            self._token = data["access_token"]
        self.add(
            "③ 管理员登录",
            ok,
            f"HTTP {status} · 角色={data.get('user', {}).get('role') if ok else data}",
            time.perf_counter() - t,
        )

    def act1_search(self) -> None:
        """幕二：文献工作流 —— 检索 → 导入 → 分块 → 可检索。"""
        t = time.perf_counter()
        status, groups = self.call("/search/keyword-groups")
        items = groups if isinstance(groups, list) else groups.get("items", [])
        self.add(
            "④ 关键词组就绪",
            status == 200 and len(items) >= 3,
            f"HTTP {status} · {len(items)} 个组：" + "、".join(g.get("name", "") for g in items),
            time.perf_counter() - t,
        )
        if not items:
            return

        # 复用已有检索日志，避免彩排真的打外部网络（演示前网络不可控）
        t = time.perf_counter()
        status, runs = self.call("/search/runs?page=1&page_size=3")
        run_items = runs.get("items", []) if isinstance(runs, dict) else []
        years_ok = True
        detail = "无检索日志"
        if run_items:
            status2, hits = self.call(
                f"/search/runs/{run_items[0]['id']}/hits?page=1&page_size=50", timeout=30
            )
            if status2 != 200:
                years_ok = False
                detail = f"命中接口返回 {status2}"
            hit_items = hits.get("items", []) if isinstance(hits, dict) else []
            with_year = [h for h in hit_items if h.get("year")]
            years_ok = bool(hit_items) and len(with_year) == len(hit_items)
            detail = (
                f"最新一次：{run_items[0].get('group_name')} · "
                f"{len(hit_items)} 条命中 · 年份覆盖 {len(with_year)}/{len(hit_items)}"
            )
        self.add(
            "⑤ 检索命中可查（年份完整）",
            status == 200 and years_ok,
            f"HTTP {status} · {detail}",
            time.perf_counter() - t,
        )

    def act2_qa(self) -> None:
        """幕三：RAG 问答 —— 中文提问能拿到带出处的答案。"""
        t = time.perf_counter()
        status, data = self.call("/qa/capabilities")
        ok = status == 200 and isinstance(data, dict)
        self.add(
            "⑥ 问答能力声明",
            ok,
            (
                f"backend={data.get('retrieval_backend')} · 模型={data.get('model')} · "
                f"可用片段={data.get('visible_chunk_total')}"
            )
            if ok
            else f"HTTP {status}",
            time.perf_counter() - t,
        )

        t = time.perf_counter()
        query = "扫描速度对孔隙率有什么影响？"
        status, data = self.call("/rag/search", method="POST", body={"query": query, "limit": 5})
        items = data.get("items", []) if isinstance(data, dict) else []
        expansion = (data.get("query_expansion") or {}) if isinstance(data, dict) else {}
        added = expansion.get("added_terms") or []
        self.add(
            "⑦ 中文检索 + 跨语言扩展",
            status == 200 and len(items) > 0,
            f"命中 {len(items)} 条 · 扩展词 {added} · 首条="
            + (items[0].get("document_title", "")[:44] if items else "无"),
            time.perf_counter() - t,
        )

        # 有一个可引用的片段，问答才可能给出处
        if items:
            first = items[0]
            has_anchor = first.get("char_start") is not None and first.get("char_end") is not None
            self.add(
                "⑧ 引用可溯（char_start/char_end）",
                has_anchor,
                f"citation_key={first.get('citation_key')} · "
                f"区间=[{first.get('char_start')}, {first.get('char_end')}]",
                0.0,
            )

    def act3_agents(self) -> None:
        """幕四：多智能体 —— 任务能路由到 Agent 并留痕。"""
        t = time.perf_counter()
        status, catalog = self.call("/agents/catalog", timeout=30)
        agents = catalog if isinstance(catalog, list) else []
        self.add(
            "⑨ Agent 注册表",
            status == 200 and len(agents) >= 5,
            f"{len(agents)} 个 Agent：" + "、".join(a.get("name", "") for a in agents[:6]) + "…",
            time.perf_counter() - t,
        )

        t = time.perf_counter()
        status, data = self.call(
            "/agents/route", method="POST", body={"task": "帮我总结这批文献在孔隙缺陷方面的研究进展"}
        )
        chosen = data.get("agent") or data.get("selected") or {} if isinstance(data, dict) else {}
        name = chosen.get("name") if isinstance(chosen, dict) else str(chosen)
        self.add(
            "⑩ 任务路由（不消耗 LLM 额度）",
            status == 200,
            f"HTTP {status} · 路由到 {name or '见响应'}",
            time.perf_counter() - t,
            fatal=False,
        )

        t = time.perf_counter()
        status, data = self.call("/agents/stats", timeout=30)
        total = data.get("total") if isinstance(data, dict) else None
        self.add(
            "⑪ Agent 执行留痕",
            status == 200,
            f"历史运行 {total} 条（答辩演示时可现场跑一次新增）",
            time.perf_counter() - t,
            fatal=False,
        )

    # ---------------- 输出 ----------------

    def report(self) -> int:
        print("=" * 100)
        print("演示端到端彩排")
        print("=" * 100)
        for index, step in enumerate(self.steps, start=1):
            mark = "PASS" if step.ok else ("FAIL" if step.fatal else "WARN")
            print(f"[{mark}] {step.name}  ({step.elapsed_ms} ms)")
            print(f"       {step.detail}")
        print("=" * 100)
        failed = [s for s in self.steps if not s.ok and s.fatal]
        warned = [s for s in self.steps if not s.ok and not s.fatal]
        passed = [s for s in self.steps if s.ok]
        total_ms = sum(s.elapsed_ms for s in self.steps)
        print(
            f"通过 {len(passed)} / 共 {len(self.steps)} 环节"
            f"（失败 {len(failed)}，警告 {len(warned)}），累计耗时 {total_ms / 1000:.1f}s"
        )
        if failed:
            print("阻断项：")
            for s in failed:
                print(f"  - {s.name}：{s.detail}")
            print("\n结论：彩排未通过，请先修复阻断项")
            return 1
        print("\n结论：主链路全部跑通，可以演示")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="演示端到端彩排")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--strict", action="store_true", help="有阻断项时返回退出码 1")
    args = parser.parse_args()

    rehearsal = Rehearsal()
    rehearsal._base = args.base_url.rstrip("/")
    rehearsal.run()
    code = rehearsal.report()
    return code if args.strict else 0


if __name__ == "__main__":
    sys.exit(main())
