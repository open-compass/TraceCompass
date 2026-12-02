const pathError = '文件路径可能过长或无法访问，请缩短路径后重试。'
const reasons: Record<string, string> = {
  // Chromium on Windows can report either code for an existing long-path file.
  // Browser File objects do not expose the full local path, so keep this conditional.
  NotFoundError: pathError,
  NotReadableError: pathError,
  NotAllowedError: '没有文件读取权限。',
  SecurityError: '浏览器拒绝访问文件。',
  AbortError: '文件读取已中止。',
}

class FileReadError extends Error {}

/** Preserve the original failing path through recursive folder reads. */
export function fileReadError(path: string, error: unknown): Error {
  if (error instanceof FileReadError) return error
  const code = error !== null && typeof error === 'object' && 'name' in error ? error.name : undefined
  const reason = typeof code === 'string' && Object.hasOwn(reasons, code) ? reasons[code] : '文件读取失败。'
  return new FileReadError(`${path}：${reason}`)
}
