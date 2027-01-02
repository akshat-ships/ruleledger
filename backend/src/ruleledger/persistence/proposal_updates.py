"""Telling the proposer what happened (M53).

Before this, someone who forwarded a message, wrote down know-how or proposed a rule change had to go and look in
"What you sent" to learn it had been turned down or published. Now each decision records an update for the people who
proposed the thing, in the decision's own transaction, and the worker sends it the way they chose (e-mail, Teams, a
daily digest, or in the app only).

Who hears about a change: whoever staged it, and whoever sent in the material its evidence came from (their forwarded
message, transcript, know-how or upload, once it was taken in and read). The person who made the decision is never
told about their own decision.

Two outcomes are not decisions (M58): Ruleledger read what someone sent and found no rule in it ("nothing found", no
actor), and a reviewer found that a change from it states a rule already in force and added the material to that rule
as evidence ("corroborated").

What leaves Ruleledger: what happened, who decided, the date, and for a rule change the topic and rule name if the
person may still read its evidence. Never the rule text and never the reason, which may quote it: both are shown in the
app, after a permission check.
"""

from __future__ import annotations

from uuid import uuid4

from ruleledger.persistence import changes
from ruleledger.persistence.authorization import evidence_accessible

DIGEST_LINK = '/capture?tab=sent'
KIND_NAMES = {'forwarded_message': 'message', 'meeting_transcript': 'meeting transcript', 'expert_reply': 'expert reply',
              'know_how': 'know-how'}


def _add(cur, scope, principals, event, subject_type, subject_id, actor):
    recipients = sorted(p for p in principals if p and p != actor)
    if not recipients:
        return
    actor_name = None
    if actor is not None:
        from ruleledger.persistence.people import names
        # The worker that sends the update can't read the directory, so the decider's name is kept as it is now.
        actor_name = (names(cur, scope[0], scope[1], {actor}).get(actor) or '')[:200] or None
    for principal in recipients:
        cur.execute("""INSERT INTO proposal_updates (organization_id,workspace_id,id,principal_id,event,subject_type,subject_id,actor_id,actor_name)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (organization_id,workspace_id,principal_id,event,subject_id) DO NOTHING""",
                    (*scope, str(uuid4()), principal, event, subject_type, subject_id, actor, actor_name))


def submission_decided(cur, scope, submission_id, actor, accepted):
    cur.execute('SELECT author_id FROM knowledge_submissions WHERE organization_id=%s AND workspace_id=%s AND id=%s', (*scope, submission_id))
    row = cur.fetchone()
    if row is not None:
        _add(cur, scope, {row[0]}, 'taken_in' if accepted else 'not_taken', 'submission', submission_id, actor)


def nothing_found(cur, scope, source_id):
    """Extraction finished and the source has never given a possible rule or anything for the owner to check: tell whoever
    sent it in (a message, transcript, expert reply or know-how they submitted). Documents uploaded directly are not covered.

    Looks at every run, not only the latest: a re-run does not store again what is already waiting for the owner."""
    cur.execute("""SELECT 1 FROM extraction_proposals WHERE organization_id=%s AND workspace_id=%s AND source_id=%s
        UNION ALL SELECT 1 FROM extraction_drops WHERE organization_id=%s AND workspace_id=%s AND source_id=%s LIMIT 1""",
                (*scope, source_id) * 2)
    if cur.fetchone() is not None:
        return
    cur.execute("""SELECT s.id,s.author_id FROM quarantine_releases r
        JOIN knowledge_submissions s ON (s.organization_id,s.workspace_id,s.upload_id)=(r.organization_id,r.workspace_id,r.upload_id)
        WHERE r.organization_id=%s AND r.workspace_id=%s AND r.source_id=%s""", (*scope, source_id))
    for submission_id, author in cur.fetchall():
        _add(cur, scope, {author}, 'nothing_found', 'submission', submission_id, None)


def proposers(cur, scope, candidate_id):
    """Whoever staged the change, and whoever sent in a source its evidence comes from."""
    cur.execute("""SELECT submitted_by FROM candidates WHERE organization_id=%s AND workspace_id=%s AND id=%s
        UNION SELECT s.author_id FROM candidate_evidence e
          JOIN quarantine_releases r ON (r.organization_id,r.workspace_id,r.source_id)=(e.organization_id,e.workspace_id,e.source_id)
          JOIN knowledge_submissions s ON (s.organization_id,s.workspace_id,s.upload_id)=(r.organization_id,r.workspace_id,r.upload_id)
          WHERE e.organization_id=%s AND e.workspace_id=%s AND e.candidate_id=%s
        UNION SELECT q.submitted_by FROM candidate_evidence e
          JOIN quarantine_releases r ON (r.organization_id,r.workspace_id,r.source_id)=(e.organization_id,e.workspace_id,e.source_id)
          JOIN quarantined_uploads q ON (q.organization_id,q.workspace_id,q.id)=(r.organization_id,r.workspace_id,r.upload_id)
          WHERE e.organization_id=%s AND e.workspace_id=%s AND e.candidate_id=%s
            AND NOT EXISTS (SELECT 1 FROM knowledge_submissions s WHERE (s.organization_id,s.workspace_id,s.upload_id)=(q.organization_id,q.workspace_id,q.id))""",
                (*scope, candidate_id) * 3)
    return {row[0] for row in cur.fetchall()}


def change_decided(cur, scope, candidate_id, actor, published):
    _add(cur, scope, proposers(cur, scope, candidate_id), 'published' if published else 'not_approved', 'change', candidate_id, actor)


def change_corroborated(cur, scope, candidate_id, actor):
    _add(cur, scope, proposers(cur, scope, candidate_id), 'corroborated', 'change', candidate_id, actor)


def message(cur, scope, principal, event, subject_type, subject_id, actor, actor_name):
    """What may be said outside Ruleledger about one update, for this person, now."""
    from ruleledger.domain.dates import day_label
    who = actor_name or actor
    if subject_type == 'submission':
        cur.execute('SELECT kind,submitted_at FROM knowledge_submissions WHERE organization_id=%s AND workspace_id=%s AND id=%s', (*scope, subject_id))
        kind, sent_at = cur.fetchone()
        what = f'The {KIND_NAMES.get(kind, "item")} you sent on {day_label(sent_at.date())}'
        if event == 'nothing_found':
            return dict(subject=f'No rule found in the {KIND_NAMES.get(kind, "item")} you sent'[:150],
                        lines=[f'Ruleledger read {what[0].lower() + what[1:]} and found no rule or rule change in it.',
                               'If it does change how work is done, add it as know-how in Capture and say what changed; the process owner will look at it.'])
        if event == 'taken_in':
            return dict(subject=f'{what} was taken in'[:150],
                        lines=[f'{what} was taken in by {who}.',
                               'Ruleledger will read it for rules. You will hear when a rule change from it is published or turned down.'])
        return dict(subject=f'{what} was not taken in'[:150],
                    lines=[f'{what} was not taken in by {who}.', 'Their reason is in Ruleledger.'])
    cur.execute("""SELECT t.label,c.label FROM candidates k
        JOIN claim_catalog c ON (c.organization_id,c.workspace_id,c.claim_id)=(k.organization_id,k.workspace_id,k.claim_id)
        JOIN knowledge_topics t ON (t.organization_id,t.workspace_id,t.id)=(c.organization_id,c.workspace_id,c.topic_id)
        WHERE k.organization_id=%s AND k.workspace_id=%s AND k.id=%s""", (*scope, subject_id))
    label = cur.fetchone()
    cur.execute('SELECT source_id,revision_id,locator FROM candidate_evidence WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s',
                (*scope, subject_id))
    evidence = cur.fetchall()
    named = label is not None and bool(evidence) and evidence_accessible(cur, scope[0], principal, evidence)
    what = f'A rule change you proposed ({label[0]}: {label[1]})' if named else 'A rule change you proposed'
    if event == 'corroborated':
        return dict(subject=('Backs an existing rule: ' + (f'{label[0]}: {label[1]}' if named else 'a rule change you proposed'))[:150],
                    lines=[f'{what} states a rule already in force.', f'{who} added what you sent to that rule as evidence; the rule is unchanged.'])
    if event == 'published':
        return dict(subject=('Published: ' + (f'{label[0]}: {label[1]}' if named else 'a rule change you proposed'))[:150],
                    lines=[f'{what} was approved by {who} and published.'])
    return dict(subject=('Not approved: ' + (f'{label[0]}: {label[1]}' if named else 'a rule change you proposed'))[:150],
                lines=[f'{what} was not approved by {who}.', 'Their reason is in Ruleledger.'])


def render(content, app_url):
    from ruleledger.persistence.delivery import _app_link
    link = _app_link(app_url, DIGEST_LINK)
    lines = [*content['lines'], f'Open in Ruleledger: {link}']
    return dict(subject=content['subject'].replace('\r', ' ').replace('\n', ' '), text='\n'.join(lines), link=link, preview=lines[0][:150])


def deliver(connection, organization_id, send, *, limit=50):
    """Worker step: send pending updates through `send(scope, principal, content) -> channel`, except to people on a daily
    digest (`delivery.send_digests` carries theirs). Someone who left the workspace gets nothing. A failing send stays pending."""
    sent = suppressed = 0
    for _ in range(limit):
        with connection.transaction(), connection.cursor() as cur:
            cur.execute("""SELECT u.workspace_id,u.id,u.principal_id,u.event,u.subject_type,u.subject_id,u.actor_id,u.actor_name FROM proposal_updates u
                WHERE u.organization_id=%s AND u.status='pending' AND NOT EXISTS (SELECT 1 FROM notification_preferences p
                    WHERE (p.organization_id,p.workspace_id,p.principal_id)=(u.organization_id,u.workspace_id,u.principal_id) AND p.mode='daily_digest')
                ORDER BY u.created_at,u.id LIMIT 1 FOR UPDATE OF u SKIP LOCKED""", (organization_id,))
            row = cur.fetchone()
            if row is None:
                break
            workspace_id, uid, principal, *update = row
            scope = (organization_id, workspace_id)
            if not changes._active(cur, scope, principal):
                cur.execute("UPDATE proposal_updates SET status='suppressed',settled_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND id=%s",
                            (*scope, uid))
                suppressed += 1
                continue
            try:
                channel = send(scope, principal, message(cur, scope, principal, *update))
            except Exception:
                channel = None
            if channel is None:
                break  # stays pending; retried on the next pass
            cur.execute("UPDATE proposal_updates SET status='sent',channel=%s,settled_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND id=%s",
                        (channel, *scope, uid))
            sent += 1
    return dict(sent=sent, suppressed=suppressed)


def pending_for_digest(cur, scope, principal):
    """This person's pending updates, locked, as (id, content) pairs; those for someone no longer a member come back as None."""
    cur.execute("""SELECT id,event,subject_type,subject_id,actor_id,actor_name FROM proposal_updates WHERE organization_id=%s AND workspace_id=%s
        AND principal_id=%s AND status='pending' ORDER BY created_at,id FOR UPDATE SKIP LOCKED""", (*scope, principal))
    rows = cur.fetchall()
    active = changes._active(cur, scope, principal)
    return [(uid, message(cur, scope, principal, *update) if active else None) for uid, *update in rows]


def unseen(cur, scope, principal):
    """Subjects (submission or change IDs) with an update this person hasn't looked at yet."""
    cur.execute("""SELECT DISTINCT subject_id FROM proposal_updates WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s
        AND seen_at IS NULL""", (*scope, principal))
    return {row[0] for row in cur.fetchall()}


def unseen_count(connection, *, organization_id, workspace_id, identity):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        me = changes._member(cur, scope, identity)
        return {'unseen': len(unseen(cur, scope, me))}


def mark_seen(connection, *, organization_id, workspace_id, identity):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        me = changes._member(cur, scope, identity)
        cur.execute("""UPDATE proposal_updates SET seen_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s
            AND seen_at IS NULL""", (*scope, me))
        return {'seen': cur.rowcount}
