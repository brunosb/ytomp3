"""Bounded public APK leaf-DER extraction, NOT signature/X.509 verification.

Format references (AOSP):
https://source.android.com/docs/security/features/apksigning/v2
https://source.android.com/docs/security/features/apksigning/v3
https://source.android.com/docs/security/features/apksigning/v3-1
Only native apksigner can supply cryptographic verification. This release policy
is intentionally stricter than Android's forward-compatible format readers.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct

SCHEMES = {0x7109871a: 'v2', 0xf05368c0: 'v3', 0x1b93ad61: 'v3.1'}
MAX_BLOCK = 16 * 1024 * 1024
MAX_CERTIFICATE = 64 * 1024
MAX_SIGNERS = 32
SOURCE = 'APK-Signing-Block/leaf-DER/SHA-256'


class CertificateParseError(ValueError):
    def __init__(self, code, evidence):
        super().__init__('APK signing block rejected: ' + code)
        self.evidence = evidence


def reject(code):
    raise ValueError(code)


class Reader:
    def __init__(self, data):
        self.data = memoryview(data)
        self.pos = 0

    def take(self, size):
        if size < 0 or size > len(self.data) - self.pos:
            reject('truncated-field')
        start = self.pos
        self.pos += size
        return self.data[start:self.pos]

    def integer(self, width=4):
        return int.from_bytes(self.take(width), 'little')

    def field(self, limit=MAX_BLOCK):
        size = self.integer()
        if size > limit:
            reject('oversized-field')
        return self.take(size)

    def end(self):
        if self.pos != len(self.data):
            reject('trailing-field-bytes')

    def items(self, limit):
        count = 0
        while self.pos < len(self.data):
            count += 1
            if count > limit:
                reject('too-many-records')
            yield self.field()


def read_at(stream, offset, size):
    if offset < 0:
        reject('invalid-file-offset')
    stream.seek(offset)
    data = stream.read(size)
    if len(data) != size:
        reject('truncated-file')
    return data


def signing_block(stream):
    stream.seek(0, 2)
    size = stream.tell()
    tail_start = max(0, size - 65557)
    tail = read_at(stream, tail_start, size - tail_start)
    candidates = [i for i in range(max(0, len(tail) - 21))
                  if tail[i:i + 4] == b'PK\x05\x06' and i + 22 <= len(tail)
                  and i + 22 + struct.unpack_from('<H', tail, i + 20)[0] == len(tail)]
    if len(candidates) != 1:
        reject('missing-or-ambiguous-eocd')
    offset = candidates[0]
    _, disk, central_disk, on_disk, entries, central_size, central, _ = struct.unpack_from('<4s4H2IH', tail, offset)
    if disk or central_disk or on_disk != entries or entries in (0, 65535) or central in (0, 0xffffffff) or central_size == 0xffffffff:
        reject('unsupported-zip-layout')
    if central + central_size != tail_start + offset:
        reject('invalid-central-directory-bounds')
    footer = read_at(stream, central - 24, 24)
    block_size = struct.unpack_from('<Q', footer)[0]
    if footer[8:] != b'APK Sig Block 42':
        reject('missing-signing-block')
    if block_size < 24 or block_size + 8 > MAX_BLOCK or block_size + 8 > central:
        reject('invalid-or-oversized-signing-block')
    start = central - block_size - 8
    block = read_at(stream, start, block_size + 8)
    if struct.unpack_from('<Q', block)[0] != block_size:
        reject('signing-block-size-mismatch')
    # Validate the central directory framing rather than trusting a loose ZIP offset.
    cursor = central
    for _ in range(entries):
        if cursor + 46 > central + central_size:
            reject('truncated-central-directory')
        header = read_at(stream, cursor, 46)
        if header[:4] != b'PK\x01\x02':
            reject('invalid-central-directory')
        name, extra, comment, entry_disk = struct.unpack_from('<4H', header, 28)
        local = struct.unpack_from('<I', header, 42)[0]
        if entry_disk or local >= start or header[20:24] == b'\xff' * 4 or header[24:28] == b'\xff' * 4:
            reject('unsupported-zip-entry')
        cursor += 46 + name + extra + comment
        if cursor > central + central_size:
            reject('truncated-central-directory')
    if cursor != central + central_size:
        reject('central-directory-count-mismatch')
    return block[8:-24]


def der_value(reader, tag):
    # Framing only, not an alternative X.509 implementation or trust decision.
    if reader.integer(1) != tag:
        reject('invalid-der-tag')
    length = reader.integer(1)
    if length >= 128:
        width = length & 127
        if not 1 <= width <= 4:
            reject('invalid-der-length')
        encoded = reader.take(width)
        length = int.from_bytes(encoded, 'big')
        if encoded[0] == 0 or length < 128:
            reject('nonminimal-der-length')
    return reader.take(length)


def certificate_der(data):
    outer = Reader(data)
    inner = Reader(der_value(outer, 0x30))
    outer.end()
    if not der_value(inner, 0x30) or not der_value(inner, 0x30) or not der_value(inner, 0x03):
        reject('empty-certificate-component')
    inner.end()


def algorithm_records(data, *, digest=False):
    # Established AOSP signature IDs only; unknown algorithms fail closed.
    digest_sizes = {0x0101: 32, 0x0102: 64, 0x0103: 32, 0x0104: 64,
                    0x0201: 32, 0x0202: 64, 0x0301: 32,
                    0x0421: 40, 0x0423: 40, 0x0425: 40}
    algorithms = []
    for item in Reader(data).items(32):
        record = Reader(item)
        algorithm = record.integer()
        if algorithm not in digest_sizes or algorithm in algorithms:
            reject('unknown-or-duplicate-signature-algorithm')
        value = record.field(MAX_CERTIFICATE)
        record.end()
        if not value or (digest and len(value) != digest_sizes[algorithm]):
            reject('invalid-digest-or-signature-size')
        algorithms.append(algorithm)
    if not algorithms:
        reject('missing-digests-or-signatures')
    return algorithms


def attributes(data, scheme):
    seen = set()
    for item in Reader(data).items(32):
        record = Reader(item)
        identifier = record.integer()
        if identifier in seen:
            reject('duplicate-attribute-id')
        seen.add(identifier)
        if identifier == 0x3ba06f8c:
            reject('key-rotation-not-allowed')
        if identifier == 0xbeeff00d and scheme == 'v2':
            if record.integer() != 3:
                reject('invalid-stripping-protection')
        elif identifier == 0x559f8b02 and scheme == 'v3':
            if not 33 <= record.integer() <= 2147483647:
                reject('invalid-rotation-minimum-sdk')
        elif identifier == 0xc2a6b3ba and scheme == 'v3.1':
            pass  # AOSP development-release marker has an empty value.
        else:
            reject('unrecognized-signed-attribute')
        record.end()


def parse_signer(data, scheme, index, evidence):
    signer = Reader(data)
    signed = Reader(signer.field())
    digests = algorithm_records(signed.field(), digest=True)
    chain = Reader(signed.field())
    certificates = list(chain.items(16))
    if not certificates or any(not cert or len(cert) > MAX_CERTIFICATE for cert in certificates):
        reject('missing-or-oversized-certificate')
    for cert in certificates:
        certificate_der(cert)
    minimum = maximum = None
    if scheme != 'v2':
        minimum, maximum = signed.integer(), signed.integer()
        if not (33 if scheme == 'v3.1' else 28) <= minimum <= maximum <= 2147483647:
            reject('invalid-sdk-range')
    attrs = signed.field()
    # AOSP V2SchemeSigner encodes one additional empty reserved field.
    # Accept that exact representation, never arbitrary trailing bytes.
    if scheme == 'v2' and signed.pos < len(signed.data):
        signed.field(0)
    signed.end()
    if scheme != 'v2' and (signer.integer(), signer.integer()) != (minimum, maximum):
        reject('sdk-range-mismatch')
    signatures = algorithm_records(signer.field())
    if signatures != digests:
        reject('digest-signature-algorithms-mismatch')
    public = Reader(signer.field(MAX_CERTIFICATE))
    if not der_value(public, 0x30):
        reject('missing-public-key')
    public.end()
    signer.end()
    if len(evidence['certificates']) >= MAX_SIGNERS:
        reject('too-many-signers')
    evidence['certificates'].append({
        'scheme': scheme, 'block_id': f'0x{next(key for key, value in SCHEMES.items() if value == scheme):08x}',
        'signer_index': index, 'certificate_index': 0,
        'certificate_sha256': hashlib.sha256(certificates[0]).hexdigest(),
        'minimum_sdk': minimum, 'maximum_sdk': maximum,
    })
    # Retain the parsed public leaf even when later policy checks reject it.
    attributes(attrs, scheme)
    if scheme == 'v2' and index != 0:
        reject('multiple-v2-signers')
    if scheme != 'v2':
        assert minimum is not None and maximum is not None
        for previous in evidence['certificates'][:-1]:
            if previous['minimum_sdk'] is not None and max(minimum, previous['minimum_sdk']) <= min(maximum, previous['maximum_sdk']):
                reject('overlapping-sdk-groups')


def extract_certificates(path: Path) -> dict:
    evidence = {'classification': 'EXTRACT-ONLY-NOT-SIGNATURE-VERIFICATION',
                'source': SOURCE, 'apk_sha256': None, 'complete': False, 'certificates': []}
    try:
        with Path(path).open('rb') as stream:
            evidence['apk_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
            pairs = Reader(signing_block(stream))
            seen = set()
            count = 0
            while pairs.pos < len(pairs.data):
                count += 1
                if count > 128:
                    reject('too-many-block-pairs')
                length = pairs.integer(8)
                if length < 4:
                    reject('invalid-block-pair-length')
                pair = Reader(pairs.take(length))
                identifier = pair.integer()
                if identifier in seen:
                    reject('duplicate-block-id')
                seen.add(identifier)
                if identifier not in SCHEMES:
                    # Only standard metadata IDs may be ignored. Unknown future
                    # signature schemes require an explicit verifier update.
                    if identifier == 0x42726577:
                        if any(pair.take(len(pair.data) - pair.pos)):
                            reject('nonzero-padding')
                    # AOSP SignedApk.DEPENDENCY_INFO_BLOCK_ID is SDK dependency metadata:
                    # https://android.googlesource.com/platform/tools/base/+/refs/heads/studio-master-dev/signflinger/src/com/android/signflinger/SignedApk.java
                    elif identifier not in (0x6dff800d, 0x504b4453):  # source stamp / SDK dependencies
                        reject('unrecognized-block-id')
                    continue
                value = Reader(pair.take(len(pair.data) - pair.pos))
                signers = Reader(value.field())
                value.end()
                records = list(signers.items(MAX_SIGNERS))
                if not records:
                    reject('missing-signers')
                for index, record in enumerate(records):
                    parse_signer(record, SCHEMES[identifier], index, evidence)
            if not evidence['certificates']:
                reject('missing-supported-signature')
            stream.seek(0)
            if hashlib.file_digest(stream, 'sha256').hexdigest() != evidence['apk_sha256']:
                reject('apk-changed-during-extraction')
        evidence['complete'] = True
        return evidence
    except ValueError as error:
        evidence['error'] = str(error)
        raise CertificateParseError(str(error), evidence) from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('apk', type=Path)
    args = parser.parse_args()
    try:
        evidence = extract_certificates(args.apk)
    except CertificateParseError as error:
        print(json.dumps(error.evidence, indent=2))
        raise SystemExit(1)
    print(json.dumps(evidence, indent=2))


if __name__ == '__main__':
    main()
