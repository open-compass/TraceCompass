# Configuration

## Model service

For model-based analyzers, set the following variables in the process environment
or in the repository's `.env` when running from a source checkout.

| Variable | Purpose |
|---|---|
| `LLM_API_KEY` | Credential for the selected provider |
| `LLM_MODEL` | Model identifier. The CLI option `--model` overrides it for the run. |
| `LLM_PROVIDER` | `openai` (default) or `anthropic` |
| `LLM_API` | For the OpenAI provider, use `responses` (default) or `chat` for Chat Completions. The Anthropic provider uses the Messages API. |
| `LLM_API_BASE` | SDK base URL. Defaults to `https://api.openai.com/v1` or `https://api.anthropic.com` according to the provider. |
| `LLM_TIMEOUT` | Request timeout in seconds (default 60) |
| `LLM_DISABLE_JSON_MODE` | Set to `1` if an OpenAI-compatible endpoint cannot accept the JSON format option. The model must still return valid JSON. |

Keep credentials out of version control and command-line arguments.
The offline metric analyzers run without API credentials.

## Sampling and routing

- `--sample 0` analyzes all loaded attempts.
- A positive `--sample N` limits sampling to N attempts per category (default 50).
- `--seed` controls the random sample (default 42).
- Routing is enabled by default.
- `--no-route` executes all selected analyzers, or all analyzers if none are
  specified.
- Pass one or more registered IDs after a single `--analyzer` option.
- Use `--yes` for non-interactive runs.

## Concurrency and retries

`--max-concurrent` limits concurrent analyzer calls (default 16). If an
analyzer raises an exception, `--retries N` allows up to N further attempts
(default 0). The delay starts at `--retry-delay` seconds (default 2) and
doubles after each retry.

## Resume

`--resume` reads `analysis_results.json` in the output directory.
Use `--resume-from PATH` for a results file elsewhere. The CLI matches attempts
by `(task_id, attempt_id)`. Keep these pairs unique and reuse results only for
the same input and model configuration. For selected analyzers, missing results,
execution errors, previous routing skips, and outdated spec versions are
recomputed. Successful results can carry over even when an analyzer is omitted
from the new selection. The CLI writes the result files at batch completion.
