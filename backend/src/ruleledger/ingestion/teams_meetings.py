"""Reading one meeting's transcript with the consent that meeting gave the app (M45, ADR-118).

When the Teams app is added to a meeting, Teams grants it resource-specific consent for that meeting only
(`OnlineMeeting.ReadBasic.Chat`, `OnlineMeetingTranscript.Read.Chat`). After the meeting:

1. Teams' meeting details (Bot Connector `v1/meetings/{id}`, with the bot's token) say which online meeting it was in
   Graph (`msGraphResourceId`) and who organised it;
2. Graph lists that meeting's transcripts and returns the newest as WebVTT, with an application token for the same
   app, through a reader confined to that one meeting's transcript paths.

No transcript yet returns None (the worker tries again later); anything else raises. Not run against a real tenant.
"""

from __future__ import annotations

import re
from urllib.parse import quote
from uuid import UUID

from ruleledger.ingestion.blocks import MAX_PAYLOAD
from ruleledger.ingestion.microsoft_drive import GraphError

GRAPH = 'https://graph.microsoft.com'
_GRAPH_ID = re.compile(r'[A-Za-z0-9_=+/-]{8,500}')


class MeetingUnavailable(RuntimeError):
    pass


class MeetingTranscriptReader:
    def __init__(self, *, bot_client, graph_token_source, request=None, enabled=False):
        if enabled is not True:
            raise MeetingUnavailable('Meeting transcripts disabled')
        self._bot, self._tokens, self._request = bot_client, graph_token_source, request

    def _graph(self, organizer, meeting):
        from ruleledger.ingestion.microsoft_transport import ScopedGraphReader, https_request
        prefix = f'/v1.0/users/{organizer}/onlineMeetings/{meeting}/transcripts'
        return ScopedGraphReader(prefixes=(prefix,), token_source=self._tokens, enabled=True, request=self._request or https_request), GRAPH + prefix

    def details(self, service_url, meeting_id) -> tuple[str, str, str | None]:
        """(organizer object ID, Graph online-meeting ID, title) from Teams' meeting details."""
        data = self._bot.get_json(service_url, 'v1/meetings/' + quote(meeting_id, safe=''))
        details = data.get('details') if isinstance(data.get('details'), dict) else {}
        organizer = data.get('organizer') if isinstance(data.get('organizer'), dict) else {}
        try:
            organizer_id = str(UUID(organizer.get('aadObjectId')))
        except (ValueError, TypeError, AttributeError):
            raise MeetingUnavailable('Meeting organizer unavailable') from None
        graph_id = details.get('msGraphResourceId')
        if not isinstance(graph_id, str) or not _GRAPH_ID.fullmatch(graph_id):
            raise MeetingUnavailable('Online meeting unavailable')
        title = details.get('title') if isinstance(details.get('title'), str) else None
        return organizer_id, graph_id, title

    def transcript(self, service_url, meeting_id):
        """(title, WebVTT bytes) of the meeting's newest transcript, or None if there is none yet."""
        organizer, graph_id, title = self.details(service_url, meeting_id)
        reader, base = self._graph(organizer, quote(graph_id, safe='=+-_'))
        try:
            listing = reader.get_json(base)
        except GraphError as exc:
            if exc.status == 404:
                return None
            raise MeetingUnavailable('Transcripts unavailable') from None
        items = [t for t in listing.get('value', []) if isinstance(t, dict) and isinstance(t.get('id'), str) and _GRAPH_ID.fullmatch(t['id'])]
        if not items:
            return None
        newest = max(items, key=lambda t: str(t.get('createdDateTime') or ''))
        try:
            vtt = reader.download(f"{base}/{quote(newest['id'], safe='=+-_')}/content?$format=text/vtt", max_bytes=MAX_PAYLOAD, accept='text/vtt')
        except GraphError as exc:
            if exc.status == 404:
                return None
            raise MeetingUnavailable('Transcript unavailable') from None
        if not isinstance(vtt, bytes) or not vtt.strip():
            return None
        return title, vtt


def meeting_reader(*, bot_client, app_id: str, tenant_id: str, secret_provider, request=None) -> MeetingTranscriptReader:
    """For deployment code: the reader for `WorkerConfig(meeting_reader=...)`. The Teams app's own Entra app reads Graph,
    so only meetings that granted it resource-specific consent can be read. No network until the first meeting ends."""
    from ruleledger.ingestion.microsoft_transport import EntraApplicationToken, https_request
    tokens = EntraApplicationToken(tenant_id=tenant_id, client_id=app_id, secret_provider=secret_provider, enabled=True,
                                   request=request or https_request, scope='https://graph.microsoft.com/.default')
    return MeetingTranscriptReader(bot_client=bot_client, graph_token_source=tokens, request=request, enabled=True)
