/**
 * 空格快速预览的键盘判定（C2）。
 *
 * ## 为什么这段要单独抽出来
 *
 * 「空格键该不该被拦」有三个互斥条件，判错了都**不报错**，只是行为诡异：
 *
 * 1. **焦点在输入框里** —— 拦截空格会让用户打不了字。这是最坏的一种：
 *    用户在搜索框里打「增材 制造」，中间那个空格被吃掉，变成「增材制造」，
 *    搜出来的结果变了而他不一定察觉。
 * 2. **焦点不在任何行上** —— 空格应当滚动页面（列表本来就长）。
 *    拦住它会让空格突然失去「往下翻」这个通用语义。
 * 3. **浮层已经开着** —— 空格应该什么都不做，而不是再开一层。
 *
 * ## 为什么用 `event.target` 判断而不是维护一个「焦点在哪」的状态
 *
 * 状态要跟着 focus/blur 同步，而浏览器里焦点会因为鼠标点击、Tab、
 * 标签页切换、开发者工具打开而变 —— 有太多路径会让状态与实际不一致。
 * `document.activeElement` 是**唯一真相**，直接从事件上读它最稳。
 */

/** 会被判定为「正在输入」的标签。 */
const TEXT_INPUT_TAGS = new Set(["INPUT", "TEXTAREA", "SELECT"]);

/**
 * 这个元素是不是「用户正在往里打字」的地方。
 *
 * `contenteditable` 也要算：富文本编辑器（论文页那种）在 DOM 上只是个 div。
 */
export function isTextEntry(el: Element | null): boolean {
  if (el === null) return false;
  if (TEXT_INPUT_TAGS.has(el.tagName)) return true;
  if (el instanceof HTMLElement && el.isContentEditable) return true;
  return false;
}

/** 一次键盘事件的判定结果。 */
export type KeyIntent =
  | { kind: "preview"; rowId: string }
  | { kind: "close-preview" }
  | { kind: "open-reader"; rowId: string }
  | { kind: "delete-row"; rowId: string }
  | { kind: "move-row"; delta: 1 | -1 }
  | { kind: "clear-selection" }
  | { kind: "none"; why: string };

/**
 * 判定这次按键要不要做点什么。
 *
 * @param key 事件的 `key`
 * @param activeEl `document.activeElement`
 * @param previewOpen 摘要浮层当前是否开着
 * @param focusedRow 焦点所在行的 id（没有则 null）
 * @param hasSelection 右栏是否正选着一篇（M1-4：Esc 清选中用）
 */
export function judgeKey(
  key: string,
  activeEl: Element | null,
  previewOpen: boolean,
  focusedRow: string | null,
  hasSelection = false,
): KeyIntent {
  /* 正在输入：一律放行。**这条必须排在最前面** ——
     否则「浮层开着时按 Esc」会先命中，而用户在输入框里按 Esc
     通常是想放弃输入，不该顺带关掉背后那个浮层。 */
  if (isTextEntry(activeEl)) {
    return { kind: "none", why: "正在输入，不拦" };
  }

  if (key === "Escape") {
    /* Esc 的优先级：关浮层 → 清选中（M1-4）→ 放行。
       没浮层也没选中时放行 —— 它可能是别的组件在用（抽屉、对话框）。 */
    if (previewOpen) return { kind: "close-preview" };
    if (hasSelection) return { kind: "clear-selection" };
    return { kind: "none", why: "没有浮层可关" };
  }

  /* ---- M1-4（2026-12-19）：Zotero 式行键盘 ---- */
  if (key === "Enter") {
    // 行上的回车 = 打开阅读（Zotero 双击 / 回车打开条目）。
    // 浮层开着时不跳走：用户正在看摘要，回车可能是想确认「就是这篇」——
    // 跳走会把他正在看的那一屏冲掉（和空格的行为一致：浮层开着时不动）。
    if (previewOpen) return { kind: "none", why: "浮层已开" };
    return focusedRow !== null
      ? { kind: "open-reader", rowId: focusedRow }
      : { kind: "none", why: "焦点不在行上" };
  }
  if (key === "Delete") {
    if (previewOpen) return { kind: "none", why: "浮层已开" };
    return focusedRow !== null
      ? { kind: "delete-row", rowId: focusedRow }
      : { kind: "none", why: "焦点不在行上" };
  }
  if (key === "ArrowDown" || key === "ArrowUp") {
    // 只在焦点本来就在行上时接管 —— 否则方向键该滚页面
    return focusedRow !== null
      ? { kind: "move-row", delta: key === "ArrowDown" ? 1 : -1 }
      : { kind: "none", why: "焦点不在行上" };
  }

  /* 空格：`event.key` 是 `" "`（一个空格字符），不是 `"Space"`。
     `"Space"` 是 `event.code`。混用会让判定永远不命中。 */
  if (key !== " ") {
    return { kind: "none", why: "不是空格" };
  }

  if (previewOpen) {
    /* 浮层开着时按空格：什么都不做。
       不关掉它 —— 「空格开、空格关」看起来对称，但用户连按两次空格的意图
       通常是「换一篇看看」，而浮层里没有「下一篇」，关掉只会让他以为坏了。 */
    return { kind: "none", why: "浮层已开" };
  }

  if (focusedRow === null) {
    /* 焦点不在行上：把空格还给浏览器（滚动）。 */
    return { kind: "none", why: "焦点不在行上" };
  }

  return { kind: "preview", rowId: focusedRow };
}

/**
 * 行元素上存 id 的 data 属性名。
 *
 * ## 为什么必须存在 DOM 上
 *
 * `el-table` 渲染的行元素上**没有任何标识**（见 `bindRowDraggable` 的注释：
 * 连 `row-key` 都不渲染成 DOM 属性）。而「空格预览哪一篇」必须知道是哪一行。
 *
 * 状态变量（`focusedRowId`）看似够用，但它在**焦点丢失时**不会自动清 ——
 * 用户 Tab 走了、点了别处，状态还留着旧 id，这时按空格会弹出一篇
 * 用户以为自己已经离开的文献。DOM 上的属性随元素存在，焦点走了就找不到。
 */
export const ROW_ID_ATTR = "data-doc-id";

/** 从焦点元素往上找最近的「带 id 的行」。找不到返回 null。 */
export function focusedRowIdFrom(el: Element | null): string | null {
  if (el === null) return null;
  const row = el.closest(`tr[${ROW_ID_ATTR}]`);
  return row?.getAttribute(ROW_ID_ATTR) ?? null;
}
