<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { api, isTrajectoryFile, type Job, type LogPage, type RunSettings, type UploadFile } from './api'
import { folderFromDrop, folderFromSelection } from './folders'
import Icon from './components/Icon.vue'
import ResultPreview from './components/ResultPreview.vue'
import TrajectoryMetadata from './components/TrajectoryMetadata.vue'
import type { MetadataUpdate } from './trajectoryMetadata'

const view = ref<'setup' | 'job'>('setup')
const initializing = ref(true)
const pending = ref<'upload' | 'stop' | 'resume' | 'download' | 'connection-test' | 'open-job' | null>(null)
const job = shallowRef<Job | null>(null)
const files = shallowRef<UploadFile[]>([])
const folderName = ref('')
const trajectoryMetadata = shallowRef<MetadataUpdate>({ loading: false, error: '', overrides: [], count: 0 })
const runtimeDefaults: RunSettings = {
  analysis_mode: 'auto', concurrency: 4, route_threshold: 0.5,
  max_analyzers: null, request_timeout: 60, retries: 0,
}
type RuntimeForm = { analysis_mode: RunSettings['analysis_mode'] } & {
  [K in Exclude<keyof RunSettings, 'analysis_mode'>]: number | string
}
const runtime = reactive<RuntimeForm>({ ...runtimeDefaults, max_analyzers: '' })
const advancedOpen = ref(false)
const baseUrl = ref('')
const apiKey = ref('')
// A form credential must never become the credential of a previously opened job.
const resumeApiKey = ref('')
const model = ref('')
const connectionOpen = ref(true)
const connectionTest = ref<'idle' | 'testing' | 'success' | 'failed'>('idle')
const resumeKeyOpen = ref(false)
const restarting = ref(false)
const dragging = ref(false)
const readingFolder = ref(false)
const errors = reactive({
  folder: '', analysis_mode: '', concurrency: '', route_threshold: '', max_analyzers: '',
  request_timeout: '', retries: '', base_url: '', api_key: '', model: '',
})

const folderInput = ref<HTMLInputElement | null>(null)
const sourceButton = ref<HTMLButtonElement | null>(null)
const modeInput = ref<HTMLSelectElement | null>(null)
const concurrencyInput = ref<HTMLInputElement | null>(null)
const thresholdInput = ref<HTMLInputElement | null>(null)
const maxAnalyzersInput = ref<HTMLInputElement | null>(null)
const timeoutInput = ref<HTMLInputElement | null>(null)
const retriesInput = ref<HTMLInputElement | null>(null)
const urlInput = ref<HTMLInputElement | null>(null)
const keyInput = ref<HTMLInputElement | null>(null)
const modelInput = ref<HTMLInputElement | null>(null)
const resumeInput = ref<HTMLInputElement | null>(null)
const stopButton = ref<HTMLButtonElement | null>(null)
const resumeButton = ref<HTMLButtonElement | null>(null)
const resultDownload = ref<HTMLButtonElement | null>(null)
const logOutput = ref<HTMLTextAreaElement | null>(null)

type LogSource = 'task' | 'setup' | 'connection'
const logs = shallowRef<Array<{ text: string; source: LogSource }>>([])
const displayedLogs = ref('')
const following = ref(true)
const setupHasErrorLog = ref(false)
let logCursor: number | null = 0
let lastNetworkError = ''
let syncingLogScroll = false
let scrollFrame = 0
let pollTimer: number | undefined
let bootstrapTimer: number | undefined
let pollController: AbortController | null = null
let bootstrapController: AbortController | null = null
let openJobController: AbortController | null = null
let connectionTestController: AbortController | null = null
let generation = 0
let folderSelection = 0
let disposed = false
const secrets = new Set<string>()

const isSetup = computed(() => view.value === 'setup')
const formBusy = computed(() => initializing.value || pending.value === 'upload' || pending.value === 'connection-test' || pending.value === 'open-job' || readingFolder.value)
const runtimeSummary = computed(() => {
  const settings = job.value?.run_settings || runtimeDefaults
  return `${settings.analysis_mode === 'all' ? '全部分析' : '自动路由'} · 并发 ${settings.concurrency}`
})
const active = computed(() => !!job.value && ['preparing', 'running', 'stopping'].includes(job.value.status))
const canResume = computed(() => !!job.value && ['stopped', 'failed'].includes(job.value.status)
  && (job.value.resume_available ?? job.value.status === 'stopped'))
const resumeUnavailableReason = computed(() => job.value && ['stopped', 'failed'].includes(job.value.status)
  && !canResume.value ? job.value.resume_unavailable_reason : null)
const completed = computed(() => Math.max(0, job.value?.completed ?? 0))
const total = computed(() => Math.max(0, job.value?.total ?? 0))
const indeterminate = computed(() => job.value?.status === 'preparing' || total.value === 0)
const progress = computed(() => total.value ? Math.min(100, completed.value / total.value * 100) : 0)
const statusTitle = computed(() => {
  if (!job.value) return ''
  return {
    preparing: '准备中', running: '分析中', stopping: '正在停止',
    stopped: '已停止', completed: '分析完成', failed: '运行失败',
  }[job.value.status]
})
const showLogs = computed(() => !isSetup.value || setupHasErrorLog.value)

function connectionAddress(value: string): string {
  return value.trim().replace(/\/+$/, '')
}

watch(baseUrl, (value, previous) => {
  if (connectionAddress(value) !== connectionAddress(previous)) {
    if (apiKey.value) secrets.add(apiKey.value)
    apiKey.value = ''
  }
}, { flush: 'sync' })

watch(() => [job.value?.id, job.value?.base_url], (current, previous) => {
  if (current[0] !== previous[0] || current[1] !== previous[1]) {
    if (resumeApiKey.value) secrets.add(resumeApiKey.value)
    resumeApiKey.value = ''
  }
}, { flush: 'sync' })

watch([baseUrl, apiKey, model], () => {
  connectionTest.value = 'idle'
  connectionTestController?.abort()
}, { flush: 'sync' })

watch(() => runtime.analysis_mode, () => {
  errors.analysis_mode = ''
  errors.route_threshold = ''
  errors.max_analyzers = ''
})

function applyRunSettings(settings: RunSettings) {
  Object.assign(runtime, settings, { max_analyzers: settings.max_analyzers ?? '' })
}

function runSettingsPayload(): RunSettings {
  return {
    analysis_mode: runtime.analysis_mode,
    concurrency: Number(runtime.concurrency),
    route_threshold: runtime.analysis_mode === 'all' ? runtimeDefaults.route_threshold : Number(runtime.route_threshold),
    max_analyzers: runtime.analysis_mode === 'all' || runtime.max_analyzers === '' ? null : Number(runtime.max_analyzers),
    request_timeout: Number(runtime.request_timeout),
    retries: Number(runtime.retries),
  }
}

function redact(text: string): string {
  const known = new Set(secrets)
  if (apiKey.value) known.add(apiKey.value)
  if (resumeApiKey.value) known.add(resumeApiKey.value)
  let safe = text
  for (const secret of known) if (secret) safe = safe.split(secret).join('******')
  return safe
}

function clearFieldErrors() {
  for (const key of Object.keys(errors) as Array<keyof typeof errors>) errors[key] = ''
}

async function updateLogDisplay() {
  if (!following.value) return
  const output = logOutput.value
  if (output && document.activeElement === output && output.selectionStart !== output.selectionEnd) {
    following.value = false
    return
  }
  syncingLogScroll = true
  displayedLogs.value = visibleLogText()
  await nextTick()
  if (following.value && logOutput.value) logOutput.value.scrollTop = logOutput.value.scrollHeight
  cancelAnimationFrame(scrollFrame)
  scrollFrame = requestAnimationFrame(() => { syncingLogScroll = false })
}

function visibleLogText(): string {
  return logs.value
    .filter(line => isSetup.value ? line.source !== 'task' : line.source === 'task')
    .map(line => line.text).join('\n')
}

function appendText(text: string, source: LogSource = 'task') {
  if (!text) return
  const lines = redact(text).split(/\r?\n/).map(text => ({ text, source }))
  logs.value = [...logs.value, ...lines].slice(-1000)
  void updateLogDisplay()
}

function appendPage(page: LogPage) {
  if (logCursor === null) { logCursor = page.cursor; return }
  if (page.cursor < logCursor) logCursor = 0
  const cursor = logCursor
  const entries = page.lines.filter(line => line.id > cursor)
  if (entries.length) appendText(entries.map(line => line.text).join('\n'))
  logCursor = Math.max(logCursor, page.cursor)
}

function logError(error: unknown, source: LogSource = isSetup.value ? 'setup' : 'task') {
  const message = redact(error instanceof Error ? error.message : String(error))
  if (message !== lastNetworkError) appendText(message, source)
  lastNetworkError = message
  if (isSetup.value) setupHasErrorLog.value = true
}

function clearConnectionErrors() {
  logs.value = logs.value.filter(line => line.source !== 'connection')
  setupHasErrorLog.value = logs.value.some(line => line.source === 'setup')
  lastNetworkError = ''
  // Clear the displayed snapshot too, even if following was paused for copying.
  // The task buffer and its server cursor are left intact.
  displayedLogs.value = visibleLogText()
  if (!displayedLogs.value) following.value = true
}

function resetLogs(startCursor: number | null = 0) {
  logs.value = []
  displayedLogs.value = ''
  logCursor = startCursor
  following.value = true
  setupHasErrorLog.value = false
  lastNetworkError = ''
  // A selection from the previous run must not pause the fresh log stream.
  logOutput.value?.setSelectionRange(0, 0)
}

function onLogScroll() {
  const output = logOutput.value
  if (!output || syncingLogScroll) return
  if (output.scrollHeight - output.clientHeight - output.scrollTop >= 12) following.value = false
}

function pauseLogs() { following.value = false }
function followLogs() {
  following.value = true
  logOutput.value?.setSelectionRange(0, 0)
  void updateLogDisplay()
}

function stopPolling() {
  generation += 1
  if (pollTimer !== undefined) window.clearTimeout(pollTimer)
  pollTimer = undefined
  pollController?.abort()
  pollController = null
}

function schedulePoll(delay = 1500) {
  if (disposed || !job.value || (isSetup.value && !active.value)) return
  if (pollTimer !== undefined) window.clearTimeout(pollTimer)
  pollTimer = window.setTimeout(() => { void pollJob() }, delay)
}

async function pollJob() {
  if (disposed || !job.value || (isSetup.value && !active.value)) return
  const id = job.value.id
  const epoch = generation
  const setupView = isSetup.value
  const controller = new AbortController()
  pollController = controller
  let successful = false
  try {
    const current = await api.job(id, controller.signal)
    if (disposed || epoch !== generation || job.value?.id !== id || isSetup.value !== setupView) return
    if (setupView) {
      // Keep the single-task availability fresh without opening the task or its logs.
      job.value = current
      successful = true
      lastNetworkError = ''
      return
    }
    const cursor = logCursor
    let page = await api.logs(id, cursor === null ? undefined : cursor, controller.signal)
    if (cursor !== null && page.cursor < cursor) page = await api.logs(id, 0, controller.signal)
    if (disposed || epoch !== generation || job.value?.id !== id || isSetup.value) return
    const ownedFocus = document.activeElement === stopButton.value || document.activeElement === resumeButton.value
    const previousStatus = job.value.status
    job.value = current
    appendPage(page)
    successful = true
    lastNetworkError = ''
    if (previousStatus !== current.status && ownedFocus) {
      await nextTick()
      if (canResume.value) resumeButton.value?.focus()
      if (current.status === 'completed') resultDownload.value?.focus()
    }
  } catch (error) {
    if (!controller.signal.aborted && epoch === generation && !disposed) logError(error)
  } finally {
    if (pollController === controller) pollController = null
    if (epoch === generation && !disposed && (!successful || active.value)) schedulePoll(1500)
  }
}

function refreshVisibleJob() {
  // Returning from the report tab fetches errors added after analysis ended,
  // without keeping terminal jobs on a background polling loop.
  if (disposed || pending.value || isSetup.value || active.value || pollController || document.visibilityState === 'hidden') return
  schedulePoll(0)
}

async function adoptJob(current: Job, restored: boolean) {
  stopPolling()
  resetLogs()
  job.value = current
  view.value = 'job'
  resumeKeyOpen.value = false
  if (restored) {
    // A reopened page starts at the live cursor; past logs are not replayed.
    logCursor = null
    try { logCursor = (await api.logs(current.id)).cursor }
    catch (error) { logError(error) }
  }
  schedulePoll(0)
}

async function bootstrap() {
  const controller = new AbortController()
  bootstrapController = controller
  try {
    const [settings, current] = await Promise.all([api.settings(controller.signal), api.current(controller.signal)])
    if (disposed) return
    Object.assign(runtimeDefaults, settings.runtime_defaults)
    applyRunSettings(runtimeDefaults)
    initializing.value = false
    lastNetworkError = ''
    if (current) {
      job.value = current
      baseUrl.value = current.base_url
      model.value = current.model
      applyRunSettings(current.run_settings)
      schedulePoll()
    }
  } catch (error) {
    if (controller.signal.aborted || disposed) return
    logError(error)
    bootstrapTimer = window.setTimeout(() => { void bootstrap() }, 2000)
  }
}

async function openExistingJob() {
  if (!job.value || !isSetup.value || formBusy.value || pending.value || disposed) return
  pending.value = 'open-job'
  stopPolling()
  const controller = new AbortController()
  openJobController = controller
  try {
    const current = await api.job(job.value.id, controller.signal)
    if (controller.signal.aborted || disposed) return
    await adoptJob(current, true)
  } catch (error) {
    if (!controller.signal.aborted && !disposed) logError(error)
  } finally {
    if (openJobController === controller) openJobController = null
    if (pending.value === 'open-job') pending.value = null
    if (isSetup.value) schedulePoll()
  }
}

function chooseFolder() {
  if (formBusy.value) return
  if (folderInput.value) {
    folderInput.value.value = ''
    folderInput.value.click()
  }
}

function selectedFolder(event: Event) {
  const input = event.target as HTMLInputElement
  try {
    const selection = folderFromSelection(input.files)
    if (!selection) return
    folderSelection += 1
    trajectoryMetadata.value = { loading: true, error: '', overrides: [], count: 0 }
    files.value = selection.files
    folderName.value = selection.name
    errors.folder = ''
  } catch (error) {
    errors.folder = error instanceof Error ? error.message : String(error)
  } finally { input.value = '' }
}

async function droppedFolder(event: DragEvent) {
  dragging.value = false
  if (formBusy.value || !event.dataTransfer) return
  const selection = ++folderSelection
  readingFolder.value = true
  try {
    const folder = await folderFromDrop(event.dataTransfer)
    if (selection !== folderSelection || disposed) return
    trajectoryMetadata.value = { loading: true, error: '', overrides: [], count: 0 }
    files.value = folder.files
    folderName.value = folder.name
    errors.folder = ''
  } catch (error) {
    if (selection === folderSelection) errors.folder = error instanceof Error ? error.message : String(error)
  } finally { if (selection === folderSelection) readingFolder.value = false }
}

function validateRuntime(): boolean {
  const integerInRange = (value: number | string, min: number, max: number) =>
    typeof value === 'number' && Number.isInteger(value) && value >= min && value <= max
  if (!['auto', 'all'].includes(runtime.analysis_mode)) errors.analysis_mode = '请选择分析方式。'
  if (!integerInRange(runtime.concurrency, 1, 64)) errors.concurrency = '请输入 1–64 的整数。'
  if (runtime.analysis_mode === 'auto') {
    if (typeof runtime.route_threshold !== 'number' || !Number.isFinite(runtime.route_threshold) || runtime.route_threshold < 0 || runtime.route_threshold > 1) {
      errors.route_threshold = '请输入 0–1 的数值。'
    }
    if (runtime.max_analyzers !== '' && !integerInRange(runtime.max_analyzers, 1, 500)) errors.max_analyzers = '请输入 1–500 的整数，或留空。'
  }
  if (!integerInRange(runtime.request_timeout, 1, 3600)) errors.request_timeout = '请输入 1–3600 的整数。'
  if (!integerInRange(runtime.retries, 0, 5)) errors.retries = '请输入 0–5 的整数。'
  if (errors.route_threshold || errors.max_analyzers || errors.request_timeout || errors.retries) advancedOpen.value = true
  return !Object.keys(runtime).some(key => errors[key as keyof RunSettings])
}

function focusRuntimeError(): boolean {
  const fields = [
    ['analysis_mode', modeInput], ['concurrency', concurrencyInput],
    ['route_threshold', thresholdInput], ['max_analyzers', maxAnalyzersInput],
    ['request_timeout', timeoutInput], ['retries', retriesInput],
  ] as const
  for (const [key, input] of fields) {
    if (errors[key]) { input.value?.focus(); return true }
  }
  return false
}

function validateConnection(): boolean {
  errors.base_url = ''
  errors.api_key = ''
  errors.model = ''
  try {
    const url = new URL(baseUrl.value.trim())
    if (!['http:', 'https:'].includes(url.protocol) || !url.hostname) throw new Error()
  } catch { errors.base_url = '请填写有效的 Base URL。' }
  if (!apiKey.value.trim()) errors.api_key = '请填写 API Key。'
  if (!model.value.trim()) errors.model = '请填写 Model 名称。'
  if (errors.base_url || errors.api_key || errors.model) connectionOpen.value = true
  return !errors.base_url && !errors.api_key && !errors.model
}

function focusConnectionError() {
  if (errors.base_url) urlInput.value?.focus()
  else if (errors.api_key) keyInput.value?.focus()
  else if (errors.model) modelInput.value?.focus()
}

async function validateForm(): Promise<boolean> {
  clearFieldErrors()
  if (!files.value.length) errors.folder = '请选择轨迹文件夹。'
  else if (!files.value.some(file => isTrajectoryFile(file.path))) errors.folder = '文件夹中没有可分析的轨迹文件。'
  validateRuntime()
  validateConnection()
  await nextTick()
  if (errors.folder) sourceButton.value?.focus()
  else if (!focusRuntimeError()) focusConnectionError()
  return !Object.values(errors).some(Boolean)
}

async function testConnection() {
  if (formBusy.value || pending.value || !isSetup.value || disposed) return
  connectionTest.value = 'idle'
  clearConnectionErrors()
  if (!validateConnection()) {
    await nextTick()
    focusConnectionError()
    return
  }
  pending.value = 'connection-test'
  connectionTest.value = 'testing'
  lastNetworkError = ''
  const controller = new AbortController()
  connectionTestController = controller
  secrets.add(apiKey.value.trim())
  try {
    await api.testConnection({
      base_url: baseUrl.value.trim(), api_key: apiKey.value.trim(), model: model.value.trim(),
    }, controller.signal)
    if (!disposed && !controller.signal.aborted) {
      connectionTest.value = 'success'
      clearConnectionErrors()
    }
  } catch (error) {
    if (disposed || controller.signal.aborted) return
    connectionTest.value = 'failed'
    if (!showLogs.value) following.value = true
    logError(error, 'connection')
  } finally {
    if (connectionTestController === controller) connectionTestController = null
    if (pending.value === 'connection-test') pending.value = null
  }
}

async function startJob() {
  if (formBusy.value || active.value || trajectoryMetadata.value.loading || trajectoryMetadata.value.error || !(await validateForm())) return
  if (formBusy.value || active.value || trajectoryMetadata.value.loading || trajectoryMetadata.value.error || pending.value || disposed) return
  pending.value = 'upload'
  stopPolling()
  resetLogs()
  const connection = {
    base_url: baseUrl.value.trim(), api_key: apiKey.value.trim(), model: model.value.trim(),
  }
  secrets.add(connection.api_key)
  const previousId = job.value?.id
  try {
    const current = await api.create(files.value, {
      ...connection,
      ...runSettingsPayload(),
    }, trajectoryMetadata.value.overrides)
    if (disposed) return
    restarting.value = false
    await adoptJob(current, false)
    if (connectionAddress(current.base_url) === connectionAddress(connection.base_url) && current.model === connection.model) {
      resumeApiKey.value = connection.api_key
    }
    await nextTick()
    stopButton.value?.focus()
  } catch (error) {
    if (disposed) return
    logError(error)
    // A lost response need not mean the server rejected the upload. Never resend it automatically.
    try {
      const current = await api.current()
      if (current && current.id !== previousId && !disposed) await adoptJob(current, false)
    } catch { /* Keep the original request error visible. */ }
  } finally { pending.value = null }
}

async function stopJob() {
  if (!job.value || pending.value || !['preparing', 'running'].includes(job.value.status)) return
  pending.value = 'stop'
  stopPolling()
  try { job.value = await api.stop(job.value.id); lastNetworkError = '' }
  catch (error) { logError(error) }
  finally { pending.value = null; schedulePoll(0) }
}

async function resumeJob() {
  if (!job.value || !canResume.value || pending.value) return
  const credential = resumeApiKey.value.trim()
  if (!credential) {
    resumeKeyOpen.value = true
    await nextTick()
    resumeInput.value?.focus()
    return
  }
  pending.value = 'resume'
  stopPolling()
  const id = job.value.id
  resetLogs(null)
  secrets.add(credential)
  try {
    // Resume keeps the same task ID. Start after its old output, while keeping
    // every new line produced between launching the worker and the next poll.
    logCursor = (await api.logs(id)).cursor
    if (disposed) return
    const resumed = await api.resume(id, credential)
    if (disposed) return
    job.value = resumed
    resumeKeyOpen.value = false
    lastNetworkError = ''
    await nextTick()
    stopButton.value?.focus()
  } catch (error) {
    if (!disposed) { logError(error); resumeKeyOpen.value = true }
  }
  finally { pending.value = null; schedulePoll(0) }
}

async function editSettings(fresh: boolean) {
  if (pending.value) return
  stopPolling()
  view.value = 'setup'
  connectionOpen.value = true
  resumeKeyOpen.value = false
  restarting.value = !fresh
  resetLogs()
  clearFieldErrors()
  if (!fresh && job.value) {
    // Editing a task explicitly loads its connection; the URL watcher drops a
    // form key belonging to another service before any new request can be made.
    baseUrl.value = job.value.base_url
    model.value = job.value.model
    applyRunSettings(job.value.run_settings)
  }
  if (fresh) {
    files.value = []
    trajectoryMetadata.value = { loading: false, error: '', overrides: [], count: 0 }
    folderName.value = ''
    job.value = null
  }
  await nextTick()
  sourceButton.value?.focus()
}

async function downloadResults() {
  if (!job.value?.results_available || pending.value) return
  pending.value = 'download'
  const id = job.value.id
  try {
    const blob = await api.download(id)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `轨迹诊断结果-${id}.zip`
    document.body.appendChild(link)
    link.click()
    link.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 30_000)
  } catch (error) { logError(error) }
  finally { pending.value = null }
}

onMounted(() => {
  void bootstrap()
  window.addEventListener('focus', refreshVisibleJob)
  document.addEventListener('visibilitychange', refreshVisibleJob)
})
onBeforeUnmount(() => {
  disposed = true
  stopPolling()
  window.removeEventListener('focus', refreshVisibleJob)
  document.removeEventListener('visibilitychange', refreshVisibleJob)
  bootstrapController?.abort()
  openJobController?.abort()
  connectionTestController?.abort()
  if (bootstrapTimer !== undefined) window.clearTimeout(bootstrapTimer)
  cancelAnimationFrame(scrollFrame)
  secrets.clear()
  apiKey.value = ''
  resumeApiKey.value = ''
})
</script>

<template>
  <div class="analyzer" :class="{ 'in-task': !isSetup }" :data-status="job?.status">
    <header class="topbar">
      <div class="brand"><span class="brand-mark" aria-hidden="true"><span></span><span></span><span></span></span>智能体轨迹分析</div>
      <span class="local">本地工作空间</span>
    </header>

    <main class="main">
      <div v-if="isSetup" class="hero">
        <div><p class="eyebrow">智能体任务诊断</p><h1><span>长程任务轨迹</span><span class="title-bottom">多维错误分析</span></h1></div>
        <div class="art" aria-hidden="true">
          <div class="art-grid"></div><div class="orbit"></div>
          <div class="route"><div class="route-lower"></div><div class="route-upper"></div><span class="node node-a"></span><span class="node node-b"></span><span class="node node-c"></span></div>
        </div>
      </div>

      <form v-show="isSetup" class="setup" novalidate @submit.prevent="startJob">
        <div class="setup-heading"><h2 class="section-label">{{ restarting ? '分析设置' : '新建分析' }}</h2><button v-if="job" type="button" class="quiet" :disabled="formBusy || !!pending" @click="openExistingJob">{{ pending === 'open-job' ? '读取中…' : active ? '查看当前分析' : '查看上次分析' }}<Icon name="arrow" /></button></div>
        <input ref="folderInput" type="file" webkitdirectory multiple hidden aria-label="选择轨迹文件夹" @change="selectedFolder" />
        <button ref="sourceButton" type="button" class="source" :class="{ selected: !!folderName, dragging }" :disabled="formBusy" :aria-invalid="!!errors.folder" aria-describedby="folder-error" @click="chooseFolder" @dragenter.prevent="dragging = !formBusy" @dragover.prevent @dragleave.prevent="dragging = false" @drop.prevent="droppedFolder">
          <span class="file"><Icon name="folder" class="file-icon" /><span class="file-copy"><span class="file-title">{{ folderName || '轨迹文件夹' }}</span><span v-if="!folderName" class="file-help">拖入文件夹，或点击选择</span></span></span>
          <span class="source-action">{{ readingFolder ? '正在选择…' : folderName ? '更换' : '选择文件夹' }}<Icon name="external" /></span>
        </button>
        <p v-if="errors.folder" id="folder-error" class="field-error">{{ errors.folder }}</p>
        <TrajectoryMetadata :files="files" :disabled="formBusy || !isSetup" @update="trajectoryMetadata = $event" />

        <section class="settings-row" aria-labelledby="runtime-title">
          <div class="runtime-head"><h2 id="runtime-title" class="setting-label">运行设置</h2><button type="button" class="model-toggle advanced-toggle" :disabled="formBusy" :aria-expanded="advancedOpen" aria-controls="advanced-settings" @click="advancedOpen = !advancedOpen"><span>高级设置</span><Icon name="chevron" /></button></div>
          <div class="runtime-fields">
            <label class="field"><span class="label">分析方式</span><span class="select-wrap"><select ref="modeInput" v-model="runtime.analysis_mode" class="input" :disabled="formBusy" :aria-invalid="!!errors.analysis_mode" aria-describedby="mode-error"><option value="auto">自动路由</option><option value="all">全部分析</option></select><Icon name="chevron" /></span><span v-if="errors.analysis_mode" id="mode-error" class="field-error">{{ errors.analysis_mode }}</span></label>
            <label class="field"><span class="label">并发数</span><input ref="concurrencyInput" v-model.number="runtime.concurrency" class="input" type="number" inputmode="numeric" min="1" max="64" step="1" :disabled="formBusy" :aria-invalid="!!errors.concurrency" aria-describedby="concurrency-error" @input="errors.concurrency = ''" /><span v-if="errors.concurrency" id="concurrency-error" class="field-error">{{ errors.concurrency }}</span></label>
          </div>
          <div v-show="advancedOpen" id="advanced-settings" class="advanced-fields">
            <label class="field" :class="{ 'inactive-field': runtime.analysis_mode === 'all' }"><span class="label">路由阈值</span><input ref="thresholdInput" v-model.number="runtime.route_threshold" class="input" type="number" inputmode="decimal" min="0" max="1" step="any" :disabled="formBusy || runtime.analysis_mode === 'all'" :aria-invalid="!!errors.route_threshold" aria-describedby="threshold-error" @input="errors.route_threshold = ''" /><span v-if="errors.route_threshold" id="threshold-error" class="field-error">{{ errors.route_threshold }}</span></label>
            <label class="field" :class="{ 'inactive-field': runtime.analysis_mode === 'all' }"><span class="label">Analyzer 上限</span><input ref="maxAnalyzersInput" v-model.number="runtime.max_analyzers" class="input" type="number" inputmode="numeric" min="1" max="500" step="1" placeholder="不限" :disabled="formBusy || runtime.analysis_mode === 'all'" :aria-invalid="!!errors.max_analyzers" aria-describedby="max-analyzers-error" @input="errors.max_analyzers = ''" /><span v-if="errors.max_analyzers" id="max-analyzers-error" class="field-error">{{ errors.max_analyzers }}</span></label>
            <label class="field"><span class="label">请求超时（秒）</span><input ref="timeoutInput" v-model.number="runtime.request_timeout" class="input" type="number" inputmode="numeric" min="1" max="3600" step="1" :disabled="formBusy" :aria-invalid="!!errors.request_timeout" aria-describedby="timeout-error" @input="errors.request_timeout = ''" /><span v-if="errors.request_timeout" id="timeout-error" class="field-error">{{ errors.request_timeout }}</span></label>
            <label class="field"><span class="label">重试次数</span><input ref="retriesInput" v-model.number="runtime.retries" class="input" type="number" inputmode="numeric" min="0" max="5" step="1" :disabled="formBusy" :aria-invalid="!!errors.retries" aria-describedby="retries-error" @input="errors.retries = ''" /><span v-if="errors.retries" id="retries-error" class="field-error">{{ errors.retries }}</span></label>
          </div>
        </section>

        <div class="model-head"><span class="setting-label">Model 连接</span><button type="button" class="model-toggle" :disabled="formBusy" :aria-expanded="connectionOpen" aria-controls="connection" @click="connectionOpen = !connectionOpen"><span>{{ connectionOpen ? '收起' : model || '设置' }}</span><Icon name="chevron" /></button></div>
        <div v-show="connectionOpen" id="connection" class="fields">
          <label class="field url-field"><span class="label">Base URL</span><input ref="urlInput" v-model="baseUrl" class="input" type="url" placeholder="https://api.example.com/v1" autocomplete="off" spellcheck="false" :disabled="formBusy" :aria-invalid="!!errors.base_url" aria-describedby="url-error" @input="errors.base_url = ''" /><span v-if="errors.base_url" id="url-error" class="field-error">{{ errors.base_url }}</span></label>
          <label class="field"><span class="label">API Key</span><input ref="keyInput" v-model="apiKey" class="input" type="password" placeholder="请输入 API Key" autocomplete="off" spellcheck="false" :disabled="formBusy" :aria-invalid="!!errors.api_key" aria-describedby="key-error" @input="errors.api_key = ''" /><span v-if="errors.api_key" id="key-error" class="field-error">{{ errors.api_key }}</span></label>
          <label class="field"><span class="label">Model</span><input ref="modelInput" v-model="model" class="input" placeholder="请输入 Model 名称" autocomplete="off" spellcheck="false" :disabled="formBusy" :aria-invalid="!!errors.model" aria-describedby="model-error" @input="errors.model = ''" /><span v-if="errors.model" id="model-error" class="field-error">{{ errors.model }}</span></label>
        </div>
        <div class="submit"><div class="connection-test"><button type="button" class="quiet" :disabled="formBusy" :aria-busy="connectionTest === 'testing'" @click="testConnection">{{ connectionTest === 'testing' ? '测试中…' : '测试连接' }}<Icon name="external" /></button><span class="connection-test-status" :class="connectionTest" role="status" aria-live="polite">{{ connectionTest === 'success' ? '连接成功' : connectionTest === 'failed' ? '连接失败' : '' }}</span></div><button class="primary" type="submit" :disabled="formBusy || active || trajectoryMetadata.loading || !!trajectoryMetadata.error" :title="active ? '当前分析结束后可开始新分析' : undefined"><span>{{ initializing ? '连接中…' : pending === 'upload' ? '上传中…' : restarting ? '重新分析' : '开始分析' }}</span><Icon name="arrow" /></button></div>
      </form>

      <section v-if="!isSetup && job" class="task" aria-label="当前分析">
        <template v-if="job.status !== 'completed'">
          <div class="active-row"><div class="active-copy"><div class="running-heading"><span class="status-dot" aria-hidden="true"></span><h1 class="active-title" aria-live="polite">{{ statusTitle }}</h1></div><p class="active-detail">{{ job.folder_name }}</p></div><div class="run-actions">
            <button v-if="active" ref="stopButton" type="button" class="stop" :disabled="!!pending || job.status === 'stopping'" @click="stopJob">{{ job.status === 'stopping' || pending === 'stop' ? '正在停止…' : '停止' }}</button>
            <button v-else-if="canResume" ref="resumeButton" type="button" class="primary" :disabled="!!pending" @click="resumeJob">{{ pending === 'resume' ? '继续中…' : '继续分析' }}<Icon name="arrow" /></button>
            <button v-if="!active && job.results_available" type="button" class="quiet" :disabled="!!pending" @click="downloadResults">{{ pending === 'download' ? '下载中…' : '下载已有结果' }}<Icon name="download" /></button>
          </div></div>
          <div class="progress-body"><div v-if="!indeterminate" class="count"><span>{{ completed }}</span><small>/ {{ total }}</small><span class="count-label">条轨迹</span></div><div class="track" :class="{ waiting: indeterminate }" role="progressbar" aria-label="轨迹分析进度" :aria-valuemin="0" :aria-valuemax="indeterminate ? undefined : total" :aria-valuenow="indeterminate ? undefined : completed" :aria-valuetext="indeterminate ? statusTitle : `${completed} / ${total} 条轨迹已完成`"><div class="fill" :style="{ width: indeterminate ? '100%' : `${progress}%` }"></div></div></div>
          <div v-if="resumeKeyOpen && canResume" class="resume-key"><label class="field"><span class="label">API Key</span><input ref="resumeInput" v-model="resumeApiKey" type="password" class="input" autocomplete="off" spellcheck="false" placeholder="输入 API Key 以继续" :disabled="!!pending" @keydown.enter.prevent="resumeJob" /></label></div>
          <p v-if="resumeUnavailableReason" class="field-error" role="status">{{ resumeUnavailableReason }}</p>
          <div class="active-footer"><span>{{ runtimeSummary }}</span><button v-if="job.status === 'stopped' || job.status === 'failed'" type="button" class="quiet" :disabled="!!pending" @click="editSettings(false)">{{ job.status === 'failed' ? '返回设置' : '修改设置' }}</button></div>
        </template>

        <template v-else>
          <div class="active-row result-row"><div class="active-copy"><div class="result-heading"><Icon name="check" class="result-mark" /><h1 class="active-title" aria-live="polite">分析完成</h1></div><p class="result-summary">{{ completed }} 条轨迹已完成</p><p class="active-detail result-folder">{{ job.folder_name }}</p></div><div class="report-actions"><a v-if="job.report_available" class="primary" :href="api.reportUrl(job.id)" target="_blank" rel="noopener noreferrer">查看报告<Icon name="external" /></a><button v-else type="button" class="primary" disabled>查看报告<Icon name="external" /></button><button v-if="job.results_available" ref="resultDownload" type="button" class="quiet" :disabled="!!pending" @click="downloadResults">{{ pending === 'download' ? '下载中…' : '下载诊断结果' }}<Icon name="download" /></button></div></div>
          <div class="active-footer complete-footer"><span>{{ runtimeSummary }}</span><button type="button" class="quiet" :disabled="!!pending" @click="editSettings(true)">新建分析<Icon name="plus" /></button></div>
        </template>
      </section>

      <ResultPreview v-if="!isSetup && job" :key="job.id" :job-id="job.id" :completed="completed" @error="logError($event, 'task')" />

      <section v-if="showLogs" class="logs" aria-labelledby="log-title">
        <div class="log-head"><h2 id="log-title">运行日志</h2><button type="button" class="quiet log-follow" :aria-pressed="following" @click="followLogs">{{ following ? '跟随最新' : '回到最新' }}</button></div>
        <textarea ref="logOutput" class="log-output" :value="displayedLogs" readonly spellcheck="false" wrap="soft" aria-label="运行日志" placeholder="等待日志…" @scroll="onLogScroll" @focus="pauseLogs" @select="pauseLogs"></textarea>
      </section>
    </main>
  </div>
</template>
