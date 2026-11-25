from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
import unittest

from ruleledger.domain.knowledge import Applicability, EvidenceReference, PublishedClaim
from ruleledger.domain.temporal import Interval, KnowledgeTime


def at(day: int) -> datetime:
    return datetime(2026, 11, day, tzinfo=UTC)


class TemporalTests(unittest.TestCase):
    def test_half_open_and_unbounded(self):
        interval = Interval(at(1), at(10))
        self.assertFalse(interval.contains(at(1) - timedelta(seconds=1)))
        self.assertTrue(interval.contains(at(1)))
        self.assertFalse(interval.contains(at(10)))
        self.assertTrue(Interval(at(10)).contains(at(30)))

    def test_timezone_normalization(self):
        local = datetime(2026, 11, 1, 5, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        self.assertEqual(Interval(local).start, at(1))

    def test_reject_invalid_times(self):
        with self.assertRaises(ValueError):
            Interval(datetime(2026, 11, 1))
        with self.assertRaises(ValueError):
            Interval(at(2), at(1))
        with self.assertRaises(ValueError):
            Interval(at(1), at(1))
        with self.assertRaises(ValueError):
            KnowledgeTime(Interval(at(10)), Interval(at(1))).in_force(
                valid_at=at(1), known_at=datetime(2026, 11, 1)
            )

    def test_retroactive_correction(self):
        old = KnowledgeTime(Interval(at(1)), Interval(at(2), at(15)))
        corrected = KnowledgeTime(Interval(at(1)), Interval(at(15)))
        self.assertTrue(old.in_force(valid_at=at(5), known_at=at(10)))
        self.assertFalse(corrected.in_force(valid_at=at(5), known_at=at(10)))
        self.assertFalse(old.in_force(valid_at=at(5), known_at=at(15)))
        self.assertTrue(corrected.in_force(valid_at=at(5), known_at=at(15)))

    def test_future_effective_rule(self):
        future = KnowledgeTime(Interval(at(20)), Interval(at(5)))
        self.assertFalse(future.in_force(valid_at=at(19), known_at=at(10)))
        self.assertTrue(future.in_force(valid_at=at(20), known_at=at(10)))


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.claim = PublishedClaim(
            organization_id="org-a", workspace_id="admissions", claim_id="deadline",
            version_id="v1", statement="Applications close on 30 November.",
            time=KnowledgeTime(Interval(at(1)), Interval(at(2))),
            applicability=Applicability((("program", "graduate"),)),
            evidence=(EvidenceReference("org-a", "policy", "revision-1", "section 2"),),
            publication_id="publication-1",
        )

    def test_scope_match_is_explicit(self):
        self.assertTrue(self.claim.matches_business_context(
            valid_at=at(3), known_at=at(4), context={"program": "graduate"}
        ))
        self.assertFalse(self.claim.matches_business_context(
            valid_at=at(3), known_at=at(4), context={"program": "undergraduate"}
        ))
        self.assertFalse(self.claim.applicability.matches({}))
        self.assertTrue(Applicability().matches({}))

    def test_scope_normalization_and_uniqueness(self):
        self.assertEqual(Applicability((("b", "2"), ("a", "1"))).dimensions, (("a", "1"), ("b", "2")))
        with self.assertRaises(ValueError):
            Applicability((("program", "a"), ("program", "b")))

    def test_requires_evidence_from_same_organization(self):
        with self.assertRaises(ValueError):
            replace(self.claim, evidence=())
        with self.assertRaises(ValueError):
            replace(self.claim, evidence=(EvidenceReference("org-b", "policy", "rev", "page 1"),))

    def test_claim_is_immutable(self):
        with self.assertRaises(FrozenInstanceError):
            self.claim.statement = "Changed"

    def test_required_identifiers(self):
        with self.assertRaises(ValueError):
            replace(self.claim, publication_id=" ")
        with self.assertRaises(ValueError):
            EvidenceReference("org-a", "policy", "", "page 1")
