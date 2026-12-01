"""Communication formats: HTML, e-mail, meeting transcripts and Teams chat exports.

Synthetic AP fixtures only. Ported behaviour from the legacy MVP's textual parsers and
Teams connector, on Ruleledger's canonical blocks.
"""

import json
import unittest

from ruleledger.ingestion.blocks import ParseReviewRequired
from ruleledger.ingestion.communications import CHAT_JSON, EML, HTML, SRT, VTT, signature_ok
from ruleledger.ingestion.documents import parse_document

EMAIL = b"""From: Priya Nair <priya.nair@example.com>
To: ap-team@example.com
Date: Mon, 16 Nov 2026 10:12:00 +0530
Subject: Northwind: bulk cement quantity tolerance now 5%
Message-ID: <synthetic-1@example.com>
Content-Type: text/plain; charset=utf-8

Team,

From 1 December 2026 the quantity tolerance for Northwind bulk cement is 5% of GRN quantity.

This replaces the 2% in the client memo.

Regards,
Priya
AP Lead, Northwind desk

On Fri, 13 Nov 2026 at 09:00, Ravi wrote:
> What tolerance do we use for Northwind cement?
"""

TEAMS = {
    "channel": "AP Northwind",
    "value": [
        {"id": "1", "messageType": "message", "createdDateTime": "2026-11-16T05:00:00Z",
         "from": {"user": {"displayName": "Ravi K"}},
         "body": {"contentType": "html", "content": "<p>Is the <b>MSME</b> payment run still Tuesday?</p>"}},
        {"id": "2", "replyToId": "1", "messageType": "message", "createdDateTime": "2026-11-16T05:03:00Z",
         "from": {"user": {"displayName": "Priya Nair"}},
         "body": {"contentType": "text", "content": "Tuesday and Friday from next week."}},
        {"id": "3", "messageType": "systemEventMessage", "body": {"content": "Priya added Ravi"}},
        {"id": "4", "messageType": "message", "deletedDateTime": "2026-11-16T06:00:00Z",
         "from": {"user": {"displayName": "Ravi K"}}, "body": {"content": "oops"}},
    ],
}

VTT_TEXT = b"""WEBVTT

1
00:00:05.000 --> 00:00:09.000
<v Priya Nair>Approval above ten lakh needs the finance controller.

2
00:00:09.500 --> 00:00:12.000
<v Priya Nair>Non-PO invoices also need the budget owner.

3
00:01:02.000 --> 00:01:05.000
<v Ravi K>Noted, I will update the checklist.
"""

SRT_TEXT = b"""1
00:00:01,000 --> 00:00:04,000
Priya: Duplicate check ignores slashes and leading zeros.

2
00:00:04,500 --> 00:00:06,000
Ravi: Understood.
"""

PAGE = b"""<!doctype html><html><head><title>AP policy</title><script>alert('x')</script></head>
<body><nav><a href="/">Home</a> | <a href="/hr">HR</a></nav>
<h1>Price tolerance</h1>
<p>Excess over PO price is allowed up to the <b>lower of 1%</b> of line value and &#8377;500.</p>
<ul><li>Applies to all clients</li><li>Except client memos</li></ul>
<table><tr><th>Client</th><th>Tolerance</th></tr><tr><td>Northwind</td><td>2%</td></tr></table>
<footer>Intranet footer</footer><style>p{color:red}</style></body></html>"""


def blocks(payload, media):
    return [(b.kind, b.locator, b.content) for b in parse_document(payload, media)]


class CommunicationParserTests(unittest.TestCase):
    def test_email_keeps_headers_and_new_text_only(self):
        out = blocks(EMAIL, EML)
        self.assertIn(('heading', 'header:subject', 'Subject: Northwind: bulk cement quantity tolerance now 5%'), out)
        self.assertIn(('header', 'header:from', 'From: Priya Nair <priya.nair@example.com>'), out)
        body = [c for k, loc, c in out if loc.startswith('body:')]
        self.assertEqual(body, ['Team,',
                                'From 1 December 2026 the quantity tolerance for Northwind bulk cement is 5% of GRN quantity.',
                                'This replaces the 2% in the client memo.'])
        self.assertFalse(any('Regards' in c or 'What tolerance' in c for _, _, c in out))  # signature and quote dropped

    def test_teams_export_skips_system_and_deleted_messages(self):
        out = blocks(json.dumps(TEAMS).encode(), CHAT_JSON)
        self.assertEqual(out, [
            ('turn', 'message:1@2026-11-16T05:00:00Z', 'Ravi K: Is the MSME payment run still Tuesday?'),
            ('turn', 'message:2@2026-11-16T05:03:00Z:reply-to:1', 'Priya Nair: Tuesday and Friday from next week.'),
        ])

    def test_non_chat_json_is_not_accepted(self):
        for payload in (b'{"config": {"a": 1}}', b'[1, 2]', b'{not json'):
            with self.subTest(payload=payload), self.assertRaises(ParseReviewRequired):
                parse_document(payload, CHAT_JSON)

    def test_vtt_merges_speaker_runs_with_start_time(self):
        self.assertEqual(blocks(VTT_TEXT, VTT), [
            ('turn', 'cue:1@00:00:05', 'Priya Nair: Approval above ten lakh needs the finance controller. '
                                       'Non-PO invoices also need the budget owner.'),
            ('turn', 'cue:3@00:01:02', 'Ravi K: Noted, I will update the checklist.'),
        ])

    def test_srt_speaker_prefix(self):
        self.assertEqual(blocks(SRT_TEXT, SRT)[0],
                         ('turn', 'cue:1@00:00:01', 'Priya: Duplicate check ignores slashes and leading zeros.'))

    def test_html_drops_navigation_scripts_and_keeps_structure(self):
        out = blocks(PAGE, HTML)
        self.assertEqual(out[0], ('heading', 'element:1', 'Price tolerance'))
        self.assertIn(('paragraph', 'element:2',
                       'Excess over PO price is allowed up to the lower of 1% of line value and ₹500.'), out)
        self.assertIn(('list_item', 'element:4', 'Except client memos'), out)
        self.assertIn(('table_row', 'table:1:row:2', '["Northwind", "2%"]'), out)
        text = json.dumps(out)
        for dropped in ('alert', 'Home', 'Intranet footer', 'color:red', 'AP policy'):
            self.assertNotIn(dropped, text)

    def test_signatures_gate_quarantine_admission(self):
        from ruleledger.persistence.quarantine import media_signature_ok
        good = {HTML: PAGE, EML: EMAIL, VTT: VTT_TEXT, SRT: SRT_TEXT, CHAT_JSON: json.dumps(TEAMS).encode()}
        for media, payload in good.items():
            with self.subTest(media=media):
                self.assertTrue(signature_ok(media, payload))
                self.assertTrue(media_signature_ok(media, payload))
                self.assertFalse(media_signature_ok(media, b'%PDF-1.7 binary'))
        self.assertFalse(signature_ok(VTT, b'\xff\xfe not utf8'))
        self.assertTrue(media_signature_ok('application/pdf', b'%PDF-1.7'))

    def test_invalid_encoding_needs_review(self):
        with self.assertRaises(ParseReviewRequired):
            parse_document(b'WEBVTT\n\n\xff\xfe', VTT)


if __name__ == '__main__':
    unittest.main()
