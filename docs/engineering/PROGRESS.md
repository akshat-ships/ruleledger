# Progress log

One entry per merged module of the complete product plan (docs/product/COMPLETE_PRODUCT_PLAN.md): what was built, test evidence, open issues.

## 2026-12-01 — Plan and M2 foundation: authority resolution (branch `migrate/authority-resolution`)

- Ported MVP authority resolution and value comparison with their tests (ADR-054). Migration 0037 adds candidate/version `kind` and `typed_value`, source `status`, and `knowledge_conflicts`.
- Reviewer previews include a deterministic recommendation bound into the decision digest; decisions close the conflicts they saw; owners list, flag and decide conflicts under evidence access checks.
- Evidence: 190 tests pass against PostgreSQL 16 with pgvector (2 skipped); dependency-free run passes.
- Open: model-assisted comparison, background scan, corroboration attachment, practice tips as linked claims, HTTP routes for conflicts (all M2).
- Note: local `main` on the founder's laptop was at the bootstrap commit; branches are cut from `origin/main` (82f147f).
