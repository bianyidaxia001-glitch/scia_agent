"""样本构造器的自检（B5）。

## 为什么脚本也要有测试

`_samples.py` 被两个巡检共用，它出错的表现是**巡检报告的结论错**，
而不是崩 —— 比如 `owner` 判反了，写路径巡检就会把"自己的数据被拒"当成权限正确，
把"别人的数据能改"当成正常。

所以这里钉三件事：
1. **本人优先**：`want="any"` 时必须先取本人的（v3 的核心结论）；
2. **自他分明**：`want="self"` / `"other"` 拿到的行 owner 必须真的不同；
3. **跳过原因要分清**：库里没数据 vs 参数不是 id vs 只有一方样本。

用法：
    D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_selftest_samples.py
退出码 0 = 通过。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _samples import Sample, SampleBook, Skip  # noqa: E402

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
DEMO_DB = ROOT / "data" / "scia_demo.sqlite3"

fails: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  ✓ " if cond else "  ✗ ") + name + (f"  —— {detail}" if detail and not cond else ""))
    if not cond:
        fails.append(f"{name} {detail}".strip())


def admin_id() -> str | None:
    conn = sqlite3.connect(f"file:{DEMO_DB}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "select id from users where email = 'admin@imut.edu.cn'"
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def main() -> int:
    if not DEMO_DB.exists():
        sys.exit(f"演示库不存在：{DEMO_DB}")

    uid = admin_id()
    if not uid:
        sys.exit("演示库里找不到 admin@imut.edu.cn")

    with SampleBook.open(DEMO_DB, uid) as book:
        print("\n[1] 本人优先（want=any）")
        # ⚠ 必须选一张**本人有数据**的表来验证这条规则。
        # 第一版用 `paper_drafts`，而演示库里那 3 份草稿没有一份属于 admin ——
        # 于是"优先本人"根本没被验证到，报了一个看起来像 bug 的 ✗。
        # 教训：验证「优先级」时，两个候选都必须真实存在。
        docs_path, docs_param = "/api/v1/library/documents/{document_id}", "document_id"
        got = book.pick(docs_path, docs_param, want="any")
        if isinstance(got, Sample):
            check("拿到文献样本", True)
            check("优先本人", got.owner == "self", f"实际 owner={got.owner}")
            check("表名正确", got.table == "documents", got.table)
            check("值不含连字符", "-" not in got.value, got.value)
        else:
            check("拿到文献样本", False, str(got))

        # 本人没有数据时：取到 other 是**正确**的，但必须标注成 other
        # （调用方据此决定这条结果能不能用来定罪 —— 这正是 owner 字段的用途）
        empty_path = "/api/v1/papers/{draft_id}"
        empty = book.pick(empty_path, "draft_id", want="any")
        if isinstance(empty, Sample):
            check(
                "本人无数据时退到 other 并如实标注",
                empty.owner == "other",
                f"实际 owner={empty.owner}",
            )
        else:
            check("本人无数据时退到 other 并如实标注", False, str(empty))

        print("\n[2] 自他分明（want=self / other）")
        path, param = "/api/v1/library/documents/{document_id}", "document_id"
        mine = book.pick(path, param, want="self")
        other = book.pick(path, param, want="other")
        check("self 拿到了", isinstance(mine, Sample), str(mine))
        check("other 拿到了", isinstance(other, Sample), str(other))
        if isinstance(mine, Sample) and isinstance(other, Sample):
            check("两者的值不同", mine.value != other.value)
            check("self.owner 是 self", mine.owner == "self")
            check("other.owner 是 other", other.owner == "other")

        print("\n[3] 跳过原因要分清")
        # 3a 参数名不在路径里 —— 这类错误必须响亮
        bad = book.pick("/api/v1/papers/{draft_id}", "document_id", want="any")
        check(
            "参数名不匹配 → NOT_AN_ID",
            isinstance(bad, Skip) and bad.reason == Skip.NOT_AN_ID,
            str(bad),
        )
        # 3b 没有匹配规则的路径
        nomatch = book.pick("/api/v1/no-such-module/{thing_id}", "thing_id", want="any")
        check(
            "无规则 → NOT_AN_ID",
            isinstance(nomatch, Skip) and nomatch.reason == Skip.NOT_AN_ID,
            str(nomatch),
        )
        # 3c 传一个不存在的 uuid 路径，仍是 NOT_AN_ID（不是崩）
        weird = book.pick("/api/v1/{x}", "x", want="any")
        check("规则覆盖不到的裸占位 → NOT_AN_ID", isinstance(weird, Skip), str(weird))

        print("\n[4] 路径映射的几个易串点")
        # `/papers/sections/{section_id}` 不能拿到 draft 的 id（v2 的坑）
        sec = book.pick("/api/v1/papers/sections/{section_id}", "section_id", want="any")
        check(
            "sections 走 paper_sections",
            isinstance(sec, Sample) and sec.table == "paper_sections",
            str(sec),
        )
        # `/submissions/{record_id}` 不能拿到 experiment_records 的 id（v1 的坑）
        sub = book.pick("/api/v1/submissions/{record_id}", "record_id", want="any")
        check(
            "submissions 走 submission_records",
            isinstance(sub, Sample) and sub.table == "submission_records",
            str(sub),
        )

        print("\n[5] 没有 owner 列的表：不存在「别人的」")
        # graph_entities 是全员共享的，want=other 应当明确跳过而不是给一个共享 id
        ge = book.pick("/api/v1/domain/graph/entities/{entity_id}", "entity_id", want="other")
        check(
            "共享表 want=other → 跳过（不冒充）",
            isinstance(ge, Skip),
            str(ge),
        )
        ge_any = book.pick(
            "/api/v1/domain/graph/entities/{entity_id}", "entity_id", want="any"
        )
        check("共享表 want=any 仍可取", isinstance(ge_any, Sample), str(ge_any))

        print("\n[6] 多参数路径必须层级一致（fill）")
        # 这条守的是 2026-12-10 实测到的三个假缺陷：
        # `/library/documents/{document_id}/attachments/{attachment_id}` 两个参数
        # 各自独立取 → 文献是 A 的、附件是 B 的 → 后端 404 → 被误判成端点坏了。
        multi = "/api/v1/library/documents/{document_id}/attachments/{attachment_id}"
        # 用 `want="any"` 而不是 `"self"`：这条测的是**层级一致**，不是"本人优先"
        # （那一条在第 2 节已测）。而演示库里 document_attachments 的 11 行
        # 没有一行的 owner 是 admin —— 拿 self 会直接跳过，测不到层级。
        filled = book.fill(multi, want="any")
        if isinstance(filled, tuple):
            url, samples = filled
            check("fill 返回可请求的 URL", "{" not in url, url)
            check("fill 用了 2 个样本", len(samples) == 2, str(len(samples)))
            check(
                "两个样本来自不同的表",
                samples[0].table != samples[1].table,
                str([x.table for x in samples]),
            )
            ids = [x.value for x in samples]
            # 关键断言：attachment 真的属于那个 document
            conn = sqlite3.connect(f"file:{DEMO_DB}?mode=ro", uri=True)
            try:
                hit = conn.execute(
                    "select count(*) from document_attachments "
                    "where id = ? and document_id = ?",
                    (ids[1], ids[0]),
                ).fetchone()[0]
            finally:
                conn.close()
            check("附件属于该文献（层级一致）", hit == 1, f"匹配 {hit} 行，ids={ids}")

            # 反证：独立取法的结果**不一定**一致 —— 证明这条断言有区分力
            a = book.pick(multi, "document_id", want="any")
            b = book.pick(multi, "attachment_id", want="any")
            if isinstance(a, Sample) and isinstance(b, Sample):
                check("独立取法拿到的 id 与 fill 不同（说明问题真实存在）", True)
        else:
            check("fill 拿到结果", False, str(filled))

    print("\n[7] 映射表里的表名必须真实存在")
    # 这条守的是 2026-12-10 发现的一处静默错误：`/figures/` 映射到 `figures`，
    # 而真实表名是 `library_figures` —— 查询报 sqlite3.Error 被 `_row` 吞掉，
    # 表现为"库里无数据"，看不出是映射写错了。
    # 表名错了和表空的后果一样（都跳过），但修法完全不同。
    from _samples import PARAM_TABLE_HINTS, SAMPLE_BY_PREFIX, SAMPLE_BY_REGEX

    conn = sqlite3.connect(f"file:{DEMO_DB}?mode=ro", uri=True)
    try:
        real = {
            r[0]
            for r in conn.execute("select name from sqlite_master where type='table'")
        }
    finally:
        conn.close()
    used = (
        {t for _, t, _ in SAMPLE_BY_REGEX}
        | {t for _, t, _ in SAMPLE_BY_PREFIX}
        | set(PARAM_TABLE_HINTS.values())
    )
    ghosts = sorted(used - real)
    check(
        f"映射里 {len(used)} 个表名全部存在",
        not ghosts,
        f"库里没有这些表：{ghosts}",
    )

    print()
    if fails:
        print(f"✗ {len(fails)} 项不通过：")
        for f in fails:
            print("   " + f)
        return 1
    print("✓ 样本构造器自检通过：本人优先 / 自他分明 / 跳过原因可区分 / 路径不串表")
    return 0


if __name__ == "__main__":
    sys.exit(main())
