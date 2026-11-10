<script setup lang="ts">
/**
 * 示例笔记（G08 样板页）—— 给组员的参照物，不是业务功能。
 *
 * ## 这个页面示范什么
 *
 * 一个业务页面的最小完整形态：加载 → 空态 → 列表 → 新建 → 编辑 → 删除。
 * 照着这个骨架换成自己的字段，就能少踩项目里大部分的坑。
 *
 * ## 四条必须照抄的规矩
 *
 * 1. **加载中 / 空 / 有数据 是三态，不是两态。** 只写「空 or 有数据」的话，
 *    请求还在路上时会先闪一下「暂无数据」，看起来像出错了。
 * 2. **错误提示给中文，不给 `error.message` 原文。** 后端 500 的 message 是
 *    `Internal Server Error`，直接弹给用户等于没说。`messageOf()` 负责翻译。
 * 3. **删除必须二次确认。** 走 `ElMessageBox.confirm`，不要直接删。
 * 4. **乐观并发 / 覆盖问题**：这里没有版本号，因为笔记是单人编辑的低风险数据。
 *    如果做的是多人协作表（比如论文正文），一定要传版本号让后端比对，
 *    否则两个标签页同时编辑会互相覆盖（参考 PaperView 的 expected_revision）。
 */
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, reactive, ref } from "vue";

import {
  apiCreateDemoSample,
  apiDeleteDemoSample,
  apiListDemoSamples,
  apiUpdateDemoSample,
} from "@/api/demoSample";
import { ApiRequestError } from "@/api/http";
import EmptyState from "@/components/EmptyState.vue";
import type { DemoSample } from "@/types/demoSample";
import { formatDateTime } from "@/utils/format";

/* ---------------- 列表 ---------------- */
const items = ref<DemoSample[]>([]);
const loading = ref(false);
/** 首次加载完成前不显示空态，避免闪一下「暂无」 */
const loaded = ref(false);

/* ---------------- 编辑对话框 ---------------- */
const dialogVisible = ref(false);
const saving = ref(false);
/** 正在编辑的记录；null 表示新建 */
const editing = ref<DemoSample | null>(null);
const form = reactive({ title: "", content: "" });

const dialogTitle = computed(() => (editing.value ? "编辑笔记" : "新建笔记"));

/**
 * 把后端错误翻译成中文。
 *
 * 不直接显示 `error.message`：网络层抛的是 `Network Error`、
 * 500 抛的是 `Internal Server Error`，对用户零信息量。
 */
function messageOf(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    if (error.code === "DEMO_SAMPLE_NOT_FOUND") {
      return "这条笔记不存在，可能已被删除，请刷新列表";
    }
    return error.message || fallback;
  }
  if (error instanceof Error) return error.message || fallback;
  return fallback;
}

async function loadItems(): Promise<void> {
  loading.value = true;
  try {
    items.value = await apiListDemoSamples();
  } catch (error) {
    ElMessage.error(messageOf(error, "加载笔记列表失败"));
  } finally {
    loading.value = false;
    loaded.value = true;
  }
}

function openCreate(): void {
  editing.value = null;
  form.title = "";
  form.content = "";
  dialogVisible.value = true;
}

function openEdit(item: DemoSample): void {
  editing.value = item;
  form.title = item.title;
  form.content = item.content;
  dialogVisible.value = true;
}

async function submit(): Promise<void> {
  // 前端拦一次是为了体验（不用等往返），后端 schema 才是真正的防线
  if (!form.title.trim()) {
    ElMessage.warning("请填写标题");
    return;
  }
  saving.value = true;
  try {
    if (editing.value) {
      await apiUpdateDemoSample(editing.value.id, {
        title: form.title.trim(),
        content: form.content,
      });
      ElMessage.success("已保存");
    } else {
      await apiCreateDemoSample({
        title: form.title.trim(),
        content: form.content,
      });
      ElMessage.success("已创建");
    }
    dialogVisible.value = false;
    await loadItems();
  } catch (error) {
    ElMessage.error(messageOf(error, "保存失败"));
  } finally {
    saving.value = false;
  }
}

async function removeItem(item: DemoSample): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除《${item.title}》吗？删除后无法恢复。`,
      "删除笔记",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    // 用户点了取消：不是错误，直接返回
    return;
  }
  try {
    await apiDeleteDemoSample(item.id);
    ElMessage.success("已删除");
    await loadItems();
  } catch (error) {
    ElMessage.error(messageOf(error, "删除失败"));
  }
}

onMounted(loadItems);
</script>

<template>
  <div class="demo-page">
    <header class="demo-head">
      <div>
        <h1 class="demo-head__title">示例笔记</h1>
        <p class="demo-head__note">
          这是给组员看的样板页，示范一个业务页面的完整分层。交付前可整体删除。
        </p>
      </div>
      <el-button type="primary" @click="openCreate">新建笔记</el-button>
    </header>

    <!-- 三态：加载中 / 空 / 有数据。
         注意 v-if 顺序：loading 优先，否则首次进入会闪空态。 -->
    <div v-loading="loading" class="demo-body">
      <EmptyState
        v-if="loaded && items.length === 0 && !loading"
        description="还没有笔记"
        hint="点右上角「新建笔记」，标题必填，正文可以之后再补。"
        tone="document"
      />

      <ul v-else-if="items.length > 0" class="demo-list">
        <li v-for="item in items" :key="item.id" class="demo-item">
          <div class="demo-item__main">
            <h2 class="demo-item__title">{{ item.title }}</h2>
            <p v-if="item.content" class="demo-item__content">{{ item.content }}</p>
            <p v-else class="demo-item__content demo-item__content--empty">
              还没有正文
            </p>
            <span class="demo-item__time">{{ formatDateTime(item.updated_at) }}</span>
          </div>
          <div class="demo-item__ops">
            <el-button link type="primary" size="small" @click="openEdit(item)">
              编辑
            </el-button>
            <el-button link type="danger" size="small" @click="removeItem(item)">
              删除
            </el-button>
          </div>
        </li>
      </ul>
    </div>

    <el-dialog v-model="dialogVisible" :title="dialogTitle" width="520px">
      <el-form label-width="64px">
        <el-form-item label="标题" required>
          <el-input
            v-model="form.title"
            placeholder="例：本周读的第三篇文献要点"
            maxlength="200"
            show-word-limit
          />
        </el-form-item>
        <el-form-item label="正文">
          <el-input
            v-model="form.content"
            type="textarea"
            :autosize="{ minRows: 6, maxRows: 16 }"
            placeholder="可以留空，之后再补"
            maxlength="20000"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.demo-page {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  padding: 20px 24px;
  gap: 16px;
}

.demo-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-shrink: 0;
  /* 窄屏时标题和按钮并排放不下，允许换行而不是把标题挤成竖排 */
  flex-wrap: wrap;
}

.demo-head__title {
  margin: 0 0 6px;
  font-size: 18px;
  font-weight: 600;
  color: var(--scia-text-title, #1d2129);
}

.demo-head__note {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--scia-text-secondary, #4e5969);
}

.demo-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}

.demo-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.demo-item {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 16px;
  border: 1px solid var(--scia-border, #e5e6eb);
  border-radius: 8px;
  background: #fff;
  transition: border-color 160ms ease;
}

.demo-item:hover {
  border-color: #bedaff;
}

.demo-item__main {
  flex: 1;
  min-width: 0;
}

.demo-item__title {
  margin: 0 0 6px;
  font-size: 14px;
  font-weight: 600;
  color: var(--scia-text-title, #1d2129);
  line-height: 1.5;
  word-break: break-word;
}

.demo-item__content {
  margin: 0 0 6px;
  font-size: 13px;
  line-height: 1.7;
  color: var(--scia-text-secondary, #4e5969);
  /* 长正文最多显示三行，避免一条记录把整页撑开 */
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}

.demo-item__content--empty {
  color: #a9aeb8;
  font-style: italic;
}

.demo-item__time {
  font-size: 12px;
  color: #86909c;
  font-variant-numeric: tabular-nums;
}

.demo-item__ops {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 2px;
}

/* 窄屏：标题不再被压缩，操作按钮换到下一行右对齐 */
@media (max-width: 640px) {
  .demo-page {
    padding: 12px 12px;
  }

  .demo-head {
    flex-direction: column;
    align-items: stretch;
  }

  .demo-head__title {
    /* 中文标题在极窄容器里会逐字换行，加 nowrap 让它先撑开 */
    white-space: nowrap;
    font-size: 16px;
  }

  .demo-item {
    flex-direction: column;
    gap: 8px;
  }

  .demo-item__ops {
    align-self: flex-end;
  }
}
</style>
