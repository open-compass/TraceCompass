# Configuration

## Model service

Set the following variables in the process environment or repository `.env`:

| Variable | Purpose |
|---|---|
| `LLM_API_KEY` | API credential |
| `LLM_MODEL` | Model identifier |
| `LLM_API_BASE` | Responses API base URL |
| `LLM_TIMEOUT` | Optional request timeout |

The core analyzer uses the OpenAI Responses API. A service supporting only
`/chat/completions` is not sufficient.

Never commit `.env` or pass API credentials as command-line arguments.

## Sampling and routing

- `--sample 0` analyzes all loaded attempts.
- A positive `--sample N` limits sampling to N attempts per category.
- `--seed` makes sampling repeatable.
- Routing is enabled by default.
- `--no-route` executes all selected analyzers, or all analyzers if none are
  specified.
- Use `--analyzer` to choose specific registered analyzer IDs.
- Use `--yes` for non-interactive runs.

## Concurrency and retries

`--max-concurrent` controls concurrent analyzer calls. `--retries` retries
analyzer exceptions; it does not turn a failed analysis into a valid verdict.

Start with a small sample and modest concurrency when using a paid service.

## Resume

`--resume` reuses successful results from the selected output directory.
Use it only when the input identity and analysis configuration are compatible.
The core CLI writes results at batch completion and should not be treated as a
live checkpoint system.