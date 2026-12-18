"""Expert capture: know-how interviews and expert replies to escalated questions.

An expert's reply is input, not a rule. Both a reply and a captured habit become a submission
that an owner accepts into the ordinary quarantine upload path (screening, second-person
release, ingestion, triage, extraction, review policy, publication) or rejects. Nothing written
here changes the knowledge base by itself. Ported from the legacy MVP (`app/capture/interview.py`).

Submissions are chat exports (application/json), so triage reads them like any message: a reply
carries the question as its thread context.
"""

import json
from uuid import uuid4

from ruleledger.persistence.audit import record as audit
from ruleledger.persistence.publication import PublicationRejected

QUESTIONS = (
    ('subject', 'About', 'Who or what is this about? A supplier, a client, a system, a kind of document...', True),
    ('habit', 'Habit', 'What do they do that a newcomer would not expect?', True),
    ('trigger', 'How to spot it', 'How do you spot it? What does it look like when it happens?', False),
    ('what_to_do', 'What to do', 'What should someone do when they see it?', True),
    ('evidence', 'How you know', 'How do you know, and since when? (an e-mail, an incident, years of practice...)', False),
)
MAX_ANSWER = 2000


def questions():
    return [dict(key=k, label=label, ask=ask, required=required) for k, label, ask, required in QUESTIONS]


def _text(value, limit, required=True):
    if value is None and not required:
        return ''
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()) \
            or any(ord(c) < 32 and c not in '\t\r\n' or ord(c) == 127 for c in value):
        raise PublicationRejected('Invalid text')
    return value.strip()


def _message(message_id, author, content, reply_to=None):
    item = {'id': message_id, 'from': {'user': {'displayName': author}}, 'body': {'contentType': 'text', 'content': content}}
    if reply_to:
        item['replyToId'] = reply_to
    return item


def capture_know_how(connection, *, organization_id, workspace_id, identity, answers):
    """Any member records a habit or workaround in five answers; returns the submission ID."""
    from ruleledger.persistence.human_review import _actor
    if not isinstance(answers, dict) or set(answers) - {k for k, *_ in QUESTIONS}:
        raise PublicationRejected('Unknown interview answers')
    values = {k: _text(answers.get(k), 200 if k == 'subject' else MAX_ANSWER, required) for k, _, _, required in QUESTIONS}
    content = '\n'.join(f'{label}: {values[k]}' for k, label, _, _ in QUESTIONS if values[k])
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        author = _actor(cur, scope, identity, ('employee', 'reviewer', 'owner'))
        submission = str(uuid4())
        payload = {'value': [_message('1', author, content)]}
        cur.execute('''INSERT INTO knowledge_submissions (organization_id,workspace_id,id,kind,author_id,title,payload)
            VALUES (%s,%s,%s,'know_how',%s,%s,%s::jsonb)''', (*scope, submission, author, f"Know-how: {values['subject']}"[:200], json.dumps(payload)))
        return submission


def forward_message(connection, *, organization_id, workspace_id, identity, request_key, author_name, sent_at, text, note, origin='Teams'):
    """A member sends a message they saw (in Teams) to Ruleledger, with a note on what it changes; returns the submission ID.

    The message keeps its author's display name and time, and the note follows as a reply, so triage reads it in context.
    `request_key` (the Teams activity ID) makes a resend of the same action return the same submission.
    """
    from hashlib import sha256
    from ruleledger.persistence.human_review import _actor
    text = _text(text, 4000)
    note = _text(note, 1000, required=False)
    author_name = _text(author_name, 200, required=False) or 'Someone'
    if not isinstance(request_key, str) or not 0 < len(request_key) <= 300 or not isinstance(sent_at, str) or len(sent_at) > 40:
        raise PublicationRejected('Invalid message reference')
    scope = (organization_id, workspace_id)
    submission = 'fwd-' + sha256(f'{organization_id}\0{workspace_id}\0{request_key}'.encode()).hexdigest()[:32]
    with connection.transaction(), connection.cursor() as cur:
        sender = _actor(cur, scope, identity, ('employee', 'reviewer', 'owner'))
        first = _message('1', author_name, text)
        if sent_at:
            first['createdDateTime'] = sent_at
        payload = {'value': [first] + ([_message('2', sender, note, reply_to='1')] if note else [])}
        summary = ' '.join(text.split())[:120]
        cur.execute('''INSERT INTO knowledge_submissions (organization_id,workspace_id,id,kind,author_id,title,payload)
            VALUES (%s,%s,%s,'forwarded_message',%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''',
                    (*scope, submission, sender, f'From {origin}: {summary}'[:200], json.dumps(payload)))
        return submission


def reply_to_question(connection, *, organization_id, workspace_id, identity, job_id, reply):
    """The assigned expert answers an escalated question; the review closes and the reply waits for an owner."""
    from ruleledger.persistence.human_review import _question
    reply = _text(reply, 4000)
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        question = _question(cur, scope, identity, job_id)[0]  # assigned to this expert, still pending, asker still active
        cur.execute('SELECT reviewer_id FROM question_reviews WHERE organization_id=%s AND workspace_id=%s AND job_id=%s', (*scope, job_id))
        expert = cur.fetchone()[0]
        submission = str(uuid4())
        payload = {'value': [_message('1', 'Question', question), _message('2', expert, reply, reply_to='1')]}
        cur.execute('''INSERT INTO knowledge_submissions (organization_id,workspace_id,id,kind,job_id,author_id,title,payload)
            VALUES (%s,%s,%s,'expert_reply',%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING RETURNING id''',
            (*scope, submission, job_id, expert, f'Expert reply: {question}'[:200], json.dumps(payload)))
        if cur.fetchone() is None:
            raise PublicationRejected('Question already answered')
        cur.execute('''UPDATE question_reviews SET status='resolved',resolution='Expert reply submitted for owner acceptance',resolved_at=clock_timestamp()
            WHERE organization_id=%s AND workspace_id=%s AND job_id=%s''', (*scope, job_id))
        return submission


def list_submissions(connection, *, organization_id, workspace_id, identity, status='pending'):
    from ruleledger.persistence.human_review import _actor
    if status not in ('pending', 'accepted', 'rejected'):
        raise ValueError('Invalid status')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        _actor(cur, scope, identity, ('owner',))
        cur.execute('''SELECT id,kind,job_id,author_id,title,payload,submitted_at,upload_id FROM knowledge_submissions
            WHERE organization_id=%s AND workspace_id=%s AND status=%s ORDER BY submitted_at,id LIMIT 200''', (*scope, status))
        from ruleledger.persistence.people import name_fields
        return name_fields(cur, organization_id, workspace_id, [dict(submission_id=i, kind=k, job_id=j, author_id=a, title=t, messages=_preview(k, p),
                           submitted_at=s, upload_id=u) for i, k, j, a, t, p, s, u in cur.fetchall()], 'author_id')


def _preview(kind, payload):
    """What the owner reads before deciding. A transcript shows its first turns, not all of it."""
    if kind != 'meeting_transcript' or 'vtt' not in payload:  # erased transcripts carry the erasure notice as a message
        return [m['body']['content'] for m in payload.get('value', [])]
    from ruleledger.ingestion.communications import parse_cues

    class Turns:
        def __init__(self):
            self.items = []

        def add(self, _kind, _locator, content):
            self.items.append(content)
    turns = Turns()
    parse_cues(payload.get('vtt', '').encode('utf-8'), turns)
    head = turns.items[:8]
    more = len(turns.items) - len(head)
    note = f'{len(turns.items)} turns' + (' (cut to the first 1.5 million characters)' if payload.get('truncated') else '')
    return [f'Transcript, {note}.'] + head + ([f'and {more} more turns'] if more > 0 else [])


def decide_submission(connection, *, organization_id, workspace_id, identity, submission_id, accept, rationale, object_store=None):
    """Owner acceptance puts the submission into quarantine as the owner's upload; rejection keeps it as a record."""
    from ruleledger.persistence.human_review import _actor
    from ruleledger.persistence.quarantine import submit_binary_upload
    if type(accept) is not bool:
        raise PublicationRejected('Explicit decision required')
    rationale = _text(rationale, 2000)
    scope = (organization_id, workspace_id)
    with connection.cursor() as cur:
        owner = _actor(cur, scope, identity, ('owner',))
        cur.execute('''SELECT title,payload,status,upload_id,kind FROM knowledge_submissions WHERE organization_id=%s AND workspace_id=%s AND id=%s''',
                    (*scope, submission_id))
        row = cur.fetchone()
    if row is None:
        raise PublicationRejected('Submission unavailable')
    title, payload, status, upload_id, kind = row
    if status != 'pending':
        if (status == 'accepted') == accept:
            return dict(status=status, upload_id=upload_id)  # idempotent repeat
        raise PublicationRejected('Submission already decided')
    upload = None
    if accept:
        # The upload's own request key makes a retry after a failure here idempotent.
        upload = submit_binary_upload(connection, organization_id=organization_id, workspace_id=workspace_id, identity=identity,
                                      title=title, **_as_upload(kind, payload),
                                      request_key='submission-' + submission_id.replace('-', '')[:100], authorized=True,
                                      object_store=object_store)['upload_id']
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('''UPDATE knowledge_submissions SET status=%s,upload_id=%s,decided_by=%s,decided_at=clock_timestamp(),rationale=%s
            WHERE organization_id=%s AND workspace_id=%s AND id=%s AND status='pending' RETURNING id''',
            ('accepted' if accept else 'rejected', upload, owner, rationale, *scope, submission_id))
        if cur.fetchone() is None:
            raise PublicationRejected('Submission already decided')
        audit(cur, scope, actor=owner, action='accept_submission' if accept else 'reject_submission', subject_type='knowledge_submission',
              subject_id=submission_id, upload_id=upload, rationale=rationale)
        from ruleledger.persistence import proposal_updates
        proposal_updates.submission_decided(cur, scope, submission_id, owner, accept)
    return dict(status='accepted' if accept else 'rejected', upload_id=upload)


def _as_upload(kind, payload):
    """A transcript goes in as WebVTT, so the transcript parser reads its cues; everything else as a chat export."""
    if kind == 'meeting_transcript':
        if not isinstance(payload.get('vtt'), str) or not payload['vtt'].strip():
            raise PublicationRejected('Submission unavailable')  # erased
        return dict(media_type='text/vtt', payload=payload['vtt'].encode('utf-8'))
    return dict(media_type='application/json', payload=json.dumps(payload, ensure_ascii=False).encode())


def my_escalations(connection, *, organization_id, workspace_id, identity):
    """The asker's escalated questions: who has them, and whether an expert replied and an owner took it in."""
    from ruleledger.persistence.human_review import _actor
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        me = _actor(cur, scope, identity, ('employee', 'reviewer', 'owner'))
        cur.execute('''SELECT j.id,j.question,q.reviewer_id,q.status,q.assigned_at,s.status FROM question_reviews q
            JOIN answer_jobs j ON (j.organization_id,j.workspace_id,j.id)=(q.organization_id,q.workspace_id,q.job_id)
            LEFT JOIN knowledge_submissions s ON (s.organization_id,s.workspace_id,s.kind,s.job_id)=(q.organization_id,q.workspace_id,'expert_reply',q.job_id)
            WHERE q.organization_id=%s AND q.workspace_id=%s AND j.principal_id=%s AND j.issuer=%s AND j.subject=%s
            ORDER BY q.assigned_at DESC LIMIT 100''', (*scope, me, identity.issuer, identity.subject))
        from ruleledger.persistence.people import name_fields
        return name_fields(cur, organization_id, workspace_id, [
            dict(job_id=j, question=question, expert_id=expert, review_status=status, escalated_at=at,
                 reply='none' if reply is None else {'pending': 'waiting for owner', 'accepted': 'being reviewed into the knowledge base',
                                                      'rejected': 'not taken in'}[reply])
            for j, question, expert, status, at, reply in cur.fetchall()], 'expert_id')
