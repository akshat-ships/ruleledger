"""Change distribution: feed, subscriptions, notification fan-out, send-time delivery, acknowledgements.

Ported from the legacy MVP (`app/distribute/feed.py`, `recall.py`) onto Ruleledger's model: a
change is a publication; its new version is the one row carrying the publication's ID, and
`predecessor_version_id` names the version it replaced, so "from what to what" is exact.

Permission is checked three times: a recipient is notified only if they can read the new
version's evidence when the change fans out, again when a notification is delivered (anything
revoked in between is suppressed, never sent), and whenever they list their notifications or the feed.
"""

from datetime import timedelta
import json
from uuid import uuid4

from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.authorization import evidence_accessible

RECALL_DAYS = 30
MAX_FANOUT = 5000


class ChangeUnavailable(LookupError):
    pass


def _member(cur, scope, identity, roles=('employee', 'reviewer', 'owner')):
    from ruleledger.persistence.publication import PublicationRejected
    try:
        return workspace_actor(cur, scope, identity, roles)
    except PublicationRejected:
        raise ChangeUnavailable('Change unavailable') from None


def _readable(cur, organization_id, principal, version_id):
    if version_id is None:
        return False
    cur.execute('SELECT source_id,revision_id,locator FROM version_evidence WHERE organization_id=%s AND version_id=%s', (organization_id, version_id))
    evidence = cur.fetchall()
    return bool(evidence) and evidence_accessible(cur, organization_id, principal, evidence)


def _active(cur, scope, principal):
    """An active member who can still sign in somewhere: someone with no active identity link gets nothing sent."""
    cur.execute('''SELECT 1 FROM principals p JOIN workspace_memberships m ON (m.organization_id,m.principal_id)=(p.organization_id,p.id)
        WHERE p.organization_id=%s AND m.workspace_id=%s AND p.id=%s AND p.active AND m.active
          AND EXISTS (SELECT 1 FROM identity_bindings i WHERE (i.organization_id,i.principal_id)=(p.organization_id,p.id) AND i.active)''',
                (scope[0], scope[1], principal))
    return cur.fetchone() is not None


def _risk(cur, scope, topic_id, topic_label):
    cur.execute('SELECT risk FROM topic_policies WHERE organization_id=%s AND workspace_id=%s AND topic_id=%s', (*scope, topic_id))
    row = cur.fetchone()
    if row:
        return row[0]
    from ruleledger.persistence.review_policy import _default_risk
    return _default_risk(cur, scope, topic_label)[0]


def _change(cur, scope, publication_id):
    cur.execute('''SELECT p.id,p.approved_by,p.recorded_at,v.id,v.claim_id,v.statement,v.valid_from,v.valid_to,v.predecessor_version_id,
            c.topic_id,t.label,c.label,c.scope_key,o.statement,o.valid_from,o.valid_to,
            (SELECT k.kind FROM candidates k WHERE (k.organization_id,k.workspace_id,k.id)=(p.organization_id,p.workspace_id,p.candidate_id))
        FROM publications p
        JOIN claim_versions v ON (v.organization_id,v.workspace_id,v.publication_id)=(p.organization_id,p.workspace_id,p.id)
        JOIN claim_catalog c ON (c.organization_id,c.workspace_id,c.claim_id)=(v.organization_id,v.workspace_id,v.claim_id)
        JOIN knowledge_topics t ON (t.organization_id,t.workspace_id,t.id)=(c.organization_id,c.workspace_id,c.topic_id)
        LEFT JOIN claim_versions o ON (o.organization_id,o.workspace_id,o.id)=(v.organization_id,v.workspace_id,v.predecessor_version_id)
        WHERE p.organization_id=%s AND p.workspace_id=%s AND p.id=%s''', (*scope, publication_id))
    row = cur.fetchone()
    if row is None:
        return None
    (pid, approved_by, recorded_at, version_id, claim_id, statement, valid_from, valid_to, previous_id,
     topic_id, topic, label, scope_key, previous, previous_from, previous_to, candidate_kind) = row
    return dict(change_id=pid, claim_id=claim_id, topic_id=topic_id, topic=topic, label=label, applicability=scope_key,
                version_id=version_id, statement=statement, effective_from=valid_from, effective_to=valid_to,
                previous_version_id=previous_id, previous_statement=previous, previous_from=previous_from, previous_to=previous_to,
                kind='retired' if candidate_kind == 'retirement' else 'new' if previous_id is None else 'changed',
                approved_by=approved_by, approved_by_name=_name(cur, scope, approved_by), published_at=recorded_at,
                risk=_risk(cur, scope, topic_id, topic))


def _name(cur, scope, principal):
    from ruleledger.persistence.people import names
    return names(cur, scope[0], scope[1], {principal}).get(principal)


def _visible(cur, scope, principal, change):
    """The change as one recipient may see it: the previous wording only if its evidence is readable too."""
    item = dict(change)
    if item['previous_version_id'] and not _readable(cur, scope[0], principal, item['previous_version_id']):
        item.update(previous_statement=None, previous_from=None, previous_to=None, previous_hidden=True)
    return item


def change_feed(connection, *, organization_id, workspace_id, identity, limit=50, before=None):
    """Recent changes the member can read, newest first, with their own acknowledgement state."""
    if type(limit) is not int or not 0 < limit <= 200:
        raise ValueError('Invalid limit')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        me = _member(cur, scope, identity)
        cur.execute('''SELECT id FROM publications WHERE organization_id=%s AND workspace_id=%s AND (%s::timestamptz IS NULL OR recorded_at<%s)
            ORDER BY recorded_at DESC,id LIMIT %s''', (*scope, before, before, limit * 4))
        out = []
        for (pid,) in cur.fetchall():
            change = _change(cur, scope, pid)
            if change and _readable(cur, organization_id, me, change['version_id']):
                cur.execute('SELECT acknowledged_at FROM change_acknowledgements WHERE organization_id=%s AND workspace_id=%s AND publication_id=%s AND principal_id=%s',
                            (*scope, pid, me))
                ack = cur.fetchone()
                out.append(dict(_visible(cur, scope, me, change), acknowledged_at=ack[0] if ack else None))
            if len(out) == limit:
                break
        return out


def _topic_id(cur, scope, topic):
    if topic == '*':
        return '*'
    from ruleledger.domain.intelligence import normalize_label
    cur.execute('SELECT id FROM knowledge_topics WHERE organization_id=%s AND workspace_id=%s AND normalized_label=%s', (*scope, normalize_label(topic)))
    row = cur.fetchone()
    if row is None:
        raise ValueError('Unknown topic')
    return row[0]


def subscribe(connection, *, organization_id, workspace_id, identity, topic='*'):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        me = _member(cur, scope, identity)
        cur.execute('''INSERT INTO change_subscriptions (organization_id,workspace_id,principal_id,topic_id,active) VALUES (%s,%s,%s,%s,true)
            ON CONFLICT (organization_id,workspace_id,principal_id,topic_id) DO UPDATE SET active=true''', (*scope, me, _topic_id(cur, scope, topic)))


def unsubscribe(connection, *, organization_id, workspace_id, identity, topic='*'):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        me = _member(cur, scope, identity)
        cur.execute('UPDATE change_subscriptions SET active=false WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s AND topic_id=%s',
                    (*scope, me, _topic_id(cur, scope, topic)))


LANDING_DAYS = 14


def _recall_targets(cur, scope, change):
    """Latest answer per person, from the 30 days before the change, that relied on the changed rule.

    Only answers about the present (not an earlier 'as of' date) are recalled; a verified answer
    names its claims, a calculation names its versions.
    """
    cur.execute('''SELECT DISTINCT ON (j.principal_id) j.principal_id,j.id FROM answer_jobs j
        WHERE j.organization_id=%s AND j.workspace_id=%s AND j.status='answered'
          AND j.created_at<%s AND j.created_at>=%s - make_interval(days => %s)
          AND j.valid_at>=j.created_at-interval '1 hour'
          AND EXISTS (SELECT 1 FROM jsonb_array_elements(j.manifest) m WHERE m->>'claim_id'=%s
               OR m->>'version_id' IN (SELECT id FROM claim_versions WHERE organization_id=j.organization_id AND workspace_id=j.workspace_id AND claim_id=%s))
        ORDER BY j.principal_id,j.created_at DESC,j.id''',
        (*scope, change['published_at'], change['published_at'], RECALL_DAYS, change['claim_id'], change['claim_id']))
    return dict(cur.fetchall())


def fan_out(connection, organization_id, *, limit=20):
    """Worker step: notify subscribers and people whose recent answers relied on each new change.

    One transaction per publication; a recipient who cannot read the new version gets nothing.
    """
    done = 0
    while done < limit:
        with connection.transaction(), connection.cursor() as cur:
            cur.execute('''SELECT p.workspace_id,p.id FROM publications p WHERE p.organization_id=%s AND NOT EXISTS
                (SELECT 1 FROM change_fanout f WHERE (f.organization_id,f.workspace_id,f.publication_id)=(p.organization_id,p.workspace_id,p.id))
                ORDER BY p.recorded_at,p.id LIMIT 1''', (organization_id,))
            row = cur.fetchone()
            if row is None:
                return done
            scope = (organization_id, row[0])
            # Claim the change by recording its fan-out first (no lock on publications needed); a concurrent
            # worker that loses the race finds the row and moves on. A failure rolls the claim back.
            cur.execute('''INSERT INTO change_fanout (organization_id,workspace_id,publication_id,notified) VALUES (%s,%s,%s,0)
                ON CONFLICT DO NOTHING RETURNING publication_id''', (*scope, row[1]))
            if cur.fetchone() is None:
                continue
            change = _change(cur, scope, row[1])
            recipients: dict[tuple[str, str], str | None] = {}
            if change is not None:
                cur.execute('''SELECT DISTINCT principal_id FROM change_subscriptions WHERE organization_id=%s AND workspace_id=%s
                    AND active AND topic_id IN ('*',%s) LIMIT %s''', (*scope, change['topic_id'], MAX_FANOUT))
                for (principal,) in cur.fetchall():
                    recipients[(principal, 'change')] = None
                for principal, job in _recall_targets(cur, scope, change).items():
                    recipients[(principal, 'recall')] = job
            notified = 0
            for (principal, kind), job in sorted(recipients.items()):
                if _active(cur, scope, principal) and _readable(cur, organization_id, principal, change['version_id']):
                    cur.execute('''INSERT INTO notifications (organization_id,workspace_id,id,principal_id,kind,publication_id,answer_job_id)
                        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''', (*scope, str(uuid4()), principal, kind, row[1], job))
                    notified += cur.rowcount
            cur.execute('UPDATE change_fanout SET notified=%s WHERE organization_id=%s AND workspace_id=%s AND publication_id=%s',
                        (notified, *scope, row[1]))
        done += 1
    return done


def _message(cur, scope, kind, change, answer_job_id):
    item = {k: (v.isoformat() if hasattr(v, 'isoformat') else v) for k, v in change.items()}
    if kind == 'recall':
        cur.execute('SELECT question FROM answer_jobs WHERE organization_id=%s AND workspace_id=%s AND id=%s', (*scope, answer_job_id))
        question = cur.fetchone()[0]
        item['your_question'] = question if len(question) <= 200 else question[:197] + '...'
    return item


def deliver(connection, organization_id, send, *, limit=50):
    """Worker step: send pending notifications through `send(principal_id, kind, message) -> channel`.

    People who chose a daily digest are left to `delivery.send_digests`.

    Permission is re-checked now: a recipient who left the workspace or lost access to the
    evidence since fan-out is suppressed and receives nothing. A failing send stays pending.
    """
    sent = suppressed = 0
    for _ in range(limit):
        with connection.transaction(), connection.cursor() as cur:
            cur.execute('''SELECT n.workspace_id,n.id,n.principal_id,n.kind,n.publication_id,n.answer_job_id FROM notifications n
                WHERE n.organization_id=%s AND n.status='pending' AND NOT EXISTS (SELECT 1 FROM notification_preferences p
                    WHERE (p.organization_id,p.workspace_id,p.principal_id)=(n.organization_id,n.workspace_id,n.principal_id) AND p.mode='daily_digest')
                ORDER BY n.created_at,n.id LIMIT 1 FOR UPDATE OF n SKIP LOCKED''', (organization_id,))
            row = cur.fetchone()
            if row is None:
                break
            workspace_id, nid, principal, kind, publication_id, job = row
            scope = (organization_id, workspace_id)
            change = _change(cur, scope, publication_id)
            if change is None or not _active(cur, scope, principal) or not _readable(cur, organization_id, principal, change['version_id']):
                cur.execute("UPDATE notifications SET status='suppressed',settled_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND id=%s",
                            (*scope, nid))
                suppressed += 1
                continue
            message = _message(cur, scope, kind, _visible(cur, scope, principal, change), job)
            try:
                channel = send(principal, kind, json.loads(json.dumps(message, default=str)))
            except Exception:
                channel = None
            if channel is None:
                break  # stays pending; retried on the next pass
            cur.execute("UPDATE notifications SET status='sent',channel=%s,settled_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND id=%s",
                        (channel, *scope, nid))
            sent += 1
    return dict(sent=sent, suppressed=suppressed)


def my_notifications(connection, *, organization_id, workspace_id, identity, limit=50):
    """The member's own notifications that they can still read, newest first."""
    if type(limit) is not int or not 0 < limit <= 200:
        raise ValueError('Invalid limit')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        me = _member(cur, scope, identity)
        cur.execute('''SELECT id,kind,publication_id,answer_job_id,created_at,status FROM notifications
            WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s ORDER BY created_at DESC,id LIMIT %s''', (*scope, me, limit))
        out = []
        for nid, kind, pid, job, created_at, status in cur.fetchall():
            change = _change(cur, scope, pid)
            if change and _readable(cur, organization_id, me, change['version_id']):
                out.append(dict(_message(cur, scope, kind, _visible(cur, scope, me, change), job), notification_id=nid, notification_kind=kind,
                                notified_at=created_at, delivery=status))
        return out


def acknowledge(connection, *, organization_id, workspace_id, identity, change_id):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        me = _member(cur, scope, identity)
        change = _change(cur, scope, change_id)
        if change is None or not _readable(cur, organization_id, me, change['version_id']):
            raise ChangeUnavailable('Change unavailable')
        cur.execute('''INSERT INTO change_acknowledgements (organization_id,workspace_id,publication_id,principal_id) VALUES (%s,%s,%s,%s)
            ON CONFLICT DO NOTHING''', (*scope, change_id, me))


def acknowledgement_report(connection, *, organization_id, workspace_id, identity, change_id):
    """Owner view: everyone notified about a change, whether they acknowledged it, and whether they still have access."""
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _member(cur, scope, identity, ('owner',))
        change = _change(cur, scope, change_id)
        if change is None or not _readable(cur, organization_id, owner, change['version_id']):
            raise ChangeUnavailable('Change unavailable')
        cur.execute('''SELECT n.principal_id,bool_or(n.kind='recall'),min(n.created_at),a.acknowledged_at FROM notifications n
            LEFT JOIN change_acknowledgements a ON (a.organization_id,a.workspace_id,a.publication_id,a.principal_id)=(n.organization_id,n.workspace_id,n.publication_id,n.principal_id)
            WHERE n.organization_id=%s AND n.workspace_id=%s AND n.publication_id=%s GROUP BY n.principal_id,a.acknowledged_at ORDER BY n.principal_id''',
            (*scope, change_id))
        people = [dict(principal_id=p, relied_on_it=recalled, notified_at=at, acknowledged_at=ack,
                       still_has_access=_active(cur, scope, p) and _readable(cur, organization_id, p, change['version_id']))
                  for p, recalled, at, ack in cur.fetchall()]
        landing = _landing(cur, scope, change, [p['principal_id'] for p in people if p['relied_on_it']])
        asked_again = landing.pop('asked_again')
        for p in people:
            p['asked_again_at'] = asked_again.get(p['principal_id'])
        return dict(change_id=change_id, risk=change['risk'], notified=len(people),
                    acknowledged=sum(p['acknowledged_at'] is not None for p in people),
                    outstanding=[p['principal_id'] for p in people if p['acknowledged_at'] is None and p['still_has_access']], people=people,
                    landing=landing)


def _landing(cur, scope, change, relied):
    """Did the change land? Questions answered from this rule in the days before and since it changed (a rise can mean
    it was not understood), and, for each person whose answer relied on the earlier rule, when they next got one."""
    published, claim = change['published_at'], change['claim_id']
    cur.execute('''SELECT j.principal_id,j.created_at FROM answer_jobs j
        WHERE j.organization_id=%s AND j.workspace_id=%s AND j.status='answered' AND j.created_at>=%s - make_interval(days => %s)
          AND EXISTS (SELECT 1 FROM jsonb_array_elements(j.manifest) m WHERE m->>'claim_id'=%s
               OR m->>'version_id' IN (SELECT id FROM claim_versions WHERE organization_id=j.organization_id AND workspace_id=j.workspace_id AND claim_id=%s))
        ORDER BY j.created_at LIMIT 5000''', (*scope, published, LANDING_DAYS, claim, claim))
    rows = cur.fetchall()
    cur.execute('SELECT clock_timestamp()')
    now = cur.fetchone()[0]
    window = timedelta(days=LANDING_DAYS)
    asked_again = {}
    for principal, at in rows:
        if at >= published and principal in relied:
            asked_again.setdefault(principal, at)
    return dict(days=LANDING_DAYS, questions_before=sum(at < published for _, at in rows),
                questions_since=sum(published <= at < published + window for _, at in rows),
                days_since=round(min(LANDING_DAYS, max(0.0, (now - published).total_seconds() / 86400)), 1),
                relied=len(relied), asked_again_count=len(asked_again), asked_again=asked_again)