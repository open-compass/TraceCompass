# Refactoring plan

This plan consolidates the web interface and reporting workflow while keeping
the existing analysis engine.

## Scope

- Keep the analyzer registry, ErrorSpec definitions, router, and core pipeline.
- Move report code under `webapp/reporting/`.
- Add a workflow for browsing previously saved results without rerunning
  analysis.
- Generate HTML reports offline and use browser printing for PDF export.
- Remove Jev from the main branch.
- Move taxonomy mining out of the release scope until it is separately
  validated.
- Keep the Skill as a thin CLI caller.

## Migration

1. Save the current work in a Git commit or tag.
2. Remove Jev and its scripts and optional dependencies.
3. Move the report modules and update imports.
4. Remove fixed data paths and hard-coded sample selections from reporting.
5. Correct the worker's analyzer invocation and report error handling.
6. Add offline result import and HTML export.
7. Update packaging, README, and Skill documentation.
8. Run the acceptance checklist before declaring features supported.

## Acceptance checklist

- Editable installation succeeds in a clean virtual environment.
- CLI help and analyzer listing work.
- Offline BasicMetricAnalyzer execution works without an API key.
- A small Responses API analysis produces valid result files.
- Analyzer failures and router skips are not counted as Agent errors.
- Existing-result viewing works without an API key.
- HTML report generation does not call a model.
- Exported HTML can be opened independently.
- Browser printing includes the expected report content.
- The Skill can invoke the CLI non-interactively and reports uncertainty.