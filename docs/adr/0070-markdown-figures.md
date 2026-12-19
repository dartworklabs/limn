# ADR-0070: Markdown 그림은 각 판에서 읽고 Mermaid 핀은 원문에 둔다

| | |
| --- | --- |
| **번호** | ADR-0070 |
| **제목** | Markdown 그림은 각 판에서 읽고 Mermaid 핀은 원문에 둔다 |
| **상태** | 승인됨 |
| **부분 대체** | [ADR-0031](0031-markdown-rendered-compare.md) D8의 그림 읽기와 D3의 블록 비교 기준 |
| **출처** | [설계서](../superpowers/specs/2026-12-19-markdown-figures-design.md), [계획](../superpowers/plans/2026-12-19-markdown-figures.md) |

## 맥락

원고의 그림 경로를 유지하고 내용만 바꾸는 경우가 많다. 양쪽에서 현재 파일을 읽으면 과거 결과를 다시 볼 수 없고, 그림만 고친 커밋이 목록에서 빠진다. Mermaid로 그린 절차도는 원문만 보면 검토하기 어렵지만, 생성한 도형에 붙인 핀은 렌더러가 바뀌면 근거를 잃는다.

## 결정

- **D1.** Markdown의 변경사항 화면은 `images=1`로 확장 이력을 요청한다. 서버가 등록 문서의 판별 원문에서 직접 확인한 그림 경로와 Git 객체를 대응한다. 비교 양끝과 참조 순번으로만 그림을 읽는다. 기존 원문 이력 요청과 핀별 소스 diff는 유지한다.
- **D2.** 그린 비교의 블록 열쇠에 양쪽에서 확인한 그림의 내용 식별자를 넣는다. 같은 위치의 같은 경로에서 내용이 달라지면 한 곳에서 두 판을 보여 준다. 확인할 수 없는 판은 대체 글과 사유를 보인다. 이미지 확대는 핀 선택과 분리한다.
- **D3.** Mermaid 흐름도와 시퀀스는 필요한 순간에만 같은 출처의 독립 worker에서 그린다. 허용한 정적 도형과 글자만 새 SVG 요소로 만든다. 원문 코드가 비교 단위이며 블록·줄·문구 핀의 근거다.

## 결과

서버는 그림 이력을 읽는 Git 작업량을 제한하고 그림 이력 누락 가능성을 응답으로 알린다. 확인할 수 없는 문법, 원격 이미지와 워커가 그릴 수 없는 코드는 각각 대체 글과 원문으로 읽는다. 배포판에는 렌더러와 사용권 고지가 들어간다. 뷰어를 실행하는 곳에는 Node가 필요 없다.

## 검증

[그림 이력 시험](../../src/limn/revisions/tests/test_revision_images.py), [그린 비교 시험](../../src/limn/viewer/tests/test_viewer_md_compare.py), [Mermaid 브라우저 시험](../../src/limn/viewer/tests/test_viewer_markdown_diagrams.py)과 [worker 시험](../../tools/tests/mermaid_worker.test.mjs)이 경계를 지킨다.
