<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { UploadFile } from '../api'
import {
  applyMetadataBatch, applyMetadataField, metadataChoices, metadataFolders, metadataFolderRows,
  metadataOverrides, metadataSummary, metadataValue, scanMetadata,
  type MetadataField, type MetadataUpdate, type TrajectoryRecord,
} from '../trajectoryMetadata'

const props = defineProps<{ files: UploadFile[]; disabled?: boolean }>()
const emit = defineEmits<{ update: [value: MetadataUpdate] }>()
const rows = ref<TrajectoryRecord[]>([])
const loading = ref(false)
const error = ref('')
const editError = ref('')
const open = ref(false)
const scope = ref('all')
const bulkModel = ref('')
const bulkHarness = ref('')
const bulkBenchmark = ref('')
const bulkScenario = ref('')
const fields: { key: MetadataField; label: string }[] = [
  { key: 'model', label: 'Model' }, { key: 'harness', label: 'Harness' },
  { key: 'scenario', label: '场景' }, { key: 'benchmark', label: 'Benchmark' },
]
const customFields = ref<Partial<Record<MetadataField, boolean>>>({})
const selectedKeys = ref<string[]>([])
const search = ref('')
const notice = ref('')
let generation = 0
const summary = computed(() => metadataSummary(rows.value))
const singleSummary = computed(() => rows.value.length === 1 ? {
  model: metadataValue(rows.value[0], 'model').trim() || '未知',
  harness: metadataValue(rows.value[0], 'harness').trim() || '未知',
  benchmark: metadataValue(rows.value[0], 'benchmark').trim() || '未知',
} : null)
const folders = computed(() => metadataFolders(rows.value))
const targetRows = computed(() => {
  if (scope.value === 'all') return rows.value
  if (scope.value === 'selected') {
    const keys = new Set(selectedKeys.value)
    return rows.value.filter(row => keys.has(row.key))
  }
  return metadataFolderRows(rows.value, scope.value.slice('folder:'.length))
})
const filteredRows = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  if (!query) return rows.value
  return rows.value.filter(row => [recordLabel(row), metadataValue(row, 'model') || '未知', metadataValue(row, 'harness') || '未知', metadataValue(row, 'benchmark') || '未知']
    .join(' ').toLocaleLowerCase().includes(query))
})

function commonValue(field: MetadataField): string {
  const values = new Set(rows.value.map(row => metadataValue(row, field).trim()))
  return values.size > 1 ? '__mixed__' : [...values][0] ?? ''
}

function optionsFor(field: MetadataField): string[] {
  if (field === 'scenario') return metadataChoices.scenario
  return [...new Set([...rows.value.map(row => metadataValue(row, field).trim()).filter(Boolean), ...metadataChoices[field]])]
}

function unlistedScenario(): string {
  const value = commonValue('scenario')
  return value && value !== '__mixed__' && !metadataChoices.scenario.includes(value) ? value : ''
}

function customValue(field: MetadataField): string {
  const values = new Set(rows.value.map(row => metadataValue(row, field)))
  return values.size === 1 ? [...values][0] : ''
}

function detectedPlaceholder(field: MetadataField): string {
  const values = new Set(targetRows.value.map(row => row[field]?.trim()).filter(Boolean))
  if (!values.size) return '未识别'
  return values.size === 1 ? `已识别：${[...values][0]}` : '已识别到多个值'
}

function setFolderField(field: MetadataField, value: string) {
  if (props.disabled || loading.value) return
  editError.value = ''
  notice.value = ''
  try { applyMetadataField(rows.value, field, value) }
  catch (reason) { editError.value = (reason as Error).message }
  publish()
}

function chooseFolderField(field: MetadataField, event: Event) {
  const value = (event.target as HTMLSelectElement).value
  if (value === '__mixed__') return
  customFields.value[field] = field !== 'scenario' && value === '__custom__'
  if (customFields.value[field]) return
  setFolderField(field, value)
}

function typeFolderField(field: MetadataField, event: Event) {
  const value = (event.target as HTMLInputElement).value
  setFolderField(field, value)
}

function recordLabel(row: TrajectoryRecord): string {
  const file = row.source_file.includes('/') ? row.source_file.slice(row.source_file.indexOf('/') + 1) : row.source_file
  const identity = [row.task_id, row.attempt_id === null ? null : `尝试 ${row.attempt_id}`].filter(Boolean).join(' · ')
  return `${file}${identity ? ` · ${identity}` : ''}${row.record_path ? ` · ${row.record_path}` : ''}`
}

function publish() {
  emit('update', { loading: loading.value, error: error.value || editError.value, overrides: metadataOverrides(rows.value), count: rows.value.length })
}

async function scan(files: UploadFile[]) {
  const request = ++generation
  rows.value = []
  error.value = ''
  editError.value = ''
  bulkModel.value = ''
  bulkHarness.value = ''
  bulkBenchmark.value = ''
  bulkScenario.value = ''
  customFields.value = {}
  notice.value = ''
  scope.value = 'all'
  selectedKeys.value = []
  search.value = ''
  open.value = false
  loading.value = files.length > 0
  publish()
  if (!files.length) return
  try {
    const result = await scanMetadata(files, () => request === generation)
    if (result === null || request !== generation) return
    rows.value = result
    if (!result.length) error.value = '文件夹中没有可识别的轨迹。'
  } catch (reason) {
    if (request !== generation) return
    error.value = reason instanceof Error ? reason.message : '无法读取轨迹信息。'
  } finally {
    if (request === generation) { loading.value = false; publish() }
  }
}

function applyBatch() {
  if (props.disabled || loading.value || !targetRows.value.length) return
  editError.value = ''
  notice.value = ''
  try {
    const result = applyMetadataBatch(targetRows.value, bulkModel.value, bulkHarness.value, 'replace', rows.value, bulkBenchmark.value, bulkScenario.value)
    customFields.value = {}
    notice.value = result.changedRecords ? `已更新 ${result.changedRecords} 条轨迹` : '没有需要更新的信息'
  } catch (reason) { editError.value = (reason as Error).message }
  publish()
}

function selectFiltered() {
  if (props.disabled || loading.value) return
  selectedKeys.value = [...new Set([...selectedKeys.value, ...filteredRows.value.map(row => row.key)])]
}

watch(scope, () => {
  bulkModel.value = ''
  bulkHarness.value = ''
  bulkBenchmark.value = ''
  bulkScenario.value = ''
  notice.value = ''
}, { flush: 'sync' })
watch(() => props.files, files => { void scan(files) }, { immediate: true, flush: 'sync' })
onBeforeUnmount(() => { generation++ })
</script>

<template>
  <section v-if="files.length" class="trajectory-metadata" aria-label="轨迹信息" :aria-busy="loading">
    <div class="metadata-summary">
      <p v-if="loading" role="status">正在读取轨迹信息…</p>
      <p v-else-if="error" class="metadata-error" role="alert">{{ error }}</p>
      <p v-else-if="singleSummary">1 条轨迹 <span>·</span> Model：{{ singleSummary.model }} <span>·</span> Harness：{{ singleSummary.harness }} <span>·</span> Benchmark：{{ singleSummary.benchmark }} <small v-if="summary.missing">待补充 1 条</small></p>
      <p v-else>{{ summary.count }} 条轨迹 <span>·</span> {{ summary.models }} 个 Model <span>·</span> {{ summary.harnesses }} 个 Harness <span>·</span> {{ summary.benchmarks }} 个 Benchmark <small v-if="summary.missing">待补充 {{ summary.missing }} 条</small></p>
      <button v-if="!loading && !error" type="button" class="quiet" :disabled="disabled" :aria-expanded="open" aria-controls="trajectory-metadata-editor" @click="open = !open">{{ open ? '收起' : '批量设置' }}</button>
    </div>
    <div v-if="!loading && !error" class="folder-metadata">
      <div class="folder-fields">
        <label v-for="field in fields" :key="field.key" class="field">
          <span class="label">{{ field.label }}</span>
          <select class="input" :aria-label="`本批${field.label}`" :disabled="disabled"
            :value="customFields[field.key] ? '__custom__' : commonValue(field.key)" @change="chooseFolderField(field.key, $event)">
            <option value="">{{ field.key === 'scenario' ? '请选择场景' : '请选择' }}</option>
            <option v-if="commonValue(field.key) === '__mixed__'" value="__mixed__" disabled>多个值，保留各条信息</option>
            <option v-if="field.key === 'scenario' && unlistedScenario()" :value="unlistedScenario()" disabled>已识别：{{ unlistedScenario() }}（保留原值）</option>
            <option v-for="value in optionsFor(field.key)" :key="value" :value="value">{{ value }}</option>
            <option v-if="field.key !== 'scenario'" value="__custom__">自定义…</option>
          </select>
          <input v-if="customFields[field.key]" class="input custom-metadata" :aria-label="`自定义${field.label}`"
            :value="customValue(field.key)" :disabled="disabled" maxlength="200" @keydown.enter.prevent
            :placeholder="`输入${field.label}`" @input="typeFolderField(field.key, $event)" />
        </label>
      </div>
      <p class="metadata-help">选择后应用到本批全部轨迹；可展开批量设置调整范围。</p>
      <p v-if="summary.benchmarks > 1" class="metadata-help">检测到多个 Benchmark，可按子文件夹批量设置。</p>
      <p v-if="editError && !open" class="metadata-error" role="alert">{{ editError }}</p>
    </div>
    <div v-if="open && !loading && !error" id="trajectory-metadata-editor" class="metadata-editor">
      <div class="metadata-batch">
        <label class="field"><span class="label">应用范围</span><select v-model="scope" class="input" :disabled="disabled">
          <option value="all">全部轨迹（{{ rows.length }} 条）</option>
          <option value="selected">自选轨迹</option>
          <optgroup v-if="folders.length" label="子文件夹"><option v-for="folder in folders" :key="folder.path" :value="`folder:${folder.path}`">{{ folder.label }}（{{ folder.count }} 条）</option></optgroup>
        </select></label>

        <details v-if="scope === 'selected'" class="metadata-picker">
          <summary>选择轨迹<span>已选 {{ targetRows.length }} 条</span></summary>
          <div class="metadata-picker-body">
            <input v-model="search" class="input" aria-label="搜索轨迹" @keydown.enter.prevent placeholder="搜索文件、任务、Model、Harness 或 Benchmark" :disabled="disabled" />
            <div class="metadata-picker-actions"><button type="button" class="quiet" :disabled="disabled || !filteredRows.length" @click="selectFiltered">{{ search.trim() ? '选中搜索结果' : '全选' }}（{{ filteredRows.length }}）</button><button type="button" class="quiet" :disabled="disabled || !selectedKeys.length" @click="selectedKeys = []">清空选择</button></div>
            <div class="metadata-options" role="group" aria-label="批量设置的轨迹">
              <label v-for="row in filteredRows" :key="row.key" class="metadata-option"><input v-model="selectedKeys" type="checkbox" :value="row.key" :disabled="disabled" /><span :title="row.source_file">{{ recordLabel(row) }}</span></label>
              <p v-if="!filteredRows.length" class="metadata-help">没有匹配的轨迹</p>
            </div>
          </div>
        </details>

        <div class="metadata-fields">
          <label class="field"><span class="label">Model</span><input v-model="bulkModel" class="input" maxlength="200" @keydown.enter.prevent :disabled="disabled" :placeholder="detectedPlaceholder('model')" /></label>
          <label class="field"><span class="label">Harness</span><input v-model="bulkHarness" class="input" maxlength="200" @keydown.enter.prevent :disabled="disabled" :placeholder="detectedPlaceholder('harness')" /></label>
          <label class="field"><span class="label">Benchmark</span><input v-model="bulkBenchmark" class="input" maxlength="200" @keydown.enter.prevent :disabled="disabled" :placeholder="detectedPlaceholder('benchmark')" /></label>
          <label class="field"><span class="label">场景</span><select v-model="bulkScenario" class="input" :disabled="disabled"><option value="">请选择场景</option><option v-for="value in metadataChoices.scenario" :key="value" :value="value">{{ value }}</option></select></label>
        </div>
        <div class="metadata-batch-footer">
          <button type="button" class="metadata-apply" :disabled="disabled || !targetRows.length || (!bulkModel.trim() && !bulkHarness.trim() && !bulkBenchmark.trim() && !bulkScenario.trim())" @click="applyBatch">应用到 {{ targetRows.length }} 条</button>
        </div>
      </div>
      <p v-if="editError" class="metadata-error" role="alert">{{ editError }}</p>
      <p v-else-if="notice" class="metadata-notice" role="status">{{ notice }}</p>
    </div>
  </section>
</template>

<style scoped>
.trajectory-metadata { margin-top: 12px; font-size: 12.5px; }
.folder-metadata { margin-top: 18px; }
.folder-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.custom-metadata { margin-top: 8px; }
@media (max-width: 600px) { .folder-fields { grid-template-columns: 1fr; } }
.metadata-summary { display: flex; align-items: center; justify-content: space-between; gap: 10px 20px; }
.metadata-summary p { margin: 0; min-width: 0; overflow-wrap: anywhere; color: var(--ink2); }
.metadata-summary p > span { margin: 0 6px; color: #adb7c9; }
.metadata-summary small { display: inline-block; margin-left: 12px; color: var(--brand); font-size: 12px; }
.metadata-editor { margin-top: 12px; padding: 18px; border: 1px solid var(--line); border-radius: 12px; background: var(--surface); }
.metadata-fields { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 14px; margin-top: 16px; }
.metadata-batch-footer { display: flex; justify-content: flex-end; margin-top: 16px; }
.metadata-apply { min-height: 42px; padding: 8px 16px; border: 1px solid var(--brand); border-radius: 9px; background: var(--brand); color: #fff; font-size: 13px; white-space: nowrap; }
.metadata-help { margin: 9px 0 0; color: var(--ink2); font-size: 12px; }
.metadata-error { color: var(--error) !important; overflow-wrap: anywhere; margin-bottom: 0; }
.metadata-notice { color: var(--success); margin-bottom: 0; }
.metadata-picker { margin-top: 12px; border: 1px solid var(--line); border-radius: 9px; background: var(--card); }
.metadata-picker summary { padding: 10px 12px; cursor: pointer; color: var(--ink); }
.metadata-picker summary span { float: right; margin-left: 12px; color: var(--ink2); }
.metadata-picker-body { padding: 0 12px 12px; }
.metadata-picker-actions { display: flex; justify-content: space-between; gap: 14px; margin: 6px 0; }
.metadata-options { max-height: 220px; overflow: auto; overscroll-behavior: contain; }
.metadata-option { display: flex; align-items: start; gap: 9px; padding: 7px 0; }
.metadata-option input { flex: 0 0 auto; margin: 3px 0 0; accent-color: var(--brand); }
.metadata-option span { min-width: 0; overflow-wrap: anywhere; color: var(--ink2); line-height: 1.5; }
select.input { text-overflow: ellipsis; padding-right: 24px; }
@media (max-width: 640px) {
  .metadata-summary { align-items: flex-start; }
  .metadata-summary small { display: block; margin-left: 0; margin-top: 4px; }
  .metadata-editor { padding: 14px; }
}
@media (max-width: 420px) {
  .metadata-fields { grid-template-columns: minmax(0, 1fr); }
  .metadata-batch-footer { flex-wrap: wrap; }
}
</style>
