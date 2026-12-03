# UI 升级方案 · 测量工具

配套 `方案.md`。全部**只读**，不改任何东西。

```bash
TOK=$(curl -s --noproxy '*' -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"member-a@imut.edu.cn","password":"Scia-A-2026"}' \
  | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

node _measure.mjs  "$TOK" root library papers   # 字号分布/行长/对比度/边框数/溢出
node _fonts.mjs    "$TOK" papers                # 越档字号逐个定位到元素
node _colors.mjs   "$TOK" root library          # 有色相的色值按色相族聚合
node _typeface.mjs "$TOK" papers library        # 字体族实证（衬线 vs 黑体）
```

| 脚本 | 证明什么 | 方案里的对应 |
|---|---|---|
| `_measure.mjs` | 字号 7 种、行长 61-94 字、首屏边框 13-15 | 一、C、E |
| `_fonts.mjs` | 12px 全来自 `el-button`、14px 全来自 `el-select` | A（为什么改变量） |
| `_colors.mjs` | 漏出 `#b45309`（EP 警告）与 `#0000ee`（默认链接） | B |
| `_typeface.mjs` | 文献标题是黑体（规格要求宋体） | E |

**注意**：`_fonts.mjs` 与 `_colors.mjs` 里硬编码了"允许集"
（字号 30/19/17/13.5/11.5/11）。改动体系时要同步这两处，否则会误报。
