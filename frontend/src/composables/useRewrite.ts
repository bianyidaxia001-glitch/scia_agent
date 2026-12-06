/**
 * 论文的「改写选中段落」（2026-11-22 从 `PaperView.vue` 拆出，2026-12-06 迁到 Tiptap）。
 *
 * ## 为什么采纳时必须用 `rewriteAnchor` 而不是当前选区
 *
 * 从点「改写」到结果回来有几秒，用户很可能点了别处 —— 焦点一变选区就重置了。
 * 所以请求发出时把原文与选区位置锁进 `rewriteAnchor`，采纳时先校验
 * 「那个位置还是不是当初那段文字」，不是就拒（`stale`），绝不写到错的位置。
 * 这条是整个功能里最容易出错、也最不能省的一步。
 *
 * ## B4-11 之后为什么不再用「字符偏移」
 *
 * textarea 时代选区就是下标，`content.slice(start, end)` 即可。换成 Tiptap 后
 * 正文是 ProseMirror 文档树，位置是**节点坐标**（每个节点的开闭各占一格），
 * 与字符偏移不等价，`slice` 出来的是半截标签。
 *
 * 所以这里改成只认编辑器给的方法：
 *
 * | 原来 | 现在 |
 * |---|---|
 * | `readSelection(content, sel)` | `getSelectionPlain()` |
 * | `content.slice(start, end)`（算上下文） | `getPlainText().slice(0, 200)` |
 * | `replaceAnchor(content, anchor, text)` | 校验 `getTextAt(from, to)` 后 `replaceRange(from, to, text)` |
 *
 * ## 为什么去掉了「选区切在句中间」的提醒
 *
 * 原来是 `isMidWordSelection(content, {start, end})`：拿首尾字符判是不是切在词中。
 * 迁到 ProseMirror 后，取「选区前后各一个字符」需要 `textBetween(from-1, from)`，
 * 而块边界处这个位置号指向的是段落内部标记，会返回空串 —— 判据会**静默失效**
 * （永远不提示），比去掉更糟。
 *
 * 权衡：这个提醒本身是辅助性的（实测原文案「替换后前后可能接不上」会被用户当成 bug），
 * 而准确实现它需要把「文本偏移 ↔ 文档位置」双向映射，成本远超收益。
 * **这是有意去掉，不是漏做**；真要恢复，前提是先做位置映射工具并通过跨段测试。
 *
 * ## 为什么焦点恢复交给父组件
 *
 * 跨组件拿 DOM 实例会把「v-if 重建导致实例失效」这类坑带进 composable，
 * 所以只回调 `onApplied()`，由父组件负责标脏与聚焦。
 */
import { ElMessage } from "element-plus";
import { computed, ref, type ComputedRef, type Ref } from "vue";

import { apiRewriteSelection } from "@/api/papers";
import { ApiRequestError } from "@/api/http";
import type { PaperRewriteResult, PaperSection, RewriteMode } from "@/types/research";
import { MAX_REWRITE_CHARS } from "@/utils/rewrite";

/**
 * 改写功能对编辑器的**最小依赖面**。
 *
 * 不直接 import `RichTextEditor` 的实例类型：那样这个 composable 就只能配
 * 那一个组件，测试里想用假编辑器顶掉也做不到。这里只声明它用到的方法。
 */
export interface RewriteEditorHandle {
  getPlainText(): string;
  getSelectionPlain(): string;
  getSelectionRange(): { from: number; to: number } | null;
  getTextAt(from: number, to: number): string;
  replaceRange(from: number, to: number, text: string): void;
  /** 选区版本号，读它让「有无选区」的 computed 能随选区变化重算 */
  selectionVersion: unknown;
}

/**
 * 锁定的锚点。
 *
 * `text` 与 `from/to` 必须成对保存：只存位置的话，用户在前面删了两个字
 * 位置就指向别处；只存文本的话，同一段文字在章里出现两次就不知道改哪个。
 * 采纳时用「位置处的文本是否仍等于 `text`」这一个判据同时校验两者。
 */
export interface RewriteAnchor {
  text: string;
  from: number;
  to: number;
}

export interface RewriteOptions {
  /** 编辑器句柄。切章时会被重新赋值，所以是 ref */
  editor: Ref<RewriteEditorHandle | null>;
  activeSection: ComputedRef<PaperSection | null>;
  /** 参考文献章由引用池自动渲染，不能改写 */
  isReferencesSection: ComputedRef<boolean>;
  /** 当前草稿 id（没打开草稿时为空，改写会静默不做） */
  draftId: ComputedRef<string | null>;
  /** 采纳后：父组件负责标脏 + 聚焦 */
  onApplied: () => void;
}

export function useRewrite(opts: RewriteOptions) {
  const { editor, activeSection, isReferencesSection, draftId, onApplied } = opts;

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

  /** 当前选区的内容长度（决定「改写选中段落」按钮是否可点、显示多少字）。 */
  const selectedCharCount = computed(() => {
    const handle = editor.value;
    if (handle === null) return 0;
    // 读版本号：ProseMirror 的选区不在响应式系统里，不读它的话
    // 用户拖选完了按钮还是灰的（computed 没有依赖，永不重算）
    void handle.selectionVersion;
    return handle.getSelectionPlain().length;
  });

  const hasSelection = computed(() => selectedCharCount.value > 0);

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
    const handle = editor.value;
    if (handle === null) return;

    const text = handle.getSelectionPlain();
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
    const range = handle.getSelectionRange();
    if (range === null) {
      // 有文本却没有位置，说明编辑器状态异常；宁可不动也不猜位置
      ElMessage.warning("没能读到选区位置，请重新选中后再试");
      return;
    }

    rewriteAnchor.value = { text, from: range.from, to: range.to };
    rewriteResult.value = null;
    rewriteInstruction.value = "";
    rewriteMode.value = "polish";
    rewriteVisible.value = true;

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
      const head = editor.value?.getPlainText().slice(0, 200) ?? "";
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
   * 只在编辑器里改，不自动保存 —— 用户还要能撤销、能继续改别处。保存走既有的
   * 「保存」按钮（带 expected_revision 乐观锁）。
   *
   * 校验判据是「锚点位置处现在的文字还是不是 `anchor.text`」：
   * 不等就拒绝，绝不写到错的位置。
   */
  async function adoptRewrite(): Promise<void> {
    const anchor = rewriteAnchor.value;
    const result = rewriteResult.value;
    const handle = editor.value;
    if (!anchor || !result) return;

    if (handle === null) {
      ElMessage.warning("编辑器已关闭，改写结果没有采纳");
      return;
    }

    if (handle.getTextAt(anchor.from, anchor.to) !== anchor.text) {
      ElMessage.warning("正文在这期间被改动过，改写结果没有采纳。请重新选中那段再改。");
      return;
    }

    handle.replaceRange(anchor.from, anchor.to, result.rewritten);
    rewriteVisible.value = false;
    // 标脏 + 聚焦由父组件做
    onApplied();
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
