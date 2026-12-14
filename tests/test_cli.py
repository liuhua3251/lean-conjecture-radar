"""End-to-end CLI checks using a small independent checkout and no network."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from conjecture_radar.cli import main


class DocumentLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.ids = set()
        self.snapshot = None
        self._reading_snapshot = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "a" and attributes.get("href"):
            self.links.append(attributes["href"])
        if attributes.get("id"):
            self.ids.add(attributes["id"])
        if tag == "script" and attributes.get("id") == "radar-data":
            self._reading_snapshot = True

    def handle_data(self, text):
        if self._reading_snapshot:
            self.snapshot = json.loads(text)

    def handle_endtag(self, tag):
        if tag == "script":
            self._reading_snapshot = False


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repo = self.root / "fixture"
        self.cache = self.root / "empty-cache"
        isolated_cache = patch.dict(os.environ, {"XDG_CACHE_HOME": os.fspath(self.root / "xdg")})
        isolated_cache.start()
        self.addCleanup(isolated_cache.stop)
        folder = self.repo / "FormalConjectures" / "OEIS"
        folder.mkdir(parents=True)
        (folder / "12345.lean").write_text(
            """module
public import FormalConjecturesUtil
/-!
# Fixture sequence A012345
-/
@[expose] public section
namespace OeisA12345

/-- A target with an outstanding proof. -/
@[category research solved, AMS 11]
theorem missingProof : True := by
  sorry

/-- A theorem proved in this source file. -/
@[category research solved, AMS 11]
theorem alreadyProved : True := by
  trivial

/-- A different, mathematically open question. -/
@[category research open, AMS 11]
theorem stillOpen : True := by
  sorry

@[category research solved, AMS 11,
  formal_proof using lean4 at "https://example.org/formal/a012345"]
theorem linkedProof : True := by
  sorry
end OeisA12345
""",
            encoding="utf-8",
        )

    def invoke(self, *args, expected_code=0):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main([os.fspath(arg) for arg in args])
        self.assertEqual(code, expected_code, stderr.getvalue())
        return stdout.getvalue()

    def ranked(self, command, *args):
        return self.invoke(
            command, "--repo-dir", self.repo, "--cache-dir", self.cache,
            "--offline", *args,
        )

    @staticmethod
    def inventory(records):
        def collect(names, cache_dir, *, offline, **options):
            if not offline:
                raise AssertionError("fixture only serves offline inventories")
            return {name: {"records": records.get(name, []), "complete": True, "status": "cached",
                           "detail": "complete fixture inventory", "fetched_at": 1700000000}
                    for name in names}
        return collect

    @staticmethod
    def issue(number, body, title=None):
        return {"number": number, "title": title or f"OEIS A{990000 + number}",
                "body": body, "state": "open", "assignees": [],
                "url": f"https://github.com/google-deepmind/formal-conjectures/issues/{number}"}

    def test_issue_queue_accepts_only_unassigned_explicitly_available_open_issues(self):
        checked = "- [X] This issue is up for grabs: I would like to see this conjecture added by somebody else"
        items = [
            self.issue(1, checked, "OEIS A990001"), self.issue(2, checked.replace("[X]", "[ ]")),
            self.issue(3, checked + "\n- [x] I plan on adding this conjecture to the repository"),
            self.issue(4, checked + "\n- [x] I plan on working on this issue"),
            dict(self.issue(5, checked), assignees=["volunteer"]),
            dict(self.issue(6, checked), state="closed"),
            self.issue(7, "> " + checked),
            self.issue(8, "```markdown\n" + checked + "\n```"),
            self.issue(9, checked, "OEIS A990009"),
        ]
        pull = {"number": 901, "state": "open", "title": "formalize OEIS A990009",
                "body": "Closes #9",
                "url": "https://github.com/google-deepmind/formal-conjectures/pull/901"}
        with patch("conjecture_radar.cli.collect", side_effect=self.inventory(
                {"issues": items, "pulls": [pull]})):
            report = json.loads(self.ranked("up-for-grabs", "--topic", "oeis"))
        self.assertTrue(report["complete"])
        rows = {r["number"]: r for r in report["results"]}
        self.assertEqual(set(rows), {1, 9})
        self.assertEqual(rows[1]["status"], "clear")
        self.assertEqual(rows[9]["status"], "collision")
        self.assertIn(pull["url"], [hit["url"] for hit in rows[9]["evidence"]])

    def test_fully_checked_solved_inventory_can_clear_a_candidate(self):
        with patch("conjecture_radar.cli.collect", side_effect=self.inventory({})):
            full = json.loads(self.ranked("unclaimed-solved"))
            view = json.loads(self.ranked("unclaimed-solved", "--status", "clear"))
        self.assertTrue(full["complete"])
        self.assertEqual([r["status"] for r in full["results"]], ["clear"])
        self.assertEqual(view["results"], full["results"])

    def test_registry_proof_and_claimed_issue_reach_same_solved_candidate(self):
        registry_url = "https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-02-000123"
        reg = {"title": "Verified sequence theorem",
               "theorem_names": ["OeisA12345.missingProof"], "url": registry_url}
        own = self.issue(20, "- [x] I plan on adding this conjecture to the repository",
                         "Proof for OEIS A012345")
        with patch("conjecture_radar.cli.collect",
                   side_effect=self.inventory({"issues": [own], "palomar": [reg]})):
            result = json.loads(self.ranked("unclaimed-solved", "--status", "collision"))
        self.assertEqual(len(result["results"]), 1)
        evidence = {hit["url"] for hit in result["results"][0]["evidence"]}
        self.assertIn(registry_url, evidence)
        self.assertIn(own["url"], evidence)

    def test_empty_offline_issue_feed_has_no_candidates(self):
        with patch("conjecture_radar.sources._gh", side_effect=AssertionError("offline called gh")), \
             patch("conjecture_radar.sources._http", side_effect=AssertionError("offline called HTTP")):
            report = json.loads(self.ranked("up-for-grabs"))
        self.assertEqual(report["results"], [])
        self.assertFalse(report["complete"])
        self.assertEqual(set(report["sources"]), {"issues", "pulls"})
        self.assertTrue(all(not s["complete"] for s in report["sources"].values()))
        self.assertFalse(self.cache.exists())

    def test_require_complete_writes_an_explanatory_report_before_returning_3(self):
        output = self.root / "partial.json"
        self.invoke("unclaimed-solved", "--repo-dir", self.repo, "--cache-dir", self.cache,
                    "--offline", "--require-complete", "--out", output, expected_code=3)
        self.assertFalse(json.loads(output.read_text(encoding="utf-8"))["complete"])

    def test_offline_unknown_proof_never_qualifies_as_clear(self):
        report = json.loads(self.ranked("unclaimed-solved"))
        self.assertEqual(len(report["results"]), 1)
        candidate = report["results"][0]
        self.assertIn("missingProof", json.dumps(candidate))
        self.assertEqual(candidate["status"], "unknown")
        self.assertEqual(json.loads(self.ranked("unclaimed-solved", "--status", "clear"))["results"], [])
        self.assertEqual(
            json.loads(self.ranked("unclaimed-solved", "--status", "unknown"))["results"],
            report["results"],
        )

    def test_source_scan_writes_roundtrippable_utf8_json(self):
        output = self.root / "扫描结果.json"
        displayed = json.loads(self.invoke("scan-repo", self.repo))
        self.invoke("scan-repo", self.repo, "--out", output)
        stored = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(stored["declarations"], displayed["declarations"])
        rows = {row["full_name"]: row for row in stored["declarations"]}
        self.assertEqual(set(rows), {
            "OeisA12345.missingProof", "OeisA12345.alreadyProved",
            "OeisA12345.stillOpen", "OeisA12345.linkedProof",
        })
        missing = rows["OeisA12345.missingProof"]
        self.assertEqual(missing["path"], "FormalConjectures/OEIS/12345.lean")
        self.assertEqual(missing["ams"], [11])
        self.assertTrue(missing["sorry"])
        self.assertFalse(rows["OeisA12345.alreadyProved"]["sorry"])
        self.assertEqual(rows["OeisA12345.stillOpen"]["category"], "research open")

    def test_ranked_export_respects_ams_filter(self):
        included = json.loads(self.ranked("unclaimed-solved", "--ams", "11"))
        excluded = json.loads(self.ranked("unclaimed-solved", "--ams", "20"))
        self.assertIn("missingProof", json.dumps(included["results"]))
        self.assertEqual(excluded["results"], [])
        output = self.root / "report.md"
        self.ranked("unclaimed-solved", "--format", "markdown", "--out", output)
        self.assertIn("missingProof", output.read_text(encoding="utf-8"))

    def test_html_export_contains_inventory_rankings_and_source_coverage(self):
        out = self.root / "radar.html"
        self.invoke("html", "--repo-dir", self.repo, "--offline", "--cache-dir", self.cache,
                    "--out", out)
        document = DocumentLinks()
        document.feed(out.read_text(encoding="utf-8"))
        self.assertIsNotNone(document.snapshot)
        data = document.snapshot
        self.assertEqual(len(data["declarations"]), 4)
        linked = next(d for d in data["declarations"] if d["name"] == "linkedProof")
        self.assertEqual([proof["link"] for proof in linked["formal_proofs"]],
                         ["https://example.org/formal/a012345"])
        self.assertEqual(data["solved"][0]["status"], "unknown")
        self.assertEqual(data["issues"], [])
        self.assertTrue(data["sources"])
        self.assertTrue(all(not record["complete"] for record in data["sources"].values()))
        for link in document.links:
            if link.startswith("#"):
                self.assertIn(link[1:], document.ids)

    def test_scan_will_not_overwrite_checkout_files(self):
        source = self.repo / "FormalConjectures" / "OEIS" / "12345.lean"
        before = source.read_bytes()
        self.invoke("scan-repo", self.repo, "--cache-dir", self.cache, "--out", source,
                    expected_code=2)
        self.assertEqual(source.read_bytes(), before)

    def test_unclaimed_solved_category_filters(self):
        extra = self.repo / "FormalConjectures" / "ErdosProblems"
        extra.mkdir(parents=True)
        (extra / "859.lean").write_text(
            """module
public import FormalConjecturesUtil
@[expose] public section
namespace Erdos859
@[category textbook, AMS 11]
lemma textbookTodo : True := by
  sorry
end Erdos859
""",
            encoding="utf-8",
        )
        with patch("conjecture_radar.cli.collect", side_effect=self.inventory({})):
            default_rows = json.loads(self.ranked("unclaimed-solved"))["results"]
            textbook_rows = json.loads(self.ranked("unclaimed-solved", "--category", "textbook"))["results"]
            all_rows = json.loads(self.ranked("unclaimed-solved", "--category", "all"))["results"]
        self.assertEqual([r["name"] for r in default_rows], ["missingProof"])
        self.assertEqual([r["name"] for r in textbook_rows], ["textbookTodo"])
        self.assertEqual({r["name"] for r in all_rows}, {"missingProof", "stillOpen", "textbookTodo"})

    def test_check_cli_clear_and_markdown(self):
        with patch("conjecture_radar.cli.collect", side_effect=self.inventory({})):
            report = json.loads(self.ranked("check", "Erdos859.positive_density", "Erdős 859"))
            md = self.ranked("check", "Erdos859.positive_density", "--format", "markdown")
        self.assertTrue(report["complete"])
        self.assertEqual(report["result"]["status"], "clear")
        self.assertEqual(report["result"]["full_name"], "erdos859.positive_density")
        self.assertIn({"family": "Erdős", "id": "859"}, report["result"]["identities"])
        self.assertIn("## Evidence (0)", md)
        self.assertIn("- **Status:** clear", md)

    def test_check_cli_collision_palomar_pr_and_local_fail_on_collision(self):
        reg_url = "https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-08-000099"
        feeds = {
            "palomar": [{
                "title": "Proof of OeisA12345.missingProof",
                "theorem_names": ["OeisA12345.missingProof"],
                "url": reg_url,
            }],
            "pulls": [{
                "number": 8909, "state": "open", "title": "prove OeisA12345.missingProof",
                "body": "", "url": "https://github.com/google-deepmind/formal-conjectures/pull/8909",
            }],
        }
        with patch("conjecture_radar.cli.collect", side_effect=self.inventory(feeds)):
            out = self.invoke(
                "check", "OEIS A012345", "--name", "OeisA12345.missingProof",
                "--repo-dir", self.repo, "--cache-dir", self.cache, "--offline",
                "--fail-on-collision", expected_code=1,
            )
        report = json.loads(out)
        self.assertEqual(report["result"]["status"], "collision")
        urls = {hit["url"] for hit in report["result"]["evidence"]}
        self.assertIn(reg_url, urls)
        self.assertIn("https://github.com/google-deepmind/formal-conjectures/pull/8909", urls)

    def test_check_cli_require_complete_and_fast_open_prs_forwarding(self):
        seen = {}

        def fake_collect(names, cache_dir, *, offline, refresh, ttl, fast_open_prs=False):
            seen["fast_open_prs"] = fast_open_prs
            return {
                name: {
                    "records": [],
                    "complete": name != "pulls" or not fast_open_prs,
                    "status": "live-open-only" if name == "pulls" and fast_open_prs else "live",
                    "detail": "partial" if name == "pulls" and fast_open_prs else "ok",
                    "fetched_at": 1700000000,
                }
                for name in names
            }

        with patch("conjecture_radar.cli.collect", side_effect=fake_collect):
            out = self.invoke(
                "check", "Erdos 99999", "--repo-dir", self.repo, "--cache-dir", self.cache,
                "--fast-open-prs", "--require-complete", expected_code=3,
            )
        self.assertTrue(seen["fast_open_prs"])
        report = json.loads(out)
        self.assertFalse(report["complete"])
        self.assertEqual(report["result"]["status"], "unknown")

    def test_check_cli_issue_flag_and_markdown_short_alias(self):
        feeds = {"pulls": [{
            "number": 9001, "state": "open", "title": "formalize OEIS",
            "body": "Closes #4242", "url": "https://github.com/google-deepmind/formal-conjectures/pull/9001",
        }]}
        with patch("conjecture_radar.cli.collect", side_effect=self.inventory(feeds)):
            md = self.ranked("check", "OEIS A777777", "--issue", "4242", "--format", "md")
        self.assertIn("- **Status:** collision", md)
        self.assertIn("pull/9001", md)

    def test_unclaimed_solved_repeatable_category_and_fast_open_prs(self):
        calls = []

        def fake_collect(names, cache_dir, *, offline, refresh, ttl, fast_open_prs=False):
            calls.append(fast_open_prs)
            return self.inventory({})(names, cache_dir, offline=True)

        with patch("conjecture_radar.cli.collect", side_effect=fake_collect):
            rows = json.loads(self.ranked(
                "unclaimed-solved", "--category", "research open", "--category", "research solved",
                "--fast-open-prs",
            ))["results"]
        self.assertEqual(calls, [True])
        self.assertEqual({r["name"] for r in rows}, {"missingProof", "stillOpen"})


if __name__ == "__main__":
    unittest.main()
