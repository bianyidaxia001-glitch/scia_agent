/**
 * 论文页的跨页传参（B4-25 第 4 条链路：实验 → 论文结果章）。
 *
 * ## 为什么解析逻辑要抽出来
 *
 * 这段把 URL query 翻译成「打开哪一章 + 生成提示写什么」。两个翻译规则都有
 * **静默出错**的形态，且都不报错：
 *
 * 1. 章匹配不上时若回落成第一章，用户以为「切到了结果章」，实际在改引言；
 * 2. 提示拼接漏掉指标时，模型只会写一段空泛的「实验结果表明……」。

 * 所以规则写成纯函数，用例在 `tests/paper-query.spec.ts`。
 */

import type { PaperSection } from "@/types/research";

/**
 * 由实验记录带来的两个字段拼成「单章生成提示」。
 *
 * ## 为什么要把这句话说出来
 *
 * 模型拿到的只是 `instruction` 一段文本，它不知道这些数字从哪来。明写
 * 「取材于实验记录《…》」有两个作用：① 让它把这些数值当**已知条件**
 * 而非需要“研究发现”的东西；② 用户在界面上能看懂这段提示在说什么，
 * 不满意就整条删掉。
 *
 * ## 只有标题时也要有提示
 *
 * 只带标题（记录没填指标）时仍然告诉模型「这一章要围绕这条实验写」——
 * 比什么都不带更聚焦。所以两种输入都不为空才返回空串。
 */
export function buildSectionInstruction(from: string, metrics: string): string {
  const title = from.trim();
  const values = metrics.trim();
  if (title === "" && values === "") return "";

  const parts: string[] = [];
  if (title !== "") parts.push(`取材于实验记录《${title}》`);
  if (values !== "") parts.push(`已有的对比结果：${values}`);
  // 这句是给模型的行动指令，不是给用户看的说明（用户看前半句就够）
  parts.push("请在正文中引用这些数据，不要编造未给出的数值");
  return parts.join("。");
}

/**
 * 按 `section_kind` 找章节。
 *
 * ## 为什么找不到时返回 `null` 而不是第一章
 *
 * 「切到了某一章」是一个会被后续动作依赖的状态：用户接下来点「生成这一章」。
 * 若静默回落到第一章，等于在他以为是结果章的位置写了引言，
 * 而界面上的标题会换成「1. 引言」—— 那一瞬间的差异很容易被漏看。
 * 返回 `null` 让调用方可以明说「这个草稿里没有结果章」。
 *
 * ## 为什么不用 `title` 匹配
 *
 * 章节标题可改（用户能把「3. 结果」改成「3. 实验结果与分析」），
 * 而 `section_kind` 是后端固定的枚举。按标题匹配会在用户改过标题后失效。
 */
export function pickSectionByKind(
  sections: readonly PaperSection[],
  kind: string,
): PaperSection | null {
  const wanted = kind.trim();
  if (wanted === "") return null;
  return sections.find((section) => section.section_kind === wanted) ?? null;
}
