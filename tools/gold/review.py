"""正解 CSV（下書き）を保存済みページと見比べて照合するためのローカルツール。

  python -m tools.gold.review <大会> [--port 8765] [--no-browser]
  例: python -m tools.gold.review yans2024

ブラウザが開き、左に保存済み HTML（HTML コメント・script を除いて描画）、右に CSV の行が並ぶ。
行を選ぶとページ内のタイトル・著者に色が付き、その場所までスクロールする。

キー操作
  j / k   次・前の行        o   ok             e   exclude
  f       値を直して fix     m   この行の後ろに行を足して missing
  u       確認列を空に戻す    s   保存（Ctrl+S でも可）

一括 ok は入れていない（正解の照合は目で見ることに意味があるため）。
代わりに、ページの文字列と一致しない行とメモに対象外の候補がある行に色を付け、先頭に並べられる。
保存すると CSV に書き戻し、tools.gold.check の点検結果を表示する。
サーバーは 127.0.0.1 だけで待ち受ける。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import threading
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from .common import COLUMNS, OUT, SNAP, clean, norm

STATUSES = ("ok", "fix", "missing", "exclude")
EXCLUDE_HINT = re.compile(r"招待|取消|対象外")
SAMPLE_KEY = re.compile(r"抽出セッション\s*(\S+?)(?:。|$)")


# ------------------------------------------------------------------ CSV
def csv_path(name: str, out: Path = OUT) -> Path:
    return out / f"draft_{name}.csv"


def read_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [{c: (r.get(c) or "") for c in COLUMNS} for r in csv.DictReader(f)]


def write_rows(path: Path, rows: list[dict]) -> None:
    """列の並びを保ったまま書き戻す。途中で落ちても元の CSV が壊れないよう一時ファイルから置き換える。"""
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({c: clean(str(r.get(c, ""))) if c != "確認" else str(r.get(c, "")).strip()
                        for c in COLUMNS})
    os.replace(tmp, path)


def validate(rows: object) -> list[dict]:
    if not isinstance(rows, list):
        raise ValueError("rows がリストではない")
    out = []
    for i, r in enumerate(rows):
        if not isinstance(r, dict):
            raise ValueError(f"{i} 行目が辞書ではない")
        st = str(r.get("確認", "")).strip()
        if st and st not in STATUSES:
            raise ValueError(f"{i} 行目の確認列が不正: {st}")
        out.append({c: str(r.get(c, "")) for c in COLUMNS})
    return out


def progress(out: Path = OUT) -> list[dict]:
    """大会ごとの確認済み行数（確認列が空でない行）。"""
    res = []
    for p in sorted(out.glob("draft_*.csv")):
        rows = read_rows(p)
        res.append({"name": p.stem[len("draft_"):], "total": len(rows),
                    "done": sum(1 for r in rows if r["確認"].strip())})
    return res


# ------------------------------------------------------------------ 行の注意点
def annotate(rows: list[dict], page_texts: list[str]) -> list[dict]:
    """各行について、載っているページと、ページの文字列との一致を調べる。

    match: "exact"（空白をまとめれば同じ）/ "norm"（NFKC・空白除去なら同じ＝表記揺れ）/ "none"
    """
    cleaned = [clean(t) for t in page_texts]
    normed = [norm(t) for t in page_texts]
    out = []
    for r in rows:
        title = clean(r["タイトル"])
        page, match = -1, "none"
        if title:
            for i, t in enumerate(cleaned):
                if title in t:
                    page, match = i, "exact"
                    break
            else:
                nt = norm(title)
                for i, t in enumerate(normed):
                    if nt and nt in t:
                        page, match = i, "norm"
                        break
        authors = [a.strip() for a in r["著者"].split(";") if a.strip()]
        where = normed[page] if page >= 0 else "".join(normed)
        missing = [a for a in authors if norm(a) not in where]
        m = SAMPLE_KEY.search(r["メモ"])
        out.append({"page": page, "match": match, "authors_missing": missing,
                    "exclude_hint": bool(EXCLUDE_HINT.search(r["メモ"])),
                    "sample": m.group(1) if m else ""})
    return out


# ------------------------------------------------------------------ サーバー
@dataclass
class Review:
    name: str
    csv_file: Path
    pages: list[str]                 # 保存ファイル名
    page_html: list[str]             # 描画用（コメント・script 除去済み）
    page_text: list[str]
    samples: list[str] = field(default_factory=list)   # "ファイル#鍵"
    checker: Callable[[str], list[str]] | None = None
    out_dir: Path = OUT
    lock: threading.Lock = field(default_factory=threading.Lock)

    def data(self) -> dict:
        rows = read_rows(self.csv_file)
        return {"name": self.name, "pages": self.pages, "rows": rows,
                "notes": annotate(rows, self.page_text), "samples": self.samples,
                "statuses": list(STATUSES), "progress": progress(self.out_dir)}

    def save(self, rows: object) -> dict:
        rows = validate(rows)
        with self.lock:
            write_rows(self.csv_file, rows)
        report = self.checker(self.name) if self.checker else []
        return {"saved": len(rows), "check": report, "notes": annotate(rows, self.page_text),
                "progress": progress(self.out_dir)}


def load(name: str) -> Review:
    from .check import check
    from .common import soup
    from .sites import SITES

    if name not in SITES:
        raise SystemExit(f"大会名が違う: {name}（{', '.join(SITES)} のどれか）")
    _, info = SITES[name]()
    html, text = [], []
    for p in info["pages"]:
        s = soup(SNAP / p)
        for a in s.find_all("a", href=True):     # 照合中に別ページへ飛ばないようにする
            a["data-href"] = a["href"]
            del a["href"]
        html.append(str(s))
        text.append(s.get_text("\n"))
    return Review(name=name, csv_file=csv_path(name), pages=info["pages"], page_html=html,
                  page_text=text, samples=list(info.get("sampled") or []), checker=check)


def make_handler(review: Review):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):   # 端末を静かにする
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def do_GET(self):
            if self.path == "/":
                self._send(200, APP_HTML.encode("utf-8"), "text/html; charset=utf-8")
            elif self.path == "/api/data":
                self._json(review.data())
            elif m := re.fullmatch(r"/page/(\d+)", self.path):
                i = int(m.group(1))
                if i >= len(review.page_html):
                    return self._json({"error": "ページがない"}, 404)
                self._send(200, (review.page_html[i] + PAGE_STYLE).encode("utf-8"),
                           "text/html; charset=utf-8")
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self):
            if self.path != "/api/save":
                return self._json({"error": "not found"}, 404)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n).decode("utf-8"))
                self._json(review.save(body.get("rows")))
            except (ValueError, KeyError, AttributeError) as e:
                self._json({"error": str(e)}, 400)

    return Handler


def serve(review: Review, port: int = 8765) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(review))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="正解 CSV の照合ツール")
    ap.add_argument("name", help="大会（yans2024, ipsj87, fit2025, hai2025, slud2025）")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)
    review = load(a.name)
    httpd = serve(review, a.port)
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    print(f"{a.name}: {url} で開いています（終了は Ctrl+C）")
    if not a.no_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


# ------------------------------------------------------------------ 画面
PAGE_STYLE = """<style>
::highlight(gr-title){background:#ffe066;color:#000}
::highlight(gr-author){background:#a5d8ff;color:#000}
mark.gr-title{background:#ffe066;color:#000} mark.gr-author{background:#a5d8ff;color:#000}
</style>"""

APP_HTML = r"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><title>正解データの照合</title>
<style>
:root{--bd:#ccc;--sel:#e7f1ff}
*{box-sizing:border-box} body{margin:0;font:13px/1.45 system-ui,"Yu Gothic UI",sans-serif;height:100vh;display:flex;flex-direction:column}
header{padding:6px 10px;border-bottom:1px solid var(--bd);display:flex;gap:12px;align-items:center;flex-wrap:wrap}
header b{font-size:15px} .prog span{margin-right:10px;color:#555} .prog .cur{color:#000;font-weight:bold}
main{flex:1;display:flex;min-height:0}
#left{flex:1.1;display:flex;flex-direction:column;border-right:1px solid var(--bd);min-width:0}
#left select{margin:4px}
iframe{flex:1;border:0;width:100%}
#right{flex:1;display:flex;flex-direction:column;min-width:0}
#tools{padding:4px 8px;border-bottom:1px solid var(--bd);display:flex;gap:8px;flex-wrap:wrap;align-items:center}
#tools button{font-size:12px}
#list{flex:1;overflow:auto}
.row{padding:5px 8px;border-bottom:1px solid #eee;cursor:pointer;border-left:5px solid transparent}
.row.sel{background:var(--sel)}
.row.none{border-left-color:#e03131} .row.norm{border-left-color:#f59f00} .row.hint{outline:2px dashed #9c36b5;outline-offset:-2px}
.row .meta{color:#666;font-size:12px} .row .t{font-weight:600}
.st{display:inline-block;min-width:54px;text-align:center;border-radius:3px;font-size:11px;padding:0 4px;margin-right:6px;background:#eee}
.st.ok{background:#b2f2bb}.st.fix{background:#ffd8a8}.st.missing{background:#d0bfff}.st.exclude{background:#ced4da}
.warn{color:#c92a2a;font-size:12px}
#edit{display:none;border-top:2px solid #339af0;padding:8px;background:#f8f9fa}
#edit label{display:block;font-size:12px;color:#555} #edit input{width:100%;font:inherit;margin-bottom:4px}
#report{max-height:30vh;overflow:auto;white-space:pre-wrap;font:12px monospace;border-top:1px solid var(--bd);padding:6px;display:none}
.legend span{margin-right:8px;font-size:12px}
kbd{border:1px solid #aaa;border-radius:3px;padding:0 3px;font-size:11px}
</style></head><body>
<header><b id="title">照合</b><span class="prog" id="prog"></span><span id="dirty"></span></header>
<main>
 <section id="left"><select id="pageSel"></select><iframe id="frame"></iframe></section>
 <section id="right">
  <div id="tools">
   <label><input type="checkbox" id="flagFirst" checked> 要注意を先頭に</label>
   <label><input type="checkbox" id="onlyTodo"> 未確認だけ</label>
   <span id="samples"></span>
   <button id="saveBtn">保存 (s)</button>
  </div>
  <div class="legend" style="padding:2px 8px">
   <span style="border-left:5px solid #e03131;padding-left:3px">ページにない</span>
   <span style="border-left:5px solid #f59f00;padding-left:3px">表記揺れだけ一致</span>
   <span style="outline:2px dashed #9c36b5;padding:0 3px">対象外の候補</span>
   <span><kbd>j</kbd><kbd>k</kbd>移動 <kbd>o</kbd>ok <kbd>f</kbd>fix <kbd>m</kbd>missing <kbd>e</kbd>exclude <kbd>u</kbd>戻す <kbd>s</kbd>保存</span>
  </div>
  <div id="list"></div>
  <div id="edit">
   <div id="editHead"></div>
   <label>セッション<input data-k="セッション"></label>
   <label>発表ID<input data-k="発表ID"></label>
   <label>タイトル<input data-k="タイトル"></label>
   <label>著者（; 区切り）<input data-k="著者"></label>
   <label>メモ<input data-k="メモ"></label>
   <button id="editOk">確定 (Enter)</button> <button id="editCancel">やめる (Esc)</button>
  </div>
  <div id="report"></div>
 </section>
</main>
<script>
let D=null, rows=[], notes=[], order=[], cur=-1, page=-1, dirty=false, editing=null, sampleFilter="";
let gen=0; // 変更のたびに増やす。保存中に変更があったら未保存のまま保つため
function touch(){gen++;dirty=true;}
const $=s=>document.querySelector(s);
const frame=$("#frame");

function nfkc(s){return (s||"").normalize("NFKC").replace(/\s+/g,"").toLowerCase();}
function esc(s){return (s||"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));}

async function init(){
  D=await (await fetch("/api/data")).json();
  rows=D.rows; notes=D.notes;
  $("#title").textContent="照合: "+D.name;
  document.title="照合 "+D.name;
  D.pages.forEach((p,i)=>{const o=document.createElement("option");o.value=i;o.textContent=(i+1)+". "+p;$("#pageSel").appendChild(o);});
  const keys=[...new Set(notes.map(n=>n.sample).filter(Boolean))];
  if(keys.length){
    const sel=document.createElement("select");
    sel.innerHTML='<option value="">抽出セッション：すべて</option>'+keys.map(k=>`<option>${esc(k)}</option>`).join("");
    sel.onchange=()=>{sampleFilter=sel.value;render();const i=order[0];if(i!==undefined)select(i);};
    $("#samples").appendChild(sel);
  }
  showProgress(D.progress);
  render();
  if(order.length) select(order[0]);
}
function showProgress(p){
  $("#prog").innerHTML=p.map(x=>`<span class="${x.name===D.name?'cur':''}">${esc(x.name)} ${x.done}/${x.total}</span>`).join("");
}
function flagged(i){const n=notes[i]||{};return n.match!=="exact"||n.exclude_hint||(n.authors_missing||[]).length>0;}
function computeOrder(){
  let idx=rows.map((_,i)=>i);
  if(sampleFilter) idx=idx.filter(i=>(notes[i]||{}).sample===sampleFilter);
  if($("#onlyTodo").checked) idx=idx.filter(i=>!rows[i]["確認"]||i===cur);
  if($("#flagFirst").checked) idx.sort((a,b)=>(flagged(b)-flagged(a))||(a-b));
  return idx;
}
function render(){
  order=computeOrder();
  const L=$("#list"); L.innerHTML="";
  for(const i of order){
    const r=rows[i], n=notes[i]||{}, st=r["確認"];
    const d=document.createElement("div");
    d.className="row "+(n.match||"none")+(n.exclude_hint?" hint":"")+(i===cur?" sel":"");
    d.dataset.i=i;
    let warn="";
    if(n.match==="none") warn+="タイトルがページにない。";
    if(n.match==="norm") warn+="タイトルは表記揺れ（全角半角・空白）でだけ一致。";
    if((n.authors_missing||[]).length) warn+="ページにない著者: "+n.authors_missing.join(", ");
    d.innerHTML=`<div><span class="st ${st}">${st||"未確認"}</span><span class="meta">${i+1}. ${esc(r["発表ID"])} ｜ ${esc(r["セッション"])}</span></div>
      <div class="t">${esc(r["タイトル"])}</div><div class="meta">${esc(r["著者"])}</div>
      ${r["メモ"]?`<div class="meta">メモ: ${esc(r["メモ"])}</div>`:""}${warn?`<div class="warn">${esc(warn)}</div>`:""}`;
    d.onclick=()=>select(i);
    L.appendChild(d);
  }
  $("#dirty").textContent=dirty?"● 未保存の変更あり":"";
}
function loadPage(p){
  return new Promise(res=>{
    if(p===page) return res();
    page=p; $("#pageSel").value=p;
    frame.onload=()=>res(); frame.src="/page/"+p;
  });
}
async function select(i){
  cur=i;
  document.querySelectorAll(".row.sel").forEach(e=>e.classList.remove("sel"));
  const el=document.querySelector(`.row[data-i="${i}"]`);
  if(el){el.classList.add("sel");el.scrollIntoView({block:"nearest"});}
  const n=notes[i]||{};
  await loadPage(n.page>=0?n.page:(page>=0?page:0));
  highlight(rows[i]);
}
// ページの文字を NFKC・空白除去した列と、元のテキストノード位置との対応を作る
let index=null, indexDoc=null;
function buildIndex(doc){
  const w=doc.createTreeWalker(doc.body,NodeFilter.SHOW_TEXT); const map=[]; let s="";
  for(let nd=w.nextNode();nd;nd=w.nextNode()){
    const t=nd.data;
    for(let k=0;k<t.length;k++){
      const c=t[k].normalize("NFKC").replace(/\s+/g,"").toLowerCase();
      for(const ch of c){s+=ch;map.push([nd,k]);}
    }
  }
  return {s,map};
}
function findRange(doc,text,from=0){
  const q=nfkc(text); if(!q) return null;
  const at=index.s.indexOf(q,from); if(at<0) return null;
  const [n1,o1]=index.map[at], [n2,o2]=index.map[at+q.length-1];
  const r=doc.createRange(); r.setStart(n1,o1); r.setEnd(n2,o2+1); return {r,at};
}
function highlight(row){
  const doc=frame.contentDocument; if(!doc||!doc.body) return;
  if(indexDoc!==doc){index=buildIndex(doc);indexDoc=doc;}
  const hasHL=typeof frame.contentWindow.Highlight==="function"&&frame.contentWindow.CSS&&frame.contentWindow.CSS.highlights;
  const t=findRange(doc,row["タイトル"]);
  const ranges={title:[],author:[]};
  if(t){
    ranges.title.push(t.r);
    // 著者はタイトルの近く（後ろ 600 字以内、なければ前 300 字）で探す
    for(const a of row["著者"].split(";").map(x=>x.trim()).filter(Boolean)){
      let f=findRange(doc,a,t.at);
      if(f&&f.at-t.at>600) f=null;
      if(!f){const g=findRange(doc,a,Math.max(0,t.at-300)); if(g&&g.at<t.at+600) f=g;}
      if(f) ranges.author.push(f.r);
    }
  }
  if(hasHL){
    const W=frame.contentWindow;
    W.CSS.highlights.set("gr-title",new W.Highlight(...ranges.title));
    W.CSS.highlights.set("gr-author",new W.Highlight(...ranges.author));
  }else{
    const sel=frame.contentWindow.getSelection(); sel.removeAllRanges(); if(t) sel.addRange(t.r);
  }
  if(t){
    const box=t.r.getBoundingClientRect();
    frame.contentWindow.scrollBy({top:box.top-frame.clientHeight/3,behavior:"instant"});
  }else if(row["メモ"]){
    const m=/抽出セッション\s*(\S+?)(?:。|$)/.exec(row["メモ"]);
    if(m){const e=doc.getElementById(m[1])||doc.getElementById("S"+m[1])||doc.getElementsByName(m[1])[0]; if(e) e.scrollIntoView();}
  }
}
function mark(st){
  if(cur<0) return;
  rows[cur]["確認"]=st; touch();
  const pos=order.indexOf(cur);
  render();
  const next=order[Math.min(pos+1,order.length-1)];
  if(st&&next!==undefined&&next!==cur) select(next); else select(cur);
}
function move(d){
  if(!order.length) return;
  let pos=order.indexOf(cur); pos=pos<0?0:Math.max(0,Math.min(order.length-1,pos+d));
  select(order[pos]);
}
function openEdit(i,mode){
  editing={i,mode};
  $("#editHead").textContent=mode==="missing"?"足す行（ページにあるのに CSV に無い発表）":"直す値（"+(i+1)+" 行目）";
  document.querySelectorAll("#edit input").forEach(inp=>inp.value=mode==="missing"?(inp.dataset.k==="セッション"?rows[i]["セッション"]:""):rows[i][inp.dataset.k]);
  $("#edit").style.display="block";
  $("#edit input[data-k='"+(mode==="missing"?"発表ID":"タイトル")+"']").focus();
}
function closeEdit(apply){
  if(!editing) return;
  const {i,mode}=editing; editing=null; $("#edit").style.display="none";
  if(!apply) return;
  const v={}; document.querySelectorAll("#edit input").forEach(inp=>v[inp.dataset.k]=inp.value.trim());
  if(mode==="missing"){
    const r={"確認":"missing","学会":rows[i]["学会"],...v};
    rows.splice(i+1,0,r); notes.splice(i+1,0,{page:notes[i].page,match:"exact",authors_missing:[],exclude_hint:false,sample:notes[i].sample});
    touch(); render(); select(i+1);
  }else{
    Object.assign(rows[i],v); rows[i]["確認"]="fix"; touch(); render(); select(i);
  }
}
async function save(){
  const sent=gen;
  const res=await fetch("/api/save",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({rows})});
  const j=await res.json();
  const R=$("#report"); R.style.display="block";
  if(j.error){R.textContent="保存できませんでした: "+j.error;return;}
  const changed=gen!==sent; // 送信後に変更があれば、その分はまだ保存されていない
  if(!changed){notes=j.notes; dirty=false;}
  showProgress(j.progress); render(); if(cur>=0) select(cur);
  R.textContent=`保存しました（${j.saved} 行）`+(changed?"。保存中に加えた変更はまだ保存されていません（もう一度 s）":"")+"\n"+(j.check||[]).join("\n");
}
document.addEventListener("keydown",e=>{
  if(editing){
    if(e.key==="Enter"){e.preventDefault();closeEdit(true);}
    else if(e.key==="Escape"){e.preventDefault();closeEdit(false);}
    return;
  }
  if((e.ctrlKey||e.metaKey)&&e.key==="s"){e.preventDefault();save();return;}
  if(e.ctrlKey||e.metaKey||e.altKey||e.target.tagName==="INPUT"||e.target.tagName==="SELECT") return;
  const k=e.key;
  if(k==="j") move(1); else if(k==="k") move(-1);
  else if(k==="o") mark("ok"); else if(k==="e") mark("exclude"); else if(k==="u") mark("");
  else if(k==="f"&&cur>=0) openEdit(cur,"fix");
  else if(k==="m"&&cur>=0) openEdit(cur,"missing");
  else if(k==="s") save();
  else return;
  e.preventDefault();
});
frame.addEventListener("load",()=>{ // iframe 内でもキー操作を受ける
  indexDoc=null;
  frame.contentDocument.addEventListener("keydown",e=>{
    const ev=new KeyboardEvent("keydown",{key:e.key,ctrlKey:e.ctrlKey,metaKey:e.metaKey,altKey:e.altKey,cancelable:true});
    document.dispatchEvent(ev); if(ev.defaultPrevented) e.preventDefault();
  });
});
$("#pageSel").onchange=e=>loadPage(+e.target.value);
$("#flagFirst").onchange=render; $("#onlyTodo").onchange=render;
$("#saveBtn").onclick=save; $("#editOk").onclick=()=>closeEdit(true); $("#editCancel").onclick=()=>closeEdit(false);
window.addEventListener("beforeunload",e=>{if(dirty){e.preventDefault();e.returnValue="";}});
init();
</script></body></html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
