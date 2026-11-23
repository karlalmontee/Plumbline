# py_calls fixture

Multi-module Python fixture exercising every call resolution method in Step 13:
- `local_scope` (module-level sibling & nested function)
- `import_map` (direct & aliased `from ... import`)
- `module_attr` (aliased & dotted module attribute calls)
- `reexport` (direct & aliased `__init__.py` re-exports)
- `self_method` (`self.method()` & `cls.classmethod()`)
- `inheritance` (direct base, transitive grandparent, `super()`, inherited classmethod)
- `textual` (unresolved untyped calls -> `REFERENCES`, never `CALLS`)
