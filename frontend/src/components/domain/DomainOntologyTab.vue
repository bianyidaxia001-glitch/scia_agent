<script setup lang="ts">
/**
 * 领域知识 · 「本体词表」页签（S2-2 拆分，2026-11-22）。
 *
 * 材料 / 金融两套受控词表的全量展示。页签是 lazy 的 —— 点开时才挂载，
 * 所以 `onMounted` 里拉数据就等价于拆前父组件 `switchTab` 里的「首次切到
 * 本体页签才请求」，不用再往回抛事件。
 */
import EmptyState from "@/components/EmptyState.vue";
import { ElMessage } from "element-plus";
import { computed, onMounted, ref } from "vue";

import { apiDomainOntology, type OntologyOverview, type OntologyTerm } from "@/api/domain";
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

/**
 * 本体页签（B9-11）。
 *
 * 改造前这里是 `ref<"material" | "finance">`，模板里两个 `v-if` 硬编码分支 ——
 * 加第三个学科必须改模板。
 *
 * 现在从接口的 `ontologies` 数组生成：
 * - `lexicon` 类（有词典）：渲染词表折叠项，词表来自 `terms` / `finance.terms`
 * - `llm` 类（无词典，generic）：渲染「实体类型 + 谓词」表，因为它的内容不是词，
 *   而是「把任何学科的东西归到 6 类里」的定义
 *
 * 为什么两类要不同渲染：词表是「抽哪些词」，类型是「归哪些类」——
 * 强行统一会让人以为 generic 也有词典。
 */
type Section = {
  id: string;
  name: string;
  kind: "lexicon" | "llm";
  termTotal: number;
  /** lexicon 类：category -> 词条数组 */
  terms: Record<string, OntologyTerm[]>;
  /** category -> 中文名 */
  labels: Record<string, string>;
  isFallback: boolean;
  count: number;
  statsText: string;
  entityTypes: { id: string; label: string; description: string }[];
  predicates: {
    id: string;
    label: string;
    description: string;
    subject_types: string[];
    object_types: string[];
  }[];
};

const sections = computed<Section[]>(() => {
  const list = ontology.value?.ontologies;
  if (!list || list.length === 0) {
    // 老接口没有 ontologies 字段时，退回原来两套的渲染方式，
    // 保证「后端没升级」也不会白屏
    return [
      legacySection("material", "材料本体", ontology.value?.terms, materialTermTotal.value, CATEGORY_LABELS, materialStatsText.value),
      legacySection("finance", "金融本体", ontology.value?.finance?.terms, financeTermTotal.value, FINANCE_CATEGORY_LABELS, financeStatsText.value),
    ];
  }
  return list.map((item) => {
    // 词表按本体 id 取：additive 用顶层 terms，corporate_finance 用 finance.terms
    let terms: Record<string, OntologyTerm[]> = {};
    let labels: Record<string, string> = {};
    if (item.id === "additive") {
      terms = ontology.value?.terms ?? {};
      labels = CATEGORY_LABELS;
    } else if (item.id === "corporate_finance") {
      terms = ontology.value?.finance?.terms ?? {};
      labels = FINANCE_CATEGORY_LABELS;
    }
    const termTotal = Object.values(terms).reduce((sum, l) => sum + l.length, 0);
    return {
      id: item.id,
      name: item.name,
      kind: item.extractor_kind,
      termTotal,
      terms,
      labels,
      isFallback: item.is_fallback,
      count: item.is_fallback ? item.entity_types.length : termTotal,
      statsText: item.is_fallback
        ? `${item.entity_types.length} 类实体 · ${item.predicates.length} 个谓词`
        : Object.entries(terms)
            .map(([k, v]) => `${labels[k] ?? k}:${v.length}`)
            .join("　"),
      entityTypes: item.entity_types,
      predicates: item.predicates,
    };
  });
});

function legacySection(
  id: string,
  name: string,
  terms: Record<string, OntologyTerm[]> | undefined,
  total: number,
  labels: Record<string, string>,
  statsText: string,
): Section {
  return {
    id,
    name,
    kind: "lexicon",
    termTotal: total,
    terms: terms ?? {},
    labels,
    isFallback: false,
    count: total,
    statsText,
    entityTypes: [],
    predicates: [],
  };
}

const ontologyTab = ref<string>("");

/** 当前页签的那一套。找不到时取第一个 —— 比返回 undefined 少一堆空判断。 */
const currentSection = computed<Section | null>(() => {
  const list = sections.value;
  if (list.length === 0) return null;
  return list.find((s) => s.id === ontologyTab.value) ?? list[0];
});

/** 材料侧词量摘要。与 financeStatsText 对称 —— 两个都要，
 *  因为 `sections` 里每套本体要有自己的摘要串（不能依赖当前选中的是哪个页签）。 */
const materialStatsText = computed(() => {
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

function asTerm(row: unknown): OntologyTerm {
  return row as OntologyTerm;
}

onMounted(async () => {
  await loadOntology();
});
</script>
<template>
  <el-card class="page-card" shadow="never">
    <!-- 一次只显示一套：十几个折叠项堆在一起会顶出屏幕。
         页签按接口返回的本体列表生成（B9-11），加学科不用改模板。 -->
    <div class="ontology-switch">
      <el-radio-group v-model="ontologyTab" size="small">
        <el-radio-button v-for="sec in sections" :key="sec.id" :value="sec.id">
          {{ sec.name }}（{{ sec.count }}{{ sec.kind === "llm" ? " 类" : " 条" }}）
        </el-radio-button>
      </el-radio-group>
      <span class="hint">{{ currentSection?.statsText ?? "…" }}</span>
    </div>

    <!-- 词典类：渲染词表折叠项 -->
    <template v-if="currentSection && currentSection.kind === 'lexicon'">
      <p class="hint" style="margin-bottom: 10px">
        {{ currentSection.name }}受控词表全量内容（供核对抽取覆盖范围）
      </p>
      <el-collapse v-if="Object.keys(currentSection.terms).length > 0">
        <el-collapse-item
          v-for="(terms, category) in currentSection.terms"
          :key="category"
          :title="`${currentSection.labels[category] ?? category}（${terms.length}）`"
          :name="`${currentSection.id}-${category}`"
        >
          <el-table :data="terms" size="small">
            <!-- 空态（L3-4）：术语表由「领域分析」产出，空着说明还没跑过分析 -->
            <template #empty>
              <EmptyState
                compact
                description="还没有规范术语"
                hint="先在上面跑一次领域分析，抽取出的术语与别名会在这里汇总，供后续统一叫法。"
              />
            </template>
            <el-table-column label="规范名" prop="canonical" width="180" />
            <el-table-column label="别名（中英）" min-width="300">
              <template #default="{ row }">
                <el-tag
                  v-for="alias in asTerm(row).aliases"
                  :key="alias"
                  size="small"
                  style="margin-right: 4px"
                >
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

    <!-- 模型类（generic）：它的内容不是词，是「把任何学科的东西归到这几类」的定义。
         所以渲染实体类型与谓词 —— 否则会让人以为它也有词典。 -->
    <template v-else-if="currentSection">
      <p class="hint" style="margin-bottom: 10px">
        {{ currentSection.name }}本体：无词典，靠模型按下列定义抽取。
        {{ currentSection.isFallback ? "未注册学科走这一套。" : "" }}
      </p>
      <h3 class="hint" style="margin: 8px 0 6px">
        实体类型（{{ currentSection.entityTypes.length }}）
      </h3>
      <el-table :data="currentSection.entityTypes" size="small">
        <el-table-column label="标识" prop="id" width="150" />
        <el-table-column label="名称" prop="label" width="110" />
        <el-table-column label="判定标准（什么算这一类）" prop="description" min-width="300" />
      </el-table>
      <h3 class="hint" style="margin: 12px 0 6px">
        关系谓词（{{ currentSection.predicates.length }}）
      </h3>
      <el-table :data="currentSection.predicates" size="small">
        <el-table-column label="标识" prop="id" width="110" />
        <el-table-column label="名称" prop="label" width="90" />
        <el-table-column label="含义" prop="description" min-width="200" />
        <el-table-column label="源 → 目标" width="240">
          <template #default="{ row }">
            {{ row.subject_types.join("/") }} → {{ row.object_types.join("/") }}
          </template>
        </el-table-column>
      </el-table>
    </template>

    <p v-else class="hint">加载中…</p>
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
