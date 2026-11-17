/**
 * 导师意见的「锚定」与「处理备忘」—— 本地存储。
 *
 * ## 现状盘点（先看清楚缺什么）
 *
 * 后端 `MentorFeedback` 已经有了：
 * - `status`：pending / done（就是"待改 / 已改"）
 * - `student_reply`：学生回给导师的话（就是"回执"）
 * - `done_at` / `read_at`
 *
 * 所以「处理 → 回执」这两步**早就存在**，缺的只有一环：
 *
 * > 这条意见**针对哪里**。
 *
 * 没这一环，学生改完只能说"我都改了"，说不出"第 3 条我改在摘要，
 * 加了样本区间的说明"。而后者才是回执真正有用的部分。
 *
 * ## 为什么先存本地
 *
 * 锚定是学生自己的理解（"我理解这条是针对摘要的"），不是导师下的指令。
 * 它跟着学生的稿子走，跟着学生的浏览器走，不需要进导师可见的数据模型。
 * 等这条链路被验证有用，再考虑上表。
 */

/** 一条意见的锚定信息。 */
export interface FeedbackAnchor {
  /** 章节 id（论文草稿的 section id） */
  sectionId: string;
  /** 章节标题快照。章节被删或改名后，这里仍要能显示当时指的是哪章 */
  sectionTitle: string;
  /** 我打算怎么改 / 怎么改的。一句话。 */
  plan: string;
}

const STORAGE_KEY = "scia_feedback_anchors_v1";

/** 备忘字数上限。一句到两句，不是小作文。 */
export const MAX_PLAN = 200;

type Store = Record<string, FeedbackAnchor>;

function readStore(): Store {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw === null || raw === "") {
      return {};
    }
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      return {};
    }
    return parsed as Store;
  } catch {
    return {};
  }
}

/** 读某条意见的锚定。没有记录返回 null（不是空对象 —— 空对象会让"未锚定"和"锚了空"混淆）。 */
export function loadAnchor(feedbackId: string): FeedbackAnchor | null {
  const hit = readStore()[feedbackId];
  if (hit === undefined || hit === null || typeof hit !== "object") {
    return null;
  }
  // 先转 unknown 再转 Record：直接转会被 TS 挡（FeedbackAnchor 没有索引签名），
  // 而这里恰恰是"不信任存储里的形状"，必须绕开类型检查逐字段校验
  const a = hit as unknown as Record<string, unknown>;
  if (typeof a.sectionId !== "string" || a.sectionId === "") {
    return null;
  }
  return {
    sectionId: a.sectionId,
    sectionTitle: typeof a.sectionTitle === "string" ? a.sectionTitle : "",
    plan: typeof a.plan === "string" ? a.plan : "",
  };
}

/**
 * 存锚定。传 null 表示解除锚定。
 *
 * 解除时把整条删掉 —— 否则会攒空壳。
 */
export function saveAnchor(feedbackId: string, anchor: FeedbackAnchor | null): boolean {
  const store = readStore();

  if (anchor === null || anchor.sectionId === "") {
    delete store[feedbackId];
  } else {
    store[feedbackId] = {
      sectionId: anchor.sectionId,
      sectionTitle: anchor.sectionTitle,
      plan: (anchor.plan ?? "").trim().slice(0, MAX_PLAN),
    };
  }

  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(store));
    return true;
  } catch {
    return false;
  }
}

/** 已锚定的意见条数 —— 给"3 条意见已归位"这种提示用。 */
export function countAnchored(): number {
  return Object.keys(readStore()).length;
}

/** 清空全部锚定。 */
export function clearAnchors(): boolean {
  try {
    window.localStorage.removeItem(STORAGE_KEY);
    return true;
  } catch {
    return false;
  }
}
