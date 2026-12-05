"""Teams bot endpoint: one-to-one chats, and channels of teams it is installed in.

Channels (M10e): with resource-specific consent the bot sees every channel message. It keeps none of it and never
answers there (a channel can include people who may not see a rule); a message in a connected channel only makes
the connector fetch that thread now, through Graph, with its own access proof. Mentioning the bot in a channel gets
a pointer to the private chat.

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
from ruleledger.persistence import teams_channels
from ruleledger.persistence.teams_channels import teams_issuer
from ruleledger.persistence import approval_delivery
from ruleledger.persistence.approval_chains import ChainUnavailable
from ruleledger.persistence.answer_jobs import JobUnavailable, QueueLimit, RequestConflict, record_feedback, submit
from ruleledger.persistence.authorization import IdentityReference
from ruleledger.persistence.human_review import escalate_question
from ruleledger.persistence.publication import PublicationRejected

MAX_BODY = 64_000
log = logging.getLogger('ruleledger.teams')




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

    def handle_vote(activity, identity, value):
        candidate, step, marker, approve = value.get('candidate_id'), value.get('step'), value.get('marker'), value.get('approve')
        rationale = value.get('rationale')
        if not all(isinstance(v, str) and 0 < len(v) <= 200 for v in (candidate, step)) or not isinstance(marker, str) \
                or not re.fullmatch(r'[0-9a-f]{64}', marker) or type(approve) is not bool:
            return reply(activity, teams_cards.text_activity(teams_cards.UNAVAILABLE))
        if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000:
            return reply(activity, teams_cards.text_activity('Please give a reason, then press Approve or Reject again.'))
        try:
            with governance_connection_factory(settings) as conn:
                status = approval_delivery.card_vote(conn, organization_id=org, workspace_id=workspace, identity=identity, candidate_id=candidate,
                                                     step=step, marker=marker, approve=approve, rationale=rationale)
        except ChainUnavailable as exc:
            return reply(activity, teams_cards.text_activity(str(exc)[:300]))
        except (PublicationRejected, ValueError):
            return reply(activity, teams_cards.text_activity("I couldn't record that. Open the change in Ruleledger."))
        if not approve:
            done = 'Rejected. The change will not be published.'
        elif status == 'approved':
            done = 'Approved. Every step has now agreed; the final reviewer can publish it.'
        else:
            done = 'Approved. The change moves on once the other approvals are in.'
        return reply(activity, teams_cards.text_activity(done))

    def handle_channel(activity, conversation):
        """A channel message: signal the connector if the channel is connected; answer a mention with a pointer."""
        data = activity.get('channelData') if isinstance(activity.get('channelData'), dict) else {}
        team = (data.get('team') or {}).get('aadGroupId') if isinstance(data.get('team'), dict) else None
        channel = (data.get('channel') or {}).get('id') if isinstance(data.get('channel'), dict) else None
        match = re.fullmatch(r'(19:[^;]{1,300});messageid=([0-9]{1,32})', conversation.get('id') or '')
        if activity.get('type') != 'message' or match is None or match.group(1) != channel:
            return
        root = match.group(2)
        try:
            with governance_connection_factory(settings) as conn:
                teams_channels.signal_channel_message(conn, organization_id=org, team_id=team, channel=channel, root_message_id=root,
                                                      reply=activity.get('id') != root)
        except Exception:
            log.warning('Teams channel signal could not be recorded')  # never log content or identifiers
        recipient = (activity.get('recipient') or {}).get('id')
        mentioned = any(isinstance(e, dict) and e.get('type') == 'mention' and isinstance(e.get('mentioned'), dict)
                        and e['mentioned'].get('id') == recipient for e in (activity.get('entities') or []))
        if mentioned:
            reply(activity, teams_cards.text_activity(teams_cards.CHANNEL_HELP))

    def handle_action(activity, identity, value):
        if value.get('action') == 'approval_vote':
            return handle_vote(activity, identity, value)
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

    def remember(activity, identity, conversation):
        """Where this person's chat with the bot is, so approval cards can reach them (their own row only)."""
        try:
            with answer_connection_factory(settings, identity, write=True) as conn:
                teams_channels.remember_conversation(conn, organization_id=org, workspace_id=workspace, identity=identity, service_url=activity['serviceUrl'],
                                                     conversation_id=conversation['id'])
        except Exception:
            log.info('Teams chat address not recorded')  # an unlinked person, or the store is down: answering still works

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
                or conversation.get('conversationType') not in ('personal', 'channel') or not isinstance(conversation.get('id'), str) \
                or not isinstance(activity.get('id'), str) or not 0 < len(activity['id']) <= 200:
            return Response(status_code=403)  # one-to-one chats and channels from our tenant only
        if conversation['conversationType'] == 'channel':
            handle_channel(activity, conversation)
            return Response(status_code=200)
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
        remember(activity, identity, conversation)
        if isinstance(value, dict) and value.get('action') in ('feedback', 'escalate', 'approval_vote'):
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
