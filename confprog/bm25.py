"""BM25(Okapi)による発表タイトルの順位付け。Step2 評価で multilingual-e5 と比べる基準手法。

日本語の形態素解析器に頼らないよう、トークンは次の2種類にする(依存ライブラリを増やさないため)。
- 英数字の連なり: 小文字にした単語1つ
- それ以外の文字(かな・漢字など)の連なり: 文字2-gram(1文字だけの連なりはその1文字)
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

K1 = 1.2
B = 0.75

_RUN = re.compile(r"[0-9a-z]+|[^\s0-9a-z]+")
_PUNCT = re.compile(r"[\s!-/:-@\[-`{-~、。・「」『』（）【】〔〕［］〈〉《》—―ー…‥：；，．！？]+")


def tokenize(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).lower()
    tokens: list[str] = []
    for chunk in _PUNCT.split(text):
        for run in _RUN.findall(chunk):
            if run[0].isascii() and run[0].isalnum():
                tokens.append(run)
            elif len(run) == 1:
                tokens.append(run)
            else:
                tokens.extend(run[i:i + 2] for i in range(len(run) - 1))
    return tokens


class BM25:
    def __init__(self, docs: list[str], k1: float = K1, b: float = B):
        self.k1, self.b = k1, b
        self.tfs = [Counter(tokenize(d)) for d in docs]
        self.lens = [sum(tf.values()) for tf in self.tfs]
        self.avgdl = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df: Counter = Counter()
        for tf in self.tfs:
            df.update(tf.keys())
        n = len(docs)
        # 負にならない形の IDF(Lucene と同じ)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: str) -> list[float]:
        q = Counter(tokenize(query))
        out = []
        for tf, dl in zip(self.tfs, self.lens):
            s = 0.0
            norm = self.k1 * (1 - self.b + self.b * dl / self.avgdl) if self.avgdl else self.k1
            for t, qf in q.items():
                f = tf.get(t)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (f + norm) * qf
            out.append(s)
        return out


def rank_bm25(query: str, records: list[dict], top: int = 20, index: BM25 | None = None) -> list[dict]:
    """関連度ランキング(relevance.rank)と同じ形で返す。一般発表だけを並べ、同点は id 順。"""
    index = index or BM25([r["title"] for r in records])
    scores = index.scores(query)
    cands = [(s, r) for s, r in zip(scores, records) if r.get("kind") == "general"]
    cands.sort(key=lambda x: (-x[0], x[1]["id"]))
    return [{"rank": n, "score": round(s, 3), "id": r["id"], "event": r["event"], "title": r["title"],
             "authors": r.get("authors") or [], "session": r.get("session")}
            for n, (s, r) in enumerate(cands[:top], start=1)]
