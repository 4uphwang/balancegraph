"""3장 보강: 라벨로 고르지 않고 master의 data/json 이력 전체에서 값 사슬을 다시 만든다. API 비용 없음(git만).

raw/history: master를 2024-01-03 이후만, data/json만, 파일 내용 없이 받은 뒤 `git backfill --sparse`로 내용을 채운 저장소.
정답 사슬(Balance 348 PR)에 있는 (엔티티, 경로)마다:
1. 그 파일을 바꾼 master 첫 부모 커밋(= PR 머지/스쿼시 단위)을 기간 안에서 시간순으로 모은다.
2. 커밋마다 파일을 열어 그 값을 꺼내고, 값이 바뀐 커밋만 남긴다.
3. 커밋 메시지의 PR 번호로 그 바뀜이 우리 집합(348) 안인지 본다.
재는 것: 실제 바뀜 가운데 Balance PR이 담은 비율, 사슬이 완전한 비율, 그리고 3·4장 시간 질문의 정답이 실제 master 값과 얼마나 다른가.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from . import prepare, time_qa, timeline
from .diff import objects

REPO = Path("raw/history")
SINCE, UNTIL = "2024-01-04T19:53:16Z", "2026-06-06T23:42:58Z"
BASE = "f255964f9c1f223489d9c4b680ee57dacb88631a"  # 0.H가 갈라진 master 커밋
_PR = re.compile(r"\(#(\d+)\)\s*$|Merge pull request #(\d+)")


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True).stdout


def commits(file: str) -> list[dict]:
    out = _git("log", "--first-parent", "--format=%H%x09%cI%x09%s", f"--since={SINCE}", f"--until={UNTIL}",
               "HEAD", "--", file)
    rows = []
    for line in out.splitlines():
        sha, at, subj = line.split("\t", 2)
        m = _PR.search(subj)
        rows.append({"sha": sha, "at": at, "pr": int(m.group(1) or m.group(2)) if m else None, "subject": subj[:100]})
    return rows[::-1]


class Blobs:
    """git cat-file --batch로 '커밋:경로' 내용을 빠르게 읽는다."""

    def __init__(self):
        self.p = subprocess.Popen(["git", "-C", str(REPO), "cat-file", "--batch"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE)
        self.cache: dict[tuple[str, str], dict] = {}

    def objects(self, sha: str, file: str) -> dict | None:
        k = (sha, file)
        if k not in self.cache:
            self.p.stdin.write(f"{sha}:{file}\n".encode())
            self.p.stdin.flush()
            head = self.p.stdout.readline().decode().split()
            if len(head) < 3 or head[1] == "missing":
                self.cache[k] = None
            else:
                data = self.p.stdout.read(int(head[2]))
                self.p.stdout.read(1)
                try:
                    self.cache[k] = {f"{t}:{i}": o for (t, i), (o, _) in objects(json.loads(data), file).items()}
                except ValueError:
                    self.cache[k] = None
            if len(self.cache) > 400:
                self.cache.pop(next(iter(self.cache)))
        return self.cache[k]


def build() -> dict:
    ch = {k: v for k, v in timeline.chains().items() if k[1] != ""}
    ours = {p["pr"] for p in prepare.read("prs.jsonl")}
    by_file: dict[str, list[tuple]] = defaultdict(list)
    for (uid, path), cs in ch.items():
        by_file[cs[0]["file"]].append((uid, path))
    blobs = Blobs()
    full: dict[str, dict] = {}
    for n, (file, keys) in enumerate(sorted(by_file.items())):
        cms = commits(file)
        base = blobs.objects(BASE, file)
        prev = {k: (timeline._norm(timeline.get(base[k[0]], k[1])) if base and k[0] in base else None) for k in keys}
        events: dict[tuple, list[dict]] = defaultdict(list)
        for cm in cms:
            objs = blobs.objects(cm["sha"], file)
            if objs is None:  # 파일이 사라지거나 깨진 커밋: 값 비교를 건너뛴다
                continue
            for k in keys:
                v = timeline._norm(timeline.get(objs[k[0]], k[1])) if k[0] in objs else None
                if v != prev[k]:
                    events[k].append({"pr": cm["pr"], "at": cm["at"], "sha": cm["sha"][:10], "old": prev[k], "new": v,
                                      "in_set": cm["pr"] in ours, "gone": k[0] not in objs})
                    prev[k] = v
        for k in keys:
            full[f"{k[0]}|{k[1]}"] = {"start": None, "events": events.get(k, [])}
        if n % 100 == 0:
            print(f"  파일 {n}/{len(by_file)}")
    (prepare.OUT / timeline.HISTORY).write_text(json.dumps(full, ensure_ascii=False))
    return full


def report() -> dict:
    full = json.loads((prepare.OUT / timeline.HISTORY).read_text())
    ch = {k: v for k, v in timeline.chains().items() if k[1] != ""}
    ev_all = [e for x in full.values() for e in x["events"]]
    real = [e for e in ev_all if not e["gone"]]
    complete = sum(all(e["in_set"] for e in x["events"] if not e["gone"]) for x in full.values())
    missed_prs = defaultdict(int)
    for e in real:
        if not e["in_set"]:
            missed_prs[e["pr"]] += 1
    # 정답 사슬에 있는 PR이 실제 이력에서도 그 값을 바꿨나(정답 diff와 이력의 일치 확인)
    seen = agree = 0
    for (uid, path), cs in ch.items():
        evs = full.get(f"{uid}|{path}", {}).get("events", [])
        prs = {e["pr"] for e in evs}
        for c in cs:
            seen += 1
            agree += c["pr"] in prs
    # 3·4장 as_of 정답(우리 사슬 기준)이 실제 master 값과 같은가
    qs = [q for q in json.loads(time_qa.EVAL.read_text())["questions"] if q["qtype"] == "as_of"]
    same = 0
    rows = []
    for q in qs:
        x = full.get(f"{q['entity']}|{q['path']}")
        ours_v = timeline._norm(time_qa.gold(q, ch))
        if not x:
            continue
        v = None
        evs = [e for e in x["events"] if e["at"] <= q["when"]]
        if evs:
            v = evs[-1]["new"]
        elif x["events"]:
            v = x["events"][0]["old"]
        else:
            v = ours_v
        same += v == ours_v
        rows.append({"qid": q["qid"], "same": v == ours_v})
    hist_q = [q for q in json.loads(time_qa.EVAL.read_text())["questions"] if q["qtype"] == "history"]
    hist_same = 0
    for q in hist_q:
        x = full.get(f"{q['entity']}|{q['path']}", {"events": []})
        true_prs = [e["pr"] for e in x["events"] if not e["gone"]]
        hist_same += set(true_prs) == set(time_qa.gold(q, ch))
    res = {
        "chains": len(full),
        "real_value_changes_in_window": len(real),
        "by_balance_prs": sum(e["in_set"] for e in real),
        "share_by_balance_prs": round(sum(e["in_set"] for e in real) / len(real), 3) if real else None,
        "chains_fully_covered_by_balance_prs": f"{complete}/{len(full)}",
        "chains_with_outside_change": sum(any(not e["in_set"] and not e["gone"] for e in x["events"])
                                          for x in full.values()),
        "outside_prs": len(missed_prs),
        "gold_changes_confirmed_in_history": f"{agree}/{seen}",
        "as_of_gold_equals_master": f"{same}/{len(rows)}",
        "history_gold_equals_master": f"{hist_same}/{len(hist_q)}",
        "top_outside_prs": sorted(missed_prs.items(), key=lambda x: -x[1])[:15],
    }
    Path("reports/history_full.json" if timeline.V2 else "reports/history_full_v1.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return res
