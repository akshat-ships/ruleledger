"""Slack Events API endpoint (M13): a message in a connected channel makes the connector fetch that thread now.

Every request is checked with Slack's signing secret (HMAC-SHA256 over "v0:<timestamp>:<body>", at most five
minutes old) before anything is read. The event is only a signal: nothing from it is stored or logged, and the
thread is then fetched through the Web API with the channel's current membership as its access proof. Slack
expects an answer within three seconds and retries otherwise; the signal is one small update and is idempotent.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import logging
import time

from fastapi import APIRouter, Request, Response

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.slack import PROVIDER, channel_id, team_id, ts

log = logging.getLogger('ruleledger.slack')
MAX_BODY = 1_000_000
MAX_AGE = 300


@dataclass(frozen=True, slots=True)
class SlackBinding:
    signing_secret: object  # callable returning the app's signing secret from the deployment's secret store
    team: str


def verified(secret: str, timestamp: str | None, signature: str | None, body: bytes, now: float | None = None) -> bool:
    if not isinstance(secret, str) or len(secret) < 16 or not timestamp or not signature or not timestamp.isdigit():
        return False
    if abs((now if now is not None else time.time()) - int(timestamp)) > MAX_AGE:
        return False  # replayed or clock far off
    expected = 'v0=' + hmac.new(secret.encode(), b'v0:' + timestamp.encode() + b':' + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def thread_of(event: dict) -> tuple[str, str, bool] | None:
    """(channel, thread root, is a reply or edit) for message events; None for anything else."""
    if not isinstance(event, dict) or event.get('type') != 'message':
        return None
    subtype = event.get('subtype')
    message = event.get('message') if subtype == 'message_changed' else event.get('previous_message') if subtype == 'message_deleted' else event
    if not isinstance(message, dict) or subtype in ('channel_join', 'channel_leave', 'bot_message'):
        return None
    try:
        channel = channel_id(event.get('channel'))
        own = ts(message.get('ts'))
        root = ts(message['thread_ts']) if message.get('thread_ts') else own
    except (ConnectorRejected, KeyError):
        return None
    return channel, root, root != own or subtype in ('message_changed', 'message_deleted')


def slack_router(settings, binding: SlackBinding, *, governance_connection_factory) -> APIRouter:
    router = APIRouter()
    team = team_id(binding.team)

    @router.post('/slack/events')
    async def events(request: Request):
        body = await request.body()
        if len(body) > MAX_BODY:
            return Response(status_code=413)
        try:
            secret = binding.signing_secret()
        except Exception:
            log.warning('Slack signing secret unavailable')
            return Response(status_code=503)
        if not verified(secret, request.headers.get('x-slack-request-timestamp'), request.headers.get('x-slack-signature'), body):
            return Response(status_code=401)
        try:
            payload = json.loads(body)
        except ValueError:
            return Response(status_code=400)
        if not isinstance(payload, dict):
            return Response(status_code=400)
        if payload.get('type') == 'url_verification':
            challenge = payload.get('challenge')
            if not isinstance(challenge, str) or len(challenge) > 200:
                return Response(status_code=400)
            return {'challenge': challenge}
        if payload.get('type') != 'event_callback' or payload.get('team_id') != team:
            return Response(status_code=200)  # another workspace's events change nothing here
        found = thread_of(payload.get('event'))
        if found is None:
            return Response(status_code=200)
        channel, root, reply = found
        try:
            from ruleledger.persistence.connector_signals import signal
            with governance_connection_factory(settings) as conn:
                signal(conn, organization_id=settings.organization_id, provider=PROVIDER, collection_id=f'{team}!!{channel}',
                       resource_id=root, reply=reply)
        except Exception:
            log.warning('Slack signal could not be recorded')  # never the content or identifiers
        return Response(status_code=200)

    return router
