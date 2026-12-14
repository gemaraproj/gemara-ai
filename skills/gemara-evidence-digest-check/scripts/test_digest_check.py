"""Tests for digest_check.py. Run from this directory: python3 -m unittest test_digest_check"""

import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import digest_check

ARTIFACT = b"component-1.2.3.tar.gz bytes\n"
SHA256 = hashlib.sha256(ARTIFACT).hexdigest()
SHA512 = hashlib.sha512(ARTIFACT).hexdigest()
OTHER = hashlib.sha256(b"another artifact").hexdigest()


def cyclonedx(value=SHA256, dependency=None):
    document = {
        "bomFormat": "CycloneDX",
        "metadata": {"component": {"name": "component", "hashes": [{"alg": "SHA-256", "content": value}]}},
    }
    if dependency:
        document["components"] = [{"name": "dep", "hashes": [{"alg": "SHA-256", "content": dependency}]}]
    return document


def statement(value=SHA256):
    return {"_type": "https://in-toto.io/Statement/v1", "subject": [{"digest": {"sha256": value}}]}


def envelope(payload):
    encoded = base64.b64encode(json.dumps(payload).encode()).decode()
    return {"payloadType": "application/vnd.in-toto+json", "payload": encoded, "signatures": []}


def tea(value=SHA256):
    return {"formats": [{"checksums": [{"algType": "SHA-256", "algValue": value}]}]}


class CheckTest(unittest.TestCase):
    def test_each_format_passes_for_the_artifact_it_names(self):
        for document in (cyclonedx(), statement(), envelope(statement()), tea()):
            self.assertEqual(digest_check.check(document, ARTIFACT)[0], 0, document)

    def test_a_digest_for_other_bytes_fails(self):
        for document in (cyclonedx(OTHER), statement(OTHER), envelope(statement(OTHER)), tea(OTHER)):
            code, message = digest_check.check(document, ARTIFACT)
            self.assertEqual(code, 1)
            self.assertIn("digest-mismatch", message)

    def test_a_document_that_names_no_digest_fails(self):
        for document in ({"metadata": {"component": {"name": "x"}}}, {}, [], {"payload": "!", "payloadType": "x"}):
            code, message = digest_check.check(document, ARTIFACT)
            self.assertEqual(code, 1)
            self.assertIn("no-digest-named", message)

    def test_a_dependency_hash_does_not_name_the_artifact(self):
        bom = {"metadata": {"component": {"name": "x"}}, "components": cyclonedx(dependency=SHA256)["components"]}
        self.assertEqual(digest_check.check(bom, ARTIFACT)[0], 1)

    def test_case_and_algorithm_spelling_are_normalised(self):
        bom = cyclonedx()
        bom["metadata"]["component"]["hashes"] = [{"alg": "SHA-512", "content": SHA512.upper()}]
        self.assertEqual(digest_check.check(bom, ARTIFACT)[0], 0)

    def test_any_matching_entry_among_several_passes(self):
        document = statement(OTHER)
        document["subject"][0]["digest"]["sha512"] = SHA512
        self.assertEqual(digest_check.check(document, ARTIFACT)[0], 0)

    def test_xml_bom_is_read(self):
        xml = (
            '<bom xmlns="http://cyclonedx.org/schema/bom/1.5"><metadata><component><hashes>'
            f'<hash alg="SHA-256">{SHA256}</hash></hashes></component></metadata></bom>'
        )
        document = digest_check.parse_document(xml.encode())
        self.assertEqual(digest_check.check(document, ARTIFACT)[0], 0)

    def test_xml_with_a_doctype_and_non_documents_are_refused(self):
        with self.assertRaises(ValueError):
            digest_check.parse_document(b'<!DOCTYPE bom [<!ENTITY x "y">]><bom/>')
        with self.assertRaises(ValueError):
            digest_check.parse_document(b"<bom>")
        with self.assertRaises(ValueError):
            digest_check.parse_document(b"not json")

    def test_plain_http_is_refused(self):
        with self.assertRaises(ValueError):
            digest_check.read_source("http://example.org/sbom.json")


class MainTest(unittest.TestCase):
    def run_main(self, document_bytes, artifact_bytes=ARTIFACT):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "document").write_bytes(document_bytes)
            (root / "artifact").write_bytes(artifact_bytes)
            return digest_check.main(["digest_check.py", str(root / "document"), str(root / "artifact")])

    def test_exit_codes(self):
        self.assertEqual(self.run_main(json.dumps(cyclonedx()).encode()), 0)
        self.assertEqual(self.run_main(json.dumps(cyclonedx()).encode(), b"swapped"), 1)
        self.assertEqual(self.run_main(b"{}"), 1)
        self.assertEqual(self.run_main(b"not json"), 2)

    def test_a_missing_file_and_wrong_arguments_exit_2(self):
        self.assertEqual(digest_check.main(["digest_check.py", "/nonexistent", "/nonexistent"]), 2)
        self.assertEqual(digest_check.main(["digest_check.py"]), 2)


if __name__ == "__main__":
    unittest.main()
