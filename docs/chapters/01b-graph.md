# 1장(뒷부분). Neo4j에 변경 그래프 싣기

## 설정
- Neo4j 5.26 Community(docker, `docker-compose.yml`). 로컬(127.0.0.1)에서만 연다. 비밀번호는 `.env`.
- `balancegraph prepare && balancegraph graph`. 가공 표(docs/data.md)와 v2 haiku 추출 결과를 싣는다. 10초 남짓.
- 이유·반대 노드는 LLM이 뽑은 것이고 아직 사람이 보지 않았다(`reviewed=false`, `source`에 모델과 판).

## 싣다가 고친 것
1. **아이템 종류 통합.** 0.I에서 GENERIC·ARMOR·GUN 같은 아이템 종류가 `ITEM` 하나로 합쳐졌다.
   `(type, id)`를 그대로 키로 쓰면 같은 아이템이 버전마다 다른 노드가 된다. 키에서 아이템 종류를 `ITEM`으로 묶고
   원래 종류는 `raw_type_0H`, `raw_type_0I`로 남겼다. 엔티티 49,901 → 40,802. 정답 변경 4개 PR에서 달라졌다
   (예: #87185에서 `subtypes` 30행이 밸런스 변경으로 잡혀 있었다).
2. **단위만 바뀐 값.** `char_kiln` 부피 이력에 `65000 ml → 65 L`이 변경으로 들어 있었다. 표준 단위 값이 같으면 `format_only`(cosmetic)로 뺐다. 2행.
3. **유령 엔티티.** 0.H와 0.I 사이에 생겼다 사라져 두 스냅샷 어디에도 없는 엔티티 389개는 `ghost=true`로 만들었다.

정답이 g3로 바뀌어 다시 채점했다(API 호출 없음). test 엔티티 F1은 두 모델 모두 0.189 그대로, 상한 12.6%(435/3,461).

## 그래프 크기 (2026-11-27)
| 노드 | 수 | 관계 | 수 |
|---|---|---|---|
| Entity | 41,191 (유령 389) | EXISTS_IN | 73,682 |
| Change | 11,617 | CONTAINS (아이템 그룹) | 39,881 |
| ChangeSet | 348 | USES (레시피 재료·도구·요구) | 32,699 |
| Rationale | 818 | HAS_CHANGE / ON | 11,617 / 11,617 |
| Objection | 500 | MADE_OF | 9,927 |
| Version | 2 | COPY_FROM | 8,512 |
| | | RESULT | 6,741 |
| | | INHERITED_FROM | 4,097 |
| | | ABOUT / MENTIONS | 1,965 / 1,317 |
| | | DROPS | 319 |

## 확인한 질의 (`ontology/queries.cypher`)
1. **멀티홉(재료 → 물건 → 변경 → PR → 이유):** `acidchitin`으로 만든 물건의 변경. #71100의 소·말 갑옷 두께 5→7, 4→6과 팔 보호대 `proportional` 삭제가 이유 분류와 함께 나온다.
2. **시간:** 같은 속성이 PR 셋 이상에서 바뀐 경우. `char_kiln` 부피 7,500 ml → 65 L(2024-10-20) → 201 L(2025-01-06).
3. **멀티홉(몬스터 → 떨굼 그룹 → 그룹 안 그룹 → 아이템 → 변경):** `mon_civilian_panic`이 떨어뜨리는 아이템 가운데 #80971에서 무게·부피가 바뀐 것.
4. **상속 전파:** #81254에서 `gun_base_rifle_semi` 변경이 자식 320행으로 번졌다. `mon_zombie_base`는 #84201에서 203행.
5. **토론 vs diff:** 실제로 바뀐 엔티티(PR별 합) 4,020개, 토론에서 이어진 엔티티 1,317개, 겹침 511개.
   토론이 짚은 것의 39%만 실제로 바뀐 엔티티다. 나머지는 비교 대상이거나 링커가 다른 변형으로 이은 경우로 보이며, 따로 확인해야 한다.

브라우저: http://localhost:7474 (사용자 neo4j, 비밀번호는 `.env`).

> 3장에서 고침(2026-11-27): 여기서는 모든 PR을 `RELEASED_IN 0.I`로 이었는데, 0.I는 2025-07-08에 master에서 갈라진 안정판이라
> 그 뒤 머지된 PR은 대부분 0.I에 없다. 실제 소속으로 고쳐 `RELEASED_IN`은 348 → 182다. `Change.valid_to`와 `NEXT_VALUE`(125)도 더했다.
> 자세한 것은 [3장](03-time.md).
