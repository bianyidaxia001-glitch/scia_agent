"""核查组员 A 声称修复的 11 个问题是否真的修了。

用法（在仓库根目录）：
    python _核查组员A修复.py

只读 origin/dev-a 的代码，不切分支、不改工作区。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BRANCH = "origin/dev-a"

results: list[tuple[str, bool, str]] = []


def show(path: str) -> str | None:
    """读取分支上某文件内容；不存在返回 None。"""
    r = subprocess.run(
        ["git", "show", f"{BRANCH}:{path}"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return r.stdout if r.returncode == 0 else None


def exists(path: str) -> bool:
    return show(path) is not None


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    mark = "PASS" if ok else "FAIL"
    print(f"  [{mark}] {name}" + (f"  → {detail}" if detail else ""))


def main() -> int:
    print("=" * 70)
    print(f"核查对象：{BRANCH}")
    head = subprocess.run(
        ["git", "rev-parse", "--short", BRANCH],
        cwd=ROOT, capture_output=True, text=True,
    ).stdout.strip()
    print(f"最新提交：{head}")
    print("=" * 70)

    # ---------- 第一批：能不能启动 ----------
    print("\n【第一批 · 让项目能启动】")

    req = show("backend/requirements.txt") or ""
    has_pymupdf = bool(re.search(r"(?i)pymupdf", req))
    check("问题1a  requirements.txt 加入 pymupdf", has_pymupdf,
          "" if has_pymupdf else "仍是原样，fitz 装不上")

    pie = show("backend/app/services/pdf_image_extract.py") or ""
    # 延迟导入：fitz 的 import 不在文件顶层
    top_level_fitz = any(
        line.strip().startswith("import fitz") or line.strip().startswith("from fitz")
        for line in pie.splitlines()[:15]
    )
    nested_fitz = bool(re.search(r"^\s+import fitz", pie, re.M))
    check("问题1b  fitz 改为函数内延迟导入", (not top_level_fitz) or nested_fitz,
          "顶层 import" if top_level_fitz and not nested_fitz else "已延迟")

    dpp = show("frontend/src/components/DocProcessPanel.vue") or ""
    bad_disabled = re.findall(r':disabled="loading"', dpp)
    check("问题2   修掉 :disabled=\"loading\" 类型错", len(bad_disabled) == 0,
          f"仍有 {len(bad_disabled)} 处" if bad_disabled else "已改")

    # ---------- 第二批：数据流 ----------
    print("\n【第二批 · 让数据真通】")

    tr_service = show("backend/app/services/translate.py") or ""
    tr_api = show("backend/app/api/v1/translate.py") or ""

    uses_doc_id = "document_id" in tr_api
    check("问题3a  接口改为接收 document_id（不是 text）", uses_doc_id,
          "" if uses_doc_id else "仍收 text，数据流断的")

    no_mock = "mockText" not in dpp
    check("问题4a  前端删掉硬编码 mockText", no_mock,
          "" if no_mock else "mockText 还在，结果仍是写死的")

    uses_http = bool(re.search(r"from\s+['\"]@?/?[\w@/]*api/http['\"]", dpp)) or "http.post" in dpp
    no_raw_axios = "import axios from 'axios'" not in dpp and 'import axios from "axios"' not in dpp
    check("问题5   前端改用项目 http 封装（不用裸 axios）", uses_http and no_raw_axios,
          f"http={'Y' if uses_http else 'N'} 裸axios={'Y' if not no_raw_axios else 'N'}")

    # 三个接口是否齐（路由名可能叫 /text、/translate、/translate-text 等）
    routes = re.findall(r'@router\.(?:post|get)\("([^"]+)"', tr_api)
    has_translate = any(
        r.rstrip("/").endswith(("text", "translate", "translation")) for r in routes
    )
    has_summarize = any("summar" in r for r in routes)
    has_keywords = any("keyword" in r for r in routes)
    check("问题6   A04 三接口齐全（翻译/总结/关键词）",
          has_translate and has_summarize and has_keywords,
          f"找到: {routes}")

    # ---------- 第三批：安全与质量 ----------
    print("\n【第三批 · 安全与质量】")

    pe = show("backend/app/api/v1/pdf_export.py") or ""
    has_path_param = "{pdf_path:path}" in pe or "{pdf_path}" in pe
    check("问题7a  pdf_export 不再收客户端文件路径", not has_path_param,
          "仍有 pdf_path 参数" if has_path_param else "已改收 id")

    pi = show("backend/app/api/v1/pdf_images.py") or ""
    has_pdf_path_field = bool(re.search(r"pdf_path\s*:\s*str", pi))
    check("问题7b  pdf_images 不再收客户端文件路径", not has_pdf_path_field,
          "仍有 pdf_path: str" if has_pdf_path_field else "已改收 id")

    p2d = show("backend/app/services/pdf_to_docx.py") or ""
    has_pic = "add_picture" in p2d or "extract_image" in p2d
    check("问题8a  A06 提取图片（add_picture / extract_image）", has_pic,
          "" if has_pic else "仍然一张图都不导")

    bad_heading = bool(re.search(r"len\(line\)\s*<\s*\d+", p2d))
    check("问题8b  A06 去掉 len(line)<N 的标题猜测", not bad_heading,
          "仍在用字数猜标题" if bad_heading else "已改")

    # A07 返回的 URL 能不能真的取到图：
    # 若代码仍拼 /static/xxx，则 main.py 必须真的 app.mount("/static", ...)
    # 注意：main.py 里本来就有一个 app.mount("/assets", ...)，不能拿 StaticFiles 泛泛判断
    main_py = show("backend/app/main.py") or ""
    mounts_static = bool(re.search(r'mount\(\s*["\']/static["\']', main_py))
    returns_static = "/static/" in pie
    ok9 = (not returns_static) or mounts_static
    check("问题9   A07 图片 URL 可访问", ok9,
          f"返回/static={'Y' if returns_static else 'N'} "
          f"挂载/static={'Y' if mounts_static else 'N'}")

    tt = show("backend/tests/test_translate.py") or ""
    fake_assert = bool(re.search(r"in\s*\[\s*200\s*,\s*401\s*,\s*403\s*\]", tt))
    check("问题10a 测试不再是假断言（不再接受 401）", not fake_assert,
          "仍接受 401/403，永不失败" if fake_assert else "已改")

    has_a06_test = exists("backend/tests/test_pdf_export.py") or "pdf_export" in (
        show("backend/tests/test_translate.py") or ""
    )
    print(f"  [INFO] A06/A07 测试文件：{'有' if has_a06_test else '未发现独立测试文件'}")

    # ---------- 组员声称新增：A07 图片 GET 流接口 ----------
    print("\n【组员额外声称 · A07 图片 GET 流接口】")
    get_routes = re.findall(r'@router\.get\("([^"]+)"', pi)
    has_get = len(get_routes) > 0
    check("有 GET 接口", has_get, f"{get_routes}" if get_routes else "没找到 @router.get")

    if has_get:
        # 新增接口是否又引入了路径穿越
        risky = any(":path" in r or "{" in r and "path" in r.lower() for r in get_routes)
        check("新增 GET 接口没有路径穿越风险", not risky,
              f"可疑路由: {get_routes}" if risky else "形参看着安全（需人工确认）")

    # ---------- 汇总 ----------
    print("\n" + "=" * 70)
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"自动检查：{passed}/{total} 通过")
    failed = [(n, d) for n, ok, d in results if not ok]
    if failed:
        print("\n未通过项：")
        for n, d in failed:
            print(f"  ✗ {n}" + (f"  → {d}" if d else ""))
    print("\n注意：静态检查只能证明「代码形状对」，不能证明「跑起来对」。")
    print("下一步必须实跑：pytest 全量 + vue-tsc + 真机点三个按钮。")
    print("=" * 70)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
