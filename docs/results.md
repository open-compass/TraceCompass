# Understanding results

A finding describes one failure mode in one attempt. In `analysis_results.json`,
locate the row by `task_id` and `attempt_id`, then read
`analysis_result[analyzer_id]`.

## Read a result in this order

1. Check `details.analyzer_error`.
   An analyzer failure provides no valid diagnosis.

2. Check `details.router_skipped`.
   The router skipped this check. The stored reason explains the decision.

3. For a spec-driven analyzer, check `details.applicability`.
   - `applicable` means the evidence permits a judgment.
   - `not_applicable` means the required interaction or mechanism does not occur.
   - `insufficient_evidence` means the record provides too little evidence for a reliable judgment.

4. For an applicable check, read `details.detected`, `details.reason`, and
   the supporting evidence. Metric analyzers such as `BasicMetricAnalyzer`
   return measurements in `details` and use `is_badcase: null`.

## Evidence and attribution

- For a step-level finding, `evidence_steps` lists step IDs and `evidence`
  gives the supporting fact at each corresponding position. Steps without an
  explicit ID use their one-based position. Task-level findings leave
  `evidence_steps` empty and describe their supporting facts in `evidence`.
- `fault_side` identifies the responsible party defined by the analyzer.
- `missing_evidence` lists unavailable information required for judgment.

A step can be a temporal attachment point for a harness or evaluator failure
without making that step a model fault.

Use the observations available at the time to establish what the agent could
know. Post-hoc grades describe the evaluator's judgment. An
`ANALYZER_ONLY_OMISSION` marker identifies content shortened for the analyzer.

## Counts and coverage

The CLI sets `is_badcase` to `true` when an analyzer exhausts its retries.
These execution errors therefore contribute to the CLI summary's
`badcase_count` and `badcase_ratio`. The `errors` list in
`analysis_summary.json` identifies the affected attempts and analyzers.

To compute a detection rate for a failure mode, count positive findings among
applicable verdicts. Report the denominator alongside router skips, execution
errors, insufficient evidence, and inapplicable checks. The CLI summary's
`coverage` field measures the fraction of results with no router-skip marker,
so it includes execution errors.

`details.confidence` records the judging model's own confidence. Calibrated
accuracy and human review require separate evaluation.
