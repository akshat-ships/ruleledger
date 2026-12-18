"""Teams bot messages: Adaptive Cards built from an already permission-checked answer card.

Pure assembly, no I/O. Two levels of detail, chosen by the deployment:
- 'full': the verified answer text, its citations (document, section, locator), older versions
  labelled as no longer current, and the calculation working;
- 'link': only that the answer is ready, with a link into the app (for tenants that do not want
  rule text kept in Teams chat history, which outlives later access changes).

Every card links back to the app, where the answer is re-checked when opened.
"""

from __future__ import annotations

import json
from urllib.parse import quote

CARD_VERSION = '1.5'
MAX_CARD_BYTES = 24_000          # Teams rejects messages over ~28 KB
MAX_TEXT = 3_000
DETAILS = ('full', 'link')

HELP = ("Ask me about a rule, for example: \"What is the price tolerance for Northwind?\" or "
        "\"What was the approval limit on 1 April?\". I answer only from approved rules you can see, with the sources. "
        "If nothing approved covers it, I'll offer to send your question to an expert.")
NOT_LINKED = ("Your Teams account isn't linked to Ruleledger yet, or you aren't a member of this workspace. "
              "Ask your Ruleledger administrator to link it.")
TOO_MANY = "You already have several questions waiting. I'll answer those first; try again in a minute."
FAILED = "I couldn't prepare an answer just now. Please ask again in a few minutes."
UNAVAILABLE = "That answer is no longer available to you (the rules or your access changed). Please ask again."
EXPIRED = "Sorry, that took too long. Please ask again."


def _clip(text, limit=MAX_TEXT):
    text = str(text or '')
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _date(value):
    from ruleledger.domain.dates import day_label
    return day_label(value) if value else ''


def app_link(app_url: str, job_id: str) -> str:
    return f"{app_url.rstrip('/')}/?job={quote(job_id, safe='')}"


def text_activity(text: str) -> dict:
    return {'type': 'message', 'textFormat': 'plain', 'text': _clip(text, 2000)}


def _activity(body: list, actions: list, summary: str) -> dict:
    card = {'type': 'AdaptiveCard', '$schema': 'http://adaptivecards.io/schemas/adaptive-card.json', 'version': CARD_VERSION,
            'body': body, 'actions': actions}
    return {'type': 'message', 'summary': _clip(summary, 150),
            'attachments': [{'contentType': 'application/vnd.microsoft.card.adaptive', 'content': card}]}


def _fits(activity: dict) -> bool:
    return len(json.dumps(activity, ensure_ascii=False).encode()) <= MAX_CARD_BYTES


def _citation_line(c: dict) -> str:
    where = ' · '.join(str(x) for x in (c.get('title') or c.get('source_id'), c.get('citation'), c.get('locator')) if x)
    until = f" until {_date(c.get('valid_to'))}" if c.get('valid_to') else ''
    return _clip(f"[{c['n']}] {where} (from {_date(c.get('valid_from'))}{until})", 400)


def answer_activity(card: dict, *, job_id: str, app_url: str, detail: str) -> dict:
    if detail not in DETAILS:
        raise ValueError('Invalid Teams answer detail')
    open_app = {'type': 'Action.OpenUrl', 'title': 'Open in Ruleledger', 'url': app_link(app_url, job_id)}
    feedback = [{'type': 'Action.Submit', 'title': title, 'data': {'action': 'feedback', 'job_id': job_id, 'helpful': helpful}}
                for title, helpful in (('Helpful', True), ('Not right', False))]
    as_of = f"Rules in force on {_date(card.get('as_of'))}" if card.get('as_of') else 'Rules in force now'
    if detail == 'link':
        body = [{'type': 'TextBlock', 'text': 'Your answer is ready', 'weight': 'Bolder', 'wrap': True},
                {'type': 'TextBlock', 'text': _clip(card.get('question'), 300), 'isSubtle': True, 'wrap': True},
                {'type': 'TextBlock', 'text': as_of, 'size': 'Small', 'isSubtle': True}]
        return _activity(body, [open_app, *feedback], 'Your answer is ready')

    body = [{'type': 'TextBlock', 'text': as_of, 'size': 'Small', 'isSubtle': True},
            {'type': 'TextBlock', 'text': _clip(card.get('rule_text')), 'wrap': True}]
    calc = card.get('calculation')
    if calc:
        working = [f"{w.get('label')}: {w.get('value')}" if isinstance(w, dict) else str(w) for w in (calc.get('working') or [])][:8]
        if working:
            body.append({'type': 'TextBlock', 'text': 'Working', 'weight': 'Bolder', 'size': 'Small', 'spacing': 'Medium'})
            body.extend({'type': 'TextBlock', 'text': _clip(f'• {w}', 300), 'wrap': True, 'size': 'Small', 'spacing': 'None'} for w in working)
    citations = card.get('citations') or []
    if citations:
        body.append({'type': 'TextBlock', 'text': 'Sources', 'weight': 'Bolder', 'size': 'Small', 'spacing': 'Medium'})
        body.extend({'type': 'TextBlock', 'text': _citation_line(c), 'wrap': True, 'size': 'Small', 'isSubtle': True, 'spacing': 'None'}
                    for c in citations[:10])
    older = card.get('older_sources') or []
    if older:
        body.append({'type': 'TextBlock', 'text': 'Older versions (no longer current)', 'weight': 'Bolder', 'size': 'Small', 'spacing': 'Medium'})
        body.extend({'type': 'TextBlock', 'text': _clip(f"{o.get('label')}: {o.get('statement')}", 400), 'wrap': True, 'size': 'Small',
                     'isSubtle': True, 'spacing': 'None'} for o in older[:5])
    activity = _activity(body, [open_app, *feedback], _clip(card.get('rule_text'), 150))
    if _fits(activity):
        return activity
    # Too large for Teams: keep the answer and the link; sources stay one click away in the app.
    slim = body[:2] + [{'type': 'TextBlock', 'text': 'Sources and older versions are in Ruleledger.', 'size': 'Small', 'isSubtle': True, 'wrap': True}]
    slim[1] = {**slim[1], 'text': _clip(card.get('rule_text'), 1500)}
    return _activity(slim, [open_app, *feedback], _clip(card.get('rule_text'), 150))


_ROLE = {'owner': 'Process owner', 'reviewer': 'Reviewer', 'employee': 'Employee'}


def not_covered_activity(not_covered: dict, *, job_id: str, app_url: str, reviewers: list[dict]) -> dict:
    """No approved rule covers it. Offer to send the question to an expert, with explicit consent."""
    route = (not_covered or {}).get('route') or {}
    body = [{'type': 'TextBlock', 'text': "The approved rules don't cover this.", 'weight': 'Bolder', 'wrap': True},
            {'type': 'TextBlock', 'text': f"Ask {route['role']} ({route.get('reason', '')})." if route.get('role') else 'You can ask an expert.',
             'wrap': True, 'isSubtle': True}]
    actions = [{'type': 'Action.OpenUrl', 'title': 'Open in Ruleledger', 'url': app_link(app_url, job_id)}]
    choices = [{'title': _clip(' · '.join(x for x in (r.get('name') or r['reviewer_id'], r.get('department') or _ROLE.get(r['role'], r['role'])) if x), 100),
                'value': r['reviewer_id']} for r in reviewers[:20]]
    if choices:
        body += [{'type': 'Input.ChoiceSet', 'id': 'reviewer_id', 'label': 'Expert', 'style': 'compact', 'isRequired': True,
                  'errorMessage': 'Choose an expert', 'choices': choices},
                 {'type': 'Input.Toggle', 'id': 'consent', 'title': 'Share my question with them. Their answer is reviewed before it becomes a rule.',
                  'valueOn': 'true', 'valueOff': 'false', 'value': 'false', 'wrap': True}]
        actions.insert(0, {'type': 'Action.Submit', 'title': 'Ask the expert', 'data': {'action': 'escalate', 'job_id': job_id}})
    return _activity(body, actions, "The approved rules don't cover this")


def approval_activity(kind: str, *, candidate_id: str, step: str, due: str, app_url: str, marker: str, statement: str | None) -> dict:
    """An approval waiting in the approver's chat. Buttons only when the card shows the change itself ('full' detail):
    nobody approves from Teams what Teams did not show them. The marker ties the decision to what was shown."""
    link = f"{app_url.rstrip('/')}/review?tab=approvals"
    title = {'opened': 'A rule change needs your approval', 'reminder': 'Reminder: a rule change needs your approval',
             'escalation': 'A rule change is overdue for approval'}[kind]
    body = [{'type': 'TextBlock', 'text': title, 'weight': 'Bolder', 'wrap': True},
            {'type': 'TextBlock', 'text': _clip(f'Step "{step}", due {due}', 300), 'isSubtle': True, 'wrap': True}]
    actions = [{'type': 'Action.OpenUrl', 'title': 'Open in Ruleledger', 'url': link}]
    if statement and kind != 'escalation':
        body += [{'type': 'TextBlock', 'text': _clip(statement, 1500), 'wrap': True, 'spacing': 'Medium'},
                 {'type': 'TextBlock', 'text': 'The sources are in Ruleledger.', 'size': 'Small', 'isSubtle': True, 'wrap': True},
                 {'type': 'Input.Text', 'id': 'rationale', 'label': 'Your reason (kept with your decision)', 'isMultiline': True,
                  'maxLength': 2000, 'isRequired': True, 'errorMessage': 'A reason is required'}]
        data = {'action': 'approval_vote', 'candidate_id': candidate_id, 'step': step, 'marker': marker}
        actions = [{'type': 'Action.Submit', 'title': 'Approve', 'style': 'positive', 'data': {**data, 'approve': True}},
                   {'type': 'Action.Submit', 'title': 'Reject', 'style': 'destructive', 'data': {**data, 'approve': False}}, *actions]
    return _activity(body, actions, title)


CHANNEL_HELP = ("I don't answer in channels, so rules aren't shown to people who may not be allowed to see them. "
                "Message me in a private chat instead. Changes agreed in this channel are picked up for review if the channel is connected.")
