import { isTrajectoryFile, type UploadFile } from './api'
import { fileReadError } from './fileErrors'
import scenarioCatalog from '../../scenario_catalog.json'

export interface MetadataOverride {
  source_file: string
  record_path: string
  model?: string | null
  harness?: string | null
  benchmark?: string | null
  scenario?: string | null
}

export interface TrajectoryMetadata {
  model: string | null
  models: string[]
  harness: string | null
  harness_version: string | null
  benchmark?: string | null
  scenario?: string | null
  source: { model: 'trajectory' | 'config' | 'unknown'; harness: 'trajectory' | 'config' | 'unknown'; benchmark?: 'trajectory' | 'config'; scenario?: 'trajectory' | 'config' }
}

export interface TrajectoryRecord extends TrajectoryMetadata {
  key: string
  source_file: string
  record_path: string
  task_id: string | null
  attempt_id: string | null
  edits: { model?: string | null; harness?: string | null; benchmark?: string | null; scenario?: string | null }
}

export interface MetadataUpdate {
  loading: boolean
  error: string
  overrides: MetadataOverride[]
  count: number
}

type ObjectValue = Record<string, unknown>
export type MetadataField = 'model' | 'harness' | 'benchmark' | 'scenario'
const metadataFields: MetadataField[] = ['model', 'harness', 'benchmark', 'scenario']
const fieldLabels = { model: 'Model', harness: 'Harness', benchmark: 'Benchmark', scenario: '场景' }
export const metadataChoices: Record<MetadataField, string[]> = {
  model: ['gpt-5.6-luna', 'gpt-5.6-sol', 'gpt-5.5', 'claude-opus-4-8-thinking', 'gemini-3.1-pro',
    'deepseek-v4-pro', 'deepseek-v4-flash-vision-exp', 'GLM-5.2-FP8', 'GLM-5.2-FP8-ac',
    'Kimi-K2.7-Code', 'Nex-N2.5-Max', 'qwen3.5-397b', 'minimax-m2.7'],
  harness: ['codex', 'openhands', 'mini_swe_agent', 'terminus2', 'openclaw', 'researchharness',
    'scicode_tool_use', 'naive_search_agent', 'qwen_code', 'openevolve', 'tau2', 'none'],
  benchmark: ['swebench_multilingual', 'swebench_pro', 'swebench_verified', 'terminal_bench_2_1',
    'deepsearchqa', 'frontierscience', 'frontier_engineering', 'gdpval_ac', 'pinchbench', 'scicode',
    'taubench', 'skillsbench', 'alfworld', 'gaia', 'hle_verified', 'sgi_deep_research'],
  // Explicit selections are passed to the report, ahead of its Benchmark mapping.
  scenario: scenarioCatalog.choices,
}
// Kept in sync with Python by the shared metadata-contract fixture tests.
export const SUPPORTED_ATIF_VERSIONS = [
  'ATIF-v1.0', 'ATIF-v1.1', 'ATIF-v1.2', 'ATIF-v1.3', 'ATIF-v1.4',
  'ATIF-v1.5', 'ATIF-v1.6', 'ATIF-v1.7', 'ATIF-v1.8',
] as const
export const MAX_METADATA_OVERRIDES = 20_000
export const MAX_METADATA_BYTES = 4 * 1024 * 1024
const object = (value: unknown): ObjectValue | null =>
  value !== null && typeof value === 'object' && !Array.isArray(value) ? value as ObjectValue : null

function name(value: unknown): string | null {
  if (typeof value !== 'string' || /[\p{Cc}\p{Cs}]/u.test(value)) return null
  const result = value.trim()
  return result && Array.from(result).length <= 200 ? result : null
}

const names = (values: unknown[]): string[] => [...new Set(values.map(name).filter((value): value is string => value !== null))]
const identifier = (value: unknown): string | null => name(value) ?? name(object(value)?.id) ?? name(object(value)?.name)
const pointer = (value: string) => value.replace(/~/g, '~0').replace(/\//g, '~1')
const displayId = (value: unknown) => typeof value === 'string' || typeof value === 'number' ? String(value) : null

function contexts(raw: ObjectValue, wrapper: ObjectValue): ObjectValue[] {
  return (raw === wrapper ? [raw] : [raw, wrapper]).flatMap(value =>
    [value, object(value.metadata), object(value.trajectory_metadata)].filter((entry): entry is ObjectValue => entry !== null))
}

/** Read only explicit runtime identity fields; never inspect prompts or analyzer settings. */
export function extractMetadata(raw: ObjectValue, wrapper: ObjectValue = raw): TrajectoryMetadata {
  const agent = object(raw.agent)
  const native = typeof raw.schema_version === 'string' && raw.schema_version.startsWith('ATIF')
  let models = native ? names([agent?.model_name, ...(Array.isArray(raw.steps)
    ? raw.steps.map(step => object(step)?.model_name) : [])]) : []
  let harness = native ? name(agent?.name) : null
  let harnessVersion = harness ? name(agent?.version) : null
  const candidates = contexts(raw, wrapper)
  if (!models.length) {
    for (const context of candidates) {
      models = Array.isArray(context.models) ? names(context.models) : []
      if (!models.length) {
        const model = ['model', 'model_name', 'agent_model', 'policy_model'].map(key => name(context[key])).find(Boolean)
        models = model ? [model] : []
      }
      if (models.length) break
    }
  }
  if (!harness) {
    for (const context of candidates) {
      for (const key of ['harness', 'framework', 'scaffold']) {
        const detail = object(context[key])
        harness = name(context[key]) ?? name(detail?.name)
        if (harness) {
          harnessVersion = name(detail?.version) ?? name(context.harness_version)
          break
        }
      }
      if (harness) break
    }
  }
  const sources = raw === wrapper ? [raw] : [raw, wrapper]
  if (!models.length) {
    const transcriptModels: unknown[] = []
    for (const source of sources) {
      const execution = object(object(source.artifacts)?.harness_execution)
      const transcript = execution?.transcript
      if (Array.isArray(transcript)) transcriptModels.push(...transcript.map(entry => object(object(entry)?.message)?.model))
    }
    models = names(transcriptModels)
  }
  if (!harness) {
    for (const source of sources) {
      const detail = object(object(source.extra)?.harness)
      harness = name(detail?.name)
      if (harness) { harnessVersion = name(detail?.version); break }
    }
  }
  // AC attempt metrics: usage.model/model_name may only be OpenHands' "default" alias.
  if (!models.length) {
    models = names(sources.map(source => object(object(source.extra)?.harness_metrics)?.llm_model))
  }
  if (!harness) {
    for (const source of sources) {
      const metrics = object(object(source.extra)?.harness_metrics)
      const openhands = object(metrics?.openhands_metrics)
      if (openhands && Object.keys(openhands).length) {
        harness = 'openhands'
        const plan = object(object(object(source.meta)?.plan)?.harness_plan)
        harnessVersion = name(plan?.openhands_version)
        break
      }
    }
  }
  const result: TrajectoryMetadata = {
    model: models.length ? models.join(' / ') : null, models, harness,
    harness_version: harnessVersion,
    source: { model: models.length ? 'trajectory' : 'unknown', harness: harness ? 'trajectory' : 'unknown' },
  }
  const reportKeys = {
    benchmark: ['benchmark', 'dataset', 'suite', 'task_suite'],
    scenario: ['scenario', 'task_type', 'domain'],
  }
  const unknown = new Set(['-', 'unknown', 'none', 'null', 'n/a', '__uncategorized__', '未知', '未分类'])
  for (const field of ['benchmark', 'scenario'] as const) {
    const known = candidates.flatMap(context => reportKeys[field].map(key => identifier(context[key])))
      .find(value => value !== null && !unknown.has(value.toLowerCase()))
    if (known) { result[field] = known; result.source[field] = 'trajectory' }
  }
  return result
}

type RunContext = Partial<Record<MetadataField, string>>
/** Only known manifest identifiers are read, never prompts, credentials or judge settings. */
export function configMetadata(filename: string, document: unknown): RunContext | null {
  let value = object(document) ?? {}
  filename = filename.toLowerCase()
  if (filename === 'run_info.json') value = object(value.request) ?? {}
  else if (filename === 'result.json') {
    const config = object(value.config)
    const task = object(config?.task), agent = object(config?.agent)
    if (!task || !agent || !Object.keys(task).length || !Object.keys(agent).length) return null
    let benchmark = name(task.source) ?? name(value.source)
    if (benchmark === 'terminal-bench/terminal-bench-2-1') benchmark = 'terminal_bench_2_1'
    return Object.fromEntries(Object.entries({ benchmark, model: name(agent.model_name), harness: name(agent.name) })
      .filter((entry): entry is [string, string] => entry[1] !== null))
  } else if (filename !== 'params.json') return null
  if (!object(value.benchmark) || !object(value.model)) return null
  return Object.fromEntries(metadataFields.flatMap(field => {
    const id = identifier(value[field])
    return id ? [[field, id]] : []
  }))
}

export function supplementUploadMetadata(record: TrajectoryMetadata, source: string, configs: Map<string, RunContext>): void {
  const parts = source.split('/').slice(0, -1)
  for (;;) {
    const config = configs.get(parts.join('/'))
    if (config) {
      for (const field of metadataFields) {
        const value = config[field]
        if (!record[field] && value) {
          record[field] = value
          record.source[field] = 'config'
          if (field === 'model') record.models = [value]
        }
      }
      return
    }
    if (!parts.length) return
    parts.pop()
  }
}

class MetadataInputError extends Error {}

function recognized(raw: ObjectValue): boolean {
  const version = raw.schema_version
  if (typeof version === 'string' && version.startsWith('ACTF')) {
    if (version !== 'ACTF_v1.0') throw new MetadataInputError('仅支持 ACTF_v1.0')
    if (!Array.isArray(raw.steps) || raw.steps.some(step => !object(step))) throw new Error('invalid ACTF steps')
    return true
  }
  if (typeof version === 'string' && version.startsWith('ATIF')) {
    if (!(SUPPORTED_ATIF_VERSIONS as readonly string[]).includes(version)) {
      throw new MetadataInputError('仅支持 ATIF-v1.0 至 ATIF-v1.8')
    }
    if (!object(raw.agent) || !Array.isArray(raw.steps)) throw new Error('invalid ATIF structure')
    return true
  }
  if ('actions' in raw && ('objective' in raw || 'task_website' in raw)) return true
  if ('steps' in raw && 'agent' in raw) throw new MetadataInputError('请提供受支持的 ATIF schema_version')
  return false
}

function records(value: unknown, file: string, path: string): TrajectoryRecord[] {
  if (Array.isArray(value)) return value.flatMap((entry, index) => records(entry, file, `${path}/${index}`))
  const wrapper = object(value)
  if (!wrapper) return []
  const attempts = object(wrapper.attempts)
  if (attempts) {
    const { attempts: _, ...parent } = wrapper
    return Object.entries(attempts).flatMap(([id, attempt]) => {
      const entry = object(attempt)
      if (!entry) throw new Error(`尝试 ${id} 必须是对象`)
      return record({ ...parent, ...entry }, file, `${path}/attempts/${pointer(id)}`, id)
    })
  }
  return record(wrapper, file, path)
}

function record(wrapper: ObjectValue, file: string, path: string, attemptId?: string): TrajectoryRecord[] {
  const wrapped = 'trajectory' in wrapper
  const raw = wrapped ? object(wrapper.trajectory) : wrapper
  if (!raw || !recognized(raw)) {
    if (wrapped) throw new Error('trajectory 不是受支持的轨迹对象')
    return []
  }
  return [{
    ...extractMetadata(raw, wrapper),
    key: JSON.stringify([file, path]), source_file: file, record_path: path,
    task_id: displayId(wrapper.task_id), attempt_id: attemptId ?? displayId(wrapper.attempt_id), edits: {},
  }]
}

/** Matches the upload reader's physical JSONL lines and JSON/attempt record paths. */
export function readMetadata(text: string, sourceFile: string): TrajectoryRecord[] {
  const file = sourceFile.replace(/\\/g, '/')
  if (!isTrajectoryFile(file)) return []
  const clean = text.replace(/^\uFEFF/, '')
  let location = ''
  try {
    if (/\.jsonl$/i.test(file)) {
      return clean.split(/\r\n|\r|\n/).flatMap((line, index) => {
        location = `line:${index + 1}`
        return line.trim() ? records(JSON.parse(line), file, location) : []
      })
    }
    return records(JSON.parse(clean), file, '')
  } catch (error) {
    // Parse error messages may include source text. Show only the file and record location.
    const reason = error instanceof MetadataInputError ? error.message : error instanceof SyntaxError ? 'JSON 格式有误' : '轨迹结构有误'
    throw new Error(`${file}${location ? `（第 ${location.slice(5)} 行）` : ''}：${reason}。`)
  }
}

export async function scanMetadata(files: UploadFile[], current: () => boolean = () => true): Promise<TrajectoryRecord[] | null> {
  const output: TrajectoryRecord[] = []
  const sources = new Map<string, Map<string, RunContext>>()
  for (const entry of files) {
    if (!current()) return null
    if (!isTrajectoryFile(entry.path)) continue
    if (entry.file.size > 256 * 1024 * 1024) throw new Error(`${entry.path}：单个文件不能超过 256 MB。`)
    let text: string
    try { text = await entry.file.text() }
    catch (error) { throw fileReadError(entry.path, error) }
    if (!current()) return null
    for (const record of readMetadata(text, entry.path)) output.push(record)
    const path = entry.path.replace(/\\/g, '/')
    const filename = path.split('/').at(-1)!.toLowerCase()
    if (['params.json', 'run_info.json', 'result.json'].includes(filename)) {
      const context = configMetadata(filename, JSON.parse(text.replace(/^\uFEFF/, '')))
      if (context !== null) {
        const directory = path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : ''
        if (!sources.has(directory)) sources.set(directory, new Map())
        sources.get(directory)!.set(filename, context)
      }
    }
    // Large folders should leave time for painting and a replacement folder selection.
    await new Promise<void>(resolve => setTimeout(resolve, 0))
  }
  const configs = new Map([...sources].map(([directory, files]) => [directory,
    Object.assign({}, ...['result.json', 'params.json', 'run_info.json'].map(file => files.get(file) ?? {})) as RunContext]))
  for (const record of output) supplementUploadMetadata(record, record.source_file, configs)
  return current() ? output : null
}

export function metadataValue(record: TrajectoryRecord, field: MetadataField): string {
  // Reading an absent edit lets reactive consumers track the first manual change.
  const edited = record.edits[field]
  return (Object.hasOwn(record.edits, field) ? edited : record[field]) ?? ''
}

function editedMetadata(record: TrajectoryRecord, field: MetadataField, value: string): TrajectoryRecord['edits'] {
  const edits = { ...record.edits }
  if (field === 'scenario') validateManualValue(field, value)
  // Returning to the automatic value restores its original model list and provenance.
  if (value === (record[field] ?? '')) {
    delete edits[field]
    return edits
  }
  if (field !== 'scenario') validateManualValue(field, value)
  // Preserve spaces while typing names such as "Qwen Code"; normalize on export.
  edits[field] = value || null
  return edits
}

function validateManualValue(field: MetadataField, value: string): void {
  const trimmed = value.trim()
  if ((trimmed && !name(value)) || /[\p{Cc}\p{Cs}]/u.test(value)) throw new Error(`${fieldLabels[field]} 最多 200 个字符，且不能包含控制字符。`)
  if (field === 'scenario' && trimmed && !metadataChoices.scenario.includes(trimmed)) throw new Error('请选择列表中的场景。')
}

function validateChanges(records: TrajectoryRecord[], changes: Map<string, TrajectoryRecord['edits']>): void {
  const overrides = metadataOverrides(records.map(record => changes.has(record.key)
    ? { ...record, edits: changes.get(record.key)! } : record))
  if (overrides.length > MAX_METADATA_OVERRIDES) throw new Error('轨迹信息最多修改 20000 条，请缩小应用范围。')
  if (new TextEncoder().encode(JSON.stringify(overrides)).byteLength > MAX_METADATA_BYTES) {
    throw new Error('轨迹信息超过 4 MB，请缩小应用范围或缩短填写内容。')
  }
}

export function editMetadata(
  record: TrajectoryRecord, field: MetadataField, value: string, allRecords: TrajectoryRecord[] = [record],
): void {
  const edits = editedMetadata(record, field, value)
  validateChanges(allRecords, new Map([[record.key, edits]]))
  record.edits = edits
}

/** One folder-level selection, applied atomically to every trajectory, including clears. */
export function applyMetadataField(records: TrajectoryRecord[], field: MetadataField, value: string): void {
  const changes = new Map(records.map(record => [record.key, editedMetadata(record, field, value)]))
  validateChanges(records, changes)
  for (const record of records) record.edits = changes.get(record.key)!
}

export function applyMetadataBatch(
  records: TrajectoryRecord[], model: string, harness: string, mode: 'missing' | 'replace',
  allRecords: TrajectoryRecord[] = records,
  benchmark = '',
  scenario = '',
): { changedRecords: number; changedFields: number } {
  if (mode !== 'missing' && mode !== 'replace') throw new Error('请选择有效的批量修改方式。')
  const supplied = { model, harness, benchmark, scenario }
  // Validate the whole batch before changing any row.
  for (const field of metadataFields) {
    validateManualValue(field, supplied[field])
    supplied[field] = supplied[field].trim()
  }
  let changedRecords = 0
  let changedFields = 0
  const changes = new Map<string, TrajectoryRecord['edits']>()
  for (const record of records) {
    let changed = false
    let edits = record.edits
    for (const field of metadataFields) {
      const current = metadataValue(record, field).trim()
      const next = supplied[field]
      // Empty batch inputs leave that field alone, including in replace mode.
      if (!next || current === next || (mode === 'missing' && current)) continue
      edits = editedMetadata({ ...record, edits }, field, next)
      changedFields++
      changed = true
    }
    if (changed) { changes.set(record.key, edits); changedRecords++ }
  }
  validateChanges(allRecords, changes)
  for (const record of records) if (changes.has(record.key)) record.edits = changes.get(record.key)!
  return { changedRecords, changedFields }
}

export interface MetadataFolder {
  /** Relative to the same upload location as source_file, including its root name. */
  path: string
  /** Relative to the uploaded root folder, for display. */
  label: string
  count: number
}

export function metadataFolders(records: TrajectoryRecord[]): MetadataFolder[] {
  const folders = new Map<string, MetadataFolder>()
  for (const record of records) {
    const parts = record.source_file.replace(/\\/g, '/').split('/')
    // Skip the first segment (the upload root) and the last segment (the file).
    for (let length = 2; length < parts.length; length++) {
      const path = parts.slice(0, length).join('/')
      const folder = folders.get(path)
      if (folder) folder.count++
      else folders.set(path, { path, label: parts.slice(1, length).join('/'), count: 1 })
    }
  }
  return [...folders.values()].sort((left, right) => left.path < right.path ? -1 : left.path > right.path ? 1 : 0)
}

export function metadataFolderRows(records: TrajectoryRecord[], path: string): TrajectoryRecord[] {
  const directory = path.replace(/\\/g, '/').replace(/\/+$/, '')
  if (!directory) return []
  const prefix = `${directory}/`
  return records.filter(record => record.source_file.replace(/\\/g, '/').startsWith(prefix))
}

export function metadataOverrides(records: TrajectoryRecord[]): MetadataOverride[] {
  return records.flatMap(record => {
    const result: MetadataOverride = { source_file: record.source_file, record_path: record.record_path }
    for (const field of metadataFields) {
      const value = record.edits[field]?.trim() || null
      if (Object.hasOwn(record.edits, field) && value !== (record[field] ?? null)) result[field] = value
    }
    return metadataFields.some(field => Object.hasOwn(result, field)) ? [result] : []
  })
}

export function metadataSummary(records: TrajectoryRecord[]) {
  const models = new Set<string>()
  const harnesses = new Set<string>()
  const benchmarks = new Set<string>()
  let missing = 0
  for (const record of records) {
    const model = metadataValue(record, 'model').trim()
    const harness = metadataValue(record, 'harness').trim()
    const benchmark = metadataValue(record, 'benchmark').trim()
    if (!model || !harness || !benchmark) missing++
    if (Object.hasOwn(record.edits, 'model') && model !== (record.model ?? '')) { if (model) models.add(model) }
    else for (const name of record.models) models.add(name)
    if (harness) harnesses.add(harness)
    if (benchmark) benchmarks.add(benchmark)
  }
  return { count: records.length, models: models.size, harnesses: harnesses.size, benchmarks: benchmarks.size, missing }
}
