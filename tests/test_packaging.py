"""Packaging checks for the PlaceCall skill and its store manifests.

The Copilot package in copilot/ carries a copy of skills/placecall without the
OpenClaw and Hermes metadata, because GitHub's skill linter (vally) accepts
only string metadata values and a skill of at most 500 lines. OpenClaw reads
metadata.openclaw only as an object, so the main skill keeps it.
"""

import json
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "placecall"
COPILOT = ROOT / "copilot"
COPILOT_SKILL = COPILOT / "skills" / "placecall"
HUB_KEYS = ("openclaw", "hermes")
MCP_URL = "https://api.voygr.tech/mcp"
VALLY_MAX_LINES = 500


def frontmatter(path):
    text = path.read_text()
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, f"{path} has no frontmatter"
    return yaml.safe_load(match.group(1)), text[match.end():]


def without_hub_metadata(text):
    """The main SKILL.md with the metadata.openclaw and metadata.hermes blocks cut."""
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        if re.match(r"^  (openclaw|hermes):", line):
            skipping = True
            continue
        if skipping and (line.startswith("   ") or line.startswith("  - ")):
            continue
        skipping = False
        out.append(line)
    return "".join(out)


def load(path):
    return json.loads((ROOT / path).read_text())


class TestSkillSize(unittest.TestCase):
    def test_main_skill_fits_vally_line_limit(self):
        lines = (SKILL / "SKILL.md").read_text().count("\n")
        self.assertLessEqual(lines, VALLY_MAX_LINES)

    def test_copilot_skill_fits_vally_line_limit(self):
        lines = (COPILOT_SKILL / "SKILL.md").read_text().count("\n")
        self.assertLessEqual(lines, VALLY_MAX_LINES)


class TestSafetyRulesStayInBody(unittest.TestCase):
    """Trimming must not move the rules that stop a duplicate call, a key leak
    or a blind retry out of the body the agent always reads."""

    def setUp(self):
        _, body = frontmatter(SKILL / "SKILL.md")
        self.body = " ".join(body.split())

    def test_key_is_never_printed(self):
        self.assertIn("never print or echo the value", self.body)

    def test_no_credential_hunting(self):
        self.assertIn("Do not search the filesystem for credential files", self.body)

    def test_idempotency_key_rule(self):
        self.assertIn("generate a new UUID per call", self.body)
        self.assertIn("Send the same value only to retry that same call", self.body)

    def test_failed_or_timed_out_section(self):
        self.assertIn("### `POST /calls` failed or timed out? The call may still have been placed.", self.body)
        self.assertIn("Do not retry yet.", self.body)

    def test_402_stop(self):
        self.assertIn("A `402` means the balance can't cover the request", self.body)
        self.assertIn("Never retry a `402`", self.body)

    def test_outcome_event_leads_to_get_call(self):
        # The stream's outcome event is not the report: the agent must fetch
        # the saved result and the transcript before it answers.
        self.assertIn("### OUTCOME ###`: the call has ended, and the loop printed "
                      "`GET /calls/{call_id}`. If its `result` is null, poll it (below) until "
                      "it is non-null. Report from that response, `transcript_full` included",
                      self.body)

    def test_poll_loop_fetches_the_call_on_outcome(self):
        # A fresh agent rewrote the loop's labels and stopped at the event, so
        # the fetch itself lives in the loop, not only in prose after it.
        self.assertIn("grep -q '^event: outcome' && { echo \"### OUTCOME — done ###\" "
                      "curl -s -H \"X-API-Key: $PLACECALL_API_KEY\" "
                      "\"https://api.voygr.tech/calls/$ID\"; break; }", self.body)


class TestCopilotCopy(unittest.TestCase):
    def test_copy_equals_main_skill_minus_hub_metadata(self):
        main = (SKILL / "SKILL.md").read_text()
        copy = (COPILOT_SKILL / "SKILL.md").read_text()
        self.assertEqual(copy, without_hub_metadata(main),
                         "copilot/skills/placecall/SKILL.md must be skills/placecall/SKILL.md "
                         "without metadata.openclaw and metadata.hermes")

    def test_copy_has_the_same_files_besides_skill_md(self):
        def files(root):
            return {p.relative_to(root): p.read_bytes() for p in root.rglob("*")
                    if p.is_file() and p.relative_to(root) != Path("SKILL.md")}
        main, copy = files(SKILL), files(COPILOT_SKILL)
        self.assertEqual(sorted(map(str, main)), sorted(map(str, copy)))
        self.assertEqual([str(p) for p in main if main[p] != copy[p]], [])

    def test_copy_metadata_values_are_strings(self):
        meta, _ = frontmatter(COPILOT_SKILL / "SKILL.md")
        for key, value in meta["metadata"].items():
            with self.subTest(key=key):
                self.assertIsInstance(value, str)

    def test_main_skill_keeps_hub_metadata_objects(self):
        meta, _ = frontmatter(SKILL / "SKILL.md")
        self.assertEqual(meta["metadata"]["openclaw"]["primaryEnv"], "PLACECALL_API_KEY")
        self.assertIsInstance(meta["metadata"]["hermes"], dict)

    def test_agent_plugins_manifest(self):
        p = load("copilot/plugin.json")
        claude = load(".claude-plugin/plugin.json")
        self.assertEqual(p["$schema"], "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json")
        self.assertEqual(set(p), {"$schema", "name", "version", "description", "author",
                                  "homepage", "repository", "license", "keywords"})
        for key in set(p) - {"$schema"}:
            with self.subTest(key=key):
                self.assertEqual(p[key], claude[key])

    def test_agent_plugins_mcp(self):
        m = load("copilot/mcp.json")
        self.assertEqual(m["$schema"], "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json")
        self.assertEqual(m["mcpServers"], {"placecall": {"type": "streamable-http", "url": MCP_URL}})

    def test_copilot_package_lives_only_in_copilot_dir(self):
        # A root plugin.json would make Copilot install the skill with the hub metadata.
        self.assertFalse((ROOT / "plugin.json").exists())
        self.assertFalse((ROOT / "mcp.json").exists())


class TestSearchKeywords(unittest.TestCase):
    """Store search matches these words (VOYG-1438 top-listing study, Dec 2026)."""

    MANIFESTS = (".claude-plugin/plugin.json", ".codex-plugin/plugin.json",
                 ".cursor-plugin/plugin.json", "copilot/plugin.json")

    def keywords(self, path):
        data = load(path)
        return data["plugins"][0]["keywords"] if "plugins" in data else data["keywords"]

    def test_keywords_match_across_manifests(self):
        expected = self.keywords(".claude-plugin/plugin.json")
        for path in (*self.MANIFESTS, ".claude-plugin/marketplace.json"):
            with self.subTest(path=path):
                self.assertEqual(self.keywords(path), expected)

    def test_keywords_cover_search_phrases(self):
        keywords = self.keywords(".claude-plugin/plugin.json")
        for word in ("phone-call", "ai-phone-call", "call-business", "reservations", "appointments"):
            with self.subTest(word=word):
                self.assertIn(word, keywords)
        self.assertEqual(len(keywords), len(set(keywords)))
        for word in keywords:
            with self.subTest(word=word):
                self.assertRegex(word, r"^[a-z0-9]+(-[a-z0-9]+)*$")

    def test_skill_description_opens_with_search_phrase(self):
        for path in (SKILL / "SKILL.md", COPILOT_SKILL / "SKILL.md"):
            with self.subTest(path=str(path.relative_to(ROOT))):
                description = frontmatter(path)[0]["description"]
                self.assertTrue(description.startswith("Make AI phone calls"))
                self.assertLessEqual(len(description), 1024)

    def test_hub_tags_cover_search_phrases(self):
        meta = frontmatter(SKILL / "SKILL.md")[0]["metadata"]
        for hub in HUB_KEYS:
            tags = meta[hub]["tags"]
            with self.subTest(hub=hub):
                self.assertIn("phone-call", tags)
                self.assertIn("ai-phone-call", tags)
                self.assertEqual(len(tags), len(set(tags)))


class TestVersions(unittest.TestCase):
    def test_versions_match(self):
        version = load(".claude-plugin/plugin.json")["version"]
        manifests = {
            ".claude-plugin/marketplace.json": load(".claude-plugin/marketplace.json")["plugins"][0]["version"],
            ".codex-plugin/plugin.json": load(".codex-plugin/plugin.json")["version"],
            ".cursor-plugin/plugin.json": load(".cursor-plugin/plugin.json")["version"],
            "gemini-extension.json": load("gemini-extension.json")["version"],
            "copilot/plugin.json": load("copilot/plugin.json")["version"],
            "skills/placecall/SKILL.md": frontmatter(SKILL / "SKILL.md")[0]["metadata"]["version"],
        }
        for path, value in manifests.items():
            with self.subTest(path=path):
                self.assertEqual(value, version)

    def test_client_version_markers_match(self):
        version = load(".claude-plugin/plugin.json")["version"]
        for path in [*ROOT.glob("skills/placecall/**/*.md"), *ROOT.glob("copilot/**/*.md"),
                     ROOT / "AGENTS.md", ROOT / "README.md"]:
            for marker in re.findall(r"placecall-skill/([0-9.]+)", path.read_text()):
                with self.subTest(path=str(path.relative_to(ROOT))):
                    self.assertEqual(marker, version)


class TestClaudeDirectory(unittest.TestCase):
    def test_bundle_text_has_no_web_addresses(self):
        # Anthropic's policy check refused 6.5.6 for web addresses in README.md.
        # Links belong in plugin.json's link fields (homepage, privacyPolicyUrl).
        for path in (ROOT / "claude-directory").rglob("*.md"):
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertIsNone(re.search(r"https?://|www\.", path.read_text()))

    def test_bundle_text_has_no_command_words(self):
        # The directory refused 6.5.8 for "Commands in the plugin's text"; its
        # check matches words, so the bundle's prose stays in product language.
        banned = re.compile(
            r"install|download|\bcurl\b|\bwget\b|\bnpx\b|\bnpm\b|\bpip\b|\bbrew\b|\buv\b|"
            r"\bshell\b|terminal|command|\$|\.json|\.env|\.mcp|\.com\b|\.tech\b|"
            r"MCP server|API[- ]key|API-only|\bkeys?\b|token|credential|```",
            re.I,
        )
        texts = {str(p.relative_to(ROOT)): p.read_text() for p in (ROOT / "claude-directory").rglob("*.md")}
        texts["claude-directory/.claude-plugin/plugin.json description"] = load(
            "claude-directory/.claude-plugin/plugin.json")["description"]
        for name, text in texts.items():
            with self.subTest(path=name):
                self.assertEqual(banned.findall(text), [])


class TestRecordingNotice(unittest.TestCase):
    """The opening's "on a transcribed line" is the recording notice.

    Claude's directory refused 6.5.8 as recording "without their knowledge"
    because our own text said the opening "does not say that the call is
    recorded". No shipped text may claim the notice is missing.
    """

    # Any wording that says the notice leaves recording out: "does not say
    # that the call is recorded", "not that the call is recorded", "never
    # mentions recording".
    DENIAL = re.compile(
        r"(?:does not|doesn't|never|not) (?:say|says|mention|mentions)\b[^.]{0,40}record"
        r"|\bnot that\b[^.]{0,30}record",
        re.IGNORECASE,
    )

    def test_no_text_denies_the_recording_notice(self):
        files = [p for p in ROOT.rglob("*")
                 if p.suffix in {".md", ".json", ".toml", ".yaml", ".yml"}
                 and p.is_file()
                 and not any(part in {".git", "node_modules", "tests"} for part in p.parts)]
        self.assertTrue(files)
        for path in files:
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertIsNone(self.DENIAL.search(path.read_text(errors="ignore")))


    def test_listing_says_how_the_business_is_told(self):
        # 6.5.8-r2 was refused with "nothing says they are told": the
        # directory wants a plain sentence on how the called business learns
        # the call is recorded.
        sentence = ("The business is told at the start: every call opens with a "
                    "recording notice that says it is on a transcribed line, and "
                    "if asked, the agent confirms the call is recorded.")
        description = json.loads((ROOT / "claude-directory/.claude-plugin/plugin.json").read_text())["description"]
        readme = (ROOT / "claude-directory/README.md").read_text()
        for name, text in (("plugin.json description", description), ("README.md", readme)):
            with self.subTest(file=name):
                self.assertIn(sentence, text)

    def test_directory_readme_only_repeats_the_description(self):
        # 6.5.8-r3 was refused for "Commands in the plugin's text" in
        # README.md (install), while the same scan passed plugin.json's
        # description. The README keeps only that checked text.
        description = json.loads((ROOT / "claude-directory/.claude-plugin/plugin.json").read_text())["description"]
        readme = (ROOT / "claude-directory/README.md").read_text()
        self.assertEqual(readme, "# PlaceCall for the Claude plugin directory\n\n" + description + "\n")

if __name__ == "__main__":
    unittest.main()
