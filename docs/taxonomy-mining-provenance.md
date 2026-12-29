# Taxonomy mining provenance

TraceCompass adapts the three-stage review in Harsh Raj et al.,
[**Model or Harness? An Interaction-Centric Taxonomy for Localizing Agent Failures**](https://arxiv.org/abs/2607.28802)
(2026). The reference implementation is the authors'
[Harbor fork](https://github.com/harshraj172-scale/harbor/tree/f3f2cdde6a2ba0b08f9e9c19bcb3a3f82882ce87/scripts/taxonomy_judge/paper2_results/scripts/aft)
at `f3f2cdde` on `harsh/taxonomy`
([upstream license](https://github.com/harshraj172-scale/harbor/blob/f3f2cdde6a2ba0b08f9e9c19bcb3a3f82882ce87/LICENSE)).

## What the mining workflow adapts

Both systems reconstruct events before assigning a label and revisit the first
judgment in a separate review step. TraceCompass uses this sequence to test how
well the existing taxonomy covers the events in a trajectory.

| Upstream stage | How TraceCompass uses it |
| --- | --- |
| [Dossier](https://github.com/harshraj172-scale/harbor/blob/f3f2cdde6a2ba0b08f9e9c19bcb3a3f82882ce87/scripts/taxonomy_judge/paper2_results/scripts/aft/prompts_phase1/dossier_prompt.txt) | Reconstruct events from the original trace while withholding the taxonomy. Keep execution feedback separate from later evaluations. |
| [Judgment](https://github.com/harshraj172-scale/harbor/blob/f3f2cdde6a2ba0b08f9e9c19bcb3a3f82882ce87/scripts/taxonomy_judge/paper2_results/scripts/aft/prompts_phase1/judge_prompt.txt) | Compare each candidate event with a snapshot of the definitions. Distinguish covered events, ambiguous boundaries, gaps and insufficient evidence. |
| [Reflection](https://github.com/harshraj172-scale/harbor/blob/f3f2cdde6a2ba0b08f9e9c19bcb3a3f82882ce87/scripts/taxonomy_judge/paper2_results/scripts/aft/prompts_phase1/reflect_prompt.txt) | Recheck the draft against the original evidence and challenge the proposed attribution and exclusions. |

[TraceCompass review](../src/taxonomy_mining/pipeline.py#L280) starts a separate
session for each stage and passes validated artifacts between sessions.
[Validation rules](../src/taxonomy_mining/schemas.py) check evidence references
against the source record. After review, [expansion](../src/taxonomy_mining/pipeline.py#L391)
combines evidence across cases and challenges proposed changes. An optional
[held-out evaluation](../src/taxonomy_mining/pipeline.py#L450) checks proposals
on a separate set of tasks. Proposals require human review before adoption.

## Scope of the source comparison

The comparison covers the nine Python files in
[`src/taxonomy_mining/`](https://github.com/JiaQiSJTU/TraceCompass/tree/db17ad96d9d023cd7cf4f62ead357d523298dc60/src/taxonomy_mining)
at `db17ad9`. It excludes analyzer definitions supplied at runtime, earlier
experiments and input-format converters.

The reference set contains 117 Python files in the pinned Harbor fork under
`scripts/failure_analysis/`, `scripts/run_failure_analysis.py`,
`scripts/taxonomy_judge/synthetics-refactored/` and
`scripts/taxonomy_judge/paper2_results/scripts/`. It excludes the separately
vendored `adamast-upstream/` tree.

We compared the syntax trees of complete function and method bodies, ignoring
docstrings and empty or pass-only bodies. **None of the 107 TraceCompass bodies
exactly matched any of the 661 reference bodies.** This test cannot detect all
partial copies or rewrites. The attribution above acknowledges the shared
review structure.
