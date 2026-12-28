"""汎用の抽出：どの学会のプログラムページにも同じ方法をかける(基準手法)。

学会ごとのタグ名・クラス名・正規表現は一切持たない。描画後の HTML の「構造の繰り返し」だけを使う。

1. 文字を持つ要素ごとに、ルートからのタグ・クラスの並び(パス)を求める
   (表のセルは何列目かもパスに入れる。span などの連続はひとつにまとめる)
2. 同じパスの要素をまとめて「欄の候補」とし、文字の特徴を数える
   (長さ・重複のなさ・番号らしさ・時刻らしさ・人名の並びらしさ)
3. いちばんタイトルらしい欄を「タイトル」とし、各タイトルを1件の発表とみなす
4. タイトルの直後に毎回現れて人名の並びらしい欄を「著者」、
   直前に毎回現れて番号らしい欄を「発表番号」とする
5. 数件のタイトルごとに1回ずつ前に現れる欄を「セッション名」とする

使い方:
  python -m confprog.generic <プログラムページのURL> --conference MIRU --year 2026
  python -m confprog.generic <URL> --conference ANLP --html data/raw/xxx.html   # 保存済みHTMLを描画して読む
  python -m confprog.generic --conference ANLP --html data/rendered/xxx.html --no-render
  python -m confprog.generic --conference ANLP --html data/rendered/xxx.html --no-render --title-score count-uniq
      # 比較版(TK-55)：タイトル欄の点数から文字内容の特徴(長さ・番号・時刻・人名)を外す
  python -m confprog.generic --conference ANLP --html data/rendered/xxx.html --no-render --title-score no-name
      # 1つ抜く版(TK-62)：no-len / no-id / no-time / no-name。1つだけ残す版：only-len / only-id / only-time / only-name
"""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .authors import parse_authors, split_top_level
from .dom import Node, parse
from .schema import Presentation

METHOD = "generic-structure-v2.2"  # 抽出結果の JSON に入れる手法名
INLINE_TAGS = {"span", "a", "b", "i", "em", "strong", "small", "font", "sup", "sub", "u", "mark", "label"}
MIN_COUNT = 3  # セッションごとのページ(発表3〜6件)にも対応する
MAX_LINE = 4  # 5行目以降は同じ行番号として扱う

_ID_RE = re.compile(r"^[A-Za-z]{0,8}[\s\-_]?[A-Za-z]{0,3}\d+[A-Za-z]?([\-–_.:][A-Za-z0-9]+)*$")
_TIME_RE = re.compile(r"\d{1,2}[:：]\d{2}")
_HEAD_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "caption", "dt", "th", "summary", "legend"}
_HEAD_WORDS = ("title", "head", "session", "caption")


# ---------- 1. 要素とパス ----------

CLASS_DEPTH = 2  # クラス名を見るのは末端から何段までか(上の段は交互の色分けなどで変わりやすい)


def _step(n: Node, with_class: bool) -> str:
    s = n.tag + ("".join("." + c for c in n.classes) if with_class else "")
    if n.tag in ("td", "th") and n.parent is not None:
        same = [c for c in n.parent.children if isinstance(c, Node) and c.tag == n.tag]
        s += f"[{same.index(n) + 1}]"
    return s


def _path(n: Node) -> tuple[str, ...]:
    steps = []
    while n is not None and n.tag != "#root":
        steps.append(_step(n, len(steps) < CLASS_DEPTH))
        n = n.parent
    return tuple(reversed(steps))


@dataclass
class Unit:
    order: int
    path: tuple[str, ...]
    text: str  # 上付き文字を除いた文字列(特徴の計算と著者・番号に使う)
    node: Node
    href: str | None = None
    full: str = ""  # 上付き文字も含めた文字列(タイトル・セッション名に使う)


def _lines(n: Node, keep_sup: bool = False) -> list[str]:
    """要素の直下に <br> があれば、その位置で中身を行に分ける。"""
    segs: list[list] = [[]]
    for c in n.children:
        if isinstance(c, Node) and c.tag == "br":
            segs.append([])
        else:
            segs[-1].append(c)
    out = []
    for seg in segs:
        t = " ".join("".join(
            x if isinstance(x, str) else x.text(keep_sup) + ("" if x.tag == "sup" else " ") for x in seg
        ).split())
        out.append(t)
    return out


def units(root: Node) -> list[Unit]:
    """自分の直下に文字を持つ要素を文書順に並べる。同じ親の下で同じパスの inline 要素は1つにまとめる。
    1つの要素の中が <br> で複数行に分かれていれば、行ごとに別の単位にする(パスの末尾に行番号をつける)。"""
    out: list[Unit] = []
    merged: dict[tuple, Unit] = {}
    for n in root.iter():
        if n.tag == "#root":
            continue
        own = "".join(c for c in n.children if isinstance(c, str)).strip()
        if not own:
            continue
        text = n.text()
        if not text:
            continue
        path = _path(n)
        lines = _lines(n) if any(isinstance(c, Node) and c.tag == "br" for c in n.children) else []
        if sum(bool(x) for x in lines) >= 2:
            fulls = _lines(n, keep_sup=True)
            for k, (line, full) in enumerate(zip(lines, fulls)):
                if line:
                    out.append(Unit(len(out), path + (f"#{min(k, MAX_LINE)}",), line, n, None, full))
            continue
        a = n if n.tag == "a" else None
        p = n.parent
        while a is None and p is not None and p.tag != "#root":
            a = p if p.tag == "a" else None
            p = p.parent
        href = a.attrs.get("href") if a is not None else None
        key = (path, id(n.parent))
        full = n.text(keep_sup=True)
        if n.tag in INLINE_TAGS and key in merged:
            merged[key].text += " " + text
            merged[key].full += " " + full
            continue
        u = Unit(len(out), path, text, n, href, full)
        out.append(u)
        if n.tag in INLINE_TAGS:
            merged[key] = u
    return out


# ---------- 2. 欄の候補と特徴 ----------

def _namelike(t: str) -> float:
    parts = split_top_level(t)
    names = [re.sub(r"[(（\[【].*?[)）\]】]", "", p).strip() for p in parts]
    names = [x for x in names if x]
    if len(names) >= 2 and statistics.mean(len(x) for x in names) <= 25:
        return 1.0
    if len(names) == 1 and re.search(r"[(（]", t) and len(names[0]) <= 20:
        return 0.5
    return 0.0


def _idlike(t: str) -> bool:
    if _TIME_RE.search(t):
        return False
    toks = t.split()
    return bool(toks) and len(toks) <= 8 and all(_ID_RE.match(x) for x in toks)


def _lenscore(length: float) -> float:
    # 人名(5〜10字)や番号より長く、要旨(数百字)より短いものをタイトルらしいとする
    if length < 20:
        return (length / 20) ** 2
    if length > 200:
        return 200 / length
    return 1.0


@dataclass
class Field:
    path: tuple[str, ...]
    members: list[Unit] = field(default_factory=list)

    @property
    def texts(self) -> list[str]:
        return [u.text for u in self.members]

    def stats(self) -> dict:
        t = self.texts
        n = len(t)
        return {
            "count": n,
            "uniq": len(set(t)) / n,
            "median_len": statistics.median(len(x) for x in t),
            "id": sum(_idlike(x) for x in t) / n,
            "time": sum(bool(_TIME_RE.search(x)) for x in t) / n,
            "name": sum(_namelike(x) for x in t) / n,
        }

    def headish(self) -> bool:
        last = self.path[-3:]
        return any(s.split(".")[0].split("[")[0] in _HEAD_TAGS for s in last) or any(
            w in s.lower() for s in last for w in _HEAD_WORDS
        )


# タイトル欄を選ぶ点数の版(TK-55・TK-62 の比較用)
#   full       : 出現回数 × ユニーク率 × 長さの適切さ × 番号でない度合い × 時刻でない度合い × 人名でない度合い(基準手法)
#   count-uniq : 出現回数 × ユニーク率 だけ(=欄の中の異なる文字列の数)。文字内容の4要素を外した比較版(TK-55)
#   no-<要素>  : full から1要素だけ外した版(1つ抜く、TK-62)
#   only-<要素>: count-uniq に1要素だけ足した版(1つだけ残す、TK-62)
# 欄の候補の作り方・MIN_COUNT・同点の処理・後段(著者・番号・セッション)はどの版も同じ
TITLE_FEATURES = ("len", "id", "time", "name")
TITLE_SCORES = (
    ("full", "count-uniq")
    + tuple(f"no-{k}" for k in TITLE_FEATURES)
    + tuple(f"only-{k}" for k in TITLE_FEATURES)
)


def _feature_factors(s: dict) -> dict[str, float]:
    """文字内容の4要素それぞれの掛け算の係数(1 ならその要素で点が下がらない)。"""
    return {
        "len": _lenscore(s["median_len"]),
        "id": 1 - s["id"],
        "time": 1 - s["time"],
        "name": 1 - s["name"],
    }


def title_features(variant: str) -> tuple[str, ...]:
    """その版の点数に使う文字内容の要素。"""
    if variant == "full":
        return TITLE_FEATURES
    if variant == "count-uniq":
        return ()
    kind, _, key = variant.partition("-")
    if key in TITLE_FEATURES:
        if kind == "no":
            return tuple(k for k in TITLE_FEATURES if k != key)
        if kind == "only":
            return (key,)
    raise ValueError(f"title_score の版が不明です: {variant}({' / '.join(TITLE_SCORES)})")


def title_score(s: dict, variant: str = "full") -> float:
    feats = title_features(variant)
    base = s["count"] * s["uniq"]
    if variant == "full":
        # 基準手法は TK-55 以前と同じ計算のまま(出力を変えない)
        f = _feature_factors(s)
        return base * f["len"] * f["id"] * f["time"] * f["name"]
    # 比較版は異なる文字列の数(整数)に戻してから掛ける。25件×(7/25)が7.000000000000001になるような
    # 丸め誤差で本来の同点が崩れ、ページ内で後の欄が選ばれるのを防ぐ(係数が1の要素しか無い欄どうしも同点のまま)
    score = float(round(base))
    f = _feature_factors(s)
    for k in feats:
        score *= f[k]
    return score


# ---------- 3〜5. 役割の推定 ----------

@dataclass
class Inference:
    title: Field
    author: Field | None
    pid: Field | None
    session: Field | None
    candidates: list[tuple[float, Field, dict]]
    variant: str = "full"

    @property
    def top_ties(self) -> int:
        """最高点と同じ点数だった欄の候補の数(1なら同点なし)。同点ならページ内で先に出た欄が選ばれている。"""
        top = self.candidates[0][0]
        return sum(math.isclose(sc, top, rel_tol=1e-9, abs_tol=1e-12) for sc, _, _ in self.candidates)

    def describe(self) -> dict:
        def p(f):
            return " > ".join(f.path[-4:]) if f else None
        return {
            "title_score": self.variant,
            "title_path": p(self.title),
            "title_top_ties": self.top_ties,
            "author_path": p(self.author),
            "id_path": p(self.pid),
            "session_path": p(self.session),
            "title_candidates": [
                {"path": p(f), "score": round(sc, 1), **{k: round(v, 3) for k, v in st.items()}}
                for sc, f, st in self.candidates[:5]
            ],
        }


def infer(us: list[Unit], variant: str = "full") -> Inference:
    by_path: dict[tuple, Field] = {}
    for u in us:
        by_path.setdefault(u.path, Field(u.path)).members.append(u)
    cands = []
    for f in by_path.values():
        if len(f.members) < MIN_COUNT:
            continue
        st = f.stats()
        cands.append((title_score(st, variant), f, st))
    if not cands:
        raise ValueError("繰り返し現れる文字の欄が見つかりません")
    cands.sort(key=lambda x: -x[0])  # 安定ソート：同点ならページ内で先に出た欄が前
    title = cands[0][1]

    pos = [u.order for u in title.members]
    bounds = pos + [len(us)]

    def after_cov(f: Field) -> float:
        hit = 0
        orders = sorted(u.order for u in f.members)
        j = 0
        for a, b in zip(bounds, bounds[1:]):
            while j < len(orders) and orders[j] <= a:
                j += 1
            hit += j < len(orders) and orders[j] < b
        return hit / len(pos)

    def before_cov(f: Field) -> float:
        prev = [-1] + pos
        orders = set(u.order for u in f.members)
        hit = 0
        for a, b in zip(prev, pos):
            # 直前のタイトルとの間の、タイトルに近い側で見る
            hit += any(o in orders for o in range(max(a + 1, b - 3), b))
        return hit / len(pos)

    others = [f for f in by_path.values() if f is not title and len(f.members) >= 2]

    author = None
    best = 0.0
    for f in others:
        st = f.stats()
        sc = after_cov(f) * st["name"]
        if st["name"] >= 0.3 and sc > best:
            best, author = sc, f
    if best < 0.3:
        author = None

    pid = None
    best = 0.0
    for f in others:
        if f is author:
            continue
        st = f.stats()
        sc = before_cov(f) * st["id"]
        if st["id"] >= 0.8 and sc > best:
            best, pid = sc, f
    if best < 0.5:
        pid = None

    # セッション名：数件のタイトルごとに1回ずつ、その前に現れる欄。
    # 「後ろにタイトルが続く回数」(=区切ったグループの数)が多いほど高くする。
    # 日付の見出しのような粗い区切りや、前置きに2回だけ出る段落は、グループが少ないので選ばれにくい。
    # 受付・休憩などタイトルの続かない見出しが混ざっていても減点しない(プログラム全体の見出しを兼ねる大会がある)
    session = None
    best = 0.0
    for f in others:
        if f in (author, pid):
            continue
        st = f.stats()
        if st["median_len"] > 150:
            continue
        orders = sorted(u.order for u in f.members)
        nxt = orders[1:] + [len(us)]
        groups = sum(any(o < p < q for p in pos) for o, q in zip(orders, nxt))
        # 2回以上区切っていて、かつ発表ごとに現れる欄(時刻・番号など)ではないもの
        if groups < 2 or groups > 0.8 * len(pos):
            continue
        coverage = sum(1 for p in pos if orders[0] < p) / len(pos)
        sc = groups * coverage * st["uniq"] * (1 - 0.5 * st["time"]) * (1.5 if f.headish() else 1.0)
        if sc > best:
            best, session = sc, f

    return Inference(title, author, pid, session, cands, variant)


# 数字を含むものだけを番号とみなす(「Self-supervised」「Multi-task」などを削らない)
_LEAD_ID_RE = re.compile(r"^[\[［(（]?(?=[A-Za-z_.-]*\d)([A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)+)[\]］)）]?\s+(?=\S)")


def _split_lead_id(title: str) -> tuple[str | None, str]:
    """「[S1-P01] タイトル」のように先頭に番号がついていれば分ける。"""
    m = _LEAD_ID_RE.match(title)
    return (m[1], title[m.end():]) if m else (None, title)


def _clean_id(text: str) -> str:
    return re.sub(r"^[^\w]+|[^\w]+$", "", text.split()[0] if text.split() else text)


def extract(html: str, conference: str, year: int | None = None, source_url: str | None = None,
            variant: str = "full"):
    us = units(parse(html))
    inf = infer(us, variant)
    pos = [u.order for u in inf.title.members]
    bounds = pos + [len(us)]

    def first_after(f, a, b):
        if f is None:
            return None
        for u in f.members:
            if a < u.order < b:
                return u
        return None

    def last_before(f, a, b):
        if f is None:
            return None
        hit = None
        for u in f.members:
            if a < u.order < b:
                hit = u
        return hit

    # 次の発表番号やセッション名が出たら、そこから先は別の発表(著者を探すのはその手前まで)
    stops = sorted(u.order for f in (inf.pid, inf.session) if f for u in f.members)

    def stop_after(a, b):
        for o in stops:
            if a < o < b:
                return o
        return b

    strip_lead = sum(bool(_LEAD_ID_RE.match(u.text)) for u in inf.title.members) >= 0.8 * len(pos)

    items = []
    prev = -1
    for t, a, b in zip(inf.title.members, bounds, bounds[1:]):
        au = first_after(inf.author, a, stop_after(a, b))
        idu = last_before(inf.pid, max(prev, a - 4), a)
        se = last_before(inf.session, -1, a)
        names, affs = parse_authors(au.text if au else None)
        lead_id, title_text = _split_lead_id(t.full) if strip_lead else (None, t.full)
        items.append(Presentation(
            conference=conference,
            event=f"{conference}{year}" if year else conference,
            year=year or 0,
            session=se.full if se else "",
            title=title_text,
            authors=names,
            url=t.href,
            presentation_id=_clean_id(idu.text) if idu else lead_id,
            affiliations=affs,
            authors_raw=au.text if au else None,
            source_url=source_url,
        ))
        prev = a
    return items, inf


# ---------- 発表一覧かどうかの判定(ページ特定で使う) ----------

LIST_MIN_TITLES = 3
LIST_LEN_RANGE = (10, 200)  # メニュー(数文字)や要旨(数百字)を外す
LIST_MIN_AUTHOR_COV = 0.5  # お知らせ一覧のように著者の付かない繰り返しを外す


@dataclass
class ListVerdict:
    is_list: bool
    title_count: int
    median_len: float
    author_coverage: float
    titles: list[str]
    reason: str


def judge_list(html: str, variant: str = "full") -> ListVerdict:
    """ページが発表一覧かを、抽出器の推定結果から判定する。理由は最初に落ちた条件。"""
    us = units(parse(html))
    try:
        inf = infer(us, variant)
    except ValueError:
        return ListVerdict(False, 0, 0.0, 0.0, [], "繰り返しの欄なし")
    titles = [u.full for u in inf.title.members]
    n = len(titles)
    median_len = statistics.median(len(u.text) for u in inf.title.members)
    pos = [u.order for u in inf.title.members] + [len(us)]
    authors = sorted(u.order for u in inf.author.members) if inf.author else []
    covered = sum(any(a < o < b for o in authors) for a, b in zip(pos, pos[1:]))
    cov = covered / n

    lo, hi = LIST_LEN_RANGE
    if n < LIST_MIN_TITLES:
        reason = f"タイトル {n} 件 < {LIST_MIN_TITLES}"
    elif not lo <= median_len <= hi:
        reason = f"長さ中央値 {median_len:.1f} が {lo}〜{hi} の外"
    elif cov < LIST_MIN_AUTHOR_COV:
        reason = f"著者付き {cov:.2f} < {LIST_MIN_AUTHOR_COV}"
    else:
        reason = "ok"
    return ListVerdict(reason == "ok", n, float(median_len), cov, titles, reason)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="confprog.generic", description="汎用の抽出(構造推定)")
    ap.add_argument("url", nargs="?", help="プログラムページの URL")
    ap.add_argument("--conference", required=True, help="学会名(出力に入れるだけ。抽出には使わない)")
    ap.add_argument("--year", type=int)
    ap.add_argument("--html", type=Path, help="保存済みの HTML を使う")
    ap.add_argument("--no-render", action="store_true", help="ブラウザで描画せずにそのまま読む")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--title-score", choices=TITLE_SCORES, default="full",
                    help="タイトル欄を選ぶ点数の版(count-uniq は文字内容の4要素を外した比較版 TK-55、"
                         "no-* は1要素だけ外す版・only-* は1要素だけ残す版 TK-62)")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if not args.url and not args.html:
        ap.error("URL か --html のどちらかが必要です")

    from .fetch import FetchError, fetch
    from .render import RenderError, render

    try:
        html = args.html.read_text(encoding="utf-8") if args.html else None
        if not args.no_render:
            html = render(args.url, html=html) if args.url else render(None, html=html)
        elif html is None:
            html = fetch(args.url)
    except (FetchError, RenderError) as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1

    try:
        items, inf = extract(html, args.conference, args.year, args.url, args.title_score)
    except ValueError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1

    name = f"{args.conference.lower()}{args.year or ''}"
    suffix = "" if args.title_score == "full" else f"_{args.title_score}"
    out = args.out or Path("data/out") / f"generic_{name}{suffix}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "method": METHOD,
        "title_score": args.title_score,
        "conference": args.conference,
        "year": args.year,
        "source_url": args.url,
        "extracted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "inference": inf.describe(),
        "count": len(items),
        "presentations": [p.to_dict() for p in items],
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    d = inf.describe()
    print(f"抽出件数: {len(items)} 件 / 異なるタイトル: {len({p.title for p in items})} 件")
    print(f"  title_score  : {d['title_score']}(最高点の同点候補 {d['title_top_ties']} 個)")
    for k in ("title_path", "author_path", "id_path", "session_path"):
        print(f"  {k:13s}: {d[k]}")
    print(f"  著者なし: {sum(not p.authors for p in items)} 件 / セッションなし: {sum(not p.session for p in items)} 件")
    for p in items[:3]:
        print(f"  - [{p.session}] {p.presentation_id or ''} {p.title} / {', '.join(p.authors)}")
    print(f"保存先: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
