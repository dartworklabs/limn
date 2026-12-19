# Markdown 그림 이력과 Mermaid 구현

목표는 같은 경로에서 교체한 그림을 커밋별로 비교하고 Mermaid를 원문 줄 핀과 함께 읽는 것이다. [설계안](../specs/2026-12-19-markdown-figures-design.md) `036e8c06`을 소유자가 2026-12-19 두 단계 모두 승인했다.

## 현재 권위와 상태

질문 종류는 현재 실재·현재 계약·변경 의도다.

| role | path | 실제 정본 | 확인한 현재값 |
| --- | --- | --- | --- |
| purpose | docs/handbook/purpose.md | 등록 문서와 원고 파일 | Markdown은 빌드 없이 읽으며 원격 그림과 원시 HTML은 그리지 않는다. |
| architecture | docs/handbook/architecture.md | 서버 읽기 경계와 뷰어 페이지 정책 | 서버 런타임은 표준 라이브러리만 쓰고 새 번들과 읽기 경로는 설계를 거친다. |
| 일반 주제 | docs/handbook/api.md | HTTP 계약, src/limn/revisions/core.py | 이력은 등록한 Markdown 파일 하나다. revision-source가 비교할 두 판을 판정한다. |
| 일반 주제 | docs/handbook/viewer.md | src/limn/viewer/js/markdown/ 및 그린 비교 | 두 판 모두 현재 트리의 그림을 읽는다. mermaid 울타리는 코드로 표시한다. |
| 일반 주제 | docs/handbook/workflow.md | 설계 승인·화면 검토 절차 | API 계약은 승인 후 구현하고 화면 변경은 병합 전 네 기기군에서 전후를 보인다. |
| verification | docs/handbook/verification.md | 브라우저 시험과 경계 검사 | 실제 서버 응답, 화면 동작과 페이지 정책을 함께 확인한다. |

### 지켜야 할 현재 불변식

등록 문서의 읽기 권한과 Git 이력 범위를 요청마다 확인한다. GET은 디스크를 쓰거나 원격을 호출하지 않는다. 원고를 실행하지 않는다. 페이지 정책을 넓히지 않고, 핀의 근거는 원문 줄로 유지한다. 기존 API 호출, 핀 레코드와 `pins.md`의 뜻은 유지한다.

### 설계 이유와 제약

- 일반 주제 / docs/handbook/viewer.md 및 docs/handbook/api.md — 현재 [ADR-0031 D8](../../adr/0031-markdown-rendered-compare.md)은 과거 그림 대신 현재 트리를 사용한다. 이 조항을 대체하고 D3의 비교 기준에 그림 내용 식별자를 추가한다. D1의 원문 한 파일 제한과 D6의 핀별 소스 범위는 유지한다. 변경 결정은 새 ADR에 남긴다.
- architecture / docs/handbook/architecture.md — [ADR-0030 D1–D4](../../adr/0030-markdown-tree-images-and-document-links.md)의 트리 경계·응답 격리·줄 핀을 유지한다. 과거 그림은 현재 원고에 없을 수 있으므로 허가된 판과 그 판의 참조를 함께 확인한다.
- verification / docs/handbook/verification.md — 원고가 브라우저와 서버의 입력이다. 정상 동작과 함께 네트워크 차단, 권한 회수, 다른 문서로 넘어가는 경우를 시험한다.

### 충돌·미확인

현재 서버에는 Markdown 전체 파서가 없다. 브라우저가 보내는 경로는 참조의 증거가 될 수 없다. 첫 단계에서 서버가 독립적으로 입증할 수 있는 표기만 지원한다. Mermaid의 한글 글꼴과 배치, 실제 배포 번들의 크기와 라이선스는 채택 전 검증 대상이다.

## 1. Git 그림 읽기 (서버 커밋)

- [x] Step 1: src/limn/revisions/tests/에 같은 경로의 서로 다른 Git 그림과 권한·경로·크기 거절을 재현한다. 새 경로가 없는 상태에서 실패를 확인한다.
- [x] Step 2: src/limn/revisions/와 src/limn/documents/assets.py의 검사로 이력 창과 각 판의 참조를 묶는다. pytest로 그림만 바뀐 커밋과 원문 이력의 분리를 확인한다.

공통 계약은 images=1을 붙인 revisions, revision-source, revision-diff다. revisions의 그림만 바뀐 행은 images_only=true를 더한다. revision-source의 각 side에 images 배열을 추가한다. 항목은 {ref: 양의 정수, line: 1부터 세는 원문 줄, path: 원고 트리 기준 상대 경로, oid: Git blob ID 또는 null, status: "ok" 또는 사유}다. 읽기는 /api/revision-asset?doc=…&commit=…[&base=…]&side=old|new&ref=… 이다. Git 파일 누락 등은 현재 그림으로 바꾸지 않는다.

## 2. 그림 변경 표시 (뷰어 커밋)

- [x] Step 1: src/limn/viewer/tests/test_viewer_md_compare.py와 별도 통합 시험에서 같은 경로와 다른 바이트를 확인한다.
- [x] Step 2: src/limn/viewer/js/revisions/ 및 markdown/에서 판과 참조를 연결한다. 브라우저에서 이전·이후 확대, 좁은 칸, 바뀐 곳 이동을 확인한다.

## 3. Mermaid (번들 및 화면 커밋)

- [x] Step 1: src/limn/vendor/에 필요한 두 유형만 담고 렌더러 출처와 한도를 검증한다. 전용 워커 진입점은 /vendor/mermaid/worker.mjs, 요청은 {code:string}, 응답은 {svg:string} 또는 {error:string}이다. 워커는 한 작업만 처리한다. 한글 흐름도와 시퀀스를 확인한다.
- [x] Step 2: src/limn/viewer/js/markdown/에서 출력 검사와 도형 재구성, 원문 전환, 줄 핀, 비교 및 제한 시 원문 복원을 구현한다. pytest와 실제 브라우저로 저장·이동·격리를 확인한다.

## 4. 통합과 기록 (문서 커밋)

- [x] Step 1: npm run build:check, npm run typecheck, npm test, 관련 pytest와 경계 검사로 통합을 검증하고 네 기기군의 화면을 비교한다.
- [x] Step 2: docs/adr/ 및 docs/handbook/에 결정과 계약을 동기화하고 문서 검사를 통과한다.
