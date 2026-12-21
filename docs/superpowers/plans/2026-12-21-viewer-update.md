# 설정에서 버전 확인과 즉시 업데이트

[설계](../specs/2026-12-21-viewer-update-design.md) b7ed32aa를 2026-12-21 소유자가 승인했다. 공식 릴리스를 조회하고 지정 소유자가 한 번 확인한 버전만 안전하게 설치한다. 일반형으로 진행한다.

## handbook-read 결과

### 현재 권위와 상태

질문 종류는 현재 실재, 현재 계약, 결정 이유와 변경 의도다.

| role | path | 실제 정본 | 확인한 현재값 |
| --- | --- | --- | --- |
| purpose | docs/handbook/purpose.md | src/limn/__init__.py, GitHub Release | 실행 버전과 최신 배포 버전은 독립이다. |
| architecture | docs/handbook/architecture.md | src/limn/web/handler.py, src/limn/runtime/activity.py | GET은 작업을 예약하지 않는다. 전체 메타와 허가된 쓰기는 최근 사용 시각을 갱신한다. |
| 일반 주제 | docs/handbook/operations.md, docs/handbook/api.md | src/limn/security/access.py | 원고 서버별 사람과 역할을 판정한다. 계정 전체의 설치 권한은 없다. |
| 일반 주제 | docs/handbook/instances.md | src/limn/administration/update_schedule_service.py, update_transaction_service.py, update_fleet_service.py | 매시간 계정 단위로 검사한다. 같은 설치를 쓰는 서버들의 활동을 확인하고 교체 실패 때 복구한다. |
| 일반 주제 | docs/handbook/viewer.md | src/limn/viewer/js/documents/flow-connection.ts, flow-updates.ts | /api/version으로 서버가 바뀌면 새로고침을 안내한다. |
| 일반 주제 | docs/handbook/workflow.md | AGENTS.md, 작업 절차와 릴리스 절 | 새 권한·저장·비동기 작업은 사전 검토하고 화면 변경은 기기군별로 비교한다. |
| verification | docs/handbook/verification.md | tests/architecture, src/limn/administration/tests, src/limn/viewer/tests | 경계, 설치, 복구와 화면 동작을 검증한다. |

### 지켜야 할 현재 불변식

서버는 표준 라이브러리만 사용한다. 같은 출처 검사와 권한 경계를 유지한다. GET은 저장하거나 설치 작업을 예약하지 않는다. 기존 HTTP 응답, 준비 검사 권한과 pins.md 형식을 유지한다. 계정 잠금과 설치 출처 검증, 오프라인 복구, 대상 재검증을 유지한다.

### 설계 이유와 제약

- 일반 주제 / docs/handbook/instances.md — 여러 원고가 계정 설치 하나를 공유한다. 원고 소유자가 다른 원고의 재시작까지 결정하지 않도록 설치 권한을 운영자가 명시한다.
- architecture / docs/handbook/architecture.md — 서버가 교체되는 동안에도 복구가 동작하도록 서버 프로세스 밖의 기존 계정 업데이트 경로를 사용한다.
- 일반 주제 / docs/handbook/viewer.md — 초안이 남을 수 있어 서버 복귀 후 사용자가 새로고침한다.

### 충돌·미확인

기존 계정 자동 업데이트 설계는 외부 실행 API를 범위에서 제외했다. 이 설계는 수동으로 승인한 별도 실행 경로를 추가한다. ADR-0071 D1·D2의 예약 규칙과 D3의 복구, ADR-0072의 준비 검사 범위는 유지한다. 수동 실행의 제한된 유휴 예외와 권한 위임은 후속 ADR에 명시한다. 운영 계정별 허가 대상은 추정하지 않는다.

## Task 1 — 계정과 활동 경계

- [x] Step 1: src/limn/runtime/tests/test_activity.py와 src/limn/administration/tests에 본인 외 사용과 후보 변경을 차단하는 실패 테스트를 쓴다.
- [x] Step 2: src/limn/runtime/activity.py와 src/limn/administration/update_*에 대상 고정, 수동 요청과 별도 유닛, 허가 설정, 복구 연동을 구현한다. pytest로 예약 동작과 동시 실행 거절을 확인한다.

커밋 지점은 계정 실행 경로와 테스트다.

## Task 2 — 서버에 연결

- [ ] Step 1: src/limn/security 및 src/limn/administration/tests에서 신원·역할·일회성 승인과 거절, 조회 오류와 권한 철회를 검사한다.
- [ ] Step 2: src/limn/security/access.py, src/limn/web/handler.py, src/limn/server.py에 세 경로를 연결한다. tools/check_boundaries.py와 pytest로 설치 권한이 확대되지 않는지 확인한다.

커밋 지점은 HTTP 경로와 테스트다.

## Task 3 — 설정과 검증

- [ ] Step 1: src/limn/viewer/tests에 설정의 확인·취소·적용·재연결·보류와 초안 보호 시나리오를 작성한다.
- [ ] Step 2: src/limn/viewer의 템플릿, TypeScript, CSS, 번역과 배포 파일을 맞춘다. 네 기기군에서 변경 전후와 접근성을 확인한다.
- [ ] Step 3: docs/handbook의 관련 주제를 맞추고 정적 검사, 설치 셸 테스트, 브라우저 회귀 및 모의 교체 테스트를 실행한다. 실서버 교체는 포함하지 않는다.

커밋 지점은 뷰어와 문서다.
