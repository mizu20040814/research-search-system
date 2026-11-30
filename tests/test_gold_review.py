import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tools.gold.common import COLUMNS
from tools.gold.review import Review, annotate, progress, read_rows, serve, validate, write_rows


def row(**kw):
    r = {c: "" for c in COLUMNS}
    r.update({"学会": "TEST"}, **kw)
    return r


PAGES = ["<p>深層学習による 翻訳</p><p>山田 太郎, 佐藤 花子</p>", "<p>ＡＢＣ　の評価</p><p>鈴木 一郎</p>"]
TEXTS = ["深層学習による 翻訳\n山田 太郎, 佐藤 花子", "ＡＢＣ　の評価\n鈴木 一郎"]


class AnnotateTest(unittest.TestCase):
    def test_match_kinds_and_page(self):
        rows = [row(タイトル="深層学習による 翻訳", 著者="山田 太郎; 佐藤 花子"),
                row(タイトル="ABC の評価", 著者="鈴木 一郎"),
                row(タイトル="載っていない題", 著者="誰か", メモ="招待講演（対象外か確認）"),
                row(タイトル="深層学習による 翻訳", 著者="田中 次郎", メモ="抽出セッション 4J。講演取消")]
        n = annotate(rows, TEXTS)
        self.assertEqual([(x["page"], x["match"]) for x in n], [(0, "exact"), (1, "norm"), (-1, "none"), (0, "exact")])
        self.assertEqual(n[0]["authors_missing"], [])
        self.assertEqual(n[3]["authors_missing"], ["田中 次郎"])
        self.assertEqual([x["exclude_hint"] for x in n], [False, False, True, True])
        self.assertEqual(n[3]["sample"], "4J")


class CsvTest(unittest.TestCase):
    def test_roundtrip_and_progress(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "draft_test.csv"
            write_rows(p, [row(確認="ok", タイトル="a  b"), row(タイトル="c")])
            rows = read_rows(p)
            self.assertEqual(rows[0]["タイトル"], "a b")
            self.assertEqual(list(rows[0]), COLUMNS)
            self.assertEqual(progress(Path(d)), [{"name": "test", "total": 2, "done": 1}])
            self.assertTrue(p.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_validate_rejects_unknown_status(self):
        with self.assertRaises(ValueError):
            validate([row(確認="maybe")])


class ServerTest(unittest.TestCase):
    def test_data_and_save(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "draft_test.csv"
            write_rows(p, [row(タイトル="深層学習による 翻訳", 著者="山田 太郎")])
            rv = Review(name="test", csv_file=p, pages=["a.html", "b.html"], page_html=PAGES,
                        page_text=TEXTS, checker=lambda name: [f"checked {name}"], out_dir=Path(d))
            httpd = serve(rv, 0)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            try:
                data = json.loads(urllib.request.urlopen(base + "/api/data").read())
                self.assertEqual(data["notes"][0]["match"], "exact")
                self.assertIn("深層学習", urllib.request.urlopen(base + "/page/0").read().decode())
                rows = data["rows"]
                rows[0]["確認"] = "ok"
                rows.append(row(確認="missing", タイトル="ABC の評価", 著者="鈴木 一郎"))
                req = urllib.request.Request(base + "/api/save", data=json.dumps({"rows": rows}).encode(),
                                             headers={"Content-Type": "application/json"})
                res = json.loads(urllib.request.urlopen(req).read())
                self.assertEqual(res["check"], ["checked test"])
                self.assertEqual(res["progress"], [{"name": "test", "total": 2, "done": 2}])
                self.assertEqual([r["確認"] for r in read_rows(p)], ["ok", "missing"])
                bad = urllib.request.Request(base + "/api/save", data=b'{"rows": [{"\\u78ba\\u8a8d": "x"}]}')
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(bad)
                self.assertEqual(cm.exception.code, 400)
                self.assertEqual(len(read_rows(p)), 2)   # 不正な保存では書き換えない
            finally:
                httpd.shutdown()
                httpd.server_close()


if __name__ == "__main__":
    unittest.main()
