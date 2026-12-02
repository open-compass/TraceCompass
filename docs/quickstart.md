# Quick start

## Install

Requires Python 3.12+.

```bash
python -m venv .venv
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

python -m pip install -e .
```

For model-based analysis, configure the Responses API in `.env`:

```dotenv
LLM_API_KEY=your-api-key
LLM_MODEL=your-model
LLM_API_BASE=https://api.openai.com/v1
```

## Check the installation without an API call

```bash
trajectory-analyzer examples/minimal-attempt.json \
  --analyzer BasicMetricAnalyzer \
  --no-route \
  --sample 0 \
  --output-dir analysis_output/offline \
  --yes
```

## Analyze a trace

```bash
trajectory-analyzer examples/minimal-attempt.json \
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
