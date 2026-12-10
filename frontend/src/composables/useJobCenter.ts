/**
 * 任务中心（B2-8，2026-12-04）。
 *
 * ## 为什么是模块级单例而不是 Pinia store
 *
 * 它只有一个值（当前在盯的任务）和四个动作（start / cancel / dismiss / 订阅完成）。
 * 为这点状态引入一个 store 文件，收益是「能被 devtools 看到」，
 * 成本是多一层需要维护的样板。等真的需要多任务并行时再升 Pinia。
 *
 * **必须模块级**：浮窗挂在 layout 里，用户在综述页发起任务、切到文献库，
 * 综述页组件已卸载，但轮询不能停 —— 状态活在模块作用域，与组件生命周期无关。
 *
 * ## 为什么只支持「同时一个任务」
 *
 * 演示环境是 5 个人共用一台机器。允许并发多个生成任务只会让大模型调用互相排队，
 * 用户看到的是「两个都在 20%」。一次一个，做完再做下一个，进度才可解释。
 * 真需要并发时把 `state.job` 换成数组即可，`watchJob` 已经是独立实例。
 *
 * ## 完成后的回调怎么给
 *
 * 发起任务的页面（综述页）关心「完成后要不要刷新列表」，但它在任务跑完时
 * 可能已经卸载了。所以回调存在模块里，页面卸载时**不清**（清了就丢结果通知），
 * 由 `dismiss()` 统一清掉。
 */

import { reactive } from "vue";

import { apiStartScriptAsync } from "@/api/achievements";
import { apiStartAgentsAsync } from "@/api/agents";
import { apiStartIdeaAsync } from "@/api/ideas";
import { apiStartPaperBatchAsync } from "@/api/papers";
import { apiGenerateReviewAsync } from "@/api/jobs";
import { watchJob, type JobWatcher } from "@/composables/useJob";
import type { Job, JobAccepted } from "@/types/api";
import type { SectionKind } from "@/types/research";

interface JobCenterState {
  /** 当前在盯的任务。null = 没有任务，浮窗不渲染 */
  job: Job | null;
  cancelling: boolean;
}

const state = reactive<JobCenterState>({
  job: null,
  cancelling: false,
});

let watcher: JobWatcher | null = null;
let onDoneHook: ((job: Job) => void) | null = null;

/** 任务中心对外接口。所有页面拿到的是同一个实例。 */
export interface JobCenter {
  state: JobCenterState;
  /** 异步发起综述生成，并开始轮询。返回 job（可能立刻失败时抛错）*/
  startReview: (payload: {
    topic: string;
    doc_ids?: string[];
    tag?: string | null;
    year?: number | null;
    max_documents?: number | null;
    max_chunks?: number | null;
    dimensions?: string[];
  }) => Promise<void>;
  /** 异步发起讲解稿生成（B2-7 / B5-25），并开始轮询 */
  startScript: (payload: {
    /** 从勾选的材料起稿（A5）。不传 = 旧路径（从成果看板取）。 */
    material?: import("@/api/achievements").ScriptMaterialPick;
    focus?: string;
    only_include_in_ppt?: boolean;
    project_id?: string | null;
  }) => Promise<void>;
  /** 异步发起论文批量生成（B2-7），并开始轮询 */
  startPaperBatch: (payload: {
    draftId: string;
    include_sections?: SectionKind[];
    instruction?: string | null;
    document_ids?: string[];
  }) => Promise<void>;
  /** 异步发起研究方案生成（B2-7），并开始轮询 */
  startIdea: (payload: {
    topic: string;
    doc_ids?: string[];
    tag?: string | null;
    year?: number | null;
    category?: string | null;
    max_documents?: number | null;
    max_chunks?: number | null;
  }) => Promise<void>;
  /** 异步发起多智能体任务（B2-7），并开始轮询 */
  startAgents: (payload: {
    task: string;
    agent?: string | null;
    chain?: string[];
    params?: Record<string, unknown>;
  }) => Promise<void>;
  /** 请求取消当前任务 */
  cancel: () => Promise<void>;
  /** 关掉浮窗（只在终态可用）。会清掉完成回调 */
  dismiss: () => void;
  /** 注册「任务完成」回调。同一时刻只有一个 */
  setOnDone: (hook: ((job: Job) => void) | null) => void;
  /** 停止轮询（dismiss 会调；测试里要手动清干净）*/
  stop: () => void;
}

function startWatching(jobId: string): void {
  watcher?.stop();
  watcher = watchJob(
    jobId,
    (job) => {
      // 终态：把结果交给页面注册的回调（刷新列表 / 弹 toast）
      onDoneHook?.(job);
      watcher = null;
    },
    {
      // 模块级单例，没有组件实例可挂 onBeforeUnmount
      autoStopOnUnmount: false,
      // 每次轮询把最新状态推进全局单例。不用 watch 监听 ——
      // `watcher` 是普通变量，换实例时 watch 的 getter 不会被重新追踪，
      // 表现为「第一个任务能更新、第二个任务不动」（这类假象最难查）。
      onUpdate: (next) => {
        state.job = { ...next };
      },
    },
  );
}

/** 把 202 的受理结果装进单例并开始轮询。
 *
 *  抽出来是因为第二个 kind（讲解稿）接进来后，两处若各写一份初始化，
 *  「某个字段忘了抄」会让浮窗显示错的状态 —— 而它不报错，只是看起来不对。
 */
function applyAccepted(accepted: JobAccepted): void {
  state.job = {
    id: accepted.job_id,
    kind: accepted.kind,
    status: accepted.status,
    title: accepted.title,
    stage: null,
    progress_current: 0,
    progress_total: 0,
    result_ref: null,
    result_meta: null,
    error: null,
    error_code: null,
    cancel_requested: false,
    started_at: null,
    finished_at: null,
    created_at: new Date().toISOString(),
    elapsed_seconds: 0,
  };
  startWatching(accepted.job_id);
}

async function startReview(payload: {
  topic: string;
  doc_ids?: string[];
  tag?: string | null;
  year?: number | null;
  max_documents?: number | null;
  max_chunks?: number | null;
  dimensions?: string[];
}): Promise<void> {
  // 上一个任务还在跑时不覆盖：让调用方先处理（页面会提示「有任务正在进行」）
  const accepted = await apiGenerateReviewAsync(payload);
  applyAccepted(accepted);
}

async function startScript(payload: {
  material?: import("@/api/achievements").ScriptMaterialPick;
  focus?: string;
  only_include_in_ppt?: boolean;
  project_id?: string | null;
}): Promise<void> {
  const accepted = await apiStartScriptAsync(payload);
  applyAccepted(accepted);
}

async function startPaperBatch(payload: {
  draftId: string;
  include_sections?: SectionKind[];
  instruction?: string | null;
  document_ids?: string[];
}): Promise<void> {
  const accepted = await apiStartPaperBatchAsync(payload.draftId, {
    include_sections: payload.include_sections,
    instruction: payload.instruction ?? null,
    document_ids: payload.document_ids,
  });
  applyAccepted(accepted);
}

async function cancel(): Promise<void> {
  if (!watcher || state.cancelling) {
    return;
  }
  state.cancelling = true;
  try {
    await watcher.cancel();
  } finally {
    state.cancelling = false;
  }
}

function stop(): void {
  watcher?.stop();
  watcher = null;
}

function dismiss(): void {
  stop();
  state.job = null;
  onDoneHook = null;
}

function setOnDone(hook: ((job: Job) => void) | null): void {
  onDoneHook = hook;
}

async function startAgents(payload: {
  task: string;
  agent?: string | null;
  chain?: string[];
  params?: Record<string, unknown>;
}): Promise<void> {
  const accepted = await apiStartAgentsAsync(payload);
  applyAccepted(accepted);
}

async function startIdea(payload: {
  topic: string;
  doc_ids?: string[];
  tag?: string | null;
  year?: number | null;
  category?: string | null;
  max_documents?: number | null;
  max_chunks?: number | null;
}): Promise<void> {
  const accepted = await apiStartIdeaAsync(payload);
  applyAccepted(accepted);
}

const center: JobCenter = {
  state,
  startReview,
  startScript,
  startPaperBatch,
  startIdea,
  startAgents,
  cancel,
  dismiss,
  setOnDone,
  stop,
};

/** 取任务中心单例。 */
export function useJobCenter(): JobCenter {
  return center;
}

/** 是否有任务在跑（浮窗据此决定要不要拦截重复发起）。 */
export function hasActiveJob(): boolean {
  return (
    state.job !== null &&
    ["queued", "running"].includes(state.job.status)
  );
}

/** 仅供测试：把单例恢复到初始状态。 */
export function __resetJobCenterForTest(): void {
  dismiss();
  state.job = null;
  state.cancelling = false;
  onDoneHook = null;
}
