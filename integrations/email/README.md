# Forwarding addresses: setup

Owners create addresses in Sources → Connections → Forwarding addresses. Clients CC or forward rule changes there.
This guide is for the administrator who connects a mail service.

## 1. Pick an inbound domain

Use a subdomain only for this, e.g. `in.ruleledger.example.com`, with its MX record pointing at your mail service
(Amazon SES inbound, Postmark inbound, Mailgun routes, or your own relay). Set:

```
RULELEDGER_INBOUND_EMAIL_DOMAIN=in.ruleledger.example.com
```

## 2. Forward each message to the API

For every message to `*@<inbound domain>`, POST the raw MIME (unchanged, as received) to `https://<api>/inbound-email`:

```
Content-Type: message/rfc822
X-Ruleledger-Recipient: <envelope recipient, lower case>
X-Ruleledger-Timestamp: <unix seconds>
X-Ruleledger-Signature: v1=<hex HMAC-SHA256(secret, "<timestamp>.<recipient>.<raw body>")>
```

The shared secret (at least 32 characters) lives in your secret store and is given to the API's
`InboundEmailBinding`. Requests older than five minutes are refused. Answers: `202 {"outcome": ...}` (accepted,
duplicate, sender_not_allowed, unauthenticated, address_disabled, malformed), `404` unknown address, `401` bad
signature, `503` retry later. SES does not post MIME itself: use an S3 action plus a small Lambda that reads the
object and posts it with these headers.

## 3. Tell the API which verdict to trust

The receiving service adds an `Authentication-Results` header with its own identifier (authserv-id), for example
`amazonses.com` or `mx.postmarkapp.com`. Configure that identifier as `authserv_id`. Only the topmost header with that
identifier is read; any `Authentication-Results` the sender wrote is ignored. Mail is kept only with `dmarc=pass`
from that header, from a sender domain the owner allowed.

## 4. Database role

The endpoint uses its own role with exactly the grants in `ruleledger.api.inbound_email` (`INSERT`, `UPDATE`,
`TABLES`, `EXECUTE`); `check_inbound_role` refuses to start otherwise. It never reads published rules.
