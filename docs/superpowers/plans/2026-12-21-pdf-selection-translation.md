# PDF 선택 번역 검증 계획

[설계 범위와 합의 근거](../specs/2026-12-21-pdf-selection-translation.md)를 따른다. PDF에서 고른 영어 대목을 브라우저에서 한국어로 읽는 흐름을 검증한다.

## 현재 권위와 상태

설계 문서의 현재 권위 표를 따른다. 화면 진입점은 `src/limn/viewer/js/pdf/view-passage.ts`와 `src/limn/viewer/js/composer/flow-selection.ts`, 인용문과 선택의 기존 안내는 `docs/handbook/viewer.md`다. 합격 기준과 기기군은 `docs/handbook/verification.md`와 `docs/handbook/workflow.md`에 있다.

## 지켜야 할 현재 불변식

고른 범위, 160자 핀 인용문, 초안과 핀 저장을 기존 흐름에서 함께 대조한다. 번역 결과는 한 선택의 화면에서만 다룬다. 번역 동작이 추가 HTTP 요청·저장·페이지 정책 변경을 요구하지 않는지 본다. 오프라인에서는 기존 선택 방식과 핀 저장 큐를 유지한다.

## 설계 이유와 제약

브라우저 시험에서는 제어 가능한 내장 API 대역으로 입력과 응답 순서를 검증한다. 실제 언어 모델 준비와 영문 번역은 내장 API를 제공하는 Chrome에서 확인한다.

## 충돌·미확인

기기별 API 제공과 최초 언어 팩 준비 상태는 사용 환경에서 달라질 수 있다. 데스크톱 Chrome에서는 내장 모델의 실제 번역을 확인했다. 휴대폰·태블릿·폴더블은 데스크톱 Chrome의 화면과 터치 에뮬레이션으로 확인했다.

## 검증 순서

- [x] Step 1. 실제 PDF에서 160자를 넘는 영문 단락을 양방향으로 고른다. 글자와 영역 안 글자 선택의 마지막 낱말까지 번역기에 전달된다. 글자 없는 영역에는 번역 버튼이 나타나지 않는다. 버튼을 누르기 전 모델 생성과 번역 호출이 없다.
- [x] Step 2. API 없음, 사용 불가, 다운로드 진행과 실패, 번역 성공과 실패, 입력 한도 초과를 내장 API 대역으로 확인했다. 한국어·영어 상태 문구와 일반 텍스트 출력, 초안 유지, 핀의 원래 인용문, 브라우저 저장소에 번역문이 남지 않는 것을 대조했다.
- [x] Step 3. 문서 전환·빌드 교체 뒤 늦게 도착한 답이 다시 표시되지 않는지 검증했다. `src/limn/viewer/tests/test_viewer_selection_translation.py`의 기능 시험과 관련 회귀 검사, `npm run typecheck`, `npm run build:check`를 실행했다.
- [x] Step 4. 데스크톱 Chrome에서 언어 팩을 새로 내려받고 실제 PDF의 209자 선택을 번역했다. 번역 중 페이지의 HTTP 요청은 없었다. [화면 변경 절차](../../handbook/workflow.md#화면-변경은-poc를-먼저-보인다)의 네 기기군 여덟 화면 크기에서 전후 화면을 비교해 소유자에게 제공했다.
- [x] Step 5. 준비된 언어 팩을 가진 데스크톱 Chrome에서 PDF를 연 뒤 연결을 끊었다. 끊긴 채 새 대목을 드래그해 번역했고, 브라우저 대역 시험에서는 새 선택을 고른 뒤 늦은 번역이 최신 선택을 덮지 않는 것을 확인했다.
- [x] Step 6. Chrome 터치 에뮬레이션에서 길게 눌러도, 브라우저 시험에서 영역만 골라도 번역 버튼이 나오지 않았다. 언어 팩 준비 실패를 재현한 오프라인 시험에서 선택과 메모가 유지됐다. 핀 저장 시 기존 큐는 원래 범위와 메모를 기록했고 번역문은 기록 대상에서 빠졌다. 선택 취소·핀 저장·새 Markdown 선택 뒤 이전 번역이 나타나지 않았다. 관련 브라우저 시험 11개와 하위 시험 4개, 통합 검사 462개와 하위 시험 186개가 통과했다.
- [x] Step 7. 실제 조작과 표시 문구를 `docs/handbook/viewer.md`, `docs/README.md`, `docs/README.ko.md`에 맞췄다. `uv run --locked pytest -q -n 0 tests/architecture/test_handbook_refs.py`로 Handbook 참조 네 건을 검사하고 `uv run --locked tools/build_docs.py`로 사용 안내서를 두 언어로 빌드했다.
