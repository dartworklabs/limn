# 계정별 자동 업데이트 구현 계획

목표는 사용자가 켠 계정에서만 안정 릴리스를 설치하고, 사용 중에는 기다리며, 교체 실패 시 오프라인으로 복구하는 것이다. 소유자는 2026-12-19에 [설계](../specs/2026-12-19-account-auto-update-design.md) `bb9c9d00`을 명시적으로 승인했다.

## handbook-read 결과

### 현재 권위와 상태

- **질문 종류** — 현재 실재, 현재 계약, 결정 이유와 변경 의도
- **role** purpose · **path** docs/handbook/purpose.md · **실제 정본** 인스턴스 구성과 상태 디렉터리, Git 태그와 CHANGELOG.md · **확인한 현재값** 원고별 데이터와 배포 버전은 독립이다.
- **role** 일반 주제 · **path** docs/handbook/instances.md · **실제 정본** src/limn/administration/instance_update.sh, instance_lifecycle.sh, systemd/limn@.service · **확인한 현재값** 수동 명령은 최고 태그를 uv로 설치하고 실행 중이던 유닛만 재시작한다. 종료 코드 0은 401 경고도 포함한다. 복구는 이전 태그 재설치다.
- **role** architecture · **path** docs/handbook/architecture.md · **실제 정본** src/limn/web/handler.py, connections.py, src/limn/platform/effects.py · **확인한 현재값** GET은 저장과 작업 예약을 하지 않는다. 서버의 수락 루프와 요청 처리는 분리된다.
- **role** 일반 주제 · **path** docs/handbook/workflow.md · **실제 정본** src/limn/__init__.py, Git 태그, GitHub Release · **확인한 현재값** main CI를 확인하고 태그를 올린 뒤 정식 릴리스를 게시한다.
- **role** verification · **path** docs/handbook/verification.md · **실제 정본** src/limn/administration/tests/test_instances.sh, tests/architecture, .github/workflows/ci.yml · **확인한 현재값** 관리자 명령, 설치, 경계, 호환성과 회귀를 검사한다.

### 지켜야 할 현재 불변식

1. 서버는 표준 라이브러리만 쓴다. GET에서 파일을 쓰거나 작업을 시작하지 않는다. 인증, API와 pins.md는 바꾸지 않는다.
2. 운영 계정의 설정과 생성 표시가 있는 유닛만 관리한다. 비활성 인스턴스는 시작하지 않는다. 원고와 인스턴스 상태 파일, 공개 주소를 수정하지 않는다.
3. 수동 업데이트의 옵션과 종료 코드, 실행 환경과 PATH 보존, 타 계정 포트로 토큰을 보내지 않는 규칙을 지킨다.

### 설계 이유와 제약

- **role / path** 일반 주제 · docs/handbook/instances.md · **이유·감수한 비용·적용 조건** 한 설치를 여럿이 공유한다. 하나라도 바쁘면 그 계정 전체가 기다린다. 요청을 보낸 사람 명단은 읽기 전용 사용과 에이전트 활동을 놓친다.
- **role / path** architecture · docs/handbook/architecture.md · **이유·감수한 비용·적용 조건** 조회가 서버 상태를 영속 변경하지 않도록 사용 여부는 프로세스 메모리와 systemd의 일시적 서비스 상태로 전달한다.

### 충돌·미확인

기존 수동 복구는 앱 사본을 보관하지 않는다. 자동 모드에 한해 복구용 패키지와 진행 기록을 계정에 보관하는 예외를 추가한다. 일반형 변경으로 새 비동기 흐름과 저장 자료에 대한 검토가 필요하다.

## 병렬 작업 1. 서버 사용 신호

- [ ] Step 1: src/limn/web/tests와 runtime/tests에서 활동과 무활동, 빌드, 통지 실패 검사를 먼저 작성한다. 기존 서버는 신호를 보내지 않아 실패해야 한다.
- [ ] Step 2: src/limn/web, runtime, administration/systemd/limn@.service에 요청별 메모리 기록과 수락 루프 통지를 연결한다. 해당 pytest에서 GET 무쓰기와 호환성을 확인하고 서버 변경을 커밋한다.

## 병렬 작업 2. 설치 자료

- [ ] Step 1: src/limn/administration/tests에서 후보 필터, 출처와 오프라인 설치를 대역으로 검사한다. 시험판과 잘못된 출처를 거절해야 한다.
- [ ] Step 2: src/limn/administration의 릴리스 조회와 패키지 준비를 구현한다. pytest와 격리 설치를 통과하면 커밋한다.

## 병렬 작업 3. 인스턴스 확인

- [ ] Step 1: src/limn/administration/tests에서 사용 중, 알 수 없는 신호, 중지 상태와 복구 대상 회귀를 검사한다.
- [ ] Step 2: src/limn/administration에서 systemd 상태 판정과 재시작 확인을 구현한다. 잘못된 버전과 401을 성공으로 보지 않는지 pytest로 확인하고 커밋한다.

## 통합 작업 4. 명령과 복구

- [ ] Step 1: src/limn/administration/tests에서 타이머, 경합, 중간 종료와 실패 복구 검사를 먼저 작성한다. 실패한 후보를 반복 적용하지 않아야 한다.
- [ ] Step 2: src/limn/cli.py와 administration에 예약, 잠금, 트랜잭션과 별도 복구 진입점을 연결한다. 명령과 복구 pytest 및 test_instances.sh를 통과하면 커밋한다.

## 통합 작업 5. 검증과 문서

- [ ] Step 1: 격리 환경에서 설치 성공, 부분 실패, 강제 종료 복구와 기존 인스턴스 불변을 확인한다. Ruff, 타입, 경계, fitness, 관련 pytest를 실행한다.
- [ ] Step 2: docs/handbook, README 두 벌, skill/SKILL 두 벌과 CHANGELOG.md를 실제 계약에 맞춰 동기화한다. 설치 안내와 문서 검증을 통과하면 커밋한다.
