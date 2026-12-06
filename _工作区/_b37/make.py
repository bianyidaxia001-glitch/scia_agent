"""造三份 RIS（EndNote UTF-8 / 知网 GBK / 万方 UTF-8），各 3 条，带唯一后缀。"""
import sys
from pathlib import Path

OUT = Path(__file__).parent
stamp = sys.argv[1] if len(sys.argv) > 1 else "0000"


def rec(*, title, authors, venue_tag, venue, year, volume, issue, pages, doi, kw_tag, keywords):
    lines = ["TY  - JOUR"]
    for a in authors:
        lines.append(f"AU  - {a}")
    lines.append(f"TI  - {title}")
    lines.append(f"{venue_tag}  - {venue}")
    lines.append(f"PY  - {year}")
    lines.append(f"VL  - {volume}")
    if issue:
        lines.append(f"IS  - {issue}")
    sp, _, ep = pages.partition("-")
    lines.append(f"SP  - {sp}")
    if ep:
        lines.append(f"EP  - {ep}")
    lines.append(f"DO  - {doi}")
    for kw in keywords:
        lines.append(f"{kw_tag}  - {kw}")
    lines.append(f"AB  - Acceptance record for B3-7 ({stamp}).")
    lines.append("ER  - ")
    lines.append("")
    return "\n".join(lines)


def build(prefix, lang, venue_tag, kw_tag, doi_prefix):
    out = []
    for i in range(1, 4):
        if lang == "en":
            out.append(rec(
                title=f"{prefix} English record {i} {stamp}",
                authors=[f"Smith, John{i}", f"Wang, Xiao{i}"],
                venue_tag=venue_tag, venue="Additive Manufacturing",
                year=2020 + i, volume=str(10 + i), issue=str(i),
                pages=f"{100 * i}-{100 * i + 9}",
                doi=f"{doi_prefix}{stamp}.{i}",
                kw_tag=kw_tag, keywords=["LPBF", f"tag{i}"],
            ))
        else:
            out.append(rec(
                title=f"{prefix} 中文条目 {i} {stamp}",
                authors=[f"张三{i}", f"李四{i}"],
                venue_tag=venue_tag, venue="材料工程",
                year=2020 + i, volume=str(50 + i), issue=str(i),
                pages=f"{200 * i}-{200 * i + 8}",
                doi=f"{doi_prefix}{stamp}.{i}",
                kw_tag=kw_tag, keywords=["增材制造", f"标签{i}"],
            ))
    return "".join(out)


# EndNote：JO 全名 + KW 关键词（UTF-8）
(OUT / f"endnote-{stamp}.ris").write_text(
    build("EndNote", "en", "JO", "KW", "10.1016/j.b37."), encoding="utf-8"
)
# 知网：T2 刊名 + K1 关键词（GBK）
(OUT / f"cnki-{stamp}.ris").write_bytes(
    build("CNKI", "zh", "T2", "K1", "10.11868/j.b37.").encode("gbk")
)
# 万方：JF 刊名 + 年份带日期（UTF-8）
wf = build("Wanfang", "zh", "JF", "KW", "10.3788/j.b37.").replace("PY  - 202", "PY  - 202").replace("ER  - \n", "ER  \n")
(OUT / f"wanfang-{stamp}.ris").write_text(wf, encoding="utf-8")

for p in sorted(OUT.glob(f"*-{stamp}.ris")):
    print(p.name, p.stat().st_size, "bytes")
