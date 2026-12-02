<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { api, type ResultItem } from '../api'
import { resultIssues, type Issue } from '../resultIssues'

const props = defineProps<{ jobId: string; completed: number }>()
const emit = defineEmits<{ error: [error: unknown] }>()
const open = ref(false)
const loading = ref(false)
const loaded = ref(false)
const items = shallowRef<ResultItem[]>([])
const selected = ref('')
const issues = shallowRef<Issue[]>([])
const hasErrors = ref(false)
let controller: AbortController | null = null

function reset() {
  controller?.abort()
  controller = null
  open.value = false
  loading.value = false
  loaded.value = false
  items.value = []
  selected.value = ''
  issues.value = []
  hasErrors.value = false
}

async function load(refreshList: boolean) {
  controller?.abort()
  const request = new AbortController()
  controller = request
  loading.value = true
  loaded.value = false
  issues.value = []
  hasErrors.value = false
  const id = props.jobId
  try {
    if (refreshList) {
      const page = await api.results(id, request.signal)
      if (request.signal.aborted) return
      items.value = page.items
      if (!page.items.some(item => item.id === selected.value)) selected.value = page.items[0]?.id ?? ''
    }
    if (selected.value) {
      const result = await api.result(id, selected.value, request.signal)
      if (request.signal.aborted) return
      const findings = resultIssues(result)
      issues.value = findings.issues
      hasErrors.value = findings.hasErrors
      loaded.value = true
    }
  } catch (error) {
    if (!request.signal.aborted) emit('error', error)
  } finally {
    if (controller === request) { loading.value = false; controller = null }
  }
}

function toggle() {
  open.value = !open.value
  if (open.value) void load(true)
  else { controller?.abort(); controller = null; loading.value = false }
}

watch(() => props.jobId, reset)
onBeforeUnmount(reset)
</script>

<template>
  <section class="result-preview" aria-label="已完成的诊断结果">
    <button type="button" class="quiet" :disabled="completed === 0" :aria-expanded="open" aria-controls="result-preview-content" @click="toggle">{{ open ? '收起结果' : '查看诊断结果' }}</button>
    <div v-if="open" id="result-preview-content" class="result-preview-content" :aria-busy="loading">
      <div class="result-preview-toolbar">
        <select v-model="selected" class="input" aria-label="选择已完成的轨迹" :disabled="loading || !items.length" @change="load(false)">
          <option v-if="!items.length" value="">暂无已完成结果</option>
          <option v-for="item in items" :key="item.id" :value="item.id">{{ item.task_id }} / {{ item.attempt_id }}</option>
        </select>
        <button type="button" class="quiet" :disabled="loading" @click="load(true)">刷新</button>
      </div>
      <p v-if="loading" class="result-preview-empty" role="status">读取中…</p>
      <template v-else-if="loaded">
        <p v-if="hasErrors" class="result-preview-empty">部分分析失败，详见运行日志。</p>
        <ul v-if="issues.length" class="issue-list">
          <li v-for="issue in issues" :key="issue.analyzer">
            {{ issue.title }}
          </li>
        </ul>
        <p v-else class="result-preview-empty">{{ hasErrors ? '已返回的结果中未检出明确问题。' : '未检出明确问题。' }}</p>
      </template>
      <p v-else class="result-preview-empty">暂无结果</p>
    </div>
  </section>
</template>
