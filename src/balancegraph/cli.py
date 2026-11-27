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
    v = sub.add_parser("review", help="이유·반대 사람 검수: 50건 화면 만들기, 라벨 가져오기, 채점")
    v.add_argument("action", choices=["build", "import", "score", "check-build", "check-import", "check-score"])
    v.add_argument("file", nargs="?", help="import할 내보내기 JSON")
    t = sub.add_parser("timeline", help="3장 시간축: 값 사슬 확인, 릴리스 소속, 어긋남 표본 추적, 시간 질문")
    t.add_argument("action", choices=["check", "release", "gaps", "questions", "graph-check"])
    t.add_argument("--n", type=int, default=30, help="gaps 표본 수(쪽마다)")
    e = sub.add_parser("extract", help="토론만 보고 LLM으로 변경·이유·반대를 뽑는다")
    e.add_argument("--model", default="openrouter:anthropic/claude-haiku-5.5")
    e.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    e.add_argument("--tag", default="v2", help="실행 폴더 앞에 붙일 판 이름")
    e.add_argument("--out", default=None)
    s = sub.add_parser("score", help="추출 결과를 diff 정답과 맞춰 채점한다")
    s.add_argument("run_dir")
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
            res = {k: {a: b["rate"] for a, b in v["checks"].items()} for k, v in res.items()}
        elif args.action == "release":
            res = release.build()
        elif args.action == "gaps":
            res = {side: gaps.sample(side, args.n) for side in ("start", "end")}
            Path("reports/timeline_gaps.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
            res = {k: {a: b for a, b in v.items() if a != "rows"} for k, v in res.items()}
        elif args.action == "questions":
            res = {"questions": len(time_qa.make()), "file": str(time_qa.EVAL)}
        else:
            res = time_qa.check()
        print(json.dumps(res, ensure_ascii=False, indent=1))
    elif args.cmd == "extract":
        from .extract import run

        prs = _split(args.split)
        out = Path(args.out or f"runs/extract/{args.tag}-{args.model.split('/')[-1]}")
        recs = run(args.model, prs, out)
        cost = sum(r.get("cost", 0) for r in recs)
        errs = sum("error" in r for r in recs)
        print(f"{len(recs)}건, 오류 {errs}, 비용 ${cost:.4f} → {out}")
    elif args.cmd == "score":
        from .report import score_run

        print(json.dumps(score_run(Path(args.run_dir), _split(args.split)), ensure_ascii=False, indent=1))


def _split(name: str) -> list[int]:
    sp = json.loads(Path("eval/split.json").read_text())
    return sp["dev"] + sp["test"] if name == "all" else sp[name]


if __name__ == "__main__":
    main()
