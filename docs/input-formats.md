# Input formats

`trajectory-analyzer` reads [AgentCompass](https://github.com/open-compass/AgentCompass)
`ACTF` steps from the `trajectory` field of each attempt. For `ATIF`,
`AgentDiagnose` and `messages`, convert the source file to `ACTF` first.

| Source format | What to look for | Next step |
| --- | --- | --- |
| [`ACTF`](#actf) | `trajectory.steps` or `attempts.<id>.trajectory.steps` | Analyze the record directly. If `steps` is at the top level, [wrap the trajectory](#wrap-a-standalone-trajectory). |
| [`ATIF`](#atif) | `schema_version` from `ATIF-v1.0` through `ATIF-v1.8`, an `agent` object, and `steps` | Convert with `trajectory-convert-atif`, then wrap the result. |
| [`AgentDiagnose`](#agentdiagnose) | An `objective` string and an `actions` array | Convert with `trajectory-convert-agentdiagnose`, then wrap the result. |
| [`messages`](#messages) | A `messages` array containing an `assistant` reply | Convert with `trajectory-convert-messages`, then wrap the result. |

## `ACTF`

A single attempt can go straight to the CLI. Save this example as `attempt.json`
and [check the step count](#check-the-step-count).

```json
{
  "task_id": "example",
  "attempt_id": "1",
  "trajectory": {
    "schema_version": "ACTF_v1.0",
    "steps": [
      {
        "step_id": 1,
        "user_content": "What is 2 + 3?",
        "assistant_content": {"content": "5", "tool_calls": []},
        "observation": []
      }
    ]
  }
}
```

For multiple attempts at the same task, put `task_id` on the task and use an
`attempts` object keyed by attempt ID. Each value contains its own `trajectory`.
See the [task record example](../examples/frontierscience--naive_search_agent--gpt-5.6-sol/details/frontierscience_olympiad_0000_olympiad.json). If your
[AgentCompass export](https://github.com/open-compass/AgentCompass/blob/main/docs/en/user_guide/other_features/results/task_results.mdx#trajectory-shape)
stores attempts in separate files, use the records that contain the steps.
The CLI does not follow file references in a task index.

## `ATIF`

TraceCompass converts [Harbor](https://github.com/harbor-framework/harbor)
trajectories that follow the [ATIF specification](https://github.com/harbor-framework/atif/blob/main/spec/v1.8/SPEC.md)
from `ATIF-v1.0` through `ATIF-v1.8`. Provide one trajectory object per file.
The converter does not support `ATIF-v2.0`.

```bash
trajectory-convert-atif -i trajectory.json -o converted.json
```

Step IDs and observations stay on their original steps. Media remains a text
reference. The converter does not load linked subagent trajectories.
Next, [wrap `converted.json`](#wrap-a-standalone-trajectory).

## `AgentDiagnose`

Use a [normalized JSON record](https://github.com/oootttyyy/AgentDiagnose/tree/main/examples/sample_trajectories)
from [AgentDiagnose](https://github.com/oootttyyy/AgentDiagnose). The converter
reads the task from `objective` and creates one step per entry in `actions`.

```bash
trajectory-convert-agentdiagnose -i trajectory_0000.json -o converted.json
```

Each observation describes the state **before** its action. The converter uses
the next consecutive action's observation as feedback for the current step.
If that observation is missing, the feedback stays empty.
Next, [wrap `converted.json`](#wrap-a-standalone-trajectory).

## `messages`

The [messages converter](../src/converter/messages.py) accepts OpenAI-style
conversations. Save this example as `conversation.json`. Each record needs a
`messages` array with at least one assistant reply containing text, a tool call
or recorded reasoning.

```json
{
  "messages": [
    {"role": "user", "content": "What is 2 + 3?"},
    {"role": "assistant", "content": "5"}
  ]
}
```

```bash
trajectory-convert-messages -i conversation.json -o converted.json
```

Each assistant reply starts a step. The converter carries preceding `system`,
`developer` and `user` messages into that step and matches each `tool` result
to its call by `tool_call_id`. Unmatched tool results fail conversion. A call
without a recorded result produces a warning. Trailing context without a reply
adds a `context_only` step.

Next, [wrap the result](#wrap-a-standalone-trajectory). For a file with one
conversation per line, follow the [JSONL example](#messages-in-jsonl).

## Wrap a standalone trajectory

For one JSON record, each converter writes a standalone `ACTF_v1.0` object
to `converted.json`. It also writes `converted.source.json` with the original input and conversion
warnings. Review the warnings and keep the source file private. Keep the
original trace for replay because conversion can omit metadata and media.

Save the following as `wrap.py`. If you already have standalone `ACTF`, change
the input path to your file. Give each attempt a stable, unique
`(task_id, attempt_id)` pair so that resume can match saved results. Replace
the example IDs with the original identifiers when available. Carry over
any task context required by your analyzers, such as a reference answer.

```python
import json
from pathlib import Path

trajectory = json.loads(Path("converted.json").read_text(encoding="utf-8"))
attempt = {"task_id": "example", "attempt_id": "1", "trajectory": trajectory}
with Path("attempt.json").open("x", encoding="utf-8") as output:
    json.dump(attempt, output, indent=2)
```

Run `python wrap.py` in the directory containing `converted.json`. The script
creates `attempt.json` and refuses to overwrite an existing file.

## Check the step count

Run this check without calling a model. In `check/analysis_results.json`, verify
that `analysis_result.BasicMetricAnalyzer.details.total_steps` matches your
source. The single-attempt example above has one step.

```bash
trajectory-analyzer attempt.json --analyzer BasicMetricAnalyzer --no-route --sample 0 --output-dir check --yes
```

If the CLI reports `No module named 'anthropic'`, run `python -m pip install anthropic`
in the same environment. The CLI imports this package even for the offline check.

Before [running model-based analysis](quickstart.md#analyze-a-trace), remove
credentials and sensitive personal information from the records.

## Batch input

- **Analysis** accepts one or more files or directories. Use a `JSON` object,
  a `JSON` array of records, or one record per nonempty line in a `JSONL` file.
  Directory scans are recursive. Keep only wrapped records in the input directory.
  The CLI skips `*.source.json` and files beginning with `_error_`.
- **Conversion** accepts one source object per `.json` file. The `messages`
  converter also reads `.jsonl` files. Pass a directory
  to `-i` and a separate output directory to `-o`. Add `--recursive` to include
  subdirectories. Wrap each converted trajectory before batch analysis.

### `messages` in JSONL

Use matching input and output extensions. Each nonblank line of
`conversations.jsonl` must be a complete object like the example above.

```bash
trajectory-convert-messages -i conversations.jsonl -o converted.jsonl
```

The output has one standalone trajectory per nonblank input line in the same
order. `converted.jsonl.source.json` stores the original records, line numbers
and warnings. One invalid record fails the file without publishing a partial
conversion.

For a quick offline check, save the following as `wrap_batch.py` and run
`python wrap_batch.py`. This example treats each line as a separate task.
For real batches, preserve your original task and attempt IDs.

```python
import json

with open("converted.jsonl", encoding="utf-8") as rows, open(
    "attempts.jsonl", "x", encoding="utf-8"
) as output:
    for index, row in enumerate(rows, start=1):
        record = {
            "task_id": f"example-{index}",
            "attempt_id": "1",
            "trajectory": json.loads(row),
        }
        print(json.dumps(record), file=output)
```

Run the [step-count check](#check-the-step-count) with `attempts.jsonl` in
place of `attempt.json`.
