# CardTranslater — 작업 규칙

## 라이선스 (새 라이브러리·글꼴·그림)

이 프로그램은 Beerware(`LICENSE`, 저작자 AmberKimP)이고, 설치 파일은 PyMuPDF 때문에 전체가 AGPL-3.0 조건으로
배포된다 (`THIRD_PARTY_NOTICES.md`). 코드 리뷰(/code-review)와 모든 작업에서:

- **새 라이브러리를 넣거나 버전을 올리면 라이선스를 확인한다.** `requirements.txt`, 새 `import`, `packaging/build.py`의
  번들 내용이 바뀌는 diff는 리뷰에서 라이선스를 함께 본다.
  - 괜찮음: MIT·BSD·Apache-2.0·PSF·ISC·Zlib·MIT-CMU (고지만 하면 됨), LGPL (별도 DLL·폴더로 배포할 때),
    GPL·AGPL (이미 AGPL이므로 가능하지만 리뷰에 적는다).
  - 넣지 않음(먼저 사용자에게 묻기): 상업적 사용 금지(NonCommercial·PolyForm 등), 라이선스 표기 없음, 독점·사용 제한 라이선스,
    AGPL과 함께 배포할 수 없는 라이선스.
  - 넣기로 하면: `packaging/license_check.py`의 `APPROVED`에 이름·라이선스 표기를 적고, 설치 파일에 들어가면
    `THIRD_PARTY_NOTICES.md` 표에 넣는다. 실행용이면 `packaging/build.py`의 `RUNTIME_ROOTS`에도 넣는다.
  - `tests/test_licenses.py`가 이것을 지킨다 (목록에 없는 런타임 라이브러리, 라이선스가 바뀐 업그레이드, 라이선스 표기 없는
    `pymupdf_layout`·`pymupdf4llm`을 앱이 import하면 실패). 확인: `.venv/Scripts/python packaging/license_check.py`
- **글꼴**은 SIL OFL 1.1 등 PDF에 넣어도 되는 것만 `fonts/catalog.json`에 넣고 `OFL.txt`를 함께 둔다.
  수정(가변 글꼴 자르기 등)할 때는 그 글꼴의 예약된 이름(Reserved Font Name)을 쓰지 않는다.
- **그림·아이콘(`assets/`)** 은 출처와 사용 허락을 확인한다. 실제 상품·상표가 보이는 그림은 넣지 않는다.

## 문제 조사: 이벤트 로그에 먼저 묻기

느림·멈춤·오류·강제 종료를 조사할 때는 `cardtranslater.log`를 훑기 전에 질의 도구를 먼저 쓴다 (JSON 출력, 기본은 이 PC의 최근 실행 20개).

```bash
.venv/Scripts/python scripts/events.py runs              # 정상 종료했나 (crashed = 끝 기록 없이 죽음)
.venv/Scripts/python scripts/events.py open              # 죽거나 멈췄을 때 하던 동작과 쪽
.venv/Scripts/python scripts/events.py stops             # 왜 멈췄나·빠졌나 (한도·오류·실패한 쪽)
.venv/Scripts/python scripts/events.py errors --fp <지문>  # 오류의 전체 스택 (--fp 없이: 지문별 횟수)
.venv/Scripts/python scripts/events.py slow              # 기다린 시간(AI·프로세스 시작·잠금)과 일한 시간, 자리를 비운 시간, 메모리
.venv/Scripts/python scripts/events.py tries             # 오래 걸린 AI 요청이 무엇을 기다렸나 (시도마다 결과·시간, 쉰 까닭)
```

최적화 대상을 고르거나 버전 전후를 견줄 때 (`--version 1.59`로 버전 고르기, `--runs 0`으로 전부):

```bash
.venv/Scripts/python scripts/events.py ai --by step,model  # 단계별 토큰·비용 (번역 다시 묻기·두 번째 확인도 따로)
.venv/Scripts/python scripts/events.py compare             # 같은 파일의 쪽당 시간·비용을 버전끼리 (runs 3 미만이면 결론 내지 않기)
.venv/Scripts/python scripts/events.py edits               # 사람이 AI 결과를 고친 비율 (모델을 낮추기 전에 보기. 안 고침 ≠ 맞음)
.venv/Scripts/python scripts/events.py ui                  # 창별 머문 시간·클릭, 알림 창을 띄운 함수
.venv/Scripts/python scripts/events.py stalls              # 화면이 멈춘 시간과 하던 함수
.venv/Scripts/python scripts/ui_usage.py                   # 동선: 손 이동 거리·잘못 누름·흐름 이음 (사람용 로그의 [UI] 줄)
```

그 밖에 `stats`·`ai`·`files`·`recent`, 고르기는 `--run <id|last>`·`--file`·`--dir` (`--help`). 받은 ‘로그 묶어서 저장’ zip은 풀어서
`--dir <푼 폴더>/events`로 본다 (최근 이틀치만 들어 있다). 새 긴 동작은 호출부가 아니라 공통 지점에서
`app/eventlog.py`의 `op`·`traced`로 남기고, 원문·번역문·지시문·키는 넣지 않는다 (길이·개수만).
새 AI 요청은 부르는 쪽에서 `eventlog.labelled(함수, purpose=…, page=…, cells=…)`로 용도를 붙인다.
필드 이름이 `key`·`auth`·`sig`이거나 `token_count` 같은 모양이면 값이 `(가림)`이 된다.

## 테스트: 수정할 때는 묶음, 빌드할 때는 전체

```bash
.venv/Scripts/python scripts/run_tests.py            # 일반 수정: 커밋하지 않은 변경에 맞는 묶음만
.venv/Scripts/python scripts/run_tests.py icons      # 묶음을 골라서 (--list: 돌리지 않고 보기)
.venv/Scripts/python scripts/run_tests.py --all      # 전체 (네 묶음 동시에)
```

- 일반 수정과 커밋은 묶음만 통과하면 된다. 공용 파일(`workspace.py`·`conftest.py` 등)이나 표에 없는 앱 파일이 바뀌면
  도구가 스스로 전체를 돌린다.
- 설치 파일을 만들 때는 늘 전체: `packaging/release.py`가 빌드 전에 돌린다. `packaging/build.py`만 따로 쓸 때는 먼저 `--all`.
- 새 테스트 파일은 `scripts/run_tests.py`의 `GROUPS`에, 새 앱 모듈은 `RULES`에 넣는다.

## GitHub 마일스톤·이슈 (진행 상황)

새 기능이나 여러 단계로 나뉘는 작업에만 쓴다 (작은 수정·질문·문서 손질은 만들지 않는다). 아래 일은 사용자가 미리 허락했으므로
따로 묻지 않고 `gh`로 하고, 한 일을 답에 적는다. 커밋·푸시·태그는 여전히 사용자가 요청할 때만 한다.

마일스톤은 minor 버전마다 하나다 (`v1.61`: 1.61.0과 그 패치 전부). 패치 버전에는 만들지 않고 CHANGELOG에만 적는다.
이슈로 만들 만큼 큰 버그는 지금 열린 minor 마일스톤에 넣는다.

1. **시작:** 다음 minor 마일스톤(`v<MAJOR.MINOR>`)이 없으면 만들고, 할 일을 이슈로 만들어 연결한다 (비슷한 열린 이슈가 있으면 그것을 쓴다).
2. **끝남:** 커밋 메시지에 이슈마다 `Closes #<번호>`를 적는다 (`main`에 푸시되면 닫힌다). 푸시 전에 손으로 닫지 않는다.
3. **릴리스:** 새 minor 태그(`v1.61.0`)를 푸시한 뒤 앞 마일스톤(`v1.60`)에 남은 이슈를 새 마일스톤으로 옮기고, 앞 마일스톤을 닫는다.
   패치 태그에서는 닫지 않는다.

저장소가 공개라 누구나 본다: 카드 원문·번역문, 실제 상품·프로젝트·파일 이름, 로그 내용, 개인정보, 키를 이슈에 적지 않는다.
1~5번 마일스톤은 지난 개발 단계(PRD 9장)의 기록이므로 고치지 않는다. 닫힌 `v1.56.0`~`v1.59.0`도 이름을 그대로 둔다.
