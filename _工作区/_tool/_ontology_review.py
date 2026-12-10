"""本体评审工具（B9-13）：生成可离线打开的抽取结果审阅表。

## 这个工具解决什么问题

B9-14 的验收判据是「每学科评审表勾选『对』占比 ≥80%」。而「这条关系有没有意义」
**只有该学科的人能判断** —— 我不能代劳，也不能用「测试通过」替代。

所以要给评审者一份能离线打开的东西：双击 HTML、逐条勾「对/错/无意义」、
点导出、把 JSON 发回来。

## 三条必须做到的事

**① 必须显示依据句**
否则评审者只能凭实体名猜「这条关系是不是抽对了」。
依据句来自 `graph_relations.evidence[].snippet`（原文片段）。

**② 实体没有独立依据句 —— 要诚实标注**
词典抽取的实体**不存 quote**（`attributes` 里只有 category/family/aliases）。
本工具从「该实体参与的关系的依据句」里找第一条包含实体名的作为依据，
找不到就明确写「无原文定位（词典抽取）」。
**不编一句假依据** —— 评审者以为有原文、实际没有，比空着更糟。

**③ 能离线用，勾选不能丢**
- 单文件 HTML，CSS/JS 全内嵌，不请求任何外部资源；
- 勾选状态存 `localStorage`（关掉浏览器再打开还在）；
- 「导出评审结果」下载 JSON，文件名带时间戳。

## 稳定性：为什么 id 不能用 UUID

图谱是整体重建的，重建后实体/关系的 UUID 全变。评审可能跨重建（你改一版本体、
重跑、让评审者继续评）。所以 id 用**内容**算：

    实体：ent|{type}|{name}
    关系：rel|{subject_name}|{predicate}|{object_name}

重建后同名实体的 id 不变，勾选还在。

## 用法

```bash
# 生成评审表（默认读演示库，输出到 个人材料/评审/）
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_ontology_review.py

# 只评某个学科、限定篇数（先小规模试，别一上来 439 条）
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_ontology_review.py --subject 金融经济 --limit 20

# 读回评审结果算占比（B9-14 的验收判据）
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_ontology_review.py --score 评审结果.json
```
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime
from html import escape
from pathlib import Path

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
DB = ROOT / "data" / "scia_demo.sqlite3"
OUT_DIR = ROOT / "个人材料" / "评审"

#: 实体类型 → 中文（评审者不懂 `research_object`）
ENTITY_LABELS = {
    "material": "材料", "process": "工艺", "parameter": "参数",
    "parameter_value": "参数取值", "defect": "缺陷", "property": "性能",
    "property_value": "性能取值",
    "policy": "制度/政策", "market": "市场", "subject": "主体",
    "outcome": "结果变量", "mechanism": "机制", "theory": "理论", "method": "方法",
    "research_object": "研究对象", "data": "数据", "finding": "结论",
    "metric": "指标", "factor": "影响因素",
}

#: 谓词 → 中文
PREDICATE_LABELS = {
    "uses_process": "使用工艺", "has_parameter": "有参数", "has_value": "取值为",
    "exhibits_defect": "出现缺陷", "has_property": "有性能", "reported_value": "报告值为",
    "influences": "影响", "mitigates": "抑制",
    "affects": "影响", "through": "通过机制", "applies_to": "作用于",
    "explains": "解释", "evaluated_by": "评估方法", "in_market": "处于市场",
    "uses": "使用", "produces": "产生", "supports": "支持",
    "measures": "测量",
}


def connect() -> sqlite3.Connection:
    if not DB.exists():
        sys.exit(f"演示库不存在：{DB}")
    # 只读打开：评审工具绝不能写坏交付库
    return sqlite3.connect(f"file:{DB}?mode=ro", uri=True)


def load_rows(
    db: sqlite3.Connection, *, subject: str | None = None, limit: int = 0
) -> tuple[list[dict], list[dict]]:
    """读实体与关系，返回 (entities, relations)。

    `limit` 限的是**文献篇数**不是关系条数 —— 评审者按篇评，
    说「先看 20 篇」比「先看 200 条」自然。
    """
    docs = {
        row[0]: {"title": row[1], "subject": row[2]}
        for row in db.execute("select id, title, subject from documents")
    }

    entities = []
    for etype, name, attrs, source in db.execute(
        "select entity_type, display_name, attributes, source from graph_entities"
    ):
        entities.append(
            {
                "id": f"ent|{etype}|{name}",
                "type": etype,
                "type_label": ENTITY_LABELS.get(etype, etype),
                "name": name,
                "attributes": json.loads(attrs) if isinstance(attrs, str) else (attrs or {}),
                "source": source,
                "quote": "",           # 后面从关系证据里回填
                "quote_kind": "none",  # direct / context / none，见回填处
            }
        )

    name_of = {(e["type"], e["name"]): e["name"] for e in entities}
    # 用 id（Uuid 主键）反查名字：关系表存的是 id
    id_to_entity: dict[str, dict] = {}
    for eid, etype, name in db.execute(
        "select id, entity_type, display_name from graph_entities"
    ):
        id_to_entity[eid] = next(
            (e for e in entities if e["type"] == etype and e["name"] == name), None
        )

    relations = []
    for subj_id, pred, obj_id, evidence, source in db.execute(
        "select subject_id, predicate, object_id, evidence, source from graph_relations"
    ):
        subj = id_to_entity.get(subj_id)
        obj = id_to_entity.get(obj_id)
        if subj is None or obj is None:
            continue
        evs = json.loads(evidence) if isinstance(evidence, str) else (evidence or [])
        first = evs[0] if evs else {}
        doc_raw = (first.get("document_id") or "").replace("-", "")
        doc = docs.get(doc_raw)
        relations.append(
            {
                "id": f"rel|{subj['name']}|{pred}|{obj['name']}",
                "subject": subj["name"],
                "subject_type": subj["type_label"],
                "predicate": pred,
                "predicate_label": PREDICATE_LABELS.get(pred, pred),
                "object": obj["name"],
                "object_type": obj["type_label"],
                "quote": first.get("snippet") or "",
                "doc_title": doc["title"] if doc else "",
                "doc_subject": (doc["subject"] if doc else None) or "",
                "source": source,
                "support": len(evs),
            }
        )

    # ---- 回填实体的依据句（三档，见下方 quote_kind 说明）
    #
    # 为什么需要三档：词典抽取的实体**不存 quote**（`attributes` 只有
    # category/family/aliases）。直接留空会让 186 个实体里 135 个显示"无依据"，
    # 评审者等于只能用名字猜。但也不能拿"它参与的关系的依据句"冒充"它自己的定位"。
    #
    # direct：snippet 里出现实体名或它的 alias —— 这是真定位
    # context：snippet 不含名字，但来自该实体参与的关系 —— 只是上下文
    # none：一点原文都没有
    by_name = {e["name"]: e for e in entities}

    def _match(snippet: str, ent: dict) -> bool:
        low = snippet.lower()
        if ent["name"].lower() in low:
            return True
        aliases = ent["attributes"].get("aliases") or []
        return any(a and a.lower() in low for a in aliases)

    for rel in relations:
        snippet = rel["quote"]
        if not snippet:
            continue
        for ent_name in (rel["subject"], rel["object"]):
            ent = by_name.get(ent_name)
            if ent is None:
                continue
            if ent["quote_kind"] == "direct":
                continue                      # 已经拿到真定位，不降级
            if _match(snippet, ent):
                ent["quote"] = snippet
                ent["quote_kind"] = "direct"
            elif ent["quote_kind"] == "none":
                ent["quote"] = snippet
                ent["quote_kind"] = "context"

    # 学科 / 篇数筛选
    if subject:
        keep_docs = {
            did for did, d in docs.items() if (d["subject"] or "") == subject
        }
        relations = [r for r in relations if _doc_of(r) in keep_docs or True]  # 见下
        # 关系里没存 doc_id，用标题反查
        keep_titles = {docs[d]["title"] for d in keep_docs}
        relations = [r for r in relations if r["doc_title"] in keep_titles]
        involved = {r["subject"] for r in relations} | {r["object"] for r in relations}
        entities = [e for e in entities if e["name"] in involved]

    if limit:
        titles: list[str] = []
        for r in relations:
            if r["doc_title"] and r["doc_title"] not in titles:
                titles.append(r["doc_title"])
        keep = set(titles[:limit])
        relations = [r for r in relations if r["doc_title"] in keep]
        involved = {r["subject"] for r in relations} | {r["object"] for r in relations}
        entities = [e for e in entities if e["name"] in involved]

    return entities, relations


def _doc_of(rel: dict) -> str:
    return ""


def render_html(
    entities: list[dict], relations: list[dict], *, source_note: str
) -> str:
    """生成单文件 HTML。CSS/JS 全内嵌，无任何外部请求。"""
    # 数值节点（"250 W" / "850 MPa"）不是概念，评审它们没有意义 ——
    # 单独分出来、默认折叠，别占评审者的精力。
    VALUE_TYPES = {"parameter_value", "property_value"}
    ent_by_type: dict[str, list[dict]] = defaultdict(list)
    value_nodes: list[dict] = []
    for e in entities:
        (value_nodes if e["type"] in VALUE_TYPES else ent_by_type[e["type_label"]]).append(e)
    rel_by_pred: dict[str, list[dict]] = defaultdict(list)
    for r in relations:
        rel_by_pred[r["predicate_label"]].append(r)

    total = len(entities) + len(relations)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    def ent_rows() -> str:
        out = []
        for type_label in sorted(ent_by_type):
            group = ent_by_type[type_label]
            out.append(
                f'<tr class="group"><td colspan="5">{escape(type_label)}'
                f'（{len(group)} 个）</td></tr>'
            )
            for e in group:
                if e["quote_kind"] == "direct":
                    quote = escape(e["quote"])
                elif e["quote_kind"] == "context":
                    # 诚实标注：这不是这个实体自己的定位，是它所在关系的原文
                    quote = (
                        '<span class="ctx">（该实体所在关系的原文）</span> '
                        + escape(e["quote"])
                    )
                else:
                    quote = '<span class="noquote">无原文定位（词典抽取）</span>'

                out.append(
                    f'<tr data-id="{escape(e["id"])}">'
                    f'<td class="t">{escape(e["type_label"])}</td>'
                    f'<td class="n">{escape(e["name"])}</td>'
                    f'<td class="q">{quote}</td>'
                    f'<td class="s">{escape(e["source"])}</td>'
                    f'<td class="v">{_vote_cells()}</td>'
                    f"</tr>"
                )
        if value_nodes:
            # 折叠：这些是从原文抽到的具体数值，评它们「是不是概念」没有意义。
            #
            # **不要把折叠区写成嵌套 `<tbody>`** —— `<tbody>` 不能嵌套，
            # 浏览器会重排 DOM，`head.nextElementSibling` 变 null，
            # 折叠点了没反应（第一版就这么错，浏览器验证时才发现）。
            # 正解：同一张表里给每行加 `folded-row`，初始 hidden，靠 toggleFold 切。
            out.append(
                f'<tr class="group foldhead" onclick="toggleFold(this)">'
                f'<td colspan="5">▶ 数值节点（{len(value_nodes)} 个，点开查看 —— '
                f'这些是原文抽到的具体数值，不是概念）</td></tr>'
            )
            for e in value_nodes:
                quote = escape(e["quote"]) if e["quote"] else (
                    '<span class="noquote">无原文定位</span>'
                )
                out.append(
                    f'<tr class="folded-row" hidden data-id="{escape(e["id"])}">'
                    f'<td class="t">{escape(e["type_label"])}</td>'
                    f'<td class="n">{escape(e["name"])}</td>'
                    f'<td class="q">{quote}</td>'
                    f'<td class="s">{escape(e["source"])}</td>'
                    f'<td class="v">{_vote_cells()}</td>'
                    f"</tr>"
                )
        return "".join(out)

    def rel_rows() -> str:
        out = []
        for pred_label in sorted(rel_by_pred):
            group = rel_by_pred[pred_label]
            out.append(
                f'<tr class="group"><td colspan="6">{escape(pred_label)}'
                f'（{len(group)} 条）</td></tr>'
            )
            for r in group:
                out.append(
                    f'<tr data-id="{escape(r["id"])}">'
                    f'<td class="n">{escape(r["subject"])}</td>'
                    f'<td class="p">—{escape(r["predicate_label"])}→</td>'
                    f'<td class="n">{escape(r["object"])}</td>'
                    f'<td class="q">{escape(r["quote"]) or "<span class=noquote>无依据句</span>"}</td>'
                    f'<td class="doc">{escape(r["doc_title"])[:60]}</td>'
                    f'<td class="v">{_vote_cells()}</td>'
                    f"</tr>"
                )
        return "".join(out)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>本体抽取评审表 · {now}</title>
<style>
:root {{
  --ink: #1a1a1a; --muted: #666; --line: #d8d8d8; --bg: #fbfaf7;
  --ok: #1a7f37; --bad: #b42318; --meh: #8a6d3b;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0; padding: 24px 32px 80px; background: var(--bg); color: var(--ink);
  font: 14px/1.6 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
}}
h1 {{ font-size: 22px; margin: 0 0 4px; font-weight: 600; }}
h2 {{ font-size: 17px; margin: 32px 0 10px; font-weight: 600;
      border-bottom: 2px solid var(--ink); padding-bottom: 6px; }}
.sub {{ color: var(--muted); font-size: 12.5px; margin-bottom: 18px; }}
.howto {{
  background: #fff; border: 1px solid var(--line); border-left: 4px solid var(--ink);
  padding: 14px 18px; margin-bottom: 18px; font-size: 13px;
}}
.howto ol {{ margin: 6px 0 0; padding-left: 20px; }}
.howto li {{ margin: 3px 0; }}
.bar {{
  position: sticky; top: 0; z-index: 10; background: rgba(251,250,247,.97);
  border-bottom: 1px solid var(--line); padding: 10px 0; margin-bottom: 14px;
  display: flex; gap: 20px; align-items: center; flex-wrap: wrap; font-size: 13px;
}}
.bar b {{ font-weight: 600; }}
.progress {{ flex: 1; min-width: 180px; height: 8px; background: #e6e4e0; border-radius: 4px; overflow: hidden; }}
.progress i {{ display: block; height: 100%; background: var(--ink); width: 0; transition: width .2s; }}
button {{
  font: inherit; padding: 6px 14px; border: 1px solid var(--ink);
  background: #fff; color: var(--ink); cursor: pointer; border-radius: 3px;
}}
button:hover {{ background: var(--ink); color: #fff; }}
button.primary {{ background: var(--ink); color: #fff; }}
table {{ width: 100%; border-collapse: collapse; background: #fff; font-size: 13px; }}
th {{ text-align: left; font-weight: 600; font-size: 12px; color: var(--muted);
      border-bottom: 1px solid var(--line); padding: 8px 8px; background: #f4f2ee; }}
td {{ border-bottom: 1px solid #ececec; padding: 7px 8px; vertical-align: top; }}
tr.group td {{
  background: #f0eeea; font-weight: 600; font-size: 12.5px; color: #444;
  padding: 6px 8px; border-top: 1px solid var(--line);
}}
td.t {{ width: 90px; color: var(--muted); }}
td.n {{ width: 170px; font-weight: 500; }}
td.p {{ width: 110px; color: var(--muted); text-align: center; white-space: nowrap; }}
td.q {{ color: #333; font-style: italic; }}
td.s {{ width: 70px; color: var(--muted); font-size: 12px; }}
td.doc {{ width: 190px; color: var(--muted); font-size: 12px; }}
td.v {{ width: 132px; white-space: nowrap; }}
.noquote {{ color: #b0aca4; font-style: normal; font-size: 12px; }}
.ctx {{ color: #8a6d3b; font-style: normal; font-size: 11.5px; }}
.foldhead {{ cursor: pointer; user-select: none; }}
.foldhead:hover {{ background: #e8e5e0; }}
.vote {{
  font-size: 12px; padding: 2px 7px; margin-right: 3px; border-radius: 3px;
  border: 1px solid var(--line); background: #fff; cursor: pointer; color: var(--muted);
}}
.vote.on[data-v="ok"]  {{ background: var(--ok);  color: #fff; border-color: var(--ok); }}
.vote.on[data-v="bad"] {{ background: var(--bad); color: #fff; border-color: var(--bad); }}
.vote.on[data-v="meh"] {{ background: var(--meh); color: #fff; border-color: var(--meh); }}
tr[data-vote="ok"] {{ background: #f3faf4; }}
tr[data-vote="bad"] {{ background: #fdf4f3; }}
tr[data-vote="meh"] {{ background: #fbf7ee; }}
footer {{ margin-top: 40px; color: var(--muted); font-size: 12px; }}
</style>
</head>
<body>
<h1>本体抽取评审表</h1>
<div class="sub">
  生成于 {now} · 共 {total} 条（关系 {len(relations)} / 概念实体 {len(entities) - len(value_nodes)} /
  数值节点 {len(value_nodes)}，后者默认折叠不用评）· {escape(source_note)}
</div>

<div class="howto">
  <b>这份表是干什么的</b><br>
  系统从论文里自动抽出了「实体」（概念）和「关系」（谁影响谁）。你想知道它抽得对不对。
  <br><br>
  <b>怎么评</b>
  <ol>
    <li>看每一行右侧的<b>依据句</b>——那是论文原文里被用来支撑这条抽取的那句话。</li>
    <li>判断这条抽取是有意义的，还是胡说八道。三个按钮：
      <b>对</b>（抽对了，这条有学术意义）·
      <b>错</b>（抽错了，原文不是这个意思）·
      <b>无意义</b>（虽然原文有这句，但这个说法在你们学科里没有讨论价值）</li>
    <li>评完点右下角<b>「导出评审结果」</b>，把下载的 JSON 文件发回来。</li>
  </ol>
  <br>
  <b>三条提醒</b>
  <ul style="margin:6px 0 0;padding-left:20px">
    <li>不用全评。评到你有把握的部分就够，剩下的空着。空着比乱评有用。</li>
    <li>勾选会自动存在这台电脑的浏览器里，关掉再打开还在。但<b>换电脑或清缓存会丢</b>，评完尽快导出。</li>
    <li>「无原文定位（词典抽取）」是指系统按词表认出了这个词，但没记下原文在哪句——
      这类只能凭你的专业判断，看出现在你们领域的论文里算不算一个值得建模的概念。</li>
  </ul>
</div>

<div class="bar">
  <span>已评 <b id="done">0</b> / {total}</span>
  <span>对 <b id="c-ok" style="color:var(--ok)">0</b></span>
  <span>错 <b id="c-bad" style="color:var(--bad)">0</b></span>
  <span>无意义 <b id="c-meh" style="color:var(--meh)">0</b></span>
  <div class="progress"><i id="pg"></i></div>
  <button class="primary" id="export">导出评审结果</button>
  <button id="clear">清空全部（慎用）</button>
</div>

<h2>一、关系（谁影响谁）</h2>
<table>
  <thead><tr>
    <th>主体</th><th>关系</th><th>客体</th><th>依据句（论文原文）</th><th>来自文献</th><th>你的判断</th>
  </tr></thead>
  <tbody>{rel_rows()}</tbody>
</table>

<h2>二、实体（概念）</h2>
<table>
  <thead><tr>
    <th>类型</th><th>名称</th><th>依据句（论文原文）</th><th>抽取方式</th><th>你的判断</th>
  </tr></thead>
  <tbody>{ent_rows()}</tbody>
</table>

<footer>
  本体评审工具（B9-13）· 数据源 {escape(str(DB.name))} · 只读，不改任何数据
</footer>

<script>
function toggleFold(head) {{
  // 折叠区是同一 tbody 里带 .folded-row 的后续兄弟行（不是嵌套 tbody，
  // 那是非法 HTML，浏览器会重排到折叠按钮点不动）
  var show = false;
  var node = head.nextElementSibling;
  while (node && node.classList.contains("folded-row")) {{
    node.hidden = !node.hidden;
    show = !node.hidden;
    node = node.nextElementSibling;
  }}
  var label = head.firstElementChild;
  if (label) label.textContent = label.textContent.replace(show ? "▶" : "▼", show ? "▼" : "▶");
}}

(function () {{
  var KEY = "scia-ontology-review-v1";
  var store = {{}};
  try {{ store = JSON.parse(localStorage.getItem(KEY) || "{{}}"); }} catch (e) {{ store = {{}}; }}

  var rows = [].slice.call(document.querySelectorAll("tr[data-id]"));

  function paint(row) {{
    var id = row.getAttribute("data-id");
    var v = store[id] || "";
    row.setAttribute("data-vote", v);
    [].slice.call(row.querySelectorAll(".vote")).forEach(function (b) {{
      b.classList.toggle("on", b.getAttribute("data-v") === v);
    }});
  }}

  function stats() {{
    var done = 0, ok = 0, bad = 0, meh = 0;
    rows.forEach(function (r) {{
      var v = store[r.getAttribute("data-id")];
      if (!v) return;
      done++;
      if (v === "ok") ok++; else if (v === "bad") bad++; else if (v === "meh") meh++;
    }});
    document.getElementById("done").textContent = done;
    document.getElementById("c-ok").textContent = ok;
    document.getElementById("c-bad").textContent = bad;
    document.getElementById("c-meh").textContent = meh;
    document.getElementById("pg").style.width =
      (rows.length ? (done / rows.length * 100) : 0).toFixed(1) + "%";
  }}

  rows.forEach(function (row) {{
    paint(row);
    [].slice.call(row.querySelectorAll(".vote")).forEach(function (btn) {{
      btn.addEventListener("click", function () {{
        var id = row.getAttribute("data-id");
        var v = btn.getAttribute("data-v");
        // 再点一次取消（防止点错后没法回到"未评"）
        if (store[id] === v) delete store[id]; else store[id] = v;
        localStorage.setItem(KEY, JSON.stringify(store));
        paint(row);
        stats();
      }});
    }});
  }});

  stats();

  document.getElementById("export").addEventListener("click", function () {{
    var out = {{
      exported_at: new Date().toISOString(),
      total: rows.length,
      votes: store
    }};
    var blob = new Blob([JSON.stringify(out, null, 2)], {{ type: "application/json" }});
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "本体评审结果-" +
      new Date().toISOString().slice(0, 19).replace(/[:T]/g, "") + ".json";
    a.click();
    setTimeout(function () {{ URL.revokeObjectURL(a.href); }}, 1000);
  }});

  document.getElementById("clear").addEventListener("click", function () {{
    if (!confirm("确定清空全部 " + Object.keys(store).length + " 条评审？清空后无法恢复。")) return;
    store = {{}};
    localStorage.setItem(KEY, "{{}}");
    rows.forEach(paint);
    stats();
  }});
}})();
</script>
</body>
</html>
"""


def _vote_cells() -> str:
    return (
        '<button class="vote" data-v="ok" title="抽对了，有学术意义">对</button>'
        '<button class="vote" data-v="bad" title="抽错了，原文不是这个意思">错</button>'
        '<button class="vote" data-v="meh" title="原文有这句，但学科内没有讨论价值">无意义</button>'
    )


def score(path: Path) -> int:
    """读回评审 JSON 算占比（B9-14 的验收判据）。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    votes: dict[str, str] = data.get("votes") or {}
    counts = Counter(votes.values())
    done = sum(counts.values())
    total = data.get("total") or 0
    print(f"评审结果：{path.name}")
    print(f"  导出时间：{data.get('exported_at', '?')}")
    print(f"  已评 {done} / {total}" + (f"（覆盖 {done/total*100:.1f}%）" if total else ""))
    if done == 0:
        print("\n✗ 一条都没评 —— 文件可能是清空后导出的")
        return 1
    for key, label in (("ok", "对"), ("bad", "错"), ("meh", "无意义")):
        n = counts.get(key, 0)
        print(f"  {label:4} {n:>4} 条  {n/done*100:5.1f}%")
    ok_rate = counts.get("ok", 0) / done * 100
    print()
    print(f"「对」占比 {ok_rate:.1f}% —— B9-14 判据是 ≥80%")
    print("✓ 达标" if ok_rate >= 80 else "✗ 未达标")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--subject", default=None, help="只评某学科（如 金融经济）")
    ap.add_argument("--limit", type=int, default=0, help="只取前 N 篇文献（0=全部）")
    ap.add_argument("--out", default=None, help="输出 HTML 路径")
    ap.add_argument("--score", default=None, help="读回评审 JSON 算占比")
    args = ap.parse_args()

    if args.score:
        return score(Path(args.score))

    db = connect()
    try:
        entities, relations = load_rows(db, subject=args.subject, limit=args.limit)
    finally:
        db.close()

    if not entities and not relations:
        print("没有可评的条目。检查 --subject 是否写对了（库里现有学科见下）：")
        db = connect()
        for row in db.execute(
            "select coalesce(subject,'(未判)'), count(*) from documents group by subject order by 2 desc"
        ):
            print(f"  {row[0]:12} {row[1]} 篇")
        db.close()
        return 1

    note = f"学科筛选：{args.subject or '全部'}"
    if args.limit:
        note += f" · 前 {args.limit} 篇"
    html = render_html(entities, relations, source_note=note)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    dest = Path(args.out) if args.out else OUT_DIR / f"本体评审表_{stamp}.html"
    dest.write_text(html, encoding="utf-8")

    print(f"已生成 {dest}")
    print(f"  实体 {len(entities)} / 关系 {len(relations)}")
    print(f"  体积 {dest.stat().st_size/1024:.0f} KB（单文件，可离线双击打开）")
    print(f"\n下一步：把文件发给评审者，评完导出 JSON，再跑")
    print(f"  _ontology_review.py --score <评审结果.json>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
