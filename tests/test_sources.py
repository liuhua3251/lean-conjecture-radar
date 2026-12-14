import io
import json
import ssl
import subprocess
from http.client import HTTPException, RemoteDisconnected
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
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

    def test_http_retries_transient_errors_with_backoff(self):
        for err in (
            URLError("eof"),
            ssl.SSLError("EOF occurred"),
            RemoteDisconnected("closed"),
            TimeoutError("timed out"),
            HTTPError("https://example.invalid", 503, "busy", {}, None),
        ):
            sleeps = []
            with self.subTest(err=type(err).__name__), patch.object(
                s, "urlopen", side_effect=[err, err, io.BytesIO(json.dumps({"ok": True}).encode())]
            ) as mock_open:
                payload = s._http("https://example.invalid", retries=3, backoff=1.0, sleep=sleeps.append)
            self.assertEqual(payload, {"ok": True})
            self.assertEqual(mock_open.call_count, 3)
            self.assertEqual(sleeps, [1.0, 2.0])

    def test_http_does_not_retry_404_or_409_and_raises_after_exhausting_retries(self):
        for code in (404, 409):
            sleeps = []
            err = HTTPError("https://example.invalid", code, f"err {code}", {}, None)
            with self.subTest(code=code), patch.object(s, "urlopen", side_effect=err) as mock_open:
                with self.assertRaises(HTTPError) as ctx:
                    s._http("https://example.invalid", retries=3, backoff=1.0, sleep=sleeps.append)
            self.assertEqual(ctx.exception.code, code)
            self.assertEqual(mock_open.call_count, 1)
            self.assertEqual(sleeps, [])
        sleeps = []
        with patch.object(s, "urlopen", side_effect=[URLError("down")] * 3) as mock_open:
            with self.assertRaises(URLError):
                s._http("https://example.invalid", retries=2, backoff=1.0, sleep=sleeps.append)
        self.assertEqual(mock_open.call_count, 3)
        self.assertEqual(sleeps, [1.0, 2.0])

    def test_gh_retries_transient_errors_and_never_retries_404_rate_limit_or_missing_exe(self):
        sleeps = []
        side = [
            CompletedProcess([], 1, b"", b"Post EOF"),
            CompletedProcess([], 1, b"", b"HTTP 502 Bad Gateway"),
            CompletedProcess([], 0, b'{"ok": 1}', b""),
        ]
        with patch.object(s.subprocess, "run", side_effect=side) as m:
            self.assertEqual(s._gh("repos/a/b", retries=2, backoff=1.0, sleep=sleeps.append), {"ok": 1})
        self.assertEqual(m.call_count, 3)
        self.assertEqual(sleeps, [1.0, 2.0])

        sleeps = []
        with patch.object(s.subprocess, "run",
                          side_effect=[subprocess.TimeoutExpired("gh", 60),
                                       CompletedProcess([], 0, b'{"ok": 2}', b"")]) as m:
            self.assertEqual(s._gh("repos/a/b", retries=2, backoff=0.5, sleep=sleeps.append), {"ok": 2})
        self.assertEqual(sleeps, [0.5])

        for stderr in (b"HTTP 404 Not Found", b"API rate limit exceeded"):
            sleeps = []
            with patch.object(s.subprocess, "run", return_value=CompletedProcess([], 1, b"", stderr)) as m:
                with self.assertRaises(s.Incomplete):
                    s._gh("repos/a/b", retries=2, backoff=1.0, sleep=sleeps.append)
            self.assertEqual(m.call_count, 1)
            self.assertEqual(sleeps, [])

        with patch.object(s.subprocess, "run", side_effect=FileNotFoundError("no gh")):
            with self.assertRaises(FileNotFoundError):
                s._gh("repos/a/b")

    def test_fast_open_prs_graphql_pagination_and_cache_isolation(self):
        page1 = {
            "data": {
                "repository": {
                    "pullRequests": {
                        "pageInfo": {"hasNextPage": True, "endCursor": "CUR1"},
                        "nodes": [{
                            "number": 10,
                            "title": "feat: open PR 10",
                            "body": "body 10",
                            "url": "https://github.com/a/b/pull/10",
                            "isDraft": True,
                            "author": {"login": "alice"},
                            "assignees": {"nodes": [{"login": "bob"}]},
                            "labels": {"nodes": [{"name": "triage"}]},
                        }],
                    }
                }
            }
        }
        page2 = {
            "data": {
                "repository": {
                    "pullRequests": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [{
                            "number": 11,
                            "title": "feat: open PR 11",
                            "body": None,
                            "url": "https://github.com/a/b/pull/11",
                            "isDraft": False,
                            "author": None,
                            "assignees": {"nodes": []},
                            "labels": {"nodes": []},
                        }],
                    }
                }
            }
        }
        calls = []

        def respond(args, **kwargs):
            calls.append(args)
            if "graphql" in args:
                if "cursor=CUR1" in args:
                    return process(page2)
                return process(page1)
            return process([dict(row(1, merged_at="2026-12-01"), state="closed")])

        with patch.object(s.subprocess, "run", side_effect=respond):
            fast = s.collect(["pulls"], self.cache, repo="a/b", fast_open_prs=True)["pulls"]
            rest = s.collect(["pulls"], self.cache, repo="a/b", fast_open_prs=False)["pulls"]
        self.assertFalse(fast["complete"])
        self.assertEqual(fast["status"], "live-open-only")
        self.assertEqual([r["number"] for r in fast["records"]], [10, 11])
        self.assertEqual(fast["records"][0]["assignees"], ["bob"])
        self.assertEqual(fast["records"][0]["labels"], ["triage"])
        self.assertEqual(fast["records"][1]["author"], "")
        self.assertTrue(rest["complete"])
        self.assertEqual([r["number"] for r in rest["records"]], [1])

        with patch.object(s.subprocess, "run", side_effect=AssertionError("should use cache")):
            fast_cached = s.collect(["pulls"], self.cache, repo="a/b", fast_open_prs=True)["pulls"]
        self.assertFalse(fast_cached["complete"])
        self.assertEqual(fast_cached["status"], "cached-open-only")
        self.assertEqual(len(fast_cached["records"]), 2)

    def test_fast_open_prs_graphql_rejects_errors_and_cyclic_cursor(self):
        with patch.object(s, "_run_gh", return_value={"errors": [{"message": "bad"}]}):
            res = self.collect("pulls", repo="a/b", fast_open_prs=True)
        self.assertFalse(res["complete"])
        self.assertEqual(res["status"], "unavailable")

        cyclic = {
            "data": {
                "repository": {
                    "pullRequests": {
                        "pageInfo": {"hasNextPage": True, "endCursor": "SAME"},
                        "nodes": [{
                            "number": 10, "title": "t", "body": "",
                            "url": "https://github.com/a/b/pull/10", "isDraft": False,
                            "author": {"login": "a"}, "assignees": {"nodes": []},
                            "labels": {"nodes": []},
                        }],
                    }
                }
            }
        }
        with patch.object(s, "_run_gh", return_value=cyclic):
            res = self.collect("pulls", repo="a/b", fast_open_prs=True)
        self.assertFalse(res["complete"])
        self.assertEqual(res["status"], "partial")
        self.assertEqual(len(res["records"]), 1)

    def test_http_does_not_retry_client_400_401(self):
        for code in (400, 401):
            sleeps = []
            err = HTTPError("https://example.invalid", code, "client error", {}, None)
            with patch.object(s, "urlopen", side_effect=err) as mock_open:
                with self.assertRaises(HTTPError):
                    s._http("https://example.invalid", retries=3, backoff=1.0, sleep=sleeps.append)
            self.assertEqual(mock_open.call_count, 1)
            self.assertEqual(sleeps, [])

    def test_gh_retries_tls_and_connection_reset_messages(self):
        sleeps = []
        side = [
            CompletedProcess([], 1, b"", b"tls handshake timeout"),
            CompletedProcess([], 1, b"", b"read: connection reset by peer"),
            CompletedProcess([], 0, b'{"ok": true}', b""),
        ]
        with patch.object(s.subprocess, "run", side_effect=side) as m:
            self.assertEqual(s._gh("repos/a/b", retries=2, backoff=1.0, sleep=sleeps.append), {"ok": True})
        self.assertEqual(m.call_count, 3)
        self.assertEqual(sleeps, [1.0, 2.0])

    def test_fast_open_prs_graphql_rejects_empty_nonterminal_and_duplicate_pr(self):
        empty_page = {
            "data": {"repository": {"pullRequests": {
                "pageInfo": {"hasNextPage": True, "endCursor": "C1"}, "nodes": []
            }}}
        }
        dup_page = {
            "data": {"repository": {"pullRequests": {
                "pageInfo": {"hasNextPage": False, "endCursor": None},
                "nodes": [
                    {"number": 5, "title": "a", "body": "", "url": "u1", "isDraft": False,
                     "author": {"login": "x"}, "assignees": {"nodes": []}, "labels": {"nodes": []}},
                    {"number": 5, "title": "b", "body": "", "url": "u2", "isDraft": False,
                     "author": {"login": "y"}, "assignees": {"nodes": []}, "labels": {"nodes": []}},
                ],
            }}}
        }
        for payload, expected_status in ((empty_page, "unavailable"), (dup_page, "partial")):
            with patch.object(s, "_run_gh", return_value=payload):
                self.assertEqual(self.collect("pulls", repo="a/b", fast_open_prs=True)["status"], expected_status)

    def test_gh_failure_returns_unknown(self):
        with patch.object(s.subprocess, "run", return_value=CompletedProcess([], 1, b"", b"HTTP 403 rate limit")):
            r = self.collect("issues")
        self.assertFalse(r["complete"])
        self.assertIn("rate limited", r["detail"])
