"""2장 이유·반대 추출의 사람 검수. 50건을 골라 로컬 검수 화면을 만들고, 내보낸 라벨을 eval/로 가져와 채점한다.

- 대상: v2 haiku 추출(runs/extract/v2-claude-haiku-5.5)의 이유·반대. 검수 화면은 원문을 담고 있어 runs/review/에만 둔다.
- 고르기: test 나눔에서 사람 댓글 수로 층을 나눠(0개 20, 1~3개 15, 4개 이상 15) seed 고정으로 뽑는다.
  토론 글이 12,000자를 넘는 PR은 검수 시간이 길어 뺀다(뺀 수를 기록한다).
- 라벨(eval/rationale_labels.json, 저장소에 둠): PR 번호, 항목 순번, 판정, 고친 분류, 놓친 분류. 자유 서술은 두지 않는다.
기준은 docs/labeling.md.
"""

from __future__ import annotations

import hashlib
import html
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from . import prepare
from .extract import ObjectionOutcome, RationaleKind

RUN = Path("runs/extract/v2-claude-haiku-5.5")
OUT = Path("runs/review")
LABELS = Path("eval/rationale_labels.json")
STRATA = (("0", 0, 0, 20), ("1-3", 1, 3, 15), ("4+", 4, 10**6, 15))
MAX_CHARS = 12000
KINDS = [k.value for k in RationaleKind]
OUTCOMES = [o.value for o in ObjectionOutcome]


def _data():
    prs = {p["pr"]: p for p in prepare.read("prs.jsonl")}
    cm: dict[int, list[dict]] = defaultdict(list)
    for c in prepare.read("comments.jsonl"):
        cm[c["pr"]].append(c)
    return prs, cm


def select(seed: int = 20261127) -> dict:
    prs, cm = _data()
    test = json.loads(Path("eval/split.json").read_text())["test"]
    rng = random.Random(seed)
    picked, skipped_long = [], 0
    for name, lo, hi, n in STRATA:
        pool = []
        for p in test:
            rec = json.loads((RUN / f"{p}.json").read_text())
            ex = rec.get("extraction")
            human = [c for c in cm[p] if not c["is_bot"]]
            if not ex or not (lo <= len(human) <= hi):
                continue
            if len(prepare.discussion(prs[p], cm[p], limit=10**9)) > MAX_CHARS:
                skipped_long += 1
                continue
            pool.append(p)
        picked += [{"pr": p, "stratum": name} for p in sorted(rng.sample(sorted(pool), n))]
    return {"seed": seed, "run": RUN.name, "strata": {s[0]: s[3] for s in STRATA}, "skipped_long": skipped_long,
            "items": picked}


def _digest(rec: dict) -> str:
    ex = rec.get("extraction") or {}
    s = json.dumps([ex.get("rationales", []), ex.get("objections", [])], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(s.encode()).hexdigest()[:10]


def build_page() -> Path:
    sel = select()
    prs, cm = _data()
    items = []
    for it in sel["items"]:
        p = it["pr"]
        rec = json.loads((RUN / f"{p}.json").read_text())
        ex = rec["extraction"]
        items.append({"pr": p, "stratum": it["stratum"], "digest": _digest(rec),
                      "title": prs[p]["title"], "text": prepare.discussion(prs[p], cm[p], limit=10**9),
                      "rationales": ex["rationales"], "objections": ex["objections"]})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "selection.json").write_text(json.dumps(sel, indent=1))
    page = OUT / "review.html"
    page.write_text(_PAGE.replace("__DATA__", json.dumps(
        {"run": RUN.name, "kinds": KINDS, "outcomes": OUTCOMES, "items": items}, ensure_ascii=False)
        .replace("</", "<\\/")))
    return page


def import_labels(path: Path) -> dict:
    """검수 화면에서 내보낸 JSON을 eval/rationale_labels.json으로 옮긴다. 추출이 바뀌었으면(digest 다름) 멈춘다."""
    data = json.loads(path.read_text())
    out = {"run": data["run"], "labels": []}
    for lab in data["labels"]:
        rec = json.loads((RUN / f"{lab['pr']}.json").read_text())
        if _digest(rec) != lab["digest"]:
            raise SystemExit(f"PR {lab['pr']}: 검수한 뒤 추출 결과가 바뀌었다")
        out["labels"].append({k: lab[k] for k in ("pr", "digest", "rationales", "objections",
                                                   "missed_kinds", "missed_objections", "done")})
    LABELS.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return {"labels": len(out["labels"]), "done": sum(x["done"] for x in out["labels"])}


def score() -> dict:
    """이유: 근거 있음 비율(정밀도), 분류 정확도, PR 단위 분류 집합 F1(정답 = 맞게 뽑힌 분류 ∪ 놓친 분류).
    반대: 근거 있음 비율, 결과(accepted/rejected/unclear) 정확도."""
    labs = [x for x in json.loads(LABELS.read_text())["labels"] if x["done"]]
    r_n = r_sup = r_kind = 0
    o_n = o_sup = o_out = 0
    f1s, conf = [], Counter()
    for lab in labs:
        rec = json.loads((RUN / f"{lab['pr']}.json").read_text())
        ex = rec["extraction"]
        pred = set()
        gold = set(lab["missed_kinds"])
        for item, j in zip(ex["rationales"], lab["rationales"]):
            r_n += 1
            pred.add(item["kind"])
            if j["verdict"] == "unsupported":
                continue
            r_sup += 1
            true_kind = j.get("kind") or item["kind"]
            r_kind += true_kind == item["kind"]
            conf[(item["kind"], true_kind)] += 1
            gold.add(true_kind)
        for item, j in zip(ex["objections"], lab["objections"]):
            o_n += 1
            if j["verdict"] == "unsupported":
                continue
            o_sup += 1
            o_out += (j.get("outcome") or item["outcome"]) == item["outcome"]
        tp = len(pred & gold)
        p = tp / len(pred) if pred else (1.0 if not gold else 0.0)
        rc = tp / len(gold) if gold else 1.0
        f1s.append(2 * p * rc / (p + rc) if p + rc else 0.0)
    rd = lambda a, b: round(a / b, 3) if b else None
    return {
        "prs": len(labs),
        "rationales": {"n": r_n, "supported": rd(r_sup, r_n), "kind_acc_on_supported": rd(r_kind, r_sup),
                       "pr_kind_set_f1": rd(sum(f1s), len(f1s))},
        "objections": {"n": o_n, "supported": rd(o_sup, o_n), "outcome_acc_on_supported": rd(o_out, o_sup),
                       "missed": sum(x["missed_objections"] for x in labs)},
        "kind_confusion": {f"{a}->{b}": n for (a, b), n in conf.most_common() if a != b},
    }


_PAGE = r"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>이유 검수</title>
<style>
:root{--bg:#fafaf8;--fg:#1d1d1b;--mut:#6b6b66;--line:#deddd6;--card:#fff;--acc:#2f5d8a;--ok:#2e7d4f;--bad:#b3412f}
@media (prefers-color-scheme:dark){:root{--bg:#171716;--fg:#ecebe6;--mut:#9c9b94;--line:#33332f;--card:#20201e;--acc:#7fb0e0;--ok:#6cc290;--bad:#e58a78}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 -apple-system,"Apple SD Gothic Neo",sans-serif}
header{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;gap:10px;align-items:center;flex-wrap:wrap;z-index:2}
main{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:16px;max-width:1400px;margin:auto}
@media (max-width:900px){main{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px}
pre{white-space:pre-wrap;word-break:break-word;font:13px/1.5 ui-monospace,Menlo,monospace;margin:0;max-height:75vh;overflow:auto}
.item{border-top:1px solid var(--line);padding:10px 0}.item:first-child{border-top:0}
.k{display:inline-block;font-size:12px;padding:1px 7px;border-radius:10px;border:1px solid var(--line);color:var(--mut)}
button,select{font:inherit;padding:4px 10px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--fg);cursor:pointer}
button.on{border-color:var(--acc);color:var(--acc);font-weight:600}.v-sup.on{color:var(--ok);border-color:var(--ok)}.v-uns.on{color:var(--bad);border-color:var(--bad)}
.row{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;align-items:center}.mut{color:var(--mut);font-size:13px}
textarea{width:100%;height:120px;font:12px ui-monospace,monospace}
h2{font-size:16px;margin:0 0 6px}h3{font-size:14px;margin:12px 0 4px;color:var(--mut)}
</style></head><body>
<header><button id="prev">← 이전</button><span id="pos"></span><button id="next">다음 →</button>
<label class="mut"><input type="checkbox" id="done"> 이 PR 검수 끝</label><span class="mut" id="prog"></span>
<button id="export" style="margin-left:auto">JSON 내보내기</button></header>
<main><section class="card"><h2 id="title"></h2><div class="mut" id="meta"></div><pre id="text"></pre></section>
<section class="card" id="panel"></section></main>
<div style="padding:0 16px 16px;max-width:1400px;margin:auto"><textarea id="out" placeholder="내보내기를 누르면 여기에 JSON이 나와요. 파일도 함께 내려받아져요." hidden></textarea></div>
<script>
const D=__DATA__, KEY="bg-review-"+D.run;
let st={};try{st=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
let i=0;
const lab=it=>st[it.pr]||(st[it.pr]={pr:it.pr,digest:it.digest,rationales:it.rationales.map(()=>({verdict:null,kind:null})),
  objections:it.objections.map(()=>({verdict:null,outcome:null})),missed_kinds:[],missed_objections:0,done:false});
const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(st))}catch(e){}};
const el=(t,a={},...c)=>{const e=document.createElement(t);for(const[k,v]of Object.entries(a)){if(k.startsWith("on"))e[k]=v;else e.setAttribute(k,v)}c.flat().forEach(x=>e.append(x));return e};
function btn(label,on,f,cls=""){const b=el("button",{class:cls+(on?" on":""),onclick:()=>{f();save();draw()}},label);return b}
function draw(){
  const it=D.items[i],L=lab(it);
  pos.textContent=`${i+1} / ${D.items.length}  PR #${it.pr}`;
  prog.textContent=`끝낸 것 ${D.items.filter(x=>st[x.pr]&&st[x.pr].done).length}개`;
  title.textContent=it.title;meta.textContent=`층: 댓글 ${it.stratum}개`;text.textContent=it.text;done.checked=L.done;
  panel.replaceChildren();
  panel.append(el("h2",{},"추출된 이유"));
  if(!it.rationales.length)panel.append(el("div",{class:"mut"},"없음"));
  it.rationales.forEach((r,k)=>{const j=L.rationales[k];
    panel.append(el("div",{class:"item"},el("span",{class:"k"},r.kind)," ",r.summary,
      el("div",{class:"mut"},"가리키는 것: "+(r.about.join(", ")||"-")),
      el("div",{class:"row"},btn("근거 있음",j.verdict==="supported",()=>{j.verdict="supported"},"v-sup"),
        btn("글에 근거 없음",j.verdict==="unsupported",()=>{j.verdict="unsupported";j.kind=null},"v-uns"),
        el("span",{class:"mut"},"분류 고치기"),(()=>{const s=el("select",{onchange:e=>{j.kind=e.target.value||null;if(j.kind)j.verdict="supported";save();draw()}},
          el("option",{value:""},"(그대로)"),...D.kinds.map(x=>{const o=el("option",{value:x},x);if(j.kind===x)o.selected=true;return o}));return s})())))});
  panel.append(el("h3",{},"놓친 이유 분류(글에는 있는데 위에 없는 것)"));
  panel.append(el("div",{class:"row"},...D.kinds.map(x=>btn(x,L.missed_kinds.includes(x),()=>{L.missed_kinds=L.missed_kinds.includes(x)?L.missed_kinds.filter(y=>y!==x):[...L.missed_kinds,x]}))));
  panel.append(el("h2",{style:"margin-top:16px"},"추출된 반대·요청"));
  if(!it.objections.length)panel.append(el("div",{class:"mut"},"없음"));
  it.objections.forEach((o,k)=>{const j=L.objections[k];
    panel.append(el("div",{class:"item"},el("span",{class:"k"},o.outcome)," ",o.summary,
      el("div",{class:"row"},btn("근거 있음",j.verdict==="supported",()=>{j.verdict="supported"},"v-sup"),
        btn("글에 근거 없음",j.verdict==="unsupported",()=>{j.verdict="unsupported";j.outcome=null},"v-uns"),
        el("span",{class:"mut"},"결과 고치기"),...D.outcomes.map(x=>btn(x,j.outcome===x,()=>{j.outcome=j.outcome===x?null:x;j.verdict="supported"})))))});
  panel.append(el("h3",{},"놓친 반대·요청 수"));
  panel.append(el("div",{class:"row"},...[0,1,2,3].map(n=>btn(n===3?"3+":String(n),L.missed_objections===n,()=>{L.missed_objections=n}))));
}
prev.onclick=()=>{i=Math.max(0,i-1);draw();scrollTo(0,0)};next.onclick=()=>{i=Math.min(D.items.length-1,i+1);draw();scrollTo(0,0)};
done.onchange=e=>{const L=lab(D.items[i]);const open=[...L.rationales,...L.objections].some(x=>!x.verdict);
  if(e.target.checked&&open&&!confirm("판정 안 한 항목이 있어요. 그래도 끝낼까요?")){e.target.checked=false;return}L.done=e.target.checked;save();draw()};
document.getElementById("export").onclick=()=>{const data={run:D.run,labels:D.items.map(lab)},s=JSON.stringify(data,null,1);
  out.hidden=false;out.value=s;try{const a=el("a",{href:URL.createObjectURL(new Blob([s],{type:"application/json"})),download:"rationale_labels_export.json"});a.click()}catch(e){}};
draw();
</script></body></html>"""
