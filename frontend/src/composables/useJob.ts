/**
 * 任务轮询（B2-8，2026-12-04）。
 *
 * ## 为什么不是 `setInterval`
 *
 * 两个真实问题：
 *
 * 1. **请求叠加**：`setInterval(poll, 1500)` 不等上一次返回就发下一次。
 *    后端慢的时候第 3 次和第 1 次的响应会逆序到达，界面上的进度会**跳回**。
 *    `setTimeout` 递归（本次返回后才排下一次）天然没有这个问题。
 * 2. **切页不停**：`setInterval` 不随组件卸载停止，用户切到别的页面后仍在
 *    每 1.5s 打一次接口。虽然组件卸载时 `clearInterval` 能解决，但轮询里
 *    若正在 `await` 一次请求，那次请求还会跑完 —— 如果它触发了状态写入，
 *    就会写到一个已经卸载的组件上。
 *
 * 所以：`setTimeout` 递归 + `AbortController`（卸载时中断在途请求）。
 *
 * ## 为什么终态就停
 *
 * `succeeded` / `failed` / `cancelled` 之后状态不会再变。继续轮询只是白打接口。
 * 停之前把终态**回调出去一次**（`onDone`），调用方据此弹 toast / 刷新列表。
 *
 * ## 为什么误差允许
 *
 * 1.5s 是「人感觉不到延迟」与「5 个人同时用不打爆后端」的折中。
 * 太短（500ms）会让 5 个用户产生 10 QPS；太长（5s）用户会觉得点了没反应。
 */

import { onBeforeUnmount, ref, type Ref } from "vue";

import { apiCancelJob, apiGetJob } from "@/api/jobs";
import type { Job, JobStatus } from "@/types/api";

const TERMINAL: ReadonlySet<JobStatus> = new Set<JobStatus>([
  "succeeded",
  "failed",
  "cancelled",
]);

/** 轮询间隔（毫秒）。理由见模块 docstring。 */
export const POLL_INTERVAL = 1500;

export interface JobWatcher {
  job: Ref<Job | null>;
  /** 正在请求取消（按钮 loading 用）*/
  cancelling: Ref<boolean>;
  /** 手动停掉轮询（切页、关闭浮窗）*/
  stop: () => void;
  /** 请求取消。成功后 status 会由下一次轮询刷新 */
  cancel: () => Promise<void>;
}

/**
 * 盯一个任务直到终态。
 *
 * @param jobId 任务 id
 * @param onDone 终态回调。**只调一次**（无论成功/失败/取消）
 */
export function watchJob(
  jobId: string,
  onDone?: (job: Job) => void,
  options: {
    autoStopOnUnmount?: boolean;
    /** 每次轮询拿到新状态时调一次。任务中心用它把状态同步到全局单例。 */
    onUpdate?: (job: Job) => void;
  } = {},
): JobWatcher {
  const job = ref<Job | null>(null);
  const cancelling = ref(false);

  let timer: number | null = null;
  let stopped = false;
  // 每次发请求前换一个 controller；stop() 时 abort 掉在途的那个
  let controller: AbortController | null = null;

  function clearTimer(): void {
    if (timer !== null) {
      window.clearTimeout(timer);
      timer = null;
    }
  }

  function stop(): void {
    stopped = true;
    clearTimer();
    controller?.abort();
    controller = null;
  }

  async function tick(): Promise<void> {
    if (stopped) {
      return;
    }
    controller = new AbortController();
    try {
      const next = await apiGetJob(jobId);
      if (stopped) {
        return;
      }
      job.value = next;
      options.onUpdate?.(next);
      if (TERMINAL.has(next.status)) {
        stop();
        onDone?.(next);
        return;
      }
    } catch {
      // 单次失败不终止轮询：网络抖一下、后端重启 3 秒，不该让浮窗永远卡住。
      // 真失败时下一次还会失败，用户能看到「已 120 秒」这类信号。
      // 但组件已卸载就不再排下一次。
      if (stopped) {
        return;
      }
    }
    if (!stopped) {
      timer = window.setTimeout(() => void tick(), POLL_INTERVAL);
    }
  }

  async function cancel(): Promise<void> {
    if (cancelling.value) {
      return;
    }
    cancelling.value = true;
    try {
      const updated = await apiCancelJob(jobId);
      job.value = updated;
      if (TERMINAL.has(updated.status)) {
        // queued 的任务会被直接取消，不必再等下一次轮询
        stop();
        onDone?.(updated);
      }
    } finally {
      cancelling.value = false;
    }
  }

  void tick();

  // 全局任务中心在**组件外**用它（模块级单例），那里没有组件实例，
  // 注册 onBeforeUnmount 会触发 Vue 警告。默认 true 保持组件内行为不变。
  if (options.autoStopOnUnmount !== false) {
    onBeforeUnmount(stop);
  }

  return { job, cancelling, stop, cancel };
}

/** 状态中文名。浮窗与列表共用，避免两处各写一套。 */
export const JOB_STATUS_LABELS: Record<JobStatus, string> = {
  queued: "排队中",
  running: "进行中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

/** 任务类型中文名。 */
export const JOB_KIND_LABELS: Record<string, string> = {
  review: "文献综述",
  paper_batch: "论文批量生成",
  idea: "研究方案",
  brief: "文献简报",
  achievement_script: "组会讲解稿",
  agent_chain: "多智能体协作",
  matrix: "文献矩阵",
  defense: "答辩模拟",
};

/**
 * 「通常要多久」的说明文字。样本不足（`typical` 为空）时返回空串，调用方不显示。
 *
 * ## 为什么单独一个函数，而不是在模板里拼字符串
 *
 * 三处状态要说不同的话，散在模板里必然有一处漏改：
 * - 还没超过估计：「通常 49 秒」
 * - 已经超过估计但还在跑：「通常 49 秒，已 1 分 20 秒 —— 这次比平时久」
 * - 超过估计两倍：「已 1 分 40 秒，可能卡住了，可以取消重试」
 *
 * **第三种要主动说「可以取消」**：实测大模型偶发卡死时会一直转到超时，
 * 用户不知道能取消，只会干等或反复刷新。
 */
export function typicalHint(typical: number | null | undefined, elapsed: number): string {
  if (!typical || typical <= 0) return "";
  const base = `通常 ${formatElapsed(typical)}`;
  if (elapsed <= typical) return base;
  if (elapsed > typical * 2) {
    return `${base}，已 ${formatElapsed(elapsed)} —— 这次明显偏慢，可以取消重试`;
  }
  return `${base}，已 ${formatElapsed(elapsed)} —— 这次比平时久`;
}

/** 把秒数说成人话：「42 秒」「3 分 12 秒」。 */
export function formatElapsed(seconds: number): string {
  if (seconds < 60) {
    return `${seconds} 秒`;
  }
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return rest === 0 ? `${minutes} 分` : `${minutes} 分 ${rest} 秒`;
}

/**
 * 错误码 → 可执行建议。
 *
 * 不写「请联系管理员」这种废话：每个码都有明确的下一步，用户看完就知道该干什么。
 */
export function jobErrorHint(code: string | null): string {
  switch (code) {
    case "MODEL_NOT_CONFIGURED":
      return "还没有配置大模型。请在 backend/.env 里填 LLM_BASE_URL / LLM_MODEL / LLM_API_KEY，重启后端后重试。";
    case "NO_DOCUMENTS":
      return "没有可用于生成的文献。先去文献库导入，或放宽筛选条件。";
    case "NO_CHUNKS":
      return "所选文献没有正文片段。等文献解析完成，或换一批文献。";
    case "LLM_CALL_FAILED":
      return "大模型调用失败（超时或返回异常）。稍后重试；连续失败请检查模型服务是否可用。";
    case "SERVICE_RESTARTED":
      return "服务重启导致任务中断，之前的进度已丢失。请重新发起。";
    case "JOB_CANCELLED":
      return "任务已被取消。";
    default:
      return "";
  }
}
