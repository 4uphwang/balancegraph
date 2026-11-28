from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> None:
    p = argparse.ArgumentParser(prog="balancegraph")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="PR 토론과 버전별 게임 JSON을 raw/에 받는다")
    f.add_argument("--limit", type=int, default=None)
    f.add_argument("--only", choices=["prs", "versions", "files"], default=None)
    sub.add_parser("prepare", help="raw/를 표준 표(PR, 댓글, 엔티티, 상속, 스냅샷, 정답 변경)로 가공해 runs/processed/에 둔다")
    g = sub.add_parser("graph", help="가공 표와 추출 결과를 Neo4j에 싣는다(docker compose up -d 먼저)")
    g.add_argument("--extract-run", default="runs/extract/v2-claude-haiku-5.5")
    r = sub.add_parser("rag", help="0장 기준선: PR 글 벡터 색인(로컬 bge-m3)과 검색 채점")
    r.add_argument("action", choices=["build", "questions", "eval"])
    r.add_argument("--split", choices=["dev", "test"], default="dev")
    q = sub.add_parser("search", help="검색 올리기: 틀·영어·한국어 질문으로 방법별 hit@k를 잰다(로컬 모델만, Ollama 필요)")
    q.add_argument("--split", choices=["dev", "test"], default="dev")
    q.add_argument("--method", action="append", help="잴 방법(여러 번 가능). 없으면 search.METHODS")
    v = sub.add_parser("review", help="이유·반대 사람 검수: 50건 화면 만들기, 라벨 가져오기, 채점")
    v.add_argument("action", choices=["build", "import", "score", "check-build", "check-import", "check-score"])
    v.add_argument("file", nargs="?", help="import할 내보내기 JSON")
    t = sub.add_parser("timeline", help="3장 시간축: 값 사슬 확인, 릴리스 소속, 어긋남 표본 추적, 시간 질문")
    t.add_argument("action", choices=["check", "release", "gaps", "questions", "graph-check", "extra", "history"])
    t.add_argument("--n", type=int, default=30, help="gaps 표본 수(쪽마다)")
    dm = sub.add_parser("demo", help="README 데모: 4장 실제 답 기록을 질문 → Cypher → Neo4j 결과 → 답 → 채점 순서로 보인다(무료)")
    dm.add_argument("qid", nargs="+", help="문항 id(예: t001 m003). 판은 BG_QSET")
    dm.add_argument("--system", default="graph4")
    a = sub.add_parser("qa", help="4장: 벡터만 vs 그래프+벡터 질의응답(Haiku). make는 무료, run은 유료")
    a.add_argument("action", choices=["make", "run", "score", "export", "verify"])
    a.add_argument("--offline", action="store_true", help="score: results/와 eval/gold_*.json만으로 채점(가공 데이터·API 불필요)")
    a.add_argument("--system", choices=["vector", "graph", "graph2", "graph2h", "graph3", "graph4", "graph5", "graph4m"],
                   default="vector")
    a.add_argument("--rep", type=int, default=1, help="같은 문항을 몇 번째로 다시 푸는지(2 이상이면 폴더·결과 이름에 -r2처럼 붙는다)")
    a.add_argument("--partner", default=None, help="score: 따로 한 번 더 답한 실행 이름(예: graph4-r2). 답이 다르면 답하지 않는 규칙도 잰다")
    a.add_argument("--reuse", default=None, help="graph5: 쿼리 결과가 비지 않은 문항은 이 graph4 기록을 그대로 쓴다")
    a.add_argument("--per-type", type=int, default=0, help="꼴마다 앞에서 몇 문항(0이면 전부)")
    a.add_argument("--only", default=None, help="이 꼴만(예: history)")
    a.add_argument("--cap", type=float, default=0.25, help="이 실행의 비용 상한($)")
    e = sub.add_parser("extract", help="토론만 보고 LLM으로 변경·이유·반대를 뽑는다")
    e.add_argument("--model", default="openrouter:anthropic/claude-haiku-5.5")
    e.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    e.add_argument("--tag", default="v2", help="실행 폴더 앞에 붙일 판 이름")
    e.add_argument("--out", default=None)
    e.add_argument("--cand", action="store_true", help="v3c: 글에서 뽑은 후보 엔티티 id 목록을 붙인다(정답은 보지 않음)")
    s = sub.add_parser("score", help="추출 결과를 diff 정답과 맞춰 채점한다")
    s.add_argument("run_dir")
    s.add_argument("--also", action="append", default=[], help="같은 PR의 다른 추출을 합쳐 채점(여러 번 가능)")
    s.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    args = p.parse_args()

    if args.cmd == "fetch":
        from . import fetch, snapshots

        if args.only in (None, "versions"):
            fetch.fetch_versions()
        if args.only in (None, "prs"):
            fetch.fetch_prs(args.limit)
        if args.only in (None, "files"):
            snapshots.fetch_all()
    elif args.cmd == "prepare":
        from .prepare import build

        print(json.dumps(build(), ensure_ascii=False, indent=1))
    elif args.cmd == "graph":
        from .graph import load

        print(json.dumps(load(Path(args.extract_run)), ensure_ascii=False, indent=1))
    elif args.cmd == "rag":
        from . import rag, retrieval_eval

        if args.action == "build":
            print(json.dumps(rag.build(), ensure_ascii=False))
        elif args.action == "questions":
            print(f"{len(retrieval_eval.make())}문항 → {retrieval_eval.EVAL}")
        else:
            res = retrieval_eval.run(rag.Index(), _split(args.split))
            rows = res.pop("rows")
            Path(f"reports/retrieval_v0-bge-m3_{args.split}.json").write_text(
                json.dumps({**res, "index": "bge-m3", "split": args.split}, ensure_ascii=False, indent=1))
            Path(f"runs/retrieval_rows_{args.split}.jsonl").write_text("\n".join(json.dumps(x) for x in rows))
            print(json.dumps(res, ensure_ascii=False, indent=1))
    elif args.cmd == "search":
        from . import search

        res = search.evaluate(args.split, args.method)["results"]
        for m in next(iter(res.values())):
            print(m, {k: v[m]["hit@1"] for k, v in res.items()})
    elif args.cmd == "review":
        from . import review

        if args.action == "build":
            print(f"검수 화면: {review.build_page()}")
        elif args.action == "import":
            print(review.import_labels(Path(args.file)))
        elif args.action == "check-build":
            print(f"판정 확인 화면: {review.build_check_page()}")
        elif args.action == "check-import":
            print(review.import_check(Path(args.file)))
        elif args.action == "check-score":
            res = review.check_score()
            Path("reports/judge_check.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
            print(json.dumps(res, ensure_ascii=False, indent=1))
        else:
            res = review.score()
            Path("reports/rationale_review.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
            print(json.dumps(res, ensure_ascii=False, indent=1))
    elif args.cmd == "timeline":
        from . import gaps, release, time_qa, timeline

        if args.action == "check":
            res = timeline.write_report()
            res = {k: {a: b["rate"] for a, b in v.get("checks", v).items()} for k, v in res.items()}
        elif args.action == "release":
            res = release.build()
        elif args.action == "gaps":
            res = {side: gaps.sample(side, args.n) for side in ("start", "end")}
            Path("reports/timeline_gaps.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
            res = {k: {a: b for a, b in v.items() if a != "rows"} for k, v in res.items()}
        elif args.action == "questions":
            res = {"questions": len(time_qa.make()), "file": str(time_qa.EVAL)}
        elif args.action == "extra":
            from . import extra
            extra.fetch()
            res = extra.check()
        elif args.action == "history":  # raw/history가 있어야 한다(docs/chapters/03-time.md)
            from . import history
            history.build()
            res = history.report()
        else:
            res = time_qa.check()
        print(json.dumps(res, ensure_ascii=False, indent=1))
    elif args.cmd == "demo":
        from . import demo

        for i, qid in enumerate(args.qid):
            if i:
                print()
            demo.show(qid, args.system)
    elif args.cmd == "qa":
        from . import qa, rag, timeline

        name = args.system + (f"-r{args.rep}" if args.rep > 1 else "")
        out = Path(f"runs/qa/{'' if timeline.QSET == 'v1' else timeline.QSET + '/'}{name}-haiku-5.5")
        if args.action == "make":
            print(f"여러 단계 {len(qa.make())}문항 → {qa.EVAL}")
        elif args.action == "run":
            qs, seen = [], {}
            for q in qa.all_questions():
                seen[q["qtype"]] = seen.get(q["qtype"], 0) + 1
                if args.only and q["qtype"] != args.only:
                    continue
                if not args.per_type or seen[q["qtype"]] <= args.per_type:
                    qs.append(q)
            b = qa.Budget(args.cap)
            try:
                qa.answer(args.system, qs, rag.Index(), b, out, Path(args.reuse) if args.reuse else None)
            finally:
                print(f"{args.system}: {len(qs)}문항, 이번 호출 {b.calls}회 ${b.spent:.4f} → {out}")
        elif args.action == "verify":  # 답과 근거 대조(무료, 로컬 Neo4j). 결과는 results/qa/<판>/verify/
            from . import verify

            print(verify.run(out, name))
        elif args.action == "export":
            print(qa.export(name, out), qa.GOLD, len(qa.gold_table()))
        else:
            if args.offline:
                res = qa.score(Path(f"results/qa/{timeline.QSET}/{name}.jsonl"), offline=True,
                               partner=Path(f"results/qa/{timeline.QSET}/{args.partner}.jsonl") if args.partner else None)
            else:
                res = qa.score(out)
                Path(f"reports/qa_{'' if timeline.QSET == 'v1' else timeline.QSET + '_'}{name}-haiku-5.5.json").write_text(
                    json.dumps(res, ensure_ascii=False, indent=1))
            res.pop("rows")
            print(json.dumps(res, ensure_ascii=False, indent=1))
    elif args.cmd == "extract":
        from .extract import run

        prs = _split(args.split)
        out = Path(args.out or f"runs/extract/{args.tag}-{args.model.split('/')[-1]}")
        recs = run(args.model, prs, out, cand=args.cand)
        cost = sum(r.get("cost", 0) for r in recs)
        errs = sum("error" in r for r in recs)
        print(f"{len(recs)}건, 오류 {errs}, 비용 ${cost:.4f} → {out}")
    elif args.cmd == "score":
        from .report import score_run

        print(json.dumps(score_run(Path(args.run_dir), _split(args.split), [Path(x) for x in args.also]), ensure_ascii=False, indent=1))


def _split(name: str) -> list[int]:
    sp = json.loads(Path("eval/split.json").read_text())
    return sp["dev"] + sp["test"] if name == "all" else sp[name]


if __name__ == "__main__":
    main()
