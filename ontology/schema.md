# 온톨로지 (v0 초안 → v1, 2026-11-27)

<img src="../docs/img/ontology.png" alt="온톨로지 그림" width="100%">

질문 하나를 기준으로 잡았습니다. "이 값은 언제, 왜 지금 값이 됐고, 그 변화가 무엇에 영향을 줬나?"
게임 데이터(JSON)는 **무엇이 있는가**를, PR 토론은 **왜 바뀌었나**를 줍니다. 둘을 시간 축으로 잇습니다.

## 노드

| 노드 | 키 | 출처 | 설명 |
|---|---|---|---|
| `Entity` | CDDA `id` | data/json | 아이템, 몬스터, 재료, 레시피, 효과 등. `kind`에 JSON `type`(GENERIC, GUN, ARMOR, MONSTER, material, recipe, effect_on_condition …) |
| `Version` | 태그(0.H, 0.I) | git 태그 | 버전마다 `Entity`의 속성 스냅샷을 둡니다 |
| `ChangeSet` | PR 번호 | GitHub | 합쳐진 날짜, 변경 요약 한 줄(PR의 Summary) |
| `Change` | PR 번호 + 엔티티 + 속성 경로 | PR diff + 토론 | 한 엔티티의 한 속성이 이전 값에서 새 값으로 바뀐 사실. v2부터 객체 목록 원소는 내용 키로 부릅니다(`entries[item=cutlass].prob`) |
| `Rationale` | PR 번호 + 순번 | PR 토론 | 왜 바꿨나. `kind` 분류: 너무 강함, 너무 약함, 현실성, 일관성, 플레이 감각, 버그 수정 |
| `Objection` | PR 번호 + 순번 | 리뷰 댓글 | 리뷰에서 나온 반대나 대안, 그리고 반영 여부 |

## 관계

| 관계 | 의미 |
|---|---|
| `(ChangeSet)-[:HAS_CHANGE]->(Change)` | PR 하나가 여러 속성을 바꿉니다 |
| `(Change)-[:ON]->(Entity)` | 어느 엔티티의 변경인가 |
| `(ChangeSet)-[:JUSTIFIED_BY]->(Rationale)` | 변경 이유 |
| `(Rationale)-[:ABOUT]->(Entity)` | 이유가 가리키는 엔티티(예: "다른 총보다 너무 세서") |
| `(ChangeSet)-[:RAISED]->(Objection)` | 리뷰에서 나온 반대·대안 |
| `(ChangeSet)-[:RELEASED_IN {backport}]->(Version)` | 실제로 그 릴리스 브랜치에 들어간 PR만(3장 `release.py`). 나머지는 `ChangeSet.release = "after_0.I"` |
| `(Change)-[:NEXT_VALUE]->(Change)` | 같은 (엔티티, 경로)의 다음 직접 변경 |
| `(Entity)-[:COPY_FROM]->(Entity)` | JSON 상속(`copy-from`). 부모 값이 바뀌면 자식도 바뀝니다 |
| `(Entity)-[:MADE_OF]->(Entity:material)` | 재료 |
| `(Entity:recipe)-[:RESULT]->(Entity)`, `-[:USES]->` | 레시피의 결과와 재료·도구 |
| `(Entity:monster)-[:DROPS]->(Entity)` | 몬스터가 떨어뜨리는 아이템 그룹·아이템 |
| `(Entity:item_group)-[:CONTAINS]->(Entity)` | 아이템 그룹 안의 아이템·하위 그룹 |
| `(Change)-[:INHERITED_FROM]->(Entity)` | copy-from 부모의 변경을 따라 바뀐 경우 그 부모 |
| `(Entity)-[:EXISTS_IN]->(Version)`, `(Version)-[:NEXT]->(Version)` | 엔티티가 있는 버전, 버전 순서 |
| `(ChangeSet)-[:MENTIONS {attributes}]->(Entity)` | 토론에서 뽑은 변경 표현을 id로 이은 것(LLM, 검수 전) |

구조 관계(COPY_FROM, MADE_OF, RESULT, USES, DROPS, CONTAINS)에는 `versions`(그 관계가 있는 버전 목록)를 둡니다. USES에는 `role`(component, tool, requirement).

## v1 (2026-11-27, Neo4j 적재 때 바꾼 것)
- 엔티티 키 `uid = "<type>:<id>"`. 0.I에서 아이템 종류가 ITEM 하나로 합쳐져 아이템은 `ITEM`으로 묶고 원래 종류는 `raw_type_0H`/`raw_type_0I`.
- 두 스냅샷 어디에도 없는 엔티티(그 사이에 생겼다 사라짐)는 `ghost=true`.
- Rationale·Objection에 `source`(모델, 추출 판)와 `reviewed`(사람 검수 여부).

## 시간

- `Change`는 `valid_from = merged_at`, `valid_to = 같은 (엔티티, 경로)의 다음 직접 변경의 merged_at`(없으면 null = 수집 끝까지)을 가집니다.
  "그 날짜 기준 값"은 `valid_from <= 날짜`인 마지막 변경의 `new`, 그런 변경이 없으면 첫 변경의 `old`입니다.
- 시간은 두 가지입니다. **master 머지 시각**(`merged_at`)과 **릴리스 포함**(`RELEASED_IN`). CDDA는 안정판을 master에서 갈라 따로 다듬어서
  둘이 다릅니다. 0.H 브랜치는 2024-01-04, 0.I 브랜치는 2025-07-08에 master에서 갈라졌습니다. 1장 적재(v1)는 모든 PR을 0.I에 이었는데 틀렸습니다.
- 스냅샷 확인(3장): 같은 master 줄기의 두 커밋(0.H가 갈라진 커밋, 2026-06-06 master)을 사슬의 시작·끝과 맞춥니다.
  어긋나는 곳은 대부분 수집하지 않은 PR(Balance 라벨 없음)이 같은 값을 바꾼 경우입니다. `reports/timeline_check.json`, `reports/timeline_gaps.json`.

## v2 (2026-11-27, 3장)
- `RELEASED_IN`을 실제 릴리스 소속으로 고쳤습니다(348 → 182). `ChangeSet.release` ∈ {0.I, 0.I_backport_likely, after_0.I}.
- `Change.valid_to`, `NEXT_VALUE` 추가.
- `(:OutsideChange {path, pr, sha, old, new, valid_from, source:'git-history'})-[:ON]->(Entity)`: master 전체 이력에서 찾은 Balance PR 밖의 값 변경(v1 경로 2,568, v2 경로 2,389).
  Change와 섞지 않아 "밸런스 PR의 변경"과 "실제 값 이력"을 따로 물을 수 있습니다.

## 일부러 넣지 않은 것

- 사람(PR 작성자, 리뷰어). 질문에 필요 없고, 공개 저장소에 개인 활동 그래프를 만들 이유가 없습니다.
- 모드(`data/mods`). 코어 게임만 다룹니다.
- 번역, 그림, 맵 생성(mapgen). 밸런스 질문과 거리가 멉니다.
