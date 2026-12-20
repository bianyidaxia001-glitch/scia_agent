<script setup lang="ts">
/**
 * IDR 详情抽屉（2026-11-22 从 `IdeaView.vue` 拆出，含四维评分雷达图）。
 *
 * 全页最长的一块（189 行模板）：工具条 + 信息表 + 四维评分 + 我的论证 +
 * 正文七段 + 相关文献表 + 反馈表 + 推送记录。
 *
 * ## 为什么雷达图跟着一起搬
 *
 * `radarOption` 的数据来自「当前这条 IDR 的四项分数」，只有详情用得到。
 * 留在父组件的话，父组件要为一张看不见的图维持 `useECharts`，
 * `v-if` 切换时还要管实例生命周期 —— 搬进来后都由组件自己负责。
 *
 * ## 状态归属
 *
 * `myArg` / `feedbacks` / `pushes` 仍归父组件（打开详情时一起拉取），这里只读；
 * 改动走 `emit('save-arg')`。唯一例外是三个输入框：它们直接写 props 对象的属性 ——
 * 传进来的是父组件的 `reactive`，改属性等价于改同一个对象，不必为每个字走一趟 emit。
 */
import { computed, ref } from "vue";

import {
  CHART_COLORS,
  CHART_TEXT_STYLE,
  CHART_TOOLTIP,
  useECharts,
  type EChartsCoreOption,
} from "@/composables/useECharts";
import {
  IDEA_CHANNEL_LABELS,
  IDEA_PUSH_STATUS_LABELS,
  IDEA_SCORE_LABELS,
  IDEA_STATUS_LABELS,
  IDEA_STATUS_TAG_TYPES,
} from "@/constants/labels";
import type { Idea, IdeaFeedback, IdeaPush, IdeaRelatedDoc } from "@/types/api";
import { GRID_LINE_COLOR, hexToRgba } from "@/utils/chart-theme";
import { formatDateTime } from "@/utils/format";
import { pct, scoreColor, scoreTagStyle } from "@/utils/ideaScore";
import IdeaScoreReasons from "@/components/IdeaScoreReasons.vue";

const visible = defineModel<boolean>({ required: true });

const props = defineProps<{
  idea: Idea | null;
  /** 我的论证（三格手写区），父组件的 reactive 对象 */
  myArg: { why: string; how: string; reject: string };
  /** 已填几格（0–3），父组件算好传进来 */
  myArgFilled: number;
  feedbacks: IdeaFeedback[];
  pushes: IdeaPush[];
}>();

const emit = defineEmits<{
  (e: "publish"): void;
  (e: "edit"): void;
  (e: "favorite"): void;
  (e: "feedback"): void;
  (e: "verdict"): void;
  (e: "plan"): void;
  (e: "export", format: "markdown" | "json"): void;
  (e: "remove"): void;
  (e: "save-arg"): void;
}>();


  const scoreRows = computed<{ key: string; label: string; value: number }[]>(() => {
    const idea = props.idea;
    if (idea === null) {
      return [];
    }
    return [
      { key: "novelty", label: IDEA_SCORE_LABELS.novelty, value: idea.score_novelty },
      { key: "feasibility", label: IDEA_SCORE_LABELS.feasibility, value: idea.score_feasibility },
      { key: "impact", label: IDEA_SCORE_LABELS.impact, value: idea.score_impact },
      { key: "compliance", label: IDEA_SCORE_LABELS.compliance, value: idea.score_compliance },
    ];
  });

  const radarRef = ref<HTMLElement | null>(null);

  const radarOption = computed<EChartsCoreOption | null>(() => {
    const rows = scoreRows.value;
    if (rows.length === 0) {
      return null;
    }
    return {
      color: CHART_COLORS,
      tooltip: { ...CHART_TOOLTIP, trigger: "item" },
      radar: {
        center: ["50%", "52%"],
        radius: "68%",
        splitNumber: 4,
        axisName: { ...CHART_TEXT_STYLE, fontSize: 12 },
        /* 雷达的"网"与直角坐标的分割线同属一档灰。这里保持**实线**：
           多边形的网用虚线会断成一段段，看起来像图坏了。 */
        axisLine: { lineStyle: { color: GRID_LINE_COLOR } },
        splitLine: { lineStyle: { color: GRID_LINE_COLOR } },
        splitArea: { areaStyle: { color: ["#ffffff", "#fbfcfd"] } },
        indicator: rows.map((item) => ({ name: item.label, max: 1, min: 0 })),
      },
      series: [
        {
          type: "radar",
          symbolSize: 5,
          /* 四维点不常显：常显会被读成"四个独立数据"，而这是同一份评分的四个维度 */
          showSymbol: false,
          lineStyle: { width: 2, color: CHART_COLORS[0] },
          itemStyle: { color: CHART_COLORS[0] },
          areaStyle: { color: hexToRgba(CHART_COLORS[0], 0.08) },
          data: [
            {
              value: rows.map((item) => Number(item.value.toFixed(3))),
              name: "四维评分",
            },
          ],
        },
      ],
    };
  });

  const reasonText = computed<string>(() => {
    const reason = props.idea?.score_reason;
    if (reason === null || reason === undefined) {
      return "—";
    }
    return JSON.stringify(reason, null, 2);
  });

  useECharts(radarRef, radarOption, undefined, "雷达图：研究方案的四维评分（新颖性/可行性/影响力/合规性）");
</script>

<template>
    <el-drawer v-model="visible" title="研究方案详情" size="62%">
      <div v-if="idea">
        <div class="toolbar" style="margin-bottom: 12px">
          <el-button type="primary" size="small" :disabled="idea.status === 'published'" @click="emit('publish')">
            发布并推送
          </el-button>
          <el-button size="small" @click="emit('edit')">人工修订</el-button>
          <el-button size="small" @click="emit('favorite')">收藏 / 取消收藏</el-button>
          <el-button size="small" @click="emit('feedback')">评分与评论</el-button>
          <el-button size="small" type="success" plain @click="emit('verdict')">评价这条研究方案</el-button>
          <el-button size="small" type="warning" plain @click="emit('plan')">转实验方案</el-button>
          <el-button size="small" @click="emit('export', 'markdown')">导出 Markdown</el-button>
          <el-button size="small" @click="emit('export', 'json')">导出 JSON</el-button>
          <el-button size="small" type="danger" plain @click="emit('remove')">删除</el-button>
        </div>

        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="标题" :span="3">{{ idea.title }}</el-descriptions-item>
          <el-descriptions-item label="分类">{{ idea.category ?? "未分类" }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag :type="IDEA_STATUS_TAG_TYPES[idea.status]" size="small">
              {{ IDEA_STATUS_LABELS[idea.status] }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="创建者">{{ idea.owner_display_name ?? "—" }}</el-descriptions-item>
          <el-descriptions-item label="标签" :span="3">
            <el-tag v-for="tag in idea.tags" :key="tag" size="small" style="margin-right: 4px">{{ tag }}</el-tag>
            <span v-if="idea.tags.length === 0">无</span>
          </el-descriptions-item>
          <el-descriptions-item label="模型">{{ idea.model ?? "—" }}</el-descriptions-item>
          <el-descriptions-item label="提示词版本">{{ idea.prompt_version ?? "—" }}</el-descriptions-item>
          <el-descriptions-item label="耗时">
            {{ idea.generation_ms === null ? "—" : `${idea.generation_ms} ms` }}
          </el-descriptions-item>
          <el-descriptions-item label="创建时间">
            {{ formatDateTime(idea.created_at) }}
          </el-descriptions-item>
          <el-descriptions-item v-if="idea.error" label="错误" :span="3">
            <span class="danger-text">{{ idea.error }}</span>
          </el-descriptions-item>
        </el-descriptions>

        <el-divider content-position="left">可解释评分</el-divider>
        <div class="score-panel">
          <div ref="radarRef" class="score-radar" />
          <div class="score-grid">
            <div v-for="item in scoreRows" :key="item.key" class="score-item">
              <span class="score-label">{{ item.label }}</span>
              <el-progress :percentage="Math.round(item.value * 100)" :color="scoreColor(item.value)" :stroke-width="12" />
            </div>
          </div>
        </div>
        <div class="toolbar" style="margin: 8px 0">
          <span class="hint">综合评分（四维加权）：</span>
          <el-tag :style="scoreTagStyle(idea.score_total)" size="small">{{ pct(idea.score_total) }}</el-tag>
        </div>
        <!-- I3-2（2026-12-20）：原来这里是把 score_reason 原样 JSON.stringify 的 1100 字 <pre>，
             用户看不懂。现在换成与卡片展开同一份可读解释（utils/ideaReason）；原始 JSON 折进 details 备查。 -->
        <IdeaScoreReasons :idea="idea" />
        <details class="reason-raw">
          <summary>原始评分数据（JSON）</summary>
          <pre class="reason">{{ reasonText }}</pre>
        </details>

        <!-- 我的论证：三格手写区。刻意放在系统评分之后、IDR 正文之前 ——
             先看系统怎么评，再写自己的判断，对比最直接。
             视觉上与上面的评分面板完全分开（虚线框 + 浅底），
             因为它是「我的主张」，不是模型生成的第四段文字。 -->
        <el-divider content-position="left">
          我的论证
          <span class="myarg__progress">{{ myArgFilled }}/3</span>
        </el-divider>
        <div class="myarg">
          <p class="myarg__hint">
            系统评分只是参考。你自己的判断写在这里，存在本机浏览器 —— 换设备看不到。
          </p>

          <label class="myarg__item">
            <span class="myarg__label">我的理由</span>
            <span class="myarg__sub">这个方向为什么值得做</span>
            <el-input
              v-model="myArg.why"
              type="textarea"
              :rows="2"
              maxlength="500"
              placeholder="别写「有创新性」，写具体新在哪里"
              @change="emit('save-arg')"
            />
          </label>

          <label class="myarg__item">
            <span class="myarg__label">怎么验证</span>
            <span class="myarg__sub">用什么实验或数据能证明它</span>
            <el-input
              v-model="myArg.how"
              type="textarea"
              :rows="2"
              maxlength="500"
              placeholder="数据从哪来、和什么做对比、看到什么算成立"
              @change="emit('save-arg')"
            />
          </label>

          <label class="myarg__item">
            <span class="myarg__label">为什么否掉它</span>
            <span class="myarg__sub">什么情况下我会放弃这个方向</span>
            <el-input
              v-model="myArg.reject"
              type="textarea"
              :rows="2"
              maxlength="500"
              placeholder="先把判断标准钉住，免得越写越相信自己"
              @change="emit('save-arg')"
            />
          </label>
        </div>

        <el-divider content-position="left">方案正文</el-divider>
        <div class="section" v-if="idea.summary"><h4>概述</h4><p>{{ idea.summary }}</p></div>
        <div class="section" v-if="idea.problem"><h4>问题</h4><p>{{ idea.problem }}</p></div>
        <div class="section" v-if="idea.method"><h4>方法</h4><p>{{ idea.method }}</p></div>
        <div class="section" v-if="idea.innovation"><h4>创新点</h4><p>{{ idea.innovation }}</p></div>
        <div class="section" v-if="idea.feasibility"><h4>可行性</h4><p>{{ idea.feasibility }}</p></div>
        <div class="section" v-if="idea.resources"><h4>资源需求</h4><p>{{ idea.resources }}</p></div>
        <div class="section" v-if="idea.risks"><h4>风险</h4><p>{{ idea.risks }}</p></div>

        <el-divider content-position="left">相关文献（可溯源片段）</el-divider>
        <el-table :data="idea.related_docs" size="small">
          <el-table-column label="引用键" width="180">
            <template #default="{ row }">
              <span class="mono">{{ (row as IdeaRelatedDoc).citation_key ?? "—" }}</span>
            </template>
          </el-table-column>
          <el-table-column label="字符区间" width="130">
            <template #default="{ row }">
              <span class="mono">
                {{ (row as IdeaRelatedDoc).char_start ?? "—" }}–{{ (row as IdeaRelatedDoc).char_end ?? "—" }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="片段" min-width="280">
            <template #default="{ row }">{{ (row as IdeaRelatedDoc).snippet ?? "—" }}</template>
          </el-table-column>
          <template #empty>无关联片段</template>
        </el-table>

        <el-divider content-position="left">反馈（{{ feedbacks.length }}）</el-divider>
        <el-table :data="feedbacks" size="small">
          <el-table-column label="评价人" width="120">
            <template #default="{ row }">{{ (row as IdeaFeedback).user_display_name ?? "—" }}</template>
          </el-table-column>
          <el-table-column label="收藏" width="70">
            <template #default="{ row }">{{ (row as IdeaFeedback).is_favorite ? "是" : "否" }}</template>
          </el-table-column>
          <el-table-column align="right" label="评分" width="70">
            <template #default="{ row }">{{ (row as IdeaFeedback).rating ?? "—" }}</template>
          </el-table-column>
          <el-table-column label="评论" min-width="220">
            <template #default="{ row }">{{ (row as IdeaFeedback).comment ?? "—" }}</template>
          </el-table-column>
          <el-table-column label="更新时间" width="170">
            <template #default="{ row }">{{ formatDateTime((row as IdeaFeedback).updated_at) }}</template>
          </el-table-column>
          <template #empty><EmptyState compact description="还没有反馈" hint="提交评审后，评审意见会显示在这里" /></template>
        </el-table>

        <el-divider content-position="left">推送记录（{{ pushes.length }}）</el-divider>
        <el-table :data="pushes" size="small">
          <el-table-column label="通道" width="90">
            <template #default="{ row }">
              {{ IDEA_CHANNEL_LABELS[(row as IdeaPush).channel] ?? (row as IdeaPush).channel }}
            </template>
          </el-table-column>
          <el-table-column label="结果" width="100">
            <template #default="{ row }">
              {{ IDEA_PUSH_STATUS_LABELS[(row as IdeaPush).status] ?? (row as IdeaPush).status }}
            </template>
          </el-table-column>
          <el-table-column label="按哪些标签推送" min-width="160">
            <template #default="{ row }">
              <el-tag v-for="tag in (row as IdeaPush).matched_tags" :key="tag" size="small" style="margin-right: 4px">
                {{ tag }}
              </el-tag>
              <span v-if="(row as IdeaPush).matched_tags.length === 0">—</span>
            </template>
          </el-table-column>
          <el-table-column label="原因" min-width="180">
            <template #default="{ row }">{{ (row as IdeaPush).reason ?? "—" }}</template>
          </el-table-column>
          <el-table-column label="时间" width="170">
            <template #default="{ row }">{{ formatDateTime((row as IdeaPush).created_at) }}</template>
          </el-table-column>
          <template #empty>尚未发布或未匹配到订阅</template>
        </el-table>
      </div>
    </el-drawer>
</template>

<style scoped>
/**
 * IDR 创新点演绎页的样式（2026-11-22 从 IdeaView.vue 的 <style scoped> 外置）。
 *
 * scoped 语义不变（无 `v-bind()`，`:deep()` 照旧生效）。
 */

/* ---- 我的论证（线 B P1）----
   与系统评分分离：虚线边 + 浅底，读起来是「我在写」，不是「系统在说」。 */
.myarg__progress {
  margin-left: 6px;
  font-size: 11px;
  font-weight: 500;
  color: var(--scia-text-muted);
  font-variant-numeric: tabular-nums;
}


.myarg {
  padding: var(--scia-space-3);
  margin-bottom: var(--scia-space-3);
  background: var(--scia-surface-subtle);
  border: 1px dashed var(--scia-border);
  border-radius: var(--scia-radius);
}


.myarg__hint {
  margin: 0 0 var(--scia-space-3);
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--scia-text-muted);
}


.myarg__item {
  display: block;
  margin-bottom: var(--scia-space-3);
}


.myarg__item:last-child {
  margin-bottom: 0;
}


.myarg__label {
  display: block;
  font-size: var(--scia-fs-xs);
  font-weight: 600;
  color: var(--scia-text-title);
}


.myarg__sub {
  display: block;
  margin: 1px 0 5px;
  font-size: 11px;
  color: var(--scia-text-muted);
}


.hint {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}


.mono {
  font-family: "Consolas", "Courier New", monospace;
  font-size: 11.5px;
}


.danger-text {
  color: var(--scia-tone-red-fg);
}


/* ---- 空状态：线性文档图标 + 14px 灰字，上下留白 48px ---- */

.score-panel {
  display: grid;
  grid-template-columns: 260px minmax(0, 1fr);
  gap: 24px;
  align-items: center;
}


/* 雷达图容器：固定高度，ECharts 按容器尺寸自适应 */
.score-radar {
  width: 100%;
  height: 220px;
}


.score-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(220px, 1fr));
  gap: 12px 24px;
}


.score-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}


.score-label {
  font-size: 11.5px;
  color: var(--scia-text-body);
}


.reason-raw {
  margin-top: 10px;
}

.reason-raw > summary {
  cursor: pointer;
  font-size: 11.5px;
  color: var(--scia-text-muted);
  user-select: none;
}

.reason-raw[open] > summary {
  margin-bottom: 6px;
}

.reason {
  margin: 0;
  padding: 12px 16px;
  background: var(--scia-surface-sunken);
  border-radius: var(--r-0, 0);
  font-size: 11.5px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 220px;
  overflow: auto;
}
</style>
