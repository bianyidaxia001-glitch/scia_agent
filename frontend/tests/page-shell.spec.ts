/**
 * PageShell 单测（B2-1）。
 *
 * ## 为什么这几条必须钉死
 *
 * PageShell 要接 26 个页面。它一旦在某个分支上「静默不渲染」或「渲染出两个主按钮」，
 * 26 页会一起错，而 `npm run build` 与类型检查都发现不了 —— 组件能编译，只是行为不对。
 *
 * 所以这里不测样式，只测**四个会整站扩散的判据**：
 * ① 三态互斥（loading 优先于 error，正常态才出插槽）
 * ② primary 唯一（页头里 `type="primary"` 的按钮恒 ≤ 1 个）
 * ③ actions 数量决定「更多」是否出现（1 个直接露出，≥2 收进下拉）
 * ④ error 态点重试会调 onRetry
 *
 * ## 为什么用 mount 而不是 shallowMount
 *
 * 要断言「页头里到底有几个 `type=primary` 的按钮」，就得让 el-button 真渲染出来。
 * shallowMount 会把 el-button 变成 stub，`type` 落不到 DOM 上，断言等于没测。
 * 代价是每个用例要挂全 Element Plus 组件 —— 这里只挂用到的四个，够快。
 */
import { mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";

import ElementPlus from "element-plus";

import PageShell from "@/components/PageShell.vue";

/** 与组件 props 对齐的最小类型：只声明测试会传的那几个，避免 `Record<string, unknown>` 丢必填校验。 */
type ShellProps = {
  title: string;
  hint?: string;
  eyebrow?: string;
  primary?: { key: string; label: string; disabled?: boolean; onClick: () => void };
  actions?: { key: string; label: string; disabled?: boolean; onClick: () => void }[];
  skeleton?: "plain" | "axis" | "canvas";
  loading?: boolean;
  error?: string;
  onRetry?: () => void;
  skeletonRows?: number;
  statsVisible?: boolean;
};

/** el-dropdown 依赖 ElOnlyChild 等内部组件，直接用完整 Element Plus 最稳。 */
function mountShell(props: ShellProps, slots: Record<string, string> = {}) {
  return mount(PageShell, {
    props,
    slots: slots as never,
    global: {
      plugins: [ElementPlus],
    },
  });
}

describe("PageShell", () => {
  it("三态互斥：loading 时不渲染插槽内容，显示骨架", () => {
    const w = mountShell(
      { title: "文献库", loading: true },
      { default: "<div class='real-content'>真实内容</div>" },
    );
    expect(w.find(".page-shell__skeleton").exists()).toBe(true);
    expect(w.find(".real-content").exists()).toBe(false);
    // 页头在加载态也要在 —— 骨架屏不告诉用户「你在哪」就白屏了一半
    expect(w.find("h1").text()).toBe("文献库");
    w.unmount();
  });

  it("三态互斥：loading 与 error 同时给时，loading 优先", () => {
    const w = mountShell({ title: "文献库", loading: true, error: "后端 500" });
    expect(w.find(".page-shell__skeleton").exists()).toBe(true);
    expect(w.find(".el-alert").exists()).toBe(false);
    w.unmount();
  });

  it("正常态渲染插槽，且不出现骨架与错误条", () => {
    const w = mountShell(
      { title: "文献库", hint: "导入后即可检索" },
      { default: "<div class='real-content'>真实内容</div>" },
    );
    expect(w.find(".real-content").exists()).toBe(true);
    expect(w.find(".page-shell__skeleton").exists()).toBe(false);
    expect(w.find(".el-alert").exists()).toBe(false);
    expect(w.find(".page-sub").text()).toBe("导入后即可检索");
    w.unmount();
  });

  it("primary 唯一：actions 有 3 个时，页头里 type=primary 的按钮仍只有 1 个", () => {
    const w = mountShell({
      title: "文献库",
      primary: { key: "import", label: "导入文献", onClick: () => {} },
      actions: [
        { key: "refresh", label: "刷新", onClick: () => {} },
        { key: "export", label: "导出", onClick: () => {} },
        { key: "clean", label: "清理", onClick: () => {} },
      ],
    });
    const primaryBtns = w.findAll(".page-head__actions .el-button--primary");
    expect(primaryBtns).toHaveLength(1);
    expect(primaryBtns[0].text()).toBe("导入文献");
    w.unmount();
  });

  it("actions ≥ 2 时收进「更多」，不逐个铺开", () => {
    const w = mountShell({
      title: "文献库",
      actions: [
        { key: "a", label: "刷新", onClick: () => {} },
        { key: "b", label: "导出", onClick: () => {} },
      ],
    });
    const btns = w.findAll(".page-head__actions .el-button");
    // 只剩一个「更多」
    expect(btns).toHaveLength(1);
    expect(btns[0].text()).toBe("更多");
    w.unmount();
  });

  it("只有 1 个 action 时直接露出，不渲染「更多」", () => {
    const w = mountShell({
      title: "文献库",
      actions: [{ key: "refresh", label: "刷新", onClick: () => {} }],
    });
    const btns = w.findAll(".page-head__actions .el-button");
    expect(btns).toHaveLength(1);
    expect(btns[0].text()).toBe("刷新");
    w.unmount();
  });

  it("无 primary 且无 actions 时，动作区整个不渲染", () => {
    const w = mountShell({ title: "多智能体协作", hint: "13 个专职 Agent" });
    expect(w.find(".page-head__actions").exists()).toBe(false);
    w.unmount();
  });

  it("error 态显示错误条，点「重试」调到 onRetry", async () => {
    const onRetry = vi.fn();
    const w = mountShell({ title: "文献库", error: "文献列表加载失败：500", onRetry });

    const alert = w.find(".el-alert");
    expect(alert.exists()).toBe(true);
    expect(alert.text()).toContain("文献列表加载失败：500");

    await w.find(".page-shell__error-body .el-button").trigger("click");
    expect(onRetry).toHaveBeenCalledTimes(1);
    w.unmount();
  });

  it("skeleton=axis 渲染 axis-head 而不是 page-head", () => {
    const w = mountShell({ title: "文献库", hint: "全组统一管理", skeleton: "axis" });
    expect(w.find("header.axis-head").exists()).toBe(true);
    expect(w.find("header.page-head").exists()).toBe(false);
    expect(w.find(".axis-title").text()).toBe("文献库");
    w.unmount();
  });

  it("skeleton=canvas 把标题压进 tool-bar", () => {
    const w = mountShell({ title: "科研绘图", hint: "点柱子改样式", skeleton: "canvas" });
    expect(w.find(".tool-bar.page-shell__canvas").exists()).toBe(true);
    expect(w.find(".page-shell__canvas-title").text()).toBe("科研绘图");
    w.unmount();
  });

  it("骨架行数可按 skeletonRows 控制", () => {
    const w = mountShell({ title: "文献库", loading: true, skeletonRows: 3 });
    expect(w.findAll(".page-shell__sk-line--row")).toHaveLength(3);
    w.unmount();
  });

  /* ---------------- 嵌入模式：页头去掉，读数留下（L3-2 收尾，2026-12-12） ----------------
   *
   * 三个页头分支的条件都带 `!isEmbedded`，而 `#stats` 挂在页头里 —— 于是
   * **嵌入工作台时读数跟着一起消失**。后果是：L3-2 唯一做完的综述页，
   * 走 `/reviews` 有那行数字、走 `/write`（真实入口）没有。
   *
   * 这类缺陷 `npm run build`、类型检查、甚至截图比对单个页面都发现不了 ——
   * 只有把「同一组件在两种挂载方式下分别渲染」才有得比。所以必须钉在这里。
   */
  function mountEmbedded(props: ShellProps, slots: Record<string, string> = {}) {
    return mount(PageShell, {
      props,
      slots: slots as never,
      global: {
        plugins: [ElementPlus],
        provide: { workbenchEmbedded: true },
      },
    });
  }

  it("嵌入模式：页头不渲染，但 #stats 仍然渲染", () => {
    const w = mountEmbedded(
      { title: "写作", statsVisible: true },
      { stats: '<div class="fake-stat">3 篇综述</div>' },
    );
    expect(w.find("header.page-head").exists()).toBe(false);
    expect(w.find(".axis-title").exists()).toBe(false);
    expect(w.find(".page-shell__embedded-stats").exists()).toBe(true);
    expect(w.find(".fake-stat").text()).toBe("3 篇综述");
    w.unmount();
  });

  it("嵌入模式：statsVisible=false 时不渲染读数（加载中不该占位）", () => {
    const w = mountEmbedded(
      { title: "写作", statsVisible: false },
      { stats: '<div class="fake-stat">3 篇综述</div>' },
    );
    expect(w.find(".page-shell__embedded-stats").exists()).toBe(false);
    w.unmount();
  });

  it("嵌入模式：没写 #stats 插槽时不多渲染任何空节点", () => {
    const w = mountEmbedded({ title: "写作" });
    expect(w.find(".page-shell__embedded-stats").exists()).toBe(false);
    expect(w.find(".page-shell__embedded-bar").exists()).toBe(false);
    w.unmount();
  });

  it("非嵌入模式：读数在页头里，不走变成嵌入节点", () => {
    const w = mountShell(
      { title: "综述", statsVisible: true },
      { stats: '<div class="fake-stat">3 篇综述</div>' },
    );
    expect(w.find(".page-shell__embedded-stats").exists()).toBe(false);
    expect(w.find(".page-head .fake-stat").exists()).toBe(true);
    w.unmount();
  });
});
