"""A04 文献辅助处理三接口（翻译 / 总结 / 关键词）的接口测试。

覆盖点：
- 未登录必须 401
- 登录后能拿到对应字段
- 别人的文献必须 404（不能泄露存在性）
- 文献没有摘要时返回 400 NO_CONTENT
- 大模型调用一律桩掉，不真发请求

注意：统一用 conftest 的 client fixture（带测试库覆盖），
不要用模块级 TestClient(app)，那会连到真实数据库。
"""

from __future__ import annotations

import uuid
from typing import Any


def _stub_llm(monkeypatch, fixed: dict[str, Any]) -> None:
    """把 translate 模块的 extract_structured 换成桩，返回固定结构。"""

    def fake_extract_structured(*, instruction, payload, schema, **kwargs):
        return fixed, "stub-model"

    monkeypatch.setattr("app.services.translate.extract_structured", fake_extract_structured)


# ---------------- 鉴权 ----------------


def test_translate_text_requires_login(client):
    resp = client.post("/api/v1/translate/text", json={"document_id": str(uuid.uuid4())})
    assert resp.status_code == 401


def test_summarize_requires_login(client):
    resp = client.post("/api/v1/translate/summary", json={"document_id": str(uuid.uuid4())})
    assert resp.status_code == 401


def test_keywords_requires_login(client):
    resp = client.post("/api/v1/translate/keywords", json={"document_id": str(uuid.uuid4())})
    assert resp.status_code == 401


# ---------------- 正常返回 ----------------


def test_translate_text_returns_translation(client, make_user, bearer, make_document, monkeypatch):
    user = make_user(email="t1@imut.edu.cn")
    doc = make_document(owner=user, abstract="Laser powder bed fusion of Ti-6Al-4V was studied.")
    _stub_llm(monkeypatch, {"translation": "本文研究了 Ti-6Al-4V 的激光粉末床熔融工艺。"})

    resp = client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id)},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    assert "translation" in resp.json()
    assert len(resp.json()["translation"]) > 0


def test_summarize_returns_summary(client, make_user, bearer, make_document, monkeypatch):
    user = make_user(email="t2@imut.edu.cn")
    doc = make_document(owner=user, abstract="Selective laser melting process optimisation.")
    _stub_llm(monkeypatch, {"summary": "本文优化了选区激光熔化的工艺参数。"})

    resp = client.post(
        "/api/v1/translate/summary",
        json={"document_id": str(doc.id)},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    assert "summary" in resp.json()
    assert len(resp.json()["summary"]) > 5


def test_keywords_returns_list(client, make_user, bearer, make_document, monkeypatch):
    user = make_user(email="t3@imut.edu.cn")
    doc = make_document(owner=user, abstract="Additive manufacturing of aluminium alloys.")
    _stub_llm(monkeypatch, {"keywords": ["增材制造", "铝合金", "工艺参数"]})

    resp = client.post(
        "/api/v1/translate/keywords",
        json={"document_id": str(doc.id)},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    keywords = resp.json()["keywords"]
    assert isinstance(keywords, list)
    assert 1 <= len(keywords) <= 8


# ---------------- 越权与异常 ----------------


def test_summarize_others_document_returns_404(
    client, make_user, bearer, make_document, monkeypatch
):
    """别人的文献必须 404，不能是 403（避免泄露「这篇存在」）。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn")
    doc = make_document(owner=owner)
    _stub_llm(monkeypatch, {"summary": "不该出现"})

    resp = client.post(
        "/api/v1/translate/summary",
        json={"document_id": str(doc.id)},
        headers=bearer(other),
    )

    assert resp.status_code == 404


def test_summarize_without_abstract_returns_400(
    client, make_user, bearer, make_document, monkeypatch
):
    """文献没有摘要时要给明确错误码，不能让模型拿到空串。

    注意：传 "" 会被 conftest 的默认值兜底成样例段落，所以这里用纯空白。
    """
    user = make_user(email="t4@imut.edu.cn")
    doc = make_document(owner=user, abstract="   ")
    _stub_llm(monkeypatch, {"summary": "不该出现"})

    resp = client.post(
        "/api/v1/translate/summary",
        json={"document_id": str(doc.id)},
        headers=bearer(user),
    )

    assert resp.status_code == 400
    assert resp.json()["code"] == "NO_CONTENT"


def test_summarize_unknown_document_returns_404(client, make_user, bearer, monkeypatch):
    user = make_user(email="t5@imut.edu.cn")
    _stub_llm(monkeypatch, {"summary": "不该出现"})

    resp = client.post(
        "/api/v1/translate/summary",
        json={"document_id": str(uuid.uuid4())},
        headers=bearer(user),
    )

    assert resp.status_code == 404


# ---------------- 翻译方向（中英双向） ----------------


def _capture_instruction(monkeypatch) -> dict[str, Any]:
    """把传给模型的 instruction 抓下来，用于断言方向真的变了。

    只断言「返回了 translation」是不够的：不管方向对不对，桩都返回同一段文字。
    真正要验证的是「发给模型的指令」有没有切换。
    """
    captured: dict[str, Any] = {}

    def fake_extract_structured(*, instruction, payload, schema, **kwargs):
        captured["instruction"] = instruction
        captured["payload"] = payload
        return {"translation": "stub"}, "stub-model"

    monkeypatch.setattr("app.services.translate.extract_structured", fake_extract_structured)
    return captured


def test_translate_defaults_to_en2zh(client, make_user, bearer, make_document, monkeypatch):
    """不传 direction 时走英译中，保证老调用不坏。"""
    user = make_user(email="d1@imut.edu.cn")
    doc = make_document(owner=user, abstract="Laser powder bed fusion was studied.")
    captured = _capture_instruction(monkeypatch)

    resp = client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id)},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    assert "中文" in captured["instruction"], "默认方向应当是英译中"


def test_translate_zh2en_uses_english_instruction(
    client, make_user, bearer, make_document, monkeypatch
):
    user = make_user(email="d2@imut.edu.cn")
    doc = make_document(owner=user, abstract="本文研究了激光粉末床熔融工艺。")
    captured = _capture_instruction(monkeypatch)

    resp = client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id), "direction": "zh2en"},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    instruction = captured["instruction"]
    assert "English" in instruction, "中译英的指令必须要求输出英文"
    assert "中文" not in instruction, "中译英的指令不应再说译成中文"


def test_translate_explicit_en2zh(client, make_user, bearer, make_document, monkeypatch):
    user = make_user(email="d3@imut.edu.cn")
    doc = make_document(owner=user, abstract="Additive manufacturing study.")
    captured = _capture_instruction(monkeypatch)

    resp = client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id), "direction": "en2zh"},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    assert "中文" in captured["instruction"]


def test_translate_invalid_direction_returns_400(
    client, make_user, bearer, make_document, monkeypatch
):
    """非法方向必须明确报错，不能悄悄退回默认方向。

    静默降级的表现是「点翻译成英文，回来还是中文」，用户会以为模型坏了。
    """
    user = make_user(email="d4@imut.edu.cn")
    doc = make_document(owner=user, abstract="Some abstract text.")
    _stub_llm(monkeypatch, {"translation": "不该出现"})

    resp = client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id), "direction": "fr2de"},
        headers=bearer(user),
    )

    assert resp.status_code == 400
    assert resp.json()["code"] == "INVALID_DIRECTION"


def test_translate_invalid_direction_does_not_call_model(
    client, make_user, bearer, make_document, monkeypatch
):
    """方向非法时不该浪费一次模型调用（先校验再取正文也不必，但绝不能调模型）。"""
    user = make_user(email="d5@imut.edu.cn")
    doc = make_document(owner=user, abstract="Some abstract text.")
    called = {"n": 0}

    def fake(*, instruction, payload, schema, **kwargs):
        called["n"] += 1
        return {"translation": "x"}, "m"

    monkeypatch.setattr("app.services.translate.extract_structured", fake)

    client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id), "direction": "bad"},
        headers=bearer(user),
    )

    assert called["n"] == 0, "方向非法时不应调用模型"


def test_summary_and_keywords_ignore_direction(
    client, make_user, bearer, make_document, monkeypatch
):
    """总结与关键词不属于翻译方向范畴，传了 direction 也只是被忽略，不应报错。"""
    user = make_user(email="d6@imut.edu.cn")
    doc = make_document(owner=user, abstract="Additive manufacturing of alloys.")
    _stub_llm(monkeypatch, {"summary": "摘要", "keywords": ["增材制造"]})

    resp = client.post(
        "/api/v1/translate/summary",
        json={"document_id": str(doc.id), "direction": "zh2en"},
        headers=bearer(user),
    )
    assert resp.status_code == 200
    assert resp.json()["summary"] == "摘要"


# ============================================================
# 逐段对照翻译（2026-11-15）
#
# 需求方 11.13 两次点名要对标「小绿鲸」的呈现方式：左原文 / 右译文逐段对齐。
# 这组用例钉住四件事：
# 1. 段落切分不在句子中间断开、不产生半词残片；
# 2. 分块重叠被精确去掉（否则对照栏出现两条几乎一样的译文）；
# 3. 译文数量与序号**严格对齐**，模型少回就逐段补翻，不静默错位；
# 4. 越权读别人的文献 404。
# ============================================================

SEGMENTS_GET = "/api/v1/translate/segments/{document_id}"
SEGMENTS_POST = "/api/v1/translate/segments"


def _chunk_doc(db, make_document, make_user, *, email, paragraphs=4):
    """造一篇带分块的文献。`make_document` 只写 documents，分块要单独建。"""
    from app.services import chunking

    user = make_user(email=email)
    doc = make_document(owner=user, paragraphs=paragraphs)
    chunking.build_chunks(db, doc)
    return user, doc


# ---------------- 切分规则（纯函数，不起库） ----------------


def test_split_respects_blank_line_paragraphs():
    from app.services.translate import split_segments

    text = "First paragraph that is long enough to survive the filter.\n\nSecond paragraph also long enough to be kept as its own segment."
    segs = split_segments(text)
    assert len(segs) == 2
    assert segs[0].startswith("First")
    assert segs[1].startswith("Second")


def test_split_merges_short_sentences():
    """没有空行时按句切，但短句要合并——否则一篇摘要变成十几个一句话的碎行。"""
    from app.services.translate import SEGMENT_MIN_CHARS, split_segments

    text = "Short one. Short two. Short three. Short four. " * 8
    segs = split_segments(text)
    assert len(segs) >= 1
    # 除最后一段外都应达到最小长度
    for seg in segs[:-1]:
        assert len(seg) >= SEGMENT_MIN_CHARS * 0.8


def test_split_never_cuts_mid_word():
    """超长段切开时不能切在单词中间。

    实测踩过：320 字窗口里没有句末，硬切出 "uality assurance sys"，
    右栏每条译文都从半个单词开始。
    """
    from app.services.translate import split_segments

    # 造一段没有句末的长英文（模拟 PDF 里常见的一整句）
    words = ["morphology"] * 300
    text = " ".join(words)
    segs = split_segments(text)
    assert len(segs) > 1
    for seg in segs:
        # 每段首尾都应是完整单词
        assert not seg.startswith(" ")
        assert not seg.endswith(" ")
        assert seg.split()[0] == "morphology"
        assert seg.split()[-1] == "morphology"


def test_split_prefers_sentence_end_over_hard_cut():
    """有句末时优先在句末切，允许略微超过上限。"""
    from app.services.translate import SEGMENT_MAX_CHARS, split_segments

    sentence = "This is a complete sentence about additive manufacturing. "
    text = sentence * 20
    segs = split_segments(text)
    for seg in segs[:-1]:
        assert seg.rstrip().endswith("."), f"段落未在句末结束：{seg[-30:]}"
        # 允许超过上限（后延到句末），但不能超过两倍
        assert len(seg) <= SEGMENT_MAX_CHARS * 2 + 10


def test_split_drops_metadata_label_lines():
    """「作者：」「来源：」「年份：」这类题录行不该出现在对照栏里。

    翻译它们只会得到「Author: Zhang San」这种噪声。
    """
    from app.services.translate import split_segments

    text = (
        "作者：San Zhang、Wei Chen\n\n"
        "来源：Additive Manufacturing\n\n"
        "年份：2024\n\n"
        "摘要：Laser powder bed fusion of Ti-6Al-4V was investigated in detail."
    )
    segs = split_segments(text)
    joined = " ".join(segs)
    assert "作者：" not in joined
    assert "来源：" not in joined
    assert "年份：" not in joined
    # 「摘要：」前缀被剥掉，正文保留
    assert "Laser powder bed fusion" in joined
    assert not joined.startswith("摘要：")


def test_split_empty_returns_empty():
    from app.services.translate import split_segments

    assert split_segments("") == []
    assert split_segments("   \n\n  ") == []


def test_split_unwraps_pdf_hard_line_breaks():
    """PDF 每行一个 \\n 是排版折行，不是段落边界，必须接回完整句。

    实测背景：11.15 那篇中文参考论文的文本层一行一个换行，直接按 \\n 切会得到
    「［ / 收稿日期 / ］ / 2025-12-16」这类碎片，127 段里 60 多段不足 20 字，
    左右对照时右栏全是半句译文。
    """
    from app.services.translate import split_segments

    text = (
        "守法合规经营是企业高质量发展的基本要求，\n"
        "如何在建设现代化金融体系的过程中协同推进\n"
        "企业违规行为防范和治理，是营造良好营商环境\n"
        "的重要课题。"
    )
    segs = split_segments(text)
    joined = "".join(segs)
    assert "守法合规经营是企业高质量发展的基本要求，如何在建设现代化金融体系" in joined
    # 折行处不能留下换行符
    assert "\n" not in joined


def test_split_unwraps_english_hyphenated_word():
    """英文断词（行尾连字符）要还原成一个词，不能留「trans- parency」。"""
    from app.services.translate import split_segments

    text = "This paper studies information trans-\nparency and corporate misconduct in detail."
    joined = "".join(split_segments(text))
    assert "transparency" in joined
    assert "trans- parency" not in joined and "trans-\nparency" not in joined


def test_split_trims_front_matter_when_glued_to_body():
    """前置信息和正文粘在同一段时，切掉前缀而不是整段丢。

    这是实测那条最坑的形态（那篇金融论文的第 1 段）：
    「［收稿日期］…［基金项目］…［作者简介］…从事产业经济研究。
    题目…作者…［摘 要］守法合规经营是…」
    第一版按「段内有句号就保留整段」处理，结果演示首屏是「国家社会科学基金重大项目」；
    按「有标签就丢整段」处理又会把摘要一起吃掉。正解是找正文起点、切掉前面。
    """
    from app.services.translate import split_segments

    text = (
        "［收稿日期］2025-12-16［基金项目］国家社会科学基金重大项目(23＆ZD066)"
        "［作者简介］沈伟鹏(1998—)，男，广东梅州人，从事产业经济研究。"
        "金融市场一体化对企业合规发展的影响研究［摘 要］守法合规经营是企业高质量发展的基本要求。"
    )
    joined = "".join(split_segments(text))

    assert "收稿日期" not in joined
    assert "国家社会科学基金重大项目" not in joined
    assert "广东梅州人" not in joined, "作者简介也应切掉"
    assert "守法合规经营是企业高质量发展的基本要求" in joined


def test_split_keeps_title_when_front_matter_trimmed():
    """切前缀不能把论文标题一起切掉 —— 标题是读者第一眼要看的东西。"""
    from app.services.translate import split_segments

    text = (
        "［基金项目］国家社会科学基金重大项目(23＆ZD066)"
        "［摘 要］守法合规经营是企业高质量发展的基本要求。"
    )
    joined = "".join(split_segments(text))
    assert "国家社会科学基金重大项目" not in joined
    assert "守法合规经营" in joined


def test_split_drops_pure_bibliographic_block():
    """整段都是题录信息（无正文）时整段丢弃，不留空壳段。"""
    from app.services.translate import split_segments

    text = "［中图分类号］F832．5；F274［文献标识码］A［文章编号］2095-5863（2026）04-0084-13"
    assert split_segments(text) == []


def test_split_trims_bibliographic_tail_when_not_at_segment_start():
    """题录残渣不在段首时也要切掉。

    实测那篇论文的第 4 段：关键词尾巴 + 中图分类号 + 文献标识码 + 文章编号 + 「一、引言」+ 正文
    连成一段。段首是「上海票交所;企业违规行为;信息透明度」而不是括号，
    所以只按「以括号开头」判断会整段漏掉 —— 截图验收时这一行格外扎眼。
    判据改成「段内出现中图分类号/文献标识码/文章编号」，这三个词正文里不会写。
    """
    from app.services.translate import split_segments

    text = (
        "上海票交所;企业违规行为;信息透明度［中图分类号］F832．5;F274"
        "［文献标识码］A［文章编号］2095-5863（2026）04-0084-13"
        "一、引言加快建设金融强国是推动高质量发展的必然要求。"
    )
    joined = "".join(split_segments(text))

    assert "中图分类号" not in joined
    assert "文章编号" not in joined, "题录残渣必须切掉，否则首屏第一眼是版式信息"
    assert "加快建设金融强国是推动高质量发展的必然要求" in joined


def test_split_drops_journal_front_matter_but_keeps_body():
    """期刊前置信息丢掉，但同一段里带着正文时必须保留。"""
    from app.services.translate import split_segments

    text = (
        "［收稿日期］２０２５－１２－１６［基金项目］国家社会科学基金重大项目（23＆ZD066）\n\n"
        "［关键词］上海票据交易所；企业违规行为［中图分类号］F832．5；F274"
        "［文章编号］2095-5863（2026）04-0084-13一、引言加快建设金融强国是推动高质量发展的必然要求。"
    )
    joined = "".join(split_segments(text))
    assert "国家社会科学基金重大项目" not in joined
    # 含正文的那一段不能整段丢
    assert "一、引言" in joined
    assert "加快建设金融强国" in joined


# ---------------- 分块拼接去重 ----------------


def test_join_chunks_removes_overlap_exactly():
    """按 char_start 精确去重：拼接结果长度应等于最后一个块的 char_end。"""

    class _C:
        def __init__(self, i, start, end, text):
            self.chunk_index = i
            self.char_start = start
            self.char_end = end
            self.text = text

    from app.api.v1.translate import _join_chunks

    # 相邻块重叠 4 个字符（模拟 CHUNK_OVERLAP）
    chunks = [
        _C(0, 0, 12, "abcdefghijkl"),
        _C(1, 8, 20, "ijklmnopqrst"),
    ]
    joined = _join_chunks(chunks)
    assert joined == "abcdefghijklmnopqrst"
    assert len(joined) == 20


def test_join_chunks_does_not_insert_separator_when_contiguous():
    """区间严丝合缝时不能插 `\\n\\n`——会把词切开（"skeleta" + "l implants"）。"""

    class _C:
        def __init__(self, i, start, end, text):
            self.chunk_index = i
            self.char_start = start
            self.char_end = end
            self.text = text

    from app.api.v1.translate import _join_chunks

    chunks = [_C(0, 0, 9, "skeletal "), _C(1, 9, 18, "implants.")]
    assert _join_chunks(chunks) == "skeletal implants."


def test_join_chunks_falls_back_when_ranges_missing():
    """老数据 char_start 全为 0 时退回纯拼接，不因去重吃掉正文。"""

    class _C:
        def __init__(self, i, text):
            self.chunk_index = i
            self.char_start = 0
            self.char_end = len(text)
            self.text = text

    from app.api.v1.translate import _join_chunks

    chunks = [_C(0, "First part."), _C(1, "Second part.")]
    joined = _join_chunks(chunks)
    assert "First part." in joined
    assert "Second part." in joined


# ---------------- 取段落接口 ----------------


def test_segments_requires_login(client):
    resp = client.get(SEGMENTS_GET.format(document_id=uuid.uuid4()))
    assert resp.status_code == 401


def test_segments_returns_paragraphs(client, db, make_user, bearer, make_document):
    user, doc = _chunk_doc(db, make_document, make_user, email="sg1@imut.edu.cn")

    resp = client.get(SEGMENTS_GET.format(document_id=doc.id), headers=bearer(user))
    assert resp.status_code == 200
    body = resp.json()
    assert body["document_id"] == str(doc.id)
    assert body["total_segments"] == len(body["items"])
    assert body["total_segments"] > 0
    assert body["source"] in ("pdf", "metadata")
    # index 必须从 0 连续递增，前端靠它对齐译文
    assert [item["index"] for item in body["items"]] == list(range(len(body["items"])))
    for item in body["items"]:
        assert item["char_count"] == len(item["text"])
        assert item["text"].strip() != ""


def test_segments_of_other_users_document_is_404(client, db, make_user, bearer, make_document):
    _, doc = _chunk_doc(db, make_document, make_user, email="sg2@imut.edu.cn")
    intruder = make_user(email="sg2b@imut.edu.cn")

    resp = client.get(SEGMENTS_GET.format(document_id=doc.id), headers=bearer(intruder))
    assert resp.status_code == 404


def test_segments_without_chunks_returns_400(client, make_user, bearer, make_document):
    """没分块是「还没处理」，给 400 + 可读文案，不是 500。"""
    user = make_user(email="sg3@imut.edu.cn")
    doc = make_document(owner=user)  # 不建分块

    resp = client.get(SEGMENTS_GET.format(document_id=doc.id), headers=bearer(user))
    assert resp.status_code == 400
    assert resp.json()["code"] == "NO_CONTENT"


# ---------------- 批量翻译接口 ----------------


def test_translate_segments_returns_same_count(client, db, make_user, bearer, make_document, monkeypatch):
    user, doc = _chunk_doc(db, make_document, make_user, email="ts1@imut.edu.cn")
    segs = client.get(SEGMENTS_GET.format(document_id=doc.id), headers=bearer(user)).json()["items"][:3]

    monkeypatch.setattr(
        "app.services.translate.extract_structured",
        lambda **kw: ({"translations": ["译文一", "译文二", "译文三"]}, "stub"),
    )

    resp = client.post(
        SEGMENTS_POST,
        json={
            "document_id": str(doc.id),
            "direction": "en2zh",
            "segments": [{"index": s["index"], "text": s["text"]} for s in segs],
        },
        headers=bearer(user),
    )
    assert resp.status_code == 200
    result = resp.json()["translations"]
    assert len(result) == 3
    assert [item["index"] for item in result] == [s["index"] for s in segs]
    assert result[0]["text"] == "译文一"


def test_translate_segments_falls_back_when_count_mismatch(
    client, db, make_user, bearer, make_document, monkeypatch
):
    """模型少回一段时逐段补翻，不能整单失败、也不能静默错位。

    这是本功能的命门：错一格就是「第二段译文配第一段原文」。
    """
    user, doc = _chunk_doc(db, make_document, make_user, email="ts2@imut.edu.cn")
    segs = client.get(SEGMENTS_GET.format(document_id=doc.id), headers=bearer(user)).json()["items"][:2]

    calls = {"n": 0}

    def fake(**kw):
        calls["n"] += 1
        # 第一次（批量）只回 1 段，故意少；之后逐段都正常
        if calls["n"] == 1:
            return {"translations": ["只有一段"]}, "stub"
        return {"translation": f"逐段译文{calls['n']}"}, "stub"

    monkeypatch.setattr("app.services.translate.extract_structured", fake)

    resp = client.post(
        SEGMENTS_POST,
        json={
            "document_id": str(doc.id),
            "segments": [{"index": s["index"], "text": s["text"]} for s in segs],
        },
        headers=bearer(user),
    )
    assert resp.status_code == 200
    result = resp.json()["translations"]
    assert len(result) == 2, "数量必须与输入一致"
    assert all(item["text"] for item in result), "逐段补翻后不该有空译文"


def test_translate_segments_rejects_too_many(client, db, make_user, bearer, make_document):
    user, doc = _chunk_doc(db, make_document, make_user, email="ts3@imut.edu.cn")
    resp = client.post(
        SEGMENTS_POST,
        json={
            "document_id": str(doc.id),
            "segments": [{"index": i, "text": f"paragraph {i}"} for i in range(9)],
        },
        headers=bearer(user),
    )
    # 上限 8 段，9 段应被 schema 挡在 422
    assert resp.status_code == 422


def test_translate_segments_rejects_invalid_direction(client, db, make_user, bearer, make_document, monkeypatch):
    user, doc = _chunk_doc(db, make_document, make_user, email="ts4@imut.edu.cn")
    called = {"n": 0}

    def fake(**kw):
        called["n"] += 1
        return {"translations": []}, "stub"

    monkeypatch.setattr("app.services.translate.extract_structured", fake)

    resp = client.post(
        SEGMENTS_POST,
        json={
            "document_id": str(doc.id),
            "direction": "xx2yy",
            "segments": [{"index": 0, "text": "some text long enough"}],
        },
        headers=bearer(user),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "INVALID_DIRECTION"
    assert called["n"] == 0, "方向非法时不应调用模型"


def test_translate_segments_of_other_users_document_is_404(client, db, make_user, bearer, make_document):
    """段落文本由前端回传，必须校验 document_id 归属——否则这接口就是免费翻译机。"""
    _, doc = _chunk_doc(db, make_document, make_user, email="ts5@imut.edu.cn")
    intruder = make_user(email="ts5b@imut.edu.cn")

    resp = client.post(
        SEGMENTS_POST,
        json={
            "document_id": str(doc.id),
            "segments": [{"index": 0, "text": "some english text to translate"}],
        },
        headers=bearer(intruder),
    )
    assert resp.status_code == 404
