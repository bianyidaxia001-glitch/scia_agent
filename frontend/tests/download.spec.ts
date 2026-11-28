import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { stampedFilename, saveBlob } from "@/utils/download";

/**
 * jsdom 不实现 URL.createObjectURL（它只存在于真实浏览器）。
 * 因此整份用例统一在文件级补桩，而不是在每个 it 里各写一遍。
 */
let createdUrls: string[] = [];
let revokedUrls: string[] = [];

beforeEach(() => {
  createdUrls = [];
  revokedUrls = [];
  vi.stubGlobal("URL", {
    ...URL,
    createObjectURL: (_blob: Blob) => {
      const url = `blob:mock-${createdUrls.length}`;
      createdUrls.push(url);
      return url;
    },
    revokeObjectURL: (url: string) => {
      revokedUrls.push(url);
    },
  });
});

afterEach(async () => {
  // saveBlob 内部用 setTimeout(0) 回收 URL，必须等它跑完再拆桩，
  // 否则回调会落到已被还原的 URL 上，产生 unhandled error。
  await new Promise((resolve) => setTimeout(resolve, 10));
  vi.unstubAllGlobals();
});

/**
 * 下载工具用例。
 *
 * 重点不是"能不能下载"，而是三类在真实使用中会出问题、但肉眼看不出来的细节：
 * 文件名里的非法字符、Blob URL 是否被回收、时间戳是否可用于避免覆盖。
 */

describe("stampedFilename", () => {
  it("清掉 Windows 文件系统非法字符", () => {
    const name = stampedFilename('综述: "激光/熔覆" *测试*', "docx");
    expect(name).not.toMatch(/[\\/:*?"<>|]/);
    expect(name.endsWith(".docx")).toBe(true);
  });

  it("带时间戳，避免多次导出互相覆盖", () => {
    const first = stampedFilename("综述", "tex");
    const second = stampedFilename("综述", "tex");
    // 同一分钟内应当一致；关键是包含日期段而非纯名字
    expect(first).toMatch(/综述-\d{8}-\d{4}\.tex$/);
    expect(second).toMatch(/综述-\d{8}-\d{4}\.tex$/);
  });

  it("超长标题被截断，不产生超长文件名", () => {
    const name = stampedFilename("很长的标题".repeat(50), "md");
    // 80 字截断 + 时间戳 + 扩展名，总体应远小于 Windows 的 255 限制
    expect(name.length).toBeLessThan(110);
  });
});

describe("saveBlob", () => {
  it("触发下载后会回收 Blob URL", async () => {
    saveBlob(new Blob(["hello"]), "test.txt");
    expect(createdUrls).toHaveLength(1);

    // 用轮询等，不用固定时长赌事件循环的节奏。
    //
    // 原来的写法是 `await setTimeout(10)` 再断言。实测约 1/6 概率失败：
    // `expected [] to deeply equal ['blob:mock-0']` —— revoke 还没跑。
    // 原因是 saveBlob 把 revoke 放在 setTimeout(0)，而这条用例的
    // `anchor.click()` 会让 jsdom 再排一个"导航"定时器（blob: URL 它不支持，
    // 见 stderr 里的 Not implemented: navigation）。42 个测试文件并发时
    // jsdom 的事件循环本来就慢，这两个 0ms 定时器谁先跑并不确定，
    // 10ms 偶尔不够。
    //
    // waitFor 会一直轮询到成立（默认 1s 超时），快慢都不误判：
    // 真不回收仍然会在超时后报错，不会变成永远绿。
    await vi.waitFor(() => {
      expect(revokedUrls).toEqual(createdUrls);
    });
  });

  it("下载用的 <a> 节点不会残留在 DOM 里", () => {
    const before = document.body.querySelectorAll("a").length;
    saveBlob(new Blob(["x"]), "残留检查.txt");
    const after = document.body.querySelectorAll("a").length;
    expect(after).toBe(before);
  });
});
