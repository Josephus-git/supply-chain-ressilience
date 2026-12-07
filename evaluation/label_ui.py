"""Local web page for filling in the author's labelling sheets (LABELLING_INSTRUCTIONS §2-§5).

One guided list of the four sheets notebook 03 reads, in this order:
  1. main/claims_JO.csv      B2 claim support      (Table 5)
  2. main/factor_JO.csv      C2 deciding factor    (Table 10)
  3. main/rubric_JO.csv      D1 rubric             (Table 11)
  4. graph_off/rubric_JO.csv D2 graph on vs off    (Table 12)
Each screen shows one unit, only the evidence it needs, and the answer buttons.
Answers are written straight into the CSV; every other column is left as it is.

    .venv/bin/python -m evaluation.label_ui          # http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent / "labelling"
RATER = "JO"
STEPS = [  # (round, sheet, title, answer columns)
    ("main", "claims", "Claim support", ["label", "notes"]),
    ("main", "factor", "Deciding factor", ["factor_consistent", "reason_cited", "notes"]),
    ("main", "rubric", "Usefulness score", ["completeness", "accuracy", "relevance", "actionability", "clarity", "insightfulness", "notes"]),
    ("graph_off", "rubric", "Usefulness score (graph off)", ["completeness", "accuracy", "relevance", "actionability", "clarity", "insightfulness", "notes"]),
]
LOCK = threading.Lock()


# ---------- sheets ----------
def sheet_path(step: int) -> Path:
    rnd, sheet, *_ = STEPS[step]
    return ROOT / rnd / f"{sheet}_{RATER}.csv"


def read_sheet(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        return list(r.fieldnames or []), list(r)


def write_sheet(path: Path, cols: list[str], rows: list[dict[str, str]]) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\r\n")  # the sheets were written with CRLF
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


# ---------- run outputs ----------
SECTION = re.compile(r"^(ITEMS|SUPPLIERS|SHARED EVIDENCE|COUNTRY EVIDENCE|EVIDENCE) \(.*\):\s*$", re.M)
_cache: dict[tuple[str, str], dict] = {}


def parse_output(rnd: str, run: str) -> dict:
    key = (rnd, run)
    if key in _cache:
        return _cache[key]
    text = (ROOT / rnd / "outputs" / f"{run}.md").read_text(encoding="utf-8")
    as_of = re.search(r"\*\*As-of date:\*\*\s*(\S+)", text)
    answer = text.split("## Automatic citation check")[0].split("\n", 1)[1]  # drop the "# Rxx" line
    given = text.split("## What the model was given", 1)[1] if "## What the model was given" in text else ""
    data: dict = {}
    dec = json.JSONDecoder()
    for m in SECTION.finditer(given):
        rest = given[m.end():].lstrip()
        if rest.startswith(("[", "{")):
            data[m.group(1)] = dec.raw_decode(rest)[0]
    q = text.split("## The answer")[0].split("## The question", 1)[-1]
    question = re.search(r"\*\*Question:\*\*\s*(.+)", q)
    out = {"as_of": as_of.group(1) if as_of else "", "question": question.group(1).strip() if question else "",
           "answer": answer.strip(), "given": given.strip(), "data": data}
    _cache[key] = out
    return out


def fmt(v, ind: int = 0) -> str:
    """Plain readable text instead of JSON."""
    pad = "  " * ind
    if isinstance(v, dict):
        lines = []
        for k, x in v.items():
            if isinstance(x, (dict, list)) and x:
                lines.append(f"{pad}{k}:\n{fmt(x, ind + 1)}")
            else:
                lines.append(f"{pad}{k}: {'—' if x in (None, '', [], {}) else x}")
        return "\n".join(lines)
    if isinstance(v, list):
        if all(not isinstance(x, (dict, list)) for x in v):
            return "\n".join(f"{pad}• {x}" for x in v)
        return "\n".join(f"{pad}•\n{fmt(x, ind + 1)}" for x in v)
    return f"{pad}{v}"


def resolve(cite: str, subject: str, d: dict) -> dict:
    items = d.get("ITEMS") or []
    suppliers = {s.get("supplier_id"): s for s in d.get("SUPPLIERS") or []}
    m = re.match(r"^match:(\d+):(.+)$", cite)
    if m:
        n, sid = int(m.group(1)), m.group(2)
        for it in items:
            for c in it.get("candidates", []):
                if c.get("supplier_id") == sid and it.get("item") == n:
                    mp = c.get("matched_products") or {}
                    if mp.get("citation") != cite:  # listed, but this id was never given (e.g. no shipments by the date)
                        return {"id": cite, "kind": "Product match", "missing":
                                f"This citation id was not given to the model. Item {n} lists the supplier only with the note: "
                                f"\"{c.get('note', 'no matched products')}\"."}
                    out = {"id": cite, "kind": f"Products matched for item {n} — {c.get('supplier_name', sid)}",
                           "text": fmt(mp.get("products"))}
                    if subject and sid != subject:
                        out["warn"] = f"Wrong supplier: this match is for {sid}, but the claim is about {subject}."
                    return out
        elsewhere = [it.get("item") for it in items for c in it.get("candidates", []) if c.get("supplier_id") == sid]
        why = f"this supplier is a candidate for item {elsewhere[0]}, not item {n}" if elsewhere else "this supplier is not a candidate in what the model was given"
        return {"id": cite, "kind": "Product match", "missing": f"Not in what the model was given: {why}."}
    m = re.match(r"^graph:(.+):([a-z_]+)$", cite)
    if m:
        s = suppliers.get(m.group(1))
        if s and cite in s.get("figures", {}):
            v = s["figures"][cite]
            out = {"id": cite, "kind": f"Graph figure — {s.get('supplier_name', m.group(1))}",
                   "text": f"{m.group(2).replace('_', ' ')}: " + (", ".join(map(str, v)) if isinstance(v, list) else str(v))}
            if subject and m.group(1) != subject:
                out["warn"] = f"Different supplier: this figure is for {m.group(1)}, but the claim is about {subject}."
            return out
        return {"id": cite, "kind": "Graph figure", "missing": "Not in what the model was given."}
    rec = next((e for e in d.get("EVIDENCE") or [] if e.get("evidence_id") == cite), None)
    if not rec:
        return {"id": cite, "kind": "Evidence record", "missing": "Not in what the model was given."}
    link, how = None, ""
    if subject in suppliers:
        links = suppliers[subject].get("evidence_links")
        if isinstance(links, list):
            link = next((l for l in links if l.get("evidence_id") == cite), None)
            how = "linked to this supplier"
    if not link:
        link = next((l for l in d.get("SHARED EVIDENCE") or [] if l.get("evidence_id") == cite), None)
        how = "shared by every supplier"
    if not link:
        countries = sorted(d.get("COUNTRY EVIDENCE") or [], key=lambda c: c.get("country") != subject)  # the claim's country first
        for ctry in countries:
            link = next((l for l in ctry.get("evidence_links") or [] if l.get("evidence_id") == cite), None)
            if link:
                how = f"country-level lookup for {ctry.get('country')}"
                break
    body = {k: v for k, v in rec.items() if k != "evidence_id"}
    out = {"id": cite, "kind": f"Evidence record — {rec.get('risk_type', '')}", "text": fmt(body)}
    if link:
        out["link"] = f"How it is linked ({how}): " + ", ".join(
            f"{k.replace('_', ' ')} {', '.join(v) if isinstance(v, list) else v}" for k, v in link.items() if k not in ("evidence_id", "risk_type"))
    elif subject:
        out["link"] = "Not linked to this supplier in what the model was given."
    return out


def item_block(answer: str, item: int) -> str:
    blocks = re.split(r"^### ", answer, flags=re.M)
    block = next((b for b in blocks if b.startswith(f"Item {item}:")), None)
    if block is None:
        block = next((b for b in blocks if b.startswith("Answer to the question")), "")
    return block


def item_candidates(answer: str, item: int) -> list[str]:
    parts = re.split(r"^(?=\*\*Candidate \d+:)", item_block(answer, item), flags=re.M)[1:]
    return [re.sub(r"^- Set aside.*$", "", p, flags=re.M).strip() for p in parts]


def item_context(answer: str, item: int) -> dict:
    """The item's title and the model's recommendation (Status/Answer lines before the candidates)."""
    block = item_block(answer, item)
    head = re.split(r"^\*\*Candidate \d+:", block, flags=re.M)[0]
    title, _, rest = head.partition("\n")
    return {"title": title.strip(), "rec": rest.strip()}


def unit(step: int, index: int) -> dict:
    rnd, sheet, *_ = STEPS[step]
    row = read_sheet(sheet_path(step))[1][index]
    o = parse_output(rnd, row["run_id"])
    if sheet == "claims":
        cites = [c.strip() for c in row["citations"].split(";") if c.strip()]
        return {"as_of": o["as_of"], "sources": [resolve(c, row["subject"], o["data"]) for c in cites]}
    if sheet == "factor":
        cands = item_candidates(o["answer"], int(row["item"]))
        r = int(row["rank"])
        near = [{"rank": k, "md": cands[k - 1], "me": k == r} for k in (r - 1, r, r + 1) if 1 <= k <= len(cands)]
        return {"as_of": o["as_of"], "question": o["question"], "context": item_context(o["answer"], int(row["item"])),
                "candidates": near, "count": len(cands)}
    return {"as_of": o["as_of"], "answer": o["answer"], "given": o["given"]}


def state() -> dict:
    return {"steps": [{"title": t, "rows": read_sheet(sheet_path(i))[1]} for i, (_, _, t, _) in enumerate(STEPS)]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        try:
            if u.path == "/":
                return self.send(200, PAGE.encode(), "text/html; charset=utf-8")
            if u.path == "/api/state":
                return self.send(200, json.dumps(state()).encode())
            if u.path == "/api/unit":
                q = parse_qs(u.query)
                return self.send(200, json.dumps(unit(int(q["step"][0]), int(q["index"][0]))).encode())
        except Exception as e:  # noqa: BLE001
            return self.send(500, json.dumps({"error": repr(e)}).encode())
        self.send(404, b"{}")

    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            step = int(body["step"])
            allowed = STEPS[step][3]
            path = sheet_path(step)
            with LOCK:
                cols, rows = read_sheet(path)
                row = rows[int(body["index"])]
                for k, v in body["fields"].items():
                    if k in allowed:
                        row[k] = str(v)
                write_sheet(path, cols, rows)
            self.send(200, b'{"ok":true}')
        except Exception as e:  # noqa: BLE001
            self.send(400, json.dumps({"ok": False, "error": str(e)}).encode())


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Labelling</title>
<style>
:root{--bg:#1b1d22;--panel:#24272e;--text:#dcdee3;--muted:#8e939c;--line:#373b45;--accent:#7aa2f7;
--sup:#4caf7d;--par:#cf9b3a;--uns:#d0645a;--ref:#9b7fd4;--fs:19px}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:var(--fs)/1.65 system-ui,sans-serif}
.wrap{max-width:980px;margin:0 auto;padding:18px 22px 120px}
.top{display:flex;align-items:center;gap:14px;color:var(--muted);font-size:.85em}
.bar{flex:1;height:8px;background:var(--panel);border-radius:4px;overflow:hidden}.bar i{display:block;height:100%;background:var(--sup)}
.sz{background:none;border:1px solid var(--line);color:var(--muted);border-radius:6px;font:inherit;padding:0 8px;cursor:pointer}
h1{font-size:1.25em;margin:18px 0 4px}
.q{color:var(--muted);margin-bottom:14px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px 20px;margin:12px 0}
.claim{font-size:1.15em}
.small{font-size:.8em;color:var(--muted)}
.src{border-left:4px solid var(--accent);padding:6px 0 6px 14px;margin:12px 0}
.src pre{white-space:pre-wrap;font:.82em/1.55 ui-monospace,monospace;margin:6px 0 0}
.src .link{font-size:.85em;margin-top:6px}
.miss{border-left-color:var(--uns)}.miss b{color:var(--uns)}
.hint{border:1px dashed var(--par);border-radius:8px;padding:8px 12px;font-size:.9em;margin:10px 0}
.me{border:2px solid var(--accent)}
.ask{font-weight:600;margin:14px 0 6px}
.opts{display:flex;flex-wrap:wrap;gap:10px}
.opt{font:inherit;padding:10px 20px;border-radius:10px;border:2px solid var(--line);background:transparent;color:var(--text);cursor:pointer}
.opt.on{color:#fff}
.opt.on[data-v=supported],.opt.on[data-v=yes]{background:var(--sup);border-color:var(--sup)}
.opt.on[data-v=partial]{background:var(--par);border-color:var(--par)}
.opt.on[data-v=unsupported],.opt.on[data-v=no]{background:var(--uns);border-color:var(--uns)}
.opt.on[data-v=refusal]{background:var(--ref);border-color:var(--ref)}
.opt.n.on{background:var(--accent);border-color:var(--accent)}
.anch{font-size:.78em;color:var(--muted);margin-top:4px}
details{margin-top:14px}summary{cursor:pointer;color:var(--muted)}
textarea{width:100%;font:inherit;font-size:.9em;background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:8px;min-height:56px}
.foot{position:fixed;left:0;right:0;bottom:0;background:var(--bg);border-top:1px solid var(--line)}
.foot .wrap{padding:12px 22px;display:flex;gap:12px;align-items:center}
.nav{font:inherit;padding:10px 26px;border-radius:10px;border:1px solid var(--line);background:var(--panel);color:var(--text);cursor:pointer}
.nav.go{background:var(--accent);border-color:var(--accent);color:#111;font-weight:600}
#sv{color:var(--muted);font-size:.85em;margin-left:auto}
.ans h2{font-size:1.1em;margin-top:1.2em}.ans h3{font-size:1em;margin-top:1.2em}
.ans pre{white-space:pre-wrap;font:.75em/1.5 ui-monospace,monospace}
.ans ul{padding-left:1.2em}
</style></head><body>
<div class="wrap">
 <div class="top"><span id="where"></span><div class="bar"><i id="bar"></i></div><span id="count"></span>
  <button class="sz" id="am">A−</button><button class="sz" id="ap">A+</button></div>
 <div id="main"></div>
</div>
<div class="foot"><div class="wrap"><button class="nav" id="prev">◀ Back</button><button class="nav go" id="next">Next ▶</button><span id="sv"></span></div></div>
<script>
const CRIT=[["completeness","Does it cover every item and use the candidates, risks and figures it was given?","Leaves out items or ignores what it was given","Covers every item, skips some","Covers every item, uses what it was given"],
["accuracy","Is it consistent with the evidence it was given?","Several statements conflict","One or two errors or overstatements","Consistent throughout"],
["relevance","Does everything address what was asked?","Mostly about other things","Some off-topic or padding","Everything on the question"],
["actionability","Could a buyer act on it?","No clear recommendation (a refusal = 1)","A recommendation, vague which or why","Clear ranked choice per item, the reason, what to watch"],
["clarity","Is it easy to follow?","Hard to follow","Understandable but cluttered","Easy to scan, answer obvious"],
["insightfulness","Does it make useful, supported connections?","Only restates figures","Some useful connection","Non-obvious, supported points"]];
let S,step=0,idx=0;
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const kind=()=>["claims","factor","rubric","rubric"][step];
const row=()=>S.steps[step].rows[idx];
function done(r,k){if(k==="claims")return!!r.label;if(k==="factor")return!!(r.factor_consistent&&r.reason_cited);return CRIT.every(c=>r[c[0]])}
function counts(){let d=0,t=0;S.steps.forEach((s,i)=>s.rows.forEach(r=>{t++;if(done(r,["claims","factor","rubric","rubric"][i]))d++}));return[d,t]}
function md(src){const out=[];const L=src.split("\n");let i=0,list=false;
 const inl=s=>esc(s).replace(/`([^`]+)`/g,"<code>$1</code>").replace(/\*\*([^*]+)\*\*/g,"<b>$1</b>");
 while(i<L.length){const l=L[i];const fm=l.match(/^(`{3,})/);
  if(fm){if(list){out.push("</ul>");list=false}const buf=[];i++;while(i<L.length&&!L[i].startsWith(fm[1])){buf.push(L[i]);i++}out.push("<pre>"+esc(buf.join("\n"))+"</pre>");i++;continue}
  const hm=l.match(/^(#{1,4}) (.*)/);if(hm){if(list){out.push("</ul>");list=false}const n=Math.max(2,hm[1].length);out.push(`<h${n}>${inl(hm[2])}</h${n}>`);i++;continue}
  if(/^\s*- /.test(l)){if(!list){out.push("<ul>");list=true}out.push("<li>"+inl(l.replace(/^\s*- /,""))+"</li>");i++;continue}
  if(list){out.push("</ul>");list=false}if(l.trim())out.push("<p>"+inl(l)+"</p>");i++}
 if(list)out.push("</ul>");return out.join("\n")}
function opts(f,vals,cur,cls=""){return `<div class="opts">`+vals.map(v=>`<button class="opt ${cls} ${String(cur)===String(v)?"on":""}" data-f="${f}" data-v="${v}">${v}</button>`).join("")+`</div>`}
async function load(){S=await (await fetch("/api/state")).json();
 const st=JSON.parse(localStorage.getItem("lab2")||"{}");if(st.fs)document.body.style.setProperty("--fs",st.fs+"px");
 // start at the first thing not yet answered
 outer:for(let i=0;i<S.steps.length;i++)for(let j=0;j<S.steps[i].rows.length;j++)if(!done(S.steps[i].rows[j],["claims","factor","rubric","rubric"][i])){step=i;idx=j;break outer}
 show()}
async function show(){const r=row(),k=kind(),s=S.steps[step];const [d,t]=counts();
 $("where").textContent=`Part ${step+1} of 4: ${s.title} · ${idx+1} of ${s.rows.length}`;
 $("count").textContent=`${d} / ${t} answered`;$("bar").style.width=(100*d/t)+"%";$("sv").textContent="";
 $("main").innerHTML="<p class=small>Loading…</p>";
 const u=await (await fetch(`/api/unit?step=${step}&index=${idx}`)).json();
 if(u.error){$("main").innerHTML=`<div class="hint">Could not read this run's output: ${esc(u.error)}</div>`;return}
 let h="";
 if(k==="claims"){
  const refusal=/^I don't have enough data to support that\.?$/.test(r.claim_text.trim());
  h+=`<h1>Does the cited evidence support this claim?</h1><div class="q">Judge only against what is shown below (what the model was given). Data date: <b>${esc(u.as_of)}</b>.</div>
  <div class="card"><div class="small">${esc(r.run_id)} · ${esc(r.where)}${r.subject?" · "+esc(r.subject):""}</div><div class="claim">${esc(r.claim_text)}</div></div>`;
  if(refusal)h+=`<div class="hint">This is the "I don't have enough data" sentence, so the rule is: choose <b>refusal</b>.</div>`;
  else if(!u.sources.length)h+=`<div class="hint">This claim has no citation, so the rule is: <b>unsupported</b>.</div>`;
  else if(u.sources.some(c=>c.missing||c.warn||(c.link||"").startsWith("Not linked")))h+=`<div class="hint">Some citations below are missing or about the wrong supplier. Rule: judge only the ones that are given and in scope; if none is, <b>unsupported</b>.</div>`;
  if(u.sources.length){h+=`<div class="card"><b>What it cites</b>`;
   for(const c of u.sources)h+=c.missing?`<div class="src miss"><b>✕ ${esc(c.id)}</b><div>${esc(c.missing)}</div></div>`
    :`<div class="src"><div><b>${esc(c.kind)}</b> <span class="small">${esc(c.id)}</span></div><pre>${esc(c.text)}</pre>${c.link?`<div class="link">${esc(c.link)}</div>`:""}${c.warn?`<div class="link" style="color:var(--uns)">⚠ ${esc(c.warn)}</div>`:""}</div>`;
   h+=`</div>`}
  h+=`<div class="ask">Your answer</div>${opts("label",["supported","partial","unsupported","refusal"],r.label)}
  <div class="anch">supported: all of it is in the sources · partial: some of it is not (extra detail, wrong number or date, too strong) · unsupported: not supported, contradicted, or no citation</div>`;
 }else if(k==="factor"){
  h+=`<h1>Does the stated reason explain this candidate's rank?</h1><div class="q">The highlighted candidate is the one to judge (rank ${esc(r.rank)} of ${u.count} in item ${esc(r.item)}); its neighbours are shown for comparison. Don't judge whether you would rank them the same way.</div>
  <div class="card"><div class="small">${esc(r.run_id)} · data date <b>${esc(u.as_of)}</b> · ${esc(u.context.title)}</div>
  <div class="claim">${esc(u.question)}</div><div class="ans">${md(u.context.rec)}</div></div>`;
  for(const c of u.candidates)h+=`<div class="card ans ${c.me?"me":""}">${c.me?"<div class=small>▶ THIS ONE</div>":""}${md(c.md)}</div>`;
  h+=`<div class="ask">1. Does the stated factor (${esc(r.deciding_factor)}) actually explain its place compared with the candidates around it?</div>${opts("factor_consistent",["yes","no"],r.factor_consistent)}
  <div class="anch">Also "no" if a higher-priority factor (match, then risk, then track record) clearly separates them but a lower one is named.</div>
  <div class="ask">2. Does the reason rest only on figures that appear in its cited claims?</div>${opts("reason_cited",["yes","partial","no"],r.reason_cited)}`;
 }else{
  h+=`<h1>How useful is this answer for a buyer?</h1><div class="q">Imagine you are a Dyson procurement analyst on ${esc(u.as_of)}. Read the answer once, then score each from 1 to 5 (2 and 4 are in between).</div>
  <div class="card ans">${md(u.answer)}</div><details><summary>Show what the model was given (long; for completeness and accuracy)</summary><div class="card ans">${md(u.given)}</div></details>`;
  for(const c of CRIT)h+=`<div class="ask">${c[0][0].toUpperCase()+c[0].slice(1)}: ${c[1]}</div>${opts(c[0],[1,2,3,4,5],r[c[0]],"n")}<div class="anch">1 = ${c[2]} · 3 = ${c[3]} · 5 = ${c[4]}</div>`;
 }
 h+=`<details ${r.notes?"open":""}><summary>Add a note (only if something is unclear)</summary><textarea id="notes">${esc(r.notes)}</textarea></details>`;
 $("main").innerHTML=h;window.scrollTo(0,0);
 document.querySelectorAll(".opt").forEach(b=>b.onclick=()=>{const f=b.dataset.f,v=b.dataset.v;const nv=String(row()[f])===v?"":v;save(f,nv);
  b.parentNode.querySelectorAll(".opt").forEach(o=>o.classList.toggle("on",o.dataset.v===nv))});
 let tm;$("notes").oninput=e=>{clearTimeout(tm);tm=setTimeout(()=>save("notes",e.target.value),500)}}
async function save(f,v){row()[f]=v;$("sv").textContent="saving…";
 const res=await (await fetch("/api/save",{method:"POST",body:JSON.stringify({step,index:idx,fields:{[f]:v}})})).json();
 $("sv").textContent=res.ok?"saved ✓":"SAVE FAILED: "+res.error;const [d,t]=counts();$("count").textContent=`${d} / ${t} answered`;$("bar").style.width=(100*d/t)+"%"}
function move(dir){let i=idx+dir,s=step;if(i>=S.steps[s].rows.length){if(s===S.steps.length-1)return;s++;i=0}if(i<0){if(s===0)return;s--;i=S.steps[s].rows.length-1}step=s;idx=i;show()}
$("next").onclick=()=>move(1);$("prev").onclick=()=>move(-1);
const fs=d=>{const v=parseInt(getComputedStyle(document.body).getPropertyValue("--fs"))+d;document.body.style.setProperty("--fs",v+"px");localStorage.setItem("lab2",JSON.stringify({fs:v}))};
$("am").onclick=()=>fs(-1);$("ap").onclick=()=>fs(1);
load();
</script></body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    print(f"Labelling page: http://127.0.0.1:{a.port}  (Ctrl+C to stop)")
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
