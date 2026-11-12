<template>
  <div class="doc-process-panel">
    <div class="panel-header">
      <h3>{{ documentTitle || '文献处理' }}</h3>
      <p v-if="!hasFulltext" class="warning-text">
        ⚠️ 当前文献暂无全文 PDF，只能基于摘要进行提取分析。
      </p >
    </div>

    <div class="action-buttons">
      <button @click="handleProcess('translate')" :disabled="loading !== null">
        {{ loading === 'translate' ? '翻译中...' : '翻译成中文' }}
      </button>
      <button @click="handleProcess('summary')" :disabled="loading !== null">
        {{ loading === 'summary' ? '总结中...' : '生成中文摘要' }}
      </button>
      <button @click="handleProcess('keywords')" :disabled="loading !== null">
        {{ loading === 'keywords' ? '提取中...' : '提取关键词' }}
      </button>
    </div>

    <div v-if="errorMsg" class="error-box">
      {{ errorMsg }}
    </div>

    <div v-if="result" class="result-box">
      <h4>处理结果：</h4>
      <div class="result-content">
        <p v-if="Array.isArray(result)">{{ result.join('、') }}</p >
        <p v-else>{{ result }}</p >
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { http, ApiRequestError } from '@/api/http'

const props = defineProps<{
  documentId: string
  documentTitle?: string
  hasFulltext: boolean
}>()

const loading = ref<string | null>(null)
const result = ref<string | string[] | null>(null)
const errorMsg = ref('')

type ProcessType = 'translate' | 'summary' | 'keywords'

const ENDPOINTS: Record<ProcessType, string> = {
  translate: '/translate/text',
  summary: '/translate/summary',
  keywords: '/translate/keywords',
}

const handleProcess = async (type: ProcessType) => {
  if (!props.documentId) {
    errorMsg.value = '未选择文献'
    return
  }

  loading.value = type
  result.value = null
  errorMsg.value = ''

  try {
    // http 的 baseURL 已含 /api/v1，这里不要写 /api/v1
    const { data } = await http.post(ENDPOINTS[type], {
      document_id: props.documentId,
    })

    result.value = type === 'keywords'
      ? data.keywords
      : (type === 'translate' ? data.translation : data.summary)
  } catch (error) {
    // 后端 ApiError 的中文 message 会被 http.ts 映射到这里
    errorMsg.value = error instanceof ApiRequestError
      ? error.message
      : '请求失败，请稍后重试'
  } finally {
    loading.value = null
  }
}
</script>

<style scoped>
.doc-process-panel {
  padding: 16px;
  background: #fff;
  border-radius: 8px;
  box-shadow: 0 2px 8px rgba(0,0,0,0.05);
}
.panel-header h3 {
  margin-top: 0;
  font-size: 16px;
}
.warning-text {
  color: #e6a23c;
  font-size: 12px;
  margin-bottom: 12px;
}
.action-buttons {
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
}
button {
  padding: 6px 12px;
  border: 1px solid #dcdfe6;
  background: #f5f7fa;
  border-radius: 4px;
  cursor: pointer;
}
button:hover:not(:disabled) {
  background: #ecf5ff;
  color: #409eff;
  border-color: #c6e2ff;
}
button:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}
.error-box {
  color: #f56c6c;
  background: #fef0f0;
  padding: 8px;
  border-radius: 4px;
  font-size: 13px;
  margin-bottom: 16px;
}
.result-box {
  background: #f8f9fa;
  padding: 12px;
  border-radius: 4px;
  border: 1px solid #e9ecef;
}
.result-box h4 {
  margin: 0 0 8px 0;
  font-size: 14px;
}
.result-content {
  font-size: 14px;
  line-height: 1.6;
  color: #333;
}
</style>