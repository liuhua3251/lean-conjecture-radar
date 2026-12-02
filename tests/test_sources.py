import io
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from conjecture_radar import sources as s


def process(payload):
    return CompletedProcess([], 0, json.dumps(payload).encode(), b"")


def row(n, **extra):
    return dict(number=n, title=f"item {n}", html_url=f"https://github.com/a/b/issues/{n}",
                body="theorem name", state="open", assignees=[{"login": "owner"}], **extra)


def entry(n, **extra):
    return dict(id=f"PALOMAR-2026-11-01-{n:06}", version=2, title="Proof", abstract="abstract",
                formalization={"theorem_names": [f"Erdos{n}.main"]},
                source={"repository": "https://github.com/a/b"}, **extra)


def page(rows, total, cursor=None, revision=2):
    return dict(schema_version=1, revision=revision, totals={"results": total},
                entries=rows, next=cursor)


class SourcesTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cache = Path(self.temp.name) / "cache"

    def collect(self, name, **kwargs):
        return s.collect([name], self.cache, **kwargs)[name]

    def test_readonly_github_paging_and_types(self):
        def respond(args, **kwargs):
            self.assertEqual(args[:6], ["gh", "api", "--hostname", "github.com", "--method", "GET"])
            url = urlsplit(args[-1])
            query = parse_qs(url.query)
            self.assertEqual(query["per_page"], ["100"])
            if url.path.endswith("issues"):
                self.assertEqual(query["state"], ["open"])
                if query["page"] == ["1"]:
                    return process([row(n) for n in range(1, 100)] + [row(100, pull_request={})])
                return process([row(101, labels=[{"name": "AMS 05"}, {"name": "claimed"}])])
            self.assertEqual(query["state"], ["all"])
            closed = dict(row(6, merged_at="2026-11-02"), state="closed", draft=False)
            return process([row(5, merged_at=None, draft=True), closed, dict(row(7, merged_at=None), state="closed")])
        with patch.object(s.subprocess, "run", side_effect=respond) as gh:
            results = s.collect(["issues", "pulls"], self.cache)
        self.assertEqual(gh.call_count, 3)
        issues = results["issues"]["records"]
        self.assertEqual([r["number"] for r in issues], list(range(1, 100)) + [101])
        self.assertEqual(issues[0]["assignees"], ["owner"])
        self.assertEqual(issues[0]["body"], "theorem name")
        self.assertEqual(issues[-1]["labels"], ["AMS 05", "claimed"])
        self.assertEqual(issues[0]["labels"], [])
        self.assertEqual([r["state"] for r in results["pulls"]["records"]], ["open", "merged", "closed"])
        self.assertTrue(results["pulls"]["records"][0]["draft"])

    def test_palomar_cursor_and_complete_record(self):
        urls = []
        def get(req, **kwargs):
            urls.append(req.full_url)
            self.assertEqual(req.get_method(), "GET")
            if "/entries/" in req.full_url:
                return io.BytesIO(json.dumps(entry(2)).encode())
            cursor = parse_qs(urlsplit(req.full_url).query).get("cursor")
            data = page([entry(2, abbreviated=True)], 2) if cursor else page([entry(1)], 2, "token/+")
            return io.BytesIO(json.dumps(data).encode())
        with patch.object(s, "urlopen", side_effect=get):
            result = self.collect("palomar")
        self.assertTrue(result["complete"], result["detail"])
        self.assertEqual(len(urls), 3)
        self.assertIn("cursor=token%2F%2B", urls[1])
        self.assertIn("order=registered&trust=all", urls[1])
        self.assertTrue(urls[2].endswith("-000002-v2.json"))
        self.assertEqual(result["records"][1]["theorem_names"], ["Erdos2.main"])
        self.assertIn("version=2", result["records"][1]["url"])

    def test_refresh_conflict_discards_old_revision(self):
        conflict = HTTPError("https://example.invalid", 409, "revision changed", {}, None)
        with patch.object(s, "_http", side_effect=[page([entry(1)], 2, "c"), conflict,
                                                   page([entry(3)], 1, revision=3)]):
            result = self.collect("palomar")
        self.assertTrue(result["complete"], result)
        self.assertEqual([r["id"] for r in result["records"]], [entry(3)["id"]])

    def test_malformed_or_incomplete_registry_does_not_clear(self):
        cyclic = page([], 2, "seen")
        for payload in ({"entries": []}, page([], 3), dict(page([], 0), schema_version=42),
                        dict(page([], 0), dropped=["q"])):
            with self.subTest(payload=payload), patch.object(s, "_http", return_value=payload):
                self.assertFalse(self.collect("palomar")["complete"])
        with patch.object(s, "_http", side_effect=[page([entry(1)], 2, "seen"), cyclic]):
            partial = self.collect("palomar")
        self.assertFalse(partial["complete"])
        self.assertEqual(len(partial["records"]), 1)
        self.assertFalse(self.cache.exists())

    def test_truncated_recursive_tree_reads_children_with_pinned_sha(self):
        repo, tip, root, subtree = s.AGGREGATORS[2], "a"*40, "b"*40, "c"*40
        routes = {
            f"repos/{repo}": {"default_branch": "release/v1"},
            f"repos/{repo}/branches/release%2Fv1": {"commit": {"sha": tip, "commit": {"tree": {"sha": root}}}},
            f"repos/{repo}/git/trees/{root}?recursive=1": {"truncated": True, "tree": []},
            f"repos/{repo}/git/trees/{root}": {"truncated": False, "tree": [
                {"type": "tree", "sha": subtree, "path": "proofs"},
                {"type": "blob", "sha": "e"*40, "path": "README.md"}]},
            f"repos/{repo}/git/trees/{subtree}?recursive=1": {"truncated": False, "tree": [
                {"type": "blob", "sha": "d"*40, "path": "OEIS/A000224.lean"}]}}
        with patch.object(s, "_gh", side_effect=routes.__getitem__) as gh:
            result = self.collect(repo)
        self.assertTrue(result["complete"], result)
        self.assertEqual(gh.call_count, 5)
        rec = result["records"][0]
        self.assertEqual(rec["path"], "proofs/OEIS/A000224.lean")
        self.assertIn(tip, rec["url"])
        routes[f"repos/{repo}/git/trees/{root}"]["truncated"] = True
        with patch.object(s, "_gh", side_effect=routes.__getitem__):
            partial = self.collect(repo, refresh=True)
        self.assertFalse(partial["complete"])
        self.assertEqual(partial["records"], result["records"])

    def test_cache_scope_freshness_failure_offline_and_corruption(self):
        with patch.object(s, "_gh", return_value=[row(3)]):
            self.assertTrue(self.collect("issues", repo="a/b")["complete"])
        path, = self.cache.iterdir()
        old = path.stat().st_mtime_ns
        with patch.object(s, "_gh", side_effect=AssertionError("unexpected network")):
            self.assertEqual(self.collect("issues", repo="a/b", offline=True)["status"], "cached")
            self.assertFalse(self.collect("issues", repo="other/fork", offline=True)["complete"])
            self.assertEqual(self.collect("issues", repo="a/b", offline=True, ttl=0)["status"], "stale")
        self.assertEqual(old, path.stat().st_mtime_ns)
        with patch.object(s, "_gh", side_effect=FileNotFoundError("gh unavailable")):
            failed = self.collect("issues", repo="a/b", refresh=True)
        self.assertEqual(failed["records"][0]["number"], 3)
        self.assertFalse(failed["complete"])
        self.assertEqual(old, path.stat().st_mtime_ns)
        broken = json.loads(path.read_text(encoding="utf-8"))
        del broken["records"][0]["body"]
        path.write_text(json.dumps(broken), encoding="utf-8")
        self.assertFalse(self.collect("issues", repo="a/b", offline=True)["complete"])
        path.write_text("{", encoding="utf-8")
        self.assertFalse(self.collect("issues", repo="a/b", offline=True)["complete"])

    def test_missing_offline_creates_nothing(self):
        with patch.object(s, "_gh", side_effect=AssertionError), patch.object(s, "_http", side_effect=AssertionError):
            results = s.collect(s.GROUPS, self.cache, offline=True)
        self.assertTrue(all(not item["complete"] for item in results.values()))
        self.assertFalse(self.cache.exists())

    def test_gh_failure_returns_unknown(self):
        with patch.object(s.subprocess, "run", return_value=CompletedProcess([], 1, b"", b"HTTP 403 rate limit")):
            r = self.collect("issues")
        self.assertFalse(r["complete"])
        self.assertIn("rate limited", r["detail"])
