# ADR-066 — Catalog suggestions from extracted parameters

The legacy MVP induced its schema with a model (`app/graph/induce.py`, `evolve.py`). Here the catalog stays owner-controlled: extraction already names the parameter each proposed rule sets, so unmapped proposals (no candidate yet) are grouped by normalized parameter and returned to owners as suggestions: topic and label (split on " - " or ":"), how many proposals support it, up to three example proposal IDs, the most common explicit scope, and any existing catalog rule with the same topic and label so the owner maps to it instead of creating a duplicate.

Only proposals whose evidence the owner can currently read are counted, and only owners can see suggestions. Nothing is created or mapped automatically; accepting a suggestion uses the existing owner-checked catalog registration. Scanning is bounded (2,000 proposals) and results are limited (≤100).

Not included: model-assisted naming or merging of near-duplicate parameters, and dismissing suggestions.
