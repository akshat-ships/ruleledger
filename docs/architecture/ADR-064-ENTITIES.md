# ADR-064 — Owner-managed entities and canonical client names

Client-specific rules were matched by exact client name, so "NW" or "Northwind Infra Pvt Ltd" missed the Northwind memo and silently used the general rule. This ports the legacy MVP's entity names (`app/graph/entities.py`) without its automatic merging: owners manage entities (client, vendor, material, cost centre) and aliases; names are normalized ignoring legal and generic suffixes; similar existing entities (including abbreviations such as "Infra"/"Infrastructure") are returned as suggestions when an entity or alias is added and are never merged automatically, because a wrong merge is worse than a missed one.

A normalized name belongs to one active entity per kind in a workspace. Merges move the duplicate's aliases to the kept entity and record who merged; removed aliases are kept with who removed them; an entity keeps at least one name.

`resolve_client` gives one canonical client name: catalog claims registered with a client scope store the canonical name, and the capability rule lookup resolves the asker's client before choosing the client or general rule. Once a workspace defines client entities, an unrecognised client is an error (`rule_missing` in calculations, so the answer falls through to lookup or not-covered) rather than a silent general-rule answer. Workspaces without client entities keep exact-name behaviour. Migration 0047.

Not included: resolving vendor or material names inside calculator inputs, using entities in extraction scope hints, and model-assisted duplicate confirmation.
