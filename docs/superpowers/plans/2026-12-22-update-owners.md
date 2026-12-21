# 소유자별 설치 승인과 계정 단위 실행

[설계](../specs/2026-12-22-update-owners-design.md) 7e9d942d 에 기록한 2026-12-22 소유자의 복수 관리자·즉시 업데이트·동시 실행 방지 승인을 따른다.
## handbook-read 결과

### 현재 권위와 상태

- 목적과 범위는 docs/handbook/purpose.md, 실제 버전은 src/limn/__init__.py에 있다.
- docs/handbook/instances.md와 src/limn/administration/update_viewer_service.py에서 운영 계정당 서버 한 곳, 인증 방식 하나, 로그인 하나를 허가한다. src/limn/security/people_store.py는 소유자 여러 명을 지원한다.
- docs/handbook/api.md와 src/limn/administration/update_request_service.py에서 서버당 승인 후보 하나를 관리한다. docs/handbook/architecture.md와 src/limn/runtime/activity.py는 요청자 본인의 활동만 유예에서 제외한다.

### 지켜야 할 현재 불변식

HTTP 계약과 핀 저장 형식, 설치 출처, 승인 시점과 실행 시점의 권한 검사, 만료·복구·격리 및 계정 잠금을 유지한다.

### 설계 이유와 제약

CLI가 한 번에 전체 허가 목록을 교체한다. 한 명은 기존 형식을 유지한다. 여러 명은 같은 서버와 인증 방식에 로그인별 고유 허가 식별자를 둔다. 목록 교체 시 모든 식별자를 바꾸며, 철회 시 목록을 비운다. 후보와 결과는 본인만 사용할 수 있다. 다른 소유자도 최근 활동 중이면 기존 보호를 적용한다.

### 충돌·미확인

단일 후보를 그대로 쓰면 두 번째 조회가 첫 후보를 덮어쓴다. 로그인별로 보관하고, 설치 요청은 기존 단일 대기열로 보낸다. 잘못된 목록은 전체 거부한다. 이전 버전으로 복귀하면 복수 허가는 사용할 수 없으며 운영자가 단일 허가를 다시 지정할 수 있다.

## 작업과 검증

- [ ] Step 1: src/limn/administration/update_{schedule_service,viewer_parse,viewer_service,request_service}.py와 tests/test_viewer_update.py를 변경한다. pytest로 기존 권한의 호환성, 교차 승인 거부, 단일 대기열을 확인하고 구현을 커밋한다.
- [ ] Step 2: docs/handbook/{instances,api,architecture}.md와 README 두 벌에 적용 범위를 반영한다. 경계·타입·Handbook 검사 후 문서와 릴리스 정보를 커밋한다.
