# Architecture

## Analysis path

```text
JSON or JSONL attempt records
       ↓
input loading and attempt expansion
       ↓
feature extraction and analyzer routing
       ↓
registered analyzers
       ↓
analysis_results.json and summaries
```

[The CLI](../../src/main.py) parses options, samples attempts by category,
and writes result files. [The pipeline](../../src/pipeline.py) loads attempts,
runs the selected analyzers, reuses previous results on request, and builds
summaries. [The router](../../src/router.py) selects analyzers for each attempt
using trajectory features and routing rules. Analyzer implementations and
`ErrorSpec` definitions live in [src/analyzers](../../src/analyzers/).

[Input converters](../input-formats.md) turn `ATIF`, `AgentDiagnose` and OpenAI-style
`messages` records into standalone `ACTF` trajectories. The analyzer reads each
trajectory from its enclosing attempt record.

## Web and reports

The web service uploads traces and manages local jobs. Workers call the same
analysis pipeline used by the CLI. Reporting reads saved results and produces
a local HTML report without rerunning analysis.

The web interface and report renderer are presentation layers; they should not
implement separate error-detection logic.

## Extending the system

Plugins are imported Python modules and must be trusted. A registered analyzer
must return the standard `AnalyzerResult` shape. See
[Adding analyzers](adding-analyzers.md).