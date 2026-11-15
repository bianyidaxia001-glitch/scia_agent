/**
 * 轻量 Markdown 渲染：标题 / 列表 / 引用 / 加粗 / 行内代码 / [K编号] 引用标记。
 *
 * 为什么不引第三方解析器：模型输出只用到这里列出的几种语法，为它拉一个
 * markdown-it + 插件的依赖（几百 KB）不值当。真需要表格/代码块高亮时再换。
 *
 * 安全：**先对整段文本做 HTML 转义**，之后只由本函数插入白名单标签，
 * 所以 `v-html` 拿到的字符串里不可能出现模型原文携带的标签。
 * 任何新增的替换都必须在转义之后进行，且只能插入固定标签名。
 */

/** HTML 转义。`&` 必须先换，否则后面换出来的实体会被二次转义。 */
export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** 行内语法。参数必须是已转义的文本。 */
function renderInline(text: string): string {
  return text
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\[K(\d+)\]/gi, '<sup class="md-mark" data-cite="K$1">$1</sup>');
}

/** 表格行：`| a | b |` 或 `a | b`（首尾竖线可省）。 */
function isTableRow(line: string): boolean {
  return line.includes("|") && line.trim().startsWith("|");
}

/** 分隔行：`|---|:--:|`，只有竖线、短横、冒号和空格。 */
function isTableDivider(line: string): boolean {
  return /^\|[\s:|-]+\|$/.test(line.trim()) && line.includes("-");
}

/** 拆一行表格单元格，去掉首尾空单元格（首尾竖线导致）。 */
function splitCells(line: string): string[] {
  const cells = line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|");
  return cells.map((cell) => cell.trim());
}

/** 按分隔行的冒号判断对齐方式。 */
function cellAlign(divider: string, index: number): string {
  const cells = splitCells(divider);
  const raw = cells[index] ?? "";
  const left = raw.startsWith(":");
  const right = raw.endsWith(":");
  if (left && right) return "center";
  if (right) return "right";
  return "left";
}

/**
 * 把模型输出的纯文本渲染成 HTML 片段。
 *
 * 兼容 SSE 边收边渲染：不闭合的 `**` 不会被替换（正则要求成对），
 * 未闭合的列表也会在结尾由 closeList 补上，不会出现半截标签。
 */
export function renderMarkdown(text: string): string {
  const lines = escapeHtml(text ?? "").split(/\r?\n/);
  const html: string[] = [];
  let listTag: "ul" | "ol" | null = null;

  const closeList = (): void => {
    if (listTag !== null) {
      html.push(`</${listTag}>`);
      listTag = null;
    }
  };
  const openList = (tag: "ul" | "ol"): void => {
    if (listTag !== tag) {
      closeList();
      html.push(`<${tag}>`);
      listTag = tag;
    }
  };

  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i];
    const line = raw.trim();
    if (line === "") {
      closeList();
      continue;
    }

    /* 表格：当前行是竖线行、且下一行是分隔行时才当成表格。
       模型很爱输出「年份 | 得分 | 标题」这种表，早先不支持，
       于是竖线和 `|---|` 原样显示，读起来像乱码。 */
    if (isTableRow(line) && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
      closeList();
      const header = splitCells(line);
      const divider = lines[i + 1];
      let body = i + 2;
      const rows: string[][] = [];
      while (body < lines.length && isTableRow(lines[body])) {
        rows.push(splitCells(lines[body]));
        body += 1;
      }
      const th = header
        .map((cell, index) => `<th style="text-align:${cellAlign(divider, index)}">${renderInline(cell)}</th>`)
        .join("");
      const trs = rows
        .map((cells) => {
          const tds = header
            .map(
              (_unused, index) =>
                `<td style="text-align:${cellAlign(divider, index)}">${renderInline(cells[index] ?? "")}</td>`,
            )
            .join("");
          return `<tr>${tds}</tr>`;
        })
        .join("");
      html.push(`<table><thead><tr>${th}</tr></thead><tbody>${trs}</tbody></table>`);
      i = body - 1;
      continue;
    }

    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading !== null) {
      closeList();
      const level = Math.min(6, heading[1].length + 2);
      html.push(`<h${level}>${renderInline(heading[2])}</h${level}>`);
      continue;
    }
    const bullet = /^[-*]\s+(.*)$/.exec(line);
    if (bullet !== null) {
      openList("ul");
      html.push(`<li>${renderInline(bullet[1])}</li>`);
      continue;
    }
    const numbered = /^\d+[.、)]\s+(.*)$/.exec(line);
    if (numbered !== null) {
      openList("ol");
      html.push(`<li>${renderInline(numbered[1])}</li>`);
      continue;
    }
    const quote = /^&gt;\s*(.*)$/.exec(line);
    if (quote !== null) {
      closeList();
      html.push(`<blockquote>${renderInline(quote[1])}</blockquote>`);
      continue;
    }
    closeList();
    html.push(`<p>${renderInline(line)}</p>`);
  }
  closeList();
  return html.join("");
}
