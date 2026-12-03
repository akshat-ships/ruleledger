# ADR-075 — Review and Capture screens

The governance loop is now usable from the web app: reviewers decide assigned rules and answer questions; process owners stage rules found in sources, take in expert answers and know-how, and watch review deadlines; everyone can capture know-how and follow the questions they escalated.

**Reviewers decide from the evidence, not a summary.** The candidate preview now includes `passages`: the text of each cited canonical block with its citation and document title, read under the governance role after the review snapshot has checked access. Blocks are immutable, so the decision digest stays stable. The page shows the proposed rule, its effective dates and applicability, the passages, the authority recommendation (publish, replace, corroborate, reject, practice tip, owner decision) with its reason and conflicts, and the current rules it overlaps. A decision always needs a written reason and sends the `decision_digest` the reviewer saw; if anything changed (the API answers 404), the page reloads the review and says so instead of retrying.

**Policy is shown, not decided, in the browser.** When the review policy does not allow this reviewer to approve (high-risk topic, owner required), Approve is disabled with the policy's reasons, and Reject stays available. The API still enforces the policy.

**Expert answers are input.** Answering an escalated question tells the expert their answer goes to the process owner and becomes knowledge only after review. Closing a question without an answer asks for its own reason. An owner "taking in" an answer or know-how note sends it into quarantine screening and review like any document.

**Staging.** An owner turns a proposal into a candidate by choosing the rule it sets (mapping hints, or a new catalogue entry), confirming the wording and effective date, and choosing a different person to review it.

**Navigation.** Review appears for reviewers and owners; owner tabs (Found in sources, Answers and know-how, Deadlines) only for owners. Capture appears for everyone. These only choose what is shown; the API checks every call.

**Testing.** Playwright tests at 1440px and 390px drive the flows against the synthetic API: the exact decision body (digest, approve, reason), policy blocking approval, question answers, staging bodies, taking in a submission, deadlines, capture's required answers and body, and the employee view. The synthetic API keeps review state, so Playwright runs one worker and review tests reset it first. The restricted-role staging check now asserts the governance role can read the evidence passages.

Not included yet: Sources and Setup (M7d), corroboration as a separate action (the API has no route for it; a corroborating candidate is rejected with a reason), and opening the original document from a passage.
