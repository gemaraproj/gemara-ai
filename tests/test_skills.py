"""Checks that what the skills tell people to use exists and works.

Run from the repository root: python3 -m unittest discover tests

Needs cue on the PATH and podman. To use another runtime or a local server, set
GEMARA_MCP_COMMAND, for example "docker run --rm -i <image> serve".
"""

import json
import os
import re
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
WIZARDS = ROOT / "skills" / "gemara-artifact-authoring"
SKILL_FILES = sorted((ROOT / "skills").rglob("*.md"))


class Server:
    """A minimal MCP client for the server pinned in mcps.json."""

    def __enter__(self):
        command = os.environ.get("GEMARA_MCP_COMMAND")
        if command:
            args = shlex.split(command)
        else:
            config = json.loads((ROOT / "mcps.json").read_text(encoding="utf-8"))
            pinned = config["mcpServers"]["gemara-mcp"]
            args = [pinned["command"], *pinned["args"]]
        self.process = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8"
        )
        self.last_id = 0
        self.request(
            "initialize",
            protocolVersion="2025-06-18",
            capabilities={},
            clientInfo={"name": "gemara-ai-tests", "version": "0"},
        )
        self.send({"method": "notifications/initialized"})
        return self

    def __exit__(self, *_):
        self.process.stdin.close()
        self.process.stdout.close()
        self.process.wait(timeout=30)

    def send(self, message):
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.process.stdin.flush()

    def request(self, method, **params):
        self.last_id += 1
        self.send({"id": self.last_id, "method": method, "params": params})
        for line in self.process.stdout:
            reply = json.loads(line)
            if reply.get("id") == self.last_id:
                if "error" in reply:
                    raise RuntimeError(f"{method}: {reply['error']}")
                return reply["result"]
        raise RuntimeError(f"the server stopped before answering {method}")


def named_in_skills(pattern):
    """Yields (file, name) for every match of pattern in the skill files."""
    for path in SKILL_FILES:
        for name in sorted(set(re.findall(pattern, path.read_text(encoding="utf-8")))):
            yield path, name


def cue_commands(wizard):
    """Returns each cue vet command the wizard prints, split the way a shell would."""
    text = (WIZARDS / f"{wizard}.md").read_text(encoding="utf-8")
    lines = re.findall(r"^\s*(cue vet .+)$", text, re.MULTILINE)
    return [shlex.split(line, comments=True) for line in lines]


class SkillsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = cls.enterClassContext(Server())

    def test_named_tools_exist(self):
        tools = self.server.request("tools/list")["tools"]
        known = {tool["name"] for tool in tools}
        for tool in tools:
            known.update(tool["inputSchema"]["properties"])
        found = list(named_in_skills(r"`([a-z]+(?:_[a-z]+)+)`"))
        self.assertTrue(found, "no tool names found in the skills")
        for path, name in found:
            with self.subTest(file=path.name, name=name):
                self.assertIn(name, known, "not a tool or a tool argument on the pinned server")

    def test_named_resources_exist(self):
        known = {r["uri"] for r in self.server.request("resources/list")["resources"]}
        found = list(named_in_skills(r"gemara://[\w/.-]*\w"))
        self.assertTrue(found, "no resources found in the skills")
        for path, uri in found:
            with self.subTest(file=path.name, uri=uri):
                self.assertIn(uri, known, "not a resource on the pinned server")

    def test_named_files_exist(self):
        found = list(named_in_skills(r"(?<![\w./:-])[\w./-]+\.(?:md|py)\b"))
        self.assertTrue(found, "no file names found in the skills")
        for path, name in found:
            with self.subTest(file=path.name, name=name):
                self.assertTrue((path.parent / name).is_file(), "no such file")

    def test_threat_assessment_commands(self):
        self.check_commands("threat-assessment-wizard", FIXTURES / "threat-assessment-wizard")

    def test_control_catalog_commands(self):
        self.check_commands("control-catalog-wizard", FIXTURES / "control-catalog-wizard")

    def test_migration_commands(self):
        """Migrates the v0 artifacts, then checks what comes out."""
        with tempfile.TemporaryDirectory() as directory:
            for source in sorted((FIXTURES / "migration-wizard").glob("*.yaml")):
                result = self.server.request(
                    "tools/call",
                    name="migrate_gemara_artifact",
                    arguments={"artifact_content": source.read_text(encoding="utf-8")},
                )
                self.assertFalse(result.get("isError"), result["content"])
                for artifact in result["structuredContent"]["artifacts"]:
                    path = Path(directory, artifact["suggested_filename"])
                    path.write_text(artifact["content"], encoding="utf-8")
            self.check_commands("migration-wizard", directory)

    def check_commands(self, wizard, directory):
        """Runs each command the wizard prints. There has to be one for each artifact.

        A command has to accept the good artifact and reject an empty one, since a
        command that checks nothing would accept both.
        """
        commands = cue_commands(wizard)
        self.assertEqual(
            sorted(args[-1] for args in commands),
            sorted(path.name for path in Path(directory).iterdir()),
            f"{wizard} should print one cue vet command for each artifact",
        )
        for args in commands:
            with self.subTest(command=shlex.join(args)), tempfile.TemporaryDirectory() as empty:
                good = subprocess.run(args, cwd=directory, capture_output=True, encoding="utf-8")
                self.assertEqual(good.returncode, 0, good.stderr)
                Path(empty, args[-1]).write_text("{}\n", encoding="utf-8")
                bad = subprocess.run(args, cwd=empty, capture_output=True, encoding="utf-8")
                self.assertNotEqual(bad.returncode, 0, "the command accepts an empty artifact")


if __name__ == "__main__":
    unittest.main()
