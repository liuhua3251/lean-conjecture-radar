"""Offline tests for the Palomar Readiness Scorer (`readiness`) and composite action.yml."""

import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from conjecture_radar import __version__
from conjecture_radar.cli import main
from conjecture_radar.readiness import assess_readiness


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def write_lean(self, rel_path, content):
        path = self.root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(content).lstrip("\n"), encoding="utf-8")
        return path

    def invoke(self, *args, expected_code=0):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main([os.fspath(a) for a in args])
        self.assertEqual(code, expected_code, stderr.getvalue())
        return stdout.getvalue(), stderr.getvalue()

    def test_01_pure_domain_solved_theorem_scores_tier_1_fast(self):
        path = self.write_lean(
            "Pure.lean",
            """
            namespace PureDemo
            @[category research solved, AMS 11]
            theorem sum_nat (n : ℕ) (s : Finset ℕ) : s.card ≤ n + s.card := by
              sorry
            end PureDemo
            """,
        )
        report = assess_readiness(path)
        self.assertEqual(report["total_scanned"], 1)
        item = report["results"][0]
        self.assertEqual(item["full_name"], "PureDemo.sum_nat")
        self.assertEqual(item["module"], "Pure")
        self.assertEqual(item["category"], "research solved")
        self.assertEqual(item["ams"], [11])
        self.assertEqual(item["sorry_count"], 1)
        self.assertIn("ℕ", item["pure_signals"])
        self.assertIn("Finset", item["pure_signals"])
        self.assertEqual(item["heavy_signals"], [])
        self.assertEqual(item["tier"], "tier-1-fast")
        self.assertGreaterEqual(item["score"], 90)
        self.assertTrue(item["reasons"])

    def test_02_heavy_domain_signals_lower_score_and_tier(self):
        self.write_lean(
            "Easy.lean",
            """
            @[category research solved, AMS 5]
            theorem graph_prop (V : Type*) (G : SimpleGraph V) (x : ℝ) : x = x := by
              sorry
            """,
        )
        self.write_lean(
            "MediumMeasure.lean",
            """
            import Mathlib.MeasureTheory.Integral.Bochner.Basic
            @[category research solved, AMS 28]
            theorem meas_prop (x : ℝ) : x = x := by
              sorry
            """,
        )
        self.write_lean(
            "HeavyAll.lean",
            """
            import Mathlib.AlgebraicGeometry.Scheme
            @[category research open, AMS 14]
            theorem hard_zeta (μ : MeasureTheory.Measure ℝ) (h : HardyZ 1 = 0) : True := by
              sorry
            """,
        )
        rows = {r["name"]: r for r in assess_readiness(self.root)["results"]}
        self.assertEqual(rows["graph_prop"]["tier"], "tier-1-fast")
        self.assertEqual(rows["meas_prop"]["tier"], "tier-2-medium")
        self.assertIn("MeasureTheory", rows["meas_prop"]["heavy_signals"])
        self.assertEqual(rows["hard_zeta"]["tier"], "tier-3-heavy")
        self.assertEqual(
            set(rows["hard_zeta"]["heavy_signals"]),
            {"AlgebraicGeometry", "Hardy", "MeasureTheory", "Scheme"},
        )
        self.assertGreater(rows["graph_prop"]["score"], rows["meas_prop"]["score"])
        self.assertGreater(rows["meas_prop"]["score"], rows["hard_zeta"]["score"])

    def test_03_custom_defs_and_formal_conjectures_util_penalties(self):
        plain = self.write_lean(
            "Plain.lean",
            """
            theorem p (n : ℕ) : n = n := by sorry
            """,
        )
        custom = self.write_lean(
            "WithHelpers.lean",
            """
            public import FormalConjecturesUtil
            def helper1 (n : ℕ) := n + 1
            abbrev helper2 := ℕ
            structure helper3 where
              val : ℕ
            theorem p (n : ℕ) : helper1 n = helper1 n := by sorry
            """,
        )
        r_plain = assess_readiness(plain)["results"][0]
        r_custom = assess_readiness(custom)["results"][0]
        self.assertFalse(r_plain["uses_formal_conjectures_util"])
        self.assertEqual(r_plain["custom_defs_count"], 0)
        self.assertTrue(r_custom["uses_formal_conjectures_util"])
        self.assertEqual(r_custom["custom_defs_count"], 3)
        self.assertGreater(r_plain["score"], r_custom["score"])

    def test_04_statement_length_and_multiple_sorry_count(self):
        short_file = self.write_lean(
            "Short.lean",
            "theorem s (n : ℕ) : n = n := by sorry\n",
        )
        long_binders = " ".join(f"(x{i} : ℕ)" for i in range(45))
        long_file = self.write_lean(
            "Long.lean",
            f"""
            theorem l {long_binders} : x0 = x0 := by
              have h1 : x0 = x0 := by sorry
              have h2 : x1 = x1 := by sorry
              sorry
            """,
        )
        r_short = assess_readiness(short_file)["results"][0]
        r_long = assess_readiness(long_file)["results"][0]
        self.assertEqual(r_short["sorry_count"], 1)
        self.assertEqual(r_long["sorry_count"], 3)
        self.assertGreater(r_long["statement_length"], 400)
        self.assertGreater(r_short["score"], r_long["score"])

    def test_05_proved_and_test_api_declarations_are_excluded(self):
        path = self.write_lean(
            "Excluded.lean",
            """
            @[category research solved]
            theorem proved_one : True := trivial

            @[category test]
            theorem test_one : True := by sorry

            @[category API]
            lemma api_one : True := by sorry
            """,
        )
        rows = {r["name"]: r for r in assess_readiness(path)["results"]}
        for name in ("proved_one", "test_one", "api_one"):
            self.assertEqual(rows[name]["score"], 0)
            self.assertEqual(rows[name]["tier"], "excluded")
        self.assertEqual(rows["proved_one"]["sorry_count"], 0)

    def test_06_formal_proof_and_palomar_registry_exclusion(self):
        path = self.write_lean(
            "Registered.lean",
            """
            @[category research solved, AMS 11,
              formal_proof using lean4 at "https://palomar-registry.org/entry.html?id=PALOMAR-1"]
            theorem reg_thm : True := by sorry

            @[category research solved, AMS 11,
              conditional formal_proof using lean4 at "https://example.org/proof" assuming RH]
            theorem other_fp : True := by sorry

            @[category research solved, AMS 11]
            theorem open_candidate (n : ℕ) : n = n := by sorry
            """,
        )
        full = assess_readiness(path)
        by_name = {r["name"]: r for r in full["results"]}
        self.assertTrue(by_name["reg_thm"]["palomar_registered"])
        self.assertEqual(
            by_name["reg_thm"]["palomar_urls"],
            ["https://palomar-registry.org/entry.html?id=PALOMAR-1"],
        )
        self.assertEqual(by_name["reg_thm"]["tier"], "excluded")
        self.assertFalse(by_name["other_fp"]["palomar_registered"])
        self.assertTrue(by_name["other_fp"]["formal_proof"])
        self.assertEqual(by_name["other_fp"]["tier"], "excluded")

        filtered = assess_readiness(path, exclude_registered=True)
        names = {r["name"] for r in filtered["results"]}
        self.assertNotIn("reg_thm", names)
        self.assertIn("other_fp", names)
        self.assertIn("open_candidate", names)

    def test_07_category_ams_and_later_attribute_parsing(self):
        path = self.write_lean(
            "Attrs.lean",
            """
            namespace Foo.Bar
            @[category textbook, AMS 11 05]
            lemma first_lemma (n : ℕ) : n = n := by sorry

            lemma second_lemma (n : ℕ) : n = n := by sorry
            attribute [category undergraduate, AMS 20] second_lemma
            end Foo.Bar
            """,
        )
        rows = {r["full_name"]: r for r in assess_readiness(path)["results"]}
        self.assertEqual(rows["Foo.Bar.first_lemma"]["category"], "textbook")
        self.assertEqual(rows["Foo.Bar.first_lemma"]["ams"], [5, 11])
        self.assertEqual(rows["Foo.Bar.second_lemma"]["category"], "undergraduate")
        self.assertEqual(rows["Foo.Bar.second_lemma"]["ams"], [20])

    def test_08_comment_immunity_for_nested_and_line_comments(self):
        path = self.write_lean(
            "Comments.lean",
            """
            -- import FormalConjecturesUtil
            -- import Mathlib.MeasureTheory.Basic
            /-
              Nested comment!
              /-
                theorem fake_nested : True := by sorry
                @[formal_proof using lean4 at "https://palomar-registry.org/fake"]
                def fake_def := 1
                MeasureTheory AlgebraicGeometry Hardy
              -/
              theorem fake_outer : True := by sorry
            -/
            @[category research solved, AMS 11]
            theorem real_thm (n : ℕ) -- := fake sorry MeasureTheory
                : n = n := by
              -- sorry
              sorry
            """,
        )
        report = assess_readiness(path)
        self.assertEqual(report["total_scanned"], 1)
        item = report["results"][0]
        self.assertEqual(item["name"], "real_thm")
        self.assertEqual(item["sorry_count"], 1)
        self.assertEqual(item["custom_defs_count"], 0)
        self.assertFalse(item["uses_formal_conjectures_util"])
        self.assertFalse(item["palomar_registered"])
        self.assertEqual(item["heavy_signals"], [])

    def test_09_string_and_raw_string_and_char_immunity(self):
        path = self.write_lean(
            "Strings.lean",
            r'''
            def msg := "theorem fake1 : True := by sorry MeasureTheory AlgebraicGeometry Hardy palomar-registry.org"
            def raw := r##"@[category test] def fake2 := 1 "sorry" FormalConjecturesUtil"##
            def ch := '"'
            @[category research solved]
            theorem clean_thm (n : ℕ) : msg.length ≥ 0 := by
              have _s := "sorry MeasureTheory Hardy"
              sorry
            ''',
        )
        report = assess_readiness(path)
        self.assertEqual(report["total_scanned"], 1)
        item = report["results"][0]
        self.assertEqual(item["name"], "clean_thm")
        self.assertEqual(item["sorry_count"], 1)
        self.assertEqual(item["custom_defs_count"], 3)
        self.assertEqual(item["heavy_signals"], [])
        self.assertFalse(item["uses_formal_conjectures_util"])
        self.assertFalse(item["palomar_registered"])

    def test_10_open_scope_and_open_in_signals(self):
        path = self.write_lean(
            "Opens.lean",
            """
            section HeavySec
            open MeasureTheory
            theorem in_heavy (x : ℝ) : x = x := by sorry
            end HeavySec

            open Finset in
            theorem with_finset (n : ℕ) : n = n := by sorry

            theorem plain_after (n : ℕ) : n = n := by sorry
            """,
        )
        rows = {r["name"]: r for r in assess_readiness(path)["results"]}
        self.assertIn("MeasureTheory", rows["in_heavy"]["heavy_signals"])
        self.assertIn("Finset", rows["with_finset"]["pure_signals"])
        self.assertEqual(rows["plain_after"]["heavy_signals"], [])
        self.assertNotIn("Finset", rows["plain_after"]["pure_signals"])

    def test_11_table_formatter_output(self):
        self.write_lean(
            "T.lean",
            """
            @[category research solved, AMS 11]
            theorem tbl_thm (n : ℕ) : n = n := by sorry
            """,
        )
        out, _ = self.invoke("readiness", self.root, "--format", "table")
        self.assertIn("SCORE", out)
        self.assertIn("TIER", out)
        self.assertIn("tbl_thm", out)
        self.assertIn("tier-1-fast", out)

    def test_12_table_formatter_empty_results(self):
        self.write_lean("Empty.lean", "def helper := 1\n")
        out, _ = self.invoke("readiness", self.root, "--format", "table")
        self.assertIn("No matching declarations.", out)

    def test_13_markdown_formatter_output_and_escaping(self):
        self.write_lean(
            "M.lean",
            """
            @[category research solved, AMS 5]
            theorem «a|b<c>» (n : ℕ) : n = n := by sorry
            """,
        )
        out, _ = self.invoke("readiness", self.root, "--format", "markdown")
        self.assertIn("# Conjecture Radar · readiness", out)
        self.assertIn("| Score | Tier | Theorem |", out)
        self.assertIn("a&#124;b&lt;c&gt;", out)

    def test_14_json_formatter_schema(self):
        self.write_lean(
            "J.lean",
            """
            @[category research solved, AMS 11]
            theorem json_thm (n : ℕ) : n = n := by sorry
            """,
        )
        out, _ = self.invoke("readiness", self.root, "--format", "json")
        payload = json.loads(out)
        self.assertEqual(payload["command"], "readiness")
        self.assertEqual(payload["files_scanned"], 1)
        self.assertEqual(payload["total_scanned"], 1)
        self.assertEqual(payload["returned"], 1)
        self.assertIn("tier_counts", payload)
        item = payload["results"][0]
        for key in (
            "full_name",
            "module",
            "category",
            "ams",
            "formal_proof",
            "palomar_registered",
            "uses_formal_conjectures_util",
            "custom_defs_count",
            "statement_length",
            "sorry_count",
            "pure_signals",
            "heavy_signals",
            "score",
            "tier",
            "reasons",
        ):
            self.assertIn(key, item)

    def test_15_csv_formatter_parseable(self):
        self.write_lean(
            "C.lean",
            """
            @[category research solved, AMS 11 20]
            theorem csv_thm (n : ℕ) : n = n := by sorry
            """,
        )
        out, _ = self.invoke("readiness", self.root, "--format", "csv")
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["full_name"], "csv_thm")
        self.assertEqual(rows[0]["ams"], "11,20")
        self.assertEqual(rows[0]["sorry_count"], "1")
        self.assertEqual(rows[0]["tier"], "tier-1-fast")

    def test_16_min_score_and_top_filtering(self):
        self.write_lean(
            "Mix.lean",
            """
            @[category research solved, AMS 11]
            theorem high_one (n : ℕ) : n = n := by sorry

            @[category research solved, AMS 11]
            theorem high_two (x : ℝ) : x = x := by sorry

            @[category research open]
            theorem low_one (μ : MeasureTheory.Measure ℝ) : True := by sorry
            """,
        )
        out, _ = self.invoke("readiness", self.root, "--min-score", "70", "--top", "1", "--format", "json")
        payload = json.loads(out)
        self.assertEqual(payload["total_scanned"], 3)
        self.assertEqual(payload["returned"], 1)
        self.assertGreaterEqual(payload["results"][0]["score"], 70)

    def test_17_exclude_registered_cli_flag(self):
        self.write_lean(
            "RegCli.lean",
            """
            @[category research solved,
              formal_proof using lean4 at "https://palomar-registry.org/entry.html?id=99"]
            theorem already_reg : True := by sorry

            @[category research solved]
            theorem todo_one (n : ℕ) : n = n := by sorry
            """,
        )
        out, _ = self.invoke(
            "readiness", self.root, "--exclude-registered", "--format", "json"
        )
        payload = json.loads(out)
        self.assertTrue(payload["exclude_registered"])
        self.assertEqual([r["name"] for r in payload["results"]], ["todo_one"])

    def test_18_github_summary_appends_markdown_table(self):
        repo_dir = self.root / "repo"
        repo_dir.mkdir()
        (repo_dir / "Demo.lean").write_text(
            "@[category research solved]\ntheorem gs_thm (n : ℕ) : n = n := by sorry\n",
            encoding="utf-8",
        )
        summary_file = self.root / "step_summary.md"
        summary_file.write_text("## Existing Header", encoding="utf-8")
        with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": os.fspath(summary_file)}):
            self.invoke("readiness", repo_dir, "--github-summary", "--format", "table")
        text = summary_file.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("## Existing Header\n"))
        self.assertIn("# Conjecture Radar · readiness", text)
        self.assertIn("gs_thm", text)

    def test_19_github_summary_unset_env_warns_without_failing(self):
        repo_dir = self.root / "repo"
        repo_dir.mkdir()
        (repo_dir / "Demo.lean").write_text(
            "theorem ok_thm : True := by sorry\n", encoding="utf-8"
        )
        env = dict(os.environ)
        env.pop("GITHUB_STEP_SUMMARY", None)
        with patch.dict(os.environ, env, clear=True):
            _, stderr = self.invoke("readiness", repo_dir, "--github-summary")
        self.assertIn("GITHUB_STEP_SUMMARY", stderr)

    def test_20_cli_exit_codes_and_out_protection(self):
        missing = self.root / "does_not_exist"
        self.invoke("readiness", missing, expected_code=2)

        lean_file = self.write_lean("Solo.lean", "theorem solo : True := by sorry\n")
        self.invoke("readiness", lean_file, "--min-score", "101", expected_code=2)
        self.invoke("readiness", lean_file, "--top", "-1", expected_code=2)
        self.invoke("readiness", lean_file, "--out", lean_file, expected_code=2)
        self.invoke("readiness", self.root, "--out", lean_file, expected_code=2)

        out_file = self.root.parent / f"{self.root.name}-report.json"
        self.addCleanup(lambda: out_file.unlink(missing_ok=True))
        self.invoke("readiness", self.root, "--format", "json", "--out", out_file, expected_code=0)
        self.assertEqual(json.loads(out_file.read_text(encoding="utf-8"))["returned"], 1)

    def test_21_multi_file_directory_scanning_skips_ignored_dirs(self):
        self.write_lean("A/One.lean", "theorem one (n : ℕ) : n = n := by sorry\n")
        self.write_lean("B/Two.lean", "theorem two (n : ℕ) : n = n := by sorry\n")
        self.write_lean(".git/Ignored.lean", "theorem git_ign : True := by sorry\n")
        self.write_lean(".lake/Ignored.lean", "theorem lake_ign : True := by sorry\n")
        self.write_lean("__pycache__/Ignored.lean", "theorem py_ign : True := by sorry\n")

        report = assess_readiness(self.root)
        self.assertEqual(report["files_scanned"], 2)
        self.assertEqual([r["path"] for r in report["results"]], ["A/One.lean", "B/Two.lean"])
        self.assertEqual([r["module"] for r in report["results"]], ["A.One", "B.Two"])

    def test_22_action_yml_composite_structure_and_bin_launcher(self):
        repo_root = Path(__file__).resolve().parents[1]
        action_path = repo_root / "action.yml"
        self.assertTrue(action_path.is_file(), "root action.yml must exist")
        action_text = action_path.read_text(encoding="utf-8")
        self.assertIn('using: "composite"', action_text)
        self.assertIn("bin/conjecture-radar", action_text)
        self.assertIn("readiness", action_text)
        for expected_input in ("path:", "top:", "format:", "min-score:", "exclude-registered:", "github-summary:"):
            self.assertIn(expected_input, action_text)

        launcher = repo_root / "bin" / "conjecture-radar"
        proc = subprocess.run(
            [sys.executable, os.fspath(launcher), "--version"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(__version__, "0.3.0")
        self.assertIn("0.3.0", proc.stdout)


if __name__ == "__main__":
    unittest.main()
