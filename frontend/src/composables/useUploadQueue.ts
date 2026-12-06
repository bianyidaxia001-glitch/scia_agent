/**
 * 批量上传队列（B3-4，2026-12-04）。
 *
 * ## 为什么不用 `el-upload` 的文件列表
 *
 * `el-upload` 的 `limit` / `on-success` 是**为「一次一个」设计的**，
 * 而这里要的是「一次拖 20 个、每个有独立状态、失败的能单独重试」：
 *
 * | 需求 | el-upload 的问题 |
 * |---|---|
 * | 20 个文件各自的状态 | 只有整体 `file-list`，失败混在一起看不出哪个失败 |
 * | 单个文件重试 | 没有「重试这一条」的概念，只能清空重来 |
 * | 失败不删文件 | 默认行为是失败项留在列表里但对象已经丢了大半，重试拿不到原 File |
 * | 并发上限 | 没有，会一次打出 20 个请求把单 worker 打满 |
 *
 * 所以自己维护一个数组：每项持有**原始 File 引用**（重试要用），
 * 状态机是 `pending → uploading → success | failed`。
 *
 * ## 并发为什么是 3
 *
 * 后端是单 uvicorn worker + SQLite。20 个 PDF 同时上传时每个都在
 * 「落盘 + pypdf 抽元数据 + 切分块」，并发越高单个越慢，且 SQLite 写锁会排队。
 * 3 是在演示机上实测的平衡点：既不会让用户等，也不会把服务打满。
 */

import { reactive } from "vue";

import { apiUploadDocument } from "@/api/library";

/** 一个排队中的文件。 */
export interface UploadTask {
  /** 本地唯一 id（`File` 没有稳定 id，重名文件会撞） */
  id: string;
  file: File;
  status: "pending" | "uploading" | "success" | "failed";
  /** 失败原因，直接显示给用户 */
  message: string;
  /** 成功时后端返回的文献数（BibTeX 一个文件可能出多条） */
  created: number;
  /** 重复被跳过的条数 */
  duplicates: number;
}

/** 同时最多上传几个。理由见模块注释。 */
export const UPLOAD_CONCURRENCY = 3;

let seq = 0;
function nextId(): string {
  seq += 1;
  return `up-${Date.now()}-${seq}`;
}

export interface UploadQueue {
  tasks: UploadTask[];
  running: boolean;
  /** 已成功数 / 总数（给进度条用） */
  progress: { done: number; total: number };
  /** 追加文件（去重：同名同大小同修改时间视为同一个文件） */
  add: (files: File[]) => number;
  /** 开始跑（幂等：正在跑时再调不重复启动） */
  start: () => Promise<void>;
  /** 重试所有失败项 */
  retryFailed: () => Promise<void>;
  /** 清空（只清已完成的；正在传的留着） */
  clearDone: () => void;
  /** 清空全部（调用方在关闭对话框前确保没有在传的） */
  reset: () => void;
}

export function useUploadQueue(
  buildForm: (file: File) => FormData,
): UploadQueue {
  /**
   * 状态放一个 reactive 对象里，再通过 getter 暴露出去。
   *
   * 为什么不直接 `return { tasks, running, progress, ... }`：
   * 那样 `running` 会被包成 `Ref<boolean>`，接口上写的是 `boolean`，
   * 而模板里 `queue.running` 拿到的是对象 —— 永远真值，
   * 按钮会一直显示「上传中」（这类错不报错，只是行为不对）。
   */
  const state = reactive({
    tasks: [] as UploadTask[],
    running: false,
    progress: { done: 0, total: 0 },
  });
  const tasks = state.tasks;
  const progress = state.progress;

  function add(files: File[]): number {
    let added = 0;
    for (const file of files) {
      // 同名同大小同修改时间 = 同一个文件。用户拖两次同一个 PDF 时
      // 不该排出两条（第二次必然被判重复，白等一轮）
      const exists = tasks.some(
        (task) =>
          task.file.name === file.name &&
          task.file.size === file.size &&
          task.file.lastModified === file.lastModified,
      );
      if (exists) continue;
      tasks.push({
        id: nextId(),
        file,
        status: "pending",
        message: "",
        created: 0,
        duplicates: 0,
      });
      added += 1;
    }
    progress.total = tasks.length;
    return added;
  }

  function countDone(): void {
    progress.done = tasks.filter(
      (task) => task.status === "success" || task.status === "failed",
    ).length;
    progress.total = tasks.length;
  }

  async function runOne(task: UploadTask): Promise<void> {
    task.status = "uploading";
    task.message = "";
    try {
      const result = await apiUploadDocument(buildForm(task.file));
      task.status = "success";
      task.created = result.created.length;
      task.duplicates = result.duplicates.length;
      // 一条都没建成（全被判重复）也要说清，否则用户以为成功了但其实没进来
      task.message =
        task.created === 0
          ? `已存在，跳过 ${task.duplicates} 条`
          : task.duplicates > 0
            ? `录入 ${task.created} 篇，跳过重复 ${task.duplicates} 篇`
            : `录入 ${task.created} 篇`;
    } catch (error) {
      task.status = "failed";
      // 把后端的业务提示原样带出来（「仅支持 PDF」「元数据不足」这些是给用户看的）
      const err = error as { response?: { data?: { message?: string } }; message?: string };
      task.message = err?.response?.data?.message || err?.message || "上传失败";
    } finally {
      countDone();
    }
  }

  /** 从队列里取下一个 pending 的去跑，直到没有。 */
  async function drain(): Promise<void> {
    while (true) {
      const next = tasks.find((task) => task.status === "pending");
      if (!next) return;
      await runOne(next);
    }
  }

  async function start(): Promise<void> {
    if (state.running) return;
    const pending = tasks.filter((task) => task.status === "pending");
    if (pending.length === 0) return;
    state.running = true;
    try {
      // 分批并发：每批最多 UPLOAD_CONCURRENCY 个，批内并行、批间串行。
      // 用批次而不是「滑动窗口」：后者要维护在途计数与信号量，
      // 而这里最多 20 个文件，批次简单得多且行为可预期。
      for (let index = 0; index < pending.length; index += UPLOAD_CONCURRENCY) {
        const batch = pending.slice(index, index + UPLOAD_CONCURRENCY);
        await Promise.all(batch.map((task) => runOne(task)));
      }
      // 兜底：万一中途有人 add 了新文件，这里把它们也跑完
      await drain();
    } finally {
      state.running = false;
    }
  }

  async function retryFailed(): Promise<void> {
    for (const task of tasks) {
      if (task.status === "failed") {
        task.status = "pending";
        task.message = "";
      }
    }
    countDone();
    await start();
  }

  function clearDone(): void {
    for (let index = tasks.length - 1; index >= 0; index -= 1) {
      const status = tasks[index].status;
      if (status === "success" || status === "failed") {
        tasks.splice(index, 1);
      }
    }
    countDone();
  }

  function reset(): void {
    tasks.splice(0, tasks.length);
    progress.done = 0;
    progress.total = 0;
  }

  return {
    // getter 而不是值：Vue 在渲染/计算属性里读到时才会收集依赖，
    // 直接返回 `state.running` 会把「返回那一刻的布尔值」拍平
    get tasks() {
      return state.tasks;
    },
    get running() {
      return state.running;
    },
    get progress() {
      return state.progress;
    },
    add,
    start,
    retryFailed,
    clearDone,
    reset,
  };
}
