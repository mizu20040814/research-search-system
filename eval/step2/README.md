# Step2 評価（TK-48・TK-49・TK-50）

| ファイル | 中身 |
|---|---|
| `queries.csv` | 研究課題文（課題文を書いた人が判定もする）。書き方はプロジェクトファイル `eval/step2/課題文_書き方ガイド_2026-11-30.md` |
| `data/out/step2/judge.csv` | 判定用リスト。`step2 pool` が作る。判定者は `label` に 0/1/2（判断できないは `?`）を書く。手法名と元の順位は入っていない |
| `data/out/step2/key.csv` | 判定用リストの各行が BM25・e5 の何位だったか。**判定が終わるまで判定者は開かない** |
| `data/out/step2/pool_meta.json` | 作ったときの条件（DB のハッシュと件数、手法、課題文ファイルのハッシュ） |

```
python -m confprog step2 pool    # queries.csv から data/out/step2/ に judge.csv・key.csv を作る（judge.csv があれば上書きしない）
python -m confprog step2 score   # 判定から nDCG@10・P@10 と e5−BM25 の差の95%区間を出す（--seed で乱数シード、既定 0）
```

- 課題文は書き終えたらコミットして固定し、それから pool を回す。回した後に文面を直さない
- BM25 はタイトルだけ、英単語＋文字2-gram、k1=1.2・b=0.75。e5 もタイトルだけ（評価方法案 §2-1 の「入力条件は共通」）
- nDCG の利得は 0/1/2 をそのまま使い、理想順位はその課題文の判定済み集合（両手法の上位の和）から作る
- 生成物は `data/out/step2/` に出す（リポジトリの規約。コミットされないので、判定を書き終えた `judge.csv` は別に保存しておく）
