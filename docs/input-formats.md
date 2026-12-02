# Input formats

## Core input

The core CLI expects an attempt object containing a `trajectory` field:

```json
{
  "task_id": "example",
  "attempt_id": "1",
  "category": "demo",
  "trajectory": {
    "schema_version": "ACTF_v1.0",
    "steps": []
  }
}
```

A task object containing an `attempts` mapping is also supported. JSON arrays,
JSONL files, and directories of JSON/JSONL records can be used as input.

Use unique, stable `(task_id, attempt_id)` pairs. Resume and result matching
depend on these identifiers.

## ACTF

The web input adapter accepts ACTF_v1.0. The core CLI expects ACTF wrapped in
an attempt object's `trajectory` field; it does not automatically wrap a bare
trajectory.

## ATIF and AgentDiagnose

Convert a source trajectory first:

```bash
trajectory-convert-atif -i input.json -o converted.json
trajectory-convert-agentdiagnose -i input.json -o converted.json
```

The converters produce a bare ACTF trajectory and a `.source.json` sidecar.
To use the result with the core CLI, place the converted trajectory in an
attempt wrapper. Preserve the original file and review converter warnings.

Converters create an analysis projection, not a replay-ready execution.
Some source metadata and media cannot be represented as ordinary ACTF steps.

## Input hygiene

- Keep input directories limited to trajectory data.
- Do not reuse task/attempt IDs across unrelated runs.
- Remove credentials and unnecessary personal information.
- Do not modify original traces while preparing converted or wrapped files.