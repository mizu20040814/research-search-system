"""タイトル欄の点数の比較版(TK-55)のテスト。比較版で変わるのは点数だけで、欄の候補や同点の処理は同じことを見る。"""
import unittest
from pathlib import Path

from confprog.dom import parse
from confprog.generic import extract, infer, judge_list, title_score, units

FIX = Path(__file__).parent / "fixtures"


class TitleScoreVariantTest(unittest.TestCase):
    def setUp(self):
        self.html = (FIX / "generic_table.html").read_text(encoding="utf-8")
        self.us = units(parse(self.html))

    def test_count_uniq_is_number_of_distinct_strings(self):
        st = {"count": 6, "uniq": 5 / 6, "median_len": 3, "id": 1.0, "time": 0.0, "name": 0.0}
        self.assertAlmostEqual(title_score(st, "count-uniq"), 5.0)
        self.assertEqual(title_score(st, "full"), 0.0)  # 番号らしい欄は基準手法では0点

    def test_count_uniq_exact_tie(self):
        # 7件・7種類と25件・7種類は同点(浮動小数点で 25*(7/25) が 7 をわずかに超えても同点のまま)
        a = {"count": 7, "uniq": 7 / 7, "median_len": 30, "id": 0, "time": 0, "name": 0}
        b = {"count": 25, "uniq": 7 / 25, "median_len": 30, "id": 0, "time": 0, "name": 0}
        self.assertEqual(title_score(a, "count-uniq"), title_score(b, "count-uniq"))

    def test_unknown_variant(self):
        with self.assertRaises(ValueError):
            title_score({"count": 3, "uniq": 1.0, "median_len": 30, "id": 0, "time": 0, "name": 0}, "xxx")

    def test_same_candidates_only_scores_differ(self):
        full = infer(self.us, "full")
        cu = infer(self.us, "count-uniq")
        key = lambda inf: sorted((f.path, tuple(sorted(st.items()))) for _, f, st in inf.candidates)
        self.assertEqual(key(full), key(cu))  # 欄の候補とその特徴は同じ

    def test_tie_goes_to_first_field_in_page(self):
        # 番号・タイトル・著者の3列はどれも異なる文字列が6個で同点。比較版はページ内で先の番号の列を選ぶ
        full = infer(self.us, "full")
        cu = infer(self.us, "count-uniq")
        self.assertTrue(full.title.path[-1].startswith("td[2]"))
        self.assertTrue(cu.title.path[-1].startswith("td[1]"))
        self.assertEqual(cu.top_ties, 3)
        self.assertEqual(full.top_ties, 1)
        d = cu.describe()
        self.assertEqual((d["title_score"], d["title_top_ties"]), ("count-uniq", 3))

    def test_default_is_unchanged(self):
        a, _ = extract(self.html, "TEST", 2026)
        b, _ = extract(self.html, "TEST", 2026, variant="full")
        self.assertEqual([p.to_dict() for p in a], [p.to_dict() for p in b])
        self.assertEqual(judge_list(self.html), judge_list(self.html, "full"))


if __name__ == "__main__":
    unittest.main()
