# External benchmarks

Benchmarks we do not own stay where they are. Nothing from them is copied into this repository, its tests, its
prompts or its fixtures.

## PS-07 (Meridian Shared Services accounts payable)

The PS-07 case materials (four source documents and a 160-question evaluation workbook) were provided for the
PS-07 competition and live in the parent project (`../data/raw`, `../eval`). They are used only as a **local**
benchmark, on the machine that already holds them. Decision recorded 2026-12-03 (ADR-082).

1. Record exactly which files a run used, outside this repository:
   ```
   PYTHONPATH=evaluation:backend/src python -m ruleledger_eval provenance ../eval --out ~/ps07-provenance.json
   PYTHONPATH=evaluation:backend/src python -m ruleledger_eval provenance ../data/raw >> ~/ps07-provenance.json
   ```
2. Ingest the four documents into a scratch Ruleledger workspace through the normal upload, extraction and
   review flow (live extraction model needed).
3. Ask the questions through the API as a test user, and score against the workbook with the parent project's
   judge.
4. Keep results and the provenance record outside the repository. A report may quote aggregate numbers only.

Steps 2 and 3 need live models, so **PS-07 has not been run against Ruleledger yet**. It is not automated: an
adapter would have to read the workbook's layout, which belongs to the case, and would sit outside this
repository.
