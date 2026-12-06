/**
 * 标签编辑的纯逻辑（B3-3）。
 *
 * ## 为什么不用 `el-select` 的 `allow-create`
 *
 * 它能显示「输入后回车创建」的提示，但**回车不生效** —— 实测（headless CDP 与
 * 合成事件都试过）：`el-select` 的 Enter 走 `selectOption()`，而它依赖
 * `states.hoveringIndex`，这个值由 `checkDefaultFirstOption()` 在查询变化后
 * 设置；当**一个静态选项都没有**（纯 allow-create）且查询从空变非空时，
 * 它不会被正确设置，于是回车什么都不做，只有「↓ 再回车」或鼠标点候选才行。
 *
 * 这个系统里四个标签输入框全是「没有静态选项 + allow-create」，
 * 也就是说提示语「输入后回车创建」在**这四个地方都不成立**。
 * 与其依赖组件内部时序，不如自己实现：逻辑全在这里，可以单测。
 */

/** 与后端 `metadata/dedup.py` 的 `MAX_TAG_LENGTH` / `MAX_TAGS` 保持一致。 */
export const MAX_TAG_LENGTH = 32;
export const MAX_TAGS = 20;

/** 分隔符：中英文逗号、分号、顿号。用户从 PDF / Excel 里粘过来时分隔符不固定。 */
const SEPARATORS = /[,，;；、]/;

/** 归一化单个标签：去首尾空白、压内部连续空白、截断到上限。 */
export function normalizeTag(raw: string): string {
  return raw.replace(/\s+/g, " ").trim().slice(0, MAX_TAG_LENGTH);
}

export type AddTagResult =
  | { ok: true; tags: string[] }
  | { ok: false; reason: "empty" | "duplicate" | "full"; tags: string[] };

/**
 * 往列表里加一个（或一串用分隔符隔开的）标签。
 *
 * ## 为什么去重不区分大小写
 *
 * `Python` 与 `python` 是同一个标签。后端 `normalize_tags` 也按小写去重，
 * 前端若按原样比，会出现「界面有 2 个、库里只有 1 个」的静默不一致。
 * 但**保留用户输入的大小写**（显示成他打的样子）。
 */
export function addTags(current: string[], raw: string): AddTagResult {
  const tags = [...current];
  const parts = raw
    .split(SEPARATORS)
    .map(normalizeTag)
    .filter((item) => item !== "");

  if (parts.length === 0) {
    return { ok: false, reason: "empty", tags };
  }

  for (const part of parts) {
    if (tags.some((tag) => tag.toLowerCase() === part.toLowerCase())) {
      // 单个重复不算失败：用户一次粘 5 个、其中 1 个已存在是常见情形。
      // 只有在**一个都没加进去**时才让调用方提示「已存在」。
      continue;
    }
    if (tags.length >= MAX_TAGS) {
      return { ok: false, reason: "full", tags };
    }
    tags.push(part);
  }

  if (tags.length === current.length) {
    return { ok: false, reason: "duplicate", tags };
  }
  return { ok: true, tags };
}

/** 删掉一个标签（按值，不是按下标 —— 下标在列表重排后会指错）。 */
export function removeTag(current: string[], tag: string): string[] {
  return current.filter((item) => item !== tag);
}
