/**
 * 知识图谱的两个布局/标签参数（N1-3 / N1-6，2026-12-16）。
 *
 * 都是**根据数据规模算出来的**，不是拍脑袋的数字 —— 放这里是为了让数字有名字、
 * 能被单测钉住，改的时候知道自己在改什么。
 */

/** 默认出标签的节点数。 */
export const LABEL_TOP_N = 15;

/**
 * 力导向的斥力（`series.force.repulsion`）按节点数自适应。
 *
 * ## 为什么不能写死
 *
 * ECharts 的 view 坐标系把力导向的**初始**随机布局当 dataRect，之后节点往哪跑
 * 都不再缩放 —— 最终坐标就是像素。所以同样的 repulsion 在 64 节点时铺出来正好
 * ≈ 画布，在 120 节点时铺出来是 **4612×4466 px**（画布 716×516），
 * 画布上只剩边角几个点。
 *
 * 平衡半径 R ∝ (repulsion·n / gravity)^(1/3) → 要让 R 与 n 无关就得 repulsion ∝ 1/n。
 * 取 `18000 / n`（用与 ECharts forceHelper 同公式的模拟验证）：
 *   n=120 → 505×507    n=80 → 495×501    n=40 → 467×488    n=20 → 412×443
 * 都落进 716×516，且不小于 400（不缩成中心一坨）。
 * 夹在 80~1500：太小会挤成一团（节点 14px~34px），太大对少量节点也铺得过头。
 */
export function repulsionFor(nodeCount: number): number {
  const n = Math.max(1, nodeCount);
  return Math.max(80, Math.min(1500, Math.round(18000 / n)));
}

/** 出标签的节点 id 集合：度排名前 `top` 个（并列按 id 定序，保证确定性）。 */
export function labelTopIds(
  nodes: ReadonlyArray<{ id: string; degree: number }>,
  top: number = LABEL_TOP_N,
): Set<string> {
  return new Set(
    [...nodes]
      .sort((a, b) => b.degree - a.degree || a.id.localeCompare(b.id))
      .slice(0, top)
      .map((node) => node.id),
  );
}
