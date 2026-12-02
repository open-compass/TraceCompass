import type { MetadataOverride } from './trajectoryMetadata'

export type JobStatus = 'preparing' | 'running' | 'stopping' | 'stopped' | 'completed' | 'failed'

export interface RunSettings {
  analysis_mode: 'auto' | 'all'
  concurrency: number
  route_threshold: number
  max_analyzers: number | null
  request_timeout: number
  retries: number
}

export interface Job {
  id: string
  status: JobStatus
  folder_name: string
  run_settings: RunSettings
  base_url: string
  model: string
  completed: number
  total: number
  report_available: boolean
  results_available: boolean
  resume_available?: boolean
  resume_unavailable_reason?: string | null
  created_at: string
  updated_at: string
}

export interface Settings {
  protocol: 'responses'
  runtime_defaults: RunSettings
}

export interface LogPage {
  lines: Array<{ id: number; text: string }>
  cursor: number
}

export interface ResultItem {
  id: string
  task_id: string
  attempt_id: string
}

export interface ResultPage {
  items: ResultItem[]
  total: number
}

export interface Connection {
  base_url: string
  api_key: string
  model: string
}

export interface UploadFile {
  file: File
  path: string
}

export function isTrajectoryFile(path: string): boolean {
  const name = path.toLowerCase()
  return (name.endsWith('.json') || name.endsWith('.jsonl')) && !name.endsWith('.source.json')
}

export class ApiError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message)
    this.name = 'ApiError'
  }
}

async function request<T>(path: string, read: (response: Response) => Promise<T>, init: RequestInit = {}, timeout = 30_000): Promise<T> {
  const controller = new AbortController()
  const abort = () => controller.abort()
  if (init.signal?.aborted) controller.abort()
  else init.signal?.addEventListener('abort', abort, { once: true })
  const timer = window.setTimeout(abort, timeout)
  try {
    const response = await fetch(`/api${path}`, {
      ...init,
      cache: 'no-store',
      credentials: 'same-origin',
      signal: controller.signal,
    })
    if (!response.ok) {
      const raw = await response.text()
      let message = raw || response.statusText
      try {
        const body = JSON.parse(raw)
        if (typeof body.detail === 'string') message = body.detail
        else if (body.detail !== undefined) message = JSON.stringify(body.detail)
      } catch { /* Non-JSON responses are still useful in the log. */ }
      throw new ApiError(message, response.status)
    }
    return await read(response)
  } finally {
    window.clearTimeout(timer)
    init.signal?.removeEventListener('abort', abort)
  }
}

async function json<T>(path: string, init?: RequestInit, timeout?: number): Promise<T> {
  return request(path, response => response.json() as Promise<T>, init, timeout)
}

const jobPath = (id: string) => `/jobs/${encodeURIComponent(id)}`

export const api = {
  settings: (signal?: AbortSignal) => json<Settings>('/settings', { signal }),
  current: (signal?: AbortSignal) => json<Job | null>('/jobs/current', { signal }),
  job: (id: string, signal?: AbortSignal) => json<Job>(jobPath(id), { signal }),
  logs: (id: string, after?: number, signal?: AbortSignal) =>
    json<LogPage>(`${jobPath(id)}/logs${after === undefined ? '' : `?after=${after}`}`, { signal }),
  results: (id: string, signal?: AbortSignal) =>
    json<ResultPage>(`${jobPath(id)}/results`, { signal }),
  result: (id: string, resultId: string, signal?: AbortSignal) =>
    json<Record<string, unknown>>(`${jobPath(id)}/results/${encodeURIComponent(resultId)}`, { signal }),
  reportUrl: (id: string) => `/api${jobPath(id)}/report`,
  testConnection: (settings: Connection, signal?: AbortSignal) =>
    json<{ ok: true; elapsed_ms: number }>('/connection/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(settings),
      signal,
    }, 30_000),
  async create(files: UploadFile[], settings: Connection & RunSettings, metadata: MetadataOverride[] = []): Promise<Job> {
    const body = new FormData()
    for (const { file, path } of files) {
      if (isTrajectoryFile(path)) body.append('files', file, path)
    }
    body.append('settings', JSON.stringify(settings))
    body.append('metadata', JSON.stringify(metadata))
    // Folder uploads may be large; only the upload request gets a longer timeout.
    return json<Job>('/jobs', { method: 'POST', body }, 30 * 60_000)
  },
  stop: (id: string) => json<Job>(`${jobPath(id)}/stop`, { method: 'POST' }),
  resume: (id: string, api_key: string) => json<Job>(`${jobPath(id)}/resume`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ api_key }),
  }),
  async download(id: string): Promise<Blob> {
    return request(`${jobPath(id)}/download`, response => response.blob(), {}, 5 * 60_000)
  },
}
