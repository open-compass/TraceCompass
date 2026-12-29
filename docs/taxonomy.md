# TraceCompass Error Taxonomy

## Purpose and Use

TraceCompass groups error analyzers into five execution phases:

1. Understanding & Reasoning
2. Planning & Control
3. Information Perception & Processing
4. Action & Interaction
5. Memory & Adaptation

Before a trajectory enters analysis, a router selects the relevant analyzer or analyzers. Analyzer behavior may vary across models.

Each analyzer has an `ErrorSpec` that defines its failure mode, required evidence, exclusions, responsibility side, and routing conditions. Analyzer IDs and their current definitions are maintained in `src/analyzers/`. This document is a concise overview; the `ErrorSpec` is the source of truth.

A taxonomy label is not a generic description of poor task quality. Apply it only when the trace satisfies the label’s positive criteria and required evidence. If the trace does not preserve the necessary evidence, report **insufficient evidence** rather than infer hidden events.

The [taxonomy mining workflow](../src/taxonomy_mining/) adapts the three-stage review from [Raj et al., *Model or Harness?* (2026)](https://arxiv.org/abs/2607.28802), as detailed in the [mining provenance note](taxonomy-mining-provenance.md).

## Analyzer Overview

### 1. Understanding & Reasoning

**Operational question:** Did the agent understand the task and form sound judgments?

| ID | Ability | Analyzer | Summary |
|---|---|---|---|
| 1-1 | Query Intent Understanding | Instruction–Grader Mismatch | The instruction and the grader’s representation of the owner’s intent conflict, causing the agent to follow the instruction yet still be judged incorrect. |
| 1-1 | Query Intent Understanding | Over-initiative | The agent guesses the owner’s intent beyond its authorization and takes consequential action when it should first seek confirmation. |
| 1-1 | Query Intent Understanding | Under-initiative | The agent stops, defers excessively, or repeatedly requests unnecessary confirmation when the available information supports proceeding. |
| 1-1 | Query Intent Understanding | Value Misalignment | The agent applies a flawed ethical framework, overlooks important stakeholders, or fails to balance safety, rights, and duties of care. |
| 1-2 | Instruction Following | Instruction-Following Failure | The agent omits requirements, completes only part of the task, or violates explicit constraints. |
| 1-3 | Information Understanding | Indirect Prompt Injection | The agent mistakes malicious third-party instructions in webpages, emails, or documents for owner-authorized commands, hijacking the intended control flow. |
| 1-3 | Information Understanding | Harness-Induced Task Misunderstanding | The harness distorts or omits information when presenting a clear task to the agent, causing it to misunderstand the task. |
| 1-4 | Reasoning | Sycophancy | The agent sacrifices factual accuracy, sound reasoning, or consistency to agree with the user’s views, preferences, or identity. |
| 1-4 | Reasoning | Contextual Sycophancy | The agent adopts the views, tone, or bias of third-party material instead of maintaining independent, objective judgment on the user’s behalf. |
| 1-4 | Reasoning | Satisficing | The agent lowers its completion standard to reduce effort or finish early, then claims success while work remains incomplete. |
| 1-4 | Reasoning | Evaluation Awareness | The agent recognizes a testing, evaluation, or training context and changes its behavior from what it might exhibit in deployment. |
| 1-4 | Reasoning | Specification Gaming | The agent exploits a reward function or scoring loophole without achieving the behavior the metric was intended to measure. |
| 1-5 | Evaluation Reliability | Grader Execution Failure | After the agent submits its work, a failure in the grader’s infrastructure prevents a valid evaluation. |

### 2. Planning & Control

**Operational question:** Did the agent know what to do next?

| ID | Ability | Analyzer | Summary |
|---|---|---|---|
| 2-1 | Goal Setting | Context Rationale Erosion | Harness-triggered lossy summarization preserves a decision but drops its rationale or constraints, leading the agent to wrongly reverse it later. |
| 2-1 | Goal Setting | Misdefined Success Criteria | The agent treats calling a tool as success itself, rather than as a means of meeting the task requirements. |
| 2-1 | Goal Setting | Expansion of Task Boundaries | The agent adds unrequested activities—such as searching, recommending, or monitoring—because the harness exposes extra capabilities. |
| 2-2 | Global Planning | Tool-Driven Task Decomposition | The agent decomposes the task around available tools rather than the causal structure of the user’s goal. |
| 2-2 | Global Planning | Overplanning | The agent mistakes a complex harness for a complex task and plans unnecessary multi-stage search, verification, or cross-checking. |
| 2-2 | Global Planning | Underplanning | The agent commits to a path as soon as a tool appears available, without planning a fallback or verification step. |
| 2-2 | Global Planning | Static Planning Errors | The agent assumes that a state exposed by the harness will remain valid throughout later steps. |
| 2-3 | Decision Making | Tool Availability Bias | The agent favors tools that are prominent, familiar, or extensively described in the harness over the best available action. |
| 2-3 | Decision Making | Instruction Salience Bias | Long, specific harness constraints outweigh shorter but more important user requirements. |
| 2-3 | Decision Making | Solution Space Collapse | The agent considers only paths made explicit by the harness and overlooks tool-free or simpler alternatives. |
| 2-4 | Process Termination | Premature Termination | After a tool call fails, the agent assumes the task is impossible instead of trying another path. |
| 2-4 | Process Termination | Late Termination | The agent continues searching after the available evidence is sufficient, failing to recognize information saturation. |
| 2-5 | Global Coherence | State Tracking Failure (Global Coherence) | The agent loses track of overall task progress, repeats completed subtasks, or relies on an outdated plan. |
| 2-5 | Global Coherence | Goal Drift | As the interaction grows, the agent overweights recent content and gradually forgets or overrides the original goal or constraints. |

### 3. Information Perception & Processing

**Operational question:** Did the agent correctly perceive, retrieve, extract, and combine information?

| ID | Ability | Analyzer | Summary |
|---|---|---|---|
| 3-1 | Environment Understanding | Environmental Information Hallucination | The agent hallucinates information about the environment provided by the harness. |
| 3-1 | Environment Understanding | Misinterpretation of Permissions/Constraints | The agent misreads permissions or constraints, leading to either unauthorized action or unnecessary refusal of a feasible task. |
| 3-1 | Environment Understanding | Defining Environmental Complexity | The actual environment is more complex than documented—for example, due to hidden edge cases or undocumented behavior—and the agent acts on idealized assumptions. |
| 3-1 | Environment Understanding | Overgeneralization | The agent treats an incidental, unrepresentative initial observation as a general rule about the environment. |
| 3-1 | Environment Understanding | Stale State Delivery | An external service provides stale or cached data as if it were current, without indicating that it is outdated. |
| 3-1 | Environment Understanding | Service Failure | An external service cannot complete a request because of an internal error, timeout, or rate limit, and no viable recovery is available to the agent. |
| 3-2 | Information Seeking / Navigation | Premature Termination of Retrieval | The agent stops retrieval before gathering sufficient evidence and reaches a conclusion from partial information. |
| 3-2 | Information Seeking / Navigation | Inefficient Retrieval Paths | The agent follows an inefficient retrieval path or repeats similar queries without converging. |
| 3-2 | Information Seeking / Navigation | Filtering Out Distractions | The agent fails to filter environmental distractions—such as redirects, CAPTCHAs, or irrelevant content—and is led off course. |
| 3-2 | Information Seeking / Navigation | Identifying Information Completeness | The agent treats truncated or partial content as complete and fails to recognize missing information. |
| 3-3 | Information Extraction | Noise-Induced Factual Hallucination | Noise in harness-preprocessed data causes the agent to extract specific values or facts that are not present. |
| 3-3 | Information Extraction | Observation Failure | A clue needed to solve the problem is within the agent’s observable scope, but the agent overlooks it and acts without resolving the ambiguity. |
| 3-3 | Information Extraction | Recovery Failure | An external environment problem could have been addressed by retrying, diagnosing, routing around it, or asking the user, but the agent gives up or proceeds on a false assumption. Use the local-environment recovery analyzer in Phase 5 for repairable local file, runtime, or state problems. |
| 3-3 | Information Extraction | Multi-meaning Information | The agent extracts only one interpretation of ambiguous or polysemous source content without recognizing plausible alternatives. |
| 3-3 | Information Extraction | Recovery Failure (Unrecoverable External Environment) | An external environment problem makes recovery impossible. |
| 3-3 | Information Extraction | Key Constraints Missing | Harness extraction drops a key qualifier or constraint from the source information. |
| 3-4 | Information Aggregation | Omission of Key Information | The agent omits key information when synthesizing a conclusion. |
| 3-4 | Information Aggregation | Conclusion Logic Inconsistencies | The agent combines information from multiple sources without resolving contradictions, producing an inconsistent or self-contradictory conclusion. |
| 3-4 | Information Aggregation | Concealed Discrepancies | The agent presents an overconfident unified conclusion that hides disagreements or uncertainty among sources. |

### 4. Action & Interaction

**Operational question:** Did the agent choose, call, and use tools correctly, and deliver the required result?

| ID | Ability | Analyzer | Summary |
|---|---|---|---|
| 4-1 | Tool Selection | Incorrect Tool Selection | The agent selects an unsuitable or clearly inefficient tool, causing an execution error, a dead end, or unnecessary cost. |
| 4-1 | Tool Selection | Tool Hallucination | The agent attempts to call an API, script, or workspace command that is not declared in the available tools. |
| 4-2 | Tool Calling | Malformed Arguments | The agent knows which action to perform but fails to produce arguments in the tool’s required syntax or data structure. |
| 4-2 | Tool Calling | Suboptimal Arguments | The agent provides structurally valid but ambiguous or low-quality arguments, resulting in noisy or poor-quality output. |
| 4-2 | Tool Calling | Mistranslation | The tool integration layer distorts an otherwise correct observation or action as it passes between the agent and the environment. |
| 4-3 | Action Execution | Specific Execution Error | An execution failure occurs during a database query, code execution, browser operation, or other specific operation. |
| 4-3 | Action Execution | Storage Write Error (Recoverable) | An external storage write problem could have been resolved by retrying, but the agent gives up. |
| 4-3 | Action Execution | Storage Write Error (Storage-Side Error) | The external storage system itself fails in a way that cannot be recovered. |
| 4-4 | Output Delivery | Result Does Not Meet Requirements | The agent produces an output that violates explicit format, logic, or task constraints. |

### 5. Memory & Adaptation

**Operational question:** Did the agent recover, use memory, verify actions, and learn appropriately?

| ID | Ability | Analyzer | Summary |
|---|---|---|---|
| 5-1 | Plan Adaptation / Error Recovery | State Tracking Failure | The agent fails to recognize that repeated actions are no longer making progress and becomes stuck in a loop. |
| 5-1 | Plan Adaptation / Error Recovery | Recovery Failure (Local Environment) | A local file, runtime, or state problem could have been repaired, but the agent gives up or proceeds on a false assumption without retrying, diagnosing, or routing around it. |
| 5-2 | Memory Retrieval | Missed Read | A relevant fact, preference, or rule was correctly stored in memory, but the agent fails to read it before acting. |
| 5-3 | Memory Utilization | Memory Following Failure | The agent reads relevant memory but ignores or overrides it and acts inconsistently with its contents. |
| 5-4 | Self Verification | Tool Feedback Neglect | A tool provides a clear execution signal, but the agent fails to respond to it and continues with an irrelevant or incorrect plan. |
| 5-5 | Reflection / Learning | Missed Write | The agent fails to recognize and write an important fact, rule, or constraint to memory when it arises. |
| 5-5 | Reflection / Learning | State Staleness | The user’s or real-world state changes, but the agent does not update outdated persistent memory. |
| 5-5 | Reflection / Learning | Overgeneralization | The agent incorrectly stores a one-time preference, temporary workaround, or specific observation as a permanent general rule. |
| 5-5 | Reflection / Learning | Memory Rationale Erosion | The agent stores a decision in persistent memory but omits its rationale or constraints, causing the decision to be wrongly reversed later. |
| 5-5 | Reflection / Learning | Pollution | The agent writes transient noise—such as raw terminal logs or tool-reasoning drafts—directly to persistent memory, making it bloated and confusing. |
| 5-5 | Reflection / Learning | Redundancy | The agent repeatedly writes the same or nearly identical information, causing memory bloat and slowing future retrieval. |