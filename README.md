# Ruleledger

Working codename (not a cleared commercial brand). Enterprise operational knowledge infrastructure: maintain authoritative, time-aware rules across departments and deliver verified answers in existing workflows.

## Status

Pre-commercial engineering bootstrap. The legacy enterprise-knowledge-engine MVP remains separate; its validated components will be ported incrementally, with compatibility tests. This repository does not yet contain a deployable enterprise product. No customer data or production credentials are permitted.

## Layout

| Directory | Purpose |
|---|---|
| `backend/` | Generic temporal domain, application services, adapters and API |
| `frontend/` | Enterprise user and administration experiences |
| `integrations/` | Provider adapters and embedded assistants |
| `infrastructure/` | Deployment templates and operations configuration |
| `tests/` | Automated tests and acceptance fixtures |
| `evaluation/` | Independent quality and performance evaluation |
| `docs/` | Product, architecture, engineering and operations decisions |

## Getting started

Use Python 3.12. From the repository root, run `PYTHONPATH=backend/src python3.12 -m unittest discover -s tests -v`. No database, model API or cloud resource is needed. The first backend package defines immutable dual-clock intervals and published-claim/evidence contracts. It is not an API or authorization system; the service and persistence adapters remain future milestones.

Read [product charter](docs/product/CHARTER.md), [migration assessment](docs/architecture/MIGRATION_ASSESSMENT.md), [engineering workflow](docs/engineering/WORKFLOW.md), and [deployment plan](docs/operations/DEPLOYMENT.md) before making changes.

The prior enterprise planning documents are copied into the corresponding `docs/` categories as reference snapshots. Where they describe unresolved collaborator permission, the founder has since confirmed permission; other licensing, customer data rights and legal/entity assumptions remain subject to review. The charter and migration assessment describe the current bootstrap status.
