"""下書き（または照合後）の正解 CSV を自動で点検する。

  python -m tools.gold.check [サイト名 ...]

見ること
  1. 発表番号の重複（再掲はメモに書いてあれば注意だけ）と、連番の抜け
  2. ページ上に出る発表番号の数と行数の比較（サイトに番号の形があるとき）
  3. タイトル・著者名がページ本文に実際にあるか（NFKC・空白除去で比べる）
  4. タイトル・著者が空の行、セッションごとの件数
"""
from __future__ import annotations

import csv
import re
import sys
from collections import Counter, defaultdict

from .common import OUT, SNAP, norm, soup
from .sites import SITES


def page_text(pages: list[str]) -> str:
    return "\n".join(soup(SNAP / p).get_text("\n") for p in pages)


def gaps(ids: list[str]) -> list[str]:
    by_prefix: dict[str, set[int]] = defaultdict(set)
    for pid in ids:
        m = re.match(r"^(.*?)(\d+)$", pid)
        if m:
            by_prefix[m.group(1)].add(int(m.group(2)))
    out = []
    for prefix, nums in sorted(by_prefix.items()):
        lo, hi = min(nums), max(nums)
        missing = [n for n in range(lo, hi + 1) if n not in nums]
        if missing:
            out.append(f"{prefix}{{{','.join(map(str, missing))}}}（{prefix}{lo}〜{prefix}{hi} の間）")
    return out


def check(name: str) -> list[str]:
    _, info = SITES[name]()
    path = OUT / f"draft_{name}.csv"
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    text = page_text(info["pages"])
    ntext = norm(text)
    msgs = []

    ids = [r["発表ID"] for r in rows if r["発表ID"]]
    for pid, n in Counter(ids).items():
        if n > 1:
            memo = " / ".join(r["メモ"] for r in rows if r["発表ID"] == pid and r["メモ"])
            msgs.append(f"[重複] 発表ID {pid} が {n} 行" + (f"（メモ: {memo}）" if memo else "（メモなし：要確認）"))
    for g in gaps(ids):
        msgs.append(f"[番号の抜け] {g}")

    if info.get("id_re"):
        on_page = len(re.findall(info["id_re"], text))
        if on_page != len(rows):
            msgs.append(f"[件数] ページ上の発表番号 {on_page} 個 / 行 {len(rows)} 行")

    for r in rows:
        key = f"{r['発表ID'] or '?'} {r['タイトル'][:25]}"
        if not r["タイトル"]:
            msgs.append(f"[空] タイトルなし: {key}")
        elif norm(r["タイトル"]) not in ntext:
            msgs.append(f"[本文にない] タイトル: {key}")
        authors = [a for a in r["著者"].split(";") if a.strip()]
        if not authors:
            msgs.append(f"[空] 著者なし: {key}")
        for a in authors:
            if norm(a) not in ntext:
                msgs.append(f"[本文にない] 著者「{a.strip()}」: {key}")

    per = Counter(r["セッション"] for r in rows)
    status = Counter(r["確認"] or "(未確認)" for r in rows)
    head = [f"== {name}: {len(rows)} 行  確認列 {dict(status)}",
            "   セッション別: " + ", ".join(f"{s or '(なし)'}={n}" for s, n in per.items())]
    return head + ["   " + m for m in msgs] + ([] if msgs else ["   問題なし"])


def main(argv: list[str]) -> int:
    for name in argv or list(SITES):
        print("\n".join(check(name)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
