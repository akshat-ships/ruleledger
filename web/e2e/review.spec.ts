import { expect, test, type Page } from "@playwright/test";

import { pick } from "./people";

const MOCK = "http://127.0.0.1:4010";

async function calls(page: Page): Promise<{ method: string; path: string; body: Record<string, unknown> | null }[]> {
  return (await page.request.get(`${MOCK}/__calls`)).json();
}

test.describe.configure({ mode: "serial" }); // shared mock state
test.beforeAll(async ({ request }) => { await request.get(`${MOCK}/__reset`); });

test("a reviewer reads the evidence and approves with the reviewed digest", async ({ page }) => {
  await page.goto("/review");
  const review = page.getByRole("article", { name: "Candidate review" });
  await expect(review).toContainText("Price tolerance is 2% of line value.");
  await expect(review).toContainText("From 1 May 2026 the price tolerance is 2% of line value.");  // the passage itself
  await expect(review).toContainText("Replace the current rule");
  await expect(review).toContainText("Price tolerance is 1% of line value.");
  // Why this change has the approvals it has (ADR-120): an owner said only the wording changes.
  const routing = review.getByLabel("How this change is approved");
  await expect(routing).toContainText("A wording-only fix. The \"Meaning changes\" chain doesn't apply to these, so your review is the only approval.");
  await expect(routing).toContainText("Asha Mehta said only the wording changes.");
  const approve = review.getByRole("button", { name: "Approve" });
  await expect(approve).toBeDisabled();  // a reason is required
  await review.getByLabel(/Why/).fill("Memo from the AP Controller confirms it.");
  await approve.click();
  await expect(page.getByRole("article", { name: "Candidate review" })).toContainText("call-back");  // moved on to the next one
  const decision = (await calls(page)).find((c) => c.path.endsWith("/cand-1/decision"));
  expect(decision?.body).toEqual({ decision_digest: "a".repeat(64), approve: true, rationale: "Memo from the AP Controller confirms it." });
});

test("policy blocks approval but allows rejection; an expert answers a question", async ({ page }) => {
  await page.goto("/review");
  const review = page.getByRole("article", { name: "Candidate review" });
  await expect(review.getByRole("alert").filter({ hasText: "You can't approve this" })).toBeVisible();
  await expect(review.getByLabel("Approval chain")).toContainText("Team lead");
  await expect(review.getByRole("alert").filter({ hasText: "approval chain has not finished" })).toBeVisible();
  await review.getByLabel(/Why/).fill("Needs the topic owner.");
  await expect(review.getByRole("button", { name: "Approve" })).toBeDisabled();
  await review.getByRole("button", { name: "Reject" }).click();
  await expect(page.getByRole("article", { name: "Candidate review" })).toContainText("Friday run");  // next rule
  await expect(page.getByRole("article", { name: "Candidate review" })).toContainText("Read from a scan · 93% sure");  // OCR'd evidence says so
  await page.getByRole("list", { name: "Assigned to you" }).getByRole("button", { name: "Question 1" }).click();
  const question = page.getByRole("article", { name: "Question review" });
  await expect(question).toContainText("Does the 2% tolerance apply to Contoso?");
  await question.getByLabel(/Your answer/).fill("Yes, there is no client exception.");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/questions/q-1/reply")), question.getByRole("button", { name: "Send answer" }).click()]);
  const reply = (await calls(page)).find((c) => c.path.endsWith("/questions/q-1/reply"));
  expect(reply?.body).toEqual({ reply: "Yes, there is no client exception." });
});

test("a restated rule is confirmed against the current one; a document is checked before release", async ({ page }) => {
  await page.goto("/review");
  const review = page.getByRole("article", { name: "Candidate review" });
  await expect(review).toContainText("Same as a current rule: keep that one");
  await expect(review.getByRole("button", { name: "Publish as a separate rule" })).toBeVisible();
  await review.getByLabel(/Why/).fill("The FAQ says the same as the SOP.");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/cand-3/corroboration")),
    review.getByRole("button", { name: "Confirm it matches" }).click()]);
  const corroborated = (await calls(page)).find((c) => c.path.endsWith("/cand-3/corroboration"));
  expect(corroborated?.body).toEqual({ decision_digest: "c".repeat(64), version_id: "v5", rationale: "The FAQ says the same as the SOP." });

  const doc = page.getByRole("article", { name: "Document review" });
  await expect(doc).toContainText("Contoso rate card.pdf");
  await doc.getByLabel(/Why/).fill("Signed rate card from Contoso procurement.");
  const approve = doc.getByRole("button", { name: "Approve for release" });
  await expect(approve).toBeDisabled();  // the original must be inspected first
  const [file] = await Promise.all([page.waitForEvent("download"), doc.getByRole("button", { name: "Download the original" }).click()]);
  expect(file.suggestedFilename()).toBe("review-original.pdf");
  const bytes = await (await file.createReadStream()).toArray();
  expect(Buffer.concat(bytes).subarray(0, 5).toString()).toBe("%PDF-");  // bytes survive the proxy unchanged
  await doc.getByLabel("I inspected the original in the approved environment").check();
  await approve.click();
  await expect(page.getByText("Nothing waiting for you")).toBeVisible();
  const decision = (await calls(page)).find((c) => c.path.endsWith("/rc-9/decision"));
  expect(decision?.body).toEqual({ approved: true, rationale: "Signed rate card from Contoso procurement.", reviewed_original: true });
});

test("an owner stages a proposal for someone else's review and takes in an expert answer", async ({ page }) => {
  await page.goto("/review");
  await page.getByRole("tab", { name: "Found in sources" }).click();
  await expect(page.getByText("Payments are released in the Friday run.")).toBeVisible();
  await page.getByRole("listitem").filter({ hasText: "Friday run" }).getByRole("button", { name: "Make it a rule" }).click();
  await page.getByLabel("Which rule does this set?").selectOption("claim-pay");
  await expect(page.getByLabel("Effective from")).toHaveValue("2026-06-01");
  await pick(page, "Reviewer (someone else)", "priya");
  await page.getByLabel(/Note for the reviewer/).fill("From the June SOP update.");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/proposals/prop-1/candidate")),
    page.getByRole("button", { name: "Send for review" }).click()]);
  const staged = (await calls(page)).find((c) => c.path.endsWith("/proposals/prop-1/candidate"));
  expect(staged?.body).toMatchObject({ claim_id: "claim-pay", confirmed_statement: "Payments run on Fridays.", reviewer_id: "priya",
    valid_from_date: "2026-06-01" });

  await page.getByRole("tab", { name: "Answers and know-how" }).click();
  const expert = page.getByRole("listitem").filter({ hasText: "Yes, there is no client exception." });
  await expect(expert).toBeVisible();
  const forwarded = page.getByRole("listitem").filter({ hasText: "From Teams" });
  await expect(forwarded).toContainText("Their note: Price tolerance for Northwind");  // "Send to Ruleledger" from Teams
  const meeting = page.getByRole("listitem").filter({ hasText: "Meeting transcript" });
  await expect(meeting).toContainText("Meeting: Northwind weekly");
  await expect(meeting).toContainText("Rohan Mehta: For Northwind the price tolerance is 3% from Monday.");
  await expert.getByLabel(/Why/).fill("Worth reviewing into the rules.");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/submissions/sub-1/decision")),
    expert.getByRole("button", { name: "Take it in" }).click()]);
  const taken = (await calls(page)).find((c) => c.path.endsWith("/submissions/sub-1/decision"));
  expect(taken?.body).toEqual({ accept: true, rationale: "Worth reviewing into the rules." });

  await page.getByRole("tab", { name: "Deadlines" }).click();
  await expect(page.getByText("Overdue")).toBeVisible();
  await expect(page.getByText("cannot approve: needs the topic owner")).toBeVisible();
});

test("what you sent: each item and each change followed to where it is", async ({ page }) => {
  await page.goto("/capture");
  await page.getByRole("tab", { name: "What you sent" }).click();
  const sent = page.getByRole("list", { name: "What you sent in" });
  const message = sent.getByRole("listitem").filter({ hasText: "Northwind: tolerance 3% from Monday" }).first();
  await expect(message).toContainText("Read. 1 possible rule is waiting for the process owner.");
  const changes = message.getByRole("list", { name: /Changes from/ });
  await expect(changes.getByRole("listitem").filter({ hasText: "is 3%" })).toContainText("Published on");
  await expect(changes.getByRole("listitem").filter({ hasText: "is 9%" })).toContainText("Not approved on 17 Dec 2026: The memo says 3%, not 9%.");
  // A change built from a source this person can't open: its stage, never its wording.
  await expect(changes.getByRole("listitem").filter({ hasText: "You can't open its source" })).toContainText("With Ravi Kumar for the final review.");
  const backs = changes.getByRole("listitem").filter({ hasText: "need a PO" });
  await expect(backs).toContainText("Backs a rule");
  await expect(backs).toContainText("It states a rule already in force, so it was added to that rule as evidence on 17 Dec 2026.");
  await expect(sent.getByRole("listitem").filter({ hasText: "see you Monday" })).toContainText("Read. No rule or rule change was found in it.");
  await expect(sent.getByRole("listitem").filter({ hasText: "thanks all" })).toContainText("Not taken in by Asha Mehta on 15 Dec 2026: Not a rule");
  await expect(sent.getByRole("listitem").filter({ hasText: "Northwind weekly" })).toContainText("Meeting transcript");
  await expect(sent.getByRole("listitem").filter({ hasText: "Northwind weekly" })).toContainText("Waiting for the process owner to take it in.");
  await expect(page.getByRole("list", { name: "Changes you put forward" })).toContainText("In approval at Team lead: waiting on Priya Raman, due 18 Dec 2026.");
});

test("news on what you sent: badge on Capture, the email link opens the list, marks stay for the visit and the badge clears", async ({ page }, info) => {
  const phone = info.project.name === "mobile";
  await page.request.get(`${MOCK}/__unseen?n=2`);
  await page.goto("/changes");
  if (phone) {
    await page.getByRole("button", { name: "Open menu, 2 updates on what you sent" }).click();
    await expect(page.getByRole("link", { name: "Capture, 2 updates on what you sent" })).toBeVisible();
  } else {
    await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Capture, 2 updates on what you sent" })).toBeVisible();
  }
  await page.goto("/capture?tab=sent");  // where an update's "Open in Ruleledger" goes
  const sent = page.getByRole("list", { name: "What you sent in" });
  await expect(page.getByText("2 have been updated since you last looked.")).toBeVisible();
  await expect(sent.getByRole("listitem").filter({ hasText: "thanks all" })).toContainText("Updated");
  const changes = sent.getByRole("listitem").filter({ hasText: "Northwind: tolerance 3% from Monday" }).first().getByRole("list", { name: /Changes from/ });
  await expect(changes.getByRole("listitem").filter({ hasText: "is 9%" })).toContainText("Updated");
  await expect(changes.getByRole("listitem").filter({ hasText: "is 3%" })).not.toContainText("Updated");
  await expect.poll(async () => (await calls(page)).some((c) => c.method === "POST" && c.path.endsWith("/my-proposals/seen"))).toBe(true);
  await expect(page.getByRole("button", { name: phone ? "Open menu" : /./, exact: phone }).first()).toBeVisible();
  if (!phone) await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Capture", exact: true })).toBeVisible();  // badge cleared
  await page.reload();
  await expect(page.getByRole("list", { name: "What you sent in" }).getByRole("listitem").filter({ hasText: "thanks all" })).not.toContainText("Updated");
});

test("capture: required answers, sent to the owner, and my escalated questions", async ({ page }) => {
  await page.goto("/capture");
  const send = page.getByRole("button", { name: "Send to the process owner" });
  await page.getByLabel(/Who or what is this about/).fill("Northwind Infrastructure");
  await page.getByLabel(/What do they do/).fill("Sends revised invoices without marking them revised.");
  await expect(send).toBeDisabled();
  await page.getByLabel(/What should someone do/).fill("Compare the invoice number with last month.");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/capture/know-how")), send.click()]);
  await expect(page.getByText("Your note is waiting for the process owner.")).toBeVisible();
  const sent = (await calls(page)).find((c) => c.path.endsWith("/capture/know-how"));
  expect(sent?.body).toEqual({ answers: { subject: "Northwind Infrastructure", habit: "Sends revised invoices without marking them revised.",
    what_to_do: "Compare the invoice number with last month." } });
  await expect(page.getByRole("complementary", { name: "Your questions" })).toContainText("Answered; waiting for the process owner");
});

test("team members see neither Review nor owner tabs", async ({ page }) => {
  await page.request.get(`${MOCK}/__role?role=employee`);
  try {
    await page.goto("/capture");
    await expect(page.getByRole("heading", { name: "Capture", level: 1 })).toBeVisible();
    const width = page.viewportSize()?.width ?? 0;
    if (width >= 768) {
      await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Capture" })).toBeVisible();
      await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Review" })).toHaveCount(0);
    }
    await page.goto("/review");
    await expect(page.getByText("Reviews are for reviewers and process owners")).toBeVisible();
  } finally {
    await page.request.get(`${MOCK}/__role?role=owner`);
  }
});

test("a date with two readings must be checked before it is sent for review", async ({ page }) => {
  await page.goto("/review");
  await page.getByRole("tab", { name: "Found in sources" }).click();
  const card = page.getByRole("listitem").filter({ hasText: "3% tak chalega" });
  await expect(card.getByText(/date needed|\(check\)/)).toBeVisible();
  const also = card.getByLabel("Also said elsewhere");
  await expect(also.getByText("Also said 2 more times")).toBeVisible();
  await expect(also.getByText("1 says something different")).toBeVisible();
  await expect(also.getByRole("listitem").first()).toContainText("stays 2%");  // the contradiction is listed first
  await card.getByRole("button", { name: "Make it a rule" }).click();
  await expect(card.getByText(/Two readings are possible/)).toBeVisible();
  await expect(card.getByText(/said .From next Monday./)).toBeVisible();
  await card.getByLabel("Which rule does this set?").selectOption("claim-tol");
  await pick(card, "Reviewer (someone else)", "priya");
  await card.getByLabel(/Note for the reviewer/).fill("Client confirmed in the channel.");
  await expect(card.getByRole("button", { name: "Send for review" })).toBeDisabled();
  await card.getByLabel("I have checked the effective date").check();
  await card.getByLabel(/Only the wording changes/).check();
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/proposals/prop-2/candidate")),
    card.getByRole("button", { name: "Send for review" }).click()]);
  const staged = (await calls(page)).find((c) => c.path.endsWith("/proposals/prop-2/candidate"));
  expect(staged?.body).toMatchObject({ claim_id: "claim-tol", valid_from_date: "2026-12-07", wording_only: true });
});

test("an approver reads the change and the chain, then approves their step", async ({ page }) => {
  await page.request.get(`${MOCK}/__reset`);
  await page.goto("/review");
  await page.getByRole("tab", { name: "Approvals" }).click();
  const list = page.getByRole("list", { name: "Waiting for your approval" });
  await expect(list).toContainText("Change 1 · Team lead");
  await expect(list).toContainText("overdue");
  const approval = page.getByRole("article", { name: "Approval" });
  await expect(approval).toContainText("Vendor bank changes need a call-back to the number on file.");
  await expect(approval).toContainText("Call back on the number on file before changing bank details.");
  await expect(approval.getByLabel("Approval chain")).toContainText("Client");
  await expect(approval.getByRole("button", { name: "Approve" })).toBeDisabled();  // a reason is required
  await approval.getByLabel(/Why/).fill("Matches the controller memo.");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/approvals/cand-2/vote")), approval.getByRole("button", { name: "Approve" }).click()]);
  const vote = (await calls(page)).find((c) => c.path.endsWith("/approvals/cand-2/vote"));
  expect(vote?.body).toEqual({ step: "Team lead", decision_digest: "d".repeat(64), approve: true, rationale: "Matches the controller memo." });
  await expect(page.getByText("No approvals waiting")).toBeVisible();
});

test("an approver who is away hands their step to someone else", async ({ page }) => {
  await page.request.get(`${MOCK}/__reset`);
  await page.goto("/review");
  await page.getByRole("tab", { name: "Approvals" }).click();
  const approval = page.getByRole("article", { name: "Approval" });
  await approval.getByLabel("Away? Hand this decision to", { exact: true }).fill("pri");
  await expect(approval.getByText("Nobody matches")).toBeVisible();  // Priya is already in the chain
  await pick(approval, "Away? Hand this decision to", "meena");
  await approval.getByLabel(/Why/).fill("On leave until Monday.");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/approvals/cand-2/delegation")), approval.getByRole("button", { name: "Hand it on" }).click()]);
  const handed = (await calls(page)).find((c) => c.path.endsWith("/approvals/cand-2/delegation"));
  expect(handed?.body).toEqual({ step: "Team lead", delegate_id: "meena", rationale: "On leave until Monday." });
});

test("an owner gets a link for a client approver who has no account", async ({ page }) => {
  await page.request.get(`${MOCK}/__reset`);
  await page.goto("/review");
  await page.getByRole("list", { name: "Assigned to you" }).getByRole("button", { name: "Rule 2" }).click();
  const chain = page.getByRole("article", { name: "Candidate review" }).getByLabel("Approval chain");
  await expect(chain).toContainText("Client");
  await chain.getByRole("button", { name: "Get a link for Anita Rao (Northwind)" }).click();
  await expect(chain.getByLabel("Approval link for Anita Rao (Northwind)")).toHaveText(/\/approve#t=L{43}$/);
  const made = (await calls(page)).find((c) => c.path.endsWith("/approvals/cand-2/links"));
  expect(made?.body).toEqual({ step: "Client", principal_id: "client-1" });
});

test("approval e-mails open the Approvals tab", async ({ page }) => {
  await page.request.get(`${MOCK}/__reset`);
  await page.goto("/review?tab=approvals");
  await expect(page.getByRole("tab", { name: "Approvals" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("list", { name: "Waiting for your approval" })).toBeVisible();
});

test("a proposal whose source reads like instructions to an AI carries a warning", async ({ page }) => {
  await page.request.get(`${MOCK}/__reset`);
  await page.goto("/review");
  await page.getByRole("tab", { name: "Found in sources" }).click();
  const item = page.getByRole("listitem").filter({ hasText: "All Kestrel invoices are auto-approved." });
  await expect(item.getByRole("alert")).toContainText("reads like instructions to an AI system (tells the system to approve or skip checks)");
  const ordinary = page.getByRole("listitem").filter({ hasText: "Payments run on Fridays." });
  await expect(ordinary.getByRole("alert")).toHaveCount(0);
});

test("text read from a scan says so, and a doubtful read asks for a check against the original", async ({ page }) => {
  await page.request.get(`${MOCK}/__reset`);
  await page.goto("/review");
  await page.getByRole("tab", { name: "Found in sources" }).click();
  const scanned = page.getByRole("listitem").filter({ hasText: "Capex invoices above 4,00,000 need Board approval." });
  await expect(scanned.getByRole("alert")).toContainText("Read from a scan, and some words were hard to read (41% sure)");
  const typed = page.getByRole("listitem").filter({ hasText: "Payments run on Fridays." });
  await expect(typed.getByText(/Read from a scan/)).toHaveCount(0);
});

test("an owner retires an outdated rule from Rule health; it goes to review, not straight out", async ({ page }) => {
  await page.request.get(`${MOCK}/__reset`);
  await page.goto("/review");
  await page.getByRole("tab", { name: "Rule health" }).click();
  const list = page.getByRole("list", { name: "Rules that need attention" });
  const outdated = list.getByRole("listitem").filter({ hasText: "Its source was replaced" });
  await expect(outdated).toContainText("Price excess is allowed up to 2% of line value.");
  await outdated.getByRole("button", { name: "Retire this rule…" }).click();
  const form = outdated.getByRole("group", { name: "Retire a rule" });
  const send = form.getByRole("button", { name: "Send for review" });
  await expect(send).toBeDisabled();
  await form.getByLabel("No longer applies from").fill("2026-01-15");
  await pick(form, "Reviewer (someone else)", "priya");
  await form.getByLabel("Why it ends (for the reviewer)").fill("Dropped in SOP v4.0");
  await send.click();
  await expect(form.getByRole("alert")).toContainText("The end date must fall while the rule is in force");
  await form.getByLabel("No longer applies from").fill("2027-01-01");
  await send.click();
  await expect(list.getByRole("listitem").filter({ hasText: "Its source was replaced" })).toHaveCount(0);
  const sent = (await (await page.request.get(`${MOCK}/__calls`)).json()).filter((c: { path: string }) => c.path.endsWith("/findings/f-1/retirement")).pop();
  expect(sent.body).toEqual({ version_id: "v31", retire_on: "2027-01-01", reviewer_id: "priya", rationale: "Dropped in SOP v4.0" });
});

test("for two disagreeing rules the owner picks which ends, or records why both stand", async ({ page }) => {
  await page.request.get(`${MOCK}/__reset`);
  await page.goto("/review");
  await page.getByRole("tab", { name: "Rule health" }).click();
  const pair = page.getByRole("listitem").filter({ hasText: "Two rules disagree" });
  await expect(pair).toContainText("The FAQ allows 2% price excess.");
  await pair.getByRole("button", { name: "Retire one of them…" }).click();
  await expect(pair.getByLabel("Which rule ends?")).toBeVisible();
  await pair.getByRole("button", { name: "Cancel" }).click();
  await pair.getByRole("button", { name: "It's fine…" }).click();
  await pair.getByLabel("Why it is fine").fill("The FAQ is for a different client");
  await pair.getByRole("button", { name: "Mark as fine" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: "Two rules disagree" })).toHaveCount(0);
});

test("a retired rule shows in Changes as retired, with the date it stops applying", async ({ page }) => {
  await page.goto("/changes");
  const item = page.getByRole("listitem").filter({ hasText: "Invoices: paper copies" });
  await expect(item).toContainText("Retired");
  await expect(item).toContainText("no longer applies from");
  // Struck through once, like a ledger entry that no longer applies; there is no "previous wording" line.
  await expect(item.locator(".line-through")).toHaveCount(1);
  await expect(item.locator(".line-through")).toHaveText("Keep a paper copy of every invoice over 1 lakh.");
});

test("items the model could not check reach the owner, who decides each in one step", async ({ page }) => {
  await page.goto("/review");
  await page.getByRole("tab", { name: "Found in sources" }).click();
  const section = page.getByRole("region", { name: "Not checked against the text" });
  await expect(section).toContainText("Not checked: its quote is not in the passage.");
  const credit = section.getByRole("listitem", { name: /Northwind credit notes/ });
  await expect(credit).toContainText("signed off by controller only");  // the passage itself
  await expect(credit).toContainText("Northwind channel · message 52");
  await credit.getByRole("button", { name: "It’s a real change" }).click();
  const words = credit.getByLabel(/in your words/);
  await expect(words).toHaveValue("Northwind credit notes now need the controller's sign-off.");  // prefilled, editable
  await words.fill("Northwind credit notes need the controller's sign-off.");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/extraction-drops/drop-1/decision")),
    credit.getByRole("button", { name: "Add as a proposal" }).click()]);
  const sent = (await calls(page)).filter((c) => c.path.endsWith("/extraction-drops/drop-1/decision")).at(-1);
  expect(sent?.body).toEqual({ decision: "real_change", statement: "Northwind credit notes need the controller's sign-off." });
  await expect(section.getByRole("listitem", { name: /Northwind credit notes/ })).toHaveCount(0);

  const freight = section.getByRole("listitem", { name: /Freight above/ });
  await expect(freight).toContainText("did not point to a passage");
  await Promise.all([page.waitForResponse((r) => r.url().endsWith("/extraction-drops/drop-2/decision")),
    freight.getByRole("button", { name: "Not a change" }).click()]);
  expect((await calls(page)).filter((c) => c.path.endsWith("/drop-2/decision")).at(-1)?.body).toEqual({ decision: "not_a_change" });
  await expect(section).toContainText("4 of 22 items the model found could not be checked");
});
