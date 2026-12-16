# ADR-118: Meeting transcripts with one meeting's consent

Status: accepted (M45, 2026-12-16)

## Context

Many rule changes are agreed out loud in meetings, such as a client call or a month-end review. Reading every meeting in
the tenant would need `OnlineMeetingTranscript.Read.All`, an admin decision most clients refuse, and it would mostly
bring in noise. The team that wants a meeting captured knows which meeting it is.

## Decision

- The Teams app declares the `groupChat` bot scope and two resource-specific permissions:
  `OnlineMeeting.ReadBasic.Chat` and `OnlineMeetingTranscript.Read.Chat`. Adding the app to a meeting grants
  them for that meeting only.
- Install (`conversationUpdate` with the bot in `membersAdded` and `channelData.meeting.id`) is recorded in
  `teams_meetings` only when the person who added it is linked to a workspace member. Ruleledger then posts one
  notice in the meeting chat, so attendees know their words will be read and reviewed. An unlinked install gets a
  refusal notice and nothing is recorded.
- `application/vnd.microsoft.meetingEnd` marks the meeting ended. Removing the bot stops it. Any other meeting-chat
  traffic gets 200 and is ignored: the bot never answers in meetings.
- The worker, at most once a minute, takes meetings that are due. It reads the meeting details through the Bot
  Connector (`v1/meetings/{id}`: the organiser and the Graph online-meeting ID), then lists that meeting's transcripts
  through a Graph reader confined to `/users/{organiser}/onlineMeetings/{id}/transcripts`, and downloads the newest
  as WebVTT.
  - No transcript yet: it retries every 10 minutes. After 6 hours the status becomes `no_transcript`, or `failed` if
    the last attempt errored.
- A transcript becomes a `meeting_transcript` submission (ID derived from the organisation and chat, so it's made
  once). It's authored by the person who installed the app, holds up to 1.5 MB of WebVTT, and is decided by the
  process owner like any submission. Accepting it quarantines it as `text/vtt`, so it's parsed with speakers and
  times and then passes screening, triage, extraction and review. Nothing in a transcript changes a rule by itself.
- The worker has INSERT-only access on `knowledge_submissions` (it can add one, never decide one) and SELECT/UPDATE
  on `teams_meetings`, all under the organisation fence.

## Consequences

- Only meetings someone chose are read, with notice to everyone in them. A transcript can contain personal or
  off-topic talk. It reaches only the process owner, and erasure applies as for every submission.
- Recordings, chat messages and meeting files are not read. Only the transcript is.
- Transcription has to be on. If it isn't, nothing arrives after 6 hours and the status says why.
- Not run against a real tenant yet. The Teams app is also not yet wired into the deployed API or worker
  entry points (a separate gap).
