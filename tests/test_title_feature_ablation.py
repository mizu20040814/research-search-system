"""タイトル欄の点数の「1つ抜く／1つだけ残す」版(TK-62)のテスト。変わるのは点数に使う要素だけで、欄の候補や同点の処理は同じことを見る。"""
import unittest
from pathlib import Path

from confprog.dom import parse
from confprog.generic import TITLE_FEATURES, TITLE_SCORES, infer, title_features, title_score, units

FIX = Path(__file__).parent / "fixtures"

# 長さ 10 字(長さの係数 0.25)、番号らしさ 0.5、時刻らしさ 0.2、人名らしさ 0.1 の欄
ST = {"count": 10, "uniq": 0.8, "median_len": 10, "id": 0.5, "time": 0.2, "name": 0.1}
FACTOR = {"len": 0.25, "id": 0.5, "time": 0.8, "name": 0.9}


class TitleFeatureAblationTest(unittest.TestCase):
    def test_variants_listed(self):
        self.assertEqual(len(TITLE_SCORES), 10)
        for k in TITLE_FEATURES:
            self.assertIn(f"no-{k}", TITLE_SCORES)
            self.assertIn(f"only-{k}", TITLE_SCORES)

    def test_features_used(self):
        self.assertEqual(title_features("full"), ("len", "id", "time", "name"))
        self.assertEqual(title_features("count-uniq"), ())
        self.assertEqual(title_features("no-id"), ("len", "time", "name"))
        self.assertEqual(title_features("only-name"), ("name",))
        for bad in ("no-xxx", "only-", "xxx", "no-len-id"):
            with self.assertRaises(ValueError):
                title_features(bad)

    def test_leave_one_out_scores(self):
        full = title_score(ST, "full")
        for k in TITLE_FEATURES:
            # 1つ抜くと、その要素の係数で割ったのと同じ
            self.assertAlmostEqual(title_score(ST, f"no-{k}"), full / FACTOR[k])

    def test_add_one_scores(self):
        for k in TITLE_FEATURES:
            self.assertAlmostEqual(title_score(ST, f"only-{k}"), 8.0 * FACTOR[k])

    def test_add_one_keeps_exact_ties(self):
        # 係数が1の要素しか無い欄どうしは count-uniq と同じく同点のまま(丸め誤差で崩れない)
        a = {"count": 7, "uniq": 7 / 7, "median_len": 30, "id": 0, "time": 0, "name": 0}
        b = {"count": 25, "uniq": 7 / 25, "median_len": 30, "id": 0, "time": 0, "name": 0}
        for v in TITLE_SCORES[1:]:
            self.assertEqual(title_score(a, v), title_score(b, v), v)

    def test_same_candidates_only_scores_differ(self):
        us = units(parse((FIX / "generic_table.html").read_text(encoding="utf-8")))
        key = lambda inf: sorted((f.path, tuple(sorted(st.items()))) for _, f, st in inf.candidates)
        base = key(infer(us, "full"))
        for v in TITLE_SCORES:
            inf = infer(us, v)
            self.assertEqual(key(inf), base, v)
            self.assertEqual(inf.describe()["title_score"], v)


if __name__ == "__main__":
    unittest.main()
