"""PDF 元数据启发式抽取（FR2.1）。

说明：本模块从 PDF 首页文本中**推断**标题、年份与 DOI，属于启发式方法，
置信度刻意给低（0.35—0.5），前端据此提示用户人工复核，绝不伪装成高准确率结果。
题目/作者/摘要在 PDF 中往往缺少稳定的机器可读标记，最终准确率以人工确认后的数据为准。
"""

import re
from pathlib import Path

from app.services.metadata.types import PaperMetadata

_DOI_RE = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
_YEAR_RE = re.compile(r"(?:19|20)\d{2}")
# 命中这些关键词的行通常是页眉、版权、收稿信息，不应作为标题
_NOISE_RE = re.compile(
    r"(?i)(doi|https?://|www\.|arxiv|issn|isbn|copyright|©|received|accepted|"
    r"available online|all rights reserved|vol\.|no\.\s*\d)"
)
# 期刊页眉常见形式「Additive Manufacturing 88 (2024) 104000」：括号年份后紧跟文章编号
_CITATION_LINE_RE = re.compile(r"\(\s*(?:19|20)\d{2}\s*\)\s*\d")
_HAS_LETTER_RE = re.compile(r"[A-Za-z\u4e00-\u9fff]")
_HAS_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
# 版面栏目 / 脚注字段：出现这些词的行是「元信息」，不是标题。
# 中文期刊把首页脚注排在正文前（PDF 文本流顺序 ≠ 视觉顺序），
# 不加这条会把「国家社会科学基金重大项目」当标题（2026-11-22 实测）。
_SECTION_NOISE_RE = re.compile(
    r"(?i)(基金|项目编号|收稿日期|修回日期|录用日期|作者简介|通信作者|通讯作者|"
    r"责任编辑|中图分类号|文献标识码|文章编号|引用格式|"
    r"abstract|keywords?|introduction|references|acknowledg|"
    r"摘要|关键词|引言|参考文献|致谢)"
)
# 作者简介 / 单位行：长度不长且含这些词，基本可以确定不是标题
_AFFILIATION_RE = re.compile(
    r"(?i)(大学|学院|研究院|研究所|实验室|编辑部|"
    r"university|institute|department|laborator|college|corresponding|e-?mail|@)"
)
# 标题特征词：帮助在多个候选里挑出真正的标题
# 正文行的特征（英文）：
# - 一句话里出现多个句子（`. X`）；
# - 学术引用残留（`et al.` / `[ 8 ]`）——双栏 PDF 按行拼接后正文里到处都是；
# - 以虚词收尾 —— 整行是被栏宽截断的，标题不会以 is/are/of/for 结尾；
# - 以时间/转折状语开头 —— 这是句子，不是题名。
_PROSE_RE = re.compile(r"et al\.|\[\s*\d+\s*\]|\.\s+[A-Z]")
_TRAILING_STOPWORD_RE = re.compile(
    r"(?i)\b(is|are|was|were|be|been|being|the|a|an|of|in|on|at|to|for|with|by|"
    r"and|or|that|which|this|these|those|from|as|than|while|when|where|how|its|their)\s*$"
)
_SENTENCE_OPENER_RE = re.compile(
    r"(?i)^(recently|however|moreover|therefore|thus|hence|furthermore|"
    r"in this|in the|this article|this paper|this study|this work|our |we |"
    r"the aim|the purpose|the objective|the present|here|finally|first|second|third|among|although|despite|"
    r"due to|based on the fact|it is|there are|there is)\b"
)
_TITLE_HINT_RE = re.compile(
    r"(?i)(研究|分析|影响|机制|效应|路径|综述|进展|基于|探讨|实证|初探|"
    r"effect|influence|analysis|study|review|investigation|assessment|"
    r"characteri[sz]ation|modelling|modeling|optimization|optimisation)"
)


def _title_score(line: str) -> int:
    """给一行文本打「像不像标题」的分。0 表示直接排除。

    判据来自实际 PDF 的错误案例，不是凭感觉：

    - 摘要首句被抽成 100 字符左右的一行（双栏排版按行拼接），
      所以长度 ≥ 100 且含多个逗号 → 排除；标题不会那么长。
    - 正文句子以句号/分号收尾，标题不会。
    - 基金项目/作者简介/单位行带「基金」「教授」「大学」这类词 → 排除。
    - 英文标题首字母大写；以小写开头的是正文续行。
    """
    length = len(line)
    # 上限收到 100：双栏排版按行拼接后正文行稳定落在 95—115 字符，
    # 而英文标题极少超过 100（过长时靠下面的冒号/特征词豁免）。
    if not 10 <= length <= 100:
        return 0
    if _NOISE_RE.search(line) or _CITATION_LINE_RE.search(line):
        return 0
    if _SECTION_NOISE_RE.search(line):
        return 0
    # 单位行通常不长；长标题里出现 "University" 的概率极低，
    # 但为稳妥只在短行上判定（<=70），避免误杀「大学生…」这类标题
    if length <= 70 and _AFFILIATION_RE.search(line):
        return 0
    if line[-1] in "。.;；,，":
        return 0
    if line[0].islower():
        return 0
    if line.count(",") >= 3 or line.count("，") >= 2 or ";" in line:
        return 0
    if _PROSE_RE.search(line):
        return 0
    if _SENTENCE_OPENER_RE.search(line):
        return 0
    if _TRAILING_STOPWORD_RE.search(line):
        return 0
    # 长行（>=85）必须是「标题形态」：带冒号的分层题名，或命中标题特征词
    if length >= 85 and ":" not in line and not _TITLE_HINT_RE.search(line):
        return 0

    score = 2 if 20 <= length <= 100 else 1
    if _HAS_CJK_RE.search(line) and 12 <= length <= 50:
        score += 2  # 中文标题的常见长度
    if _TITLE_HINT_RE.search(line):
        score += 2
    return score


class MetadataExtractionError(RuntimeError):
    """文件无法解析（损坏、加密、格式不符）。"""


def sanitize_pdf_text(text: str) -> str:
    """清掉 PDF 抽取文本里的**孤立代理字符**（lone surrogate）。

    ## 为什么必须清（2026-12-08 实测）

    `pypdf` 从含数学符号的 PDF 里抽出的文本可能带孤立代理字符 ——
    例如数学斜体 *f*（U+1D453）在 PDF 里被编码成 UTF-16 代理对的一半
    `U+D835`（代理对的高位）。Python 的 `str` 能存它，但**写 SQLite / 编码 UTF-8 时会抛**：

    ```
    UnicodeEncodeError: 'utf-8' codec can't encode character (U+D835)
    in position 363: surrogates not allowed
    ```

    后果不是「少几个符号」，而是**整篇文献导入失败**：
    实测 50 篇素材里有 1 篇（*Minimalist Biomimetic Computational
    Panoramic Imaging*）因此返回 500，且因为分块在事务中段失败，
    库里留下了「有记录、有文件、0 分块」的半成品。

    ## 为什么在抽取出口修，而不是在每个写入点兜底

    抽取结果是这段文本的**唯一来源**：元数据推断、分块、引用溯源都从它来。
    在出口清一次，下游全都不用管；在每个 `INSERT` 前兜底则要求每个写入点
    都记得做，漏一处就重现同一个 500 —— 而这类「忘了转义」不会有测试报警。

    ## 为什么用 `errors="replace"` 而不是 `"ignore"`

    `ignore` 会把 `f(x)` 变成 `(x)`，读者看到的是缺字的句子且不知道为什么。
    `replace` 换成 U+FFFD（可见的替换符），至少能看出「这里原本有个符号」。

    同时把 **合法**的代理对（高位 U+D800–U+DBFF + 低位 U+DC00–U+DFFF）
    保留 —— 它们解码后是正常的星形平面字符（数学符号、emoji），
    不该被误伤。
    """
    if not text:
        return text
    # 先把合法的代理对合并成真字符，再替换剩下的孤立代理
    repaired = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    # 二次兜底：仍不可 UTF-8 编码的字符一律替换
    return repaired.encode("utf-8", "replace").decode("utf-8")


def extract_pdf_metadata(path: Path, *, max_pages: int = 2) -> PaperMetadata:
    """从 PDF 前若干页文本推断元数据。"""
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise MetadataExtractionError("PDF 已加密，无法自动解析元数据")
        chunks = [(page.extract_text() or "") for page in reader.pages[:max_pages]]
    except MetadataExtractionError:
        raise
    except Exception as exc:
        raise MetadataExtractionError(f"PDF 解析失败：{exc}") from exc

    return analyse_pdf_text(sanitize_pdf_text("\n".join(chunks)))


def extract_pdf_text(path: Path, *, max_pages: int | None = None) -> str:
    """抽取 PDF 全文（用于分块与引用溯源）。max_pages 为空表示全部页。"""
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise MetadataExtractionError("PDF 已加密，无法抽取正文")
        pages = reader.pages if max_pages is None else reader.pages[:max_pages]
        chunks = [(page.extract_text() or "") for page in pages]
    except MetadataExtractionError:
        raise
    except Exception as exc:
        raise MetadataExtractionError(f"PDF 正文抽取失败：{exc}") from exc

    return sanitize_pdf_text("\n".join(chunks))


def analyse_pdf_text(text: str) -> PaperMetadata:
    """从前若干页纯文本推断元数据（与 PDF 读取解耦，便于直接单测）。"""
    text = (text or "").strip()
    if not text:
        return PaperMetadata(confidence=0.0)

    doi_match = _DOI_RE.search(text)
    doi = doi_match.group(0).rstrip(".,;)]}") if doi_match else None

    lines = [line.strip() for line in text.splitlines() if line.strip()]

    # 放宽到前 60 行：中文期刊的首页脚注（收稿日期/基金项目/作者简介）会占据
    # 前面十几到几十行，真正的标题可能落到第 50 行之后（实测那篇金融论文在第 55 行）。
    # 单纯放宽会把噪音也纳进来，所以要配合下面的打分与「后置单位行」判据。
    title = None
    best_score = 0
    for index, line in enumerate(lines[:60]):
        if not _HAS_LETTER_RE.search(line):
            continue
        score = _title_score(line)
        if score == 0:
            continue
        # 论文首页的版式几乎都是「标题 → 作者 → 单位」，标题后面不远处会出现
        # 大学/学院/研究院这类单位行。这是区分「标题」与「作者简介里的一句话」
        # 最稳的信号 —— 后者后面跟的是「，博士」「，硕士生导师」。
        if any(
            _AFFILIATION_RE.search(following)
            for following in lines[index + 1 : index + 9]
        ):
            score += 3
        if score > best_score:
            best_score = score
            title = line

    # 分数过低宁可不给：把 100 字的摘要句当标题会污染标题匹配去重与引用题名，
    # 而「抽不到」在上传接口上是显式 422（提示改用人工录入），比静默存错更好。
    # 阈值取 2（= 单凭长度就够）：英文标题常常没有可识别的单位行，卡到 3 会误杀。
    if best_score < 2:
        title = None

    year: int | None = None
    for line in lines[:40]:
        year_match = _YEAR_RE.search(line)
        if year_match:
            year = int(year_match.group(0))
            break

    if title and doi:
        confidence = 0.5
    elif title:
        confidence = 0.35
    else:
        confidence = 0.1

    return PaperMetadata(
        title=title,
        year=year,
        doi=doi,
        confidence=confidence,
    ).cleaned()
