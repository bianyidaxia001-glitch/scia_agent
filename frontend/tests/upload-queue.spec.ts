/**
 * 批量上传队列的纯逻辑（B3-4）。
 *
 * ## 为什么这些断言值得写
 *
 * 队列的四种状态错误都**不会报错**，只会让界面看起来「怪」：
 *
 * 1. **重复入队**：同一个文件拖两次 → 队列里两条 → 第二条必然被判重复，
 *    用户白等一轮，还以为第一个文件失败了。
 * 2. **并发不受控**：20 个文件同时打出去，单 worker + SQLite 会互相排队，
 *    每个都变慢，看起来像「卡住了」。
 * 3. **失败项拿不到 File**：重试按钮点了没反应（这是 el-upload 列表的真实问题）。
 * 4. **关窗后队列停**：用户以为还在传，其实已经断了，回来发现只成功 3 个。
 *
 * 前三条在这里用假 api 钉住；第 4 条是「状态在父组件」的结构保证，
 * 由 `useUploadQueue` 的实例位置（LibraryView 而非对话框）承担。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { UPLOAD_CONCURRENCY, useUploadQueue } from "@/composables/useUploadQueue";

const uploadMock = vi.fn();

vi.mock("@/api/library", () => ({
  apiUploadDocument: (...args: unknown[]) => uploadMock(...args),
}));

function file(name: string, size = 1024): File {
  // File 在 jsdom 里可用；用固定 lastModified 保证「同一文件」判定稳定
  return new File([new Uint8Array(size)], name, { lastModified: 1700000000000 });
}

function form(_file: File): FormData {
  return new FormData();
}

function ok(created = 1, duplicates = 0) {
  return {
    created: Array.from({ length: created }, () => ({ id: "x" })),
    duplicates: Array.from({ length: duplicates }, () => ({ id: "d" })),
    possible_duplicates: [],
    message: "",
  };
}

beforeEach(() => {
  uploadMock.mockReset();
});

afterEach(() => {
  vi.clearAllMocks();
});

describe("入队去重", () => {
  it("同名同大小同修改时间只入队一次", () => {
    const queue = useUploadQueue(form);
    const same = file("a.pdf");

    expect(queue.add([same])).toBe(1);
    expect(queue.add([same])).toBe(0);
    expect(queue.tasks).toHaveLength(1);
  });

  it("同名但大小不同算两个文件", () => {
    const queue = useUploadQueue(form);
    queue.add([file("a.pdf", 1024)]);
    queue.add([file("a.pdf", 2048)]);

    expect(queue.tasks).toHaveLength(2);
  });
});

describe("并发上限", () => {
  it("同时在传的不超过 UPLOAD_CONCURRENCY", async () => {
    let inFlight = 0;
    let peak = 0;
    uploadMock.mockImplementation(async () => {
      inFlight += 1;
      peak = Math.max(peak, inFlight);
      // 用微任务让出执行权，模拟真实网络往返
      await new Promise((resolve) => setTimeout(resolve, 5));
      inFlight -= 1;
      return ok();
    });

    const queue = useUploadQueue(form);
    queue.add(Array.from({ length: 7 }, (_, i) => file(`f${i}.pdf`)));
    await queue.start();

    expect(peak).toBeLessThanOrEqual(UPLOAD_CONCURRENCY);
    expect(queue.tasks.every((task) => task.status === "success")).toBe(true);
  });
});

describe("逐文件状态与重试", () => {
  it("单个失败不中断其余，失败的能单独重试", async () => {
    uploadMock
      .mockResolvedValueOnce(ok())
      .mockRejectedValueOnce({ response: { data: { message: "文件超过 50MB" } } })
      .mockResolvedValueOnce(ok());

    const queue = useUploadQueue(form);
    queue.add([file("a.pdf"), file("big.pdf"), file("c.pdf")]);
    await queue.start();

    const statuses = queue.tasks.map((task) => task.status);
    assertStatuses(statuses, ["success", "failed", "success"]);
    // 失败原因要透传后端的业务提示（「仅支持 PDF」这类是给用户看的）
    const failed = queue.tasks.find((task) => task.status === "failed")!;
    expect(failed.message).toBe("文件超过 50MB");

    // 重试只该重跑失败的那一个
    uploadMock.mockReset();
    uploadMock.mockResolvedValue(ok());
    await queue.retryFailed();

    expect(uploadMock).toHaveBeenCalledTimes(1);
    expect(queue.tasks.every((task) => task.status === "success")).toBe(true);
  });

  it("全部判重复时也要说清「没新增」", async () => {
    uploadMock.mockResolvedValue(ok(0, 2));

    const queue = useUploadQueue(form);
    queue.add([file("dup.bib")]);
    await queue.start();

    // 「完成」但 0 篇入库 —— 只显示「完成」会让用户以为进来了
    expect(queue.tasks[0].status).toBe("success");
    expect(queue.tasks[0].created).toBe(0);
    expect(queue.tasks[0].message).toContain("跳过 2 条");
  });

  it("部分重复时两个数字都要说", async () => {
    uploadMock.mockResolvedValue(ok(2, 1));

    const queue = useUploadQueue(form);
    queue.add([file("mixed.bib")]);
    await queue.start();

    expect(queue.tasks[0].message).toContain("录入 2 篇");
    expect(queue.tasks[0].message).toContain("跳过重复 1 篇");
  });
});

describe("进度", () => {
  it("按已结束的条数算，且 start 后归位到总数", async () => {
    uploadMock.mockResolvedValue(ok());
    const queue = useUploadQueue(form);
    queue.add([file("a.pdf"), file("b.pdf")]);

    expect(queue.progress.total).toBe(2);
    await queue.start();

    expect(queue.progress.done).toBe(2);
    expect(queue.progress.total).toBe(2);
  });

  it("running 在结束后必须复位（否则按钮永远显示「上传中」）", async () => {
    uploadMock.mockResolvedValue(ok());
    const queue = useUploadQueue(form);
    queue.add([file("a.pdf")]);

    const promise = queue.start();
    expect(queue.running).toBe(true);
    await promise;
    expect(queue.running).toBe(false);
  });

  it("没有待传文件时 start 不改 running（避免空转）", async () => {
    const queue = useUploadQueue(form);
    await queue.start();
    expect(queue.running).toBe(false);
    expect(uploadMock).not.toHaveBeenCalled();
  });
});

describe("清理", () => {
  it("clearDone 只清已结束的，排队中的留下", async () => {
    uploadMock.mockResolvedValue(ok());
    const queue = useUploadQueue(form);
    queue.add([file("a.pdf")]);
    await queue.start();
    queue.add([file("b.pdf")]);

    queue.clearDone();

    expect(queue.tasks).toHaveLength(1);
    expect(queue.tasks[0].file.name).toBe("b.pdf");
  });

  it("reset 清空全部并归零进度", async () => {
    uploadMock.mockResolvedValue(ok());
    const queue = useUploadQueue(form);
    queue.add([file("a.pdf")]);
    await queue.start();

    queue.reset();

    expect(queue.tasks).toHaveLength(0);
    expect(queue.progress).toEqual({ done: 0, total: 0 });
  });
});

/** 断言数组相等（vitest 的 toEqual 对数组已经够用，这里只为可读）。 */
function assertStatuses(actual: string[], expected: string[]): void {
  expect(actual).toEqual(expected);
}
