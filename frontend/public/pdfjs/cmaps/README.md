# 中文 CMap 数据（B3-13）

从 `pdfjs-dist@4.10.38/cmaps/` 复制，只保留 **GB（简体中文）相关的 33 个 `.bcmap`**（322 KB）。

## 为什么必须自带

演示库里的中文 PDF（如《金融市场一体化对企业合规发展的影响研究》）用的是
`/Encoding /GBK-EUC-H` —— 一个**预定义 CMap**，字体本身没内嵌。
pdf.js 遇到这种 PDF 会去 `cMapUrl` 取 `GBK-EUC-H.bcmap` 与 `Adobe-GB1-*.bcmap`；
取不到就**整块中文不显示**（不是乱码，是空白），控制台只有一条 warning：

```
The CMap "GBK-EUC-H" can't be found.
```

这种故障最难查：页面、图表、英文全都正常，只有中文没了，
第一反应会怀疑「PDF 坏了」或「后端返回的流被截断」。

## 为什么不全拷（1.4 MB / 169 个）

其余 136 个是日文（RKSJ / EUC / 90ms）、韩文（KSC）、繁体（B5 / CNS1 / ETen）编码。
本系统的语料是中文期刊 + 英文期刊，用不到。全拷会让仓库多 1 MB 二进制，
而它的价值只在「哪天有人导入日文文献」时才体现 —— 那时再加三五个文件即可。

## 怎么再加一种语言

```bash
cd frontend
cp node_modules/pdfjs-dist/cmaps/KSC*.bcmap public/pdfjs/cmaps/   # 例：韩文
```

文件名必须与 PDF 里 `/Encoding` 写的一致（pdf.js 是直接拼 `cMapUrl + name + ".bcmap"`）。

## 目录不能被 gitignore

`frontend/public/` 下的文件由 Vite 原样复制到 `dist/`。构建产物 `dist/` 本身在
gitignore 里，但这个源目录必须在版本库里 —— 否则换机器构建出来的阅读器不显示中文，
而代码一行没改。
