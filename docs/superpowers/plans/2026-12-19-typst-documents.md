# Typst 원고 지원 계획

[설계와 소유자 승인](../specs/2026-12-19-typst-documents-design.md) 판 `4f69e220`에 따라 PDF와 줄 단위 주석을 직접 연결한다.

## 현재 권위와 상태
목적(purpose, `docs/handbook/purpose.md`)과 실제 정본 `runtime/documents.py`는 아직 Typst를 제외한다. 일반 주제 `docs/handbook/api.md`가 계약 정본이다.
## 지켜야 할 현재 불변식
구조(architecture, `docs/handbook/architecture.md`)의 표준 라이브러리, 원본 불변, 발행본 격리, 핀 잠금과 읽기 경계를 유지한다.
## 설계 이유와 제약
일반 주제 `docs/handbook/build-sync.md`, `domain.md`의 발행본과 위치 대응을 유지한다. 그림 핀의 판정 정책은 원고에 적용하지 않는다.
## 충돌·미확인
승인된 일반형 변경이다. 검증(verification, `docs/handbook/verification.md`)의 환경별 결과와 제한을 보고한다.

## 1. 등록과 컴파일
- [x] Step 1: `src/limn/administration/tests`에 단일·복수 문서 등록 사례를 추가하고 실패를 확인한다. `serve_documents.py`, `instance_documents.sh`, `runtime/documents.py`를 수정해 pytest와 인스턴스 검사를 통과시킨다.
- [x] Step 2: `typst/` 도구에서 프로젝트 파일과 글꼴을 읽고 레이아웃과 PDF를 한 번에 만든다. cargo test와 실제 한글 PDF로 확인한다. 등록 및 도구가 첫 커밋 단위다.
## 2. 발행과 위치
- [x] Step 3: `src/limn/builds/`에 빌드·감시·지도 검사를 연결한다. 자동 재빌드, 오류 후 직전 정상본 보존, 이전 빌드 조회를 확인한다. 발행이 두 번째 커밋 단위다.
- [x] Step 4: `src/limn/pins/location/`에서 실제 선택과 줄 상자를 연결한다. pytest로 이동과 제안 원문 대조를 확인한다. 위치 처리가 세 번째 커밋 단위다.
## 3. 운영과 검수
- [x] Step 5: `src/limn/viewer/js/`의 문서 능력과 표시를 수정하고 npm run build, 브라우저 검증과 화면 비교를 수행한다. 뷰어가 네 번째 커밋 단위다.
- [x] Step 6: `docs/handbook/`, `docs/adr/`, README와 skill 두 언어판, 설치·검증 절차를 동기화한다. AGENTS.md의 검사와 원격 main 대조로 마친다. 문서와 배포가 마지막 커밋 단위다.
