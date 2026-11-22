/**
 * 论文接口的错误码 → 人话（2026-11-22 从 `PaperView.vue` 抽出）。
 *
 * 后端把「为什么失败」编码在 `code` 里，直接弹 `error.message` 用户看不懂
 * （`SECTION_REVISION_CONFLICT` 这种字符串没人想读第二遍）。
 * 集中一处翻译，比在每个 catch 里写一遍 if 链可控。
 */
import { ApiRequestError } from "@/api/http";

/** 把接口错误翻成一句用户能照着做的话。 */
export function messageOf(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    if (error.code === "SECTION_REVISION_CONFLICT") {
      return "这一章已被修改（可能开了两个页面），请刷新后再保存";
    }
    if (error.code === "LLM_NOT_CONFIGURED") {
      return "尚未配置大模型，请在 backend/.env 中填写 LLM_BASE_URL 与 LLM_MODEL";
    }
    // 兜底：前端已经不渲染参考文献章的 textarea 了，但别人漏改时给句人话
    if (error.code === "SECTION_READONLY") {
      return "参考文献由引用池自动生成，不能直接编辑";
    }
    if (error.code === "DOCX_NOT_INSTALLED") {
      return "服务器未安装 python-docx，无法导出 Word";
    }
    if (error.code === "PAPER_EMPTY") {
      return "这篇论文还没有正文内容，导出会产生空文件，因此已取消";
    }
    return error.message || fallback;
  }
  if (error instanceof Error) return error.message || fallback;
  return fallback;
}
