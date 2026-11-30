"""下書きを作る。使い方: python -m tools.gold.draft [サイト名 ...]（省略で全部）"""
from __future__ import annotations

import sys

from .common import OUT, write_gold
from .sites import SITES


def write_sample(name: str, info: dict) -> None:
    """無作為に選んだセッションの一覧を残す（抽出結果を見る前に固定したことの記録）。"""
    from .sites import SAMPLE_PER_PAGE, SEED
    path = OUT / f"sample_{name}.txt"
    lines = [f"# {name}: ページごとに {SAMPLE_PER_PAGE[name]} セッションを無作為抽出（seed={SEED}-{name}）",
             f"# 全 {info['n_sessions']} セッション・{info['n_items']} 件のうち {len(info['sampled'])} セッション"]
    path.write_text("\n".join(lines + info["sampled"]) + "\n", encoding="utf-8")


def main(argv: list[str]) -> int:
    for name in argv or list(SITES):
        rows, _ = SITES[name]()
        rows_, info = rows, _
        path = write_gold(name, rows_)
        print(f"{name}: {len(rows_)} 行 -> {path}")
        if "sampled" in info:
            write_sample(name, info)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
