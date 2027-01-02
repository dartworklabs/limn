# 코딩 규칙의 적용

Limn의 코딩 규칙은 팀 스킬 `code-implement`, `code-testing`, `code-security`가 정하며, 그 최신 스탠스에 정렬된다. 이 topic은 그 규칙이 Limn의 어느 경계에 적용되는지와 현재 검증 범위를 설명한다. 코드 관례가 스킬과 다르면 스킬을 따른다. 제품 불변식과 설계 멈춤 신호는 [architecture.md](architecture.md)가 정한다.

## R1 판단은 순수 함수, 부수효과는 가장자리

순수 판단(Functional Core)과 부수효과 셸(Imperative Shell)을 엄격히 나눈다. 핀 전이와 편집 판단은 [`lifecycle/rules.py`](../../src/limn/pins/lifecycle/rules.py)와 [`editing/rules.py`](../../src/limn/pins/editing/rules.py)에 있다. 각 기능의 [`service.py`](../../src/limn/pins/lifecycle/service.py)가 잠금 아래 레코드를 읽고 판단 결과를 받아들일 때만 쓰며, 같은 기능의 [`http.py`](../../src/limn/pins/lifecycle/http.py)가 HTTP 응답으로 바꾼다. claim·unclaim과 삭제·복원의 순수 판단은 각 기능의 [`claims/rules.py`](../../src/limn/pins/claims/rules.py)·[`trash/rules.py`](../../src/limn/pins/trash/rules.py)가 소유한다. 여러 기능이 공유하는 문맥은 [`pins/context.py`](../../src/limn/pins/context.py)에 있다. 판단은 시계·파일·HTTP 대신 필요한 사실을 인자로 받는다. 빌드 완료 본문은 [`builds/completion.py`](../../src/limn/builds/completion.py)가 계산하고, 같은 기능의 `run.py`가 시계·잠금·이력 저장·상태 발행을 맡는다.

업무상 거절은 `PinStillOpen`처럼 반환 타입에 드러나는 값이다. 셸은 자기가 처리할 결과만 처리하고 나머지는 전달한다. 신원·권한 거절은 누락된 검사로 요청이 통과하지 않도록 예외로 끝낸다(§R10). 순수 판단은 반환값으로, 쓰기와 응답은 해당 경계의 테스트로 확인한다.

## R2 잘못된 상태를 표현하기 어렵게

타입 시스템을 활용해 유효하지 않은 상태의 표현을 원천 차단한다. 핀은 `OpenPin | ReviewPin | DonePin`이고 휴지통 사본은 `TrashedPin`이다([`pins/model.py`](../../src/limn/pins/model.py)). 공통 필드는 `PinCore`, 상태별 필드는 해당 타입이 갖는다. 저장된 레코드를 읽을 때 `state_of()`가 상태를 정한다. 옛 레코드와 모르는 필드는 버리지 않고 원래 순서로 보존한다. 저장 형식과 API 호환은 [architecture.md](architecture.md) §불변식 3·6이 요구한다.

레코드 왕복은 [`test_model.py`](../../src/limn/pins/tests/test_model.py)와 [`pin_records.jsonl`](../../tests/data/pin_records.jsonl)이 확인한다. 직접 생성하는 명령 값의 잘못된 필드는 [`editing/tests/test_rules.py`](../../src/limn/pins/editing/tests/test_rules.py)와 [`lifecycle/tests/test_rules.py`](../../src/limn/pins/lifecycle/tests/test_rules.py)가 확인한다. 상태마다 데이터와 동작이 같은 빌드 상태에는 이 타입 분리를 강제하지 않는다.

원고의 [`SourceRange`](../../src/limn/pins/location/range.py)는 생성자에서 bool이 아닌 정수 줄 번호와 `1 <= lo <= hi <= len(lines)`를 검사한다. 읽은 줄은 tuple로 복사하고 범위 객체를 동결하므로 HTTP 파서를 거치지 않은 호출과 호출자 목록의 사후 변경에서도 불변식을 유지한다. [`test_source_range.py`](../../src/limn/pins/location/tests/test_source_range.py)가 생성 입력의 범위 성질과 목록 변경 후 스니펫을 확인한다.

## R3 경계에서 파싱하고, 안쪽은 HTTP를 모른다

입력은 언어이며(LangSec), 경계에서 완전한 값으로 단 한 번 파싱한다 (`parse, don't validate`). 요청 본문과 쿼리는 기능별 [`input.py`](../../src/limn/pins/lifecycle/input.py)와 공통 [`web/parse.py`](../../src/limn/web/parse.py)가 요청 값이나 `InputRejected`로 바꾼다. 서비스는 파싱된 값만 받고 HTTP 상태 코드를 고르지 않는다. 기능별 [`http.py`](../../src/limn/pins/lifecycle/http.py)가 거절을 [api.md](api.md) §오류 응답의 `reason`과 상태 코드로 바꾼다. 시작 거절은 `StartupRefused` 값이며 프로세스 종료는 `server.serve()`가 맡는다. [`test_web_parse.py`](../../src/limn/web/tests/test_web_parse.py)와 [`test_errors.py`](../../src/limn/web/tests/test_errors.py)가 요청 및 오류 경계를 확인한다.

## R4 기계적 규칙은 도구가 집행

설정의 정본은 [`pyproject.toml`](../../pyproject.toml)의 Ruff·basedpyright 절과 [`tools/check_fitness.py`](../../tools/check_fitness.py)의 역할 표, 실행과 합격 기준은 [verification.md](verification.md) §8·9·11이다. Ruff는 프로덕션의 공개 docstring 누락과 테스트 모듈·클래스의 누락을 검사한다. private 도우미와 테스트 함수·메서드의 누락 및 docstring 내용은 현재 리뷰에서 확인한다. 뷰어는 TypeScript로 쓰고, §9의 `tsc`·ESLint·모듈 경계 검사와 줄기만 하는 기준선, 소스 가드와 브라우저 테스트로 확인한다([viewer.md](viewer.md) §타입 검사). 뷰어의 이름과 주석은 §R12가 정한다. 규칙 하나의 주인은 도구 하나다. 타입은 basedpyright, 모듈의 역할과 그 규칙은 적합성 검사(§R11), 기능 사이의 import는 경계 검사가 맡는다.

`E501`은 포매터가 코드 줄을 정리하므로 끈다. `UP030`–`UP032`는 계약 메시지의 포매팅 바이트를, `UP042`는 enum 문자열 결과를 보존하려고 끈다. `server.py`의 `E402`는 파일 경로 실행 전에 `sys.path`를 준비해야 해서 예외다. `tools/handbook-publish/`와 번들 vendor 코드는 외부 소유라 검사 대상에서 뺐다. 테스트 함수·메서드의 docstring 누락 규칙은 기존 누락이 많아 테스트 경로에서 제외한다. 새로 쓰거나 고친 테스트는 §R9를 따른다.

basedpyright는 `all`에서 네 규칙만 끈다. `reportImplicitOverride`는 `@override`가 Python 3.12의 `typing`이나 `typing_extensions`에만 있어 3.10·표준 라이브러리 런타임에서 쓸 수 없어서다. `reportImplicitStringConcatenation`은 배치 규칙이라 Ruff format의 몫이고, 긴 계약 문장을 이웃한 문자열로 감싸는 것이 포매터의 방식이라서다. `reportUnusedCallResult`는 버린 반환값(`os.write`·`list.pop`)이 타입 결함이 아니어서다. `reportImportCycles`는 슬라이스 사이의 순환이 경계 검사의 몫이고, pyright가 `TYPE_CHECKING` 아래의 import까지 세어 지연 로드하는 모든 슬라이스 표면을 실행되지 않는 순환으로 보고하기 때문이다. 이유는 `pyproject.toml`의 각 줄 위에도 있다.

뷰어 모듈(`src/limn/viewer/js/`)의 경계는 [`tools/check_viewer_boundaries.mjs`](../../tools/check_viewer_boundaries.mjs)가 집행한다. 모듈 순환(`cycle`), 허락되지 않은 기능 방향(`feature-dependency`), 기능을 아는 공용 모듈(`platform-isolation`), 역할 규칙(`role`)은 불변식이라 위반 하나가 검사를 실패시킨다. 규칙의 정의는 [viewer.md](viewer.md) §모듈 경계다.

## R5 보이지 않는 전역 상태를 명시적 인자로

[`server.py`](../../src/limn/server.py)의 `start()`는 얼린 설정 `RunConfig`, 실행별 자원 `RuntimeResources`, 문서 목록으로 기능별 subsystem을 조립한다. 기능 로직은 각 소유 패키지에 있고 서버는 연결과 실행 순서만 정한다. HTTP 처리기는 `WebApplication`의 요청 경계 협력자를 받으며 전체 기능 서비스를 탐색하지 않는다. `StartedServer`는 소켓·HTTP 앱·자원을 함께 반환해 종료 대상을 보존한다. 다른 모듈은 서버의 전역 설정이나 현재 문서를 읽지 않고 필요한 설정·문서·협력자를 인자로 받는다. 실행별 수명과 종료 순서는 [architecture.md](architecture.md) §의존 방향이 소유한다. 서버를 두 벌 띄운 테스트와 모듈별 import 검사가 실행 간 격리를 확인한다.

## R6 변경 이유가 다른 코드는 다른 모듈로 — 동거 기본값과 세로 슬라이스

함께 바뀌는 것을 함께 두는 배치를 기본값으로 삼는다(Common Closure Principle, Locality of Behaviour). 기능별 세로 슬라이스는 규칙·서비스·HTTP·테스트를 함께 소유한다.

- **공개 경계:** 기능은 다른 기능을 import하지 않는다. 각 슬라이스의 `__init__.py`와 `__all__`는 조립 지점이 import하는 이름과 `tools/check_boundaries.py`의 `TEST_EXPORTS`에 적은 테스트용 이름만 선언한다. 다른 기능의 값을 받는 슬라이스는 읽을 멤버만 자기 `needs.py`에 읽기 전용 Protocol로 선언하고 조립 지점이 공급자를 주입한다. 조회는 소비자의 목적에 맞는 완성된 답을 돌려준다. 원본 레코드·이력·상태·지도 그래프·저장소·파서·렌더 구현을 넘기지 않는다. 저장 표현의 해석과 사실 추출은 소유 기능에서 수행한다. 문서용·핀용 빌드 질의, 핀 개수·변경 토큰, 비교용 핀 사실을 구별하며 참여자는 평탄한 신원 사실로 전달한다. 알림은 내보내는 핀이 값 `PinNotice`를 소유하고, 받는 협업이 읽는 필드를 `Notice` Protocol로 선언한다. 공통 HTTP 계약은 기능의 구체 구현을 import하지 않는다. 검사기는 기능 사이의 import, 진입점의 승인 밖 import, 승인된 importer가 없는 `__all__` 이름, 공통 코드의 기능 의존을 모든 슬라이스에서 검사한다([verification.md](verification.md) §10).
- **슬라이스 내부의 계층은 폴더가 아니라 의존 방향 규칙이다.** 슬라이스 안에서 순수 판단은 I/O를 import하지 않는다. 기능을 `routes/`, `services/`, `models/`처럼 가로 레이어 폴더로 흩뿌리지 않는다. 모듈의 계층(역할)은 파일 이름이 말하고 적합성 검사가 집행한다(§R11).
- **추상화보다 복제가 싸다 (AHA, Sandi Metz).** 모양이 닮았다는 이유만으로 섣불리 공통 도우미, 유틸리티, 베이스 클래스를 만들지 않는다. 변경 이유가 실제로 같음이 확인될 때만 승격한다.
- **테스트 동거 (Test Colocation).** 새 기능 슬라이스나 이행되는 슬라이스는 해당 슬라이스를 검증하는 테스트를 슬라이스의 `tests/`에 둔다. 기능 독립 장치와 보안·HTTP·실행 자원도 자기 패키지에 테스트를 둔다. 여러 기능을 관통하는 계약·구조 검사는 루트 `tests/`에 둔다. 수집·패키징 규칙은 [verification.md](verification.md) §테스트 파일의 배치가 정한다.
- 경로별 책임과 변경 trigger는 [index.md](index.md) §파일 지도에 있다. 파일 길이만으로 분리하지 않고, 서로 다른 변경 이유, 수명 주기 또는 의존 경계가 확인될 때 나누며, 이동은 [verification.md](verification.md) §구조 이동의 동작 불변 증명(차등 비교)으로 확인한다.

## R7 계약을 말하는 docstring

새로 쓰거나 고친 Python 모듈·타입·함수·메서드는 private 도우미까지 의도와 계약을 docstring으로 설명한다. 전제 조건, 결과, 부수효과, 실패 중 해당하는 것을 코드와 테스트에 대조한다. Ruff의 누락 검사가 모든 내용을 보증하지 않으므로 리뷰가 정확성을 확인한다. Handbook 절을 인용한 주석은 [`test_handbook_refs.py`](../../tests/architecture/test_handbook_refs.py)가 대상 존재를 확인한다.

## R8 정확한 타입 표기

지원 범위는 Python 3.10 이상이다([`pyproject.toml`](../../pyproject.toml)). basedpyright가 `typeCheckingMode = "all"`로 `src/limn/`의 프로덕션 모듈 전체를 Linux와 macOS 두 플랫폼 기준으로 검사한다. 테스트는 루트 수집 트리와 기능 안의 `tests/` 모두 검사 대상에서 제외한다. 공개 경계와 추론이 어려운 값에 타입을 적고, 외부 값은 경계에서 내부 표현으로 바꾼다.

- **빠짐없는 `match`.** 닫힌 합 타입·`Literal`·enum 위의 `match`가 경우를 빠뜨리면 실패한다(`reportMatchNotExhaustive`). 와일드카드 `case _`는 몸이 `assert_never(...)` 하나일 때만 쓴다(§R11). `typing.assert_never`는 3.11부터 있으므로 같은 서명의 [`limn.platform.never.assert_never`](../../src/limn/platform/never.py)를 쓴다. 검사기가 이미 빠짐없음을 증명하면 그 팔을 더하지 않는다.
- **닫힌 값과의 비교.** 닫힌 `Literal`(`Role`·`Via`·`AuthProvider`) 밖의 값과 `==`·`!=`·`in`으로 비교하면 실패한다(`reportUnnecessaryComparison`·`reportUnnecessaryContains`).
- **타입 검사를 피하는 길이 없다.** `# type: ignore`는 아무것도 막지 않고(`enableTypeIgnoreComments = false`), `# pyright:` 주석과 `typing.cast`는 적합성 검사가 거부한다. `Any`는 쓰지 않는다(`reportExplicitAny`·`reportAny`). 밖의 값은 경계에서 파싱한다(§R3).
- **타입 오류는 하나도 없다.** 오류를 적어 두고 넘어가는 기준선 파일이 없고, `tools/check_types.py`는 그런 파일(`.basedpyright/baseline.json`)이 있으면 실패한다.
- **실행 시점의 검사는 타입보다 더 말할 때만 둔다.** 매개변수의 타입이 이미 말하는 것을 `isinstance`로 다시 묻지 않는다. 생성자는 타입이 말하지 못하는 것을 묻는다. 파일이 담을 수 있는 글인지(`is_text`), 길이와 범위, 허락된 값인지 따위다.

검사 명령과 보장 범위는 [verification.md](verification.md) §9에 있다. 결정의 경위는 [ADR-0041](../adr/0041-strict-backend-fitness-gates.md) D1–D4다.

## R9 구조가 아닌 동작을 고정하는 테스트

테스트는 내부 구조가 아니라 관찰 가능한 동작을 고정한다(Kent Beck의 Test Desiderata, Khorikov의 리팩토링 내성; 팀 스킬 `code-testing`). 동작이 바뀌지 않았는데 실패하는 테스트는 거짓 경보(false alarm)다. 이 규칙은 새로 쓰거나 고친 테스트에 적용하며, 손대지 않은 테스트를 이 규칙에 맞추려고 다시 쓰거나 옮기지 않는다.

- **출력 기반 검증 우선 (Output-based first):** 순수 함수가 반환하는 값으로 판단을 검증한다. 비즈니스 규칙 검증에 목(mock)이 필요하다면 순수 함수를 추출하라는 설계 신호다.
- **소유한 것만 모킹 (Mock only what you own):** 파일시스템, 상태 디렉터리, Git·TeX 같은 로컬 프로세스 등 Limn이 단독 소유하는 관리 의존성은 실제로 실행한다. 비관리 외부 의존성만 Limn이 소유한 어댑터 경계에서 대체한다. 내부 비공개 도우미나 협력자의 호출 여부·순서를 단언하지 않는다.
- **대역은 주입 지점으로:** 대역은 인자·fixture 같은 주입 지점으로 넣는다. 호출자 테스트에서 `time`·`os`·`threading`·`socket` 같은 라이브러리나 전역을 `patch`하지 않는다. 그런 patch가 필요하면 시계·프로세스 같은 협력자를 인자로 받으라는 설계 신호다. 기존 patch는 그 테스트를 고칠 때 정리한다.
- **거절은 값으로 단언:** 예상된 업무상 거절은 반환 값으로 단언한다(`assert result == PinStillOpen(...)`). `pytest.raises`는 결함, 생성자 불변식, §R10의 신원·권한 거절에 쓴다.
- **성질 기반 불변식 검증 (Property-Based Testing; Hypothesis):** Hypothesis는 개발 의존성이다. 입력 파싱은 값 아니면 거절이라는 성질, 핀 레코드 왕복, 전이 시퀀스 불변식, 범위 관계처럼 성질이 있는 순수 함수는 생성 입력으로 검증하고, 경계는 예제 테스트로 확인한다. 성질은 HTTP나 상태 디렉터리를 거치지 않으며 대상 코드를 다시 구현하지 않는다. 변경 요청이 불변식을 말하면 성질 테스트는 필수이고, 그런 성질이 없는 코드에는 쓰지 않는다.
- **실패를 보지 않은 테스트 불신 (Mutation testing; Red phase):** 테스트 작성 후 고의로 대상 코드를 깨뜨려 테스트 실패를 확인하거나, TDD red 단계를 거친다.
- **회귀 테스트는 수정 전에 실패한다:** 버그 수정의 회귀 테스트는 고치기 전 실패와 고친 뒤 통과를 모두 실행해 기록한다. 기대값을 출력에 맞춰 바꾸려면 명세상의 이유가 있어야 한다.
- **동작을 설명하는 이름과 docstring:** 새로 쓰거나 고친 테스트 모듈·클래스·함수·fixture·도우미에는 보호하는 동작이나 위험을 docstring으로 적고, 리뷰는 그 설명과 단언이 맞는지 대조한다. 테스트 배치와 전체 게이트는 [verification.md](verification.md) §1과 §게이트와 정보 검사가 소유한다.

## R10 신뢰 경계는 보안 규칙으로

신뢰 경계를 건드릴 때는 `code-security` 원칙을 철저히 집행한다.

- **권한은 값으로 전달 (Object Capabilities):** 권한은 검증된 신원에서 파생된 핸들 값(Object Capability)으로 하위 함수에 전달한다. 전역 객체나 요청의 임의 파라미터에 의존하지 않는다. 변경 진입점은 `PostAuthority`를 받는다. 읽기 권한은 인스턴스 전체 단위라서 GET 처리기는 경로 허용(`check_read`) 뒤 요청의 문서 키·핀 번호를 그대로 쓴다. 새로 만들거나 고치는 읽기 경로가 문서·핀 단위 권한을 갖게 되면 핸들로 받는다. 에이전트/LLM 도구는 대리인(deputy)이므로 읽은 내용은 데이터일 뿐 권한이 아니며, 부수효과는 승인된 주체만 실행한다.
- **단일 지점 완전 중재 및 기본 거부 (Saltzer & Schroeder):** 모든 접근 판단은 한곳에서 닫힌 상태(closed by default)로 중재한다. 알 수 없는 경로는 기본 거부하고, 오류 시 닫힌 상태를 유지한다. 신원·입장·역할·Host/Origin 판단은 [`security/access.py`](../../src/limn/security/access.py)가 총괄한다.
- **보여준 것을 승인한다 (WYSIWYS):** 사람의 승인은 실제로 본 닫기에 묶인다. 뷰어의 [확인]은 결과를 표시할 때 확보한 `close_id`를 보내며 `done_at`이 있으면 함께 보낸다. 서버는 최신 `ev:close`의 번호와 `done_at`을 각각 대조하고, 불일치하거나 닫기 기록이 사라졌으면 `409 conflict`로 최신 핀을 돌려주며 아무것도 쓰지 않는다. `close_id`가 없는 옛 닫기 기록은 `done_at`만으로 확인할 수 있고, 본문을 보내지 않는 레거시 클라이언트는 현재 닫기를 확인하므로 같은 초의 재닫기를 구별하지 못한다. 이 계약은 [api.md](api.md) §검토 대기와 [ADR-0073](../adr/0073-pin-workflow-guards.md)에 있고, ADR-0073은 [ADR-0013](../adr/0013-confirm-binds-shown-close.md)의 확인 식별 기준을 부분 대체한다.
- **허용은 기록된 결정만:** 공개 자원과 실패 시 열리는 읽기는 없다. 모든 경로가 신원 판단을 거친다. 허용 목록이 없는 인스턴스에서 닿는 사람을 `editor`로 들이는 것과, 에이전트 역할이 사람 확인 없이 할 수 있는 일의 범위는 [ADR-0002](../adr/0002-access-control.md)의 신원·권한 층 결정이며, 현재 규칙은 [api.md](api.md) §인증이 정한다. 이 밖의 허용을 넓히려면 같은 수준의 결정 기록이 필요하다.
- **입력은 언어이며 완전히 인식 (LangSec):** 경계에서 단 한 번 완전한 값으로 파싱하며 애매한 입력은 거부한다(§R3).
- **신원은 전체 값으로 검증:** 신뢰한 헤더의 로그인은 전송 인코딩 해독 뒤 길이·공백·제어 문자·예약 이름을 검사하고, 잘못된 값은 `401 unauthenticated`로 거절한다. 표시용 문자열 정리와 분리해 잘라내기나 문자 제거로 다른 사람의 역할을 상속하지 않게 한다. [`test_identity_integrity.py`](../../src/limn/security/tests/test_identity_integrity.py)가 변형된 소유자 로그인 거절과 정상 Unicode 신원 보존을 확인한다.
- **위험한 싱크는 안전하게 구성 가능한 타입만 수용 (Secure by Construction):** 원고 파일을 읽는 싱크는 검사 생성자가 만든 `ManuscriptFile`만 받는다. Git·latexdiff·latexmk 실행은 검토된 인자 조립, 리비전 형식 검사, 시간 제한에 기대며 타입으로 강제되지 않는다(§경계 집행과 검증의 한계).
- **비밀은 키에만 두고 필요한 데이터만 유지 (Kerckhoffs):** 표준 암호 프리미티브와 상수 시간 비교를 사용하며, 토큰 원문이나 불필요한 민감 정보를 로그나 응답에 남기지 않는다. 서버 바인드와 인증의 멈춤 신호는 [architecture.md](architecture.md) §멈춤 신호, 실제 HTTP 계약은 [api.md](api.md) §인증이 정한다.


## R11 파일 이름이 모듈의 역할을 말한다

모듈의 역할은 경로와 파일 이름이 정한다. 계층은 의존 규칙이지 폴더가 아니므로 `routes/`·`services/`·`models/` 폴더를 만들지 않고, 슬라이스 안의 파일 이름에 역할 낱말을 둔다. 낱말은 이름 전체(`rules.py`)이거나 밑줄 뒤의 끝(`claim_rules.py`)이다. 진입점은 경로로, `__init__.py`는 표면으로 정하고, 낱말이 없으면 경계 패키지가 정한다. 어느 것으로도 역할이 정해지지 않는 이름은 위반이다. [`tools/check_fitness.py`](../../tools/check_fitness.py)가 역할마다 아래 규칙을 집행한다.

| 역할 | 이름 | import해도 되는 역할 | I/O | `isinstance` | `limn.web` | 원시 타입 검사 |
| --- | --- | --- | --- | --- | --- | --- |
| 진입점 | `server.py`·`cli.py`·`__main__.py`(루트) | 모두 | 함 | 안 됨 | 됨 | — |
| 표면 | `__init__.py` | 모두 | 스스로는 안 함 | 안 됨 | 됨 | — |
| 조립 | `application` | 모두 | 함 | 안 됨 | 됨 | — |
| 판단 | `rules` | 판단·모델·선언·플랫폼 | 어떤 경로로도 닿지 않음 | 안 됨 | 안 됨 | 함 |
| 모델 | `values`·`model` | 모델·선언·플랫폼 | 어떤 경로로도 닿지 않음 | 안 됨 | 안 됨 | 함 |
| 선언 | `needs`·`contracts` | 모델·선언·플랫폼 | 어떤 경로로도 닿지 않음 | 안 됨 | 안 됨 | 함 |
| 파싱 | `input`·`parse` | 판단·모델·선언·플랫폼·파싱·전송 | 어떤 경로로도 닿지 않음 | 됨 | 됨 | — |
| HTTP | `http`·`routes`·`answer` | 판단·모델·선언·플랫폼·HTTP·파싱·셸·전송·실행 자원 | 스스로는 안 함 | 안 됨 | 됨 | — |
| 셸 | `service`·`run` | 판단·모델·선언·플랫폼·셸·저장·파싱·실행 자원 | 함 | 안 됨 | 안 됨 | — |
| 저장 | `store`·`queries` | 판단·모델·선언·플랫폼·저장·파싱·실행 자원 | 함 | 안 됨 | 안 됨 | — |
| 플랫폼 | `platform/`의 나머지 | 플랫폼·모델·선언·파싱 | 함 | 안 됨 | 안 됨 | — |
| 전송 | `web/`의 나머지 | 판단·모델·선언·플랫폼·전송·HTTP·파싱·실행 자원·저장 | 함 | 안 됨 | 됨 | — |
| 실행 자원 | `runtime/`의 나머지 | 판단·모델·선언·플랫폼·실행 자원·파싱·저장 | 함 | 안 됨 | 안 됨 | — |

- **I/O.** I/O는 파일·프로세스·소켓·스레드·시계·난수·프로세스 상태를 다루는 표준 라이브러리 모듈의 import와 `open`·`print`·`input`·`datetime.now()` 호출이다. "어떤 경로로도 닿지 않음"은 런타임 import를 따라가 그런 모듈에 닿는 limn 모듈(패키지 초기화 포함)도 import하지 않는다는 뜻이다. `TYPE_CHECKING` 아래 import는 실행되지 않으므로 I/O로 세지 않지만, 역할 사이의 의존으로는 센다. `pathlib`·`json`은 값과 계산이라 I/O로 세지 않는다.
- **`isinstance`는 파싱 역할만 쓴다.** 밖의 데이터나 저장된 데이터를 타입 있는 값으로 바꾸는 곳이다. 그 밖에서는 닫힌 타입 위의 `match`로 좁힌다. 결과 하나만 처리하고 나머지를 넘기는 셸도 나머지 경우를 패턴으로 적는다.
- **모든 역할에서.** `typing.cast`, `# type: ignore`·`# pyright:` 주석, 몸이 `assert_never(...)` 하나가 아닌 와일드카드 `case`(`case _`, 이름 하나만 받는 `case x`, 그것을 품은 or 패턴)는 쓰지 않는다.
- **분기가 30개를 넘는 함수를 쓰지 않는다.** 분기는 조건, 반복, `case`, 예외 처리, 컴프리헨션, `assert`와 `and`·`or`로 잇는 조건 하나하나이고, 함수 안의 함수가 가진 것도 바깥 함수의 것으로 센다. 한도를 넘은 만큼이 위반의 수라서, 기준선에 있는 함수도 분기를 더하면 실패한다. 줄 수는 세지 않는다. 같은 모양의 단계를 늘어놓은 함수(`runtime/args.py`의 `serve_parser`)는 길어도 읽기 어렵지 않다. 넘는 함수는 하는 일마다 이름과 타입 있는 답을 가진 함수로 나눈다. `_part1`·`_part2`로 자르거나 지역 변수를 담기만 하는 클래스로 옮기지 않는다.
- **원시 타입.** 판단·모델·선언 모듈의 공개 함수, 공개 클래스의 공개 메서드(`__init__`·`__call__`·`__new__` 포함)의 매개변수와 반환, 공개 클래스의 필드에 `str`·`int`·`dict`를 쓰지 않는다. 별칭 뒤에 숨은 원시 타입도 어느 모듈의 별칭이든 펼쳐서 본다. 도메인 개념은 NewType·값 타입·`Literal`로 적는다. 사람이 쓰고 코드가 뜻을 읽지 않는 글(메모·답글·닫는 이유)은 [`limn.platform.text.FreeText`](../../src/limn/platform/text.py)로 적는다. 이 예외의 목록은 검사기의 `PRIMITIVE_ALIASES`이고, 항목을 더하는 것은 설계 리뷰 대상이다. `Any`는 basedpyright가 모든 모듈에서 맡는다(§R8).
- **역할이 없는 모듈.** 이름이 역할을 말하지 않는 모듈은 역할 자체가 위반이고, 역할의 import·I/O·원시 타입 규칙을 받지 않는다. 다른 역할이 그 모듈을 import하는 것도 위반이다(판단으로 확인되지 않은 것을 판단이 쓸 수 없다). 이름을 바꾸면 새 역할의 규칙이 그 모듈에 걸린다.
- **기준선.** 규칙이 들어올 때 있던 위반은 최상위 패키지마다 파일 하나인 `tools/fitness-baseline/<슬라이스>.json`(루트 파일은 `root.json`)에 모듈별·규칙별 수로 있다. 수가 오르면 실패하고, 내려가도 `--update`로 기준선을 내릴 때까지 실패한다. `--update`는 수를 올리지 않는다. 모듈을 옮길 때는 `--rename OLD=NEW`로 그 수를 옮기며, 새 이름의 역할이 새로 보는 규칙의 위반은 옮겨 오지 않으므로 먼저 고친다. 모듈을 여럿으로 나눌 때는 `--split OLD=NEW,NEW...`로 나눈 모듈들이 지금 가진 수를 받는다. 이때 규칙마다 나눈 모듈의 합이 원래 모듈의 수를 넘으면 거절한다. 이름이 역할을 말하지 않던 모듈에서 나온 모듈만 역할 없는 이름을 가질 수 있다.

결정의 경위는 [ADR-0041](../adr/0041-strict-backend-fitness-gates.md) D2–D5다.

## R12 뷰어의 이름은 온전한 낱말이고 주석에는 이력이 없다

뷰어 모듈(`src/limn/viewer/js/**/*.ts`)의 선언한 이름은 온전한 낱말이다. 낱말은 세 글자 이상이거나 `tools/viewer-names.json`의 허용 목록에 있는 두 글자 이하의 말이고, 허용 목록이 이 규칙의 유일한 예외다. 약어 목록의 낱말(`sel`·`msg`·`btn`·`vec` 등)은 길이와 상관없이 쓰지 않는다. 주석은 코드가 지금 무엇을 왜 하는지 쓰고, 릴리스 번호·이슈와 PR 번호·날짜 도장 같은 이력은 담지 않는다. 이력은 PR과 CHANGELOG에 있고, 현재 규칙은 Handbook 절과 ADR 번호로 가리킨다. 두 규칙은 ESLint 지역 규칙(`limn/plain-names`·`limn/no-history-comment`)이고 줄기만 하는 기준선이 센다(§R4). 규칙의 정의와 목록은 [viewer.md](viewer.md) §이름과 주석, 결정의 경위는 [ADR-0044](../adr/0044-viewer-name-and-comment-gates.md)다.

## 경계 집행과 검증의 한계

요청의 중복 JSON 키·반복 쿼리·단일값 보안 헤더와 잘못된 인코딩은 `web/request_input.py`와 처리기가 거부한다. 정상 클라이언트 형식과 거절 순서는 [api.md](api.md)가 정한다. `security/access.py`의 명시적 경로 목록은 새 등록을 기본 거부하고, 변경 진입점은 `PostAuthority`의 작업·대상·실행 범위를 검사한다. 일반 actor mapping은 저장용 데이터이며 변경 권한으로 받지 않는다.

원고 파일을 읽는 싱크는 `ManuscriptFile`만 받는다. 검사 생성자가 루트·점 이름·상태 폴더 제외 규칙을 적용하고, 실제 읽기는 no-follow 파일 디스크립터 순회로 심볼릭 링크 교체를 거부한다. Python은 생성자를 완전히 봉인하지 못하므로 발급 경로의 소스 가드와 타입 검사를 함께 쓴다. 소스 가드는 `test_authority.py`의 `test_production_authority_issuance_stays_at_the_boundary`와 `test_manuscript_files.py`의 `test_only_checked_factory_constructs_capabilities`이며, 생성자 호출 모양을 찾는 AST 검사라서 `_replace`·`copy`·`object.__setattr__` 같은 우회는 잡지 못한다. 봉인이 아니라 실수를 막는 장치다. 한 계산의 트리 경계 값 `TreeBounds`도 같은 방식이다. 직접 생성하면 오류이고 `tree_bounds`만 뿌리와 상태 폴더를 풀어 만들며, `test_tree_bounds.py`의 `test_only_the_platform_module_constructs_bounds`가 같은 AST 검사로 본다. 이미 신뢰된 상태·빌드 산출물의 경로와 원고 입력 경로는 소유 경계가 다르다. Git 실행은 검토된 명령 조립과 `platform/git.py`의 인자·환경·시간 제한을 유지하며, 일반 인자 배열에 이름만 붙인 타입으로 안전을 주장하지 않는다.

성질 테스트는 입력 파싱, 핀 전이 시퀀스, 값·범위·왕복·빌드 결과를 검증한다. 생성한 입력 밖의 모든 상태와 동시 실행 순서를 완전 탐색한다는 뜻은 아니다. private docstring의 내용과 테스트 대역의 적절성도 도구 통과만으로 증명되지 않는다. 문서화 규칙은 새로 쓰거나 고친 코드에 적용하며, 내용이 그대로인 이동이나 미수정 테스트 전체에 기계적인 설명을 덧붙이지 않는다.

**권한 행렬:** 역할 × 작업은 단위 수준(`test_authority.py`), 역할 × 핀 동작·읽기 경로는 HTTP 수준(`test_access_paths.py`의 `RoleMatrix`)에서 확인한다. [`test_build_access.py`](../../src/limn/security/tests/test_build_access.py)는 재빌드와 비교 빌드의 기존 역할 규칙을 HTTP로 확인한다. 재빌드는 owner·editor·agent에게 허용되고 viewer에게 거절되며, 비교 빌드는 네 역할 모두 허용된다. 거절된 요청은 원고·상태 파일과 빌드 상태를 바꾸지 않는다. 실제 PDF 발행은 도구가 있는 TeX 게이트에서 확인한다.

보안 검증에는 다음 공백이 있다. 고치는 변경은 해당 검사를 함께 더한다.

- **읽기 진입점 목록:** 등록된 모든 POST가 접근 표의 작업으로 선언되는지는 `test_authority.py`의 `test_every_registered_post_declares_an_operation`이 훑는다. GET 처리기는 경로를 선언하지 않는 클로저라 같은 방식으로 뽑을 수 없고, `/pages/`·`/vendor/pdfjs/`·`/vendor/pretendard/` 접두사는 통째로 허용되고, 이름은 그 경로의 검사(`platform/files.py`의 `vendor_file` 등)가 거른다. GET은 `check_read`의 경로 표와 새 등록의 기본 거부 검사가 대신 막는다.
- **주체별 작업 한도:** `viewer`도 부를 수 있는 `/api/pick`(SyncTeX 실행)과 비교 빌드는 주체별 한도가 없다. 비교 빌드 슬롯은 프로세스 전체가 나눠 쓴다. HTTP 서버의 `--max-connections N`은 기본 비활성인 리스너별 pending·active·idle 연결 입장 상한이다. 신원 전의 연결 수명을 제한하고 포화 소켓을 HTTP 전에 닫으며, 불확실한 실제 worker 시작은 기존 정리 뒤 nonzero 종료한다. 프록시 연결과 사람이 일대일이 아니므로 사용자 공정성·작업 비용·전체 FD 한도나 완전한 DoS 방어를 뜻하지 않는다. 희귀한 실패에서 다른 daemon 작업이 중단될 수 있고 전체 종료 SLA도 없다. 운영 예산과 활성화·옵션 제거 rollback은 [operations.md](operations.md) §선택형 연결 입장 상한, 실제 TCP·process·파일 관찰 한계는 [verification.md](verification.md)가 정한다. 출처: [ADR-0016 D1–D5](../adr/0016-optional-connection-admission.md#결정).
- **오류 응답:** 처리되지 않은 예외의 `500` 응답 본문에 `owner`·`editor`·`agent` 는 예외 문장을 받는다. 이 주체들은 내부 경로나 구현 세부를 볼 수 있다. 진단 가치와 오류 문장 계약 때문에 유지한다. `viewer` 와 입장 전에 실패한 요청은 고정 문장만 받는다([api.md](api.md) §오류 응답). [`test_errors.py`](../../src/limn/web/tests/test_errors.py)가 역할별 문장과 keep-alive 연결에서 앞 요청의 역할이 넘어오지 않는 것을 확인한다.

CI는 검토한 액션 코드를 실행한다. 워크플로 토큰은 `contents: read`이고 비밀을 쓰지 않는다. 외부 액션은 태그가 아니라 커밋 SHA로 고정한다. 태그는 검토 뒤에도 다른 코드로 옮겨질 수 있기 때문이다. 체크아웃은 `persist-credentials: false`로 토큰을 `.git/config`에 남기지 않는다. 액션 고정값은 Dependabot([`.github/dependabot.yml`](../../.github/dependabot.yml))이 매주 올린다. CI의 `setup-uv`는 uv `0.12.23`을 설치하고 [`pyproject.toml`](../../pyproject.toml)의 빌드 백엔드는 Hatchling `1.32.4`로 고정한다. 설치 게이트가 잠금 파일 밖에서 임의의 최신 도구·백엔드를 고르지 않게 하기 위해서다. [`test_ci_pins.py`](../../tests/architecture/test_ci_pins.py)는 액션·체크아웃 규칙과 이 도구·백엔드 버전 고정을 검사한다. 버전 고정은 다운로드한 배포 파일의 바이트까지 검증한다는 뜻은 아니다.

입력·권한 정책을 강화하는 변경은 동작 보존 리팩토링과 구분하고 [architecture.md](architecture.md) §멈춤 신호에 따라 설계한다.

적합성 검사(§R11)는 이름이 말하는 역할을 코드가 지키는지를 볼 뿐, 그 이름이 모듈이 하는 일과 맞는지는 리뷰가 본다. 검사는 AST만 읽으므로 `Path` 값의 I/O 메서드(`read_text`)·동적 import·런타임 속성 접근을 보지 못한다. 원시 타입 규칙은 `str`·`int`·`dict`만 보고 `float`·`bytes`·`object`는 보지 않는다. 기준선 파일의 수를 손으로 올리는 변경은 검사가 막지 못하므로 `ENTRYPOINT_IMPORTS`의 변경처럼 설계 리뷰 대상이다.
