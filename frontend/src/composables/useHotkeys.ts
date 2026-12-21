/**
 * 快捷键注册表（G2）。
 *
 * ## 为什么要有这个
 *
 * 在此之前全站只有两个手写的 `keydown`：
 * - `DefaultLayout.vue` 里一串 `if ((ev.ctrlKey || ev.metaKey) && ev.key === "k")`
 * - `PaperView.vue` 里同样的形状处理 `Ctrl+S`
 *
 * 再加十个，这段代码会长成一条 if 长链，而且每加一个都要重新想
 * 「输入框里要不要触发」「要不要 preventDefault」「mac 上 Cmd 算不算」。
 * 这三个问题每个都有正确答案，但没人会每次都想一遍。
 *
 * ## 三个必须统一的口径
 *
 * ### 1. 输入框里默认不触发
 *
 * 用户在正文里打 `s` 时按到 Ctrl 是常态（选中、粘贴）。快捷键如果在输入框里
 * 也生效，`Ctrl+S` 会在打字中途存一次半截内容、`Ctrl+K` 会打断输入跳去搜索。
 *
 * **例外是搜索类**（`allowInInput`）：`Ctrl+K` 在输入框里也该唤起命令面板 ——
 * VS Code / Slack / Linear 都是这个行为，写到一半想查一条文献，不该先点空白处。
 *
 * ### 2. mac 上 Cmd 要算 Ctrl
 *
 * 判据是 `ctrlKey || metaKey`（和项目现有两处一致）。反过来的错法是只判
 * `metaKey`，那样 Windows 用户按 Ctrl 没反应。**两边都要认，不区分平台** ——
 * 区分平台会让「同一份文档在两台机器上快捷键不一样」，没人记得住。
 *
 * ### 3. modifier 要精确匹配
 *
 * 注册 `Ctrl+S` 就不该被 `Ctrl+Shift+S` 触发。用「包含」判据的话，
 * 用户想按 `Ctrl+Shift+S`（另存为/另存副本）会先被「保存」吃掉。
 *
 * ## 为什么是模块级单例
 *
 * 注册表如果是每个组件一份，`DefaultLayout` 注册的 `Ctrl+K` 与
 * `PaperView` 注册的 `Ctrl+S` 就不在同一个表里，冲突检测失效。
 * 监听器也只挂一次 —— 十个组件各挂一个 `document.addEventListener`
 * 会让每次按键跑十次匹配，且卸载顺序稍错就是内存泄漏。
 */

import { onBeforeUnmount } from "vue";

/** 解析后的组合键。`key` 恒为小写。 */
export interface ParsedCombo {
  ctrl: boolean;
  shift: boolean;
  alt: boolean;
  meta: boolean;
  key: string;
}

export interface HotkeySpec {
  /** 组合键字符串，如 `"Ctrl+S"` / `"Ctrl+Shift+K"` / `"Escape"` / `"?"`。 */
  combo: string;
  handler: (event: KeyboardEvent) => void;
  /**
   * 焦点在输入框里时是否仍然触发。默认 `false`。
   *
   * 只有「随处可用」的全局动作该开：命令面板、帮助。
   * 保存、删除、切换页签这类**不该**在打字中途被打断。
   */
  allowInInput?: boolean;
  /** 是否 `preventDefault`。默认 `true`。 */
  preventDefault?: boolean;
  /** 冲突报错时用它指出是谁注册的。 */
  owner?: string;
  /**
   * 动态生效条件：返回 `false` 时这次按键**跳过**这条注册（不触发、不 preventDefault，
   * 继续匹配后面的同组合键）。
   *
   * 为什么要有它：全局键有时会被页面级同名键接管（DefaultLayout 的 `Ctrl+H` 操作历史 vs
   * 论文页的 `Ctrl+H` 替换）。用「进页面注销、出页面重注册」来切换要赌路由 watcher 与
   * 子组件 setup / onBeforeUnmount 的先后顺序 —— 两边都可能撞上重复注册警告。
   * 条件谓词在**按键时**判断，没有时序问题；注册时若条件为假也不参与冲突检测。
   */
  enabled?: () => boolean;
}

const MODIFIER_ALIASES: Record<string, keyof Omit<ParsedCombo, "key">> = {
  ctrl: "ctrl",
  control: "ctrl",
  cmd: "meta",
  command: "meta",
  meta: "meta",
  shift: "shift",
  alt: "alt",
  option: "alt",
};

/**
 * `"Ctrl+Shift+K"` → `{ ctrl: true, shift: true, alt: false, meta: false, key: "k" }`
 *
 * 只认 `+` 分隔。空段（`"Ctrl++"`）会被丢掉的写法太宽松，
 * 这里直接视为非法并返回 `null` —— 注册表里出现一个永远匹配不上的组合键，
 * 表现是「注册了但按了没反应」，比在注册时吵一句难查得多。
 */
export function parseCombo(combo: string): ParsedCombo | null {
  if (typeof combo !== "string" || combo.trim() === "") return null;
  const parts = combo.split("+").map((p) => p.trim());
  if (parts.some((p) => p === "")) return null;

  const parsed: ParsedCombo = {
    ctrl: false,
    shift: false,
    alt: false,
    meta: false,
    key: "",
  };

  for (const part of parts) {
    const modifier = MODIFIER_ALIASES[part.toLowerCase()];
    if (modifier !== undefined) {
      parsed[modifier] = true;
      continue;
    }
    /* 最后一个非 modifier 段才是键。出现两个键段（`"Ctrl+A+B"`）是写错了，
       不猜「用哪个」，直接判非法。 */
    if (parsed.key !== "") return null;
    parsed.key = part.toLowerCase();
  }

  return parsed.key === "" ? null : parsed;
}

/** 判断当前焦点是否在会吞掉按键的控件里。 */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (target === null || !(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  /* `contenteditable` 有三种写法：`""`、`"true"`、`"plaintext-only"`。
     用属性判断而不是 `isContentEditable` —— 后者在 jsdom 里恒为 false，
     测试会因此测不到「正文里按 Ctrl+S」这条最关键的路径。 */
  const editable = target.getAttribute("contenteditable");
  return editable !== null && editable !== "false";
}

function matches(event: KeyboardEvent, combo: ParsedCombo): boolean {
  /* Ctrl 与 Cmd 合并判定：Windows 的 ctrlKey、mac 的 metaKey 都算「主修饰键」。
     两者都不按、或都按（少见但可能）时不匹配。 */
  const primary = event.ctrlKey || event.metaKey;
  if (combo.ctrl && !primary) return false;
  if (!combo.ctrl && primary) return false;
  /* combo.meta 单独注册的情况（`"Meta+K"`）也走同一条 primary 判据，
     否则 mac 上按 Cmd 会同时满足 ctrl 与 meta 两个组合。 */
  if (combo.meta && !primary) return false;
  if (combo.shift !== event.shiftKey) return false;
  if (combo.alt !== event.altKey) return false;

  const key = event.key.toLowerCase();
  /* `Space` 在 event.key 里是 `" "`（一个空格）。不特判的话
     `"Ctrl+Space"` 永远注册不上。 */
  if (combo.key === "space") return key === " " || key === "spacebar";
  return key === combo.key;
}

/**
 * 全局按键的分发目标。放在模块级 —— 见文件头「为什么是模块级单例」。
 *
 * ## 为什么用数组而不是 Map<combo, spec>
 *
 * 同一个组合键可能被允许注册两次（例如命令面板与某个局部组件都想接管 `Escape`）。
 * Map 会静默覆盖前者，而覆盖的顺序取决于组件挂载顺序 —— 那是「有时生效有时不生效」
 * 的经典来源。数组保留全部，按注册顺序**先注册先执行**，命中后停止。
 */
const registry: HotkeySpec[] = [];
let listenerBound = false;

function onKeydown(event: KeyboardEvent): void {
  for (const spec of registry) {
    /* 条件为假的注册项视同不存在：让后面的同 combo 项有机会命中 */
    if (spec.enabled !== undefined && !spec.enabled()) continue;
    const parsed = parseCombo(spec.combo);
    if (parsed === null) continue;
    if (!matches(event, parsed)) continue;

    if (spec.allowInInput !== true && isTypingTarget(event.target)) continue;

    if (spec.preventDefault !== false) event.preventDefault();
    spec.handler(event);
    /* 命中即停：`Ctrl+S` 与 `Ctrl+Shift+S` 是两个不同的注册项，
       精确匹配保证同时最多命中一个；但 `Escape` 可能被两层都注册，
       这时只让最内层（后注册的组件先挂载？不 —— 先注册先执行）处理。 */
    return;
  }
}

function ensureListener(): void {
  if (listenerBound) return;
  document.addEventListener("keydown", onKeydown);
  listenerBound = true;
}

/**
 * 注册一个快捷键，返回注销函数。
 *
 * ```ts
 * const off = registerHotkey({ combo: "Ctrl+S", handler: save, owner: "PaperView" });
 * onBeforeUnmount(off);
 * ```
 */
export function registerHotkey(spec: HotkeySpec): () => void {
  const parsed = parseCombo(spec.combo);
  if (parsed === null) {
    // 注册时就吵，比「按了没反应」好查
    console.warn(`[hotkeys] 组合键写法不合法，已忽略：${JSON.stringify(spec.combo)}`);
    return () => {};
  }

  /* 监听器必须在**这里**绑，不能只在 `useHotkey` 里绑 ——
     直接调 `registerHotkey` 的调用方（`DefaultLayout` 就是）否则会得到一个
     注册成功但永远不触发的键。`ensureListener` 自带幂等判断。 */
  ensureListener();

  /* 当前不生效的项（enabled() 为假）不算冲突：它不是「两条都抢这个键」，而是让位 */
  const disabledNow = spec.enabled !== undefined && !spec.enabled();
  const duplicate = disabledNow
    ? undefined
    : registry.find(
        (item) =>
          (item.enabled === undefined || item.enabled()) &&
          parseCombo(item.combo) !== null &&
          sameCombo(parseCombo(item.combo)!, parsed),
      );
  if (duplicate !== undefined) {
    /* 不阻止注册（后者可能是想覆盖），但要吵一句 ——
       重复注册的典型后果是「一次按键触发两次保存」，两次保存里第二次必撞乐观锁。 */
    console.warn(
      `[hotkeys] 重复注册 ${spec.combo}：已有「${duplicate.owner ?? "未署名"}」，` +
        `新的是「${spec.owner ?? "未署名"}」`,
    );
  }

  registry.push(spec);

  // 注销时按引用删，而不是按 combo —— 同 combo 可能有两条
  return () => {
    const index = registry.indexOf(spec);
    if (index >= 0) registry.splice(index, 1);
  };
}

function sameCombo(a: ParsedCombo, b: ParsedCombo): boolean {
  return (
    a.ctrl === b.ctrl &&
    a.shift === b.shift &&
    a.alt === b.alt &&
    a.meta === b.meta &&
    a.key === b.key
  );
}

/**
 * 在组件里用的版本：挂载时注册、卸载时自动注销。
 *
 * 不自动 `onBeforeUnmount` 的话，组件切走后快捷键还活着 ——
 * 表现是「在别的页面上按 Ctrl+S 存了上一页的稿」。
 */
export function useHotkey(spec: HotkeySpec): void {
  ensureListener();
  const off = registerHotkey(spec);
  onBeforeUnmount(off);
}

/** 已注册的快捷键（只读快照），给「快捷键说明」面板用。 */
export function listHotkeys(): ReadonlyArray<HotkeySpec> {
  return registry.slice();
}

/** 测试用：清空注册表。生产代码不该调用。 */
export function __resetHotkeys(): void {
  registry.length = 0;
  if (listenerBound) {
    document.removeEventListener("keydown", onKeydown);
    listenerBound = false;
  }
}
