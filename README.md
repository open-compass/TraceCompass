# TrajectoryAnalyzer

Find out what went wrong in an agent run.

TrajectoryAnalyzer turns agent execution traces into structured findings:
what happened, which steps support the diagnosis, and whether the issue belongs
to the model, harness, tools, environment, or evaluator.

Use the CLI for batch analysis, browse results locally, and export a
self-contained HTML report.

[Quick start](docs/quickstart.md) ·
[Documentation](docs/README.md) ·
[简体中文](README.zh-CN.md)

## What you can do

- Analyze individual traces or batches of JSON/JSONL files.
- Inspect findings with step references and supporting evidence.
- Review saved results in a local web interface without rerunning analysis.
- Export HTML reports and save them as PDF through your browser.
- Invoke the same analyzer from an agent using a lightweight Skill.

## Install

Use Python 3.12+ and run the following from the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

python -m pip install -e .
```

Copy `.env.example` to `.env` and configure your analysis model:

```dotenv
LLM_API_KEY=your-api-key
LLM_MODEL=your-model
LLM_API_BASE=https://api.openai.com/v1
```

The model service must support the OpenAI Responses API.

## Analyze a trace

```bash
trajectory-analyzer examples/minimal-attempt.json \
  --analyzer instruction_following_failure \
  --no-route \
  --sample 0 \
  --output-dir analysis_output/example \
  --yes
```

Results are written to:

```text
analysis_output/example/
├── analysis_results.json
├── analysis_summary.json
└── analysis_summary.md
```

For a batch, pass a directory containing trajectory files:

```bash
trajectory-analyzer data/traces \
  --sample 0 \
  --max-concurrent 4 \
  --output-dir analysis_output/batch \
  --yes
```

`--sample 0` analyzes all attempts. Routing is enabled by default.

See [input formats](docs/input-formats.md) for supported data layouts and
conversion instructions.

## Browse results

Install the optional web dependencies and build the frontend once:

```bash
python -m pip install -e ".[web]"
npm --prefix webapp/frontend install
npm --prefix webapp/frontend run build
trajectory-web
```

Open `http://127.0.0.1:8765`.

Upload traces to run a new analysis, or import an existing
`analysis_results.json` to inspect saved findings without an API key.

## Export a report

```bash
trajectory-report -d results/ -o analysis_output/example/report.html
```

Open the HTML file in your browser. To create a PDF, choose
**Print → Save as PDF**.

Viewing saved results and generating reports do not call a model.

## Use as an agent Skill

Install the CLI in the agent's environment and register
[`skills/trajectory-analyzer`](skills/trajectory-analyzer)
with your Skill-compatible agent host.

See [Skill setup](docs/skills.md) for installation and invocation examples.

## Know the limits

- Automated findings require review; they are not ground-truth labels.
- Missing evidence, skipped checks, and analyzer failures are not clean results.
- Traces are sent to the model service you configure. Remove secrets and
  sensitive data before analysis.
- The web interface is intended for local use, not public deployment.

Configuration, result interpretation, and extension guides are available in
[docs/](docs/README.md).