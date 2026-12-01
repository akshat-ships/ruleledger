# ADR-062 — Answer cards, calculator routing and not-covered routing

Ports the legacy MVP's answer card (`app/answer/card.py`), router and parameter extraction (`app/answer/router.py`, `plugins/ap/calc/params.py`) onto Ruleledger's durable answer jobs and verified composition (ADR-012/013), without weakening them.

Flow per job: if the workspace has an enabled capability, the governed `rerank` model route proposes a calculator and its inputs. Nothing it returns is trusted: the capability must be enabled, the calculator registered, input names declared by that calculator, values plain scalars; the calculator validates them again (ADR-061). A successful calculation becomes a `calculation` card. A missing rule or invalid input falls through to the existing verified lookup (`answered` card). If composition abstains, the job stays `needs_review` and stores only a not-covered card naming the role that owns the topic (deterministic keyword match over the capability's role map, with a declared default) — never rule content (migration 0045). Workspaces without capabilities never make the routing call, so existing behaviour is unchanged apart from the not-covered card.

Cards carry rule text with [n] markers, citations with § label, document title, locator, scope and validity, and `older_sources`: earlier versions of the cited claims that had stopped applying by the as-of date, as known at the job's known_at, labelled "No longer applies from …; replaced by [n]", at most three, each access-checked for the asker. An outdated rule is never cited as current. Calculation cards include decision, working, exception code and next owner. On delivery, calculation manifests re-check the asker's access to every cited version's evidence (the versions were read at a fixed known_at); lookup manifests keep the existing digest re-check.

Staging: the worker role reads `claim_catalog`, `workspace_capabilities` and `capability_bindings` and inserts `capability_calculations`.

Not included: question-time disambiguation (asking the user for a missing input), invoice/ERP context loaders, escalation to a named expert with reply capture (M6), and the UI for cards (M7).
