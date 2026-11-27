# 가공 데이터 (runs/processed/)

`balancegraph fetch`(원본 받기) → `balancegraph prepare`(가공). 추출, 채점, RAG, Neo4j 적재는 이 표만 읽습니다.
원본 내용이 들어 있어 커밋하지 않습니다. 표는 JSONL(한 줄에 한 행)입니다.

| 표 | 행 수(2026-11-27) | 열 | 온톨로지 |
|---|---|---|---|
| `prs.jsonl` | 348 | pr, title, merged_at, labels, summary(Summary 한 줄), sections{summary, purpose, solution, alternatives, testing, additional}, body, files | `ChangeSet` |
| `comments.jsonl` | 1,383 (봇 168) | pr, seq, kind(comment/review), at, is_bot, path, has_suggestion, body | `Rationale`·`Objection`의 출처 |
| `entities.jsonl` | 40,802 | id, type(아이템은 ITEM으로 묶음), raw_types{버전: 원래 종류}, names, versions, files{버전: 경로}, copy_from{버전: 부모}, abstract | `Entity` |
| `inherits.jsonl` | 14,767 | version, child, child_type, parent | `COPY_FROM` |
| `snapshots/<버전>.jsonl` | 0.H 34,797 / 0.I 38,885 | id, type, obj(원본 객체) | `Version` 스냅샷 |
| `releases.jsonl` | 348 | pr, merged_at, ancestor_of_0.I, survived, attr_changes, release | `RELEASED_IN`(3장) |
| `changes.jsonl` | 11,617 (직접·cosmetic 아님 6,777) | pr, kind, entity, path, attr, op, old, new, old_std, new_std, dim, direction, cosmetic, inherited_from, file, merged_at | `Change` |

3장에서 더 받은 원본(raw/, 커밋하지 않음): `raw/versions/master-2024-01-04`(0.H가 갈라진 master 커밋 f255964),
`raw/versions/master-2026-06-06`(6840044), `raw/release/`(compare API 결과), `raw/gaps/`(표본 추적에 쓴 커밋 목록과 파일),
`raw/prs_extra/`(audit PR 77), `raw/history/`(master 2024-01-03 이후 data/json 이력, 111MB).
가공: `runs/processed/changes_extra.jsonl`, `runs/processed/history_chains.json`.

## 정리 규칙
- 본문: 템플릿 주석(`<!-- -->`)을 지우고 `####` 절로 나눕니다. Summary의 따옴표 안을 한 줄 요약으로 씁니다.
- 댓글: `[bot]` 계정은 `is_bot`. 모델 입력과 상한 계산에서 뺍니다. github-actions의 형식 제안에는 바뀐 JSON 코드가 들어 있어,
  넣으면 "diff를 보지 않는다"는 조건이 깨집니다. `>`로 시작하는 인용 줄은 앞 댓글의 반복이라 지웁니다.
- 엔티티 키는 (type, id)이고 아이템 종류(GENERIC, ARMOR, GUN …)는 ITEM으로 묶습니다. 0.I에서 아이템 종류가 ITEM 하나로 합쳐져,
  그대로 두면 같은 아이템이 버전마다 다른 엔티티가 되고 그 사이 PR에서는 삭제+추가로 잡힙니다.
- 사람 이름은 남기지 않습니다(ontology/schema.md "일부러 넣지 않은 것").
- 값: `units.py`가 표준 단위로 바꿉니다(질량 g, 부피 ml, 길이 mm, 시간 s, 에너지 J, 전력 W, 돈 cent).
  CDDA의 `m`은 시간 값에서는 분, 길이 값에서는 미터라 속성 경로와 같은 문자열의 다른 단위로 가립니다.
  표준 단위 값이 있는 변경 행 2,903개.
- 방향: 같은 차원의 수일 때만 increase/decrease. 목록·문자열은 changed. 엔티티·속성 추가와 삭제는 added/removed.
