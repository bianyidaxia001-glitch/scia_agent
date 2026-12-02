<script setup lang="ts">
/**
 * 领域知识 · 「本体词表」页签（S2-2 拆分，2026-11-22）。
 *
 * 材料 / 金融两套受控词表的全量展示。页签是 lazy 的 —— 点开时才挂载，
 * 所以 `onMounted` 里拉数据就等价于拆前父组件 `switchTab` 里的「首次切到
 * 本体页签才请求」，不用再往回抛事件。
 */
import { ElMessage } from "element-plus";
import { computed, onMounted, ref } from "vue";

import { apiDomainOntology, type OntologyOverview } from "@/api/domain";
import { ApiRequestError } from "@/api/http";

function errMsg(error: unknown, fallback: string): string {
  return error instanceof ApiRequestError ? error.message : fallback;
}

const CATEGORY_LABELS: Record<string, string> = {
  parameters: "工艺参数",
  defects: "缺陷",
  materials: "材料",
  properties: "性能",
  processes: "工艺",
  atmospheres: "气氛/环境",
};

const FINANCE_CATEGORY_LABELS: Record<string, string> = {
  policies: "制度/政策",
  markets: "市场",
  subjects: "主体",
  outcomes: "结果变量",
  mechanisms: "机制",
  theories: "理论",
  methods: "方法",
};

// ---------------- 本体词表 ----------------

const ontology = ref<OntologyOverview | null>(null);

// 金融本体的两个派生展示值：总条数与各维度词量。
// 写在 computed 里而不是模板内联 —— 模板里连写两层 Object.entries 会难读且重复求值。
const financeTermTotal = computed(() => {
  const terms = ontology.value?.finance?.terms;
  if (!terms) return 0;
  return Object.values(terms).reduce((sum, list) => sum + list.length, 0);
});

const materialTermTotal = computed(() => {
  const terms = ontology.value?.terms;
  if (!terms) return 0;
  return Object.values(terms).reduce((sum, list) => sum + list.length, 0);
});

// 两套本体切换：一次只渲染一套，避免 13 个折叠项把页面顶出屏幕
const ontologyTab = ref<"material" | "finance">("material");

const ontologyStatsText = computed(() => {
  if (ontologyTab.value === "finance") return financeStatsText.value;
  const stats = ontology.value?.stats;
  if (!stats) return "…";
  return Object.entries(stats)
    .map(([k, v]) => `${CATEGORY_LABELS[k] ?? k}:${v}`)
    .join("　");
});

const financeStatsText = computed(() => {
  const stats = ontology.value?.finance?.stats;
  if (!stats) return "…";
  const labels = ontology.value?.finance?.entity_type_labels ?? {};
  return Object.entries(stats)
    .map(([key, value]) => `${labels[key] ?? key}:${value}`)
    .join("　");
});

async function loadOntology(): Promise<void> {
  try {
    ontology.value = await apiDomainOntology();
  } catch (error) {
    ElMessage.error(errMsg(error, "加载本体词表失败"));
  }
}

interface OntologyTerm {
  canonical: string;
  aliases: string[];
}

function asTerm(row: unknown): OntologyTerm {
  return row as OntologyTerm;
}

onMounted(async () => {
  await loadOntology();
});
</script>

<template>
        <el-card class="page-card" shadow="never">
          <!-- 两套本体并存，一次只显示一套：13 个折叠项堆在一起会顶出屏幕 -->
          <div class="ontology-switch">
            <el-radio-group v-model="ontologyTab" size="small">
              <el-radio-button value="material">材料本体（{{ materialTermTotal }} 条）</el-radio-button>
              <el-radio-button value="finance">金融本体（{{ financeTermTotal }} 条）</el-radio-button>
            </el-radio-group>
            <span class="hint">{{ ontologyStatsText }}</span>
          </div>

          <template v-if="ontologyTab === 'material'">
            <p class="hint" style="margin-bottom: 10px">
              受控词表全量内容（供核对抽取覆盖范围），覆盖 91 篇材料科学文献
            </p>
            <el-collapse v-if="ontology">
              <el-collapse-item
                v-for="(terms, category) in ontology.terms"
                :key="category"
                :title="`${CATEGORY_LABELS[category] ?? category}（${terms.length}）`"
                :name="category"
              >
                <el-table :data="terms" size="small">
                  <el-table-column label="规范名" prop="canonical" width="180" />
                  <el-table-column label="别名" min-width="300">
                    <template #default="{ row }">
                      <el-tag v-for="alias in asTerm(row).aliases" :key="alias" size="small" style="margin-right: 4px">
                        {{ alias }}
                      </el-tag>
                      <span v-if="asTerm(row).aliases.length === 0">—</span>
                    </template>
                  </el-table-column>
                </el-table>
              </el-collapse-item>
            </el-collapse>
            <p v-else class="hint">加载中…</p>
          </template>

          <template v-else>
            <p class="hint" style="margin-bottom: 10px">
              覆盖 106 篇金融经济文献。材料本体对这批文献抽出 0 个实体，所以单独建一套，
              按文献学科标签分流；结构与材料本体并行，互不干扰。
            </p>
            <el-collapse v-if="ontology?.finance">
              <el-collapse-item
                v-for="(terms, category) in ontology.finance.terms"
                :key="category"
                :title="`${FINANCE_CATEGORY_LABELS[category] ?? category}（${terms.length}）`"
                :name="`fin-${category}`"
              >
                <el-table :data="terms" size="small">
                  <el-table-column label="规范名" prop="canonical" width="180" />
                  <el-table-column label="别名（中英）" min-width="300">
                    <template #default="{ row }">
                      <el-tag v-for="alias in asTerm(row).aliases" :key="alias" size="small" style="margin-right: 4px">
                        {{ alias }}
                      </el-tag>
                      <span v-if="asTerm(row).aliases.length === 0">—</span>
                    </template>
                  </el-table-column>
                </el-table>
              </el-collapse-item>
            </el-collapse>
            <p v-else class="hint">加载中…</p>
          </template>
        </el-card>

</template>

<style scoped>
/* 公共原子样式：scoped 下子组件拿不到父组件的 data-v，必须各自复制一份；
   父组件 views/domain-view.css 里那份继续给页头 / 提示条用。 */
.hint {
  font-size: 11.5px;
  color: var(--scia-text-muted);
}

/* 本体词表切换条：左边切两套词表，右边一行词量摘要。
   ⚠️ 这条是拆分时的第三处「复合样式必须整块搬」——只搬 .hint 不够，
   .ontology-switch 的 display:flex 留在父组件里，子组件元素匹配不到，
   摘要那行就从右对齐掉到按钮后面（截图差 36192 像素）。 */
.ontology-switch {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}
</style>
