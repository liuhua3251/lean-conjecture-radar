import unittest

from conjecture_radar.matching import AGGREGATORS, available, check_target, identities, rank_issues, rank_solved


def feed(records=(), complete=True):
    return {"records": list(records), "complete": complete, "status": "live" if complete else "partial"}


def feeds():
    return {k: feed() for k in ("issues", "pulls", "palomar") + AGGREGATORS}


def issue(number=1348, title="Conway superstable configurations", body=None):
    return dict(number=number, title=title, state="open", assignees=[], url="issue-url",
                body=body or "- [x] This issue is up for grabs: I would like to see this conjecture added by somebody else")


def pr(title="Miscellaneous changes", body="", state="open"):
    return dict(title=title, body=body, state=state, number=55, url="pr-url")


def decl(name="OeisA67599.conjecture"):
    return dict(name=name.rsplit(".", 1)[-1], full_name=name, path="FormalConjectures/OEIS/67599.lean",
                category="research solved", kind="theorem", sorry=True, formal_proof=False, ams=[11], lines=3)


class MatchingTest(unittest.TestCase):
    def test_checkbox_requires_real_positive(self):
        positive = issue()["body"]
        self.assertTrue(available(positive))
        self.assertTrue(available("- [X] This issue is up for grabs: I would like to see this misformalization fixed by somebody else"))
        for body in ("- [ ] This issue is up for grabs", "> " + positive, "    " + positive,
                     "<!--\n" + positive + "\n-->", "```md\n" + positive + "\n```",
                     "~~~~\n" + positive + "\n~~~\n" + positive + "\n~~~~",
                     positive + "\n- [x] I plan on working on this issue",
                     positive + "\n- [x] I plan on adding this Erdős problem to the repository",
                     "- [x] This issue is up for grabs if the owner ever agrees"):
            self.assertFalse(available(body), body)
        self.assertTrue(available("```\ntext\n```\n" + positive))
        f = feeds()
        f["issues"] = feed([dict(issue(), assignees=["assigned"]), dict(issue(), state="closed"), issue()])
        self.assertEqual(len(rank_issues({"files": []}, f)), 1)

    def test_identifiers_from_actual_paths_and_names(self):
        examples = {
            "OEIS/A000224": ("OEIS", "224"), "OeisA224.conjecture": ("OEIS", "224"),
            "Green’s open problem #11": ("Green", "11"), "Erdős Problems/«531»": ("Erdős", "531"),
            "WrittenOnTheWallII/GraphConjecture72.lean": ("WOWII", "72"),
            "https://mathoverflow.net/questions/132687/title": ("MathOverflow", "132687"),
            "Arxiv/2101.10000/Something": ("arXiv", "2101.10000"),
        }
        for value, expected in examples.items():
            self.assertIn(expected, identities(value), value)
        self.assertFalse(identities("Issue #1348 of 2026"))

    def test_issue_scope_and_qualified_references(self):
        f = feeds()
        f["issues"] = feed([issue()])
        empty = {"files": []}
        for text in ("other/repo#1348", "https://github.com/a/b/issues/1348", "Erdős problem #1348"):
            f["pulls"] = feed([pr(body=text)])
            self.assertEqual(rank_issues(empty, f)[0]["status"], "clear", text)
        for state, expected in (("open", "collision"), ("merged", "collision"), ("closed", "review")):
            f["pulls"] = feed([pr(body="Fixes #1348", state=state)])
            self.assertEqual(rank_issues(empty, f)[0]["status"], expected)
        f["pulls"] = feed([pr(body="Related to #1348")])
        self.assertEqual(rank_issues(empty, f)[0]["status"], "review")
        f["pulls"] = feed()
        f["palomar"] = feed(complete=False)
        self.assertEqual(rank_issues(empty, f)[0]["status"], "clear")
        f["pulls"] = feed(complete=False)
        self.assertEqual(rank_issues(empty, f)[0]["status"], "unknown")

    def test_existing_local_and_prior_statement(self):
        f = feeds()
        f["issues"] = feed([issue(title="Add OEIS A067599")])
        f["pulls"] = feed([pr("feat(OEIS): formalize A067599", state="merged")])
        self.assertEqual(rank_issues({"files": []}, f)[0]["status"], "collision")
        f["issues"] = feed()
        row = rank_solved({"declarations": [decl()]}, f)[0]
        self.assertEqual(row["status"], "clear", row)
        self.assertIn("merged-statement-context", [e["kind"] for e in row["evidence"]])
        f["issues"] = feed([issue(title="Add OEIS A067599")])
        f["pulls"] = feed()
        self.assertEqual(rank_issues({"files": [decl()["path"]]}, f)[0]["status"], "collision")

    def test_missing_is_not_negative_and_partial_positive_survives(self):
        f = feeds()
        f["issues"] = feed(complete=False)
        row = rank_solved({"declarations": [decl()]}, f)[0]
        self.assertEqual(row["status"], "unknown")
        f["palomar"] = feed([dict(title="Prime factorization", theorem_names=[decl()["full_name"]])], complete=False)
        row = rank_solved({"declarations": [decl()]}, f)[0]
        self.assertEqual(row["status"], "collision")
        self.assertTrue(any(e["kind"] == "incomplete" for e in row["evidence"]))

    def test_related_proofs_are_distinct_from_exact_artifacts(self):
        d = decl("OeisA67599.conjecture2")
        f = feeds()
        f[AGGREGATORS[0]] = feed([{"path": "proofs/OeisA67599.conjecture2.R1.H1.lean"}])
        f["palomar"] = feed([{"title": "Proof of A067599", "theorem_names": ["OeisA67599.conjecture1"]}])
        f["pulls"] = feed([pr("Partial proof for A067599", body="Subcase of OeisA67599.conjecture2")])
        row = rank_solved({"declarations": [d]}, f)[0]
        self.assertEqual(row["status"], "review")
        self.assertIn("partial-artifact", [e["kind"] for e in row["evidence"]])
        f["pulls"] = feed([pr("Prove OeisA67599.conjecture2")])
        self.assertEqual(rank_solved({"declarations": [d]}, f)[0]["status"], "collision")

    def test_kw_filename_unqualified_claims_and_local_completeness(self):
        f = feeds()
        f["issues"] = feed([issue()])
        files = ["FormalConjectures/Other/ConwaySuperstablePatterns.lean"]
        self.assertEqual(rank_issues({"files": files}, f)[0]["status"], "review")
        f["issues"] = feed([dict(issue(title="A067599 fixed points"), assignees=["xyz"])])
        self.assertEqual(rank_solved({"declarations": [decl()]}, f)[0]["status"], "review")
        excluded = [dict(decl(), formal_proof=True), dict(decl(), sorry=False),
                    dict(decl(), conditional_formal_proof=True), dict(decl(), category="research open")]
        self.assertEqual(rank_solved({"declarations": excluded}, f), [])

    def test_repo_contains_nonlean_filenames_and_requested_corrections(self):
        f = feeds()
        f["issues"] = feed([issue(title="Add OEIS A067599")])
        scan = {"files": [], "filenames": ["notes/OEIS/67599.md"]}
        self.assertEqual(rank_issues(scan, f)[0]["status"], "review")
        f["issues"] = feed([issue(title="Fix OEIS A067599", body=(
            "- [x] This issue is up for grabs: I would like to see this misformalization fixed by somebody else"))])
        row = rank_issues({"files": [decl()["path"]]}, f)[0]
        self.assertEqual(row["status"], "clear")
        self.assertEqual(row["evidence"][0]["kind"], "file-under-correction")

    def test_named_but_unnumbered_pr_in_body(self):
        f = feeds()
        f["issues"] = feed([issue(title="Unique Hadamard configuration")])
        f["pulls"] = feed([pr(body="We study a unique Hadamard configuration.")])
        self.assertEqual(rank_issues({"files": []}, f)[0]["status"], "review")

    def test_checked_issue_uses_the_statement_inside_its_body(self):
        f = feeds()
        checked = "- [x] This issue is up for grabs"
        body = "### What is the conjecture\n> Does this Hadamard configuration exist?\n" + checked
        f["issues"] = feed([issue(title="New conjecture", body=body)])
        f["pulls"] = feed([pr(body="This construction resolves the Hadamard configuration.")])
        self.assertEqual(rank_issues({"files": []}, f)[0]["status"], "review")
        f["issues"] = feed([issue(title="New conjecture", body="> OEIS A067599\n" + checked)])
        self.assertEqual(rank_issues({"files": [decl()["path"]]}, f)[0]["status"], "collision")
        f["issues"] = feed([issue(title="New conjecture", body=(
            "### What is the conjecture\nA description, ideally with some reference to the informal version "
            "of the conjecture, for instance a to a website, paper or book.\n" + checked))])
        self.assertEqual(rank_issues({"files": []}, f)[0]["status"], "unknown")

    def test_open_issue_claim_without_checkbox(self):
        f = feeds()
        f["issues"] = feed([issue(title="A067599", body="I am working on the proof.")])
        row = rank_solved({"declarations": [decl()]}, f)[0]
        self.assertEqual(row["status"], "review")
        self.assertEqual(row["evidence"][0]["kind"], "claimed-issue")

    def test_check_target_infers_qualified_name_and_clears_when_empty(self):
        res = check_target(["Erdős 859", "Erdos859.positive_density"], {"files": []}, feeds())
        self.assertEqual(res["full_name"], "erdos859.positive_density")
        self.assertEqual(res["status"], "clear")
        self.assertIn({"family": "Erdős", "id": "859"}, res["identities"])

    def test_check_target_detects_issue_closing_pr(self):
        f = feeds()
        f["pulls"] = feed([pr(title="fix typo", body="Fixes #8744", state="open")])
        res = check_target(["WOWII 189"], {"files": []}, f, number=8744)
        self.assertEqual(res["status"], "collision")
        self.assertEqual(res["evidence"][0]["kind"], "open-closing-ref")

    def test_check_target_detects_local_lean_file(self):
        scan = {"files": ["FormalConjectures/OEIS/67599.lean"]}
        res = check_target(["OEIS A067599"], scan, feeds())
        self.assertEqual(res["status"], "collision")
        self.assertEqual(res["evidence"][0]["source"], "local")
        self.assertEqual(res["evidence"][0]["kind"], "existing-file")

    def test_check_target_incomplete_aggregator_yields_unknown(self):
        f = feeds()
        f[AGGREGATORS[0]] = feed(complete=False)
        res = check_target(["Erdős 859"], {"files": []}, f)
        self.assertEqual(res["status"], "unknown")
        self.assertTrue(any(e["source"] == "coverage" for e in res["evidence"]))

    def test_rank_solved_supports_multiple_categories(self):
        scan = {"declarations": [
            decl("A.solved"),
            {**decl("A.textbook"), "category": "textbook"},
            {**decl("A.api"), "category": "API"},
        ]}
        self.assertEqual([r["name"] for r in rank_solved(scan, feeds(), categories=("textbook", "API"))],
                         ["api", "textbook"])
