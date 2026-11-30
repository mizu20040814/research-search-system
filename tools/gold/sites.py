"""サイトごとの下書き。各関数は (行のリスト, 点検用の情報) を返す。

点検用の情報：
  pages   … 正解ページの保存ファイル（data/unseen/2026-11-14/raw/ 内）
  id_re   … ページ本文に出る発表番号の形。点検で「ページ上の番号の数」と行数を比べる
"""
from __future__ import annotations

import re

from .common import SNAP, clean, soup, split_authors

TIME = r"\d{1,2}:\d{2}\s*[-–〜~]\s*\d{1,2}:\d{2}"


# ---------------------------------------------------------------- SLUD 2025
SLUD_PAGE = "ai-gakkai.or.jp_sig-slud_sig-announce_105th-sig.html_ce1b882b.html"


def slud():
    s = soup(SNAP / SLUD_PAGE)
    text = s.get_text("\n")
    start = text.index("[4] プログラム", text.index("[4] プログラム") + 1)  # 目次の次に出る本文側
    end = text.index("[6]", start) if "[6]" in text[start:] else len(text)
    lines = [clean(l) for l in text[start:end].split("\n") if clean(l)]
    rows, session, seen = [], "", {}
    i = 0
    while i < len(lines):
        line = lines[i]
        m_head = re.match(rf"^({TIME})\s*(.+)$", line)
        m_item = re.match(r"^(\d+)\.\s*(.+)$", line)
        if m_head:
            session = m_head.group(2)
        elif m_item:
            pid, title = m_item.group(1), m_item.group(2)
            authors = lines[i + 1] if i + 1 < len(lines) else ""
            i += 1
            memo = []
            if session.startswith("招待講演"):
                memo.append("招待講演（決定版§5では対象外。exclude にするか確認）")
            if pid in seen:
                memo.append(f"番号{pid}は「{seen[pid]}」と同じ発表の再掲")
            seen.setdefault(pid, session)
            rows.append({"学会": "SLUD2025", "セッション": session, "発表ID": pid,
                         "タイトル": title, "著者": split_authors(authors), "メモ": "。".join(memo)})
        i += 1
    return rows, {"pages": [SLUD_PAGE], "id_re": None}


# ---------------------------------------------------------------- YANS 2024
YANS_PAGE = "yans.anlp.jp_entry_yans2024program_ff0007c8.html"


def yans():
    s = soup(SNAP / YANS_PAGE)
    body = s.select_one(".entry-content")
    rows, session = [], ""
    for el in body.find_all(["h2", "h3", "ul"], recursive=False):
        if el.name == "h3":
            session = re.sub(r"^\[[^\]]*\]\s*", "", clean(el.get_text(" ")))
            continue
        if el.name != "ul" or not session:
            continue
        for li in el.find_all("li", recursive=False):
            p = li.find("p") or li
            # 1行目が「[番号] タイトル」、最後の行が著者。タイトルが複数行に分かれる発表もある
            parts = [clean(x) for x in p.get_text("\n").split("\n") if clean(x)]
            if len(parts) < 2:
                continue
            m = re.match(r"^\[([A-Z]+\d*-P\d+)\]\s*(.*)$", parts[0])
            if not m:
                continue
            title = clean(" ".join([m.group(2)] + parts[1:-1]))
            authors = parts[-1]
            names = [re.sub(r"\s*氏$", "", n) for n in split_authors(authors)]
            memo = "招待ポスター（決定版§5では対象外の候補。exclude にするか確認）" if m.group(1).startswith("IV-") else ""
            rows.append({"学会": "YANS2024", "セッション": session, "発表ID": m.group(1),
                         "タイトル": title, "著者": names, "メモ": memo})
    return rows, {"pages": [YANS_PAGE], "id_re": r"\[[A-Z]+\d*-P\d+\]"}


# ---------------------------------------------------------------- HAI 2025
HAI_PAGE = "hai-conference.net_symp2025_program.html_f5af90d5.html"


def hai():
    s = soup(SNAP / HAI_PAGE)  # HTML コメント内の旧年ポスター一覧は soup() で除かれる
    rows, session = [], ""
    for el in s.find_all(["h2", "tr"]):
        if el.name == "h2":
            if el.get_text(strip=True).startswith("ポスターセッション"):
                session = clean(el.get_text(" "))
            continue
        title_span = el.select_one("span.td-title")
        if title_span is not None:
            session = clean(re.split(TIME, clean(title_span.get_text(" ")))[0])
            continue
        cells = el.find_all("td", recursive=False)
        if not cells:
            continue
        pid = clean(cells[0].get_text(" "))
        if not re.fullmatch(r"(G|P\d)-\d+", pid):
            continue
        rest = cells[1:]
        if rest and re.fullmatch(TIME, clean(rest[0].get_text(" "))):
            rest = rest[1:]
        title = clean(rest[0].get_text(" "))
        authors = clean(" ".join(c.get_text(" ") for c in rest[1:]))
        rows.append({"学会": "HAI2025", "セッション": session, "発表ID": pid,
                     "タイトル": title, "著者": split_authors(authors), "メモ": ""})
    return rows, {"pages": [HAI_PAGE], "id_re": r"(?<![A-Za-z0-9])(?:G|P\d)-\d+(?![0-9])"}


SITES = {"slud2025": slud, "yans2024": yans, "hai2025": hai}


# ------------------------------------------------- 大きい2大会：セッションを無作為に選ぶ
# 2026-11-30 TK-46 で決定：IPSJ87・FIT2025 は全件ではなく、ページ（分野）ごとにセッションを
# 無作為に選んで、そのセッションだけ全件の正解を作る。選び方は抽出結果を見る前に固定する。
SEED = 20261130
SAMPLE_PER_PAGE = {"ipsj87": 2, "fit2025": 1}


def _sample(name: str, sessions_by_page: list[list[tuple[str, list[dict]]]]):
    import random
    rng = random.Random(f"{SEED}-{name}")
    rows, chosen = [], []
    for page_sessions in sessions_by_page:
        cands = [s for s in page_sessions if s[1]]
        k = min(SAMPLE_PER_PAGE[name], len(cands))
        picked = sorted(rng.sample(range(len(cands)), k))
        for idx in picked:
            key, items = cands[idx]
            chosen.append(key)
            rows.extend(items)
    return rows, chosen


def _page_files(conf: str, year: str) -> list[str]:
    import csv as _csv
    from .common import ROOT
    with (ROOT / "eval" / "unseen_pages.csv").open(encoding="utf-8-sig", newline="") as f:
        return [r["保存ファイル"] for r in _csv.DictReader(f)
                if r["学会"] == conf and r["年"] == year and r["役割"] == "正解"]


def _strip_marks(text: str) -> str:
    return re.sub(r"[○◎●◯]", "", text)


def ipsj87_all():
    """IPSJ87 の全セッション（ページごと）。各要素は (セッションの鍵, 行)。"""
    pages = _page_files("IPSJ", "2025")
    out = []
    for page in pages:
        s = soup(SNAP / page)
        main = s.select_one("#main")
        sessions, cur, key, name = [], None, "", ""
        for el in main.find_all("div", class_=["program1", "program2", "program_box"]):
            cls = el.get("class") or []
            if "program1" in cls:
                a = el.find("a")
                key = (a.get("id") or "").lstrip("S") if a else ""
                name = ""
            elif "program2" in cls:
                name = clean(re.split(r"\s座長\s|　座長　", el.get_text(" "))[0])
                cur = (f"{page}#{key}", [])
                sessions.append(cur)
            elif "program_box" in cls and cur is not None:
                pid = clean(el.select_one(".no").get_text(" ")) if el.select_one(".no") else ""
                box = el.select_one(".title")
                a = box.find("a")
                if a is None:
                    title, authors_text = clean(box.get_text(" ")), ""
                else:
                    title = clean(a.get_text(" "))
                    authors_text = clean(box.get_text(" ").replace(a.get_text(" "), "", 1))
                memo = "講演取消（決定版§5では対象外。exclude にするか確認）" if "講演取消" in title else ""
                cur[1].append({"学会": "IPSJ87", "セッション": name, "発表ID": pid, "タイトル": title,
                               "著者": split_authors(_strip_marks(authors_text)), "メモ": memo,
                               "_page": page, "_key": key})
        out.append(sessions)
    return pages, out


def ipsj87():
    pages, all_sessions = ipsj87_all()
    rows, chosen = _sample("ipsj87", all_sessions)
    for r in rows:
        r["メモ"] = "。".join(x for x in [f"抽出セッション {r['_key']}", r["メモ"]] if x)
    return rows, {"pages": pages, "id_re": None, "sampled": chosen,
                  "n_sessions": sum(len(x) for x in all_sessions),
                  "n_items": sum(len(s[1]) for x in all_sessions for s in x)}


def fit2025_all():
    pages = _page_files("FIT", "2025")
    out = []
    for page in pages:
        s = soup(SNAP / page)
        for m in s.select(".modal"):
            m.decompose()  # モーダル（要旨の重複表示）は除く
        sessions, cur = [], None
        for tr in s.select(".contents tr"):
            st = tr.select_one("td.session_title")
            if st is not None:
                a = st.find("a")
                key = (a.get("id") if a else "") or ""
                cur = (f"{page}#{key}", [])
                sessions.append(cur)
                cur_name = clean(st.get_text(" "))
                continue
            no = tr.select_one("td.program_no")
            if no is None or cur is None:
                continue
            td = no.find_next_sibling("td")
            parts = [clean(x) for x in td.get_text("\n").split("\n") if clean(x)]
            title = parts[0] if parts else ""
            authors_text = _strip_marks(" ".join(parts[1:]))
            names = split_authors(authors_text, extra_seps="・")  # FIT は「・」区切り。所属内の「・」は括弧ごと消える
            cur[1].append({"学会": "FIT2025", "セッション": cur_name, "発表ID": clean(no.get_text(" ")),
                           "タイトル": title, "著者": names, "メモ": "", "_page": page, "_key": key})
        out.append(sessions)
    return pages, out


def fit2025():
    pages, all_sessions = fit2025_all()
    rows, chosen = _sample("fit2025", all_sessions)
    for r in rows:
        r["メモ"] = f"抽出セッション {r['_key']}"
    return rows, {"pages": pages, "id_re": None, "sampled": chosen,
                  "n_sessions": sum(len(x) for x in all_sessions),
                  "n_items": sum(len(s[1]) for x in all_sessions for s in x)}


SITES.update({"ipsj87": ipsj87, "fit2025": fit2025})
