<div align="center">

<!-- Logo: stored in the repo at assets/logo.png, or use an external URL -->
<img src="docs/images/logo.png" alt="Project Logo" width="320"/>

<!-- Project name -->
<!-- <h1>TraceCompass</h1> -->

<!-- One-line description -->
<!-- <p><em>A tool for evidence-based diagnosis of AI agent execution traces.</em></p> -->

<!-- Badges: arXiv / License / Python, etc. -->
<p>
  <!-- arXiv badge -->
  <a href="https://arxiv.org/abs/XXXX.XXXXX">
    <img src="https://img.shields.io/badge/arXiv-XXXX.XXXXX-b31b1b.svg" alt="Report"/>
  </a>
  <!-- License badge (MIT example) -->
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-Apache%20License%202.0-blue" alt="License"/>
  </a>
  <!-- Python version -->
  <img src="https://img.shields.io/badge/python-3.12%2B-blue.svg" alt="Python"/>
  <!-- GitHub Stars (optional, replace owner/repo) -->
  <!-- <a href="https://github.com/OWNER/REPO">
    <img src="https://img.shields.io/github/stars/OWNER/REPO?style=social" alt="Stars"/>
  </a> -->
</p>

</div>

<!-- [Quick start](docs/quickstart.md) · -->
<!-- [Documentation](docs/README.md) · -->
<!-- [简体中文](README.zh-CN.md) -->

<p align="center">
  <a href="https://github.com/JiaQiSJTU/TraceCompass/blob/master/docs/quickstart.md">Quick start</a> ·
  <a href="docs/input-formats.md">Input formats</a> ·
  <a href="https://github.com/JiaQiSJTU/TraceCompass/blob/master/docs/README.md">Documentation</a> ·
  <a href="https://github.com/JiaQiSJTU/TraceCompass/blob/master/README.zh-CN.md">简体中文</a>
</p>

Large language model (LLM) agent benchmarks remain overwhelmingly outcome-centric, compressing multi-turn execution trajectories into scalar scores that obscure why failed runs break down and conceal erroneous behaviors within passing trajectories. Meanwhile, existing error categorizations largely focus on narrow scenarios with fragmented definitions. TraceCompass introduces an open-source, lifecycle-structured taxonomy of 66 behavioral error types spanning 5 execution phases and 23 operational dimensions, equipped with six-way fault attribution across model, harness, tool, environment, grader, and owner. Each error type is organized as a structured specification defining its positive evidence, exclusions, closest alternatives, and required inputs, providing a unified reference for characterizing erroneous agent behaviors across both passing and failing trajectories.

Use the CLI for batch analysis, browse results locally, and export a
self-contained HTML report.

> [!NOTE]
> This repository is continuously under construction.


## What you can do

- Analyze individual traces or batches of JSON/JSONL files.
- Inspect findings with step references and supporting evidence.
- Review saved results in a local web interface without rerunning analysis.
- Export HTML reports and save them as PDF through your browser.
- Invoke the same analyzer from an agent using a lightweight Skill.

## Supported trajectory formats

| Format | Supported input | How to analyze it |
| --- | --- | --- |
| [`ACTF`](docs/input-formats.md#actf) | [AgentCompass](https://github.com/open-compass/AgentCompass) task or attempt records with `trajectory.steps` | Pass the record directly to `trajectory-analyzer`. |
| [`ATIF`](docs/input-formats.md#atif) | [Harbor](https://github.com/harbor-framework/harbor) trajectories from `ATIF-v1.0` through `ATIF-v1.8` | Convert with `trajectory-convert-atif`. |
| [`AgentDiagnose`](docs/input-formats.md#agentdiagnose) | [Normalized JSON](https://github.com/oootttyyy/AgentDiagnose) with `objective` and `actions` | Convert with `trajectory-convert-agentdiagnose`. |
| [`messages`](docs/input-formats.md#messages) | [OpenAI-style conversations](src/converter/messages.py) in `JSON` or `JSONL` | Convert with `trajectory-convert-messages`. |

Each converter produces standalone `ACTF` trajectories. [Wrap each one in an attempt](docs/input-formats.md#wrap-a-standalone-trajectory)
before running `trajectory-analyzer`. For batches, use [`JSON`, `JSONL`, or a directory](docs/input-formats.md#batch-input).

## Install

Use Python 3.12+ and run the following from the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

python -m pip install -e . anthropic
```

Copy `.env.example` to `.env` and configure your analysis model:

```dotenv
LLM_API_KEY=your-api-key
LLM_MODEL=your-model
LLM_API_BASE=https://api.openai.com/v1
```

The default API is OpenAI Responses. See [Configuration](docs/configuration.md)
for Chat Completions and Anthropic Messages.

## Analyze a trace

```bash
trajectory-analyzer examples/frontierscience--naive_search_agent--gpt-5.6-sol/details/frontierscience_olympiad_0000_olympiad.json \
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

<!-- ## Browse results

Install the optional web dependencies and build the frontend once:

```bash
python -m pip install -e ".[web]"
npm --prefix webapp/frontend install
npm --prefix webapp/frontend run build
trajectory-web
```

Open `http://127.0.0.1:8765`.

Upload traces to run a new analysis, or import an existing
`analysis_results.json` to inspect saved findings without an API key. -->

## Export a report

```bash
trajectory-report -d results/
```

Open the HTML file in your browser. To create a PDF, choose
**Print → Save as PDF**.

Generate a report, with an optional setting for whether to call a model; generating reports from existing drafts do not call a model.

## Use as an agent Skill

Install the CLI in the agent's environment and register
[`skills/trajectory-analyzer`](skills/trajectory-analyzer)
with your Skill-compatible agent host.

See [Skill setup](docs/skills.md) for installation and invocation examples.

## Know the limits

- **Human review required:** Automated findings should be reviewed and not treated as ground-truth labels.
- **Non-verdict states:** Missing evidence, skipped checks, and analyzer failures do not indicate error-free execution.
- **Data privacy:** Traces are sent to the model service you configure. Remove secrets and sensitive data before analysis.
- **Local web UI:** The web interface is intended for local use rather than public deployment.

Configuration, result interpretation, and extension guides are available in
[docs/](docs/README.md).

## 🖊️ Citation

If you find TraceCompass helpful in your research or project, feel free to cite it:

```bibtex
@techreport{zhang2026tracecompass,
  title       = {{TraceCompass}: A Taxonomy-Guided Framework for Diagnosing and Improving {LLM} Agents},
  author      = {Yihan Zhang and Dun Pei and Qi Jia and Yuchen Sun and Ye Shen and Yijin Guo and Xiaorong Zhu and Zerun Ma and Dongsheng Zhu and Shufan Jiang and Yiheng Wang and Chi Zhang and Wenlong Zhang and Dingbo Yuan and Guangtao Zhai},
  institution = {Shanghai Artificial Intelligence Laboratory},
  year        = {2026},
  url         = {https://github.com/open-compass/TraceCompass}
}
```

## Future work
The front-end for track uploads is currently under development and will be launched as soon as possible.

<!-- **NOTE**: The website has been deployed on the internal network and is now available for use; for further details, please contact the repository owner. -->
