"""把「结果」章恢复成可演示内容（清掉探针造的 1x1 透明占位图）。

原来探针往里塞了两张 1x1 透明 PNG，截图里只看到图注、看不到图 ——
演示时会被当成「图坏了」。这里去掉占位图，保留交叉引用 / 表 / 公式
这三类结构（它们才是 A5 要演示的东西）。

图注保留但没有 `<img>`：A5 的交叉引用是靠 `img[data-fig-id]` 找目标的，
所以这里换成**真图**不现实（要图库里有对应文件），
改为把图这一项从本章移出，只在表与公式上演示；
`图 1` 那条引用会因此变成「图 ?」—— 正好用来验证「目标没了会标未解析」。
"""

import json
import sys
import urllib.request

TOKEN = sys.argv[1]
SID = "0a97a259-a643-494a-86df-049f5c5eb5c7"

html = (
    "<p>本节给出三组结果。不同扫描策略下的致密度对比如"
    '<span data-xref-kind="tab" data-xref-id="tab-demo">表 1</span>所示；'
    "熔池温度场随扫描速度的变化关系可由"
    '<span data-xref-kind="eq" data-xref-id="eq-mass">式 (1)</span>描述。</p>'
    "<p>表 1 · 不同扫描策略的致密度对比</p>"
    '<table data-tab-id="tab-demo"><tbody>'
    "<tr><th>扫描策略</th><th>致密度 / %</th><th>熔池长度 / mm</th></tr>"
    "<tr><td>岛状</td><td>99.2</td><td>1.38</td></tr>"
    "<tr><td>条纹</td><td>98.6</td><td>1.41</td></tr>"
    "<tr><td>螺旋</td><td>97.9</td><td>1.36</td></tr>"
    "</tbody></table>"
    "<p>$$\\rho = 1 - \\frac{V_p}{V}$$ {#eq-mass}</p>"
)

req = urllib.request.Request(
    f"http://127.0.0.1:8000/api/v1/papers/sections/{SID}",
    headers={"Authorization": f"Bearer {TOKEN}"},
)
with urllib.request.urlopen(req) as r:
    cur = json.loads(r.read())

payload = {"content": html, "expected_revision": cur["revision"]}
req = urllib.request.Request(
    f"http://127.0.0.1:8000/api/v1/papers/sections/{SID}",
    data=json.dumps(payload).encode(),
    headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
    method="PUT",
)
with urllib.request.urlopen(req) as r:
    d = json.loads(r.read())
    print("rev", cur["revision"], "->", d["revision"])
