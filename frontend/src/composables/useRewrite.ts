/**
 * 论文的「改写选中段落」（2026-11-22 从 `PaperView.vue` 拆出）。
 *
 * ## 为什么采纳时必须用 `rewriteAnchor` 而不是当前选区
 *
 * 从点「改写」到结果回来有几秒，用户很可能点了别处 —— 焦点一变选区就重置了。
 * 所以请求发出时把原文和选区位置锁进 `rewriteAnchor`，采纳时用
 * `replaceAnchor` 校验「锚点处还是不是当初那段」，不是就拒（`stale`），
 * 绝不写到错的位置。这条是整个功能里最容易出错、也最不能省的一步。
 *
 * ## 为什么焦点恢复交给父组件
 *
 * `getTextarea()` 依赖 `editorInputRef`（ElInput 实例）。跨组件拿 DOM 实例
 * 会把「v-if 重建导致实例失效」这种坑带进 composable，所以只回调一个
 * `onApplied(caret)`，由父组件负责聚焦与光标定位。
 */
import { ElMessage } from "element-plus";
import { computed, ref, type ComputedRef, type Ref } from "vue";

import { apiRewriteSelection } from "@/api/papers";
import { ApiRequestError } from "@/api/http";
import type { PaperRewriteResult, PaperSection, RewriteMode } from "@/types/research";
import {
  isMidWordSelection,
  MAX_REWRITE_CHARS,
  readSelection,
  replaceAnchor,
  type RewriteAnchor,
} from "@/utils/rewrite";

/** 选区位置（相对全文的下标）。 */
interface Selection {
  start: number;
  end: number;
  valid: boolean;
}

export interface RewriteOptions {
  editorContent: Ref<string>;
  savedSelection: Ref<Selection>;
  activeSection: ComputedRef<PaperSection | null>;
  /** 参考文献章由引用池自动渲染，不能改写 */
  isReferencesSection: ComputedRef<boolean>;
  /** 当前草稿 id（没打开草稿时为空，改写会静默不做） */
  draftId: ComputedRef<string | null>;
  /** 采纳后：父组件负责标脏 + 聚焦 + 定位光标 */
  onApplied: (caret: number) => void;
}

export function useRewrite(opts: RewriteOptions) {
  const { editorContent, savedSelection, activeSection, isReferencesSection, draftId, onApplied } = opts;

  const REWRITE_MODES: Array<{ value: RewriteMode; label: string; hint: string }> = [
    { value: "polish", label: "润色", hint: "保持原意，只改表达：修病句、理语序、统一术语" },
    { value: "shorten", label: "缩写", hint: "压掉冗余，保留全部信息点，约缩到 60%" },
    { value: "expand", label: "扩写", hint: "补足因果与过渡，约扩到 1.5 倍；不新增事实" },
    { value: "academic", label: "换学术语气", hint: "去口语、少主观判断、适度名词化" },
  ];

  const rewriteVisible = ref(false);
  const rewriteLoading = ref(false);
  const rewriteMode = ref<RewriteMode>("polish");
  const rewriteInstruction = ref("");
  /** 发请求那一刻锁定的原文与选区：结果回来后要用当时的选区替换，而不是现在的。 */
  const rewriteAnchor = ref<RewriteAnchor | null>(null);
  const rewriteResult = ref<PaperRewriteResult | null>(null);

  /** 当前选区是否有内容可选（决定「改写选中段落」按钮是否可点）。 */
  const hasSelection = computed(() => readSelection(editorContent.value, savedSelection.value).length > 0);
  const selectedCharCount = computed(
    () => readSelection(editorContent.value, savedSelection.value).length,
  );

  /** 打开改写面板。必须先有选区 —— 空选区调用后端只会拿到 REWRITE_EMPTY_TEXT。 */
  function openRewrite(): void {
    if (!activeSection.value) {
      ElMessage.warning("请先选择章节");
      return;
    }
    if (isReferencesSection.value) {
      ElMessage.info("参考文献章由引用池自动渲染，不能改写");
      return;
    }
    const text = readSelection(editorContent.value, savedSelection.value);
    if (!text.trim()) {
      ElMessage.warning("请先在正文里选中要改写的一段");
      return;
    }
    if (text.length > MAX_REWRITE_CHARS) {
      // 与后端 max_length 对齐，提前拦掉，省一次必然失败的请求
      ElMessage.warning(
        `选中的内容有 ${text.length} 字，超过单次改写上限 ${MAX_REWRITE_CHARS} 字，请分段处理`,
      );
      return;
    }
    const sel = savedSelection.value;
    rewriteAnchor.value = { text, start: sel.start, end: sel.end };
    rewriteResult.value = null;
    rewriteInstruction.value = "";
    rewriteMode.value = "polish";
    rewriteVisible.value = true;

    // 选区切在词中间时提醒一句，但不拦 —— 实测会出现「孔隙较多。多的，说明…」
    // 这种断句，用户第一反应会以为是 bug。
    if (isMidWordSelection(editorContent.value, { start: sel.start, end: sel.end })) {
      ElMessage.warning("选区似乎切在句中，替换后前后可能接不上；建议对齐到句号或逗号");
    }

    void runRewrite();
  }

  /** 用当前 `rewriteAnchor` 里的原文去请求一版改写。 */
  async function runRewrite(): Promise<void> {
    const anchor = rewriteAnchor.value;
    const id = draftId.value;
  if (!anchor || id === null) return;
    rewriteLoading.value = true;
    try {
      // 章节开头一段作为语气参照，帮模型判断这段该用什么调子。
      // 传 200 字而不是整章：给全文模型会倾向重写整章。
      const head = editorContent.value.slice(0, 200);
      rewriteResult.value = await apiRewriteSelection(id, {
        text: anchor.text,
        mode: rewriteMode.value,
        instruction: rewriteInstruction.value.trim() || null,
        context: head && head !== anchor.text ? head : null,
      });
    } catch (error) {
      ElMessage.error(error instanceof ApiRequestError ? error.message : "改写失败");
      rewriteResult.value = null;
    } finally {
      rewriteLoading.value = false;
    }
  }

  /**
   * 采纳：把改写结果替换回**当初选中的那一段**。
   *
   * 只在编辑框里改，不自动保存 —— 用户还要能撤销、能继续改别处。保存走既有的
   * 「保存」按钮（带 expected_revision 乐观锁）。
   *
   * 必须用 `rewriteAnchor` 而不是当前 `savedSelection`：等结果的这几秒里用户
   * 可能点了别处，焦点一变选区就重置了。`replaceAnchor` 会先校验锚点处的文字
   * 是否还是当初那段，不是就拒绝（`stale`），绝不写到错的位置。
   */
  async function adoptRewrite(): Promise<void> {
    const anchor = rewriteAnchor.value;
    const result = rewriteResult.value;
    if (!anchor || !result) return;

    const outcome = replaceAnchor(editorContent.value, anchor, result.rewritten);
    if (outcome.stale) {
      ElMessage.warning("正文在这期间被改动过，改写结果没有采纳。请重新选中那段再改。");
      return;
    }

    editorContent.value = outcome.content;
    rewriteVisible.value = false;
    // 标脏 + 聚焦 + 定位光标由父组件做（依赖 ElInput 实例）
    onApplied(outcome.caret);
    ElMessage.success("已替换到正文，记得点「保存」写入");
  }

  function closeRewrite(): void {
    rewriteVisible.value = false;
    rewriteResult.value = null;
    rewriteAnchor.value = null;
  }
  return {
    REWRITE_MODES,
    rewriteVisible,
    rewriteLoading,
    rewriteMode,
    rewriteInstruction,
    rewriteAnchor,
    rewriteResult,
    hasSelection,
    selectedCharCount,
    openRewrite,
    runRewrite,
    adoptRewrite,
    closeRewrite,
  };
}
