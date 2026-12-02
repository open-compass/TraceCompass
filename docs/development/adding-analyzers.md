# Adding analyzers

Add an analyzer when the proposed failure mode has a distinct, evidence-based
definition and can be distinguished from existing types.

## Spec-driven analyzer

1. Choose a stable `error_id`.
2. Create a module under the appropriate `src/analyzers/phaseN/` directory.
3. Define an `ErrorSpec` with positive evidence, exclusions, required inputs,
   responsibility side, and routing rules.
4. Implement a `SpecAnalyzer` subclass decorated with `@register`.
5. Export the class from that phase's `__init__.py`.
6. Add or update the taxonomy documentation.
7. Verify discovery and test both supported and counterexample traces.

Use nearby analyzers as structural examples. Do not copy a definition without
reviewing its boundaries and required evidence.

## Custom analyzer

Custom analyzers should subclass `BaseAnalyzer` and return `AnalyzerResult`.
Register the class with `@register`.

## Review checklist

- Does the analyzer define observable evidence rather than infer hidden intent?
- Are exclusions and closest alternatives explicit?
- Does it distinguish insufficient evidence from a negative result?
- Does its route rule avoid unnecessary calls without hiding relevant cases?
- Are analyzer failures reported separately from Agent findings?