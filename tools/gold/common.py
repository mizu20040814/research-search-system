"""下書きスクリプトの共通部品。"""
from __future__ import annotations

import csv
import re
import unicodedata
from pathlib import Path

from bs4 import BeautifulSoup, Comment

ROOT = Path(__file__).resolve().parents[2]
SNAP = ROOT / "data" / "unseen" / "2026-11-14" / "raw"
OUT = ROOT / "eval" / "unseen_gold"
COLUMNS = ["確認", "学会", "セッション", "発表ID", "タイトル", "著者", "メモ"]

_OPEN = "(（"
_CLOSE = ")）"


def soup(path: Path, drop_comments: bool = True) -> BeautifulSoup:
    s = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "lxml")
    if drop_comments:
        for c in s.find_all(string=lambda x: isinstance(x, Comment)):
            c.extract()
    for t in s(["script", "style", "noscript"]):
        t.decompose()
    return s


def clean(text: str | None) -> str:
    """空白（タブ・改行・全角空白を含む）を半角1つにまとめる。文字そのものは変えない。"""
    return re.sub(r"[\s　]+", " ", text or "").strip()


def strip_affiliations(text: str, seps: str | None = None) -> str:
    """著者欄の括弧（半角・全角の混在も可、入れ子も可）を所属として扱う。

    - 括弧の後ろが区切り（, 、 ; など）か末尾なら所属として消す
    - 括弧の前に空白があり、後ろに名前が続くなら、区切りが抜けた所属とみなして区切りに置き換える
      （例「吉川 雄一郎 (大阪大学) 宮下 敬宏」）
    - 括弧が名前に直接つき、後ろに名前が続くなら名前の一部として残す（例「中西（大野） 義典」）
    """
    groups, depth, start = [], 0, None
    for i, ch in enumerate(text):
        if ch in _OPEN:
            if depth == 0:
                start = i
            depth += 1
        elif ch in _CLOSE and depth:
            depth -= 1
            if depth == 0:
                groups.append((start, i + 1))
    out, pos = [], 0
    for a, b in groups:
        out.append(text[pos:a])
        after = text[b:].lstrip()
        before = text[a - 1] if a else " "
        if not after or after[0] in (seps or SEPARATORS):
            pass
        elif before.isspace() or before == "\u3000":
            out.append(",")
        else:
            out.append(text[a:b])
        pos = b
    out.append(text[pos:])
    return "".join(out)


SEPARATORS = ",，、;；"


def split_authors(text: str, extra_seps: str = "") -> list[str]:
    """著者欄から所属を除き、, ， 、 ; （と extra_seps）で区切って名前の並びにする。"""
    seps = SEPARATORS + extra_seps
    names = re.split("[" + re.escape(seps) + "]", strip_affiliations(text, seps))
    return [clean(n) for n in names if clean(n)]


class ReviewedError(RuntimeError):
    """照合済みの行がある下書きを上書きしようとした。"""


def reviewed_count(path: Path) -> int:
    """既存の下書きで「確認」列が埋まっている行の数（ファイルが無ければ 0）。"""
    if not path.exists():
        return 0
    with path.open(encoding="utf-8-sig", newline="") as f:
        return sum(1 for r in csv.DictReader(f) if (r.get("確認") or "").strip())


def write_gold(name: str, rows: list[dict], out: Path = OUT, force: bool = False) -> Path:
    """下書きを書く。照合済みの行が1行でもある既存ファイルは、force なしでは上書きしない。"""
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"draft_{name}.csv"
    n = reviewed_count(path)
    if n and not force:
        raise ReviewedError(f"{path.name} には照合済みの行が {n} 行あるので上書きしない（上書きするなら --force）")
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({
                "確認": r.get("確認", ""),
                "学会": r["学会"],
                "セッション": clean(r.get("セッション")),
                "発表ID": clean(r.get("発表ID")),
                "タイトル": clean(r["タイトル"]),
                "著者": "; ".join(r.get("著者") or []),
                "メモ": r.get("メモ", ""),
            })
    return path


def norm(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "")).lower()
