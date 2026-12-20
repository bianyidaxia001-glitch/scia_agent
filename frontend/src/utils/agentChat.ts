/**
 * 多智能体「讨论」页的纯逻辑（I3-3，2026-12-20）。
 *
 * ## 为什么抽出来
 *
 * 这一页改成对话式之后，有四件「错了不报错、只是不好用」的事：
 *
 * 1. **能不能发**：按钮禁用、Ctrl+Enter、示例 chip 三处共用一套校验 ——
 *    各写一份必然出现「按钮灰着但回车能发」「chip 点了没反应也不说为什么」。
 * 2. **耗时怎么显示**：历史列表每行、步骤行、运行概览都要「多少秒」。
 *    128849 ms 直接摆出来没人能一眼读出是 2 分 9 秒。
 * 3. **历史行上写谁**：列表里的 `agent` 链式协作时存的是**第一步**的 key
 *    （见后端 orchestrator），只凭它会把「检索 → 问答」写成「检索 Agent」——
 *    所以用 `steps_count` 区分「协作链 · N 步」。
 * 4. **跑完了没有、跑到哪了**：右下角浮窗的 Job 字段翻译成一句话（`jobProgressText`），
 *    以及从任务标题里还原「你问的那一句」（切走再回来时气泡还认得）。
 */

export type DiscussionMode = "auto" | "single" | "chain";

/** 发起一次讨论需要的东西（页面表单的真子集）。 */
export interface DiscussionDraft {
  task: string;
  mode: DiscussionMode;
  selectedAgent: string;
  chain: string[];
}

/**
 * 能不能发：不能就返回一句给人看的原因，能就返回 `null`。
 *
 * 三条文案与旧页面的 ElMessage.warning 保持一致（用户见过的说法不换）。
 * 任务至少 2 个字符：单字在中文里太泛（「看」），发出去主控也没法判断交给谁。
 */
export function validateDiscussion(draft: DiscussionDraft): string | null {
  if (draft.task.trim().length < 2) {
    return "请先填写任务描述";
  }
  if (draft.mode === "single" && draft.selectedAgent === "") {
    return "请选择要调用的 Agent";
  }
  if (draft.mode === "chain" && draft.chain.length === 0) {
    return "请至少选择一个 Agent 组成协作链";
  }
  return null;
}

/** 发送按钮 / chip 的禁用判据：校验通过且当前没有任务在跑。 */
export function canStartDiscussion(draft: DiscussionDraft, busy: boolean): boolean {
  return !busy && validateDiscussion(draft) === null;
}

/**
 * 耗时的人话写法。
 *
 * - < 1 秒：`850 ms`（步骤很快时毫秒更有信息量）；
 * - < 1 分钟：`7.6 s`（一位小数）；
 * - 否则：`2 分 9 秒`（先四舍五入到整秒再拆，避免出现「1 分 60 秒」）。
 */
export function formatDuration(ms: number | null | undefined): string {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const totalSeconds = Math.round(ms / 1000);
  if (totalSeconds < 60) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.floor(totalSeconds / 60)} 分 ${totalSeconds % 60} 秒`;
}

/** 运行是否成功（列表 / 详情共用一个判据；其余一律按失败显示）。 */
export function isRunOk(status: string | null | undefined): boolean {
  return status === "succeeded";
}

/**
 * 历史行里「谁干的」。
 *
 * `steps_count > 1` → 「协作链 · N 步」（列表里的 agent 只是第一步，写它的名字是误导）；
 * 否则写 Agent 名；`steps_count` 缺省（旧数据）时也写 Agent 名，不猜。
 */
export function runWho(
  row: { agent: string; steps_count?: number | null },
  nameOf: (key: string) => string,
): string {
  const steps = row.steps_count ?? 0;
  if (steps > 1) return `协作链 · ${steps} 步`;
  return nameOf(row.agent);
}

/** 任务浮窗（Job）里和「讨论」有关的那几个字段。 */
export interface JobLike {
  kind?: string | null;
  status?: string | null;
  stage?: string | null;
  title?: string | null;
}

/**
 * 正在跑的协作任务 → 一行进度文字；不是「进行中的多智能体任务」一律返回空串。
 *
 * 后端 `on_progress` 给的 stage 本身就是「正在执行：综述 Agent（2/3）」这种带步数的句子，
 * 所以这里**只透传、不自己拼步数**，免得出现「2/3 · 2/3 步」。
 */
export function jobProgressText(job: JobLike | null | undefined): string {
  if (!job || job.kind !== "agent_chain") return "";
  if (job.status !== "queued" && job.status !== "running") return "";
  const stage = (job.stage ?? "").trim();
  return stage === "" ? "正在协作…" : stage;
}

/** 后端 `POST /agents/run` 的 job 标题前缀（`agents.py`: `f"多智能体协作：{task}"`）。 */
const JOB_TITLE_PREFIX = "多智能体协作：";

/**
 * 从 Job 标题里还原用户那一句任务。
 *
 * 用途：任务在跑时切到别的页签再切回来，`pendingTask` 丢了，
 * 「你问」的气泡靠 job 标题撑住（否则回来只剩一个转圈）。
 * 标题被后端截到 256 字，还原出来的可能是半句 —— 够用（气泡本来就是预览）。
 */
export function taskFromJobTitle(title: string | null | undefined): string {
  const raw = (title ?? "").trim();
  if (raw.startsWith(JOB_TITLE_PREFIX)) {
    return raw.slice(JOB_TITLE_PREFIX.length).trim();
  }
  return raw;
}
