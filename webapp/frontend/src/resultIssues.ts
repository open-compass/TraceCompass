export interface Issue {
  analyzer: string
  title: string
}

function object(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

export function resultIssues(row: Record<string, unknown>): { issues: Issue[]; hasErrors: boolean } {
  const issues: Issue[] = []
  let hasErrors = false
  for (const [analyzer, value] of Object.entries(object(row.analysis_result))) {
    const result = object(value)
    const details = object(result.details)
    if (details.analyzer_error) { hasErrors = true; continue }
    if (result.is_badcase !== true) continue
    issues.push({
      analyzer,
      title: String(details.name_zh || details.name_en || details.label || analyzer),
    })
  }
  return { issues, hasErrors }
}
