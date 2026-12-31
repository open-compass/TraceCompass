# Embodied RUA Analyzers (`embodied_analyzers`)

An optional TraceCompass plugin for diagnosing **embodied Robot Use Agent (RUA)** execution trajectories across both:

- **Direct-Action mode** (e.g., PEAR / TurboRUA / Demo2Traj JSON delta pose + gripper commands for single-arm and dual-arm robots, plus compact RL rollout logs)
- **Code-as-Policy mode** (e.g., RoboDojo / LIBERO-style Python/Bash robotics agent trajectories)

This plugin is completely opt-in via `--plugin embodied_analyzers` and does not modify or affect any of TraceCompass's 70 built-in analyzers.

## Install

First install the TraceCompass host package (with `anthropic` as documented in the root README) in a Python 3.12+ environment, then install this optional plugin:

```bash
python -m pip install -e . anthropic
python -m pip install -e plugins/embodied_analyzers
```

Verify registration (`70` built-in + `14` embodied = `84` analyzers):

```bash
trajectory-analyzer --plugin embodied_analyzers --list-analyzers | grep embodied_
```

## Security: Trusted Media Roots

The two VLM analyzers (`embodied_visual_grounding_error` and `embodied_scene_completion_hallucination`) read local PNG/JPEG/WEBP/GIF files referenced by converted trajectories. Every candidate path is canonically resolved, checked for regular-file image magic bytes, and enforced to stay within an allowed root directory (symlinks and path traversals escaping the root are rejected).

When analyzing untrusted trajectories, set an operator-controlled allowlist before running:

```bash
export TRACECOMPASS_TRUSTED_MEDIA_ROOT="/path/to/allowed/media_dir"
```

## Long-Trajectory Hierarchical Compaction

Long Code-as-Policy trajectories (100–700+ turns) can exceed standard LLM context windows if serialized verbatim. Whenever the serialized trajectory view exceeds `TRACECOMPASS_EMBODIED_MAX_LLM_CHARS` (default: `120000` characters, ~30k tokens; minimum supported budget: `4000` characters—smaller values raise `ValueError`), Layer 2 LLM analyzers automatically apply 3-tier hierarchical compaction:

1. **Macro timeline (`segment_summaries`)**: partitions 100% of turns while preserving genuine harness compaction cliffs (when space permits; under extreme tight budgets, summaries may be omitted and `compaction.macro_coverage_omitted` is set to `true`).
2. **Prioritized detail steps (`steps`)**: prioritizes head/tail anchors, harness compaction and truncation cliffs, deterministic anomaly steps, code-edit (`Write`/`Edit`) and error turns, plus stratified representative control turns across segments.
3. **Hard character budget**: scales per-step field budgets and bounds wide serialized containers so dispatched LLM inputs never exceed `TRACECOMPASS_EMBODIED_MAX_LLM_CHARS`, while restricting valid `evidence_steps` strictly to retained detail steps (rejecting omitted or ambiguous step IDs).

```bash
export TRACECOMPASS_EMBODIED_MAX_LLM_CHARS=120000
```

## Analyzers (14 total)

All analyzers output TraceCompass-compatible `AnalyzerResult` records with `severity` (`none` | `minor_recovered` | `major_inefficiency` | `critical_failure`) and `recovered` (`true` | `false` | `null`), under phase `6 Embodied Control & Grounding`.

### Layer 1: Deterministic Pre-Filters (7 analyzers, zero LLM cost)

| ID | Fault Side | Modes | What It Detects |
| --- | --- | --- | --- |
| `embodied_cot_action_mismatch` | `model` | Dual | Numerical/sign contradictions between final CoT commitment and emitted action JSON, or explicit self-admitted slips |
| `embodied_contact_stall_loop` | `model` | Dual | Repeated failed grasp-lift cycles, repeated elevated Z collision stalls, no-progress streaks, or repeated execution error streaks |
| `embodied_kinematic_divergence` | `environment` | Direct-Action | Significant divergence between commanded delta pose and observed next-step displacement (XY/lift blockage, uncommanded drift, repeated elevated Z collisions) |
| `embodied_action_protocol_or_budget_failure` | `model` | Dual | Action JSON parse/schema errors (nested parts, empty/unknown/boolean fields, concatenated JSON), token-cap truncation, and absolute-vs-delta confusion |
| `embodied_execution_budget_or_finalization_failure` | `model` | Dual | Affirmative completion claim without required termination call (`*.py end` / `.end()` / `finalize()`), zero-control analysis paralysis, or simulator step-cap exhaustion |
| `embodied_harness_context_collapse` | `harness` | Dual | Prompt-too-long overflow, repeated harness autocompact cliffs (≥30% drop from ≥80k tokens), or context-window exhaustion |
| `embodied_cot_reasoning_degeneracy` | `model` | Dual | Verbatim n-gram repetition loops, severe oscillating self-reversal thrashing, or extreme single-turn CoT bloat |

### Layer 2: LLM Semantic Analyzers (5 analyzers)

| ID | Fault Side | Modes | What It Detects |
| --- | --- | --- | --- |
| `embodied_coordinate_frame_error` | `model` | Dual | Camera-to-base frame/sign inversions (including post-yaw rotation) or physical unit mismatches (`cm`/`m`, `deg`/`rad`) |
| `embodied_grasp_strategy_stagnation` | `model` | Dual | Repeating essentially the same failed manipulation approach ≥3 times without strategy-level adaptation |
| `embodied_physical_precondition_error` | `model` | Dual | Violated physical preconditions or destructive subgoal ordering (translating without clearance, placing before opening, missing reset) |
| `embodied_code_control_defect` | `model` | Code-as-Policy | Blind open-loop motions without verification, defective perception/mask/IK handling, or excessive probing burning budget |
| `embodied_affordance_mechanism_error` | `model` | Dual | Wrong object affordance or mechanical interaction (e.g., pressing a stove burner coil instead of rotating the knob) |

### Layer 3: On-Demand Keyframe VLM Analyzers (2 analyzers)

Only loads local camera frames for up to 5 high-signal steps (first frame, final frame, and deterministic suspect steps) via `LLMClient.achat_json_with_images`:

| ID | Fault Side | Modes | What It Detects |
| --- | --- | --- | --- |
| `embodied_visual_grounding_error` | `model` | Dual | Contradictions between CoT visual-spatial claims (object identity, pixel region, gripper alignment) and real camera frames |
| `embodied_scene_completion_hallucination` | `model` | Dual | Hallucinated grasp outcomes, scene states, or task completion claims contradicted by real camera frames |

## Usage

Convert supported embodied logs into TraceCompass `ACTF` attempts (preserving resolved local image paths and execution telemetry):

```bash
trajectory-convert-embodied -i path/to/trace.jsonl -o attempts/ --media-root path/to/media_root
```

Run the embodied analyzers into a report-compatible `<benchmark>--<harness>--<model>` directory:

```bash
trajectory-analyzer attempts/ \
  --plugin embodied_analyzers \
  --analyzer embodied_cot_action_mismatch embodied_contact_stall_loop \
             embodied_kinematic_divergence embodied_action_protocol_or_budget_failure \
             embodied_execution_budget_or_finalization_failure embodied_harness_context_collapse \
             embodied_cot_reasoning_degeneracy embodied_coordinate_frame_error \
             embodied_grasp_strategy_stagnation embodied_physical_precondition_error \
             embodied_code_control_defect embodied_affordance_mechanism_error \
             embodied_visual_grounding_error embodied_scene_completion_hallucination \
  --sample 0 --max-concurrent 6 --retries 2 \
  --output-dir analysis_output/libero--direct_action--my_model --yes
```

Export a Chinese HTML report from the results root:

```bash
trajectory-report-cn -d analysis_output -o analysis_output/report_cn.html --no-llm --no-pdf
```

## Tests

```bash
python -m pip install pytest
pytest plugins/embodied_analyzers/tests/
```
