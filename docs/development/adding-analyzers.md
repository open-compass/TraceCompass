# Adding analyzers

Add an analyzer when the proposed failure mode has a distinct, evidence-based
definition and can be distinguished from existing types.

## Spec-driven analyzer

1. Choose a stable `error_id`.
2. Create a module under the appropriate `src/analyzers/phaseN/` directory.
3. Define an `ErrorSpec` with positive evidence, exclusions, required inputs,
   responsibility side, and routing rules.
4. Assign the spec to the class attribute `spec` of a `SpecAnalyzer` subclass
   and decorate the class with `@register`. Its registered ID is `spec.error_id`.
5. Import the class in that phase's `__init__.py` and include it in `__all__`.
6. Update the [taxonomy](../taxonomy.md).
7. Run `trajectory-analyzer --list-analyzers` to confirm the ID. Test a trace
   with the failure and a similar trace that should yield a negative verdict.

The [underplanning analyzer](../../src/analyzers/phase2/underplanning.py)
shows the spec, its evidence requirements and routing rule, and the registered
subclass in one file.

## Custom analyzer

Subclass `BaseAnalyzer`, implement `async def analyze(self, item)`, and return
an `AnalyzerResult`. Register the class with `@register`. Its ID defaults to
the class name unless the class defines `name`. The
[built-in metric analyzers](../../src/analyzers/builtin.py) show this interface
without a model call. For a plugin outside the `analyzers` package, make the
module importable and pass `--plugin module.name` to the CLI.

## Review checklist

- What observable evidence supports the diagnosis?
- Are exclusions and closest alternatives explicit?
- Does it distinguish insufficient evidence from a negative result?
- Does its route rule avoid unnecessary calls without hiding relevant cases?
- Are execution errors distinguished from findings about the agent?
