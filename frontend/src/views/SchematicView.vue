<!--
  科研示意图（C3 工程原理图 / C4 建筑图）。

  ## 这个页面解决什么问题

  需求方要求「工程专业的能画正儿八经的工程图，建筑专业的能画建筑相关的图」。
  ECharts 是数据可视化库，画不了管路与剖面；引入 fabric.js 做自由画板
  至少 1–2 天，交付期不够。所以走「模板 + 填文字」：
  结构固定、文字可改、导出 SVG/PNG 保真。

  ## 三条技术约束

  1. **用户文字必须转义**。模板是本地常量可以信任，但槽位里的用户输入
     要经过 escapeXml，否则一个 `&` 就让整张图画不出来（SVG 是 XML，
     非法字符会让浏览器整份文档解析失败，表现为白屏 + 含糊的 parse error）。
  2. **导出 PNG 用 2 倍尺寸**。1 倍在 Word 里放大就糊，论文插图一般要
     300 dpi 以上；2 倍（1920×1080）是折中，够用。
  3. **不能用 foreignObject 做自动换行**。它最省事，但导出 PNG 时
     （svg → Image → canvas）部分浏览器不会渲染它，导出结果是空白框。
     改为按字符宽度手动折行 + tspan。
-->
<template>
  <div class="sch">
    <div class="sch__overview">
      <div class="ov-item">
        <span class="ov-item__label">模板</span>
        <span class="ov-item__value">{{ SCHEMATIC_TEMPLATES.length }} 套</span>
      </div>
      <div class="ov-item">
        <span class="ov-item__label">当前</span>
        <span class="ov-item__value ov-item__value--sm">{{ template.name }}</span>
      </div>
      <div class="ov-item">
        <span class="ov-item__label">画布</span>
        <span class="ov-item__value ov-item__value--sm">{{ CANVAS_W }} × {{ CANVAS_H }}</span>
      </div>
      <div class="ov-item ov-item--grow">
        <span class="ov-item__hint">模板结构固定、文字可改；导出的 SVG 是矢量，插进 Word／PPT 不会糊</span>
      </div>
      <div class="ov-actions">
        <el-button size="small" @click="resetValues">恢复默认文字</el-button>
        <el-button size="small" @click="exportSvg">导出 SVG</el-button>
        <el-button size="small" type="primary" @click="exportPng">导出 PNG</el-button>
      </div>
    </div>

    <div class="sch__body">
      <aside class="sch__left">
        <div v-for="entry in grouped" :key="entry.group" class="sch__group">
          <p class="sch__group-title">{{ entry.group }}</p>
          <button
            v-for="item in entry.items"
            :key="item.id"
            type="button"
            class="tpl"
            :class="{ 'tpl--active': item.id === templateId }"
            @click="templateId = item.id"
          >
            <span class="tpl__name">{{ item.name }}</span>
            <span class="tpl__hint">{{ item.hint }}</span>
          </button>
        </div>
      </aside>

      <section class="sch__mid">
        <div class="sch__canvas" v-html="previewSvg" />

        <!-- 画布按 16:9 定高，中间列比它高出一截。空着不如放用法 ——
             但不要写成营销文案，写「导出后怎么用」这种真正会查的信息。 -->
        <div class="sch__usage">
          <p class="usage__title">导出后怎么用</p>
          <ul class="usage__list">
            <li>
              <strong>SVG</strong>：矢量，插进 Word 后可以右键「编辑图片」继续改文字和线条，
              放大不糊。适合还要调整的图。
            </li>
            <li>
              <strong>PNG</strong>：1920×1080，白底。适合直接截图贴 PPT，或投稿系统只收位图时用。
            </li>
            <li>
              <strong>改结构</strong>：模板的构图是固定的。要加减方框或改箭头走向，
              导出 SVG 后用 Inkscape（免费）打开编辑，比在网页里做自由画板靠谱。
            </li>
            <li>
              <strong>配色</strong>：主色只在一处强调。整张图都上色反而看不出重点，
              论文插图的惯例是黑白为主、单色强调。
            </li>
          </ul>
        </div>
      </section>

      <aside class="sch__right">
        <div class="panel__head">
          <span class="panel__title">文字</span>
          <span class="panel__hint">共 {{ template.slots.length }} 个字段</span>
        </div>
        <div class="fields">
          <label v-for="slot in template.slots" :key="slot.key" class="field">
            <span class="field__label">{{ slot.label }}</span>
            <el-input
              :model-value="values[slot.key] ?? slot.value"
              :type="(slot.maxLines ?? 0) > 1 || slot.width > 300 ? 'textarea' : 'text'"
              :autosize="{ minRows: 1, maxRows: 3 }"
              :maxlength="slot.width > 300 ? 80 : 40"
              size="small"
              @update:model-value="(v: string) => setValue(slot.key, v)"
            />
          </label>
        </div>

        <div class="panel__head panel__head--sub">
          <span class="panel__title">配色</span>
        </div>
        <el-radio-group v-model="accentIndex" size="small" class="accents">
          <el-radio-button v-for="(item, index) in ACCENTS" :key="item.name" :value="index">
            {{ item.name }}
          </el-radio-button>
        </el-radio-group>

        <div class="panel__head panel__head--sub">
          <span class="panel__title">说明</span>
        </div>
        <p class="panel__note">
          主色只用在「关键步骤／关键层／中介变量」这一处强调。
          全部元素都上色反而不突出重点 —— 论文插图的惯例是
          <strong>黑白为主、单色强调</strong>。
        </p>
      </aside>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";

import { ElMessage } from "element-plus";

import {
  CANVAS_H,
  CANVAS_W,
  SCHEMATIC_GROUPS,
  SCHEMATIC_TEMPLATES,
  type SchematicTemplate,
} from "@/constants/schematics";
import { saveBlob, stampedFilename } from "@/utils/download";
import { buildSvg, defaultValues } from "@/utils/schematic";

const ACCENTS = [
  { name: "学术蓝", color: "#2563eb" },
  { name: "沉稳灰", color: "#334155" },
  { name: "暖橙", color: "#ea580c" },
  { name: "森绿", color: "#15803d" },
  { name: "紫灰", color: "#7c3aed" },
];

const templateId = ref<string>(SCHEMATIC_TEMPLATES[0].id);
const accentIndex = ref(0);

const template = computed<SchematicTemplate>(
  () =>
    SCHEMATIC_TEMPLATES.find((item) => item.id === templateId.value) ??
    SCHEMATIC_TEMPLATES[0],
);

/** 各模板的字段值。切模板时若没有记录就按默认值铺一份。 */
const valuesByTemplate = ref<Record<string, Record<string, string>>>({});

watch(
  template,
  (next) => {
    if (!valuesByTemplate.value[next.id]) {
      valuesByTemplate.value[next.id] = defaultValues(next);
    }
  },
  { immediate: true },
);

const values = computed<Record<string, string>>(
  () => valuesByTemplate.value[template.value.id] ?? {},
);

const grouped = computed(() =>
  SCHEMATIC_GROUPS.map((group) => ({
    group,
    items: SCHEMATIC_TEMPLATES.filter((item) => item.group === group),
  })).filter((entry) => entry.items.length > 0),
);

/* ---------------------------------------------------------------- 渲染 */

/** 渲染参数集中在这里，预览与导出都调同一个 buildSvg。 */
function render(scale: number): string {
  return buildSvg({
    template: template.value,
    values: values.value,
    accent: ACCENTS[accentIndex.value].color,
    scale,
  });
}

/** 预览：宽度交给 CSS，高度按比例自适应。 */
const previewSvg = computed(() => {
  const full = render(1);
  // 预览让 CSS 控制尺寸，所以去掉固定宽高（保留 viewBox 才能等比缩放）
  return full.replace(
    `width="${CANVAS_W}" height="${CANVAS_H}"`,
    'width="100%" height="100%"',
  );
});

/* ---------------------------------------------------------------- 导出 */

function fileName(ext: string): string {
  return stampedFilename(template.value.name, ext);
}

function exportSvg(): void {
  try {
    const svg = render(2);
    saveBlob(new Blob([svg], { type: "image/svg+xml;charset=utf-8" }), fileName("svg"));
    ElMessage.success("已导出 SVG（矢量，可无损缩放）");
  } catch (error) {
    ElMessage.error(`导出失败：${String(error)}`);
  }
}

async function exportPng(): Promise<void> {
  try {
    const scale = 2;
    const svg = render(scale);
    const url = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;

    const image = await new Promise<HTMLImageElement>((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error("SVG 转图片失败"));
      img.src = url;
    });

    const canvas = document.createElement("canvas");
    canvas.width = CANVAS_W * scale;
    canvas.height = CANVAS_H * scale;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("无法创建画布");
    // 白底：透明背景插进深色背景的 PPT 几乎看不见
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);

    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, "image/png"),
    );
    if (!blob) throw new Error("画布导出为空");
    saveBlob(blob, fileName("png"));
    ElMessage.success(`已导出 PNG（${canvas.width}×${canvas.height}）`);
  } catch (error) {
    ElMessage.error(`导出失败：${String(error)}`);
  }
}

function resetValues(): void {
  valuesByTemplate.value[template.value.id] = defaultValues(template.value);
  ElMessage.success("已恢复模板默认文字");
}

function setValue(key: string, next: string): void {
  const current = valuesByTemplate.value[template.value.id];
  if (current) current[key] = next;
}
</script>

<style scoped>
.sch {
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: 100%;
  min-height: 0;
}

/* ---- 顶部概览条 ---- */
.sch__overview {
  display: flex;
  align-items: center;
  gap: 22px;
  padding: 0 14px;
  height: 52px;
  flex: 0 0 auto;
  background: var(--scia-surface);
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
}

.ov-item {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.ov-item--grow {
  flex: 1 1 auto;
  min-width: 0;
}

.ov-item__label {
  font-size: 11.5px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.ov-item__value {
  font-size: 17px;
  font-weight: 600;
  color: var(--scia-text, var(--scia-text-title));
}

.ov-item__value--sm {
  font-size: 11.5px;
  font-weight: 500;
}

.ov-item__hint {
  font-size: 11.5px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ov-actions {
  display: flex;
  gap: 8px;
  flex: 0 0 auto;
}

/* ---- 三栏 ---- */
.sch__body {
  display: grid;
  grid-template-columns: 188px minmax(0, 1fr) 278px;
  gap: 10px;
  flex: 1 1 auto;
  min-height: 0;
}

.sch__left,
.sch__right {
  background: var(--scia-surface);
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  overflow-y: auto;
  min-height: 0;
}

.sch__left {
  padding: 8px;
}

.sch__group + .sch__group {
  margin-top: 7px;
}

.sch__group-title {
  margin: 0 0 5px;
  padding-left: 4px;
  font-size: 11px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
  letter-spacing: 0.4px;
}

.tpl {
  display: flex;
  flex-direction: column;
  gap: 1px;
  width: 100%;
  padding: 5px 8px;
  margin-bottom: 3px;
  border: 1px solid transparent;
  border-radius: var(--r-0, 0);
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}

/* 悬停底：原来用 --scia-fill（纸 #f7f7f4 / 蓝 #f7f9fb），对白底只有 1.06:1 ——
   verify:interact 判「HOVER-WEAK：背景变了但几乎看不出」。改 --hover-wash（1.16:1）。 */
.tpl:hover {
  background: var(--hover-wash);
}

.tpl--active {
  background: var(--scia-primary-soft);
  border-color: var(--scia-primary-border);
}

/* 选中卡悬停：底色保持（那是「已选中」），加一圈主色描边当反馈。
   原来没有这条 —— 选中卡成了整列里唯一悬停无反应的一张（HOVER-NONE）。 */
.tpl--active:hover {
  border-color: var(--scia-primary);
  box-shadow: 0 0 0 1px var(--scia-primary);
}

.tpl__name {
  font-size: 11.5px;
  color: var(--scia-text, var(--scia-text-title));
}

.tpl--active .tpl__name {
  color: var(--scia-primary-dark);
  font-weight: 600;
}

.tpl__hint {
  font-size: 11px;
  line-height: 1.3;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

/* ---- 中间画布 ---- */
.sch__mid {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 0;
  min-width: 0;
}

.sch__canvas {
  /* 不拉伸：16:9 的画布在 700px 宽下只有 394px 高，写成 flex:1 会
     把卡片撑到 700 高，上下各留 150 空白，看起来像「图没加载出来」。
     按内容定高，剩余空间交给下面的用法卡片。 */
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 12px;
  background: var(--scia-surface);
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
  overflow: hidden;
}

/* SVG 铺满宽度、高度按 viewBox 比例自动算。
   早先同时写 width:100% + height:100%，浏览器会以「先满足的那个约束」缩放，
   实测结果是只用了一半宽度、四周留白 —— 看起来像「画布没撑开」。
   改成 width:100% + height:auto，再让 max-height 兜住超高的情况。 */
.sch__canvas :deep(svg) {
  width: 100%;
  height: auto;
  max-height: 100%;
}

.sch__usage {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 12px 14px;
  background: var(--scia-surface);
  border: 1px solid var(--scia-border, var(--scia-border));
  border-radius: var(--r-0, 0);
}

.usage__title {
  margin: 0 0 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text, var(--scia-text-title));
}

.usage__list {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.usage__list li {
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--scia-text-secondary, var(--scia-text-body));
}

.usage__list strong {
  color: var(--scia-text, var(--scia-text-title));
  font-weight: 600;
}

/* ---- 右栏 ---- */
.sch__right {
  padding: 10px 12px;
}

.panel__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 6px;
}

.panel__head--sub {
  margin-top: 14px;
}

.panel__title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--scia-text, var(--scia-text-title));
}

.panel__hint {
  font-size: 11px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.fields {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.field__label {
  font-size: 11px;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.accents {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.panel__note {
  margin: 0;
  font-size: 11px;
  line-height: 1.65;
  color: var(--scia-text-tertiary, var(--scia-text-muted));
}

.panel__note strong {
  color: var(--scia-text-secondary, var(--scia-text-body));
}

/* ---- 窄屏：三栏退回单列 ---- */
@media (max-width: 1180px) {
  .sch__body {
    grid-template-columns: 168px minmax(0, 1fr);
  }

  .sch__right {
    grid-column: 1 / -1;
    max-height: 240px;
  }
}

@media (max-width: 860px) {
  .sch__overview {
    height: auto;
    padding: 8px 12px;
    flex-wrap: wrap;
    gap: 10px;
  }

  .sch__body {
    grid-template-columns: 1fr;
  }

  .sch__left {
    max-height: 160px;
  }

  .sch__canvas {
    min-height: 260px;
  }
}
</style>
