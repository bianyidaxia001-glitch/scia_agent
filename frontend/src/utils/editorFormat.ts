/**
 * 编辑器格式状态（W2-1，2026-12-19）。
 *
 * ## 为什么要有这个类型
 *
 * Word 式顶部格式条在 `PaperView`（父组件）里，但「现在光标处是不是加粗 /
 * 是几级标题」只有 `RichTextEditor`（Tiptap 实例）知道。
 * 两边靠 `format-state` 事件同步：编辑器每变一次就发一份**纯数据快照**，
 * 父组件拿它决定哪个按钮高亮 —— 父组件不碰 ProseMirror 实例。
 *
 * ## 为什么状态是「快照」而不是「父组件去问编辑器」
 *
 * Tiptap 的 `editor.isActive(...)` 是**非响应式**的：父组件必须知道「何时该重算」。
 * 让编辑器在每次事务后主动发，比父组件猜时机可靠（选区变、内容变、撤销都算）。
 */

/** 当前块级样式（与 `RichTextEditor` 里的 `blockLabel` 同口径）。 */
export type BlockKind = "正文" | "H1" | "H2" | "H3" | "引用" | "无序" | "有序";

export interface EditorFormatState {
  /** 光标所在块的样式：正文 / H1-H3 / 引用 / 列表 */
  block: BlockKind;
  bold: boolean;
  italic: boolean;
  underline: boolean;
  bulletList: boolean;
  orderedList: boolean;
  blockquote: boolean;
  canUndo: boolean;
  canRedo: boolean;
  /** 光标是否在表格里（是才显示「＋行 / ＋列 / －行 / －列 / 删表」） */
  inTable: boolean;
}

/** 还没挂上编辑器时的初始值（全部关、全部不可撤销）。 */
export const EMPTY_FORMAT_STATE: EditorFormatState = {
  block: "正文",
  bold: false,
  italic: false,
  underline: false,
  bulletList: false,
  orderedList: false,
  blockquote: false,
  canUndo: false,
  canRedo: false,
  inTable: false,
};

/** 格式条「段落样式」组的四个按钮（顺序即按钮顺序）。 */
export const BLOCK_OPTIONS: readonly { level: 0 | 1 | 2 | 3; label: BlockKind }[] = [
  { level: 0, label: "正文" },
  { level: 1, label: "H1" },
  { level: 2, label: "H2" },
  { level: 3, label: "H3" },
];

/**
 * 段落样式组里某个按钮该不该高亮。
 *
 * 「正文」只在 block 真的是「正文」时亮 —— 引用 / 列表不算正文
 * （Tiptap 里它们是不同的节点类型，混在一起亮会让人以为可以一键回去）。
 */
export function isBlockActive(state: EditorFormatState, level: 0 | 1 | 2 | 3): boolean {
  return state.block === (level === 0 ? "正文" : `H${level}`);
}

/**
 * 「插入引用」下拉里每条引用的标签：`[n] 正文前 N 字…`。
 *
 * 为什么不直接放 `formatted` 全文：GB/T 7714 一条 80–150 字，下拉里
 * 十条就是十几行，根本找不到要插的那条；截到 40 字够认出是哪篇。
 */
export function citationOptionLabel(index: number, formatted: string, max = 40): string {
  const text = formatted.replace(/\s+/g, " ").trim();
  return `[${index}] ${text.length > max ? `${text.slice(0, max)}…` : text}`;
}

/* ---------------- W2-3（2026-12-20）：格式条抽成公共组件 ----------------
 *
 * 论文页（W2-1）与综述页（W2-3）要用**同一排按钮、同一套高亮口径**。
 * 原来这段模板写在 `PaperView.vue` 里；现在抽成 `EditorFormatBar.vue`，
 * 两个页面各传一份 `state` 与引用列表，按钮只发命令、不碰编辑器实例 ——
 * 「命令叫什么」用这个联合类型钉死，漏接一个 vue-tsc 就报。
 */

/** 格式条按钮发出的命令名（与 `RichTextEditor` expose 的方法一一对应，「h0-h3」对应 setHeading）。 */
export type FormatCommand =
  | "h0"
  | "h1"
  | "h2"
  | "h3"
  | "bold"
  | "italic"
  | "underline"
  | "bulletList"
  | "orderedList"
  | "blockquote"
  | "table"
  | "figure"
  | "math"
  | "xref"
  | "addRow"
  | "addColumn"
  | "deleteRow"
  | "deleteColumn"
  | "deleteTable"
  | "undo"
  | "redo";

/** 「插入引用 ▾」下拉里的一项。`id` 原样回传给父组件 —— 论文用池索引、综述用引用键。 */
export interface FormatBarCitation {
  id: string;
  label: string;
}

/** `BLOCK_OPTIONS` 里的 level → 命令名（0 → "h0" …）。 */
export function blockCommand(level: 0 | 1 | 2 | 3): FormatCommand {
  return level === 0 ? "h0" : level === 1 ? "h1" : level === 2 ? "h2" : "h3";
}
