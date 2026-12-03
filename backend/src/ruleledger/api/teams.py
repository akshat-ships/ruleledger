"""Teams bot endpoint (personal chat only).

A message becomes an answer job for the sender's linked Ruleledger identity; the worker posts the
answer card when it is ready. Card buttons record feedback or send an uncovered question to an
expert (with the consent toggle on the card). The sender is identified by Microsoft's Entra
object ID in a verified Bot Connector activity from the configured tenant, mapped through an
identity binding under the issuer `urn:ruleledger:teams:<tenant-id>` that only an administrator
creates (`python -m ruleledger.admin link-teams`). An unlinked account learns nothing but that it
is not linked.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import html
import json
import logging
import re
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import Response

from ruleledger.domain import teams_cards
from ruleledger.ingestion.teams_bot import BotAuthDenied
from ruleledger.persistence import teams as teams_store
from ruleledger.persistence.answer_jobs import JobUnavailable, QueueLimit, RequestConflict, record_feedback, submit
from ruleledger.persistence.authorization import IdentityReference
from ruleledger.persistence.human_review import escalate_question
from ruleledger.persistence.publication import PublicationRejected

MAX_BODY = 64_000
log = logging.getLogger('ruleledger.teams')


def teams_issuer(tenant_id: str) -> str:
    return f'urn:ruleledger:teams:{UUID(tenant_id)}'


@dataclass(frozen=True)
class TeamsBinding:
    verifier: object   # BotTokenVerifier
    client: object     # BotConnectorClient


def _text(activity) -> str:
    raw = activity.get('text') if isinstance(activity.get('text'), str) else ''
    raw = re.sub(r'<at>.*?</at>', ' ', raw)          # mentions
    raw = html.unescape(re.sub(r'<[^>]+>', ' ', raw))  # Teams may send light HTML
    return re.sub(r'\s+', ' ', raw).strip()


def _asked_at(activity) -> datetime:
    """The activity's own timestamp, so a Bot Framework retry submits an identical question (same job)."""
    now = datetime.now(UTC)
    try:
        sent = datetime.fromisoformat(str(activity.get('timestamp')).replace('Z', '+00:00'))
    except ValueError:
        return now.replace(second=0, microsecond=0)
    if sent.tzinfo is None or abs((now - sent).total_seconds()) > 900:
        return now.replace(second=0, microsecond=0)
    return sent.astimezone(UTC)


def teams_router(settings, binding: TeamsBinding, *, answer_connection_factory, governance_connection_factory) -> APIRouter:
    router = APIRouter()
    tenant = str(UUID(settings.teams_tenant_id))
    issuer = teams_issuer(tenant)
    org, workspace = settings.organization_id, settings.teams_workspace_id

    def reply(activity, message):
        try:
            binding.client.send(activity['serviceUrl'], activity['conversation']['id'], message, reply_to_id=activity.get('id'))
        except Exception:
            log.warning('Teams reply could not be sent')  # never log content

    def handle_action(activity, identity, value):
        job_id = value.get('job_id')
        if not isinstance(job_id, str) or not 0 < len(job_id) <= 200:
            return reply(activity, teams_cards.text_activity(teams_cards.UNAVAILABLE))
        if value.get('action') == 'feedback':
            helpful = value.get('helpful')
            if type(helpful) is not bool:
                return None
            try:
                with answer_connection_factory(settings, identity, write=True) as conn:
                    record_feedback(conn, organization_id=org, workspace_id=workspace, identity=identity, job_id=job_id, helpful=helpful, channel='teams')
            except (JobUnavailable, ValueError):
                return reply(activity, teams_cards.text_activity(teams_cards.UNAVAILABLE))
            return reply(activity, teams_cards.text_activity('Thanks, noted.' if helpful else
                                                             "Thanks for telling me. The process owner sees answers marked 'Not right'."))
        reviewer = value.get('reviewer_id')
        if value.get('consent') != 'true':
            return reply(activity, teams_cards.text_activity("To send it, switch on 'Share my question with them' and press Ask the expert again."))
        if not isinstance(reviewer, str) or not 0 < len(reviewer) <= 200:
            return reply(activity, teams_cards.text_activity('Choose an expert first.'))
        try:
            with governance_connection_factory(settings) as conn:
                escalate_question(conn, organization_id=org, workspace_id=workspace, identity=identity, job_id=job_id, reviewer_id=reviewer, consent=True)
        except (PublicationRejected, ValueError):
            return reply(activity, teams_cards.text_activity("I couldn't send that. It may already be with an expert, or they can't take it."))
        return reply(activity, teams_cards.text_activity(
            f"Sent to {reviewer}. Their answer goes to the process owner for review before it becomes a rule; you can follow it under Capture in Ruleledger."))

    @router.post('/teams/messages')
    async def messages(request: Request):
        raw = await request.body()
        if len(raw) > MAX_BODY:
            return Response(status_code=413)
        try:
            activity = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return Response(status_code=400)
        if not isinstance(activity, dict):
            return Response(status_code=400)
        try:
            binding.verifier.verify(request.headers.get('authorization'), activity)
        except BotAuthDenied as denied:
            return Response(status_code=denied.status)
        conversation = activity.get('conversation') if isinstance(activity.get('conversation'), dict) else {}
        sender = activity.get('from') if isinstance(activity.get('from'), dict) else {}
        channel_tenant = ((activity.get('channelData') or {}).get('tenant') or {}).get('id') if isinstance(activity.get('channelData'), dict) else None
        try:
            teams_store.check_service_url(activity.get('serviceUrl'), settings.teams_service_hosts)
            object_id = str(UUID(sender.get('aadObjectId')))
        except (teams_store.TeamsRejected, ValueError, TypeError, AttributeError):
            return Response(status_code=403)
        if conversation.get('tenantId', channel_tenant) != tenant or channel_tenant not in (None, tenant) \
                or conversation.get('conversationType') != 'personal' or not isinstance(conversation.get('id'), str) \
                or not isinstance(activity.get('id'), str) or not 0 < len(activity['id']) <= 200:
            return Response(status_code=403)  # only one-to-one chats from our tenant
        kind = activity.get('type')
        if kind == 'conversationUpdate':
            added = activity.get('membersAdded') or []
            recipient = (activity.get('recipient') or {}).get('id')
            if any(isinstance(m, dict) and m.get('id') == recipient for m in added):
                reply(activity, teams_cards.text_activity(teams_cards.HELP))
            return Response(status_code=200)
        if kind != 'message':
            return Response(status_code=200)
        identity = IdentityReference(issuer, object_id)
        value = activity.get('value')
        if isinstance(value, dict) and value.get('action') in ('feedback', 'escalate'):
            handle_action(activity, identity, value)
            return Response(status_code=200)
        question = _text(activity)
        if not question or question.casefold() in ('help', 'hi', 'hello', '?'):
            reply(activity, teams_cards.text_activity(teams_cards.HELP))
            return Response(status_code=200)
        if len(question) > 1000:
            reply(activity, teams_cards.text_activity('Please keep questions under 1,000 characters.'))
            return Response(status_code=200)
        now = _asked_at(activity)
        try:
            with answer_connection_factory(settings, identity, write=True) as conn:
                # The activity ID makes Bot Framework retries idempotent.
                job_id = submit(conn, organization_id=org, workspace_id=workspace, identity=identity, request_key='teams:' + activity['id'],
                                question=question, valid_at=now, known_at=now, context={})
                teams_store.queue_reply(conn, organization_id=org, workspace_id=workspace, identity=identity, job_id=job_id,
                                        service_url=activity['serviceUrl'], conversation_id=conversation['id'], reply_to_id=activity['id'])
        except JobUnavailable:
            reply(activity, teams_cards.text_activity(teams_cards.NOT_LINKED))
            return Response(status_code=200)
        except QueueLimit:
            reply(activity, teams_cards.text_activity(teams_cards.TOO_MANY))
            return Response(status_code=200)
        except RequestConflict:
            return Response(status_code=200)
        except Exception:
            log.warning('Teams question could not be queued')
            reply(activity, teams_cards.text_activity(teams_cards.FAILED))
            return Response(status_code=200)
        reply(activity, {'type': 'typing'})
        return Response(status_code=200)

    return router


def build_teams_binding(settings, *, secret_provider, request=None) -> TeamsBinding:
    """For deployment code: the verifier and client for `create_app(..., teams_binding=...)` from the Teams settings.

    `secret_provider` returns the bot app's client secret from the deployment's secret store; it is called only when a token is needed.
    """
    from ruleledger.ingestion.teams_bot import BotFrameworkKeys, BotTokenVerifier, bot_client
    extra = {'request': request} if request is not None else {}
    verifier = BotTokenVerifier(app_id=settings.teams_bot_app_id, keys=BotFrameworkKeys(**extra))
    client = bot_client(app_id=settings.teams_bot_app_id, tenant_id=settings.teams_tenant_id, secret_provider=secret_provider,
                        allowed_hosts=settings.teams_service_hosts, **extra)
    return TeamsBinding(verifier, client)
