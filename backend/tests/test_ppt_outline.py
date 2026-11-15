"""按大纲制作 PPT 测试（D6）。

## 守什么

1. **解析正确性**：标题与其条目不能错位。第一版实现就是错位的 ——
   看到标题立刻建了个空节，后面的条目全挂到下一节，
   表现为「研究背景」空白、「研究方法」抢走了它的两条。所以这里第一个用例
   就断言「标题 → 条目」的归属关系。
2. **四种写法都得吃**：带中文序号 / 带阿拉伯序号 / 带井号 / 完全不带序号。
   用户不会按我们想的格式写。
3. **产物结构**：页数 = 封面 + 目录 + 各节页；页码连续；16:9。
4. **边界**：空大纲、超节数、条目超长都要有明确行为，不能静默生成烂 PPT。

## 为什么不用 mock 测 python-pptx

排版靠的是真实形状坐标，mock 掉就只剩「函数被调用了」这种空断言。
这个环境已装 python-pptx，直接生成真文件再读回来验，比 mock 可靠。
"""

from __future__ import annotations

import io

import pytest

from app.core.errors import ApiError
from app.services import ppt_outline as module
from app.services.ppt_outline import parse_outline

OUTLINE_ENDPOINT = "/api/v1/achievements/ppt/outline"


# ---------------------------------------------------------------- 解析


def test_heading_and_bullets_are_paired():
    """标题必须和自己下面的条目配对，不能错位到下一节。"""
    sections = parse_outline(
        "一、研究背景\n"
        "- 票据市场统一是准自然实验\n"
        "- 现有文献忽略信息披露质量\n"
        "\n"
        "二、研究方法\n"
        "- DID 双重差分\n"
    )
    assert [s.title for s in sections] == ["研究背景", "研究方法"]
    assert sections[0].bullets == [
        "票据市场统一是准自然实验",
        "现有文献忽略信息披露质量",
    ]
    assert sections[1].bullets == ["DID 双重差分"]


@pytest.mark.parametrize(
    ("text", "expected_titles"),
    [
        ("一、背景\n- a", ["背景"]),
        ("1. 背景\n- a", ["背景"]),
        ("1) 背景\n- a", ["背景"]),
        ("# 背景\n- a", ["背景"]),
        ("## 背景\n- a", ["背景"]),
    ],
)
def test_accepts_four_heading_styles(text: str, expected_titles: list[str]) -> None:
    """章节标题的几种常见写法都要认。"""
    assert [s.title for s in parse_outline(text)] == expected_titles


def test_no_heading_falls_back_to_placeholder_title():
    """完全没写标题、只列了几条要点时，用一个兜底节名而不是报错。"""
    sections = parse_outline("- 第一条\n- 第二条")
    assert len(sections) == 1
    assert sections[0].title == "补充说明"
    assert sections[0].bullets == ["第一条", "第二条"]


def test_short_line_without_marker_becomes_heading():
    """不带任何标记的短句当标题 —— 用户经常就写「研究背景」四个字。"""
    sections = parse_outline("研究背景\n票据市场统一是准自然实验")
    assert sections[0].title == "研究背景"
    assert sections[0].bullets == ["票据市场统一是准自然实验"]


def test_long_line_without_marker_becomes_bullet():
    """长句不能当标题：那会生成一堆一页一行的 PPT。"""
    long_text = "本文利用票据市场统一这一外生冲击构造双重差分模型检验其对企业信息披露质量的影响"
    sections = parse_outline(f"研究背景\n{long_text}")
    assert sections[0].title == "研究背景"
    assert sections[0].bullets == [long_text]


def test_empty_section_gets_placeholder_bullet():
    """只有标题、没有条目的节补一句占位，避免生成空白页。"""
    sections = parse_outline("一、空节\n二、有内容\n- 一条")
    assert sections[0].title == "空节"
    assert sections[0].bullets == ["（本节待补充）"]


def test_blank_outline_rejected():
    """空大纲要报明确错误，不能生成一个只有封面的文件。"""
    for text in ("", "   ", "\n\n\n"):
        with pytest.raises(ApiError) as exc:
            parse_outline(text)
        assert exc.value.code == "OUTLINE_EMPTY"


def test_too_many_sections_rejected():
    """节数超限要拒绝 —— PPT 不是文档。"""
    text = "\n".join(f"{i}. 第 {i} 节\n- 一条" for i in range(1, 60))
    with pytest.raises(ApiError) as exc:
        parse_outline(text)
    assert exc.value.code == "OUTLINE_TOO_LONG"


# ---------------------------------------------------------------- 产物


def _read_pptx(content: bytes):
    from pptx import Presentation

    return Presentation(io.BytesIO(content))


def test_generated_pptx_structure():
    """封面 1 + 目录 1（4 节以上才有）+ 每节 1 页。"""
    outline = (
        "一、研究背景\n- 背景一\n- 背景二\n"
        "二、研究设计\n- 设计一\n"
        "三、主要发现\n- 发现一\n"
        "四、结论\n- 结论一\n"
    )
    content, filename = module.build_outline_pptx(
        title="测试标题", subtitle="副标题", author="张三", outline=outline
    )

    assert filename.endswith(".pptx")
    assert "测试标题" in filename

    prs = _read_pptx(content)
    # 1 封面 + 1 目录 + 4 节 = 6
    assert len(prs.slides) == 6
    # 16:9
    assert round(prs.slide_width / 914400, 2) == 13.33
    assert round(prs.slide_height / 914400, 2) == 7.5


def test_toc_skipped_for_short_deck():
    """3 节以内不加目录：一眼看得完，加目录反而多一页。"""
    outline = "一、A\n- a\n二、B\n- b\n三、C\n- c\n"
    content, _ = module.build_outline_pptx(
        title="短", subtitle=None, author=None, outline=outline
    )
    prs = _read_pptx(content)
    # 1 封面 + 3 节 = 4（没有目录）
    assert len(prs.slides) == 4


def test_long_section_splits_into_continuation_pages():
    """条目超过 8 条要续页，不能挤在一页里缩成蚂蚁字。"""
    bullets = "\n".join(f"- 第 {i} 条要点" for i in range(1, 12))
    outline = f"一、很多条目\n{bullets}\n"
    content, _ = module.build_outline_pptx(
        title="长节", subtitle=None, author=None, outline=outline
    )
    prs = _read_pptx(content)
    # 1 封面（3 节以下无目录）+ 2 页（11 条 → 8 + 3）
    assert len(prs.slides) == 3

    # 续页标题要带（2/2）标记，让读者知道还没完
    titles = [
        shape.text_frame.text
        for slide in prs.slides
        for shape in slide.shapes
        if shape.has_text_frame and "很多条目" in shape.text_frame.text
    ]
    assert any("2/2" in t for t in titles), f"续页没标序号，实际标题：{titles}"


def test_page_numbers_are_continuous():
    """页码要连续到总页数，不能跳号或超界。"""
    outline = "一、A\n- a\n二、B\n- b\n三、C\n- c\n四、D\n- d\n"
    content, _ = module.build_outline_pptx(
        title="页码", subtitle=None, author=None, outline=outline
    )
    prs = _read_pptx(content)
    total = len(prs.slides)

    # 页脚只出现在正文页：封面与目录都不带页码（front matter）。
    # 4 节时是「封面 + 目录 + 4 节」，正文从第 3 页开始 —— 所以不能假设
    # 页脚从第 2 页起，那是有目录时才成立的巧合。
    footers = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame and " / " in shape.text_frame.text:
                footers.append(shape.text_frame.text.strip())

    assert footers, "没有找到页脚"
    first_body_page = total - len(footers) + 1
    for offset, text in enumerate(footers):
        expected = first_body_page + offset
        assert text.endswith(f"{expected} / {total}"), (
            f"第 {expected} 页页码错误：{text}（共 {total} 页，{len(footers)} 个页脚）"
        )


def test_bullet_text_is_clipped_not_dropped():
    """超长条目要截断而不是丢掉 —— 丢内容比截断更糟。"""
    long_bullet = "这是一条非常长的要点" * 30
    outline = f"一、截断测试\n- {long_bullet}\n"
    content, _ = module.build_outline_pptx(
        title="截断", subtitle=None, author=None, outline=outline
    )
    prs = _read_pptx(content)
    texts = [
        shape.text_frame.text
        for slide in prs.slides
        for shape in slide.shapes
        if shape.has_text_frame
    ]
    joined = "\n".join(texts)
    assert long_bullet[:20] in joined, "长条目的开头被丢了"


# ---------------------------------------------------------------- 接口


def test_endpoint_returns_real_pptx(client, bearer, make_user):
    """接口要真的回一份可打开的 pptx，不能只回 200。"""
    user = make_user(email="ppt@x.edu.cn")

    resp = client.post(
        OUTLINE_ENDPOINT,
        json={
            "title": "接口测试",
            "subtitle": None,
            "author": "测试",
            "outline": "一、背景\n- 一条要点\n二、方法\n- 一条方法",
        },
        headers=bearer(user),
    )
    assert resp.status_code == 200, resp.text
    # pptx 是 zip，头两字节必须是 PK
    assert resp.content[:2] == b"PK", "不是合法的 zip/pptx"
    assert "presentationml" in resp.headers["content-type"]

    prs = _read_pptx(resp.content)
    assert len(prs.slides) >= 3  # 封面 + 2 节


def test_endpoint_rejects_blank_outline(client, bearer, make_user):
    """空大纲返回业务错误码，不是 500。"""
    user = make_user(email="ppt2@x.edu.cn")
    resp = client.post(
        OUTLINE_ENDPOINT,
        json={"title": "空", "outline": "   "},
        headers=bearer(user),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "OUTLINE_EMPTY"


def test_endpoint_requires_auth(client):
    """未登录不能生成文件。"""
    resp = client.post(
        OUTLINE_ENDPOINT,
        json={"title": "x", "outline": "一、A\n- a"},
    )
    assert resp.status_code == 401
