import unittest
from datetime import date, datetime, timedelta, timezone

from ruleledger.domain.dates import chat_sent_at, email_sent_at, resolve, time_zone

IST = time_zone('Asia/Kolkata')
FRIDAY = datetime(2026, 12, 4, 16, 0, tzinfo=IST)  # Friday 4 December 2026, 4 pm in India


def r(phrase, reference=FRIDAY):
    return resolve(phrase, reference, IST)


class RelativeDateTests(unittest.TestCase):
    def check(self, cases):
        for phrase, expected, basis in cases:
            with self.subTest(phrase=phrase):
                got = r(phrase)
                self.assertEqual((got.date, got.basis), (expected, basis))

    def test_immediate_and_tomorrow(self):
        self.check([
            ('with immediate effect', date(2026, 12, 4), 'resolved'),
            ('effective immediately', date(2026, 12, 4), 'resolved'),
            ('from today', date(2026, 12, 4), 'resolved'),
            ('aaj se', date(2026, 12, 4), 'resolved'),
            ('from tomorrow', date(2026, 12, 5), 'resolved'),
            ('kal se', date(2026, 12, 5), 'resolved'),
            ('kal', date(2026, 12, 5), 'ambiguous'),  # yesterday or tomorrow
        ])

    def test_weekdays(self):
        self.check([
            ('from Monday', date(2026, 12, 7), 'resolved'),
            ('Monday se', date(2026, 12, 7), 'resolved'),
            ('starting this Wednesday', date(2026, 12, 9), 'resolved'),
            ('w.e.f. Monday', date(2026, 12, 7), 'resolved'),
            ('from next Monday', date(2026, 12, 7), 'ambiguous'),  # "next" may mean the week after
            ('from Friday', date(2026, 12, 11), 'ambiguous'),  # said on a Friday: not today
            ('from Mon onwards', date(2026, 12, 7), 'resolved'),
        ])

    def test_periods(self):
        self.check([
            ('from next week', date(2026, 12, 7), 'resolved'),
            ('agle hafte se', date(2026, 12, 7), 'resolved'),
            ('from next month', date(2027, 1, 1), 'resolved'),
            ('agle mahine se', date(2027, 1, 1), 'resolved'),
            ('from next quarter', date(2027, 1, 1), 'resolved'),
            ('from the month end', date(2026, 12, 31), 'ambiguous'),
            ('from the new financial year', date(2027, 4, 1), 'resolved'),
            ('w.e.f. FY27', date(2026, 4, 1), 'resolved'),
            ('from FY 2027-28', date(2027, 4, 1), 'resolved'),
        ])

    def test_calendar_dates(self):
        self.check([
            ('w.e.f. 15/12/2026', date(2026, 12, 15), 'stated'),
            ('from 05/01/2027', date(2027, 1, 5), 'ambiguous'),  # 5 Jan in India, 1 May elsewhere
            ('from 2027-01-05', date(2027, 1, 5), 'stated'),
            ('from 1st January 2027', date(2027, 1, 1), 'stated'),
            ('from 1st January', date(2027, 1, 1), 'resolved'),  # nearest occurrence
            ('effective 20 November', date(2026, 11, 20), 'resolved'),  # backdated, nearest
            ('from March 15th', date(2027, 3, 15), 'resolved'),
            ('from the 15th', date(2026, 12, 15), 'resolved'),
            ('from the 1st', date(2027, 1, 1), 'resolved'),
            ('1 tarikh se', date(2027, 1, 1), 'resolved'),
            ('from the 10th of next month', date(2027, 1, 10), 'resolved'),
            ('from April', date(2027, 4, 1), 'resolved'),
            ('from April 2027', date(2027, 4, 1), 'stated'),
            ('from December', date(2027, 12, 1), 'ambiguous'),  # this month already started
            ('31/02/2027', None, 'unresolved'),
        ])

    def test_refuses_to_guess(self):
        for phrase in ('soon', 'after the audit', 'when the client confirms', 'Monday tak', 'by Monday', '', None, 'x' * 300):
            with self.subTest(phrase=phrase):
                self.assertEqual(r(phrase).basis, 'unresolved')
                self.assertIsNone(r(phrase).date)

    def test_day_boundary_uses_the_workspace_time_zone(self):
        late_utc = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)  # already Saturday 1:30 am in India
        self.assertEqual(resolve('from tomorrow', late_utc, IST).date, date(2026, 12, 6))
        self.assertEqual(resolve('from tomorrow', late_utc, time_zone('Europe/London')).date, date(2026, 12, 5))
        with self.assertRaises(ValueError):
            resolve('from tomorrow', datetime(2026, 12, 4, 20, 0), IST)
        with self.assertRaises(ValueError):
            time_zone('Mars/Olympus')

    def test_every_weekday_resolves_to_the_coming_one(self):
        for offset in range(7):
            reference = FRIDAY + timedelta(days=offset)
            got = resolve('from Monday', reference, IST).date
            self.assertEqual(got.weekday(), 0)
            self.assertTrue(1 <= (got - reference.date()).days <= 7)


class SentTimeTests(unittest.TestCase):
    def test_chat_locator(self):
        self.assertEqual(chat_sent_at('message:1712@2026-12-04T10:30:00.000Z'), datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc))
        self.assertEqual(chat_sent_at('message:9@2026-12-04T10:30:00Z:reply-to:1712'), datetime(2026, 12, 4, 10, 30, tzinfo=timezone.utc))
        self.assertIsNone(chat_sent_at('message:9'))
        self.assertIsNone(chat_sent_at('cue:3@00:01:02'))
        self.assertIsNone(chat_sent_at('message:9@not-a-time'))

    def test_email_date_header(self):
        self.assertEqual(email_sent_at('Date: Fri, 04 Dec 2026 16:00:00 +0530'), FRIDAY)
        self.assertIsNone(email_sent_at('Subject: Date: tomorrow'))
        self.assertIsNone(email_sent_at('Date: whenever'))


if __name__ == '__main__':
    unittest.main()
