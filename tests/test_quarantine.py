import unittest

from ruleledger.persistence.quarantine import validate_upload


class QuarantineValidationTests(unittest.TestCase):
    def test_text_only_explicit_permission_and_byte_limit(self):
        valid=dict(title=' Draft ',media_type='text/plain',content='Synthetic policy',request_key='key-1',authorized=True)
        self.assertEqual(validate_upload(**valid),('Draft',b'Synthetic policy'))
        for change in ({'authorized':False},{'authorized':1},{'media_type':'application/pdf'},{'content':'\x00bad'},
                       {'content':'é'*32769},{'content':'\ud800'},{'content':'   '},{'title':'bad\nname'},{'request_key':'../key'}):
            with self.subTest(change=next(iter(change))):
                with self.assertRaises(ValueError):
                    validate_upload(**(valid|change))
