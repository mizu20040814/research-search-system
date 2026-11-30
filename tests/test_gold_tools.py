import tempfile
import unittest
from pathlib import Path

from tools.gold.check import gaps
from tools.gold.common import ReviewedError, split_authors, write_gold


class SplitAuthorsTest(unittest.TestCase):
    def test_affiliation_removed(self):
        self.assertEqual(split_authors("川勝 玲英 (芝浦工大)、 杉本 徹 (芝浦工大)"), ["川勝 玲英", "杉本 徹"])

    def test_comma_inside_affiliation(self):
        self.assertEqual(split_authors("小田 悠介 (国立情報学研究所、理研GRP)、大中 緋慧（奈良先端）"),
                         ["小田 悠介", "大中 緋慧"])

    def test_maiden_name_kept(self):
        self.assertEqual(split_authors("松尾 陽平 (同志社大), 中西（大野） 義典 (同志社大)"),
                         ["松尾 陽平", "中西（大野） 義典"])

    def test_missing_separator_after_affiliation(self):
        self.assertEqual(split_authors("吉川 雄一郎 (大阪大学) 宮下 敬宏 (ATR)"), ["吉川 雄一郎", "宮下 敬宏"])

    def test_nakaguro_separator(self):
        self.assertEqual(split_authors("富樫 智章（エム・アール・アイ）・谷本 潤", extra_seps="・"),
                         ["富樫 智章", "谷本 潤"])


class GapsTest(unittest.TestCase):
    def test_gap(self):
        self.assertEqual(gaps(["S1-P01", "S1-P03"]), ["S1-P{2}（S1-P1〜S1-P3 の間）"])


class WriteGoldTest(unittest.TestCase):
    def test_reviewed_draft_not_overwritten_without_force(self):
        row = {"学会": "T", "タイトル": "題", "著者": ["山田 太郎"]}
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            path = write_gold("t", [row], out=out)
            write_gold("t", [row, row], out=out)          # 未照合なら上書きできる
            text = path.read_text(encoding="utf-8-sig").replace("\n,T,", "\nok,T,", 1)
            path.write_text(text, encoding="utf-8-sig")
            with self.assertRaises(ReviewedError):
                write_gold("t", [row], out=out)
            self.assertIn("ok,T,", path.read_text(encoding="utf-8-sig"))
            write_gold("t", [row], out=out, force=True)
            self.assertNotIn("ok,T,", path.read_text(encoding="utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
