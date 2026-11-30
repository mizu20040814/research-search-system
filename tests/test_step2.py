import csv
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from confprog.bm25 import BM25, rank_bm25, tokenize
from confprog.step2 import bootstrap_diff, build_pool, main, ndcg, parse_label, precision


def R(rid, title, kind="general"):
    return {"id": rid, "event": "EV", "title": title, "session": "S", "authors": ["A", "B"], "kind": kind}


class FakeEmbed:
    """「画像」を含む文は [1,0]、それ以外は [0,1] にする。"""

    def __call__(self, texts):
        return np.array([[1.0, 0.0] if "画像" in t else [0.0, 1.0] for t in texts], dtype="float32")


class BM25Test(unittest.TestCase):
    def test_tokenize(self):
        self.assertEqual(tokenize("LLMの評価"), ["llm", "の評", "評価"])
        self.assertEqual(tokenize("Ｂ　画"), ["b", "画"])  # NFKC・1文字の連なり

    def test_rank_prefers_matching_title_and_skips_invited(self):
        recs = [R("a", "医用画像のセグメンテーション"), R("b", "対話システムの評価"),
                R("c", "医用画像の招待講演", kind="invited")]
        res = rank_bm25("医用画像", recs, top=5)
        self.assertEqual([r["id"] for r in res][0], "a")
        self.assertNotIn("c", [r["id"] for r in res])

    def test_no_match_scores_zero(self):
        self.assertEqual(BM25(["あいう"]).scores("xyz"), [0.0])


class PoolTest(unittest.TestCase):
    def test_build_pool_dedups_and_keeps_ranks(self):
        runs = {"bm25": [{"id": "a", "rank": 1}, {"id": "b", "rank": 2}],
                "e5": [{"id": "b", "rank": 1}, {"id": "c", "rank": 2}]}
        pool = build_pool("Q01", runs)
        self.assertEqual(sorted(it["rec"]["id"] for it in pool), ["a", "b", "c"])
        b = next(it for it in pool if it["rec"]["id"] == "b")
        self.assertEqual((b["bm25_rank"], b["e5_rank"]), (2, 1))
        self.assertEqual([it["no"] for it in pool], [1, 2, 3])
        self.assertEqual([it["rec"]["id"] for it in pool], [it["rec"]["id"] for it in build_pool("Q01", runs)])


class MetricTest(unittest.TestCase):
    def test_ndcg_and_precision(self):
        self.assertAlmostEqual(ndcg([2, 1, 0], [2, 1, 0], 3), 1.0)
        self.assertAlmostEqual(ndcg([0, 0], [0, 0], 2), 0.0)
        self.assertLess(ndcg([0, 2], [2, 0, 1], 2), 1.0)
        self.assertAlmostEqual(precision([2, 0, 1], 3), 2 / 3)

    def test_parse_label(self):
        self.assertEqual(parse_label("2"), 2)
        self.assertIsNone(parse_label("?"))
        with self.assertRaises(ValueError):
            parse_label("")

    def test_bootstrap_falls_back_to_query_when_one_writer(self):
        pq = {q: {"bm25": {"ndcg": 0.2}, "e5": {"ndcg": 0.5}} for q in ("Q1", "Q2")}
        d, lo, hi, unit = bootstrap_diff(pq, {"Q1": "self", "Q2": "self"}, "ndcg", n=200)
        self.assertAlmostEqual(d, 0.3)
        self.assertEqual(unit, "query")
        _, _, _, unit2 = bootstrap_diff(pq, {"Q1": "W1", "Q2": "W2"}, "ndcg", n=200)
        self.assertEqual(unit2, "writer")


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.db = d / "db.jsonl"
        recs = [R("a", "医用画像の半教師あり学習"), R("b", "対話の評価"), R("c", "画像生成")]
        self.db.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in recs), encoding="utf-8")
        self.q = d / "queries.csv"
        self.q.write_text("qid,writer,text\nQ01,self,医用画像の研究\nQ02,self,\n", encoding="utf-8-sig")
        self.out = d / "out"
        self.args = ["step2", "pool", "--queries", str(self.q), "--out-dir", str(self.out), "--db", str(self.db),
                     "--cache-dir", str(d / "emb"), "--k", "2"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_pool_then_score(self):
        self.assertEqual(main(self.args, embed_factory=lambda m: FakeEmbed()), 0)
        with (self.out / "judge.csv").open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual({r["qid"] for r in rows}, {"Q01"})  # 空の課題文は飛ばす
        self.assertNotIn("id", rows[0])  # 判定者に手法・id を見せない
        # 上書きしない
        self.assertEqual(main(self.args, embed_factory=lambda m: FakeEmbed()), 1)
        for r in rows:
            r["label"] = "2" if "医用" in r["title"] else "0"
        with (self.out / "judge.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, rows[0].keys())
            w.writeheader()
            w.writerows(rows)
        self.assertEqual(main(["step2", "score", "--out-dir", str(self.out), "--queries", str(self.q), "--k", "2"]), 0)

    def test_score_rejects_k_larger_than_pool(self):
        main(self.args, embed_factory=lambda m: FakeEmbed())
        self.assertEqual(main(["step2", "score", "--out-dir", str(self.out), "--k", "5"]), 1)

    def test_score_rejects_blank_label(self):
        main(self.args, embed_factory=lambda m: FakeEmbed())
        self.assertEqual(main(["step2", "score", "--out-dir", str(self.out), "--k", "2"]), 1)


if __name__ == "__main__":
    unittest.main()
