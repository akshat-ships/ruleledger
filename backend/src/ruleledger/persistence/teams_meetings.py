"""Meetings Ruleledger was added to, and their transcripts as submissions (M45, ADR-118).

A linked workspace member adds the Teams app to one meeting. Teams grants the app resource-specific consent for that
meeting's chat only. When Teams says the meeting ended, the worker asks Teams which online meeting it was and reads
its transcript with that consent, then files the WebVTT as a `meeting_transcript` submission: the process owner takes
it in (screening, triage, extraction, review) or not, exactly like a message sent from Teams. Transcripts usually
appear a few minutes after the meeting; the worker retries with growing waits and gives up after six hours.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.publication import PublicationRejected

GIVE_UP_AFTER = timedelta(hours=6)
FIRST_TRY = timedelta(minutes=10)
MAX_VTT = 1_500_000  # characters of WebVTT kept; a long meeting still fits the 2 MB submission limit


def _now():
    return datetime.now(timezone.utc)


def record_install(connection, *, organization_id, workspace_id, identity, chat_id, meeting_id, service_url) -> bool:
    """The app was added to a meeting by this person. Only a linked member can start reading a meeting.

    Returns True when recorded (or already recorded); raises PublicationRejected for anyone else."""
    for value, limit in ((chat_id, 300), (meeting_id, 500), (service_url, 300)):
        if not isinstance(value, str) or not 0 < len(value) <= limit:
            raise PublicationRejected('Invalid meeting reference')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        installer = workspace_actor(cur, scope, identity, ('employee', 'reviewer', 'owner'))
        cur.execute('''INSERT INTO teams_meetings (organization_id,workspace_id,chat_id,meeting_id,service_url,installed_by)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (organization_id,chat_id) DO NOTHING''',
                    (*scope, chat_id, meeting_id, service_url, installer))
    return True


def record_end(connection, *, organization_id, chat_id, title=None, now=None) -> bool:
    """Teams said the meeting ended: fetch its transcript after a short wait. Unknown chats are ignored."""
    now = now or _now()
    title = title.strip()[:200] if isinstance(title, str) and title.strip() else None
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('''UPDATE teams_meetings SET status='ended',ended_at=%s,title=coalesce(%s,title),next_try_at=%s
            WHERE organization_id=%s AND chat_id=%s AND status IN ('installed','ended')''',
                    (now, title, now + FIRST_TRY, organization_id, chat_id))
        return cur.rowcount == 1


def record_removed(connection, *, organization_id, chat_id) -> bool:
    """The app was removed from the meeting before its transcript was read: nothing more is read."""
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('''UPDATE teams_meetings SET status='removed',next_try_at=NULL
            WHERE organization_id=%s AND chat_id=%s AND status IN ('installed','ended')''', (organization_id, chat_id))
        return cur.rowcount == 1


def due(connection, *, organization_id, now=None, limit=10) -> list[dict]:
    now = now or _now()
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('''SELECT workspace_id,chat_id,meeting_id,service_url,installed_by,title,ended_at,attempts FROM teams_meetings
            WHERE organization_id=%s AND status='ended' AND next_try_at<=%s ORDER BY next_try_at LIMIT %s''', (organization_id, now, limit))
        keys = ('workspace_id', 'chat_id', 'meeting_id', 'service_url', 'installed_by', 'title', 'ended_at', 'attempts')
        return [dict(zip(keys, row)) for row in cur.fetchall()]


def _later(cur, organization_id, chat_id, meeting, now, *, failed=False):
    """Try again with a growing wait, or stop after six hours."""
    attempts = meeting['attempts'] + 1
    if now - meeting['ended_at'] >= GIVE_UP_AFTER:
        cur.execute('''UPDATE teams_meetings SET status=%s,attempts=%s,next_try_at=NULL WHERE organization_id=%s AND chat_id=%s''',
                    ('failed' if failed else 'no_transcript', min(attempts, 100), organization_id, chat_id))
        return 'failed' if failed else 'no_transcript'
    wait = min(timedelta(minutes=10) * (2 ** min(attempts - 1, 4)), timedelta(hours=2))
    cur.execute('UPDATE teams_meetings SET attempts=%s,next_try_at=%s WHERE organization_id=%s AND chat_id=%s',
                (min(attempts, 100), now + wait, organization_id, chat_id))
    return 'retry'


def capture_due(connection, reader, *, organization_id, now=None, limit=10) -> dict:
    """Worker step: for each ended meeting that is due, read its transcript and file it, or try later. Returns counts.

    `reader.transcript(service_url, meeting_id)` returns (title, vtt) when a transcript exists, None when not yet, and
    raises for any other failure. Content is never logged."""
    now = now or _now()
    counts = {'captured': 0, 'retry': 0, 'no_transcript': 0, 'failed': 0}
    for meeting in due(connection, organization_id=organization_id, now=now, limit=limit):
        chat = meeting['chat_id']
        try:
            found = reader.transcript(meeting['service_url'], meeting['meeting_id'])
            failed = False
        except Exception:
            found, failed = None, True
        with connection.transaction(), connection.cursor() as cur:
            if found is None:
                counts[_later(cur, organization_id, chat, meeting, now, failed=failed)] += 1
                continue
            title, vtt = found
            title = (title or meeting['title'] or 'Teams meeting').strip()[:120]
            text = vtt.decode('utf-8', 'replace') if isinstance(vtt, bytes) else str(vtt)
            submission = 'mtg-' + sha256(f'{organization_id}\0{chat}'.encode()).hexdigest()[:32]
            payload = {'vtt': text[:MAX_VTT], 'truncated': len(text) > MAX_VTT, 'ended_at': meeting['ended_at'].isoformat()}
            cur.execute('''INSERT INTO knowledge_submissions (organization_id,workspace_id,id,kind,author_id,title,payload)
                VALUES (%s,%s,%s,'meeting_transcript',%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''',
                        (organization_id, meeting['workspace_id'], submission, meeting['installed_by'], f'Meeting: {title}'[:200],
                         json.dumps(payload, ensure_ascii=False)))
            cur.execute('''UPDATE teams_meetings SET status='captured',submission_id=%s,attempts=attempts+1,next_try_at=NULL
                WHERE organization_id=%s AND chat_id=%s''', (submission, organization_id, chat))
            counts['captured'] += 1
    return counts
