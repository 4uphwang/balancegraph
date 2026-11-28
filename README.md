# balancegraph

[![ci](https://github.com/4uphwang/balancegraph/actions/workflows/ci.yml/badge.svg)](https://github.com/4uphwang/balancegraph/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue)
![Neo4j](https://img.shields.io/badge/Neo4j-5.26-008CC1)
![License](https://img.shields.io/badge/code-MIT-green)
![Data](https://img.shields.io/badge/data-CC%20BY--SA%203.0-lightgrey)

**게임 밸런스 패치 토론에서 "무엇을, 왜, 언제 바꿨나"를 지식 그래프로 만들고, 벡터 검색만 쓰는 RAG와 정확도를 비교한 프로젝트입니다.**

오픈소스 게임 [Cataclysm: Dark Days Ahead](https://github.com/CleverRaven/Cataclysm-DDA)(CDDA)의 밸런스 PR 348건과 게임 데이터(JSON)를 사용했습니다.
이 게임은 밸런스 토론(PR)과 수치 데이터(JSON)가 모두 공개되어 있어서, 추출 결과를 실제 diff로 채점할 수 있습니다.

2026년 11월 27~28일 이틀 동안 집중해서 만든 실험입니다. 짧은 기간이라도 dev/test 분리, 사람 검증, 오답 분석, 재현 테스트까지 갖추는 것을 목표로 했습니다.

## 핵심

### 정확도: 벡터 검색만 0.08 → 그래프+벡터 0.952
새로 만든 187문항, 같은 답 모델(Claude Haiku 5.5), 코드 채점

1. **값은 토론 글에 없습니다.** 토론은 바꾼 *이유*를 말할 뿐, 바뀌기 전 *값*은 적지 않습니다.
   - 벡터 검색은 정답 PR을 찾고도 값을 답하지 못했습니다(29/40 찾음, 1/40 맞힘).
   - 그래서 PR의 JSON diff로 변경 그래프를 만들고, 토론에서는 이유만 뽑아 붙였습니다.
2. **머지와 릴리스는 다릅니다.** 변경이 master에 들어가도 릴리스에는 실리지 않을 수 있습니다.
   - 안정판(0.I)이 갈라진 뒤 머지된 PR 170건은 바꾼 값의 3.2%만 그 릴리스에 있습니다.
   - 처음 만든 그래프는 이를 구분하지 않아 틀렸고, git 이력으로 확인해 고쳤습니다.
3. **숫자를 의심하는 쪽으로 쟀습니다.**
   - 고칠 때 본 문항과 잴 때 쓴 문항을 나눴습니다.
   - 모델끼리의 일치를 정확도로 쓰지 않았습니다(사람과 맞춰 보니 3~5/15).
   - 수집한 데이터의 한계도 실제 git 이력으로 쟀습니다. 실제 값 변경의 74%만 담고 있습니다.

<img src="docs/img/ontology.png" alt="온톨로지: ChangeSet(PR)이 Change를 갖고 Change는 Entity에 걸린다. Change는 유효 기간과 NEXT_VALUE로 시간을 잇고, Rationale·Objection은 LLM이 토론에서 뽑은 것, OutsideChange는 master git 이력에서 찾은 바깥 변경이다" width="100%">

## 목차
- [결과](#결과)
- [예시: 같은 질문, 두 방식](#예시-같은-질문-두-방식)
- [어떻게 답하나](#어떻게-답하나)
- [찾은 것](#찾은-것)
- [이야기 순서](#이야기-순서)
- [온톨로지 설계](#온톨로지-설계)
- [요구 사항](#요구-사항)
- [빠른 시작](#빠른-시작)
- [폴더 구조](#폴더-구조)
- [한계](#한계)
- [라이선스](#라이선스)

## 결과

세 방식에 같은 질문을 주고, 같은 답 모델로 답하게 했습니다. 채점은 모두 코드로 했습니다.

| 방식 | 하는 일 |
|---|---|
| **벡터만** | 질문으로 PR 토론 글 조각 10개를 찾아(bge-m3) 답합니다 |
| **graph2** | LLM이 Cypher를 써서 그래프에 묻습니다(Text2Cypher). 질문 속 엔티티를 먼저 잇고, 그 엔티티의 값 이력 표와 글 조각 5개를 함께 줍니다 |
| **graph3** | graph2에 두 가지를 더했습니다. 쿼리 결과를 "답 하나에 한 행"으로 받고, 집합 답은 모델이 옮겨 적지 않고 코드가 정합니다 |

| 질문 유형 | 문항 | 벡터만 | graph2 | graph3 |
|---|---|---|---|---|
| PR 직전 값 | 40 | 0.075 | 0.975 | 0.975 |
| 날짜 기준 값 | 27 | 0.037 | 0.963 | 0.963 |
| 바뀐 횟수·PR | 20 | 0.05 | 0.95 | 0.95 |
| 0.I 릴리스에 실렸나 | 40 | 0.0 | 1.0 | 1.0 |
| 재료 → 아이템 → 변경 | 15 | 0.067 | 0.733 | **1.0** |
| 몬스터 → 드롭 그룹 → 아이템 → 변경 | 15 | 0.0 | 0.60 | **0.867** |
| 부모 → copy-from 상속 자식 | 15 | 0.0 | 0.60 | **0.733** |
| 왜 바꿨나(PR 인용) | 15 | 0.60 | 1.0 | 1.0 |
| **전체** | **187** | **0.08** | **0.898** | **0.952** |

<sub>0.I: CDDA의 안정판 릴리스 이름입니다. copy-from: 게임 JSON의 상속(부모 값을 물려받음)입니다.</sub>

**이 숫자를 읽을 때**
- **판이 그래프 쪽으로 기울어 있습니다.** 질문과 정답을 변경 데이터에서 만들었기 때문입니다. 그래서 유형마다 따로 봅니다.
  벡터가 강할 만한 "왜" 유형도 넣었습니다.
- **고칠 때 보지 않은 문항입니다.** 첫 200문항의 오답 36개를 분석해 고친 뒤([분석](docs/notes/accuracy-plan.md)), seed를 바꿔 새로 만든 문항으로 쟀습니다.
- **오른 몫의 대부분은 데이터 수리입니다.**
  - 첫 200문항에서 graph2는 0.82였습니다.
  - 목록 경로와 평가셋을 고치자, 새 문항에서 graph2도 0.898이 됐습니다.
  - graph3가 더한 몫은 여러 단계 질문입니다(평균 0.644 → 0.867).
- **남은 오답 9개를 고친 graph4는 0.973입니다.** 이 187문항은 오답을 본 문항이라, 다시 새로 만든 147문항에서 graph3와 같이 쟀습니다(graph3 0.952 → graph4 0.973, 차이 3문항). [4장](docs/chapters/04-qa.md#오답을-고친-graph4-다시-새로-만든-147문항v3-2026-11-28)
  같은 문항을 여러 번 답하게 하면 실행마다 2문항까지 흔들려서, 평균으로는 graph3 0.956(2회), graph4 0.968(3회)입니다. 매번 틀린 문항은 5개에서 2개로 줄었습니다. [4장](docs/chapters/04-qa.md#같은-문항을-여러-번-흔들림-빈-결과-재질의-모르면-답하지-않기v3-2026-11-29)
  답과 근거 행을 코드로 대조해 맞지 않으면 답하지 않게 하면, 답한 비율 약 0.975에서 답한 것 중 정답이 0.968 → 0.984입니다(대조 규칙도 본 문항에서 만들었습니다).
  **그 뒤 한 번도 보지 않은 133문항(v4)에서 graph4는 0.985입니다.** 첫 실행은 0.940이었는데, 드롭 질문이 고치기 전 모호한 문장으로 나간 평가 코드 버그였습니다. 드롭 15문항만 고친 문장으로 다시 답하게 했습니다. 대조 검사를 더하면 답한 비율 0.947에서 답한 것 중 정답이 0.992입니다(번호 검사는 v4 오답을 보고 더했습니다). [4장](docs/chapters/04-qa.md#한-번도-보지-않은-문항으로-다시-v4-133문항2026-11-29)
  **모든 검사를 고정한 뒤 만든 125문항(v5)에서 graph4는 0.976이고, 대조 검사를 더하면 답한 비율 0.96에서 정답 0.983입니다.** 대조 검사의 몫(+0.007)은 본 문항에서보다 작았습니다. [4장](docs/chapters/04-qa.md#검사까지-다-만든-뒤-한-번만-v5-125문항2026-11-29)
  **같은 문항을 따로 두 번 답하게 해 답이 다르면 답하지 않으면, v5에서 답한 비율 0.976에 답한 것 중 정답 1.0입니다.** 두 답이 다른 문항이 정확히 첫 실행의 오답 3개였습니다(비용 2배, 122문항이라 오답률 약 2.5% 미만까지만 말할 수 있습니다). [4장](docs/chapters/04-qa.md#좁은-쿼리-오답-잡기-두-번-답해-다르면-답하지-않기자기일치-2026-11-29)
- **실제 git 이력으로 채점하면 낮아집니다.** "바뀐 횟수·PR"은 0.60이 됩니다. 수집한 PR 밖의 변경을 그래프가 모르기 때문입니다.
  질문에 "master 전체 이력에서"를 밝히고 그래프의 바깥 변경(OutsideChange)도 읽게 하면(graph4m), 같은 27문항에서 0.593 → 0.778입니다. [4장](docs/chapters/04-qa.md#실제-이력으로-묻고-답하기-graph4m2026-11-29)

## 예시: 같은 질문, 두 방식
4장에서 실제로 나온 기록입니다. 답 글은 줄였습니다.

**날짜 기준 값** · *"2024-08-29에 mini diving flashlight의 기본 탄창은 무엇이었나?"*

| | 답 | 채점 |
|---|---|---|
| 벡터만 | "그날 값은 글에 없다. #76029에 medium_battery_cell이 나오지만 이 손전등 것인지 모르겠다" | 오답 |
| graph3 | `light_battery_cell`. 2024-09-01 #76029에서 medium_battery_cell로 바뀌었다 | 정답 |

벡터 쪽은 값을 바꾼 PR까지는 찾았지만, 바뀌기 전 값은 글에 없습니다. graph3는 변경의 유효 기간(`valid_from`)으로 그날 값을 고릅니다.

**여러 단계** · *"몬스터 mon_feral_labsecurity_flashlight가 떨어뜨리는 아이템 가운데 밸런스 PR에서 바뀐 것은?"*

graph3가 쓴 Cypher입니다. 엔티티 잇기가 몬스터 uid를 먼저 찾아 줍니다.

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
| 벡터만 | "드롭 그룹 정보가 글에 없다"(기권) | 오답 |
| graph3 | `answer_uid` 열에서 코드가 정한 4개: heavy_flashlight, glasses_bifocal, glasses_reading, technician_pants_gray | 정답 |

## 어떻게 답하나

<img src="docs/img/graph3-flow.png" alt="graph3 흐름: 질문에서 엔티티 잇기, 값 이력 표, Text2Cypher, 벡터 검색 네 갈래로 맥락을 모아 Haiku가 답한다. 집합 답은 모델을 거치지 않고 쿼리 결과의 answer_uid 열로 코드가 정한다" width="100%">

- Cypher는 읽기 전용입니다. 쓰기 구문은 막고, READ 세션으로 실행합니다.
- 관련 연구와 이 설계를 비교한 내용은 [분석 문서](docs/notes/accuracy-plan.md)에 있습니다. Text2Cypher, CypherBench, CHESS, StructGPT, Zep/Graphiti 등을 다룹니다.

## 찾은 것

<img src="docs/img/release-timeline.png" alt="머지된 변경, 릴리스에는 얼마나 실렸나. master와 0.H·0.I 브랜치 시간축. 0.I가 갈라지기 전 머지된 178건은 대부분 0.I에 실렸고, 갈라진 뒤 머지된 170건은 바꾼 값의 3.2%만 0.I에 있다" width="100%">

| 물음 | 답 | 자세히 |
|---|---|---|
| 토론 글만으로 "무엇이 바뀌었나"를 뽑을 수 있나 | **거의 못 합니다.** 엔티티 재현율 0.12입니다. 정답 엔티티의 이름이 글에 나오는 비율은 12.6%입니다. 링커와 후보 목록으로 다듬어도 재현율 0.17, F1 0.198 → 0.251에서 멈춥니다 | [2장](docs/chapters/02-extraction.md) |
| "왜 바꿨나"는 뽑을 수 있나 | **근거는 맞습니다.** 뽑은 이유가 글에 있다는 데 사람과 13~15/15 일치합니다. 7가지로 나눈 분류는 3~5/15라 성능으로 쓰지 않습니다 | [검수](docs/labeling.md) |
| 질문으로 그 변경을 한 PR을 1위로 찾나 | **그래프를 쓰면 대부분 찾습니다.** 틀·영어·한국어 질문 평균 hit@1이 벡터만 0.506, 글만 다듬어 0.611, 그래프로 0.872입니다(test 1,293문항). 한국어 질문은 0.397 → 0.796입니다 | [0장 이어서](docs/chapters/00b-search.md) |
| 머지된 변경은 모두 릴리스에 실렸나 | **아닙니다.** 위 그림과 같습니다. 그래프의 `RELEASED_IN`을 348건에서 실제 182건으로 고쳤습니다 | [3장](docs/chapters/03-time.md) |
| Balance 라벨 PR만 모으면 값 이력이 완전한가 | **아닙니다.** master 전체 git 이력과 맞추면 실제 값 변경의 74%만 담습니다. 모은 변경 자체는 이력과 99.3% 맞습니다 | [3장](docs/chapters/03-time.md) |

## 이야기 순서
장마다 무엇을 했고, 무엇이 틀렸고, 어떻게 고쳤는지 기록했습니다.

| 장 | 한 일 | 찾은 것 |
|---|---|---|
| [0장 기준선](docs/chapters/00-baseline.md) | PR 글 2,148조각을 벡터로 색인하고, 질문으로 PR을 찾는 힘을 쟀습니다 | 찾기는 됩니다(hit@5 0.814) |
| [0장 이어서: 검색 올리기](docs/chapters/00b-search.md) | 로컬 모델만으로 PR 찾기 hit@1을 올렸습니다. 사람 말투 영어·한국어 질문도 따로 쟀습니다 | 평균 hit@1 0.506 → 글만 0.611, 그래프 0.872 |
| [1장 정답 변경](docs/chapters/01-diff-gold.md) | PR 머지 전·후 JSON을 객체 단위로 비교해 정답 변경을 만들었습니다 | 직접 변경 6,775행, 상속으로 번진 변경 4,176행 |
| [1장 그래프](docs/chapters/01b-graph.md) | 온톨로지에 맞춰 Neo4j에 실었습니다 | 버전마다 아이템 종류 이름이 달라 같은 아이템이 갈렸습니다. 키를 묶어 고쳤습니다 |
| [2장 추출](docs/chapters/02-extraction.md) | diff를 숨기고 토론만으로 변경·이유·반대를 뽑아 diff로 채점했습니다 | 정보가 글에 없습니다. 작은 dev 셋의 모델 순위는 test에서 사라졌습니다 |
| [이유 검수](docs/labeling.md) | LLM 판정자 2개를 사람 20문항으로 검증했습니다 | 모델끼리 13/15 맞아도 사람과는 3~4/15입니다 |
| [3장 시간축](docs/chapters/03-time.md) | 값의 유효 기간, 릴리스 소속, master 전체 git 이력 대조 | 머지 ≠ 릴리스. 수집 범위는 74%입니다 |
| [4장 질의응답](docs/chapters/04-qa.md) | 벡터만 / Text2Cypher / graph2 / graph3 비교와 오답 분석 | 위 결과와 같습니다 |

## 온톨로지 설계
그림은 [핵심](#핵심) 아래에 있습니다.
- 노드는 세 묶음입니다.
  - 게임 데이터: `Entity`
  - 토론: `ChangeSet`, `Rationale`, `Objection`
  - 변경·시간: `Change`, `Version`, `OutsideChange`
- 관계도 두 종류로 나눴습니다.
  - diff·JSON에서 계산한 관계(실선): 정답으로 쓸 수 있습니다.
  - LLM이 토론에서 뽑은 관계(점선): 아직 검수 전입니다.
- `Change`는 (PR, 엔티티, 속성 경로) 하나입니다. 목록 원소는 위치 번호가 아니라 내용 키로 부릅니다(`entries[item=cutlass].prob`).
  번호로 부르면 원소 하나만 끼어도 이력이 갈라집니다(3장).
- 시간은 master 머지 시각(`valid_from`/`valid_to`)과 실제 릴리스 소속(`RELEASED_IN`) 두 가지입니다.
- 수집한 PR 밖의 값 변경은 `OutsideChange`로 따로 둡니다. "밸런스 PR이 한 일"과 "실제 값 이력"을 나눠 물을 수 있습니다.
- 자세한 내용: [ontology/schema.md](ontology/schema.md), 예시 질의 [ontology/queries.cypher](ontology/queries.cypher)

## 요구 사항
- Python 3.12~3.13, [uv](https://docs.astral.sh/uv/)
- Docker(Neo4j 5.26 Community)
- [Ollama](https://ollama.com/)와 `bge-m3` 모델(벡터 색인용, 로컬이라 무료)
- GitHub 토큰(PR·파일 받기, 읽기 권한)
- OpenRouter API 키. 추출(2장)과 답하기(4장)에만 쓰며 비용이 듭니다. 실행마다 `--cap`으로 상한을 겁니다. 이 저장소의 실험 전체에 약 $2.5가 들었습니다.
- (선택) 전체 git 이력 대조(3장)에는 git 2.50 이상(`git backfill`)과 디스크 약 111MB가 더 필요합니다.

## 빠른 시작

**API 없이 결과표만 다시 내기.** 커밋된 답 기록(`results/qa/`)과 정답 표(`eval/gold_*.json`)로 채점합니다. Neo4j·API 키·데이터 수집이 필요 없습니다.

```bash
uv sync --extra dev
uv run balancegraph qa score --system graph3 --offline   # 전체 0.952
uv run pytest                                            # 결과표 숫자 재현 테스트 포함
```

**처음부터 전부 다시 만들기.**

```bash
cp .env.example .env          # GITHUB_TOKEN(읽기), OPENROUTER_API_KEY, NEO4J_PASSWORD를 채운다
docker compose up -d          # Neo4j, 127.0.0.1에서만 연다
uv sync --extra dev
uv run balancegraph fetch     # PR 토론과 게임 JSON을 raw/에 받는다(커밋하지 않음)
uv run balancegraph prepare   # 가공 표 runs/processed/
uv run balancegraph graph     # Neo4j 적재
uv run balancegraph rag build # 로컬 Ollama bge-m3 필요
uv run balancegraph timeline questions && uv run balancegraph qa make   # 문항(무료)
uv run balancegraph qa run --system graph3 --cap 0.30   # 유료(Haiku). --cap이 비용 상한
uv run balancegraph qa score --system graph3
uv run pytest
```

- 3·4장 코드는 v2 변경 표(`changes_v2.jsonl`, `prepare.build_v2()`)를 읽습니다. `BG_CHANGES=changes.jsonl`로 실행하면 첫 판 숫자를 다시 낼 수 있습니다.
- 전체 git 이력 대조(`timeline history`)에는 `raw/history`에 받은 master 이력이 필요합니다. 받는 방법은 3장에 있습니다.

## 폴더 구조
| 폴더 | 내용 |
|---|---|
| `src/balancegraph/` | `diff`(정답 변경), `prepare`(가공), `graph`(적재), `extract`·`link`·`score`(2장), `timeline`·`release`·`gaps`·`history`(3장), `rag`·`search`·`qa`·`time_qa`(0·4장) |
| `eval/` | 평가셋. PR 번호, 엔티티 id, 경로, 사람 라벨만 둡니다 |
| `reports/` | 모든 숫자의 출처인 JSON |
| `results/qa/` | 4장 답 기록(채점에 필요한 값·id·PR 번호만) |
| `docs/chapters/` | 장별 기록 |
| `ontology/` | 스키마 설명과 예시 Cypher |
| `tests/` | `uv run pytest` |

## 한계
- 질문과 여러 단계 정답을 그래프에서 만들었습니다. 그래프가 틀리면 정답도 같이 틀립니다.
- 답 모델은 하나(Haiku 5.5)이고, 문항마다 한 번만 답했습니다(temperature 0). 다시 답하면 한두 문항이 바뀌는 흔들림이 있습니다.
- 이유 검수는 검수자 1명, 20문항입니다.
- 그래프가 아는 것은 Balance 라벨 PR 348건입니다. 실제 값 변경의 약 1/4이 그 밖에 있습니다.

## 라이선스
- 코드는 MIT입니다([LICENSE](LICENSE)).
- 게임 데이터와 파생물은 CC BY-SA 3.0입니다([NOTICE.md](NOTICE.md)).
- PR 토론 원문은 저장소에 넣지 않습니다. `balancegraph fetch`로 다시 받을 수 있습니다.
