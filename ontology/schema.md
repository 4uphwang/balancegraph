# 온톨로지 (v0 초안 → v1, 2026-11-27)

질문 하나를 기준으로 잡았다. "이 값은 언제, 왜 지금 값이 됐고, 그 변화가 무엇에 영향을 줬나?"
게임 데이터(JSON)는 **무엇이 있는가**를, PR 토론은 **왜 바뀌었나**를 준다. 둘을 시간 축으로 잇는다.

## 노드

| 노드 | 키 | 출처 | 설명 |
|---|---|---|---|
| `Entity` | CDDA `id` | data/json | 아이템, 몬스터, 재료, 레시피, 효과 등. `kind`에 JSON `type`(GENERIC, GUN, ARMOR, MONSTER, material, recipe, effect_on_condition …) |
| `Version` | 태그(0.H, 0.I) | git 태그 | 버전마다 `Entity`의 속성 스냅샷을 둔다 |
| `ChangeSet` | PR 번호 | GitHub | 합쳐진 날짜, 변경 요약 한 줄(PR의 Summary) |
| `Change` | PR 번호 + 엔티티 + 속성 경로 | PR diff + 토론 | 한 엔티티의 한 속성이 이전 값에서 새 값으로 바뀐 사실 |
| `Rationale` | PR 번호 + 순번 | PR 토론 | 왜 바꿨나. `kind` 분류: 너무 강함, 너무 약함, 현실성, 일관성, 플레이 감각, 버그 수정 |
| `Objection` | PR 번호 + 순번 | 리뷰 댓글 | 리뷰에서 나온 반대나 대안, 그리고 반영 여부 |

## 관계

| 관계 | 의미 |
|---|---|
| `(ChangeSet)-[:HAS_CHANGE]->(Change)` | PR 하나가 여러 속성을 바꾼다 |
| `(Change)-[:ON]->(Entity)` | 어느 엔티티의 변경인가 |
| `(ChangeSet)-[:JUSTIFIED_BY]->(Rationale)` | 변경 이유 |
| `(Rationale)-[:ABOUT]->(Entity)` | 이유가 가리키는 엔티티(예: "다른 총보다 너무 세서") |
| `(ChangeSet)-[:RAISED]->(Objection)` | 리뷰에서 나온 반대·대안 |
| `(ChangeSet)-[:RELEASED_IN]->(Version)` | 어느 버전에 들어갔나(합쳐진 날짜 기준) |
| `(Entity)-[:COPY_FROM]->(Entity)` | JSON 상속(`copy-from`). 부모 값이 바뀌면 자식도 바뀐다 |
| `(Entity)-[:MADE_OF]->(Entity:material)` | 재료 |
| `(Entity:recipe)-[:RESULT]->(Entity)`, `-[:USES]->` | 레시피의 결과와 재료·도구 |
| `(Entity:monster)-[:DROPS]->(Entity)` | 몬스터가 떨어뜨리는 아이템 그룹·아이템 |
| `(Entity:item_group)-[:CONTAINS]->(Entity)` | 아이템 그룹 안의 아이템·하위 그룹 |
| `(Change)-[:INHERITED_FROM]->(Entity)` | copy-from 부모의 변경을 따라 바뀐 경우 그 부모 |
| `(Entity)-[:EXISTS_IN]->(Version)`, `(Version)-[:NEXT]->(Version)` | 엔티티가 있는 버전, 버전 순서 |
| `(ChangeSet)-[:MENTIONS {attributes}]->(Entity)` | 토론에서 뽑은 변경 표현을 id로 이은 것(LLM, 검수 전) |

구조 관계(COPY_FROM, MADE_OF, RESULT, USES, DROPS, CONTAINS)에는 `versions`(그 관계가 있는 버전 목록)를 둔다. USES에는 `role`(component, tool, requirement).

## v1 (2026-11-27, Neo4j 적재 때 바꾼 것)
- 엔티티 키 `uid = "<type>:<id>"`. 0.I에서 아이템 종류가 ITEM 하나로 합쳐져 아이템은 `ITEM`으로 묶고 원래 종류는 `raw_type_0H`/`raw_type_0I`.
- 두 스냅샷 어디에도 없는 엔티티(그 사이에 생겼다 사라짐)는 `ghost=true`.
- Rationale·Objection에 `source`(모델, 추출 판)와 `reviewed`(사람 검수 여부).

## 시간

- `Change`는 `valid_from = merged_at`을 가진다. 같은 속성의 다음 `Change`가 나오면 앞의 값은 끝난다.
- `Version` 스냅샷은 정답 확인용이다. 0.H 값에 0.H~0.I 사이 `Change`를 순서대로 적용하면 0.I 값과 맞아야 한다. 맞지 않는 곳은 추출이 놓친 변경이다.

## 일부러 넣지 않은 것

- 사람(PR 작성자, 리뷰어). 질문에 필요 없고, 공개 저장소에 개인 활동 그래프를 만들 이유가 없다.
- 모드(`data/mods`). 코어 게임만 다룬다.
- 번역, 그림, 맵 생성(mapgen). 밸런스 질문과 거리가 멀다.
