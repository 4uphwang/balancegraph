# balancegraph

![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue)
![Neo4j](https://img.shields.io/badge/Neo4j-5.26-008CC1)
![License](https://img.shields.io/badge/code-MIT-green)
![Data](https://img.shields.io/badge/data-CC%20BY--SA%203.0-lightgrey)

게임 밸런스 변경 토론(비정형 글)에서 **무엇을, 왜, 언제** 바꿨는지 뽑아 시간이 있는 지식 그래프로 만들고,
추출 품질과 질문 답변 품질을 숫자로 잰 실험이다.

- 데이터: [Cataclysm: Dark Days Ahead](https://github.com/CleverRaven/Cataclysm-DDA)의 밸런스 PR 348건(2024-01 ~ 2026-06)과 게임 JSON
- 도구: Python, Neo4j 5.26, 로컬 임베딩(bge-m3), LLM(Claude Haiku 5.5 등, OpenRouter)
- 채점은 가능한 한 코드로 했다. 사람 검수는 판정자를 믿을 수 있는지 재는 데만 썼다.
- LLM 비용은 모두 합쳐 약 $2.5다. 장별 문서에 실행마다 적었다.

## 목차
- [한눈에](#한눈에)
- [예시: 같은 질문, 두 방식](#예시-같은-질문-두-방식)
- [요구 사항](#요구-사항)
- [빠른 시작](#빠른-시작)
- [이야기 순서](#이야기-순서)
- [온톨로지](#온톨로지)
- [그래프+벡터 답하기 (graph3)](#그래프벡터-답하기-graph3)
- [폴더 구조](#폴더-구조)
- [한계](#한계)
- [라이선스](#라이선스)

## 한눈에

| 물음 | 답 | 장 |
|---|---|---|
| 토론 글만 보고 "무엇이 바뀌었나"를 뽑을 수 있나 | 엔티티 재현율 0.12. 정답 엔티티가 글에 이름으로 나오는 비율(12.6%)이 천장이다. **정보가 글에 없다.** | [2장](docs/chapters/02-extraction.md) |
| "왜 바꿨나"는 뽑을 수 있나 | 뽑은 이유가 글에 근거가 있다는 데 사람과 모델이 13~15/15 같다. 7가지 분류는 사람과 3~5/15만 맞아 성능으로 쓰지 않는다. | [labeling](docs/labeling.md) |
| master에 머지되면 릴리스에 들어간 것인가 | 아니다. 0.I 브랜치가 갈라진 뒤 머지된 170건은 바꾼 값의 3.2%만 0.I에 있다. `RELEASED_IN` 348 → 182 | [3장](docs/chapters/03-time.md) |
| Balance 라벨 PR만 모으면 값 이력이 완전한가 | 아니다. master 전체 git 이력과 맞추면 실제 값 변경의 74%만 담는다. 정답 변경은 이력과 99.3% 맞는다. | [3장](docs/chapters/03-time.md) |
| 벡터 검색만 vs 그래프+벡터 | 새로 만든 187문항에서 벡터만 0.08, 그래프+벡터(graph3) **0.952** | [4장](docs/chapters/04-qa.md) |

<img src="docs/img/release-timeline.png" alt="master와 0.H·0.I 브랜치 시간축. 0.I가 갈라지기 전 머지된 178건은 대부분 0.I에 실렸고, 갈라진 뒤 머지된 170건은 바꾼 값의 3.2%만 0.I에 있다" width="100%">

질문 꼴별(4장 v2, Haiku 5.5가 답하고 코드가 채점):

| 꼴 | n | 벡터만 | graph2 | graph3 |
|---|---|---|---|---|
| PR 직전 값 | 40 | 0.075 | 0.975 | 0.975 |
| 날짜 기준 값 | 27 | 0.037 | 0.963 | 0.963 |
| 바뀐 횟수·PR | 20 | 0.05 | 0.95 | 0.95 |
| 0.I 릴리스 포함 | 40 | 0.0 | 1.0 | 1.0 |
| 재료 → 아이템 → 변경 | 15 | 0.067 | 0.733 | **1.0** |
| 몬스터 → 드롭 그룹 → 아이템 → 변경 | 15 | 0.0 | 0.60 | **0.867** |
| 부모 → copy-from 자식 | 15 | 0.0 | 0.60 | **0.733** |
| 왜 바꿨나(PR 인용) | 15 | 0.60 | 1.0 | 1.0 |
| **전체** | 187 | 0.08 | 0.898 | **0.952** |

이 표를 읽을 때 알아 둘 것
- **판이 그래프 쪽으로 기울어 있다.** 질문과 정답을 정답 변경과 그래프에서 만들었다. 그래서 꼴마다 따로 본다.
  벡터가 강할 만한 꼴(왜)도 넣었는데, 거기서도 그래프 쪽이 같거나 낫다.
- **값은 토론 글에 없다.** v1에서 벡터 쪽은 정답 PR의 글 조각을 40문항 가운데 29개에서 찾았지만, 맞힌 것은 1개다.
  토론은 이유를 말하지, 바뀌기 전 값을 적지 않는다.
- **이 문항은 고칠 때 보지 않은 새 문항이다.**
  - v1 200문항의 오답 36개를 분석하고 고쳤다([분석](docs/notes/accuracy-plan.md)).
  - 그 뒤 seed를 바꿔 새 문항을 만들어 쟀다.
  - 오른 몫의 대부분은 목록 경로 수리와 평가셋 수리다. 같은 새 문항에서 graph2도 0.898이다.
  - graph3가 더한 몫은 여러 단계 질문이다(평균 0.644 → 0.867).
- **실제 이력 기준으로는 아직 모자라다.** "바뀐 횟수·PR"을 master 전체 git 이력으로 채점하면 0.60이다. 수집 범위(Balance PR)의 한계를 그래프가 그대로 물려받는다.

## 예시: 같은 질문, 두 방식
4장 v2에서 실제로 나온 기록이다(`runs/qa/v2/`, 커밋하지 않음). 답 글은 줄였다.

**시간 질문.** *What was the default magazine (in pocket data #1) of mini diving flashlight (off) on 2024-08-29?*

| | 답 | 채점 |
|---|---|---|
| 벡터만 | "그날 값은 글에 없다. #76029에 medium_battery_cell이 나오지만 이 손전등 것인지 모르겠다"(unknown) | 오답 |
| graph3 | `light_battery_cell`. 2024-09-01 #76029에서 medium_battery_cell로 바뀌었다 | 정답 |

벡터 쪽은 바꾼 PR까지는 찾았다. 하지만 그 날짜의 값, 곧 바뀌기 전 값은 토론 글에 없다.
graph3는 값 이력의 유효 기간(`valid_from`)으로 그날 값을 고른다.

**여러 단계 질문.** *Which items that the monster mon_feral_labsecurity_flashlight can drop were changed in balance PRs? (up to two nesting levels)*

graph3가 쓴 Cypher(엔티티 잇기가 몬스터 uid를 먼저 찾아 준다):

```cypher
MATCH (m:Entity {uid:'MONSTER:mon_feral_labsecurity_flashlight'})-[:DROPS]->(g:Entity {type:'item_group'})
MATCH (g)-[:CONTAINS*1..2]->(item:Entity {type:'ITEM'})
WITH DISTINCT item
MATCH (cs:ChangeSet)-[:HAS_CHANGE]->(c:Change {cosmetic:false, inherited:false})-[:ON]->(item)
WITH item, collect(DISTINCT cs.pr) AS prs, collect({path:c.path, old:c.old, new:c.new})[..5] AS changes
RETURN item.uid AS answer_uid, item.name AS name, prs, changes ORDER BY name LIMIT 200
```

| | 답 | 채점 |
|---|---|---|
| 벡터만 | "드롭 그룹 정보가 글에 없다"(unknown, 기권) | 오답 |
| graph3 | `answer_uid` 열에서 코드가 정한 4개: heavy_flashlight, glasses_bifocal, glasses_reading, technician_pants_gray | 정답(정답 집합과 같음) |

## 요구 사항
- Python 3.12~3.13, [uv](https://docs.astral.sh/uv/)
- Docker(Neo4j 5.26 Community)
- [Ollama](https://ollama.com/)와 `bge-m3` 모델(0장 벡터 색인, 로컬이라 무료)
- GitHub 토큰(PR·파일 받기, 읽기 권한)
- OpenRouter API 키. 추출(2장)과 답하기(4장)에만 쓰고 돈이 든다. 실행마다 `--cap`으로 상한을 건다.
- (선택) 전체 git 이력 대조(3장)에는 git 2.50 이상(`git backfill`)과 디스크 약 111MB가 더 든다.

## 빠른 시작

```bash
cp .env.example .env          # GITHUB_TOKEN(읽기), OPENROUTER_API_KEY, NEO4J_PASSWORD를 채운다
docker compose up -d          # Neo4j, 127.0.0.1에서만 연다
uv sync --extra dev
uv run balancegraph fetch     # PR 토론과 게임 JSON을 raw/에 받는다(커밋하지 않음)
uv run balancegraph prepare   # 가공 표 runs/processed/
uv run balancegraph graph     # Neo4j 적재
uv run balancegraph rag build # 로컬 Ollama bge-m3 필요
uv run balancegraph timeline questions && uv run balancegraph qa make   # 문항(무료)
uv run balancegraph timeline check
uv run balancegraph qa run --system graph3 --cap 0.30   # 유료(Haiku). --cap이 비용 상한
uv run balancegraph qa score --system graph3
uv run pytest
```

- 3·4장 코드는 v2 경로(`changes_v2.jsonl`)를 읽는다. `BG_CHANGES=changes.jsonl`이면 v1 숫자를 다시 낸다.
- `prepare.build_v2()`가 v2 변경 표를 만든다.
- 전체 git 이력 대조(`timeline history`)는 `raw/history`에 sparse·blobless로 받은 master 이력(111MB)이 필요하다. 받는 방법은 3장에 있다.

## 이야기 순서

| 장 | 한 일 | 찾은 것 |
|---|---|---|
| [0장 기준선](docs/chapters/00-baseline.md) | PR 글 2,148조각을 bge-m3로 색인하고, 질문으로 PR을 찾는 힘을 쟀다 | test hit@5 0.814. 엔티티 이름이 글에 없으면 0.732 |
| [1장 정답 변경](docs/chapters/01-diff-gold.md) | 머지 전·후 JSON 전체를 객체 단위로 비교해 정답 변경을 만들었다(patch는 문맥이 모자라다) | 직접·비화장 변경 6,775행, copy-from으로 번진 변경 4,176행 |
| [1장 그래프](docs/chapters/01b-graph.md) | 온톨로지에 맞춰 Neo4j에 실었다 | 0.I에서 아이템 종류가 ITEM 하나로 합쳐져 같은 아이템이 버전마다 갈렸다. 키를 묶어 엔티티 49,901 → 40,802 |
| [2장 추출](docs/chapters/02-extraction.md) | diff를 보여 주지 않고 토론만으로 변경·이유·반대를 뽑았다. diff로 자동 채점 | dev에서 고르고 test 308건에서 한 번 쟀다. dev의 모델 순위가 test에서 사라졌다 |
| [이유 검수](docs/labeling.md) | LLM 판정자 2개와 사람 20문항 | 모델끼리 13/15 맞아도 사람과는 3~4/15. 모델끼리의 일치는 정확도가 아니다 |
| [3장 시간축](docs/chapters/03-time.md) | 값 사슬과 유효 기간, 릴리스 소속 판정, 어긋남 표본 추적, master 전체 git 이력 대조 | 위 "한눈에"의 릴리스·완전성 두 줄 |
| [4장 질의응답](docs/chapters/04-qa.md) | 벡터만 / text2cypher / 엔티티 잇기+값 이력 표(graph2) / 결과 모양+코드 답(graph3) | 위 표 |

## 온톨로지

```mermaid
graph LR
  CS[ChangeSet<br/>PR] -->|HAS_CHANGE| C[Change<br/>path, old, new<br/>valid_from, valid_to]
  C -->|ON| E[Entity<br/>item, monster, recipe...]
  C -->|NEXT_VALUE| C
  C -->|INHERITED_FROM| E
  CS -->|RELEASED_IN| V[Version 0.H / 0.I]
  CS -->|JUSTIFIED_BY| R[Rationale]
  CS -->|RAISED| O[Objection]
  E -->|COPY_FROM / MADE_OF / DROPS / CONTAINS / USES| E
  OC[OutsideChange<br/>git history] -->|ON| E
```

- `Change`는 (PR, 엔티티, 속성 경로) 하나다. 목록 원소는 위치 번호가 아니라 내용 키로 부른다(`entries[item=cutlass].prob`).
  번호로 부르면 원소 하나가 끼어도 이력이 갈라진다(3장).
- 시간은 두 가지다. master 머지 시각(`valid_from`/`valid_to`)과 실제 릴리스 포함(`RELEASED_IN`).
- Balance PR 밖의 값 변경은 `OutsideChange`로 따로 둔다. "밸런스 PR이 한 일"과 "실제 값 이력"을 나눠 물을 수 있다.
- 자세한 것: [ontology/schema.md](ontology/schema.md), 예시 질의 [ontology/queries.cypher](ontology/queries.cypher)

## 그래프+벡터 답하기 (graph3)

<img src="docs/img/graph3-flow.png" alt="graph3 흐름: 질문에서 엔티티 잇기, 값 이력 표, Text2Cypher, 벡터 검색 네 갈래로 맥락을 모아 Haiku가 답한다. 집합 답은 모델을 거치지 않고 쿼리 결과의 answer_uid 열로 코드가 정한다" width="100%">

쓰기 구문은 막고 READ 세션으로 돌린다. 관련 연구(Text2Cypher, CypherBench, CHESS, StructGPT, Zep/Graphiti 등)와의 비교는 [분석 문서](docs/notes/accuracy-plan.md)에 있다.

## 폴더 구조
| 폴더 | 무엇 |
|---|---|
| `src/balancegraph/` | `diff`(정답 변경), `prepare`(가공), `graph`(적재), `extract`·`link`·`score`(2장), `timeline`·`release`·`gaps`·`history`(3장), `rag`·`qa`·`time_qa`(0·4장) |
| `eval/` | 평가셋. PR 번호, 엔티티 id, 경로, 사람 라벨만 둔다 |
| `reports/` | 장마다 숫자의 출처인 JSON |
| `docs/chapters/` | 장별 기록(무엇을 했고, 무엇이 틀렸고, 어떻게 고쳤나) |
| `ontology/` | 스키마 설명과 예시 Cypher |
| `tests/` | `uv run pytest` |

## 한계
- 질문과 다단계 정답을 그래프에서 만들었다. 그래프가 틀리면 정답도 같이 틀린다.
- 답 모델은 하나(Haiku 5.5)이고, 문항마다 한 번만 답했다(temperature 0). v2 inherit을 다시 답할 때 graph2가 한 문항을 새로 틀린 것처럼 흔들림이 있다.
- 이유 검수는 검수자 1명, 20문항이다.
- 그래프가 아는 것은 Balance 라벨 PR 348건이다. 실제 값 변경의 약 1/4이 그 밖에 있다.

## 라이선스
- 코드는 MIT다([LICENSE](LICENSE)).
- 게임 데이터와 파생물은 CC BY-SA 3.0이다([NOTICE.md](NOTICE.md)).
- PR 토론 원문은 저장소에 넣지 않는다. `balancegraph fetch`로 다시 받는다.
