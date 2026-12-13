"""流程 8：开题 PPT。按大纲 + `proposal` 模板生成 .pptx，验证「真出了文件、模板真生效」。

## 为什么挑 `proposal`（开题）而不是自由大纲

三套模板（组会 / 开题·中期 / 答辩）是这个项目**最像"给研究生院的东西"**的部分，
也是唯一已完成的机构向能力。只验自由大纲等于没验模板这条线。

## pptx 的"真假"怎么判

`.pptx` 本质是 zip。所以：
- 前 4 字节必须是 `PK\\x03\\x04` —— 不是就说明返回的是错误页/JSON
- 体积要 > 10 KB —— 几百字节的 zip 只可能是空文档
- `Content-Type` 要是 pptx 的 MIME

三条都过，才敢说"用户能下载到一个能打开的 PPT"。只看状态码 200 会把
「返回一段 JSON 说导出成功」也算通过。

## 先验能力，再验生成

`GET /ppt/availability` 会告诉我们 `python-pptx` 装没装。没装时导出接口会 503，
那属于环境问题而不是代码问题 —— 走查要能区分，否则每次换机器都报"PPT 坏了"。
"""

from __future__ import annotations

NAME = "8 开题 PPT"
NEEDS: list[str] = []

#: 大纲：三节 + 一个图表占位。带 `一、` 序号是因为导出器支持三种节标题写法，
#: 这里用最常见的那种（学生手写大纲就是这个样子）。
OUTLINE = """一、研究背景与问题
- 审计合伙人轮换制度在 2018 年修订后强制实施
- 现有文献对轮换与审计质量的关系结论不一致
- 本文关注客户专有知识在轮换中的流失机制

二、研究设计
- 样本：2015–2024 年 A 股上市公司
- 方法：多期双重差分，处理组为强制轮换样本
- 指标：可操纵应计、审计费用率

三、预期贡献
- 补充轮换制度经济后果的中国证据
- 为监管机构评估轮换期限提供参考
"""


def run(ctx) -> None:
    # ---- 8a 能力自检（把"环境没装"与"代码坏了"分开）
    avail = ctx.api("GET", "/achievements/ppt/availability", expect=200, step="8a 导出能力自检")
    ctx.steps.append({"step": "8a-提示", "ms": 0,
                      "status": f"availability={ {k: v for k, v in avail.items() if k != 'message'} }"})
    if avail.get("available") is False:
        from _common import Skipped
        raise Skipped(
            f"当前环境不支持导出 PPT：{avail.get('message') or avail}。"
            "这是环境问题（多半 python-pptx 没装），不是链路断了"
        )

    # ---- 8b 模板清单里要有 proposal
    opts = ctx.api("GET", "/achievements/ppt/options", expect=200, step="8b 模板清单")
    templates = opts.get("templates") or opts.get("academic_templates") or []
    ctx.check_not_empty(templates, "8b 模板清单", "学术模板列表")
    ids = {(t.get("id") or t.get("value") or "").strip() for t in templates}
    ctx.check(
        "proposal" in ids, "8b 模板清单",
        f"模板清单里没有 proposal（开题/中期）。实际有：{sorted(ids)}",
    )

    # ---- 8c 生成 pptx
    body = {
        "title": f"{ctx.run_tag} 开题报告：审计合伙人轮换",
        "subtitle": "走查自动生成",
        "outline": OUTLINE,
        "template": "proposal",
        "theme": "academic_blue",
    }
    path = "/achievements/ppt/outline"
    data, ctype = _download_json_post(ctx, path, body, step="8c 生成开题 PPT")

    # ---- 8d 真的是 pptx
    ctx.check(
        data[:4] == b"PK\x03\x04", "8d 产物校验",
        f"返回的不是 zip 容器（前 4 字节 {data[:4]!r}，Content-Type={ctype}）。"
        ".pptx 本质是 zip，不是 PK 开头的只可能是错误页或 JSON",
    )
    ctx.check(
        len(data) > 10_000, "8d 产物校验",
        f"文件只有 {len(data)} 字节 —— 空文档的 zip 也能过 200，这个体积说明里面没内容",
    )
    if "openxml" not in (ctype or "").lower() and "presentation" not in (ctype or "").lower():
        ctx.steps.append({"step": "8d-警告", "ms": 0,
                          "status": f"Content-Type 不像 pptx：{ctype}"})

    # ---- 8e 里面真有幻灯片（不能只是能解压的空壳）
    n_slides = _count_slides(data)
    ctx.check(
        n_slides >= 3, "8e 幻灯片数量",
        f"只有 {n_slides} 张幻灯片 —— 大纲写了三节，模板应该产出封面 + 目录 + 至少三节",
    )
    ctx.steps.append({"step": "8e-提示", "ms": 0, "status": f"{n_slides} 张幻灯片，{len(data) // 1024} KB"})

    ctx.data["ppt_bytes"] = len(data)


def _download_json_post(ctx, path: str, body: dict, *, step: str) -> tuple[bytes, str]:
    """POST 一个 JSON 请求体，拿二进制响应。

    `ctx.api` 会尝试 json 解析响应体，对 pptx 不适用；`ctx.download` 只支持 GET。
    这里补上「POST + 二进制返回」这一种，避免为它去改 common 的通用路径。
    """
    import json as _json
    import urllib.request as _ur

    import _common

    req = _ur.Request(
        ctx.base + path,
        data=_json.dumps(body, ensure_ascii=False).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {ctx.token}",
        },
    )
    with _common._OPENER.open(req, timeout=300) as resp:  # noqa: SLF001 - 复用同一个 opener
        return resp.read(), resp.headers.get("Content-Type", "")


def _count_slides(data: bytes) -> int:
    """数 pptx 里的幻灯片。

    不引 python-pptx（走查不该依赖被测环境的库 —— 那正好是 8a 要验的东西）。
    直接看 zip 里 `ppt/slides/slideN.xml` 的条目数。
    """
    import io
    import zipfile

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return len([n for n in zf.namelist()
                        if n.startswith("ppt/slides/slide") and n.endswith(".xml")])
    except zipfile.BadZipFile:
        return 0
