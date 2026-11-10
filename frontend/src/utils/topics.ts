/**
 * 多方向生成时的输入清洗（C10）。
 *
 * `el-select` 配 `multiple` + `filterable` + `allow-create` 时，用户连按回车
 * 会造出空项、只有一两个字的项、以及完全重复的项。后端 `GenerateIdeaRequest.topic`
 * 只校验 `min_length=2`，所以清洗必须在前端做 —— 否则重复项会白烧一次大模型调用。
 */

/** 单个方向的最小字数，与后端 `Field(min_length=2)` 对齐。 */
const MIN_TOPIC_LENGTH = 2;

/**
 * 清洗方向列表：去首尾空白 → 去空 → 滤掉过短 → 去重保序。
 *
 * 去重必须保序：用户先输入的方向应当是第一个生成的，生成后也是第一个被打开的。
 * `Set` 在 JS 里保持插入顺序，但显式用 filter + indexOf 更能表达「保序去重」的意图，
 * 且不依赖实现细节。
 */
export function normalizeTopics(input: readonly string[]): string[] {
  const cleaned = input.map((item) => item.trim()).filter((item) => item.length >= MIN_TOPIC_LENGTH);
  return cleaned.filter((item, index) => cleaned.indexOf(item) === index);
}
