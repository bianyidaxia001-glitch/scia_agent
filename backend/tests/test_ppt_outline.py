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
    content, filename, _hints = module.build_outline_pptx(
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
    content, _, _hints = module.build_outline_pptx(
        title="短", subtitle=None, author=None, outline=outline
    )
    prs = _read_pptx(content)
    # 1 封面 + 3 节 = 4（没有目录）
    assert len(prs.slides) == 4


def test_long_section_splits_into_continuation_pages():
    """条目超过 8 条要续页，不能挤在一页里缩成蚂蚁字。"""
    bullets = "\n".join(f"- 第 {i} 条要点" for i in range(1, 12))
    outline = f"一、很多条目\n{bullets}\n"
    content, _, _hints = module.build_outline_pptx(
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
    content, _, _hints = module.build_outline_pptx(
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
    content, _, _hints = module.build_outline_pptx(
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


# ---------------------------------------------------------------------------
# 五、学术模板（B5-26）
# ---------------------------------------------------------------------------


def test_three_templates_available():
    """三套模板，id 不重复，节结构各不相同。

    「各不相同」是这条用例的重点：如果三套节结构一样，
    那就只是「换个封面」—— 而计划表明确要求「不是换个封面」。
    """
    from app.services import ppt_templates

    assert len(ppt_templates.TEMPLATES) == 3
    assert {t.id for t in ppt_templates.TEMPLATES} == {
        "group-meeting",
        "proposal",
        "defense",
    }

    structures = [tuple(s.title for s in t.sections) for t in ppt_templates.TEMPLATES]
    assert len(set(structures)) == 3, "三套模板的节结构重复了"


def test_proposal_has_more_sections_than_group_meeting():
    """开题比组会需要更长的骨架（20–30 分钟 vs 10–15 分钟）。

    这条守的是「节结构要匹配时长」这个设计意图。若哪天有人把三套
    模板都改成 4 节，功能不会报错，但开题汇报会讲不满时间。
    """
    from app.services import ppt_templates

    group = ppt_templates.resolve("group-meeting")
    proposal = ppt_templates.resolve("proposal")
    assert group is not None and proposal is not None
    assert len(proposal.sections) > len(group.sections)
    assert proposal.minutes > group.minutes


@pytest.mark.parametrize("template_id", ["group-meeting", "proposal", "defense"])
def test_blank_outline_uses_template_skeleton(template_id: str):
    """**空大纲 + 选模板 → 按模板生成骨架**（B5-26 的交付标准）。

    三套各生成一次，断言：页数 > 0、返回值里的提示为空
    （骨架不缺节，所以不该有「还缺这些节」的提示）。
    """
    pytest.importorskip("pptx", reason="未安装 python-pptx")
    from app.services import ppt_outline, ppt_templates

    content, filename, hints = ppt_outline.build_outline_pptx(
        title="骨架测试",
        subtitle=None,
        author="测试",
        outline="",
        template_id=template_id,
    )

    assert len(content) > 1000, "生成的文件太小，可能是空 PPT"
    assert filename.endswith(".pptx")

    # 骨架由模板生成，节数应与模板一致 → 不该提示「缺节」
    template = ppt_templates.resolve(template_id)
    assert template is not None
    assert hints == [], f"骨架不该缺节，却提示：{hints}"

    # 读回文件确认节标题都在
    import io

    from pptx import Presentation

    prs = Presentation(io.BytesIO(content))
    all_text = " ".join(
        shape.text_frame.text
        for slide in prs.slides
        for shape in slide.shapes
        if shape.has_text_frame
    )
    for section in template.sections:
        assert section.title in all_text, f"骨架里缺了「{section.title}」这一节"


def test_blank_outline_without_template_still_400():
    """空大纲 + 没选模板 → 仍然 400，且提示要说明「可以选模板」。

    这条防的是「允许空大纲」这次改动顺手把校验删了 ——
    没有模板又没内容时生成出来的是一份空白 PPT，用户以为导出成功。
    """
    from app.core.errors import ApiError
    from app.services import ppt_outline

    with pytest.raises(ApiError) as excinfo:
        ppt_outline.build_outline_pptx(
            title="x", subtitle=None, author=None, outline="   ", template_id=None
        )
    assert excinfo.value.status_code == 400
    # 提示要说清两条出路，只说「大纲是空的」用户不知道还能选模板
    assert "模板" in excinfo.value.message


def test_user_outline_is_not_overwritten_by_template():
    """**填了大纲就按大纲走**，模板只用来算「缺哪几节」。

    优先级反了的话，用户写的内容会被模板骨架顶掉 —— 那是数据丢失，
    而且界面上「导出成功」，看不出自己写的东西没了。
    """
    pytest.importorskip("pptx", reason="未安装 python-pptx")
    from app.services import ppt_outline

    outline = "一、我的自定义章节\n- 用户自己写的条目甲\n- 用户自己写的条目乙"
    content, _name, hints = ppt_outline.build_outline_pptx(
        title="优先级测试",
        subtitle=None,
        author=None,
        outline=outline,
        template_id="proposal",
    )

    import io

    from pptx import Presentation

    prs = Presentation(io.BytesIO(content))
    all_text = " ".join(
        shape.text_frame.text
        for slide in prs.slides
        for shape in slide.shapes
        if shape.has_text_frame
    )
    assert "用户自己写的条目甲" in all_text, "用户写的内容被模板覆盖了"
    assert "我的自定义章节" in all_text
    # 模板里「研究背景与意义」这些用户没写的节，不该被自动插入
    assert "研究背景与意义" not in all_text, "missing 的节不该自动插入（会打乱用户顺序）"
    # 但要在提示里告诉他还缺什么
    assert hints, "缺节时应有提示"
    assert "还缺这些节" in hints[0]


def test_missing_section_matching_tolerates_short_titles():
    """「研究背景」与「研究背景与意义」算同一节（标题匹配用包含）。

    用户几乎不会逐字照抄模板标题。精确相等会让「写了 5 节」被判成
    「缺 6 节」，提示淹没在噪声里也就没人看。
    """
    from app.services import ppt_templates

    proposal = ppt_templates.resolve("proposal")
    assert proposal is not None
    missing = ppt_templates.merge_missing(
        proposal,
        ["研究背景", "国内外研究现状", "研究内容", "研究方法", "创新点", "预期成果"],
    )
    assert missing == [], f"应全部匹配上，实际缺：{missing}"


def test_template_options_include_section_preview():
    """模板清单要带节结构预览，前端才能显示「这套模板有哪几节」。"""
    from app.services import ppt_templates

    opts = ppt_templates.options()
    assert len(opts) == 3
    for item in opts:
        assert item["id"] and item["label"] and item["hint"]
        assert isinstance(item["minutes"], int) and item["minutes"] > 0
        sections = item["sections"]
        assert len(sections) >= 4
        for section in sections:
            assert section["title"]
            assert section["min_items"] <= section["max_items"]
            assert section["hint"]


# ---------------------------------------------------------------------------
# 六、版式库与 _fit_font（B5-28）
# ---------------------------------------------------------------------------


def test_fit_font_keeps_short_text_at_max_size():
    """短条目用最大字号，不降。"""
    from app.services import ppt_outline

    size, text = ppt_outline._fit_font("短句", width=11.1, height=0.62)
    assert size == 16
    assert text == "短句"


def test_fit_font_drops_size_before_truncating():
    """**先降字号，不截断** —— 这是 B5-28 的核心修正。

    原来 `_clip_text(text, 90)` 是硬截：一条 72 字的要点在 16pt 下放不下，
    旧实现会砍掉一截（内容丢失且无提示）。现在降到 14pt 就能放下，
    文字完整保留。断言「一个字都没少」。
    """
    from app.services import ppt_outline

    text = "这是一条中等长度的要点，需要降一档字号才放得下" * 3
    size, out = ppt_outline._fit_font(text, width=11.1, height=0.62)
    assert size < 16, "应该降了字号"
    assert out == text, f"不该截断，实际丢了 {len(text) - len(out)} 字"


def test_fit_font_truncates_only_when_smallest_size_overflows():
    """连 12pt 都放不下才截断，且截断后带省略号。"""
    from app.services import ppt_outline

    huge = "字" * 900
    size, out = ppt_outline._fit_font(huge, width=11.1, height=0.62)
    assert size == 12
    assert len(out) < len(huge)
    assert out.endswith("…")


def test_fit_font_capacity_grows_with_box():
    """框大一些，同一段文字用的字号不该更小。

    守的是「容量估算方向没搞反」：宽高变大而容量变小是明显的符号错误。
    """
    from app.services import ppt_outline

    text = "中等长度的一条要点内容需要占两行" * 2
    small_size, _ = ppt_outline._fit_font(text, width=5.0, height=0.5)
    large_size, _ = ppt_outline._fit_font(text, width=11.0, height=1.2)
    assert large_size >= small_size


@pytest.mark.parametrize("layout", ["bullets", "two-col", "table", "conclusion", "split", "full-figure"])
def test_all_six_layouts_render(layout: str):
    """六种版式都能渲染出非空 PPT（B5-28 的交付标准）。

    `split` / `full-figure` 在没有图时会退回 bullets —— 那是刻意的降级，
    返回的文件仍然有效。所以这里只断言「能生成」，不假设一定有图。
    """
    pytest.importorskip("pptx", reason="未安装 python-pptx")
    from app.services import ppt_outline

    outline = f"# 版式测试 [{layout}]\n- 第一条内容\n- 第二条内容\n- 第三条内容"
    content, filename, _hints = ppt_outline.build_outline_pptx(
        title="版式", subtitle=None, author=None, outline=outline
    )
    assert len(content) > 5000
    assert filename.endswith(".pptx")


def test_layout_mark_is_parsed_and_stripped_from_title():
    """版式标记从标题里摘掉，不留「[two-col]」在页面上。

    留着的话，投影上会出现「主要结果 [two-col]」这种内部标记 ——
    用户不会知道那是什么，只会觉得软件没做完。
    """
    from app.services import ppt_outline

    sections = ppt_outline.parse_outline("# 主要结果 [two-col]\n- 甲\n- 乙")
    assert sections[0].title == "主要结果"
    assert sections[0].layout == "two-col"


def test_unknown_layout_falls_back_to_bullets():
    """未知版式名退回 bullets，不报错（与 `ppt_theme.resolve` 同口径）。"""
    pytest.importorskip("pptx", reason="未安装 python-pptx")
    from app.services import ppt_outline

    content, _n, _h = ppt_outline.build_outline_pptx(
        title="兜底", subtitle=None, author=None,
        outline="# 测试 [no-such-layout]\n- 一条",
    )
    assert len(content) > 1000


def test_table_layout_recognises_kv_pairs():
    """「标签：值」条目能被拆成两列；拆不开时整节退回 bullets。"""
    from app.services import ppt_outline

    assert ppt_outline._split_kv("激光功率：200 W") == ("激光功率", "200 W")
    assert ppt_outline._split_kv("致密度=99.2%") == ("致密度", "99.2%")
    # 连字符不算分隔符：材料名里全是连字符
    assert ppt_outline._split_kv("Ti-6Al-4V 试样") is None
    # 没有分隔符的整句拆不开
    assert ppt_outline._split_kv("这是一句没有冒号的话") is None


# ---------------------------------------------------------------------------
# 七、真嵌图（B5-27）
# ---------------------------------------------------------------------------


def _tiny_png(tmp_path, name: str = "fig.png") -> tuple[str, str]:
    """造一张 PNG 并放进 storage，返回 (存储键, 绝对路径)。"""
    pillow = pytest.importorskip("PIL.Image", reason="未安装 Pillow")
    from app.services import storage

    buffer = io.BytesIO()
    pillow.new("RGB", (800, 500), (120, 160, 220)).save(buffer, format="PNG")

    stored = storage.save_stream(
        io.BytesIO(buffer.getvalue()), filename=name, owner_id=None, max_bytes=5 * 1024 * 1024
    )
    return stored.key, str(storage.resolve(stored.key))


def test_figure_is_embedded_as_picture_not_text(tmp_path):
    """PPT 里图是**嵌入的图片**，不是占位文字（B5-27 的交付标准）。

    ## 断言方式

    读回 pptx，统计 `shape_type == PICTURE` 的形状。
    比「文件变大了」可靠：文字也能让文件变大。
    """
    pytest.importorskip("pptx", reason="未安装 python-pptx")
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    from app.services import ppt_outline

    key, _path = _tiny_png(tmp_path)

    outline = "# 主要结果\n- 图1 孔隙率随激光功率的变化\n- 补充说明一句"
    content, _n, _h = ppt_outline.build_outline_pptx(
        title="嵌图", subtitle=None, author=None, outline=outline, figures=[key]
    )

    prs = Presentation(io.BytesIO(content))
    pictures = [
        shape
        for slide in prs.slides
        for shape in slide.shapes
        if shape.shape_type == MSO_SHAPE_TYPE.PICTURE
    ]
    assert len(pictures) == 1, f"应嵌入 1 张图，实际 {len(pictures)}"

    # 图要够大，不能是缩略图。
    #
    # 阈值取 45% 而不是 70%：`_fit_image` 等比缩放，图能画多大取决于
    # **原图纵横比**。测试图 800×500（1.6:1）在 4.45 英寸高的图区里
    # 只能到 7.1 英寸宽（约 53% 页宽）—— 再放大就变形了。
    # 45% 足以区分「整页大图」与「角落缩略图」。
    assert pictures[0].width > prs.slide_width * 0.45


def test_figure_only_attaches_to_sections_with_figure_bullets(tmp_path):
    """没有「图N」条目的节不会挂图 —— 不硬塞。

    硬塞会把第 3 张图放进与它无关的章节，而听众会以为那是该节的证据。
    """
    pytest.importorskip("pptx", reason="未安装 python-pptx")
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    from app.services import ppt_outline

    key, _p = _tiny_png(tmp_path)
    outline = "# 背景\n- 无关内容\n\n# 结果\n- 图1 主要结果"

    content, _n, hints = ppt_outline.build_outline_pptx(
        title="分配", subtitle=None, author=None, outline=outline, figures=[key]
    )

    prs = Presentation(io.BytesIO(content))
    for index, slide in enumerate(prs.slides):
        has_pic = any(
            s.shape_type == MSO_SHAPE_TYPE.PICTURE for s in slide.shapes
        )
        # 只有「结果」那一页该有图（封面/目录/背景都没有）
        text = " ".join(
            sh.text_frame.text for sh in slide.shapes if sh.has_text_frame
        )
        if "背景" in text and "结果" not in text:
            assert not has_pic, f"第 {index + 1} 页（背景）不该有图"


def test_extra_figures_are_skipped_with_hint(tmp_path):
    """图多过「图N」条目时，多出来的跳过并给提示。"""
    pytest.importorskip("pptx", reason="未安装 python-pptx")
    from app.services import ppt_outline

    k1, _ = _tiny_png(tmp_path, "a.png")
    k2, _ = _tiny_png(tmp_path, "b.png")
    outline = "# 结果\n- 图1 只有一张图的说明"

    _content, _n, hints = ppt_outline.build_outline_pptx(
        title="多图", subtitle=None, author=None, outline=outline, figures=[k1, k2]
    )
    assert any("1 张图没找到对应" in h for h in hints)


def test_figure_bullets_auto_upgrade_layout_to_full_figure():
    """带「图N」条目的节，版式自动升级成 full-figure。

    不升级的话图会和文字挤在 bullets 版式里（那里没有放图的位置，
    `_layout_bullets` 直接不画图）——用户选了图却看不到。
    """
    from app.services import ppt_outline

    sections = ppt_outline.parse_outline("# 结果\n- 图1 说明")
    assert sections[0].layout == "bullets"
    ppt_outline._attach_figures(sections, ["some/key.png"])
    assert sections[0].layout == "full-figure"
    assert sections[0].figures == ["some/key.png"]


def test_explicit_split_layout_is_preserved():
    """用户明确写了 `[split]` 时不被改成 full-figure。"""
    from app.services import ppt_outline

    sections = ppt_outline.parse_outline("# 结果 [split]\n- 图1 说明")
    ppt_outline._attach_figures(sections, ["k.png"])
    assert sections[0].layout == "split"


def test_embedded_figure_suppresses_figure_list_page(tmp_path):
    """有真图时不再生成「图表清单页」。

    否则同一张图先在大图页出现、又在清单里列一次，听众会以为有两张。
    """
    pytest.importorskip("pptx", reason="未安装 python-pptx")
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    from app.services import ppt_outline

    key, _p = _tiny_png(tmp_path)
    outline = "# 结果\n- 图1 说明文字"

    with_fig, _n, _h = ppt_outline.build_outline_pptx(
        title="有图", subtitle=None, author=None, outline=outline, figures=[key]
    )
    without_fig, _n2, _h2 = ppt_outline.build_outline_pptx(
        title="无图", subtitle=None, author=None, outline=outline
    )

    prs_with = Presentation(io.BytesIO(with_fig))
    # 封面 + 结果页 = 2 页（不该多出清单页）
    assert len(prs_with.slides._sldIdLst) == 2

    # 无图版本会生成图表清单页（多一页）
    prs_without = Presentation(io.BytesIO(without_fig))
    assert len(prs_without.slides._sldIdLst) >= 3
