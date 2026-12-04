# Access matrix (ACL-01)

Generated from `tests/test_access_matrix.py`, which checks every cell against PostgreSQL. Do not edit by hand.

R1 is a rule citing the SOP; R2 is a rule citing a client memo. A cell lists what that person sees on that path.

## People

| Persona | Who |
| --- | --- |
| owner | Process owner, reads both sources |
| priya | Reviewer, reads both sources |
| ravi | Employee, reads both sources |
| meena | Employee, reads the SOP only |
| arjun | Employee, reads neither source |
| outsider | Member of another workspace only, reads both sources |
| gone | Deactivated person (still listed as a member, grants intact) |
| unbound | Identity link turned off |
| stranger | Identity from another organization |

## Paths

| Path | What | owner | priya | ravi | meena | arjun | outsider | gone | unbound | stranger |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| lookup | Exact rule lookup "as of" a date (API, web) | R1, R2 | R1, R2 | R1, R2 | R1 | — | — | — | — | — |
| search | Lexical search (API, web, agents) | R1, R2 | R1, R2 | R1, R2 | R1 | — | — | — | — | — |
| vector_search | Semantic search over embeddings | R1, R2 | R1, R2 | R1, R2 | R1 | — | — | — | — | — |
| hybrid_search | Hybrid search used to answer | R1, R2 | R1, R2 | R1, R2 | R1 | — | — | — | — | — |
| answer | Reading one's own answer that cites the rule (web, history) | R1, R2 | R1, R2 | R1, R2 | R1 | — | — | — | — | — |
| teams_reply | Teams answer card sent by the worker | R1, R2 | R1, R2 | R1, R2 | R1 | — | — | — | — | — |
| change_feed | Rule changes feed (web, agents) | R1, R2 | R1, R2 | R1, R2 | R1 | — | — | — | — | — |
| notifications | In-app notifications | R1, R2 | R1, R2 | R1, R2 | R1 | — | — | — | — | — |
| delivery | Email/Teams notification sent by the worker | R1, R2 | R1, R2 | R1, R2 | R1 | — | — | — | — | — |
| agent_api | Agent API (MCP) search_rules, with a real token | R1, R2 | R1, R2 | R1, R2 | R1 | — | — | — | — | — |
| question_history | Someone else's question text (ravi asked it) | — | — | yes | — | — | — | — | — | — |
| my_escalations | An escalated question's status (ravi escalated it) | — | — | yes | — | — | — | — | — | — |
| expert_question | The escalated question, to the expert it was sent to (priya) | — | yes | — | — | — | — | — | — | — |
| review_evidence | Evidence passages of a candidate assigned to priya (cites the memo) | — | yes | — | — | — | — | — | — | — |
| pending_reviews | List of reviews assigned to me | — | yes | — | — | — | — | — | — | — |
| source_inventory | Document inventory | yes | — | — | — | — | — | — | — | — |
| acknowledgements | Who acknowledged a change | yes | — | — | — | — | — | — | — | — |
| review_queue | Review deadlines across reviewers | yes | — | — | — | — | — | — | — | — |
| submissions | Expert answers and know-how waiting for the owner | yes | — | — | — | — | — | — | — | — |
| workspace_setup | Topic owners, members and contacts | yes | — | — | — | — | — | — | — | — |
| audit_export | Governance audit export | yes | — | — | — | — | — | — | — | — |

## When access ends

Starting from ravi (reads both sources), with an answer, a Teams reply, a subscription and a pending notification
already created, each change below is applied and every path is checked again. Disabling a person in Entra
(SCIM) is checked directly on the paths marked —, under both their sign-in and Teams identities; it works by
deactivating the person and turning off their identity links, so the other paths follow from the rows above.

| Change | lookup | search | vector_search | hybrid_search | answer | teams_reply | change_feed | notifications | delivery | agent_api |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Read grant for the memo revoked | R1 | R1 | R1 | R1 | R1 | R1 | R1 | R1 | R1 | R1 |
| Read grant for the memo expired | R1 | R1 | R1 | R1 | R1 | R1 | R1 | R1 | R1 | R1 |
| Workspace membership ended | — | — | — | — | — | — | — | — | — | — |
| Person deactivated | — | — | — | — | — | — | — | — | — | — |
| Identity link turned off | — | — | — | — | — | — | — | — | — | — |
| Person suspended by an administrator (admin suspend-person) | — | — | — | — | — | — | — | — | — | — |
| Disabled in Entra (SCIM) | — | — | — | — | as deactivated | as deactivated | — | — | as deactivated | as deactivated |
