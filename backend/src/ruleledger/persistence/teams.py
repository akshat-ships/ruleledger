"""Teams bot persistence: where to reply, and the worker stage that sends finished answers.

The bot API queues a reply target next to the answer job (answer role, the asker's own rows only).
The worker sends it once the job has finished, re-reading the answer through `get_result` under
the asker's identity, so Teams gets exactly what the web app would show at that moment: nothing if
access or the rules changed. Delivery is at-least-once (a crash between sending and recording can
repeat a message); a reply older than an hour is not sent.
"""

from __future__ import annotations

from datetime import timedelta
import logging
from urllib.parse import urlsplit

from ruleledger.domain import teams_cards
from ruleledger.persistence.answer_jobs import _idle, _principal, get_result
from ruleledger.persistence.authorization import IdentityReference

MAX_ATTEMPTS = 5
REPLY_TTL = timedelta(hours=1)
LEASE = timedelta(minutes=2)

log = logging.getLogger(__name__)


class TeamsRejected(ValueError):
    pass


def check_service_url(service_url: str, allowed_hosts: tuple[str, ...]) -> str:
    """Only Bot Connector hosts the deployment allows; never a URL an activity merely claims."""
    try:
        p = urlsplit(service_url)
    except (ValueError, AttributeError):
        raise TeamsRejected('Invalid service URL') from None
    if (p.scheme != 'https' or not p.hostname or p.port is not None or p.username or p.query or p.fragment
            or p.hostname not in allowed_hosts or len(service_url) > 300):
        raise TeamsRejected('Service URL not allowed')
    return f'https://{p.hostname}{p.path if p.path.endswith("/") else p.path + "/"}'


def queue_reply(connection, *, organization_id, workspace_id, identity, job_id, service_url, conversation_id, reply_to_id):
    """Answer role. Idempotent: Bot Framework retries the same activity, which maps to the same job."""
    _idle(connection)
    if not isinstance(conversation_id, str) or not 0 < len(conversation_id) <= 400 or (
            reply_to_id is not None and (not isinstance(reply_to_id, str) or not 0 < len(reply_to_id) <= 200)):
        raise TeamsRejected('Invalid conversation')
    with connection.transaction():
        principal = _principal(connection, organization_id, workspace_id, identity)
        if principal is None or not connection.execute(
                'SELECT 1 FROM answer_jobs WHERE organization_id=%s AND workspace_id=%s AND id=%s AND principal_id=%s AND issuer=%s AND subject=%s',
                (organization_id, workspace_id, job_id, principal, identity.issuer, identity.subject)).fetchone():
            raise TeamsRejected('Answer unavailable')
        connection.execute('''INSERT INTO teams_replies (organization_id,workspace_id,job_id,issuer,subject,service_url,conversation_id,reply_to_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (organization_id,job_id) DO NOTHING''',
            (organization_id, workspace_id, job_id, identity.issuer, identity.subject, service_url, conversation_id, reply_to_id))


def _claim(connection, organization_id, limit):
    """Lease due replies (attempts+1, available later) so a crash retries instead of losing them."""
    with connection.transaction():
        connection.execute('''UPDATE teams_replies SET status='failed',settled_at=clock_timestamp() WHERE organization_id=%s AND status='pending'
            AND attempts>=%s AND available_at<=clock_timestamp()''', (organization_id, MAX_ATTEMPTS))
        return connection.execute('''UPDATE teams_replies r SET attempts=r.attempts+1,available_at=clock_timestamp()+%s*power(2,r.attempts)
            FROM answer_jobs j WHERE (j.organization_id,j.id)=(r.organization_id,r.job_id)
              AND (r.organization_id,r.job_id) IN (
                SELECT r2.organization_id,r2.job_id FROM teams_replies r2 JOIN answer_jobs j2 ON (j2.organization_id,j2.id)=(r2.organization_id,r2.job_id)
                WHERE r2.organization_id=%s AND r2.status='pending' AND r2.available_at<=clock_timestamp() AND r2.attempts<%s
                  AND (j2.status IN ('answered','needs_review','failed') OR r2.created_at<clock_timestamp()-%s)
                ORDER BY r2.available_at LIMIT %s FOR UPDATE OF r2 SKIP LOCKED)
            RETURNING r.workspace_id,r.job_id,r.issuer,r.subject,r.service_url,r.conversation_id,r.reply_to_id,r.attempts,
                      j.status,r.created_at<clock_timestamp()-%s''',
            (LEASE, organization_id, MAX_ATTEMPTS, REPLY_TTL, limit, REPLY_TTL)).fetchall()


def _settle(connection, organization_id, job_id, status):
    connection.execute("UPDATE teams_replies SET status=%s,settled_at=clock_timestamp() WHERE organization_id=%s AND job_id=%s AND status='pending'",
                       (status, organization_id, job_id))


def _reviewers(connection, organization_id, workspace_id, identity):
    asker = _principal(connection, organization_id, workspace_id, identity)
    rows = connection.execute('''SELECT m.principal_id,m.role FROM workspace_memberships m
        JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
        WHERE m.organization_id=%s AND m.workspace_id=%s AND m.active AND p.active AND m.role IN ('owner','reviewer') AND m.principal_id<>%s
        ORDER BY m.principal_id LIMIT 20''', (organization_id, workspace_id, asker or '')).fetchall()
    from ruleledger.persistence.people import profiles
    with connection.cursor() as cur:
        known = profiles(cur, organization_id, [r[0] for r in rows])
    # Experts are offered by name and department (M52); the principal ID stays the value sent back.
    return [{'reviewer_id': p, 'role': role, 'name': (known.get(p) or {}).get('name'), 'department': (known.get(p) or {}).get('department')}
            for p, role in rows]


def render(connection, organization_id, row, *, app_url, detail):
    workspace_id, job_id, issuer, subject, *_rest, job_status, expired = row
    identity = IdentityReference(issuer, subject)
    if job_status not in ('answered', 'needs_review', 'failed'):
        return ('expired', teams_cards.text_activity(teams_cards.EXPIRED)) if expired else (None, None)
    if job_status == 'failed':
        return 'sent', teams_cards.text_activity(teams_cards.FAILED)
    result = get_result(connection, organization_id=organization_id, workspace_id=workspace_id, identity=identity, job_id=job_id)
    if result is None or result.get('status') not in ('answered', 'needs_review'):
        return 'sent', teams_cards.text_activity(teams_cards.UNAVAILABLE)
    if result['status'] == 'needs_review':
        return 'sent', teams_cards.not_covered_activity(result['not_covered'], job_id=job_id, app_url=app_url,
                                                        reviewers=_reviewers(connection, organization_id, workspace_id, identity))
    return 'sent', teams_cards.answer_activity(result['answer']['card'], job_id=job_id, app_url=app_url, detail=detail)


def send_replies(connection, organization_id, *, client, app_url, detail, limit=10):
    """Worker stage. Returns how many replies were settled."""
    _idle(connection)
    settled = 0
    for row in _claim(connection, organization_id, limit):
        job_id, service_url, conversation_id, reply_to_id, attempts = row[1], row[4], row[5], row[6], row[7]
        try:
            status, activity = render(connection, organization_id, row, app_url=app_url, detail=detail)
            if status is None:
                continue
            client.send(service_url, conversation_id, activity, reply_to_id=reply_to_id)
        except Exception:
            log.warning('Teams reply failed (attempt %s)', attempts)  # never log the answer or the conversation
            if attempts >= MAX_ATTEMPTS:
                with connection.transaction():
                    _settle(connection, organization_id, job_id, 'failed')
                settled += 1
            continue
        with connection.transaction():
            _settle(connection, organization_id, job_id, status)
        settled += 1
    return settled
