# Understanding results

A finding describes a specific failure mode, not the overall correctness of a task.

## Read a result in this order

1. Check `details.analyzer_error`.
   An analyzer failure provides no valid diagnosis.

2. Check `details.router_skipped`.
   A skipped check was not executed and must not be treated as a negative verdict.

3. Check `details.applicability`.
   - `applicable`: the available evidence permits a judgment.
   - `not_applicable`: the required interaction or mechanism does not occur.
   - `insufficient_evidence`: the record does not support a reliable judgment.

4. Read `details.detected`, `details.reason`, and the supporting evidence.

## Evidence and attribution

- `evidence_steps` references original trajectory step IDs.
- `evidence` describes the facts supporting the diagnosis.
- `fault_side` identifies responsibility.
- `missing_evidence` lists unavailable information required for judgment.

A step can be a temporal attachment point for a harness or evaluator failure
without making that step a model fault.

Posthoc grading data does not prove what the agent knew during execution.
Reader-generated omission markers are not evidence of runtime truncation.

## Reporting rules

Reports must distinguish positive findings, negative findings, insufficient
evidence, not-applicable checks, skipped checks, and execution failures.

Analyzer failures must be excluded from agent-error counts.
Reports should display analysis coverage alongside any finding rate.

Model-reported confidence is not a calibrated accuracy estimate.
A high-confidence finding does not imply that a human has reviewed it.

## Legacy results

Some older pipeline results set `is_badcase=true` when an analyzer fails.
Always check `details.analyzer_error` before interpreting `is_badcase`.

Historical summary files may include those failures in their badcase counts.
When importing legacy results, derive report statistics from individual results
using the rules above rather than trusting the old aggregate counts.