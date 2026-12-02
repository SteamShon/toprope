# 작업 로그

Link: none (enabler). 파트타임으로 따라오는 연구자와, 세션마다 처음부터 시작하는 에이전트가
**맨 위 항목 하나만 읽고** 어디까지 왔는지 알게 하려는 기록이에요.

- **읽는 법:**
  - 맨 위 항목의 **당신이 할 일**과 **진행 중**이 지금 상태예요.
  - 상세한 현재 상태는 [`docs/STATUS.md`](../../docs/STATUS.md)가 정본이에요.
  - 결정의 이유는 ADR, 변경 내용은 PR에 있어요.
- **쓰는 법 (`AGENTS.md`, "Progress"):**
  - `develop`으로 가는 PR은 그날 항목을 추가하거나 고쳐요. umbrella라면 umbrella의 PR이 그렇게 해요.
  - 아니면 PR 설명에 `worklog: no change - <이유>`를 적어요.
  - CI(`status` workflow)가 이걸 확인해요.
- **항목 형식:** 날짜, **끝난 것**(PR), **결정**(ADR), **알아둘 것**, **진행 중**, **당신이 할 일**.
- **최신이 위로 와요.** 지난 항목은 그 날짜 기준이라 고치지 않아요.

---

## 2026-12-02

**끝난 것 (develop):**
- **#311 모든 팀의 승인과 집합 단위 작업 (ADR-0066)이 develop에 들어갔어요.** 하위 PR은 #312–#316이에요. #316은 하네스가 reservation이 막는 경우를 거절로 기대하게 고쳤어요. 막힌 케이스는 아무도 잡지 않은 상태로도 한 번 더 돌려서, 그 셀 자체도 계속 검사해요.
- **umbrella 히스토리에서 비공개 이름을 지웠어요(연구자 요청).** STATUS에 한 줄로 남아 있던 이름이에요. 하위 PR #312–#314의 PR 참조에는 아직 남아 있고, 이건 GitHub 지원팀만 지울 수 있어요.

- **릴리스 `v0.3.0`이 나왔어요 (#318).** 태그를 발행했고, 리포 밖에서 설치해 동작을 확인했어요.
- **TLC가 "부분 검사"를 통과로 보고하지 않게 고쳤어요 (이 PR).** 모델에서 빠진 action이나 operation이 어떤 불변식이 읽는 객체를 바꿀 수 있으면, 결과는 `checked in part`이고 통과가 아니에요. 어느 불변식이 무엇 때문에 그런지도 적어요. 비공개 atlas 브랜치의 생성 선언이 이걸 드러냈어요. fan-out만으로 움직이는 선언에서, 일부러 깨뜨린 버전까지 "통과"였어요. 같이 고친 것: 모델링되는 이동이 하나도 없을 때 TLC가 모듈을 거부하던 문제예요(`Next == UNCHANGED vars`).

- **TLC가 fan-out 단계를 모델링해요 (다음 PR).** 탐색기처럼 항목 하나하나가 이동이고, 순서는 world 객체를 선언한 순서(저장소 순서)예요. 비공개 atlas 브랜치의 생성 선언에서 TLC가 탐색기 깊이(9)를 넘는 23단계짜리 반례를 찾았어요. 선언 쪽 불변식이 너무 엄격했던 거라, atlas 생성기에서 고쳐요.

- **TLC 빈틈 두 개 (다음 PR).**
  - 한 번도 실행되지 않은 이동이 있으면 `checked, but never took …`로 보고하고, 통과가 아니에요. TLC의 coverage 보고를 읽어요. 이 리포가 CI에서 TLC로 검사하는 선언들에는 그런 이동이 없어요.
  - 선언된 world가 시작부터 불변식을 어기면(drift), `broken at the start (<객체> already breaks <불변식>)`로 보고해요. 전에는 "model mismatch"였어요.
- **릴리스 `v0.3.1` 준비 (이 정리 PR):** #319–#321을 담아요. `closes.yaml`에 `tla:fan-out`을 적어서, fan-out을 "모델에서 빠짐"으로 기록해 둔 리포는 우회 방법을 지워도 된다는 안내를 받아요.

**진행 중 (이전):** 릴리스 `v0.3.0`.
- 이 정리 PR: 버전 `0.3.0`, STATUS 정리(`Cleaned for release: v0.3.0`), `closes.yaml`에 `schema:actions.approvals`를 적었어요. 그래서 승인을 "아직 안 만듦"으로 기록해 둔 리포는 우회 방법을 지워도 된다는 안내를 받아요.
- 이게 머지되면 release PR(develop → `main`)을 올려요.

**알아둘 것:**
- **TLC는 선언 전체를 한 번에 돌리면 끝나지 않아요.** 비공개 선언으로 확인했어요. 불변식마다 영향을 주는 부분만 잘라서 돌리니, 조각마다 몇 초 만에 끝났어요. 이 조각 내기와, 계속 증가하는 필드의 상한은 Toprope에 넣을 후보로 STATUS *Next* 3번에 적었어요.
- **atlas(도메인)와 Toprope(프레임워크)의 경계:** "광고"라는 말을 빼도 쓸 수 있는 툴은 Toprope에, 광고 지식이 필요한 툴은 atlas에 둬요. 의존은 Toprope ← atlas ← overlay, 한 방향이에요.

**당신이 할 일:**
1. 정리 PR과 release PR을 머지해요. 그다음 태그 발행 링크를 드리면 `v0.3.0`을 발행해요.
2. `tla`와 `cla`를 required check로 지정해요.
3. 전날 항목의 2–6번은 그대로예요: 레지스트리 스펙 정제본, M2 ADR, ADR-0049 F2, ADR-0051 §4–5, CLA 본문.

## 2026-12-01

**끝난 것 (develop):**
- **#311 모든 팀의 승인과 집합 단위 작업 (ADR-0066):** 이 항목은 이 umbrella와 함께 들어가요.
  - #312 하네스가 모든 action을 돌려요. matrix가 없는 객체의 action에도 케이스가 생기고, 문자열 후보에 역할 이름과 world의 문자열이 들어가요. 계획할 때 `referrers()`도 읽어요.
  - #313 승인(`approvals`): `from_each`(역할마다 한 명), `count`+`from_role`, `within`. 다 모이기 전의 호출은 `pending`이고 객체를 바꾸지 않아요. 한 사람은 한 번만 세고, 에이전트의 승인은 그 주인의 것이에요. 객체가 바뀌면 승인은 처음부터예요.
  - #314 fan-out 단계: `for_each`와 `from`. 단계에 이르렀을 때 집합을 읽고, 항목마다 키(`op:<run>:<k>:<item>`)가 달라서 재개해도 두 번 쓰지 않아요.
  - #315 `examples/recall/` 예제. 이 예제가 하네스의 빈틈 하나를 찾았어요. 케이스가 돌던 복사본을 가리키는 객체가 없었는데, 이제 함께 복사해요.
- **#310 릴리스 `v0.2.0`:** `main`에 merge commit으로 들어갔고, 태그와 GitHub 릴리스도 올렸어요(연구자). #309가 그 전에 STATUS를 정리했어요.
- **#308 Apache-2.0과 CLA (ADR-0065).**
- **#305 작업 로그(이 파일)와 그 검사.** develop으로 가는 PR은 이 로그에 항목을 남기거나, `worklog: no change - <이유>`를 적어요. 에이전트는 세션을 시작하면 이 로그 맨 위와 STATUS부터 읽어요.
- **#300 kinetic 온톨로지 검증과 플랫폼 연동 (ADR-0064):** 이 항목은 이 umbrella와 함께 들어가요.
  - #301 `docs/ontology-terms.md`: Palantir의 semantic·kinetic 두 층과 W3C 용어로 Toprope을 설명해요. README 첫머리도 고쳤어요.
  - #302 `toprope-verify`: 버전이 붙은 JSON 리포트 하나를 내고, 형태는 `schema/verify-report.v1.schema.json`으로 정해져 있어요. 같은 검증이 MCP `verify` 도구로도 열려 있어요.
  - #303 `osdk` 가져오기: OSDK `OntologyFullMetadata`를 초안으로 만들어요. submission criteria처럼 메타데이터에 없는 것은 질문으로 남겨요.
  - #304 `linkml`·`shacl` 가져오기와 `toprope-export linkml`: 내보낼 때 잃는 것을 줄마다 보여줘요.
- **#307 의존성으로 쓸 수 있게 준비:** 다른 리포가 Toprope 릴리스를 git 태그로 가져다 써요.
  - 버전은 `0.2.0`이에요.
  - `package` CI가 휠을 만들고, 리포 밖에 설치해서 명령을 실행해 봐요.
  - README에 "Use it from your own repository" 절을 추가했어요.
  - Toprope 자체 리포에서 설치한 것은 이제 `local-patch`로 잡지 않아요.

**알아둘 것:**
- **M2 방향이 바뀌었어요.** 모의투자가 아니라 데이터 마트 관리 도메인이에요(연구자, 2026-12-01). 11-30 항목의 "Phase A Q23 재개"는 그때 기준이라 지금은 맞지 않아요.
- **계획:** 연구자 계정 아래 별도 리포를 만들고, 거기서 Toprope 릴리스를 의존성으로 가져다 써서 데이터 적재·버저닝 도메인을 선언해요. 그 도메인을 M2로 삼아요.
- **연구자의 데이터 적재 레지스트리 스펙을 1차로 선언해 봤어요.** 도메인으로 적합해요. 다만 선언은 리포 밖에만 두었어요.
  - 하네스, 탐색, TLC가 스펙의 슬롯 교대와 커밋 순서에서 실제 반례를 찾았고, 고친 뒤에는 통과했어요.
  - 이 과정에서 Toprope 쪽 빈틈 세 가지도 드러났어요. reservation을 모르는 하네스 기대값, id 비교와 하네스의 표본 복제, 문자열 파라미터가 있는 operation의 TLC 재생이에요. 고칠 예정이에요.
- **라이선스: Apache-2.0 (ADR-0065, 연구자 결정).**
  - 코어만 오픈해요. 도메인 패키지와 SaaS는 이 리포 밖에 두고, 각자의 라이선스를 붙여요.
  - "Toprope"라는 이름은 코드와 함께 라이선스되지 않아요.
  - 외부 기여에는 CLA 서명이 필요해요(연구자 결정). 나중에 라이선스를 바꾸거나 이중 라이선스를 할 수 있게 하려는 거예요.
  - `cla` CI가 서명자 목록(`.github/cla-signers.txt`) 밖의 작성자가 연 PR을 막아요. 목록은 base 브랜치에서 읽어요.
- **SHACL 읽기에는 rdflib이 필요해요.** 선택 설치(`toprope[ontology]`)로 두고, 개발 의존성에도 넣어서 CI에서 테스트가 돌아요.
- **예제는 이번에 새로 썼어요.** `bike-rental.ontology.json`, `greenhouse.linkml.yaml`, `greenhouse.shacl.ttl`이고, 어떤 플랫폼의 문서나 데이터도 복사하지 않았어요.

- **ADR-0066은 연구자가 요청한 "정책이 바뀌면 각 팀이 확인하고, 바뀌어야 할 곳마다 변경이 가고, 사람이 승인하는" 흐름의 Toprope 쪽이에요.** 그 흐름을 쓰는 도메인 선언은 비공개라서 이 리포 밖에 있어요. 이 리포의 예제는 관련 없는 도메인(리콜)이에요.
- **TLA+는 승인과 fan-out을 아직 모델링하지 않아요.** 해당 action과 operation은 빠지고, 이름이 남고, `left-out` 신호가 기록돼요. 남은 빈틈 목록은 STATUS의 *Next* 3번에 있어요.

**진행 중:** umbrella #311 (ADR-0066). 하위 PR 넷이 다 들어갔고, 당신의 머지를 기다려요.

**당신이 할 일:**
1. #311을 보고 괜찮으면 "머지해"라고 해 주세요. develop에 merge commit으로 들어가요. 그리고 `tla`와 `cla`를 required check로 지정해요.
2. 회사 내용을 뺀 레지스트리 스펙 정제본을 주세요. 별도 리포도 만들어 주세요. 리포 만들기는 제가 할 수 없어요.
3. M2를 새 도메인으로 바꾸는 결정을 ADR로 남겨요. ADR-0054를 대체하는 ADR이에요. 사전등록과 held-out 문항은 새 도메인에 맞게 다시 정하고, 문항은 당신이 써요.
4. ADR-0049 F2: 처음 써 보는 사람을 찾아서 ADR-0053의 경로로 진행해요.
5. ADR-0051 §4–5 (Sources 도메인): 지금 proposed라 결정이 필요해요.
6. 외부 기여를 받기 전에 할 일이에요.
   - CLA 본문을 골라요. Apache Individual CLA를 바탕으로 한 표준 템플릿을 추천해요.
   - GitHub 설정에서 `cla`를 required check로 지정해요.
   - 상표 사용 조건을 한 줄로 정해요.

**에이전트가 다음에 할 것:** 스펙 1차 선언에서 드러난 Toprope 빈틈 세 가지를 고쳐요. reservation을 모르는 하네스 기대값, id 비교와 표본 복제, 문자열 파라미터가 있는 operation의 TLC 재생이에요. *Left from reviews* 6개는 아직 사실이라 남겼어요.

## 2026-11-30

**끝난 것 (develop):**
- **#285 경계값 케이스, TLC 모델링, 핸드오프 탐색 (ADR-0061)**
  - precondition의 숫자 경계값 양쪽을 검사해요.
  - TLC가 리액션과 타이머까지 모델링해요.
  - `--explore-handoffs`로 도메인 사이 핸드오프의 늦은 도착과 순서 뒤바뀜을 탐색해요.
- **#289 다른 시스템이 원장인 경우 (ADR-0062)**
  - `toprope-proxy --sync`로 서버 쪽 객체를 읽고, drift가 생기면 사람이 정해요.
  - reservation과 `blocks`로 다른 객체를 보는 가드를 격리해요.
  - 응답이 없는 호출은 unknown으로 기록하고, `read_back`이나 사람으로 확인해요.
  - `--tick-every`로 프록시 안에서 주기 측정을 해요.
- **#294, #295 쓰이는 곳에서 빈틈 찾기 (ADR-0063)**
  - 빈틈 신호를 로컬 로그(`.toprope/gaps.jsonl`)에 남겨요.
  - `toprope-gaps`가 어느 층(프레임워크, 도메인)이 고칠지 보여줘요.
  - `export`로 좌표나 익명화한 형태만 사람이 보내요. Toprope은 아무것도 보내지 않아요.

**결정:**
- **ADR-0063:** 빈틈을 찾고 일반화하는 일은 프레임워크가 해요. 인터널 층은 읽고 보낼지만 정해요.
- **ADR-0064:**
  - Toprope은 kinetic 온톨로지를 검증하는 도구이고, 플랫폼이 되지 않아요.
  - 설명은 Palantir의 두 층(semantic, kinetic)과 W3C 용어로 하고, Palantir는 비교할 때만 이름을 써요.
  - 오픈소스 플랫폼과는 인터페이스(MCP, OSDK 메타데이터, LinkML/SHACL)로 연결해요.

**알아둘 것:**
- **Palantir 확인 방식:** palantir.com은 이 세션 네트워크에서 막혀 있어서, Palantir 문서는 검색 결과의 발췌로만 확인했어요.
- **submission criteria는 가져올 수 없어요.** OSDK 메타데이터에는 정의가 없어요. 그래서 가져오면 액션마다 "무엇이 먼저 성립해야 하는가"를 묻는 질문이 생겨요.
- **#293 머지 때 생긴 실수를 고쳤어요.** 프록시 함수 네 개가 똑같이 한 벌 더 들어가 있었어요. 지금은 한 벌만 남겼고, 같은 실수를 잡는 테스트(`tests/test_no_redefinition.py`)를 넣었어요.

**진행 중:**
- **umbrella #300 (ADR-0064)**
  - sub-PR 네 개가 모두 들어갔고 ready 상태예요. develop 머지는 당신의 "머지해"를 기다려요.
  - #301 용어 페이지 `docs/ontology-terms.md`
  - #302 `toprope-verify` 버전이 붙은 리포트, 그리고 MCP `verify` 도구
  - #303 `osdk` 가져오기
  - #304 LinkML·SHACL 가져오기, LinkML 내보내기
- **작업 로그 PR:** 이 로그와 CI 검사를 추가해요.

**당신이 할 일:**
1. #300 머지 여부 ("머지해").
2. M2 Phase A 인터뷰를 Q23부터 재개해요. Alpaca 키와 salt가 있는 당신의 Mac에서 해야 해요.
3. maintainer 작업:
   - `v0.1.0` 태그 push
   - M1을 `main`에 릴리스
   - `tla`를 required check로 지정
4. ADR-0049 F2: 처음 써 보는 사람을 찾아서 ADR-0053의 경로로 진행해요.
5. ADR-0051 §4–5 (Sources 도메인): 지금 proposed라 결정이 필요해요.

**에이전트가 다음에 할 것:**
- STATUS에서 #304 행의 PR 번호를 채워요.
- *Left from reviews*에 남은 6개를 정리해요.

## 2026-11-28

**끝난 것:**
- #276 프레임워크 기본 요소 (ADR-0059): 리스트 수량자(`all`, `any`, `count`), `referrers()`, 타이머, 리액션
- #279 TLC jar를 우리 릴리스 미러에서 먼저 받아요 (sha 고정).
- #280 여러 객체에 걸친 상태 (ADR-0060)
  - cross invariant
  - `operations`
  - joint 탐색
  - 기존 구현 붙이기(`--surface`)
  - CI 리포트(`--ci`)

## 2026-11-12 – 11-13

**끝난 것 (M2 준비):**
- #261, #262 M2는 연구자의 모의투자(paper trading)로 해요 (ADR-0054). 스펙을 정했어요.
- #263, #264 M2 사전등록(preregistration)을 사람 요청으로 동결했어요.
- #265–#272 원본 실행 기록을 작업 트리 밖에 두는 규칙(ADR-0055), held-out 항목 도구, 봉인(ADR-0056, 0057).
- #273, #275 `toprope-import mcp`가 키가 필요한 서버를 띄울 수 있고, 프록시가 텍스트로 온 숫자를 읽어요 (Alpaca용).
- #274 check language에 곱셈을 추가했어요 (ADR-0058).

**진행 중:** M2 Phase A 인터뷰가 Q23에서 멈춰 있어요.

## 2026-11-09 – 11-11

**끝난 것:**
- #99, #178, #188 M1 Phase B와 재검증으로 M1을 닫았어요 (`docs/experiments/M1-report.md`).
- #201, #213, #218, #224 사용성 테마 1–4 (ADR-0049)
- #249 M2 grader

## 그 이전

M0a thin slice (#15)부터 M1 Phase A까지: [`docs/STATUS.md`](../../docs/STATUS.md)와 `git log --first-parent develop`.
