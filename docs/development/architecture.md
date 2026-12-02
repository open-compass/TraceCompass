# Architecture

## Analysis path

```text
JSON / JSONL input
       ↓
input loading and attempt expansion
       ↓
feature extraction and analyzer routing
       ↓
registered analyzers
       ↓
analysis_results.json and summaries
```

`src/main.py` provides the CLI. `src/pipeline.py` loads attempts, runs
analyzers, reuses compatible prior results, and builds summaries.
`src/router.py` selects analyzers using trajectory features and declarative
rules. Analyzer implementations and ErrorSpec definitions live in
`src/analyzers/`.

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