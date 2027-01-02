# 검증 — 무엇을 재고 언제 합격인가

이 topic은 Limn의 변경이 합격인지 판단하는 게이트를 모은다. 각 게이트마다 무엇을 재는지, 어떤 변경에서 돌리는지, 어떻게 돌리는지, 무엇이면 통과인지, 그리고 통과가 무엇까지 보장하는지를 적는다. PR을 올리기 전, 리뷰할 때, 새 테스트나 CI 단계를 더할 때 읽는다. 게이트를 더하거나 합격 기준을 바꾸면 이 파일을 같은 변경에서 고친다.

> **한눈에**
>
> - 머지를 막는 게이트와 정보만 주는 검사의 구분: §게이트와 정보 검사
> - 자동 게이트: §1 파이썬 테스트, §2 인스턴스 관리자 테스트, §3 설치 스모크, §8 정적 검사, §9 타입 검사, §10 기능 경계 검사, §11 모듈 역할 검사
> - 불안정한 테스트를 막는 규칙(상태를 기다리고, 시계를 얼린다): §브라우저 테스트의 기다림, 생긴 뒤의 처리: §불안정한 테스트
> - 글자 너비에서 정해지는 검사의 전제(어떤 Chromium이든 소수 전진폭): §브라우저 테스트의 글자 너비
> - 브라우저 시험이 페이지 정책(CSP)을 지키는지와 강제 시험: §브라우저 테스트의 페이지 정책
> - 사람이 확인하는 게이트: §4 에이전트 계약 호환, §5 화면 실측
> - 아직 없는 게이트: §6 정량 게이트가 없는 영역
> - 문서 자동 검사: §사용 안내서 HTML 빌드, §7 Handbook 출판의 `check`
> - 문서 출판: §7 Handbook 출판
> - 동작을 바꾸지 않는 구조 변경의 증명: §구조 이동의 동작 불변 증명(차등 비교)
> - 결과 보고 규칙: §결과를 보고하는 법

## Typst 확인

`cargo test --locked --manifest-path typst/Cargo.toml`로 조각 묶기와 찍힌 글의 줄([ADR-0108](../adr/0108-typst-lines-by-trial.md))을 검사한다. 무작위로 지은 문서에서 쓰지 않은 줄을 썼다고 하지 않는지도 본다. 드래그의 답을 고르는 규칙은 [`test_line_map_rules.py`](../../src/limn/builds/tests/test_line_map_rules.py)가 속성 시험과 함께 본다. 같은 경로에 `cargo build --locked --manifest-path typst/Cargo.toml`로 도구를 만들고 `PATH="$PWD/typst/target/debug:$PATH" uv run pytest -q -rs src/limn/builds/tests/test_typst.py`를 실행한다. CI의 `typst` 작업은 Poppler와 도구를 모두 확인한다. 실제 PDF에서 독립적으로 얻은 좌표, 포함 파일, 제안 충돌, 이전 화면, 실패 후 복구를 검사한다. 같은 PATH에서 Chromium을 설치하고 `LIMN_TEST_REQUIRE_BROWSER=1 uv run pytest -q -rs src/limn/viewer/tests/test_typst_browser.py`를 실행하면 실제 PDF에서 드래그한 줄의 수정 제안이 새로고침 뒤에도 보이는지 검사한다.

## 컨테이너의 TeX 확인

`src/limn/builds/tests/test_tex_container.py`에서 실제 컨테이너를 띄우는 테스트는 `LIMN_TEST_TEX_IMAGE`가 이미지를 가리킬 때만 돌고, 없으면 건너뛴다. 로컬에서는 `docker build -t limn-tex:test - < src/limn/builds/tex_image/Dockerfile`로 이미지를 만들고 `LIMN_TEST_TEX_IMAGE=limn-tex:test uv run pytest -q -rs src/limn/builds/tests/test_tex_container.py`를 실행한다. CI의 `tex-container` 작업이 패키지에 든 Dockerfile로 같은 일을 한다. 봉인한 빌드([build-sync.md](build-sync.md) §봉인한 빌드)는 `test_sealed_containers.py`가 같은 변수로 확인한다. 토큰 파일, 저장소, 다른 논문, 소켓, 네트워크를 읽으려는 원고가 아무것도 얻지 못하는지 보고, 같은 물음을 호스트에서 돌려 물음 자체가 맞는지도 본다. HWP·Word와 Typst의 봉인은 각각 `LIMN_TEST_OFFICE_IMAGE`와 PATH의 `limn-typst`가 있을 때 돈다. 컨테이너가 빌드 사본만 보는지, 시간을 넘긴 빌드가 컨테이너 안에서도 멈추는지, 서버가 강제로 끝나면 컨테이너가 사라지는지 확인한다. 세션은 Docker 없이 `test_tex_sessions.py`가 검사한다. 다른 테스트가 띄운 서버는 Docker에 닿지 않는다. 루트 `conftest.py`가 `DOCKER_HOST`를 없는 주소로 두고, 실제 컨테이너 테스트만 원래 값을 되돌린다.

## HWP·Word 도구 확인

실제 rhwp와 LibreOffice로 문서를 그리는 테스트는 `LIMN_TEST_OFFICE_IMAGE`가 이미지를 가리킬 때만 돈다. `docker build -t limn-office:test - < src/limn/builds/office_image/Dockerfile`로 이미지를 만들고 `LIMN_TEST_OFFICE_IMAGE=limn-office:test uv run pytest -q -rs src/limn/builds/tests/test_office_container.py src/limn/paragraph_edit/tests/test_edited_documents.py`를 실행한다. CI의 `office-container` 작업이 같은 일을 한다. 세 형식의 표 칸, 글상자, 각주에서 문단을 찾는지, `limn para`로 고친 글이 다시 그린 쪽에 나오는지 확인한다.

한글과 Word가 고친 파일을 여는지는 자동으로 확인할 수 없다. 고치는 코드를 바꾸면 릴리스 전에 사람이 `.hwp`·`.hwpx`·`.docx`를 하나씩 고쳐 두 프로그램에서 열어 본다.

## 합격의 뜻

Limn에서 "테스트가 녹색"은 합격의 필요조건이지 충분조건이 아니다. 내부 구현 세부나 목(mock)을 어설프게 고정한 녹색 테스트는 거짓 경보(false alarm)를 숨길 수 있다. 테스트는 구조가 아니라 관찰 가능한 동작(Kent Beck's Test Desiderata, Khorikov의 리팩토링 내성)을 고정해야 하며, 순수 함수는 출력 기반으로, 도메인 불변식은 성질 기반(PBT; Hypothesis)으로, 그리고 테스트를 의도적으로 실패시켜 보지 않은 테스트(변이 테스트 / red 단계)는 신뢰하지 않는다([code-style-roadmap.md](code-style-roadmap.md) §R9).

[architecture.md](architecture.md) §채택한 설계 축에서 정한 검수 진실원은 세 겹이다.

1. 자동 테스트가 동작과 불변식을 올바르게 검증하며 녹색이다.
2. 에이전트 계약(`pins.md`, HTTP API)이 호환을 지킨다.
3. 화면을 바꿨다면 실제 화면에서 규칙대로 보이는지 실측했다.

게이트는 머지 전에 막는다. CI([`.github/workflows/ci.yml`](../../.github/workflows/ci.yml))가 `main` 푸시와 모든 PR에서 돈다. 릴리스 태그 푸시에서는 돌지 않는다. 태그는 `main` 푸시의 CI가 방금 검사한 머지 커밋을 가리키고, 태그 실행의 결과를 읽는 곳이 없다(`limn update`는 CI 상태를 묻지 않고 태그를 설치한다).
같은 PR에 새 커밋이 올라오면 이전 커밋의 진행 중인 CI를 취소하고 새 트리의 전체 게이트를 실행한다. `main` 실행은 실행별 그룹을 써서 서로 취소하거나 대기열에서 밀어내지 않는다.

### 같은 머지 트리의 검사 결과 재사용

PR에서는 전체 검사를 실행한다. `tree`는 체크아웃한 커밋과 실행 대상이 같은지 확인한다. `main` 대상 PR의 `verified` 작업은 모든 검사 결과가 성공인 경우에만 통과하며, 작업 이름에 실제 체크아웃한 파일 트리와 기준 커밋을 기록한다. 필수 브라우저 종합 검사는 PR에서 항상 실행하고 한 부분이라도 실패·취소·생략되면 실패한다.

`main` 푸시는 항상 해당 커밋으로 설치 검사를 실행한다. [재사용 판정](../../tools/ci_reuse.py)은 부모가 둘이고 첫 부모가 푸시 직전의 `main`인 경우에만 둘째 부모를 머리로 둔 같은 저장소의 PR 실행을 공개 Actions API에서 읽는다. 같은 워크플로의 성공한 실행에서 트리와 기준 커밋이 모두 일치하고 전체 작업 목록이 빠짐없이 성공했을 때만 나머지 검사를 재사용한다. 실행 요약에 원래 검사 링크를 남긴다. 직접 푸시·스쿼시·서로 다른 트리·외부 포크·기록 누락·조회 실패는 전체 검사를 거친다. 토큰이나 추가 권한은 쓰지 않는다.

### 게이트와 정보 검사

게이트는 모든 PR의 CI에서 돌고 실패하면 머지를 막는 검사다. 나머지 검사는 판단에 정보를 줄 뿐이다. 게이트를 더하거나 빼면 이 표를 같은 변경에서 고친다.

| 검사 | 게이트 여부 | 명령 | 설정 위치 |
| --- | --- | --- | --- |
| §1 파이썬 테스트(§4·§5의 자동 부분 포함) | 게이트 | `uv run pytest -q -rs` | `ci.yml`의 `test`·`macos`·`tex` 작업, Linux 브라우저 부분(`browser.yml`), `pyproject.toml`의 `[tool.pytest.ini_options]` |
| macOS 실제 브라우저 키보드 흐름·대체 글꼴 잉크·테스트 글꼴 격리 | 게이트 | `uv run pytest -q -rs -n 2 -m browser src/limn/viewer/tests/test_viewer_search.py::SearchKeys src/limn/viewer/tests/test_viewer_search.py::SearchShortcutFocus src/limn/viewer/tests/test_viewer_search.py::SearchScope src/limn/viewer/tests/test_viewer_search.py::SearchInk::test_the_fields_text_is_on_its_neighbours_line_in_fallback_fonts src/limn/viewer/tests/test_viewer_doc_overflow.py::WithSearch src/limn/viewer/tests/test_viewer_assignee.py::TwoPeopleWithOneName src/limn/viewer/tests/test_viewer_input.py::HangulInkInClippingBoxes src/limn/viewer/tests/test_viewer_size_alignment.py::LabelInkCentre tests/test_browser_font.py::BrowserFontProvision` | `ci.yml`의 `macos-browser` 작업 |
| §2 인스턴스 관리자 테스트 | 게이트 | `bash src/limn/administration/tests/test_instances.sh` | `ci.yml`의 `instances` 작업 |
| §3 설치 스모크 | 게이트 | `uv tool install .` 뒤 설치된 명령과 패키지 내용 확인 | `ci.yml`의 `install` 작업 |
| §8 정적 검사, §9 타입 검사, §10 기능 경계 검사, §11 모듈 역할 검사 | 게이트 | §8–§11의 실행 행 | `ci.yml`의 `lint` 작업, `pyproject.toml`의 `[tool.ruff]`·`[tool.basedpyright]`, `tools/check_fitness.py`와 `tools/fitness-baseline/` |
| §9의 뷰어 빌드·타입·린트·경계 검사 | 게이트 | `npm ci --ignore-scripts` 뒤 `npm run build:check`, `npm run typecheck`, `npm run format:check`, `npm test`, `uv run python tools/strict_ratchet.py` | `ci.yml`의 `lint` 작업, `package.json`·`package-lock.json`, `tsconfig.json`, `eslint.config.mjs`, `.prettierrc.json`·`.prettierignore`, `tools/check_viewer_boundaries.mjs`, `tools/strict-baseline.json` |
| 사용 안내서 HTML 빌드, 화면 캡처와 검색 | 게이트 | `uv run --locked tools/build_docs.py` 실행 후 `uv run --locked pytest -q -n 0 docs/site/test_search.py` | `ci.yml`의 `macos-browser` 작업, `tools/build_docs.py`와 전용 잠금 파일 |
| §7 Handbook 작성 표준 검사 | 게이트 | §7의 `check` 명령 | `ci.yml`의 `lint` 작업, `docs/handbook/book.json` |
| §4·§5의 수동 대조, §7 Handbook 출판 | 정보 | 각 절의 실행 행 | CI 밖. 리뷰와 작성자가 돌린다 |
| 커버리지 | 정보 | 필요할 때만 측정 | 설정 없음. 커버리지 수치는 실행 여부를 잴 뿐 검증을 재지 않으므로 게이트로 쓰지 않는다 |

### 사용 안내서 HTML 빌드

저장소 루트에서 위 표의 빌드 명령을 실행하면 Sphinx가 `docs/README.md`와 `docs/README.ko.md`, 루트 README 두 벌을 읽어 2단계 제목(`##`) 절마다 한 페이지를 만든다. 안내서에서는 첫 핀, 검토와 대화, 화면 안내, TeX 없이 시작하기, 문제 해결이, 루트 README에서는 설치, 서버 하나 띄우기, 다른 문서, 원고 공유, 서버 계속 실행하기, 에이전트 절이 페이지가 된다. 안내서의 머리말과 ‘더 알아보기’ 절이 안내서의 첫 페이지(`guide.html`)다. 사이트의 첫 화면(`index.html`)은 소개 페이지이며, 아래 「소개 페이지」가 다룬다. 페이지가 정해지지 않은 절이 안내서에 생기거나 정해 둔 절이 없으면 빌드가 실패한다. 다른 절의 제목을 가리키는 링크는 그 제목이 들어간 페이지로 바뀌고, 그 밖의 저장소 파일은 GitHub 주소로 바뀐다. 인라인 코드 안의 같은 글자는 바꾸지 않는다. 가리키는 파일이나 제목이 없거나, 한 원본 안에 같은 앵커가 되는 제목이 둘이거나, 링크를 원문에서 하나라도 `](주소` 모양으로 찾지 못하면(꺾쇠로 감싼 주소, 퍼센트 인코딩한 주소) 빌드가 실패한다. `docs/assets/walkthrough/`에서 그 언어의 화면 그림(`*.en.png`, `*.ko.png`)을 모두 함께 싣는다. 브라우저에서 영어판은 `build/docs/index.html`, 한국어판은 `build/docs/ko/index.html`을 바로 열 수 있다. 안내서는 두 주소의 같은 폴더에 있는 `guide.html`이다. CI는 두 언어 모두 경고 없이 빌드해야 통과한다. [사용 안내서 게시](workflow.md#사용-안내서-게시)는 별도 워크플로가 맡는다. §7의 Pandoc 출판은 Handbook만 다룬다.

한국어 검색은 단어 앞부분도 색인해 ‘핀’으로 ‘핀마다’를, ‘공유’로 ‘공유하기’를 찾을 수 있다. 여러 단어를 검색할 때 Sphinx가 세 글자 미만인 단어를 생략하지 않도록 [검색 설정](../site/conf.py)에서 색인과 검색어의 짧은 키를 같은 방식으로 세 글자까지 채운다.

검색 결과의 링크는 검색어를 `highlight` 매개변수로도 싣는다. Sphinx는 검색어를 브라우저 저장소로만 넘기는데, 먼저 열린 페이지가 그것을 지우고 다른 탭의 검색이 덮어쓴다. 바쁜 컴퓨터의 Chromium은 디스크에서 연 다음 페이지에 앞선 검색어를 주거나 아무것도 주지 않을 때도 있다. 검색어를 받지 못한 페이지에서는 검색어가 든 증상과 탭이 열리지 않는다.

원본 Markdown은 제목, 문단, 목록, 표, 코드, 그림 같은 기본 문법으로만 쓴다. GitHub에서도 그대로 읽혀야 하기 때문이다. 사이트의 배치는 [`guide_layout.py`](../site/guide_layout.py)가 그 모양을 알아보고 입힌다. 표시와 스타일은 [`guide.css`](../site/static/guide.css), 조작은 [`guide.js`](../site/static/guide.js)가 맡는다.

| 원본의 모양 | 사이트의 모습 |
| --- | --- |
| 안내서 첫 페이지의 첫 목록 | 독자별 길 |
| 안내서 첫 페이지의 움직이는 그림(`scene.*.gif`)과 바로 뒤의 번호 목록 | 영상과, 누르면 그 대목으로 가는 캡션. 대목의 시작 시각과 영상 길이는 [`film.json`](../site/film.json)에 있다 |
| 항목마다 그림이 있는 번호 목록 | 그림과 함께 한 줄에 놓인 단계 |
| 그림 바로 뒤의 번호 목록 | 그림 옆에 놓인 목록. `viewer` 그림이면 목록의 번호를 그림의 번호와 같은 모양으로 그린다 |
| 머리 행이 ‘상태’로 시작하는 표 | 핀의 상태를 한 줄로 이은 그림 |
| 머리 행이 ‘배지’나 ‘키’로 시작하는 표 | 뷰어와 같은 색의 배지, 자판 모양의 키 |
| 머리 행이 ‘증상’으로 시작하는 표 | 증상을 누르면 해결 방법이 열리는 목록 |
| 제목이 운영체제 이름인 절 | 하나만 골라 보는 탭 |
| `이름.ko.png`와 `이름.dark.ko.png` | 테마에 맞는 한 장 |

**소개 페이지.** 두 언어가 [`page.html`](../site/landing/page.html) 하나를 함께 쓰고, 문구는 [`copy.ko.json`](../site/landing/copy.ko.json)과 [`copy.en.json`](../site/landing/copy.en.json)에 둔다. 페이지의 자리와 문구의 키가 하나라도 어긋나면 빌드가 실패한다. 설치 명령은 그 언어의 루트 README에서 읽으므로 릴리스 때 따로 고치지 않는다. 글꼴은 뷰어의 Pretendard 사본(`src/limn/vendor/pretendard/`)을, 영상은 안내서와 같은 파일을 쓴다. 밝은 테마만 있다. 원고는 그림 파일이 아니라 HTML이며, 스크롤 위치에 따라 [`landing.js`](../site/static/landing/landing.js)가 `data-step`을 바꾸면 의견, 수정, 승인이 차례로 나타난다. 스크립트가 없으면 셋이 모두 보인다.

확장은 표의 머리 행과 배지 이름, 운영체제 제목을 두 언어의 글자로 알아본다. 그 글자를 바꾸면 `guide_layout.py`도 함께 고친다. 스크립트가 없으면 두 운영체제의 절이 모두 보이고, 증상은 브라우저의 기본 접기로 열리며, 영상에는 브라우저의 재생 버튼이 나온다. 움직임을 줄이도록 설정한 독자에게는 영상을 저절로 틀지 않는다. 글꼴, 스크립트, 영상은 모두 저장소에서 싣고 다른 호스트에 요청하지 않는다.

CI는 Chromium에서 네트워크를 끄고 화면 그림이 있는 페이지를 두 언어, 두 테마로 연다. 테마에 맞는 그림이 390 px 화면의 왼쪽과 오른쪽 끝 안에 크기를 가지고 보이고, 다른 테마의 그림은 보이지 않아야 하며, 대체 글에 해당 단계나 영역의 핵심어가 있어야 한다. `docs/assets/walkthrough/`의 그림 목록과 시험이 확인하는 그림 목록이 다르거나 어두운 테마의 짝이 없으면 실패한다. 모든 페이지는 네 기기군의 여덟 크기에서 가로로 넘치지 않고, 스크립트 오류와 다른 호스트로 가는 요청이 없어야 한다. 두 언어의 페이지에서 위 표의 모습이 같은 수만큼 나오는지도 센다. 영상의 재생, 멈춤, 캡션 이동, 다시 보기와 움직임 줄이기, 테마와 폭을 바꿔도 보던 대목이 남는지, 복사 버튼, 운영체제 탭의 키보드와 주소, 저장소에 앞선 검색어가 남아 있어도 검색 결과에서 증상과 탭이 열리는지, 한 검색의 결과를 차례로 새 탭에 열어도 검색어가 보이는지를 실제로 조작해 확인한다. 고정된 그림이나 복사 버튼이 글을 가리지 않는지, 스크립트 없이도 그림이 한 장씩 보이는지도 확인한다. 영상의 길이가 `film.json`의 마지막 값과 다르면 실패한다.

한국어판 검색에서는 ‘PDF 오류’로 문제 해결만, ‘역할 휴지통’으로 원고 공유만, ‘핀 담당’으로 검토와 대화만, ‘쪽 단축키’로 화면 안내만 찾는지 확인한다. ‘휴지통’만으로는 세 페이지가 나오므로, 두 글자 낱말 ‘역할’이 검색에서 빠지지 않아야 통과한다. 각 검색 결과를 열고 언어를 바꾸면 같은 문서의 영어판이 열려야 한다.

### 검증 시간과 병렬 실행

- 수정 중에는 바뀐 동작을 직접 보는 테스트와 관련 정적 검사부터 돌린다. 전체 게이트는 머지 전에 한 번, PR의 CI에서 돌린다. CI가 모든 게이트를 별도 러너에서 돌리므로 로컬에서 전체를 먼저 돌리면 같은 판정을 반복한다. 로컬 전체 실행은 CI가 돌지 못할 때, 또는 기기에 코어가 남아 CI보다 먼저 끝날 때만 한다. 실패 원인을 고친 뒤에는 영향을 받는 게이트만 다시 돌린다.
- Linux와 macOS의 브라우저 작업은 검사할 커밋 하나만 내려받는다. 두 운영체제의 일반 테스트는 이전 릴리스와 비교할 수 있도록 전체 Git 이력과 태그를 받는다.
- Linux와 macOS의 일반·브라우저 작업은 Node 22를 설치하고 `LIMN_TEST_REQUIRE_NODE=1`로 Node와 뷰어 개발 도구가 없으면 실패한다. Node를 설치하는 CI 작업은 `package-lock.json`을 기준으로 npm 다운로드 캐시를 복원하고, 매번 `npm ci --ignore-scripts`를 실행한다.
- pytest는 기본 4개 worker와 `loadscope`로 실행한다. 같은 클래스의 브라우저·서버 자원을 한 worker 안에 유지하고 Chromium 과다 실행을 피하기 위해 CPU 개수 대신 고정 상한을 쓴다. `-n 0`은 직렬 디버깅, `-n 2`는 메모리가 작은 환경에서 쓴다. 테스트 모듈을 읽는 동안 파이썬의 가비지 컬렉터는 쉬고, 다 읽은 뒤에는 읽은 것을 수집 대상에서 뺀다([`conftest.py`](../../conftest.py)). 테스트가 만든 것은 그대로 수집한다.
- CI는 일반 테스트(core), 브라우저(browser), 실제 TeX(tex), 인스턴스 관리자(instances), 정적 검사(lint), 설치(install)를 독립 작업으로 실행한다. Linux 일반 검사는 Python 3.10·3.12에서, 브라우저 검사는 3.12에서만 돈다. 설치 작업은 3.10부터 3.14까지 버전마다 [`tools/check_imports.py`](../../tools/check_imports.py)로 패키지의 모든 모듈을 읽어 본다. 한 버전에서 읽히지 않는 모듈 하나가 그 버전의 서버를 시작하지 못하게 하기 때문이다. 이 도구는 Python 3.11만 거부하는 dataclass 기본값도 어느 버전에서든 찾아내므로, 일반 검사의 `tests/architecture/test_check_imports.py`가 같은 것을 본다. 브라우저 검사는 뷰어의 JS를 브라우저에서 확인하므로, 두 번째 버전에서 다시 돌리면 비용이 두 배가 되지만 더 잡는 것이 거의 없다. 3.10은 3.10의 일반 검사(`test (3.10, core, not browser and not tex, 4)`), 3.10을 대상으로 하는 `lint` 작업의 Ruff·basedpyright, `instances` 작업의 3.10 하한 검사가 맡는다. 브라우저 테스트만 닿는 서버 경로는 3.10에서 돌지 않는다. 일반 검사는 `-m "not browser and not tex"`, 브라우저는 `-m browser`, TeX는 `-m tex`로 분리한다. macOS 일반 검사는 러너의 CPU 수만큼 worker를 띄운다(`-n auto`). `macos-latest`는 3코어와 5코어 기계를 섞어 내주므로 고정한 수는 어느 한쪽에서 코어를 남기거나 넘친다. Linux 브라우저 검사의 각 부분과 TeX 검사도 2개 worker로 실행한다. 인스턴스 셸 검사는 Linux·macOS에서 독립적으로 돈다.
- Linux 브라우저 검사는 여러 작업으로 나뉘어 각자의 러너에서 동시에 돈다([`browser.yml`](../../.github/workflows/browser.yml)). Chromium 클래스는 여러 부분으로 나뉜다. 부분 i는 `uv run pytest -q -rs -n 2 -m "browser and not firefox and not webkit" --shard i/N`이고, 부분 수 N은 `browser.yml`의 shard 목록이 정본이다. `BROWSER_ENGINE`이 Firefox·WebKit인 클래스(`helpers_browser.py`)의 테스트에는 그 엔진의 표식 `firefox`·`webkit`이 붙고(`helpers_shards.py`), 두 엔진은 각각의 러너에서 `-m "browser and firefox"`, `-m "browser and webkit"`으로 동시에 돈다. 각 작업은 `playwright install --with-deps`로 자기 브라우저와 시스템 패키지, 공통 글꼴을 설치한다. Chromium 부분은 러너 이미지의 Google Chrome으로 돌므로(§브라우저 테스트의 글자 너비) 브라우저를 내려받지 않는다. `playwright install-deps chromium`으로 Chromium의 시스템 패키지와, 모든 엔진에 함께 까는 글꼴을 설치한다. `--shard`([`helpers_shards.py`](../../tests/support/helpers_shards.py))는 `loadscope`가 한 worker에 두는 단위(클래스, 모듈의 함수들)를 통째로 한 부분에 넣는다. 단위별로 잰 시간([`shard_seconds.json`](../../tests/data/shard_seconds.json))을 보고 무거운 단위부터 지금까지 가장 가벼운 부분에 넣으며, 부분 안에서도 무거운 단위를 먼저 시작한다. 파일에 없는 단위(새 클래스)는 잰 단위의 테스트당 평균 시간에 테스트 수를 곱한 무게로 한 부분에 들어간다. 그래서 파일이 낡으면 균형만 흐트러지고 테스트는 빠지지 않는다. 단위별 시간은 CI의 러너에서 잰 값이다. 각 부분이 `--shard-record`로 제 클래스의 시간을 적어 `shard-seconds-<i>` 산출물로 남긴다. 클래스를 더하거나 빼거나 크게 느려지거나 빨라지게 했으면 통과한 CI 실행의 산출물을 받아 합친다(`helpers_shards.py`의 명령). 부분들은 서로 다른 클래스를 가지므로 합친 것이 전체다. 로컬 실행은 다른 기계의 비율을 잰다. 한 실행에서 테스트가 모두 건너뛴 단위는 파일에서 빠져 평균 무게를 받는다. 브랜치 보호가 요구하는 `test (3.12, browser, browser, 2)`는 모든 부분과 엔진 작업이 성공했을 때만 통과하는 작업이다. 그 실패·취소·건너뜀은 실패로 본다. [`test_ci_shards.py`](../../tests/architecture/test_ci_shards.py)가 어떤 N에서도 모든 Chromium 브라우저 테스트가 정확히 한 부분에 들어가는지(파일에 없는 단위, 매개변수·하위 테스트를 가진 테스트 포함), CI의 N에서 빈 부분이 없는지, 엔진 표식이 클래스의 `BROWSER_ENGINE`을 따르는지, Chromium 부분과 두 엔진 작업의 선택을 합치면 `-m browser`의 모든 테스트가 정확히 한 번씩 선택되는지, 두 워크플로가 3.12에서 한 번 모든 작업을 돌리고 그 결과로 필수 이름을 보고하는지 확인한다.
- CI의 모든 작업에는 시간 한도(`timeout-minutes`)가 있어, 멈춘 작업은 GitHub 기본값 6시간을 기다리지 않고 실패한다. Ubuntu 저장소에서 내려받는 단계(Playwright의 `install-deps`·`--with-deps`, TeX 설치)는 따로 더 짧은 한도를 두어, 멈춘 단계가 실패로 표시된다. 이 단계 앞에서 apt는 지역 미러 대신 `archive.ubuntu.com`만 쓰고, 응답 없는 연결은 30초 뒤 다시 시도한다. CI의 pytest는 `-o faulthandler_timeout=600`으로 돌아, 한 테스트가 600초를 넘기면 모든 스레드의 스택을 로그에 남긴다. 실행은 멈추지 않으며, 그 스택이 멈춘 테스트와 줄을 가리킨다. 작업의 한도는 보통 걸리는 시간의 두 배쯤으로 두되 15분보다 짧게 두지 않고, 늦게 멈춘 테스트도 스택을 남기도록 보통 걸리는 시간 뒤에 이 600초가 남게 잡는다. 한도 값의 정본은 `ci.yml`과 `browser.yml`이다.
- macOS의 `macos-browser`는 실제 Chromium으로 검색 키·초점 반환·문서 행·동명이인 태그 삽입과 삭제를 2개 worker에서 검증한다. `SearchInk`의 대체 글꼴 메서드는 컨트롤의 `sans-serif`·`monospace`를 DPR 1·2에서 그려 검색 안내의 실제 픽셀 가운데가 줄 가운데의 `0.5px` 안인지도 확인한다. 안내 자체는 시스템 UI 글꼴이므로 이 검사는 임의의 혼합 글꼴을 가운데 맞추는 보장이 아니다. `LIMN_TEST_REQUIRE_BROWSER=1`·`LIMN_TEST_REQUIRE_NODE=1`로 도구 부재를 실패로 다룬다. 호스트 플랫폼을 바꾸지 않는 검색 검사는 실제 `navigator.platform`과 Python 호스트를 대조한 뒤 native 단축키·힌트·검색 결과·Esc의 초점 반환을 확인한다. 이 제한된 게이트는 macOS의 전체 화면·모든 글꼴이나 브라우저 엔진, 실제 Linux·Windows의 시스템 글꼴 증거를 대신하지 않는다.
- 테스트가 끝난 뒤에는 **무엇을 돌려 몇 초 만에 통과했는지** 숫자로 보고한다(§결과를 보고하는 법).

## 1. 파이썬 테스트

| 항목 | 내용 |
| --- | --- |
| 측정 대상 | 도메인 순수 함수와 거절 값, 상태 머신 전이, 핀 저장 순서와 원자적 파일 교체, HTTP 처리기와 응답 형식, 에이전트 계약(`pins.md`, JSONL 스키마), 에이전트 토큰 파일, 뷰어 템플릿 조립·브랜드 파일 무결성과 프론트엔드 불변식, SyncTeX 역변환, Git 프로세스 호출, 인스턴스 앱 격리 |
| 적용 조건 | 파이썬 코드, 뷰어 파일, 에이전트 계약, 테스트를 바꿀 때. PR 전에는 바뀐 코드에 닿는 테스트를 로컬에서 돌리고, 전체는 CI에서 항상 돈다. CI가 돌지 않는 환경(macOS의 WebKit과 Firefox, upLaTeX)에 닿는 변경은 그 환경의 테스트도 로컬에서 돌린다 |
| 실행 | 전체: `uv run pytest -q -rs` (기본 4개 worker). 일부: 같은 명령 뒤에 테스트 파일이나 클래스를 적는다. 빠른 일반 검사: `uv run pytest -q -rs -m "not browser and not tex"`. 병렬 옵션의 정본은 `pyproject.toml`의 `addopts` |
| 합격 기준 | 실패나 에러가 0건이어야 한다. 수집된 테스트가 0건인 실행(pytest 종료 코드 5)은 통과가 아니라 실패다. 건너뛴 테스트(`s`)가 있으면 그 이유가 합당해야 한다(예: TeX Live가 없는 로컬 환경에서 TeX 테스트 스킵). CI는 도구 부재를 건너뜀이 아니라 실패로 바꾼다. 브라우저 작업은 `LIMN_TEST_REQUIRE_BROWSER=1`, TeX 작업은 `LIMN_TEST_REQUIRE_TEX=1`, 일반·브라우저 작업은 `LIMN_TEST_REQUIRE_NODE=1`을 둔다. upLaTeX만은 CI에 없다. 세로로 짠 일본어 문서를 실제로 조판하는 시험(`test_vertical_text_tex.py`)은 그것이 있는 기계에서만 돌고, CI에서는 건너뛴다. 뷰어 모듈의 글을 읽는 테스트는 그 글을 빌드처럼 타입을 걷어 읽으므로(`helpers_js.module_texts`) Node와 `npm ci --ignore-scripts`가 필요하다 |
| 보장 범위 | 단위와 통합 수준의 동작 회귀를 막는다. 브라우저 표식의 테스트는 지정된 Chromium 동작·레이아웃과 Firefox·WebKit의 핵심 핀 생성·편집·덧붙임·되돌리기 흐름, Markdown 화면의 그리기·고르기·저장과 원고 트리의 그림·문서 사이 링크(Chromium과 Firefox, [viewer.md](viewer.md) §Markdown 화면), 판정 패널과 목차 따라가기의 핵심 흐름(§판정 패널과 목차의 엔진 검사), 다시 맞추거나 이유를 열고 닫아도, 문서 끝까지 내린 화면에서도 그대로인 판정 줄의 꼴과 낱말 자리(Chromium·WebKit·Firefox, [viewer.md](viewer.md) §판정 핀의 **한 행과 쌓기**), 그림 읽기 경로의 보안 시험(§원고 트리의 그림 경로), 세 엔진의 검색 안내 안쪽 간격(§검색 안내의 안쪽 간격), 세 엔진에서 강제한 페이지 정책 아래의 문서 그리기와 모든 브라우저 시험의 정책 위반 0건(§브라우저 테스트의 페이지 정책)을 확인한다. 실제 iOS 기기, 모든 엔진의 전체 화면과 실제 tailnet 환경은 보장하지 않는다(§5, §6) |

### 실제 TeX 원고의 PDF 선택

기존 CI `tex` 작업에서 [선택 회귀 시험](../../src/limn/pins/location/tests/test_pick_corpus.py)이 원고를 빌드한다. PDF에 인쇄된 문구의 글자 상자를 Poppler로 읽어 드래그 좌표를 만들고 게시된 빌드의 `/api/pick` 처리기에 넣는다. pdfLaTeX·XeLaTeX·LuaLaTeX, latexmk 출력 설정, 여러 파일을 읽는 원고, 문서 클래스와 머리말, 표·캡션·수식·회전된 쪽, 경로·인코딩, 원고를 수정한 뒤의 재빌드를 확인한다. 설치 비용을 줄이기 위해 이 작업에 이미 설치된 패키지로 표본을 구성한다. 추가 설치가 필요한 조합은 §6의 별도 매트릭스에서 확인한다. [ADR-0061 D1–D3](../adr/0061-real-tex-pick-corpus.md#결정)

사례를 더할 때는 `tests/data/pick-corpus/`에 원고 하나마다 `ms/`와 `case.json`을 둔다. JSON에 필요한 클래스·패키지를 `tex_files`로 선언하고, PDF에 인쇄되는 문구와 원고를 읽어 확인한 상대 경로·줄 번호를 적는다. `exact`는 지정한 원시 범위(`raw`)나 기본 범위(`default`)가 그 줄을 포함하고 약한 대조 경고가 없어야 통과한다. 범위가 이웃 블록을 침범하면 안 되는 사례는 `raw_within`이나 `default_within`에 허용 경계를 적는다. `honest`는 허용 범위에 드는 위치, 약한 대조 경고, 원문 없음 또는 사례가 허용하는 거절이면 통과한다. 약한 대조 경고의 유무와 백분율은 응답의 대조 점수와 맞아야 한다.

같은 문구가 여러 번 찍히면 `occurrence`에 PDF에서 센 차례를 적는다. `page`를 지정하면 드래그와 응답의 쪽을 그 값과 대조하고, 같은 쪽에서 구별해야 하는 문구는 `y_fraction_within`에 쪽 높이 대비 세로 위치의 허용 구간을 적는다. latexmk 출력 설정 사례는 로그에서 설정값을 확인하고, Limn이 표준화한 위치에 산출물이 생겼는지 본 뒤 문구를 고른다. 재빌드를 검증하려면 `rebuild`에 편집과 편집 뒤 확인할 선택을 적는다. CI에서는 도구나 선언한 파일이 빠져도 실패로 센다. CI와 같은 작업자 두 개로 실행하는 명령은 `LIMN_TEST_REQUIRE_TEX=1 uv run pytest -q -m tex -n 2 src/limn/pins/location/tests/test_pick_corpus.py`다. [ADR-0061 D1–D2 및 Trade-off](../adr/0061-real-tex-pick-corpus.md#trade-off)

### 찍힌 낱말의 줄

낱말마다 줄을 구하는 방법([domain.md](domain.md) §쪽의 기록에서 줄을 찾는다)은 세 겹으로 본다.

- **모형.** [`test_printed_lines.py`](../../src/limn/platform/tests/test_printed_lines.py)는 일반 시험이다. [ADR-0107](../adr/0107-lines-by-reading-order.md) §모형의 네 가정을 그대로 하는 작은 TeX([`helpers_model_tex.py`](../../tests/support/helpers_model_tex.py))이 원고와 그 SyncTeX 기록을 함께 지으므로, 낱말마다 참인 줄을 안다. 낱말 여덟 개만 써서 같은 글이 곳곳에 되풀이되게 하고, 참인 줄이 늘 답 안에 드는지와 한 번만 적힌 낱말이 그 줄 하나로 답해지는지를 매번 새로 지은 원고에서 본다. 반례가 나오면 규칙을 더하지 않고 증명의 어느 가정이 어긋났는지부터 본다.
- **줄인 문서.** [`test_generated_documents_tex.py`](../../src/limn/pins/location/tests/test_generated_documents_tex.py)와 [`test_sample_documents_tex.py`](../../src/limn/pins/location/tests/test_sample_documents_tex.py)는 `tex` 표식 시험이다. 무작위로 지은 문서와 TeX Live의 예제에서 틀렸던 것을 원인마다 몇 줄로 줄였다. 아직 좁히지 못하는 것은 `strict` xfail이다. 답이 넓을 뿐 틀리지 않는 것만 남긴다.
- **읽는 모듈.** 원문의 낱말·매크로·읽은 순서, 기록의 노드, 돌린 상자, 옮겨 적은 파일은 저마다 `src/limn/platform/tests/`의 순수 시험이 본다.

### 줄 맞춤과 pick의 정확도 벤치

[재앵커링 벤치](../../src/limn/pins/location/tests/test_resync_bench.py)는 일반 시험이다. 생성한 LaTeX 원고([`tests/support/helpers_resync.py`](../../tests/support/helpers_resync.py))는 줄마다 편집을 거쳐도 남는 숨은 번호를 지녀, 무작위 편집 뒤 핀의 참 자리를 안다. 저장마다 모든 열린 핀을 `sync_all` 처럼 다시 맞추고 다섯 갈래로 센다.

- 정답
- 근사: 참 자리와 겹치고 양 끝에서 2줄 넘게 벗어나지 않음
- 맞은 lost: 글이 지워짐
- 틀린 lost: 글이 남음
- 조용한 오답: 다른 글이나 그보다 넓은 범위를 맞다고 함

경우는 둘이다. 서버가 떠 있으면 저장마다 편집 1개나 5개이고, 직전 판이 사본으로 남는다. 재시작이면 편집 10개를 지난 뒤, 꺼진 동안 편집 1개나 5개를 하고 사본 없이 한 번 맞춘다. 핀 혼합은 실제 비율과 스트레스 둘이다.

서버가 떠 있으면 조용한 오답이 0이어야 한다. 고친 것과 바꾼 것을 가를 수 없는 편집을 거친 핀의 오답은 따로 세고 상한만 둔다. 그런 편집은 셋이다.

- 블록을 제자리에서 다른 블록으로 바꾸기
- 복사한 블록을 고쳐 쓰기
- 한 번의 저장 안에서 블록을 복사하고 원본을 제자리에서 고치기(복사본이 저장 끝까지 남을 때)

그 표시는 핀이 다시 제 글에 서거나 `lost` 가 되면 풀린다. 정답 비율의 하한과 재시작의 오답·틀린 lost 상한은 실측에 여유를 둔 값이다. 그래서 회귀가 그 경계를 넘으면 실패한다. 시드는 5000번부터라 기준값을 고른 시드와 겹치지 않는다. 한 코어로 약 30초다. [ADR-0064 D1–D6](../adr/0064-resync-follows-edits-by-line-diff.md#결정)

닮은 줄은 따로 잰다. 위의 생성 원고는 줄마다 낱말이 달라, 옆줄과 낱말이 절반 넘게 같은 표의 행이나 목록 항목을 만들지 않는다. 그래서 주어와 숫자만 다른 행 묶음을 만들고, 한 저장에 행 하나와 그 옆 행을 고친다. 행을 지우며 옆 행 고치기, 자리를 바꾸며 둘 다 고치기 등 일곱 가지다. 행마다의 핀과 이웃한 두 행의 핀 어느 것도 조용히 옆 행으로 가지 않아야 하고, 편집마다 정답 비율의 하한을 둔다.

문단이 한 줄인 원고도 따로 잰다. 한 저장에 문단 하나를 고치면서 뒷부분을 새 문단으로 떼어 내거나(뒤에, 빈 줄을 두고, 앞에), 다른 내용의 문단이나 같은 꼴의 문장을 옆에 넣는다. 떼어 낸 문단은 핀의 글이고 새로 넣은 문단은 아니다. 조용한 오답이 0이어야 하고, 편집마다 정답이 98% 이상이어야 한다. [ADR-0092](../adr/0092-a-split-paragraph-keeps-its-pin.md)

제안 수정이 있는 핀도 따로 잰다. 제안의 글은 새 문장, 핀의 줄 일부(그대로나 한 줄로 이은 것), 문서의 다른 문단 가운데 하나다. 첫 저장은 그 글을 핀의 줄 자리에 넣거나, 핀의 줄을 건드리지 않거나, 다른 문장을 써 넣는다. 저장을 두 번 하고, 직전 판이 있을 때와 없을 때를 모두 본다. 넣지 않은 제안은 핀을 움직이지 않아야 하고, 조용한 오답이 0이어야 한다. [ADR-0092 D6](../adr/0092-a-split-paragraph-keeps-its-pin.md#결정)

다시 계산한 표도 따로 잰다. 행 이름과 값 세 열만 다른 표(5·20·60행)에서 한 저장에 모든 행의 값을 새로 뽑는다. 이름은 셋 가운데 하나다. 행마다 다른 낱말, 모든 행이 함께 쓰는 낱말에 붙은 번호, 다른 행에도 있는 낱말 둘이다. 값은 소수, 열마다 가장 큰 값이 굵은 소수, 정수, 네 낱말 가운데 하나인 분류다. 새 값은 다른 행의 옛 값과 자주 겹치지만 행은 움직이지 않았으므로, 모든 핀이 제 행에 그대로 서야 한다. 같은 저장에서 행 하나를 지웠을 때와, 두 행이 가운데 행을 두고 자리를 바꾸며 값을 고쳤을 때는 어느 핀도 다른 행으로 가지 않아야 한다. 분류로 된 표에만 1.5%까지 둔다. 분류 셋을 모두 이웃의 것으로 뽑은 행은 글로 가를 수 없기 때문이다. [ADR-0083 D1–D3](../adr/0083-whose-rewording-a-line-is.md#결정)

[pick 정확도 벤치](../../src/limn/pins/location/tests/test_pick_bench.py)는 `tex` 표식 시험이다. 번호 붙은 낱말로 만든 2단 논문을 시드로 생성해 Limn으로 빌드한다. 한 인쇄 줄에서 이웃한 두 낱말 150쌍을 좁은 드래그와 넓은 드래그로 고른다. 두 낱말은 원문에서 한 줄이나 이웃한 두 줄에 있다. 기본 범위는 300번 모두 두 낱말의 줄을 품어야 하고, 빗나가면 반드시 경고가 있어야 한다. 2단 쪽에서는 SyncTeX 원시 범위의 몇 %가 한 줄 어긋나고 기본 범위가 그것을 고친다. 그래서 원시 범위에는 하한(95%)만 둔다. 다른 TeX Live의 줄바꿈이 고르는 쌍을 바꾸므로 실측보다 낮게 둔다.

### 선택형 연결 입장과 실패 종료

연결 제어 검사는 기존 Python 게이트가 수집한다. [`test_connection_policy.py`](../../src/limn/web/tests/test_connection_policy.py)는 생성한 수명 시퀀스에서 양의 N의 capacity, 한 번의 반환, 오래되거나 다른 리스너 token의 무효성과 stop의 불가역성을 확인한다. [`test_connections.py`](../../src/limn/web/tests/test_connections.py)·[`test_connection_fatal.py`](../../src/limn/web/tests/test_connection_fatal.py)는 실제 IPv4·IPv6 TCP, native worker와 소유 adapter의 fault·barrier로 pending·active·idle 수명, 포화 전송 close, 물리적 정리 뒤 복구, pending 진입 금지와 claimed lease 보유를 확인한다. IPv6는 실제 bind가 address-family unavailable errno로 실패할 때만 건너뛰고 그 밖의 기동 실패는 실패다. 거부는 HTTP 전에 닫히므로 상태 코드·JSON 오류를 만들지 않는다. 소유권은 HTTP 전송이 맡고 신원·기능 비용 제한과 분리한다. 출처: [ADR-0016 D1–D3](../adr/0016-optional-connection-admission.md#d1-생략하면-기존-동작인-명시적-선택).

[`test_admitted_http.py`](../../src/limn/web/tests/test_admitted_http.py)는 실제 `server.listen()`과 전체 앱으로 선택형 IPv4·IPv6 포화·복구, 두 리스너의 독립성, 생략한 상한보다 많은 합법적 idle 연결과 기존 dispatch 실패 뒤 계속 입장을 확인한다. 같은 keep-alive 연결의 editor GET 뒤 viewer POST는 기존 `403 viewer_only`를 완전히 framing하고 close하며 핀 파일을 바꾸지 않는다. 기존 bearer·본문·쿼리·헤더·Host/Origin 거부와 역할별 `500` 상세도 유지한다. [`runtime/tests/test_connection_admission.py`](../../src/limn/runtime/tests/test_connection_admission.py)는 실제 정수 변환 계약과 잘못된 인자의 시작 전 거절, 실제 main 정리 뒤 최초 시작 원인을 보존한 nonzero 결과를 확인한다. 예외·close·logging·coordination의 후속 실패가 정상 종료로 바뀌지 않아야 한다. 출처: [ADR-0016 D4](../adr/0016-optional-connection-admission.md#d4-실제-threadstart-호출-이후의-모든-시작-예외는-실패-종료한다).

[`test_connection_admission_work.py`](../../tests/contracts/test_connection_admission_work.py)는 실제 main 자식·HTTP 핀 POST·원자적 교체 전후 barrier로 완전한 old/new JSONL, 허용된 stale Markdown과 실제 startup 복구를 확인한다. 실제 rebuild를 렌더 executor 전의 supervisor 소유 subprocess/input barrier에 두고 기존 `pages.cur`·PDF·쪽·원고 바이트가 유지되는지 확인한다. 이 barrier는 TeX 완료 증거가 아니며 실제 TeX·sandbox 완성은 기존 `tex` 게이트가 맡는다. fixture subprocess를 supervisor가 해제·회수하는 사실은 제품의 모든 descendant 정리 보장이 아니다. 같은 프로세스의 daemon 요청·빌드·비교는 실패 종료에 중단될 수 있고 모든 파생 파일·알림의 동시 완료, rollback이나 작업 완료를 요구하지 않는다. 출처: [ADR-0016 D5](../adr/0016-optional-connection-admission.md#d5-기존-정리-비용을-수용하고-활성화는-따로-결정한다).

[`test_crash_safety.py`](../../tests/contracts/test_crash_safety.py)는 핀·휴지통·멤버·토큰을 바꾸는 일마다 [domain.md](domain.md) §저장소 안전성의 약속을 전수로 확인한다. [`helpers_crash.py`](../../tests/support/helpers_crash.py)의 디스크 모형이 `fsync`와 이름을 바꾸는 호출을 기록하고, 전원이 끊기거나 프로세스가 죽은 뒤 남을 수 있는 폴더를 모두 만든다. 폴더의 `fsync` 전에는 이름의 변경이 어떤 조합으로든 빠질 수 있다고 본다. 실제 파일 시스템의 전원 시험은 하지 않는다.

검사의 bounded deadline은 테스트 감독 한도다. runtime의 watcher별 최대 5초 join은 전체 종료 SLA가 아니며 렌더 executor의 interpreter exit join이 더 오래 걸릴 수 있다. 실제 native 자원 고갈, 모든 OS-close 실패, 임의 비동기 신호, 프록시 오류 변환·backend 사용자 대응, 운영 N·FD/thread·메모리 예산은 이 검사로 보장하지 않는다. 기본 비활성인 연결 cap은 주체별 공정성·작업 비용·전체 FD 한도를 해결하지 않는다. 활성화와 옵션 제거 rollback은 운영자의 별도 결정이다. source-bound red/mutation과 실행 환경·skip 이유를 보고하고, 로컬 통과를 원격 Linux/macOS·browser·TeX·install CI 완료로 부르지 않는다. 기존 열 개 검증 영역과 CI matrix를 유지한다.

### 브라우저 테스트의 기다림

브라우저가 닿는 테스트(`src/limn/viewer/tests/test_viewer_browser.py`, `src/limn/viewer/tests/test_viewer.py`의 `Frontend*` 가드)는 **임의의 시간(`sleep`, `wait_for_timeout`)을 기다리지 않는다.** 이벤트·DOM 상태·통신 완료를 가리키는 술어(`expect(...)`, `wait_for_selector`, `wait_for_function`)를 기다린다. 공용 대기 `settle()`(`tests/support/helpers_browser.py`)은 짧은 타이머·`fetch`·CSS 애니메이션과 함께 웹 글꼴 로딩(`document.fonts.status`)이 끝나기를 기다린다. 시계를 심은 페이지에서는 그 시계로 오는 애니메이션 프레임도 기다린다. 부하가 크면 브라우저의 프레임 두 개가 그 프레임보다 먼저 지나가, 뷰어가 다음 프레임에 옮길 줄을 옮기기 전에 잰다. 담은 글꼴의 조각은 그 글자가 처음 화면에 나올 때 받아서, 그 전에 잰 글은 폴백 글꼴의 값이기 때문이다([viewer.md](viewer.md) §글꼴). 시간으로 기다리면 빠른 머신에서는 시간을 낭비하고 느린 CI에서는 무작위로 깨진다. 브라우저가 건너뛰는 요소(화면에서 먼 `content-visibility: auto` 안, 예를 들어 먼 쪽 판정 줄)의 애니메이션은 기다리지 않는다. Firefox는 그 요소를 다시 그릴 때까지 애니메이션을 첫 프레임에 멈춘 채 실행 중으로 두어, 기다리면 끝나지 않는다. 한도 안에 가라앉지 않으면 마지막 프레임에 남아 있던 일(타이머·프레임·`fetch` 수, 글꼴, PDF.js, 애니메이션 이름)과 그동안의 프레임 수를 실패에 적는다. 끝나지 않는 일과, 프레임을 거의 그리지 못한 러너를 이것으로 가른다.

상태를 되풀이해 묻는 도우미 `until()`(`tests/support/helpers_browser.py`)은 두 물음 사이를 Playwright 호출 안에서 보낸다. Playwright의 요청 가로채기(`page.route`)는 그 호출 동안에만 돌기 때문이다. 가로채기가 요청마다 정해 둔 답을 차례로 꺼내 쓰는 검사는, 요청이 가로채기에 닿은 것을 확인한 뒤에 쪽을 닫는다. 먼저 닫으면 남은 답이 다음 쪽의 첫 요청에 쓰인다. `settle()`은 PDF 워커를 기다리지 않으므로, 읽은 글에 기대는 조작(드래그의 고르기 방식)은 그 쪽의 글을 읽은 상태를 따로 기다린다.

테스트는 자기 동작이 시작한 CSS 트랜지션을 끝낼 수 있다. 동작 앞뒤의 `document.getAnimations()`를 견주어 그 동작이 새로 시작한 `CSSTransition`에만 `finish()`를 부르고, 그 뒤에도 `settle()`을 기다린다. 끝낸 트랜지션은 곧바로 끝 상태를 그리므로, 다 흐르기를 기다려 읽은 것과 같은 값을 읽는다. 두 조건이 다 맞을 때만 쓴다. 뷰어가 잰 대상에서 `transitionend`를 듣지 않아야 하고(`finish()`는 그 이벤트를 앞당긴다), 테스트가 끝 상태만 재야 한다(중간 상태는 사라진다). [`test_viewer_contrast.py`](../../src/limn/viewer/tests/test_viewer_contrast.py)의 `SWITCH`가 테마를 바꾸며 컨트롤의 색 트랜지션(`components.css`, 120ms)을 이렇게 끝낸다(#373). 대비 검사는 바뀐 테마의 색만 재고, 뷰어에는 `transitionend`를 듣는 코드가 없다.

부팅의 PDF.js `import`는 `fetch`도 타이머도 아니지만 `settle()`이 그 끝까지 기다린다. `import` 뒤의 열기가 `VECTOR_PDF.gen`을 올리고 목차를 잊으므로, 먼저 넣은 대역 문서나 목차가 사라지기 때문이다. 모든 뷰어 하네스가 `settle()`로 돌아오므로 하네스마다 따로 기다리지 않는다.

뷰어 화면의 시간 의존 동작(폴링 간격, 알림 배지 깜빡임)을 테스트할 때는 브라우저의 시계를 얼린다(`clock.set_fixed_time()`). 시한이 아직 남았는지, 지났는지를 보는 검사는 시계를 세우고 그 시한까지 돌린다(`clock_still`, `page.clock.run_for`). 실제 시간으로 기다리면 드라이버나 기계가 그 시한보다 오래 멈출 때 맞는 동작이 실패한다. Playwright의 시계는 이벤트 시각(`timeStamp`)도 그 시계로 주므로, CDP로 단 시각은 시계를 세운 동안 쓰이지 않는다([viewer.md](viewer.md) §조합을 끝내는 키). 시계는 늘 `clock_still`로 세운다. `pause_at`은 시계를 되돌리지 못하므로, 호출에 걸리는 시간을 생각해 페이지 시각보다 1초 뒤에 세운다. 그 1초 안에 닿는 타이머는 그만큼 느린 기계에서처럼 돈다. 그 뒤로 시계는 `run_for`가 받은 밀리초만큼만 간다. Python의 `pause_at`은 숫자를 초로 받는다. 밀리초를 주면 시계가 수만 년을 건너뛰며 걸려 있던 타이머를 모두 한 번씩 부른다. 아직 남아 있어야 할 2.5초 타이머도 준비 중에 돌아, 검사가 전제한 처음 상태가 무너진다. 그래서 `clock_still`은 시각을 `datetime`으로 주고, 페이지 시각이 1초보다 더 가지 않았는지 확인한다.

날짜 줄, 상대 시각, 연도 표시, 7일 경계를 읽는 검사는 실행 시각이 아니라 정한 시각에서 돈다. 실행 시각을 쓰면 결과가 시각에 따라 바뀐다. UTC 러너에서 00:00–01:00에는 '한 시간 전'이 어제가 되고, 1월 1일에는 '하루 전'이 지난해가 된다. 그래서 페이지, 서버, 기대값이 한 시각을 쓴다. `BrowserBase.open(clock=…)`은 컨텍스트를 그 시각의 시간대에 두고 시계를 그 시각에서 출발시킨다(`clock.install`). 서버가 찍는 시각은 `now_str`을 바꿔 맞춘다. 시계를 얼리지 않고 실제 속도로 흐르게 두는 것은 뷰어가 `Date.now()`로 재는 짧은 창(탭 뒤 클릭 막기, 자기 변경 표시)이 끝나야 하기 때문이다. [`test_viewer_timeline.py`](../../src/limn/viewer/tests/test_viewer_timeline.py)의 `NOON`(이달 15일 서울 정오)이 이렇게 돈다. 날짜를 고정하지 않고 이달 안에 두는 것은 서버가 휴지통의 30일을 제 시계로 세기 때문이다.

한 테스트가 여러 조건을 차례로 돌며 프레임이나 알림 창을 오래 기다리면, 그 흐름들을 한 브라우저 안의 별도 컨텍스트 페이지에서 함께 돌릴 수 있다. 판정 줄 폭 sweep(`test_viewer_verdicts.py`의 `LinePolish`, `SWEEP_START`)과 상태 줄 hold(`test_viewer_notices_seen.py`의 `SeenFlows`)가 그렇게 돈다. 페이지들은 같은 프로세스의 서버 하나를 함께 쓰므로 흐름끼리 독립이어야 한다. 흐름이 서버에 쓰지 않거나(선택·취소·상태 줄 메시지처럼 페이지 안에서 끝나는 일), 쓰는 흐름이 있으면 다른 페이지의 light poll을 먼저 멈춘다(`NO_POLL`). 차례로 돌 때 각 페이지는 다음 흐름이 쓰기 전에 닫혔으므로, 그 쓰기를 읽어 들이면 다른 조건이 된다. 격리는 세 가지를 전제로 한다. 페이지마다 컨텍스트가 달라 `sessionStorage`·쿠키를 나누지 않는다. Playwright의 Chromium은 모든 페이지를 보이고 초점을 가진 것으로 다루므로, 페이지마다 `requestAnimationFrame`이 제 속도로 돌고 한 페이지의 입력이 다른 페이지에 `blur`를 보내지 않는다. 포인터도 페이지마다 따로여서(`page.mouse`) `:hover`와 그것이 거는 hold가 페이지별로 유지된다. 기다림은 페이지마다 제 시작점에서 잰 원래 기한을 지킨다. 한 페이지를 먼저 기다리는 동안 흐른 시간이 다른 페이지의 기한에 더해지면 그 검사가 원래보다 느슨해지므로, 남은 시간을 그 페이지의 시작점에서 계산한다(`SeenFlows.gone_within`).

키보드 입력은 검사 의도를 플랫폼과 맞춘다. 명시적인 비 Apple `Ctrl+F` 계약은 플랫폼을 fixture에 선언하고, 일반 흐름은 실제 호스트의 검색 키를 보낸다. 텍스트 시작으로 이동하는 입력도 macOS의 `Command+↑`와 다른 호스트의 `Ctrl+Home`을 구분한다. 플랫폼을 선언한 검사는 키·물리 코드·IME 계약을, 실제 플랫폼 검사는 native 입력의 동작을 확인하며 서로를 대신하지 않는다. 커서 이동 뒤의 삽입·삭제 결과와 기존 잉크 허용 오차는 그대로 검증한다.

### 브라우저 테스트의 페이지 정책

모든 브라우저 시험은 서버가 보낸 페이지 정책([architecture.md](architecture.md) 불변식 9) 아래에서 돈다. 다만 강제가 아니라 **Report-Only**로 받는다. Playwright의 `wait_for_function()` 은 조건 글을 페이지 안에서 `eval` 로 돌리므로(Chromium·Firefox 모두), `'unsafe-eval'` 없는 정책을 강제하면 모든 시험이 첫 기다림에서 멈춘다. `bypass_csp` 는 정책을 통째로 꺼서 잴 수 없다.

- **헤더를 넘긴다.** 가로채기 경로(`helpers_browser.BrowserBase.forward`)는 서버 응답의 `Content-Security-Policy` 를 `Content-Security-Policy-Report-Only` 로 바꿔 넘긴다(`helpers_csp.report_only`). 바꾸는 것은 헤더 이름과, 보고에 인라인 글 앞부분을 싣는 `'report-sample'` 뿐이다. Report-Only도 강제와 같은 지시어로 같은 대상을 보고하므로, 보고 0건은 그 흐름에서 강제해도 막히는 것이 0건이라는 뜻이다. 실제 서버로 띄우는 시험(PDF 내려받기)은 문서 요청(`/`)만 가로채 같은 변환을 한다(`report_only_documents`).
- **보고가 하나라도 있으면 실패한다.** [`helpers_csp.py`](../../tests/support/helpers_csp.py)가 시험 브라우저의 모든 컨텍스트에 `securitypolicyviolation` 을 듣는 스크립트를 페이지 스크립트보다 먼저 넣는다. 저장소 뿌리 `conftest.py` 가 싣는 pytest 플러그인 `no_csp_violation` 이 `browser` 표식의 시험마다 보고를 모아, 하나라도 있으면 그 시험을 실패로 한다. 빼는 것은 셋이다(`helpers_csp.harness_own`). 시험 자신의 `eval`(주소 없는 코드나 Firefox의 `debugger eval code` 에서 막힌 `eval`), WebKit에서 Playwright가 스크린숏 직전에 애니메이션을 맞추려 넣었다 빼는 빈 스타일(지시어 `style-src-elem` 또는 `style-src`, 막힌 것 `inline`, 글이 정확히 `body {}`, 주소 없음. Chromium·Firefox에서는 넣지 않는다), 그리고 시험이 일부러 일으킨 위반(`window.__limnCspExpected`)이다. 앞의 둘은 Playwright의 유틸리티 세계에서 돌아 주소가 없고, 뷰어의 코드와 그 인라인 글은 늘 페이지나 모듈 주소를 달고 오므로 빠지지 않는다. `LIMN_CSP_LOG=<파일>` 을 주면 모든 보고(빼는 것 포함)를 시험 id와 함께 JSON 줄로 남겨, 전체 실행 한 번으로 위반을 모두 모은다.
- **시험 코드도 정책을 어기지 않는다.** 위의 Playwright 스크린숏 스타일을 빼면, 시험의 스타일은 인라인 `<style>`(Playwright `add_style_tag`) 대신 생성 스타일시트(`add_test_style`: `CSSStyleSheet.replaceSync` 와 `adoptedStyleSheets`)로, 늦게 오는 글꼴은 `FontFace` API로 넣는다. 스크린숏 화소는 `data:` 그림이 아니라 `createImageBitmap(new Blob(…))` 로 푼다. 페이지를 바꿔 쓰는 고정 장치(시험 글꼴 로더)는 자기 스크립트의 해시를 그 페이지의 정책에 더한다(`allow_page_scripts`).
- **강제는 따로 시험한다.** [`test_viewer_csp.py`](../../src/limn/viewer/tests/test_viewer_csp.py)는 실제 HTTP 서버가 보낸 헤더 그대로 띄우고, `eval` 이 필요 없는 기다림(선택자 엔진, 페이지가 푸는 Promise)만 쓴다. 원고·그림 문서·보기 전용 PDF가 PDF.js 모듈과 worker로, Markdown 문서가 같은 출처의 파싱 worker와 그 worker가 가져오는 markdown-it으로 그려지고 도움말이 열리며 보고가 0건인지, 글이 해시와 다른 인라인 스크립트 요소와 `onclick` 속성이 돌지 않고 각각 보고되는지 본다. 같은 출처의 스크립트 파일이나 해시가 맞는 글은 정책이 막지 않으므로 시험하지 않는다. Chromium·Firefox·WebKit 클래스가 있고, Linux CI에서는 Chromium 클래스가 브라우저 부분에서, Firefox·WebKit 클래스가 엔진 작업에서 돈다. 같은 파일의 `StaticGuards` 는 브라우저 없이 템플릿·JS 조각·아이콘·거절 페이지의 마크업과 요소·속성을 만드는 호출을 토큰으로 본다. 금지된 꼴을 쓰는 여러 방법(따옴표·템플릿 리터럴·대소문자·따옴표 없는 값·괄호 앞 주석·이스케이프)을 하나씩 넣어 모두 걸리는지, CSSOM과 JS 속성은 걸리지 않는지도 본다([viewer.md](viewer.md) §페이지 정책).
- **헤더와 보낸 바이트가 맞는다.** [`web/tests/test_csp.py`](../../src/limn/web/tests/test_csp.py)는 `GET /` 와 거절 페이지의 헤더 해시를 받은 몸의 인라인 글 해시와 견준다. 오라클은 `limn.web.csp` 와 따로 `html.parser`·`hashlib` 으로 몸을 읽는다. 언어와 색이 다른 두 실행의 정책이 다르고 각자 자기 바이트와 맞는지(템플릿에서 재면 실패한다), 꾸러미 페이지가 `</script><!--` 같은 이름을 받아도 브라우저와 같게 읽히는지, 다른 응답이 `frame-ancestors 'none'` 하나인지도 본다. 모든 응답의 클릭재킹 헤더는 `security/tests/test_security.py` 의 `FramingHeaders` 가 본다.

보고 0건 가드는 브라우저 시험이 지나는 흐름에서의 증거다. 모든 브라우저 판, 확장, 시험이 지나지 않는 흐름에서 막히는 것이 없다는 보장은 아니다. 정적 검사와 꾸러미 페이지 시험이 그 틈의 일부를 덮는다.

### 고정된 테스트용 한글 글꼴

`HangulInkInClippingBoxes`와 `LabelInkCentre`의 대체 글꼴 검사는 고정된 공식 Noto Sans KR 글꼴을 테스트 페이지에 `Noto Sans CJK KR`이라는 이름으로 제공한다. 호스트에 적합한 넓은 한글 글꼴이 없어서 검사를 실행하지 못하는 조건을 없애기 위해서다. 이 파일은 Noto Sans CJK KR에서 한국어에 쓰는 글자만 담은 공식 배포본이라 한글·ASCII 글리프와 줄 치수가 같다. 파일 안의 이름은 `Noto Sans KR`이라, 브라우저가 보고하는 이름으로 호스트에 설치된 Noto Sans CJK KR과 구별한다. 모든 지역의 글자를 담은 파일을 쓰지 않는 것은 크기 때문이다. Playwright의 route 응답은 메시지 하나로 전달되고, 드라이버는 조각이 올 때마다 그때까지 받은 전체를 다시 복사하므로 비용이 크기의 제곱으로 는다. 글꼴 파일은 5 MB를 넘기지 않는다. 기존 글꼴 우선순위는 유지하므로, WenQuanYi가 설치된 호스트에서는 해당 검사가 그 글꼴을 먼저 고를 수 있다. 모든 호스트의 잉크 치수가 같다는 보장은 아니다. [`helpers_browser_font.py`](../../tests/support/helpers_browser_font.py)가 필요한 검사에서만 글꼴을 준비하므로 `uv run pytest -q -rs`에 외부 wrapper나 영구 글꼴 설치가 필요하지 않다.

공식 출처의 고정 커밋 주소와 SHA-256·바이트 수는 [`SOURCE.json`](../../tests/fixtures/browser-font/SOURCE.json)에 있고, 원본 SIL OFL 1.1은 같은 폴더의 [`LICENSE`](../../tests/fixtures/browser-font/LICENSE)에 있다. 처음에는 고정 HTTPS 주소에서 받아야 하므로 네트워크가 필요하다. CI는 테스트 전에 이 도우미를 스크립트로 실행해 글꼴을 받고(`prefetch_test_font`: 실패하면 10초, 30초 뒤에 다시 받아 모두 세 번), 고정 출처 파일(`SOURCE.json`)의 해시로 키를 둔 `actions/cache`에 보관한다. 테스트 단계에는 `LIMN_TEST_FONT_PREFETCHED=1`을 두어, 캐시에 검증된 글꼴이 없으면 받지 않고 받는 단계를 가리키는 실패를 낸다. 테스트 도중의 GitHub raw 다운로드가 시간 초과로 한 부분의 네 검사를 실패시킨 일이 있어서, 테스트는 외부 호스트에 닿지 않는다. macOS는 사용자 캐시의 `limn/browser-test-font`, Linux는 `XDG_CACHE_HOME` 아래의 같은 경로를 쓴다. `XDG_CACHE_HOME`이 없으면 기본 사용자 캐시를 쓰고, 격리 검사는 `LIMN_TEST_FONT_CACHE`로 별도 캐시를 지정한다. 매번 길이와 해시가 맞는 바이트만 사용하므로 글꼴 준비와 캐시 검사는 검증된 캐시가 있으면 오프라인에서도 실행한다.

다운로드는 다른 주소로의 리다이렉트를 거부하고 고정 바이트 수보다 한 바이트까지만 읽는다. 응답 본문을 읽는 60초 한도를 읽기마다 확인하며 소켓의 응답 없는 대기는 15초로 제한한다. 연결·응답 헤더 단계와 진행 중인 한 번의 읽기까지 포함한 전체 실행 시간의 60초 보장은 아니다. worker끼리는 같은 글꼴 잠금 아래에서 캐시를 다시 확인하고, 검증을 마친 임시 파일만 원자적으로 게시한다. 손상된 캐시나 다운로드 실패는 원본 주소·캐시 경로·실패 이유를 담은 테스트 실패이며, 검증하지 않은 바이트를 글꼴로 제공하지 않는다.

검증한 바이트는 요청한 페이지에만 `FontFace`로 싣고, 로딩이 끝난 뒤 기존 뷰어 스크립트를 실행한다. 그 페이지는 `load`가 아니라 `DOMContentLoaded`까지만 열고, 글꼴은 `wait_test_font`가 30초까지 따로 기다린다. `load`는 이 글꼴 요청이 끝나야 오므로, 글꼴에서 멈추면 `Page.goto` 시간 초과만 남고 어느 단계에서 멈췄는지 알 수 없었다. 기다림이 끝나지 않으면 글꼴 요청이 라우트에 닿았는지, 응답을 보냈는지, 브라우저가 받기를 마쳤는지를 시각과 함께 실패에 적는다. 운영체제에 등록하지 않으므로 다른 페이지나 worker의 시스템 글꼴 환경은 바뀌지 않는다. 기존 그려진 글꼴 확인, 한글·대문자 잉크와 자르기 판정, 허용 오차는 그대로 적용한다. [`test_browser_font.py`](../../tests/test_browser_font.py)는 공식 고정 원본의 검증된 바이트로 실제 빈 캐시의 게시·재사용과 손상·병렬 처리를 확인한다. 이 검사는 소스 adapter에 같은 바이트를 공급하며 매 실행마다 새 외부 다운로드를 강제하지 않는다. 실제 공식 주소의 최초 다운로드는 별도 진단 증거로 확인한다. 렌더러 검사는 화면을 그린 뒤 실제 글꼴을 읽고, 같은 컨텍스트의 새 페이지와 별도 컨텍스트에서 시스템 글꼴이 그대로인지 확인한다. 캐시 실패 검사는 일반 pytest 게이트, 검증된 원본을 사용하는 캐시와 렌더러 검사는 Linux `browser` 게이트가 소유한다. macOS `macos-browser`는 원래 두 글꼴 민감 클래스와 `BrowserFontProvision`도 실행한다.

### 브라우저 테스트의 글자 너비

문서 줄의 단계, 이름의 말줄임, 글자 가운데처럼 글자 너비에서 정해지는 검사는 담은 Pretendard가 글꼴 자체의 소수 전진폭(advance)으로 그려진다고 전제한다. 같은 글꼴이라도 브라우저가 글자마다 전진폭을 정수 픽셀로 반올림하면 너비가 달라져 검사가 다른 단계를 고른다. 그려진 글꼴을 보는 `drawn_faces`는 이름만 보므로 이 차이를 잡지 못한다.

Linux에서 힌팅을 정하는 쪽은 실행 파일마다 다르다. Google Chrome과 Playwright의 전체 Chromium은 fontconfig의 `hintstyle`을 따르고, Playwright의 headless shell은 fontconfig와 무관하게 full 힌팅으로 전진폭을 반올림한다. [`helpers_browser.py`](../../tests/support/helpers_browser.py)는 `LIMN_CHROMIUM`, PATH의 `google-chrome`·`chromium`, Playwright 번들 순서로 고른다. GitHub 러너 이미지에는 Google Chrome이 있어 Linux CI는 그것으로 돌고, 없는 개발 기계는 headless shell로 돈다. 그래서 `CHROMIUM_ARGS`의 `--font-render-hinting=none`이 headless shell의 전진폭을 소수로 되돌린다. 이 스위치는 headless shell에만 듣고 Chrome에는 듣지 않는다.

`BundledFontInBrowser`의 `test_text_keeps_the_fonts_own_advances_at_the_interface_size`는 12px 줄이 1200px 줄의 100분의 1인지 재어 이 전제를 한곳에서 확인한다. 이 검사가 함께 실패하면 레이아웃 회귀나 글꼴 부재보다 전진폭 반올림을 먼저 본다. Chrome이 있는 기계의 fontconfig가 `hintfull`이면 스위치가 듣지 않아 이 검사가 실패한다. 이때는 사용자 fontconfig의 `hintstyle`을 `hintslight`로 둔다.

이 절은 담은 글꼴의 너비만 맞춘다. `sans-serif`·`monospace`·`system-ui`로 그리는 글은 기계의 글꼴을 따르므로 그 너비는 기계마다 다르다.

### 검색 안내의 안쪽 간격

검색 안내의 오른쪽 끝은 칸의 실제 오른쪽 테두리 **안쪽**에서 8 CSS px 떨어져야 한다. 소수 배율에서는 브라우저가 테두리를 기기 픽셀에 맞추므로, 선언한 `1px`가 레이아웃에서도 정확히 1 CSS px라는 가정으로 바깥 간격을 재지 않는다. [`test_viewer_search.py`](../../src/limn/viewer/tests/test_viewer_search.py)의 `hint_inner_inset()`은 마지막 grid 칸에 크기가 0인 표식을 두어 실제 내용 끝을 찾고, 오른쪽 안쪽 여백을 더해 테두리 안쪽을 잰다. 표식을 둔 동안과 제거한 뒤에 기존 자식의 사각형과 칸의 화면 PNG 바이트가 그대로인지 확인하고, 실패해도 표식을 제거한다.

`SearchBarGeometry`의 기존 안내 검사는 이 관찰값에 8px와 `0.01px` 허용 오차를 적용한다. `SearchHintInsetChromium`·`SearchHintInsetFirefox`·`SearchHintInsetWebKit`은 같은 관찰과 판정으로 DPR 1·1.25·1.5·2를 확인한다. 이 12개 조건은 기본 pytest의 `browser` 표식으로 수집되며, Linux CI의 브라우저 부분이 각자 세 엔진을 설치해 실행하는 게이트다. native 단축키, 담은 글꼴, 밝은 테마에서의 안쪽 간격만 보장한다. 더 넓은 글꼴·테마·플랫폼 조합의 외부 실측은 정보 검사이며, 실제 Safari 앱과 실기기 증거를 대신하지 않는다.


### 판정 패널과 목차의 엔진 검사

[`test_viewer_cross_browser_panel.py`](../../src/limn/viewer/tests/test_viewer_cross_browser_panel.py)는 판정 패널([viewer.md](viewer.md) §판정 패널)과 목차 따라가기 가운데 엔진마다 다를 수 있는 흐름을 번들 Firefox와 WebKit에서 한 번씩 돌린다. 패널이 문턱에서 켜지고 꺼지며 그 사이에 쪽 아래 줄이 키를 받는지, 스크롤하는 동안 패널·구획 띠·굵은 요약이 같은 쪽을 말하고 패널이 PDF 영역 위 여백에 붙어 쪽 오른쪽 24px에 서는지(`position: sticky`), 먼 요약이 건너뛰어졌다 다시 그려지는지, 키 판정·Enter 이유·Esc 두 번·같은 숫자로 거두기와 [되돌리기], Tab·Shift+Tab과 초점 고리, 패널 위 휠과 컨트롤의 PageDown, 목차가 쪽과 초점을 움직이지 않고 따라가며 마우스·휠·폭 손잡이 끌기 동안 멈추는지를 본다. Chromium의 같은 흐름은 `test_viewer_verdict_panel.py`와 `test_viewer_outline_cap.py`의 `OutlineFollow`가 맡으므로 이 파일은 Chromium을 다시 돌리지 않는다. 기존 Chromium 검사를 다른 엔진으로 옮길 때 고친 가정(마우스의 `pointerId`, 휠과 목차의 부드러운 스크롤, WebKit의 더 짧은 PageDown 보폭, 초점을 받은 입력 칸을 다음 렌더링에 드러내는 WebKit, 늦게 오는 Firefox의 교차 보고)은 이 파일의 시험이 상태를 기다려 흡수한다.

선택할 수 없는 글(패널의 이름, 쪽 아래 줄, 쪽)을 누른 뒤의 PageDown이 PDF 영역을 굴리는지도 세 엔진에서 본다([viewer.md](viewer.md) §문서의 스크롤 키). 넓은 터치 화면의 패널(`WideTouch`)은 다른 엔진에서 돌리지 않는다. 길게 누르기가 CDP 터치를 쓰고, Firefox에서는 44px 탐침이 상자 끝의 판정 차이로 1px 작게 잰다. 이 검사는 실제 Safari 앱, iOS 기기, 실제 터치를 대신하지 않는다.
### 불안정한 테스트

같은 코드에서 통과와 실패를 오가는 테스트는 원인을 찾아 고친다. 원인은 공유 상태, 시간, 실행 순서, 동시성, 자원 수명, 환경, 실제와 다른 대역 가운데 하나다. 시계를 주입하고, 상태를 격리하고, 실제 조건을 기다리는 식으로 그 원인을 없앤다. 재시도, 더 긴 타임아웃, `sleep`, 격리 실행은 영향을 줄일 뿐 고치지 않는다. 녹색이 나올 때까지 다시 돌리지 않는다. 바로 고칠 수 없으면 추적 이슈를 남기고 그 이유와 함께 게이트에서 뺀다. 재실행 플러그인을 두지 않는 것도 같은 이유다.

시간 예산은 부하에 따라 흔들리므로, 검사는 시계 대신 부하와 무관한 양을 잰다. 응답을 기다리는 명령이 일찍 그만두는지는 걸린 시간이 아니라 서버에 물은 횟수로 본다(`test_token_file.py`의 401 검사). 자식 프로세스의 출력 한도를 보는 검사는 그 전에 걸릴 수 없는 시간 한도를 주고, 끝나지 않는 셸 명령을 띄워 한도만이 그것을 끝내게 한다(`test_revisions.py`). [`test_viewer_outline_cap.py`](../../src/limn/viewer/tests/test_viewer_outline_cap.py)의 목차 찾기 검사는 `Proxy`로 항목 필드를 읽은 횟수를 세어 항목당 상한과, 항목 수가 두 배일 때의 증가 배율을 본다. 예전 쌍별 규칙은 이 검사에서 실패한다. 파이썬의 판정 이력 검사(`test_verdict.py`)는 실행한 줄 수의 증가 배율을 본다. 핀 위치 검사([`test_locations.py`](../../src/limn/pins/tests/test_locations.py))는 목록·`pins.md` 렌더·재동기화가 트리 규칙 모듈에서 실행한 줄 수가 핀이 두 배여도 같은지(같은 파일의 핀은 한 번만 판정한다), 핀 한 건과 한 문서의 목록이 레코드 투영 모듈에서 실행한 줄 수가 다른 핀의 수와 무관한지 본다. 핀 줄 기억 검사([`test_kept_lines.py`](../../src/limn/pins/tests/test_kept_lines.py))는 주입한 파싱이 불린 횟수와, 같은 읽기를 다시 할 때 레코드 검사 모듈에서 실행한 줄 수(0)를 본다. 줄 하나를 고친 뒤의 읽기는 핀이 두 배여도 같은 줄 수다. 가벼운 폴링의 읽기 검사([`test_light_poll_reads.py`](../../src/limn/documents/tests/test_light_poll_reads.py), [`test_page_folders.py`](../../src/limn/builds/tests/test_page_folders.py))는 호출 하나가 부른 파일 시스템 함수(파일 열기, `stat`, `lstat`, 폴더 훑기)의 수와 연 파일의 이름을 센다(`tests/support/helpers.py`의 `fs_calls`·`opened`). 두 번째 폴링이 쪽 그림을 열지 않고, 문서마다 쪽 포인터를 한 번 열고, 그 수가 쪽이 3장일 때와 30장일 때 같은지 본다. 원고 수정 시각의 2초 기억에 기대는 검사는 그 기억이 재는 시계를 세워, 시험이 오래 걸려도 같은 결과를 낸다. 원고 감시의 검사([`test_source_watch.py`](../../src/limn/builds/tests/test_source_watch.py))는 감시 스레드를 띄우지 않고 감시의 한 문서 차례와 한 바퀴를 직접 부른다. 문서마다의 시계(`Doc.mcache_clock`: 2초 기억의 날짜를 적는 벽시계와, 물은 시각과 감시가 잰 시각을 재는 뒤로 가지 않는 시계)를 시험이 쥔 것으로 갈아 끼워 2초·15초·10초의 경계를 그 값으로 보고, `time` 모듈은 patch하지 않는다. 감시가 재 둔 읽기와 폴링이 폴더 훑기와 항목 `stat`을 하지 않는지, 그 호출 수가 원고 파일이 300개 늘어도 같은지 센다. 두 측정의 순서는 측정 잠금으로 고정한다. 기다리는 쪽이 생기는 순간을 알리는 잠금 대역(`Contended`)을 문서에 끼워, 그 순간에 다음 일을 일으킨다. 측정 도중에 일어나야 하는 일(쪽 교체, 실패, 종료)은 측정이 지나가는 자리에서 훅을 부르는 문서 대역(`Hooked`)으로 넣는다. 이 계산은 알고리즘의 증가를 막을 뿐 그리는 시간을 보장하지 않는다. 셀 수 없는 정규식의 되짚기는 CPU 시간으로 재서, 기계가 바빠 기다린 시간을 빼낸다. 그 한도는 고정한 초가 아니라 `within_cpu()`([`helpers_cpu.py`](../../tests/support/helpers_cpu.py)) 블록으로 적는다. 그 기계와 파이썬이 정해진 글을 읽는 시간에 비례하므로, 느린 러너의 오래된 파이썬에서도 같은 되짚기만 걸린다. 블록은 그 스레드의 시간만 재고 그동안 파이썬의 메모리 정리를 미룬다. 전체 정리는 앞선 시험들이 남긴 것을 모두 훑어, 재려는 일보다 수십 배 오래 걸릴 수 있기 때문이다. 짝으로 전환할 때의 첫 그림 검사([`test_viewer_pair.py`](../../src/limn/viewer/tests/test_viewer_pair.py))도 누르기 전부터 첫 프레임을 그린 때까지 쪽의 주 스레드가 쓴 CPU 시간(CDP `Performance`의 `threadTicks`)을 재고(그 프레임에서 쪽을 디버거로 세워 두고 읽는다), 포인터의 자리가 같은 전환끼리 견준다. 누른 시간의 길이로 갈리는 키([viewer.md](viewer.md) §핀 표시 숨기기)를 짧게 누르는 검사는 `press_marks_key()`로 누름과 뗌에 시각을 달아 보낸다. 따로 보낸 두 호출의 간격은 기계가 정하기 때문이다. 정해진 시간 뒤에 포기하는 동작을 보는 검사는 걸린 시간에 여유를 더해 견주지 않는다. 기계가 1초 멈추면 그 여유가 없어진다. 기다리게 한 상대가 아직 놓지 않았을 때 돌아왔는지를 본다(`test_figure_close_pull.py`의 잠긴 빌드, `test_tailnet.py`의 말 없는 서버). 한도의 크기까지 보아야 하면 여러 번 가운데 가장 짧은 시간을 그 한도와 견주고(`least_seconds()`), 시간 초과로 멈춘 프로그램이 멈출 때 중간까지 와 있어야 하면 거기까지 간 첫 한도에서 본다(`longer_limits()`). 둘 다 [`helpers_time.py`](../../tests/support/helpers_time.py)에 있다. 바쁜 기계는 시간을 더할 뿐이라, 늘 늦는 코드는 어느 쪽에서도 걸린다. 브라우저에서 그리기 비용의 상한을 보는 검사는 같은 쪽에서 번갈아 잰 비싼 방법과 견준다(`test_viewer_covered_marks.py`). 빌드 검사의 latexmk 한도(`BuildConfig.timeout`)는 실제 시간이 곧 계약이다. 시간 초과를 보는 검사만 1초 한도를 쓴다. 그 대역은 120초 동안 끝나지 않는 자식 프로세스를 두어 한도가 늘 먼저 걸리고, 검사는 대역이 스스로 끝나기 훨씬 전에 돌아왔는지로 한도가 프로세스 묶음 전체를 죽였는지 본다. 나머지 검사는 대역이 몇 밀리초에 끝나므로 한도를 60초로 둔다. 이 값은 재는 양이 아니라 멈춘 검사를 끝내는 장치이고, 보통 몇 밀리초인 대역에 바쁜 기계를 견딜 여유를 크게 남긴다(`test_build.py`의 `Outcomes`).

저장소 뿌리의 `conftest.py`는 Hypothesis의 시간 검사(`deadline`, `too_slow`)를 끈다. 성질 검사의 합격은 걸린 시간과 무관하고, 멈춘 검사는 CI의 시간 한도와 `faulthandler_timeout`이 잡는다.

같은 파일이 테스트를 돌리는 사람의 `LIMN_*` 설정(토큰, 인스턴스 주소, 폴더)을 지우고 테스트가 쓰는 변수(`_FOR_TESTS`)만 남긴다. 테스트가 띄우는 프로그램이 그 설정을 따르기 때문이다. 서버는 실패의 원인 하나를 한 프로세스에서 한 번만 적으므로([`diagnostics.py`](../../src/limn/platform/diagnostics.py)), 테스트마다 그 기록을 비운다. 비우지 않으면 경고를 읽는 테스트는 같은 원인을 낸 테스트가 먼저 돌았을 때 실패한다.

다시 그리는 동작을 기다릴 때는 이전 화면이 이미 만족하는 술어를 기다리지 않는다. Markdown 문서를 다시 그리는 동안 뷰어는 이전 그림을 `#md`에 둔 채 원문을 읽으므로, `DRAWN`만 기다리면 원문 읽기가 느린 기계에서 이전 원문의 그림을 읽는다. 한도 검사가 앞 사례의 한도(`inlines`)를 읽은 것이 그 실패다. `MarkdownBase.redraw`는 그리기 전과 다른 `#md`가 화면에 오기를 기다린다. 원문 읽기를 1.5초 늦추는 고장을 넣으면 예전 기다림은 같은 실패를 내고 새 기다림은 통과한다.

CI 러너에서 처음 띄우는 브라우저는 파일을 차갑게 읽어 느릴 수 있다. 한 부분에서 `google-chrome --version`만 20초(보통 2초)가 걸렸고, 첫 두 클래스가 동시에 띄운 Chromium이 Playwright의 180초 기동 한도를 넘겨 두 클래스의 모든 검사가 실패했다. 그래서 브라우저 부분은 테스트 전에 Chromium을 테스트와 같은 방식으로 한 번 띄운다(`helpers_browser.py`를 스크립트로 실행, `start_chromium_once`). 그 단계는 자기 한도(5분) 안에서 차가운 기동을 치르고, 띄우지 못하면 그 단계가 이름을 걸고 실패한다. 테스트의 기동 한도는 그대로다.

지나가는 상태를 스레드로 폴링해 관찰하지 않는다. 바쁜 기계에서는 폴러가 돌지 못한 사이에 상태가 지나가므로, 상태가 바뀌는 자리에서 기록한다(`test_build.py`의 실제 빌드 단계 검사).

브라우저가 끝내는 지나가는 상태도 테스트의 왕복으로 잡지 않는다. 부드러운 스크롤의 미끄러짐은 0.5초쯤에 끝나므로, 시작하고 한 번 왕복한 뒤에 보거나 키를 누르면 바쁜 러너에서는 이미 끝나 있다. 그 상태에서 무엇이 일어나는지 보는 시험은 브라우저의 끝 이벤트(`scrollend`)를 뷰어에게서 붙잡아 두고 페이지의 시계를 세운다(`test_viewer_verdicts.py`의 `GLIDE_HELD`). 상태는 테스트가 놓을 때까지 이어지므로, 그사이 테스트가 얼마나 걸려도 결과가 같다. 미끄러짐을 시작한 뒤 600ms를 쉬는 고장을 넣으면 시간에 기대던 시험은 `IS_GLIDING`를 거짓으로 읽거나 끝내 참으로 보지 못하고, 붙잡는 시험은 그 뒤 1.5초를 더 쉬어도 통과한다. `GLIDE_HELD`의 스크롤은 뷰어가 시작하지 않은 것이라, 뷰어의 이동을 보는 시험에는 옮겨 쓰지 않는다. 뷰어의 이동이 지나가는 쪽에서 무엇이 일어나는지 보는 시험은 이동과 관찰과 동작을 페이지 안의 한 호출로 한다(`test_viewer_verdict_panel.py`의 `FarJump`). 쪽 목록의 이동(`arrivePage`)을 시작하고, 미끄러짐의 스크롤 이벤트마다 뷰어가 아직 미끄러지는지와 읽는 줄이 정한 쪽에 닿았는지를 보고, 닿은 그 이벤트 안에서 핀 목록을 다시 그리거나 손을 얹는다. 스크롤 이벤트는 미끄러짐의 끝보다 먼저 오므로, 테스트나 프레임이 얼마나 늦어도 동작은 미끄러짐 도중에 일어난다. 이동을 시작한 뒤 테스트 프로세스가 2.1초를 쉬는 고장을 넣으면 왕복으로 기다리던 시험은 시간 초과로 실패하고, 한 호출로 하는 시험은 통과한다.

브라우저 하네스(`BrowserBase`)도 일반 하네스처럼 임시 폴더를 실제 경로로 푼다. 기동이 `--manuscript`를 그렇게 풀기 때문이다. macOS의 임시 폴더는 링크(`/var` → `/private/var`) 아래에 있어, 풀지 않으면 시험이 쓴 핀의 파일은 링크 경로에, 문서의 등록 경로는 실제 경로에 놓인다. 그러면 핀이 제 커밋의 줄을 하나도 갖지 않아 변경 보기가 [커밋 전체 비교]를 내놓지 않는다. Linux 러너의 임시 폴더는 링크 아래가 아니므로, [`tests/test_browser_base.py`](../../tests/test_browser_base.py)가 링크 아래에 임시 폴더를 만들어 이 전제를 확인한다.

바쁜 기계에서만 나는 경쟁은 그 순서를 고정해 재현한다. 바쁜 기계에서는 프레임이 늦어, 뷰어가 프레임에서 듣는 이벤트(스크롤)보다 타이머가 먼저 돈다. [`test_viewer_search.py`](../../src/limn/viewer/tests/test_viewer_search.py)의 `SectionStripOutlineOrder`는 목차에서 고른 직후나 미끄러짐 도중에 뷰어를 고른 것의 기다림(`OUTLINE_PICK_SETTLE_MS`)의 두 배 동안 바쁘게 하거나 그동안 스크롤 이벤트를 붙잡아 이 순서를 만든다. 이것은 결과를 기다리는 시간이 아니라 넣는 고장이고, 그 뒤의 확인은 상태를 기다린다.

합성한 터치 드래그는 모두 공용 손가락(`helpers_browser.Finger`, `touch_drag`)으로 보낸다. 이 손가락은 이벤트마다 제 시각(`timestamp`)을 달고, 마지막 점에 멈춰 있다가 뗀다. 시각이 없으면 브라우저는 이벤트가 도착한 시각으로 떼는 속도를 잰다. 바쁜 러너에서 움직임이 한꺼번에 도착하면 빠르게 움직이던 손가락을 뗀 것이 되어 브라우저가 플링을 시작한다. 플링을 멈추는 탭은 클릭이 아니어서, 바로 뒤의 탭이 칸에 초점을 주지 못하고 입력이 사라진다(`test_viewer_assignee.py`의 메모 칸이 빈 값으로 읽힌 실패). `pace=0`은 움직임을 한꺼번에 보내 그 러너를 흉내 낸다. [`tests/test_browser_touch.py`](../../tests/test_browser_touch.py)가 두 터치 화면에서 이 손가락의 드래그 바로 뒤 탭이 칸에 초점을 주는지 본다. 멈춤이나 시각을 빼면 그 검사가 실패한다. 옛 방식의 드래그가 탭을 삼키는지 보는 대조는 두지 않는다. 탭이 올 때 플링이 아직 도는지가 러너의 지연에 달려 대조 자체가 불안정해지기 때문이다. 예외는 둘이고 그 자리에 까닭을 적는다. 떼는 속도 자체를 재는 검사(`test_viewer_input.py`의 `flick`, 이벤트마다 시각을 달되 멈추지 않고 뗀다)와, 손가락 하나만 보내는 `Finger`로 만들 수 없는 두 손가락 동작이다. 둘 다 바로 뒤에 탭을 두지 않는다.

`pipefail` 아래의 셸 검사에서 `명령 | grep -q`는 첫 일치에서 파이프를 닫는다. 아직 쓸 것이 남은 명령은 SIGPIPE로 죽고, 파이프라인이 실패하므로 바쁜 기계에서만 검사가 깨진다. [`test_instances.sh`](../../src/limn/administration/tests/test_instances.sh)의 세 부분은 파이프를 입력을 끝까지 읽는 `has()`로 끝낸다. 셋이 함께 쓰는 [`instances_support.sh`](../../src/limn/administration/tests/instances_support.sh)는 `LIMN_PROC_NET`을 빈 소켓 표로 두어 호스트에서 도는 서버가 검사에 끼어들지 않게 한다.

[`test_token_file.py`](../../src/limn/administration/tests/test_token_file.py)의 실제 서버 기동 검사는 자식 프로세스의 stdout·stderr를 테스트별 파일에 보존한다. 기동 실패는 종료 상태·인터프리터·실제 거절 문장을 함께 보고하고, 자식이 살아서 멈춘 경우에는 30초 기동 한도 전에 `faulthandler`가 25초 시점의 스택을 남긴다. 대기 시간을 늘리거나 재시도하지 않고 실패 원인을 확인하기 위한 증거다. 정상 기동은 그 자식의 리스너 준비 표식과 실제 소켓 응답을 함께 확인한다. 다른 프로세스가 같은 포트를 듣는 것만으로 통과하지 않는다. 종료 정리는 먼저 정상 종료를 요청하고 제한 시간에 끝나지 않으면 강제 종료한 뒤 자식을 회수한다. 로그는 자식 정리 뒤에 닫는다.

[`test_server_listener.py`](../../src/limn/web/tests/test_server_listener.py)는 역방향 이름 확인이 응답하지 않는 조건에서 IPv4·IPv6의 실제 리스너가 활성화되고 TCP 연결을 받는지 확인한다. 사용 중인 포트의 기동 거절은 [`test_token_file.py`](../../src/limn/administration/tests/test_token_file.py)의 실제 점유 포트 회귀 검사가 확인한다. 이 검사는 이름 확인이 멈추는 조건에서의 소켓 기동을 검증하며, 과거 CI 실패가 같은 원인이었다는 증거를 대신하지 않는다.

### 실제 소켓의 브라우저 테스트

`BrowserBase`는 요청을 가로채 가짜 호스트 `viewer.test`로 서빙한다. 그 주소는 보안 컨텍스트가 아니어서 서비스 워커가 등록되지 않는다. 그래서 워커의 사본 응답과 "네트워크 없이 다시 연 탭"은 그 하네스로 볼 수 없다. [`helpers_live.py`](../../tests/support/helpers_live.py)의 `LiveBase`가 같은 서버 사본(`ps.Server`·`ps.Handler`)을 `127.0.0.1`의 빈 포트에 올린다. 루프백 주소는 보안 컨텍스트라 워커가 등록된다. [`test_viewer_offline_live.py`](../../src/limn/viewer/tests/test_viewer_offline_live.py)가 이 하네스로 돈다.

- **서버는 시험 프로세스의 스레드다.** 프로세스를 따로 띄우지 않으므로 시험이 실패하거나 끊겨도 남는 프로세스가 없다. 정리(`addCleanup`)가 브라우저 컨텍스트를 먼저 닫고, 수신을 멈추고(`shutdown`), 소켓을 놓고(`server_close`), 스레드가 끝났는지 확인한다. 포트는 0으로 받아 시험마다 다르고, 상태 폴더도 시험마다 따로다. 설치된 진입점(`limn serve`)을 띄우는 길은 쓰지 않았다. 그쪽은 정리가 자식 프로세스의 종료에 기대는데, 이 시험이 보는 것은 서버의 기동이 아니라 뷰어와 워커이기 때문이다.
- **컨텍스트는 페이지 정책을 건너뛴다**(`bypass_csp`). Playwright의 문자열 평가가 정책의 `eval` 금지에 막히기 때문이다. 정책 자체는 `test_viewer_csp.py`가 실제 HTTP 서버로 따로 강제해 본다(§브라우저 테스트의 페이지 정책). 알림 글은 브라우저 언어를 따르므로 컨텍스트는 `ko-KR`이지만, 기다림은 알림 글이 아니라 서버가 쥔 `holds.json`, 큐의 개수, 페이지의 상태로 한다.
- **끊기는 것은 페이지와 워커 둘 다다.** Playwright의 `set_offline`은 워커의 요청에 걸리지 않을 때가 있다. 그래서 `cut_off()`는 서버도 브라우저의 요청에 답하지 않고 연결을 닫게 한다(`out_of_reach`). 시험 프로세스의 요청(`LiveBase.server`)은 그대로 답을 받는다.
- **워커가 등록되지 않으면 실패한다.** `open_live()`는 워커가 페이지를 맡지 않으면 "no service worker controls the page"로 실패한다. 건너뛰지 않는다. 워커를 등록하는 줄을 깨뜨려 보면 시험이 모두 실패한다.
- **페이지의 내부 이름은 `LiveTab` 한 곳에 있다.** 시험은 결과(캐시에 든 주소, 서버의 핀, 큐의 개수, 화면이 그린 것)를 묻고, `offAll`·`OFF`·`COMPOSE`·`offStashed` 같은 이름은 그 클래스의 메서드 뒤에 둔다.

시험이 고정하는 것은 여덟이다.

1. 네트워크가 없어도 페이지·받아 둔 정적 파일·PDF가 워커의 사본으로 열리고, `/api/*`는 사본으로 답하지도 않고 사본으로 남기지도 않는다.
2. 쌓아 둔 핀이 네트워크 없는 새로고침을 넘는다. 서버에는 아무것도 가지 않는다.
3. 저장해 둔 읽기는 이 방문의 첫 읽기들이나 연결이 끊긴 것으로 확인된 동안에만 답한다. 연결된 채 실패한 읽기는 저장본이 아니라 말해지는 실패다. 라이트 폴링과 쓰기는 저장본으로 답하지 않고, 호출자가 스스로 다루겠다고 한 거절은 저장되지 않으며 앞서 저장한 좋은 답을 덮지도 않는다.
4. 끊긴 채 다시 연 탭이 저장해 둔 읽기로 문서와 핀 목록을 그리고, 드래그가 상자를 지키고 받아 둔 PDF에서 그 아래 글을 읽으며, 저장하면 핀이 쌓인다.
5. **착륙**(실제 LaTeX 빌드가 필요하다. `latexmk`·`synctex`·`pdftotext`·`pdftoppm`이 없으면 건너뛴다. `LIMN_TEST_REQUIRE_TEX=1`에서는 실패다). 문서를 받아 두고 네트워크를 잃고 핀을 찍은 뒤, 서버 쪽에서 원고를 두 번 다시 빌드하고 다시 연결하면 핀이 정확히 한 개 쓰인다. 그 핀은 같은 드래그를 온라인으로 고른 pick이 답하는 줄에 있고, 붙잡아 둔 빌드로 골라졌으며, 붙잡아 둔 빌드의 폴더는 쪽 그림만 잃고 PDF와 SyncTeX를 지켰다.
6. 서버가 핀을 쓰고 답만 사라진 전송(요청은 서버에 닿게 두고 응답을 버린다)은 다음 전송이 키만으로 물어 끝낸다. 핀은 하나다. 그사이 붙잡은 빌드가 풀려 사라졌어도 보류가 되지 않는다. 답을 버리는 처리기는 페이지가 도는 동안에만 불리므로, 그 조건을 기다릴 때는 `until_routed` 를 쓴다.
7. **답이 없는 서버.** 서버가 요청을 받기만 하고 답하지 않는다(`stop_answering`: 읽은 요청을 처리 앞의 관문에 세운다. 살아 있는 연결의 요청도 같다). 모든 요청이 곧바로 실패하는 `set_offline` 과 다른 상태이고, 인터넷 없는 테일넷이 이렇다. 라이트 폴링이 끊김을 말하고 서버가 다시 답하면 거둔다. 폴링이 세기 전의 드래그도 한도 뒤에 끊긴 채의 선택으로 열려 쌓이고, 그다음 드래그는 서버에 묻지 않는다. 연결된 채 고른 선택의 저장이 답을 받지 못하면 그 키로 시도한 레코드가 되고, 서버가 붙들고 있던 요청을 처리한 뒤의 전송이 핀을 하나로 끝낸다(실제 빌드가 필요하다). 다시 연 탭은 워커의 사본과 저장해 둔 읽기로 열린다. 답의 머리만 보내고 본문을 멈춘 서버(`stop_finishing`)에서도 그렇다. 페이지의 한도는 시험이 줄이고(`LiveTab.waits`), 워커의 4초는 그대로 기다린다. 시험이 끝나면 관문에 남은 요청은 처리하지 않고 버린다 — 요청 스레드는 수신기가 기다리지 않는 데몬이라, 그때 처리된 쓰기는 지워지는 상태 폴더에 떨어진다.
8. **거절.** 페이지·쪽 그림·열린 탭의 읽기 가운데 하나라도 `401`·`403`으로 답하면 워커의 사본과 저장해 둔 읽기가 사라진다. 쌓인 핀·보내는 중인 답글·작성 초안은 남고, 다시 들어오면 받아 둔 문서가 스스로 돌아온다. `503`과 공용 네트워크의 로그인 화면 뒤에는 사본이 그대로 열린다. 서버의 답은 `answer_with`가 바꾼다.

1~4와 7(답 없는 저장 하나는 빼고), 8은 PDF를 시험이 만든 두 쪽짜리 PDF로 서빙하므로 TeX 없이 돈다. 이 시험들은 `browser` 표식을 달고, 착륙은 `tex` 표식도 단다. Linux CI의 브라우저 부분에는 TeX가 없어 착륙을 건너뛴다. `tex` 작업(`-m tex`)이 착륙을 고르지만, 그 러너에서 Chromium이 뜨는지는 이 시험이 정하지 않는다(`LIMN_TEST_REQUIRE_BROWSER`를 두지 않아 브라우저가 없으면 건너뛴다). 둘이 함께 있다고 확인된 곳은 개발 기계다.

보지 못하는 것: Chromium 밖의 엔진, 실제 기기의 탭 버림·비행기 모드, 신원이 있는 접속(루프백 요청은 에이전트로 읽힌다), Markdown·텍스트 문서의 오프라인 핀.

### 테스트 파일의 배치

기능·보안·HTTP·실행 자원·플랫폼 테스트는 소유 패키지의 `tests/`에 둔다. 새 테스트는 그것이 검증하는 슬라이스 안에 두고, 둘 수 없으면 루트 `tests/`에 슬라이스 경로를 따라 두고 이유를 PR에 적는다. 기존 테스트는 승인 없이 옮기지 않는다. 핀의 각 동작 테스트는 `pins/<동작>/tests/`, 모델·레코드·저장·위치 계산을 함께 검증하는 테스트는 `pins/tests/`에 있다. 뷰어의 자산·JavaScript·Chromium 검사도 `viewer/tests/`가 소유한다. 각 파일의 구체적인 관찰 범위는 모듈 docstring에 있다.

| 경로 | 맡은 범위 |
| --- | --- |
| `src/limn/*/tests/`, `src/limn/pins/*/tests/` | 소유 기능과 경계의 값·규칙·입력·저장·HTTP·실행·뷰어 동작. `viewer/tests/test_viewer_role_keyboard.py`는 실제 서버와 저장소에서 사람·에이전트·viewer의 검토 조작 및 거절, PDF 마크 버튼의 Tab·Enter·Space 이동을 본다 |
| `src/limn/administration/tests/test_instances.sh` | 인스턴스 셸 명령·실행 인자·유닛 생성·업데이트·문서 담당 선언의 거절과 우회. 세 부분(`test_instances_commands.sh`, `test_instances_documents.sh`, `test_instances_hosts.sh`)을 각자의 임시 폴더에서 한꺼번에 돌리고 건수를 더한다. 부분 하나만 따로 돌릴 수 있고, 대역과 셈은 `instances_support.sh`에 있다 |
| `tests/contracts/` | 여러 기능의 HTTP·`pins.md` 스냅샷과 성질 검증. 그림 문서 흐름(지도 pick, 요소 핀, 다시 렌더 뒤의 계산 필드)은 `test_contract_snapshot.py`가 [`tests/data/contract_snapshot_figure.json`](../../tests/data/contract_snapshot_figure.json)과 따로 비교한다. 판정 흐름(낱말 파일이 있는 세 종류 문서, 판정 핀 만들기와 거절, 편집 규칙, 더 새 판정에 밀린 핀의 `superseded_by`, `pins.md` 표시)은 [`tests/data/verdict_snapshot.json`](../../tests/data/verdict_snapshot.json)과 따로 비교한다. Markdown 흐름(쪽 필드 없이 저장되는 줄 핀, 블록·절, 제안 수정, 쪽 필드를 다시 보낸 위치 다시 잡기, 휴지통, `pins.md` 의 `—` 와 절 제목)은 [`tests/data/contract_snapshot_markdown.json`](../../tests/data/contract_snapshot_markdown.json)과 따로 비교한다. 텍스트 흐름(`--doc` 확장자로 고른 텍스트 문서, `/api/source` 의 `line_ends`, 쪽 필드 없이 저장되는 줄 핀, `indent`·`para`, 숨은 문자를 더하는 제안 수정, 위치 다시 잡기와 메모 편집, 휴지통, `pins.md` 의 `—`·`indent`·`— 텍스트(쪽 없음)`·숨은 문자 줄)은 [`tests/data/contract_snapshot_text.json`](../../tests/data/contract_snapshot_text.json)과 따로 비교한다. 머리 정보와 수식 흐름(서버가 그대로 보내는 원문 줄, `md:front`·`md:math` 블록 핀, 수식의 TeX를 바꾸는 제안, 머리 정보 블록으로 옮기는 위치 다시 잡기, 휴지통, `pins.md` 범위 칸의 두 값)은 [`tests/data/contract_snapshot_markdown_dialect.json`](../../tests/data/contract_snapshot_markdown_dialect.json)과 따로 비교한다. `test_figure_rollback.py`는 이전 릴리스가 그림 핀 레코드를, `test_suggest_rollback.py`는 제안 수정 레코드를, `test_verdict_rollback.py`는 판정 레코드를, `test_markdown_rollback.py`는 Markdown 핀 레코드를, `test_text_rollback.py`는 텍스트 핀 레코드를, `test_markdown_dialect_rollback.py`는 머리 정보·수식 핀 레코드를 읽고 바이트 그대로 되쓰는지 본다. `test_verdict_keys.py`는 낱말 파일과 저장된 판정의 `key` 규칙이 두 기능에서 같은지 본다. `test_pin_life_walk.py`는 사람과 에이전트가 같은 핀을 정해지지 않은 순서로 다루고 그 사이 원고가 바뀌는 걸음을 시드로 만들어, 요청마다 상태와 `reason`, 거절과 키 재전송이 아무것도 쓰지 않는지, 목록·휴지통·`pins.md`가 같은 상태를 말하는지를 [api.md](api.md)에서 옮긴 모형과 견준다. 어긋나면 그 어긋남이 남는 가장 짧은 요청 열로 줄여 보인다. `test_pin_acts_twice.py`는 핀이 가질 수 있는 상태마다 모든 행위를 사람과 에이전트로 한 번씩 하고, 끝난 일을 다시 청한 요청이 아무 파일도 바꾸지 않는지, `rev`가 레코드가 바뀔 때만 오르는지, 새로 적힌 이름과 스레드 글이 행위자의 것인지를 저장된 레코드에서 본다 |
| `tests/architecture/` | 공개 표면·import 경계, Handbook 참조, 이름·개인정보 규칙, CI 액션의 커밋 고정·체크아웃 자격 증명·uv와 빌드 백엔드 버전 고정, README·스킬 설치 명령의 태그가 `__version__`과 같은지, 뷰어가 저장하는 Markdown 핀 `kind`(`md:<블록>`·`md:section`)가 api.md·viewer.md·스킬의 `references/markdown-text-pins.md`에 모두 있는지, 브라우저 검사의 부분 나누기(모든 테스트가 정확히 한 부분에, 필수 이름의 결과) |
| `tests/tools/` | 테스트 식별자 이동 대조·그림 선택 비교 도구 둘(재구성한 표본, 임계값 격자를 재는 D6 측정 도구), 익명 PoC 서버의 정확한 Host 허용·자원 allowlist·API 읽기와 쓰기 거부 경계 |
| `tests/support/`, `tests/data/`, `tests/fixtures/` | 수집하지 않는 공용 테스트 도우미와 고정 입력·스냅샷·테스트 글꼴 출처와 라이선스, 브라우저 검사를 나누는 `--shard` 플러그인과 단위별 측정 시간. 그림 문서 fixture(그림 스크립트·공통 부품·요소 지도·빌드 폴더와, pick 답을 뷰어처럼 저장하는 도우미, 뷰어 테스트가 쓰는 세 문서(원고·그림·보기 전용 PDF)의 등록과 다시 렌더)는 [`tests/support/helpers_figure.py`](../../tests/support/helpers_figure.py)에 있다 |

pytest는 `tests`와 `src/limn`을 수집하고 `tests/support`에서 공용 도우미를 찾는다. `--import-mode=importlib`는 패키지마다 같은 테스트 파일 이름을 허용한다. 테스트용 `__init__.py`는 필요하지 않다. wheel은 모든 `tests/`를 제외하고 sdist는 검증 소스를 포함한다. basedpyright는 동거 테스트를 제외한 모든 프로덕션 모듈을 엄격히 검사한다(§9).

파일이나 클래스를 옮길 때는 `pytest --collect-only -q -n 0`과 `tools/test_id_map.py`로 식별자 이동을 대조한다. 이전 테스트의 누락·중복이 없고 새 테스트만 더해져야 한다.

## 2. 인스턴스 관리자 테스트

| 항목 | 내용 |
| --- | --- |
| 측정 대상 | 원고별 인스턴스 관리자(`limn` 셸 스크립트와 `cli.py`): 인스턴스 생성(`add`), 실행(`run`), 시작(`start`), 중지(`stop`), 제거(`rm`), 목록(`list`), 상태(`status`), 업데이트(`update`)와 그 종료 코드(재시작·준비 확인 실패 시 3), 되돌리기(`update --ref`), 포트 충돌 감지, 유닛 파일 생성, 환경 변수 파일 읽기/쓰기 |
| 적용 조건 | `src/limn/administration/instances.sh`, `src/limn/cli.py`, `src/limn/administration/systemd/*`, `src/limn/administration/tests/*.sh`, 셸이 부르는 `src/limn/administration/document_claims_*.py`를 바꿀 때 |
| 실행 | `bash src/limn/administration/tests/test_instances.sh` |
| 합격 기준 | 스크립트가 0으로 끝나고 실패 건수가 0이어야 한다. 끝까지 가지 못해 건수를 적지 못한 부분이 있으면 실패다 |
| 보장 범위 | 여러 인스턴스를 격리해 관리하는 셸 계층의 동작을 보장한다. 실제 systemd 데몬·tailscale과의 상호작용은 대역으로 바꾸므로 보장하지 않는다 |

계정 자동 업데이트는 `pytest src/limn/administration/tests/test_*update*.py src/limn/runtime/tests/test_activity.py src/limn/web/tests/test_admitted_http.py`로 검사한다. 예약 멱등성, 계정 격리, 사용 신호와 교체 직전 재검사, 출처 및 버전, 로컬 HTTP 200, 부분 실패 복구와 중단 뒤 독립 실행을 확인한다. `test_update_cuts.py`는 교체와 복구가 기록·설치·재시작의 앞뒤 어디에서 끊겨도 다음 두 번의 실행 뒤 설치와 모든 서버가 한 판인지 빠짐없이 열거해 본다. `test_update_deferral.py`는 새 판을 설치한 뒤 서버가 쓰이기 시작하는 경우를 systemd와 uv의 대역 위에서 실제 교체·복구 코드로 실행해 본다. 새 판이 격리되지 않고 다음 검사에서 적용되는지, 쓰고 있는 서버의 프로세스가 그대로인지, 되돌리는 도중 어디에서 끊겨도 같은지, 진짜 실패는 여전히 전체 복구와 격리로 끝나는지 확인한다. 자동 조회가 15분 경계를 지나도 사용 시각을 갱신하지 않는지, 다른 읽기와 쓰기가 겹칠 때 마지막 사용 시각과 작업 수가 맞는지 검사한다. `pytest src/limn/viewer/tests/test_viewer_updates.py src/limn/viewer/tests/test_viewer_offline_queue.py`로 초안 입력에 따른 조회 전환과 오프라인 캐시 제외를 확인한다. 실제 교체와 복구는 임시 설치·유닛에서만 시험한다. 운영 인스턴스에는 고장을 주입하지 않는다.

공유 포트 준비 검사는 `pytest src/limn/platform/tests/test_readiness.py src/limn/web/tests/test_readiness_http.py src/limn/administration/tests/test_update_fleet.py`로 확인한다. 관리 프로세스를 다시 띄우면 이전 증명이 무효여야 한다. 다른 소유자·PID·경로·전달 요청·만료·재사용은 거부하며, 현재 버전을 확인하지 못하면 설치와 재시작 모두 시작하지 않는다.

## 3. 설치 스모크

| 항목 | 내용 |
| --- | --- |
| 측정 대상 | 패키지 빌드와 클린 가상환경 설치: `uv build`로 wheel/sdist가 생기는지, 깨끗한 환경에 설치해 `limn --help`와 `limn version`이 정상 실행되는지, `limn skill`이 내고 설치하는 파일이 저장소의 `skills/limn/`과 같은지, 런타임 의존성이 비어 있는지, 설치된 서버가 Markdown 문서 하나로 떠서 `/api/version`에 이 체크아웃의 판을 답하는지 |
| 적용 조건 | `pyproject.toml`, 패키지 구조, 진입점을 바꿀 때. PR과 CI의 `install` 작업에서 돈다 |
| 실행 | `uv tool install .` 뒤 `limn version`, `limn serve --help`, `limn help`를 실행하고, 설치된 패키지에 뷰어(지은 스크립트 `viewer/dist/viewer.js` 포함)·브랜드·번들 라이브러리(PDF.js, markdown-it, KaTeX, Pretendard)·인스턴스 셸·systemd 템플릿 파일이 있고, Pretendard 조각이 `SHA256SUMS`와 바이트까지 같으며, PATH에 아무것도 없는 환경(Node 없음)에서 시작 읽기가 지은 스크립트를 채우고 페이지가 그 내용 키로 가리키며 `GET /viewer.js` 처리기가 그것을 답하는지, 테스트 파일이 없는지 확인한다. 정확한 단계는 `ci.yml`의 `install` 작업이 정본이다. 로컬에서 빌드만 볼 때는 `uv build && uv run --isolated python -m limn --help` |
| 합격 기준 | 설치가 성공하고, 설치된 명령이 오류 없이 출력하며, 빠진 패키지 파일과 새어 든 테스트 파일이 없어야 한다 |
| 보장 범위 | 패키징과 진입점 연결을 보장한다. 서버를 띄워 보는 것은 `limn update`가 새 판을 설치하기 전에 하는 시험 기동([instances.md](instances.md) §업데이트와 되돌리기)과 같은 코드이므로, 이 작업이 통과한 판은 켜진 서버를 모두 내리는 판이 아니다. 인스턴스를 systemd로 띄워 브라우저로 접속하는 것은 보장하지 않는다 |

CI는 uv `0.12.23`을 쓰고, 패키지 빌드는 Hatchling `1.32.4`를 요구한다. 개발 의존성의 잠금 파일과 별개로 설치 도구·격리 빌드 백엔드도 검토한 버전을 쓰기 위해서다. 실행 정본은 `ci.yml`의 `setup-uv` 설정과 `pyproject.toml`의 `[build-system]`이고, [`test_ci_pins.py`](../../tests/architecture/test_ci_pins.py)가 누락되거나 정확히 고정되지 않은 버전을 거부한다.

## 4. 에이전트 계약 호환

| 항목 | 내용 |
| --- | --- |
| 측정 대상 | 에이전트가 읽는 파일과 API의 하위 호환: `pins.md` 형식(열 순서, 상태 표시어, 한국어 머리말), HTTP API 응답 스키마, 핀 레코드 필드, 오류 응답 형식 |
| 적용 조건 | `pins.md` 렌더링, API 경로·응답, 핀 레코드 구조를 바꿀 때 |
| 실행 | 자동: `tests/contracts/test_contract_snapshot.py`(원고 흐름, 그림 문서 흐름, 판정 흐름, Markdown 흐름, 텍스트 흐름, 머리 정보와 수식 흐름), `src/limn/pins/tests/test_model.py`, `tests/contracts/test_figure_rollback.py`(이전 릴리스 v0.3.5·v0.3.7·v0.3.8이 그림 핀 레코드를 읽고 바이트 그대로 되쓰는지. 그 태그가 없는 얕은 클론은 그 릴리스만 건너뛰고, CI는 전체 이력을 받아 모두 돈다), `tests/contracts/test_suggest_rollback.py`(이전 릴리스 v0.4.23이 제안 수정 레코드를 읽고 바이트 그대로 되쓰는지. 태그가 없으면 같은 규칙으로 건너뛴다), `tests/contracts/test_verdict_rollback.py`(이전 릴리스 v0.4.25가 판정 레코드 — 살아 있는 핀과 휴지통 사본, 쪽 전체 그림과 쪽 전체 PDF, 판정이 아닌 손으로 고친 값 — 를 깨진 줄 없이 읽고 두 파일을 바이트 그대로 되쓰는지. 태그가 없으면 같은 규칙으로 건너뛴다), `tests/contracts/test_markdown_rollback.py`(이전 릴리스 v0.4.46이 `page`·`frac`·`pdf_build` 없는 Markdown 핀 레코드 — 살아 있는 핀과 휴지통 사본 — 를 깨진 줄 없이 읽고 두 파일을 바이트 그대로 되쓰는지. 태그가 없으면 같은 규칙으로 건너뛴다), `tests/contracts/test_text_rollback.py`(이전 릴리스 v0.4.50이 `indent`·`para` 와 숨은 문자를 더하는 제안을 가진 텍스트 핀 레코드 — 살아 있는 핀과 휴지통 사본 — 를 깨진 줄 없이 읽고 두 파일을 바이트 그대로 되쓰는지. 태그가 없으면 같은 규칙으로 건너뛴다), `tests/contracts/test_markdown_dialect_rollback.py`(이전 릴리스 v0.4.51이 `md:front`·`md:math` 핀 레코드 — 머리 정보 블록으로 옮긴 핀, 수식의 제안, 휴지통 사본 — 를 깨진 줄 없이 읽고 두 파일을 바이트 그대로 되쓰며 `pins.md` 범위 칸에 그 `kind` 를 적는지. 태그가 없으면 같은 규칙으로 건너뛴다). 수동: [api.md](api.md)와 [SKILL.md](../../skills/limn/SKILL.md)의 설명이 일치하는지 대조 |
| 합격 기준 | 스냅샷 테스트 통과, 스키마에 필수 필드가 빠지지 않음, 기존 필드의 의미가 바뀌지 않음 |
| 보장 범위 | 기존 에이전트가 새 버전의 Limn과 통신할 때 깨지지 않음을 보장한다. 에이전트 자체의 버그는 보장하지 않는다 |

## 5. 화면 실측

| 항목 | 내용 |
| --- | --- |
| 측정 대상 | 브라우저 뷰어의 시각적 요소: 패널 너비와 접힘 상태, 핀 마커의 위치와 색상, 디자인 토큰(CSS 변수), 반응형 레이아웃, Lucide 아이콘 렌더링 |
| 적용 조건 | `src/limn/viewer/` 아래의 HTML·CSS·JS를 바꿀 때 |
| 실행 | 자동: `src/limn/viewer/tests/test_viewer.py` 안의 `Frontend*` 가드 테스트. 수동: 변경 전후 스크린샷 비교, 또는 브라우저 개발자 도구에서 실측 |
| 합격 기준 | 자동 가드 통과, 변경 전후 레이아웃 깨짐 없음, 디자인 토큰 값이 [viewer.md](viewer.md)와 일치 |
| 보장 범위 | 지정된 뷰포트와 테마에서의 렌더링을 보장한다. 모든 OS·브라우저 조합에서의 픽셀 단위 일치는 보장하지 않는다 |

## 6. 정량 게이트가 없는 영역

아래 영역은 CI에서 숫자로 떨어지는 자동 게이트가 없다. 어떻게 메꾸는지 함께 적는다.

| 영역 | 없는 이유 | 메꾸는 법 |
| --- | --- | --- |
| 실제 테일넷 다중 사용자 접속 | CI 러너가 테일넷에 조인할 수 없다 | `--auth trusted-proxy`와 `src/limn/security/tests/test_access.py`의 헤더 시뮬레이션으로 대조 |
| 실제 TeX 엔진의 다양한 원고 | §1의 선택 회귀 시험이 현재 CI에 설치된 도구와 문서 클래스를 쓴다. 전체 TeX Live를 설치하는 비용이 크다 | kotex/xeCJK, minted, 별도 글꼴이나 패키지가 필요한 클래스는 저장소 밖의 LaTeX 호환성 매트릭스로 수동 검증한다. [ADR-0061 D3](../adr/0061-real-tex-pick-corpus.md#결정) |
| 브라우저 알림(Service Worker) 실기 동작 | 헤드리스 브라우저에서 푸시 알림 환경이 제한된다 | `sw.js` 구문 검사와 `test_notifications.py`의 이벤트 스트림 검사로 분할 |
| 서비스 워커의 사본 응답과 끊긴 채 다시 연 탭 | 자동 검사가 있다([§실제 소켓의 브라우저 테스트](#실제-소켓의-브라우저-테스트)). 없는 것은 실제 기기다 | Chromium만 본다. iOS Safari·Firefox의 워커, 기기가 탭을 버리는 일, 실제 비행기 모드의 시계는 보지 못한다. 그 기기들은 손으로 확인한다([viewer.md](viewer.md) §끊긴 채 보기와 핀 쌓기) |
| 뷰어 JS 단위 테스트 프레임워크 | 브라우저 JS 린터나 Jest 같은 별도 러너를 두지 않는다(타입 검사 `tsc`만 둔다, §9) | `test_viewer_source.py`의 AST 토큰 검사와 `test_viewer_browser.py`의 Playwright 통합으로 대체 |
| Handbook 같은 파일 안의 §참조 | 정규식만으로 같은 파일의 앵커 존재를 완벽히 가리기 어렵다 | PR 리뷰에서 사람이 링크를 직접 클릭해 확인 |
| private 도우미와 테스트 함수·메서드·fixture의 docstring | docstring 검사(Ruff)는 프로덕션 공개 항목과 테스트 모듈·클래스의 존재만 본다. 기존 테스트 함수의 누락이 많아 테스트 경로에서 `D102`–`D107`을 끈다 | 새로 쓰거나 고친 항목은 리뷰가 docstring의 존재와, 그 설명이 단언과 맞는지 확인한다([code-style-roadmap.md](code-style-roadmap.md) §R9) |
| 스냅샷 흐름 밖의 계약 | 경로별 테스트가 응답의 관련 필드를 확인한다(§4) | 스냅샷에 없는 경로의 응답 전체 바이트는 비교하지 않는다 |

## 7. Handbook 출판

| 항목 | 내용 |
| --- | --- |
| 측정 대상 | Handbook이 작성 표준(목록·role 배정·H1 하나·강조 상자 label·코드 언어·단순 표·내부 링크와 절 대상)을 지키고 한 장짜리 HTML로 묶이는지 |
| 적용 조건 | `docs/handbook/`, `docs/handbook/book.json`, `tools/handbook-publish/`를 바꿀 때. CI `lint` 작업은 모든 변경에서 `check`를 돌린다. 그 작업은 `book.json`이 고정한 Pandoc을 아래 §준비대로 받는다. Pandoc이 없는 머신의 `check`는 색인 표까지만 보고 멈추므로, 장의 규칙(중복된 제목 ID, 없는 절로 가는 링크)은 거기서만 걸린다. 폰트가 필요한 `build`는 CI에서 돌지 않는다 |
| 실행 | 아래 §준비를 마친 뒤 `uv run python tools/handbook-publish/publish.py check docs/handbook/index.md`, 이어서 `uv run python tools/handbook-publish/publish.py build docs/handbook/index.md --output .handbook/out/index.html` |
| 합격 기준 | 두 명령이 0으로 끝난다. 폰트 SHA-256과 Pandoc 버전은 `book.json`의 값과 정확히 같아야 한다 |
| 보장 범위 | 형식과 링크 대상까지다. 내용이 코드와 맞는지는 보장하지 않는다. PDF 출판은 `book.json`에 고정한 Playwright·Chromium이 따로 필요하다 |

### 준비

출판은 개발 의존성에 없는 Pandoc과 본문 폰트를 따로 요구한다. 둘 다 `book.json`이 버전을 고정하고 `publish.py`가 실행 전에 대조하므로, 받는 자리와 판본까지 정해 두어야 같은 결과가 다시 나온다. 받은 것은 모두 `.gitignore`에 든 `.handbook/`에 두어 작업 트리를 더럽히지 않고, 머신 전역에는 설치하지 않는다. 지우려면 `.handbook/`를 지운다.

- **Pandoc.** `book.json`이 고정한 판본의 공식 릴리스 자산을 받는다(`jgm/pandoc` 릴리스의 해당 태그, macOS arm64는 `pandoc-<판본>-arm64-macOS.zip`). GitHub이 그 자산에 알리는 digest와 받은 파일의 SHA-256을 맞춰 본 뒤 풀고, 나온 `bin/pandoc`을 출판 명령에만 `PATH` 앞에 붙여 쓴다. 패키지 관리자의 최신 Pandoc은 판본이 달라 `publish.py`의 정확 일치 대조를 통과하지 못한다.
- **폰트.** `book.json`의 `font.path`가 가리키는 자리에 Pretendard Regular OTF를 둔다. 뷰어가 담은 가변 `woff2` 조각([viewer.md](viewer.md) §글꼴)이 아니라 정적 OTF이고, 판본은 [`src/limn/vendor/pretendard/README.md`](../../src/limn/vendor/pretendard/README.md)가 적은 것과 같다. 그 릴리스 묶음의 `public/static/Pretendard-Regular.otf`를 꺼내 쓴다. Pretendard 릴리스 자산에는 digest가 없으므로 무결성은 `book.json`의 SHA-256 대조가 맡는다.

`check`는 작성 표준 진단이 없을 때에만 Pandoc 판본을 대조한다. 그래서 `check`가 0으로 끝난 것은 두 대조를 모두 지났다는 뜻이다. `publish.py`는 진단만 출력하므로 통과하면 아무 말도 하지 않는다. Pandoc이 `PATH`에 없으면 `Pandoc tool` 진단과 함께 3으로 끝난다.

## 8. 정적 검사

| 항목 | 내용 |
| --- | --- |
| 측정 대상 | 파이썬: 문법 오류, 쓰지 않는 import, 정의되지 않은 이름, 흔한 버그 패턴(`B`), 종료 코드를 정하지 않은 `subprocess.run`(`PLW1510`), 스타일 규칙(`E`·`W`, import 순서 `I`, 옛 문법 `UP`, 단순화 `SIM`), 프로덕션 공개 항목의 docstring 누락(`D100`–`D107`)과 테스트 모듈·클래스의 누락(`D100`·`D101`), 그리고 코드 모양이 `ruff format`의 출력과 같은지. 셸: `administration/instances.sh`·`instance_*.sh`·`test_instances.sh`의 ShellCheck 경고 |
| 적용 조건 | 모든 변경. CI `lint` 작업이 항상 돈다 |
| 실행 | `uv sync --group dev` 뒤 `uv run ruff check`, `uv run ruff format --check`, `uv run shellcheck src/limn/administration/instances.sh src/limn/administration/instance_*.sh src/limn/administration/tests/*.sh src/limn/builds/office_image/make.sh`. 포매팅이 어긋나면 `uv run ruff format`이 고친다. 두 도구 모두 개발 의존성이라 로컬과 CI가 `uv.lock`의 같은 버전을 쓴다 |
| 합격 기준 | 세 명령이 0으로 끝난다. 규칙을 끄려면 그 줄에 이유를 적은 주석과 함께 끈다 (예: `# shellcheck disable=SC2016` 위에 이유 한 줄). 포매터를 `# fmt: off`로 끄는 것은 정말 표 모양인 데이터에만 쓴다 |
| 보장 범위 | 켠 규칙만이다. 규칙 목록과 끈 규칙은 `pyproject.toml`의 `[tool.ruff.lint]`가 정본이고, 끈 이유는 [code-style-roadmap.md](code-style-roadmap.md) §R4에 있다. docstring은 프로덕션 공개 항목과 테스트 모듈·클래스의 누락을 검사하며 private 도우미·테스트 함수·메서드는 제외한다 (§6). 타입은 §9가 본다. 뷰어 JS에는 린터가 없다. 타입은 §9의 `tsc`가 보고, §1의 `test_viewer_files`가 node로 문법을, `test_viewer_source`가 토큰으로 죽은 함수·주석에 삼켜진 문장·닫힌 값 표를, `test_viewer_markup`이 HTML 싱크와 `html` 태그 규칙([viewer.md](viewer.md) §마크업 만들기)을 본다 |

## 9. 타입 검사

| 항목 | 내용 |
| --- | --- |
| 측정 대상 | 파이썬 프로덕션 모듈의 타입 정합성을 basedpyright의 `all` 모드로: 함수 인자와 반환값의 타입 일치, `None` 검사 누락, 닫힌 합 타입·`Literal`·enum 위 `match`의 빠진 경우(`reportMatchNotExhaustive`), 닫힌 `Literal` 밖 값과의 `==`·`!=`·`in`(`reportUnnecessaryComparison`·`reportUnnecessaryContains`), 공급자가 소비자의 Protocol을 충족하는지, 명시한 `Any`와 `Any`가 흘러드는 값(`reportExplicitAny`·`reportAny`·`reportUnknown*`), 암묵적 재내보내기(`reportPrivateLocalImportUsage`). 끈 규칙 넷과 이유는 [code-style-roadmap.md](code-style-roadmap.md) §R4 |
| 적용 조건 | 파이썬 코드를 바꿀 때. CI `lint` 작업에서 돈다 |
| 실행 | `uv run python tools/check_types.py`. basedpyright를 `--pythonplatform Linux`와 `Darwin`으로 차례로 돌린다. 표준 라이브러리 타입 정의는 플랫폼마다 선언하는 이름이 달라(`os.sched_getaffinity`는 macOS에 없다) CI의 Linux와 기여자의 macOS 양쪽 기준으로 검사한다. 플랫폼에 따라 없는 함수는 정적으로 부르지 않고 실행 시점에 찾는다. 설정은 `pyproject.toml`의 `[tool.basedpyright]`, basedpyright 버전은 `uv.lock`이 정한다. 검사기 설정이 보장을 지키는지는 `uv run pytest -q tests/architecture/test_type_gate.py`가 저장소 설정 그대로 넣어 본 위반으로 확인한다 |
| 합격 기준 | 두 실행이 `0 errors`로 끝난다. basedpyright는 `.basedpyright/baseline.json`에 적힌 오류를 넘어가므로, 이 파일이 있으면 검사기를 돌리기 전에 실패한다. `# type: ignore`는 아무것도 막지 않으며(`enableTypeIgnoreComments = false`), `# pyright:` 주석과 `typing.cast`는 §11이 거부한다 |
| 보장 범위 | Linux와 macOS 기준의 정적 타입 규칙 위반을 모두 잡는다. Windows는 지원 대상이 아니라 검사하지 않는다. 테스트 모듈은 검사하지 않는다. 런타임 값의 범위나 비즈니스 불변식은 보장하지 않는다(§1 파이썬 테스트가 맡는다) |

뷰어의 TypeScript도 같은 절의 게이트다([viewer.md](viewer.md) §타입 검사·§모듈 경계, [ADR-0042](../adr/0042-viewer-es-modules.md), [ADR-0043](../adr/0043-viewer-typescript.md)).

| 항목 | 내용 |
| --- | --- |
| 측정 대상 | `src/limn/viewer/js/`의 ES 모듈(`*.ts`)과 지은 스크립트 `src/limn/viewer/dist/viewer.js`: 모든 모듈이 진입점의 번들에 포함되는지, 지은 파일이 다시 지은 바이트와 같은지, 타입을 걷는 단계가 TypeScript의 출력과 같은 프로그램을 남기는지, 주석을 걷은 글이 다른 파서(esbuild)로 읽어도 같은 프로그램인지, 정의되지 않은 이름, 닫힌 값 표에 없는 멤버, 없는 속성 접근, 잘못된 인자 타입과 개수, 지울 수 없는 TypeScript 문법, `strict` 전체의 위반, ESLint 규칙(`any` 값과 타입에 쓴 `any`, 타입 단언·비널 단언, 검사기를 끄는 주석, JSDoc에 쓴 타입, 다른 모듈 상태에 쓰기, 헷갈리는 전역, 빠진 `switch` 멤버, 약어인 이름, 이력이 든 주석), 모듈 경계(순환, 나열하지 않은 기능 의존, 공용 모듈의 기능 의존, 역할 규칙, 제자리에 없는 모듈), DOM 질의의 타입 인자, 페이지 요소의 선언 `types/page.d.ts`가 `index.html`에서 다시 지은 글과 같은지, 그리고 모듈·서비스 워커·파싱 워커·`.mjs` 도구의 글이 Prettier의 출력과 같은지 |
| 적용 조건 | 뷰어 JS, `src/limn/viewer/types/`, 개발 도구 설정을 바꿀 때. CI `lint` 작업에서 돈다 |
| 실행 | `npm ci --ignore-scripts` 뒤 `npm run build:check`(Rollup으로 다시 지어 커밋된 파일과 비교), `uv run python tools/page_elements.py --check`(`index.html`에서 페이지 요소의 선언을 다시 지어 커밋된 `types/page.d.ts`와 비교, [viewer.md](viewer.md) §타입 검사), `npm run typecheck`(`tsc -p .`, TypeScript 7, `strict` 전체), `npm run format:check`(`prettier --check .`, 범위는 `.prettierignore`가 정하고 서식은 `.prettierrc.json`이 정한다. 어긋나면 `npm run format`이 고친다), `npm test`(경계 검사, ESLint 지역 규칙과 이름·주석 규칙의 낱말 목록, 타입 걷기 단계의 제 사례와 모든 모듈에서 `transpileModule`과의 대조, 뷰어 규칙의 사례와 속성, `tools/tests/`), `uv run python tools/strict_ratchet.py`(`tools/check_viewer_boundaries.mjs`의 네 규칙 위반이 하나라도 있으면 실패한다. ESLint 규칙별 수는 파일마다 `tools/strict-baseline.json`과 대조한다). 도구의 판은 `package-lock.json`이 정한다. 위반 메시지 자체는 `npm run lint`·`npm run boundaries`로 본다 |
| 합격 기준 | `build:check`는 같다고 알리고, `page_elements.py --check`는 출력 없이 0으로 끝나고, `typecheck`는 출력 없이 0으로 끝나며, `format:check`는 모든 파일이 서식에 맞는다고 알리고, `npm test`는 실패가 없고, 래칫은 기준과 같은 수를 알린다. 기준보다 많은 수(새 위반)와 적은 수(낮추지 않은 기준) 모두 실패다. `@ts-ignore`·`@ts-expect-error`·`eslint-disable` 주석은 쓰지 않는다(ESLint는 주석 설정을 읽지 않는다) |
| 보장 범위 | `tsconfig.json`의 옵션(`strict` 전체 포함)은 전부, 모듈 경계 네 규칙은 모든 위반을 막고, ESLint는 파일별 기준선을 넘으면 실패한다. `build:check`는 커밋된 번들을 바이트 단위로 검증하고, §1의 `test_viewer_files`는 서버가 그 파일을 읽어 고전 스크립트로 제공하는지 확인한다. 페이지 요소의 선언이 페이지와 실행 중인 화면에서 참인지는 §1의 `test_viewer_page_elements`가 모듈의 `$('#id')`·마크업과 브라우저로 확인한다. API 응답의 모양(`types/api.d.ts`)은 `api()`가 엔드포인트마다 돌려주는 타입과 그 타입을 단 상태·함수에서 보고, 그 선언이 실제 응답과 맞는지는 §1의 `test_viewer_types`가 계약 스냅샷·실제 처리기·동기화 생성 함수로 확인한다. 번들한 PDF.js의 선언(`types/pdfjs.d.ts`)이 그 판과 맞는지는 §1의 `test_vendor_pdfjs_types`가 번들한 모듈로 확인한다. 번들한 KaTeX의 선언(`types/katex.d.ts`)은 §1의 `test_vendor_katex_types`가 같은 방식으로 확인한다. 저장소·워커 메시지에서 들어오는 값의 가드는 `test_viewer_guard_data`가 그 실제 출처의 값(저장소의 모든 Markdown 파일, 실제 writer가 쓴 저장 값, 서버의 pick 응답)으로 확인한다. 런타임 동작은 §1이 맡는다 |

값만 보고 정하는 뷰어 규칙은 브라우저 없이 `tools/tests/`에서 확인한다. `rules_*.test.mjs`는 참값을 아는 입력(편집, 패치, 쪽 위의 상자, 응답을 잃은 쓰기)을 씨앗으로 만들어 규칙이 약속하는 바를 본다. 실패하면 가장 작은 사례를 적는다. Node가 불러올 수 없는 모듈의 규칙은 `viewer_rules.mjs`의 `pulled()`가 지은 스크립트에서 꺼내므로, 모듈을 고친 뒤에는 먼저 `npm run build`를 돌린다.

## 10. 기능 경계 검사

| 항목 | 내용 |
| --- | --- |
| 측정 대상 | 기능 패키지의 명시적 `__all__`, 기능 모듈이 다른 기능에서 가져오는 모든 import(공개한 이름 포함), 진입점의 `ENTRYPOINT_IMPORTS` 밖 조립 import와 쓰이지 않는 승인, 승인된 importer가 없는 `__all__` 이름, `TEST_EXPORTS`의 이름을 기능 밖 테스트가 실제로 import하는지, 진입점이 아닌 모듈의 진입점 import, 경계 코드에서 기능으로 이어지는 경로, 소비 기능의 빌드 marker·이력 파일명 참조, 소유권 없는 루트 모듈·미등록 패키지 |
| 적용 조건 | Python 파일·기능 경계를 바꿀 때. CI `lint`와 파이썬 테스트가 항상 실행한다 |
| 실행 | `uv run python tools/check_boundaries.py`; 검사기 자체의 탐지 능력은 `uv run pytest -q tests/architecture/test_boundaries.py` |
| 합격 기준 | 위반 0건, 검사 대상 소스가 존재한다. 다른 기능의 비공개 import, 다른 기능이 공개한 이름의 import, 공용 모듈을 거쳐 기능에 닿는 경계 코드, 서로 import하는 두 기능(직접, 그리고 공용 모듈 경유), 기능 모듈의 진입점 import, 승인된 importer가 없는 `__all__` 이름, 쓰이지 않는 진입점 승인, 미승인 진입점 import, 기능 밖 테스트가 import하지 않는 테스트용 export, 소유권 없는 모듈을 넣으면 실패하고 같은 기능의 내부 import는 통과한다. 루트 Python 파일은 버전 선언과 세 실행 진입점만 허용한다 |
| 보장 범위 | Python AST에 드러나는 절대·상대 import와 전이 경로, 명시적인 빌드 marker·이력 파일명 문자열. 파일명을 동적으로 조립하는 코드는 이 검사만으로 차단하지 못하므로 리뷰가 확인한다. `ENTRYPOINT_IMPORTS`·`TEST_EXPORTS`의 변경은 설계 리뷰 대상이다. 테스트는 기능의 내부 모듈을 직접 import할 수 있고 검사기는 테스트의 import를 `TEST_EXPORTS`의 근거로만 읽는다. 공급자의 값이 소비자가 선언한 Protocol을 충족하는지는 이 검사가 아니라 `server.py`와 각 조립 모듈을 보는 basedpyright(§9)가 확인한다. 공급자 질의 테스트는 과거 발행본의 독립성·누락 marker의 기본값·원고 동등성 투영을, 참여자 성질 테스트는 신원 외 필드 배제를, 알림 테스트는 수신자·선택 필드·발췌를 확인한다. 동적 import 문자열·런타임 속성 접근·투영에 담는 정보의 적절성도 리뷰가 확인하며 API 동작 보존은 §4가 확인한다 |

## 11. 모듈 역할 검사

| 항목 | 내용 |
| --- | --- |
| 측정 대상 | 프로덕션 모듈마다 경로와 파일 이름이 정하는 역할과 그 역할의 규칙([code-style-roadmap.md](code-style-roadmap.md) §R11): 역할이 없는 이름(`role-unknown`), 역할이 import할 수 없는 역할의 모듈 import(`role-imports`), 순수 역할이 런타임 import 경로로 닿는 I/O와 그 밖 역할의 직접 I/O(`io`), 허용되지 않은 역할의 `limn.web` import(`web-import`), 파싱 역할 밖의 `isinstance`·`issubclass`(`isinstance`), `typing.cast`(`cast`), `# type: ignore`·`# pyright:` 주석(`ignore-comment`), 몸이 `assert_never(...)` 하나가 아닌 와일드카드 `case`(`wildcard-case`), 판단·모델·선언의 공개 서명과 필드의 `str`·`int`·`dict`(`primitive`, 별칭은 펼쳐서 본다), 한 함수에서 30개를 넘은 분기의 수(`branches`) |
| 적용 조건 | Python 파일을 더하거나 옮기거나 바꿀 때. CI `lint` 작업과 파이썬 테스트가 항상 실행한다 |
| 실행 | `uv run python tools/check_fitness.py`. 기준선을 내릴 때는 `--update`, 모듈을 옮겼을 때는 `--update --rename src/limn/<옛 경로>=src/limn/<새 경로>`, 여럿으로 나눴을 때는 `--update --split src/limn/<옛 경로>=src/limn/<새 경로>,…`. 검사기 자체의 탐지 능력은 `uv run pytest -q tests/architecture/test_fitness.py` |
| 합격 기준 | 모듈별·규칙별 수가 `tools/fitness-baseline/<슬라이스>.json`과 같다. 수가 기준선보다 많으면 실패하고 그 위반의 줄을 알린다. 적어도 실패하며 `--update`로 내릴 때까지 그렇다. `--update`는 수를 하나라도 올려야 하면 아무것도 쓰지 않고 실패한다. `PRIMITIVE_ALIASES`가 없는 별칭을 가리켜도 실패한다. 검사기 시험은 규칙마다 넣은 위반이 거부되고 같은 자리의 합법 코드가 통과하는지, 역할이 없는 이름이 거부되는지, 기준선이 오르지 않고 낡은 기준선이 실패하는지 확인한다 |
| 보장 범위 | Python AST에 드러나는 파일 이름·import·호출·주석·`match`·타입 표기. 이름이 모듈의 실제 일과 맞는지, `Path` 값의 I/O 메서드 호출, 동적 import, 런타임 속성 접근은 리뷰가 본다. 원시 타입 규칙은 `str`·`int`·`dict`만 본다. 기준선 안의 위반은 막지 않는다. 기준선의 수를 늘리는 변경은 설계 리뷰 대상이다 |

## 구조 이동의 동작 불변 증명(차등 비교)

코드를 옮기거나 리팩토링할 때는 **동작이 바뀌지 않았음**을 차등 비교(differential testing)로 증명한다.

1. **이동 전 측정:** 이동할 대상 모듈의 테스트를 돌려 통과 상태와 실행 시간을 기록한다.
2. **이동 실행:** 파일 이동, import 경로 변경, 조립 지점 연결을 수행한다.
3. **이동 후 대조:** 같은 테스트를 다시 돌려 정확히 같은 결과가 나오는지 확인한다.
4. **스냅샷 대조:** `tests/contracts/test_contract_snapshot.py`로 에이전트 계약에 바이트 단위 차이가 없는지 확인한다.
5. **보고:** 이동 전후의 테스트 건수, 소요 시간, diff 행 수를 PR 설명에 숫자로 적는다.

## 결과를 보고하는 법

게이트 실행 결과는 주관적 감상이 아니라 **측정된 수치**로 보고한다.

- "테스트 통과함" 대신: `1826 passed, 11 skipped in 119s (pytest -n 4)`
- "린트 깨끗함" 대신: `ruff check: 0 errors, ruff format: ok, shellcheck: 0 warnings`
- "인스턴스 테스트 통과" 대신: `test_instances.sh: 190 passed, 0 failed`
- 실패가 있으면: 실패한 테스트 이름, 에러 메시지 첫 줄, 재현 명령을 함께 보고한다.

테스트를 더하거나 고친 변경은 수치와 함께 다음을 적는다.

- 새 테스트마다 실제로 본 실패 실행과, 그 실패를 낸 변이(일부러 깨뜨린 줄) 또는 TDD red 단계
- 버그 수정의 회귀 테스트는 수정 전 실패와 수정 후 통과, 두 실행
- 성질 테스트가 맞을 법한 코드에 쓰지 않았다면 그 이유
- 대역으로 바꾸었거나 이 환경에서 돌리지 못한 관리 의존성(TeX, Chromium, node 등)
- 남은 한계

## 요청과 자원 권한 경계

`src/limn/web/tests/test_request_boundary.py`와 `src/limn/web/tests/test_request_input.py`는 중복 키·헤더·잘못된 인코딩을 거부하고 연결을 닫으며 상태를 쓰지 않는지 확인한다. `src/limn/security/tests/test_authority.py`는 역할별 기존 허용 동작, 새 경로 등록의 기본 거부, 등록된 모든 POST의 작업 선언, 작업·대상·인스턴스가 다른 권한의 거부와 신원 스냅샷을 검증한다. `src/limn/security/tests/test_access_paths.py`는 주체 × 진입 경로와 역할 × 핀 동작·읽기 경로를 실제 처리기로 확인한다. `src/limn/security/tests/test_header_parsers.py`는 Bearer·Host·Origin·신원 헤더·신뢰 프록시 목록 파서가 생성한 어떤 입력에도 값이나 정해진 거절만 내고, 루프백 Host가 루프백 Origin만 받는지 확인한다. `src/limn/platform/tests/test_manuscript_files.py`는 원고 제외 경로, 검사 뒤 심볼릭 링크 교체, 일반 파일 제한과 디스크립터 정리를 실제 파일로 확인한다. `src/limn/pins/tests/test_pin_sequences.py`는 생성한 전이 시퀀스의 상태·식별자·revision·레코드 왕복을 확인한다.

관리 모드와 소유자의 접근 관리는 다섯 층으로 본다([ADR-0055](../adr/0055-access-managed-from-the-viewer.md)). 상태 파일은 [`test_access_store.py`](../../src/limn/security/tests/test_access_store.py)가 본다 — 없는 파일·켜짐·꺼짐·못 쓰는 파일(깨진 JSON, 객체 아님, 모르는 `version`, 불린 아닌 `managed`, 읽기 실패) 네 갈래와 왕복·권한 `0600`이다. 입장 판정은 [`test_access.py`](../../src/limn/security/tests/test_access.py)가 **전환 전 판정이 바뀌지 않는 것**을 `--allow`·`--members-only`·둘 다 없음 세 구성에서 못박고, 관리 모드에서 빈 명단이 아무도 들이지 않는 것과 `--allow`가 무시되는 것을 함께 본다. 멤버 쓰기의 순수 연산·마지막 `owner` 규칙·한 번 잡는 트랜잭션은 [`test_people_store.py`](../../src/limn/security/tests/test_people_store.py), 전환은 [`test_access_managed.py`](../../src/limn/security/tests/test_access_managed.py)가 본다 — 기본 목표가 무동작인 것, `people.json`을 먼저 쓰고 `access.json`을 마지막에 쓰는 것, 멱등성, 자기를 잠그는 요청의 거절, 본문이 말하지 않은 `owner`·`agent` 줄의 보존, 새로 들이게 되는 로그인의 셈, 거절이 상태 폴더 경로를 말하지 않는 것이다. HTTP 다섯 경로는 [`test_access_http.py`](../../src/limn/security/tests/test_access_http.py)가 실제 처리기로 보고, 역할 행렬(`GET /api/access`가 소유자 아닌 전원에게 `403`)은 [`test_access_paths.py`](../../src/limn/security/tests/test_access_paths.py), 새 작업의 권한 발급과 다른 작업의 권한으로 멤버를 고치려는 시도의 거절은 `test_authority.py`가 본다. 두 문이 같은 조건에서 거절하는 것은 [`test_cli.py`](../../src/limn/administration/tests/test_cli.py)가 `limn member remove`·`limn member role`로 확인하고(새 소유자를 먼저 더하면 옛 소유자를 지울 수 있는 것도 함께), 새 `reason` 코드마다 영어 문장이 있는지는 `src/limn/web/tests/test_errors.py`가 본다.

테일넷 후보 목록은 [`test_tailnet.py`](../../src/limn/platform/tests/test_tailnet.py)가 **가짜 유닉스 소켓·루프백 서버**로 전송까지 돈다(실기기 테일넷 없이). 투영(부분 목록 표시, 로그인 없는 항목 버리기, 이름 정렬), 유닉스 소켓과 맥의 포트·토큰 파일 두 전송, `Host`가 `local-tailscaled.sock`이고 `Origin`·`Referer`를 보내지 않는 것, 소켓 없음·듣지 않음·시간 초과·중간에 멈춘 본문·한도를 넘는 본문·JSON 아님·깊이 초과·`BackendState` 비정상·`401`·`403`·그 밖의 상태가 모두 예외 없이 이유로 돌아오는 것, 답과 실패를 몇 초 기억하는 것과 실행 둘이 기억을 나누지 않는 것을 본다. 화면은 [`test_viewer_access.py`](../../src/limn/viewer/tests/test_viewer_access.py)다 — 소유자가 아니면 진입점과 컨트롤이 **문서에 없는 것**(숨김이 아니다), 본인·소유자·에이전트 행에 조작이 없는 것, 관리 모드가 아닐 때 서버가 거절할 컨트롤을 두지 않는 것, 테일넷 구획의 안내와 로그인 입력 칸, 전환 화면의 두 열·요약·누른 뒤의 결과, 거절과 서버 오류가 대화상자 안에 그려지는 것, Esc·배경 누름·Tab 트랩·초점, 그리고 기기군 네 종류의 레이아웃이다.

[`test_build_access.py`](../../src/limn/security/tests/test_build_access.py)는 owner·editor·viewer·agent의 재빌드·비교 빌드 HTTP 권한을 실제 Git 이력·파일·문서 잠금·작업 스레드로 확인한다. viewer의 동기·비동기 재빌드, 신원 없는 요청, 잘못되거나 폐기된 토큰과 허용 목록 밖 신원은 거절되며 원고·상태 파일과 빌드 상태가 그대로다. 허용된 비교는 실제 작업을 만들고 현재 원고·발행 빌드를 바꾸지 않는다. TeX 표식의 검사는 허용된 재빌드의 실제 PDF와 viewer 비교의 샌드박스 PDF를 확인한다. 도구가 없는 일반 검사의 작업 생성 확인은 PDF 완성 검증을 대신하지 않는다. 주체별 작업 한도나 HTTP 연결 상한을 새로 집행하는 검사는 아니며, 그 정책의 공백은 [code-style-roadmap.md](code-style-roadmap.md) §경계 집행과 검증의 한계에 남는다.

## 원고 트리의 그림 경로

Markdown 문서가 보이는 그림은 같은 출처의 읽기 경로 `GET /api/asset` 하나로 받는다([api.md](api.md) §화면·PDF·정적 파일, [ADR-0030](../adr/0030-markdown-tree-images-and-document-links.md)). 남이 쓴 글이 읽는 사람의 신원으로 무언가를 불러오게 하는 경계라, 시험을 세 층에 둔다.

| 층 | 파일 | 보는 것 |
| --- | --- | --- |
| 경로 | [`test_assets.py`](../../src/limn/documents/tests/test_assets.py) | 경로 규칙(고칠 것이 있는 경로는 거절), 형식 시그니처와 SVG 머리의 선형 검사, 래스터 머리의 가로·세로(PNG·GIF·JPEG·WebP), 응답과 헤더(정책·CORP·`nosniff`·내용 ETag와 304), 바뀌지 않은 그림의 304가 그 파일을 열지 않는 stat 하나인지(`AssetRevalidation`, 경로 시험 전부를 이 길로도 다시 돈다), 같은 크기에 mtime을 되돌린 다시 쓰기와 원자적 교체가 다시 읽히는지, 바뀐 지 2초 안의 파일은 기억하지 않는지, 기억하는 표의 한도와 가장 오래 묻지 않은 것부터 버리는지(`AssetTagsBound`), 뷰어가 덧붙이는 `&v=` 주소가 같은 그림인지, 트리를 벗어나는 모든 길(`..`, 한 번·두 번 인코딩, 백슬래시, 절대 경로, 밖으로 나가는 파일·폴더 링크, `.git`, 상태 폴더), 특수 파일과 위장 내용, 8 MiB와 8192×8192 화소의 경계, 역할, 어느 답도 트리·상태 폴더·트리 밖의 바이트와 mtime을 바꾸지 않음 |
| 순수 규칙 | [`test_md_tree_refs.py`](../../src/limn/viewer/tests/test_md_tree_refs.py) | 뷰어의 상대 경로 풀기, 그림 소스 분류, 링크 관문(등록 문서·그림·글자, 절대 주소는 그대로), 뷰어와 서버의 접미사 목록 일치, 뷰어가 짓는 주소를 서버가 그대로 받는지 |
| 브라우저 | [`test_viewer_markdown_assets.py`](../../src/limn/viewer/tests/test_viewer_markdown_assets.py) | Chromium과 Firefox. 트리 그림만 불러오고 나머지는 까닭을 말하며 다른 호스트 요청 0건, 직접 연 SVG가 강제된 정책 아래 무력함(정책을 뺀 대조에서는 스크립트가 돈다), 실제 루프백 리스너에서 다른 포트·호스트의 페이지가 그림을 끼워 넣지 못함(서버는 200으로 답했고 CORP를 뺀 대조에서는 그려진다), 읽던 줄이 2px 안(브라우저의 스크롤 고정을 끄고), 문서 끝 가까이에서 줄어드는 그림 뒤에도 읽던 줄이 그대로인지(`ShrinkNearTheEnd`), 스크롤의 프레임 전에 그림이 크기를 바꿀 때 Home·End·찾기·핀의 [보기]·[바뀐 곳]이 옮긴 자리가 남는지, 제목으로 가는 길에 그림이 불러와진 뒤의 Home도 남는지, 프레임 전 [보기] 뒤 폭이 바뀌어도 그 자리가 남는지, 프레임 전에 웹 글꼴이 바뀌어 문서가 짧아지고 위치가 새 끝으로 깎인 뒤 그림이 불러와지면 글꼴 전의 읽던 줄로 돌아오는지(읽던 줄 위와 아래의 재배치. 번들 글꼴의 답을 잡고 대체 글꼴을 monospace로 둔다)와 그 깎임 뒤의 Home은 남는지, HTML 블록 묶음을 펼치거나 접은 뒤의 Home이 남는지, 제목으로 가는 중 실패한 그림이 문서를 줄인 뒤의 End가 남는지(`HeadingJump`·`ShrinkNearTheEnd`·`FindBeforeTheFrame`·`JumpThenReflow`·`FontSwapAbove`·`FontSwapBelow`·`HtmlRunToggle`·`ErrorOnAJumpThenEnd`, 프레임 잡기 하네스가 페이지의 rAF를 잡고 그림 `load`·`error` 의 수로 푼다. 시계로 풀지 않는다. Chromium의 `window.find()` 는 안쪽 스크롤러를 옮기지 않아 찾은 범위를 `scrollIntoView` 로 보인다), 제목 이동의 부드러운 스크롤이 움직이는 중에 받은 화살표 키·휠·누르기가 그 스크롤을 입력이 찾은 자리에서 끝내는지와, 끝내는 쓰기가 맨 위와 끝에서도 위치를 옮겼다가 되돌리는지(`InputEndsAGlide`. 스크롤이 움직이는 것을 본 뒤 입력하고, 입력의 이벤트에서 먼저 패인의 자리와 이동 중인지를 읽어 확인한다. Firefox는 스크롤을 늦추는 설정 `layout.css.scroll-snap.spring-constant` 5로 띄워, 느린 러너에서도 입력이 움직이는 스크롤을 만난다), 연 뒤에 켜고 끈 움직임 줄이기에서 제목 이동이 그 호출 안에 바로 끝나는지와 끈 뒤 다시 미끄러지는지(`MotionSetLiveHeading`), 그림 줄 핀의 테두리, 문서 링크·`#제목`·뒤로 가기, 전환 전의 뒤로 가기, 휴대폰의 뒤로 가기 층 아래의 링크, 디스크에서 바뀐 그림이 가벼운 폴링에 새 주소로 보이고 읽던 줄이 2px 안에 있으며 다시 그려도 새 그림인지와 묻는 그림의 범위·수·간격(`ChangedOnDisk`), 실제 루프백 리스너에서 HTTP 캐시가 있을 때 바뀌지 않은 그림을 한 번만 묻고 옮기지 않는지, 캐시를 지운 뒤나 끈 채로 바뀐 그림이 첫 묻기에 보이는지(`ChangedOnDiskCached`, 캐시를 지우고 끄는 것은 Chromium의 CDP. 라우팅한 페이지는 Playwright가 캐시를 끈다). 세 변경이 겹치는 곳(Chromium): 변경 보기 아래에서 불러온 그림 뒤의 읽던 줄, 그림 줄과 그 아래 줄 배지의 자리와 순서, 제목으로 가는 중의 폭 변화, 설명의 숨은 문자 이름, 링크를 따라간 뒤의 초점, 링크로 연 텍스트 문서의 글자 |

각 묶음은 지키는 줄을 되돌리면 실패한다. 화소 검사를 빼면 경계 시험이, `sandbox` 를 빼면 직접 연 SVG 시험이, CORP를 빼면 두 엔진의 끼워 넣기 시험이(`same-site` 로 바꾸면 Firefox의 같은 호스트 시험이), 읽던 자리 되돌리기를 빼면 읽던 자리 시험이, 상자를 바꾸기 직전의 확인(`refreshMovedSpot`)을 빼면 프레임 전 Home·End·찾기 시험이, 그림 상자의 비율 묶기(`sizeImage`)를 빼면 End 시험이, 점프한 자리에서 읽기(`showLines`)를 빼면 폭 변화 시험이, 줄 끝을 지난 px(`past`)를 빼면 End·찾기 시험이 실패한다. [보기]·[바뀐 곳] 시험은 앞의 확인과 점프한 자리 읽기를 함께 빼야 실패하고, 끝 근처 축소 시험과 [보기]·[바뀐 곳] 시험은 비율 묶기와 그 확인의 깎임 판정을 함께 빼야 실패한다. 깎임 판정(앞서 읽은 위치가 지금의 끝을 넘고 패인이 그 끝에 있음)을 빼면 글꼴 시험 둘이, 판정에서 앞의 조건을 빼면 End 시험이, 뒤의 조건을 빼면 깎임 뒤 Home 시험이 실패한다. 깎임 대신 `#md` 의 높이로 재배치를 가리면 HTML 블록 묶음 시험, 깎임 뒤 Home 시험, 제목으로 가는 길의 Home 시험이 실패한다. 제목으로 가는 중의 그림 뒤 읽기(`afterImageChange`)를 빼면 가는 중 실패한 그림 뒤 End 시험이 실패한다. 끝의 1px 허용치는 지키는 시험이 없다. 제목 이동을 끝내는 쓰기(`stopHeadingJump`)를 패인이 선 위치를 그대로 쓰는 옛 방식으로 되돌리면 Firefox의 화살표 키·휠·누르기 시험과 두 엔진의 쓰기 시험이 실패한다. Chromium의 세 입력 시험은 그 쓰기로도 스크롤이 끝나 통과한다. 되돌리는 두 번째 쓰기를 빼면 두 엔진의 누르기 시험과 쓰기 시험이, 1px을 늘 위로 옮기거나 늘 아래로 옮기면 두 엔진의 쓰기 시험만 실패한다. 합성기가 맡은 스크롤을 맨 위나 끝에서 만나는 순간은 신호로 만들 수 없어서, 쓰기 시험이 그 두 자리의 쓰기를 직접 읽는다. 가는 중 실패한 그림 뒤 End 시험은 End 전에 스크롤이 멈추기를 기다리지 않는다. 요청만 된 스크롤, 움직이는 스크롤, 멈춘 스크롤 어느 것을 만나도 End가 끝에 닿아야 한다. 링크의 방문 기록 항목을 빼면 문서 링크 시험이, 뒤로 가기 층의 조건을 빼면 층 아래 링크 시험이 실패한다. 304의 stat 길(`tags.known`)을 빼면 파일을 열지 않는 시험이, 정체에서 ctime을 빼면 같은 크기 다시 쓰기 시험이, 2초 조건을 빼면 그 시험이, 표의 한도나 가장 오래 묻지 않은 것의 순서를 빼면 한도 시험이, 가벼운 폴링의 그림 묻기·새 주소로 바꾸기·다시 그릴 때의 새 주소·거리·개수·간격 조건을 하나씩 빼면 `ChangedOnDisk` 의 해당 시험이 실패한다. 불러올 때 태그를 읽는 `noteShownTag` 를 빼면 한 번만 묻는 시험이, 모르는 태그를 서버의 태그로 메우면 캐시를 끈 시험이, 첫 묻기에서 캐시를 `force-cache` 로 읽던 옛 길로 되돌리면 캐시를 지운 시험이 실패한다. 이 묻기와 stat `304` 의 결정은 [ADR-0034](../adr/0034-tree-image-revalidation.md)다. WebKit에서는 돌지 않는다. 스크롤 고정이 없는 WebKit의 읽던 자리는 시험이 브라우저 고정을 끄고 대신 잰다.

## 수식 그리기

Markdown 문서의 TeX 수식은 번들한 KaTeX가 페이지에서 그린다([viewer.md](viewer.md) §수식, [ADR-0036](../adr/0036-markdown-drawn-math.md)). 번들을 더하는 것은 멈춤 신호였고([architecture.md](architecture.md) §멈춤 신호), 그려도 핀의 줄과 `quote` 가 원문 TeX여야 하므로 세 층으로 본다.

| 층 | 파일 | 보는 것 |
| --- | --- | --- |
| 번들 | [`test_vendor_katex.py`](../../src/limn/viewer/tests/test_vendor_katex.py) | `SHA256SUMS` 가 서빙되는 파일 전부를 적고 해시가 맞는지, 그 밖에는 `LICENSE`·`README.md`·`SHA256SUMS` 만 있는지(`woff`·`ttf`·`katex-swap`·`contrib` 없음), 스타일시트에서 상류 `katex.min.css` 를 **역산해** sha256이 README가 적은 값인지(그래서 `@font-face` 의 `src` 20개 말고는 모두 상류 바이트다), `src` 가 모두 판이 붙은 잎 이름 하나의 `woff2` 이고 그 이름이 여기 있는 글꼴과 정확히 같은지, `.katex` 밖을 꾸미는 규칙이 `\tag` 번호의 `body` 하나뿐인지, 모듈에 `innerHTML`·`eval`·`new Function` 이 없고 치수를 CSSOM으로 주는지, 정책이 막는 `style` 속성이 알려진 셋(`\boldsymbol`·`\fcolorbox` 의 MathML, `throwOnError:false` 의 오류 색)뿐인지, `GET /vendor/katex/<이름>` 이 세 접미사를 각 매체 종류와 `immutable` 로 주고 하위 경로·`..`·점 이름·`%`·그 밖의 파일을 404로 거절하며 Host·Origin을 검사하는지, 페이지가 그 판의 모듈과 스타일시트만 부르는지, README·`THIRD_PARTY_NOTICES.md` 가 그 판을 적는지 |
| 순수 규칙 | [`test_md_surface.py`](../../src/limn/viewer/tests/test_md_surface.py) `DrawnMathRules` | 무엇을 그릴 수 있는지만 node에서 본다. worker가 조각마다 적은 `info`(`whole`·`head`·`tail`)가 맞는지, 줄 끝에 끊긴 수식의 조각이 `inlineTexRun` 으로 원문의 줄 끝까지 되이어져 한 수식으로 읽히는지(두 구분 기호를 다 가진 조각까지 — `\(a` / `\(b\)` 는 한 수식이다), `tail` 조각 하나만 물으면 아무것도 내놓지 않는지(같은 수식을 두 번 그리지 않는다), 따로 선 수식이 구분 기호를 뺀 줄을 내놓는지(한 줄·여러 줄·`\[`·인용 안), 수식이 아닌 줄은 내놓지 않는지, 수식이 있는 문서만 렌더러를 부르는지(통화·코드 스팬의 `$` 는 아니다) |
| 브라우저 | [`test_viewer_markdown_math.py`](../../src/limn/viewer/tests/test_viewer_markdown_math.py) | Chromium(그리기와 `quote` 는 Firefox도, 그리기는 WebKit도). 수식이 모두 그려지고 상자마다 `data-tex` 가 원문이며 서던 줄에 서는지(표 칸은 행이 대신한다), 따로 선 수식이 줄 span 없는 블록(`div`, `data-kind="math"`)인지, 줄 끝을 넘는 수식이 한 상자로 그려져 시작한 줄의 span 안에 서면서 제 두 줄을 `data-lo`·`data-hi`·`data-kind="lines"` 로 지는지, 그리지 못하는 둘(KaTeX가 거부한 TeX, 숨은 문자가 든 수식)이 글자로 남고 숨은 문자는 상자를 가지는지, 그린 문서가 글자 문서와 같은 원문 줄을 주장하는지, 줄 안의 수식이 문장과 같은 글자 크기에 바탕색이 없고 블록이 다른 블록과 같은 여백·`overflow-x:auto`·MathML `user-select:none` 인지, 줄 끌기와 수식 안에서 시작한 끌기의 `quote` 가 원문 TeX인지, 줄 끝을 넘는 수식을 고르면 `quote` 가 그 수식 전체이고 핀이 두 줄에 걸쳐 저장되는지, 320 px 화면에서 제 문단보다 넓은 줄 안의 수식(한 줄로 쓴 것과 접어 쓴 것)이 문단 안에 묶여 제 상자 안에서 구르고 화면 밖으로 뻗지 않는지·들어가는 수식은 기준선을 지키는지, 데스크톱 폭에서는 셋 다 구르지 않는지, 그린 블록을 누르면 사다리가 `수식` → `절` 이고 저장이 `md:math`·`block`·블록의 줄이며 `pins.md` 가 그 값을 적는지, 보낸 정책이 넓어지지 않았는지, 식 3,000개가 요소 한도를 넘어 원문 줄 보기로 가는지, 수식 없는 문서가 모듈·스타일시트를 한 번도 묻지 않는지, 그리지 않는 그리기 문맥(`newRenderContext`)이 아무것도 그리지 않는지 |

되돌리면 실패한다. `data-tex` 를 빼면 그리기·`quote` 시험이, `rangeText` 의 되돌려 넣기를 빼면 `quote` 시험이, `widenToFormulas` 를 빼면 수식 안에서 시작한 끌기가, `ANY_HIDDEN` 검사를 빼면 숨은 문자 시험이, `info` 검사를 빼면 순수 규칙의 조각 시험이, 그린 요소를 세지 않으면 한도 시험이, `hasMath` 검사를 빼면 조용함 시험이, `newRenderContext` 에 수 대신 셈을 주면 비교 시험이, 치수를 `setAttribute('style', …)` 로 쓰면 정책 시험이 실패한다. 번들 없는 설치는 [`test_viewer_markdown.py`](../../src/limn/viewer/tests/test_viewer_markdown.py) `Math` 가 모듈 요청을 거절해 본다 — 그 경우의 화면은 [ADR-0032](../adr/0032-markdown-front-matter.md) D7 그대로다.

## 두 판 읽기와 그린 비교

Markdown 문서의 변경 보기는 문서 파일의 두 쪽을 읽기 경로 `GET /api/revision-source` 로 받아 뷰어가 두 판을 그려 비교한다([api.md](api.md) §변경 보기와 비교 PDF, [viewer.md](viewer.md) §변경 보기, [ADR-0031](../adr/0031-markdown-rendered-compare.md)). 이력 창 안의 커밋에서 문서 파일 하나만 읽는 경계라, 시험을 세 층에 둔다.

| 층 | 파일 | 보는 것 |
| --- | --- | --- |
| 경로 | [`test_revision_source.py`](../../src/limn/revisions/tests/test_revision_source.py) | 두 쪽과 줄 번호(외톨이 CR), git 줄이 시작하는 화면 줄(`git_line_starts`: 외톨이 CR·LF만·줄 안의 폼 피드와 U+2028, 마지막 git 줄 안의 화면 줄과 끝 쌍 — 마지막 줄바꿈이 있을 때와 없을 때), 첫 커밋과 지운 커밋, 범위·병합 기준·빈 범위, 이력 창 밖·다른 문서의 커밋·틀린 커밋·뒤집힌 범위, LaTeX 문서, 정확히 1 MiB인 쪽과 1 MiB+1·UTF-8 아님·심링크, 그 커밋에서 그 이름이 폴더인 쪽(아래 파일은 읽지 않는다), pathspec 마법으로 읽힐 이름(`:plan.md`·`:(glob)*.md`), 상태 폴더와 원고 폴더에 쓰기 없음, 등록한 경로(시작한 뒤 폴더가 점 폴더·다른 폴더로 가는 링크로 바뀜, 커밋된 링크, 파일이 링크로 바뀜, 이름 바꾸기로 생긴 파일) |
| 순수 규칙 | [`test_md_compare.py`](../../src/limn/viewer/tests/test_md_compare.py) | node에서 공통 부분열, 고침 짝짓기와 문턱, 다른 종류, 바뀐 그림, 옮김, 형식 고르기, 같은 낱말의 구조 변경과 그 말(표 칸 정렬 포함), 상자의 갈라짐과 합쳐짐과 그 말(사이에 더한 블록이 가른 것, 글머리표만 바꾼 목록, 합치거나 가른 표는 아님), 코드 블록의 열쇠(본문·언어·들여쓰기·빈 펜스), git 줄 → 화면 줄(끝 쌍 포함), 일의 한도(블록 8,000개씩과 2,000개씩이 3초 안에 더함·뺌으로) |
| 브라우저 | [`test_viewer_md_compare.py`](../../src/limn/viewer/tests/test_viewer_md_compare.py) | Chromium(범위 표시와 숨은 문자·머리 정보·수식은 Firefox도). 표시(옮김과 자리표시, 고친 낱말, 목록·표 행, 바뀐 그림 둘이 `/api/asset` 에서만, 범위의 칠하기와 상태 줄, 바뀐 곳 이동, 비교 안 링크), 핀의 기본이 소스 diff이고 [그린 비교]가 옆 탭인지, 그 탭의 테두리와 커밋 전체라는 말, 문서가 바뀐 메시지의 [변경 보기]가 여는 탭(문서와 그린 비교에서는 그린 비교, 소스 diff에서는 소스 diff), 폼 피드·U+2028 뒤와 마지막 git 줄 안의 핀, 같은 낱말의 구조 변경과 표 칸 정렬, 목록 항목 안 인용·표의 그림·링크·대체 글이 그 블록의 것인지, 인용·목록의 갈라짐과 합쳐짐(영어 화면도), 합치거나 가른 표가 머리 행만 표시하는지, 코드 블록, 다시 감싼 문단(강조·링크·수식·대체 글 안에서도), 지운 항목의 하위 목록·느슨한 목록의 항목·통째로 지운 표가 옛 상자에 서는지, 지운 목록 항목의 그림이 크기를 얻거나 대체 글로 바뀌는지, 숨은 문자·머리 정보·수식이 블록인지, 1 MiB를 넘는 쪽이 소스 diff로 보내는지, 탭의 이름·역할·초점과 낭독되는 말, 그림 안내가 접근성 트리에 보이는 줄로 있는지, 제 그리기 문맥으로 짓고 차례를 넘기는지, 344×882에서 옆 넘김 없음 |

새 시험마다 지키는 줄을 되돌리면 실패한다. 핀을 그린 비교로 열면 핀 기본 시험이, 커밋 전체라는 말을 빼면 테두리 시험이, 범위의 커밋·파일 수를 상태 줄에서 빼면 범위 시험이, 숨은 문자 상자를 열쇠와 낱말에서 빼거나 머리 정보를 블록에서 빼거나 코드를 태그만으로 이름 붙이면 숨은 문자·머리 정보·수식 시험이, 쪽의 `reason` 을 무시하면 한도 시험이, 형식을 바꿀 때 초점을 버리면 초점 시험이, `MARKDOWN_VIEW` 를 쪽의 문맥으로 쓰거나 차례를 넘기지 않으면 짓기 시험이, 줄 span을 구조로 세면 다시 감싼 문단 시험이, 강조·링크의 사본과 수식 조각을 한 덩이로 세지 않거나 링크 사본의 대상을 다시 세면 강조 안 다시 감싼 줄 시험이, 대체 글의 공백을 접지 않으면 대체 글 시험이, 칸 정렬을 열쇠에서 빼면 정렬 시험이, 목록 항목의 그림·링크·대체 글을 다음 목록 항목까지 세거나 바뀐 링크 표시를 하위 블록까지 하면 하위 블록 시험이, `markRegroups` 를 빼면 상자 시험과 순수 시험이, 사이에 더한 블록을 보지 않으면 순수 시험이, 표의 상자까지 다시 묶으면(`REGROUP_BOX_TAGS` 가 모든 태그) 표 시험과 순수 시험이, 메시지의 범위를 소스 diff로 열면 문서·그린 비교의 메시지 시험이, Markdown 범위를 탭과 상관없이 그린 비교로 열면 소스 diff의 메시지 시험이, 뺀 블록의 상자를 태그로만 가르면 하위 목록 시험이, 목록 항목을 통째로 복사하면(`cloneNode(true)`는 그림의 처리기를 잃는다) 그림 시험이, 한도에 닿은 쪽을 거절하거나 ls-tree가 이름 붙인 무엇이든 파일로 읽거나 ls-tree에 맨 경로를 주면 두 경로 시험이 실패한다. 문서 화면의 기존 시험(`test_viewer_markdown*.py`)은 렌더러가 문맥을 받게 바뀐 뒤에도 그대로 통과한다.

## 나란히 보기

옆 칸의 화면은 기존 문서 정보, 쪽 이미지와 원문 읽기 경로를 쓴다. PDF 본문 검색은 비어 있지 않은 검색어가 생길 때 기존 `/pdf`에서 같은 화면 빌드를 읽는다. 시험은 뷰어의 순수 규칙과 브라우저 동작을 확인한다. [viewer.md](viewer.md) §나란히 보기, [ADR-0066](../adr/0066-side-by-side-read-only-pane.md) D1·D4, [ADR-0077](../adr/0077-split-pdf-search.md) D1·D2.

| 층 | 파일 | 보는 것 |
| --- | --- | --- |
| 순수 규칙 | [`test_viewer_split_rules.py`](../../src/limn/viewer/tests/test_viewer_split_rules.py) | node에서 놓는 모양(문서 영역 720px부터 좌우), 처음 여는 문서(기억한 문서, 없으면 주 칸 다음 문서, 마지막이면 첫 문서), 칸 위쪽에 걸친 쪽과 비율, 몫의 범위(25–75%, 숫자가 아니면 반반), 두 문서를 적는 주소 |
| 브라우저 | [`test_viewer_split.py`](../../src/limn/viewer/tests/test_viewer_split.py) | Chromium(열고 닫기와 PDF 쪽은 Firefox도). 다음 문서가 옆에 열리고 주 칸이 읽던 쪽을 지키는지, 이 기기에서 마지막으로 본 문서로 열리는지, 영어 화면의 이름, 문서가 하나면 여는 곳이 없는지, 쪽 표시·확대·따로 스크롤, 새 빌드를 같은 쪽에서 다시 그리는지, 좁은 칸에서 확대 단추가 먼저 빠지는지, 휴대폰·폴드 겉화면의 머리가 문서 이름을 다 보이는지, Markdown이 `id` 없이 그려지는지, 텍스트가 원문 줄인지, 바뀐 원문을 다시 그리는지, 옆 칸의 자리가 주 칸의 자리와 따로 남는지, 문서마다 제 자리로 돌아오는지, 자리 바꾸기(다른 두 문서와 같은 문서), 주소로 두 칸이 열리고 없는 옆 칸 문서가 빠지고 주 칸 전환이 옆 칸을 지키는지, 손잡이 키와 기기 기억, 휴대폰·태블릿·폴드에서 놓는 모양과 핀 패널이 좁힌 영역, 문서 링크가 접히기 전에 탐색 줄 단추가 먼저 물러나는지 |
| 옆 칸 검색 | [`test_viewer_search.py`](../../src/limn/viewer/tests/test_viewer_search.py)의 `SidePdfSearch` | 실제 PDF를 쓰는 브라우저 시험. 처음 검색어가 생길 때의 PDF 요청, 같은 PDF를 여는 두 칸의 독립 검색과 읽는 자리, 이전·다음과 Esc, 문서 전환 뒤 도착한 PDF 응답, 좁은 화면에서 긴 한글 질의, 분할을 닫고 다시 열었을 때의 입력 상태. 구분선의 조절 한계와 핀 패널을 펼친 짧은 화면에서 검색 줄과 첫 결과·마지막 결과가 보이는지, 태블릿의 접힌 하단 시트 위로 결과를 스크롤할 수 있는지 본다. 짧은 휴대폰 화면에서는 주 칸 검색을 연 채 옆 칸 돋보기의 중심을 터치해 옆 칸 검색에 초점이 가고 주 칸의 검색어와 결과가 유지되는지 본다. 핀 시트가 열려 있던 휴대폰에서도 빈 주 칸 검색에서 옆 칸 돋보기를 누르면 옆 칸 검색에 초점이 가고 시트는 접힌 채 두 칸의 문서가 유지되는지 본다. 문서를 덮는 핀 시트를 연 채 옆 칸 검색을 바로 열면 시트가 접히고 검색 칸과 현재 결과가 보이는지 본다. [다음 결과]와 [나란히 보기 닫기]도 중심을 터치해 해당 동작을 확인한다. |

실제 원고로는 한 폴더에 둔 한·영 LaTeX 문서 둘과, 그림 문서와 본문 문서를 실서버에서 나란히 열어 확인한다. 실제 iOS 기기의 터치 끌기는 보장하지 않는다(§5).

## 공유하는 핀 값의 감사

읽기 전용 발급이 내준 핀은 그 실행의 모든 읽기가 함께 보는 값이다. 읽기 경로가 그 안쪽 값을 고치면 다음 요청이 틀린 값을 받는다([architecture.md](architecture.md) §HTTP 읽기 능력과 유지 실행). 타입이 막지 못하는 규칙이어서 공용 하네스가 본다([ADR-0050](../adr/0050-kept-pin-lines.md) D4). 시험이 만드는 실행은 모두 감사하는 기억(`helpers.AuditedLines`, `ApplicationFixture`가 끼운다)을 쓴다. 이 기억은 더는 내주지 않게 된 값을 모두 붙잡아 두고, `Base`와 `BrowserBase`의 정리 단계는 그 값들과 아직 남은 값 전부를 그 줄의 새 파싱과 견준다(`helpers.kept_lines_changed`). 어긋난 것이 하나라도 있으면 그 시험이 실패한다. 밀려난 값까지 보는 까닭은, 읽기가 값을 고치고 다음 요청이 그 값을 받은 뒤 쓰기가 그 줄을 바꾸면 정리 단계에는 고쳐진 값이 이미 기억에 없기 때문이다. 값은 기억이 세대를 바꾸는 한 지점(`KeptLines._swap`, 잠금 아래)에서 붙잡으므로, 읽기 둘이 엇갈려 한쪽이 올린 값을 다른 쪽이 밀어내도 놓치지 않는다. 그래서 핀을 읽는 모든 시험이, GET이든 POST 안의 읽기든, 자기가 지난 경로의 감사다. 대조는 `==`가 아니라 타입과 저장 레코드의 JSON으로 한다. NaN이 든 레코드는 `==`로 자기 자신과 다르기 때문이다. [`tests/test_kept_lines_audit.py`](../../tests/test_kept_lines_audit.py)는 안쪽 값을 고친 시험이 정리 단계에서 실패하는지, 고친 줄이 그 뒤 파일에서 바뀌었거나, 엇갈린 다른 읽기가 그 값을 밀어냈거나, 실행이 교체되거나 되돌려졌어도 알리는지 확인한다.

저장 레코드를 손으로 고치는 시험 도우미는 쓰기 발급(`pin_store()`)으로 읽는다. 읽기 전용 발급으로 읽은 레코드의 안쪽 값을 고치면 이 감사에 걸린다. 시험 도중 실행 자원을 새로 만들거나(`fresh_runtime`) 따로 둔 실행을 되돌리면, 자리를 내주는 실행의 감사 결과를 들어오는 실행이 넘겨받는다. 일부러 기억에 틀린 값을 심은 시험만 단언을 마친 뒤 기억을 비운다(`forget_kept_lines`). `ApplicationFixture`를 거치지 않고 실행을 만드는 시험(실제 소켓의 입장 시험 등)은 이 감사 밖이다.

기억이 답을 바꾸지 않는다는 것은 `test_kept_lines.py`의 성질 시험이 본다. 임의의 파일 내용 열을 차례로 읽을 때 기억을 받은 읽기의 값과 손상 줄 번호가 기억 없는 읽기와 매번 같다. 같은 크기로 제자리에서 고치고 시각을 되돌린 파일, 사라졌다 다시 생긴 파일, 한도를 넘는 파일, 읽는 동안 교체되는 파일도 같은 파일이 다룬다. 쓰기가 기억과 무관하다는 것은 기억에 틀린 값을 심어 두고 트랜잭션과 `pins.md`를 쓰는 두 곳을 돌려, 디스크의 바이트가 파일에서 온 값인지로 본다.

## GET 무쓰기 계약 검사

`tests/contracts/test_get_write_guard.py`는 `security/access.py`의 READ_PATHS와 자원 경로군을 전수 검사한다. owner/editor·viewer·토큰 agent·입장 거절, Fetch Metadata 다섯 상태, GET/HEAD, 오류·304·없는 핀, 이동/옛 anchor·손상 레코드·만료/그림자 휴지통·비교 루트 유무에서 상태와 원고의 bytes·inode·mtime과 디렉터리를 대조한다. 유효한 Git 커밋으로 루트 없는 비교 조회에도 도달한다. 실제 변경 뒤 사람 기록, 유지 수렴·겹침·변경 없음·실패 원복, 긴 번호와 반복 진단 상한도 검사한다. core pytest가 이 검사를 포함한다. HEAD는 현재 501이고 실제 Serve 및 WebKit 실행 환경의 증거는 별도다.

## 홈

홈의 시험은 `src/limn/home/tests/`에 있다. 가짜 GitHub 서버와 지역 저장소, 가짜 논문 서버로 돈다. Docker와 네트워크가 없어도 된다.

| 무엇을 보장하나 | 시험 |
| --- | --- |
| 지어낸 신원, 중복 헤더, `/_home/`, 밖으로 나가는 경로가 논문 서버에 닿지 않는다 | `test_front_door.py`·`test_peer.py` |
| 역할마다 모든 변경 경로의 답이 단독 서버와 같다. 홈을 강제로 끝내도 다시 켜진다 | `test_home_process.py`(실제 프로세스) |
| 논문을 더하고, 실패하고, 빼고, 되살린다. 토큰이 인자·설정·로그·응답에 없다 | `test_adding.py` |
| 백업이 맞고, 되살려도 번호가 뒤로 가지 않고 내보낸 사람이 돌아오지 않는다 | `test_backup.py` |
| 가져온 인스턴스의 핀이 같고 원본이 바뀌지 않는다. 옛 주소와 토큰은 그 논문에서만 통한다 | `test_commands.py`·`test_old_doors.py` |
| 연결 코드의 만료·한 번·횟수, 사람을 내린 뒤의 거절 | `test_agents.py` |
| 화면 세 개의 동작 | `test_home_page.py`(브라우저) |

논문이 `/p/<id>/` 밖으로 요청을 보내지 않는지는 `viewer/tests/test_viewer_base_path.py`가, 셸 명령은 `administration/tests/test_instances_homes.sh`가 본다. 봉인한 빌드는 §컨테이너의 TeX 확인이다.

실제 GitHub과 실제 `tailscale serve`는 자동 시험에 없다. 릴리스 전에 손으로 한 번 확인한다.
