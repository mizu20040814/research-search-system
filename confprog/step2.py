"""Step2(情報推薦)の評価: 判定用リストを作る(pool)・判定から指標を出す(score)。

  python -m confprog step2 pool  [--queries eval/step2/queries.csv] [--out-dir data/out/step2] [--k 10]
  python -m confprog step2 score [--out-dir data/out/step2] [--k (既定は pool の k)] [--seed 0]

pool: 課題文ごとに BM25 と multilingual-e5(タイトルのみ)の上位 k 件を合わせ、重複を除き、
      手法名と元の順位を隠して混ぜた judge.csv(判定者が label を書く)と、
      対応表 key.csv(判定者には見せない)、条件を書いた pool_meta.json を作る。
score: judge.csv の label(0/1/2、判断できないは ?)から手法ごとの nDCG@k・P@k を出す。
       nDCG の理想順位は、その課題文の判定済み集合(両手法の上位の和)から作る。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable

from .db import DEFAULT_DB_PATH, db_hash, load_db

DEFAULT_QUERIES = Path("eval/step2/queries.csv")
DEFAULT_OUT_DIR = Path("data/out/step2")
DEFAULT_MODEL = "intfloat/multilingual-e5-base"
METHODS = ("bm25", "e5")
JUDGE_COLS = ["qid", "no", "event", "title", "authors", "session", "label", "note"]
KEY_COLS = ["qid", "no", "id", "bm25_rank", "e5_rank"]


def read_queries(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("text") or "").strip()]
    seen = set()
    for r in rows:
        if r["qid"] in seen:
            raise ValueError(f"qid が重複しています: {r['qid']}")
        seen.add(r["qid"])
    return rows


def _order_key(qid: str, rid: str) -> str:
    # 課題文ごとに決まった順で混ぜる(実行し直しても同じ並び)
    return hashlib.sha1(f"{qid}\t{rid}".encode("utf-8")).hexdigest()


def build_pool(qid: str, runs: dict[str, list[dict]]) -> list[dict]:
    """手法ごとの上位リストを合わせ、重複を除いて混ぜる。no は 1 から。"""
    items: dict[str, dict] = {}
    for m, results in runs.items():
        for r in results:
            it = items.setdefault(r["id"], {"rec": r, **{f"{x}_rank": "" for x in METHODS}})
            it[f"{m}_rank"] = r["rank"]
    ordered = sorted(items.values(), key=lambda it: _order_key(qid, it["rec"]["id"]))
    for n, it in enumerate(ordered, start=1):
        it["no"] = n
    return ordered


def write_pool(out_dir: Path, queries: list[dict], pools: dict[str, list[dict]], meta: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "judge.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, JUDGE_COLS)
        w.writeheader()
        for q in queries:
            for it in pools[q["qid"]]:
                r = it["rec"]
                w.writerow({"qid": q["qid"], "no": it["no"], "event": r["event"], "title": r["title"],
                            "authors": ", ".join(r.get("authors") or []), "session": r.get("session") or "",
                            "label": "", "note": ""})
    with (out_dir / "key.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, KEY_COLS)
        w.writeheader()
        for q in queries:
            for it in pools[q["qid"]]:
                w.writerow({"qid": q["qid"], "no": it["no"], "id": it["rec"]["id"],
                            "bm25_rank": it["bm25_rank"], "e5_rank": it["e5_rank"]})
    (out_dir / "pool_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


# ---- 指標 ----

def parse_label(text: str) -> int | None:
    """0/1/2 はその値、? は判断できない(None)。空欄は ValueError(判定漏れ)。"""
    t = (text or "").strip()
    if t in ("0", "1", "2"):
        return int(t)
    if t in ("?", "？"):
        return None
    raise ValueError(f"label が 0/1/2/? ではありません: {text!r}")


def ndcg(gains_in_order: list[int], judged_gains: list[int], k: int) -> float:
    dcg = sum(g / math.log2(i + 2) for i, g in enumerate(gains_in_order[:k]))
    ideal = sorted(judged_gains, reverse=True)[:k]
    idcg = sum(g / math.log2(i + 2) for i, g in enumerate(ideal))
    return dcg / idcg if idcg > 0 else 0.0


def precision(gains_in_order: list[int], k: int) -> float:
    return sum(1 for g in gains_in_order[:k] if g >= 1) / k


def score_query(rows: list[dict], k: int) -> dict:
    """rows: key.csv と judge.csv を突き合わせた1課題文分(gain・bm25_rank・e5_rank)。"""
    judged = [r["gain"] for r in rows]
    out = {}
    for m in METHODS:
        ranked = sorted((r for r in rows if r[f"{m}_rank"] != ""), key=lambda r: int(r[f"{m}_rank"]))
        gains = [r["gain"] for r in ranked]
        out[m] = {"ndcg": ndcg(gains, judged, k), "p": precision(gains, k)}
    return out


def bootstrap_diff(per_query: dict[str, dict], groups: dict[str, str], metric: str,
                   n: int = 10000, seed: int = 0) -> tuple[float, float, float, str]:
    """e5 − bm25 の平均差と 95% 区間。書き手が2人以上なら書き手ごとに、1人なら課題文ごとに再標本化する。"""
    diffs = {q: v["e5"][metric] - v["bm25"][metric] for q, v in per_query.items()}
    mean = sum(diffs.values()) / len(diffs)
    clusters: dict[str, list[float]] = {}
    for q, d in diffs.items():
        clusters.setdefault(groups.get(q) or "", []).append(d)
    unit = "writer"
    if len(clusters) < 2:
        clusters = {q: [d] for q, d in diffs.items()}
        unit = "query"
    keys = sorted(clusters)
    rng = random.Random(seed)
    stats = []
    for _ in range(n):
        picked = [d for c in (rng.choice(keys) for _ in keys) for d in clusters[c]]
        stats.append(sum(picked) / len(picked))
    stats.sort()
    return mean, stats[int(0.025 * n)], stats[int(0.975 * n) - 1], unit


# ---- コマンド ----

def _default_factory(model: str):
    from .relevance import load_sentence_transformer
    return load_sentence_transformer(model)


def cmd_pool(args, embed_factory: Callable[[str], Callable]) -> int:
    judge = args.out_dir / "judge.csv"
    if judge.exists() and not args.force:
        print(f"エラー: {judge} があります(判定を消さないため上書きしません)。作り直すなら --force", file=sys.stderr)
        return 1
    queries = read_queries(args.queries)
    if not queries:
        print(f"エラー: {args.queries} に課題文がありません(text 列が空)", file=sys.stderr)
        return 1
    records = load_db(args.db)
    from .bm25 import BM25, rank_bm25
    from .relevance import load_or_build_embeddings, rank
    embed = embed_factory(args.model)
    digest = db_hash(args.db)
    emb = load_or_build_embeddings(records, digest, args.model, False, embed, args.cache_dir)
    index = BM25([r["title"] for r in records])
    pools = {}
    for q in queries:
        runs = {"bm25": rank_bm25(q["text"], records, args.k, index),
                "e5": rank(q["text"], records, emb, args.model, embed, args.k)}
        pools[q["qid"]] = build_pool(q["qid"], runs)
        both = sum(1 for it in pools[q["qid"]] if it["bm25_rank"] != "" and it["e5_rank"] != "")
        print(f"{q['qid']}: 判定 {len(pools[q['qid']])} 件(両手法の共通 {both} 件)")
    meta = {"created_at": datetime.now().isoformat(timespec="seconds"), "db": str(args.db), "db_hash": digest,
            "db_count": len(records), "k": args.k, "methods": {"bm25": "Okapi BM25 k1=1.2 b=0.75, 英単語+文字2-gram, タイトル",
                                                              "e5": f"{args.model}, タイトル"},
            "queries": str(args.queries), "queries_hash": hashlib.sha256(args.queries.read_bytes()).hexdigest()}
    write_pool(args.out_dir, queries, pools, meta)
    print(f"判定用リスト: {judge}(合計 {sum(len(p) for p in pools.values())} 件)")
    print(f"対応表(判定者に見せない): {args.out_dir / 'key.csv'}")
    return 0


def _read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def cmd_score(args) -> int:
    meta_path = args.out_dir / "pool_meta.json"
    pool_k = json.loads(meta_path.read_text(encoding="utf-8"))["k"] if meta_path.exists() else None
    if args.k is None:
        args.k = pool_k or 10
    elif pool_k is not None and args.k > pool_k:
        print(f"エラー: --k {args.k} は判定用リストを作ったときの k={pool_k} より大きいので集計できません",
              file=sys.stderr)
        return 1
    labels = {(r["qid"], r["no"]): r["label"] for r in _read_csv(args.out_dir / "judge.csv")}
    by_q: dict[str, list[dict]] = {}
    missing, unsure = [], 0
    for r in _read_csv(args.out_dir / "key.csv"):
        try:
            g = parse_label(labels.get((r["qid"], r["no"]), ""))
        except ValueError:
            missing.append(f"{r['qid']}#{r['no']}")
            continue
        if g is None:
            unsure += 1
            g = 0  # 判断できないは関連なしとして数え、件数を別に出す
        by_q.setdefault(r["qid"], []).append({**r, "gain": g})
    if missing:
        print(f"エラー: 判定が空または不正な行があります: {', '.join(missing[:10])}"
              f"{' ほか' if len(missing) > 10 else ''}", file=sys.stderr)
        return 1
    writers = {}
    qpath = args.queries
    if qpath and qpath.exists():
        writers = {q["qid"]: q.get("writer", "") for q in read_queries(qpath)}
    per_query = {q: score_query(rows, args.k) for q, rows in sorted(by_q.items())}
    k = args.k
    print(f"qid\tBM25 nDCG@{k}\te5 nDCG@{k}\tBM25 P@{k}\te5 P@{k}")
    for q, v in per_query.items():
        print(f"{q}\t{v['bm25']['ndcg']:.3f}\t{v['e5']['ndcg']:.3f}\t{v['bm25']['p']:.2f}\t{v['e5']['p']:.2f}")
    n = len(per_query)
    mean = {m: {x: sum(v[m][x] for v in per_query.values()) / n for x in ("ndcg", "p")} for m in METHODS}
    print(f"平均({n}本)\t{mean['bm25']['ndcg']:.3f}\t{mean['e5']['ndcg']:.3f}\t{mean['bm25']['p']:.2f}\t{mean['e5']['p']:.2f}")
    print(f"判断できない(?): {unsure} 件(関連なしとして計算)")
    if n >= 2:
        for x, name in (("ndcg", f"nDCG@{k}"), ("p", f"P@{k}")):
            d, lo, hi, unit = bootstrap_diff(per_query, writers, x, seed=args.seed)
            print(f"e5 − BM25 の {name}: {d:+.3f}(95%区間 {lo:+.3f}〜{hi:+.3f}、{'書き手' if unit == 'writer' else '課題文'}単位のブートストラップ)")
    return 0


def main(argv: list[str], embed_factory: Callable[[str], Callable] = _default_factory) -> int:
    ap = argparse.ArgumentParser(prog="confprog step2")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pool", help="判定用リストを作る")
    p.add_argument("--queries", type=Path, default=DEFAULT_QUERIES)
    p.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    p.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--cache-dir", type=Path, default=Path("data/db/emb"))
    p.add_argument("--k", type=int, default=10)
    p.add_argument("--force", action="store_true", help="judge.csv があっても作り直す(判定は消える)")
    s = sub.add_parser("score", help="判定から nDCG・P を出す")
    s.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    s.add_argument("--queries", type=Path, default=DEFAULT_QUERIES, help="書き手(writer 列)を読む")
    s.add_argument("--k", type=int, default=None, help="既定は pool_meta.json の k(それより大きい値は不可)")
    s.add_argument("--seed", type=int, default=0, help="ブートストラップの乱数シード")
    args = ap.parse_args(argv[1:] if argv and argv[0] == "step2" else argv)
    return cmd_pool(args, embed_factory) if args.cmd == "pool" else cmd_score(args)
