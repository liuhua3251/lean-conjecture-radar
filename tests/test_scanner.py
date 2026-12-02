from pathlib import Path
import tempfile
import textwrap
import unittest

from conjecture_radar.scanner import scan_repo


class ScannerTest(unittest.TestCase):
    def scan(self, source):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Sample.lean").write_text(textwrap.dedent(source).strip() + "\n", encoding="utf-8")
            return scan_repo(root)["declarations"]

    def test_attributes_and_scopes(self):
        rows = self.scan("""
            module
            @[expose] public section
            namespace Very.Nested
            section scratch
            /-- /- theorem fake := sorry -/ @[category textbook] -/
            @[category research open]
            @[AMS 11 05, simp]
            protected theorem target.variants.one
                (h : True) : True :=
              by
                sorry
            end scratch
            namespace Inner
            theorem «a b» : True := trivial
            end Inner
            end Very.Nested
            def outside := 1
        """)
        self.assertEqual([r["full_name"] for r in rows],
                         ["Very.Nested.target.variants.one", "Very.Nested.Inner.«a b»", "outside"])
        self.assertEqual((rows[0]["line"], rows[0]["end_line"], rows[0]["lines"]), (8, 11, 4))
        self.assertTrue(rows[0]["sorry"])
        self.assertFalse(rows[1]["sorry"])
        self.assertEqual(rows[0]["category"], "research open")
        self.assertEqual(rows[0]["ams"], [5, 11])

    def test_sorry_and_attrs_inside_literals_or_comments_do_not_leak(self):
        rows = self.scan(r'''
            def quoted := "@[category research open] theorem phantom := sorry \" -/"
            def raw := r##"text "sorry" -- /- theorem fake4 : True"##
            def character := '"'
            /- An example:
              /- @[formal_proof] theorem fake2 := sorry -/
              theorem fake3 := sorry
            -/
            @[category test] theorem x' : True := by
              -- sorry
              exact True.intro
            #check sorry
            private
            theorem really : True := by sorry
        ''')
        self.assertEqual([r["name"] for r in rows], ["quoted", "raw", "character", "x'", "really"])
        self.assertEqual([r["sorry"] for r in rows], [False, False, False, False, True])
        self.assertEqual(rows[-2]["end_line"], 10)

    def test_multiple_proofs_each_keep_their_assumptions(self):
        rows = self.scan("""
            @[category research solved, conditional formal_proof using lean4 at
              "https://example.test/a,b]" assuming Nested.GRHa GRHb, AMS 11]
            @[formal_proof using other_system at "https://example.test/b"]
            theorem solved : True := by sorry
            @[conditional formal_proof using lean4 at "proof" assuming OpenQ]
            theorem conditionalOnly : True := by sorry
        """)
        both = rows[0]
        self.assertTrue(both["formal_proof"])
        self.assertTrue(both["conditional_formal_proof"])
        self.assertTrue(both["unconditional_formal_proof"])
        self.assertEqual(both["formal_proofs"][0]["assumptions"], ["Nested.GRHa", "GRHb"])
        self.assertEqual(both["formal_proofs"][0]["link"], "https://example.test/a,b]")
        self.assertEqual(both["formal_proofs"][1]["kind"], "other_system")
        self.assertFalse(rows[1]["unconditional_formal_proof"])

    def test_later_attribute_and_same_line_declarations(self):
        rows = self.scan("""
            namespace N
            lemma a : True := trivial theorem b : True := by sorry
            namespace Child
            attribute [category test, AMS 5] a
            end Child
            local attribute [category API] b
            attribute [AMS 11] _root_.N.b
            end N
        """)
        self.assertEqual([r["full_name"] for r in rows], ["N.a", "N.b"])
        self.assertFalse(rows[0]["sorry"])
        self.assertTrue(rows[1]["sorry"])
        self.assertEqual(rows[0]["category"], "test")
        self.assertEqual(rows[0]["ams"], [5])
        self.assertEqual(rows[1]["category"], "")
        self.assertEqual(rows[1]["ams"], [11])

    def test_mutual_root_and_source_coordinate_labels(self):
        rows = self.scan("""
            namespace A
            mutual
              def ev : Nat := 0
              def od : Nat := 1
            end
            set_option maxRecDepth 1024 in
            @[category test] example : True := trivial
            instance (priority := low) named : Inhabited Nat := ⟨0⟩
            instance : Inhabited Bool := ⟨false⟩
            theorem _root_.Foo.bar : True := True.intro
            end A
        """)
        self.assertEqual([r["kind"] for r in rows], ["def","def","example","instance","instance","theorem"])
        self.assertEqual(rows[1]["full_name"], "A.od")
        self.assertTrue(rows[2]["name"].startswith("<example@7:"))
        self.assertEqual(rows[3]["name"], "named")
        self.assertTrue(rows[4]["name"].startswith("<instance@9:"))
        self.assertEqual(rows[5]["full_name"], "Foo.bar")

    def test_next_modifiers_do_not_extend_previous_declaration(self):
        rows = self.scan("""
            def compact := 1
            private
            noncomputable def next := 2
            @[category API] private theorem t : True := by
              open Nat in exact True.intro
            #check sorry
        """)
        self.assertEqual([(r["line"],r["end_line"]) for r in rows], [(1,1),(3,3),(4,5)])
        self.assertFalse(rows[-1]["sorry"])

    def test_project_scope_paths_and_stable_order(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ["B.lean","Foo/A.lean","Foo/C.lean","Foo/.lake/X.lean",
                         ".git/Q.lean","vendor/V.lean", "build/D.lean",
                         "Arxiv/0805.3777/TensorRank.lean","OEIS/251758.lean"]:
                p = root / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("def f := 42\n", encoding="utf-8")
            result = scan_repo(root)
            self.assertEqual(result["files"], ["Arxiv/0805.3777/TensorRank.lean", "B.lean",
                                               "Foo/A.lean", "Foo/C.lean","OEIS/251758.lean"])
            self.assertEqual([r["module"] for r in result["declarations"]],
                             ["Arxiv.«0805.3777».TensorRank","B","Foo.A","Foo.C","OEIS.«251758»"])
            self.assertEqual(result["stats"]["declarations"], 5)
            self.assertEqual(result["stats"]["files"], 5)
            self.assertEqual(result["stats"]["categories"], {"uncategorized": 5})
            self.assertEqual(result["stats"]["kinds"], {"def": 5})

    def test_collision_inventory_includes_all_regular_file_types(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "repo"
            paths = ["README.md", "docs/Issue-42.pdf", "src/Main.lean", "data/42.json",
                     ".github/workflows/ci.yml", ".lake/packages/P/Proof.md", "vendor/42.txt"]
            for name in paths:
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(b"def x := 0\n" if name.endswith(".lean") else b"\xff")
            external = base / "outside"
            external.mkdir()
            (external / "other.lean").write_text("theorem other : True := trivial\n")
            (root / "linked-dir").symlink_to(external, target_is_directory=True)
            (root / "linked-file.lean").symlink_to(external / "other.lean")
            result = scan_repo(root)
            self.assertEqual(result["filenames"], sorted(paths[:5]))
            self.assertEqual(result["files"], ["src/Main.lean"])
            self.assertEqual(result["stats"]["project_files"], 5)
