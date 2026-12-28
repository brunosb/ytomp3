"""Explicit binary format fixtures; never signed APKs or cryptographic proof."""
import hashlib
import importlib.util
import io
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
V2, V3, V31 = 0x7109871a, 0xf05368c0, 0x1b93ad61


def u32(value):
    return struct.pack('<I', value)


def lp(value):
    return u32(len(value)) + value


def der(value):
    # Minimal DER framing only. apksigner, NOT these fixtures, validates X.509.
    return b'\x30' + bytes([len(value)]) + value


CERT = der(der(b'fixture-certificate') + der(b'algorithm') + b'\x03\x02\x00\x01')
OTHER_CERT = CERT.replace(b'fixture', b'another')
FINGERPRINT = hashlib.sha256(CERT).hexdigest()


def signer(scheme=V2, certificate=CERT, sdk=(28, 2147483647), *, attrs=b'',
           algorithm=0x0103, signed_sdk=None, chain=None, signatures=None,
           digest_records=None, public_key=None, trailing=b'', signed_trailing=b''):
    digest_records = (lp(u32(algorithm) + lp(b'd' * 32))
                      if digest_records is None else digest_records)
    signed = lp(digest_records) + lp(lp(certificate) if chain is None else chain)
    if scheme != V2:
        signed += struct.pack('<II', *(signed_sdk or sdk))
    signed += lp(attrs) + signed_trailing
    signatures = lp(u32(algorithm) + lp(b'fixture-signature')) if signatures is None else signatures
    return (lp(signed) + (struct.pack('<II', *sdk) if scheme != V2 else b'')
            + lp(signatures) + lp(der(b'fixture-public-key') if public_key is None else public_key) + trailing)


def scheme_value(scheme=V2, signers=None):
    return lp(b''.join(lp(item) for item in ([signer(scheme)] if signers is None else signers)))


def block(pairs):
    payload = b''.join(struct.pack('<Q', len(value) + 4) + u32(identifier) + value
                       for identifier, value in pairs)
    size = len(payload) + 24
    return struct.pack('<Q', size) + payload + struct.pack('<Q', size) + b'APK Sig Block 42'


def apk_bytes(pairs=None, *, raw_block=None, comment=b''):
    # Honest unsigned fixture ZIP, with explicit format-only signing records inserted.
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        archive.writestr('fixture.txt', b'not an app, not a signature')
        archive.comment = comment
    raw = stream.getvalue()
    eocd = len(raw) - 22 - len(comment)
    central = struct.unpack_from('<I', raw, eocd + 16)[0]
    signing = block([(V2, scheme_value())] if pairs is None else pairs) if raw_block is None else raw_block
    result = bytearray(raw[:central] + signing + raw[central:])
    struct.pack_into('<I', result, eocd + len(signing) + 16, central + len(signing))
    return bytes(result)


def load_helper():
    path = ROOT / 'scripts/apk-signing-certificates.py'
    if not path.exists():
        raise AssertionError('bounded binary APK certificate extractor must exist')
    spec = importlib.util.spec_from_file_location('apk_signing_certificates', path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ApkCertificateTests(unittest.TestCase):
    def setUp(self):
        self.module = load_helper()
        self.assertIsNotNone(self.module, 'bounded binary APK certificate extractor must exist')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.apk = Path(self.temp.name) / 'format-fixture.apk'

    def extract(self, raw):
        self.apk.write_bytes(raw)
        return self.module.extract_certificates(self.apk)

    def test_v2_leaf_is_sha256_of_exact_der_and_reports_extraction_only(self):
        raw = apk_bytes()
        evidence = self.extract(raw)
        self.assertEqual(evidence['classification'], 'EXTRACT-ONLY-NOT-SIGNATURE-VERIFICATION')
        self.assertEqual(evidence['apk_sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(evidence['source'], 'APK-Signing-Block/leaf-DER/SHA-256')
        self.assertTrue(evidence['complete'])
        self.assertEqual(evidence['certificates'], [{'scheme': 'v2', 'block_id': '0x7109871a',
            'signer_index': 0, 'certificate_index': 0, 'certificate_sha256': FINGERPRINT,
            'minimum_sdk': None, 'maximum_sdk': None}])

    def test_sdk_dependency_metadata_preserves_v2_certificate_and_extraction_only(self):
        baseline = self.extract(apk_bytes())
        evidence = self.extract(apk_bytes([
            (V2, scheme_value()), (0x504b4453, b'\x00\xffopaque-sdk-dependencies\x80'),
        ]))
        self.assertTrue(evidence['complete'])
        self.assertEqual(evidence['certificates'], baseline['certificates'])
        self.assertEqual(evidence['certificates'][0]['certificate_sha256'], FINGERPRINT)
        self.assertEqual(evidence['classification'], 'EXTRACT-ONLY-NOT-SIGNATURE-VERIFICATION')

    def test_duplicate_sdk_dependency_metadata_is_rejected(self):
        with self.assertRaises(self.module.CertificateParseError) as caught:
            self.extract(apk_bytes([
                (V2, scheme_value()), (0x504b4453, b'first'), (0x504b4453, b'second'),
            ]))
        self.assertEqual(caught.exception.evidence['error'], 'duplicate-block-id')
        self.assertFalse(caught.exception.evidence['complete'])

    def test_sdk_dependency_metadata_does_not_allow_unknown_blocks_or_signatures(self):
        cases = [
            ([(V2, scheme_value()), (identifier, b'unknown')], 'unrecognized-block-id')
            for identifier in (0x11111111, 0x504b4452, 0x504b4454, 0x1b93ad62)
        ]
        cases.append(([(V2, scheme_value(signers=[signer(algorithm=0xdeadbeef)]))],
                      'unknown-or-duplicate-signature-algorithm'))
        for pairs, error in cases:
            with self.subTest(error=error, pairs=pairs):
                with self.assertRaises(self.module.CertificateParseError) as caught:
                    self.extract(apk_bytes([(0x504b4453, b'opaque-metadata')] + pairs))
                self.assertEqual(caught.exception.evidence['error'], error)
                self.assertFalse(caught.exception.evidence['complete'])

    def test_sdk_dependency_metadata_alone_cannot_supply_certificate_proof(self):
        for payload in (b'\x00\xffopaque-metadata', scheme_value()):
            with self.subTest(payload=payload):
                with self.assertRaises(self.module.CertificateParseError) as caught:
                    self.extract(apk_bytes([(0x504b4453, payload)]))
                evidence = caught.exception.evidence
                self.assertEqual(evidence['error'], 'missing-supported-signature')
                self.assertFalse(evidence['complete'])
                self.assertEqual(evidence['certificates'], [])
                self.assertEqual(evidence['classification'], 'EXTRACT-ONLY-NOT-SIGNATURE-VERIFICATION')

    def test_accepts_only_aosp_v2_empty_reserved_field(self):
        # V2SchemeSigner.java emits a fourth empty length-prefixed signed-data field.
        evidence = self.extract(apk_bytes([(V2, scheme_value(signers=[signer(signed_trailing=lp(b''))]))]))
        self.assertEqual(evidence['certificates'][0]['certificate_sha256'], FINGERPRINT)
        for suffix in [b'x', lp(b'x'), lp(b'') * 2, b'\x00']:
            with self.subTest(suffix=suffix), self.assertRaises(self.module.CertificateParseError):
                self.extract(apk_bytes([(V2, scheme_value(signers=[signer(signed_trailing=suffix)]))]))

    def test_extracts_all_schemes_and_disjoint_sdk_groups_and_only_chain_leaf(self):
        pairs = [(V2, scheme_value(signers=[signer(chain=lp(CERT) + lp(OTHER_CERT))])),
                 (V3, scheme_value(V3, [signer(V3, sdk=(28, 30)), signer(V3, sdk=(31, 32))])),
                 (V31, scheme_value(V31, [signer(V31, sdk=(33, 2147483647))])),
                 (0x42726577, b'\x00' * 32)]
        evidence = self.extract(apk_bytes(pairs))
        self.assertEqual([c['scheme'] for c in evidence['certificates']], ['v2', 'v3', 'v3', 'v3.1'])
        self.assertTrue(all(c['certificate_sha256'] == FINGERPRINT for c in evidence['certificates']))
        self.assertEqual(evidence['certificates'][2]['minimum_sdk'], 31)

    def test_rejects_unsupported_or_ambiguous_signing_records(self):
        cases = {
            'unknown block ID': [(0x11111111, b'unknown'), (V2, scheme_value())],
            'duplicate ID': [(V2, scheme_value()), (V2, scheme_value())],
            'missing supported scheme': [(0x42726577, b'\x00' * 16)],
            'no signers': [(V2, scheme_value(signers=[]))],
            'multiple v2 signers': [(V2, scheme_value(signers=[signer(), signer()]))],
            'overlapping SDK groups': [(V3, scheme_value(V3, [signer(V3), signer(V3)]))],
            'overlapping v3/v31': [(V3, scheme_value(V3)), (V31, scheme_value(V31, [signer(V31, sdk=(33, 2147483647))]))],
            'SDK mismatch': [(V3, scheme_value(V3, [signer(V3, signed_sdk=(29, 2147483647))]))],
            'inverted SDK': [(V3, scheme_value(V3, [signer(V3, sdk=(33, 28))]))],
            'too low v31 SDK': [(V31, scheme_value(V31))],
            'unrecognized signature': [(V2, scheme_value(signers=[signer(algorithm=0xdeadbeef)]))],
            'no signatures': [(V2, scheme_value(signers=[signer(signatures=b'')]))],
            'no digests': [(V2, scheme_value(signers=[signer(digest_records=b'')]))],
            'digest/signature mismatch': [(V2, scheme_value(signers=[signer(signatures=lp(u32(0x0201) + lp(b's')))]))],
            'duplicate algorithm': [(V2, scheme_value(signers=[signer(signatures=lp(u32(0x0103) + lp(b's')) * 2)]))],
            'empty signature': [(V2, scheme_value(signers=[signer(signatures=lp(u32(0x0103) + lp(b'')))]))],
            'algorithm record trailing': [(V2, scheme_value(signers=[signer(signatures=lp(u32(0x0103) + lp(b's') + b'x'))]))],
            'short digest': [(V2, scheme_value(signers=[signer(digest_records=lp(u32(0x0103) + lp(b'x')))]))],
            'proof of rotation forbidden': [(V3, scheme_value(V3, [signer(V3, attrs=lp(u32(0x3ba06f8c) + b'rotation'))]))],
            'unknown attribute': [(V2, scheme_value(signers=[signer(attrs=lp(u32(0xdeadbeef)))]))],
            'duplicate attribute': [(V2, scheme_value(signers=[signer(attrs=lp(u32(0xbeeff00d) + u32(3)) * 2)]))],
            'malformed attribute': [(V2, scheme_value(signers=[signer(attrs=lp(b'bad'))]))],
            'empty public key': [(V2, scheme_value(signers=[signer(public_key=b'')]))],
            'empty chain': [(V2, scheme_value(signers=[signer(chain=b'')]))],
            'empty certificate': [(V2, scheme_value(signers=[signer(certificate=b'')]))],
            'invalid DER': [(V2, scheme_value(signers=[signer(certificate=b'not-DER')]))],
            'DER trailing': [(V2, scheme_value(signers=[signer(certificate=CERT + b'x')]))],
            'DER indefinite': [(V2, scheme_value(signers=[signer(certificate=b'\x30\x80\x00\x00')]))],
            'DER nonminimal': [(V2, scheme_value(signers=[signer(certificate=b'\x30\x81' + CERT[1:])]))],
            'invalid chain member': [(V2, scheme_value(signers=[signer(chain=lp(CERT) + lp(b'bad-DER'))]))],
            'oversized certificate': [(V2, scheme_value(signers=[signer(certificate=b'x' * 65537)]))],
            'too many certificates': [(V2, scheme_value(signers=[signer(chain=lp(CERT) * 17)]))],
            'too many signers': [(V3, scheme_value(V3, [signer(V3)] * 33))],
            'trailing signer bytes': [(V2, scheme_value(signers=[signer(trailing=b'x')]))],
            'trailing scheme bytes': [(V2, scheme_value() + b'x')],
            'oversized length prefix': [(V2, u32(0xffffffff))],
            'truncated length prefix': [(V2, b'\x01\x00')],
            'nonzero padding': [(0x42726577, b'not-padding'), (V2, scheme_value())],
        }
        for label, pairs in cases.items():
            with self.subTest(case=label), self.assertRaises(self.module.CertificateParseError):
                self.extract(apk_bytes(pairs))

    def test_rejects_malformed_zip_tables_and_block_lengths(self):
        valid = apk_bytes()
        eocd = len(valid) - 22
        central = struct.unpack_from('<I', valid, eocd + 16)[0]
        block_start = central - struct.unpack_from('<Q', valid, central - 24)[0] - 8
        cases = {'empty': b'', 'no block': apk_bytes(raw_block=b''), 'truncated': valid[:-1],
                 'trailing': valid + b'junk'}
        for label, where, fmt, value in [
            ('EOCD disk', eocd + 4, '<H', 1), ('EOCD count', eocd + 10, '<H', 2),
            ('ZIP64 count', eocd + 10, '<H', 65535), ('CD offset', eocd + 16, '<I', central + 1),
            ('CD size', eocd + 12, '<I', 1), ('CD name length', central + 28, '<H', 65535),
            ('CD local offset', central + 42, '<I', central),
            ('mismatched block sizes', block_start, '<Q', 24),
            ('block underflow', central - 24, '<Q', 23),
            ('oversized block', central - 24, '<Q', 16 * 1024 * 1024),
            ('pair underflow', block_start + 8, '<Q', 3),
            ('pair overflow', block_start + 8, '<Q', 0xffffffffffffffff),
        ]:
            raw = bytearray(valid)
            struct.pack_into(fmt, raw, where, value)
            cases[label] = bytes(raw)
        raw = bytearray(valid)
        raw[central:central + 4] = b'BAD!'
        cases['bad central magic'] = bytes(raw)
        # Two EOCD records both ending at EOF via nested comments are ambiguous.
        nested = b'PK\x05\x06' + b'\x00' * 18
        cases['ambiguous EOCD'] = apk_bytes(comment=nested)
        for label, raw in cases.items():
            with self.subTest(case=label), self.assertRaises(self.module.CertificateParseError):
                self.extract(raw)

    def test_failure_retains_bounded_prior_binary_fingerprints_not_arbitrary_content(self):
        raw = apk_bytes([(V2, scheme_value()), (0x11111111, b'SECRET-NOT-PUBLIC')])
        self.apk.write_bytes(raw)
        with self.assertRaises(self.module.CertificateParseError) as caught:
            self.module.extract_certificates(self.apk)
        evidence = caught.exception.evidence
        self.assertFalse(evidence['complete'])
        self.assertEqual(evidence['certificates'][0]['certificate_sha256'], FINGERPRINT)
        self.assertEqual(evidence['error'], 'unrecognized-block-id')
        self.assertNotIn('SECRET', str(evidence))


if __name__ == '__main__':
    unittest.main()
