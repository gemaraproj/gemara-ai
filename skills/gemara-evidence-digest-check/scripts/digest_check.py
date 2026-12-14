#!/usr/bin/env python3
"""Check that an artifact has a digest that its evidence document names.

    python3 digest_check.py <document> <artifact>

<document> is a CycloneDX SBOM (JSON or XML), a TEA artifact, or an in-toto
statement, bare or in a DSSE envelope. <document> and <artifact> are local paths
or https URLs.

Exit 0: the artifact has a digest the document names for its own subject.
Exit 1: the digests differ, or the document names none for its subject.
Exit 2: the check could not run (unreadable input, plain http, malformed document).

Only digests in the positions that name the document's own subject count: the
CycloneDX metadata.component, the TEA checksums, the in-toto subject. Hashes of a
BOM's dependencies or an attestation's materials do not.
"""

import base64
import binascii
import hashlib
import json
import sys
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

TIMEOUT_SECONDS = 60
ALGORITHMS = {
    "sha-256": "sha256",
    "sha256": "sha256",
    "sha-384": "sha384",
    "sha384": "sha384",
    "sha-512": "sha512",
    "sha512": "sha512",
    "sha3-256": "sha3_256",
    "sha3-512": "sha3_512",
}


def _entries(items, algorithm_key, value_key):
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        algorithm = ALGORITHMS.get(str(item.get(algorithm_key, "")).strip().lower())
        value = item.get(value_key)
        if algorithm and isinstance(value, str):
            yield algorithm, value.strip().lower()


def named_digests(document):
    """The (algorithm, hex digest) pairs that name the document's own subject."""
    if not isinstance(document, dict):
        return []
    if isinstance(document.get("payload"), str) and "payloadType" in document:
        try:
            statement = json.loads(base64.b64decode(document["payload"], validate=True))
        except (ValueError, binascii.Error):
            return []
        return named_digests(statement)
    found = []
    subjects = document.get("subject")
    for subject in subjects if isinstance(subjects, list) else []:
        digests = subject.get("digest") if isinstance(subject, dict) else None
        for name, value in digests.items() if isinstance(digests, dict) else []:
            algorithm = ALGORITHMS.get(str(name).strip().lower())
            if algorithm and isinstance(value, str):
                found.append((algorithm, value.strip().lower()))
    metadata = document.get("metadata")
    component = metadata.get("component") if isinstance(metadata, dict) else None
    if isinstance(component, dict):
        found.extend(_entries(component.get("hashes"), "alg", "content"))
    found.extend(_entries(document.get("checksums"), "algType", "algValue"))
    formats = document.get("formats")
    for fmt in formats if isinstance(formats, list) else []:
        if isinstance(fmt, dict):
            found.extend(_entries(fmt.get("checksums"), "algType", "algValue"))
    return list(dict.fromkeys(found))


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _cyclonedx_xml(root):
    hashes = []
    for metadata in (c for c in root if _local(c.tag) == "metadata"):
        for component in (c for c in metadata if _local(c.tag) == "component"):
            for block in (c for c in component if _local(c.tag) == "hashes"):
                for item in (c for c in block if _local(c.tag) == "hash"):
                    hashes.append({"alg": item.get("alg", ""), "content": (item.text or "").strip()})
    return {"metadata": {"component": {"hashes": hashes}}}


def parse_document(raw):
    """Parse a JSON document or a CycloneDX XML BOM. Raises ValueError on anything else."""
    text = raw.decode("utf-8-sig").lstrip()
    if text.startswith("<"):
        if "<!DOCTYPE" in text.upper():
            raise ValueError("refusing an XML document with a DOCTYPE")
        try:
            return _cyclonedx_xml(ElementTree.fromstring(text))
        except ElementTree.ParseError as error:
            raise ValueError(f"not well-formed XML: {error}") from error
    return json.loads(text)


def read_source(source):
    """Read a local path or an https URL. Plain http is refused."""
    if source.startswith("http://"):
        raise ValueError(f"refusing {source}: fetch it over https")
    if source.startswith("https://"):
        with urllib.request.urlopen(source, timeout=TIMEOUT_SECONDS) as response:
            return response.read()
    return Path(source).read_bytes()


def check(document, artifact):
    """Return (exit code, message) for a parsed document and the artifact's bytes."""
    declared = named_digests(document)
    if not declared:
        return 1, "FAIL no-digest-named: the document names no digest for its subject"
    for algorithm, value in declared:
        if hashlib.new(algorithm, artifact).hexdigest() == value:
            return 0, f"PASS the artifact has {algorithm}:{value}"
    named = ", ".join(f"{a}:{v}" for a, v in declared)
    return 1, f"FAIL digest-mismatch: the document names {named}"


def main(argv):
    if len(argv) != 3:
        print("usage: digest_check.py <document> <artifact>", file=sys.stderr)
        return 2
    try:
        document = parse_document(read_source(argv[1]))
        artifact = read_source(argv[2])
    except (OSError, ValueError) as error:
        print(f"ERROR could not read: {error}", file=sys.stderr)
        return 2
    code, message = check(document, artifact)
    print(message)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
