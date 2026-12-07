import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";

/**
 * 图库选择器（B5-30）。
 *
 * ## 为什么值得单独测
 *
 * 这个组件是「图库」第一个真实消费方 —— 没有它，图库就是「存进去却没人能选」
 * 的半成品（本项目最典型的缺陷：做了但接不上）。
 *
 * 三处容易错、且**错了不报错**：
 *
 * 1. **超限时静默不响应**：用户点第 11 张没反应，会以为点坏了；
 * 2. **已用的图还能再选**：拼图里会出现两个 `(a)`；
 * 3. **blob URL 不释放**：一页 24 张，翻几次页内存就涨几十 MB，
 *    而且没有任何报错。
 */

const FIGURES = [
  { id: "f1", title: "熔池形貌", source: "chart", chart_kind: "bar", filename: "a.png", size: 100, width: 2102, height: 1182, dpi: 300, width_mm: 178, project_id: null, note: null, created_at: "2026-12-06T10:00:00Z", updated_at: "2026-12-06T10:00:00Z" },
  { id: "f2", title: "残余应力", source: "composite", chart_kind: null, filename: "b.png", size: 200, width: 800, height: 600, dpi: 300, width_mm: 68, project_id: null, note: "给第三章", created_at: "2026-12-06T09:00:00Z", updated_at: "2026-12-06T09:00:00Z" },
  { id: "f3", title: "第三张", source: "upload", chart_kind: null, filename: "c.png", size: 300, width: null, height: null, dpi: null, width_mm: null, project_id: null, note: null, created_at: "2026-12-06T08:00:00Z", updated_at: "2026-12-06T08:00:00Z" },
];

const listFigures = vi.fn();
const fetchFigureBlob = vi.fn();

vi.mock("@/api/figures", () => ({
  apiListFigures: (...args: unknown[]) => listFigures(...args),
  apiFetchFigureBlob: (...args: unknown[]) => fetchFigureBlob(...args),
}));

import FigureLibraryPicker from "@/components/figure/FigureLibraryPicker.vue";

const STUBS = {
  "el-dialog": {
    // el-dialog 默认 teleport 到 body，测试里就地渲染更好断言
    template: '<div v-if="modelValue" class="dialog"><slot /><slot name="footer" /></div>',
    props: ["modelValue", "title", "width"],
    emits: ["update:modelValue", "closed"],
  },
  "el-button": {
    template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>',
    props: ["disabled", "loading", "size", "type"],
  },
  "el-input": {
    template: '<input :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />',
    props: ["modelValue", "size", "placeholder", "clearable"],
    emits: ["update:modelValue", "clear"],
  },
};

function mountPicker(props: Record<string, unknown> = {}) {
  return mount(FigureLibraryPicker, {
    props: { modelValue: true, max: 10, excludedIds: [], ...props },
    global: { stubs: STUBS },
  });
}

describe("FigureLibraryPicker", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listFigures.mockResolvedValue({ items: FIGURES, total: 3, page: 1, page_size: 24 });
    // 每张图都返回一个假 blob；jsdom 没有 URL.createObjectURL，桩掉它
    fetchFigureBlob.mockResolvedValue(new Blob(["x"], { type: "image/png" }));
    globalThis.URL.createObjectURL = vi.fn(() => "blob:fake");
    globalThis.URL.revokeObjectURL = vi.fn();
  });

  it("打开时加载并渲染条目", async () => {
    const wrapper = mountPicker();
    await flushPromises();
    expect(listFigures).toHaveBeenCalledTimes(1);
    expect(wrapper.findAll(".lib-pick__item")).toHaveLength(3);
  });

  it("点选后计数变化，再点取消", async () => {
    const wrapper = mountPicker();
    await flushPromises();
    const items = wrapper.findAll(".lib-pick__item");
    await items[0].trigger("click");
    expect(wrapper.find(".lib-pick__picked").text()).toContain("已选 1");
    await items[0].trigger("click");
    expect(wrapper.find(".lib-pick__picked").text()).toContain("已选 0");
  });

  it("超过 max 时不再增选，且给出提示", async () => {
    // 上限 2，点第 3 张不该进去（也不能静默 —— 会有 toast，这里只断言状态）
    const wrapper = mountPicker({ max: 2 });
    await flushPromises();
    const items = wrapper.findAll(".lib-pick__item");
    await items[0].trigger("click");
    await items[1].trigger("click");
    await items[2].trigger("click");
    expect(wrapper.find(".lib-pick__picked").text()).toContain("已选 2");
  });

  it("已用的图不可选（拼图里会出现两个 (a)）", async () => {
    const wrapper = mountPicker({ excludedIds: ["f1"] });
    await flushPromises();
    const items = wrapper.findAll(".lib-pick__item");
    expect(items[0].classes()).toContain("is-off");
    await items[0].trigger("click");
    expect(wrapper.find(".lib-pick__picked").text()).toContain("已选 0");
  });

  it("确认时 emit 选中的完整条目（父组件要靠 id 去取字节）", async () => {
    const wrapper = mountPicker();
    await flushPromises();
    await wrapper.findAll(".lib-pick__item")[1].trigger("click");
    // 底部「加入」按钮
    const confirmBtn = wrapper.findAll("button").find((b) => b.text().includes("加入（"));
    expect(confirmBtn).toBeTruthy();
    await confirmBtn!.trigger("click");
    const emitted = wrapper.emitted("confirm");
    expect(emitted).toBeTruthy();
    const picked = emitted![0][0] as typeof FIGURES;
    expect(picked).toHaveLength(1);
    expect(picked[0].id).toBe("f2");
    expect(picked[0].title).toBe("残余应力");
  });

  it("没选任何图时确认按钮不可点", async () => {
    const wrapper = mountPicker();
    await flushPromises();
    const confirmBtn = wrapper.findAll("button").find((b) => b.text().includes("加入（"));
    expect(confirmBtn!.attributes("disabled")).toBeDefined();
  });

  it("空图库给出去哪存图的提示（不是空白页）", async () => {
    listFigures.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 24 });
    const wrapper = mountPicker();
    await flushPromises();
    expect(wrapper.find(".lib-pick__empty").text()).toContain("数据图表");
  });

  it("加载失败时显示错误而不是假装空", async () => {
    // `messageOf` 优先用真实错误信息（比「加载图库失败」更有信息量），
    // 没有 message 时才回落到兜底文案 —— 所以这里断言真实文案
    listFigures.mockRejectedValue(new Error("网络断了"));
    const wrapper = mountPicker();
    await flushPromises();
    expect(wrapper.find(".lib-pick__error").text()).toContain("网络断了");
  });

  it("单张缩略图取不到不影响其余条目", async () => {
    // 文件缺失时那一张留空缩略图，但列表仍可点选 —— 用户至少知道「这张在库里」
    fetchFigureBlob.mockImplementation((id: string) =>
      id === "f2" ? Promise.reject(new Error("缺失")) : Promise.resolve(new Blob(["x"])),
    );
    const wrapper = mountPicker();
    await flushPromises();
    expect(wrapper.findAll(".lib-pick__item")).toHaveLength(3);
    expect(wrapper.findAll(".lib-pick__nothumb").length).toBe(1);
  });

  it("关闭时释放全部 blob URL（不释放会占几十 MB 且不报错）", async () => {
    const wrapper = mountPicker();
    await flushPromises();
    const revoked = globalThis.URL.revokeObjectURL as unknown as ReturnType<typeof vi.fn>;
    expect(revoked).not.toHaveBeenCalled();
    // 模拟对话框关闭后触发 released
    (wrapper.vm as unknown as { releaseAll: () => void }).releaseAll();
    expect(revoked.mock.calls.length).toBeGreaterThanOrEqual(3);
  });
});
