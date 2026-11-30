"""下書きを作る。使い方: python -m tools.gold.draft [--force] [サイト名 ...]（省略で全部）

照合済みの行（確認列が空でない行）がある draft_<大会>.csv は上書きせずに止まる。
上書きしてよいときだけ --force を付ける。
"""
from __future__ import annotations

import argparse
import sys

from .common import OUT, ReviewedError, write_gold
from .sites import SITES


def write_sample(name: str, info: dict) -> None:
    """無作為に選んだセッションの一覧を残す（抽出結果を見る前に固定したことの記録）。"""
    from .sites import SAMPLE_PER_PAGE, SEED
    path = OUT / f"sample_{name}.txt"
    lines = [f"# {name}: ページごとに {SAMPLE_PER_PAGE[name]} セッションを無作為抽出（seed={SEED}-{name}）",
             f"# 全 {info['n_sessions']} セッション・{info['n_items']} 件のうち {len(info['sampled'])} セッション"]
    path.write_text("\n".join(lines + info["sampled"]) + "\n", encoding="utf-8")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="正解データの下書きを作る")
    ap.add_argument("names", nargs="*", help="大会（省略で全部）")
    ap.add_argument("--force", action="store_true", help="照合済みの行があっても上書きする")
    a = ap.parse_args(argv)
    status = 0
    for name in a.names or list(SITES):
        rows, info = SITES[name]()
        try:
            path = write_gold(name, rows, force=a.force)
        except ReviewedError as e:
            print(f"{name}: {e}", file=sys.stderr)
            status = 1
            continue
        print(f"{name}: {len(rows)} 行 -> {path}")
        if "sampled" in info:
            write_sample(name, info)
    return status


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
