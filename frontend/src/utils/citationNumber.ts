/**
 * 引用编号的连续性判定（B4-12）。
 *
 * ## 这个文件解决什么问题
 *
 * 引用池里的顺序与正文里的引用顺序是**两套东西**：
 *
 * - 池顺序 = 用户加文献的顺序（想到哪篇加哪篇）；
 * - 正文顺序 = 作者实际引用的顺序（写到哪引到哪）。
 *
 * 学术规范要求正文里的编号是 **1、2、3… 按首现顺序连续递增**，参考文献表跟着同一个顺序。
 * 所以「池里第 2 篇被正文第一个引用」时，它应该显示成 `[1]`，而不是 `[2]`。
 *
 * 后端 `renumber_citations` 做的就是这件事，但它是**手动触发**的（点「重排编号」）。
 * B4-12 要在两个时机自动判断「现在需不需要重排」：
 *
 * 1. 插入引用之后（新标记可能插在了别处前面）；
 * 2. 保存之后（用户可能删掉了一段带 `[3]` 的字）。
 *
 * 判断逻辑放这里、做成纯函数，因为它是**全功能里最容易错又最难在浏览器里看出来**的部分：
 * 判错了不会报错，只是编号静静地不连续，而验收的人要逐条数过去才能发现。
 *
 * ## 后端规则的完整定义（必须同口径）
 *
 * `services/paper.py::renumber_citations` 的六条：
 * 1. 遍历顺序 = `order_index` 升序的非 references 章节；
 * 2. 章内按字符偏移升序；
 * 3. 第一个出现的旧编号 → 新号 1，第二个不同的 → 2，以此类推；
 * 4. 同一旧编号重复出现不占新号；
 * 5. 池里有、正文没引过 → 不分配新号（`orphans`）；
 * 6. 正文引用了、池里没有 → 原样保留，不出现在映射里（`warnings`）。
 *
 * 这里的 `collectMarkOrder` 只复刻第 1–4 条（第 5、6 条是后端的分类输出，不是判定所需）。
 */

/** 引用标记：与后端 `paper.py` 的 `CITATION_MARK_RE` 逐字一致（`\[(\d+)\]`）。 */
const MARK_RE = /\[(\d+)\]/g;

export interface MarkOrder {
  /**
   * 正文中标记的**首次出现顺序**（旧编号）。
   *
   * `[2][1][2][3]` → `[2, 1, 3]`。重复出现不占位，这是后端第 4 条规则。
   */
  order: number[];
  /**
   * 出现过但超出池大小的编号（旧编号 > 池大小，或 < 1）。
   *
   * 有 dangling 时**绝不自动重排**：编号体系已经不可信（可能是手打的 `[99]`、
   * 或是删文献后留下的残标），强行重排会把残留标记也编进序列，越修越乱。
   * 后端在这种情况下也是冻结池顺序的（`renumber_citations` 第 3 步）。
   */
  dangling: number[];
}

/**
 * 按章节顺序收集标记的首现序列。
 *
 * `contents` 必须**已按 `order_index` 升序排列且不含参考文献章** ——
 * 排序与过滤交给调用方，因为「当前章要用编辑器里的未保存内容替换」这件事
 * 只有调用方知道（靠 `id` 对位，纯函数不该猜）。
 */
export function collectMarkOrder(contents: string[], poolSize: number): MarkOrder {
  const order: number[] = [];
  const seen = new Set<number>();
  const danglingSeen = new Set<number>();

  for (const content of contents) {
    // 每次新建正则的 `lastIndex`：`MARK_RE` 带 `g` 标志，复用实例会记住上次位置，
    // 第二次调用从中间开始扫 —— 表现为「只统计到后半段」（这个错很隐蔽）
    const re = new RegExp(MARK_RE.source, "g");
    let match: RegExpExecArray | null;
    while ((match = re.exec(String(content ?? ""))) !== null) {
      const value = Number(match[1]);
      if (value < 1 || value > poolSize) {
        if (!danglingSeen.has(value)) {
          danglingSeen.add(value);
        }
        continue;
      }
      if (!seen.has(value)) {
        seen.add(value);
        order.push(value);
      }
    }
  }

  return { order, dangling: [...danglingSeen] };
}

/**
 * 现在需不需要重排。
 *
 * ## 判据是「首现序列是否等于 1..N」，不是「集合是否连续」
 *
 * 集合判据会漏掉顺序问题：正文写成 `[2][1][3]` 时集合是 `{1,2,3}` 看起来没问题，
 * 但首现顺序是 `2,1,3` —— 读者看到的第一个引用是「文献 2」，违反「按出现顺序编号」。
 *
 * ## 为什么 dangling 时返回 false 而不是 true
 *
 * 见 `MarkOrder.dangling` 的注释：这时候重排只会把残留标记也编进序列。
 * 正确的处置是让用户先修标记（界面上给 warning）。
 */
export function needsRenumber(state: MarkOrder): boolean {
  if (state.dangling.length > 0) return false;
  if (state.order.length === 0) return false;
  return state.order.some((old, index) => old !== index + 1);
}

/**
 * 把编号集合整理成人话（给提示条用）。
 *
 * 例：`order=[2,1,3]` → `「2 → 1、1 → 2」`，只列真的会变的那些。
 * 返回空串表示一条都不用改。
 */
export function describeRenumber(state: MarkOrder): string {
  const moves = state.order
    .map((old, index) => ({ old, next: index + 1 }))
    .filter((item) => item.old !== item.next);
  if (moves.length === 0) return "";
  return moves.map((item) => `${item.old} → ${item.next}`).join("、");
}
