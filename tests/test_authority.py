"""Authority resolution on hand-built assertions mirroring the AP corpus.

Ported from the legacy MVP's `tests/unit/test_resolve.py`, adapted to timezone-aware
exclusive end dates and applicability scope keys. No database or model is used.
"""

import unittest
from datetime import UTC, datetime
from itertools import count

from ruleledger.domain.authority import (
    GENERAL, Assertion, recommend, resolve, resolve_group,
)
from ruleledger.domain.values import InvalidTypedValue, compare_values, validate_typed_value

_ids = count()


def day(y, m, d):
    return datetime(y, m, d, tzinfo=UTC)


# label, status, rank, dated, valid_until (exclusive)
SOURCES = {
    "sop4": ("SOP v4.0", "current", 2, day(2026, 4, 1), None),
    "sop31": ("SOP v3.1", "superseded", 2, day(2023, 7, 1), day(2026, 4, 1)),
    "faq": ("FAQ", "draft", 6, day(2023, 10, 9), None),
    "video1": ("Video 1", "current", 4, day(2026, 2, 1), None),
    "memo": ("CM-X-02", "current", 1, day(2026, 4, 15), day(2027, 4, 1)),
    "interview": ("Interview 1", "draft", 5, day(2026, 9, 8), None),
    "faq_new": ("FAQ 2027", "current", 6, day(2027, 1, 1), None),
    "unranked": ("Chat note", "current", None, day(2026, 6, 1), None),
}
NORTHWIND = '{"client":"Northwind"}'


def deterministic(a, b):
    return compare_values(a.value, b.value)


def mk(src, number=None, text="", vtype="percentage", scope=GENERAL, kind="rule",
       group="price_tolerance.pct_of_line", items=None):
    label, status, rank, dated, until = SOURCES[src]
    return Assertion(
        key=f"k{next(_ids)}", claim_group=group, scope=scope,
        value={"type": vtype, "number": number, "unit": "%" if vtype == "percentage" else None,
               "text": text or str(number), "items": items},
        kind=kind, statement=f"{group} = {text or number}", source_id=src, source_label=label,
        source_status=status, authority_rank=rank, asserted_from=dated, asserted_to=until,
    )


class AuthorityResolutionTests(unittest.TestCase):
    def test_current_sop_beats_old_sop_and_faq_and_video_corroborates(self):
        v4, v31, faq, video = mk("sop4", 1), mk("sop31", 2), mk("faq", 2), mk("video1", 1)
        conflicts = resolve_group([v31, faq, v4, video], deterministic)
        self.assertEqual((v4.status, v4.valid_from, v4.valid_to), ("current", day(2026, 4, 1), None))
        self.assertEqual((v31.status, v31.valid_to), ("superseded", day(2026, 4, 1)))
        self.assertEqual((faq.status, faq.valid_to), ("superseded", day(2026, 4, 1)))
        self.assertEqual(video.status, "corroborating")
        self.assertIn(v4.supersedes_key, (v31.key, faq.key))
        self.assertEqual(conflicts, [])  # the losers' sources are not current

    def test_scoped_memo_overrides_for_its_scope_only_and_expires(self):
        general = mk("sop4", 0, group="qty.pct")
        memo = mk("memo", 5, scope=NORTHWIND, group="qty.pct")
        resolve_group([general, memo], deterministic)
        self.assertEqual((general.status, general.scope), ("current", GENERAL))
        self.assertEqual((memo.status, memo.valid_to), ("current", day(2027, 4, 1)))

    def test_authority_beats_recency(self):
        sop, newer = mk("sop4", 1), mk("faq_new", 2)  # newer but lower-ranked
        conflicts = resolve_group([sop, newer], deterministic)
        self.assertEqual(sop.status, "current")
        self.assertEqual(newer.status, "overridden")
        self.assertEqual(newer.valid_from, newer.valid_to)  # never in force
        self.assertEqual([c.kind for c in conflicts], ["value"])  # both current: owner should know

    def test_practice_never_overrides_and_flags_contradiction(self):
        rule, tip = mk("sop4", 1), mk("interview", 2, kind="practice")
        conflicts = resolve_group([rule, tip], deterministic)
        self.assertEqual((rule.status, tip.status), ("current", "current"))
        self.assertEqual([c.kind for c in conflicts], ["practice_vs_rule"])
        self.assertEqual(resolve_group([mk("sop4", 1), mk("interview", 1, kind="practice")], deterministic), [])

    def test_no_current_source_is_pending_and_superseded_only_expires(self):
        stale = mk("faq", 3, group="other:faq_only")
        resolve_group([stale], deterministic)
        self.assertEqual(stale.status, "pending")
        old = mk("sop31", 2, group="other:old_only")
        resolve_group([old], deterministic)
        self.assertEqual((old.status, old.valid_to), ("superseded", day(2026, 4, 1)))

    def test_unranked_source_never_wins_on_its_own(self):
        chat = mk("unranked", 3, group="other:chat_only")
        resolve_group([chat], deterministic)
        self.assertEqual(chat.status, "pending")
        sop, chat = mk("sop4", 1), mk("unranked", 3)
        resolve_group([sop, chat], deterministic)
        self.assertEqual((sop.status, chat.status), ("current", "overridden"))  # started after the SOP

    def test_unknown_wording_from_current_source_corroborates(self):
        a = mk("sop4", text="Raise QA_RELEASE_PENDING and hold", vtype="text", group="qa.action")
        b = mk("video1", text="Hold until QA releases the batch", vtype="text", group="qa.action")
        resolve_group([a, b], deterministic)
        self.assertEqual((a.status, b.status), ("current", "corroborating"))

    def test_groups_are_independent(self):
        a, b = mk("sop4", 1), mk("sop31", 2, group="price_tolerance.cap")
        resolve([a, b], deterministic)
        self.assertEqual((a.status, b.status), ("current", "superseded"))

    def test_complementary_values_from_one_source_are_one_list(self):
        g = "payments.run_days"
        tue = mk("sop4", text="Tuesday", vtype="enum", group=g)
        fri = mk("sop4", text="Friday", vtype="enum", group=g)
        both = mk("sop4", text="Tuesday and Friday", vtype="enum", group=g, items=["Tuesday", "Friday"])
        old = mk("sop31", text="Thursday", vtype="enum", group=g)
        conflicts = resolve_group([tue, fri, both, old], deterministic)
        self.assertEqual(both.status, "current")
        self.assertEqual((tue.status, fri.status), ("corroborating", "corroborating"))
        self.assertEqual((old.status, conflicts), ("superseded", []))

    def test_tie_goes_to_where_the_document_first_states_the_rule(self):
        summary, section = mk("sop4", 1), mk("sop4", 1)
        summary.position, section.position = 90, 12
        resolve_group([summary, section], deterministic)
        self.assertEqual((section.status, summary.status), ("current", "corroborating"))

    def test_reference_to_another_source_does_not_beat_it(self):
        sop = mk("sop4", text="bulk-material tolerance per Client Memo CM-X-02", vtype="text", scope=NORTHWIND)
        memo = mk("memo", 5, scope=NORTHWIND)
        sop.authority_rank, memo.authority_rank = 1, 2  # the SOP outranks the memo
        resolve_group([sop, memo], deterministic)
        self.assertEqual(memo.status, "current")

    def test_naive_datetimes_are_rejected(self):
        with self.assertRaises(ValueError):
            Assertion("k", "g", GENERAL, None, "rule", "s", "x", "X", "current", 1, datetime(2026, 1, 1), None)


class RecommendationTests(unittest.TestCase):
    def test_higher_authority_candidate_replaces_published(self):
        published = mk("video1", 2)
        candidate = mk("sop4", 1)
        rec = recommend(candidate, [published], deterministic)
        self.assertEqual((rec.action, rec.replaces_key), ("replace", published.key))
        self.assertEqual([c.kind for c in rec.conflicts], ["value"])

    def test_lower_authority_newer_candidate_is_rejected(self):
        rec = recommend(mk("faq_new", 2), [mk("sop4", 1)], deterministic)
        self.assertEqual(rec.action, "reject")
        self.assertIn("takes precedence", rec.reason)

    def test_same_value_corroborates_and_first_statement_publishes(self):
        self.assertEqual(recommend(mk("video1", 1), [mk("sop4", 1)], deterministic).action, "corroborate")
        self.assertEqual(recommend(mk("sop4", 1), [], deterministic).action, "publish")

    def test_practice_and_unranked_go_to_owner(self):
        self.assertEqual(recommend(mk("interview", 2, kind="practice"), [mk("sop4", 1)], deterministic).action, "practice_tip")
        self.assertEqual(recommend(mk("unranked", 1, group="new"), [], deterministic).action, "owner_decision")


class TypedValueTests(unittest.TestCase):
    def test_compare_values(self):
        p = {"type": "percentage", "unit": "%"}
        self.assertEqual(compare_values({**p, "number": 1}, {**p, "number": 1.0}), "same")
        self.assertEqual(compare_values({**p, "number": 1}, {**p, "number": 2}), "different")
        self.assertEqual(compare_values({"type": "days", "number": 2, "unit": "days"},
                                        {"type": "days", "number": 2, "unit": "working_days"}), "unknown")
        self.assertEqual(compare_values({"type": "list", "items": ["Cement", "sand"]},
                                        {"type": "list", "items": ["cement", "Sands"]}), "same")
        self.assertEqual(compare_values({"type": "text", "text": "Lower of 1% and 500."},
                                        {"type": "text", "text": "lower of 1 % and 500"}), "same")
        self.assertEqual(compare_values(None, {"type": "text", "text": "x"}), "unknown")

    def test_validation(self):
        self.assertEqual(validate_typed_value({"type": "money", "number": 500, "unit": "INR"}),
                         {"type": "money", "number": 500, "unit": "INR"})
        self.assertIsNone(validate_typed_value(None))
        for bad in ({"type": "money"}, {"type": "money", "number": float("nan")}, {"type": "list", "items": []},
                    {"type": "nope"}, {"type": "text", "text": "x", "extra": 1}, {"type": "money", "number": True},
                    {"type": "text", "text": "  "}):
            with self.assertRaises(InvalidTypedValue):
                validate_typed_value(bad)


if __name__ == "__main__":
    unittest.main()
