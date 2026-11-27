/**
 * 浏览器端文件下载（统一入口）。
 *
 * 为什么单独抽出来：导出功能会越加越多（引用格式、综述 Word/LaTeX、Idea 的 MD/JSON），
 * 每处都手写一遍 `createObjectURL → anchor.click → revokeObjectURL` 有三类风险：
 *
 * 1. **忘记 revoke**：Blob 会一直占着内存，连续导出几次就是几十 MB；
 * 2. **DOM 清理顺序不对**：先 remove 再 click，部分浏览器会吞掉下载；
 * 3. **文件名含非法字符**：`/ : * ? " < > |` 在 Windows 下会直接失败。
 *
 * 集中到一处，上面三条只需修一次。
 */

/** 触发浏览器下载一个 Blob。 */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  // 必须挂到 DOM 上：Firefox 对游离节点的 click 不生效
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  // 异步回收：下载已由浏览器接管，继续持有 URL 只会泄漏内存。
  // 用 setTimeout 而非同步 revoke，兼容个别浏览器在 click 后仍异步读取的情况。
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

/**
 * 从 `Content-Disposition` 里取文件名（后端用 RFC 5987 编码中文）。
 *
 * ## 为什么收进这个文件

 * 这段"正则 + decodeURIComponent + 兜底"在 `achievements.ts`（两处）与
 * `papers.ts` 里已经各写了一遍。再加一份就是第四份 —— 而它有三个坑
 * （正则漏大小写、忘了 decode 会拿到 `%E4%B8%AD`、没有兜底时文件名是空串），
 * 每份新写的都可能漏一个。这个文件的既有职责就是"下载相关只修一次"。
 *
 * @param disposition 响应头原值
 * @returns 解析出的文件名；取不到时返回 `null`，由调用方用 `stampedFilename` 兜底
 */
export function filenameFromDisposition(disposition: string | null | undefined): string | null {
  if (!disposition) return null;
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  if (encoded?.[1]) {
    try {
      return decodeURIComponent(encoded[1]);
    } catch {
      // 编码坏了不至于让下载失败 —— 退回下面的 ASCII 分支或 null
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(disposition);
  return plain?.[1]?.trim() || null;
}

/** 生成带时间戳的导出文件名，避免多次导出互相覆盖，并清掉非法字符。 */
export function stampedFilename(base: string, extension: string): string {
  const now = new Date();
  const pad = (value: number): string => String(value).padStart(2, "0");
  const stamp =
    String(now.getFullYear()) +
    pad(now.getMonth() + 1) +
    pad(now.getDate()) +
    "-" +
    pad(now.getHours()) +
    pad(now.getMinutes());
  const safe = base.replace(/[\\/:*?"<>|]/g, "_").slice(0, 80);
  return `${safe}-${stamp}.${extension}`;
}
