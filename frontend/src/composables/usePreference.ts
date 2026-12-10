/**
 * UI 偏好（G1）。
 *
 * ## 为什么不能直接用 localStorage
 *
 * 全站在此之前有 11 处 `localStorage.getItem/setItem`，各写各的 key：
 * `scia_skin` / `scia_first_run` / `scia_extra_menu` / `paper_split_width`…
 * 三件事没人管：
 *
 * 1. **key 是什么格式**没人定，`scia_skin` 与 `scia_first_run` 混着下划线与驼峰；
 * 2. **值的类型**靠调用方自己记得转换（`String(width)` → `Number(...)`），
 *    一处忘了就是 `"360"` 与 `360` 混用；
 * 3. **改了数据结构之后老值还在**。比如把「宽度数字」改成「宽度 + 是否收起」的
 *    对象，老用户的 `"360"` 会让新代码读到 `{}.width === undefined` ——
 *    表现为「这个功能对老用户失效，对新用户正常」，最难复现的一类 bug。
 *
 * 这个模块解决的就是第 3 点：**每条偏好带 schema 版本号**，版本不匹配就丢弃
 * 老值、回落到默认值。老用户的偏好被重置一次（可接受），但不会读到半个旧结构。
 *
 * ## 为什么不用后端的 `preferences` 表
 *
 * 那张表是**选题偏好**（`dimension` / `weight` / `positive_count`），
 * 语义是「这个课题组关心什么方向」，参与推荐排序。往里塞 UI 偏好会让
 * 一个 `SELECT * FROM preferences` 同时返回两种东西，后续两边都不敢改。
 *
 * ## 命名空间
 *
 * 所有 key 都以 `scia.pref.` 开头。带点而不是下划线，是为了能被一眼识别：
 * `scia_access_token` 是凭据（不能随便清）、`scia.pref.` 开头的是可丢弃的显示偏好。
 * 用户清缓存时前者会让他重新登录，后者只是回到默认布局 —— 两者代价不同，
 * 命名上就该分开。
 */

import { ref, watch, type Ref } from "vue";

/** 所有偏好 key 的前缀。带点，与 `scia_access_token` 这类凭据区分开。 */
export const PREF_PREFIX = "scia.pref.";

/**
 * 存进 localStorage 的外壳。
 *
 * 包一层而不是直接存值，是为了把**版本号**和值放在一起 ——
 * 分开存两个 key 会出现「版本写了、值没写」的中间态（两次 setItem 之间刷新）。
 */
interface StoredEnvelope {
  /** schema 版本。调用方改了数据结构就 +1，旧值会被丢弃。 */
  v: number;
  value: unknown;
}

export interface PreferenceSpec<T> {
  /**
   * 偏好的名字，**不带前缀**。最终 key 是 `scia.pref.<key>`。
   *
   * 用扁平名（`library.columns`）而不是嵌套对象：localStorage 本身是扁平的，
   * 嵌套只会多一层序列化，还得处理「只改一个字段」的合并逻辑。
   */
  key: string;
  /** 读不到 / 版本不符 / 解析失败时用它。 */
  defaultValue: T;
  /**
   * schema 版本，默认 1。
   *
   * **改了 `defaultValue` 的形状就必须 +1**。忘记加的表现是：
   * 老用户读到旧结构 → 各处 `?.` 兜底 → 界面缺一块，但不报错。
   */
  version?: number;
  /**
   * 额外的合法性校验。返回 false 时丢弃该值、回落默认。
   *
   * 版本号只能发现「结构变了」，发现不了「结构对但值不合理」——
   * 比如把宽度存成 `0` 或 `99999`（拖拽时算出了 NaN），
   * 那种值读回来会让面板宽成一条线或者吃掉整个屏幕。
   */
  validate?: (value: unknown) => boolean;
}

function storageKey(key: string): string {
  return `${PREF_PREFIX}${key}`;
}

/**
 * 读一条偏好。**不做响应式**，供 `usePreference` 内部与一次性读取使用。
 *
 * 所有失败路径都返回 `defaultValue` 而不是抛错：偏好读不出来是「回到默认」，
 * 不是「页面打不开」。这个判断很重要 —— 用 try/catch 包住整个应用初始化
 * 只为了一个列宽，代价远超收益。
 */
export function readPreference<T>(spec: PreferenceSpec<T>): T {
  const version = spec.version ?? 1;
  let raw: string | null = null;
  try {
    raw = localStorage.getItem(storageKey(spec.key));
  } catch {
    // 隐私模式 / 存储被禁用：getItem 会抛 SecurityError
    return spec.defaultValue;
  }
  if (raw === null) return spec.defaultValue;

  let envelope: StoredEnvelope;
  try {
    envelope = JSON.parse(raw) as StoredEnvelope;
  } catch {
    // 手动改坏了、或者被别的版本写成了非 JSON
    clearPreference(spec.key);
    return spec.defaultValue;
  }

  /* 不是我们写的信封（老版本直接存了裸值）→ 丢弃。
     判据用 `typeof === "object"` + 有 `v`，而不是「能取到 value」：
     一个裸对象 `{a:1}` 也能通过后者。 */
  if (
    envelope === null ||
    typeof envelope !== "object" ||
    typeof envelope.v !== "number"
  ) {
    clearPreference(spec.key);
    return spec.defaultValue;
  }

  if (envelope.v !== version) {
    clearPreference(spec.key);
    return spec.defaultValue;
  }

  if (spec.validate !== undefined && !spec.validate(envelope.value)) {
    clearPreference(spec.key);
    return spec.defaultValue;
  }

  return envelope.value as T;
}

/** 写一条偏好。存储不可用时静默失败（下次进页面回到默认，不影响使用）。 */
export function writePreference<T>(spec: PreferenceSpec<T>, value: T): void {
  const envelope: StoredEnvelope = { v: spec.version ?? 1, value };
  try {
    localStorage.setItem(storageKey(spec.key), JSON.stringify(envelope));
  } catch {
    /* 配额满 / 隐私模式。偏好写不进去只是「下次回到默认」，不提示用户 ——
       为了一个列宽弹一条错误消息，干扰大于收益。 */
  }
}

export function clearPreference(key: string): void {
  try {
    localStorage.removeItem(storageKey(key));
  } catch {
    /* 同上 */
  }
}

/**
 * 响应式偏好。返回的 ref 改动后自动落盘。
 *
 * ```ts
 * const width = usePreference({ key: "library.detailWidth", defaultValue: 360 });
 * ```
 *
 * **写入是同步的**（每次改动都写一次 localStorage）。列宽这类值在拖拽时
 * 会连续变化，按理该防抖；但 `localStorage.setItem` 只有几十微秒，
 * 而防抖会引入「拖完立刻关页面，宽度没存上」的窗口。这里选简单可靠。
 */
export function usePreference<T>(spec: PreferenceSpec<T>): Ref<T> {
  const state = ref(readPreference(spec)) as Ref<T>;
  watch(
    state,
    (value) => {
      writePreference(spec, value);
    },
    { deep: true },
  );
  return state;
}
