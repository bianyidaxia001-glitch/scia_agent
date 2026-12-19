/**
 * 正文查找的纯逻辑（M1-6，2026-12-19）。
 *
 * ## 为什么单独抽出来
 *
 * 「第 N / 共 M 条」与「当前条高亮」要对得上，有三种错法都**不报错**：
 *
 * 1. **每条只数一次**（用 `indexOf` 只找首个）→ 共 M 条永远偏小，
 *    用户以为只出现两次，实际五次；
 * 2. **跨段编号断了** → 第 3 段的第一处不是「第 3 条」而是「第 1 条」，
 *    「下一处」从第 1 段跳到第 2 段时序号倒退；
 * 3. **大小写敏感** → 搜 `the` 找不到 `The`（学术正文里句首大写遍地都是）。
 *
 * 所以用「每段各有多少个匹配」+「这一段从第几号开始」两个数：
 * `splitByQuery` 按段内匹配切分并带全局编号，编号与 `findMatches` 的口径一致。
 */

/** 一段文本按查询词切出来的片段。 */
export interface FindPart {
  text: string;
  hit: boolean;
  /** 命中片段的全局编号（1 起）；非命中为 null */
  no: number | null;
}

/** 规范化查询词：去首尾空白；空串 = 不查。 */
export function normalizeFindQuery(query: string): string {
  return query.trim();
}

/**
 * 统计每一段里出现几次（不重叠、忽略大小写）。
 *
 * 返回 `bySegment[i]` = 第 i 段的命中数（与传入顺序一一对应）。
 */
export function countPerSegment(texts: string[], query: string): number[] {
  const q = normalizeFindQuery(query).toLowerCase();
  if (q === "") return texts.map(() => 0);
  return texts.map((text) => {
    const lower = text.toLowerCase();
    let count = 0;
    let from = 0;
    for (;;) {
      const at = lower.indexOf(q, from);
      if (at < 0) break;
      count += 1;
      from = at + q.length;
    }
    return count;
  });
}

/** 总命中数。 */
export function totalMatches(perSegment: number[]): number {
  return perSegment.reduce((sum, n) => sum + n, 0);
}

/**
 * 第 `segmentIndex` 段的第一个命中是全局第几号（1 起）。
 * 该段没有命中时返回 `null`（调用方不应在这段要编号）。
 */
export function firstHitNo(perSegment: number[], segmentIndex: number): number | null {
  if ((perSegment[segmentIndex] ?? 0) === 0) return null;
  let before = 0;
  for (let i = 0; i < segmentIndex; i += 1) before += perSegment[i] ?? 0;
  return before + 1;
}

/**
 * 把一段文本按查询词切成「命中 / 非命中」交替的片段。
 *
 * @param startNo 这一段第一个命中的全局编号（`firstHitNo` 的结果）
 */
export function splitByQuery(text: string, query: string, startNo: number): FindPart[] {
  const q = normalizeFindQuery(query);
  if (q === "") return [{ text, hit: false, no: null }];
  const lowerText = text.toLowerCase();
  const lowerQ = q.toLowerCase();
  const parts: FindPart[] = [];
  let from = 0;
  let no = startNo;
  for (;;) {
    const at = lowerText.indexOf(lowerQ, from);
    if (at < 0) break;
    if (at > from) parts.push({ text: text.slice(from, at), hit: false, no: null });
    parts.push({ text: text.slice(at, at + q.length), hit: true, no });
    no += 1;
    from = at + q.length;
  }
  if (from < text.length) parts.push({ text: text.slice(from), hit: false, no: null });
  if (parts.length === 0) parts.push({ text, hit: false, no: null });
  return parts;
}

/** 第 `hitNo` 个命中落在第几段（1 起编号 → 段下标）；找不到返回 -1。 */
export function segmentOfHit(perSegment: number[], hitNo: number): number {
  if (hitNo < 1) return -1;
  let seen = 0;
  for (let i = 0; i < perSegment.length; i += 1) {
    seen += perSegment[i] ?? 0;
    if (hitNo <= seen) return i;
  }
  return -1;
}
