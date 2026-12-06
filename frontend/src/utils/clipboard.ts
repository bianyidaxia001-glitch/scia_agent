/**
 * 复制文本到剪贴板（含非安全上下文的兜底）。
 *
 * ## 为什么不是一行 `navigator.clipboard.writeText`
 *
 * 这个系统实际部署在 `http://<内网 IP>:8000`，**不是安全上下文**（不是 https、
 * 也不是 localhost）—— 那里 `navigator.clipboard` 是 `undefined`，
 * 直接调用会抛 TypeError，而 catch 里如果只写「复制失败」，
 * 用户会以为是自己浏览器的问题。
 *
 * 兜底是 `document.execCommand("copy")`：已废弃，但在 http 下仍然可用，
 * 且是唯一可用的方式。
 *
 * ## 为什么返回 boolean 而不是抛错
 *
 * 调用方需要区分「复制成功」「浏览器拒绝」「根本没有 API」三种情况下的文案，
 * 但它们对应的动作都一样（提示用户手动选中）。返回布尔值让调用方只写一次判断。
 */

/** 老接口兜底：插一个不可见的 textarea、选中、复制、移除。 */
function legacyCopy(text: string): boolean {
  const area = document.createElement("textarea");
  area.value = text;
  // fixed + opacity 0：不能只写 `display:none`，隐藏元素无法被 select()
  area.style.position = "fixed";
  area.style.top = "0";
  area.style.left = "0";
  area.style.opacity = "0";
  // readonly 让移动端不弹键盘
  area.setAttribute("readonly", "readonly");
  document.body.appendChild(area);
  // iOS 需要先 focus 再 select，否则选不中
  area.focus();
  area.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  document.body.removeChild(area);
  return ok;
}

export async function copyPlainText(text: string): Promise<boolean> {
  if (text === "") {
    return false;
  }
  // `?.` 必须有：非安全上下文里 clipboard 整个是 undefined
  try {
    if (navigator.clipboard?.writeText !== undefined) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // 有 API 但被拒绝（权限策略 / 非用户手势触发）→ 走兜底
  }
  return legacyCopy(text);
}
