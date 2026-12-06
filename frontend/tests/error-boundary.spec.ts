/**
 * 全局错误边界（B2-19）。
 *
 * ## 为什么是单测，不是浏览器注入
 *
 * 第一版想在浏览器里「注入一个渲染错误」来验证。两条路都失败了：
 *
 * 1. `#app.__vue_app__._instance` 在**生产构建**下取不到（Vue 生产包裁掉了它）
 * 2. 手爬 `subTree` 找组件实例不可靠 —— `subTree` / `component` / `children`
 *    这些内部字段名随版本变，等于在测 Vue 的实现而不是测我们的边界
 *
 * 而这件事本来就不需要真实浏览器：`onErrorCaptured` 是 Vue 的公开 API，
 * 只要「子组件渲染抛错 → 边界显示出错页」这条链路成立，就是对的。
 * 单测能精确控制「抛什么错、哪个组件抛」，比注入稳定得多。
 *
 * ## 钉住的三条
 *
 * 1. 子组件抛错 → 显示出错页（**不是白屏**）
 * 2. 出错页带 route + 组件名（没有这两条，日志里只有一句 TypeError）
 * 3. 「返回工作台」能清掉错误状态
 */

import { mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";
import { defineComponent, h, type Component } from "vue";
import { createMemoryHistory, createRouter } from "vue-router";

import ElementPlus from "element-plus";

import App from "@/App.vue";

/** 一个渲染时必定抛错的组件。 */
const Exploder = defineComponent({
  name: "Exploder",
  render() {
    // 模拟最常见的真实崩溃形态：数据是 undefined 却按对象/数组用
    const data = undefined as unknown as { items: string[] };
    return h("div", data.items.map((item) => item));
  },
});

/** 正常页面。 */
const Fine = defineComponent({
  name: "FinePage",
  render() {
    return h("div", { class: "fine-page" }, "正常内容");
  },
});

function makeRouter(component: Component) {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "home", component: Fine, meta: { title: "工作台" } },
      { path: "/boom", name: "boom", component, meta: { title: "会炸的页" } },
    ],
  });
}

async function mountAt(path: string, component: Component = Exploder) {
  const router = makeRouter(component);
  await router.push(path);
  await router.isReady();
  const wrapper = mount(App, {
    global: { plugins: [router, ElementPlus] },
  });
  // 让路由组件完成首次渲染
  await wrapper.vm.$nextTick();
  await new Promise((resolve) => setTimeout(resolve, 0));
  await wrapper.vm.$nextTick();
  return wrapper;
}

describe("App 错误边界", () => {
  it("子组件渲染抛错时显示出错页，而不是白屏", async () => {
    // 边界会 console.error 上报，测试里静音（断言在别处）
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});

    const wrapper = await mountAt("/boom");

    const boundary = wrapper.find(".boundary");
    expect(boundary.exists()).toBe(true);
    // 出错页有标题 —— 「白屏」的定义是什么都没有
    expect(wrapper.find(".boundary__title").text()).toContain("没能正常显示");

    wrapper.unmount();
    spy.mockRestore();
  });

  it("出错页带上 route 与组件名（可定位）", async () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});

    const wrapper = await mountAt("/boom");

    const values = wrapper.findAll(".boundary__meta dd").map((node) => node.text());
    // 三条：出错的页面 / 组件 / 错误信息
    expect(values[0]).toBe("/boom");
    expect(values[1]).toBe("Exploder");
    expect(values[2]).toContain("items");

    // 上报里也要有这两条 —— 只有一句 TypeError 等于没上报
    const reported = spy.mock.calls.map((call) => String(call[0])).join("\n");
    expect(reported).toContain("route=/boom");
    expect(reported).toContain("component=Exploder");

    wrapper.unmount();
    spy.mockRestore();
  });

  it("点「返回工作台」后恢复，正常页面能渲染", async () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});

    const wrapper = await mountAt("/boom");
    expect(wrapper.find(".boundary").exists()).toBe(true);

    const buttons = wrapper.findAll(".boundary__actions button");
    // 第一个是「返回工作台」
    await buttons[0].trigger("click");
    await new Promise((resolve) => setTimeout(resolve, 0));
    await wrapper.vm.$nextTick();

    expect(wrapper.find(".boundary").exists()).toBe(false);
    expect(wrapper.find(".fine-page").exists()).toBe(true);

    wrapper.unmount();
    spy.mockRestore();
  });

  it("正常页面不显示出错页（边界不该误报）", async () => {
    const wrapper = await mountAt("/", Fine);

    expect(wrapper.find(".boundary").exists()).toBe(false);
    expect(wrapper.find(".fine-page").exists()).toBe(true);

    wrapper.unmount();
  });

  it("边界返回 false：错误不再冒泡到 app.config.errorHandler（避免重复上报）", async () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    const handler = vi.fn();

    const router = makeRouter(Exploder);
    await router.push("/boom");
    await router.isReady();

    const wrapper = mount(App, {
      global: {
        plugins: [router, ElementPlus],
        config: { errorHandler: handler },
      },
    });
    await wrapper.vm.$nextTick();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(wrapper.find(".boundary").exists()).toBe(true);
    // 边界已处理，不该再走全局 handler
    expect(handler).not.toHaveBeenCalled();

    wrapper.unmount();
    spy.mockRestore();
  });
});
