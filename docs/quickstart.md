# Quick start

## Install

Requires Python 3.12+.

```bash
python -m venv .venv
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

python -m pip install -e . anthropic
```

The CLI imports the Anthropic SDK during analyzer discovery, including
offline runs. Install it explicitly with this checkout. To use your own
`ACTF`, `ATIF`, `AgentDiagnose` or `messages` data, see [Input formats](input-formats.md).

## Check the installation without an API call

The [included example](../examples/frontierscience--naive_search_agent--gpt-5.6-sol/details/frontierscience_olympiad_0000_olympiad.json)
contains one attempt with one step. Run this command from the repository root.

```bash
trajectory-analyzer examples/frontierscience--naive_search_agent--gpt-5.6-sol/details/frontierscience_olympiad_0000_olympiad.json \
  --analyzer BasicMetricAnalyzer \
  --no-route \
  --sample 0 \
  --output-dir analysis_output/offline \
  --yes
```

In `analysis_output/offline/analysis_results.json`, check that
`analysis_result.BasicMetricAnalyzer.details.total_steps` equals `1`.

## Analyze a trace

For model-based analysis, copy `.env.example` to `.env` and configure
the provider. This example uses the default OpenAI Responses API.

```dotenv
LLM_API_KEY=your-api-key
LLM_MODEL=your-model
LLM_API_BASE=https://api.openai.com/v1
```

For Chat Completions and Anthropic Messages, see [Configuration](configuration.md).
The following command sends trace content to the configured model service.

```bash
trajectory-analyzer examples/frontierscience--naive_search_agent--gpt-5.6-sol/details/frontierscience_olympiad_0000_olympiad.json \
  --analyzer instruction_following_failure \
  --no-route \
  --sample 0 \
  --output-dir analysis_output/example \
  --yes
```

The output directory contains analysis results and summaries. See
[Understanding results](results.md) before interpreting findings.

## View results and export a report

Install and build the optional web interface as described in
[Web interface and reports](web-and-reports.md). Saved results can be reviewed
without rerunning analysis.
