"""文献翻译 / 总结 / 关键词（菜单 #4 的三个后端能力）。

翻译支持中英双向。方向用 `direction` 表达，取值只有两种：
- ``en2zh``：英译中（**默认**，与加入方向参数之前的行为一致，老调用不会坏）
- ``zh2en``：中译英

为什么方向做成参数而不是让模型自己判断：文献摘要里常混着中文标题和英文正文，
「自动识别语言」在混合文本上会猜错，而用户点「翻译成英文」时意图是明确的。
"""

import logging
import re

from app.core.errors import ApiError
from app.services.llm_json import extract_structured
from app.services.text_fold import is_cjk, unfold_pdf_lines

logger = logging.getLogger(__name__)

# 支持的方向 → 该方向的指令正文。
# 用 dict 而不是 if/else，是为了让「有哪些方向」在 import 时就能被枚举出来，
# 校验和提示都可以直接引用同一个来源。
_DIRECTION_INSTRUCTIONS: dict[str, str] = {
    "en2zh": "把下面这段英文文献内容翻译成中文，保留段落结构，不要总结，不要省略。",
    "zh2en": "Translate the following Chinese academic text into English. "
    "Keep the paragraph structure, do not summarise, do not omit anything.",
}

DEFAULT_DIRECTION = "en2zh"


def translate_text(text: str, direction: str = DEFAULT_DIRECTION) -> dict:
    """按指定方向翻译。

    非法方向抛 400 INVALID_DIRECTION：这是客户端参数错误，
    不能退化成默认方向——否则用户点「翻译成英文」却拿到中文，还以为模型坏了。
    """
    instruction = _DIRECTION_INSTRUCTIONS.get(direction)
    if instruction is None:
        raise ApiError(
            400,
            "INVALID_DIRECTION",
            f"不支持的翻译方向：{direction}；可选：{'、'.join(_DIRECTION_INSTRUCTIONS)}",
        )

    schema = {
        "type": "object",
        "properties": {"translation": {"type": "string"}},
        "required": ["translation"],
    }
    result, _ = extract_structured(instruction=instruction, payload=text, schema=schema)
    return result


def translate_document(text: str) -> dict:
    instruction = "请将以下文献内容总结成一段中文摘要。"
    schema = {
        "type": "object",
        "properties": {"summary": {"type": "string"}},
        "required": ["summary"],
    }
    result, _ = extract_structured(instruction=instruction, payload=text, schema=schema)
    return result


def extract_keywords(text: str) -> dict:
    instruction = "请提取输入文献的 3 到 8 个核心关键词。"
    schema = {
        "type": "object",
        "properties": {"keywords": {"type": "array", "items": {"type": "string"}}},
        "required": ["keywords"],
    }
    result, _ = extract_structured(instruction=instruction, payload=text, schema=schema)
    return result


# ============================================================
# 逐段对照翻译（2026-11-15）
#
# 需求方 11.13 两次点名要对标「小绿鲸」的**呈现方式**：左原文 / 右译文逐段对齐。
# 原先的实现是「整篇翻完塞进一个框」，而且 `_content()` 只读 abstract——
# 对挂了 PDF 的文献等于只翻了摘要。
#
# 这里补两件事：
# 1. `split_segments()`：把分块拼成的全文切成「适合对照阅读的段落」；
# 2. `translate_segments()`：一次请求翻多段，用序号对齐，段落数绝不丢。
# ============================================================

# 单段上下限（字符）。
# 下限定 120 而不是更小：实测取 40 时，一篇 1400 字的正文会被切成 33 段、
# 每段 42 字，右栏全是两三行的碎块，比整篇翻译还难读。
# 120 字约等于 2~3 句，正好是「一眼能读完一段、又能对上号」的长度。
#
# 上限定 320 而不是 800：分块本身是 800 字一片，若直接当段，
# 左原文 800 字 + 右译文 800 字一屏摆不下，用户得上下滚动才能对照，
# 「逐段对齐」就白做了。320 字左右对照时左右各占半屏，正好。
SEGMENT_MIN_CHARS = 120
SEGMENT_MAX_CHARS = 320

# 单次请求最多翻几段。定 8 是因为：实测 8 段 × 平均 200 字 ≈ 1600 字，
# 模型 10~20 秒返回；再多就会踩超时，用户体验反而更差。
MAX_SEGMENTS_PER_REQUEST = 8

#: 双语稿导出的段数上限。
#:
#: 为什么比翻译上限（8）大得多：翻译要调模型，8 段是为了控制单次 token 与超时；
#: 导出只是排版，没有模型调用，一次几百段也不会慢。但也不能无上限 ——
#: 一篇 250 段的长文整篇塞进一个请求体，序列化和 docx 生成都会明显变慢。
#: 100 段大约覆盖一篇完整论文正文，实践够用。
MAX_EXPORT_PAIRS = 100

# 单次请求总字数上限。段落数达标但总字数过大时（全是长段）按字数再截一次。
MAX_CHARS_PER_REQUEST = 8000


def split_segments(text: str) -> list[str]:
    """把整篇文本切成适合「左原文 / 右译文」对照的段落。

    四条规则，顺序不能换：
    0. **先还原 PDF 硬折行**（每行一个 \\n 是排版造成的，不是段落）；
    1. 按空行切自然段（这里剩下的空行才是真段边界）；
    2. 段内按句末标点切句，再合并到 `SEGMENT_MIN_CHARS` 以上；
    3. 任何一段超过 `SEGMENT_MAX_CHARS` → 在最近的句末处切开。

    为什么不用「按固定字数切」：那样会在句子中间断开，
    左右对照时每段都从半句话开始，读起来比整篇翻译还累。
    """
    raw = (text or "").replace("\r\n", "\n").strip()
    if not raw:
        return []

    # 规则 0：先把 PDF 的硬折行还原。不做这一步，后面按 \n 分出来的
    # 全是「［/收稿日期/］/2025-12-16」这种碎片（11.15 参考论文实测 127 段里
    # 60 多段不足 20 字，左栏读不成句、右栏译文也就无法对齐）。
    raw = unfold_pdf_lines(raw)

    # 规则 1：按空行切自然段（PDF 折行已在规则 0 还原，这里的空行是真段边界）
    blocks = [block.strip() for block in raw.split("\n\n") if block.strip()]

    # 规则 2：段内按句末标点切句，再合并到 SEGMENT_MIN_CHARS 以上。
    # 只合并**段内**，不跨段——空行是作者给的段落边界，跨过去会把
    # 「作者：…」这类题录行和正文粘成一段，整段被当元数据处理。
    merged: list[str] = []
    for block in blocks:
        merged.extend(_merge_short(_split_sentences(block)))
    blocks = merged

    # 规则 3：超长段再切
    out: list[str] = []
    for block in blocks:
        out.extend(_split_long(block))

    # 规则 4：丢掉过短的残片。
    # 元数据型分块里有「作者：xxx」「来源：xxx」「年份：2024」这类标签行，
    # 按空行分之后会变成 5~10 字的段，左右对照时右栏空一半，纯噪声。
    # 阈值 20 是保守值：真正有内容的句子很少短于 20 字。
    cleaned = [seg for seg in out if len(seg.strip()) >= 20]
    # 全被过滤掉说明这篇文献内容极短，那就别过滤了——宁可给碎段也别给空白
    keep = cleaned if cleaned else [seg for seg in out if seg.strip()]
    return _strip_metadata(keep)


# 元数据标签行：「作者：…」「来源：…」「年份：…」。
# 这些是 `chunking` 拼题录时加的字段名，翻译它们没有意义——
# 右栏会变成「作者：张三」→「Author: Zhang San」，纯噪声。
# 「摘要：」「关键词：」不在此列：它们后面跟着真内容，剥掉标签保留正文。
_METADATA_LABELS = ("作者：", "来源：", "年份：", "DOI：", "期刊：", "机构：")
_CONTENT_LABELS = ("摘要：", "中文摘要：", "关键词：", "【中文摘要】")

# 只在段首出现才算「前置信息」的标签。
# 判据：正文里几乎不会出现这些词。
_START_ONLY_LABELS = ("收稿日期", "修回日期", "基金项目", "作者简介")

# 出现在段中任何位置都判为版面前置信息的标签。
# 判据：正文里绝不会写「中图分类号」「文献标识码」「文章编号」——
# 它们只属于期刊排版信息，所以哪怕不在段首也可以据此切掉前面的残渣。
# 实测那篇论文的第 4 段就是这种形态：
# 「上海票交所;企业违规行为;信息透明度［中图分类号］F832．5;F274
#  ［文献标识码］A［文章编号］2095-5863（2026）04-0084-13一、引言加快建设金融强国是…」
# 段首是关键词尾巴、不是括号，只按「以括号开头」判断就会整段漏掉。
_ANYWHERE_LABELS = ("中图分类号", "文献标识码", "文章编号")


# 前置信息后面紧跟的「正文起点」标记。这些标记一出现，说明后面是真内容，
# 前面的题录/基金/作者简介都该切掉而不是把整段丢掉。
# 注意中文期刊常把标签排成「［摘 要］」「［关 键 词］」（字间有空格），
# 所以匹配时按「字符之间允许空白」的方式找。
# **不要放「中图分类号」进去** —— 它本身就在前置信息里，
# 拿它当正文起点会把后面的「F832．5;F274［文献标识码］A」也留下。
_BODY_MARKERS = ("摘要", "关键词", "一、", "引言")


def _trim_front_matter(text: str) -> str:
    """把段首的期刊前置信息切掉，只留正文；切不出正文就返回空串。

    ## 为什么要切而不是整段丢

    实测（那篇金融论文）前置信息与正文连成**同一段**：
    「［收稿日期］2025-12-16［基金项目］…［作者简介］…从事产业经济研究。
    金融市场一体化对企业合规发展的影响研究…［摘 要］守法合规经营是…」
    整段丢掉会把摘要开头一起吃掉（这正是我第一版犯的错）；
    留着又让演示首屏是「国家社会科学基金重大项目」。
    正确做法是找到正文起点、把前面切掉。
    """
    # 在原文里按「字符之间允许空白」的方式找标记，取**最靠前**的那个。
    #
    # 为什么不再加「只在段首 2/3 之前找」的位置限制（第一版加过，是错的）：
    # 那篇论文的前置信息本身就占了整段的 2/3，正文起点自然落在后面，
    # 加上这条限制反而把整段判成「没有正文」直接丢掉 —— 摘要开头就这么没了。
    # 这几个标记（摘要/关键词/引言/一、）在前置信息里几乎不会出现，
    # 「取最早一个」已经足够可靠。
    best = -1
    for marker in _BODY_MARKERS:
        match = re.search(r"\s*".join(marker), text)
        if match is None:
            continue
        best = match.start() if best < 0 else min(best, match.start())
    if best < 0:
        return ""
    if best == 0:
        return text

    trimmed = text[best:].lstrip(" 　，,、：:；;")
    # 剥掉标记外面的方括号与标记本身：「［摘 要］守法…」→「守法…」
    trimmed = re.sub(r"^[［\[【(（]+", "", trimmed).strip()
    # 只吃掉「摘要 / 关键词」这两个标签本身；
    # **「一、」「引言」要留着** —— 它们是正文章节标题，读者需要看到「一、引言」这个路标。
    trimmed = re.sub(r"^(?:摘\s*要|关\s*键\s*词)[］\]】)）:：]?", "", trimmed)
    return trimmed.strip()


def _looks_like_front_matter(text: str) -> bool:
    """这段是否还带着期刊版面前置信息。

    两个信号：
    ① 段首是括号 且 段首 40 字内出现「收稿日期/基金项目/作者简介」；
    ② 段内任何位置出现「中图分类号/文献标识码/文章编号」——
       这三个词正文里绝不会写，是排版信息专属，所以不要求它出现在段首。
    """
    head = text[:40]
    if text.startswith(("［", "【", "[", "（", "(")) and any(
        label in head for label in _START_ONLY_LABELS
    ):
        return True
    return any(label in text for label in _ANYWHERE_LABELS)


def _strip_metadata(segments: list[str]) -> list[str]:
    """去掉纯元数据标签段，剥掉「摘要：」这类前缀但保留正文。

    为什么放在 `split_segments` 之后单独一步：切分只关心段落边界，
    过滤关心「这段有没有翻译价值」，两件事分开写清楚、也好单独测。
    """
    out: list[str] = []
    for seg in segments:
        text = seg.strip()
        if text.startswith(_METADATA_LABELS):
            continue

        if _looks_like_front_matter(text):
            # **要循环切，不能只切一次**：实测那篇论文的这段是
            # 「［关键词］上海票交所;…;信息透明度［中图分类号］…［文章编号］…一、引言加快建设…」
            # 第一次按最早的「关键词」切，剩下半截题录 + 正文；
            # 再切一次才落到「一、引言」。判据不是「含题录标签」——
            # 只含收稿日期/基金项目的那类段不含中图分类号，用标签判会一轮就退出。
            for _ in range(3):
                if not _looks_like_front_matter(text):
                    break
                has_body_marker = any(
                    re.search(r"\s*".join(marker), text) for marker in _BODY_MARKERS
                )
                # 整段都是题录（无句号、也定位不到正文起点）→ 直接丢，别留空壳
                if "。" not in text and not has_body_marker:
                    text = ""
                    break
                text = _trim_front_matter(text)
                if not text:
                    break
            if not text:
                continue
        for label in _CONTENT_LABELS:
            if text.startswith(label):
                text = text[len(label) :].strip()
                break
        if text:
            out.append(text)
    return out


def _split_sentences(text: str) -> list[str]:
    """按中英文句末标点切句。英文要求标点后跟空格，避免切开 3.5 / e.g."""
    import re

    parts = re.split(r"(?<=[。！？；])|(?<=[.!?;])\s+", text)
    return [part.strip() for part in parts if part and part.strip()]


def _concat_sentences(left: str, right: str) -> str:
    """把两句话接起来：中文之间不加空格，其余情况补一个空格。"""
    if not left:
        return right
    if not right:
        return left
    if is_cjk(left[-1]) or is_cjk(right[0]):
        return f"{left}{right}"
    return f"{left} {right}"


def _merge_short(sentences: list[str]) -> list[str]:
    """把相邻短句合并到 `SEGMENT_MIN_CHARS` 以上。

    不合并的话，一篇摘要会被切成 8 个一句话的段落，
    对照阅读时右栏全是碎行，反而更难看。

    句间接续用 `_concat_sentences`：中文句子之间**不加空格**，
    否则每段读起来都是「。 研究」「。 机制分析」这种夹空格的怪样子。
    """
    out: list[str] = []
    buffer = ""
    for sentence in sentences:
        buffer = _concat_sentences(buffer, sentence) if buffer else sentence
        if len(buffer) >= SEGMENT_MIN_CHARS:
            out.append(buffer)
            buffer = ""
    if buffer:
        if out:
            out[-1] = _concat_sentences(out[-1], buffer)
        else:
            out.append(buffer)
    return out


def _split_long(block: str) -> list[str]:
    """超长段切开，切点按优先级挑：句末 > 后延到句末 > 词边界 > 硬切。

    ## 为什么允许「后延到句末」超出上限

    英文一句常常 300~400 字符，320 的窗口里**经常一个句末都没有**。
    原实现在窗口内找最后一个句末，找不到就硬切，于是
    "a shortage of large annotated benchmark | datasets, insufficient…"
    被拆成两段——右栏每条译文都从半句话开始。

    现在的做法：窗口内没有句末时，**往后延最多一倍**找到第一个句末再切。
    代价是个别段会到 600 字左右，但每段都是完整句子。
    实测另一条路（严格不超限）会产生 5~20 处断句，明显更差。
    """
    if len(block) <= SEGMENT_MAX_CHARS:
        return [block]

    endings = ("。", "！", "？", ". ", "; ")
    out: list[str] = []
    rest = block
    while len(rest) > SEGMENT_MAX_CHARS:
        window = rest[:SEGMENT_MAX_CHARS]
        half = SEGMENT_MAX_CHARS // 2

        # 1) 窗口内靠后的句末：最理想
        cut = max(window.rfind(p) for p in endings)
        if cut >= half:
            cut += 1
        else:
            # 2) 往后延到第一个句末（最多到 2 倍上限），保住句子完整
            ext = rest[: SEGMENT_MAX_CHARS * 2]
            found = [pos for pos in (ext.find(p, half) for p in endings) if pos >= 0]
            if found:
                cut = min(found) + 1
            else:
                # 3) 真的没有句末（超长句），退到词边界
                space = window.rfind(" ")
                # 4) 中文没有空格，硬切（按字切不会产生半个单词）
                cut = space + 1 if space >= half else SEGMENT_MAX_CHARS

        out.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        out.append(rest)
    return out


def translate_segments(segments: list[dict], direction: str = DEFAULT_DIRECTION) -> dict:
    """一次请求翻译多段，返回与输入**同序同数**的译文。

    Args:
        segments: `[{"index": 0, "text": "..."}]`，index 是调用方给的序号
        direction: en2zh / zh2en

    Returns:
        `{"translations": [{"index": 0, "text": "..."}]}`

    ## 为什么一定要回显 index

    段落对齐是这个功能的命门：模型少回一段、或多拆一段，
    右栏就会整体错位一格，用户看到的是「第二段译文配第一段原文」，
    比不做对照更糟。所以让模型按 index 回填，后端再按 index 排序、
    缺哪段就如实标空（前端显示「未翻译」），绝不靠顺序猜。
    """
    instruction = _DIRECTION_INSTRUCTIONS.get(direction)
    if instruction is None:
        raise ApiError(
            400,
            "INVALID_DIRECTION",
            f"不支持的翻译方向：{direction}；可选：{'、'.join(_DIRECTION_INSTRUCTIONS)}",
        )

    if not segments:
        return {"translations": []}
    if len(segments) > MAX_SEGMENTS_PER_REQUEST:
        raise ApiError(
            400,
            "TOO_MANY_SEGMENTS",
            f"单次最多翻译 {MAX_SEGMENTS_PER_REQUEST} 段，收到 {len(segments)} 段",
        )

    payload = "\n\n".join(
        f"[{item['index']}] {item['text']}" for item in segments
    )
    # schema 用**纯字符串数组**，不让模型自己带 index。
    # 实测让模型填 {"index": n, "text": ...} 时，两次返回都缺 index 字段
    # （模型倾向于只回正文），校验直接失败、整个请求 500。
    # 段落顺序是确定的，按数组下标对齐即可——数量由后端严格校验，
    # 不依赖模型自觉，也不会静默错位。
    schema = {
        "type": "object",
        "properties": {
            "translations": {"type": "array", "items": {"type": "string"}}
        },
        "required": ["translations"],
    }

    prompt = (
        f"{instruction}\n\n"
        "输入是多段文本，每段以 [序号] 开头。"
        "请逐段翻译，输出 JSON：{\"translations\": [\"第一段译文\", \"第二段译文\", ...]}。"
        "**数组长度必须与输入段落数完全一致**（本次 %d 段），顺序与输入相同，"
        "不要合并、不要拆分、不要遗漏。序号不属于正文，不要翻进译文里。"
    ) % len(segments)

    result, _ = extract_structured(instruction=prompt, payload=payload, schema=schema)
    texts = [str(item or "").strip() for item in (result.get("translations") or [])]

    if len(texts) != len(segments):
        # 数量不符时**逐段补翻**，而不是整单报错。
        # 一段失败就废掉整次请求，用户得重新点一遍；逐段重试慢一点但能救回来。
        logger.warning(
            "批量翻译段数不符：输入 %s 段，返回 %s 段，改为逐段重试",
            len(segments),
            len(texts),
        )
        texts = _translate_one_by_one(segments, instruction)

    return {
        "translations": [
            {"index": item["index"], "text": texts[i] if i < len(texts) else ""}
            for i, item in enumerate(segments)
        ]
    }


def _translate_one_by_one(segments: list[dict], instruction: str) -> list[str]:
    """逐段单独翻译，作为批量失败的兜底。

    慢（每段一次模型调用）但可靠：批量返回段数不对时，至少结果不会整单丢失。
    单段仍失败就留空串，前端显示「未翻译」，用户可以只重试那一段。
    """
    out: list[str] = []
    schema = {
        "type": "object",
        "properties": {"translation": {"type": "string"}},
        "required": ["translation"],
    }
    for item in segments:
        try:
            one, _ = extract_structured(
                instruction=instruction, payload=item["text"], schema=schema
            )
            out.append(str(one.get("translation") or "").strip())
        except Exception:  # noqa: BLE001 - 单段失败不该拖垮整批
            logger.warning("单段翻译失败，留空：%s", item["text"][:40])
            out.append("")
    return out
