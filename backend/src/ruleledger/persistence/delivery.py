"""Notification delivery: contacts, preferences, e-mail and Teams senders, daily digest.

Messages carry no rule text: an e-mail or a Teams activity outlives later access revocation
(forwarded, archived, kept by the provider), so a notification says only which topic changed,
whether it is new or changed, from when, and links into the app, where the text is shown after
a live permission check. Ported in spirit from the legacy MVP (`app/distribute/delivery.py`,
`channels.py`, `digest.py`).
"""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import re
from urllib.parse import quote, urlsplit
from uuid import UUID

from ruleledger.persistence import changes

EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})+")
DIGEST_EVERY = timedelta(hours=23)
DIGEST_MAX_ITEMS = 20


class DeliveryRejected(ValueError):
    pass


def _validate_address(channel, address):
    if channel == 'email' and isinstance(address, str) and len(address) <= 320 and EMAIL.fullmatch(address):
        return address
    if channel == 'teams':
        try:
            return str(UUID(address))  # an Entra object ID
        except (ValueError, TypeError, AttributeError):
            pass
    raise DeliveryRejected('Invalid contact address')


def set_contact(connection, *, organization_id, workspace_id, identity, principal_id, channel, address):
    """Owner-maintained until SCIM provisioning (M8); audited because it decides where messages go."""
    from ruleledger.persistence.audit import record as audit
    address = _validate_address(channel, address)
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = changes._member(cur, scope, identity, ('owner',))
        if not changes._active(cur, scope, principal_id):
            raise DeliveryRejected('Not an active member of this workspace')
        cur.execute('''INSERT INTO principal_contacts (organization_id,principal_id,channel,address,set_by) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,principal_id,channel) DO UPDATE SET address=EXCLUDED.address,active=true,set_by=EXCLUDED.set_by,set_at=clock_timestamp()''',
            (organization_id, principal_id, channel, address, owner))
        audit(cur, scope, actor=owner, action='set_contact', subject_type='principal', subject_id=principal_id, channel=channel)


def set_preference(connection, *, organization_id, workspace_id, identity, mode, channel='email'):
    if mode not in ('immediate', 'daily_digest', 'in_app') or channel not in ('email', 'teams'):
        raise DeliveryRejected('Invalid notification preference')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        me = changes._member(cur, scope, identity)
        cur.execute('''INSERT INTO notification_preferences (organization_id,workspace_id,principal_id,mode,channel) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,workspace_id,principal_id) DO UPDATE SET mode=EXCLUDED.mode,channel=EXCLUDED.channel,updated_at=clock_timestamp()''',
            (*scope, me, mode, channel))


def my_settings(connection, *, organization_id, workspace_id, identity):
    """The caller's notification mode and channel, the topics they follow, and whether a contact exists per channel."""
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        me = changes._member(cur, scope, identity)
        cur.execute('SELECT mode,channel FROM notification_preferences WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s', (*scope, me))
        mode, channel = cur.fetchone() or ('immediate', 'email')
        cur.execute('''SELECT CASE WHEN s.topic_id='*' THEN '*' ELSE t.label END FROM change_subscriptions s
            LEFT JOIN knowledge_topics t ON (t.organization_id,t.workspace_id,t.id)=(s.organization_id,s.workspace_id,s.topic_id)
            WHERE s.organization_id=%s AND s.workspace_id=%s AND s.principal_id=%s AND s.active ORDER BY 1''', (*scope, me))
        following = [row[0] for row in cur.fetchall()]
        cur.execute('SELECT channel FROM principal_contacts WHERE organization_id=%s AND principal_id=%s AND active', (organization_id, me))
        contacts = sorted(row[0] for row in cur.fetchall())
        return dict(mode=mode, channel=channel, following=following, contacts=contacts)


def _app_link(app_url, path):
    p = urlsplit(app_url)
    if p.scheme != 'https' or not p.netloc or p.query or p.fragment:
        raise DeliveryRejected('Application URL must be https')
    return app_url.rstrip('/') + path


def render(kind, message, app_url):
    """Subject, short text and link for one notification; never the rule text."""
    what = f"{message['topic']}: {message['label']}"
    verb = {'new': 'New rule', 'retired': 'Rule retired'}.get(message['kind'], 'Rule changed')
    from ruleledger.domain.dates import day_label
    when = day_label(message.get('effective_to' if message['kind'] == 'retired' else 'effective_from'))
    subject = f'{verb} - {what}'[:150]
    if message['kind'] == 'retired':
        lines = [f'{verb}: {what}, no longer applies from {when}.']
    else:
        lines = [f'{verb}: {what}, effective {when}.' if when else f'{verb}: {what}.']
    if message.get('risk') == 'high':
        lines.append('This is a high-risk topic; please read and acknowledge it.')
    if kind == 'recall':
        lines.append('An answer you received recently relied on the earlier rule.')
    link = _app_link(app_url, '/changes/' + quote(message['change_id'], safe=''))
    lines.append(f'Open in Ruleledger: {link}')
    return dict(subject=re.sub(r'[\r\n]+', ' ', subject), text='\n'.join(lines), link=link, preview=lines[0][:150])


def _target(connection, organization_id, workspace_id, principal):
    row = connection.execute('''SELECT p.mode,p.channel FROM notification_preferences p
        WHERE p.organization_id=%s AND p.workspace_id=%s AND p.principal_id=%s''', (organization_id, workspace_id, principal)).fetchone()
    mode, channel = row if row else ('immediate', 'email')
    if mode == 'in_app':
        return mode, channel, None
    address = connection.execute('''SELECT address FROM principal_contacts WHERE organization_id=%s AND principal_id=%s AND channel=%s AND active''',
                                 (organization_id, principal, channel)).fetchone()
    return mode, channel, address[0] if address else None


def deliver_notifications(connection, organization_id, *, senders, app_url, limit=50):
    """Immediate delivery through the person's chosen channel; 'in_app' and people without a contact
    on that channel are settled as in-app only (still listed in the app, nothing sent outside)."""
    def send(principal, kind, message):
        workspace_id = connection.execute('SELECT workspace_id FROM change_fanout WHERE organization_id=%s AND publication_id=%s',
                                          (organization_id, message['change_id'])).fetchone()[0]
        mode, channel, address = _target(connection, organization_id, workspace_id, principal)
        if mode == 'in_app' or address is None or channel not in senders:
            return 'in-app'
        content = render(kind, message, app_url)
        senders[channel].send(address, **content)
        return channel
    return changes.deliver(connection, organization_id, send, limit=limit)


def deliver_proposal_updates(connection, organization_id, *, senders, app_url, limit=50):
    """Updates to proposers (M53), through the same channel and preference as change notifications."""
    from ruleledger.persistence import proposal_updates

    def send(scope, principal, content):
        mode, channel, address = _target(connection, scope[0], scope[1], principal)
        if mode == 'in_app' or address is None or channel not in senders:
            return 'in-app'
        senders[channel].send(address, **proposal_updates.render(content, app_url))
        return channel
    return proposal_updates.deliver(connection, organization_id, send, limit=limit)


def send_digests(connection, organization_id, *, senders, app_url, now=None, limit=50):
    """One message per person in digest mode per day: all their pending notifications, re-checked now."""
    sent = 0
    with connection.cursor() as cur:
        cur.execute('''SELECT p.workspace_id,p.principal_id,p.channel FROM notification_preferences p
            WHERE p.organization_id=%s AND p.mode='daily_digest' AND (p.last_digest_at IS NULL OR p.last_digest_at<coalesce(%s,clock_timestamp())-%s)
              AND (EXISTS (SELECT 1 FROM notifications n WHERE (n.organization_id,n.workspace_id,n.principal_id)=(p.organization_id,p.workspace_id,p.principal_id)
                AND n.status='pending') OR EXISTS (SELECT 1 FROM proposal_updates u
                WHERE (u.organization_id,u.workspace_id,u.principal_id)=(p.organization_id,p.workspace_id,p.principal_id) AND u.status='pending'))
              ORDER BY p.principal_id LIMIT %s''', (organization_id, now, DIGEST_EVERY, limit))
        due = cur.fetchall()
    for workspace_id, principal, channel in due:
        scope = (organization_id, workspace_id)
        with connection.transaction(), connection.cursor() as cur:
            cur.execute('''SELECT id,kind,publication_id,answer_job_id FROM notifications WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s
                AND status='pending' ORDER BY created_at,id FOR UPDATE SKIP LOCKED''', (*scope, principal))
            pending = cur.fetchall()
            items, settled, suppressed = [], [], []
            for nid, kind, pid, job in pending:
                change = changes._change(cur, scope, pid)
                if change is None or not changes._active(cur, scope, principal) or not changes._readable(cur, organization_id, principal, change['version_id']):
                    suppressed.append(nid)
                    continue
                message = json.loads(json.dumps(changes._visible(cur, scope, principal, change), default=str))
                items.append(render(kind, message, app_url))
                settled.append(nid)
            for nid in suppressed:
                cur.execute("UPDATE notifications SET status='suppressed',settled_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND id=%s", (*scope, nid))
            from ruleledger.persistence import proposal_updates
            updates, update_ids = [], []
            for uid, content in proposal_updates.pending_for_digest(cur, scope, principal):
                if content is None:
                    cur.execute("UPDATE proposal_updates SET status='suppressed',settled_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND id=%s",
                                (*scope, uid))
                    continue
                updates.append(proposal_updates.render(content, app_url))
                update_ids.append(uid)
            address = cur.execute('SELECT address FROM principal_contacts WHERE organization_id=%s AND principal_id=%s AND channel=%s AND active',
                                  (organization_id, principal, channel)).fetchone()
            via = 'in-app'
            if (items or updates) and address and channel in senders:
                shown = items[:DIGEST_MAX_ITEMS]
                more = len(items) - len(shown)
                parts = [i['text'] for i in shown] + ([f'…and {more} more in Ruleledger: {_app_link(app_url, "/changes")}'] if more else [])
                if updates:  # what happened to what they proposed, after the rule changes
                    parts.append('What happened to what you sent:\n' + '\n'.join(u['preview'] for u in updates[:DIGEST_MAX_ITEMS])
                                 + f'\nOpen in Ruleledger: {updates[0]["link"]}')
                counts = [f'{len(items)} rule change(s)'] * bool(items) + [f'{len(updates)} update(s) on what you sent'] * bool(updates)
                summary = ' and '.join(counts) + (' for you' if not updates else '')
                senders[channel].send(address[0], subject=f'Ruleledger: {summary}', text='\n\n'.join(parts),
                                      link=_app_link(app_url, '/changes' if items else proposal_updates.DIGEST_LINK), preview=summary)
                via = f'{channel}-digest'
            for nid in settled:
                cur.execute("UPDATE notifications SET status='sent',channel=%s,settled_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND id=%s",
                            (via, *scope, nid))
            for uid in update_ids:
                cur.execute("UPDATE proposal_updates SET status='sent',channel=%s,settled_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND id=%s",
                            (via, *scope, uid))
            cur.execute('UPDATE notification_preferences SET last_digest_at=coalesce(%s,clock_timestamp()) WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s',
                        (now, *scope, principal))
            sent += bool(items or updates)
    return sent


_INK, _MUTED, _GREEN, _PAPER, _LINE = '#17201c', '#4e5e57', '#1e5b4f', '#f4f7f5', '#d7e0db'


def email_html(subject: str, text: str, link: str) -> str:
    """The same message as the text part, in Ruleledger's ledger style. Everything is escaped; the only link is `link`
    (built from the configured https application URL), shown as one button; no images, scripts or remote content."""
    from html import escape
    paragraphs = [f'<p style="margin:0 0 14px;font:15px/1.6 Georgia,serif;color:{_INK}">{escape(line)}</p>'
                  for line in text.split('\n') if line.strip() and link not in line]  # the link line becomes the button
    button = (f'<a href="{escape(link, quote=True)}" style="display:inline-block;background:{_GREEN};color:#ffffff;text-decoration:none;'
              f'font:600 14px/1 Arial,sans-serif;padding:12px 18px;border-radius:6px">Open in Ruleledger</a>')
    return (f'<!doctype html><html><body style="margin:0;background:{_PAPER};padding:24px 12px">'
            f'<table role="presentation" width="100%" style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid {_LINE};border-radius:8px">'
            f'<tr><td style="padding:20px 24px;border-bottom:1px solid {_LINE};font:600 18px Georgia,serif;color:{_INK}">'
            f'<span style="display:inline-block;width:14px;height:14px;background:{_GREEN};border-radius:3px;margin-right:8px;vertical-align:-1px"></span>'
            f'Ruleledger</td></tr><tr><td style="padding:24px 24px 8px"><h1 style="margin:0 0 16px;font:600 20px/1.3 Georgia,serif;color:{_INK}">'
            f'{escape(subject)}</h1>' + ''.join(paragraphs) + f'<p style="margin:8px 0 20px">{button}</p></td></tr>'
            f'<tr><td style="padding:14px 24px;border-top:1px solid {_LINE};font:12px/1.5 Arial,sans-serif;color:{_MUTED}">'
            'This message never contains the rule text; open Ruleledger to read it with its sources.</td></tr></table></body></html>')


class EmailSender:
    """Amazon SES v2: a plain-text part and the same message as escaped HTML; the subject cannot carry header injection."""

    def __init__(self, *, client, from_address, enabled=False):
        if enabled is not True or not EMAIL.fullmatch(from_address or ''):
            raise DeliveryRejected('E-mail delivery disabled')
        self._client, self._from = client, from_address

    def send(self, address, *, subject, text, link, preview):
        address = _validate_address('email', address)
        if '\n' in subject or '\r' in subject or len(text) > 20000:
            raise DeliveryRejected('Invalid message')
        self._client.send_email(FromEmailAddress=self._from, Destination={'ToAddresses': [address]},
                                Content={'Simple': {'Subject': {'Data': subject, 'Charset': 'UTF-8'},
                                                    'Body': {'Text': {'Data': text, 'Charset': 'UTF-8'},
                                                             'Html': {'Data': email_html(subject, text, link), 'Charset': 'UTF-8'}}}})


class TeamsActivitySender:
    """Graph activity-feed notification. The `ruleChanged` activity type must be declared in the
    Ruleledger Teams app manifest (M7); the app is expected to be installed for the recipient."""

    ACTIVITY_TYPE = 'ruleChanged'

    def __init__(self, *, token_source, request=None, enabled=False):
        if enabled is not True:
            raise DeliveryRejected('Teams delivery disabled')
        from ruleledger.ingestion.microsoft_transport import https_request
        self._token_source, self._request = token_source, request or https_request

    def send(self, address, *, subject, text, link, preview):
        from ruleledger.ingestion.microsoft_drive import GraphError
        from ruleledger.ingestion.microsoft_transport import _call
        user = _validate_address('teams', address)
        token = self._token_source.token()
        if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9._~+/=-]{1,16384}', token):
            raise DeliveryRejected('Invalid application token')
        body = {'topic': {'source': 'text', 'value': subject[:100], 'webUrl': link}, 'activityType': self.ACTIVITY_TYPE,
                'previewText': {'content': preview[:150]}, 'templateParameters': [{'name': 'topic', 'value': subject[:100]}]}
        result = _call(self._request, 'POST', f'https://graph.microsoft.com/v1.0/users/{user}/teamwork/sendActivityNotification',
                       headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json', 'Accept': 'application/json'},
                       body=json.dumps(body).encode(), max_bytes=65536)
        if result.status not in (200, 202, 204):
            raise GraphError(result.status, result.retry_after)
