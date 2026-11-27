"""2장 이유·반대 추출의 사람 검수. 50건을 골라 로컬 검수 화면을 만들고, 내보낸 라벨을 eval/로 가져와 채점한다.

- 대상: v2 haiku 추출(runs/extract/v2-claude-haiku-5.5)의 이유·반대. 검수 화면은 원문을 담고 있어 runs/review/에만 둔다.
- 고르기: test 나눔에서 사람 댓글 수로 층을 나눠(0개 20, 1~3개 15, 4개 이상 15) seed 고정으로 뽑는다.
  토론 글이 12,000자를 넘는 PR은 검수 시간이 길어 뺀다(뺀 수를 기록한다).
- 라벨(eval/rationale_labels.json, 저장소에 둠): PR 번호, 항목 순번, 판정, 고친 분류, 놓친 분류. 자유 서술은 두지 않는다.
기준은 docs/labeling.md.
"""

from __future__ import annotations

import hashlib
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


PRE_FILE = OUT / "prelabel_gpt-oss-120b@low.json"


def build_page() -> Path:
    sel = select()
    prs, cm = _data()
    pre = json.loads(PRE_FILE.read_text()) if PRE_FILE.exists() else {}
    items = []
    for it in sel["items"]:
        p = it["pr"]
        rec = json.loads((RUN / f"{p}.json").read_text())
        ex = rec["extraction"]
        items.append({"pr": p, "stratum": it["stratum"], "digest": _digest(rec),
                      "title": prs[p]["title"], "text": prepare.discussion(prs[p], cm[p], limit=10**9),
                      "rationales": ex["rationales"], "objections": ex["objections"],
                      "pre": (pre.get(str(p)) or {}).get("judgement"),
                      "ko": json.loads((OUT / "ko" / f"{p}.json").read_text()) if (OUT / "ko" / f"{p}.json").exists() else None})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "selection.json").write_text(json.dumps(sel, indent=1))
    page = OUT / "review.html"
    page.write_text(_PAGE.replace("__DATA__", json.dumps(
        {"run": RUN.name, "pre_model": "gpt-oss-120b" if pre else None, "kinds": KINDS, "outcomes": OUTCOMES, "items": items}, ensure_ascii=False)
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


def score(labs: list[dict] | None = None) -> dict:
    """이유: 근거 있음 비율(정밀도), 분류 정확도, PR 단위 분류 집합 F1(정답 = 맞게 뽑힌 분류 ∪ 놓친 분류).
    반대: 근거 있음 비율, 결과(accepted/rejected/unclear) 정확도."""
    if labs is None:
        labs = json.loads(LABELS.read_text())["labels"]
    labs = [x for x in labs if x["done"]]
    r_n = r_sup = r_kind = 0
    o_n = o_sup = o_out = 0
    f1s, conf = [], Counter()
    for lab in labs:
        rec = json.loads((RUN / f"{lab['pr']}.json").read_text())
        ex = rec["extraction"]
        pred = set()
        gold = set(lab["missed_kinds"])
        for item, j in zip(ex["rationales"], lab["rationales"], strict=False):
            r_n += 1
            pred.add(item["kind"])
            if j["verdict"] == "unsupported":
                continue
            r_sup += 1
            true_kind = j.get("kind") or item["kind"]
            r_kind += true_kind == item["kind"]
            conf[(item["kind"], true_kind)] += 1
            gold.add(true_kind)
        for item, j in zip(ex["objections"], lab["objections"], strict=False):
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
.pre{font-size:13px;margin-top:4px;color:var(--mut)}.pre.diff{color:#b26b00;font-weight:600}
@media (prefers-color-scheme:dark){.pre.diff{color:#f0b35a}}
.row{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;align-items:center}.mut{color:var(--mut);font-size:13px}
textarea{width:100%;height:120px;font:12px ui-monospace,monospace}
h2{font-size:16px;margin:0 0 6px}h3{font-size:14px;margin:12px 0 4px;color:var(--mut)}
</style></head><body>
<header><button id="prev">← 이전</button><span id="pos"></span><button id="next">다음 →</button>
<button id="lang"></button><label class="mut"><input type="checkbox" id="done"> 이 PR 검수 끝</label><span class="mut" id="prog"></span>
<button id="export" style="margin-left:auto">JSON 내보내기</button></header>
<main><section class="card"><h2 id="title"></h2><div class="mut" id="meta"></div><pre id="text"></pre></section>
<section class="card" id="panel"></section></main>
<div style="padding:0 16px 16px;max-width:1400px;margin:auto"><textarea id="out" placeholder="내보내기를 누르면 여기에 JSON이 나와요. 파일도 함께 내려받아져요." hidden></textarea></div>
<script>
const D=__DATA__, KEY="bg-review-"+D.run;
let st={};try{st=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
let i=0, ko=true;try{ko=localStorage.getItem(KEY+"-lang")!=="en"}catch(e){}
lang.onclick=()=>{ko=!ko;try{localStorage.setItem(KEY+"-lang",ko?"ko":"en")}catch(e){};draw()};
const orig=s=>el("div",{class:"mut",style:"font-size:12px"},s);
const lab=it=>st[it.pr]||(st[it.pr]={pr:it.pr,digest:it.digest,rationales:it.rationales.map(()=>({verdict:null,kind:null})),
  objections:it.objections.map(()=>({verdict:null,outcome:null})),missed_kinds:[],missed_objections:0,done:false});
const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(st))}catch(e){}};
const el=(t,a={},...c)=>{const e=document.createElement(t);for(const[k,v]of Object.entries(a)){if(k.startsWith("on"))e[k]=v;else e.setAttribute(k,v)}c.flat().forEach(x=>e.append(x));return e};
function btn(label,on,f,cls=""){const b=el("button",{class:cls+(on?" on":""),onclick:()=>{f();save();draw()}},label);return b}
function draw(){
  const it=D.items[i],L=lab(it);
  pos.textContent=`${i+1} / ${D.items.length}  PR #${it.pr}`;
  prog.textContent=`끝낸 것 ${D.items.filter(x=>st[x.pr]&&st[x.pr].done).length}개`;
  const K=ko&&it.ko;lang.textContent=ko?"원문 보기":"한국어 보기";
  title.textContent=it.title;meta.textContent=`층: 댓글 ${it.stratum}개`+(K?"  ·  번역(Haiku) 표시 중, 판정은 원문 기준":"");
  text.textContent=K?it.ko.text:it.text;done.checked=L.done;
  panel.replaceChildren();
  panel.append(el("h2",{},"추출된 이유"));
  if(!it.rationales.length)panel.append(el("div",{class:"mut"},"없음"));
  const P=it.pre, pr=k=>P&&P.rationales.find(x=>x.index===k), po=k=>P&&P.objections.find(x=>x.index===k);
  const preR=(r,k)=>{const x=pr(k);if(!x)return "";const d=!x.supported||x.kind!==r.kind;
    return el("div",{class:"pre"+(d?" diff":"")},`${D.pre_model}: `+(x.supported?(x.kind===r.kind?"같은 의견":"분류 "+x.kind):"글에 근거 없음"))};
  const preO=(o,k)=>{const x=po(k);if(!x)return "";const d=!x.supported||x.outcome!==o.outcome;
    return el("div",{class:"pre"+(d?" diff":"")},`${D.pre_model}: `+(x.supported?(x.outcome===o.outcome?"같은 의견":"결과 "+x.outcome):"글에 근거 없음"))};
  if(P){const nd=it.rationales.filter((r,k)=>{const x=pr(k);return x&&(!x.supported||x.kind!==r.kind)}).length+
    it.objections.filter((o,k)=>{const x=po(k);return x&&(!x.supported||x.outcome!==o.outcome)}).length;
    meta.textContent+=`  ·  ${D.pre_model}와 의견 다른 항목 ${nd}개`}
  it.rationales.forEach((r,k)=>{const j=L.rationales[k];
    panel.append(el("div",{class:"item"},el("span",{class:"k"},r.kind)," ",K?it.ko.rationales[k]:r.summary,K?orig(r.summary):"",
      el("div",{class:"mut"},"가리키는 것: "+(r.about.join(", ")||"-")),preR(r,k),
      el("div",{class:"row"},btn("근거 있음",j.verdict==="supported",()=>{j.verdict="supported"},"v-sup"),
        btn("글에 근거 없음",j.verdict==="unsupported",()=>{j.verdict="unsupported";j.kind=null},"v-uns"),
        el("span",{class:"mut"},"분류 고치기"),(()=>{const s=el("select",{onchange:e=>{j.kind=e.target.value||null;if(j.kind)j.verdict="supported";save();draw()}},
          el("option",{value:""},"(그대로)"),...D.kinds.map(x=>{const o=el("option",{value:x},x);if(j.kind===x)o.selected=true;return o}));return s})())))});
  panel.append(el("h3",{},"놓친 이유 분류(글에는 있는데 위에 없는 것)"));
  if(P&&P.missed_kinds.length)panel.append(el("div",{class:"pre diff"},`${D.pre_model} 제안: `+P.missed_kinds.join(", ")));
  panel.append(el("div",{class:"row"},...D.kinds.map(x=>btn(x,L.missed_kinds.includes(x),()=>{L.missed_kinds=L.missed_kinds.includes(x)?L.missed_kinds.filter(y=>y!==x):[...L.missed_kinds,x]}))));
  panel.append(el("h2",{style:"margin-top:16px"},"추출된 반대·요청"));
  if(!it.objections.length)panel.append(el("div",{class:"mut"},"없음"));
  it.objections.forEach((o,k)=>{const j=L.objections[k];
    panel.append(el("div",{class:"item"},el("span",{class:"k"},o.outcome)," ",K?it.ko.objections[k]:o.summary,K?orig(o.summary):"",preO(o,k),
      el("div",{class:"row"},btn("근거 있음",j.verdict==="supported",()=>{j.verdict="supported"},"v-sup"),
        btn("글에 근거 없음",j.verdict==="unsupported",()=>{j.verdict="unsupported";j.outcome=null},"v-uns"),
        el("span",{class:"mut"},"결과 고치기"),...D.outcomes.map(x=>btn(x,j.outcome===x,()=>{j.outcome=j.outcome===x?null:x;j.verdict="supported"})))))});
  panel.append(el("h3",{},"놓친 반대·요청 수"));
  if(P&&P.missed_objections)panel.append(el("div",{class:"pre diff"},`${D.pre_model} 제안: ${P.missed_objections}개`));
  panel.append(el("div",{class:"row"},...[0,1,2,3].map(n=>btn(n===3?"3+":String(n),L.missed_objections===n,()=>{L.missed_objections=n}))));
}
prev.onclick=()=>{i=Math.max(0,i-1);draw();scrollTo(0,0)};next.onclick=()=>{i=Math.min(D.items.length-1,i+1);draw();scrollTo(0,0)};
done.onchange=e=>{const L=lab(D.items[i]);const open=[...L.rationales,...L.objections].some(x=>!x.verdict);
  if(e.target.checked&&open&&!confirm("판정 안 한 항목이 있어요. 그래도 끝낼까요?")){e.target.checked=false;return}L.done=e.target.checked;save();draw()};
document.getElementById("export").onclick=()=>{const data={run:D.run,labels:D.items.map(lab)},s=JSON.stringify(data,null,1);
  out.hidden=false;out.value=s;try{const a=el("a",{href:URL.createObjectURL(new Blob([s],{type:"application/json"})),download:"rationale_labels_export.json"});a.click()}catch(e){}};
draw();
</script></body></html>"""


# ---- 다른 모델의 사전 판정(사람 검수를 돕고, 모델 간 일치도를 남긴다) ----

PRE_SYSTEM = """You are checking another model's extraction from a Cataclysm: Dark Days Ahead pull request discussion.
Judge ONLY from the discussion text. For each numbered rationale: is it supported by the text, and which kind fits best
(too_strong, too_weak, realism, consistency, game_feel, bug_fix, other)?
realism = compared with the real world; consistency = compared with other things in the game.
For each numbered objection (reviewer concern, alternative or requested change): is it supported, and was it
accepted / rejected / unclear according to the text?
Also list rationale kinds clearly present in the text but missing from the list, and count missed objections.
Output JSON only."""


def _pre_schema() -> dict:
    from pydantic import BaseModel

    from .extract import strict_schema

    class RJ(BaseModel):
        index: int
        supported: bool
        kind: RationaleKind

    class OJ(BaseModel):
        index: int
        supported: bool
        outcome: ObjectionOutcome

    class Judgement(BaseModel):
        rationales: list[RJ]
        objections: list[OJ]
        missed_kinds: list[RationaleKind]
        missed_objections: int

    return strict_schema(Judgement)


def prelabel(model: str = "openrouter:openai/gpt-oss-120b@low", budget_usd: float = 0.05, system: str | None = None,
             tag: str = "") -> dict:
    from . import llm

    sel = json.loads((OUT / "selection.json").read_text())
    prs, cm = _data()
    out_path = OUT / f"prelabel_{model.split('/')[-1]}{tag}.json"
    system = system or PRE_SYSTEM
    done = json.loads(out_path.read_text()) if out_path.exists() else {}
    schema, spent, errors = _pre_schema(), sum(v.get("cost", 0) for v in done.values()), 0
    for it in sel["items"]:
        p = str(it["pr"])
        if p in done and "judgement" in done[p]:
            continue
        if spent >= budget_usd:
            print(f"비용 상한 ${budget_usd} 도달, 멈춤")
            break
        rec = json.loads((RUN / f"{p}.json").read_text())
        ex = rec["extraction"]
        listing = "\n".join(["## Rationales"] + [f"{k}. [{r['kind']}] {r['summary']}" for k, r in enumerate(ex["rationales"])]
                            + ["## Objections"] + [f"{k}. [{o['outcome']}] {o['summary']}" for k, o in enumerate(ex["objections"])])
        user = prepare.discussion(prs[int(p)], cm[int(p)], limit=10**9) + "\n\n# Extraction to check\n" + listing
        row: dict = {"digest": _digest(rec)}
        try:
            for _ in range(3):
                rep = llm.chat(model, system, user, schema=schema, max_tokens=3000)
                spent += rep.cost
                row["cost"] = row.get("cost", 0) + rep.cost
                if rep.text.strip():
                    break
            row["judgement"] = llm.parse_json(rep.text)
        except Exception as e:
            row["error"] = f"{type(e).__name__}: {e}"[:300]
            errors += 1
        done[p] = row
        out_path.write_text(json.dumps(done, ensure_ascii=False, indent=1))
    return {"model": model, "prs": len(done), "errors": errors, "cost_usd": round(spent, 4), "file": str(out_path)}


def agreement() -> dict:
    """haiku 추출과 gpt-oss 사전 판정의 일치(사람 정답이 아니다. 사람 검수 뒤 둘 다 사람과 맞춰 본다)."""
    pre = json.loads(PRE_FILE.read_text())
    n = uns = same = on = ouns = osame = 0
    conf = Counter()
    for p, v in pre.items():
        if "judgement" not in v:
            continue
        ex = json.loads((RUN / f"{p}.json").read_text())["extraction"]
        jr = {x["index"]: x for x in v["judgement"]["rationales"]}
        jo = {x["index"]: x for x in v["judgement"]["objections"]}
        for k, r in enumerate(ex["rationales"]):
            n += 1
            x = jr.get(k)
            if not x or not x["supported"]:
                uns += 1
                continue
            same += x["kind"] == r["kind"]
            if x["kind"] != r["kind"]:
                conf[f"{r['kind']}->{x['kind']}"] += 1
        for k, o in enumerate(ex["objections"]):
            on += 1
            x = jo.get(k)
            if not x or not x["supported"]:
                ouns += 1
                continue
            osame += x["outcome"] == o["outcome"]
    cost = sum(v.get("cost", 0) for v in pre.values())
    return {"judge": "gpt-oss-120b@low", "extractor": RUN.name, "prs": len(pre), "cost_usd": round(cost, 4),
            "rationales": {"n": n, "judged_unsupported": uns, "kind_agree": same, "kind_agree_rate": round(same / (n - uns), 3)},
            "objections": {"n": on, "judged_unsupported": ouns, "outcome_agree": osame,
                           "outcome_agree_rate": round(osame / (on - ouns), 3)},
            "kind_disagreements": dict(conf.most_common())}


# ---- 검수용 한국어 번역(읽기 돕는 용도. 판정은 원문 기준) ----

TR_SYSTEM = """Translate a game pull-request discussion and a list of short summaries into natural Korean.
Keep item names, ids, numbers, units, code, flags and markdown symbols exactly as written (do not translate item
names; you may add a short Korean gloss in parentheses the first time, e.g. "ripped jeans(찢어진 청바지)").
Return JSON: text = the full discussion in Korean, rationales/objections = the summaries in Korean, same order and count."""
KO_DIR = OUT / "ko"


def translate(model: str = "openrouter:anthropic/claude-haiku-5.5", budget_usd: float = 0.08, workers: int = 6) -> dict:
    from concurrent.futures import ThreadPoolExecutor

    from pydantic import BaseModel

    from . import llm
    from .extract import strict_schema

    class Tr(BaseModel):
        text: str
        rationales: list[str]
        objections: list[str]

    schema = strict_schema(Tr)
    sel = json.loads((OUT / "selection.json").read_text())
    prs, cm = _data()
    KO_DIR.mkdir(parents=True, exist_ok=True)
    spent = sum(json.loads(f.read_text()).get("cost", 0) for f in KO_DIR.glob("*.json"))

    def one(p: int) -> dict:
        nonlocal spent
        f = KO_DIR / f"{p}.json"
        if f.exists():
            return json.loads(f.read_text())
        if spent >= budget_usd:
            return {"pr": p, "error": "비용 상한"}
        ex = json.loads((RUN / f"{p}.json").read_text())["extraction"]
        user = json.dumps({"discussion": prepare.discussion(prs[p], cm[p], limit=10**9),
                           "rationales": [r["summary"] for r in ex["rationales"]],
                           "objections": [o["summary"] for o in ex["objections"]]}, ensure_ascii=False)
        row: dict = {"pr": p, "cost": 0.0}
        try:
            for _ in range(2):
                rep = llm.chat(model, TR_SYSTEM, user, schema=schema, max_tokens=12000)
                row["cost"] += rep.cost
                spent += rep.cost
                try:
                    t = Tr.model_validate(llm.parse_json(rep.text))
                except Exception:
                    continue
                if len(t.rationales) == len(ex["rationales"]) and len(t.objections) == len(ex["objections"]):
                    row.update(t.model_dump())
                    break
            else:
                row["error"] = "번역 형식 불일치"
        except Exception as e:
            row["error"] = f"{type(e).__name__}: {e}"[:300]
        if "error" not in row:
            f.write_text(json.dumps(row, ensure_ascii=False))
        return row

    with ThreadPoolExecutor(workers) as ex_:
        rows = list(ex_.map(one, [it["pr"] for it in sel["items"]]))
    return {"done": sum("error" not in r for r in rows), "errors": [(r["pr"], r["error"]) for r in rows if "error" in r],
            "cost_usd": round(sum(r.get("cost", 0) for r in rows), 4)}


# ---- 판정 모델(Sonnet)과 사람 20문항 확인 ----
# 196개 항목을 사람이 다 보는 대신, Sonnet이 전부 판정하고 사람은 20개로 판정자를 확인한다.
# 20개 = 무작위 10(판정자 정확도의 치우치지 않은 어림) + Sonnet과 gpt-oss가 갈린 것 10(어려운 경우).
# 사람 화면에는 어떤 모델 의견도(추출한 haiku의 분류도) 보여 주지 않는다.

JUDGES = {"sonnet": OUT / "prelabel_claude-sonnet-5.5.json", "gpt-oss": OUT / "prelabel_gpt-oss-120b@low.json",
          "sonnet-v2": OUT / "prelabel_claude-sonnet-5.5-v2.json"}  # v2: 분류 기준 v2(PRE_SYSTEM_V2)
CHECK = Path("eval/judge_check_labels.json")


def judge_label(j: dict, kind: str, k: int) -> str:
    """판정 결과를 한 값으로: 근거 없으면 'unsupported', 있으면 분류(이유) 또는 결과(반대)."""
    x = next((x for x in j[kind] if x["index"] == k), None)
    if not x or not x["supported"]:
        return "unsupported"
    return x["kind"] if kind == "rationales" else x["outcome"]


def _items() -> list[dict]:
    sel = json.loads((OUT / "selection.json").read_text())
    out = []
    for it in sel["items"]:
        ex = json.loads((RUN / f"{it['pr']}.json").read_text())["extraction"]
        for kind in ("rationales", "objections"):
            out += [{"pr": it["pr"], "kind": kind, "idx": k} for k in range(len(ex[kind]))]
    return out


def pick_check(seed: int = 20261128) -> list[dict]:
    S, G = (json.loads(JUDGES[k].read_text()) for k in ("sonnet", "gpt-oss"))
    items = _items()
    rng = random.Random(seed)
    rand = rng.sample(items, 10)
    hard = [x for x in items if x not in rand and judge_label(S[str(x["pr"])]["judgement"], x["kind"], x["idx"])
            != judge_label(G[str(x["pr"])]["judgement"], x["kind"], x["idx"])]
    picked = [dict(x, why="random") for x in rand] + [dict(x, why="disagree") for x in rng.sample(hard, 10)]
    rng.shuffle(picked)
    return picked


def build_check_page() -> Path:
    prs, cm = _data()
    items = []
    for x in pick_check():
        ex = json.loads((RUN / f"{x['pr']}.json").read_text())["extraction"]
        ko_f = OUT / "ko" / f"{x['pr']}.json"
        ko = json.loads(ko_f.read_text()) if ko_f.exists() else None
        item = ex[x["kind"]][x["idx"]]
        items.append({**x, "title": prs[x["pr"]]["title"], "merged_at": prs[x["pr"]]["merged_at"][:10],
                      "text": prepare.discussion(prs[x["pr"]], cm[x["pr"]], limit=10**9),
                      "text_ko": ko["text"] if ko else None,
                      "summary": item["summary"], "summary_ko": ko[x["kind"]][x["idx"]] if ko else None})
    (OUT / "check_selection.json").write_text(json.dumps([{k: v for k, v in i.items() if k in ("pr", "kind", "idx", "why")}
                                                          for i in items], indent=1))
    page = OUT / "check20.html"
    page.write_text(_CHECK_PAGE.replace("__DATA__", json.dumps(
        {"kinds": KINDS, "outcomes": OUTCOMES, "items": items}, ensure_ascii=False).replace("</", "<\\/")))
    return page


def import_check(path: Path) -> dict:
    data = json.loads(path.read_text())
    keep = [{k: x[k] for k in ("pr", "kind", "idx", "why", "label")} for x in data["items"] if x.get("label")]
    CHECK.write_text(json.dumps({"judges": {k: str(v) for k, v in JUDGES.items()}, "extractor": RUN.name,
                                 "items": keep}, ensure_ascii=False, indent=1))
    return {"labeled": len(keep)}


def check_score() -> dict:
    """사람 20문항에 각 판정자(와 haiku 추출 자체)가 얼마나 맞나."""
    labs = json.loads(CHECK.read_text())["items"]
    getters = {name: (lambda J: lambda x: judge_label(J[str(x["pr"])]["judgement"], x["kind"], x["idx"]))(
        json.loads(f.read_text())) for name, f in JUDGES.items()}
    getters["haiku_extraction"] = lambda x: json.loads((RUN / f"{x['pr']}.json").read_text())["extraction"][
        x["kind"]][x["idx"]]["kind" if x["kind"] == "rationales" else "outcome"]
    res: dict = {}
    for name, get in getters.items():
        for part in ("all", "random", "disagree"):
            xs = [x for x in labs if part == "all" or x["why"] == part]
            if xs:
                res.setdefault(name, {})[part] = f"{sum(get(x) == x['label'] for x in xs)}/{len(xs)}"
    return {"n": len(labs), "agreement_with_human": res}


def judge_labels(name: str = "sonnet") -> list[dict]:
    """판정자 결과를 사람 라벨과 같은 꼴로 바꾼다(score()에 넣는다)."""
    J = json.loads(JUDGES[name].read_text())
    out = []
    for p, v in J.items():
        j = v["judgement"]
        ex = json.loads((RUN / f"{p}.json").read_text())["extraction"]
        rs = []
        for k, _r in enumerate(ex["rationales"]):
            lab = judge_label(j, "rationales", k)
            rs.append({"verdict": "unsupported", "kind": None} if lab == "unsupported"
                      else {"verdict": "supported", "kind": lab})
        os_ = []
        for k, _o in enumerate(ex["objections"]):
            lab = judge_label(j, "objections", k)
            os_.append({"verdict": "unsupported", "outcome": None} if lab == "unsupported"
                       else {"verdict": "supported", "outcome": lab})
        out.append({"pr": int(p), "rationales": rs, "objections": os_, "missed_kinds": j["missed_kinds"],
                    "missed_objections": j["missed_objections"], "done": True})
    return out


_CHECK_PAGE = r"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>판정 확인 20</title>
<style>
:root{--bg:#fafaf8;--fg:#1d1d1b;--mut:#6b6b66;--line:#deddd6;--card:#fff;--acc:#2f5d8a}
@media (prefers-color-scheme:dark){:root{--bg:#171716;--fg:#ecebe6;--mut:#9c9b94;--line:#33332f;--card:#20201e;--acc:#7fb0e0}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 -apple-system,"Apple SD Gothic Neo",sans-serif}
header{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;gap:10px;align-items:center;flex-wrap:wrap;z-index:2}
main{display:grid;grid-template-columns:1.2fr 1fr;gap:16px;padding:16px;max-width:1400px;margin:auto}
@media (max-width:900px){main{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px}
pre{white-space:pre-wrap;word-break:break-word;font:13px/1.55 ui-monospace,Menlo,monospace;margin:0;max-height:78vh;overflow:auto}
button{font:inherit;padding:6px 12px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--fg);cursor:pointer;margin:3px}
button.on{border-color:var(--acc);color:var(--acc);font-weight:700}
.q{font-size:17px;font-weight:600;margin:6px 0 4px}.mut{color:var(--mut);font-size:13px}.box{border-left:3px solid var(--acc);padding:6px 12px;margin:10px 0}
table{border-collapse:collapse;font-size:13px;margin-top:14px}td{padding:3px 8px;border-top:1px solid var(--line);vertical-align:top}
textarea{width:100%;height:100px;font:12px ui-monospace,monospace}
</style></head><body>
<header><button id="prev">← 이전</button><b id="pos"></b><button id="next">다음 →</button><button id="lang"></button>
<span class="mut" id="prog"></span><button id="export" style="margin-left:auto">JSON 내보내기</button></header>
<main><section class="card"><div class="mut">PR #<span id="prn"></span> · <span id="mst"></span></div><h3 id="title" style="margin:4px 0 10px"></h3><pre id="text"></pre></section>
<section class="card" id="panel"></section></main>
<div style="padding:0 16px 16px;max-width:1400px;margin:auto"><textarea id="out" hidden></textarea></div>
<script>
const D=__DATA__, KEY="bg-check20";
let st={};try{st=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
let i=0, ko=true;
const id=x=>`${x.pr}-${x.kind}-${x.idx}`, save=()=>{try{localStorage.setItem(KEY,JSON.stringify(st))}catch(e){}};
const el=(t,a={},...c)=>{const e=document.createElement(t);for(const[k,v]of Object.entries(a)){if(k.startsWith("on"))e[k]=v;else e.setAttribute(k,v)}c.flat().forEach(x=>e.append(x));return e};
const KD={too_strong:"너무 세서 낮춤",too_weak:"약하거나 쓸모없어서 올림",realism:"현실에 맞춤",consistency:"게임 속 다른 것에 맞춤",game_feel:"플레이 경험(재미·지루함·귀찮음)",bug_fix:"잘못된 값·동작 고침",other:"어디에도 안 맞음"};
const OD={accepted:"받아들여 고침",rejected:"받아들이지 않음",unclear:"글로는 알 수 없음"};
function draw(){
  const x=D.items[i], K=ko&&x.text_ko;
  pos.textContent=`${i+1} / ${D.items.length}`;prog.textContent=`고른 것 ${D.items.filter(y=>st[id(y)]).length}개`;
  lang.textContent=ko?"원문 보기":"한국어 보기";prn.textContent=x.pr;mst.textContent=`머지됨(${x.merged_at}). 아래 글은 머지 전 토론`;title.textContent=x.title;text.textContent=K?x.text_ko:x.text;
  const isR=x.kind==="rationales", cur=st[id(x)];
  panel.replaceChildren(
    el("div",{class:"mut"},isR?"모델이 뽑은 '바꾼 이유'":"모델이 뽑은 '반대·요청'"),
    el("div",{class:"box"},K&&x.summary_ko?x.summary_ko:x.summary, K?el("div",{class:"mut"},x.summary):""),
    el("div",{class:"q"},"1. 왼쪽 글에 이 내용이 있나요?"),
    el("div",{},el("button",{class:cur==="unsupported"?"on":"",onclick:()=>{st[id(x)]="unsupported";save();draw()}},"없어요(글에 근거 없음)")),
    el("div",{class:"q"},isR?"2. 있다면, 이유의 종류는?":"2. 있다면, 결과는?"),
    el("div",{},...(isR?D.kinds:D.outcomes).map(k=>el("button",{class:cur===k?"on":"",onclick:()=>{st[id(x)]=k;save();draw()}},`${(isR?KD:OD)[k]} (${k})`))),
    isR?el("div",{class:"mut",style:"margin-top:10px"},"현실과 비교하면 realism, 게임 속 다른 아이템과 비교하면 consistency. 둘 다면 글이 더 힘주어 말하는 쪽."):"");
}
prev.onclick=()=>{i=Math.max(0,i-1);draw()};next.onclick=()=>{i=Math.min(D.items.length-1,i+1);draw()};
lang.onclick=()=>{ko=!ko;draw()};
document.getElementById("export").onclick=()=>{const s=JSON.stringify({items:D.items.map(x=>({pr:x.pr,kind:x.kind,idx:x.idx,why:x.why,label:st[id(x)]||null}))},null,1);
  out.hidden=false;out.value=s;try{el("a",{href:URL.createObjectURL(new Blob([s],{type:"application/json"})),download:"judge_check_export.json"}).click()}catch(e){}};
draw();
</script></body></html>"""


# ---- 분류 기준 v2 (사람 20문항에서 bug_fix 경계가 문제로 드러난 뒤) ----
PRE_SYSTEM_V2 = """You are checking another model's extraction from a Cataclysm: Dark Days Ahead pull request discussion.
Judge ONLY from the discussion text. For each numbered rationale: is it supported by the text, and which kind fits best.

Kinds (decide in this order; take the FIRST that applies):
1. bug_fix - the text frames the change as correcting something wrong: an unintended value or behavior, an exploit,
   broken or erased code, data that contradicts the intended design, or outdated logic left over from an older system.
   Use this even if the fix also makes things more realistic or consistent.
2. too_strong / too_weak - the main point is power level: something outperforms or underperforms what it should.
3. realism - the reference is the real world (real objects, physics, biology, how things work in reality).
4. consistency - the reference is other things in the game (match similar items, rules, sizes or values in the game).
5. game_feel - the point is play experience: fun, tedium, annoyance, pacing, meaningful choices.
6. other - none of the above (pure refactor without behavior change, cosmetic, translation). Should be rare.

For each numbered objection (reviewer concern, alternative or requested change): is it supported, and was it
accepted / rejected / unclear according to the text? If the PR was merged while the author argued against it, that is rejected.
If nobody responded, unclear.
Also list rationale kinds clearly present in the text but missing from the list, and count missed objections.
Output JSON only."""
