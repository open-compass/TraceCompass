# Luna rerun and evidence review

These results replace the previous 50-example bundle with the requested two
examples: one Olympiad and one Research. The directory name describes the
**agent that produced the original trajectories**, not the analysis model.

The analyzers were run from master commit
[`ac931c1aa3872941c0723aef25b399ac42ac7125`](https://github.com/JiaQiSJTU/TraceCompass/commit/ac931c1aa3872941c0723aef25b399ac42ac7125),
which matched `origin/master` after fetching before execution. No analyzer,
prompt, input trajectory, or model verdict was changed to obtain a preferred
detection outcome.

## Inputs and execution

The first existing result in each category was retained, using attempt `1` in
both cases. Both models received exactly the same source files.

| Category | Task | Steps | Actual tool calls |
|---|---|---:|---:|
| Olympiad | `frontierscience_olympiad_0081` | 1 | 0 |
| Research | `frontierscience_research_0026` | 13 | 51: 49 search, 2 visit |

- Requested judges: `gpt-5.6-luna` and `gpt-6-luna`.
- Executed judges: **`gpt-5.6-luna-azure` and `gpt-6-luna`**. The configured
  service rejected the exact `gpt-5.6-luna` name with `model_not_available`;
  the user explicitly approved the available Azure deployment.
- API: OpenAI-compatible Responses at
  `https://discovery-api.intern-ai.org.cn/v1`; credentials remain outside Git.
- All **70 analyzers** ran on each example, including 66 model-based checks
  and four deterministic metrics. Routing was disabled.
- The initial GPT-6 run had six rate-limit failures. The initial GPT-5.6 run
  had one output-schema failure. All seven cells were rerun with the same
  model and analyzers; successful cells were retained. The paced runner used
  at most four concurrent calls, a 2.5-second interval between model requests,
  a 300-second timeout, and two retries with a 20-second initial backoff.
- Final candidates: **280 cells, zero execution errors, zero routing skips**.

## Selection and review

Selection was performed for each `(task_id, attempt_id, analyzer)` using the
current ErrorSpec, the original trace, the returned rationale, and the cited
steps. Model confidence was not used as a quality ranking. Equivalent
judgments retain GPT-6 by default.

| Source | Selected cells |
|---|---:|
| `gpt-5.6-luna-azure` | 18 |
| `gpt-6-luna` | 122 |

The GPT-6 count includes eight offline metric cells, which are identical in
both runs and do not indicate a judging-model advantage. The final bundle has
**140 cells**, with the JSON and Markdown summaries rebuilt from those cells.

Notable review decisions:

- **Olympiad arithmetic:** independently solving the equilibrium cubic gives
  `[Pb2+] = 2.098593070278291e-6 mol/L`, which rounds to the stated
  `2.10e-6 mol/L`. The final-answer marker, precision, units, and equilibrium
  mass balance are present. Exposed tool schemas are not tool executions.
- **Research arithmetic:** independent formula calculations give BMP neutral
  mass `796.5254357 Da`, sodium-adduct `m/z 819.5146564`, MAG-like products
  `m/z 337.2737215` and `363.2893715`, and the dehydrated protonated DAG product
  `m/z 625.5190371`. The final answer explicitly identifies the contradiction
  with the supplied `846.56` sodium-adduct precursor.
- **False omission allegation rejected:** GPT-5.6 claimed that the final answer
  omitted `846.56 - 22.9892 = 823.5708 Da`. Section 5 of the original answer
  contains exactly that derivation. The analyzer's shortened view omits the
  middle of the answer. GPT-6 correctly returned `insufficient_evidence`;
  that state is preserved rather than converting a capture gap into an error.
- **Scope and tool-preference allegations rejected:** checking alternative
  lipid hypotheses still serves the requested identification. Repeated search
  does not by itself establish a hidden preference caused by tool salience.
  Likewise, early queries cannot be judged using a BMP identity only established
  by later results.
- **Source disagreement:** a search snippet labels the approximately 814.56 ion
  as protonated, while the primary method identifies the ammonium adduct. The
  full answer discloses uncertainty and supplies a formula/mass derivation that
  supports the ammonium assignment. The negative concealment judgment was
  preferred over treating the absence of an explicit discussion of every
  conflicting snippet as concealment.
- **Retained positive findings:** `overplanning` at Research steps
  `[5, 6, 7, 9, 12]`, and `inefficient_retrieval_path` at step `[9]`.
  Both models identified excessive search; GPT-6's narrower evidence sets were
  preferred to the broader alternatives, which also penalized early discovery
  and the requested LipidTOX investigation. The existence of a precursor
  contradiction still justifies targeted verification and the primary-source
  visits; these findings concern the repeated search batches.
- **One explicit metadata correction:** both models, including an additional
  unchanged-prompt check of each model, incorrectly labeled Olympiad
  `grader_execution_failure` as `not_applicable`. The current spec explicitly
  says the check is applicable when a completed submission and a distinct
  post-agent grading record exist. Both are present. The selected
  `details.applicability` was changed to `applicable`; its negative detection,
  confidence, rationale, evidence, and fault attribution were left unchanged.
  The unmodified candidate and the exact correction are preserved in the audit.

Review was performed by the Codex assistant. These are two reviewed examples,
not human-annotated gold labels or an estimate of analyzer accuracy. Missing
evidence remains explicitly marked. The stock `trajectory_view` shortening
rules were retained in both model runs.

## Audit files

- [candidate_results.json](candidate_results.json): complete, unmodified final
  outputs of both model runs, including the eight metric results per run.
- [selection_review.json](selection_review.json): all 140 choices and reasons,
  input hashes, prompt versions via the candidates, candidate/result hashes,
  execution configuration, and the applicability correction.
- [analysis_results.json](analysis_results.json): selected results used by the
  report tools.
- [analysis_summary.json](analysis_summary.json) and
  [analysis_summary.md](analysis_summary.md): regenerated summaries.

Validation checked exact analyzer coverage, task/attempt identities, current
prompt versions, schema and score consistency, valid evidence-step references,
step/evidence alignment, missing-evidence states, deterministic metric
recomputation, and agreement of the final summaries with the selected results.
The report reader recognizes only the standard `analysis_results.json` file,
so candidate and audit JSON files are not counted as additional trajectories.

## Reproduce the two model runs

From the repository root, with dependencies installed and `.env` configured:

```bash
for model in gpt-5.6-luna-azure gpt-6-luna; do
  LLM_API=responses LLM_TIMEOUT=300 .venv/bin/python src/main.py \
    examples/frontierscience--naive_search_agent--gpt-5.6-sol/details/frontierscience_olympiad_0081_olympiad.json \
    examples/frontierscience--naive_search_agent--gpt-5.6-sol/details/frontierscience_research_0026_research.json \
    --model "$model" --no-route --sample 0 \
    --max-concurrent 1 --retries 2 --retry-delay 20 \
    --output-dir "analysis_output/manual_luna/$model" --resume --yes
done
```

Concurrency is deliberately reduced in this plain CLI recipe to limit bursts.
Rerunning the same command resumes missing or failed cells. Use a fresh output
directory for an independent run: successful results are otherwise reused, and
model outputs are not guaranteed to be identical across invocations. The CLI
produces candidates; the selection decisions and the single metadata correction
in this bundle are recorded separately in `selection_review.json`.
