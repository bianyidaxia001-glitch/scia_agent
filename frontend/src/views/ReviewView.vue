/**
 * 【二期功能 · 暂无入口】（2026-11-17 标注）
 *
 * 本页前端完整、后端可用、有测试，但**菜单里没有入口**，只能直接敲 URL 进。
 * 定位见 `AGENTS.md` 的「二期功能」小节：
 * 保留代码但不补样式、不纳入回归、汇报时不主动提。
 * 要给入口之前先确认方向还要不要 —— 这类页面都是早期需求的产物。
 */
<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, nextTick, onMounted, reactive, ref } from "vue";

import { ApiRequestError } from "@/api/http";
import { useRequestGuard } from "@/composables/useRequestGuard";
import { apiRagCapabilities, apiRagSearch, apiReindexDocument } from "@/api/rag";
import {
  apiDeleteReview,
  apiExportReview,
  apiGenerateReview,
  apiGetReview,
  apiListReviews,
  apiModelStatus,
} from "@/api/reviews";
import { apiListDocuments } from "@/api/library";
import type {
  ChunkHit,
  DocumentItem,
  ModelStatus,
  RagCapability,
  Review,
  ReviewCitation,
  ReviewDetail,
  SectionCheck,
} from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { saveBlob, stampedFilename } from "@/utils/download";

import EmptyState from "@/components/EmptyState.vue";
import TermTip from "@/components/TermTip.vue";
/** 对比表行（模板中用于类型收敛）。 */
interface ComparisonRow {
  index: number;
  cells: string[];
}

const comparisonRows = computed<ComparisonRow[]>(() => {
  const rows = detail.value?.comparison_table?.rows ?? [];
  return rows.map((cells, index) => ({ index, cells }));
});

const capability = ref<RagCapability | null>(null);
const modelStatus = ref<ModelStatus | null>(null);

const searchQuery = reactive<{ query: string; limit: number; tag: string; year: number | undefined }>({
  query: "扫描速度 致密度",
  limit: 5,
  tag: "",
  year: undefined,
});
const searchLoading = ref(false);
const hits = ref<ChunkHit[]>([]);

const documents = ref<DocumentItem[]>([]);
const documentsLoading = ref(false);

const genForm = reactive<{
  topic: string;
  tag: string;
  year: number | undefined;
  max_documents: number;
  max_chunks: number;
}>({
  topic: "激光选区熔化工艺参数对致密度的影响",
  tag: "",
  year: undefined,
  max_documents: 10,
  max_chunks: 12,
});
const generating = ref(false);

const reviews = ref<Review[]>([]);
const reviewRowsEnter = ref(false);
const reviewTotal = ref(0);
const reviewLoading = ref(false);
const reviewQuery = reactive<{ status: string; mine: boolean; page: number; page_size: number }>({
  status: "",
  mine: true,
  page: 1,
  page_size: 10,
});
const detail = ref<ReviewDetail | null>(null);

async function loadCapabilities(): Promise<void> {
  try {
    capability.value = await apiRagCapabilities();
    modelStatus.value = await apiModelStatus();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载能力说明失败");
  }
}

async function loadDocuments(): Promise<void> {
  documentsLoading.value = true;
  try {
    const page = await apiListDocuments({ page: 1, page_size: 20 });
    documents.value = page.items;
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载文献失败");
  } finally {
    documentsLoading.value = false;
  }
}

const searchGuard = useRequestGuard();

async function runSearch(): Promise<void> {
  if (searchQuery.query.trim() === "") {
    ElMessage.warning("请输入检索词");
    return;
  }
  const token = searchGuard.next();
  searchLoading.value = true;
  try {
    const result = await apiRagSearch({
      query: searchQuery.query,
      limit: searchQuery.limit,
      tag: searchQuery.tag || null,
      year: searchQuery.year ?? null,
    });
    // 连续调整检索条件时，旧请求的命中不该覆盖新结果
    if (!searchGuard.isCurrent(token)) {
      return;
    }
    hits.value = result.items;
    ElMessage.success(`命中 ${result.total} 个片段（检索后端：${result.backend}）`);
  } catch (error) {
    if (!searchGuard.isCurrent(token)) {
      return;
    }
    ElMessage.error(error instanceof ApiRequestError ? error.message : "检索失败");
  } finally {
    if (searchGuard.isCurrent(token)) {
      searchLoading.value = false;
    }
  }
}

async function reindex(document: DocumentItem): Promise<void> {
  try {
    const result = await apiReindexDocument(document.id);
    ElMessage.success(`${document.title}：${result.message}`);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "重建分块失败");
  }
}

/** C-2：把综述导出为 Word 或 LaTeX 片段。 */
async function exportReview(review: Review, format: "docx" | "latex"): Promise<void> {
  try {
    const blob = await apiExportReview(review.id, format);
    const extension = format === "docx" ? "docx" : "tex";
    saveBlob(blob, stampedFilename(`综述-${review.title}`, extension));
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "导出失败");
  }
}

const reviewsGuard = useRequestGuard();

async function loadReviews(): Promise<void> {
  const token = reviewsGuard.next();
  reviewLoading.value = true;
  try {
    const page = await apiListReviews(reviewQuery);
    // 只采纳最后一次发起的响应，避免连点状态筛选时旧数据覆盖新结果
    if (!reviewsGuard.isCurrent(token)) {
      return;
    }
    reviews.value = page.items;
    reviewTotal.value = page.total;
  } catch (error) {
    if (!reviewsGuard.isCurrent(token)) {
      return;
    }
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载综述失败");
  } finally {
    if (reviewsGuard.isCurrent(token)) {
      reviewLoading.value = false;
      await nextTick();
      reviewRowsEnter.value = true;
      window.setTimeout(() => {
        reviewRowsEnter.value = false;
      }, 700);
    }
  }
}

async function generate(): Promise<void> {
  if (genForm.topic.trim().length < 2) {
    ElMessage.warning("请填写综述主题");
    return;
  }
  generating.value = true;
  try {
    const result = await apiGenerateReview({
      topic: genForm.topic,
      tag: genForm.tag || null,
      year: genForm.year ?? null,
      max_documents: genForm.max_documents,
      max_chunks: genForm.max_chunks,
    });
    detail.value = result;
    ElMessage.success(
      `已生成综述，耗时 ${result.generation_ms} ms；引用可溯源率 ${formatRate(result.traceable_rate)}`,
    );
    void loadReviews();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "生成综述失败");
  } finally {
    generating.value = false;
  }
}

async function openDetail(review: Review): Promise<void> {
  try {
    detail.value = await apiGetReview(review.id);
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "加载综述详情失败");
  }
}

async function remove(review: Review): Promise<void> {
  try {
    await ElMessageBox.confirm(`确认删除综述《${review.title}》？`, "删除确认", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await apiDeleteReview(review.id);
    if (detail.value?.id === review.id) {
      detail.value = null;
    }
    ElMessage.success("已删除");
    void loadReviews();
  } catch (error) {
    ElMessage.error(error instanceof ApiRequestError ? error.message : "删除失败");
  }
}

function formatRate(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

/** 可溯源率的标签颜色：≥95% 视为达标（与需求指标一致）。 */
function rateTagType(value: number | null): "success" | "warning" | "info" {
  if (value === null) {
    return "info";
  }
  return value >= 0.95 ? "success" : "warning";
}

function statusLabel(status: string): string {
  return status === "completed" ? "已完成" : status === "failed" ? "失败" : "生成中";
}

function statusType(status: string): "success" | "danger" | "info" {
  return status === "completed" ? "success" : status === "failed" ? "danger" : "info";
}

onMounted(() => {
  // 能力、文献列表、综述列表三路并发
  void Promise.all([loadCapabilities(), loadDocuments(), loadReviews()]);
});
</script>

<template>
  <div>
    <el-card class="page-card">
      <p class="page-desc">
        综述内容由「文献分块 + 片段检索 + 大模型生成」构成，每个论断都必须标注来源片段编号，
        生成后由系统逐条核对引用是否可溯源，无法溯源的部分会明确标出供人工复核。
      </p>
      <el-alert
        v-if="capability"
        :title="capability.notes"
        :type="capability.hybrid_search ? 'success' : 'warning'"
        show-icon
        :closable="false"
      />
      <el-descriptions :column="4" border size="small" style="margin-top: 12px">
        <el-descriptions-item label="检索后端">{{ capability?.backend ?? "—" }}</el-descriptions-item>
        <el-descriptions-item>
          <!-- 术语按钮放 label 格里、**不包住 label 文字**：包住会把「分块大小」变成按钮内容，
               点标签就弹定义，与"看数值"这个真实意图打架。 -->
          <template #label>分块大小 <TermTip term="chunk" variant="icon" /></template>
          {{ capability?.chunk_size ?? "—" }} 字符
        </el-descriptions-item>
        <el-descriptions-item label="分块重叠">{{ capability?.chunk_overlap ?? "—" }} 字符</el-descriptions-item>
        <el-descriptions-item label="提示词版本">{{ modelStatus?.prompt_version ?? "—" }}</el-descriptions-item>
        <el-descriptions-item label="大模型">
          <el-tag :type="modelStatus?.llm_configured ? 'success' : 'danger'" size="small">
            {{ modelStatus?.llm_configured ? (modelStatus?.model ?? "已配置") : "未配置" }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="说明" :span="3">
          {{ modelStatus?.message ?? "—" }}
        </el-descriptions-item>
      </el-descriptions>
    </el-card>

    <el-card class="page-card">
      <div class="toolbar" style="margin-bottom: 12px">
        <span class="card-title">片段检索预览</span>
        <el-input v-model="searchQuery.query" placeholder="检索词（中英文均可）" style="width: 260px" clearable />
        <el-input v-model="searchQuery.tag" placeholder="标签" style="width: 120px" clearable />
        <el-input-number v-model="searchQuery.year" :min="1800" :max="2100" controls-position="right" placeholder="年份" style="width: 130px" />
        <el-button type="primary" size="small" :loading="searchLoading" @click="runSearch">检索</el-button>
      </div>

      <el-table :data="hits" size="small">
        <el-table-column label="引用键" width="200">
          <template #default="{ row }"><span class="mono">{{ (row as ChunkHit).citation_key }}</span></template>
        </el-table-column>
        <el-table-column label="文献" min-width="220">
          <template #default="{ row }">
            <div>{{ (row as ChunkHit).document_title }}</div>
            <div class="hint">
              {{ (row as ChunkHit).authors.join("、") || "作者未知" }}｜{{ (row as ChunkHit).year ?? "—" }}｜
              {{ (row as ChunkHit).venue ?? "—" }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="命中片段" min-width="320">
          <template #default="{ row }">{{ (row as ChunkHit).snippet }}</template>
        </el-table-column>
        <el-table-column label="字符区间" width="130">
          <template #default="{ row }">
            <span class="mono">{{ (row as ChunkHit).char_start }}–{{ (row as ChunkHit).char_end }}</span>
          </template>
        </el-table-column>
        <el-table-column align="right" label="得分" width="80">
          <template #default="{ row }">{{ (row as ChunkHit).score }}</template>
        </el-table-column>
        <el-table-column label="命中词" min-width="150">
          <template #default="{ row }">
            <el-tag v-for="term in (row as ChunkHit).matched_terms" :key="term" size="small" style="margin-right: 4px">
              {{ term }}
            </el-tag>
          </template>
        </el-table-column>
        <template #empty><EmptyState compact description="输入检索词后点击「检索」" /></template>
      </el-table>

      <el-divider />
      <div class="toolbar">
        <span class="hint">文献分块（引用定位的最小单位）：</span>
        <el-button size="small" :loading="documentsLoading" @click="loadDocuments">刷新文献</el-button>
      </div>
      <el-table v-loading="documentsLoading" :data="documents" size="small">
        <el-table-column label="标题" min-width="260">
          <template #default="{ row }">{{ (row as DocumentItem).title }}</template>
        </el-table-column>
        <el-table-column align="right" label="年份" width="80">
          <template #default="{ row }">{{ (row as DocumentItem).year ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="来源" width="120">
          <template #default="{ row }">{{ (row as DocumentItem).source_type }}</template>
        </el-table-column>
        <el-table-column label="操作" width="120">
          <template #default="{ row }">
            <el-button link type="primary" @click="reindex(row as DocumentItem)">重建分块</el-button>
          </template>
        </el-table-column>
        <template #empty><EmptyState compact description="文献库暂无数据" /></template>
      </el-table>
    </el-card>

    <el-card class="page-card">
      <h3 class="card-title">生成文献综述</h3>
      <el-form :inline="true">
        <el-form-item label="主题">
          <el-input v-model="genForm.topic" style="width: 320px" />
        </el-form-item>
        <el-form-item label="标签">
          <el-input v-model="genForm.tag" style="width: 120px" clearable />
        </el-form-item>
        <el-form-item label="年份">
          <el-input-number v-model="genForm.year" :min="1800" :max="2100" controls-position="right" style="width: 130px" />
        </el-form-item>
        <el-form-item label="最多文献">
          <el-input-number v-model="genForm.max_documents" :min="1" :max="100" controls-position="right" style="width: 120px" />
        </el-form-item>
        <el-form-item label="最多片段">
          <el-input-number v-model="genForm.max_chunks" :min="1" :max="100" controls-position="right" style="width: 120px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="generating" @click="generate">生成综述</el-button>
        </el-form-item>
      </el-form>

      <div class="toolbar" style="margin-bottom: 12px">
        <span class="card-title">综述列表</span>
        <el-select v-model="reviewQuery.status"
            aria-label="按综述状态筛选" placeholder="全部状态" clearable style="width: 140px" @change="loadReviews">
          <el-option label="已完成" value="completed" />
          <el-option label="失败" value="failed" />
        </el-select>
        <el-checkbox v-model="reviewQuery.mine" @change="loadReviews">仅看我的</el-checkbox>
        <el-button size="small" :loading="reviewLoading" @click="loadReviews">刷新</el-button>
      </div>

      <el-table v-loading="reviewLoading" class="table-clickable fade-in" :data="reviews" size="small" @row-click="openDetail">
        <el-table-column label="标题" min-width="260">
          <template #default="{ row }">{{ (row as Review).title }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="statusType((row as Review).status)" size="small">
              {{ statusLabel((row as Review).status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="文献/片段" width="110">
          <template #default="{ row }">
            {{ (row as Review).document_count }} / {{ (row as Review).chunk_count }}
          </template>
        </el-table-column>
        <el-table-column label="可溯源率" width="100">
          <template #default="{ row }">
            <el-tag :type="rateTagType((row as Review).traceable_rate)" size="small">
              {{ formatRate((row as Review).traceable_rate) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="引用(可溯源/总)" width="140">
          <template #default="{ row }">
            {{ (row as Review).citation_traceable }} / {{ (row as Review).citation_total }}
          </template>
        </el-table-column>
        <el-table-column label="模型" width="130">
          <template #default="{ row }">{{ (row as Review).model ?? "—" }}</template>
        </el-table-column>
        <el-table-column label="耗时" width="90">
          <template #default="{ row }">
            {{ (row as Review).generation_ms === null ? "—" : (row as Review).generation_ms + " ms" }}
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="160">
          <template #default="{ row }">{{ formatDateTime((row as Review).created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="exportReview(row as Review, 'docx')">
              Word
            </el-button>
            <el-button link type="primary" @click.stop="exportReview(row as Review, 'latex')">
              LaTeX
            </el-button>
            <el-button link type="danger" @click.stop="remove(row as Review)">删除</el-button>
          </template>
        </el-table-column>
        <template #empty><EmptyState compact description="还没有综述" /></template>
      </el-table>

      <div class="pagination">
        <el-pagination
          v-model:current-page="reviewQuery.page"
          :page-size="reviewQuery.page_size"
          :total="reviewTotal"
          layout="total, prev, pager, next"
          background
          @current-change="loadReviews"
        />
      </div>
    </el-card>

    <el-card v-if="detail" class="page-card">
      <div class="toolbar" style="margin-bottom: 12px">
        <span class="card-title">{{ detail.title }}</span>
        <el-tag :type="statusType(detail.status)" size="small">{{ statusLabel(detail.status) }}</el-tag>
        <span class="hint">
          模型 {{ detail.model ?? "—" }}｜提示词 {{ detail.prompt_version ?? "—" }}｜
          检索模式 {{ detail.retrieval_mode === "fallback_first_chunks" ? "按序取块（主题词未命中）" : "按主题检索" }}
        </span>
      </div>

      <el-alert
        v-if="detail.status === 'failed'"
        :title="`生成失败：${detail.error ?? '未知原因'}`"
        type="error"
        show-icon
        :closable="false"
      />

      <template v-else>
        <el-alert
          :title="`引用校验：共 ${detail.citation_check?.total_citations ?? 0} 处引用，可溯源 ${detail.citation_check?.traceable_citations ?? 0} 处，可溯源率 ${formatRate(detail.traceable_rate)}；不可溯源章节 ${detail.citation_check?.untraceable_sections ?? 0} 个`"
          :type="(detail.traceable_rate ?? 0) >= 0.95 ? 'success' : 'warning'"
          show-icon
          :closable="false"
        />

        <el-divider content-position="left">章节</el-divider>
        <div v-for="section in detail.sections" :key="section.heading" class="section">
          <h4>{{ section.heading }}</h4>
          <p>{{ section.content }}</p>
          <div>
            <el-tag v-for="key in section.citations" :key="key" size="small" type="info" style="margin-right: 4px">
              {{ key }}
            </el-tag>
          </div>
        </div>

        <el-divider content-position="left">引用校验明细</el-divider>
        <el-table :data="detail.citation_check?.sections ?? []" size="small">
          <el-table-column prop="heading" label="章节" min-width="160" />
          <el-table-column label="引用键" min-width="160">
            <template #default="{ row }">{{ (row as SectionCheck).citation_keys.join("、") || "—" }}</template>
          </el-table-column>
          <el-table-column label="有效引用" min-width="140">
            <template #default="{ row }">{{ (row as SectionCheck).valid_keys.join("、") || "—" }}</template>
          </el-table-column>
          <el-table-column label="支撑度" width="100">
            <template #default="{ row }">{{ formatRate((row as SectionCheck).support_ratio) }}</template>
          </el-table-column>
          <el-table-column label="是否可溯源" width="110">
            <template #default="{ row }">
              <el-tag :type="(row as SectionCheck).traceable ? 'success' : 'danger'" size="small">
                {{ (row as SectionCheck).traceable ? "可溯源" : "需复核" }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="未支撑词（示例）" min-width="200">
            <template #default="{ row }">
              {{ (row as SectionCheck).unsupported_terms.join("、") || "—" }}
            </template>
          </el-table-column>
          <template #empty><EmptyState compact description="无章节级校验结果" /></template>
        </el-table>

        <template v-if="detail.comparison_table">
          <el-divider content-position="left">对比表</el-divider>
          <el-table :data="comparisonRows" size="small">
            <el-table-column
              v-for="(column, columnIndex) in detail.comparison_table.columns ?? []"
              :key="columnIndex"
              :label="column"
            >
              <template #default="{ row }">{{ (row as ComparisonRow).cells[columnIndex] ?? "—" }}</template>
            </el-table-column>
            <template #empty><EmptyState compact description="模型未返回对比表" /></template>
          </el-table>
        </template>

        <template v-if="detail.timeline.length > 0">
          <el-divider content-position="left">时间线</el-divider>
          <el-timeline>
            <el-timeline-item
              v-for="(item, index) in detail.timeline"
              :key="index"
              :timestamp="String(item.year ?? '—')"
            >
              {{ item.event ?? item.description ?? "—" }}
            </el-timeline-item>
          </el-timeline>
        </template>

        <template v-if="detail.research_gaps.length > 0">
          <el-divider content-position="left">研究空白</el-divider>
          <ul>
            <li v-for="(gap, index) in detail.research_gaps" :key="index">{{ gap }}</li>
          </ul>
        </template>

        <el-divider content-position="left">引用列表（可定位到原文片段）</el-divider>
        <el-table :data="detail.citations" size="small">
          <el-table-column prop="key" label="编号" width="70" />
          <el-table-column label="文献" min-width="220">
            <template #default="{ row }">
              <div>{{ (row as ReviewCitation).document_title }}</div>
              <div class="hint">
                {{ (row as ReviewCitation).authors.join("、") || "作者未知" }}｜
                {{ (row as ReviewCitation).year ?? "—" }}｜{{ (row as ReviewCitation).venue ?? "—" }}
              </div>
            </template>
          </el-table-column>
          <el-table-column label="块序号" width="90">
            <template #default="{ row }">#{{ (row as ReviewCitation).chunk_index }}</template>
          </el-table-column>
          <el-table-column label="字符区间" width="130">
            <template #default="{ row }">
              <span class="mono">
                {{ (row as ReviewCitation).char_start }}–{{ (row as ReviewCitation).char_end }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="引用片段" min-width="320">
            <template #default="{ row }">{{ (row as ReviewCitation).snippet }}</template>
          </el-table-column>
          <template #empty><EmptyState compact description="无引用" /></template>
        </el-table>
      </template>
    </el-card>
  </div>
</template>

<style scoped>
.hint {
  font-size: 12px;
  color: var(--scia-text-muted);
}

.mono {
  font-family: Consolas, "Courier New", monospace;
  font-size: 12px;
}

.section {
  margin-bottom: 12px;
}

.section h4 {
  margin: 0 0 4px;
  font-size: 14px;
}

.section p {
  margin: 0 0 6px;
  line-height: 1.7;
  white-space: pre-wrap;
}


</style>
