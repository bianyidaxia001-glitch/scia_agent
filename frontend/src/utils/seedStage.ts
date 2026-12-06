/**
 * 起步线：把「新账号进 11 个菜单全是空态」串成一条线。
 *
 * ## 为什么不是引导蒙层
 *
 * 蒙层是「先看说明书再用产品」——用户点掉就忘，第二次进来还是空。
 * 这里做的是「第一条真实内容」：提示本身由真实计数驱动，
 * 导入第一篇 PDF 之后，同一句话自动从「先导入」变成「已有 1 篇，去看看」。
 *
 * ## 为什么只有两步
 *
 * 一旦账号产出过 IDR，「新账号不知道从哪开始」这个问题就消失了。
 * 再往下推（论文、投稿）性质就变了 —— 从「带你起步」变成「催你进度」，
 * 那正是方案里明确不做的：位置指示器已经回答「走到哪」，不该再施压。
 *
 * 纯函数，不碰网络与存储，便于单测把每个分支都钉住。
 */

/** 起步判断需要的两个计数。null = 还没取到（**不猜**，宁可不提示） */
export interface SeedCounts {
  /** 我自己导入的文献数（不是可见范围内的总数） */
  mineDocs: number | null;
  /** 我自己的 IDR 数 */
  mineIdeas: number | null;
}

export type SeedStageKey = "import" | "read";

export interface SeedStage {
  key: SeedStageKey;
  /** 序号，界面上显示「第 N 步」 */
  step: number;
  /** 一句话说清下一步做什么 */
  text: string;
  /** 为什么是它 —— 与「今天三件事」一致：给动作必须给理由 */
  why: string;
  /** 点一下去哪 */
  to: string;
}

/**
 * 由计数推出当前起步阶段；返回 null 表示「不需要提示」。
 *
 * null 有三种来源，含义不同但处理一致：
 * 1. 计数还没到（`null`）——不能拿未知当零，否则新账号会先闪一下错误提示；
 * 2. 已经有 IDR ——起步完成；
 * 3. 非学生角色调用（由调用方判断，不传进来即可）。
 */
export function resolveSeedStage(counts: SeedCounts): SeedStage | null {
  const { mineDocs, mineIdeas } = counts;

  // 未知不当零：数据没到就不提示，避免「先 import 再 read」闪两下
  if (mineDocs === null || mineIdeas === null) {
    return null;
  }

  if (mineDocs <= 0) {
    return {
      key: "import",
      step: 1,
      text: "从第一篇文献开始",
      why: "选题、研究方案、综述都要有文献垫底，导入后这些页面才会长出内容",
      to: "/library",
    };
  }

  if (mineIdeas <= 0) {
    // 必须说「已导入」而不是「已有」：文献库列表按可见范围算是 85 篇
    // （含团队共享），而这里只数自己导入的 1 篇 —— 同一屏出现两个数字，
    // 不写清口径就变成自相矛盾。
    return {
      key: "read",
      step: 2,
      text: `已导入 ${mineDocs} 篇文献，去读第一篇`,
      // 顺手把口径说清：同一屏上文献库列表会写「共 85 条」（可见范围，含团队共享），
      // 不说清就会被问「到底几篇」
      why: "读完才有摘录和批注；这个数只算你自己导入的，不含团队共享",
      to: "/reader",
    };
  }

  return null;
}

/** 收起状态按阶段记：这个阶段收起了，下个阶段还要再出现一次。 */
export const SEED_DISMISS_KEY = "scia_seed_dismissed_stage";
