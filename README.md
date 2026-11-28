# balancegraph

[![ci](https://github.com/4uphwang/balancegraph/actions/workflows/ci.yml/badge.svg)](https://github.com/4uphwang/balancegraph/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue)
![Neo4j](https://img.shields.io/badge/Neo4j-5.26-008CC1)
![License](https://img.shields.io/badge/code-MIT-green)
![Data](https://img.shields.io/badge/data-CC%20BY--SA%203.0-lightgrey)

**게임 밸런스 패치의 "무엇을, 언제, 왜 바꿨나"를 지식 그래프로 만들고, LLM이 그 그래프에 물어 답하게 한 프로젝트입니다.**

라이브 게임을 운영하면 이런 질문이 자주 나옵니다.
- "이 무기 데미지는 언제, 왜 바뀌었나? 그 변경은 이번 라이브 빌드에 실렸나?"
- "이 재료로 만든 아이템 가운데 최근 밸런스 패치를 탄 것은?"

패치 토론과 데이터 테이블이 따로 있으면 사람이 둘을 맞춰 봐야 합니다. 이 프로젝트는 둘을 한 그래프로 묶고, LLM이 Cypher로 그래프에 물어 답하게 했습니다.
데이터는 오픈소스 게임 [Cataclysm: Dark Days Ahead](https://github.com/CleverRaven/Cataclysm-DDA)(CDDA)의 밸런스 PR 348건과 게임 데이터(JSON)입니다.
토론과 수치가 모두 공개되어 있어서, 답을 실제 diff로 채점할 수 있습니다.

같은 구조는 패치노트와 기획 데이터 테이블이 있는 라이브 게임에 그대로 옮길 수 있습니다.
PR은 패치나 빌드로, JSON diff는 데이터 테이블 변경 이력으로, 릴리스 브랜치는 라이브 빌드로 바꾸면 됩니다.

<img src="docs/img/demo.gif" alt="데모: 질문 → 엔티티 잇기 → Haiku가 쓴 Cypher → Neo4j 읽기 전용 실행 결과 → 답 → diff 정답으로 코드 채점. PR 직전 값 질문 하나와 몬스터 드롭 여러 단계 질문 하나" width="100%">

<sub>v5 문항 t001(PR 직전 값)과 m002(몬스터 → 드롭 그룹 → 아이템)의 실제 답 기록을 재생한 화면입니다. Cypher는 로컬 Neo4j에서 다시 실행한 결과입니다.
`BG_QSET=v5 uv run balancegraph demo t001 m002`, GIF는 `scripts/demo_gif.py`로 만듭니다.</sub>

## 결과 한눈에

### 처음 보는 125문항에서 정답률 0.976
설계와 검사를 모두 고정한 뒤 새로 만든 125문항(v5)에 Claude Haiku 5.5로 한 번 답하게 하고, 코드로 채점했습니다(LLM 판정 없음).

| 질문 유형 | 문항 | 정답률 |
|---|---|---|
| PR 직전 값 | 40 | 0.975 |
| 0.I 릴리스에 실렸나 | 40 | 1.0 |
| 몬스터 → 드롭 그룹 → 아이템 → 변경 | 15 | 0.933 |
| 부모 → copy-from 상속 자식 | 15 | 0.933 |
| 왜 바꿨나(PR 인용) | 15 | 1.0 |
| **전체** | **125** | **0.976** |

<sub>0.I: CDDA의 안정판 릴리스 이름입니다. copy-from: 게임 JSON의 상속(부모 값을 물려받음)입니다.</sub>

- **한 번 잰 숫자는 2~3문항 흔들립니다.** 다른 새 문항 두 묶음에서는 0.968(147문항, 3회 평균), 0.985(133문항)였습니다.
- **틀릴 바에는 "모름"으로 답하게 할 수 있습니다.** 같은 문항을 따로 두 번 답하게 해 답이 다르면 답하지 않게 하면, 97.6%를 답하고 그 답은 모두 맞았습니다.
  122문항이라 오답률이 약 2.5%보다 낮다는 것까지만 말할 수 있고, 비용은 두 배입니다.
- 거쳐 온 단계와 각 숫자가 "본 문항"인지는 아래 [개선 기록](#개선-기록)에 있습니다.

### 벡터 검색만 쓰는 RAG는 왜 못 하나
같은 답 모델로 벡터 검색(PR 토론 글 조각)만 주면 전체 0.08입니다(187문항, v5에서는 재지 않았습니다).
**값은 토론 글에 없기 때문입니다.** 토론은 바꾼 이유를 말할 뿐 바뀌기 전 값은 적지 않습니다. 벡터 검색은 정답 PR을 찾고도(29/40) 값은 1/40만 맞혔습니다.
질문과 정답을 변경 데이터에서 만들었으므로 이 비교는 그래프 쪽에 유리한 판입니다. 벡터가 강할 만한 "왜 바꿨나" 유형도 넣어 따로 봤습니다(벡터 0.60, 그래프 1.0).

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

- **벡터만**: 질문으로 PR 토론 글 조각 10개를 찾아(bge-m3) 답합니다.
- **graph2**: LLM이 Cypher를 써서 그래프에 묻습니다(Text2Cypher). 질문 속 엔티티를 먼저 찾아 잇고, 그 엔티티의 값 이력 표와 글 조각 5개를 함께 줍니다.
- **graph3**: 쿼리 결과를 "답 하나에 한 행"으로 받고, 집합 답은 모델이 옮겨 적지 않고 코드가 정합니다. 위 0.976은 graph3에 오답 규칙 셋을 더한 graph4입니다.

## 찾은 것 세 가지

1. **값은 토론 글에 없습니다.** 그래서 변경은 PR의 JSON diff로 만들고, 토론에서는 이유만 뽑아 붙였습니다.
   토론 글만으로 바뀐 엔티티를 뽑게 하면 재현율이 0.17에서 멈춥니다. 정답 엔티티의 이름이 글에 나오는 비율 자체가 12.6%입니다.
2. **머지와 릴리스는 다릅니다.** 안정판(0.I)이 갈라진 뒤 머지된 PR 170건은 바꾼 값의 3.2%만 그 릴리스에 있습니다.
   처음 만든 그래프는 이를 구분하지 않아 틀렸고, git 이력으로 확인해 고쳤습니다.
3. **Balance 라벨 PR만 모으면 값 이력의 74%입니다.** master 전체 git 이력과 맞춰 보니 나머지는 다른 PR에서 바뀌었습니다.
   그 바깥 변경을 그래프에 따로 실어, "몇 번 바뀌었나"를 실제 이력 기준으로 물으면 0.593 → 0.778이 됩니다.

<img src="docs/img/ontology.png" alt="온톨로지: ChangeSet(PR)이 Change를 갖고 Change는 Entity에 걸린다. Change는 유효 기간과 NEXT_VALUE로 시간을 잇고, Rationale·Objection은 LLM이 토론에서 뽑은 것, OutsideChange는 master git 이력에서 찾은 바깥 변경이다" width="100%">

## 설계 판단

| 판단 | 이유 |
|---|---|
| 정답을 토론이 아니라 JSON diff로 만들었습니다 | 토론에는 값이 없고, diff는 사람 라벨 없이 채점할 수 있는 정답입니다 |
| 목록 원소를 위치 번호가 아니라 내용 키로 불렀습니다(`entries[item=cutlass].prob`) | 번호로 부르면 원소 하나만 끼어도 같은 값의 이력이 갈라집니다(3장) |
| 모델끼리의 일치를 정확도로 쓰지 않았습니다 | LLM 판정자 둘은 13/15로 맞았지만, 사람과 맞춰 보니 3~5/15였습니다 |
| 집합 답은 모델이 옮겨 적지 않고 쿼리 결과에서 코드가 정합니다 | 첫 200문항 오답 36개 가운데 7개가, 쿼리 결과에는 정답이 다 있는데 모델이 목록을 옮기며 빼거나 더한 것이었습니다([분석](docs/notes/accuracy-plan.md)) |
| 고칠 때 본 문항과 잴 때 쓰는 문항을 나누고, 고칠 때마다 새 문항을 만들었습니다 | 본 문항에서 0.984였던 검사가 새 문항에서는 +0.007에 그치는 것처럼, 본 문항의 숫자는 부풀기 때문입니다 |

## 목차
- [개선 기록](#개선-기록)
- [예시: 같은 질문, 두 방식](#예시-같은-질문-두-방식)
- [어떻게 답하나](#어떻게-답하나)
- [자세한 발견](#자세한-발견)
- [이야기 순서](#이야기-순서)
- [온톨로지 설계](#온톨로지-설계)
- [요구 사항](#요구-사항)
- [빠른 시작](#빠른-시작)
- [폴더 구조](#폴더-구조)
- [한계](#한계)
- [라이선스](#라이선스)

## 개선 기록
오답을 보고 고칠 때마다 seed를 바꾸고 앞에서 쓴 문항을 뺀 새 문항을 만들어 다시 쟀습니다. "본 문항"은 그 숫자를 낸 규칙을 만들 때 오답을 본 문항입니다.

| 단계 | 문항 | 결과 | 본 문항인가 | 자세히 |
|---|---|---|---|---|
| graph3 (첫 200문항 오답 36개로 고침) | v2 187 | 0.952 | 아니요 | [4장](docs/chapters/04-qa.md) |
| graph4 (v2 오답 9개로 규칙 셋 더함) | v3 147 | 3회 평균 0.968 (graph3 2회 0.956) | 아니요 | [4장](docs/chapters/04-qa.md#같은-문항을-여러-번-흔들림-빈-결과-재질의-모르면-답하지-않기v3-2026-11-29) |
| 답·근거 대조로 맞지 않으면 답하지 않기 | v3 147 | 3회 평균 답한 비율 0.968, 정답 0.984 | 예 | [4장](docs/chapters/04-qa.md#같은-문항을-여러-번-흔들림-빈-결과-재질의-모르면-답하지-않기v3-2026-11-29) |
| graph4 | v4 133 | 0.985 (첫 실행 0.940은 드롭 질문 문장이 잘못 나간 평가 코드 버그) | 아니요 | [4장](docs/chapters/04-qa.md#한-번도-보지-않은-문항으로-다시-v4-133문항2026-11-29) |
| graph4, 모든 검사 고정 뒤 | v5 125 | 0.976. 대조 검사를 더하면 답한 비율 0.96, 정답 0.983 | 아니요 | [4장](docs/chapters/04-qa.md#검사까지-다-만든-뒤-한-번만-v5-125문항2026-11-29) |
| 두 번 답해 다르면 답하지 않기 | v5 125 | 답한 비율 0.976, 정답 1.0 | 아니요 | [4장](docs/chapters/04-qa.md#좁은-쿼리-오답-잡기-두-번-답해-다르면-답하지-않기자기일치-2026-11-29) |
| 바뀐 횟수를 master 전체 이력으로 묻기(graph4m) | v2·v3 history 27 | 실제 이력 기준 0.593 → 0.778 | 묻는 대상이 달라 아니요 | [4장](docs/chapters/04-qa.md#실제-이력으로-묻고-답하기-graph4m2026-11-29) |

- 해 보고 버린 것도 남겼습니다. 빈 결과면 쿼리를 다시 쓰게 한 graph5는 graph4와 차이가 없었습니다(3회 평균 0.971 대 0.968).
- 새 문항 후보는 거의 바닥났습니다. 재료, 바뀐 횟수, 날짜 기준 값 문항은 v5에서 0개입니다.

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

## 자세한 발견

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
| [4장 질의응답](docs/chapters/04-qa.md) | 벡터만 / Text2Cypher / graph2~graph4 비교, 오답 분석, 새 문항으로 다시 재기, 모르면 답하지 않기 | 위 결과와 개선 기록과 같습니다 |

## 온톨로지 설계
그림은 [찾은 것 세 가지](#찾은-것-세-가지) 아래에 있습니다.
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
- OpenRouter API 키. 추출(2장)과 답하기(4장)에만 쓰며 비용이 듭니다. 실행마다 `--cap`으로 상한을 걸고, 비용은 장마다 적었습니다(4장 전체 약 $2.75).
- (선택) 전체 git 이력 대조(3장)에는 git 2.50 이상(`git backfill`)과 디스크 약 111MB가 더 필요합니다.

## 빠른 시작

**API 없이 결과표만 다시 내기.** 커밋된 답 기록(`results/qa/`)과 정답 표(`eval/gold_*.json`)로 채점합니다. Neo4j·API 키·데이터 수집이 필요 없습니다.

```bash
uv sync --extra dev
uv run balancegraph qa score --system graph3 --offline   # 187문항, 전체 0.952
BG_QSET=v5 uv run balancegraph qa score --system graph4 --offline --partner graph4-r2   # v5 0.976, 자기일치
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
- 답 모델은 하나(Haiku 5.5)입니다. temperature 0이어도 다시 답하면 2~3문항이 바뀝니다. 여러 번 잰 것은 v3(3회)와 v5(2회)뿐입니다.
- 질의응답 문항은 정해진 틀의 영어 질문입니다. 사람 말투나 한국어 질문으로는 검색(0장 이어서)만 쟀습니다.
- 이유 검수는 검수자 1명, 20문항입니다.
- 그래프가 아는 것은 Balance 라벨 PR 348건입니다. 실제 값 변경의 약 1/4이 그 밖에 있습니다.

## 라이선스
- 코드는 MIT입니다([LICENSE](LICENSE)).
- 게임 데이터와 파생물은 CC BY-SA 3.0입니다([NOTICE.md](NOTICE.md)).
- PR 토론 원문은 저장소에 넣지 않습니다. `balancegraph fetch`로 다시 받을 수 있습니다.
