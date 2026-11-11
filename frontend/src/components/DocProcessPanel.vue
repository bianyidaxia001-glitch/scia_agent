
<template>
  <div class="doc-process-panel">
    <div class="panel-header">
      <h3>{{ documentTitle || '文献处理' }}</h3>
      <p v-if="!hasFulltext" class="warning-text">
        ⚠️ 当前文献暂无全文 PDF，只能基于摘要进行提取分析。
      </p >
    </div>

    <div class="action-buttons">
      <button @click="handleProcess('translate')" :disabled="loading">
        {{ loading === 'translate' ? '翻译中...' : '翻译成中文' }}
      </button>
      <button @click="handleProcess('summary')" :disabled="loading">
        {{ loading === 'summary' ? '总结中...' : '生成中文摘要' }}
      </button>
      <button @click="handleProcess('keywords')" :disabled="loading">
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
import axios from 'axios'

// 接收父组件传过来的 props（按组长给定的契约）
const props = defineProps<{
  documentId: string
  documentTitle?: string
  hasFulltext: boolean
}>()

const loading = ref<string | null>(null)
const result = ref<string | string[] | null>(null)
const errorMsg = ref('')

// 核心处理函数
const handleProcess = async (type: 'translate' | 'summary' | 'keywords') => {
  if (!props.documentId) {
    errorMsg.value = '未选择文献'
    return
  }

  loading.value = type
  result.value = null
  errorMsg.value = ''

  try {
    // 注意：这里需要传文本，暂时用摘要代替。如果后续能拉取全文，在这里替换。
    const mockText = "This is a mock text for processing. In real scenario, fetch document text."

    // 根据类型调不同的 A04 接口
    const url = type === 'keywords'
      ? '/api/v1/translate/keywords'
      : '/api/v1/translate/summary'

    const response = await axios.post(url, {
      text: mockText
    })

    if (response.data && response.data.data) {
      if (type === 'keywords') {
        result.value = response.data.data.keywords
      } else {
        result.value = response.data.data.summary
      }
    }
  } catch (error: any) {
    console.error(error)
    errorMsg.value = error.response?.data?.detail || '请求失败，请检查网络或后端服务'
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