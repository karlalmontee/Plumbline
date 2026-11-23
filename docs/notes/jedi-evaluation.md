# Jedi Evaluation Note (Step 14)

## Goal
Evaluate [Jedi](https://jedi.readthedocs.io/) as an optional alternative Python name/call
resolver under Plumbline's core safety rule (`CLAUDE.md`):

> **Never execute imported repository code.** Parse source as data only; never `import`, `exec`,
> or `eval` repository files.

## Safety Audit Findings
1. **Parso AST layer is pure-Python and safe**, but Jedi's full inference engine
   (`jedi.Script` / `jedi.Project`) uses a compiled-module subsystem (`jedi.inference.compiled`
   and `jedi.inference.compiled.subprocess`) that can spawn a Python subprocess and import
   compiled/installed modules found on `sys.path` to inspect attributes and signatures.
2. **Configuration traps:** Although `jedi.Project(..., load_unsafe_extensions=False, sys_path=[])`
   disables loading `.so`/`.pyd` C extensions and narrows search paths, Jedi still relies on a
   live Python environment (`get_default_environment()`) by default and can import host/venv
   modules if `sys_path` or `environment` is misconfigured.
3. **Provenance gap:** Jedi returns inferred definitions without distinguishing our explicit
   resolution methods (`local_scope`, `import_map`, `module_attr`, `reexport`, `self_method`,
   `inheritance`, `textual`), which Plumbline requires on every `CALLS` edge and in the UI
   verification layer.

## Decision for MVP
- **Keep Plumbline's Tree-sitter + `CallResolver` as the sole production resolver.**
  - Zero code execution risk (pure CST data traversal over bytes).
  - Deterministic, fast, and emits explicit `resolution_method` + `confidence` on every edge.
  - Known gap (measured in `eval/results/resolution.json`): untyped local variable receiver
    tracking (`svc = CheckoutService(); svc.compute_fee(...)`) is not yet resolved as `CALLS`
    (falls back to `REFERENCES` / `textual`). This can be addressed safely in pure static AST
    analysis via intraprocedural assignment tracking without introducing Jedi's subprocess/import
    surface.
- **Revisit criteria:** Only adopt Jedi as an optional backend if wrapped in a verified
  no-subprocess, no-import `Environment` with a regression test proving a malicious module
  containing top-level side effects in a fixture repo is never executed.
