/**
 * 去掉 Markdown 标记，只留可读文字（B4-18 收尾）。
 *
 * ## 为什么需要它
 *
 * 问答沉淀的笔记正文是**回答原文**，也就是 Markdown 源码：
 *
 * ```md
 * ## 扫描速度对致密度的影响
 * - **作用机制**：扫描速度通过[体能量密度](https://x) 间接决定
 * > 引用自片段 #3
 * ```
 *
 * 摘录列表是「一眼扫过去看有什么」的地方，显示 `##`、`**`、`[文字](url)`
 * 会让每条都变成噪音 —— 而这里是**只读预览**，不是编辑器。
 *
 * ## 为什么不做真渲染（`v-html` + marked）
 *
 * 1. 需要 `v-html`（第三个渲染入口，安全面又扩一次）；
 * 2. 标题、列表在 1155 行的痕迹抽屉里会撑高每一行，一屏放不下几条；
 * 3. 用户要看排版，点「复制」贴出去就是原文，或在问答页看那条回答 ——
 *    抽屉里要的是「这条讲什么」，不是「排出来什么样」。
 *
 * ## 边界：只处理「一定会出现的」标记
 *
 * 不追求成为 Markdown 解析器。处理的都是常见到「不处理就难看」的：
 * 标题井号、强调星号、行内代码、链接、列表符号、引用符号、分隔线。
 * 表格与图片不处理（问答里少见，且去掉竖线反而更难读）。
 *
 * ⚠️ 顺序有讲究：链接要**先**处理（`[文字](url)` 里的方括号会被列表符号规则误伤），
 * 强调要**后**处理（`***粗斜***` 要先粗后斜才清得干净）。
 */

/** 把 Markdown 源码压成一行可读文本（列表项之间用空格接）。 */
export function stripMarkdown(text: string, limit = 0): string {
  const source = String(text ?? "");
  if (source.trim() === "") return "";

  const lines = source.split(/\r?\n/).map((raw) => raw.trim());

  const cleaned: string[] = [];
  for (const line of lines) {
    if (line === "") continue;
    // 分隔线 `---` / `***` / `___`：整行都是符号，去掉
    if (/^([-*_]\s*){3,}$/.test(line)) continue;
    // 表格分隔行 `|---|---|`
    if (/^\|?[\s:-]*\|[\s:|-]*$/.test(line) && line.includes("-")) continue;

    let out = line;
    /**
     * 行首是标题吗？**必须先判**。
     *
     * `### 1. 作用机制` 去掉 `###` 之后是 `1. 作用机制` —— 若接着去列表符号，
     * 那个 `1.` 会被当成有序列表标记吃掉，标题变成「作用机制」，
     * 而「1.」是作者给这一节的编号，属于内容。第一版就这么丢的。
     */
    const isHeading = /^#{1,6}\s+/.test(out);

    // 1. 图片与链接：`![alt](src)` → alt；`[文字](url)` → 文字
    out = out.replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1");
    out = out.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1");
    // 2. 行内代码：反引号去掉，内容留着（代码内容本身是可读的）
    out = out.replace(/`([^`]*)`/g, "$1");
    // 3. 标题与引用：行首的 `#`、`>`、列表符号
    out = out.replace(/^#{1,6}\s+/, "");
    out = out.replace(/^>\s*/, "");
    if (!isHeading) {
      out = out.replace(/^([-*+]|\d+\.)\s+/, "");
    }
    // 4. 强调：先粗后斜（`***x***` → `**x**` → `x`）
    out = out.replace(/\*\*([^*]+)\*\*/g, "$1");
    out = out.replace(/__([^_]+)__/g, "$1");
    out = out.replace(/\*([^*]+)\*/g, "$1");
    out = out.replace(/(^|\W)_([^_]+)_(?=\W|$)/g, "$1$2");
    // 5. 删除线
    out = out.replace(/~~([^~]+)~~/g, "$1");
    // 6. 表格竖线：保留单元格之间的分隔感，用「·」比「|」好看
    if (/^\|.*\|$/.test(out.trim())) {
      out = out
        .trim()
        .replace(/^\||\|$/g, "")
        .split("|")
        .map((cell) => cell.trim())
        .filter((cell) => cell !== "")
        .join(" · ");
    }

    const trimmed = out.trim();
    if (trimmed !== "") cleaned.push(trimmed);
  }

  let result = cleaned.join(" ");
  // 连续空白收成一个（处理 `- ` 去掉后留下的空隙、以及中文之间的双空格）
  result = result.replace(/\s{2,}/g, " ").trim();

  if (limit > 0 && result.length > limit) {
    result = `${result.slice(0, limit)}…`;
  }
  return result;
}
