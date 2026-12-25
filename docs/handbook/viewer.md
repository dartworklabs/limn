# 뷰어 — 화면 규칙과 근거

공저자에게는 [기기별 조작법](#조작-한눈에)을 안내한다. 처음 핀을 찍는다면 [첫 핀 남기기](../README.ko.md#첫-핀-남기기)부터 따라 해 본다.

> **한눈에**
>
> - **핀 찍기** — [데스크톱](#데스크톱) · [휴대폰·태블릿](#휴대폰태블릿) · [오프라인에서 핀 남기기](#끊긴-채-보기와-핀-쌓기)
> - **핀 찾기** — [낱말과 번호로 찾기](#핀-찾기) · [상태별 목록](#목록-구획) · [정렬 순서](#목록-순서) · [보관함](#보관함) · [휴지통](#휴지통)
> - **원고 읽기** — [문서 전환](#여러-문서-전환) · [본문 검색](#본문-검색) · [PDF 확대](#렌더링과-확대) · [Markdown 화면](#markdown-화면) · [텍스트 화면](#텍스트-화면)
> - **함께 검토하기** — [답글과 검토](#스레드와-검토) · [변경 보기](#변경-보기) · [새 소식](#새-소식) · [판정 핀](#판정-핀) · [판정 패널](#판정-패널)
> - **화면 규칙 확인하기** — [레이아웃](#레이아웃) · [패널과 목록](#패널과-목록) · [상태와 표시](#상태와-표시) · [협업 UI](#협업-ui) · [디자인 토큰과 컴포넌트](#디자인-토큰과-컴포넌트) · [알려진 제약](#알려진-제약)

이 문서는 브라우저 뷰어의 화면·입력·렌더링 규칙과 근거를 설명한다. 화면이나 입력 동작을 바꾸기 전에 [빌드와 검사](#뷰어-규칙을-바꿀-때), [타입 검사](#타입-검사), [모듈 경계](#모듈-경계)를 확인하고 코드와 함께 이 문서를 고친다. 서버 API와 핀 형식은 [api.md](api.md), 핀의 위치 계산과 저장 규칙은 [domain.md](domain.md)가 맡는다.

## Typst 검토

Typst 원고에서는 PDF 재빌드와 원문 줄 조정, 메모·질문·제안 수정을 쓴다. 변경 비교 탭은 숨긴다. 다른 파일에 걸친 선택이나 원문이 사라진 선택은 영역으로 남길 수 있다. 현재 줄을 다시 찾은 핀의 표시 위치는 새 PDF의 상자를 따른다. 매크로로 반복한 글은 같은 정의 줄을 가리킬 수 있다.

## HWP·Word 검토

HWP와 Word 문서의 화면은 Typst와 같고, 위치를 적는 말만 "줄" 대신 "문단"이다. 범위 요약은 "3문단 · 드래그한 문단", 원문 상자의 번호는 문단 번호다. 변경사항은 문단으로 비교한다(§변경 보기의 '문단 비교'). 어떤 말을 쓸지는 문서 종류로 정한다. 빌드 표시는 "HWP 그리는 중"이나 "Word 그리는 중"이다.

## 뷰어 규칙을 바꿀 때

뷰어는 페이지 한 장(`index.html`과 스타일시트)과 스크립트 한 파일이다. 스타일시트는 [`assemble.py`](../../src/limn/viewer/assemble.py)의 `STYLESHEETS`에 적힌 순서대로 서버가 이어 주석을 뺀 뒤 인라인 `<style>` 하나로 넣는다. 스크립트는 `js/`의 ES 모듈이고 TypeScript(`js/<기능>/*.ts`)로 쓴다. 빌드가 모듈마다 타입을 걷어 내고(`tools/strip_types.mjs`), 번들러(Rollup)가 `js/main.ts`부터 정적 import를 따라 지은 한 파일 `dist/viewer.js`를 저장소에 둔다([ADR-0042](../adr/0042-viewer-es-modules.md), [ADR-0043](../adr/0043-viewer-typescript.md)). 페이지는 그 파일을 같은 출처에서 고전 스크립트로 불러온다(`<script src="/viewer.js?v=<내용 키>">`). CDN과 UI 프레임워크는 쓰지 않는다. `start()`가 페이지와 지은 스크립트를 읽어 인스턴스 라벨·색·영어 메시지·아이콘 표를 채우므로 import만으로 뷰어 자원이 생기지 않는다. 서버는 누락된 스타일시트와 잘못된 조립 자리표시자를 거절한다. [`test_viewer_files.py`](../../src/limn/viewer/tests/test_viewer_files.py)가 목록과 실제 스타일시트가 일치하는지 검사한다.

> **주의**
>
> 모듈을 고치면 `npm run build`로 다시 지어 `dist/viewer.js`를 같은 커밋에 넣는다. 설치·배포는 지은 파일만 읽으므로 Node가 필요 없고, CI는 다시 지어 바이트가 다르면 실패한다(`npm run build:check`). 동시에 고친 PR 둘이 이 파일에서 충돌하면 원본을 합친 뒤 다시 지어 푼다.
>
> 페이지(`index.html`)의 id나 태그를 고치면 `uv run python tools/page_elements.py`로 `types/page.d.ts`를 다시 지어 같은 커밋에 넣는다(§타입 검사). CI와 pytest는 다시 지은 글이 커밋한 파일과 다르면 실패한다(`--check`).

**모듈과 실행 순서.** 모듈은 다른 모듈의 이름을 명시한 `import`로만 쓰고, 다른 모듈이 쓰는 이름만 파일 끝의 `export { … }` 목록에 둔다. 다른 모듈의 `let`은 다시 대입할 수 없다. 상태는 선언한 모듈이 소유하고, 다른 모듈은 그 모듈이 내보낸 함수(설정 함수 `setPins` 등 포함)로만 바꾼다. 각 모듈의 최상위 코드는 그 모듈이 import한 의존성이 초기화된 뒤 한 번 실행된다. 리스너나 타이머를 설치하는 일만 맡은 모듈은 `main.ts`에서 이름 없이 import한다. 같은 이벤트를 여러 기능이 처리하고 그 순서가 동작에 영향을 주면 `main.ts`에서 명시적으로 등록한다. 예를 들어 판정 줄이 스크롤 이동을 끝낸 뒤 패널이 읽는 쪽을 갱신하고, 변경 보기를 닫은 뒤에 원고의 읽기 위치를 저장한다. 지은 파일은 `'use strict'`로 시작하는 고전 스크립트이고 최상위 이름은 한 스크립트 범위에 있다. 브라우저 시험이 그 이름(`PINS`, `switchDoc()`)으로 상태를 읽고 바꾼다. 새 모듈은 그 기능을 쓰는 곳에서 import한다. 빌드는 `js/` 아래 파일 중 번들에 닿지 않은 경로를 보고하고 실패한다. 타입 전용 선언은 `types/`에 둔다(§모듈 경계).

모듈은 마지막 줄바꿈으로 끝나고 제 내용을 가리키는 구역 배너 주석으로 시작한다(예: `platform/i18n.ts`는 'UI language', `pins/view-card-parts.ts`는 'Pin card parts'). `import` 줄은 배너 아래에 둔다. 지은 파일은 모듈의 글에서 타입과 `import`·`export` 문, 주석만 걷어 내고 그대로 잇는다(트리 셰이킹·압축·이름 바꾸기 없음). 주석은 이은 뒤에 빠진다(`tools/strip_comments.mjs`, [ADR-0098](../adr/0098-comments-stay-in-the-sources.md)). 같은 파서가 토큰 사이에서만 찾으므로 문자열·템플릿·정규식 안의 `//`는 남고, 이름·줄·들여쓰기도 그대로라 함수는 원본의 글로 읽힌다. 주석만 있던 줄은 줄째 빠진다. `/*!`나 `@license`·`@preserve`·`@copyright`가 든 고지는 남는다. 스타일시트에는 지은 파일이 없어 서버가 시작할 때 같은 규칙으로 뺀다(`assemble.py`의 `without_css_comments`). 페이지의 `<style>` 해시는 뺀 뒤의 글로 센다. 원본의 주석은 개발자가 읽는 자리에 그대로 있다. 타입을 걷는 단계는 TypeScript의 파서(`package-lock.json`이 typescript-eslint에 고정한 판)로 타입인 조각만 지우고 코드·주석·배치는 그대로 둔다. 문법을 낮추거나 다시 찍지 않으므로 브라우저가 받는 코드는 원본의 코드 그대로다. 줄을 혼자 차지하던 타입 선언과 `import type`은 그 줄째 빠지고, 여러 줄로 나뉜 타입 주석은 그 줄바꿈을 남긴다. 그래서 모듈의 코드는 타입과 주석만 빠진 채 지은 파일에 그대로 있고, 시험은 함수와 문자열을 그 글에서 찾는다. 모듈의 글을 직접 읽는 시험도 같은 단계로 타입을 걷은 글을 읽는다(`tests/support/helpers_js.py`의 `module_texts`, node와 `npm ci --ignore-scripts`가 필요하다. 지은 파일에 있는 글 그대로는 `built_codes`가 준다). 지우는 것이 TypeScript의 출력과 같은 프로그램을 남기는지는 `tools/tests/strip_types.test.mjs`가 모듈마다 `transpileModule`과 대조한다. Rollup은 블록 앞의 `else` 뒤에 늘 공백을 넣으므로 원본도 `else {`로 쓴다. 원본의 서식은 Prettier가 정한다(`.prettierrc.json`: 폭 120, 작은따옴표, 세미콜론, 후행 쉼표). 대상은 `js/`의 모듈, `sw.js`, `md-parse.mjs`, 저장소의 `.mjs` 도구이고(`sw.js`와 `md-parse.mjs`는 번들 밖에서 제 경로로 내보내는 파일이라 JavaScript로 둔다), 지은 `dist/`·`vendor/`·CSS·HTML·JSON은 대상이 아니다. 템플릿 리터럴 안의 글은 그대로 두므로(`embeddedLanguageFormatting: off`) 마크업의 공백이 바뀌지 않는다. 시험은 코드 조각을 글자 그대로 찾지 않고, 배치를 지운 형태(`helpers_js.squash`)로 찾는다.

> **핵심**
>
> 화면 규칙을 바꾸면 세 곳을 같은 diff에서 맞춘다: `src/limn/viewer/`의 파일, `src/limn/viewer/tests/test_viewer.py`의 `Frontend*` 가드, 그리고 이 문서의 해당 절.

**CSS는 조각 여러 개지만, 페이지에는 인라인 `<style>` 하나로 들어간다.** 조각은 마지막 줄바꿈으로 끝나야 이어 붙일 때 앞 조각의 끝 줄이 다음 조각의 첫 줄과 붙지 않는다. 그 맨 앞, 첫 조각 `css/tokens.css`에 토큰 블록 세 개가 있다. 다크 테마 `:root`, 라이트 테마 `:root[data-theme=light]`, 테마와 무관한 척도 `:root`이다. 테마 색 리터럴은 앞의 두 테마 블록 안 변수 정의에만, 테마와 무관한 색(브랜드 색 `--limn-*`, 이름표 위 글자 `--brand-foreground`)은 척도 블록에만 둘 수 있다. 나머지 규칙은 모두 `var(--…)`를 쓴다(§토큰).

**UI 문자열은 한국어가 원본이고, 영어는 메시지 표로 바꾼다.** 템플릿과 JS에 적힌 한국어 문자열이 정본이다. 영어 화면에서는 [`src/limn/viewer/ui_en.json`](../../src/limn/viewer/ui_en.json)의 "한국어 → 영어" 표를 찾아 바꾼다. 동작 방식은 이렇다.

- 서버가 시작할 때(`server.read_viewer()`) `load_ui_messages()`(`limn/viewer/assemble.py`)가 표를 읽고, `viewer_script()`가 지은 스크립트의 `__UI_EN_JSON__` 자리를 JS 객체 `I18N_EN`으로 채운다. 거부된 첫 화면도 같은 표(`ServedViewer.messages`)를 읽는다.
- 영어 모드에서 `translate()`·`translateMessage()`가 표를 찾는다. `translateMessage()`는 문자열 전체가 표에 없으면 ` — ` 또는 ` · `로 나눈 조각마다 다시 찾는다. 그래서 조합한 문구도 조각 단위로 번역된다.
- `MutationObserver`가 새로 그려지는 글자 노드와 UI 속성(`data-tip`·`aria-label`·`title`·`placeholder`)을 번역한다. 메시지(`platform/notices.ts`, §알림 자리)는 만들 때 `translateMessage`를 거친 뒤 `translate="no"`로 그린다. 설명을 화면 낭독기에 주는 복사(`aria-description`)는 번역된 뒤의 `data-tip`에서 만들므로 따로 번역하지 않는다(§설명과 접근성).
- 실행 중에 조합하는 문구는 `translateTemplate('<한국어 틀>', {값})`으로 만든다. 틀 안의 `{name}` 자리에 값을 넣는다(예: `translateTemplate('{n}쪽', {n: 3})`). 영어 값은 `{"one": ..., "other": ...}` 복수형일 수 있고, `n`으로 고른다. 문서 탭 이름·메모·답글·원고처럼 사용자가 쓴 글은 번역하지 않는다. 문서 이름·메모·작성자·스레드 글, 원문 조각과 소스 diff, PDF 목차 제목과 절 표시줄, 인스턴스 이름표는 `translate="no"` 요소 안에 그리고, `i18nTree`·`i18nText`와 속성 번역이 그 아래를 건너뛴다(`i18nUser`). 설명 상자(`#tip`)와 메시지(§알림 자리, 브라우저 알림 경로의 상태 줄 메시지 `lineNote(…, {literal: true})` 포함)도 `translate="no"`다. 둘 다 이미 화면 언어로 된 글을 받고, 그 글이 메모나 문서 이름을 인용하기 때문이다. 그래서 이름이 `그림`인 문서나 `완료` 한 낱말 메모가 표의 낱말과 같아도 그대로 보인다. 그 안에 함께 그리는 UI 낱말(`(메모 없음)`, `(나)`, 설명)은 그리는 코드가 `translate()`로 미리 옮긴다(`EnglishChrome.test_user_text_reads_as_written_even_when_it_is_a_ui_word`).
- 표에 없는 문자열은 한국어로 남는다.
- 화면 언어는 저장한 선택(localStorage `limnLang`) → 인스턴스 기본값(시작 인자 `--ui-lang`, 서버가 머리 스크립트의 `__UI_LANG__`에 채운다. 없으면 건너뛴다) → 브라우저 언어(`navigator.language`가 `ko`로 시작하면 한국어, 아니면 영어) 순으로 정한다. `?lang=ko|en` 링크는 그 값을 저장한 선택으로 적고 쓴다. [메뉴]의 언어 분절(`#m-lang`)이 저장한 선택을 바꾸고 다시 읽는다. 쓰던 초안은 탭에 남는다. 메뉴에서 언어를 바꾸면 이 탭의 메뉴 스크롤 위치를 한 번만 넘긴다(`sessionStorage.limnLanguageMenu`). 다시 읽은 뒤 메뉴를 열고 선택한 언어에 초점을 준다. 그 뒤 일반 새로고침에는 메뉴를 열지 않는다. 분절의 두 이름은 제 언어로 쓰고 번역하지 않는다.
- pins.md와 API는 번역하지 않는다. 에이전트가 읽는, 언어가 고정된 계약이기 때문이다.
- API 오류는 `errText()` 한 함수를 거친다. 한국어 화면은 서버의 `error` 문장을 그대로 보인다. 영어 화면은 오류 본문의 `reason` 코드로 표의 `reason:<코드>` 영어 문장을 찾고, 없으면 서버 문장을 표로 옮긴다(`translateMessage`). 같은 `generated_file` 코드로 생성물마다 편집 위치를 다르게 안내할 때는 서버 문장에 해당하는 영어 안내를 먼저 찾는다. 알림(`api()`), 작성 패널과 위치 다시 잡기 배너의 pick 오류, 편집 카드의 원문 칸, 비교 PDF 상태 줄이 이 함수를 쓴다. 코드 목록은 [api.md](api.md) §오류 응답에 있다. 영어 문장은 거절을 가르는 값(한도·줄 수)을 싣지 않는다. 그 값은 한국어 `error` 문장에만 있다.
- pick의 `warn`(작성 패널의 경고 한 줄, 오류 본문이 아니다)은 서버가 문장 한두 개를 공백으로 이어 보낸다. 영어 화면에서는 `warnText()` 가 문장마다 `PICK_WARNS` 의 한국어 틀(숫자 자리 `{x}`)과 맞춰 `translateTemplate()` 로 옮긴다. 한국어 화면은 서버 글 그대로다. 서버에 새 경고 문장을 더하면 `PICK_WARNS` 와 표에도 더한다(`test_i18n.PickWarnings` 가 `limn/web/answers.py` 의 `PICK_WARNINGS` 문장과 틀을 대조한다).

[`src/limn/viewer/tests/test_i18n.py`](../../src/limn/viewer/tests/test_i18n.py)가 이 연결을 지킨다. 정적 마크업(`<body>`부터 첫 `<script>`까지)의 한국어 글자와 UI 속성은 전부 표에 있어야 한다. `translateMessage()`처럼 ` — `·` · ` 조각 단위로 찾아도 된다. 표의 값에는 한글이 없어야 하고, 키에는 `__` 자리표가 없어야 한다. `translateTemplate()` 틀에 번역이 없어도 실패하고, 실제 뷰어를 영어로 띄워 사용자 글 밖에 한글이 남으면 실패하는 브라우저 테스트(데스크톱·폴더블·휴대폰)도 있다. 같은 브라우저 테스트가 흔한 거절(`403` 보기 권한, `409` `base_rev` 충돌, `400` 입력 검사, `404` 없는 핀, `422` 핀 단위 비교)의 오류 알림도 본다. 영어에서는 `reason` 의 영어 문장이고 한글이 없어야 하며, 한국어에서는 서버 문장 그대로여야 한다. [`src/limn/web/tests/test_errors.py`](../../src/limn/web/tests/test_errors.py)는 서버가 내는 코드마다 영어 문장이 있는지 본다. 그래도 `translateTemplate()`·`translate()`을 거치지 않은 JS 문구는 잡히지 않을 수 있으니, 새 문구는 늘 이 함수들을 거치고 `viewer/ui_en.json`에 추가한다.

화면 규칙은 [`test_viewer.py`](../../src/limn/viewer/tests/test_viewer.py)의 구조·순수 판단 검사와 실제 Chromium 레이아웃 검사로 확인한다. [`test_viewer_files.py`](../../src/limn/viewer/tests/test_viewer_files.py)는 CSS 목록·조립 결과와 내보낸 스크립트와 타입을 걷은 모듈의 `node --check`를, [`test_viewer_source.py`](../../src/limn/viewer/tests/test_viewer_source.py)는 중복·죽은 함수와 주석에 삼켜진 코드를 본다. 브라우저·node 실행 조건과 합격 범위는 [verification.md](verification.md) §1이 정한다. 번역 대응과 영어 화면은 [`test_i18n.py`](../../src/limn/viewer/tests/test_i18n.py)가 확인한다.

**리터럴 예외를 바꾸면 두 곳을 고친다.** 토큰 밖에 리터럴을 허용하는 자리는 §리터럴 예외(허용 목록)의 표와 `src/limn/viewer/tests/test_viewer.py`의 허용 목록 상수(`TOKEN_SELECTORS`·`RADIUS_OK`)에 함께 있다. 간격·컨트롤 높이의 리터럴은 [`raw_css_allowlist.json`](../../src/limn/viewer/tests/raw_css_allowlist.json)이 자리마다 이유와 함께 적는다. 한쪽만 고치면 문서와 가드가 어긋난다. JS가 재서 넣는 CSS 변수(`--kb`·`--side-w` 등)는 따로 적지 않는다. 가드가 코드의 `setProperty('--…')` 호출에서 목록을 뽑는다.

### 닫힌 값 표

뷰어가 상태·모드를 비교하는 값은 문자열 리터럴로 쓰지 않고 얼린 표(`Object.freeze`)의 멤버로 쓴다. 공용 장치가 비교하는 표(알림의 종류·자리·주인·수명·점·주제, UI 언어, 목록 순서, 이벤트 종류)는 `platform/tables.ts`에, 나머지는 `app/rules-tables.ts`에 있다. 비교하는 자리(`b.state===BUILD_STATE.RUNNING`)도, 그 값을 만드는 자리(`return LAYOUT_MODE.NARROW`)도 같다. 핀의 상태는 `pinState(p)` 한 곳에서만 읽는다. API의 `state`가 있으면 그 값을, 없는 옛 응답이면 `done`·`review` 표시에서 서버와 같은 규칙으로 정한다. 다른 코드는 `done`·`review` 표시를 직접 읽지 않는다.

| 표 | 값 | 출처 |
| --- | --- | --- |
| `PIN_STATE` | open · review · done | `pins.model.StateName` |
| `BUILD_STATE` | idle · running · ok · ok_errors · fail | `GET /api/build`의 `state`(`build.BUILD_STATES`, 시작 값 idle 포함) |
| `PULL_STATE` | ok · up_to_date · skipped · error | 빌드의 `pull.state`(`pull.pull_record()`) |
| `SYNC_STATE` | disabled · checking · deferred · updating · updated · current · blocked · error | meta의 `sync.state`(`sync/rules.py`의 `SyncState`와 감시가 쓰는 상태) |
| `REVISION_STATE` | idle · running · ready · error | 비교 PDF 상태(`revisions/jobs.py`) |
| `SCOPE_MODE`, `SCOPE_SOURCE` | pin · commit, changes · inferred · none | `scope.ScopeMode`, `scope.ScopeSource` |
| `THREAD_EVENT` | close · reopen · confirm · assign | `pins.model.ThreadEv` |
| `RANGE_REL` | equal · inside · contains · partial | `pins.position.selection_rel()` |
| `REQUEST_KIND` | fix · question | `pins.model.KindReq` |
| `ROLE` | owner · editor · viewer · agent | `access.ROLES` |
| `EVENT_TYPE` | mention · review_requested · replied · reopened · assigned · dropped | `events.EventType` |
| `VIA` | synctex · text · map · bib | pick과 핀의 `via`(`pins.location.mapping.Via`) |
| `DOC_KIND` | tex · pdf · figure · markdown | 문서의 `kind`(`/api/docs`·`/api/meta`, `runtime.documents.DocKind`) |
| `ELEMENT_SYNC` | ok · moved · lost | 그림 핀의 `el_sync`(`builds.figure_map.ElSync`) |
| `SUGGEST_STATE` | ready · changed · unknown | 제안 수정이 있는 핀의 `suggest_state`(`pins.suggestion.SuggestState`) |
| `PAIR_ROLE` | source · translation | 번역 짝 문서 항목의 `pair.role`(`pins.pairing.model.Side`) |
| `PAIR_LEVEL` | block · group · section · none | `GET /api/pair-place`의 `level`과 핀의 `pair.level`(`pins.pairing.model.Level`, 자리를 줄 수 없을 때의 none은 `pins.pairing.place_answer`) |
| `LAG_STATE` | ready · pending · off · unavailable | 번역 짝의 `lag_state`(`pins.pairing.model.LagState`) |
| `LAG_WHY` | changed · untranslated · source_removed · unsure | 원문이 앞선 문단 행의 `why`(`pins.pairing.model.LagWhy`) |
| `LOCAL_LOGIN`, `ASSIGNEE_AGENT` | local, agent | `access.LOCAL_LOGIN`, `pins.edit.ASSIGNEE_AGENT` |
| `LAYOUT_MODE` | wide · mid · narrow | 뷰어(대역에서 정함, `BAND_MODE`) |
| `LAYOUT_BAND` | phone · tablet-sheet · short · mid-overlay · mid-side · wide | 뷰어(창 폭·높이·주 포인터, `layoutFor()`) |
| `CARD_DOT` | open · claimed · review · lost | 뷰어(카드의 상태 점, CSS 클래스와 같다) |
| `SUGGEST_OFF` | pdf · figure · region · long | 뷰어(선택이나 편집 카드가 제안 수정을 담지 못하는 까닭, `suggestOff`) |
| `DIFF_FORMAT`, `VIEW_MODE` | pdf · source · overlay, manuscript · revisions | 뷰어(`index.html`의 `data-format`·`data-mode`) |
| `OVERLAY_SIDE` | prev · cur | 뷰어(그림 문서의 겹쳐 보기가 보이는 빌드, `index.html`의 `data-side`) |
| `RANGE_MODE` | last · from · one | 뷰어(변경 보기의 비교 범위, `index.html`의 `data-range`) |
| `SPLIT_ORIENT` | row · stack | 뷰어(나란히 보기의 두 칸이 서는 모양 `applyOrientation`, `body`의 `split-row`·`split-stack`, §나란히 보기) |
| `SEEN_STATE` | none · pending · ok · gone · old · error | 뷰어(이 브라우저의 마지막으로 본 커밋을 서버가 어떻게 답했는지) |
| `UI_LANG` | ko · en | 뷰어(`LANG`) |
| `NOTIFY_STATE` | on · off · blocked · unsupported · local | 뷰어(`notifyState()`) |
| `STATUS_KIND` | failed · errors · offline · outdated · building · rendering · sync-blocked · unchanged · stale · sync · png | 뷰어(상태 줄, `statusList()`) |
| `LIST_ORDER` | new · page · id | 뷰어(핀 목록의 순서 `orderPins`, `index.html`의 `data-order`, 저장값 `pinPrefs.order`) |
| `STAMP_FORM` | both · short · edited | 뷰어(댓글의 시각이 말하는 꼴 `stampText`, `.rt`의 `data-form`) |
| `MARKDOWN_LIMIT` | bytes · lines · nesting · blocks · inlines · elements · time · load · error · nul | 뷰어(Markdown 화면이 걸린 한도, `#md`의 `data-limit`, §Markdown 화면) |

서버에서 오는 표는 서버 문자열과 정확히 같아야 한다. [`src/limn/viewer/tests/test_viewer_source.py`](../../src/limn/viewer/tests/test_viewer_source.py)의 `ClosedSets`가 표마다 서버의 `Literal`·튜플·생성 함수와 대조한다. 부르는 멤버가 표에 있는지도 본다(`PIN_STATE.REVEIW` 같은 오타는 오류 없이 `undefined`가 된다). `done`·`review`를 직접 읽거나 `pinState()`를 문자열과 비교하는 곳이 없는지도 본다. 사람이 읽는 글, 사유 코드, 브라우저가 정한 이름(키, 태그, 이벤트 종류, 알림 권한)은 표에 두지 않는다. 목록 구획 이름(`SECTION_OPEN.open`)과 표의 값을 키로 쓰는 조회표(`CARD_STATE_NAME`, `EVENT_LABEL`, 알림 문구)의 키도 글자 그대로 둔다. 새 표는 공용 장치가 비교하면 `platform/tables.ts`에, 아니면 `app/rules-tables.ts`에 더하고, 같은 테스트의 서버 표(`SERVER_SETS`)나 뷰어 표(`VIEWER_SETS`)에 올린다. 어느 쪽에도 없으면 테스트가 실패한다.

### 마크업 만들기

뷰어가 HTML을 쓰는 길은 하나다. [`js/platform/markup.ts`](../../src/limn/viewer/js/platform/markup.ts)의 `html` 태그 템플릿으로 `Html` 값을 만들고, `setHtml(el, markup)`으로 넣는다. 메모·이름·답글·PDF 목차 제목처럼 사람이나 원고가 쓴 글이 화면에 들어가는데, 문자열을 이어 붙여 `innerHTML`에 넣으면 `esc()`를 한 번만 빠뜨려도 그 글이 마크업으로 실행되기 때문이다.

- `` html`…` `` 안의 값은 `Html`이 아니면 모두 글자로 바뀐다(`esc()`). `Html`(안쪽 `` html`…` ``, `lucideIcon()`)은 마크업으로, 배열은 원소를 같은 규칙으로 이어 붙인다. `null`·`undefined`만 빈칸이고 `false`·`0`은 글자 그대로다. 조건부 조각은 `c?x:''`로 쓴다.
- 값은 요소 내용이나 따옴표로 감싼 속성 값 자리에만 둔다. `esc()`는 따옴표 없는 속성이나 `href` 같은 URL 속성을 안전하게 만들지 않는다.
- `setHtml()`은 마크업을 넣은 뒤, `data-cp`(16진 코드 포인트)를 단 빈 요소에 그 문자를 DOM 글자로 넣는다. 숨은 문자 상자(`markHiddenHtml`)가 이 길로 NUL·CR처럼 HTML 파서가 버리거나 바꾸는 문자를 지킨다(§숨은 문자).
- `Html`은 `platform/markup.ts`의 `html`과 `lucideIcon()`만 만든다. `setHtml()`은 `Html`이 아니면 `TypeError`를 던진다. `String(h)`는 마크업 글자를 주지만(테스트·디버깅용) 그 문자열은 `Html`이 아니라 `setHtml()`에 넣을 수 없다.
- 있을 수도 없을 수도 있는 조각(배지 등)은 없을 때 `null`을 돌려준다. `` html`…` ``은 `null`을 빈칸으로 그리고, `` html`` `` 빈 값과 달리 `if(x)`로 걸러진다.
- `` html`…` ``의 결과를 `+`로 잇지 않는다. 문자열이 되어, 바깥 `` html`…` ``에 넣으면 다시 글자로 바뀐다. 여러 조각은 한 템플릿 안에 `${a}${b}`로 넣는다.
- 긴 템플릿은 줄 끝의 `\`(템플릿 줄 이음)로 소스 줄만 나눈다. 그냥 줄을 바꾸면 그 줄바꿈이 마크업 안의 공백 글자가 된다.

[`test_viewer_markup.py`](../../src/limn/viewer/tests/test_viewer_markup.py)가 이 규칙을 토큰으로 지킨다. `setHtml()` 밖의 `innerHTML`·`outerHTML` 쓰기와 `insertAdjacentHTML` 같은 HTML 싱크, `platform/markup.ts` 밖의 `esc()`·`new Html`, 태그가 아닌 `html(...)` 호출, `+`로 이은 `` html`…` ``은 실패한다. `esc()`를 `platform/markup.ts`만 쓰게 하는 이유는 손으로 이스케이프해 마크업 문자열을 짜는 길을 아예 닫기 위해서다. 같은 테스트가 `` html`…` ``의 이스케이프를 node로 확인한다. 화면을 비우는 일은 `el.replaceChildren()`으로 한다.

### 페이지 정책

뷰어 페이지의 Content-Security-Policy는 스크립트와 스타일에 대해 같은 출처의 파일과 페이지의 허용 해시에 맞는 인라인 요소를 허용하며, 누가 삽입했는지는 구별하지 않는다. 정책의 값과 이유는 [architecture.md](architecture.md) 불변식 9에 있다. 뷰어 코드는 그래서 다음을 지킨다.

- **`style` 속성을 쓰지 않는다.** 템플릿, `` html`…` ``, `setAttribute('style', …)` 모두다. 모양은 CSS 규칙으로 주고, 실행 중에 정하는 값(폭, 위치, 재서 넣는 변수)은 CSSOM(`el.style.x = …`, `style.setProperty('--…')`)으로 넣는다. CSSOM은 정책이 다루지 않는다. 인스턴스 색도 속성이 아니라 `tokens.css` 의 `--brand` 로 받는다(§리터럴 예외(허용 목록)).
- **인라인 이벤트 처리기(`onclick=` 등)와 `javascript:` 주소를 쓰지 않는다.** 클릭은 `data-act` 로 나눈다(`js/main.ts`).
- **JS 모듈은 `<script>`·`<style>` 요소를 만들지 않는다.** 마크업으로도 `createElement` 로도 마찬가지다. 정책은 이 가운데 일부만 막는다. 글이 해시와 다른 인라인 요소는 막히지만, 같은 출처의 파일을 가리키는 스크립트 요소와 글이 페이지의 해시와 같은 요소는 누가 만들었든 돈다. 그래서 이 규칙은 정적 검사가 지킨다. 모듈은 같은 출처에서 `import()` 한다(PDF.js, 그리고 Markdown 파싱 worker가 가져오는 markdown-it).
- **`eval`·`new Function`·글자로 준 타이머·WebAssembly를 쓰지 않는다.** PDF.js는 `isEvalSupported:false`, `useWasm:false` 로 연다.
- **다른 출처에서 받는 것은 사람 사진(`https:` 그림)뿐이다.** 글꼴·스크립트·연결·worker는 같은 출처다. worker는 같은 출처의 파일(PDF.js의 번들 worker, Markdown 파싱 worker `GET /md-parse.mjs`)로 띄우고 `blob:` worker는 쓰지 않는다. worker 안은 페이지 정책이 아니라 worker 응답의 정책을 따르기 때문이다. Markdown 문서의 그림은 원고 트리 안의 것만 같은 출처의 읽기 경로 `GET /api/asset` 에서 받고, 원격 그림은 받지 않는다(§그림).

뷰어의 스크립트는 같은 출처의 파일이다(`GET /viewer.js?v=<내용 키>`, 키는 채운 글의 SHA-256 앞 16자리). `script-src 'self'`가 허용하고 해시할 글이 없다. 템플릿(`index.html`)에 남은 인라인 `<script>`(테마, 언어)·`<style>` 은 속성 없는 꼴로만 쓴다. 속성이 붙은 요소 가운데 `limn/web/csp.py`가 받는 것은 같은 출처 경로 하나를 가리키는 `<script src="/경로"></script>` 한 꼴뿐이다. 해시는 사람이 적지 않는다. `limn/web/csp.py` 의 `page_policy` 가 `GET /` 가 보내는 바로 그 글에서 요소마다 SHA-256을 재어 `script-src`·`style-src` 에 싣는다. 실행이 채우는 자리표시(머리 스크립트의 `__UI_LANG__`, `tokens.css` 의 `__ACCENT__`)를 채운 뒤이고, 줄바꿈은 브라우저의 토크나이저처럼 LF로 바꾼 뒤다. 그래서 인라인 글을 고치거나 새 인라인 요소를 더해도 정책은 저절로 맞는다. 속성 붙은 `<script>`·`<style>`, 글 안의 `</script`·`</style`, `<!--` 는 브라우저가 다르게 읽을 수 있어 해시하지 않고 거부한다. 꾸러미 페이지 시험([`web/tests/test_csp.py`](../../src/limn/web/tests/test_csp.py)의 `PackagedPagePolicy`)이 이를 잡는다.

이 규칙은 세 겹으로 지킨다. [`test_viewer_csp.py`](../../src/limn/viewer/tests/test_viewer_csp.py)의 `StaticGuards` 는 템플릿·JS 모듈·아이콘(`assemble.py`)·거절 페이지(`web/errors.py`)에서 `style` 속성, 인라인 처리기, `javascript:` 주소를, JS 모듈과 템플릿의 인라인 스크립트에서 `<script>`·`<style>` 마크업, `createElement(NS)` 로 만드는 `script`·`style` 요소, `setAttribute(NS)` 로 넣는 `style`·`on…` 속성을 찾는다. JS는 토큰으로 읽는다(`tests/support/helpers_js.py`). 모든 문자열·템플릿 리터럴을 이스케이프를 푼 뒤 마크업으로 보고, 속성 이름은 대소문자를 가리지 않으며 값은 따옴표가 없어도 된다. 호출은 괄호 앞의 공백·주석, `?.`, `['…']` 와 따옴표·템플릿 인자를 가리지 않는다. 실행 중에 만드는 이름(변수로 준 태그, `+` 로 이은 글)은 보지 못한다. JS 속성과 CSSOM(`el.style.x`, `el.style.cssText`, 생성 스타일시트, `el.onclick`)은 걸리지 않는다. 브라우저 시험이 지나지 않는 흐름(위치 다시 잡기의 오류 줄이 그랬다)을 이 검사가 덮는다. 모든 브라우저 시험은 정책 위반이 하나라도 보고되면 실패하고, 강제 시험이 세 엔진에서 실제 헤더 그대로 뷰어를 띄운다([verification.md](verification.md) §브라우저 테스트의 페이지 정책).

페이지에 `<style>`·`<script>` 를 넣는 브라우저 확장(다크 모드, 문법 검사)은 이 페이지에서 일부 막히고 콘솔에 보고가 남는다. 뷰어의 동작에는 영향이 없다.

### 타입 검사

뷰어 코드는 백엔드와 같은 수준으로 검사한다([ADR-0042](../adr/0042-viewer-es-modules.md) D7). 원본은 TypeScript이고 타입은 코드에 쓴다(`function pressPageVerdict(choice: VerdictChoice, page: number, how?: string)`, `document.activeElement as HTMLElement | null`). 지울 수 있는 문법만 쓴다(`erasableSyntaxOnly`): `enum`·`namespace`·매개변수 속성·데코레이터는 쓰지 않고, 닫힌 값 표는 얼린 객체다(§닫힌 값 표). 타입만 가져오는 import는 `import type`으로 쓰고(`verbatimModuleSyntax`), 모듈 사이 import는 `./core.ts`처럼 파일 이름 그대로 쓴다(`allowImportingTsExtensions`). 타입 검사는 `tsc --noEmit`이 하고, 지은 파일은 `tsc`의 출력이 아니라 원본에서 타입만 걷어 낸 글이다([ADR-0043](../adr/0043-viewer-typescript.md)). 개발 도구는 `package.json`에 정확한 판으로 고정하고 `npm ci --ignore-scripts`로 설치한다. 서버와 배포에는 Node나 npm이 필요 없다. 명령은 [verification.md](verification.md) §9에 있다.

- **`npm run typecheck`** 는 저장소 루트의 `tsconfig.json`으로 `tsc`(TypeScript 7)를 돌린다. 오류가 하나도 없어야 한다. 켠 옵션은 `tsconfig.json`이 정본이다. TypeScript의 `strict` 전체(`noImplicitAny`·`strictNullChecks`·`strictPropertyInitialization`·`useUnknownInCatchVariables` 등)에 `noImplicitReturns`·`noUnusedLocals`를 더한다. 닫힌 값 표의 오타(`PIN_STATE.REVEIW`), 없는 함수, 없는 이름, 타입이 다른 인자(`pinState(42)`), 빠진 인자, 타입 없는 매개변수, 쓰지 않는 지역 변수는 실패한다. `noFallthroughCasesInSwitch`는 상태 줄의 의도된 fall-through 때문에 켜지 않는다.
- **줄기만 하는 기준선.** [`tools/strict_ratchet.py`](../../tools/strict_ratchet.py)는 모듈 경계 검사를 통과한 뷰어에서 [`eslint.config.mjs`](../../eslint.config.mjs)의 규칙별 위반 수를 파일마다 센다. 수는 [`tools/strict-baseline.json`](../../tools/strict-baseline.json)과 비교한다. 기준보다 많으면 새 코드가 그 규칙을 지키지 않은 것이라 실패하고, 적으면 `--update`로 기준을 낮추라며 실패한다. 그래서 수는 줄기만 한다. 기준선에 없는 파일·규칙의 기준은 0이다. 한 검사의 기준이 비면 그 검사를 바로 거는 쪽(`tsconfig.json`이나 ESLint 오류)으로 옮긴다. ESLint의 기준선이 세는 것은 신뢰 지점뿐이다: 바깥에서 온 값을 대조할 것 없이 선언한 타입으로 받는 줄이고, 그 줄마다 무엇을 믿는지와 무엇이 그 믿음을 참으로 지키는지를 주석이 말한다. 신뢰 지점은 아래 표의 자리다.

  | 자리 | 믿는 것 | 참으로 지키는 것 |
  | --- | --- | --- |
  | `platform/api.ts` `api()`의 `response.json()`과 그 값을 저장본에 두고 돌려주는 두 줄 | 응답 본문이 그 엔드포인트의 응답(`ApiAnswers`)이거나 기다린 거절의 본문(`ApiRefusals`)이다. JSON이 아닌 본문은 `null`이다 | `test_viewer_types.py`의 처리기 대조(`DeclaredEndpointAnswers`·`DeclaredViewShapes`·`DeclaredPinShapes`·`DeclaredPicks`) |
  | `offline/flow.ts` `offStashed`의 저장한 읽기 | 가드(`storedRead`)를 지난 레코드의 `data`가 그 url에 대해 `api()`가 받은 응답이다 | 그 사본을 쓰는 것은 `api()`의 `stash`뿐이고, 응답의 참은 위 줄과 같다 |
  | `offline/flow.ts` `offKeptAnswers`의 받아 둔 문서 meta | 가드(`keptRecord`)를 지난 기록의 meta가 `GET /api/meta`의 응답이다 | 그 기록을 쓰는 것은 `offlinePrepare`·`offFollowDoc`이고, 그 meta는 `api()`가 준 답이다 |

  신뢰 지점이 아닌 메시지는 모두 0이다. 새 메시지는 고쳐서 없애고, 새 신뢰 지점은 이 표와 [ADR-0046](../adr/0046-viewer-endpoint-answers.md) D3에 함께 적는다. 처음에 `null`인 열린 문서의 meta(`META`)도 단언 없이 그 사실을 타입에 적는다(아래).
- **ESLint 규칙.** 타입 정보를 쓰는 typescript-eslint(TypeScript 6.0을 읽는다)이고, 타입은 `tsc`와 같은 `tsconfig.json`으로 읽는다. 그 `noImplicitAny`로 타입 없는 `let x;`와 `[]`가 대입한 값의 타입을 받는다. `any` 값을 쓰지 않는다(`no-unsafe-*` 다섯, 타입 주석으로 왔든 `JSON.parse`로 왔든 같다). 타입에 `any`를 쓰지 않는다(`no-explicit-any`, `any` 낱말 하나마다 센다). 타입 단언을 탈출구로 쓰지 않는다: `x as T`·`<T>x`(`consistent-type-assertions`, `assertionStyle: never`)와 비널 단언 `x!`(`no-non-null-assertion`). 새 코드는 가드(`instanceof HTMLElement`, 값 검사)로 좁힌다. `as const`는 리터럴을 검사한 채 그 자신으로 좁히므로 단언으로 세지 않는다. 검사기를 끄는 주석(`@ts-ignore`·`@ts-expect-error`·`@ts-nocheck`)은 쓰지 않는다(`ban-ts-comment`). JSDoc 주석에는 설명만 쓰고 타입(`@param {T}`·`@type`·`@returns {T}`·`@typedef`·`@template`)은 쓰지 않는다. `.ts`에서 TypeScript는 그 타입을 읽지 않는다(`limn/no-jsdoc-type`). 다른 모듈의 상태를 그 바인딩으로 바꾸지 않는다(`no-import-assign`, `limn/no-imported-state-write`: `OFF.n = 1`, 타입 단언을 거친 `(OFF as T).n = 1` 같은 쓰기). 지역 변수처럼 읽히는 브라우저 전역(`event`·`name`·`status`·`top` 등)을 쓰지 않는다(`no-restricted-globals`, 쓸 때는 `window.`를 붙인다). DOM 질의에 타입 인자를 쓰지 않는다(`querySelector<T>()`·`querySelectorAll<T>()`·`closest<T>()`, `no-restricted-syntax`의 `UNCHECKED_QUERIES`). 찾은 것의 클래스를 검사 없이 말하는 단언인데 `consistent-type-assertions`가 보지 못하기 때문이다. 타입 인자를 쓰지 않아도 같은 단언이 생긴다: 선택자 문자열을 받는 질의를 `HTMLElement | null` 매개변수에 바로 넘기면 TypeScript가 그 매개변수에서 클래스를 추론한다. `limn/no-inferred-query-class`가 검사기로 그 호출의 시그니처를 읽어, 찾은 것의 타입이 `Element`가 아닌 질의를 거절한다(태그 이름 선택자 `querySelector('a')`는 DOM이 태그로 타입을 주므로 지나간다). 클래스는 아래의 `findElement`·`findMaybe`·`findAll`·`findClosest`가 검사해 준다. 선언 없는 이름은 `tsc`가 거절한다(`no-undef`는 `types/`의 선언을 보지 못해 돌리지 않는다). 닫힌 합집합의 `switch`는 모든 멤버를 다루고 `default`가 빠진 멤버를 대신하지 않는다(`switch-exhaustiveness-check`). 선언한 이름은 온전한 낱말이고(`limn/plain-names`), 주석에는 이력이 없다(`limn/no-history-comment`). 둘은 §이름과 주석이 정한다. 주석으로 규칙을 끄는 길은 없다(`noInlineConfig`).
- **페이지의 요소.** [`types/page.d.ts`](../../src/limn/viewer/types/page.d.ts)는 [`tools/page_elements.py`](../../tools/page_elements.py)가 `index.html`에서 지은 파일이고 손으로 고치지 않는다. `PageElements`는 페이지가 요소에 주는 id마다 그 태그의 DOM 클래스(`'note': HTMLTextAreaElement`), `LiveElements`는 뷰어 마크업이 실행 중에 만드는 id(생성기의 `LIVE_ELEMENTS`, `#md`·`#rv-all` 등)와 그 클래스, `PageLookup`은 `$`의 타입이다. 페이지 id는 그 클래스이고 늘 있으며, 실행 중 id는 그 클래스나 `null`, 그 밖의 선택자는 `Element | null`이다. 스크립트가 `<body>`의 마지막 자식이라 페이지의 요소는 모듈이 돌기 전에 모두 있고, 정적 요소를 지우거나 다른 태그로 바꾸는 코드는 없다. 부모를 다시 그리며 정적 id를 다시 만드는 마크업(`#c-verdict-l`, `#queue-h`)은 같은 태그를 쓴다. 같은 id를 두 요소에 주거나 `#id`로 그대로 쓸 수 없는 id를 주면 생성기가 거절하고, `<template>`·`<noscript>` 안의 id는 문서에 없으므로 빠진다. 실행 중에는 아무것도 검사하지 않는다. 선언의 참은 [`test_viewer_page_elements.py`](../../src/limn/viewer/tests/test_viewer_page_elements.py)가 지킨다: 커밋한 선언이 지금 페이지로 지은 것과 같고, 모듈의 `$('#id')`는 모두 두 표에 있고, 실행 중 id는 모듈의 마크업이 그 클래스로 만들고, 브라우저에서 모든 페이지 id가 부팅 뒤와 문서 종류마다, 다시 짓기와 두 다시 그리기 뒤에 그 클래스의 요소다. 그래서 정적 요소를 실행 중에 지우거나 바꾸는 코드는 쓰지 않는다. `$`는 `PageLookup`을 타입으로 단다(`const $: PageLookup`). 타입 주석뿐이라 실행 코드는 `document.querySelector` 그대로다. 그래서 `$('#note')`는 단언 없이 `HTMLTextAreaElement`이고, 실행 중 id(`$('#md')`)와 복합 선택자의 `null`은 부르는 쪽이 거른다([ADR-0045](../adr/0045-viewer-page-elements.md)). `$$(selector)`는 `querySelectorAll`이 주는 대로 `Element[]`이다. 그 요소를 HTML 요소로 읽는 자리(`dataset`·`style`·`hidden`)는 아래의 `findAll`로 쓴다.
- 모듈이 스스로 말할 수 없는 것은 [`types/globals.d.ts`](../../src/limn/viewer/types/globals.d.ts)에 선언한다. 서버가 채우는 자리 표시자(`__LUCIDE_JSON__` 등), 머리 스크립트와 테스트가 쓰는 `window` 속성, 뷰어가 자기 요소에 붙이는 필드(`_gone` 등), `api()` 오류의 모양이다. 이 폴더는 휠에 들어가지 않는다. 다른 모듈의 클래스를 타입으로만 쓰면 `import type { Html } from './markup.ts'`처럼 가져온다. 경계 검사는 이 import를 세지 않는다(지은 파일에 남지 않는다).
- API 응답의 모양은 [`types/api.d.ts`](../../src/limn/viewer/types/api.d.ts)에 있다. 핀은 `Pin`·`ThreadEntry`·`Person`, 문서·빌드·사람 응답은 `Meta`·`DocsAnswer`·`BuildStatus`·`RebuildAnswer`·`PeopleAnswer`와 그 안의 값들이다. 상태(`META`, `DOCS`, `PEOPLE`, 핀 목록들)와 핀을 받는 함수(`function card(p: Pin)`)가 이 타입을 달아, 없는 필드를 읽으면(`p.claim_untill`, `META.pins_revv`) `tsc`가 실패한다. 뷰어가 부르는 엔드포인트마다 그 응답은 `ApiAnswers`(메서드와 경로를 키로, `'GET /api/pins/{id}': PinAnswer`)에, 부르는 쪽이 기다리는 거절(`options.expect`)의 본문은 `ApiRefusals`에 있다. `api()`는 이 키를 받아 요청을 짓고(경로의 `{id}`에 `options.id`, 그 뒤에 `options.query`) 그 엔드포인트의 응답 타입을 돌려준다. 그래서 부르는 쪽은 그 엔드포인트가 주지 않는 타입을 이름 붙일 수 없다(`api<T>()`처럼 부르는 쪽이 타입을 고르는 꼴은 이름만 바꾼 단언이라 쓰지 않는다). 응답을 실행 중에 검사하지는 않는다. 서버와 뷰어는 한 판으로 함께 배포되고, 선언이 참인지는 아래 테스트가 배포 전에 지킨다. 신뢰가 들어오는 곳은 둘이다: 네트워크의 답은 `platform/api.ts`의 `response.json()` 한 줄에서, 끊긴 동안 쓰는 저장본(저장한 읽기, 받아 둔 문서의 meta)은 그 줄을 지난 응답을 둔 사본이라 IndexedDB가 돌려준 값에서 그 엔드포인트의 응답이 된다(`StoredRead<Answer>`, `KeptRecord<Carried>`). 사본을 담은 레코드는 아래의 가드로 좁힌다([ADR-0046](../adr/0046-viewer-endpoint-answers.md) D1–D3).
- [`test_viewer_types.py`](../../src/limn/viewer/tests/test_viewer_types.py)가 선언을 서버와 대조한다. 핀은 계약 스냅샷(`tests/data/contract_snapshot*.json`)의 실제 응답과, 문서·빌드·사람 응답은 실제 처리기를 몇 가지 상태(빌드 전, 여러 문서와 쪽 그림과 사람, LaTeX 오류가 난 빌드 뒤, 실제 핀 쓰기가 사람에게 보낸 알림을 커서로 읽는 가벼운 폴링의 `PinEvent`)로 불러 받은 응답과, 동기화 기록은 `limn.sync.rules`가 돌려주는 값과, `ApiAnswers`·`ApiRefusals`의 나머지 응답은 작은 Git 저장소 위의 실제 처리기가 핀 쓰기와 그 409, 원문·발췌·보류·재빌드·목차 번호·버전, 이력·diff·두 판·비교 빌드에 준 응답과 맞춘다. 두 표가 이름 붙인 타입은 모두 이 대조를 거쳐야 한다. 엔드포인트 키로 짓는 요청이 주소·메서드·본문까지 예전 호출과 같은지는 [`test_viewer_platform_seams.py`](../../src/limn/viewer/tests/test_viewer_platform_seams.py)의 `EndpointRequests`가 엔드포인트마다 본다. 응답에 선언에 없는 필드나 다른 JSON 타입이 있으면 실패하고, 선언 필드는 응답에 나오거나(핀은 서버 레코드 표에 있거나) 나오지 않는 이유가 테스트의 `UNSEEN`에 있어야 한다. 서버 응답을 바꾸면 이 선언도 같은 변경에서 고친다.
- PDF.js는 번들한 라이브러리라 자체 선언이 없어서, 뷰어가 부르는 부분만 [`types/pdfjs.d.ts`](../../src/limn/viewer/types/pdfjs.d.ts)에 손으로 선언한다(의존성을 더하지 않는다): 모듈 `PdfLibrary`, 문서 `PdfDocument`, 쪽 `PdfPage`, 뷰포트·렌더 작업, 글자 조각 `PdfTextItem`, 목차 항목 `PdfOutlineItem`, 목적지 `PdfDestination`. 모듈의 `import()`는 `unknown`으로 받아 `isPdfLibrary`가 `getDocument`와 worker 설정을 확인한 뒤에야 `PdfLibrary`로 쓴다(`importPdfLibrary`, `pdf/flow-open.ts`). 라이브러리 자체의 선언과 동작이 다른 곳은 선언이 동작을 따른다(`getOutline()`은 목차 없는 PDF에서 `null`, `render()`는 `null` 문맥에서 던진다). [`test_vendor_pdfjs_types.py`](../../src/limn/viewer/tests/test_vendor_pdfjs_types.py)가 선언을 번들한 PDF.js와 대조한다: 번들한 모듈을 node로 불러 작은 PDF를 열고 뷰어의 호출을 모두 해 본 뒤, 선언한 멤버마다 실제 객체에 있고 선언한 종류인지(속성은 JS 타입, 메서드는 돌려주는 값) 본다. 선언한 멤버를 그 테스트가 보지 않거나 본 멤버를 선언이 잃어도 실패한다([ADR-0046](../adr/0046-viewer-endpoint-answers.md) D4).
- KaTeX도 같은 방식이다. 뷰어가 부르는 `render()`와 그 옵션만 [`types/katex.d.ts`](../../src/limn/viewer/types/katex.d.ts)에 선언하고(`KatexLibrary`, `KatexRenderOptions`), 모듈의 `import()`는 `unknown`으로 받아 `texLibraryOf`가 기본 내보내기(없으면 모듈)에서 `render` 함수를 확인한 뒤에 쓴다(`markdown/view-math.ts`). [`test_vendor_katex_types.py`](../../src/limn/viewer/tests/test_vendor_katex_types.py)가 번들한 모듈을 node로 불러 수식 하나와 거절되는 수식 하나를 그려 보고, 선언한 멤버와 옵션을 그 판과 그 `SETTINGS_SCHEMA`에 대조한다.
- 끊긴 채의 저장소(IndexedDB `limnOffline`)에서 읽은 값과 서비스 워커의 답은 `unknown`으로 받아, 레코드 종류마다 그 레코드를 쓰는 코드의 필드와 타입을 보는 가드 하나로 좁힌다: 쌓인 핀 `isQueuedPin`, 쓴 핀 기록 `wroteIds`, 저장한 읽기 `storedRead`, 받아 둔 기록 `keptRecord`, 워커의 답 `keepAnswer`(`offline/flow.ts`). 모양이 맞지 않는 레코드는 건너뛰고 지우지 않는다. 각 종류가 그때 무엇을 하는지는 §끊긴 채 보기와 핀 쌓기에 있다([ADR-0046](../adr/0046-viewer-endpoint-answers.md) D5).
- 브라우저 저장소(sessionStorage·localStorage)와 `history.state`에서 읽은 값, 서비스 워커의 알림 메시지, Markdown 파싱 워커의 답도 `unknown`으로 받아 그 값을 쓰는 코드의 모양으로 좁힌다: 작성 초안 `storedDraft`, 판정 이유 초안 `parseDraft`, 문서별 보던 자리 `isKeptView`, 워커의 답 `markdownParseAnswer`(그 메시지는 `MarkdownParseQuestion`·`MarkdownParseAnswer`·`MarkdownToken`으로 선언한다). `pinPrefs`·`limnSeen`·`limnRevSeen`은 읽는 쪽이 제 키의 타입을 본다. 모양이 맞지 않는 값은 그 부분을 없는 것으로 읽고(설정은 기본값, 보던 자리는 없음), 작성 초안은 맞지 않는 부분을 빼도 메모는 되살린다. 작성 초안 안의 선택(`cur`)은 `draftSelection`이 아래의 `ComposerSelection` 합집합으로 읽는다([ADR-0047](../adr/0047-viewer-composer-selection.md) D4): 줄 선택과 PDF 위의 드래그는 쓴 값 그대로 돌아오고, v0.4.60·v0.4.61이 쓴 끊긴 채의 드래그(줄과 이름이 `null`)는 지금 `offlinePick`이 쓰는 모양으로 돌아온다. 어느 것도 아니면 메모만 다음 선택을 기다린다.
- 이 가드들은 그 값의 실제 출처가 내는 값으로 지킨다([`test_viewer_guard_data.py`](../../src/limn/viewer/tests/test_viewer_guard_data.py)). 파싱 워커의 처리기를 저장소의 모든 Markdown 파일과 뷰어의 markdown-it이 읽는 모든 구문을 쓴 문서에 돌려, 답이 하나도 거절되지 않고 모든 토큰이 `MarkdownToken`의 필드를 선언한 종류로만 가지는지 본다. 작성 초안은 서버의 실제 pick 응답(무게를 잰 줄, 재지 못한 줄, 그림의 요소와 영역)과 텍스트 문서의 줄 선택, 끊긴 채의 드래그를 고를 수 있는 모든 사다리 칸에서 `draftRecord`로 쓰고 `storedDraft`로 읽는다. 보던 자리·목록 설정·본 기록도 제 writer로 쓰고 제 가드로 읽는다. 알림 메시지의 묶음이 전에 쥔 이벤트(`saidEventsOf`, `pins/flow-notification.ts`)는 실제 핀 쓰기 뒤 가벼운 폴링이 준 이벤트를 모두 그대로 읽는다. 가드를 고칠 때 손으로 쓴 표본만으로 지키지 않는다. 실제로 오는 값을 거절하는 가드는 일하던 화면을 실패로 바꾼다([ADR-0046](../adr/0046-viewer-endpoint-answers.md) D7).
- 리터럴 하나로 시작해 나중에 다른 값이 들어가는 변수와 처음에 `null`인 상태 변수는 선언에 타입을 단다(`let REPICK: Repick | null = null;`). 나중에 채우는 빈 배열·집합·사전과 나중에 속성을 더하는 객체도 그렇다(`const out: Pin[] = []`, `new Set<number>()`). 타입 없는 `new Set()`은 `Set<unknown>`이다. 부르는 쪽이 빼도 되는 매개변수는 `?`로 적는다. 화면 상태 객체의 모양은 그 객체를 가진 모듈 옆에 인터페이스로 선언하고(`const COMPOSE: ComposeState`), 여러 모듈이 나눠 쓰는 모양은 [`types/state.d.ts`](../../src/limn/viewer/types/state.d.ts)에 둔다. `types/`의 전역 인터페이스는 DOM 라이브러리의 이름을 쓰지 않는다. 같은 이름의 DOM 인터페이스와 합쳐져 그 멤버를 함께 요구한다. 작성 패널의 선택이 `Selection`이 아니라 `ComposerSelection`인 까닭이다([ADR-0046](../adr/0046-viewer-endpoint-answers.md) D6). `ComposerSelection`은 PDF 위의 드래그 `PagePick`(pick의 응답이나 끊긴 채의 드래그)과 그려진 문서의 줄 선택 `LinePick`의 합집합이다. `LinePick`은 자기에게 없는 것(쪽·`frac`·`pdf_build`·`via`·`el` 등)을 `?: undefined`로 적어, 읽는 쪽은 그 필드를 없을 수 있는 값으로 읽고, 쪽이 필요한 곳은 `selection.page !== undefined`로 좁힌다([ADR-0047](../adr/0047-viewer-composer-selection.md)). 실제로 없을 수 있는 값은 가드로 거른다.
- 열린 문서의 meta `META`(`app/state.ts`)는 `Meta | null`이다. `boot()`가 문서 목록 뒤에 첫 `/api/meta`를 읽기 전에는 `null`이고(그 전의 문서 전환은 제 답으로 먼저 채운다), 한 번 채우면 다시 `null`이 되지 않는다. `setMeta`는 `Meta`만 받고, 뒤의 답(전환, 새로 고침)은 통째로 바꾼다. 빈 `Meta` 같은 자리 표시 값은 두지 않는다. 문서가 열린 뒤에만 도는 코드(그 문서를 그리는 함수, 첫 답을 받은 뒤의 `boot()`, 그린 쪽 위의 선택)는 `knownMeta()`로 읽는다. 첫 답 전에 부르면 `META`라는 이름으로 시작하는 `Error`를 던진다. 시작 순서의 잘못이기 때문이다. 스크립트가 적재될 때 등록한 리스너처럼 첫 답 전에 돌 수 있는 코드는 `META`를 읽어 좁히고, 문서가 있어야 하는 일은 그 자리에서 멈춘다. 넓은 화면의 확대는 배율을 저장하지 않고 배율 숫자는 쪽을 처음 그릴 때 쓴다(`setScale`). 좁은 화면의 확대는 `ZOOMED`를 그대로 둔다(`markZoomed`). 다시 배치는 PDF 영역이 그려져 있으면 틀(배치·패널 폭·목차)만 적용하고, 폭 맞춤과 그 뒤 단계는 쪽을 그리는 `boot()`에 맡긴다(`relayout`). 첫 답 없이 끝난 이 탭의 재빌드는 아무 말 없이 끝난다(`pollBuildOnce`). 그래서 첫 답이 늦어도 그동안 누를 수 있는 것(확대 키·휠·막대의 확대 버튼, 목차·패널 토글, 변경 보기, [메뉴], 도움말)은 오류를 내지 않고, 답이 오면 확대만 한 화면은 답이 바로 온 화면과 같다. [`test_viewer_meta_known.py`](../../src/limn/viewer/tests/test_viewer_meta_known.py)가 지킨다([ADR-0048](../adr/0048-viewer-known-meta.md) D1–D4).
- id 하나가 아닌 DOM 질의는 찾은 것의 클래스를 검사하는 `platform/dom.ts`의 도우미로 쓴다. `findElement(scope, selector, Class)`는 코드가 요소가 있다고 보는 자리에서 쓰고, 그 클래스의 요소가 없으면 선택자와 클래스를 말하는 `Error`를 던진다(`#composer .c-loc-row: no HTMLElement`). `findMaybe`는 없을 수 있는 자리(편집 중인 카드의 자리, 그려진 쪽)에서 쓰고 `null`을 준다. `findAll`은 그 클래스의 요소만 문서 순서로 준다. 최상위 이름은 브라우저 전역과 겹치지 않게 짓는다. 지은 스크립트는 고전 스크립트라 최상위 `function find`는 `window.find`(브라우저의 페이지 찾기)를 덮는다. 정적 요소를 `PageElements`에 넣으려고 페이지에 새 id를 더하지 않는다. id는 CSS·시험·에이전트 문서가 부르는 이름이다.
- 되풀이되는 가드는 공용 함수 하나로 쓴다. 이벤트의 대상은 `eventElement(event)`(`platform/dom.ts`)로 읽는다. 리스너의 매개변수는 그 요소가 그 이벤트에 주는 타입이고, DOM 라이브러리에 없는 이벤트(Safari의 `gesturestart`·`gesturechange`·`gestureend`)는 `types/globals.d.ts`가 그 타입(`SafariGestureEvent`)과 요소의 이벤트 표(`HTMLElementEventMap`)에 선언한다. 대상이 요소가 아니면(창, 문서, 글자 노드) `null`이고, 대상 둘레의 컨트롤을 찾는 처리기는 거기서 아무것도 찾지 못한다. `dataset`·`hidden`처럼 HTML 요소의 것을 읽을 때는 찾은 요소를 `instanceof HTMLElement`로 한 번 더 좁힌다. 그려진 Markdown처럼 수식의 SVG·MathML 요소가 섞이는 트리에서는 `instanceof HTMLElement`가 그 요소를 빠뜨리므로, `Element`로 두고 `data-*`는 `getAttribute`로 읽는다. 둘레에서 가장 가까운 요소는 `findClosest(element, selector, Class)`가, 이벤트 대상에서는 `eventClosest(event, selector, Class)`가 찾고, 가장 가까운 것이 그 클래스일 때만 준다(아이콘 `<svg>`를 누른 클릭도 그 둘레의 버튼을 찾는다). 포커스를 가진 요소는 `focusedElement()`로 읽는다. HTML 요소일 때만 그 요소이고, 없거나 다른 요소(SVG 요소)면 `null`이다. 컨트롤이 지금 꺼졌는지는 `isDisabled(element)`가 본다. `disabled`가 없는 요소(링크, `span`)는 꺼지지 않은 것이다. 서버가 빼거나 `null`로 보낼 수 있는 필드로 표를 찾을 때는 `tableEntry(table, key)`(`platform/tables.ts`)를 쓴다. 키가 없으면 표에 없는 키처럼 아무것도 돌려주지 않으므로, 부르는 쪽의 대체 값이 두 경우를 함께 맡는다. 범위 사다리와 발췌는 파일과 두 끝 줄이 있는 소유자(`LineOwner`)에만 그리고, `onLines(owner)`(`composer/view-levels.ts`)가 그것을 가린다. 응답이 거절의 본문(`error` 필드가 있는 객체)인지는 `isRefusal(data)`(`platform/api.ts`)로 가린다. 200으로 오는 pick의 거절과 기다린 거절이 그렇다. 코드 밖에서 온 값을 필드로 읽을 때는 `isRecord(value)`(`platform/tables.ts`)로 먼저 객체인지 본다. `api()`가 던지는 거절(상태와 본문을 실은 `Error`, `apiError`)은 `isApiError(error)`(`platform/api.ts`)로 좁혀 `status`·`data`를 읽는다.
- 클래스의 필드는 선언한다. 생성자가 채우는 필드는 `declare text: string;`으로 적어, 지은 파일에 필드 정의가 생기지 않게 한다.
- 함수 객체에 속성을 붙여 상태를 두지 않는다(`f.held=true`). 같은 일은 모듈의 `let` 변수로 한다.
- `catch(e)`의 `e`는 `unknown`이다. 속성을 읽을 때는 `e instanceof Error`로, `api()`의 거절은 위의 `isApiError`로 좁힌다.

### 모듈 경계

모듈의 import 그래프는 [`tools/check_viewer_boundaries.mjs`](../../tools/check_viewer_boundaries.mjs)가 읽는다. 백엔드의 `tools/check_boundaries.py`와 같은 생각이다([architecture.md](architecture.md) §의존 방향). 모듈마다 **기능**(무엇을 위한 코드인가)과 **역할**(그 안에서 무엇을 하는가)이 있고, 자리가 둘을 말한다.

| 자리 | 기능 | 역할 |
| --- | --- | --- |
| `js/<기능>/<역할>.ts`, `js/<기능>/<역할>-<주제>.ts` | 그 폴더 | 이름의 첫 낱말 |
| `js/platform/<이름>.ts` | `platform`(공용 장치) | `lib` |
| `js/main.ts` | `entry` | `main` |

기능은 아래에서 위로 `platform`(마크업·말·요청·설정·알림·설명 상자, 그 장치들이 비교하는 닫힌 값 표), `app`(공유 상태 `app/state.ts`, 나머지 닫힌 값 표 `app/rules-tables.ts`, 서버 레코드를 값으로 읽는 순수 함수 `app/rules-pins.ts`, 저장된 시각을 화면의 말로 읽는 `app/rules-time.ts`, 사람에 관한 사실 `app/state-people.ts`·`app/view-people.ts`), `layout`(틀: 폭, 패널과 시트, 그 손짓), `documents`(열린 문서와 그 meta·빌드, 상태 줄, 전환과 새로 고침), `pdf`(PDF의 쪽: 열기·그리기·확대·목차·쪽 목록·검색·고르기), `markdown`, `text`, `revisions`(변경 보기), `split`(나란히 보기의 옆 칸), `composer`(고른 자리에서 핀 만들기), `pins`(핀 목록과 카드, 스레드, 동작), `verdict`(판정 핀과 판정 패널), `offline`(끊긴 채 보기와 핀 쌓기), `entry`다. 역할은 `rules`(값을 받아 값을 내는 순수 판단, DOM·요청·자기 상태 없음), `state`(모듈 상태와 그 변경 함수), `api`(서버 요청과 답 읽기), `view`(DOM 그리기), `input`(포인터·키·손짓), `flow`(기능 안의 단계), `lib`, `main`이다.

`cycle`·`feature-dependency`·`platform-isolation`·`role`은 불변식이다. 위반이 하나라도 있으면 표 자체의 실수처럼 검사가 바로 실패하고, 메시지는 규칙과 가져오는 모듈, 가져온 모듈을 말한다.

- `cycle`: import가 모듈의 순환을 닫는다. 같은 기능 안에서도 순환 import를 허용하지 않는다. 열기·그리기·검색은 같은 PDF 상태(`pdf/state-vector.ts`)를 읽고, 목차를 다 읽은 흐름(`pdf/flow-outline.ts`)이 목차와 쪽 목록을 함께 갱신한다.
- `feature-dependency`: 다른 기능의 모듈을 가져오는데 그 방향이 `ALLOWED`에 없다. `ALLOWED`는 방향마다 업무상의 이유를 적고, 모든 기능은 `platform`과 `app`을 가져올 수 있으며, 나열한 방향끼리는 순환이 없어야 한다. 새 방향은 diff에 새 줄로 보인다.
- `platform-isolation`: 공용 모듈이 기능의 모듈을 가져오거나, 다른 공용 모듈을 거쳐 닿는다.
- `role`: `rules`가 제 기능의 `rules`와 `platform` 밖을 가져오거나, `state`·`api`가 제 기능·`app`·`platform`의 `rules`·`state` 밖을 가져오거나, 누구든 입구를 가져온다.

**공용 장치의 이음매.** 공용 장치(`platform`)는 기능을 모른다. 알림이 상태 줄을 다시 그리고 맨 위 메시지를 묻는 일, 패널이 열렸는지 읽고 핀 목록에 줄을 놓는 일, 메시지의 동작 뒤 포커스를 판정 줄이나 읽는 자리로 돌려주는 일, 작성 패널의 저장 버튼 이름을 읽는 일, 요청(`api()`)이 끊긴 채 보관한 답을 쓰는 일은 기능의 일이다. 그래서 공용 모듈은 그 자리마다 이음매를 둔다. 받을 모양을 인터페이스로 적고(`NoticeStatusLine`·`NoticePanel`·`NoticeFocus`·`NoticeComposer`는 `platform/notices.ts`, `RequestFallback`은 `platform/api.ts`), 그것을 받는 등록 함수(`setNoticeStatusLine()` 등)와 꺼내는 함수를 둔다. 이음매는 필요 하나에 하나이고, 범용 이벤트 버스는 두지 않는다. 세 기능 이상이 같은 순간을 기다릴 때만 처리 함수의 목록을 두며, 그때 부르는 순서는 등록 순서다.

**문서의 이음매.** 문서(`documents`)는 어느 문서가 열려 있고 언제 그려지고, 보기가 저장되고, 떠나고, 새로 고쳐지는지를 정한다. 그 문서를 쪽으로 그리고 크기를 맞추는 일, 목차·쪽 목록·검색, 원문에서 그리는 문서의 줄, 변경 보기, 그 문서 위의 초안과 수정, 핀과 그 알림, 쪽을 다시 그리는 동안 판정 줄을 붙잡는 일, 끊긴 동안 쌓인 핀, 옆 칸의 다시 그리기와 주소의 옆 칸 문서, 쪽 위의 번역 짝 자리는 위의 기능(`pdf`·`markdown`·`revisions`·`composer`·`pins`·`verdict`·`offline`·`split`)의 일이다. 문서는 그 기능을 가져오지 않고 `documents/state-seams.ts`의 이음매로 부른다. 쪽(`PageSurface`), 목차·쪽 목록·검색(`PageNavigation`), 원문에서 그리는 문서(`MarkdownSurface`, 텍스트 문서도 같은 장치로 그린다), 변경 보기(`ChangesView`), 작성 중인 일(`DocumentWork`: 초안 맡기기·되살리기, 다시 놓기·선택 끝내기, 수정 카드와 답글), 핀(`DocumentPins`), 알림과 핀 링크(`PinNotifications`), 판정 줄 붙잡기(`VerdictHold`), 쌓인 핀(`OfflineQueue`), 옆 칸(`SplitPane`: 가벼운 폴링이 문서들의 빌드와 원문 시각을 적은 뒤, 문서 링크를 다시 그린 뒤, 주소를 쓸 때 옆 칸이 보이는 문서, 주소가 바뀌어 주 칸이 따라가기 전), 번역 짝 자리(`PairPlaces`: 짝 자리를 물을 읽는 점과 그 깊이, 답의 자리를 그 깊이로 가져오는 스크롤, 도착한 자리의 상자 깜빡임)가 그것이다. 각 이음매는 문서가 기능을 부르던 자리마다 멤버를 하나씩 두고, 문서는 그 멤버를 그 자리에서 부른다. 전환·다시 그리기·새로 고침은 그 사이사이에 문서 자신의 일(보기 저장, 메타, 탭)과 조건, 답에 따른 갈림, 기다림이 끼어 있어 한 순간이 아니다. 그래서 처리 함수의 목록 대신 이름 붙은 멤버로 둔다. 부팅(`boot()`)은 모든 기능을 차례로 부르는 시작 배선이므로 입구에 있다.

**틀의 이음매.** 틀(`layout`)도 그 위 기능을 모른다. 다시 배치(`relayout()`)는 제 단계 사이사이에 기능의 일을 부른다. 배치가 바뀌면 핀 목록을 다시 그리고, 폭을 정한 뒤 옆 칸이 문서 영역의 제 몫을 잡고, 그다음 쪽을 남은 폭에 맞추고, 읽던 자리를 되돌린 뒤 Markdown 화면의 읽는 자리를 지키고, 선택을 쥔 동안 작성 패널을 다시 그리고, 막대를 붙인 뒤 절 표시줄을, 입력 칸을 보이게 한 뒤 막대의 글자를 맞춘다. 그래서 `layout/flow.ts`가 처리 함수의 목록 `onRelayout()`을 둔다. 받는 모양 `RelayoutListener`는 단계마다 고를 수 있는 함수 하나씩(`layoutChanged`·`areaShared`·`widthsApplied`·`anchorRestored`·`selectionHeld`·`barStuck`·`fieldKeptInView`)이고, 틀은 그 단계에 이르면 등록 순서대로 그 단계의 함수를 부른다. 핀 목록을 다시 그리는 조건(배치가 바뀌고 문서가 열려 있음)과 작성 패널의 조건(선택이 있음)은 틀이 그대로 본다. 입구는 각 기능의 처리 함수를 그 기능의 첫 단계 순서로, 곧 핀 목록·옆 칸·쪽·Markdown 화면·작성 패널 순으로 등록한다. 처리 함수마다 첫 단계가 다르다. 틀이 그 밖에 기능에 묻거나 시키는 일(상태 줄의 자리, 변경 보기 다시 그리기, 검토 대기 수, 빌드 오류 칩, 판정 줄 붙이기, 확대 줄, 막대의 글자, 검색이 열렸는지, 주소의 문서 해시)은 이음매 하나 `setFrameHost()`(`FrameHost`)가 받는다. 변경 보기의 두 그리기는 예전의 조건(비교 대상이 있음, 커밋 행이 있음)을 입구가 등록한 함수 안에 그대로 둔다.

**읽는 표면의 이음매.** 쪽 표면(`pdf`)은 문서를 쪽으로 그리고, 크기를 맞추고, 쪽 위의 선택을 받고, 한 쪽으로 간다. 쪽 위 핀의 표시와 배지, 판정 줄과 이유 칸, 선택을 받는 작성 패널, 원문에서 그리는 문서, 쪽으로 가며 떠나는 변경 보기는 위의 기능(`pins`·`verdict`·`composer`·`markdown`·`revisions`)의 일이다. 쪽 표면은 그 기능을 가져오지 않고 `pdf/state-seams.ts`의 이음매로 부른다: 핀 표시(`PageMarks`), 쪽의 판정(`PageVerdicts`), 선택을 받는 작성 패널(`PageSelection`), 원문에서 그리는 문서(`PageMarkdown`), 변경 보기(`PageChanges`). 쪽을 다 그린 뒤 부르는 기능은 핀 하나뿐이고, 크기를 바꾼 뒤 연달아 부르는 기능도 핀과 판정 둘뿐이며, 그 사이사이에 쪽 표면 자신의 일이 있으므로 처리 함수의 목록 대신 이름 붙은 멤버로 둔다. 원문에서 그리는 표면(`markdown`)도 같다. 텍스트 문서는 이 표면의 줄 장치로 그리므로 텍스트 표면(`text`)이 제 보기와 사다리를 등록하고(`TextSurface`), 줄을 고르면 채우는 작성 패널과 판정 줄(`LinePick`), 줄 위의 핀 표시(`LineMarks`)는 `markdown/state-seams.ts`의 이음매로 부른다. 두 표면이 함께 쓰는 원문 줄과 안내(`srcLines`·`textNotice` 등)는 아래 표면인 `markdown`에 있다.

**작성 패널과 핀 목록의 이음매.** 작성 패널(`composer`)은 판정·핀 목록·끊긴 동안의 대기열을 모르고, 핀 목록(`pins`)은 판정을 모른다. 작성 패널이 판정 줄을 그리고 판정이 실린 저장을 다르게 하는 일(그림 문서의 그림 몸체와 이름, 판정의 [되돌리기], 거둬진 판정의 알림), 저장 뒤 핀 목록을 다시 읽고 저장한 핀을 거두는 일, 연결이 끊긴 채 고른 자리와 저장을 대기열에 두고 저장에 키를 붙이는 일, 같은 글 도구를 쓰는 수정 카드와 답글 칸을 다시 그리는 일은 위 기능의 일이다. 그래서 `composer/state-seams.ts`가 이음매 넷을 둔다. 판정(`ComposerVerdict`), 핀 목록(`ComposerPins`), 대기열(`ComposerQueue`), 수정 카드와 답글(`PinFields`)이다. 핀 목록이 판정만 더하는 것(카드와 결과 행의 판정 배지·대상 그림·지난 판정 표시, 같은 쪽 대상의 겹침 빼기, 쪽 아래 판정 줄 그리기와 그 줄이 보여 주는 핀, 그 줄로 가기)은 `pins/state-seams.ts`의 이음매 하나 `PinVerdicts`가 받는다. 여러 기능이 함께 쓰는 것은 아래 자리에 있다. `@` 목록(`composer/input-mentions.ts`)은 작성 패널·수정 카드·답글이 함께 쓰므로 작성 패널에, 글 칸 높이와 수정 카드의 메모 칸, 열린 인용 줄(`composer/view-text.ts`)도 작성 패널에, Tab 멈춤 판정(`TABBABLE`·`isTabStop`)은 공용 `platform/dom.ts`에, 목록의 가장 큰 핀 번호(`topPinId`)는 그 목록이 있는 `app/state.ts`에 있다.

문서 탭과 업데이트 알림은 입구가 등록한 문서 전환 함수(`setDocumentNavigation`)를 호출한다. 판정 패널과 사유 입력에서 판정 줄을 다시 그릴 때도 입구에서 연결한 `setVerdictLineRenderer`의 함수를 쓴다.

입구(`js/main.ts`)가 이음매마다 한 번(처리 함수의 목록은 처리 함수마다 한 번), 맨 위 코드에서 `boot()`보다 먼저 등록한다. 스크립트가 적재되는 동안 도는 코드는 이음매에 닿지 않으므로 등록 전에 불리는 이음매는 없다. 등록하지 않은 이음매를 부르면 이음매 이름을 말하는 예외가 난다. 아무 일도 하지 않고 넘어가는 기본값은 없다. 공용 코드는 등록된 함수를, 기능 함수를 직접 부르던 자리에서 같은 인자와 같은 순서로, 동기로 부른다. [`test_viewer_platform_seams.py`](../../src/limn/viewer/tests/test_viewer_platform_seams.py)가 원본에서 이음매를 찾아 입구가 모두를 한 번씩 `boot()` 전에 등록하는지, 등록 전 호출이 이름을 말하며 실패하는지, 공용 함수와 틀의 함수가 입구의 실제 등록을 거쳐 기능 함수를 같은 자리·인자·순서로 부르는지, 다시 배치의 처리 함수가 첫 단계 순서로 등록되었는지 본다. 문서의 함수는 [`test_viewer_documents_seams.py`](../../src/limn/viewer/tests/test_viewer_documents_seams.py)가, 읽는 표면의 함수는 [`test_viewer_surface_seams.py`](../../src/limn/viewer/tests/test_viewer_surface_seams.py)가, 작성 패널과 핀 목록의 함수는 [`test_viewer_composer_pins_seams.py`](../../src/limn/viewer/tests/test_viewer_composer_pins_seams.py)가 같은 방법으로 본다.

표 자체의 실수(모르는 기능·역할, 이유 없는 방향, 한 쌍의 두 방향, `ALLOWED`의 순환)와 자리가 없는 모듈(`js/`에 바로 놓였거나 더 깊은 폴더에 있거나 위 표의 자리가 아닌 것)은 검사를 바로 실패시킨다. 규칙과 표는 `tools/tests/viewer_checks.test.mjs`(`npm test`)가 제 사례로 지킨다. 같은 파일이 ESLint의 지역 규칙(`limn/no-jsdoc-type`·`no-imported-state-write`)도 보고, 이름과 주석의 지역 규칙(`limn/plain-names`·`no-history-comment`)은 `tools/tests/viewer_naming.test.mjs`가 제 사례로 지킨다. 검사는 모듈의 import 그래프를 타입을 걷은 글에서 읽으므로 `import type`은 그래프에 들지 않는다.

### 이름과 주석

이름은 온전한 낱말이고, 주석은 코드가 지금 무엇을 왜 하는지만 쓴다. 약어(`pvPress`의 `pv`, `mdcRow`, `c`, `el`)는 읽는 사람이 앞뒤 코드를 뒤져 풀어야 하고, 릴리스 번호·이슈 번호·QA 날짜가 든 주석은 지금의 코드가 아니라 고친 경위를 말한다. 경위는 PR과 CHANGELOG에 있고, 현재 규칙은 이 Handbook과 [ADR](../adr/index.md) 번호가 가리킨다. 두 규칙은 ESLint 지역 규칙이고, 다른 규칙과 같이 줄기만 하는 기준선에 든다(§타입 검사). 모든 모듈의 수가 0이라 기준선에는 이 두 규칙의 항목이 없고, 새 코드는 하나도 더하지 못한다([ADR-0044](../adr/0044-viewer-name-and-comment-gates.md)).

- **`limn/plain-names`.** 선언한 이름을 낱말로 나눠(camelCase, PascalCase, UPPER_SNAKE, 숫자: `pvPress`는 `pv`·`press`, `PV_BUSY`는 `pv`·`busy`, `h264`는 `h`·`264`) 낱말마다 본다. 세 글자 이상이면 온전한 낱말이고, 두 글자 이하는 허용 목록에 있는 것만 통과한다. 약어 목록의 낱말(`sel`·`msg`·`btn`·`vec`·`mdc` 등)은 길이와 상관없이 거절한다. 숫자만의 낱말은 보지 않는다. 낱말 하나만 걸려도 이름 하나가 한 번 걸리고, 메시지는 걸린 낱말과 이유를 말한다. 세는 선언은 변수·함수·매개변수(구조 분해 포함)·클래스·타입 별칭·인터페이스·타입 매개변수·`catch` 매개변수, 그리고 import가 새로 짓는 이름(`as` 별칭, 기본·네임스페이스 import)이다. 한 선언은 사용처가 몇이든 한 번만 센다. 사용처, 속성 이름, 객체 키, 별칭 없는 import(그 이름은 내보낸 모듈의 선언에서 센다)와 서버의 JSON 필드를 옮겨 적은 `.d.ts`의 선언은 세지 않는다. `i`·`j`·`k`는 `for` 반복문의 머리에서 선언한 이름 전체일 때만 통과한다. 콜백의 `(row, i) =>`는 `index`로 쓴다.
- **낱말 목록.** 두 목록은 [`tools/viewer-names.json`](../../tools/viewer-names.json) 하나에 있다. `english`는 두 글자짜리 일반 영어 낱말(`to`·`of`·`is`·`ok` 등), `allow`는 영어 낱말이 아닌 짧은 말과 단위(`id`·`ui`·`px`·`ms`·`db`·`en`·`ko`·`io`·`x`·`y`·`i18n`)이고 항목마다 이유를 한 줄로 단다. `deny`는 약어와 풀어 쓸 낱말이다. 복수형은 따로 적는다(`msgs`). 이 목록이 이름의 유일한 예외라서 항목을 더하는 것은 diff에 보이는 리뷰 대상이다. 세 글자 약어 가운데 `IME`·`PDF`·`URL`·`DOM`처럼 실제 두문자어이거나 `err`·`off`처럼 약어인지 가를 수 없는 것은 목록에 넣지 않는다. 목록에 들어가려면 코드에서 한 가지로만 읽히는 약어여야 한다.
- **`limn/no-history-comment`.** 주석에 릴리스 번호(`0.4.34`), 이슈·PR 번호(`#418`, `issue #12`, `PR #11 review`), 날짜 도장(`YYYY-MM-DD` 모양)이 있으면 그 주석을 한 번 센다(번호가 몇 개든 한 번이다). Handbook 절(`docs/handbook/viewer.md §패널 정리`)과 ADR 번호(`ADR-0042 D1`)는 지금 규칙을 가리키므로 쓴다. 따옴표 안의 예(`'#12 deleted pin'`, `'MM-DD HH:MM'`), IPv4 주소(`127.0.0.1`), 명세 뒤의 번호(`WCAG 3.2.2`·`§1.2.3`), URL과 `@version` 뒤의 번호, `#bar1`·`#fff`·`&#169;` 같은 번호가 아닌 모양은 세지 않는다. 이어진 `//` 줄은 따옴표가 줄을 넘어 이어지는 것까지 읽되 줄마다 센다.
- **잡지 못하는 것.** 규칙은 글자 모양만 본다. "예전에는 …였다"처럼 번호 없는 이력 서술, 목록에 없는 세 글자 약어, 이름과 주석이 코드와 맞는지는 리뷰가 본다. 번호가 아닌데 모양이 같은 글(`#333` 색 코드)은 따옴표에 넣어 쓴다.

## 조작 한눈에

운영자가 공저자에게 안내할 조작 요약이다. 규칙과 근거는 오른쪽 열의 절에 있다.

### 데스크톱

| 동작 | 방법 | 자세히 |
| --- | --- | --- |
| 위치 고르기 | PDF 위를 드래그한다. 글자 강조나 영역 상자가 저장이나 취소 때까지 남고, 다시 드래그해도 쓰던 메모는 지워지지 않는다. LaTeX·Typst 문서에서는 인용문을 펼치거나 원고 범위를 직접 바꾸면 해당 줄의 위치를 보여 준다(§패널 정리). 상자 밖의 PDF를 짧게 누르면(클릭) 선택이 취소된다. [취소]·Esc와 같다. 상자의 표시는 상자 왼쪽 바깥 위(자리가 없으면 안쪽 왼쪽 위 모서리)에 붙는 파란 `+` 배지이고, 이름 '새 핀'은 화면 낭독기가 읽는다. 상자 위에 뜨던 이름표는 바로 윗줄 글자를 가렸다 | §패널 정리 |
| 범위 맞추기 | 범위 설명 줄(`범위 L5-L6 · 2줄`) 아래의 범위 사다리 한 줄(드래그한 줄 / 문단 / 환경 이름 · 줄 수, 칸이 둘 이상일 때만)로 고르고, 원문 발췌에서 흐린 윗줄·아랫줄(`+`)을 누르면 그 줄까지 넓어지고 띠의 첫 줄·끝 줄 `−`를 누르면 그 줄이 빠진다. 키보드로는 Tab으로 가서 Enter. 다섯 줄이 넘는 띠는 접혀 있고 [원문 펼치기]로 연다 | §패널 정리 |
| 저장 | 마우스로 드래그하면 상자 바로 아래 메모 팝오버의 [핀 저장]이나 ⌘↵ / Ctrl+Enter(한글 조합을 끝내는 키는 무시, §조합을 끝내는 키)다. 그동안 패널은 핀 목록을 그대로 보인다. 팝오버의 [자세히]는 패널의 작성 칸으로 넘어가고, 거기서는 패널 바닥의 [핀 저장]이나 같은 키로 저장한다. 새 핀의 마크 옆 칩 `저장됨 [되돌리기]`로 6초 동안 되돌린다. 저장이 실패하면 메모는 그대로 남는다. 작성 패널에서는 저장 줄 바로 위에 배너가 뜨고 버튼이 [다시 저장]이 되며, 메모 팝오버에서는 메모 칸 바로 아래에 까닭이 나온다 | §패널 정리, §알림 자리 |
| 수정 | 카드의 메모나 [수정]을 눌러 메모와 범위를 고친다. [위치 다시 잡기]로 PDF에서 새 위치를 지정한다. 열린 핀이면 쪽 위의 번호 배지를 끌어 바로 위치를 다시 잡아도 된다(§위치 다시 잡기의 지름길) | §패널 정리, §위치 다시 잡기의 지름길 |
| 제안 수정 | 종류 줄 끝의 [제안 수정]을 켜면 그 아래 칸에 지금 범위의 원문이 채워진다. 바꿀 글로 고쳐 저장하면 에이전트가 그 글을 그 줄들에 넣는다. 명백한 오타·문장 오류만 최소로 고쳐 알리고, 뜻이 걸린 문제는 넣기 전에 묻는다. 고치기 전에는 범위를 바꾸면 칸도 따라오고, 고친 뒤에는 `범위가 바뀌었습니다 · [원문 다시 불러오기]`가 뜬다. 카드는 `제안 수정` 배지와 줄 diff를 보이고, [수정]에서 고치거나 스위치를 꺼 지운다 | §제안 수정 |
| 판정 | 문서에 판정 낱말이 있으면 작성 패널(마우스로 골랐으면 [자세히]로 연다)의 메모 칸 아래 `판정 바로 저장 [채택] [보류] [삭제]`의 낱말 하나를 누르면 지금 선택과 메모가 그 판정의 핀이 된다(그림 문서에서는 고른 요소의 그림 전체). 그림 문서·보기 전용 PDF는 쪽 아래 줄의 낱말로 그 쪽 전체에 판정한다. 읽는 자리의 쪽 줄이 PDF 영역 바닥에 떠서 그 그림을 말하고, 키 `1`·`2`·`3`…이 그 줄의 낱말을 차례로 누른다. 지금 판정의 낱말은 눌려 있고, 내 열린 판정이면 다시 누를 때 거둔다. 판정한 뒤 줄 위 팝오버(키로 저장했으면 바로 열리고, 클릭했으면 `이유 추가`)에 이유를 쓰고 Enter를 누르면 메모로 붙는다. 위험 색 낱말은 두 번 누른다 | §판정 핀 |
| 질문 · 답글 | 저장 전에 메모 팝오버의 [질문]을 켜거나 작성 패널의 `[수정 요청 \| 질문]`에서 고른다. 카드의 [답글]로 스레드에 쓰고(⌘/Ctrl+Enter), `@`로 사람을 부른다. 사람이 담당인 핀은 에이전트가 건너뛰고, 불린 사람은 목록 도구 줄의 [나를 부른 핀 N]으로 모아 본다 | §스레드와 검토, §@태그, §담당 |
| 검토 대기 | 카드의 [변경 보기]로 바뀐 낱말을 카드 안에서 본 뒤 [확인]을 누르거나(변경사항 탭의 안내 줄에도 있다) [답글]에 무엇이 틀렸는지 적는다. 사람이 단 답글은 핀을 다시 열어 에이전트에게 보내고, 사람을 @태그하면 대화로 남는다. 답글 칸 아래 한 줄이 결과를 미리 알려 준다 | §스레드와 검토, §변경 보기 |
| 완료 · 삭제 | 완료·확인·삭제 모두 카드가 있던 자리에 남는 줄의 [되돌리기]로 되돌린다. 확인은 그 줄이 사라질 때(6초) 보낸다. 닫힌 핀은 `완료 N` 구획(기본 접힘)에서 [답글]로 다시 연다. 삭제한 핀은 휴지통에 30일 있고 [되살리기]로 되살린다. 다른 사람이 내 핀을 지우면 상태 줄에 '#N 을 〈이름〉 가 삭제함 [되살리기]'가 뜨고 [핀 N]에 빨간 점이 붙는다 | §목록 구획, §휴지통, §알림 자리 |
| 핀 찾기 | 목록 도구 줄의 돋보기나 키 `/`(입력 칸 밖에서)로 찾기 칸을 열고 메모·답글·인용한 원문·작성자의 낱말이나 핀 번호를 적는다. 세 탭이 찾은 핀만 보이고 탭의 수가 찾은 수가 된다. Enter는 첫 결과로 가고, Esc나 [찾기 닫기]가 찾기를 지우고 목록을 되돌린다 | §핀 찾기 |
| 완료 결과 모아 읽기 | 완료 목록 도구 줄의 [결과로 읽기]를 누르면 완료한 핀마다 요청 전체, 에이전트의 설명, 참조와 바뀐 줄이 펼쳐진 줄로 바뀐다. 다시 누르거나 구획을 접거나 그 안에서 Esc를 누르면 돌아온다. [모든 문서]를 켜면 모든 문서의 완료 핀이다 | §보관함 |
| 마크 배지 | PDF 위 초록 번호 배지를 누르면 접힌 목록은 그대로 두고 메모를 미리 보여 준다. 목록이 열려 있으면 그 카드로 스크롤하고 선택한 카드 전체에 주 색을 옅게 입힌다(`.cur`). 카드 바탕은 1.2초 동안 강조색으로 물들었다가 돌아온다(`.flash`). 배지는 이름이 있는 실제 버튼이고 Tab으로 이동한 뒤 Enter·Space로 같은 동작을 한다. 시트·상태 줄 밑의 배지도 Tab이 차례대로 머물며 쪽을 스크롤해 덮개 밖으로 데려온다. 어떤 스크롤로도 덮개 밖에 보일 수 없는 배지(겹친 패널 밑 등)만 건너뛴다. **배지는 그 핀의 위치를 다시 잡는 손잡이이기도 하다.** 누름이 8px(`TAP_SLOP`) 안이면 위의 클릭이고, 넘으면 그 핀의 [위치 다시 잡기]가 시작한다 — 마우스는 모드 없이 바로, 터치는 그 핀의 모드 안에서만이다(§위치 다시 잡기의 지름길). 새 선택은 만들지 않는다. 배지 밖의 마크 상자를 끌면 평소처럼 새 위치를 고른다 | §모바일 레이아웃, §위치 다시 잡기의 지름길 |
| 카드의 [보기] | 그 핀의 마크(조각이 여럿이면 첫 조각, §핀 마크의 조각)를 화면 위에서 30% 지점에 맞추고 테두리를 잠깐 반짝인다. 점선 테두리(`.est`)는 좌표가 추정치라는 뜻이다. 그림 핀의 마크는 서버가 읽을 때 찾은 요소 자리(`mark`·`mark_page`)에 실선으로 그린다. 요소를 잃은 핀(`el_sync` `lost`)의 마크는 핀을 찍은 자리에 경고색 점선(`.est`)으로 남고, 카드에 `요소 잃음`이 붙는다. 요소가 다른 쪽으로 옮겨 가면 마크와 카드의 쪽 표시도 그 쪽이다 | [build-sync.md](build-sync.md) §위치 추정 |
| 핀 표시 숨기기 | 키 `H`(입력 칸·대화상자·변경 보기 밖에서)나 [보기]의 `핀 표시` 스위치가 쪽 위의 핀 표시(마크와 배지, Markdown·텍스트 문서는 줄 바탕과 배지)를 숨기고 다시 보인다. `H`를 누르고 있으면 누르는 동안만 바뀐다. 숨긴 동안 상태 줄에 `핀 표시를 숨겼습니다 [다시 보이기]`가 선다. 핀과 카드는 그대로이고 아무것도 보내지 않는다 | §핀 표시 숨기기 |
| PDF 재빌드 | 누른 즉시 돌아오고, 진행 칩이 단계와 경과 시간을 보인다. 단계는 원고 복사 중 → LaTeX 컴파일 중 → 쪽 그리는 중이고, `--git-pull`이면 맨 앞에 원격 main 당겨오는 중이 붙는다. 다른 사람이 누른 빌드도 같은 칩에 보이고, `--git-pull`이면 완료 알림에 pull 결과가 한 줄 붙는다 | [build-sync.md](build-sync.md) §비동기 재빌드 |
| PDF 내려받기 | [문서]의 `PDF 내려받기` 행이 지금 화면 빌드(`pages_build`)의 PDF를 브라우저 다운로드로 저장한다. 파일 이름은 문서 이름 + `.pdf`다(여러 문서면 보고 있는 문서의 이름). LaTeX 문서·보기 전용 PDF·그림 문서 모두 된다. 변경 보기를 연 채여도 받는 것은 원고의 빌드이고 비교 PDF가 아니다. 화면에 빌드가 없으면 행이 꺼진다. 눌러도 화면은 그대로이고 [메뉴]만 닫힌다 | §모바일 레이아웃, [api.md](api.md) §화면·PDF·정적 파일 |
| 처리 중 배지 | 에이전트가 claim한 핀에 호박색 점과 배지가 뜬다. 뷰어에서 claim을 걸 수는 없고 [풀기]로 표시만 지운다 | §상태 표현 |
| 테마 | [설정]의 테마 분절 `[시스템 | 밝게 | 어둡게]`에서 고른다. 모든 레이아웃이 같다. 설정은 브라우저에 저장된다 | — |
| 분절 키보드 | 하나를 고르는 분절(종류·담당·범위 사다리·테마·언어·보기·`[이전 \| 지금]`)은 분절 전체가 Tab 한 자리다. Tab은 고른 칸으로 들어가고 다음 Tab은 분절을 떠난다. 안에서 ←/→(↑/↓)가 초점을 옮기며 그 칸을 바로 고르고, 끝에서 반대 끝으로 돈다. Home/End는 양 끝이다. 끈 칸은 건너뛴다. 이미 고른 칸에 닿은 키는 초점만 옮긴다. 고르는 순간 페이지나 보기가 바뀌는 언어와 휴대폰 이동 시트의 `[원고 \| 변경사항]`은 키가 초점만 옮기고 Enter·Space가 고른다 | §컴포넌트 |
| 폭 · 확대 | 쪽은 지면 크기에 비례해 그려진다. 한 단 그림은 두 단 그림의 절반 폭이다. 세로 쪽 원고에 섞인 가로 쪽은 세로 쪽과 같은 폭으로 그려진다. [↔](Ctrl/⌘ 0)은 가장 넓은 쪽을 화면 폭에 맞추고, 저장된 폭이 없는 첫 방문에서 쪽이 화면보다 넓으면 저절로 맞춘다. [↔] 앞의 배율 버튼은 지금 배율(`89%`)을 보이고, 누르면 인쇄한 지면 크기(100%)가 되어 눌린 모양으로 `100%`를 보인다. 그림 문서는 저장된 배율이 없고 흔한 쪽이 화면에 들어가면 이 크기로 열린다. 배율 %는 지면 크기에 대한 비다. 확대·축소는 PDF 위 Ctrl/⌘+휠·트랙패드 핀치, Ctrl/⌘ + `=`·`−`, [＋]·[−]이고 PDF 쪽만 커진다 | §PDF 영역 전용 확대 |
| 선명도 | 쪽은 PDF.js 벡터로 그린다. 처음 몇 백 ms는 PNG가 먼저 보이고, 벡터로 못 그리면 'PNG 보기' 칩이 뜬다 | §벡터 렌더링 |
| 스크롤 키 | PgUp/PgDn·Space·↑/↓·Home/End가 화면의 문서를 굴린다. 문서를 막 연 때와 문서 탭·보기 버튼을 누른 뒤에도 같다 | §문서의 스크롤 키 |
| 패널 폭 | 본문과 패널 사이 손잡이를 끈다. 한 번 누르면 접히고, 포커스한 뒤 ←/→로 폭을 조절하거나 Space로 전환한다 | §패널 폭과 시트 높이 |
| 본문 검색 | 문서 헤더 오른쪽의 검색 칸에 글자를 치거나 ⌘F(Apple 기기가 아니면 Ctrl+F)를 누른다. 찾은 곳마다 쪽 위에 노란 상자가, 지금 결과에는 주황 상자가 그려지고 칸에 `3/12`처럼 수가 뜬다. Enter와 [다음 결과]는 다음, Shift+Enter와 [이전 결과]는 이전으로 가고 끝에서 돈다. Esc나 [검색 닫기]가 검색을 비우고 초점을 원래 자리로 돌려준다. 한 줄 안의 글자만 찾는다. 줄이 바뀌는 곳에 걸친 말과 그림 속 글자는 찾지 못한다 | §본문 검색 |
| 쪽 이동 | 본문 위 절 표시줄 오른쪽의 `3 / 7쪽 ⌄`를 누르면 쪽 목록이 열린다(`#page-pop`). 맨 위에 쪽 번호 칸이 있고, 그 아래가 쪽마다 한 줄이다. 줄에는 `N쪽`과 그 쪽에서 시작하는 장 이름(`1 Introduction · 2 Related work`)이 있고, 시작하는 장이 없는 쪽은 이어지는 장을 `… 8 Conclusion`으로 적는다. 그림 문서는 장 이름 대신 그림의 제목을 적는다. 지금 쪽에 체크가 붙고, 목록은 지금 쪽이 가운데 보이게 열린다(최대 480px, 넘치면 목록 안에서 스크롤). 줄을 고르면 확인 없이 바로 그 쪽으로 간다. 번호 칸에 숫자를 넣고 Enter를 눌러도 된다(범위 밖은 1…N으로 맞춘다). 그림 문서의 그림 쪽에서는 그림 위끝에 도착하고, 같은 쪽을 한 번 더 고르면 쪽 맨 위로 간다. Esc나 바깥 누르기로 닫힌다. | §쪽 목록, §그림 쪽 도착 |
| 문서 전환 | PDF 위 문서 링크를 누른다. 링크가 줄에 다 들어가지 않으면 마지막 링크 뒤의 `[+N ▾]`(자리가 더 모자라면 지금 문서 이름이나 아이콘의 고르개)를 눌러 모든 문서 목록에서 고른다. 입력 칸 밖에서는 Ctrl+PgUp/PgDn과 Alt+1…9도 된다. 휴대폰 이동 시트의 문서 줄에는 점(원고 수정됨, 재빌드 필요), 스피너(빌드 중), `PDF`(보기 전용), `그림`(그림 문서)이 붙는다. 데스크톱·펼친 폴드의 문서 링크에는 이 표시가 없고 같은 내용이 툴팁에 있다. `[+N ▾]`의 목록에는 점과 스피너가 붙는다 | §여러 문서 전환, §문서 링크가 넘칠 때 |
| 나란히 보기 | 탐색 줄의 [나란히 보기]를 누르면 다른 문서가 옆 칸에 열린다. 옆 칸은 읽기만 하고 따로 스크롤한다. 머리의 고르개로 문서를 바꾸고, `[−][+]`로 옆 칸만 확대하고, 가운데 손잡이 옆의 [⇄]로 두 칸의 문서를 맞바꾸고(핀은 주 칸에서 만든다), [×]로 닫는다. 두 칸 사이 손잡이를 끌거나 ←/→로 폭을 바꾼다 | §나란히 보기 |
| 핀 다시 읽기 | 목록 도구 줄의 [핀 다시 읽기](회전 화살표)는 자동 동기화(5초)를 기다리지 않고 핀 파일을 곧바로 읽는다 | [build-sync.md](build-sync.md) §자동 동기화 |
| 모든 문서 | 목록 도구 줄의 [모든 문서]를 켜면 다른 문서의 열린 핀·검토 대기·완료도 문서 칩과 함께 보인다 | §여러 문서 전환 |
| 목록 순서 | 목록 도구 줄 왼쪽의 순서 메뉴에서 최신순·위치순·번호순을 고른다. 기본은 최신순이고 날마다 줄이 그어진다. 고른 순서는 이 브라우저에 남고 문서가 바뀌어도 그대로다 | §목록 순서 |
| 보기 전용 PDF | 드래그나 길게 누르기로 영역을 고르면 '쪽 N 영역'과 영역 글자가 보인다(범위 단계 없음). [PDF 재빌드]는 숨고, 파일이 바뀌면 저절로 다시 그린다 | [domain.md](domain.md) §보기 전용 PDF |
| 그림 문서 | 드래그하면 '새 핀' 상자가 지도가 고른 요소에 맞춰지고, 위치 줄이 요소 경로와 코드 줄(`B2 › 달력 › 7월 · B2_calendar.py L88-L95`)을 보인다. 범위 사다리는 고른 요소에서 그 조상을 거쳐 그림 전체까지 올라가고, 칸을 바꿔도 서버에 다시 묻지 않는다. 이동 시트의 문서 줄에 `그림`이 붙고(데스크톱 링크는 툴팁에 적는다) [PDF 재빌드]는 없다. 그림 저장소가 다시 렌더하면 저절로 다시 그린다 | §패널 정리, §여러 문서 전환 |
| Markdown 문서 | 원문이 흐르는 단 하나로 그려진다. 글을 끌어 고르면 그 줄을, 블록(문단·목록 항목·표·코드 블록·인용·HTML 자리표시)을 누르면 그 블록을, 제목을 누르면 그 절을 고른다. 범위 사다리는 고른 줄 → 블록 → 절이다. 핀의 줄에는 상태색 바탕이 깔리고 단 왼쪽 여백에 번호 배지가 선다. 쪽·쪽 목록·확대 버튼·[선택]·PDF 내려받기·Limn 검색은 없다. 찾기는 브라우저의 ⌘F / Ctrl+F, 확대는 브라우저 확대다. 원문을 고치면 몇 초 안에 다시 그려진다 | §Markdown 화면 |
| 도움말 | `?` 키나 [설정] 바닥의 [도움말]. 화면 언어의 온라인 사용 안내서 링크, 흐름, 단축키, 용어, `<state_dir>/pins.md` 경로를 보인다(§모바일 레이아웃 **도움말의 안내서**) | — |
| Esc | 열린 것부터 닫는다. 순서는 도움말 → 쪽 목록 → 문서 목록(`[+N ▾]`) → 툴팁 → 위치 다시 잡기 → 편집 → 선택 → 선택 모드(키보드를 붙인 터치 기기) → 핀 찾기다. 도움말·[메뉴] 같은 시트 안 컨트롤의 툴팁은 그 시트보다 먼저 닫힌다(§설명과 접근성). 입력 칸에서는 툴팁을 닫는 데 한 번을 쓰지 않아, 메모 칸에서 Esc 한 번이면 선택이 취소된다. 본문 검색 칸과 핀 찾기 칸의 Esc는 이 순서에 들지 않고 그 찾기만 닫는다. 한글 마지막 음절을 확정하는 Esc는 조합만 끝낸다 | §모바일 레이아웃, §본문 검색, §핀 찾기, §조합을 끝내는 키 |

### 휴대폰·태블릿

휴대폰과 세로 태블릿에서는 사이드바가 **하단 시트**, 가로 태블릿·펼친 폴드·가로 휴대폰에서는 **패널**이 된다. 어느 쪽인지는 창 폭·높이·방향과 입력 장치로 정한다(§모바일 레이아웃).

| 동작 | 방법 | 자세히 |
| --- | --- | --- |
| 패널 · 시트 펴고 접기 | 오른쪽 끝의 핀 아이콘으로 열고 같은 자리의 닫기 버튼으로 접는다. 숫자는 열린 핀 수다. 시트를 펼치면 열린 핀·검토 대기·완료 중 한 목록을 고른다 | §모바일 레이아웃 |
| 문단 하나 고르기 | PDF를 **길게 누른다**. 스크롤은 평소대로 된다 | §모바일 레이아웃 |
| Markdown 문서에서 고르기 | 블록을 **누르면** 그 블록, 글을 길게 눌러 손잡이로 고르면 선택이 멈춘 뒤 그 줄을 고른다. 위치 단추는 `[L37/164 ▾]`처럼 읽는 줄과 전체 줄 수를 보인다 | §Markdown 화면 |
| 선택 취소 | 선택(점선 상자와 작성 패널)이 열려 있을 때 상자 밖의 PDF를 짧게 **탭**한다. [취소]와 같다. 두 번 탭은 확대이고, [선택] 모드의 탭은 그 자리의 빠른 선택이다 | §모바일 레이아웃, §패널 정리 |
| 영역 고르기 | 선택([⬚])을 켜고 한 손가락으로 끈다. 탭하면 그 자리 문단을 고른다. 켜져 있는 동안 PDF 위에 `선택 중 · 끌어 선택 · 탭하면 문단 [끝내기]` 막대가 뜨고 PDF 영역에 강조색 테두리가 둘린다. [끝내기]를 누르거나 저장하거나 취소하면 꺼진다 | §모바일 레이아웃 |
| 확대 | PDF 위에서 두 손가락으로 벌리고 오므린다. PDF 쪽만 커진다. 인쇄한 지면 크기는 [보기]의 배율 줄 [100%]다 | §PDF 영역 전용 확대 |
| 저장 | 시트가 접혀 있으면 고른 자리 곁에 메모 팝오버가 뜨고 시트는 그대로다. 거기서 저장하거나 [자세히]로 시트의 작성 칸에 넘어간다. 시트가 펴져 있으면 휴대폰 시트는 화면의 80%까지 올라오고(태블릿 시트는 그대로), 메모 칸이 위치 줄 바로 다음에 온다. [취소]와 [핀 저장]은 시트 높이와 무관하게 화면 바닥에 붙어 있고, 키보드가 올라오면 그 바로 위다. 편집 카드의 [저장] 줄도 같다. 키보드는 메모 칸을 눌러야 뜬다 | §패널 정리 |
| 범위 맞추기 | 원문 발췌에서 흐린 윗줄·아랫줄(오른쪽 `+`)을 누르면 범위가 그 줄까지 넓어지고, 고른 띠의 첫 줄·끝 줄 `−`를 누르면 그 줄이 빠진다. 칸이 둘 이상이면 그 위 범위 사다리로 드래그한 줄·문단·환경을 고른다. 편집 카드도 같다 | §패널 정리 |
| 핀 카드 | `No. N · 쪽 · “고른 글”` 링크 한 줄과, 쓴 때로 시작하는 메모 미리보기 두 줄로 접혀 있다. 링크를 누르면 그 자리로 가고([보기]), 카드의 다른 곳을 누르면 펼쳐져 버튼이 보인다. PDF 위 번호 배지를 눌러도 그 카드가 펼쳐진다 | §모바일 레이아웃 |
| 핀 찾기 | 목록 도구 줄의 돋보기를 누르고 낱말이나 번호를 적는다. 적는 동안 시트가 자판 위의 높이를 다 써서 결과가 보인다. [찾기 닫기]가 찾기를 지우고 목록을 되돌린다 | §핀 찾기 |
| 도구 및 설정 | 오른쪽 위 톱니바퀴는 [설정], 배율 숫자는 배율 조절창, 눈 아이콘은 [보기], 현재 문서 탭의 펼침 표시는 [문서]를 연다. [문서]에는 빌드 정보·내려받기·오프라인·재빌드, [보기]에는 배율·핀 표시·나란히 보기, [핀]에는 다시 읽기·휴지통, [설정]에는 테마·언어·알림·소유자 전용 접근 관리가 있다. 버전과 도움말은 공통 바닥에 둔다 | §도구 줄에서 모양이 뜻하는 것 |
| 패널 폭 · 시트 높이 | 경계 손잡이를 끌거나 초점을 두고 Space로 크기를 바꾼다. 핀 패널 경계를 한 번 누르면 패널을 접는다 | §패널 폭과 시트 높이 |
| 설명 보기 | 버튼을 길게 누르면 설명이 뜬다. 그 버튼은 눌리지 않는다. 키보드를 붙였으면 Tab으로 옮긴 초점에도 뜬다 | §모바일 레이아웃, §설명과 접근성 |
| 위치 다시 잡기 | [수정] → [위치 다시 잡기]를 누르면 선택 모드가 켜지고 시트가 접힌다. 끌거나 탭한 뒤 배너의 [이 위치로 바꾸기]를 누른다. 그 모드 안에서는 **그 핀의 번호 배지를 끌어도** 된다 — 다른 핀의 배지는 평소처럼 새 상자를 시작한다 | §위치 다시 잡기의 지름길 |
| 제안 수정 | 종류 줄 끝의 [제안 수정]을 누르면 그 아래 칸에 원문이 채워진다. 칸을 눌러 바꿀 글로 고친다(키보드는 칸을 눌러야 뜬다). 접힌 카드에서는 diff가 숨고, 펴면 배지 아래 메모와 diff가 보인다 | §제안 수정 |
| 이동(휴대폰) | 위쪽 문서 이름이나 아래쪽 `[3/25 ▾]`을 누르면 이동 시트가 열린다. 머리의 `[본문 검색]`, 문서, `[원고 \| 변경사항]`, 쪽 번호 칸과 그 아래 쪽 목록(`#ns-pages`, 44px 줄 다섯 개 높이, 지금 쪽이 가운데, 자리가 모자라면 줄어듦), [목차 펼치기]가 한 시트에 있고, 하나를 고르면 그리로 가며 시트가 닫힌다 | §모바일 레이아웃, §쪽 목록 |
| 나란히 보기(휴대폰·태블릿) | 상단의 분할 아이콘을 누른다. [보기]에서도 열 수 있다. 아이콘은 실제 분할 방향을 따른다 | §나란히 보기 |
| 본문 검색(휴대폰) | 이동 시트 머리(제목 아래, 시트를 스크롤해도 그 자리)의 `[본문 검색]`을 누르면 시트가 닫히고 아래 막대 자리에 검색 칸과 [검색 닫기]가 놓인다. 글자를 치면 보통 그 위에 수와 화살표 둘이 있는 한 줄이 더 생긴다. 화면이 짧고 두 칸을 위아래로 놓으면 수와 화살표도 검색 칸과 같은 줄에 둔다. [검색 닫기]가 막대를 되돌린다. 아무것도 치지 않았으면 쪽을 눌러도 접힌다 | §본문 검색 |
| 본문 검색(태블릿·펼친 화면) | 탐색 줄의 검색 칸을 누른다. 문서 링크가 많아 자리가 없으면 돋보기 버튼만 있고, 누르면 칸이 줄 위에 열린다 | §본문 검색 |
| 쪽 이동(태블릿·펼친 화면) | 탐색 줄 문서 탭 옆의 쪽 표시(`3 / 25쪽`)를 누르면 데스크톱과 같은 쪽 목록이 그 아래에 열린다. 줄은 44px이고, 줄을 누르면 그 쪽으로 간다. 맨 위 번호 칸에 번호를 넣고 Enter를 눌러도 된다 | §쪽 목록 |
| 상태 · PDF 재빌드 | 빌드 진행·원고가 PDF보다 새로움·빌드 실패·연결 끊김은 시트 도구 줄의 상태 버튼으로 확인한다(펼친 화면은 아래 동작 줄 가운데). 원고가 더 새로우면 상태 목록에서 [재빌드]를 누른다. [문서]의 `PDF 재빌드` 행도 같다 | [build-sync.md](build-sync.md) §비동기 재빌드 |

### 조합을 끝내는 키

입력기가 조합을 끝내는 키는 조합만 끝낸다. 한글 마지막 음절을 Enter나 Esc로 확정하면 그 키로는 판정 이유가 저장되지 않고, 편집·선택·검색·시트가 닫히지 않고, 검색이 다음 결과로 가지 않고, @ 목록이 사람을 고르지 않는다. 다음에 누른 Enter·Esc가 평소의 동작을 한다. 모든 칸이 한 규칙(`imeKey`, [`js/app/state.ts`](../../src/limn/viewer/js/app/state.ts))을 쓴다. Enter나 Esc로 무엇을 하는 키 처리는 모두 이것부터 묻는다. 전역 키 처리(저장 키와 Esc 순서), 판정 이유 칸, 쪽 위의 Enter와 판정 키, 확정 대기 낱말의 Esc, @ 목록, 검색 칸, 핀 찾기 칸, 목차 거르개, 쪽 번호 칸, 문서 목록 거르개다.

조합에 양보하는 것은 키가 뷰어에서 하는 일이다. 조합 중에 누른 이동 키가 칸 밖 스크롤 상자를 움직이는 것은 조합의 일이 아니므로, 그 기본 동작은 `imeKey`를 묻지 않고 막는다(§키와 초점의 **글 칸의 스크롤 키**). 조합 자체(글자, 확정, 캐럿)에는 손대지 않는다.

- **조합 중의 키.** 브라우저가 조합 중이라고 표시한 키(`isComposing`, keyCode 229)다. macOS에서 마지막 음절을 확정하는 Enter가 이렇게 온다.
- **조합을 끝낸 키.** Linux의 ibus-hangul은 조합을 먼저 끝내고 같은 키를 표시 없이 넘긴다. 순서는 조합 중 표시가 붙은 `keydown Process` → 조합을 비우는 갱신과 `compositionend`(data 없음) → 확정한 글자의 `input`(조합 중 표시 없음) → `keydown Enter`(`isComposing` false) → `keyup`이다. 한 번 누른 키라 두 keydown과 keyup은 같은 시각을 가진다. 그래서 그 조합에서 그 칸에 입력기가 받은 키(조합 중 표시)가 눌린 채로(그 뒤 그 키의 keyup 없이) 조합이 끝나면, 그 `compositionend` 뒤의 첫 keydown이 조합이 끝난 그 칸에서 `compositionend`보다 100ms(`IME_TAIL_MS`) 넘게 늦지 않게 올 때 그 키다(`imeTail`). 키 없이 끝난 조합(누르기, 초점 이동, 글을 한 번에 넣기)에는 이 키가 없다. Playwright의 Firefox는 한글을 키 없이 조합으로 넣고, 그 뒤의 Enter는 저장해야 한다(`FirefoxPanel`). 이벤트 시각(`timeStamp`)은 OS가 이벤트를 만든 시각이라 메인 스레드가 바빠도 늘어나지 않는다. ibus-hangul과 Chromium에서 넘겨받은 keydown은 누른 시각을 가져 `compositionend`보다 2–4ms 앞선다. 100ms는 두 시각을 반대로 찍는 브라우저와 거친 시계(개인정보 설정이 이벤트 시각을 100ms까지 반올림한다)를 감싸고, 사람이 일부러 키를 다시 누르는 데 걸리는 시간보다 훨씬 짧다. 그 키의 keyup, 다음 음절의 자모(`compositionstart`), 다른 키의 keydown이 먼저 오면 판정은 끝난다. 그래서 Ctrl을 눌러 조합이 끝나면 Ctrl이 조합의 키이고, 이어 누른 Ctrl+Enter는 저장한다.
- **꾹 누른 키.** 조합을 끝낸 키를 꾹 누르고 있으면 자동 반복 keydown(`repeat`)도 그 키가 올라올 때까지 조합의 키다. 첫 반복은 수백 ms 뒤에 오므로(X의 기본값은 660ms, 그 뒤 40ms마다) 100ms 창이 잡지 못한다. 반복을 따로 알아보지 않으면 판정 이유 칸에서 꾹 누른 Enter의 첫 반복이 이유를 저장하고 팝오버를 닫고, 편집 카드에서 꾹 누른 Esc의 첫 반복이 편집을 닫아 저장하지 않은 제안 문안을 잃는다. 키는 keydown에서 keyup까지 물리 키(`code`)로 알아본다. 입력기가 받은 keydown도 `key`는 `Process`이지만 `code`는 그 키(`Enter`)다. 그래서 앞서 친 자모를 늦게 뗀 keyup은 조합의 키를 끝내지 않는다. 넘겨받는 키 없이 조합 중 표시가 붙은 키 자체가 반복되어도 그 반복을 알아본다.
- **물리 키를 모를 때.** Android의 화면 키보드는 입력기가 받은 키를 `key` `Unidentified`나 `Process`, keyCode 229, 빈 `code`로 주고 keyup도 그렇다. 빈 `code`와 `Unidentified`는 물리 키가 아니다. 그런 키는 모두 같은 값을 가지므로 그 값으로 같은 키라고 하면 서로 다른 Enter와 Esc가 하나가 된다(`imeCode`). 물리 키를 모르면 반복은 키 이름(`Enter`, `Escape`)으로 알아보고(`imeRepeat`), 어느 keyup이든 판정을 끝낸다(`imeUp`). 물리 키를 모르는 keyup도 어느 키의 것일 수 있으므로 물리 키를 아는 조합의 키를 끝낸다. 전에는 물리 키가 없으면 키 이름을 대신 썼다. 그래서 조합을 끝낸 Enter는 `Enter`라는 keyup만 기다렸고, Android의 keyup(`Unidentified`)은 그것을 끝내지 못했다. 그 뒤 일부러 꾹 누른 Shift+Enter는 첫 줄바꿈만 들어가고 반복이 삼켜졌다.
- **키가 눌린 동안 칸은 그대로다.** 조합을 끝낸 키가 칸을 붙드는 동안에는 판정 이유 칸을 다시 만들지 않는다. 음절을 조합하는 동안 미루던 일(쪽을 다시 짓는 새 빌드, 쪽 줄을 쪽 옆이나 아래로 옮기는 창 크기 변화, §판정 핀)을 그 키가 칸을 놓을 때까지 미룬다(`isComposingNow`, `imeHeldIn`). 꾹 누르면 반복이 끝날 때까지다. 칸을 놓으면 미룬 일이 곧바로 이어진다(`IME_ON_FREE`). 확정한 뒤 바로 칸을 새로 그리면 넘겨받은 Enter와 그 반복이 새 칸에 와서 조합의 키로 보이지 않았다. 이유가 저장되고 팝오버가 닫혔다.
- **붙드는 시간에는 끝이 있다.** 그 키는 마지막 keydown(넘겨받은 키나 반복)에서 2.5초(`IME_HOLD_MS`)까지만 칸을 붙든다. 반복이 올 때마다 2.5초가 다시 시작된다. 2.5초는 보통 설정에서 첫 반복이 오기까지의 지연보다 길다. X의 기본값은 660ms, GNOME은 500ms(설정 막대는 2초까지), Windows는 길어야 1초다. Chromium이 다음 keydown을 반복으로 표시하는 간격(2초)보다도 길다(아래). 끝이 없으면 keyup이 페이지에 오지 않을 때(입력기가 가져가면) 초점이 칸에 있는 한 미룬 일이 끝없이 기다린다. 끝이 있으니 keyup을 놓쳐도 미룬 일은 길어야 2.5초 기다린다. 칸을 놓는 때는 그 밖에도 있다. 입력기가 받지 않은 keydown이 그 키를 넘겨받은 것도 그 반복도 아니면 놓는다. 다른 키를 누르면 꾹 누른 키는 더 반복하지 않고, 같은 키를 새로 눌렀으면 그 전에 올라왔기 때문이다. 이렇게 놓거나 위의 keyup·초점·페이지·새 조합으로 끝나면 그 키는 더는 조합의 키가 아니다. 음절이 아직 조합 중인 동안에는 시간과 상관없이 칸을 그대로 둔다(`COMPOSING_FIELD`).
- **들어오는 글은 붙듦도 그 키도 끝내지 않는다.** 입력기가 확정한 글과 다른 글을 가를 길이 없기 때문이다. ibus-hangul은 조합을 빈 글로 갱신해 끝낸 뒤 음절을 따로 넣고, Chromium은 그 입력에 보내는 때의 시각을 단다. 페이지의 `compositionend` 처리가 오래 걸리면 확정한 글도 그만큼 늦게 찍힌다. 입력기는 보이던 글과 다른 글을 확정하기도 하고, 나눠 넣기도 하고(보이던 `문자`를 `문`과 `자`로), 조합이 끝나기 전에 넣기도 한다. 전에는 글로 붙듦을 끝냈고, 진짜 확정 글을 다른 글로 봤다. 시각으로 가르면(끝에서 100ms) 180ms 걸린 처리 뒤의 확정 글이, 끝난 뒤 첫 입력이 보이던 글과 같은지로 가르면 달라지거나 나뉜 확정 글이 다른 글이 되었다. 그러면 붙듦과 그 키가 함께 끝나, 넘겨받은 Enter가 이유를 저장하고 팝오버를 닫았다. 조합이 끝나기 전에 확정 글이 이미 들어온 때는 그 글을 아직 기다려, 200ms 뒤에 같은 음절을 다시 넣은 글을 확정으로 보고 칸을 계속 붙들었다. 이어 치는 글은 키와 함께 온다. 입력기가 받지 않은 키는 위처럼 붙듦을 끝내고, 새 조합은 그 키를 잊는다. 키 없이 들어오는 글(메뉴로 붙여넣기)이나 입력기가 받아 곧바로 넣는 글자는 붙듦을 끝내지 않으므로, keyup을 놓쳤다면 시한까지 기다린다. 시한은 그 키의 마지막 keydown에서 세고, 들어온 글은 시한을 다시 세지 않는다.
- **시간이 다 되어도 반복은 조합의 것이다.** 반복 지연이 2.5초보다 길면 첫 반복보다 붙듦이 먼저 끝나 칸이 다시 그려질 수 있다. 그 뒤에 반복으로 표시되어 오는 keydown도 조합의 키라 뷰어의 키로 쓰이지 않고(`imeTail`), 다시 칸을 붙든다. 조합이 끝난 칸이 문서에서 빠졌으면 초점이 간 칸, 곧 다시 그린 칸에서 그 키를 알아본다. 문서에서 빠진 칸은 초점을 잃은 것이 아니다. Chromium은 초점이 있는 칸을 문서에서 뺄 때 그 칸에 `blur`를 보내므로, 칸의 `blur`는 그 작업이 끝난 뒤에 보고 칸이 아직 문서에 있을 때만 키를 잊는다. Firefox는 이때 `blur`를 보내지 않는다. 그대로 잊으면 늦게 온 첫 반복이 새 칸에서 이유를 저장하고 팝오버를 닫았다.
- **2초보다 늦은 첫 반복은 새로 누른 키다.** Linux의 Chromium은 같은 키의 앞 keydown에서 2초 안에 온 keydown만 반복(`repeat`)으로 표시한다. 반복 지연을 2초보다 길게 잡으면 첫 반복은 새로 누른 키(`repeat` false)로 오고, 페이지는 이것을 새로 누른 키와 가르지 못한다. 그래서 그 키와 뒤따르는 반복은 뷰어의 키다. 입력기 없이 Enter를 꾹 누른 것과 같다. 판정 이유 칸에서는 이유가 저장되고, 붙듦이 남았든 끝났든 같다. 새로 누른 키를 조합의 키로 보면 keyup을 놓친 뒤 일부러 누른 Enter가 삼켜진다. 확정한 뒤 잠시 쉬었다가 Enter로 저장하는 흔한 흐름이 그 경우다. 그래서 늦은 첫 반복 쪽을 내준다.
- **초점과 페이지를 잃으면 잊는다.** 입력기가 받은 키는 그 조합과 그 칸에만 붙는다. 새 조합이 시작될 때(`compositionstart`), 칸이나 창이 초점을 잃을 때(`blur`), 페이지가 가려지거나(`visibilitychange`) 떠날 때(`pagehide`) 눌린 키와 조합을 끝낸 키를 모두 잊는다. 입력기는 키를 곧바로 넘기고, 페이지에 초점이 없을 때 뗀 키의 keyup은 페이지에 오지 않는다. 눌린 키를 keyup으로만 지우면 놓친 keyup 하나가 뒤의 조합에 남는다. 입력기가 받은 키의 keyup 없이 초점이 나갔다 돌아오면 키 없이 끝난 다음 조합 뒤에 일부러 누른 Enter가 삼켜지고, 다른 칸에서 받은 키가 이 칸의 조합에 붙는다. 초점이 있던 칸이 문서에서 빠진 것은 초점을 잃은 것으로 보지 않는다(위).
- **조합을 끝낸 키의 기본 동작.** 조합을 끝낸 Esc는 브라우저의 기본 동작도 막는다. 검색 칸을 비우는 것과 시트(모달 대화상자)를 닫는 것이다. 조합 중 표시가 붙은 Esc에는 브라우저도 하지 않는 일이다. 조합을 끝낸 Enter는 메모·답글·제안 문안처럼 Enter가 줄바꿈인 칸에서 입력기가 주는 대로 줄을 바꾼다. Linux의 다른 프로그램도 모두 그렇다. Enter가 뷰어의 키인 글 칸(판정 이유, @ 목록)은 그 줄바꿈도 넣지 않는다. 넣으면 이유 칸에 `한글` 뒤 빈 줄이 생기고 @ 목록이 닫혔다. 꾹 누른 키의 반복도 같다.
- 조합이 방금 끝나지 않은 키는 전과 같다.

확인은 Linux의 순서를 CDP로 그대로 보내는 브라우저 테스트다. `ime_end_with`([`helpers_browser.py`](../../tests/support/helpers_browser.py))가 조합 중 표시가 붙은 keydown(`ime_key_down`) 뒤에 ibus-hangul처럼 음절을 확정하고(`ime_commit_ended`: `Input.imeSetComposition`에 빈 글을 주어 조합을 끝내고 `Input.insertText`로 음절을 넣는다. 실제 ibus 기록과 같은 Chromium 자신의 이벤트다), 사이의 keyup 없이 키를 보낸다. ibus-hangul처럼 세 이벤트 모두 키를 누른 시각을 단다(CDP `timestamp`). 그래서 바쁜 CI가 확정과 다음 호출 사이를 벌려도 키가 100ms 창 밖으로 밀리지 않는다. 키는 Playwright의 press가 보내는 그대로라 Enter의 줄바꿈 같은 기본 동작은 브라우저가 한다. `repeats`를 주면 그만큼 자동 반복(X 기본값대로 660ms 뒤부터 40ms마다)을 보낸 뒤 keyup을 보낸다. 판정 이유의 Enter(한 번, 꾹, 표시된 키만 반복)와 Esc(`ReasonComposition`), 편집 카드 제안 문안의 Esc(한 번, 꾹, `SuggestEditCard`), 검색 칸의 Enter와 Esc(`SearchComposition`), @ 목록의 Enter(`MentionListComposition`)에서 첫 키와 그 반복에는 아무 일도 없고 다음 키가 평소대로인지 본다. 확정한 키의 keyup이 사이에 왔거나, 키 없이 끝난 조합이거나, keyup이 오지 않은 키가 조합 전에 또는 다른 칸에서 눌렸으면 확정 시각을 단 Enter도 바로 저장한다. 창이 지난 뒤의 Enter도 그렇다. 키가 조합을 끝낸 뒤 칸이나 창이 초점을 잃었거나 페이지가 가려지거나 떠났으면 그 키의 시각을 단 Enter도 저장한다(`ReasonComposition`). Android처럼 물리 키를 주지 않는 키(`code` 빈 값, `Unidentified`)는 이름 없는 keyup 하나로 끝나고, 그 뒤 꾹 누른 Shift+Enter는 반복마다 줄을 바꾼다. `Unidentified`는 Chromium이 CDP로 만들지 못하는 값이라 페이지 안에서 만든 이벤트로 보내고 취소됐는지를 본다. 확정과 넘겨받은 키 사이에 새 빌드가 쪽을 다시 지으려 하면 키가 올라올 때까지(꾹 누르면 반복이 끝날 때까지) 기다렸다가 곧바로 짓고, 쪽 줄이 옮겨 가야 하는 창 크기도 그렇다(`ReasonComposition`, `PanelEdges`). 붙듦의 시간을 보는 테스트는 페이지의 시계로 잰다. 페이지를 Playwright의 시계와 함께 열고(`open(clock=...)`) 새 빌드나 창 크기 변화 앞에서 페이지 시각보다 1초 뒤에 시계를 세운다(`clock_still`, [verification.md](verification.md)). 그 뒤로 뷰어의 타이머와 `performance.now()`, 이벤트 시각은 테스트가 시계를 돌릴 때만 간다(`page.clock.run_for`). Playwright의 시계는 페이지가 이벤트 시각을 처음 읽을 때의 `performance.now()`를 그 시각으로 주므로, 두 쪽이 한 시계를 따른다. 키는 ibus-hangul처럼 누른 지 3ms 뒤에 조합을 끝내고 곧바로 넘어간다(`ime_end_held`). 그래서 드라이버나 기계가 몇 초 멈춰도 결과가 같다. 실제 시간으로 기다리던 때는 2.8초 멈추면 맞게 동작해도 실패했다. 그 키의 keyup이 끝내 오지 않으면 물리 키를 알 때도 모를 때도 시한 1ms 전에는 아직 기다리고(그사이 기다림이 200ms마다 다시 본다), 시한에 이르면 기다림이 다음에 보기 전에 곧바로 쪽을 짓고 줄을 옮긴다. 누른 때부터 660ms 뒤, 그 뒤 40ms마다 시계를 돌려 보낸 반복(`ime_key_repeats`)을 2.5초보다 오래 이어도 새 빌드는 keyup까지 기다린다. Shift를 누르면 1ms 안에 짓는다. 확정 글이 보이던 글과 다르거나 나뉘어 오거나 조합이 끝나기 전에 와도 넘겨받은 Enter는 조합의 것이고 칸은 그대로다. 그 뒤 키 없이 같은 음절이나 다른 글을 넣어도 그렇다. keyup이 오면 1ms 안에 짓고, 끝내 오지 않으면 넘겨받은 Enter에서 시한 1ms 전에는 아직 기다리고 시한에 짓는다. 첫 반복이 2.5초보다 늦게 반복으로 표시되어 오면(CDP의 `autoRepeat`) 쪽을 다시 지은 뒤의 반복도 새 칸에서 조합의 것이다. ibus-hangul이 `compositionend` 뒤에 따로 넣는 확정 글 뒤에 넘겨받은 Enter도 조합의 것이다. 페이지의 `compositionend` 처리가 180ms 걸려 그 글이 그만큼 늦게 찍혀도, 확정 글이 보이던 글과 달라도(`글` 대신 `극`), 나뉘어 와도(`문자`를 `문`과 `자`로) 그렇다(`ReasonComposition`, `PanelEdges`). 규칙을 끄면(`imeTail`이 늘 거짓) 첫 키 테스트가 모두 실패하고, 키 없이 끝난 조합도 세면 그 Enter와 `FirefoxPanel`이 실패한다. 반복을 알아보지 않으면 꾹 누른 경우가 실패한다. 눌린 키를 조합과 칸에 묶지 않으면 keyup이 오지 않은 경우가, 잊는 이벤트를 하나씩 빼면 그 경우가 실패한다. 물리 키를 모를 때 키 이름을 물리 키로 쓰거나, `Unidentified`를 물리 키로 보거나, 반복을 이름으로 알아보지 않거나, 이름 없는 keyup이 물리 키를 아는 키를 끝내지 않으면 물리 키를 모르는 경우가 실패한다. 키가 눌린 동안 이유 칸을 그대로 두지 않거나 넘겨받은 키까지만 두면 새 빌드와 창 크기 경우가, 키가 칸을 놓을 때 미룬 일을 잇지 않으면 곧바로 짓고 옮기는지 보는 경우가 실패한다. 붙듦에 시간 끝이 없으면 keyup이 오지 않는 경우와 늦은 반복 경우가, 시간이 다 되어도 미룬 일을 잇지 않으면 쪽 줄 경우가, 시간을 그 키의 마지막 keydown이 아니라 조합이 끝난 때부터 세면 꾹 누른 경우가, 다른 키가 붙듦을 끝내지 않으면 그 경우가, 키 없이 들어온 글이 붙듦을 끝내면 확정 글 경우들과 넘겨받은 키의 경우들이, 끝난 뒤 첫 입력이 보이던 글과 같을 때만 확정으로 보면 달라지거나 나뉜 확정 글 경우와 나중에 넣은 글 경우가(조합이 끝나기 전에 확정 글이 들어온 때 그 기다림을 지우면 한 번 더 넣은 경우까지), 끝난 뒤 첫 입력만 확정으로 보면 나뉜 확정 글 경우와 나중에 넣은 글 경우가, 들어온 글이 시한을 다시 세면 나중에 넣은 글 경우가, 칸의 `blur`를 곧바로 잊거나 키를 처음 칸에서만 알아보면 늦은 반복 경우가 실패한다. `clock_still`이 `pause_at`에 밀리초를 주면 시계를 세우는 테스트가 모두 실패한다. `clock_still`이 페이지 시각을 확인하지 않으면 모두 통과했다([verification.md](verification.md)).

### 문서의 스크롤 키

스크롤 키(PgUp/PgDn, ↑/↓, Home/End, Space, Shift+Space)는 화면의 문서를 굴린다([`js/layout/input-scroll-keys.ts`](../../src/limn/viewer/js/layout/input-scroll-keys.ts)). 원고를 볼 때는 PDF 영역(`#left`)이고, 변경 보기에서는 지금 보이는 스크롤 상자다. 브라우저는 스크롤 키를 초점이 있는 요소에, 초점이 없으면 마지막으로 누른 자리에(Firefox는 창에) 준다. 뷰어의 창은 스크롤되지 않으므로, 이 규칙이 없으면 문서를 막 연 때나 초점이 문서 탭에 남은 때 키가 아무것도 움직이지 않는다.

- **초점을 옮기고 스크롤은 브라우저에 맡긴다.** keydown에서 문서의 스크롤 상자에 초점을 주면 그 키의 기본 동작이 그 상자를 굴린다. 굴리는 폭과 움직임은 그 브라우저의 것이다. 초점은 `tabindex="-1"`로 잠시 받고 놓을 때 지우므로(`focusHold`, PDF 영역은 `searchToPage`) Tab 순서는 그대로이고, 이 초점에는 테두리를 그리지 않는다.
- **넘겨받는 때.** 초점이 없거나, 초점이 문서 둘레 줄의 버튼(문서 탭, 절 표시줄, 변경 보기의 도구, 패널·목차를 여닫는 버튼)에 있을 때다. 버튼에 초점이 있으면 Space는 그 버튼을 누르는 키라 넘겨받지 않는다.
- **넘겨받은 키는 사람이 쪽을 굴린 것이다.** 버튼에서 누른 키도 쪽 위의 휠과 같이 다룬다. 쪽이 움직이는 동안의 판정 키를 '쪽으로 가는 중'이라며 거절하지 않고, 목차에서 골랐지만 아직 닿지 않은 항목을 놓고, 제목으로 가던 Markdown 문서의 이동을 끝낸다.
- **넘겨받지 않는 때.** 글 칸에 쓰는 동안(§키와 초점의 **글 칸의 스크롤 키**), 대화상자가 열려 있을 때, 조합 중인 키, Ctrl·Alt·⌘와 함께 누른 키, Space가 아닌 키를 Shift와 함께 누를 때, 다른 처리가 이미 막은 키다. 초점이나 마지막으로 누른 자리가 다른 스크롤 상자(핀 목록, 목차, 옆 칸) 안이면 키는 그 상자의 것이다.

확인은 [`test_viewer_scroll_keys.py`](../../src/limn/viewer/tests/test_viewer_scroll_keys.py)가 Chromium·Firefox·WebKit에서 같은 시험으로 하고, 변경 보기는 [`test_revision_range.py`](../../src/limn/viewer/tests/test_revision_range.py)가 한다.

## 레이아웃

### 모바일 레이아웃

좁은 화면에서도 본문 폭을 지키고 드래그가 스크롤과 부딪히지 않게 레이아웃을 창 폭·높이·방향과 주 포인터로 여섯 대역으로 나누고, 대역마다 세 모드(`wide`·`mid`·`narrow`) 가운데 하나를 쓴다. 기준 기기는 갤럭시 Z 폴드 7이고, 접은 화면은 약 412×915, 편 화면은 약 880×790 CSS px이다.

| 대역 | 마우스 | 터치 | 모드 | 핀 패널 | 위 크롬 | 아래 크롬 | 목차 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `phone` | 700px 이하 | 폭 600px 미만 | `narrow` | 아래 시트, 처음 접힘. 높이 64%, 단계 45·64·높게(화면 − 48px), 기억 `pinPrefs.sheetF` | 48px 탐색 줄(상단 안전 영역 반영) | 시트 위 도구 줄(3칸 격자), 상태가 있으면 도구 줄 안에 상태 버튼 | 위쪽 문서 이름과 아래쪽 `[3/25 ▾]`이 여는 이동 시트 |
| `tablet-sheet` | — | 높이 480px 이상이고 폭 600–839px, 또는 840–900px 세로(높이 > 폭) | `narrow` | 아래 시트, 처음 접힘. 시트 상자는 화면 폭 전체이고 내용은 최대 640px 가운데 정렬. 높이 45%, 단계 45·64·높게(화면 − 탐색 줄), 기억 `pinPrefs.sheetFTab` | 탐색 줄(목차 토글·문서 링크·보기 전환) | 시트 위 도구 줄(640 칸 안 3칸 격자), 상태가 있으면 도구 줄 안에 상태 버튼 | 문서 위 오버레이, 처음 접힘. 시트와 하나씩 연다 |
| `short` | — | 폭 600px 이상, 높이 480px 미만 | `mid` | 위 한 줄 아래에서 화면 바닥까지 펴는 패널. 900px 이하는 처음 접힌 오버레이, 901px 이상은 처음 열린 문서 옆 패널. 폭 330px, 기억 `pinPrefs.sideMid`·`midClosed` | 한 줄 48px(§짧은 화면) | 없음 | 문서 위 오버레이, 처음 접힘 |
| `mid-overlay` | 701–900px | 높이 480px 이상, 폭 840–900px 가로(펼친 폴드) | `mid` | 처음 접힌 오버레이. 폭 330px, 단계 300·330·50% | 탐색 줄과 문서 헤더 | 없음 | 문서 위 오버레이, 처음 접힘; 핀 패널과 하나씩 연다 |
| `mid-side` | 901–1099px | 높이 480px 이상, 폭 901–1366px | `mid` | 처음 열린 문서 옆 패널. 폭 330px, 최대 화면 − 488px | 탐색 줄과 문서 헤더 | 없음 | 같음 |
| `wide` | 1100px 이상 | 높이 480px 이상, 폭 1367px 이상 | `wide` | 오른쪽 패널, 기본 348px, 폭 조절, 손잡이로 접기(§패널 폭과 시트 높이) | 탐색 줄과 문서 헤더 | 없음 | 왼쪽 고정 패널; 접힘·폭 저장값 유지. 저장값이 없으면 마우스는 펼침, 터치는 접힘에서 시작한다 |

창 크기와 주 포인터로 핀 목록의 자리와 목차 방식을 정한다. 문서 도구는 그와 별개로 문서 칸 안의 폭을 따른다. `wide`와 `mid-side`·`mid-overlay`는 같은 두 줄을 쓰고, 높이가 부족한 `short`만 위 한 줄로 합친다.

**레이아웃 고르기.** JS가 창 폭·높이와 주 포인터(`pointer:coarse`)로 대역을 고른다(`layoutFor(w, h, coarse)`, `FrontendMobileLogic.test_layout_for_bands`). 마우스는 폭만 본다. 그래서 마우스 창은 701–1099px이면 `mid`이고 1100px 이상이면 `wide`다. 터치는 높이와 방향(높이 > 폭이면 세로, 같으면 가로)도 보고, 1100–1366px의 터치 태블릿 가로는 데스크톱 구조 대신 문서 옆 패널(`mid-side`)이다. 여기서는 카드가 접히고 목차를 문서 위에 겹쳐 연다. 버튼 크기와 선택 입력도 같은 주 포인터를 따르므로, 레이아웃과 크기는 한 입력으로 정해진다. 대역은 `body`의 클래스(`band-*`, `lay-*`, 겹친 패널이면 `mid-overlay`)로 걸고, 레이아웃을 바꾸는 CSS는 이 클래스에만 건다. 폭 미디어 쿼리가 남으면 JS가 고른 대역과 CSS가 따로 바뀐다. 휴대폰 도구 줄의 폭 예산(400px 미만이면 `[핀 N | 검토 M]`의 좌우 패딩을 8px로, 360px 미만이면 오른쪽 칸의 틈을 4px로 줄인다)처럼 배치를 바꾸지 않는 꾸밈만 미디어 쿼리로 둔다. 접기·펴기·회전으로 크기가 바뀌면 `resize`·`ResizeObserver`가 다음 프레임에 대역을 다시 본다. 대역이 바뀌면 보던 자리(`topAnchor`)를 지킨 채 쪽 폭을 다시 맞춘다. 보던 자리가 쪽 사이 틈이면 쪽 위끝까지의 거리(`gap`)도 지킨다. 그 거리를 잃으면 쪽 위끝이 PDF 영역 위끝에 붙어 틈 높이만큼 움직인다. 다시 맞춘 뒤에도 그 자리의 쪽이 같은 곳에 같은 높이로 있으면 스크롤 위치를 쓰지 않는다(`restoreAnchor`). Chromium은 같은 값을 써도 미끄러지던 이동을 그 자리에서 끝낸다. 입력 칸이 붙잡아 둔 대역은 초점이 빠지고 200ms 뒤에 정해지므로(아래 흔들림 막기), 키보드가 올라와 있던 이동 시트에서 쪽 칸에 쪽을 치고 [이동]을 누르면 그때가 미끄러지는 도중이다. 그 다시 맞춤이 먼 이동을 몇 쪽 만에 세웠다(`test_viewer_cross_browser_jump`의 `SheetMoveFlows`, Chromium·WebKit). 대역이 바뀌어도 읽는 쪽은 PDF 영역 위끝에서 같은 자리에 1px 안으로 선다. 배율까지 바뀌면 위끝의 지점이 그 자리에 선다(`test_viewer_band_switch`, 넓은 대역과 겹친 패널·태블릿 시트, 돌린 폴더블, 마우스 창). 마크와 선택 상자는 쪽 안 % 좌표라 따로 옮기지 않는다. 작성·편집·답글·위치 다시 잡기 중이면 패널이나 시트를 열어 둔다.

**흔들림 막기(터치).** 터치에서는 경계에서 대역이 떨지 않게, 마지막으로 대역을 정할 때 쓴 입력(`BAND_IN`, `{w, h, coarse}`)과 새 관측을 견준다(`settleBand`, `FrontendMobileLogic.test_band_settle_rules`). 첫 부팅은 바로 정한다. 입력 칸(`textarea`, 글자 `input`, `contenteditable`)에 초점이 있는 동안은 대역을 바꾸지 않고, 초점이 빠진 뒤 다시 본다. 안드로이드 키보드가 레이아웃 높이를 줄여 가로 태블릿(1024×768)이 1024×388의 `short`가 되는 것을 막고, 회전하거나 펴도 쓰던 메모와 커서를 지킨다. 폭과 포인터가 같고 높이가 정한 높이와 96px 미만으로 다르면 그대로 둔다(주소창·도구 막대). 지난 프레임이 아니라 정한 높이와 견주므로 천천히 끌어도 96px을 넘으면 다음 규칙으로 간다. 그 밖에는 새 입력이 200ms 그대로일 때 정하고, 그동안은 이전 대역과 쪽 폭을 둔다. 그래서 회전·펼침 한 번에 레이아웃은 한 번만 바뀐다. 마우스 창은 매 프레임 바로 다시 고른다. 96px과 200ms는 흉내로 고른 시작값이다.

**주 포인터가 바뀔 때.** 주 포인터(`pointer:coarse`)만 보고 `any-pointer`는 보지 않는다. 터치스크린 노트북은 주 포인터가 fine이라 마우스 규칙을 쓰고, 트랙패드를 붙인 iPad는 주 포인터를 coarse로 알리는 것으로 알려져 터치 대역과 터치 크기에 남는다. 안드로이드·크롬OS에서 마우스를 붙이거나 떼어 주 포인터가 실제로 바뀌면 `change`를 받아 크기 변화처럼 200ms 뒤에 대역을 바꾼다. 버튼 크기는 CSS가 같은 순간에 바꾼다. 묻는 대화상자나 전환 버튼은 없고, 기기를 떼면 원래 대역으로 돌아온다.

**태블릿 시트.** 세로 태블릿과 펼친 폴드에서 `tablet-sheet`는 문서 위에 목차·문서 탭·쪽 이동·보기 전환·검색·나란히 보기·핀 목록·설정을 둔다. 배율은 아래 도구 줄 왼쪽에 둔다. 쪽 목록은 탐색 줄 아래로 열리고 회전하면 현재 쪽 버튼이 있는 곳을 따른다. 목차는 문서 위에 겹쳐 열리며 핀 목록은 하단 시트다.

**짧은 화면.** 가로 휴대폰의 `short`는 탐색과 동작을 상단 한 줄에 둔다. 폭 820px 이하에서는 선택 아이콘만 보이고, 725px 이하에서는 [설정] 안의 [보기]에서 배율과 핀 표시를 조절한다. 680px 이하에서는 빌드 알림을 헤더 아래에 두어 설정과 선택이 겹치지 않게 한다.

**짧은 화면의 한 줄은 48px이다.** 탐색 줄과 도구 줄을 이어 붙이고 인스턴스 색 띠(4px) 아래 44px의 가운데에 모든 조작을 정렬한다. 목차 버튼은 40px 상자에 18px 아이콘을 두고 옆에 4px를 남겨 터치 영역을 확보한다. 상태 점은 16px 칸 가운데 8px 원이다. 상태 글과 [재빌드]의 글은 대문자 높이로 다듬어 아이콘과 가운데를 맞춘다. 쪽 표시는 검색·나란히 보기·설정 묶음 앞에 둔다. 줄의 양 끝은 이 대역의 가장자리 선(`--edge` 16px)과 잉크 선(`--ink` 28px)이다. 아래 패널과 페이지가 쓰는 선과 같다. 칩의 채움은 가장자리 선에서 끝나고, 목차 토글의 상자는 가장자리 선에서 시작한다. 토글 글리프의 잉크는 28.5px에서 시작한다. panel-left 글리프의 잉크가 상자 안 1.5px에서 시작하고 아이콘은 정수 픽셀에 그려지기 때문이다. 탐색 줄은 도구 줄이 시작하는 정확한 자리(`--bar1-w`, 올림 없이)에서 끝나, 둘 사이로 PDF가 비치지 않는다. 확인은 `ShortRow`다.

**여백 대칭.** 휴대폰 360·411·430, 가로 휴대폰 908×411·844×390, Fold 바깥·안쪽(세로·가로), 768×1024, 1180×820, 1024×768, 마우스 1440×900에서 밝게·어둡게로 잰 규칙이다. 허용 오차는 대칭·가운데 0.5px, 격자 선 0이다.

- 탐색 줄(펼친 화면·태블릿 시트·짧은 화면·데스크톱)은 컨트롤을 인스턴스 색 띠(4px) 또는 위 안전 영역 중 더 아래에서 시작하는 띠의 가운데에 둔다. 줄 아래 선은 높이 밖에 그림자로 그려 띠가 짝수 높이가 된다. 문서 링크와 보기 탭의 글은 대문자 높이로 다듬어 띠 가운데에 둔다(줄 상자 그대로면 굵은 '원고'가 1px 높다).
- 데스크톱은 문서 탐색 줄이 화면 양 끝까지 이어진다. 마우스 화면에서 오른쪽 아이콘 버튼은 32px 정사각형이고 이웃 버튼과의 간격은 4px다. 핀 패널과 손잡이는 탐색 줄 아래에서 시작한다.
- 펼친 화면의 탐색 줄과 문서 헤더 양 끝은 16px을 비운다. 터치 화면에서 열린 핀 패널 옆은 폭 조절 손잡이의 누름 영역까지 비운다.
- 데스크톱 탐색 줄에서 보기 전환과 분할·핀·설정 사이에는 구분선을 둔다.
- 시트 머리의 [닫기]와 [메뉴] 바닥의 [도움말]은 상자를 상자 선에 두고 글을 글자 선에서 끝낸다. 오른쪽 안쪽 여백을 11px로 두어 제 1px 테두리를 상쇄한다. 데스크톱의 가운데 도움말·휴지통은 [닫기] 상자가 안쪽 여백으로 9px 들어가 글이 제목과 같은 24px에서 끝난다. 데스크톱 [설정] 메뉴는 시트와 같은 두 선(12·24px)을 쓴다.
- 머리의 제목과 [닫기]는 대문자 높이로 다듬어 그 상자의 가운데를 맞춘다. 머리의 h2에는 대화상자 h2의 아래 여백(8px)이 없다. 남는 잉크 차이(0–0.7px)는 낱말과 크기마다 한글이 대문자 높이 위와 기준선 아래로 나가는 양이 달라서 생긴다.
- 핀 배지는 고정폭 숫자를 쓴다. 검토 버튼은 글과 수를 함께 가운데에 맞추고 비례 숫자를 쓴다.
- 펴진 시트의 높이는 정수 픽셀로 내린다(`round()`). 화면 높이의 비율이라 시트 윗변이 픽셀 사이에 서면, 정수 픽셀에 그려지는 도구 줄 아이콘이 줄 가운데에서 1px까지 비껴 서기 때문이다.
- 의도한 비대칭: 344px 이하 휴대폰 시트 줄의 오른쪽 칸 틈은 폭 예산으로 4px다(왼쪽 칸 8px). 고정폭 쪽 표시(`1 / 2쪽`)는 스크롤 중에 폭이 변하지 않게 남겨 두어 '1'의 옆 공간만큼 글이 비껴 선다. 시트 줄의 `[1/2 ▾]`는 상자 가운데가 정확하지만, 빗금이 기준선 아래로 내려가 잉크 가운데가 0.5–0.7px 낮다.

확인은 `SymmetryAudit`다.

**목차 여닫기.** 문서 탐색 줄의 `#nav-toc-toggle`은 같은 위치를 지킨다. 목차를 스크롤해도 오른쪽 경계 중앙에 왼쪽 꺾쇠(‹) 손잡이가 남는다. 핀 목록 손잡이(›)와 크기와 모양이 같고, 두 꺾쇠는 각각 패널이 접히는 방향을 가리킨다. 겹쳐 뜨는 목차는 경계 위아래도 눌러 닫는다. 넓은 화면에서는 손잡이나 경계를 끌어 폭을 조절한다. 손잡이를 4px 이상 옆으로 끌다 놓으면 패널이 접히지 않는다.

**접은 패널 다시 열기.** 문서 탐색 줄이 있는 화면에서는 목차나 핀 목록을 접으면 해당 화면 가장자리 중앙에 손잡이가 남는다. 왼쪽의 ›는 목차를, 오른쪽의 ‹는 핀 목록을 한 번에 연다. 펼친 폴드와 태블릿에서 핀 목록이 아래 시트로 열릴 때는 오른쪽 손잡이가 위를 가리킨다. 터치 영역은 44×44px이다. 휴대폰은 하단 도구 줄의 이동과 핀 목록 버튼을 쓴다.

- aria-expanded와 동작 이름을 갱신하고 Enter/Space로 누를 수 있다.
- 목차 오버레이(`mid` 대역과 `tablet-sheet`)에서 장·절을 고르면 그 자리로 이동하고 목차는 열어 둔다. 목차 버튼이나 경계의 닫기, Escape로 닫으면 초점이 버튼으로 돌아간다.
- 목차를 여닫기 전의 쪽과 쪽 안 비율도 복원한다.
- 중간 폭에서 목차를 펴고 핀 패널을 접어도 데스크톱 목차 저장값은 바꾸지 않는다.
- `wide`의 목차는 `pinPrefs.outlineClosed`를 따른다. 저장값이 없으면 마우스는 펼친 채, 터치는 접은 채 시작한다. 한 번 여닫으면 저장값이 이긴다. `mid` 대역의 목차는 늘 접힌 채 시작한다.

**지금 절 표시.** 목차 항목은 쪽 번호와 함께 그 쪽 안의 세로 위치(`frac`, PDF XYZ 목적지의 점을 그 쪽의 PDF.js 뷰포트로 옮긴 세로 비율, 위쪽 좌표가 없으면 0)와 왼쪽 끝(`x`, XYZ 목적지의 왼쪽 좌표, 없으면 비움)을 가진다(`destinationFraction`·`destinationLeft`). 절 표시줄 `#section-current`와 목차 강조는 화면 위에서 조금 내려온 읽는 선(보이는 높이의 1/4, 최대 160px)보다 위에서 시작한 항목 가운데 하나를 고른다(`outlineIndexAt`). 읽는 선 아래의 쪽은 스크롤뿐 아니라 배율로도 바뀌므로, 둘 다 다음 프레임에 절 표시와 쪽 수를 다시 고른다(`updateSectionStripSoon`). 읽는 선이 마지막 쪽의 끝을 지나도 읽는 쪽은 그 쪽이다(`readingSpot`). 휴대폰에서 문서 맨 끝까지 내리면 읽는 선이 마지막 그림을 지나 그 밑의 판정 줄이나 그 아래에 놓인다. 이때 읽는 쪽이 없다고 보면 쪽 번호가 1쪽으로 돌아가고, 그 줄은 읽는 쪽으로 표시되지 않으며 숫자 키도 듣지 않는다.

- **쪽이 먼저다.** 그 항목들이 가리키는 가장 뒤의 쪽만 본다. 읽는 선 위에서 시작한 제목이 지금 쪽에 있으면 지금 쪽이고, 없으면 항목이 있는 가장 가까운 앞쪽이다. 목차 순서가 쪽 순서와 다를 수 있기 때문이다. 상태별로 묶은 그림 문서의 목차는 `본문`(3·8·9쪽) 뒤에 `후보`(1·2·4…쪽)를 적는다. 목차 순서로 마지막 항목을 고르면 3쪽에서 2쪽 항목의 이름을 보인다.
- **그 쪽 안에서는 목차 순서가 읽는 순서다.** 그래서 목차에서 가장 뒤의 항목을 고른다. 2단 원고의 목차는 왼쪽 단의 제목을 먼저 적으므로, 쪽에서 가장 아래에서 시작한 제목이 아니라 목차에서 뒤의 제목이 지금 절이다.
- **같은 자리(같은 쪽에서 세로 위치와 왼쪽 끝이 모두 같은 곳)에서 시작한 항목끼리는 읽는 순서가 없다.** 2단 원고의 두 단에서 같은 높이에 선 두 제목은 왼쪽 끝이 달라 서로 다른 자리이고, 목차 순서를 따른다. 같은 자리의 항목 가운데 가장 깊은 단계만 남기고, 단계도 같으면 목차에서 앞의 것만 남긴다. 묶음 머리와 그 첫 그림이 같은 쪽 맨 위를 가리키면 그림 이름을 보이고, 한 그림이 `채택`과 `후보`에 함께 실려 있으면 목차가 먼저 적은 `채택` 항목을 보인다.
- **첫 제목보다 위(제목 쪽, 1쪽 맨 위)에서는 가장 앞쪽의 첫 항목을 보인다.** 쪽 번호만 보면 1·1.1·1.2가 모두 1쪽에서 시작할 때 1쪽 맨 위에서 `1.2`를 보이기 때문이다.

제목마다 자리가 다른, 쪽 순서로 적힌 목차(LaTeX 원고)에서 이 규칙은 "읽는 선 위에서 시작한 마지막 제목"과 같다. 두 단에서 같은 높이에 선 제목들, 같은 자리에 겹친 항목이 앞 항목보다 깊은 단계일 때(장 머리와 그 첫 절)도 같다(`SectionStrip`의 무작위 목차 대조).

**목차가 지금 절을 따라간다.** 목차 패널(`wide`의 패널, `mid`·`tablet-sheet`의 오버레이)은 지금 절 행이 다른 항목으로 옮겨 가면 그 행을 자기 보이는 범위로 끌어온다(`outlineFollow`). 그림 문서의 목차는 패널보다 몇 배 길어서 강조만 옮기면 강조가 보이지 않는 자리로 나간다.

- **목차만 움직인다.** `#outline`의 스크롤만 바꾸고 쪽 영역과 창은 그대로 두며 초점도 옮기지 않는다. `scrollIntoView`는 스크롤되는 조상을 모두 움직이므로 쓰지 않는다.
- **여백 48px를 늘 지킨다.** 행이 보이는 범위의 양 끝에서 48px 안쪽에 서 있으면 움직이지 않는다. 위 끝은 패널 위가 아니라 찾기 띠의 아래다. 여백에 들어서거나 밖에 있으면 끌어온다(`outlineRevealTop`). 아래로는 아래 끝에서 48px 떨어진 자리로 가고, 위로 갈 때 놓는 자리는 바로 다음 항목이 정한다. 여백에 들어서는 순간부터 따라가므로 목록은 행 하나씩 움직인다. 화면 밖으로 나간 뒤에야 따라가면 다음 행들이 여백을 다 쓰고 나서 한꺼번에 88px씩 움직인다. 목록의 두 끝에서는 더 갈 곳이 없으니 여백이 줄어든다. 위로 갈 때 패널 머리만 조금 남으면 맨 위까지 간다. 다만 맨 위에서도 행이 아래 여백 안쪽에 남을 때만 그렇게 한다. 절의 머리까지 보이려고 내려놓은 행은 맨 위로 가면 그만큼 더 내려가고, `tablet-sheet`에서는 접힌 시트의 막대 밑으로 들어갔기 때문이다.
- **위로 끌어올 때는 위의 두 행과 그 절의 머리를 보인다.** 마우스 화면의 행 간격은 28px이라 48px는 한 행 반이다. 그 자리에 두면 절의 둘째 항목부터 그 절의 머리(예: `비교판 · 14`)가 찾기 띠 밑에 가려 지금 행이 어느 절인지 보이지 않는다. 그래서 위로 끌어올 때는 그 행 위의 두 행(`OUTLINE_FOLLOW_ROWS_UP`)이 띠 바로 밑에 오게 놓는다. 그 행이 속한 절의 머리(항목의 `up`, 가장 가까운 윗 항목)와 그 위 두 행까지 그 행과 아래 여백과 함께 패널에 들어가면, 머리 위 두 행이 띠 바로 밑에 오게 놓는다. 그러면 그 절의 머리에 닿을 때까지 남은 행은 여백 밖에 있어 목록이 움직이지 않는다. 들어가지 않으면(절이 패널보다 길면) 두 행만 두고, 패널이 낮아 두 행도 들어가지 않으면 48px만 둔다. 놓는 자리만 이렇게 정하고 움직일지는 48px 여백이 정한다. 움직이는 기준까지 두 행으로 넓히면 낮은 패널에서 이웃한 두 행을 오갈 때 목록이 위아래로 번갈아 움직인다. 행이 여백 밖에 있으면 그 절의 머리가 가려져 있어도 움직이지 않는다. 아래로 갈 때는 그 행의 머리가 이미 위에 있으므로 이 규칙이 없다.
- **아래 막대에 가린 곳은 보이는 범위가 아니다.** `tablet-sheet`의 오버레이는 화면 아래 끝까지 내려가고, 접힌 시트의 도구 줄이 그 위에 떠 있다. 그래서 따라가기는 시트가 패널을 덮는 높이를 재어(`outlineFoot`) 보이는 범위의 아래 끝을 그만큼 올려 잡는다. 열 때도 따라갈 때도 지금 행은 막대 위로 온다. 막대 밑에 두면 강조된 행이 보이지 않고 눌리지도 않기 때문이다. 오버레이의 아래 안쪽 여백은 시트 높이(`--sheet-h`)만큼 커서, 목록 끝의 행도 막대 위로 올라올 수 있다. 막대와 오버레이의 자리는 그대로다. 다른 대역에서는 가린 높이를 재지 않는다. `mid`·`short`에서 접힌 핀 패널은 투명한 틀이라, 그 안에 뜬 위치 다시 잡기 배너가 패널 아래쪽에 걸쳐도 그 밑의 목록을 덮지 않는다.
- **짧게는 부드럽게, 멀리는 바로 간다.** 움직임은 부드럽고, 거리가 패널 높이보다 길면 바로 간다. 목차 순서와 쪽 순서가 다르면 다음 쪽의 행이 1,000px 넘게 떨어져 있기도 하는데, 그 길을 미끄러지면 행이 읽을 수 없이 지나갈 뿐이다. 동작 줄이기(`prefers-reduced-motion`)면 늘 바로 간다. 부드럽게 가는 중에 다음 행이 오면 가는 곳(`OUTLINE_AIM`)을 기준으로 재지만, 바로 가는 움직임은 지금 자리에서 잰다. 가는 곳은 움직임이 끝나거나 사람이 패널을 만지거나 찾기가 목록을 다시 그리거나 패널이 닫히거나 문서가 바뀌면 지운다.
- **사람이 목차를 만지는 동안에는 끌어가지 않는다**(`outlineHeld`). 마우스가 패널 위에 있을 때, 패널에서 휠·누름·터치·키·입력·그에 이어진 스크롤이 있은 뒤 3초 동안, 키보드가 행에 있을 때, 찾기 칸에 글이 있을 때다. 목차 폭 손잡이(`#outline-grip`)는 패널 옆에 있지만 같이 친다. 끄는 동안은 길이와 무관하게 붙잡고, 손잡이의 누름·키와 놓거나 취소한 때부터 3초를 센다. 마우스로 누른 행은 고른 뒤에도 초점을 갖지만 이것만으로는 붙잡지 않는다. 그러지 않으면 행을 한 번 누른 뒤로 목차가 내내 따라오지 않는다. 비어 있는 찾기 칸의 초점도 마찬가지다. 쪽을 눌러도 칸의 초점은 빠지지 않아서, 글을 지운 뒤에도 내내 멈춰 있게 된다.
- **놓으면 다시 따라간다.** 붙잡힌 동안 강조가 옮겨 갔거나 찾기가 목록을 다시 그렸으면, 마우스가 나가거나 3초가 지나거나 초점이 빠지거나 찾기 칸을 비운 뒤 3초가 지나면 지금 행을 끌어온다. 쪽을 누르면 초점이 행에 남아도 입력이 포인터로 바뀌어 키보드가 붙잡던 것이 풀리므로 그때도 끌어온다. 강조가 그대로면 사람이 옮겨 둔 자리에 둔다.
- **열 때는 지금 행에서 시작한다.** 패널이 화면에 나타나면(토글, 대역 변화) 포인터가 어디 있든 지금 행을 바로 보인다(찾기 칸에 글이 있으면 빼고). 아직 아무도 그 목록을 만지지 않았기 때문이다. 문서의 첫 목록도 바로 간다. 같은 문서의 새 빌드가 지금 절을 그대로 두면 목록을 옮기지 않는다.
- **비용은 강조가 옮겨 갈 때만 든다.** 프레임마다, 같은 절 안에서 쪽이 바뀔 때마다 위치를 읽지 않는다. 항목이 바뀔 때 행과 패널의 자리를 한 번 읽는다. 패널이 닫혀 있거나 휴대폰이면 읽지 않는다.
- **이동 시트는 위 부분을 제자리에 두고, 쪽 목록과 목차만 줄여 스크롤한다.** 시트를 열 때마다 목차는 접혀 있다. [목차 펼치기] (`#ns-outline-toggle`)를 눌러야 검색 칸과 목록이 나타나고, 그때 지금 절이 보이도록 맞춘다(`revealSheetOutline`). 열린 시트는 세로 한 줄로 쌓인다. 검색 행이 든 머리, 문서, 보기, 쪽 칸은 제 크기와 자리를 지키고, 그 아래 남은 높이를 쪽 목록과 목차가 나눠 쓴다(`shareSheetRoom`). 시트 전체를 스크롤하면 지금 문서와 쪽 칸이 머리 밑으로 올라가 숨고, 머리나 목록 끝에 반쯤 잘린 행이 남는다. 그래서 시트 자체는 스크롤하지 않는다.
  - **목차를 펼쳤을 때 나누는 차례.** 쪽 목록은 목차가 세 행을 가지는 동안 지금 쪽 둘레 다섯 행을 보인다. 자리가 모자라면 쪽 목록이 지금 쪽 한 행까지 줄고, 다음에 목차가 한 행까지 줄고, 그다음에 쪽 목록이 사라진다. 키보드가 올라와 시트가 낮아질 때가 이 경우다.
  - **온전한 행만 보인다.** 두 목록은 각각 지금 행 둘레의 온전한 행을 보이고(`rowsAround`, `outlineWindow`), 상자의 높이를 그 행들에 딱 맞춘다. 그래서 목록의 위아래 끝에서도, 목차의 찾기 칸 밑에서도 잘린 행이 없다.
  - **시트의 위 끝이 쪽마다 같다.** 목차가 다 들어가지 않으면 시트는 제 높이를 다 쓰고, 행에 맞추고 남는 자리는 목차 아래에 둔다. 찾기 칸에 글을 쳐 결과가 줄거나 하나도 없어도 시트는 그 높이를 지킨다(결과가 없다는 안내가 목차 자리에 선다). 손가락 밑의 찾기 칸이 움직이지 않게 하기 위해서다.
  - **다시 맞추는 때.** 찾기 칸에 글을 치면 첫 결과부터, 찾기 칸을 비우면 다시 지금 절에서, 키보드가 오르내려 시트 높이가 바뀌면 지금 절에서(찾는 중이면 목록 맨 위의 결과부터) 다시 맞춘다. 목록의 행은 제 내용만큼 높다(`grid-auto-rows: max-content`). 높이를 시트가 정하는 동안에는 두 줄로 줄인 이름(`overflow: hidden`)의 행이 44px로 줄어 글이 잘렸기 때문이다.
  - **아주 작은 화면만 시트가 스크롤한다.** 문서 목록이 길거나 화면이 아주 낮아 목차 한 행도 남지 않으면, 시트도 스크롤하되 온전한 부분 단위로만 내려간다(`sheetScrollStep`). 이때 지금 문서의 행(문서가 하나면 그 자리를 대신하는 보기 전환)은 머리 바로 밑에 붙어(sticky) 다른 부분 위에 보이고, 걸음은 다음 부분이 그 행 바로 아래에서 시작하는 자리에 선다. 문서 목록 전체가 올라갈 만큼 내려가야 하면 문서 행도 머리 밑으로 통째로 들어가며, 잘린 채 남지는 않는다.
  - 시트와 두 목록의 스크롤만 바뀌므로 쪽은 움직이지 않고, 초점은 시트(찾기 칸에 있었으면 찾기 칸)에 그대로 있다.

확인은 `OutlineFollow`와 `OutlineLogic`의 `test_a_row_comes_in_from_the_nearest_side_with_room_beyond_it`·`test_going_up_the_rows_above_and_the_sections_head_show_where_they_fit`·`test_two_rows_next_to_each_other_do_not_send_a_short_panel_back_and_forth`·`test_the_sheet_shows_whole_outline_rows_around_the_current_one`·`test_the_page_list_and_the_outline_share_the_room_in_whole_rows`, 그리고 `test_viewer_search`의 `SearchPhoneSheetStill`(WebKit 포함)이다.

**목차에서 고르기.** 목차(패널, 오버레이, 이동 시트)에서 항목을 누르면 그 항목으로 간다(`pickOutline`).

- **쪽 안에 자리가 있는 제목은 PDF 영역 바로 아래에 온다.** XYZ 목적지가 쪽 맨 위보다 아래인 제목은 PDF 영역의 위 끝(`popoverFreeArea`: 절 표시줄, 인스턴스 색 띠, 선택 모드 막대 아래)에서 8px 아래에 선다(`outlinePickTop`). 쪽 맨 위로 가면 쪽 아래쪽의 제목은 화면 밖에 남는다. 그러면 절 표시줄은 고른 이름을 보이는데 그 제목은 보이지 않아, 무엇을 골랐는지 알 수 없다. 제목이 쪽 끝 가까이 있으면 읽는 선이 그 쪽에 남도록 덜 올리고, 문서 끝에서는 스크롤이 닿는 데까지만 간다.
- **쪽 전체를 가리키는 항목과 그림 문서의 항목은 그 쪽에 도착한다.** 목적지가 쪽 맨 위이거나 Fit이면 쪽 전체를 가리킨다. 그림 문서는 쪽 하나가 그림 하나라, 목적지가 쪽 안을 가리켜도 쪽 목록과 같은 자리에 도착한다. 쪽 맨 위이고, 지도가 그림 몸체를 밝힌 그림 쪽이면 그 그림 위끝이다(§그림 쪽 도착).
- **고른 항목은 그 쪽에 닿은 뒤 그 쪽을 벗어날 때까지 강조와 절 표시줄에 남는다.** 같은 쪽의 다른 항목이 규칙상 이기더라도 사람이 고른 이름을 보이기 위해서다. 가는 동안에는 읽는 선을 따르고, 고정은 그 쪽에 닿을 때 시작한다. 고르는 순간 지금 쪽에서 고정을 확인하면, 다른 쪽의 항목은 스크롤이 닿기도 전에 풀린다.
- **그 쪽에 닿기 전에 가는 길이 끝나면 고른 것을 놓는다.** 사람이 스크롤을 넘겨받거나(휠, 터치, 쪽이나 스크롤 막대 누르기, 쪽에 초점이 있을 때의 스크롤 키), 창 크기가 바뀌거나, 다른 항목을 고르거나, 쪽이 다른 쪽에서 멈출 때다(`dropOutlinePick`). 놓지 않으면 나중에 그 쪽에 손으로 왔을 때, 그 쪽의 항목 대신 오래전에 고르고 닿지 못한 이름이 나온다.
  - **멈춤은 시간이 아니라 이동의 상태로 판단한다.** 스크롤이 250ms 동안 들리지 않으면 고른 것은 이동이 아직 가는 중인지 본다(`outlinePickRest`, `jumpOnItsWay`). 미끄러짐이 가고 있거나(이동 가드) 정착이 아직 그 자리에 닿지도 놓지도 않았으면(`arrivalSettle`) 더 기다린다. 뷰어는 스크롤을 프레임에서 듣는데, 바쁜 기계에서는 프레임이 늦어 쪽이 움직이는 동안에도 250ms가 지난다. 시간만 보면 첫 프레임 전에 고른 것을 놓아, 도착한 쪽에서 고른 `[후보] A5` 대신 같은 자리의 `[채택] A5`가 나왔다. 정착이 멈춘 미끄러짐을 마저 데려가는 이동(이동 중에 빌드가 들어와 읽는 자리를 되돌린 경우)도 같다. 이동이 끝났으면 읽는 선을 그때 다시 재어, 그 선이 고른 쪽에 있으면 닿은 것으로 하고 아니면 놓는다. 그 자리를 알릴 프레임이 아직 오지 않았을 수 있기 때문이다.

확인은 `SectionStripOutlineOrder`·`OutlinePickScroll`·`OutlinePickFigure`다.

**목차 찾기.** 목차 위의 찾기 칸은 패널·오버레이의 것(`#outline-search`)과 이동 시트의 것(`#ns-outline-search`)이 각각 자기 목록만 거른다.

- **패널의 찾기 칸은 늘 닿는 자리에 있다.** 목차가 지금 절을 따라가므로 목록은 맨 위에 있는 일이 드물고, 칸이 목록과 함께 올라가면 지금 행에서 시작한 패널에서 칸을 찾으려고 1,000px 넘게 되올라가야 한다. 그래서 칸과 키 안내는 패널 위에 붙는 띠다(`#outline-find`, 패널과 같은 바탕). 행은 그 밑으로 지나가고, 목록이 맨 위면 칸은 머리 아래 제자리에 있다. 띠가 높아지면(키 안내) 패널의 `scroll-padding-top`도 따라가서, 키보드가 옮겨 간 행이 띠 밑에 가려 멈추지 않는다.
- **키보드로 칸에서 결과로 들어가고 돌아온다**(`outlineFilter`). 칸에서 Enter는 첫 결과를 고르고(그 행을 누른 것과 같다) 초점도 그 행으로 간다. 칸이 비어 있으면(공백뿐이어도) Enter는 아무것도 하지 않는다. 비어 있으면 모든 항목이 늘어서 있어 첫 항목을 고른 것이 되기 때문이다. ↓는 고르지 않고 초점만 첫 결과로 옮긴다(빈 칸에서도 된다). 결과 위에서 ↑·↓는 한 행씩 움직이고(첫 행에서 ↑는 칸으로 돌아간다. 마지막 행에서 ↓는 그 자리에 머문다), Enter는 고르고(행은 버튼이다), Esc는 칸으로 돌아간다. 이 Esc는 오버레이나 이동 시트를 닫지 않는다. 칸에서의 Esc는 전처럼 그것들을 닫는다. 결과가 없으면 Enter와 ↓는 칸의 몫으로 남는다. 입력기의 키(조합 중인 키와 조합을 끝낸 키, §조합을 끝내는 키)와 Ctrl·Alt·⌘·Shift를 누른 키는 건드리지 않는다. 한글을 치다 Enter로 글자를 확정한 것만으로 첫 결과로 가 버리면 안 된다. 생략 안내(`.ol-more`)는 행이 아니라서 거치지 않는다. 이 키가 초점을 옮기면 입력을 키보드로 바꾼다(`html[data-input=key]`, §뜻과 모양의 포커스). 칸은 마우스로 눌러 글을 치므로 입력이 포인터인 채라, 그대로 두면 ↓로 간 행에 초점 링이 그려지지 않는다. 오버레이와 이동 시트에서는 고르는 순간 닫히고, 초점은 각각 목차 버튼과 시트를 열기 전 자리로 돌아간다.
- **칸은 키를 알리고 결과 수를 말한다.** 칸은 키 한 줄(`↓ 결과로 · Enter 첫 결과 · Esc 찾기 칸으로`)로 설명된다(`aria-describedby`). 마우스 화면의 패널에서는 칸에 초점이 있는 동안 그 줄이 칸 아래에 보이고(`#outline-hint`. 목록 위라서 누르는 도중에는 목록이 움직이지 않는다), 터치 화면과 이동 시트에서는 보이지 않되 스크린 리더는 읽는다. 칸을 칠 때마다 공손한 상태(`role=status`, `aria-live=polite`)가 결과 수(`결과 3개`)나 없음(`찾은 장·절이 없습니다.`, 말이 바뀔 때만 다시 쓴다: 같은 말을 쓸 때마다 다시 읽혔다)을 말하고, 칸이 비면 말하지 않는다(`outlineSay`). 두 칸이 각자 자기 짝을 가진다.
- **같은 이름이 여러 무리 아래 있으면 거른 결과에 무리 이름을 붙인다**(`outlineGrouped`). 거른 결과는 평평한 목록이라 부모가 보이지 않는다. 한 그림이 `채택`과 본문 그림 `Fig. 3` 아래에 함께 실려 있으면 `PL64`가 두 줄이다. 그 두 줄의 이름 위에 무리 이름을 `채택 ›`처럼 따로 한 줄로 얹는다(`.ol-grp`, 흐리고 작은 글자, 행 맨 위, 이름이 시작하는 열에서 시작한다. 행의 설명 `title`은 `채택 › PL64`다). 이름 앞에 이어 붙이면 `Fig. 3 · PL1 · … — 대안 4장` 같은 긴 무리 이름이 행마다 서너 줄을 차지해 훑어보기 어려웠다. 그래서 무리 줄은 한 줄이고 넘치면 말줄임하며(전체는 설명에) 행은 이름 줄에 그 한 줄만 더한다. 무리는 항목을 읽을 때 적어 둔 가장 가까운 윗 항목이다(`up`. 목적지가 없어 항목이 되지 못한 윗 항목은 건너뛴다). 번호와 제목이 모두 같은 항목이 서로 다른 무리 아래에 둘 이상일 때만 붙인다. 번호나 제목이 다르면 이미 다른 이름이고, 한 무리 안에서 같은 이름이 거듭되거나 맨 위에 있는 항목은 말할 무리가 없다. 찾은 행이 아니라 모든 항목에서 가려(항목이 바뀔 때까지 기억한다) 무엇을 치든 같은 행은 같게 읽힌다. 거르지 않은 목록은 깊이대로 들여 써서 무리가 이미 보이므로 붙이지 않는다.

문서 헤더가 있는 화면에서는 절 이름과 쪽 이동(`#section-page`)이 문서 칸의 왼쪽에 있다. 태블릿 시트에서는 문서 탭 옆에, 짧은 화면에서는 검색 앞에 쪽 이동(`#nav-page`)을 둔다. 휴대폰은 시트의 쪽 표시로 이동 창을 연다.

**읽는 한도와 생략 안내.** 뷰어는 PDF 목차를 앞에서부터 2,000개(`OUTLINE_MAX_ENTRIES`), 다섯 단계(`OUTLINE_MAX_DEPTH`, 맨 위가 0단계)까지 읽는다. 그림 문서는 쪽마다 항목이 있어 목차가 수백 개에 이르므로 한도가 작으면 뒤쪽이 말없이 잘렸다. 한도 안은 모두 그리고, 넘어서 읽지 않은 항목은 세어 둔다(`OUTLINE_CUT`, 목적지가 있는 항목만. 몇 단계 아래의 항목도 센다). 세어 둔 수가 있으면 목차(패널·오버레이·이동 시트)의 마지막 줄에 조용한 글로 알린다(`outlineCutNote`): `목차 항목 408개를 생략했습니다 — 읽는 한도는 2,000개, 5단계입니다`. 거르개 결과의 끝에도 `생략한 목차 항목 408개는 검색하지 않았습니다 — …`가 붙고, 찾은 것이 없을 때도 `찾은 장·절이 없습니다.` 아래에 붙는다. 읽지 않은 항목은 거르개가 보지 않았을 뿐 없다는 뜻이 아니다. 읽은 항목이 하나도 없는데 생략한 것만 있으면(이름 없는 조상 아래 깊이 한도를 넘은 항목) 목차 자리에 이 안내만 보이고 이동 시트도 목차 구획을 감추지 않는다. 생략이 없으면 아무 줄도 붙지 않아 LaTeX 원고의 목차는 그대로다. 이 줄은 이동하는 곳이 없으므로 행(버튼)이 아니라 글이다(`.ol-more`, `role="note"`, 탭 정지 없음). 어절 사이에서만 줄을 바꾼다.

- **한도는 비용에서 정한다.** 항목마다 행이 둘이다(패널과 이동 시트의 목록). 항목을 모두 읽는 시간, 처음 그리는 시간, 거르개에 글자 하나를 칠 때의 다시 그리기가 몇 프레임을 넘지 않는 크기가 2,000개다. 한도를 올리려면 이 세 가지를 PDF.js의 실제 목차로 다시 잰다.
- **지금 절이 바뀌어도 목록을 다시 그리지 않는다.** 읽는 선을 따라 절 표시줄이 쪽마다 바뀌므로, 그때마다 수천 행을 다시 짜면 스크롤이 끊긴다. 강조(`ol-active`, `aria-current`)만 옮긴다(`markOutline`). 항목을 눌러 고를 때(`pickOutline`)와 이동 시트를 열 때도 같다. 목록은 목차를 읽었을 때 이미 그려 두었기 때문이다. 거르개 때문에 보이지 않는 항목은 표시할 행이 없다. 목록을 다시 그리는 것은 목차를 새로 읽을 때와 거르개를 칠 때뿐이고, 거르개는 자기 목록만 다시 그린다.
- **목적지를 한 번에 풀지 않고 형제끼리 묶어 푼다.** 항목마다 PDF.js에 쪽을 묻는 왕복이 있어, 하나씩 기다리면 읽는 시간이 항목 수에 비례해 길어진다. 형제 100개씩 한꺼번에 묻고 순서대로 쌓는다(`OUTLINE_BATCH`). 한도에 닿으면 남은 형제는 풀지 않고 센다(`outlineCount`, 자체 스택).
- **풀리지 않는 목적지는 그 항목만 뺀다.** 이름 있는 목적지가 없거나 쪽 참조가 틀린 항목 하나 때문에 묶음 전체가 실패해 목차가 통째로 비면 안 된다. 그 항목은 쪽을 알 수 없는 것으로 보고 빼며(목적지가 없는 항목과 같다), 나머지는 그대로 읽는다.
- **새로 여는 문서가 오면 읽던 일을 멈춘다.** 다른 문서나 빌드가 화면에 오르면(`openVectorDocument`) 지난 문서의 목차를 읽던 일은 묶음 사이마다 그것을 확인하고 그친다. 첫 목적지를 푸는 동안 문서를 바꿔도 2,000개를 모두 묻던 일이 한 묶음(100개)에서 끝난다.
- **목차는 어느 문서·어느 빌드의 것인지 안다.** `OUTLINE_DOC`·`OUTLINE_BUILD`가 읽은 목차의 문서와 빌드를 적는다. 다른 문서가 화면에 오르면 지난 문서의 목차를 비우고(`outlineForget`) 이동 시트의 목차 구획도 감춘다. 같은 문서의 새 빌드는 새 목차를 읽을 때까지 지난 목차를 둔다. 그림 문서의 쪽 목록은 화면 빌드의 목차(`outlineOnScreen`)일 때만 그것으로 쪽 이름을 짓는다. 그 사이에 쪽 목록이나 이동 시트를 열면 meta 제목이 없는 쪽은 번호만 보이고, 목차를 다 읽으면 열려 있는 목록이 다시 그려진다(`refreshPageLists`, 초점은 있던 줄에 남는다).
- **지금 절을 찾는 일도 항목 수에 비례해 느려지지 않는다.** `outlineIndexAt`는 같은 쪽의 항목을 서로 모두 견주지 않는다. 같은 자리(높이와 왼쪽 끝이 같은 곳)의 항목은 가장 깊은 것(단계가 같으면 앞의 것) 하나만 남기고, 남은 것끼리만 견준다. 자리가 같을 수 있는 이웃만 찾으려고 남은 것을 두 줄로 세운다. 높이순과, 왼쪽 끝이 있는 것의 왼쪽 끝순이다. 경쟁할 수 있는 항목은 높이 ±1e-6 안이고 왼쪽 끝이 있으면 ±1e-3 안이므로, 두 줄에서 그 창을 이진 탐색으로 찾고 더 짧은 창만 훑는다. 그래서 높이는 같고 왼쪽 끝만 다른 항목이 몰린 쪽이나, 왼쪽 끝은 같고 높이만 다른 항목이 몰린 쪽도 선형이다. 한 창 안에 서로 다른 자리가 많이 몰려야(실제 쪽에는 없는 분포) 창을 모두 훑는다. 답은 쌍마다 견주던 규칙과 같다(`test_viewer_outline_cap.OutlineLogic`이 무작위 목차에서 대조한다. 자리가 몰린 분포도 따로 대조한다). 한 쪽에 항목이 2,000개일 때 어떤 분포에서도 한 번에 1ms 아래다.

확인은 `test_viewer_outline_cap.LongOutline`·`OutlineFilter`와 `OutlineLogic`이다(찾기 칸의 키와 무리 이름, 170·1,500·한도 개의 목차가 온전한지, 한도와 깊이 초과 수, 거르개의 안내, 실제 PDF의 목차, 줄이 다시 그려지지 않는지, 잰 값의 상한).

**번호와 인쇄 쪽 번호.** PDF outline에는 절 번호(`1.1`)와 인쇄 쪽 번호(`iv`)가 없다. 그래서 뷰어는 `GET /api/outline-labels`로 같은 빌드가 PDF와 함께 남긴 `.aux`의 목차 줄을 받아, 제목·계층·순서가 맞는 항목에만 붙인다(`mergeOutlineLabels`). 서버가 읽는 목차 줄의 한도(`LABELS_MAX`)는 목차 항목의 한도와 같은 2,000개다. 서버 쪽은 `.aux`를 읽는 일(`documents/reads.py`의 `outline_labels`)과 목차 줄을 해석하는 순수 파서(`documents/outline.py`)로 나뉜다. 응답 형식은 [api.md](api.md)에 있다.

**목차 행.** 목차 패널, 목차 오버레이, 이동 시트의 목차는 한 가지 행 규칙을 쓴다.

- **열은 목록이 갖고 행이 함께 쓴다**(`subgrid`). 열은 깊이마다 번호 열 하나, 제목, 쪽이다. 그래서 같은 깊이의 번호는 한 선에서 시작하고, 그 제목들도 한 선에서 시작한다. 행마다 제 격자를 두면 제목이 제 번호의 폭 뒤에서 시작해, 폭이 다른 `1.1`과 `2.3`, `1.9`와 `1.10`의 제목이 어긋난다. 한 깊이의 번호는 바로 위 깊이의 제목 선에 선다. 번호가 없는 깊이(`·`)의 열은 12px다. 쪽 열도 하나라 쪽 번호의 오른쪽 끝이 한 선이다.
- **번호, 제목의 첫 줄, 쪽 번호는 한 기준선에 선다**(`align-items: baseline`). 상자의 윗변이나 가운데를 맞추면 글자 크기가 다른 쪽 번호가 제목과 어긋나고, 여러 줄 제목에서는 번호가 가운데로 밀린다. 인쇄 쪽 번호는 접미사 없이 표시한다. 쪽 번호의 상자는 제 글자 크기(1em)라, 제목의 기준선에 서도 제목 줄 안에 머물고 행 높이를 늘리지 않는다.
- **행 높이는 정수 픽셀이다.** 줄 상자가 `--line-label`(§토큰)이라 그렇다. 데스크톱의 한 줄 행은 `--control-h-sm` 24px(줄 16 + 위아래 패딩 4)이고, 터치 행은 `--hit` 44px 이상이다. 행이 제 줄보다 높으면 줄을 행 가운데에 둔다(`align-content: center`). 이동 시트의 제목은 두 줄에서 자른다. 목차 위의 찾기 칸도 정수 픽셀이라(`--line-field`) 첫 행이 정수 픽셀에서 시작한다.
- 행 사이에는 4px 간격을 두어 선택·호버 배경이 붙지 않는다.

확인은 `OutlineRows`와 `OutlineColumns`다.

**중간 폭의 패널 기억.** 중간 폭에서 사용자가 [핀]·손잡이·Esc·밀어 닫기·Ctrl+\로 직접 여닫으면 `pinPrefs.midClosed`에 기억하고, 폭이 바뀌어도 유지한다. 저장한 선택이 없으면 오버레이와 문서 옆 패널 사이를 오갈 때 위 표의 기본값을 적용한다. 작성·편집 중인 메모가 있으면 패널을 열어 둔다.

**상단 공간.** 문서 링크는 한 줄을 유지하며, 들어가지 않는 링크는 통째로 `[+N ▾]`에 접힌다(§문서 링크가 넘칠 때). 중간 폭은 이름표를 [메뉴]에 두고, 보기 전환과 목차 버튼은 줄어들지 않는다. 탐색 줄 높이는 마우스 44px, 터치 48px이다. [원고 | 변경사항]은 두 버튼의 좌우 여백이 같고 선택한 면은 바탕에서 사방으로 4px씩 들어간다. 바탕의 모서리 반경은 10px이고 안쪽 반경은 여백을 뺀 6px다. 데스크톱은 탐색 줄의 아래 선이 패널 손잡이를 가로질러 도구 줄의 선과 이어진다. 첫 안내는 `wide`에서는 탐색 줄 아래에, `mid`에서는 본문 왼쪽에 뜬다. 안내 글은 클릭을 가로채지 않고 닫기 버튼만 입력을 받는다.

**compact에서 쪽 폭은 저장하지 않는다.** compact(`mid`·`narrow`)에서는 쪽 폭을 늘 화면에 맞추고 저장하지 않는다. −/＋를 누르면 그 레이아웃 동안만 유지한다. 접은 화면의 폭이 데스크톱 설정을 덮지 않게 하려는 것이다.

**쪽 좌우 여백은 같다.** compact에서 폭 맞춤한 쪽은 PDF 칸의 가운데에 있고, 좌우 여백은 `--edge`(휴대폰 12px, 그 밖 16px)다. 가장 넓은 쪽보다 좁은 쪽(그림 문서의 한 단 그림)은 그 칸의 가운데에 선다. 문서 옆 패널을 연 터치 화면은 오른쪽이 손잡이 히트를 비우는 40px라 왼쪽도 40px다(§패널 폭과 시트 높이). 마크 번호는 마크의 왼쪽 위 모서리에 작게 그린다(`--mark-badge`, 지름 15px, 터치도 같다). 마크 안으로는 6px, 아래로는 4px만 들어오고 나머지는 밖으로 나간다. 전에는 마크 왼쪽 바깥에 지름 22px(터치 26px)로 서서 같은 줄에서 마크 바로 앞의 낱말을 덮었다. 모서리의 작은 번호는 줄과 줄 사이에 걸쳐 덮는 글자가 적고, 가리는 것이 더 줄어야 하면 [핀 표시]로 마크를 모두 숨긴다. PDF의 글줄을 읽은 쪽에서는 번호가 같은 높이의 바로 옆 빈 자리로 비켜 선다(`badgeStep`). 줄 첫머리에서 시작하는 마크의 번호가 이렇게 왼쪽 여백에 서서 글자를 덮지 않는다. 비키는 거리는 번호의 높이까지다. 빈 자리가 그보다 멀면 모서리에 남는다. 줄 가운데에서 시작하는 마크의 번호를 여백까지 보내면 어느 마크의 것인지 눈으로 이어지지 않기 때문이다. 글줄 좌표는 쪽별로 저장해 배율이 바뀌어도 다시 쓴다(`pageInk`). 세 자리부터는 원을 마크 바깥쪽으로 늘려 숫자 양옆에 여백을 둔다. 필요한 자리는 그린 너비에서 마크 위로 들어온 6px을 뺀 폭이다(`markBadgeReach`). 쪽 왼쪽 여백과 마크의 쪽 안 위치를 더한 자리가 그 폭보다 좁을 때만 번호를 마크의 왼쪽 끝에 맞춰 그린다(`.mark.in`, `markBadgeIn`). 작성 중인 상자의 `+` 배지와 끊긴 동안 쌓인 핀의 배지는 상자 왼쪽 바깥에 `--pin-badge-size`(22px, 터치 26px)로 서고, 바깥으로 나가는 폭은 24px(터치 28px)이다. 여백과 폭은 마크가 있는 그 쪽의 것이다. 쪽마다 폭이 달라 가운데에 선 좁은 쪽은 여백이 넓기 때문이다. 쪽 번호(`.pg .no`)는 쪽 왼쪽 위 모서리 안에 있다. 쪽 아래의 판정 줄이나 요약이 그 쪽을 이름으로 말하는 쪽(`7쪽 · PL18`, §판정 핀의 **줄의 자리**)에는 그리지 않는다. 같은 말을 되풀이하며 그림 왼쪽 위의 제목을 덮기 때문이다. 가장 넓은 쪽보다 양쪽으로 번호 폭과 8px 이상 좁은 쪽(한 단 그림)은 번호가 쪽 밖 왼쪽, 쪽 위 끝과 같은 높이에 선다(`.pg.no-out`, `pageNoSides`). 모서리 안의 번호가 좁은 그림의 제목 첫머리를 가렸기 때문이다. 가장 넓은 쪽과 쪽 크기가 모두 같은 원고의 쪽은 칸이 넓어도 그대로 모서리 안이다. [선택] 모드에서 배지의 44px 누름 영역이 쪽 글자 위로 넘어와 있어도, 그 위에 닿은 손가락이 움직이면 상자를 그린다(`DRAG.badge`). 그 끌기를 놓을 때의 click은 배지의 것이 아니다(유령 클릭). 좁은 쪽에서는 배지 영역이 왼쪽 가장자리의 큰 부분을 덮어 거기서 끌 수 없었기 때문이다. 움직이지 않은 탭은 여전히 배지의 것이다. 자리가 모자랄 때만 바깥 배지가 PDF 칸 밖으로 나가 잘리고, 안으로 들인 배지는 가리키는 글자를 더 덮기 때문이다. 실제 원고의 글은 쪽 폭의 6% 안팎에서 시작하므로 12px 여백에서도 배지가 바깥에 남고, 44px 여백의 데스크톱에서는 쪽 끝의 마크도 바깥이다. 쪽 폭이나 여백이 바뀌면(확대·다시 맞춤·대역 변경) 다시 정한다. 데스크톱(`wide`)의 여백은 그대로다(`EvenPageMargins`).

**도구 줄에서 모양이 뜻하는 것.** 문서 탭의 밑줄은 현재 문서를 뜻한다. 원고·변경사항처럼 하나만 고르는 선택지는 중립색 바탕 하나에 묶고 선택한 칸만 밝기와 글자색을 달리한다. 패널은 열렸을 때 아이콘 바탕을 옅게 물들인다. 선택과 펼침 상태는 각각 `aria-pressed`와 `aria-expanded`로 전달한다. 일반 동작은 투명한 바탕에 놓고 마우스를 올릴 때만 중립색으로 채운다. 저장처럼 그 자리에서 마칠 동작은 진한 색을 쓴다. 아래 화살표는 목록이나 도구를 열고, 오른쪽 화살표는 하위 화면으로 가고, 왼쪽 화살표는 상위 화면으로 돌아간다. 톱니바퀴는 설정, 핀은 목록, 분할 사각형은 나란히 보기다. 숫자는 각 버튼의 일부다.

**아래 막대의 기준점.** 휴대폰과 태블릿에서 접힌 시트는 `minmax(0,1fr) 44px minmax(0,1fr)` 세 칸이다. 왼쪽에 쪽 이동과 보기, 가운데에 손잡이, 오른쪽에 선택과 핀 버튼을 둔다. 시트를 펼치면 왼쪽에 목록 탭이 오고 핀 버튼이 닫기로 바뀐다. 손잡이는 위쪽 가운데에 남는다. 상태 버튼은 필요할 때만 오른쪽 끝 버튼 바로 앞에 나타난다.

**상태는 한곳에 모은다.** 대역에 따라 하나의 상태 요소(`#status`)를 옮긴다(`placeStatus()`). 휴대폰·태블릿 시트에서는 상태가 있을 때만 핀 목록 버튼 앞에 아이콘 버튼(`#status-dock`)을 둔다. 44px 칸 안에 28px 높이로 그리며 누르는 영역은 44px 정사각형이다. 가장 우선하는 항목의 아이콘과 접근성 이름을 쓰고 한 건이어도 누르면 전체 내용과 동작을 보여 준다. 일반적인 검토 요청은 검토 탭의 수로만 알리고(핀을 찾는 동안 그 수는 찾은 수다, §핀 찾기), 다른 소식과 함께 오거나 경고가 있으면 상태 목록에도 남긴다. PNG 표시와 동기화 성공만으로는 시트에 상태 버튼을 만들지 않는다. 짧은 화면에서는 위 한 줄의 보기 전환과 쪽 표시 사이에 짧은 글로, 문서 헤더가 있는 화면에서는 핀 패널의 상태 줄(`#status-wide`)에 둔다. 데스크톱(`wide`)은 상태 칩 줄(`#bar2`)이 빌드·동기화 상태를 말하고, 그 바로 아래 40px 줄(`#status-wide`)이 메시지(§알림 자리)와 변경 없음만 싣는다(`statusShown`). 시트 입력 칸이나 판정 이유에 초점이 있는 동안에는 상태 버튼을 숨긴다.

- 한 번에 하나를 우선순위대로 보인다(`statusList()`, `STATUS_KIND`). 오류 메시지(새것부터, §알림 자리) → 빌드 실패·LaTeX 오류 → 연결 끊김 → 쌓인 오프라인 핀(§끊긴 채 보기와 핀 쌓기) → 서버가 다른 Limn을 돌림(§새 소식) → 나머지 메시지(새것부터) → 빌드 중·쪽 그리는 중 → main 동기화 막힘 → 변경 없음 → 원고가 PDF보다 새로움 → main 동기화 중 → PNG로 보는 중이다. 빌드가 도는 동안은 낡음을 세지 않는다. 그 빌드가 곧 낡음을 푼다. 변경 없음은 이 탭이 누른 재빌드가 바뀐 것 없이 끝났다는 답이다([build-sync.md](build-sync.md) §따뜻한 LaTeX와 변경 없는 재빌드). 6초 보이고 사라지며, 그동안은 낡음을 세지 않는다. 방금 그 재빌드가 새것이 없다고 답했기 때문이다.
- 시트 이외의 대역에서는 둘 이상이면 첫 항목 끝에 `+N`이 붙는다. 누르면 모든 항목이 동작과 함께 44px 행으로 펼쳐진다. 바깥 누르기·Esc·뒤로 가기·행의 동작이 접는다. 접히면 초점은 시트의 상태 버튼이나 줄의 `+N`(없으면 줄의 첫 컨트롤)으로 돌아온다. 열린 동안 새 메시지가 와 줄과 `+N`이 다시 그려지면 초점이 페이지로 떨어져, 다음 Tab이 맨 위에서 시작했다. 행의 동작이 초점을 다른 곳에 두면 그대로다.
- 목록은 줄 위로 열린다(짧은 화면의 위 줄에서는 아래로). 그쪽에 목록 전체가 들어갈 자리(창 끝 8px까지)가 없으면 반대쪽에 열고, 어느 쪽에도 없으면 넓은 쪽에 열어 그 자리만큼 자르고 행을 그 안에서 스크롤한다(`statusListUp`, `placeStatusList`). 데스크톱의 줄은 위에서 약 114px라, 늘 위로 열리던 목록은 행 넷 가운데 위 둘이 창 밖(top −76px)으로 나가 그 [되돌리기]를 누를 수 없었다(#314). 자리는 창 전체가 아니라 보이는 부분(`visualViewport`: 레이아웃을 줄이지 않는 키보드, 핀치 확대)에서 센다. 창 전체로 세면 아래 행이 그런 키보드 뒤에 섰다. 열린 채 행이 바뀌거나(새 메시지가 오거나 빠질 때: 줄 위에 행 둘로 열린 목록은 행이 늘어도 그 좁은 자리에서 스크롤했다) 창이나 보이는 부분의 크기·위치가 바뀌면 다시 자리를 잡는다. 스크롤한 자리는 그대로다. 가로로는 줄 위에 가운데로 서고(최대 640px), 데스크톱에서는 목록의 오른쪽 끝이 줄의 오른쪽 끝을 따라 행의 [되돌리기]·[x]가 줄의 것 바로 아래에 서고 왼쪽으로 뻗는다(보이는 부분 끝 8px 안). 창 가운데에 서면 줄에서 약 350px 왼쪽, PDF 위에 떴다. 확대한 화면에서는 가로로도 보이는 부분 안(끝 8px)에 들도록 좁히고 옮긴다. 좁아진 행에서 글이 버튼 곁에 6em도 남지 않으면 버튼은 글 아래 행의 끝으로 내려간다. 2배 확대한 휴대폰의 179px 목록에서 [되돌리기]와 [x] 곁의 글은 폭이 0이 되어 한 글자씩 줄을 바꿨고, 한 행이 685–806px였다(#322). 목록은 적어도 한 행 높이지만 보이는 부분보다 높지 않고 그 밖으로 나가지 않는다. 한 행이 줄 곁의 자리보다 높으면 목록은 보이는 부분의 끝에서 줄 위로 들어온다. 그 행만큼 높던 목록이 창 위로 418–639px 나갔고, 첫 행에 가는 초점이 확대한 화면을 그리로 끌고 갔다. 목록은 보이기 전에 자리를 잡는다(열린 채 그리되 아직 모달이 아닐 때 재고, 그 자리에서 모달로 보인다). 먼저 보이면 첫 행에 가는 초점이 자리 잡기 전의 자리로 화면을 끌고 가, 줄을 확대해 보던 휴대폰에서 줄이 화면 밖으로 나갔다.
- 동작은 항목마다 하나다. 원고가 더 새로우면 [재빌드](LaTeX 문서이고 `viewer` 역할이 아닐 때만, 그 줄의 강조 하나), 빌드가 실패했으면 [보기](시트를 펴고 오류 패널을 연다), main 동기화가 막혔으면 [이유], 변경 없음이면 [그래도 빌드](남겨 둔 LaTeX 부산물을 지우고 처음부터 빌드한다, `force=1`)다. 메시지는 제 동작과 [x]를 단다. 변경 없음의 답과 그 동작은 모든 대역에서 이 줄에 둔다.
- 글을 직접 보이는 상태 줄에서는 먼저 긴 글을 넣고, 칸에 들어가지 않으면 짧은 글로 바꾼다. 그래도 넘치면 끝에서 말줄임한다. 글자는 12px 흐림이다.
- 빌드 중에는 상태 버튼이나 줄의 아랫변에 2px 진행 막대가 있다. 메시지나 오류가 빌드보다 앞서 줄에 서 있어도 막대는 빌드와 함께 나타나고, 차고, 사라진다. 빌드가 셀 수 있는 일의 진행(`progress`, 쪽 그리기에서 다 그린 쪽 수, [build-sync.md](build-sync.md) §진행 폴링)을 주면 그 몫만큼 채우고, 아니면 끝을 모르는 막대(30% 띠가 1.2초에 한 번 지나간다)다. `progress` 가 없는 옛 서버의 응답도 끝을 모르는 막대다. 지난번 걸린 시간은 예측이 아니라 참고값이라 막대를 채우는 데 쓰지 않고 글의 `(지난번 67초)`로만 보인다. 움직임 줄이기에서는 띠 없이 옅은 바탕만 남는다.
- 화면 낭독기는 항목의 종류가 바뀔 때만 읽는다. 초와 쪽 수는 실시간 낭독 영역에서 빼고, 진행 막대는 `role="progressbar"`다.
- 상태 줄은 상태 칩 줄의 compact 얼굴이다. 칩이 바뀔 때마다 그 칩이 나온 상태(빌드 응답, 빌드 오류, 라이트 폴링 실패, meta의 `stale_build`·`sync`, 벡터 렌더 실패)로 다시 그린다.

**작은 화면의 도구는 아래 시트다.** 이름표와 [닫기]는 스크롤해도 머리에 남는다. [문서]에서만 문서 정보를 보인다. 네 묶음 중 선택한 도구만 화면과 Tab 순서에 들어간다. 다른 묶음을 골라도 시트 안에 머문다.

**데스크톱은 누른 버튼 아래에 연다.** 메뉴 폭은 360px이고 화면 가장자리에서 8px 안쪽에 둔다. 현재 문서 탭은 문서 동작을 열고 다른 문서 탭은 문서를 바꾼다. Esc나 바깥 누르기는 처음 연 버튼으로 초점을 돌린다.

**시트는 열리면 시트 자체가 초점을 받는다.** [메뉴], 이동 시트, 도움말, 휴지통, 접근 관리는 `tabindex="-1"`인 대화상자이고, 열 때 초점을 첫 컨트롤이 아니라 대화상자에 준다(`showSheet`). 테두리는 그리지 않는다. 첫 컨트롤에 초점을 주면 실제 휴대폰 브라우저는 탭으로 열 때도 `:focus-visible` 테두리를 그린다. 에뮬레이터에서는 키보드에만 켜져 드러나지 않는다. 메뉴에서 연 도움말·휴지통·접근 관리에서는 첫 Tab이 [메뉴]로, 다음 Tab이 [닫기]로 간다. [메뉴]와 Esc는 상위 메뉴에서 직전에 누른 항목으로 돌아간다. 직접 연 화면은 첫 Tab이 [닫기]로 간다. 이동 시트는 초점을 옮기지 않고, 쪽 목록과 목차만 제 안에서 스크롤해 지금 쪽과 지금 절을 보인다. 그 위의 지금 문서 행과 쪽 칸은 제자리에 남는다(`revealSheetOutline`, `SheetFocus`).

**도움말의 안내서.** 도움말 제목 바로 아래 첫 줄은 온라인 사용 안내서로 가는 링크 `[사용 안내서]`와 그 안내서가 다루는 범위(첫 핀부터 검토, 설치·공유, 문제 해결까지)다. 도움말은 한 화면짜리 요약이라, 처음 쓰는 사람과 설치·공유를 찾는 사람이 열자마자 더 긴 설명으로 갈 길을 보게 한다. 링크는 화면 언어의 안내서를 연다. 한국어는 `https://dartworklabs.github.io/limn/ko/`, 영어는 `https://dartworklabs.github.io/limn/`이고, 표는 [`js/platform/i18n.ts`](../../src/limn/viewer/js/platform/i18n.ts)의 `GUIDE_URL`이며 `i18nStart`가 시작할 때 `href`를 채운다. 언어를 바꾸면 페이지를 다시 읽으므로 한 번이면 된다. 바깥 사이트라 새 탭으로 열고(`target="_blank"`, `rel="noopener noreferrer"`), 글 뒤에 바깥 링크 표시 `external-link` 아이콘(14px)을 둔다. "갈 수 있다"를 알리는 화살표는 두지 않는다. 링크임은 Markdown 화면의 링크처럼 주 색(`--primary`)과 밑줄로 읽힌다. 누름 영역은 마우스 24px(`:where(#help-guide)`), 터치 44px(`.hit`)다. 아래 시트(compact)에서는 이 줄이 시트의 고정 머리 바로 아래에 있다. 그래서 줄 위에 4px를 두어 마우스의 가운데 기준 24px가 머리에 닿지 않게 한다. 터치의 44px는 그만큼 띄워도 머리에 가리므로 링크 윗변에서 아래로 넓힌다. 줄은 낱말 사이에서만 바꾸고(`word-break: keep-all`, `text-wrap: pretty`) 링크는 한 줄로 둔다. 안내서의 게시는 [workflow.md](workflow.md) §사용 안내서 게시가 맡는다. 확인은 `HelpGuideLink`다.

**도움말의 표.** 가운데 대화상자로 뜨는 도움말(compact가 아닌 화면)은 표(휴대폰·태블릿, 단축키, 용어)의 첫 열 폭이 같다(`10.5em`). 그래서 키나 용어의 설명이 대화상자를 따라 한 선에서 시작한다. 표마다 제 내용으로 폭을 정하면 설명이 표마다 다른 자리에서 시작한다. compact의 아래 시트는 폭이 좁아 표가 제 내용대로 나눈다. 표의 줄은 정수 픽셀이고(`round(1.55em, 1px)`) 칸 사이 선은 칸의 것이다(`border-collapse: separate`). 합친 선은 절반이 표 밖에 걸려 줄마다 반 픽셀에 선다. 대화상자의 최대 높이도 정수 픽셀로 내린다. 아래 시트는 화면 바닥에 붙으므로 높이에 소수가 있으면 윗변과 그 안의 모든 줄이 픽셀 사이에 선다. 확인은 `DesktopGrid.test_the_helps_tables_share_one_key_column`과 `test_the_panel_and_what_opens_from_it_stand_on_whole_pixels`다.

**터치의 도움말.** 터치 기기에서는 도움말의 단축키 표(Ctrl·휠·Alt+1…9)를 숨기고(`.kbd-only`) 휴대폰·태블릿 표만 둔다. '한 바퀴'의 첫 단계도 드래그 대신 'PDF를 길게 누르거나 [선택]을 켜고 끌어서 고릅니다'이고(`.touch-only`), 저장 단계의 ⌘ Enter는 숨긴다. 판정 낱말도 같다. 마우스 화면(`(hover:hover) and (pointer:fine)`, `KEY_MARK_SCREEN`)에서만 설명 끝에 `· 단축키 1`을 붙이고 `aria-keyshortcuts`를 둔다. 휴대폰에서 길게 눌러 본 설명이 누를 키도 없는 `단축키 1`로 끝났다(#315). 범위 단계는 어느 레이아웃에서나 범위 발췌의 문장이다(스테퍼가 없다). compact에서 도움말과 휴지통은 [메뉴]·이동 시트와 같은 아래 시트다. 머리도 넷이 같다. 맨 위 잡이 띠와 제목·[닫기] 줄이 시트 위에 붙어 있어 스크롤해도 남는다(`OneSheetHead`). 그래서 긴 안내를 스크롤해도 [닫기]가 사라지지 않는다. 휴대폰에서는 전체 폭, 그 밖에서는 640px 칸이고, 바깥을 누르거나 아래로 끌거나(`sheetPull`) 뒤로 가기로 닫는다. 마우스 데스크톱은 그대로다(`SheetEdgeGrid`).

**대화상자는 바깥을 누르면 닫힌다.** [메뉴]·이동 시트·도움말·휴지통이 모두 같다(바깥 = 대화상자 상자 밖의 배경).

**핀 카드는 아코디언이다.** 접힌 카드는 머리 한 줄(`No. N · 쪽 · 자리` 링크 ··· 답글 수·작성자 아바타·접기)과 그 아래 메모 미리보기 두 줄(`.sum`)을 보인다. 종류·담당·상태 가운데 기본값(수정 요청 · 에이전트 · 열림)과 다른 것이 있는 핀은 미리보기 아래에 사실 줄(`.card-meta`) 한 줄을 더 보인다. 링크와 칩이 아닌 곳을 누르면 어디든 태그·메모·버튼이 펼쳐진다(`openTappedCard`). 작은 꺾쇠를 찾아 누르지 않아도 된다.

- 미리보기는 머리 줄과 따로 두 줄을 받는다. 머리 줄의 남은 폭만 주면 '[C…'처럼 한 조각만 보인다.
- 접힌 카드에는 댓글 머리가 없다(§패널 정리 **핀 카드**). 그래서 작성자 아바타가 머리 줄에 남고, 미리보기는 메모를 쓴 때로 시작한다. 7일이 안 됐으면 상대 시각(`14시간 전`), 그 뒤로는 절대 시각이다(§뜻과 모양). 기록된 작성자가 없는 옛 핀은 머리 줄에 아바타가 없다.
- 검토 대기 카드는 미리보기 앞에 '내 확인 차례 · '를 붙이지 않는다. 청색 점이 이미 상태를 말한다.
- 마크 배지를 누르면 열려 있는 목록에서 해당 카드를 펼친다. 접힌 목록은 미리보기의 번호 옆 화살표를 눌러야 펼쳐진다. 카드 머리가 도구 줄이나 고정된 구획 제목에 가리면 그 아래로 옮긴다. 긴 스레드는 머리와 첫 댓글부터 보인다.
- 지금 문서의 접힌 카드에서 미리보기나 빈 곳을 누르면 원고도 해당 위치로 간다. 꺾쇠는 카드만 접고 편다. 다른 문서의 미리보기, 변경 보기, 메모·수정·답글 작성 중에는 카드만 펼친다.
- `wide`의 카드는 접지 않고 늘 펼쳐 둔다(`.sum`과 접기 버튼이 없다).

**핀을 연이어 읽기.** 원고의 번호와 카드 머리의 번호·[보기]는 같은 핀을 고른다. 선택한 카드는 `aria-current`와 왼쪽 표식으로, 원고의 번호는 고리로 표시한다. 그 구획에 카드가 둘 이상이면 고정된 목록 도구 줄에 [이전 핀]·현재 순번과 전체 수·[다음 핀]이 보인다. 현재 목록의 정렬과 필터를 그대로 따르고 양 끝에서 멈춘다. 자동으로 펼친 카드는 다른 핀으로 갈 때 접힌다. 직접 펼쳐 둔 카드와 작성 중인 수정·답글은 그대로 둔다.

- 원고와 핀 목록을 함께 보인다. 시트와 상태 줄, 옆 패널과 손잡이를 뺀 자리가 기준이다. 원고 번호를 눌렀을 때 그 자리가 이미 다 보이면 그대로 두고, 카드에서 이동하면 첫 조각이 보이는 높이의 30% 지점에 오도록 한다. 조각이 크면 시작 부분과 번호부터 보이고, 확대했을 때는 필요에 따라 가로로도 이동한다.
- 화면을 가득 채운 시트는 핀을 볼 동안 화면 높이의 64%까지 내려온다. 저장한 높이는 그대로다. 손잡이를 움직이면 직접 고른 높이가 우선한다. 가로로 돌려 옆 패널로 바뀌어도 목록을 열어 둔다. 겹치는 옆 패널에서는 패널 왼쪽에 원고를 맞춘다.

**사실 줄은 기본값과 다른 것만 그린다.** `질문`, `담당 Bob Park`·`담당 나`·`담당 미지정`, `처리 중`·`검토 대기`·`다시 열림`·`위치 잃음`을 ` · `로 이어 12px 한 줄(18px)에 흐린 글자색(`--muted-foreground`)으로 쓴다. 카드에서 가장 조용한 글이라, 카드는 머리 링크 → 메모 → 사실 줄 순으로 읽힌다. 카드 글자색으로 쓰면 그 위의 메모보다 진해 요청보다 먼저 눈에 든다. 흐린 색도 카드 바탕과의 대비가 밝은 테마 7.4:1, 어두운 테마 8.9:1이라 작은 글자의 AA(4.5:1)를 넘는다. 수정 요청·에이전트·열림은 그리지 않는다. 그래서 기본값뿐인 핀의 접힌 카드는 줄이 없고, 줄이 생기기 전과 같은 높이다(터치 73px, 미리보기가 두 줄이면 92px. 마우스 57px·76px).

- 기본값을 그리지 않는 까닭은 높이와 소음이다. `수정 요청 · 담당 에이전트 · 열림`을 카드마다 그리면 거의 모든 카드에 같은 줄이 되풀이되고, 그 한 줄이 카드마다 18px를 써서 시트에 드는 카드가 4분의 1쯤 준다. 다른 것만 그리면 줄이 있다는 것 자체가 '이 핀은 볼 것이 있다'는 표시다.
- 그리지 않은 기본값도 줄 안에 화면 낭독기용 글자(`.sr-only`)로 남는다. 카드마다 종류·담당·상태 셋을 모두 읽는다.
- 열림은 점의 색(과 그 이름)에 맡기고, 나머지 상태는 낱말로도 쓴다. 다시 열린 핀은 점이 열림과 같은 초록이라 색으로는 갈리지 않고, 처리 중의 호박색과 열림의 초록은 적록 색각에서 섞인다(§상태 표현: 어느 상태도 색만으로 가르지 않는다).
- 사실 줄이 있는 접힌 카드는 미리보기를 한 줄만 보인다. 줄이 미리보기의 둘째 줄 자리를 받으므로 카드는 91px이고, 어떤 접힌 카드도 미리보기 두 줄짜리 기본 카드(92px)보다 높지 않다. 치르는 값은 둘이다. 메모가 한 줄인 핀은 사실 줄만큼 18px 높아지고, 메모가 긴 핀은 미리보기 한 줄을 내준다.
- 종류와 상태는 줄이지 않고, 담당 이름이 남은 폭을 받아 넘치면 말줄임한다. 줄인 이름도 글자 전체가 요소에 남아 화면 낭독기 이름과 설명(툴팁)은 그대로다.
- 머리 줄에 사실을 두지 않는 것은 폭 때문이다. 카드 안쪽 폭은 휴대폰·펼친 화면 패널·데스크톱 패널에서 270–342px이고(태블릿 시트의 640px 칸만 넓다), 머리 줄은 링크·답글 수·접기만으로 찬다. 320px 카드에서는 사실이 셋이면 이름이 사라지고(`질문 · 담당 · 검토 대기`), 답글 수가 있으면 `담당 Bob Park` 하나도 `담당 Bob P…`로 줄어든다.
- 터치에서 사실 줄에는 누르는 것이 없다. 담당은 접힌 카드에서도 펼친 카드에서도 글자이고 [수정]으로 바꾼다(§담당 **카드**). 18px 줄에서 44px 히트는 위로 13px를 넘겨 미리보기 줄의 아래 절반(긴 이름이면 거의 전부)을 덮었고, 펼치려고 미리보기를 누른 손가락이 편집을 열어 키보드를 올렸다. 접힌 카드를 누르면 펼치기만 한다. 줄에 위아래 12px를 주어 히트를 담는 길도 버린다. 그 카드만 이웃보다 24px 높아진다.
- 검토 대기 카드의 확인 권한 안내 문장(`.review-access`)은 동작 줄처럼 접힌 카드에서 숨긴다.
- 미리보기 한 줄은 정수 픽셀(19px, `round(down, 1.5em, 1px)`)이라 접힌 카드의 높이가 정수다. 19.5px면 카드 하나 걸러 머리 줄이 반 픽셀에 서고, 정수 픽셀에 그려지는 아이콘이 그 줄의 글보다 0.5px 낮다. 메모가 빈 핀의 `(메모 없음)`은 접힌 미리보기와 펼친 메모 모두 줄 높이를 1로 두어 그 줄을 늘리지 않는다. 작은 글자의 줄 상자가 접힌 줄을 20px로(카드 74px), 펼친 메모를 23px로(카드가 1px 높다) 밀었다.
- 펼친 카드도 같다. 메모 줄은 본문의 1.55를 정수 픽셀로(`round(1.55em, 1px)`, 14px에서 21.7 → 22), 스레드 글 줄은 19px로 둔다. 그래야 그 아래 카드가 정수 픽셀에서 시작하고, 데스크톱 머리 줄의 글과 아이콘이 카드마다 같은 자리에 그려진다.
- 터치에서 머리 줄의 상자는 그려지는 32px다(`calc(var(--hit) - var(--space-3))`: 44px 컨트롤에서 카드 여백·미리보기와 나눠 쓰는 12px를 뺀 값). 가운데 둔 44px 컨트롤(링크·답글 수·접기)이 줄 위아래 6px를 스스로 넘긴다. 그래서 줄 아래 블록이 격자에서 시작한다: 미리보기 0, 배지 4px, 드래그한 글자 줄 8px. 넘침을 음수 여백(-6px)으로 줄에 두지 않는다. 격자 밖 리터럴이고, 줄 상자가 미리보기 안으로 6px 들어간다.
- 머리 줄의 링크 글과 답글 수는 대문자 높이로 다듬어(`text-box`) 상태 점·답글 아이콘·꺾쇠와 한 가운데 선에 선다(§글자 가운데). 줄 상자 그대로면 글이 점보다 0.3–0.8px 높고 시스템 글꼴에서는 2px까지 벌어진다. 사실 줄의 낱말도 하나씩 다듬어, 한 줄 높이(`min-height: 1lh`)의 줄이 그 대문자 높이를 가운데에 둔다. 줄 상자의 기준선에 세우면 Pretendard에서 0.3px 높고 폴백 글꼴에서는 글꼴마다 다르다.
- 마우스의 머리 줄(`No. N`·줄 범위·`N쪽`)도 대문자 높이로 다듬고, 다듬은 줄 위아래에 4px(`--space-1`)를 둔다. 초점 고리는 상자 바깥에 그려지므로 그 4px가 고리를 글자에서 떼고 밑줄을 고리 안에 둔다. 대문자 높이만 남긴 상자(8.5–9.9px)는 고리가 숫자에 닿고 밑줄이 고리 밖에 떨어졌다.
- 데스크톱 머리 줄은 배율 1·2 모두 대문자 높이 가운데가 0.1px 안에서 같다(배치 값). 그린 잉크는 그보다 조금 벌어진다. 글자의 기준선은 장치 픽셀에 맞춰 그려지는데, 세 크기(`No. N` 14px 굵게, 줄 범위 13px, `N쪽` 12px)의 기준선은 대문자 높이 가운데에서 서로 다른 소수만큼 떨어져 있다. 그래서 한 쌍이 장치 픽셀 하나까지 어긋날 수 있다(배율 2에서 0.5–0.75px, 배율 1에서 1px). 배치로는 지울 수 없고, 글꼴마다 위치를 미는 보정은 두지 않는다(§글자 가운데).
- 확인은 [`test_viewer_card_context.py`](../../src/limn/viewer/tests/test_viewer_card_context.py)의 `CardContextBrowser`(글자 모양과 대비, 누를 수 있는 담당과 읽기만 하는 담당, 터치에서 미리보기를 누르면 펼치기만 함), `FoldedCardFacts`(상태마다 그리는 것과 읽는 것, 카드 종류마다 v0.4.20 대비 높이, 긴 이름), `AgentIdentityCards`(안내 문장), `FoldedCardGeometry`(대역마다 줄 높이·왼쪽 선·격자·잉크 가운데·히트, 글꼴이 바뀌어도 대문자 높이 기준), `DesktopHeadRow`(배율 1·2의 머리 줄과 초점 고리)다.

**선택 입력은 Pointer Events 한 경로다.** 입력 장치마다 동작이 다르다.

- 마우스는 모드와 무관하게 끌어서 고른다.
- 터치·펜은 **선택 모드**를 켰을 때만 한 손가락 끌기가 사각형이 된다. 이때 쪽에 `touch-action:none`을 준다. 두 손가락은 §PDF 영역 전용 확대가 받는다. 선택 모드에서 탭은 **빠른 선택**이다.
- 선택 모드가 아니면 스크롤·확대가 평소대로 되고, **길게 누르기(450ms)** 가 빠른 선택이다.
- 인쇄된 문단을 누른 빠른 선택은 그 문단의 첫 글자부터 마지막 글자까지 끈 드래그와 같다(`quickParagraph`, `paragraphStroke`). 그래서 문단의 모든 줄이 강조되고, 핀의 인용문은 문단의 첫머리부터 시작한다. 누른 점 둘레의 상자만 보이면 `on`이나 `거로 쓴다.` 같은 조각을 고른 것으로 읽히고, 에이전트가 받는 인용문도 그 조각이기 때문이다. 문단은 글이 줄을 바꿔 이어지는 줄들이다. 양쪽 맞춤이면 본문 검색의 줄 이음을 따르고, 왼쪽 맞춤이면 다음 줄의 첫 낱말이 들어갈 자리가 없던 줄이 이어진다. 줄에서 1.5em 안을 눌러도 그 줄이고, 두 줄 사이의 흰 자리에서는 2.5em까지다. 다음 단으로 넘어간 줄은 넣지 않는다.
- 표의 칸, 4em보다 짧은 홀로 선 글, 수식 조각, 그림, 글자를 300ms 안에 읽지 못한 쪽, 위치 다시 잡기에서는 누른 점 둘레의 작은 상자(쪽 폭 ±7%, 높이 ±0.6%)로 `/api/pick`을 부른다. 서버의 기본 단계가 본문에서는 '문단', 그림·표에서는 '환경'이라 그대로 쓰고, 범위 사다리로 넓힌다([domain.md](domain.md) §범위 사다리). 그림 문서에서는 상자가 쪽 폭의 ±0.4%, 쪽 높이의 ±0.4%라, 가로세로비가 다른 쪽에서는 직사각형이다. 지도는 이 점을 품은 가장 깊은 요소를 고른다. 글 한 줄 모양의 긴 띠는 작은 요소 여럿에 걸쳐 바깥 요소로 올라가기 때문이다.
- 저장하거나 취소하면 선택 모드는 저절로 꺼진다. 다시 스크롤되게 하려는 것이다.
- 두 번째 손가락이 닿으면 그리던 상자를 버린다.

**선택 모드는 켜진 것을 PDF 위에서 말한다.** 아이콘만 보고는 무슨 버튼인지, 켜져 있는지 알기 어려웠기 때문이다. 확인은 `SelectModeBar`와 `SelectModeLogic`([`test_viewer_input.py`](../../src/limn/viewer/tests/test_viewer_input.py))이다.

- 도구 줄의 [⬚]는 가로세로 대칭인 점선 상자(`square-dashed`)다. 켜면 옅은 바탕에 아이콘을 강조색(`--primary`)으로 표시하고, 상태는 `aria-pressed`가 말한다. 휴대폰 세로에서는 자리와 폭(44px)을 그대로 두고 아이콘만 둔다. 자리가 있는 막대(태블릿 시트, 가로 휴대폰, 펼친 화면)에서는 이름도 붙는다. `[⬚ 선택]`, 켜면 `[⬚ 선택 중]`이다. 폭은 켠 얼굴의 폭으로 고정하고 내용은 가운데 둔다(`holdSelectWidth`, `--sel-w`). 누를 때 버튼도 이웃도 움직이지 않게 하려는 것이다. 태블릿 시트의 칸이 모자라면(가장 좁은 600px에서 영어 `123 | 12`) 칩을 줄이기 전에 이름부터 뺀다(`fitBarWords`의 첫 단계 `bar-sel-icon`).
- 켜져 있는 동안 PDF 영역(`#sel-mode`)에 2px 강조색 테두리가 둘리고, 영역 맨 위에서 8px 아래 가운데에 모드 막대(`#sel-bar`)가 뜬다. 막대는 점선 상자, `선택 중 · 끌어 선택 · 탭하면 문단`, [끝내기]다(영어 `Selecting · drag to select · tap for a paragraph`, [Done]). [끝내기]는 한 번에 모드를 끄고, 확인 단계는 없다. 키보드가 있으면 Esc도 끈다. [⬚]를 한 번 더 눌러도 꺼진다. 쪽마다 두르던 점선 테두리와 처음 켤 때의 안내(coach)는 없다. 영역 테두리와 막대가 그 일을 한다.
- PDF 영역은 PDF에서 다른 것이 덮지 않은 부분이다. 휴대폰은 인스턴스 색 띠(또는 노치) 아래, 넓은 터치 화면은 절 표시줄 아래이고, 시트와 그 위 상태 줄 위, 겹친 패널과 그 8px 손잡이 왼쪽이다. 테두리는 모든 누름을 쪽으로 넘기고, 막대는 제 누름만 받는다.
- 막대는 쪽 위에 떠 있고 쪽은 그 밑으로 스크롤된다. 대신 켜져 있는 동안 `#left`가 1쪽 위에 막대만큼 자리를 둔다. 막대 위 8px, 막대 높이(`--sel-bar-h`), 그 아래 12px다. 그래서 맨 위까지 올린 채 켜면 1쪽이 막대 아래로 내려가 첫 줄(제목)이 가려지지 않는다. 맨 위가 아닌 곳에서 켜고 끄면 쪽은 화면에서 제자리다(`selectModeScrollTop`). 터치 화면에서는 맨 위에서 다시 맞춤(회전, 패널 여닫기, 이 자리의 높이 변화)이 일어나도 맨 위에 남는다(`restoreAnchor`). 마우스 창은 다시 맞출 때 1쪽 윗변을 PDF 칸 위 끝에 맞춘다. 고른 상자를 드러낼 때는 막대 아래 8px부터를 보이는 곳으로 친다(`revealBox`).
- 막대는 44px로 4px 격자에 선다. 아이콘의 36px 칸과 36px [끝내기]가 막대의 양 끝에서 똑같이 4px 안쪽이라 좌우 안쪽 여백이 같다. 막대 폭은 정수 픽셀로 올리고, 남는 양옆이 홀수면 1px 더 올려(`selectModeBarWidth`) 가운데 둔 막대의 양 끝이 정수 픽셀에 선다. 아이콘은 정수 픽셀에 그려지므로, 소수 자리에 선 막대에서는 아이콘이 제 칸에서 반 픽셀 비껴 그려진다. 말은 대문자 높이로 다듬어(`text-box`) [끝내기]와 함께 막대 가운데 선에 선다. 줄 높이가 18px라 말이 두 줄로 넘어가도(좁은 화면의 영어) 막대는 44px다. 글은 14px, [끝내기]는 36px로 그리고 44px로 누른다. 바탕은 `--primary`, 글은 `--primary-foreground`, [끝내기]는 그 반대라 밝게·어둡게가 같은 규칙이다.
- 화면 낭독기는 켤 때 막대의 말을 한 번 읽는다. 늘 그려 두는 라이브 영역(`#sel-sr`, `role="status"`)에 그 말을 넣고, 끌 때 비운다. [끝내기]에 있던 초점은 [⬚]로 옮긴다.
- 위치 다시 잡기도 터치에서 선택 모드를 켜므로 같은 막대가 뜬다. [끝내기]는 모드만 끄고, 위치 다시 잡기는 배너와 함께 남는다(길게 누르기로 고른다).
- 마우스 데스크톱에는 선택 토글이 없어 막대도 없다.

**좌표.** 좌표는 `clientX/Y`를 `getBoundingClientRect`로 나눈 쪽 안 비율이다. 둘은 같은 레이아웃 뷰포트 기준이라 브라우저 핀치 확대 중에도 맞는다. PDF 영역의 브라우저 핀치는 막고 앱 확대로 바꾼다(§PDF 영역 전용 확대).

**툴팁과 포커스.** 포인터가 멈춘 채로 패널이 열리면 가려진 설명을 닫고, 포인터를 다시 움직여야 새로 나타난 버튼의 설명을 띄운다. 키보드 초점이 띄운 설명은 이때 닫지 않는다. 멈춘 포인터 밑에 무엇이 나타나는 것은 가리키는 것이 아니기 때문이다. 터치 직후의 흉내 `mouseover`·`focusin`으로는 툴팁을 띄우지 않는다. 키보드로 옮긴 초점은 터치 기기에서도 띄운다(§설명과 접근성). 설명은 버튼을 길게 누르면 뜨고, 그 누름이 끝날 때의 click은 삼켜서 버튼이 눌리지 않게 한다. 삼키는 시간(900ms)은 설명이 뜰 때가 아니라 손을 뗄 때 다시 잡는다(`pointerup`). 뜬 지 900ms가 지나서 떼는 손(1.6초쯤 누른 손)의 click이 버튼에 닿아 그 쪽으로 가 버렸기 때문이다. 그 삼킴은 설명을 띄운 누름의 것이라, 브라우저가 터치를 가져가 누름이 취소되면(`pointercancel`. click은 오지 않는다) 그 삼킴도 함께 풀고, 다음 누름이 시작될 때도 오지 않은 click의 삼킴은 푼다(`TIP_HOLD`). 풀지 않으면 900ms 안의 다음 탭이 삼켜진다. 다른 동작이 건 삼킴(`SWALLOW_CLICK`의 다른 주인)은 건드리지 않는다. 터치로 고른 뒤에는 메모 칸에 자동 포커스하지 않는다. 가상 키보드가 범위 사다리를 덮기 때문이다.

**유령 클릭.** 터치를 뗀 뒤 브라우저가 보내는 click은 그 사이 손가락 밑으로 온 요소에 떨어진다. 손가락 밑의 화면을 바꾸는 동작 뒤에는 그 click 한 번을 삼킨다(`SWALLOW_CLICK`, 400ms). 그 사이 터치가 흉내 내는 `mousedown`도 막아 초점이 옮겨 가지 않는다. 대상은 손잡이 탭(패널 접기·펴기, 시트 높이 순환), 길게 누르기와 [선택] 모드 탭의 빠른 선택(패널·시트가 손가락 밑에 펴진다), 손잡이 끌어 접기, 도구 줄을 끈 시트 드래그, [선택] 모드에서 배지의 누름 영역에서 시작해 상자를 그린 끌기다. 마지막 것은 끌기를 놓는 순간부터 400ms다. 끌기가 얼마나 길었든 놓은 자리가 그 배지면 따르는 click이 배지의 카드를 열지 않게 하려는 것이다(시작에서 400ms만 막으면 그보다 긴 끌기의 click이 새어 나갔다). 손가락의 끌기 뒤에는 click이 오지 않으므로, 이 막기는 다음 누름이 시작될 때 풀린다(`BADGE_HOLD`). 남겨 두면 곧바로 다른 배지를 탭해도 삼켜진다. 삼키지 않으면 이 click이 편집을 열거나 종류를 바꾸거나 메모 칸에 초점을 줘 키보드를 띄운다.

**두 번 탭.** 선택 모드가 아닐 때 PDF를 두 번 탭하면(300ms·24px 안, `isDoubleTap`) 폭 맞춤 ↔ 2배를 오간다. 누른 자리를 기준으로 삼아 그 글자가 손가락 밑에 남는다(`doubleTapWidth`: 배율이 폭 맞춤의 ±5% 안이면 2배, 그 밖이면 폭 맞춤). 두 단으로 짠 쪽에서 한 단을 누르면 2배 대신 그 단의 폭에 맞춘다(`doubleTapZoom`, `columnAt`). 2배에서는 줄의 양 끝이 화면 밖으로 잘려 줄마다 옆으로 밀어야 하기 때문이다. 단은 좌우에 12px씩 남기고 화면 가운데에 서고, 짧은 줄만 있는 단도 3배보다 크게 키우지 않는다. 두 단을 가로지르는 제목이나 줄, 한 단으로 짠 쪽, 글자를 300ms 안에 읽지 못한 쪽은 2배다. 브라우저의 두 번 탭 확대는 PDF 영역에서 원래 꺼져 있다(`touch-action: pan-x pan-y`).

**상자 밖 탭.** 선택이 열려 있고 선택 모드가 아닐 때 PDF를 한 번 탭하면(`TAP`: 8px 안, 길게 누르기 아님) 350ms 뒤 선택이 취소된다(§패널 정리 **상자 밖 누름**). 그 사이 두 번째 탭이 오면 두 번 탭 확대가 되고 취소는 없다. 두 손가락이 닿으면 핀치이므로 첫 손가락의 누름도 취소 후보에서 빠진다. 선택 모드에서는 탭이 빠른 선택이라 상자 밖을 탭하면 취소가 아니라 그 자리로 선택이 옮겨 간다.

**가로 밀기.** `html`·`body`는 `overscroll-behavior-x: none`이다. 그러지 않으면 폴드·폰에서 오른쪽으로 밀 때 브라우저가 뒤로 가기로 받아 Limn을 떠나고 쓰던 메모가 사라지기 때문이다. 패널(`#right`)은 `touch-action: pan-y pinch-zoom`이다. 가로 끌기가 포인터 이벤트로 남아 겹친 패널을 밀어 닫을 수 있고(§펼친 화면 레이아웃), 패널 위 두 손가락 확대는 브라우저 확대다(§PDF 영역 전용 확대). `pan-y`만 두면 패널 위 핀치 확대까지 꺼지므로, 접근성을 위해 `pinch-zoom`을 남긴다.

**뒤로 가기 제스처.** 터치 기기에서 시트(`narrow`), 겹친 패널(`mid-overlay`, 900px 이하의 `short`), 목차 오버레이(`mid`·`tablet-sheet`)가 열려 있으면 시스템 뒤로 가기가 그 층을 먼저 닫는다(`backLayer`). `CloseWatcher`가 있으면(안드로이드 크롬) 그것 하나를, 없으면 history 항목 하나를 둔다. 다른 방법으로 닫으면 그 항목도 거둬, 뒤로 가기가 헛도는 일이 없다. 한 층이 다른 층의 자리를 받으면(열린 목차 위에서 누른 [핀 N]) 앞 층의 항목이 빠진 뒤에 새 층의 항목을 둔다. 빠지기 전에 두면 함께 빠져, 다음 뒤로 가기가 Limn을 떠난다. 층을 연 채 새로고침하면 그 층의 항목 위에서 다시 시작한다. 부팅이 층을 다시 열면(되살린 초안의 시트) 그 항목을 그대로 쓰고, 열지 않으면 거둔다(`dropLeftLayer`). 서버의 답이 없어 첫 문서를 기다리는 동안에도 열린 층이 없으므로 거둔다. 거둬도 주소는 보던 문서를 가리킨다. 문서 전환은 해시를 바꿔 쓰므로(replaceState) 항목을 늘리지 않고, 뒤로 가기로 층을 닫아도 보던 문서의 해시를 지킨다. Markdown 문서의 링크로 간 전환은 항목 하나를 더하지만, 층이 열려 있는 동안에는 더하지 않는다. 층의 항목이 맨 위에 있어야 하기 때문이다(§링크와 관문). 층이 막 닫혀 그 항목이 빠지는 중이면, 빠진 뒤에 링크의 항목을 더한다(`afterLayerEntry`). 항목을 거두는 `history.back()`을 브라우저가 1초 안에 끝내지 않으면 포기한다(`STEP_BACK_MS`). 쓰던 메모에서 새로고침한 페이지의 그 요청을 Chrome 158이 알림 없이 버리기 때문이다. 남은 항목은 다음에 열린 층이 쓰고, 기다리던 링크는 그대로 이어진다. 늦을 뿐일 때 두 번 물러나면 Limn을 떠나므로 다시 부르지 않는다. 모달 대화상자는 `CloseWatcher`가 있으면 브라우저가 스스로 닫는다. 없으면 열린 아래 시트 대화상자(이동 시트·[메뉴]·도움말·휴지통)가 맨 위 층이고 history 항목 하나를 둔다. 시스템 뒤로 가기가 없는 마우스 기기에는 등록하지 않는다. 그래서 시트를 연 채 뒤로 가기를 눌러도 Limn을 떠나지 않는다.

**가상 키보드.** viewport meta의 `interactive-widget=resizes-content`(크롬 안드로이드)로 레이아웃 자체를 줄인다. 그 값을 모르는 브라우저에서는 `visualViewport`로 잰 높이(`--kb`)만큼 화면을 올린다. 핀치 확대로 줄어든 visualViewport는 `scale`을 곱해 되돌려, 키보드로 치지 않는다.

**배치는 모드가, 크기는 주 포인터가 정한다.** compact 모드(`narrow`·`mid`)의 배치 — 아코디언 카드와 그 동작 줄, `No. N · 쪽 · 자리` 링크, [메뉴] 시트 — 는 모드를 따르므로, `mid-side` 대역인 1000px 마우스 창에도 같다. 그대로 두는 데스크톱은 마우스(`pointer:fine`)의 `wide`이고, 터치는 같은 배치에 아래의 크기만 더한다(`LayoutNotPointer`). 대역도 같은 주 포인터로 고르므로 배치와 크기가 어긋나지 않는다.

**터치 기기 크기.** 터치 기기(`pointer:coarse`)에서는 눌리는 영역이 모두 44×44px(`--hit`) 이상이고(글자 입력 칸도 높이 44px 이상이다. 이동 시트와 쪽 목록의 쪽 칸, 목차 오버레이의 찾기 칸을 포함한다. `TouchFieldsAnswer44`. 탐색 줄의 검색 칸은 평소 28px, 입력 중 36px로 그리고 히트를 44px로 넓힌다, §본문 검색), 글자는 12px 이상, 입력 글자는 16px이다. 16px은 포커스 때 자동 확대를 막는다. 12px 하한은 토큰 하나로 둔다. 터치에서 `--text-xs`가 12px이 되어, 담당 칩·검토 대기 배지·처리 중 배지·답글 수·구획 수·아바타 머리글자·쪽 번호가 11px로 그려지지 않는다.

- 그린 크기가 44px보다 작은 컨트롤은 히트 유틸리티 하나로 넓힌다. `.hit`(그리고 누를 수 있는 배지 `button.badge`)의 `::after`가 가운데 맞춘 `--hit` 상자를 깔고, 그 요소의 `overflow`는 `visible`이다. 담당 칩의 `overflow:hidden`이 이 상자를 그린 높이 20px로 잘랐기 때문이다.
- 카드 머리의 글자 링크(`No. N`·줄 범위·`N쪽`)는 4–8px 간격이라 가운데 맞춘 상자가 서로 겹치고, 뒤의 것이 앞의 것의 절반을 가져간다(`1쪽`이 16×38px로 눌렸다). 그래서 이 셋은 각각 실제 44×44px 상자로 그리고 글자를 가운데 둔다.
- 마우스(`pointer:fine`)는 그린 크기 그대로이고 히트는 24px이다(WCAG 2.5.8).
- **마크 배지의 누름은 더 가까운 배지에 간다.** 배지의 누름 영역은 한 변이 `--mark-hit`(터치 44px, 마우스 24px)인 상자다. 터치에서는 번호 가운데에 맞추고, 마우스에서는 마크에서 먼 왼쪽과 위로만 넓혀 마크의 첫 글자에서 드래그를 시작할 수 있다. 이웃 배지 쪽으로는 두 원 사이 틈의 절반까지만 간다(`markHitRooms`가 변마다 갈 수 있는 거리를 `--room-*`로 준다). 이웃이 그만큼 가깝지 않은 변은 그대로다. 상자를 겹쳐 두면 나중에 그린 배지가 겹친 곳을 모두 가져가, 줄 간격이 좁은 쪽에서는 한 배지의 가운데를 눌러도 다음 배지가 눌린다. 두 배지가 가로보다 세로로 더 떨어져 있으면 세로 틈을, 아니면 가로 틈을 나눈다. 쪽 폭이 바뀌면 배지 사이 거리도 바뀌므로 배지 자리를 다시 정할 때(`markBadgeSides`) 함께 다시 잰다. 번호가 겹치면 원고에 그린 범위는 그대로 두고 같은 쪽 안에서 위아래로 가장 가까운 빈 곳에 배지를 놓은 뒤 누름 영역을 나눈다. 가리키는 줄에서 너무 멀어지지 않도록 배지 높이의 2.5배까지만 옮긴다(`MarkHitSplit`).
- **배지 곁의 참조 링크는 제 누름을 받는다.** 그린 번호를 누르면 카드이고, 번호 밖의 링크를 누르면 링크다. 배지의 누름 영역이 링크에 걸치면 그 변을 링크의 끝까지로 줄이고, 번호가 링크의 일부를 덮으면 링크가 나온 쪽으로는 넓히지 않는다(`linkRooms`). 번호가 링크의 절반보다 많이 덮으면 배지 높이 안에서 가장 가까운 빈자리로 비켜 선다(`stepOffLinks`). 그 안에 빈자리가 없으면 제자리에 둔다. 확인은 `BadgeOverLink`와 `tools/tests/badge_link.test.mjs`다.
- 확인은 `PhoneTouchSizes`와 `DesktopMisc.test_desktop_hit_targets_are_at_least_24px`다. `PhoneTouchSizes`는 컨트롤마다 가운데에서 왼쪽·오른쪽·위·아래로 1px씩 밀어 나가며 `elementFromPoint`가 그 컨트롤을 돌려주는 거리를 재고(`MISSES_44`, 한쪽 60px까지), 실제로 눌리는 폭과 높이가 모두 44px 이상인지 본다. 히트가 한쪽으로 치우쳐도(제안 수정 경고 줄의 동작은 위로만 넓힌다) 잰다.
- **누름은 받는 노드에 남는다.** 브라우저는 누름이 받을 것이 없는 곳에 떨어지면 가까운 컨트롤로 옮긴다(Chromium의 터치 보정). 컨트롤 바로 곁의 글을 누른 손가락이 그 컨트롤을 누를 수 있다는 뜻이다. 누름이 그 자리에 남아야 하는 글은 누름을 받는 노드로 만든다. 카드의 제안 diff가 그렇다(`:active` 스타일, §제안 수정의 경고 줄의 동작).

**Tab은 스크롤로 보일 수 있는 마크 배지에 차례대로 머물고, 머문 배지를 보인다.** 덮개는 PDF 위에 그려지는 상자다. 패널(`#right`: 휴대폰·태블릿의 시트, 접힌 시트에 남는 도구 줄, 본문 위에 겹친 패널)과 접힌 도구 줄을 대신하는 휴대폰의 검색 줄(`#doc-search`)이다. 쪽을 위아래로 스크롤해 배지 전체를 PDF 영역(`#left`)의 보이는 상자 안, 그 배지의 열에 걸친 덮개 밖에 놓을 수 있으면 그 배지는 Tab 자리다(`markShift`, `markCoverSkip`). 스크롤은 쪽이 갈 수 있는 범위 안에서만 따진다. 확대한 쪽에서 화면 옆으로 나간 배지는 옆으로 스크롤해 들어올 자리(`markSlide`)에서 그 열의 덮개를 따진다. 배지가 지금 화면 안의 시트 밑에 있든 화면 밖에 있든 같은 규칙이다. 놓을 곳이 없는 배지는 Tab 순서에서 빠진다(`tabindex="-1"`). Tab이 그런 배지에 초점 고리를 두면 아무도 그 고리를 볼 수 없고, 그 배지의 설명 상자만 덮개 위에 뜨기 때문이다.

- 지금 덮였는지로 정하면 차례를 잃는다. 시트를 연 채 #3에서 Tab을 누르면 시트 밑의 #4와 #5를 건너뛰고 #6으로 갔다. #6을 데려오느라 쪽이 스크롤되면 #4와 #5가 드러났지만, 이미 지나친 뒤라 Shift+Tab으로만 닿았다(512×384, 1024×768을 200% 확대). 지금은 #3→#4→#5→#6으로 가고, 시트·상태 줄·접힌 시트의 도구 줄 밑 배지도, 위로 올라가 탐색 줄 아래에 든 배지도 차례대로 데려온다. 스크롤은 배지와 그 배지를 놓을 자리를 함께 옮기므로 Tab 자리를 바꾸지 않는다.
- 건너뛰는 배지는 세 가지다. 본문 위에 겹친 패널 밑의 배지는 패널이 PDF 영역의 높이 전체를 덮어 세로 스크롤로 꺼낼 수 없다. 마지막 쪽 끝의 배지는 시트 위로 올라오기 전에 쪽이 끝날 수 있다. 시트를 탐색 줄까지 끌어올리면 덮개 밖에 배지를 놓을 높이가 없으므로 어느 배지도 Tab 자리가 아니다. 확대해 PDF 영역 오른쪽 밖으로 밀려난 배지는 곁에 선 패널과 겹치지 않으므로 Tab 자리다.
- Tab과 Shift+Tab은 머문 배지를 덮개가 없는 곳으로, 덮개와 PDF 영역의 끝에서 8px 띄워 데려온다(`markReveal`). 화면 옆으로 나간 배지는 위아래와 옆을 한 번에 스크롤한다. 옆에 있을 때는 그 열에 덮개가 없어서, 위아래만 맞추면 Safari 엔진의 가로 스크롤이 배지를 접힌 시트의 도구 줄 밑에 놓았다. 이미 덮개 밖에 다 보이는 배지는 움직이지 않는다. 브라우저도 보이는 컨트롤은 스크롤하지 않고, 쪽 판정 줄의 Tab 계약도 쪽이 움직이지 않는 것이다(`EdgeKeys`). 브라우저는 초점 받은 컨트롤을 PDF 영역의 가장자리까지만 스크롤하는데, 태블릿·휴대폰에서는 그곳이 시트나 상태 줄, 접힌 시트의 도구 줄 밑이라 초점과 설명 상자가 덮개 밑에 남았다. 스크립트가 스크롤 없이 배지에 두는 초점(핀을 저장한 뒤 `focusPlace`)은 옮기지 않는다.
- 덮개가 지금 가운데를 덮은 배지(`MARK_HIDDEN`)는 Tab 자리여도 설명 상자를 띄우지 않는다. 스크립트가 둔 초점이나 사람이 스크롤로 보낸 초점이 그런 배지에 있을 수 있고, 그 설명 상자는 덮개 위에 뜨기 때문이다. 초점이 있는 배지를 나중에 덮개가 덮으면 그 배지의 설명 상자는 사라지고 다시 뜨지 않는다. 사람이 쪽을 스크롤해 덮개 밑으로 보낸 배지는 초점을 그대로 둔다. 창 밖으로 스크롤한 컨트롤처럼 다음 Tab이 그 자리에서 이어 간다. 쪽을 되돌리면 사람의 스크롤을 거스르고, 초점을 다른 곳으로 옮기면 Tab 순서의 자리를 잃는다. 덮개가 와서 덮은 키보드의 초점(배지에서 Enter로 연 시트, Ctrl+\, 시트 높이)은 배지를 다시 덮개 밖으로 데려온다. 터치 키보드가 올라와도 입력 칸을 보이게 두는 것과 같다.
- 패널이 본문 곁에 서는 배치(데스크톱 `wide`)에서는 상자가 겹치지 않으므로 어느 배지도 빠지지 않는다.
- 마크를 그릴 때(`markBadgeSides`), 덮개의 크기가 바뀔 때(시트를 열고 닫고 끌 때, 검색 줄 높이가 바뀔 때, 창 크기, `ResizeObserver`), 겹친 패널이 미끄러져 들어온 뒤(크기 없이 오프셋만 움직이므로 `animationend`), 쪽이 스크롤될 때(프레임에 한 번) 다시 잰다.
- 상자의 좌표만 비교하고, 배지마다 `elementFromPoint`로 맞혀 보지 않는다. 스크롤이 프레임마다 부르는데, 맞혀 보기는 배지 수만큼 시간이 들어 배지가 많은 쪽에서는 한 프레임을 거의 다 썼다. 모든 상자를 읽은 뒤 바뀐 Tab 자리만 쓴다.
- 이 덮개 밖의 것(떠 있는 쪽 판정 줄, 목차 오버레이)은 보지 않는다.

확인은 [`test_viewer_covered_marks.py`](../../src/limn/viewer/tests/test_viewer_covered_marks.py)다. Chromium과 Firefox에서 Tab으로 걸어 본다. 태블릿에서 시트를 열면 덮인 배지를 건너뛰는지, 닫으면 돌아오는지, 다시 열면 다시 빠지는지 본다. 스크롤로 시트 밑에서 나온 배지가 돌아오는지, PDF 영역 위로 나간 배지가 Tab의 첫 배지로 남는지도 본다. 데스크톱에서는 확대해 패널 열로 밀린 배지가 Tab 자리로 남는지 본다. 배지 60개를 두 쪽에 깔고, Tab과 Shift+Tab이 머무는 배지가 모두 보이는지 본다. 그 배지 가운데의 맨 위 요소가 배지인지로 읽고, 제 상자 밖으로 넓힌 누름 영역(도구 줄의 44px)은 지나 본다. 상태 버튼이 있는 태블릿(673×841 첫 방문, 768×1024 확대)·1024×768 터치·휴대폰(390, 320 확대)에서 보고, 상태 버튼 높이로 스크롤한 배지에 앞 배지에서 Tab해 본다. 확대한 휴대폰에서 왼쪽 밖으로 나간 배지는 Chromium·Firefox·WebKit에서 본다(`BadgeOffTheSide`). 태블릿 시트 45%·64%에서는 아래에서 데려온 배지와 그 설명 상자가 시트 위에 서는지, 손잡이로 탐색 줄까지 끌어올리면 Tab 자리가 없는지 본다. 200% 확대(512×384) 휴대폰 시트도 본다. 초점이 있는 배지를 스크롤로 시트 밑에 보내면 설명이 사라지고 초점이 남는지, Enter로 연 시트가 덮으면 배지가 다시 시트 위로 오는지 본다. 스크립트가 스크롤 없이 덮인 배지에 둔 초점은 쪽을 움직이지 않고 설명도 띄우지 않는지, 마우스 아래 배지의 설명이 겹친 패널이 덮을 때 사라지는지도 본다. 배지 300개(화면에 100개 넘게)에서 한 번이 중앙값 4ms를 넘지 않는지도 잰다.

안전 영역(`env(safe-area-inset-*)`, `viewport-fit=cover`)은 모든 레이아웃에서 비운다. `wide`(아이패드 홈 화면 앱·전체 화면)도 탐색 줄과 펼친 패널이 위 안전 영역 아래에서 시작하고, 작성 패널의 `[취소] [핀 저장]`, 목록 끝, 접힌 패널의 상태 칩이 아래 안전 영역 위에 남는다(`WideSafeArea`). compact에서 알림은 탐색 줄 바로 아래 위쪽으로 옮긴다(`narrow`는 화면 위, `mid`는 본문 왼쪽 위). 아래 도구 줄·첫 안내와 겹치지 않게 하려는 것이다.

### 펼친 화면 레이아웃

**문서 도구는 문서에 붙인다.** `body.doc-header`인 화면에서는 창 폭이 패널 경계를 지나도 도구가 위아래로 이동하지 않는다. 핀 패널과 목차를 열 때도 작업 중인 문서의 헤더에서 쪽 이동, 배율, 검색을 조작한다.

| 자리 | 담는 것 |
| --- | --- |
| 화면 위 탐색 줄 `#doc-nav` | 목차 · 문서 탭 · 원고와 변경사항 전환 · 나란히 보기 · 핀 목록 · 설정 |
| 문서 칸의 헤더 `#section-strip` | 절 이름 · 쪽 이동 · 선택(터치) · 재빌드 · 배율 · 보기 · 검색 |
| 오른쪽 패널 `#right` | 상태 · 메모 작성 · 열린 핀과 검토 대기, 완료를 전환하는 탭 · 목록 |

**줄어드는 순서.** `section` 컨테이너의 안쪽 폭을 쓴다. 본문 검색은 168px부터 136px까지 줄고 그 아래에서는 돋보기로 접힌다. 절 이름이 사라질 때 검색 칸이 다시 커지지 않는다. 터치에서는 선택 글자도 아이콘으로 줄인다. 폭이 더 줄면 배율의 −·+를 먼저 접고 폭 맞춤, 재빌드와 배율 표시 순으로 줄인다. 보기 도구는 눈 아이콘으로 열고, 아래 시트에서는 PDF 배율 숫자가 배율 전용 창을 연다. 설정은 모든 화면에서 탐색 줄의 톱니바퀴로 연다.

**크기 전환.** `placeBarTools()`가 같은 도구 줄과 검색, 탭을 옮기고 초점을 복원한다. 읽던 위치는 쪽 안의 비율로 보존한다. 그림 판정 줄이 옆으로 옮겨가며 쪽 사이 간격이 바뀌고 배율은 그대로면 읽던 쪽의 위쪽 위치를 유지한다.

**오른쪽 안전 영역.** 펼친 패널은 오른쪽 안전 영역(가로 휴대폰의 노치)을 비운다. 그래서 `#c-copy`와 `[핀 저장]`이 노치 구역에 걸리지 않는다(`MidChrome`).

**접힌 패널.** `#right`는 보이지 않는 틀로 남고 입력을 받지 않는다. 위치 다시 잡기 배너(`#banner`)만 동작 줄 바로 위 오른쪽에 카드로 띄운다. 상태는 동작 줄의 상태 칸에 있다.

**여닫는 움직임.** 오버레이(`mid-overlay`, 900px 이하의 `short`)는 패널이 오른쪽에서 0.18초 밀려 들어오고, 접을 때([핀]·Esc·손잡이·Ctrl+\) 같은 길로 0.18초 밀려 나간다. 패널과 손잡이는 같은 시간에 같은 거리만큼 `right`를 바꾼다. 열고 닫는 도중에도 손잡이 오른쪽이 패널 왼쪽에 붙어 있다. 밀려 나가는 동안에는 `body`에 `side-open`을 남겨 틀이 흔들리지 않게 한다. 문서 옆 패널은 폭이 바뀌면 PDF 쪽 폭을 다시 맞춰야 해서 움직임 없이 바로 바뀐다. `prefers-reduced-motion: reduce`이면 움직임이 없다(§설명과 접근성의 **움직임 줄이기**). 문턱과 미리 보기는 그대로다.

**밀어서 닫기(오버레이, 터치).** 겹친 패널은 오른쪽으로 밀어 닫는다. 10px 움직인 뒤 방향을 정한다(`swipeAxis`). `|dx| > 1.5|dy|`이고 오른쪽이면 가로 끌기이고, 아니면 스크롤이다. 패널은 손가락을 따라 `right: -dx`로 움직인다(`--swipe-x`, transform이 아니다 — 위 주의). 손을 떼면 `dismissOutcome`이 정한다. 패널 폭의 35% 이상 밀었거나, 24px 넘게 0.5px/ms 이상으로 튕기면 0.18초에 밀려 나가 닫히고 [핀]처럼 기억한다. 아니면 0.18초에 제자리로 돌아온다. 떼는 속도는 떼기 전 100ms 동안 손가락이 움직인 평균이다(`layout/rules-release.ts`, 시트와 문서 목록도 같다). 시각은 화면이 이벤트를 처리한 때가 아니라 손가락이 움직인 때(`event.timeStamp`)로 잰다. 화면이 바빠 움직임이 한꺼번에 오거나 늦게 와도 천천히 민 것을 튕김으로 보지 않는다. 멈췄다 뗀 손가락은 앞서 아무리 빨랐어도 튕김이 아니다.

- 작성·편집·답글·위치 다시 잡기 중에는 닫지 않는다. 고무줄처럼 `dx × 0.25`(최대 24px)만 따라오고 돌아온다(`swipeFollow`).
- 분절 컨트롤(`.seg`), 가로로 스크롤하는 빌드 로그(`pre.nowrap`), 입력 칸, 손잡이, 도구 줄에서 시작한 끌기는 밀기가 아니다. 그 요소가 가로 스크롤을 쓴다. 450ms 넘게 가만히 누른 뒤의 끌기도 밀기가 아니다(글자 선택).
- 밀던 중에 두 번째 손가락이 닿으면 제자리로 돌아간다.
- 바깥을 눌러 닫지 않는다. 오버레이는 모달이 아니고, 패널을 연 채 PDF를 길게 눌러 다시 고르는 흐름과 부딪히기 때문이다.
- 문서 옆 패널은 밀어 닫지 않는다. 손잡이 규칙만 따른다. 오버레이를 미는 사이 화면을 돌리거나 펴서 패널이 문서 옆에 서거나 시트가 되면, 손을 떼도 그 패널을 닫지 않고 접힘을 기억하지도 않는다.

**Esc.** 오버레이가 열려 있으면 Esc가 패널을 접는다. 고르는 중이면 첫 Esc는 선택을 취소하고, 핀을 찾는 중이면 찾기를 먼저 닫는다.

**고르는 중 가리지 않기.** 오버레이에서 작성 중이거나 본문 검색에 질의가 있으면(`body.composing`·`body.searching`) `#left`에 패널 폭만큼 `padding-right`를 준다. 변경사항 보기가 이미 쓰는 방식이다. 쪽 폭이 남은 자리에 다시 맞춰져, 오른쪽 단을 길게 눌러 고른 상자가 패널 밑에 숨지 않는다(`s10_fold_cover`). 확대해 둔 쪽은 그 자리까지 가로로 밀어 볼 수 있다.

**첫 안내.** 탐색 줄·패널을 가리지 않게 동작 줄 바로 위 왼쪽에 작은 칩으로 뜬다. 곧 안내가 가리키는 `[선택]` 위다. 알림은 탐색 줄 바로 아래 왼쪽 위라 첫 안내와 겹치지 않는다.

## 패널과 목록

### 패널 정리

작성 패널·도구 줄·카드는 한 간격 체계와 한 줄 배치를 따른다.

**가장자리 격자.** compact의 시트·패널은 x값 둘로 줄을 세운다. 상자(카드, 상태 칩, 작성 패널의 컨트롤, 저장 줄, 이동 시트의 행, 도움말의 표, 아래 시트의 [닫기])는 좌우 `--edge`(휴대폰 12px, 그 밖 16px)에서 시작하고 끝난다. 상자 없는 줄(구획 머리의 꺾쇠와 이름, 시트 제목, 보관함·휴지통 행, 도움말의 글)은 글자를 `--ink`(`--edge` + 12px)에서 시작한다. 카드 안 내용은 테두리와 12px 여백으로 `--ink`에 온다. 도구 줄도 `--edge`에서 시작하고 끝난다(332px 미만 휴대폰의 시트 도구 줄만 4px, 아래 **도구 줄**). 끝의 [보기]는 44px 상자가 `--edge`에서 끝나고 아이콘은 상자 가운데에 놓인다. 상태 줄과 변경 보기의 엄지 줄은 도구 줄 칸과 같은 가장자리에서 시작하고 끝난다(태블릿 시트는 640px 칸 안)(`SheetEdgeGrid`, `BarAndSheets`).

**한 간격 체계.** 4px 단위를 쓰고, 같은 줄의 버튼은 같은 높이다. 터치에서 그린 높이는 세 단계다. 주요 동작(`[취소] [핀 저장]`·`[보내기]`)은 44px, 펼친 화면의 아래 동작 줄은 40px(`--ctl-touch`), 카드 동작·목록 도구 줄·작은 보조 버튼은 폰 시트 32px·태블릿 패널 36px(`--ctl-touch-sm`)이다. 시트의 도구 줄은 터치에서도 28px이다(`--control-h`, §패널 폭과 시트 높이 **시트 머리**) — 줄 자체가 시트를 끄는 손잡이라 컨트롤을 키우지 않고 히트만 컨트롤 가운데를 기준으로 44px까지 넓힌다. 카드 동작의 아이콘 버튼은 36px로 그린다. 단 폰 시트 카드 동작 줄의 아이콘 버튼은 그 줄 높이에 맞춰 32px 정사각형이다. 그린 크기와 무관하게 눌리는 영역은 44×44px이다(§모바일 레이아웃 터치 기기 크기). 48px 단계는 없다. 같은 컨트롤의 그린 높이가 터치 대역마다 다른 것은 의도다(도구 줄 28·40px, 카드 동작 32·36px, 구획 머리 32·44px). 넓은 대역일수록 크게 그리고, 히트는 어느 대역에서든 44px이라 한 값으로 모으지 않는다. 강조 색(`--primary`, `.btn-default`)은 주요 동작 [핀 저장] 하나에만 칠한다. 카드의 [완료]는 옅은 파랑(`.btn-soft`)이고, [삭제]는 옅은 위험 색(`.btn-destructive`)이다. 나머지는 테두리만 있는 outline이다(§디자인 토큰과 컴포넌트).

**도구 버튼 간격.** 보기 설정의 배율 조작은 축소·배율·확대·원래 크기·폭 맞춤 순서로 빈칸 없이 묶는다. 탐색 줄과 문서·시트 도구 줄, 나란히 보기와 변경사항의 배율 버튼은 `--tool-width`·`--tool-gap`·`--tool-icon`을 기준으로 배치한다. 마우스는 폭 28px에 간격 4px를 더하고 아이콘은 16px로 그린다. 터치에서는 폭 44px 안에 여백이 포함되므로 별도 간격을 더하지 않고 아이콘을 20px로 그린다. 같은 묶음의 아이콘 중심 간격은 각각 32px와 44px다. 글자나 검토 대기 수가 함께 보이면 그 너비를 확보한다. 선택 배경은 핀·목차·나란히 보기 모두 버튼 가운데 28px 정사각형(`--tool-face`)으로 그린다. 글자가 붙은 도구는 배경의 폭만 늘린다.

**도구 줄(compact).** 휴대폰은 `[3/25 ▾] [배율 ▾] │ 손잡이 │ [선택] [핀 N]`으로 배치한다. 태블릿 시트는 쪽 이동이 위에 있어 왼쪽에 배율만 둔다. 배율 숫자를 누르면 버튼 바로 위에 축소·현재 배율·확대·실제 크기·폭 맞춤·닫기만 한 줄로 뜬다. 배경은 어두워지지 않는다. 다른 보기 도구는 설정 안의 [보기]에서 연다. 배율이 없는 문서는 눈 아이콘으로 보기 도구를 연다.

- 아래 핀 버튼(`#btn-side`)과 시트 닫기 버튼은 오른쪽 끝에서 같은 44px 자리를 쓴다. 시트를 펼치면 왼쪽에 [열린 핀]·[검토 대기]·[완료]를 한 묶음으로 놓는다(`#sheet-tabs`). 작성 패널에서는 이 자리에 [메모]를 표시한다. 휴대폰에서는 초안을 둔 채 본문을 검색할 수 있도록 [메모] 옆에 쪽 이동 버튼을 유지한다. 탭의 수가 세 자리 이상이면 `99+`로 줄여 쓴다.
- 위아래 핀 버튼은 28px 정사각형 가운데에 핀을 두고, 오른쪽 위 모서리에 열린 핀 수를 겹쳐 그린다. 0이면 숫자를 숨긴다. 배지는 버튼의 선택 배경과 이웃 버튼의 위치에 영향을 주지 않는다. 배지와 44px 터치 영역은 28px 버튼 밖으로 나가므로 시트 막대의 버튼은 세로로 자르지 않는다. 긴 글자를 줄이려고 가로로만 자르고, 핀 버튼은 어느 쪽도 자르지 않는다. 자른 뒤 `overflow-clip-margin`으로 여유를 주는 방법은 WebKit이 모른다. 접근성 이름은 핀 목록과 패널 동작, 열린 핀 수 순이다. 작성 중 표시는 아래 왼쪽에 둔다.
- [⬚]는 대칭인 점선 상자 `square-dashed` 아이콘이다. 휴대폰 시트에서는 아이콘만 두고(이름은 aria-label과 길게 누르기), 태블릿 시트에서는 `[⬚ 선택]`이다(§모바일 레이아웃의 선택 모드).
- 막대의 버튼은 테두리와 그림자가 없다. 핀·검토 수는 600 굵기다. 선택과 핀 목록을 켜면 각각의 바탕만 옅게 물든다.
- 검토 글자와 쪽 숫자는 대문자 높이로 다듬어(`text-box: trim-both cap alphabetic`) 줄의 모든 아이콘이 숫자의 대문자 높이 가운데에 온다.
- 다듬은 글의 상자는 잉크보다 작다. 한글은 대문자 높이 위와 기준선 아래로 나가고, 시스템 한글 글꼴(Noto Sans CJK 등)은 더 많이 나간다. 인터페이스는 담은 Pretendard로 그리지만(§글꼴), 첫 방문에 조각이 오기 전과 글꼴을 받지 못한 경우에는 시스템 글꼴이 그린다. 그래서 다듬은 글을 제 상자나 줄 안의 조상 상자가 자르면(`overflow`가 `visible`이 아니다) 위아래에 같은 안쪽 여백 `padding-block: var(--space-1)`을 준다. 잉크가 자르는 상자 안에 들어오고, 위아래가 같아 대문자 높이의 가운데는 그대로다. [메뉴] 머리의 이름표(`#more-label b`), 상태 글(`.st-tx`)이 그렇다. 좌우 여백은 위아래 잉크를 지키지 못한다. 확인은 `HangulInkInClippingBoxes`다. compact 막대·탐색 줄·상태 줄·선택 모드 막대·시트 머리·배너·되돌리기 줄의 글을 넓은 한글 글꼴(CI는 WenQuanYi Zen Hei, 없으면 Noto Sans CJK KR)로 그리고, 자르는 상자를 `visible`로 바꿔 그린 것과 비교한다. 상자 위아래에서 픽셀이 하나라도 다르면 잘린 것이다.
- 시트 윗변과 컨트롤 사이 12px에 손잡이가 있다. 쪽과 배율, 선택과 핀은 각각의 터치 영역이 맞닿게 둔다.
- 오른쪽 칸에는 선택·상태·핀 버튼이 각각 44px씩 총 132px를 쓴다. 폭 332px 미만에서는 막대 좌우 여백만 12px에서 4px로 줄여 중앙 손잡이와 버튼의 터치 영역이 겹치지 않게 한다. 막대와 손잡이의 터치 영역은 소수점 반올림으로 이웃을 침범하지 않도록 오프셋으로 맞춘다. 확인은 [`test_viewer_narrow_bar.py`](../../src/limn/viewer/tests/test_viewer_narrow_bar.py)다. 터치에서 한국어와 영어로, 검토 대기가 있을 때와 없을 때, 320px와 332px 단계 둘레(330·331·332·334px)에서, Chromium과 Firefox에서 본다. [⬚]가 손잡이 칸 다음에 시작하는지, 히트가 손잡이 상자에도 칩에도 닿지 않는지, 막대 컨트롤과 손잡이가 모두 44px로 눌리는지(정수 픽셀로, [⬚]와 손잡이는 가운데 줄을 따라 0.05px 간격으로도), 칸 밖으로 나간 것이 없는지, 틈 0px·버튼 폭 44px·가장자리(332px 미만 4px, 그 위 12px)인지 본다.
- 오른쪽 칸이 좁으면 `fitBarWords`가 선택 버튼의 글자를 숨긴다. 핀과 배지의 위치는 바뀌지 않는다.
- 휴대폰의 문서 이름은 탐색 줄에 한 번만 표시한다. 아래쪽에는 쪽·줄 번호와 배율을 둔다. 쪽·줄 번호가 길면 꺾쇠와 전체 수를 차례로 생략한다. 접근성 이름과 이동 시트에서는 전체 수를 확인할 수 있다.
- 짧은 화면에서 폭이 부족하면 선택은 아이콘만 두고 보기 도구는 설정 안의 [보기]에서 연다.
- 줄의 위아래 여백은 같다. 펼친 화면의 동작 줄은 채움 위아래가 4px씩이고, 시트의 도구 줄은 12px씩이다(§패널 폭과 시트 높이 시트 머리). 아래 안전 영역은 그 아래에 더한다. 핀 아이콘, 검토, [⬚], [보기], 상태 줄의 아이콘·글·[재빌드]는 잉크 가운데가 줄 가운데에서 0.5px 안에 선다. 글자는 대문자 높이로 다듬어(`text-box`) 숫자와 낱말의 대문자 높이 가운데가 아이콘 가운데와 맞는다. [재빌드]의 글도 같다. 확인은 `CompactRowCentre`다.
- 데스크톱은 주 문서의 절 표시줄에 도구를 한 줄로 놓는다. 창이 넓어도 나란히 보기나 패널로 주 문서가 좁아지면 절 제목과 배율 단추를 단계적으로 줄인다. 배율은 [보기], 재빌드는 [문서]에서도 쓸 수 있다.

도구 및 설정 대화상자(`#more`)는 머리의 인스턴스 색 점과 이름(`#more-label`)으로 작업 중인 원고를 알려 준다. 대화상자의 접근성 이름은 `도구 및 설정`이고 이름표가 그 설명이다. [문서]·[보기]·[핀]·[설정]은 같은 높이의 내용 칸을 공유한다. 탭과 도움말은 제자리에 두고 긴 내용만 스크롤한다. [문서] 탭 아래 첫 줄에는 파일명·쪽 수와 커밋을, 둘째 줄에는 빌드 시각과 계정을 나누어 표시한다.

**도구 줄 높이.** 버튼은 한 높이(`--tb-h`: 데스크톱과 휴대폰·태블릿 시트 28px, 펼친 화면 터치 40px, 그 밖의 넓은 터치 화면 44px)이고 아이콘 버튼은 정사각형이다.

- 쪽 번호는 문서 위의 쪽 수를 눌러 열린 목록에서 입력한다. 휴대폰에서는 이동 시트를 쓴다.
- 폭 맞춤은 `move-horizontal` 아이콘 버튼이다. '폭' 한 글자 버튼은 뜻이 읽히지 않는다.
- 배율 버튼(`#btn-actual`)은 [↔] 앞에 서고, 지금 배율을 글자로 보인다(`89%`). 누르면 실제 크기(100%)가 되고, 배율이 100%로 읽히는 동안 눌린 모양(`aria-pressed`, `--accent` 바탕과 진한 테두리)이다. 도구 줄에 따로 배율 표시를 두지 않는다. 데스크톱에는 [메뉴]를 열지 않고 배율을 볼 곳이 없었고, 실제 크기를 뜻하는 아이콘은 읽히지 않기 때문이다. 이름과 설명은 갈 곳과 지금 배율을 함께 말한다(`실제 크기(100%)로 · 지금 89%`). 버튼 폭은 44px(컨트롤 높이 + 16px)로 고정하고 12px 표 숫자를 가운데에 둔다. `999%`가 넉넉히 들어가고, 글꼴이 줄의 컨트롤 자리를 정하지 않으며(글자 폭으로 정하면 기계마다 1px씩 옮겨졌다) 배율이 바뀌어도 줄이 흔들리지 않는다. 영어의 [Rebuild PDF]가 있어도 348px 패널의 한 줄에 든다.
- 데스크톱 문서 헤더는 왼쪽의 절 제목과 쪽 이동, 오른쪽의 재빌드·축소·확대·현재 배율·폭 맞춤·보기·본문 검색으로 나뉜다. 동작은 아이콘으로 표시하고 배율과 쪽 번호는 값을 표시한다. 터치 화면에서는 선택도 이 줄에 있다.
- [PDF 재빌드]는 회전 화살표로 표시한다. 원고가 PDF보다 새로우면 아이콘 뒤의 면을 주 색(`--primary`)으로 채우고 아이콘은 그 위에서 읽히는 색(`--primary-foreground`)으로 그린다(`.btn-default`). 누르거나 마우스를 올려도 그렇다. 도구 줄의 아이콘 버튼은 상자를 투명하게 두고 면을 `::before`에 그리므로, 채움은 버튼의 바탕이 아니라 그 면(`--face-fill`)에 준다. 빌드 중에는 화살표가 돌고 버튼을 다시 누를 수 없다.
- 오른쪽 핀 패널을 접거나 폭을 바꾸면 문서 도구는 주 문서 폭에 맞춰 움직인다. 탐색 줄의 탭과 핀 목록 버튼은 움직이지 않는다.
- [핀 다시 읽기]는 목록 도구 줄의 회전 화살표 아이콘이고, compact에서는 [메뉴] 안에 있다.

**데스크톱 패널의 두 x선.** 패널의 안쪽 여백은 그대로라 내용 폭은 그대로다. 상자는 상자 선, 곧 패널 안쪽 가장자리에서 12px에 서고, 상자 없는 글자와 글리프는 글자 선, 곧 25px에 선다. 상자 선은 카드·작성 패널·저장 줄이 이미 쓰던 자리이고, 글자 선은 모든 카드의 글이 이미 시작하던 자리다(카드의 1px 테두리와 12px 안쪽 여백). 상자 선의 컨트롤은 같은 방식으로 글을 글자 선에 둔다(1px 테두리, 12px 안쪽 여백). 목록 도구 줄(`#list-tools`)은 양 끝의 글과 아이콘을 카드의 바깥 테두리와 같은 선에 두고, 누르는 상자의 안쪽 여백은 그 바깥으로 낸다. 메타 줄(`#bar2`)은 상자 선에 파일명과 쪽 수를 두고 그 아래에 커밋과 빌드 시각을 둔다. 사용자 이름은 오른쪽에 붙이고 상태 칩은 아래에 모은다. 글이 길면 칩이 줄 처음으로 넘어가는데, 글자 선에 두면 그 칩이 상자 선을 벗어나기 때문이다. 작성 패널이 이름표를 칸과 함께 상자 선에 두는 것과 같다. 아이콘 버튼([⧉])은 상자를 상자 선에 두고 글리프는 상자 가운데에 둔다. 메타 줄의 사람(`#me`)은 칩이 어디에 있든 줄 끝에 서서 패널 오른쪽 상자 선에서 끝난다. 아바타는 곁의 칩과 같은 20px이고, 이름은 8px 떨어져(`--space-2`, 카드의 첫 댓글에서 아바타와 작성자 이름 사이와 같다) 메타 글과 같은 12px로 선다. 이름은 대문자 높이로 다듬어 그 가운데가 아바타의 가운데에 오고(§글자 가운데), 줄보다 긴 이름은 말줄임한다. 완료 구획의 보관함 행(`#list .arc-row`)은 상자가 없으므로 앞머리 아이콘이 글자 선에 서서 구획 머리의 꺾쇠 바로 아래에 오고, 번호가 구획 이름 아래에 온다. 행의 번호·줄 범위·시각은 크기와 글꼴이 달라도 대문자 높이의 가운데가 아이콘과 [답글]의 가운데에 선다. 행 끝의 [답글]은 상자라 상자 선에서 끝난다. 가운데 대화상자인 휴지통의 행은 제 대화상자의 선을 따른다. 확인은 `DesktopGrid`와 데스크톱 기하 가드(`test_a_mouse_at_1440_keeps_the_desktop_geometry_to_the_pixel`)다.

**데스크톱 패널은 정수 픽셀에 선다.** 패널 맨 위의 메타 글은 줄 높이가 정수 픽셀이다(`round(1.55em, 1px)`, 12px에서 19px). 그 줄에 소수가 있으면 칩 줄과 그 아래 목록 전체가 그만큼 픽셀 사이에 서고, 정수 픽셀에 그려지는 상자·아이콘과 제자리에 그려지는 글자가 서로 어긋나 가운데가 맞지 않아 보인다(§토큰 **높이는 글 줄이 아니라 토큰이 정한다**). 같은 까닭으로 메모 칸은 최소 높이와 줄 높이가 정수 픽셀이고, 작성 패널의 겹침 안내 줄, 변경 보기의 안내 줄·상태 줄·커밋 목록 머리도 줄이 정수 픽셀이다. 구획 띠는 아래 선 1px만큼 위에도 1px를 두어 내용을 짝수 높이의 가운데에 세운다. [메뉴] 바닥의 워드마크 묶음은 높이가 제 줄(`--hit`)이다. 잉크를 맞추는 세로 이동이 줄 상자를 키우면 메뉴의 아랫변이, 휴대폰에서는 바닥에 붙은 시트 전체가 픽셀 사이에 선다. 카드 스레드에서 댓글의 아바타와 상태 기록의 점은 20px 칸의 가운데가 곁의 머리 줄(작성자 이름이 있는 18px 줄) 가운데에 온다. 아바타의 머리글자는 제 상자(`.av-l`)를 대문자 높이로 다듬어 원의 가운데에 선다. [메뉴]의 배율 줄에서 `[100%]`는 곁의 `[−]`·`[+]`와 높이가 같고 배율 숫자는 대문자 높이로 다듬어 그 가운데에 선다. 원문 발췌의 `−`와 `+`는 제 행 첫 줄의 가운데에 선다(`1lh`). 확인은 `DesktopGrid`의 `test_the_panel_and_what_opens_from_it_stand_on_whole_pixels`·`test_a_comments_avatar_and_a_records_dot_stand_on_the_writers_line`·`test_a_done_rows_words_stand_on_one_centre`다.

**위치 한 줄.** `파일 L159` + 쪽 + (낮을 때만) '위치 불확실' 배지 + [복사]다. 참고문헌 항목으로 찾은 자리(`via` 가 `bib`)는 줄 번호 대신 인용 키로 `refs.bib · Kim2024` 라고 적는다(`placeName`·`locText`). 작성 패널, 펼친 핀 카드, 판정 대상의 이름이 같다. 자리를 읽는 사람의 말로 적는 두 곳은 키 앞에 `문헌`을 붙인다. 메모 팝오버는 `문헌 Kim2024 refs.bib`(자리가 모자라면 파일이 먼저 빠지고, 그래도 긴 키는 말줄임된다), 접힌 카드는 `1쪽 · 문헌 Kim2024 · “…”`이다. 키는 항목의 첫 줄에서 읽으므로, 작성 중에 범위를 넓혀 두 항목이 들거나 첫 줄을 빼면 `refs.bib L12-L18` 로 돌아간다. 저장한 핀의 줄을 손으로 고치면 `via` 가 지워져 카드도 줄 번호로 돌아간다. 복사하는 글은 언제나 줄 번호다. 범위 종류와 줄 수는 그 아래 범위 설명 줄이 말하므로 되풀이하지 않고, 드래그한 줄은 쪽 표시의 설명에 둔다.

**드래그한 글자.** 위치와 선택 방식 아래 한 줄이 PDF에서 고른 글자(`quote`, 공백 정규화 160자)를 붉은 따옴표와 함께 보인다(`#c-quote`, #185). 줄 번호만으로는 무엇을 골랐는지 알기 어렵기 때문이다. 한 줄을 넘으면 말줄임하고 전체 글은 툴팁에 있다. 누르면(터치는 탭, 키보드는 Enter) 줄을 바꿔 전부 보이고 툴팁은 빠지며, 다시 누르면 접힌다. 연 상태는 그 선택 동안 남아 범위를 바꿔도 그대로이고, 새로 고르면 접혀서 시작한다. 글자는 `--quote-ink` 색과 `--text-base` 크기이고 원고의 글이라 번역하지 않는다(`translate="no"`, 화면 낭독기 이름 `PDF에서 고른 글자`만 화면 언어다. Markdown 문서에서는 `문서에서 고른 글자`다). 줄 높이는 마우스 24px, 터치 44px이고 글줄은 그 가운데에 온다. 그린 상자가 없는 줄이라 히트를 넓히지 않고 줄 높이가 곧 히트다. 글자가 없으면(글자 없는 자리를 고른 영역) 줄도 틈도 없다. LaTeX·Typst 원고에서 고른 글자가 이 줄에 나온다. 보기 전용 PDF와 그림 문서의 영역은 원문 자리에 `영역 글자`를 이미 보이고, 그림 문서의 줄 선택은 `quote`가 요소 이름이라 위치 줄이 이미 말한다(`shownQuote`). 범위 사다리·범위 발췌와는 따로 있어 범위를 바꿔도 글자는 그대로다. 드래그한 글자는 범위가 아니라 고른 영역의 글이기 때문이다. 핀 카드도 같은 줄을 메모 바로 위에 둔다(접힌 compact 카드에서는 배지처럼 숨는다). 휴대폰 시트에서도 위치 줄·이 줄·메모 칸 전체가 첫 화면의 저장 줄 위에 들어간다(`QuoteLine`).

**범위 설명 줄.** 범위 사다리 위 한 줄이 `범위 L5-L6 · 2줄`처럼 저장하면 넘길 줄과 그 줄 수를 말한다(`rangeCap`). 칸이든 범위 발췌든 무엇으로 바꿔도 같은 줄이 그대로 바뀐다. 칸이 하나라 사다리를 숨겼고 범위가 그 칸과 같으면 칸 이름이 붙는다(`범위 L5 · 1줄 · 문단`). 사다리가 있으면 눌린 칸이 이름을 보이므로 붙이지 않는다. 어느 칸과도 맞지 않는 범위에도 이름을 붙이지 않는다. 줄 번호와 줄 수가 그 범위를 그대로 말하기 때문이다. '줄 직접 지정' 같은 이름은 사용자가 뜻을 읽지 못하므로 붙이지 않는다. 편집 카드의 설명 줄도 같고, 그 줄 범위를 누르면 `파일 L4-L5`가 복사된다(작성 패널은 위치 줄의 [복사]). 영역 핀의 편집 카드는 그 자리에 `쪽 2 · 영역`을 쓴다.

**범위 사다리.** 칸 하나를 고르는 한 줄 분절 컨트롤(라디오 묶음, §디자인 토큰과 컴포넌트)이고, 이름(`aria-label`)은 '범위'이며 범위 설명 줄 바로 아래에 있다. 칸이 둘 이상일 때만 보인다. 칸이 하나면 고를 것이 없고, `문단 · 1줄` 한 칸만 있는 분절은 정보 없이 자리만 차지한다(`drawLadder`, `RangeLadderAndCaption`). 칸 이름은 짧게 쓴다(`드래그한 줄 · 1줄`, `문단 · 40줄`, `abstract · 19줄`, `7월 · 8줄`). 같은 환경 이름이 겹칠 때만 '(바깥)'을 남긴다. 줄 범위는 칸 설명과 aria-label에 둔다. 넘치면 가로 스크롤하고 고른 칸이 보이게 맞춘다. 줄 단위의 미세 조정은 어느 레이아웃에서나 범위 발췌가 맡는다. 줄을 하나씩 늘이고 줄이는 스테퍼는 어느 레이아웃에도 두지 않는다.

**범위 발췌.** 모든 레이아웃에서 원문 자체가 범위를 바꾸는 컨트롤이다(`composer/view-excerpt.ts`, `RangeExcerpt`). 원문 자리에, 고른 줄을 파란 띠로 칠하고 그 위아래 한 줄씩을 흐리게 둔 줄 목록이 온다. 줄마다 번호, 글(띠는 4줄까지, 흐린 줄은 2줄까지), 오른쪽 44px 칸이 있다. 흐린 줄은 그 자체가 버튼이라, 누르면 범위가 그 줄까지 넓어진다. 오른쪽 칸에는 옅은 파랑 `+`가 있다. 띠의 첫 줄과 끝 줄(두 줄 이상일 때) 오른쪽 칸에는 `−` 버튼('이 줄 빼기 (L5)')이 있어, 누르면 그 줄이 빠진다. `+`와 `−`는 같은 28px 원이고 그 줄의 첫 글줄 높이에 놓이며, `−`의 히트는 44px다. 1행 위와 마지막 행 아래에는 흐린 줄이 없다. 다섯 줄이 넘는 띠는 첫 두 줄과 끝 두 줄 사이를 `… N줄`로 접고, 작성 패널의 [원문 펼치기]가 편다. 위에 한 줄이 생기거나 빠져도 움직이지 않은 끝 줄의 행이 화면에서 제자리에 남도록 시트를 그만큼 스크롤한다. 그래서 누른 손가락 밑에서 띠가 튀지 않는다. 바꾼 범위는 범위 종류가 `lines`이고(`setLines`), 설명 줄과 사다리의 눌린 칸이 바로 따른다. 원문 글은 `/api/snippet`에서 끝 줄과 그 이웃만 두 창 이내로 가져와 선택마다 기억한다. 스테퍼(`위 + − 아래 + −`)를 두지 않는 것은 사용자가 그것을 핀을 옮기는 단추로 읽기 때문이다. 편집 카드도 같은 발췌를 쓴다. 마우스와 키보드도 같다. 흐린 줄과 `−`는 버튼이라 누르거나 Enter·Space로 쓰고, 다시 그려도 초점이 다음 같은 동작으로 옮겨 가며(`excerptFocusTarget`), 범위 설명 줄은 바뀔 때만 읽히는 polite 라이브 영역이다(`setCap`).

발췌 위 안내 줄은 띠가 두 줄 이상일 때만 `−`를 말한다(한 줄 띠에는 `−`가 없다). 한국어는 낱말 사이에서만 줄을 바꿔(`word-break: keep-all`) 360px에서 한 음절이 홀로 줄에 남지 않는다. 키보드로 `+`나 `−`를 누르면 다시 그린 발췌가 초점을 이어받는다(`excerptFocusTarget`). 같은 줄의 같은 버튼이 남아 있으면 그것, 없으면 같은 쪽의 다음 흐린 줄이나 띠의 새 끝 줄 `−`라서 Enter를 거듭 누르면 같은 일이 이어진다. 그것도 없으면 그 줄에서 가장 가까운 버튼이다. 그래서 다시 그려도 초점이 문서로 빠지지 않는다. 범위 설명 줄(`#c-cap`, 편집 카드의 `.e-cap`)은 polite 라이브 영역이라 화면 읽기 프로그램이 바뀐 범위를 읽는다. 바뀌었을 때만 다시 쓴다(`setCap`). 영역 선택에는 발췌가 없고 영역 글자가 그대로 보인다.

**글자에서 시작한 드래그는 글자로 유지한다.** LaTeX·Typst 원고, 한글·Word 문서와 보기 전용 PDF에서 두 끝점이 같은 글줄이나 읽는 순서가 이어지는 본문에 있으면 `글자`를 고른다. 역방향으로 끌어도 첫 줄의 시작 글자부터 마지막 줄의 끝 글자까지 같은 문구가 줄별로 강조된다. 문단의 마지막 줄이 짧게 끝나고 다음 문단의 첫 줄이 들여써져 있어도 같은 열이면 이어진다(`sameMargin`). 줄마다 가장 많은 글자의 크기가 같고(`sameSize`) 줄 간격이 본문과 맞으며, 한 덩어리로 놓인 두 줄의 왼쪽 끝이 들여쓰기 폭 안에 있을 때만이다. `lineno`가 왼쪽이나 오른쪽 여백에 단 줄 번호는 본문이 아니므로(`searchNumbers`, §본문 검색) 심사용 원고에서도 이어지고, 번호는 인용에 들어가지 않는다. `영역 안 글자`는 사각형 안의 글자를 그대로 모으므로 여백까지 두른 사각형에서는 번호도 든다. 그래서 옆 단이나 표의 다른 칸, 크기가 다른 제목·각주로는 이 규칙이 건너가지 않는다. 줄 안의 수식 때문에 PDF.js가 한 줄을 옆으로 나란한 조각들로 읽으면, 끌기는 두 끝이 함께 놓인 열의 조각만 잇고 다른 조각은 인용에서 빠진다. 옆 열이나 그림·여백으로 넘어가면 마지막으로 연결된 글자에서 멈추고, 다시 같은 흐름에 들어오면 이어 간다. 그 상태에서 놓으면 마지막 글자까지 원고 위치를 찾는다. `영역`을 직접 고르면 실제로 놓은 지점까지 사각형을 그린다. 빈 곳에서 시작하면 처음부터 영역을 그린다. 글자를 고를 수 있는 곳에서는 포인터가 I자로 바뀐다. 단어와 줄 사이의 좁은 공백을 지나도 줄별 강조를 유지한다. 표에서는 옆 열의 글자가 PDF에 먼저 기록돼 있어도 같은 열에서 정렬과 줄 간격이 맞는 행을 잇는다. 원고의 편집 범위가 표 전체여도 인용은 선택한 글자에 한정한다.

**글자가 많은 그림이 있는 쪽에서도 본문은 글자로 고른다.** 수천 개의 표식이나 눈금이 놓인 쪽도 PDF.js의 글자 조각 8192개, 글자 65536자까지 읽는다(`PASSAGE_LIMIT`). 끄는 동안에는 두 끝 사이의 글만 따라가고, 사각형 안의 글자는 놓을 때 읽는다(`followedText`·`initialChoice`). 한도를 넘는 쪽에서는 `영역`만 고를 수 있고, 검색은 쪽의 크기와 관계없이 읽는다.

**끌기의 두 끝 글자는 PDF가 글자를 그린 자리로 정한다.** PDF.js의 글자 조각은 전체 폭만 알려 주므로, 양쪽 맞춤으로 벌어진 낱말 사이나 문장 뒤의 넓은 공백, 자간을 폭 비율로 나누면 옆 문장의 글자가 인용에 섞인다. 그래서 끌 쪽은 그리기 명령에서 글자마다의 자리를 읽는다(`rules-glyphs.ts` `drawnGlyphs`·`textEdges`, `flow-glyphs.ts`). 읽은 글자와 조각의 글자나 폭이 맞지 않는 조각(오른쪽에서 왼쪽으로 쓰는 글 등)은 폭 비율로 어림한다. 큰 그림이 든 쪽처럼 그리기 명령이 `GLYPH_WAIT_MS` 안에 오지 않으면 어림한 자리로 먼저 답하고, 오면 바꾼다. 어림한 자리로 저장된 인용은 그 자리로도 찾아(`replayPassage`) 계속 줄별로 강조한다.

**선택은 핀 목록을 열지 않는다.** 접어 둔 목록은 선택을 시작해도 접혀 있다. 하단 시트를 접어 뒀으면 PDF·마크다운·텍스트의 선택 곁에 간편 메모를 띄운다. [자세히]를 누르면 시트에 작성 칸만 띄운다. 저장하거나 취소하면 작성 칸을 닫는다. 직접 열어 둔 핀 목록은 그대로 둔다.

드래그를 놓으면 원고 위치를 찾는 동안에도 강조가 남는다. 가능한 선택 방식은 아이콘으로 메모 팝오버의 머리에 표시한다(§패널 정리 **선택 상자 곁 메모**). 팝오버가 뜨지 않는 태블릿과 펼친 화면의 터치 선택에서는 끝점 곁에 두고, 위아래가 좁으면 선택한 글자 옆에 놓는다. 작성 패널과 모바일 시트에서는 같은 방식을 이름으로 고른다. 위치를 찾는 중에 바꾼 방식은 응답 뒤에도 유지한다. 표 한 열처럼 사각형 안에 중심이 든 글자만 필요하면 `영역 안 글자`를 누른다. 방식이 바뀌어도 메모와 원고 줄 범위는 유지한다. 끝점의 방향은 이 탭의 임시 메모에만 남긴다.

**고른 영어 글을 한국어로 번역한다.** PDF에서 드래그로 글자를 고르고 브라우저의 내장 번역기를 쓸 수 있으면, 열린 메모창이나 작성 패널에 [한국어로 번역]이 나온다. PDF가 열리기 전에 PNG에서 드래그해도 바로 메모를 쓸 수 있다. 같은 문서와 빌드에서 고른 글자를 읽을 수 있게 되면 기존 선택 방식을 유지한 채 번역 버튼이 나타난다. 버튼을 누르면 PDF에서 고른 글 전체를 번역한다. 핀에 쓰는 160자 인용문은 별도로 유지한다. 첫 사용에는 브라우저가 언어 모델을 내려받을 수 있다. 화면은 준비와 번역 상태를 표시하고, 입력 한도를 넘으면 더 짧게 고르라고 안내한다. 번역 결과는 한국어 일반 텍스트로 표시하고 안내 문구는 화면 언어를 따른다. [자세히]로 작성 패널을 열어도 결과와 메모가 이어진다. [번역 닫기]는 번역 칸만 닫는다. 선택·선택 방식·문서·빌드가 바뀌면 앞선 번역을 지우고 늦게 온 응답을 버린다. Limn은 선택문을 번역 요청으로 전송하거나 결과를 저장하지 않는다. 브라우저에 내장 번역기가 없거나 사용할 수 없으면 기존 선택과 메모를 쓴다.

**원문 위치를 찾지 못한 선택.** PDF에서 드래그한 글자를 읽을 수 있으면 원문 줄을 찾지 못해도 작성 패널의 오류 안내 아래에서 [한국어로 번역]을 쓸 수 있다. 원문 위치가 없거나(`no_source_here`) 생성 파일을 가리키거나(`generated_file`) 원고 밖을 가리키거나(`synctex_outside`) 원문 파일을 읽지 못한 경우(`source_unreadable`)에 해당한다. 번역할 글은 화면의 PDF에서만 가져온다. 메모는 그대로 남고 핀은 저장할 수 없다. 화면의 빌드가 사라졌으면 새 PDF에서 다시 고른다.

**고른 뒤 원고가 바뀌면.** 선택은 고른 때의 판에 머문다. 작성 패널은 그 판(`src_mtime`)을 선택과 함께 들고 있다가 저장할 때 보내고, 서버는 고른 글이 옮겨 간 줄에 핀을 저장한다([api.md](api.md) §고른 판 (`src_mtime`)). 옮겨 저장된 것은 따로 알리지 않는다. 핀은 고른 글 위에 서고, 목록과 마크가 그 줄을 보인다.

- **보이는 줄 번호와 글은 늘 한 판의 것이다.** 뒤에 온 `/api/snippet` 답이 다른 판의 것이면 그 글·사다리·상자를 쓰지 않는다(`sameVersion`). 같은 번호의 다른 글을 고른 글처럼 보이면 사람이 잘못된 범위를 확인하고 저장하기 때문이다. 아직 읽지 않은 줄은 발췌에 `…`로 남고, 상자는 마지막 자리에 있고, 제안 수정은 `고른 뒤 원고가 바뀌었습니다. 자리를 다시 골라 주세요`로 원문을 채우지 않는다. 다시 고르면 모두 지금 판으로 이어진다.
- **강조는 고른 글에 머문다.** 고른 줄에 칠하는 강조(`.md-sel`)는 저장과 같은 글을 가리킨다. Markdown과 텍스트 문서가 새 판으로 다시 그려지면 고른 판의 원문과 새 원문을 견주어 고른 줄이 옮겨 간 자리를 칠한다(`markdown/view-marks.ts` `chosenPlace`, `rules-location.ts` `carriedLines`). 바뀐 곳보다 위의 줄은 번호가 그대로이고, 아래의 줄은 문서 끝에서 잰 거리가 그대로다. 바뀐 곳 사이의 줄은 두 판 모두 그 글이 한 번만 설 때 따라간다. 글이 고쳐졌거나, 같은 글이 여러 곳에 있거나, 새로 고침으로 고른 판의 원문이 남지 않아 가릴 수 없으면 강조를 거둔다. 같은 번호의 다른 글을 고른 글처럼 칠하지 않는다. 다시 잡는 자리의 후보도 같다.
- **겹침은 같은 판의 줄끼리만 견준다.** 핀 목록은 원고를 따라가므로, 고른 뒤 원고가 바뀌면 목록의 줄 번호는 선택과 다른 판의 것이다. 핀이 마지막으로 맞춰진 판(`synced_at`)이 고른 판과 다르면 견주지 않는다(`overlapsFor`). 번호만 같은 다른 글의 핀에 [덧붙이기]를 권하면 메모가 엉뚱한 핀에 들어가기 때문이다. 그래서 원고가 바뀐 뒤에는 다시 고를 때까지 겹침을 알리지 않는다. 파일 날짜가 과거로 돌아간 원고도 다시 고쳐질 때까지 알리지 않는다.
- **고른 글을 찾지 못하면 저장하지 않는다.** `409 source_changed` 는 다른 저장 실패와 같은 자리에 뜬다(§알림 자리). 글은 할 일이 먼저다: `자리를 다시 골라 주세요 — 원고가 바뀌어 고른 글을 찾지 못했습니다`. 좁은 상태 줄은 ` — ` 앞만 보이기 때문이다. 선택과 메모는 그대로다. 다시 고르면 이 메시지는 사라지고(`NOTICE_TOPIC.PICK`) 쓰던 메모에 이어 저장한다. 다른 까닭의 저장 실패는 다시 골라도 남는다.
- **초안도 판을 지닌다.** 탭에 남는 초안을 되살린 선택은 고른 때의 판을 그대로 지녀, 새로 고침 뒤의 저장도 같은 길을 간다.

**오프라인 번역.** 연결된 동안 [오프라인으로 받기]로 원고와 뷰어 파일을 준비하고, 한 번 번역해 내장 번역기의 영어·한국어 언어 팩을 준비한다(§끊긴 채 보기와 핀 쌓기). 연결이 끊긴 뒤에도 이미 열어 둔 PDF에서 새로 드래그한 글자나 빠른 선택으로 고른 문단을 작성 패널의 [한국어로 번역]으로 읽는다. 좁은 화면에서는 드래그한 뒤 아래 핀 버튼(`#btn-side`)으로 작성 패널을 연다. PDF 글자를 읽을 수 있고 언어 팩을 사용할 수 있어야 한다. 영역만 고르는 동작은 기존 선택을 연다. 오프라인 핀은 원래의 저장 큐를 따르고 번역은 그 큐에 들어가지 않는다.

**원고 범위와 인용문을 따로 확인한다.** 인용문을 펼치거나 원고 범위를 직접 바꾸거나 위치를 다시 잡으면 원고 상자를 그린다. 기본 단계에서 인용문을 접으면 선택한 강조로 돌아온다. 문단이 아닌 자리의 빠른 선택·그림 요소·오프라인 선택은 기존 위치 찾기를 쓴다. PDF 글자를 읽지 못하면 서버가 찾은 인용문과 위치를 사용한다. 이때 드래그가 원고 상자와 떨어져 있으면 원고 상자를 우선한다.

**원고 범위는 조각마다 그린다.** 조각이 여럿이면 상자 자신이 첫 조각에 서고 조각마다 상자 하나를 그 쪽에 더 그린다(`.sel-part`). 선택의 한 자리는 그 상자 하나이므로 눌림이 이 선택을 닫는지 견주는 상자는 그대로 첫 조각이다. 다만 바깥 누름 판정은 조각 전부를 상자 안으로 센다(§핀 마크의 조각). 메모 팝오버는 첫 조각 하나가 아니라 화면에 보이는 조각 전부를 따른다(§패널 정리의 **선택 상자 곁 메모**).

- **범위가 바뀌면 따라간다.** 사다리의 칸을 바꾸거나 범위 발췌로 줄을 넣고 빼면 상자가 그 범위로 간다. pick 답은 기본 단계의 상자만 싣고, 다른 범위의 상자는 `GET /api/snippet?levels=1&boxes=1` 이 답한다. 작성 중인 선택은 그 범위를 아직 아무도 답하지 않았을 때 이 경로를 그 두 플래그로 부른다. 물음이 나가 있는 동안 패널을 다시 그려도(발췌의 줄이 늦게 오는 경우) 같은 범위를 또 묻지 않는다. 답이 오면 그 답이 패널을 다시 그린다. 그 물음이 실패하면, 그사이 다시 그린 패널이 답을 기다리고 있었을 때는 곧바로 다시 묻고 아니면 다음에 다시 그릴 때 묻는다. 문서를 떠났다가 돌아와 그 답을 쓰지 않게 되었을 때도 다시 묻는다. 물음은 250ms 기다렸다 나가므로, 그 안에 다른 단계로 옮기면 떠난 단계의 물음은 보내지 않는다.
- **편집 카드는 사다리만 묻는다.** 카드를 열 때와 저장·위치 다시 잡기 뒤 다시 맞출 때의 읽기는 `levels=1` 만 붙이고 `boxes=1` 은 붙이지 않는다. 카드는 상자를 쓰지 않기 때문이다 — 저장된 핀의 마크는 핀 목록이 답하고, 카드의 원문·사다리는 줄만 쓴다. 상자는 단계마다 글줄 수만큼 프로세스를 돌려야 나오므로, 쓰지 않을 상자를 받으면 카드를 열 때마다 그 값을 문다([api.md](api.md) §줄 핀의 상자 (`boxes`)). `levels=1` 까지 빠지는 것은 발췌에서 줄을 고쳐 글만 다시 읽을 때다. 작성 중인 선택은 그 새로 고침에도 두 플래그를 붙인다. 상자가 그 줄을 따라가야 하기 때문이다.
- **답이 올 때만 움직인다.** 아직 아무도 답하지 않은 범위에서는 상자를 그 자리에 둔 채 묻는다. 요청하는 동안 드래그한 사각형으로 되돌리면, 사람에게 핀의 범위가 아닌 자기가 긁은 자리를 보이게 된다 — 이 규칙이 없애려는 바로 그 장면이다. 답이 "조각 없음"이면 그때 드래그한 사각형으로 돌아간다. 그 빌드가 읽은 줄을 남기지 않았으면 pick이 답한 기본 단계에만 상자가 붙으므로, 칸을 누르면 상자가 드래그한 자리로 돌아간다([domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역).
- **한 답이 사다리 전체를 싣는다.** 그래서 한 범위를 물으면 그 주위 단계의 상자도 함께 들어오고, 뒤에 그 단계로 옮기면 다시 묻지 않는다. 답은 선택 옆에 두고 초안에는 넣지 않는다. 지금 화면 빌드로 잰 좌표는 초안이 지닐 값이 아니다.
- **답은 그 상자를 잰 빌드에 묶인다.** 상자는 그 빌드가 찍은 쪽 위의 자리이므로, 답은 그 범위와 함께 답이 밝힌 빌드(`boxes_build`) 아래 둔다. 쪽 수가 그대로인 새 빌드는 작성 패널이 열린 채 쪽 그림만 갈아 끼우고 선택은 그대로 두므로, 앞 빌드의 답은 새 쪽에서 찾지 않는다. 아직 아무도 답하지 않은 범위가 되어 위 **답이 올 때만 움직인다**대로 상자는 선 자리에 머물고 새 빌드에 다시 묻는다 — "조각 없음"으로 읽어 드래그한 사각형으로 돌아가지 않는다. pick이 실은 기본 단계의 상자도 그 pick이 답한 빌드의 것이라 같이 빠진다. 저장이 보내는 `pdf_build` 는 그 pick의 것 그대로다.
- **물을 때 믿던 빌드가 아니라 답이 밝힌 빌드다.** 서버는 답할 때의 화면 빌드로 재므로, 요청이 오가는 사이에 끝난 빌드로 잰 답이 온다. 화면과 `meta` 가 아직 앞 빌드일 때 그 답을 물을 때 믿던 빌드 아래 두면 새 빌드의 조각을 옛 쪽 위에 바로 그린다. 그래서 답이 밝힌 빌드 아래 두고, 그 이름이 지금 화면 빌드와 다르면 이 범위는 아직 답이 없는 것으로 읽어 상자를 그 자리에 둔다. 빌드를 적지 않은 답(잴 쪽이 없는 문서·빌드, 이 필드를 모르는 서버)만 물을 때의 화면 빌드 아래 둔다.
- **답이 다른 빌드의 것이면 화면 빌드가 바뀔 때까지 다시 묻지 않는다.** 서버는 제가 가진 빌드로 재고, 요청은 이 화면의 `meta` 를 당겨 오지 못한다. 그러니 다시 물어도 같은 답이 온다. 작성 패널은 다시 그릴 때마다 이 계산을 하므로, 물으면 `meta` 가 따라올 때까지 다시 그릴 때마다 요청 하나씩을 보내게 된다(빌드 도는 동안 1초, 그 밖에는 5초 폴링이고, 탭이 숨으면 멈춘다). 그래서 그런 범위는 묻지 않고 상자를 선 자리에 둔다. 화면이 그 빌드가 되면 이미 들고 있는 그 답을 찾아 그리므로 요청이 아예 필요 없다. 화면이 또 다른 빌드가 되면 이 기록이 더는 맞지 않아, 아무도 답하지 않은 범위처럼 한 번 묻는다. 기록은 답이 다른 빌드를 밝힌 범위에만(그 답이 실은 사다리의 단계까지) 남기고, 아직 아무도 답하지 않은 범위와 화면이 앞질러 간 답을 지닌 범위는 전처럼 묻는다. 상자와 같이 선택 옆에 두므로 선택이 사라지면 함께 사라진다.
- 그림 문서의 상자는 아래 **그림 요소**가 맡고, 브라우저가 원문을 그리는 문서에는 상자를 그릴 쪽이 없다.

**그림 요소.** 그림 문서의 pick은 드래그 밑의 요소와 그 조상의 사다리를 돌려준다. 단계마다 그 요소(`levels[].el`: id, 뿌리부터의 경로, 이름, 쪽 위 상자 `frac`)가 붙어 있어, 작성 패널은 서버에 다시 묻지 않고 요소를 보인다.

- '새 핀' 상자가 고른 요소의 상자로 옮겨 붙는다. 저장하면 이 상자가 핀의 마크가 된다. 저장 전에 결과를 보이는 미리보기이고, 따로 확인하는 단계는 없다.
- 위치 줄은 요소 경로(`#c-path`)와 코드 줄(`#c-loc`)이다. 예: `B2 › 달력 › 7월 · B2_calendar.py L88-L95`. 경로의 이름은 pick 답의 `path_names` 가 주는 지도의 이름(요소의 `label`, 없으면 `part`)이다. 그래서 단계가 없는 조상(합쳐진 단계, 사다리 한도 밖, 다른 파일에서 그린 요소)과 영역 답(코드 줄 없는 요소)의 상위 요소도 이름으로 적는다. 지도가 이름을 주지 않은 요소(보통 그림의 뿌리)나 `path_names` 가 없는 답은 전처럼 그 요소를 실은 단계의 이름, 없으면 id로 적는다. 경로의 설명은 요소 id와 눌렀을 때 하는 일이다. 복사 형식은 줄 핀과 같은 `파일 L시작-L끝`이다. 경로는 고른 요소를 확인하는 길이기도 하다. 경로 위에 마우스를 올리거나 초점을 두면 쪽 위의 '새 핀' 상자가 더 굵게 그려지고(`.sel.hi`), 눌러서(터치는 탭, 누름 영역 44px) 상자가 영역 밖이면 영역 안으로 스크롤하고 깜빡인다(`showElementBox`, `.sel.flash`). 글자 색은 위치 줄의 보조 글자 그대로(흐림)이고 포인터가 올 때만 `--foreground` 와 실선 밑줄로 답한다. 설명(`data-tip`)은 눌렀을 때 하는 일을 말한다.
- 범위 사다리의 칸 이름은 요소 이름(`label`, 없으면 `part`, 없으면 id)이고 줄 수가 붙는다. 사용자가 쓴 이름이라 환경 이름 틀(`levelLabel`)을 거치지 않는다. 칸을 바꾸면 상자·위치 줄·원문이 그 요소로 바뀐다. 줄이 같아 합쳐진 칸은 남은 칸의 요소를 쓴다.
- 범위 발췌로 줄을 직접 맞춰도 고른 요소와 상자는 그대로다.
- 저장과 위치 다시 잡기는 고른 요소를 쪽 위 상자(`frac`)까지 `el`로 보내고, 그 상자를 핀의 `frac`으로도 보낸다. 그래서 지금 빌드의 지도 없이 그리는 마크도 사람이 본 상자 자리에 온다. 요소 칸이면 범위 종류도 그 요소의 것(`el:<부품>`, 뿌리는 `figure`)이다. 이 이름 규칙은 서버의 `builds.figure_map.element_kind`와 같고, [`src/limn/viewer/tests/test_viewer.py`](../../src/limn/viewer/tests/test_viewer.py)가 같은 요소로 둘을 대조한다. 위치 다시 잡기 배너의 '새 위치' 상자도 새 요소에 맞춰진다.
- 위치 다시 잡기는 늘 새 위치 전체를 보낸다. 새 자리에 요소가 있으면 그 요소를, 없으면 `el` 없이 보내고, 그러면 서버가 핀의 `el`을 지운다(`el`은 위치 필드다). 서버는 줄 핀을 영역 핀으로, 영역 핀을 줄 핀으로 바꾸지 않는다. 그래서 모양이 다른 후보(줄 핀인데 지도를 못 읽었거나 코드 없는 요소가 답한 자리, 또는 그 반대)는 [이 위치로 바꾸기]를 내놓지 않고, 배너가 이유를 말하며 다시 고르기를 기다린다.
- 편집 카드의 범위 사다리는 원문 줄 단계 하나(`raw`, 화면에는 `지금 범위`)뿐이라 보이지 않고, 범위 설명 줄만 있다. 그림 문서 파일에는 `/api/snippet`이 요소 단계를 주지 않는다. 손대지 않고 저장하면 아무것도 보내지 않는다. 범위 발췌로 줄을 바꾸면 범위 종류가 `lines`가 되고, 핀의 `el`은 그대로 남는다(범위 고치기는 위치 바꾸기가 아니다). 위치 다시 잡기나 409로 핀이 바뀌면 편집 카드는 핀의 새 요소를 따른다.
- 요소 상자가 없는 답(`frac`이 없거나 유한한 네 수가 아니다)이면 상자는 드래그한 자리에 남는다.
- 코드 줄이 없는 요소(지도에 `src`가 없거나, 스크립트를 문서 폴더 안에서 읽지 못하거나, 줄이 지금 파일을 넘는다)는 영역 선택처럼 보이고, 쪽 옆에 '코드 없는 요소'가 붙는다. 지도를 읽지 못하면 영역으로 떨어지고 쪽 옆에 '영역'이 붙는다. 두 경우 모두 경고 줄이 이유를 말한다.
- 카드도 같은 이름표를 단다. 코드 줄이 없는 요소의 영역 핀은 '코드 없는 요소', 지도를 읽지 못한 때의 영역 핀은 '영역'이고, 보기 전용 PDF의 영역 핀만 '보기 전용'이다.

**원문.** (영역 선택) 기본 4줄로 접고, 넘치면 흐리게 끊는다. 원문 바로 밑 한 줄의 오른쪽 끝에 [원문 펼치기]가 있고, 그 버튼이 숨으면 줄도 없다. 원문은 늘 줄을 바꿔 보인다. 문단 하나를 한 줄로 쓰는 원고가 흔해 끄고 볼 일이 없으므로 토글이 없다. URL·긴 명령처럼 끊을 곳 없는 낱말도 칸 안에서 끊는다(`overflow-wrap: anywhere`, 범위 발췌·편집 카드·소스 diff도 같다, `SourceAlwaysWraps`). 긴 한 줄이 여러 줄로 접히는 원고가 흔해, 넘침은 줄 수가 아니라 그린 높이로 잰다.

**동작 줄.** `[취소] [핀 저장]`을 1:2로 나눠 패널 바닥에 고정한다(`#c-actions`, 작성 패널 밖·목록 뒤). wide는 패널 flex 열의 바닥이다. compact에서는 보이는 화면의 바닥이다. 휴대폰·태블릿 시트에서는 화면 아래 가장자리, 펼친 화면에서는 패널 바닥(아래 동작 줄 바로 위)이다. 시트의 아랫변은 늘 화면 바닥(`bottom: var(--kb)`)이므로, 동작 줄은 스크롤 상자(`#right`)의 sticky 바닥이면서 목록이 짧을 때도 그 바닥까지 내려간다(`margin-top:auto`). 그래서 시트를 끝까지 올려도 목록 뒤를 따라 올라와 그 아래에 빈 시트를 남기지 않고, 시트를 끄는 동안에도 화면 바닥에 있으며, 키보드가 올라오면(레이아웃이 줄어듦 / `--kb`) 키보드 바로 위에 있다. 터치에서 이 줄은 56px(44px 버튼 + 12px)이다(`BottomActionRow`).

편집 카드의 `[위치 다시 잡기] [취소] [저장]`도 compact에서는 같은 바닥 줄이다. 카드 안의 sticky 줄은 카드 안에서만 붙으므로 이 줄은 화면에 고정한다(`position:fixed`). 휴대폰·태블릿 시트에서는 화면 바닥(태블릿은 640px 칸), 펼친 화면에서는 패널 폭으로 아래 동작 줄 바로 위다. 목록은 그 높이만큼 끝에 여백을 둬 마지막 카드가 줄 위로 올라온다. 바닥 줄은 하나다. 작성 패널이 함께 열려 있으면 `[취소] [핀 저장]`이 바닥 줄이고, 편집 카드의 줄은 카드 안에 남는다. 마우스 데스크톱(`wide`)에서는 두 줄 모두 그대로다.

**작성 패널의 순서.** 모든 레이아웃이 한 순서다. 위치 줄 → (있으면) 드래그한 글자 → 메모 칸(@태그 미리보기·질문 제안·담당 줄이 따라온다) → (판정 낱말이 있는 문서면) 판정 줄(`#c-verdict-row`, §판정 핀) → 종류 줄(`#c-kind-row`: 종류 · [제안 수정]) → (켰으면) 제안 문안 칸(`#c-sg`, §제안 수정) → 겹침 안내 → 범위 묶음(`#c-range`: 범위 설명 줄 · 범위 사다리 · 범위 발췌 · 원문 밑 줄)이다. 마우스 데스크톱(`wide`)도 같은 순서와 범위 발췌를 쓰고, 바탕도 패널 그대로다. 메모 칸을 범위 묶음 뒤에 두면 휴대폰에서 동작 줄 밑에 깔리고, 키보드를 올리면 위치 줄이 화면 밖으로 밀린다. 이 순서에서는 360×780에서도 메모 칸 전체가 동작 줄 위에 있고, 키보드를 올려도 위치 줄이 메모 칸 바로 위에 남는다(`PhoneComposer`). 터치 화면의 시트와 펼친 화면 패널(휴대폰·태블릿 시트, `mid` 대역. 키보드를 올리면 200px쯤 남는 짧은 화면은 빼고)에서는 작성 패널의 글 칸(메모 칸, 제안 문안 칸)에 초점이 있는 동안 위치 줄이 목록 구획 머리처럼 도구 줄(펼친 화면은 패널 맨 위) 아래에 붙고, 스크롤해 들이는 칸은 그 줄 아래에 온다(스크롤 여백에 잰 줄 높이 `--loc-h`를 더한다). 제안 문안 칸은 메모 칸과 종류 줄 아래에 있어, 키보드를 올리면 위치 줄부터 칸까지가 도구 줄과 저장 줄 사이에 들어가지 않는다(320×720에서 그 사이는 약 210px이고, 두 줄짜리 칸까지도 260px가 넘는다). 줄이 붙지 않으면 칸을 스크롤해 들일 때 위치 줄이 밀려나고, 320×720에서는 메모 칸을 가운데 둘 때도 위치 줄의 절반이 도구 줄 밑에 깔린다. 붙은 줄은 어느 칸 위에도 남는다(`SuggestFit`). 종류는 메모의 성격이라 메모 곁에 두고, 제안 수정은 메모 대신 또는 메모와 함께 쓰는 요청이라 같은 줄에 두며, 범위를 바꾸는 것과 그 결과인 원문은 한 묶음으로 끝에 둔다. 펼친 화면도 같은 순서다(`MidComposerOrder`). 종류는 범위 묶음 밖에 두어 묶음을 가르지 않는다. 블록 사이와 범위 묶음 안은 모두 8px 한 간격이다(`ComposerSamePass`). 마크업이 이 순서라 Tab도 화면 순서를 따르고 화면을 거슬러 가지 않는다. 겹침 안내와 범위 묶음은 `#c-body`가 숨으면(pick 실패) 함께 숨는다.

compact에서 작성 패널은 시트·패널의 바탕 그대로이고, 아래 선으로 목록과 갈린다. 회색 카드 바탕을 쓰면 흰 시트 안에 회색 상자가 뜨고, 태블릿 시트의 640px 칸에서는 따로 노는 상자가 된다. 위치 줄 끝의 [복사]는 줄 끝 ghost 아이콘이다(터치는 그린 36px, 히트 44px. 마우스 데스크톱도 같은 ghost를 28px로 그린다). 작성 패널의 테두리는 글 칸(메모 칸, 켰을 때 제안 문안 칸)뿐이라, [제안 수정] 스위치는 테두리 없는 ghost이고 저장 줄의 [취소]와 겹침 안내의 [덧붙이기]·[따로 저장]은 편집 카드의 [취소]와 같은 채운 secondary다. 그래서 같은 바닥 줄의 [취소]가 두 곳에서 같은 모양이다(`ComposerOneBorder`).

- 겹침 안내는 한 줄이다. 짧은 관계(`#4와 같은 범위`, 카드 배지와 같은 말)와 `[덧붙이기] [따로 저장]`을 한 줄에 두고, 줄 범위가 붙은 전체 문장은 짧은 관계의 설명에 둔다. 다른 레이아웃은 문장과 `[#4 메모에 덧붙이기] [별도 핀으로 저장]` 그대로다.
- 작성하는 동안 휴대폰 시트는 화면의 80%로 올라온다(`body.sheet-up`). 이 높이는 기억하지 않는다. 저장하거나 취소하면 저장된 높이로 돌아가고, 작성 중에 사용자가 높이를 정하면(끌기·탭·[메뉴] 단계·키) 그 높이가 이긴다(`SHEET_KEPT`). 태블릿 시트는 작성 중에도 높이를 그대로 둔다. 메모 칸이 둘째라 45%에 위치 줄·메모 칸·저장 줄이 들어가고, 방금 끌어 고른 쪽이 시트 위에 보인다. 키보드가 올라와(메모 칸 같은 패널 입력 칸에 초점이 있을 때) 셋이 들어가지 않으면 들어갈 만큼만 올라오고, 60%를 넘지 않는다(`tabletLift`, `sheetLift`). 키보드가 내려가면 원래 높이로 돌아오고, 이 높이도 기억하지 않는다. 그때 위치 줄을 시트 위쪽으로 끌어와 메모 칸 위에 둔다(`keepFieldInView`). [제안 수정]을 켜 제안 문안 칸이 열려 있는 동안에도 같다. 칸은 메모 칸과 종류 줄 아래라 45%에서는 저장 줄 밑에 깔리므로, 키보드가 없어도 위치 줄부터 칸까지와 저장 줄이 들어갈 만큼(칸 아래 8px 한 간격) 올라오고, 60%를 넘지 않는다. 칸이 자라면 따라 올라오고, 스위치를 끄거나 저장·취소하면 저장된 높이로 돌아오며, 이 높이도 기억하지 않는다. 60%에도 들어가지 않는 긴 칸은 시트 안에서 스크롤한다.

**선택 버리기와 되돌리기.** 메모를 쓴 선택을 Esc나 [취소]로, 또는 상자 밖 PDF의 짧은 누름(아래 **상자 밖 누름**)으로 버리면 선택은 바로 사라지고, 상태 줄에 `선택 취소됨 · [되돌리기]`가 6초 남는다. 다른 곳을 눌러도 끝나지 않는다(§알림 자리, 원칙 2). 버린 자리(작성 패널)는 이미 없으므로 상태 줄이 그 자리다(§알림 자리). [되돌리기]는 선택(`COMPOSE.current`)·메모(@태그 힌트 포함)·종류·담당·제안 수정(스위치·글·`base`)·점선 상자를 그대로 되살린다(`restoreSelection`). 확인 대화상자는 두지 않는다(결정 단계는 적게, 되돌리기로 받친다). 메모가 비었고 고친 제안 문안도 없거나, 위치를 아직 찾는 중이었으면 되돌리기가 없다. 그사이 새 선택이나 메모 초안을 시작했으면 되살리지 않는다(새 것이 이긴다). 같은 문서·같은 빌드가 아니면 현재 메모가 비어 있을 때 메모만 돌아오고, 자리를 다시 골라야 한다고 상태 줄이 경고한다.

**닫힌 뒤의 초점.** 초점을 가진 채 작성 패널(또는 상자 옆 메모 팝오버)이 닫히면(Esc, [취소], 저장, 덧붙이기) 초점은 `<body>`로 떨어지지 않고 그 일이 있던 자리로 간다(`focusPlace`). 떨어진 초점에서는 다음 Tab이 옆 막대의 첫 컨트롤(`#open-toggle`)로 갔다. 저장과 덧붙이기는 그 핀의 마크다(Markdown 문서는 배지). 거기서 다음 Tab이 그 마크나 배지에 붙은 저장 칩의 [되돌리기]다. Esc와 [취소]는 고른 자리다. Markdown 문서는 끌거나 누른 첫 줄(블록으로 넓어졌어도 누른 줄), PDF는 그 쪽이다. 컨트롤이 아닌 자리는 초점을 가진 동안만 `tabindex="-1"`을 단다(`focusHold`). 자리가 화면에 없으면 문서 영역(`#left`)이다. 그사이 사람이 초점을 다른 곳에 두었으면 그대로 둔다. 저장과 덧붙이기는 응답과 핀 목록을 다시 읽은 뒤에 초점을 옮기므로, 닫힌 직후의 방문과 작성 의도(`COMPOSE.intent`, `focusClosed`)가 그대로이고 열린 작성 패널도, 입력기 조합도 없을 때만 옮긴다. 조합은 그 조합이 열린 칸(`imeOpen`)이 끝내거나, 초점을 잃거나, 문서에서 빠지거나, 다른 칸에서 새 조합이 시작되면 끝난 것으로 본다. 전에는 판정 이유 칸에서 조합하던 중에 문서를 바꿔 칸이 `compositionend` 없이 사라지면 조합이 열린 채로 남아, 그 뒤의 Esc·저장·덧붙이기가 초점을 `<body>`에 두었다. 그사이 새로 고른 선택의 메모를 치고 있었으면 초점이 그 칸에 남는다. 전에는 새 메모 칸도 닫힌 패널의 칸으로 보아 초점을 앞 핀의 배지로 가져갔다.

**다시 그려도 남는 초점.** 다른 사람의 핀이 오거나 원고가 고쳐지면 마크와 배지는 새 요소로 다시 그려진다. 번호 배지에 있던 초점은 같은 핀의 새 배지로(`badgeFocus`·`badgeRefocus`), 저장 칩의 [되돌리기]에 있던 초점은 새 칩으로(`noticeFocus`) 간다. PDF의 마크와 Markdown의 배지가 같고, 쪽 수가 달라진 빌드가 쪽을 새로 깔 때(`buildDoc`)도 같다. 그 빌드에서 핀이 다른 쪽으로 옮겨 갔으면 핀을 다시 읽은 뒤에 간다(`refreshDoc`). 스크롤은 하지 않고, 그 핀이 없어졌으면 초점을 돌려주지 않는다. 확인은 [`test_viewer_redraw_keeps.py`](../../src/limn/viewer/tests/test_viewer_redraw_keeps.py)다.

**칸의 첫 키와 캐럿.** 글 칸에서 누른 키는 처리되기 전에 그 칸의 캐럿을 지금 자리에 다시 놓는다(`holdCaret`, [`js/layout/flow.ts`](../../src/limn/viewer/js/layout/flow.ts). 칸마다 초점이 들어온 뒤 한 번. 사람이 고르고 있는 선택과 캐럿이 없는 종류의 칸은 건드리지 않는다). 그래야 문서의 선택이 초점과 함께 칸으로 들어온다. 칸에서 캐럿을 빼는 것은 칸 밖 정적인 글(범위 설명 줄)을 누르는 것이라 문서의 선택이 그 글에 남고, 그 뒤 칸을 탭하면 초점만 옮겨지며 그 선택은 따라오지 않는다. 그러면 브라우저가 어떤 키도 편집으로 바꾸지 않아, 키는 칸에 닿지만 `beforeinput`이 없고 아무것도 들어가지 않는다. 태블릿 시트에서는 350ms 뒤 `keepFieldInView`의 스크롤이 그 선택을 옮겨 주었으므로, 탭하고 바로 쓴 메모가 그때까지 친 글자를 모두 잃었다(macOS Chromium, #431). 마우스 누름은 선택을 초점과 함께 칸에 넣어 이 일이 없다. 확인은 메모를 쓰고 떠난 뒤 다시 탭해 쓰는 테스트다(`AssigneeRowGeometry`).

**상자 밖 누름.** 선택이 열려 있을 때 점선 상자 밖의 PDF 영역(쪽 사이 여백도 PDF 영역이다)을 짧게 누르면 [취소]와 같은 길(`discardSelection`)로 선택이 취소된다. 메모가 있으면 위 되돌리기가 그대로 붙는다. 짧다는 것은 마우스는 상자가 되지 못할 만큼 움직이고(쪽 폭·높이의 0.4% 미만, `finishRect`의 드래그 기준) 손가락은 `TAP_SLOP`(8px) 안에서 떼며 길게 누르기가 아닌 것이다. 취소가 아닌 것은 다음이다. 상자·그 배지·핀 마크 위의 누름, 번호 배지나 버튼 같은 컨트롤 위의 누름, 끌기로 이어진 누름(새 선택이 된다), 두 손가락(핀치), 두 번 탭(앱 확대), 길게 누르기(그 자리 문단 선택), [선택] 모드의 탭(빠른 선택)과 선택 모드 막대를 누르는 것이다. 위치 다시 잡기·답글·편집이 열려 있으면 Esc처럼 그것이 먼저라 상자 밖 누름은 선택을 건드리지 않는다. 손가락의 취소는 두 번 탭 창(300ms)이 지난 뒤(350ms, `CLICKOFF_WAIT_MS`) 일어난다. 두 번 탭의 첫 탭이 작성 패널을 닫아 확대 밑의 화면을 흔들지 않게 하려는 것이다. 마우스는 곧바로 취소한다. 확인은 `ClickOffCancelsSelection`이다.

핀을 저장한 직후의 [되돌리기]도 같다. 새 핀의 마크 옆 칩 `저장됨 [되돌리기]`에 있고, 누르면 핀을 지우면서 같은 선택과 메모로 작성 패널을 다시 연다. 저장 뒤에 고칠 곳이 보였을 때 처음부터 다시 고르지 않게 하려는 것이다. 작성 패널이 다시 열리는 것이 결과이므로 따로 알리지 않는다(화면 낭독기에는 읽어 준다). 칩이 있는 동안 번호 배지의 설명 상자는 배지 아래에 뜬다. 키보드로 저장하면 초점이 배지로 가서 설명 상자가 저절로 뜨는데, 위에 뜨면 칩을 덮기 때문이다. 칩은 누를 수 있는 자리에 남는다: 제 쪽 안(쪽 판정 줄의 칩은 그 줄 안), PDF 영역이 보이는 폭 안, 그리고 PDF 영역 위에 겹친 패널(펼친 폴더블에서 작성 중에 여는 패널) 밖이다. 패널 손잡이(`#grip`)의 터치 영역이 패널 가운데에서 PDF 영역으로 36px 들어오므로 그 밖이기도 하다. 자리가 좁으면 글이 줄임표로 줄고 [되돌리기]는 그대로이며, 그다음 칩이 왼쪽으로 옮긴다(`chipInRoom`). 그 자리는 px로 정하므로, 확대(`setW`) 뒤와 PDF 영역을 가로·세로로 스크롤하는 동안(한 프레임에 한 번) 같은 규칙으로 다시 놓는다(`placeChips`). 칩은 한 번에 하나다. 새 저장 칩이 뜨면 앞선 칩은 [되돌리기]를 지닌 채 상태 줄로 옮긴다. 맞춤 폭에서 정한 자리에 남으면 확대하고 옆으로 스크롤한 뒤 [되돌리기]가 PDF 영역 밖이나 패널 밑으로 갔다. 판정 저장의 칩은 낱말까지(`#12 저장됨 · 채택`) 길어서, 841×673에서 [되돌리기]가 패널 밑으로 들어갔었다.

**쓰던 초안은 탭에 남는다.** 작성 중인 초안(선택·점선 상자·메모·@태그 힌트·종류·담당·제안 수정, 또는 다음 선택을 기다리는 메모)은 고칠 때마다 `sessionStorage`에 적는다(300ms 모아서, 페이지가 숨겨지면 바로). 열쇠는 인스턴스 이름표와 문서마다 하나다(`draftKey`). 문서를 바꿀 때는 떠나는 문서의 초안을 먼저 확정하고, 도착한 문서의 초안만 화면에 되살린다. 도착할 문서의 답이 늦는 동안에는 떠나는 문서를 계속 쓸 수 있고, 그사이 새로 골라 쓴 메모도 떠나는 문서의 초안으로 남는다. 새로고침하거나, 뒤로 가기로 시트를 닫은 뒤 한 번 더 눌러 Limn을 떠났다가 돌아오면, 이 탭의 다음 부팅이 그 문서의 초안을 되살리고 상태 줄에 `작성 중이던 메모를 되살렸습니다 · [버리기]`를 다음에 다른 곳을 누를 때까지 보인다. 그 메모를 저장하거나 버리면, 그리고 문서를 바꾸면 함께 사라진다. 확인 대화상자 없이 되살리고 되돌리기로 받친다. 부팅이 핀 목록을 기다리는 사이에 사람이 그 문서에서 이미 골랐으면(Markdown 문서는 핀보다 먼저 그려진다) 그 선택이 더 새것이라 남는다. 남긴 선택과 제안 수정은 버리고, 메모 칸이 아직 비었을 때만 남긴 메모를 그 선택에 넣는다.

- 같은 빌드에서 그린 상자면 선택·상자·메모를 모두 되살리고, 목록이 접혀 있으면 작성 칸만 편다(기억하지 않는다). 빌드가 바뀌었으면 상자의 좌표가 틀리므로 메모만 메모 칸에 되살려 다음 선택에 쓰게 하고, 상태 줄이 그렇게 말한다(`draftRestore`).
- [버리기]는 보통의 버리기와 같다. 선택이 있던 초안이면 `선택 취소됨 · [되돌리기]`가 남는다.
- 새 핀으로 저장하거나 기존 핀에 메모를 덧붙이면, 제출한 선택의 초안만 지운다. 같은 문서·같은 선택에서도 응답을 기다리는 동안 고친 메모·@태그 힌트·범위·종류·담당은 남긴다. 다른 문서에서 응답이 오거나 원래 문서로 돌아온 뒤 응답이 와도, 새 선택과 고친 메모는 남기고 손대지 않은 원래 초안만 지운다. 버린 초안은 되돌리기가 남아 있는 동안 남아 있다가(그사이 페이지를 떠나도 돌아오면 되살아난다) 되돌리기가 사라질 때 지운다.
- 이 탭에서만 보인다. 다른 탭·기기와 나누지 않고, 탭을 닫으면 사라진다.
- 브라우저가 저장을 거절하면(저장소가 가득 찼거나 막혔다) 그 초안은 페이지가 들고 있는다(`UNSTORED`). 다른 문서에 다녀와도 남고, 페이지를 떠나면 저장소가 받아 둔 데까지만 돌아온다. 그래서 이런 초안이 있는 동안 페이지를 떠나면(새로 고침, 언어 바꾸기, 탭 닫기) 저장소에 한 번 더 넣어 보고, 그래도 받지 않으면 판정 이유 칸처럼 브라우저가 먼저 묻는다(`beforeunload`). 버리고 되돌리기를 기다리는 초안은 묻지 않는다.

새 핀 저장과 덧붙이기는 전송 잠금을 함께 쓴다. 응답을 기다리는 동안 저장 버튼은 비활성화하고 입력 칸은 계속 고칠 수 있다. 연속 누름이 같은 메모를 두 번 저장하지 않게 하려는 것이다. 덧붙이기는 화면에 표시한 핀의 `rev`를 `base_rev`로 보낸다. 충돌하면 초안을 유지하고 최신 핀 목록을 불러와, 최신 메모를 확인한 뒤 다시 덧붙이게 한다. 덧붙임의 되돌리기는 검증한 기존 메모와 성공한 응답의 버전에 묶여 다른 작성자의 변경을 덮어쓰지 않는다.

핀 편집도 제출 뒤 고친 입력은 편집창에 남긴다. 성공한 저장을 다음 저장의 기준으로 삼고 응답의 `rev`를 써, 남겨 둔 입력을 다시 저장할 수 있게 한다. 편집 카드를 연 채 자기 답글이 전해져 `rev`만 하나 오르면 카드의 기준도 함께 올린다. 그사이 다른 쪽의 변경이 끼었으면 올리지 않아, 저장이 전처럼 거절된다. 글자가 같은 표시 이름이라도 태그가 가리키는 사람이 바뀌면 저장할 변경이다. 다른 쪽에서 핀을 닫아 위치 수정이 거절돼도 쓰던 메모는 독립 편집 카드에 유지한다. 이때 위치는 서버의 최신 값으로 맞추고 위치 조작을 숨긴다. 다시 [저장]을 눌러 메모를 고칠 수 있으며, 핀을 자동으로 다시 열지 않는다. 닫힌 핀은 제안 수정을 받지 않으므로, 메모처럼 다른 고친 것이 있으면 제안을 빼고 그것만 저장한다. 저장하지 못한 제안은 버리지 않는다. 카드가 제안을 든 채 열려 있고, 목록의 배너가 `핀 #N 은 이미 닫혀 제안 수정을 저장하지 않았습니다`와 핀을 다시 연 뒤 저장하라는 말을 보인다. 핀이 다시 열린 뒤에는 [저장]으로 제안을 저장한다. 제안만 고쳤으면 첫 [저장]은 그사이의 변경 때문에 한 번 거절되고 다음 [저장]이 저장한다. 실제로 삭제되어 목록에서 사라진 핀은 이 유지 대상이 아니다.

다른 쪽이 먼저 바꿔 저장이 `409`로 거절되면, 카드에서 사람이 손대지 않은 메모·종류·담당은 서버의 최신 값으로 바꾼다. 다시 [저장]하면 사람이 고친 것만 쓰므로, 그사이 덧붙은 메모나 바뀐 담당이 옛 값으로 돌아가지 않는다. 답을 받지 못한 저장을 다시 눌렀을 때 핀에 이미 그 내용이 있으면 충돌로 알리지 않고 카드를 닫는다.

**드래그 직후 저장.** 드래그 → SyncTeX `/api/pick` 역변환은 약 1.1초 걸린다(`#c-spin`). 그 사이에도 [핀 저장]과 ⌘/Ctrl+Enter는 눌린다. 아직 `COMPOSE.current`가 없는 저장이 메모를 잃지 않게 이렇게 한다.

- pick이 끝나기 전에 저장을 누르면 요청을 큐에 담고(`COMPOSE.pendingSave`), 버튼이 "위치 찾는 중… 저장 대기"(스피너)로 바뀐다. 메모 팝오버의 [핀 저장]은 머리가 이미 `찾는 중`을 보이므로 "저장 대기"(스피너)로 바뀐다.
- 메모 글은 스냅샷하지 않는다. pick이 풀려 실제로 저장하는 그 순간 `#note`를 다시 읽는다. 대기하는 동안 고친 글자까지 반영하려는 선택이다.
- pick이 성공하면 저장을 자동으로 이어 실행한다. 실패하면 저장 대기를 취소한다. 서버가 원문 위치를 찾지 못하면 작성 패널에 오류를 표시한다(§원문 위치를 찾지 못한 선택). 서버에 닿지 못한 PDF 선택은 §끊긴 채의 선택을 따른다.
- 버튼을 다시 누르거나 [취소]를 누르면 대기를 취소한다(토글). Ctrl+Enter도 버튼과 같은 경로라 동작이 같다. 누르고 있는 키가 되풀이하는 입력은 한 번 누른 것으로 친다. 되풀이마다 대기를 켰다 껐다 하면, 저장될지가 누르고 있던 시간에 달린다.

**고르는 중.** 고르는 중에는 첫 화면 안내 문단(`#empty`)을 숨긴다.

**선택 상자 곁 메모.** 마우스로 드래그를 마치면 선택 바로 아래에 메모 팝오버(`#sel-pop`, `composer/view-selection-popover.ts`, #192)가 뜬다. 메모를 쓰려고 오른쪽 패널까지 시선과 포인터를 옮기지 않게 하려는 것이다. 한 선택의 메모 칸은 화면에 하나다([ADR-0078](../adr/0078-one-note-field-per-selection.md) D1). 팝오버가 메모를 쥔 동안 패널은 작성 칸 대신 핀 목록을 그대로 보인다(`body.noting`, `holdNote`). 두 곳에 같은 칸과 저장 버튼을 두면 어느 쪽에 써야 하는지 고르게 하고, 읽던 목록을 밀어냈다. 데스크톱(`wide`)과 펼친 화면(`mid`)에서는 PDF 마우스 드래그에, 하단 시트(`narrow`)가 접혀 있으면 터치와 마우스 선택에 쓴다. 터치에서는 직접 입력 칸을 눌러야 키보드가 열린다. 화면을 돌려도 쓰던 메모와 접어 둔 시트를 유지한다. 위치 다시 잡기에도 뜨지 않는다.

- 기본 내용은 세 줄이다. 위치(`2쪽 · 문단 main.tex L103-L104`, pick이 끝나기 전에는 `찾는 중`)와 [×], 메모 칸(두 줄), `[자세히] [질문] ··· [핀 저장]`이다. 위치는 읽는 사람의 말이 먼저다(`selectedPlace`). 쪽, 그다음 무엇을 골랐는지(`문단`·`그림`·`표`·`식`·`줄`), 끝에 에이전트가 여는 파일과 줄을 흐린 글자로 둔다. 자리가 모자라면 파일과 줄만 말줄임되고 서너 글자도 못 들어가면 빠지며, 전체는 설명 상자에 있다. 원문 줄이 없는 영역은 `1쪽 · 영역 · 글자 포함`이나 `글자 없음`으로, 고른 상자의 글자가 핀에 담기는지 말한다. 선택 방식 도구(`#pick-tools`)는 팝오버가 열려 있는 동안 위치 앞, 머리 안에 들어가(`.docked`) 원고의 글을 덮지 않는다. [질문]은 누름 표시 버튼이고 켜면 이 핀의 종류가 질문이 된다. 작성 패널의 종류와 한 값이다. 버튼의 설명 상자는 메모 칸을 덮지 않게 버튼 아래에 뜬다(`data-tip-at="below"`). PDF의 글자 번역을 쓸 수 있으면 [질문] 뒤에 [한국어로 번역]이 나타난다. 결과는 메모 칸 위에서 스크롤해 읽는다. 번역을 펼치면 팝오버 높이를 화면에서 쓸 수 있는 공간에 맞춘다. 번역 칸을 한 줄까지 줄여도 자리가 모자라면 메모 칸도 한 줄로 줄인다. 위치와 [×]는 팝오버 안에서 위로 스크롤해 볼 수 있다. 드래그한 글자의 인용문은 작성 패널에 둔다(§패널 정리 '드래그한 글자'). 위치 글자·메모 칸·[자세히]의 글자는 왼쪽 안쪽 여백 선 하나에, [×]·메모 칸·[핀 저장]은 오른쪽 선 하나에 서고, 줄마다 글자의 세로 가운데가 0.5px 안에서 맞는다. [×]를 누르면 Esc 키와 같은 경로로 선택을 취소한다. 폭은 최대 320px이고 좁은 화면에서는 양옆에 8px씩 남긴다. 바탕(`--note-paper`)과 그림자(`--shadow-note`)로 원고와 구분한다. 일반 화면에서는 외곽선을 두지 않고 강제 색상 모드에서만 윤곽을 그린다. 버튼은 마우스 24px, 터치 44px다.
- 메모 칸은 작성 패널의 메모와 한 값이다. 어느 쪽에 쓰거나 사람 목록에서 골라도 다른 쪽에 그대로 보이고, @태그 미리보기·담당 줄·질문 제안·초안 저장도 패널 메모 칸에 쓴 것처럼 따른다. `@`를 치면 패널 메모 칸과 같은 사람 목록이 이 칸 곁에 뜬다. 고른 사람의 힌트는 패널 메모 칸이 가지므로, 어느 칸에서 고쳐도 태그가 따라가고 저장이 그 힌트를 싣는다(§@태그). 마우스 드래그를 마치면 초점이 이 칸으로 온다(pick이 끝나도 옮기지 않는다).
- [핀 저장]과 이 칸의 ⌘↵ / Ctrl+Enter는 작성 패널의 [핀 저장]과 같은 `savePin()`이다. 그래서 pick 중 저장 대기, 저장 칩 `저장됨 [되돌리기]`의 6초, 실패 알림 등 §알림 자리의 규칙이 그대로다. 저장하면 선택과 함께 팝오버도 닫힌다.
- [자세히]는 팝오버를 닫고 작성 패널을 열어 쓰던 메모를 이어 간다. 마우스라면 메모 칸에 초점을 준다. 담당, 범위 사다리·범위 발췌, 제안 수정, 겹침 안내는 패널에만 있다. 그 선택에서는 팝오버가 다시 뜨지 않는다. 데스크톱에서 작성 패널이 열려 있으면 선택 방식 도구는 패널의 것을 쓰고 원고 위에는 두지 않는다.
- Esc는 지금처럼 선택을 취소한다(메모가 있으면 `선택 취소됨 · [되돌리기]`). 팝오버 위를 누르는 것은 상자 안을 누르는 것으로 쳐서, 짧은 클릭이 선택을 취소하는 규칙(#191)에 걸리지 않는다(`pressOutsideSelection`).
- 팝오버가 따르는 것은 선택의 조각 가운데 영역에 보이는 것 전부를 둘러싼 사각형이다(`shownSpan`). 범위가 조각 하나면 상자 그 자체다. 범위가 여러 조각으로 찍히면(§'새 핀' 상자가 범위를 그린다) 첫 조각, 곧 상자는 가장 앞 쪽의 맨 위 조각이다. 앞 쪽 끝에서 시작해 쪽을 넘는 문단이나 앞쪽에 놓인 표 float를 고르면, 사람이 드래그한 자리는 화면에 있어도 첫 조각은 화면 위 밖에 있다. 첫 조각만 따르면 그때 팝오버가 숨는다(#541). 보이는 조각 전부를 따르면, 그 아래나 위에 자리가 있는 한 팝오버가 고른 글을 덮지 않는다. 위에서 아래로 끌면 마우스를 뗀 자리 곁이기도 하다. 결정은 [ADR-0054](../adr/0054-selection-popover-follows-pieces-in-view.md)에 있다.
- 자리는 `popPlace`가 정한다. 그 사각형 아래 8px에 왼쪽 끝을 맞추고, 아래에 자리가 없으면 위로 뒤집고, 둘 다 없으면 영역 안 아래쪽에 선다. 보이는 선택의 위아래 어디에도 팝오버 높이만큼의 자리가 없으면 이렇게 선택에 겹쳐 선다. 오른쪽 끝에서는 영역 안 8px까지 왼쪽으로 민다. 높이는 영역을 넘지 않는다. 모자라면 번역 칸부터 줄이고, 긴 번역문은 그 안에서 스크롤해 읽는다. 영역은 PDF 칸 가운데 아무것도 덮지 않은 부분(`#sel-mode`의 틀: 절 표시줄 아래, 겹친 패널과 손잡이 왼쪽)에서 스크롤바와 선택 모드 막대(`#sel-bar`)를 뺀 곳이다. 그래서 막대와 패널의 저장 줄을 덮지 않는다. PDF를 스크롤하거나 확대하면 보이는 조각을 다시 모아 따라간다. 조각이 모두 영역 밖으로 나가면 나간 쪽 가장자리에 남는다([ADR-0078](../adr/0078-one-note-field-per-selection.md) D2). 하나뿐인 메모 칸이라, 숨기면 다른 쪽을 보며 이어 쓸 수 없고 쓰던 글이 어디에 있는지도 보이지 않기 때문이다. 무엇에 대한 메모인지는 머리의 위치가 말한다. 위아래로 나간 것과, 확대해 옆으로 스크롤해 나간 것이 같고, 키보드가 선택을 밀어낸 휴대폰도 같다. 그 자리의 글을 덮는 것은 감수하고, 넓게 보려면 [자세히]로 패널에 옮긴다. 변경사항 화면은 원고를 가리므로 그동안 팝오버를 그리지 않는다. 원고로 돌아오면 쓰던 메모와 함께 선택 곁에 다시 선다. Markdown 원고가 고쳐져 문서를 다시 그리면 고른 줄의 요소가 새것으로 바뀌므로, 팝오버는 새로 그린 고른 줄 곁에 선다(`moveSelectionPopover`). 고른 글이 원고에서 사라졌으면 열린 채 있던 자리에 남는다(`SELECTION_POPOVER_SPOT`). 문서에서 빠진 요소는 0,0으로 재어지므로 그것을 따르면 화면 왼쪽 위로 간다. 그동안의 Esc는 보이지 않는 선택과 선택 모드를 그대로 두고, 화면에 보이는 것부터 닫아 원고로 돌아온다. 검색을 닫으며 팝오버로 초점을 되돌릴 때는 카드 [보기]처럼 첫 조각을 영역 위에서 30% 지점에 맞춘다(`searchBringBack`).

**핀 카드.** 카드와 보관함의 번호는 `No. 3`처럼 같은 글꼴과 기준선으로 쓴다. 글 속 핀 참조는 `#3`을 쓴다. 펼치거나 선택한 카드의 짧은 주홍색 표식은 머리 왼쪽에만 보인다. 상태는 점과 배지로 구분한다. 머리 왼쪽에 번호·줄 범위·쪽, 오른쪽에 묶음 `.h-meta`(답글 수)와 접기가 있고, 배지는 그 아래 한 줄이다. 자리가 모자라면 `.h-meta`가 묶음째 다음 줄 오른쪽으로 내려간다. 담당은 메모 아래의 사실 줄에 한 번만 적는다. 사실 줄은 12px 보통 굵기 글자 한 줄이고 기본값과 다른 것만 그린다(§모바일 레이아웃 **사실 줄은 기본값과 다른 것만 그린다**). 펼친 카드에서는 질문·검토·처리 중·다시 열림·위치 경고 배지가 종류와 상태를 말하므로 사실 줄은 담당만 쓰고, 담당이 에이전트면 줄이 없다. 접지 않는 `wide`의 카드도 같다. 그래서 에이전트가 맡은 핀의 카드는 사실 줄이 생기기 전과 같은 높이다. 배지의 세부 정보와 동작은 그대로 둔다. `wide`의 동작은 같은 폭 격자 `[보기] [수정] [답글] [삭제] [완료]`이고, 처리 중이면 [풀기]가 붙는다. 저장한 `quote`가 있는 LaTeX 줄 핀은 메모 바로 위에 작성 패널과 같은 드래그한 글자 줄을 둔다(`.quote`, 연 상태는 핀마다 다시 그려도 남는다). 터치에서 이 줄은 28px로 그리고 위아래 8px로 44px 히트를 받는다. 배지 없이 머리 바로 아래에 올 때는 16px 내려 선다. 머리의 44px 컨트롤이 줄 아래로 6px 나오므로, 8px면 이 줄의 히트가 그 띠를 가져가 링크와 접기가 38px만 눌린다. 제안 수정이 있는 핀은 메모 바로 아래에 그 줄 diff를 둔다(§제안 수정). 마우스에서 머리의 `#N`·줄 범위·`N쪽`과 답글 수는 대문자 높이로 다듬어(`text-box`) 상태 점과 한 가운데 선에 선다. 줄 상자 그대로면 고정폭 줄 범위가 1.9px, `#N`이 0.8px 높다.

**첫 댓글.** 메모는 카드의 첫 댓글이고 답글과 같은 모양이다(`.cmt`). 왼쪽에 20px 아바타 칸이 있고, 그 옆에 머리 한 줄(`.note-h`: 이름, 쓴 시각, 고쳤으면 `수정 <시각>`)을 두고 그 아래에 메모가 답글 글과 같은 왼쪽 선에서 시작한다. 드래그한 글자 줄은 첫 댓글 위, 제안 수정과 사실 줄은 메모 곁의 같은 왼쪽 선이다. 작성자는 카드 머리(`.h-meta`)에 없다. 언제 썼는지를 작성자 곁에 함께 두려는 것이고, 머리에 두면 시각이 설명(툴팁)에만 남아 터치에서는 볼 길이 없다. 이름의 설명은 작성자·수정한 사람과 시각을 말한다(`authorTip`). 시각의 꼴은 §뜻과 모양을 따른다. 열린 카드와 검토 대기 카드가 같고, 스레드가 없어도 같다. 편집 카드에도 머리 한 줄이 메모 자리 위에 남는다. 빠지면 고치는 동안 누가 언제 쓴 메모인지 카드에 없다. 메모 없는 판정 핀은 메모 줄 없이 머리만 있다. 기록된 작성자가 없는 옛 핀(`기록 전`)은 아바타 자리에 빈 원(`.av.none`)을 두어 칸과 들여쓰기가 그대로다. 확인은 [`test_viewer_timeline.py`](../../src/limn/viewer/tests/test_viewer_timeline.py)의 `StampWords`(시각의 꼴, 7일과 해의 경계)와 `CommentCards`다.

compact(`narrow`·`mid`)는 한 번 더 줄인다. 279px 태블릿 패널에서 같은 폭 버튼 여섯이 40px 폭으로 눌렸기 때문이다.

- 머리의 `No. N`·`N쪽`·자리는 링크 하나다. 접힌 카드의 자리는 읽는 사람이 아는 말이다(`placeWords`): 그림·표·식이면 그 낱말(`objectWord`), 이어서 PDF에서 고른 글의 첫 40자(`No. 7 · 1쪽 · “How much heat”`). 줄 범위는 파일마다 겹쳐서 목록에 `L2-L4`가 여럿 서면 서로 가려 볼 수 없기 때문이다. 고른 글도 그 낱말도 없는 핀과 그림 문서의 핀은 줄 범위를 쓴다. 긴 글은 링크 안에서 말줄임한다. 펼친 카드는 고른 글을 바로 아래에 다 보이므로 자리를 줄 범위로 말한다(`No. 7 · 1쪽 · L2-L4`). [보기]와 같은 `data-act="view"`라 한 번 눌러 같은 자리로 가고, 동작 줄의 [보기]는 빠진다. 높이 44px의 한 표적이다. 줄 범위 복사는 [수정] 카드의 줄 범위와 작성 패널의 [복사]에 있다.
- 동작 줄은 `[삭제] [수정] [풀기] ······ [답글] [완료]`다. 위험한 [삭제]는 왼쪽 끝, 주요 동작 [완료]는 오른쪽 엄지 끝이다. 마크업이 이 순서로 그려지므로(`cardActs`, 레이아웃이 바뀌면 카드를 다시 그린다) Tab도 왼쪽에서 오른쪽으로 간다. [삭제]·[수정]·[풀기]는 아이콘(`trash-2`·`pencil`·`lock-open`)만 보이고, 이름은 `aria-label`과 설명(길게 누르기)에 있다. 세 아이콘 버튼은 같은 중립 채움(`--secondary`)과 같은 크기이고, [삭제]의 그림만 위험 색이다. [답글]·[완료]는 이름을 쓴다. 검토 대기 카드는 `[변경 보기] ··· [답글] [확인]`이다.
- 터치에서 동작 버튼은 폰 시트 32px·태블릿 패널 36px로 그리고, 아이콘 버튼은 그 크기의 정사각형이다. 사이 틈은 12px이다. 32px 아이콘 버튼끼리도 12px이면 44px 히트가 맞닿을 뿐 겹치지 않는다. [삭제]와 [수정] 사이도 같은 12px로 둔다. 동작 줄은 정보 줄이나 스레드 아래 한 간격 단계(8px)에 온다. 메모를 눌러 고치는 것은 [수정]과 같은 지름길이라 메모 칸에 최소 높이를 주지 않는다. 한 줄 메모에 44px를 주면 메모와 동작 줄 사이에 22–60px의 빈 띠가 생겼다.
- 버튼마다 `data-act`는 그대로다. 역할에 따라 숨기는 규칙과 에이전트·테스트가 그 값을 본다.
- 오버플로 메뉴나 확인 단계는 없다.

### 위치 다시 잡기의 지름길

저장된 핀의 위치를 고치는 길은 둘이다. 카드의 [수정] → [위치 다시 잡기]로 들어가 PDF에 새 사각형을 그리는 길과, 쪽 위의 **번호 배지를 끄는** 길이다. 둘은 같은 모드·같은 배너·같은 저장 경로를 쓰고, 다른 것은 들어가는 입구뿐이다. 배지에서 끄는 길이 짧은 길을 더할 뿐이고 쪽을 넘기는 이동은 계속 새 상자를 그린다([ADR-0051](../adr/0051-pin-badge-drag-reposition.md) D1).

- **손잡이는 번호 배지 하나다.** 마크 상자는 포인터를 받지 않으므로 그 위를 끄는 것은 전처럼 새 선택이다(§조작 한눈에의 마크 배지). 누름이 `TAP_SLOP`(8px)을 넘지 않으면 배지의 클릭이고, 넘으면 드래그다. 넘은 뒤에는 그 누름의 클릭을 삼켜, 한 번의 손짓이 카드로 가면서 위치를 바꾸는 일이 없다.
- **마우스는 모드 없이, 터치는 모드 안에서만.** 마우스는 배지를 끄는 것으로 그 핀의 위치 다시 잡기를 시작한다. 손가락은 그 핀의 모드가 **이미 켜져 있을 때만** 배지를 끈다. 배지에는 손가락의 손짓이 이미 둘 걸려 있다 — 길게 누르기의 설명과, `[선택]` 모드에서 배지 위에서 시작하는 새 상자다. 작은 쪽에서는 배지의 44px 누름 영역이 왼쪽 가장자리를 많이 덮어 그 자리에서 상자를 시작할 다른 길이 없다. 그래서 둘 다 그대로 두고, 모드 안의 그 핀 배지에만 드래그를 얹는다. 모드 안의 **다른** 핀 배지는 전처럼 새 상자를 시작한다.
- **끌 수 있는 핀은 판정 없는 열린 핀이다.** 편집 카드가 [위치 다시 잡기] 버튼을 숨기는 판정과 같다(`markMovable`). 판정 핀은 `400 verdict_fixed`, 닫힌·검토 대기 핀은 `409`로 거절되므로 끌리기 전에 막는다. 끌 수 없는 배지의 누름은 전과 같이 클릭이다. 그림 문서의 핀도 끌지 않는다 — 그 자리는 요소 지도가 정한다. 쪽 위에 그리지 않는 핀(상자 없이 위치가 추정인 줄 핀, §핀 마크의 조각)에는 끌 배지가 없어 [수정] → [위치 다시 잡기]로만 다시 잡는다.
- **손에 붙는 것은 한 글줄 짚개다.** 끌리는 사각형과 서버에 보내는 사각형은 쪽 폭 ±7%·쪽 높이 ±0.6%의 한 글줄 띠이고, 탭과 길게 누르기가 인쇄된 문단이 아닌 자리를 짚을 때 보내는 그 사각형이다(`quickBox`). 핀의 첫 조각 상자를 그대로 옮기지 않는다 — 그 상자는 문단 전체 높이라, 자기 높이보다 적게 옮기면 옛 문단과 새 문단에 반씩 걸리고 어느 쪽이 집히는지는 서버의 격자 표본 밀도가 정해 사람이 겨냥할 수 없다. 짚개의 중심은 배지를 누른 쪽 안으로 자르므로 드래그는 쪽을 넘지 않는다. **줄 핀은 제 상자가 없어도 끌린다** — 보낼 사각형이 짚개이고 떠나는 상자는 그 범위의 것이라, 에이전트가 `frac` 없이 저장한 핀도 다른 핀과 같다.
- **끄는 동안 그 핀은 물러선다.** 손이 배지를 쥐고 있는 사이 그 핀의 마크가 불투명도 40%로 흐려진다(`.mark.moving`). 끄는 동안 쪽 위에는 상자가 둘 — 떠나는 자리의 마크와 손에 붙은 짚개 — 인데, 마크는 문단 전체 높이고 짚개는 한 글줄이라 그냥 두면 떠나는 자리가 더 크게 읽힌다. 흐려지는 것은 **그 핀의 마크뿐이고 손이 내려올 때까지**다. 떼면 옮겼든 아니든 제 색으로 돌아온다. 핀 목록을 다시 읽어 마크를 다시 그려도 끄는 중인 핀은 물러선 채다.
- **영역 핀만 상자를 그대로 옮긴다.** 보기 전용 PDF의 영역 핀에는 줄 범위가 없고, 사람이 고른 넓이 자체가 핀의 대상이다. 그래서 그 상자는 크기를 지킨 채 포인터가 온 만큼 움직이고, 쪽 밖으로 밀리면 쪽 안으로 되밀린다.
- **확정은 기존 배너가 받는다.** `지금 L5-L6 · 새 L20-L24`와 `[이 위치로 바꾸기] [취소]` 그대로다. 놓는 즉시 저장하지 않는다 — 저장될 마크는 짚은 띠와 크기·자리·쪽까지 다르므로, 즉시 저장은 사람이 비교를 보기 전에 커밋하게 만든다.
- **배지에서 시작한 위치 다시 잡기는 핀 자신의 `rev`를 기준으로 저장한다.** 읽을 편집 카드가 없기 때문이다. 카드가 열려 있는 길에서는 전처럼 카드의 `base_rev`다. 그사이 다른 쪽이 그 핀을 바꿨으면 `409`로 거절되고 배너가 이유를 말하며 핀은 움직이지 않는다. 그 핀의 편집 카드가 열려 있으면 카드의 저장이 거절되었을 때와 같다. 손대지 않은 값은 최신 값으로 바뀌고, 양쪽이 메모를 바꿨으면 카드의 다음 [저장]은 그 메모를 배너로 보이고 [내 메모로 덮어쓰기]를 누를 때만 덮어쓴다.
- **새 자리의 글이 사라졌으면 다시 묻는다.** 후보는 고른 때의 판(`src_mtime`)을 함께 보내므로, 그사이 원고가 바뀌었으면 서버가 그 글이 옮겨 간 줄로 핀을 옮긴다. 그 글을 찾지 못하면(`409 source_changed`) 핀은 제자리에 있고 모드는 이어진다. 후보와 '새 위치' 상자를 거두고, 새 자리를 묻는 그 배너가 `원고가 바뀌어 고른 글을 찾지 못했습니다 — 자리를 다시 골라 주세요`를 말한다.
- **다시 끌면 앞의 자리는 간다.** 같은 배지를 또 끌면 그 드래그가 문턱을 넘는 순간 앞의 후보와 [이 위치로 바꾸기]와 **쪽 위의 '새 위치' 상자가 모두** 사라지고 배너는 다시 새 자리를 묻는다. 상자가 함께 가는 것은 취소된 드래그가 제 상자만 거두기 때문이다 — 남겨 두면 아무도 묻지 않는 자리가 쪽 위에 선 채로, 배너는 다른 자리를 묻는다. 끄는 내내 앞의 자리를 확정할 수 있으면 사람이 이미 떠난 자리를 저장하게 된다. **앞의 드롭이 아직 묻고 있을 때도 같다** — 보일 자리가 아직 없을 뿐이고, 그 답이 끄는 도중에 닿으면 바로 그 확정 버튼이 서기 때문이다. 그래서 물음의 번호를 올려(`PICKSEQ`) 그 답이 더는 기다리던 답이 아니게 만든다. 되짚는 요청이 나가 있는 동안(`되짚는 중…`)에는 확정할 것이 없고, 그사이 도착하는 옛 자리에 대한 답도 배너를 다시 그리지 못한다.
- **손 밑에서 모드가 끝나면 아무것도 하지 않는다.** Esc, 배너의 [취소], 선택 취소, 문서 전환이 버튼이나 손가락이 내려와 있는 동안 모드를 끝내면 그 드래그는 상자만 거둔다. 떨어뜨린 자리가 '새 핀' 작성 패널을 열지 않는다. 두 손가락(핀치)이나 취소된 포인터로 손짓이 끝나면 그 드래그가 켠 모드도 함께 끝낸다 — 사람이 [위치 다시 잡기]로 스스로 켠 모드는 그대로 둔다.
- **끄는 동안 그 핀이 목록에서 사라지면**(다른 쪽이 지웠고 폴링이 목록을 다시 읽었다) 켤 모드도 옮길 것도 없으므로, 그 드래그는 평범한 사각형으로 이어져 새 핀의 작성 패널을 연다.
- **자리를 묻거나 확정을 기다리는 사이 그 핀이 없어지면** 위치 다시 잡기도 끝난다(`endGoneRepick`). 다른 쪽이 지웠거나, 닫았는데 그 핀을 붙들고 있는 편집 카드가 없을 때다. 배너와 '새 위치' 상자를 거두고, 무슨 일이 있었는지는 목록의 메시지가 말한다. 고친 메모가 있어 편집 카드가 남은 닫힌 핀은 그대로 두고, [이 위치로 바꾸기]의 거절이 까닭을 말한다.

**'새 위치' 상자도 범위를 그린다.** 줄 핀의 위치 다시 잡기에서 후보가 서면 '새 위치' 상자는 끈 사각형이 아니라 그 후보 범위가 PDF에서 차지하는 영역에 선다. 작성 중인 '새 핀' 상자와 같은 기구이고(위 **'새 핀' 상자가 범위를 그린다**의 규칙이 그대로 걸린다) 조각이 여럿이면 상자 자신이 첫 조각에 서고 조각마다 상자 하나를 더 그린다. 사람이 확정하는 자리가 저장될 자리와 같아야 하기 때문이다 — 한 줄의 몇 낱말을 긁고 확정해도 저장되는 것은 그 범위의 조각이다. **배지에서 끌어 들어온 길만이 아니라 사각형을 그려 들어온 길에서도 그렇다.** 같은 상자·같은 배너가 시작 제스처에 따라 다른 것을 보이면 사람은 자기가 본 자리가 저장된다고 믿는다([ADR-0051](../adr/0051-pin-badge-drag-reposition.md) D5). 첫 조각이 PDF 영역 밖이면(쪽을 넘는 범위) 그 조각을 영역 안으로 데려온다. 아무도 볼 수 없는 자리는 확정할 자리가 아니다. 작성 중인 선택과 위치 다시 잡기는 함께 열려 있을 수 있으므로 조각 상자는 제 소유 상자의 이름을 달고, 거두는 것도 그 소유자뿐이다.

### 제안 수정

LaTeX·Typst·HWP·Word·Markdown·텍스트 문서의 줄 핀은 그 줄 범위를 바꿀 글을 담을 수 있다(`suggest`, [api.md](api.md) §제안 수정 (`suggest`)). 작성자가 고칠 방향을 메모로 설명하고 에이전트가 그것을 다시 문장으로 옮기면 문구가 달라지므로, 작성자가 바꿀 글을 직접 쓴다. 뷰어는 그 글을 작성자가 본 원문(`base`)과 함께 보내고, 원고는 쓰지 않는다. 넣는 일은 에이전트의 평소 편집·커밋·PR·닫기다. 코드는 [`js/composer/flow-suggest.ts`](../../src/limn/viewer/js/composer/flow-suggest.ts)와 [`css/suggest.css`](../../src/limn/viewer/css/suggest.css)에 있다. 출처: [ADR-0020](../adr/0020-suggested-edit-pins.md).

- **스위치.** 작성 패널의 종류 줄(`#c-kind-row`)은 `[수정 요청 | 질문]` 분절과 그 끝의 `[제안 수정]` 스위치(`#c-sg-tg`, `role="switch"`, `aria-checked`)다. 스위치는 테두리 없는 ghost 버튼이고, 답글 칸의 [상태 유지]처럼 작은 트랙과 손잡이가 이름 앞에 있으며 켜지면 트랙이 주 색이다. 분절의 칸과 같은 28px로 그리고 터치에서는 `.hit`로 44px를 받으므로, 종류 줄은 분절 트랙의 36px 그대로다. 줄 끝에 서므로 이름은 글자 선에서 끝난다(투명한 1px 테두리와 오른쪽 12px 안쪽 여백). 이름은 대문자 높이로 다듬어 트랙과 분절의 이름과 한 가운데 선에 선다(§글자 가운데). 한 줄에 둘이 들어가지 않으면(348px 데스크톱 패널과 320px 휴대폰의 영어) 스위치가 분절 아래 8px로 내려가고 줄 끝을 지킨다.
- **켤 수 없는 선택.** 보기 전용 PDF, 그림 문서, 영역 선택, 그리고 80줄(`SUGGEST_LINES`, 서버의 `SUGGEST_LINES_MAX`이자 스니펫 상한)이 넘는 범위에는 스위치 자리에 짧은 이유를 흐린 12px 글로 둔다. `보기 전용 PDF에는 제안 수정 없음`·`그림 문서에는 제안 수정 없음`·`영역에는 제안 수정 없음`·`제안 수정은 80줄까지`이고, 자세한 까닭은 설명에 있다(`suggestOff`). 서버가 어차피 거절할 선택(`suggest_unsupported`·`suggest_too_long`)에는 스위치를 내놓지 않는다. 이미 켠 채 범위를 80줄 넘게 넓히면 스위치가 남아 끌 수 있고, 칸 아래 줄이 이대로는 저장되지 않는다고 말한다. 그래도 저장하면 `400 suggest_too_long`이 저장 실패 배너로 오고 초안은 그대로다.
- **제안 문안 칸.** 켜면 종류 줄 바로 아래(겹침 안내 위)에 고정폭 글자 칸(`#c-sg-text`)이 열린다. 지금 범위의 원문 줄을 `GET /api/snippet?…&text=1`로 읽어 그대로 채우고(`suggestRead`), 채울 때까지는 읽기 전용이다. 원고처럼 늘 줄을 바꾸고, 글에 맞춰 두 줄에서 열두 줄까지 자란 뒤 칸 안에서 스크롤한다(`suggestGrow`). 글자는 마우스 12px, 터치 16px다(입력 칸이므로 iOS 확대 방지). 칸 하나만 켜도 블록 사이는 8px 한 간격이다. 터치 시트에서는 칸에 초점이 있는 동안 위치 줄이 도구 줄 아래에 붙어 키보드를 올려도 칸 위에 남고, 태블릿 시트는 칸이 열려 있는 동안 칸이 저장 줄 위에 들어갈 만큼 60%까지 올라온다(§패널 정리 **작성 패널의 순서**).
- **범위를 따라가기.** 칸의 글이 채운 원문 그대로인 동안에는 범위가 바뀌면(새 드래그, 범위 사다리, 범위 발췌의 `+`·`−`) 새 범위의 원문으로 다시 채운다(`suggestFollow`). 글을 고친 뒤에는 범위가 바뀌어도 글을 두고, 칸 아래 한 줄이 `범위가 바뀌었습니다 · [원문 다시 불러오기]`를 말한다. 누르면 새 범위의 원문으로 칸을 채우고, 쓰던 글은 그 원문으로 바뀐다. 고친 글을 조용히 덮지 않으려는 것이다. 원문을 읽는 사이에 글을 고치면 그 답은 버린다.
- **칸 아래 한 줄.** 칸 아래에는 많아야 한 줄(`#c-sg-note`, polite 라이브 영역)이 있고 동작은 많아야 하나다. 앞선 것이 이긴다: 80줄이 넘는 범위 → `원문 읽는 중…` → `원문을 읽지 못했습니다 — <이유> · [원문 다시 읽기]` → 409 뒤의 `그사이 원문이 바뀌었습니다 — … · [지금 원문으로 맞추기]` → `범위가 바뀌었습니다 · [원문 다시 불러오기]` → 채운 원문 그대로일 때의 `원문 그대로입니다 — 고친 글만 제안 수정으로 보냅니다`(`suggestLine`). 마지막 줄은 고치지 않은 칸을 저장해도 제안이 가지 않는다는 것을 저장 전에 알린다. 줄의 동작은 질문 제안 줄처럼 링크 모양이고, 터치에서 44px, 마우스에서 24px를 받는다(18px 줄 위아래로 넓힌다).
- **칸 아래의 숨은 문자 줄.** 편집 칸(`textarea`)은 보이지 않거나 글 순서를 바꾸는 문자(§숨은 문자)를 브라우저대로 보인다. 안 보이거나 줄 순서가 바뀌어 보인다. 그래서 칸 아래 한 줄(`#c-sg-cc`, 편집 카드는 `.sg-cc`, polite 라이브 영역)이 지금 초안을 살핀다(`suggestHidden`). 초안이 원문에 없는 그런 문자를 넣으면 경고색(`.sg-cc-warn`)으로 `제안 문안이 원문에 없는, 보이지 않거나 글 순서를 바꾸는 문자를 넣습니다: U+202E 1개. 이 칸에서는 보이지 않거나 글 순서가 바뀌어 보입니다` 라고 말하고, 그 문자가 든 초안의 더한 줄을 diff 모양으로 이름 상자와 함께 보인다. 원문에 있던 것만 남아 있으면 보통 색으로 그 개수를 알린다. 그런 문자가 없으면 줄이 없다. 저장은 막지 않는다. 아랍어 원고의 RLM처럼 필요한 문자가 있기 때문이다. 저장된 제안은 `pins.md` 가 에이전트에게도 따로 알린다([api.md](api.md) §제안 문안). 출처: [ADR-0029 D7](../adr/0029-text-documents.md#결정).
- **저장.** [핀 저장]은 스위치가 켜져 있고 글이 채운 원문과 다를 때만 `suggest: {base, text}`를 보낸다(`suggestForSave`). `base`는 칸을 채운 그 원문이다. 글이 원문과 같으면 `suggest`를 보내지 않는다(서버라면 `suggest_noop`으로 거절할 일이다). 제안을 보내면 메모가 비어도 저장된다. 메모에는 왜 바꾸는지를 쓴다. 꺼 둔 스위치의 글은 지워지지 않지만 보내지도 않는다.
- **원문이 바뀌었을 때(409).** 그사이 그 줄들이 바뀌어 서버가 `409 suggest_base_changed`로 답하면 아무것도 저장되지 않는다. 초안은 그대로이고, 저장 줄 바로 위 배너가 `핀 저장 실패 — 그사이 그 줄들의 원문이 바뀌었습니다`와 [지금 원문으로 맞추기]를 단다(§알림 자리의 저장 실패와 같아 [핀 저장]이 [다시 저장]으로 읽힌다). 칸 아래에는 응답의 `current`(지금 그 줄들의 글)에서 쓰던 글로의 차이를 소스 diff 모양으로 보인다. [지금 원문으로 맞추기]는 쓰던 글은 두고 `base`만 그 글로 바꾼다. 작성자가 본 적 없는 원문 위에 제안을 저장하지 않는 서버 규칙을, 지금 원문을 보고 다시 저장하는 한 단계로 잇는 것이다.
- **덧붙이기.** 겹침 안내의 [덧붙이기]는 메모만 다른 핀에 붙이므로, 고친 제안 문안이 켜져 있는 동안에는 눌리지 않는다(설명 `제안 수정은 새 핀으로만 저장합니다 — 덧붙이려면 제안 수정을 끄세요`). 제안은 이 선택의 줄 범위에 묶여 다른 핀에 옮길 수 없고, 덧붙이면 작성 패널이 닫히며 글이 사라지기 때문이다.
- **되돌리기와 초안.** 제안 문안은 메모처럼 선택의 일부다. 선택 버리기의 [되돌리기], 저장 직후의 [되돌리기], 탭에 남는 초안이 스위치·글·`base`를 함께 되살린다(§패널 정리 **선택 버리기와 되돌리기**). 메모가 비어도 켜 둔 고친 제안 문안이 있으면 되돌리기가 붙는다.
- **카드.** 제안이 있는 핀의 카드는 배지 줄에 `제안 수정`을 단다. `suggest_state`가 `changed`면 `제안 수정 · 원문 바뀜`, `unknown`이면 `제안 수정 · 확인 불가`이고 둘 다 경고 색 배지(`triangle-alert`)이며, 설명이 에이전트가 넣지 않고 답글로 알린다고 말한다(§상태 표현). 검토 대기 카드와 완료 행은 상태 없이 `제안 수정`만 쓴다. 닫힌 핀은 줄 맞춤을 하지 않고, 제안을 넣고 닫은 핀은 원문이 바뀐 것으로 읽히기 때문이다.
- **넣지 않는 제안의 경고 줄.** 경고 배지를 단 열린 카드는 diff 바로 위에 한 줄(`.sg-warn`)로 에이전트가 넣지 않는다는 것과, 그 까닭이나 할 일을 말한다(`suggestWarn`). `changed`는 `에이전트는 넣지 않음 · 수정해서 원문에 맞추기`이고 뒤의 말이 할 일이다. 편집 카드의 [지금 원문으로 맞추기]가 그 일을 한다. `unknown`은 `에이전트는 넣지 않음 · 원문과 대조 불가`이고 뒤의 말이 까닭이다. 수정할 수 없는 `viewer` 역할에게는 할 일만 빠진다. `changed`는 `에이전트는 넣지 않음`만, `unknown`은 까닭까지 그대로 보인다.
- **경고 줄의 동작.** `changed` 줄의 `수정해서 원문에 맞추기`는 그 카드의 편집 카드를 여는 버튼(`.sg-warn-go`, `data-act="edit"`)이다. 카드의 [수정]과 같은 일을 하는데, [수정]은 터치에서 연필 아이콘만 그려 줄이 가리키는 이름을 찾을 수 없었기 때문이다. 줄 안의 낱말로 서고 링크 한 벌(§뜻과 모양)을 따른다. 주 색 글자이고 쉴 때 밑줄이 없으며 hover·초점에 실선 밑줄이다. 자기 상자 없이 줄의 16px에 그리므로 어느 포인터에서나 줄 높이는 그대로다. 마우스에서는 가운데 둔 24px 상자로 눌린다. 그 상자는 줄 위아래로 4px씩 넘어 위 8px 틈과 diff 위끝까지만 닿는다. 터치에서는 `.hit`로 44px를 받되 가운데 두지 않는다. 가운데 둔 상자는 diff 안으로 10px 들어가 diff 첫 줄을 누른 손가락이 편집 칸을 열었다. 그래서 상자의 아래끝을 diff 위끝에 두고 거기서 위로 44px 올린다. 그만큼의 자리는 줄 위에 둔다. 터치에서 동작이 있는 줄의 제안은 메모 아래 24px(`--space-6`, 그 밖은 8px)에서 시작하므로, 상자는 그 틈과 줄과 줄 아래 4px를 덮고 메모(그 안의 `#N` 링크)도 diff도 덮지 않는다. 카드의 diff는 `:active` 스타일을 가져 누름을 받는 노드다. 브라우저는 누름을 받을 것이 없는 곳에 떨어진 누름을 가까운 컨트롤로 옮기는데(Chromium의 터치 보정은 diff 안 1–8px의 누름을 이 동작으로 옮겼다), 누름을 받는 노드 위의 누름은 옮기지 않는다. 이름은 버튼의 글자이고, 설명(`이 핀의 수정 칸을 엽니다 — 거기서 [지금 원문으로 맞추기]가…`)은 접근 가능한 설명이 된다(§설명과 접근성). 할 일을 누르는 자리라 Tab이 한 번 늘어난다. 배지의 설명을 화면에 늘 보이는 것은, 설명 상자가 마우스로 가리켜야 뜨는데 Limn은 대부분 터치로 쓰고, 그 설명이 작성자가 손을 써야 하는 일을 말하기 때문이다(§설명과 접근성). 글자는 카드의 작은 글(`--text-sm` 12px, 사실 줄과 같은 크기)을 라벨의 정수 줄(`--line-label` 16px)에 쓰고, 배지와 같은 경고 색(`--status-warning`)이다. 두 테마 모두 카드 위 4.5:1 이상이다. diff와는 4px(`--space-1`) 떨어진다. [제안 펼치기]가 diff 아래에 떨어진 간격과 같다. 문구는 두 언어 모두 348px 데스크톱 패널과 가장 좁은 터치 카드(320px 휴대폰의 시트, 1024×768 태블릿과 841×673 폴더블의 패널)에서 한 줄에 들어가도록 짧게 썼다. 더 좁으면 줄을 바꾸고 옆으로 넘치지 않는다. 검토 대기·완료 카드, `ready` 제안, 제안 없는 핀에는 없고, 접힌 compact 카드는 배지·diff와 함께 숨긴다. 편집 중인 카드는 diff 대신 편집 칸을 그리므로, 같은 경고를 편집 칸 아래 줄이 말한다(아래 **편집 카드**).
- **diff.** 메모 바로 아래에 `base` → `text`의 줄 diff(`.sg-diff`)를 변경 보기의 소스 diff 모양(`.rd-line`·`.rd-add`·`.rd-del`, 번호 열)으로 그린다. 줄마다 `+`·`-`·` ` 표시를 두어 색만으로 가르지 않고, 늘 줄을 바꾼다. 번호는 지운 줄과 남은 줄이 지금 파일의 번호, 더한 줄이 바꾼 뒤의 번호다. diff는 가장 긴 공통 줄 열로 계산하고, 바뀐 곳에서는 지운 줄이 먼저 온다(`suggestDiff`). 줄의 숨은 문자는 문서 종류와 상관없이 이름 상자다(§숨은 문자). 그래서 깨끗해 보이는 줄이 에이전트가 넣을 글과 다르게 읽히지 않는다. 409 뒤의 차이도 같다. 다섯 줄이 넘는 diff는 범위 발췌의 띠처럼 첫 두 줄과 끝 두 줄 사이를 `… N줄`로 접고, 그 아래 [제안 펼치기 · N줄]이 편다(연 상태는 핀마다 다시 그려도 남는다). 메모가 비었으면 메모 자리에 `(제안 문안만)`을 쓴다(`pins.md` 메모 칸과 같은 말). 접힌 compact 카드는 배지처럼 diff를 숨긴다. 완료 행은 [원래 요청]을 펴면 메모 아래에 같은 diff를 보인다.
- **편집 카드.** 편집 카드는 메모의 도움 줄 뒤에 `[제안 수정]` 스위치 한 줄과 같은 칸을 둔다. 스위치의 트랙이 카드의 글자 선에 서도록 ghost의 왼쪽 여백과 테두리만큼 당긴다. 제안이 있는 핀이면 켜진 채 그 글과 `base`로 열리고, 없는 핀은 켜는 순간 지금 범위의 원문으로 채운다. 저장은 바뀐 것만 보낸다(`suggestForEdit`): 글이나 `base`가 바뀌었으면 `{base, text}`, 스위치를 끄거나 글을 원문 그대로 두면 `null`(지우기)이고, 칸 아래 줄이 `저장하면 이 핀의 제안 수정을 지웁니다`로 미리 말한다. 범위만 바꾸고 제안을 그대로 두면 `suggest`를 보내지 않아 서버가 제안을 남기고 상태가 `changed`가 된다. 에이전트가 넣지 않는 핀의 편집 카드는 초안이 핀의 `base`를 그대로 가진 동안 칸 아래 줄이 그것을 먼저 말하고, 카드의 경고 줄과 같은 경고 색으로 그린다. `changed`는 `에이전트는 넣지 않음 · 그사이 원문이 바뀌었습니다 · [지금 원문으로 맞추기]`이고, 그 버튼이 지금 원문을 읽어 `base`로 삼는다. `unknown`은 `에이전트는 넣지 않음 · 원문과 대조 불가`이고 동작이 없다. `base`가 새것이 되면(맞추기, 새 범위의 원문 다시 불러오기) 경고할 것이 없어 줄이 사라진다. 저장하면 카드의 경고 줄도 같은 까닭으로 사라진다. 스위치를 끈 줄, 409 뒤의 지금 원문 줄, 범위가 바뀐 줄이 이 경고보다 앞선다(`suggestLine`). `409 suggest_base_changed`는 작성 패널처럼 목록 위 배너와 칸 아래 diff로 말한다. 닫힌 핀의 편집 카드(메모만 고칠 수 있다)는 스위치 없이 제안의 diff만 읽기 전용으로 보인다. ⌘/Ctrl+Enter는 메모 칸처럼 저장하고 Esc는 취소한다.
- **보기 권한.** `viewer` 역할에는 종류 줄과 칸이 없다(§역할에 따른 화면).

확인은 [`test_viewer_suggest.py`](../../src/limn/viewer/tests/test_viewer_suggest.py)다. `SuggestLogic`이 순수 판단(켤 수 없는 까닭, 저장과 편집이 보낼 값, 줄 diff와 접기, 칸 아래 줄)을 node로, `SuggestComposer`·`SuggestSave`·`SuggestCard`·`SuggestEditCard`가 실제 서버와 Chromium으로 스위치와 이유, 채우기, 따라가기와 다시 불러오기, 보낸 요청과 저장된 레코드, 409, 되돌리기, 카드의 배지·상태·diff·경고 줄(한국어·영어 문구, 없어야 하는 카드, 접힌 카드, `viewer` 역할의 짧은 줄, 줄의 동작이 데스크톱과 휴대폰에서 편집 카드를 여는지), 편집과 지우기, 편집 카드의 경고 줄(경고 색, 맞추면 사라짐)을, `SuggestGeometry`가 휴대폰·태블릿·폴더블·데스크톱에서 종류 줄의 높이·간격·히트·잉크 가운데와 칸의 글자 크기·넘침, 경고 줄이 348px 데스크톱 패널과 320px 휴대폰에서 한 줄(높이 = 줄 높이 16px)로 카드 안에 머물고, 그 동작이 16px로 그려져 마우스 24px·터치 44px로 눌리는지를 본다. `SuggestCard`는 휴대폰(390px)과 펼친 폴더블의 패널(841px)에서 그 44px가 diff 위끝과 메모 아래끝 사이에 있는지, diff 위끝 1·2·5px 안을 실제로 눌러도 편집 칸이 열리지 않는지도 본다. `SuggestFit`은 휴대폰·태블릿 시트에서 키보드를 올리고 칸이나 메모 칸에 초점을 줄 때 위치 줄과 그 칸이 다 보이고 저장 줄이 키보드 위에 있는지, 태블릿 시트가 열린 칸만큼만 올라왔다가 끄기·저장·취소로 저장된 높이로 돌아오고 높이를 기억하지 않는지 본다.

### 판정 핀

문서 옆 낱말 파일(`<이름>.limnverdicts.json`)이 판정 낱말을 선언하면 뷰어가 낱말마다 버튼을 그린다. 낱말은 `/api/docs`와 전체 `/api/meta`의 `verdicts`로 오고, 형식은 [api.md](api.md) §판정 낱말 파일 (`limn-verdicts/1`)에 있다. 판정 핀의 뜻과 규칙은 [domain.md](domain.md) §판정 핀이 정본이다. 판정 줄은 [`flow-line.ts`](../../src/limn/viewer/js/verdict/flow-line.ts)가 그린다. 낱말 선택과 저장·취소는 `flow-words.ts`·`flow-save.ts`·`flow-cancel.ts`가, 줄의 키보드 조작은 `input-lines.ts`가 맡는다.

- **작성 패널의 판정 줄(`#c-verdict-row`).** 메모 칸과 그 밑 줄들 다음, 종류 줄 앞이다. 그림 문서에서는 판정이 그림 하나에 대한 것이므로(§그림 문서의 판정 대상), 어느 요소를 골랐든 그 요소의 그림(`el.path[0]`) 전체에 대한 판정 핀을 메모와 함께 저장한다(`figureVerdictBody`: pick 사다리의 뿌리 단계가 있으면 그 줄과 요소, 없으면 뿌리를 담은 쪽 전체 영역). 앞머리 글이 그 그림의 이름을 보인다: `판정 바로 저장 · [후보] PL35 · … 전체`(지도의 쪽 제목, 없으면 그림 id, 패널이 좁으면 이름을 말줄임). 다른 그림을 담은 패널(`견줄 원고 그림 PL7`)을 골라도 판정은 그 쪽의 그림 것이라, 누르기 전에 무엇의 판정인지 보여야 하기 때문이다. 버튼 이름과 설명도 그 그림을 말한다(`채택 판정으로 저장 — 5쪽 · [후보] PL16 · …`). 지도가 그 쪽을 `"verdict": false`로 밝혔으면 판정 줄이 없다. 앞머리 글 `판정 바로 저장` 뒤에 낱말 버튼이 파일 순서로 선다. 누르면 [핀 저장]을 기다리지 않고 바로 저장한다는 것을 앞머리 글과 버튼의 설명(`누르면 지금 선택과 메모를 채택 판정 핀으로 바로 저장합니다`)이 말한다. 도움말 줄은 따로 두지 않아 작성 패널이 높아지지 않는다. 버튼은 outline이고 `confirm` 낱말은 위험 색 글자다. 강조 색은 여전히 [핀 저장] 하나다. 누르면 지금 선택과 메모를 `verdict`를 붙여 저장한다(`savePin(verdict)`: `kind_req: fix`, 제안 수정 없음, `#N 저장됨 [되돌리기]` 칩, 실패 배너). 저장이 네트워크에서 실패하면 실패 뒤의 [다시 저장]이 그 판정으로 다시 저장한다(`COMPOSE.retryVerdict`). 판정을 누른 뒤 작성 패널이 묻는 것이 하나도 바뀌지 않았고, 여전히 판정 핀을 바랄 때(종류가 수정 요청, [제안 수정]이 꺼짐)만이다. 선택을 새로 고르거나 버리거나 되살리기, 범위 단계나 줄, 종류, [제안 수정] 스위치를 바꾸면 의도 세대(`COMPOSE.intent`)가 올라간다. 그러면 기다리던 판정은 버려지고, 바꾼 것을 제자리로 돌려도 되살아나지 않는다. 요청이 아직 도는 동안 바꾸었으면 실패해도 판정을 남기지 않는다. 판정이 버려졌으면 [다시 저장]은 그때의 작성 패널대로 평범한 핀(또는 질문)이고, 실패 배너도 그것을 말한다: `판정 저장 실패`가 `핀 저장 실패 — 선택했던 판정은 해제됐습니다 — 판정으로 저장하려면 판정 버튼을 다시 누릅니다`로 바뀐다(`verdictDropped`). 실패 뒤에 바꿨으면 판정 줄을 다시 그릴 때(`dropStaleRetry`), 요청이 도는 동안 바꿨으면 실패하는 그 자리에서(`savePin`) 바뀐다. 종류가 질문이거나 [제안 수정]이 켜져 있으면 버튼이 꺼지고, 그 아래 한 줄(`.vd-why`)이 켜는 컨트롤을 가리킨다: `질문에는 판정을 붙이지 않습니다 — 아래에서 [수정 요청]을 고릅니다`, `판정을 저장하려면 [제안 수정]을 끕니다`. pick이 위치를 찾는 동안에도 꺼지고(`disabled`), 아래 줄이 `위치를 찾는 중입니다`라고 말한다. 선택이 있는 채로 다시 고를 때도 그렇다(`pick`이 시작할 때 줄을 다시 그린다). [핀 저장]과 달리 저장 대기열에 넣지 않는다. 저장 요청이 도는 동안에도 꺼지고, 요청이 끝나면 그사이 고른 새 선택의 버튼까지 다시 켜진다(`syncComposeSaveButtons`). 버튼들은 한 묶음이라 앞머리 글 곁에 들어가지 않으면 통째로 다음 줄로 간다(320px에 낱말 다섯이 한 줄). 그 줄에도 다 들어가지 않을 때만(280px 패널의 영어에서 `Confirm 삭제`처럼) 묶음 안에서 줄을 바꾼다. 낱말은 자르지 않는다. 줄을 바꾼 묶음은 버튼마다 제 폭으로 왼쪽부터 놓는다(`fitWrappedWords`, 그린 뒤와 줄 폭이 바뀔 때 잰다). 혼자 둘째 줄로 간 낱말이 그 줄 전체로 늘어나 다른 컨트롤처럼 보이지 않게 하려는 것이다. 위아래 간격은 작성 패널의 8px 한 간격이다. 터치에서는 종류 줄의 트랙과 같은 36px(`--control-h-lg`)로 그리고 `.hit`로 44px을 받으며, 그 누름 영역은 8px 간격 안에서 종류 줄 분절의 누름 영역과 맞닿을 뿐 겹치지 않는다. 휴대폰(`band-phone`)에서는 작성 패널과 쪽 판정 줄의 낱말 모두 누름 영역 그대로 44px로 그린다. 판정은 엄지로, 흔히 한 손으로 누르는데 36px 상자는 받는 영역보다 작아 보였다. 태블릿 시트의 들어올림은 판정 줄 바닥까지 잰다(`tabletLift`). 터치 화면에서 메모에 초점이 있으면 위치 줄이 시트·패널 위에 붙고, 패널은 판정 줄이 저장 줄 위로 나올 때까지 더 스크롤한다. 메모 칸 위끝이 위치 줄 밑으로 들어가지 않는 만큼만이다(`noteRowInView`). 키보드를 올리고 메모를 칠 때도 위치 줄·메모·판정 줄이 다 보인다(휴대폰·폴더블·태블릿 시트·펼친 화면의 모든 터치 크기). 선택 상자 곁 메모 팝오버(`#sel-pop`)에는 판정 버튼이 없다.
- **쪽 판정 줄.** 그림 문서와 보기 전용 PDF의 낱말 파일이 `"page": true`면(서버가 LaTeX 문서에는 `false`로 준다) 쪽마다 판정 줄을 그린다. 그림 지도가 `"verdict": false`로 밝힌 쪽(목록·연구 질문·지운 그림 쪽)에는 줄이 없다(메타 `pages[i].verdict`). 글은 그 쪽 대상(그림 문서는 쪽의 그림, `el.path[0]`이 그 그림인 핀 — 그림 자체든 그 안의 요소든, §그림 문서의 판정 대상 / PDF는 쪽 전체 영역이고 `est`가 거짓인 핀)으로 풀리는 판정 핀(지운 것 빼고, 닫힌 것 포함, [확인]이 되돌리기를 기다리는 핀도) 가운데 번호가 가장 큰 핀이고, 모든 상태가 한 순서다: `판정 #4 채택 · 처리 대기`, `판정 #5 삭제 · 처리 중(Agent B) · Bob 7분 전`(맡은 쪽을 괄호에, 만든 사람을 뒤에), `판정 #8 보류 · 검토 대기`, `판정 #8 보류 · 처리됨`, 없으면 `판정 없음`. 처음 핀 목록을 받기 전에는 아직 모르므로 `판정 읽는 중…`이고 버튼은 기다린다(`aria-disabled`, 누름을 받지 않는다). 느린 연결에서는 그 사이가 몇 초가 될 수 있어서, `판정 없음`과 살아 있는 버튼이 틀린 정보로 판정하게 했었다. 처리 전의 요청으로 읽히게 판정이 앞에, 상태가 뒤에 온다. 낱말은 굵고, `#4`는 그 카드로 가는 링크다(뷰어의 링크 모양 `.pin-ref`). 이름은 카드 표시의 링크와 같은 `지금 판정 #4 카드로 갑니다`이고(키보드로 누르면 초점도 그 카드로 간다), 터치에서는 `.hit`로 44px을 받는다. 버튼이 제 행을 가진 줄(`.pv-stack`)의 상태 글은 터치에서 행마다 44px이고, 넘어간 이전 판정 링크의 행이 바로 아래에 붙는다. 그래서 `#N`과 그 아래 누를 것이 저마다 44px을 다 받고, 링크가 제 상태에서 떨어져 다음 그림의 것으로 보이지 않는다. 다른 사람이 찍었으면 이름과 상대 시각을 붙인다. 저장한 이유가 있으면 상태 글 뒤에 체크 표시와 `<첫 줄>`이 붙는다(아래 **판정과 함께 이유**). 내가 찍은 지금 판정이 아직 열려 있으면 상태 글 뒤에 `· 판정 취소`가 붙는다(아래 **판정 취소**). 그보다 작은 열린 판정이 있으면 `이전 N건`(영어 `+N earlier`) 링크가 그중 가장 새 카드로 간다. 링크는 짧게 쓰고 자르지 않는다. 넓은 대역에서 행이 모자란 줄(`.pv-tight`)에서는 수만 `+N`으로 보인다. 이름과 설명 상자는 `이전 판정 N건 · 새 판정으로 대체됨`을 다 말한다. 전에는 이 말을 다 써서 행에 맞춰 잘랐더니, 영어 1280×800(패널 열림, 세 자리 핀 번호)의 620px 줄에서 `1 ea…`만 남았고, 5em을 지키면 그 줄이 쌓였다. 이 링크도 쉴 때 밑줄이 없고 hover·`:focus-visible`에서만 실선 밑줄이다(밝게·어둡게 모두). 지금 판정의 낱말은 눌려 있다(아래 **켜고 끄기**). 다른 낱말을 누르면 그 쪽 전체 상자와 화면 빌드로 `POST /api/pick`을 부르고, 그림 문서는 `el.path`가 `[el.id]`인 단계, 없으면 `el`이 뿌리인 영역 답을 쓴다. 둘 다 없으면 답의 요소가 속한 그림(`el.path[0]`)을 담은 쪽 전체 영역으로 저장한다. 작성 패널의 판정과 같다(`figureVerdictBody`). 쪽의 40% 이상을 덮는 요소는 쪽 전체 pick에서도 뽑히기 때문이다([domain.md](domain.md) §그림 문서의 요소 pick). 그런 쪽은 그 요소의 영역 답이나 뿌리 단계가 없는 사다리를 받아, 판정을 하나도 저장하지 못했다. 답에 요소가 없을 때(지도를 읽지 못함)만 저장하지 않고 `이 그림은 쪽 판정을 받지 못합니다 — 그림 위를 끌어 고른 뒤 판정합니다`를 상태 줄에 알린다(`pageVerdictBody`). PDF는 영역 답 그대로다. 메모 없는 판정 핀이 되고, 작성 패널의 선택·메모 초안은 건드리지 않는다. 그 낱말이 새 지금 판정이다. 저장 중인 쪽의 버튼은 누름을 받아 둔다(아래 **저장 중의 누름**). 꺼지지 않으므로 키보드로 누른 버튼에 초점이 그대로 남고, Tab도 그 자리에서 이어진다. 초점을 잃었다면 답이 온 뒤 그 낱말의 버튼으로 돌아온다. 그사이 초점이 그 버튼 밖으로 옮겨졌으면(다른 쪽의 낱말, `#N` 링크, 패널) 돌려놓지 않는다(`refocusLineWord`). 줄은 새로 쓰지 않고 바뀐 것만 그 자리에서 고친다(`fillPageLine`, `morphNode`): 글과 링크, 버튼의 상태다. 버튼·`#N` 링크·이전 판정 링크는 같은 요소로 남는다. 그래서 다른 사람의 새 판정이나 분 단위 시각이 누르고 떼는 사이에 줄을 바꿔도 누름이 그 버튼에 닿고(새로 쓴 버튼이면 클릭이 줄에 떨어져 누름을 잃는다), 번호가 바뀐 `#N` 링크에 있던 초점도 남는다. 글이 그대로인 줄은 손대지 않는다. 줄이 세는 판정 핀은 지금 판정이든 이전 판정이든 쪽 크기 마크를 그리지 않는다. 줄이 그 쪽의 판정을 다 말하기 때문이다(`SHOWN_ON_PAGE_LINES`).
- **줄의 자리.** 쪽마다 쪽 바로 아래의 줄(`#doc .pv`)이다. 넓은 데스크톱에서 쪽 옆 여백이 충분하면 쪽 오른쪽 여백의 패널 하나가 된다(§판정 패널). 쪽과 그 줄은 한 덩어리(`.pgw`)다. 읽는 자리의 쪽(구획 띠와 쪽 수가 가리키는 쪽, 키가 닿는 쪽)의 줄만 그 덩어리 안에서 PDF 영역 바닥에 붙는다(`.reading`, `position: sticky; bottom`). 그래서 읽는 쪽의 줄은 제자리가 영역 아래에 있는 동안 바닥 위에 떠 있고, 쪽 끝에 이르면 쪽 아래 제자리에 내려앉는다. 다른 쪽의 줄은 늘 제자리다. 다음 쪽의 윗변이 들어오자마자 그 쪽 줄이 뜨면, 아직 보이지 않는 그림의 `판정 없음`이 하나 더 보이고 쉬고 있는 마우스나 엄지 밑의 버튼이 다른 그림의 것으로 바뀌었다. 읽는 쪽이 바뀌면 떠 있는 줄도 그 쪽의 줄로 바뀐다. 읽는 쪽의 줄은 앞머리에 그 쪽과 그림을 말한다(`.pv-fig`, `pageLineName`). 앞은 자르지 않는 식별자 `7쪽 · PL18`이다. 지도 제목에서 첫 ` · ` 앞의 머리이고, 머리 앞의 `[후보]` 같은 꼬리표는 뒤로 보낸다. 제목이 없으면 그림 id다. 뒤는 나머지 제목 `[후보] 다섯 쌍의 월별 중앙값을 …`이고 먼저 잘린다(말줄임). 버튼이 무엇을 정하는지 늘 보이게 하려는 것이다. 이 이름은 모든 줄에 있다. 읽는 줄은 식별자와 제목을 글자 색과 굵기 600으로 다 보이고, 다른 줄은 식별자(`6쪽 · PL17`)만 줄의 흐린 글자 색과 굵기 400으로 보인다. 그림과 그림 사이에 선 버튼이 어느 그림의 것인지 줄마다 말하되, 읽는 쪽의 줄이 도드라지게 하려는 것이다. 이 이름은 줄에서 가장 먼저 줄어든다(아래 **한 행과 쌓기**). 떠 있는 줄(`.stuck`, `stickReadingLine`)은 PDF 영역의 바탕색을 사방으로 더 칠하고(번진 그림자라 줄의 자리와 글 위치는 그대로다) 윗변에 1px 구분선(`--border-strong`. `--border`는 밝은 테마에서 PDF 영역 바탕과 같은 회색이라 보이지 않는다)과 옅은 그림자를 둔다. 데스크톱은 8px 둘레·바닥 8px 위, 좁은 화면(`body.compact`)은 44px 버튼은 그대로 두고 4px 둘레·바닥 4px 위·작은 그림자다. 거기서는 1px도 그림이기 때문이다. 쪽의 마크 위, 마크의 저장 칩(`z-index` 4)과 모든 패널·시트·막대 아래에 놓인다. 스크롤 컨테이너의 끝 여백(60vh)은 붙는 자리에서 뺀다(`--pv-pad-b`). 휴대폰·태블릿 시트에서는 시트 막대 위에 뜬다(`--pv-inset`). 이 높이는 PDF 영역 자신의 바닥에서 잰다. 키보드 높이를 재는 브라우저(`--kb`, 배치를 줄이지 않는 브라우저)에서는 쪽 높이가 이미 그만큼 줄고 시트와 막대가 키보드 위에 올라타므로, 여기에 `--kb`를 더하면 두 번 올라갔다. 작성 중(`body.composing`, 모든 기기)과 휴대폰의 펼친 시트 위에서는 뜨지 않는다. 작성 패널에 판정 줄이 있고, 떠 있는 줄이 고른 상자를 가리며, 휴대폰의 펼친 시트는 쪽을 너무 적게 남기기 때문이다. 그보다 큰 터치 화면의 펼친 시트(태블릿 시트 대역: 펼친 폴더블 세로 882×1104, 태블릿 세로) 위에서는 시트 윗변에 붙어 뜬다. 시트가 쪽 아래 절반을 덮어, 줄이 쪽 아래 제자리에 있으면 시트 밑에 깔려 판정할 수 없었다. 붙는 높이는 시트의 지금 높이(`--sheet-h`, 접힌 막대든 펼친 시트든)에서 잰다. 키보드가 올라와 줄의 칸(이유)에 초점이 있는 동안(`body.pv-typing`) 터치 화면의 줄은 그림 이름을 접고, 저장 칩은 [되돌리기]만 남기며, 시트의 상태 버튼은 패널 칸을 칠 때처럼 비킨다. 키보드가 남긴 높이(폴더블 세로에서 55%)를 줄·칸·칩·시트가 다 차지해 그림이 보이지 않았기 때문이다. 줄을 한 행으로 둘지 쌓을지는 접은 이름도 있는 것으로 보고 잰다. 없는 것으로 재면 태블릿의 쌓인 줄이 이유를 여는 탭에 한 행으로 바뀌어 낱말이 옆으로 170–190px 옮겨 갔다. 이 표시는 초점이 옮길 때와 줄을 그릴 때마다 다시 읽는다(`syncTypingFold`). 다시 빌드하거나 다른 곳에서 핀을 지워 초점이 있던 칸이 사라질 때 Chromium은 focusout을 보내지 않아, 상태 줄이 숨은 채 남았다. 한번 켜지면 이유 팝오버를 쓰는 동안에는 꺼지지 않는다. 초점이 팝오버의 버튼에 있거나, 팝오버 안에서 시작한 누름의 클릭이 아직 처리되지 않았을 때다(`POPOVER_PRESS`). [저장]·[접기]·[지우기]를 누르면 초점이 칸을 떠나 상태 줄(24px)이 돌아오고 휴대폰 줄이 다시 쌓여, 손가락이 닿은 순간과 클릭 사이에 버튼이 24–85px 옮겨 가고 첫 탭이 팝오버 바탕에 떨어졌다. 칸이 접은 줄의 나머지(낱말, [판정 취소] 등)를 누른 것도 같다. 휴대폰에서 낱말을 탭하면 초점이 낱말로 가며 그림 이름이 먼저 돌아와 낱말이 손가락 밑에서 22px 내려갔고, 클릭이 줄 바탕에 떨어져 첫 탭이 무시됐다(#320). 접힘은 그 누름이 끝나야 풀린다. 그 클릭이 처리됐을 때, 브라우저가 스크롤로 가져갔을 때(`pointercancel`), 클릭 없이 손을 뗀 지 500ms 뒤다. 길게 누르는 동안은 접힌 채라, 설명이 뜨는 동안 낱말이 손가락 밑에 그대로 있다. 터치에서 상태 줄이 있으면 떠 있는 줄은 상태 줄의 [x]와 동작이 받는 44px 위로 선다(`--pv-inset` = 시트 높이 + `--hit`). 그 누름 영역이 시트 윗변에서 위로 44px를 받아 낱말 아래 16px를 덮었기 때문이다. 배치를 줄이지 않고 키보드만 화면 위에 얹는 브라우저(iPad의 Safari, PDF 영역이 `--kb`를 따르지 않는 대역)에서는 떠 있는 줄과 팝오버가 키보드가 가린 만큼 오른다(`--pv-kb-over`, visual viewport의 아래 끝에서 잰다). 펼친 폴더블 세로와 가로에서 줄과 팝오버가 키보드 밑에 있었다. 이유 팝오버는 줄 위에 열리되, PDF 영역이 보이는 곳(구획 띠 아래) 안에서 위쪽 자리가 모자라고 아래쪽이 들어가면 줄 아래에 연다(`.pv-pop-below`, `placePopover`). 어느 쪽도 들어가지 않으면 넓은 쪽에 그 높이만큼만 열고 안에서 스크롤한다(`--pv-pop-max`). 위끝 가까이 제자리에 선 줄의 팝오버가 구획 띠와 위 막대 밑에 열려, 다섯 줄 이유의 마지막 줄만 보였다. PDF 영역에 겹친 패널(펼친 폴더블의 겹친 패널)과 그 손잡이의 누름 영역 왼쪽까지만 넓어지고 그 오른쪽으로 가지 않는다(`--pv-inset-r`, `measureInsetRight`). 떠 있는 줄의 버튼에 초점이 가도 PDF 영역은 스크롤하지 않는다. 스크롤 여백(`scroll-padding-bottom`)을 두지 않는 까닭이다. 두면 줄 자신이 그 여백 안에 있어 초점이 갈 때 영역이 수백 px 밀리고 줄이 내려앉았다. 카드 [보기]는 그 쪽과 줄의 덩어리를 들인다(들어가면 가운데, 아니면 쪽 머리부터). 떠 있는 줄 자체로 스크롤하면 줄이 떠 있는 자리를 따라가기 때문이다. 폭은 그 줄이 붙은 쪽의 폭이되 PDF 영역이 보이는 폭을 넘지 않고(좁은 쪽의 줄은 좁고 그 쪽 아래 가운데에 선다), 확대한 쪽을 옆으로 스크롤해도 화면 안에 남는다(sticky). 쪽이 맞춤 폭이라 옆으로 스크롤하지 않을 때는 PDF 영역 오른쪽을 덮는 것(겹친 패널, 핀 패널을 닫은 화면의 상태 칩과 배너, 상태 줄에 머무는 상태) 앞에서 끝나되 그 쪽의 왼쪽 끝에서 시작한다(`sizePageLines`). 가운데에 둔 채 오른쪽만 막으면 sticky가 줄을 쪽 왼쪽 밖으로 밀었다(1280×800에서 패널을 닫으면 36px). 남는 폭이 320px보다 좁으면 쪽 폭 그대로 두고 sticky가 민다. 쪽들의 칸(`#doc`)이 가장 넓은 쪽만큼 넓어져 줄이 붙을 자리가 있어서다. 마우스에서도 같다(칸이 맞춤 폭에 머물면 줄이 칸과 함께 밀려난다). 핀 패널을 닫은 화면의 상태 줄에 잠깐 뜨는 메시지는 줄을 자르지 않는다. 몇 초 만에 사라지는 메시지에 맞춰 자르면 줄이 행을 바꾸거나 옆으로 밀려, 누르려던 낱말이 손 밑에서 떠났다가 돌아왔다. 그 대신 오른쪽 아래의 칩·배너·상태 줄이 줄과, 줄 위에 연 이유 팝오버나 눌린 낱말의 설명에서 12px 위로 올라선다(`liftCards`, `--cards-up`). 줄이 그 자리를 떠나면 제자리로 내려온다. PDF 영역 전용 확대는 쪽만 키우고 줄의 글·버튼 크기는 그대로다. 줄은 제 쪽 아래 8px에 서고 다음 쪽까지 32px를 둔다(`--pv-off`). 터치의 한 행 줄은 44px 안에 36px 낱말을 그려 12px와 36px다. 줄이 어느 쪽의 것인지는 이 두 거리의 차이가 말하므로, 낱말은 다음 쪽에서 제 쪽보다 세 배 이상 떨어진다. 두 배로는 두 그림 사이에 선 것으로 읽혔다.
- **한 행과 쌓기.** 줄마다 따로 정한다(`fitPageLines`, `.pv-stack`). 한 줄에 이전 판정이나 이유가 붙었다고 문서의 모든 줄이 2–3행(1440에서 88px)이 되어 그림을 덮었기 때문이다. 줄은 먼저 한 행으로 놓인다. 버튼은 행 끝에 서고 줄어들지 않으며, 모자라는 폭은 앞에서부터 내준다. 그림 제목이 먼저 식별자(`7쪽 · PL18`)만 남을 때까지 줄고 남는 폭은 가장 나중에 받는다. 식별자까지 잘라 `6쪽 · …`만 남기면 삭제 버튼 곁에서 어느 그림의 판정인지 말하지 못했다. 제목은 두 글자가 들어갈 자리가 있을 때만 보인다. 그보다 좁은 자리에는 `7쪽 .`처럼 점 하나만 남았다. 그다음 이유(`.pv-note`, 이유를 여는 버튼일 때도, 두 글자 자리까지)와 확정 대기 글(`.pv-arm`, 6em까지)이 말줄임으로 준다. 이전 판정 링크(`.pv-early`)는 줄지 않는다. 저장 중 글(`.pv-busy`, `· 보류 저장 중…`)은 다 없어질 때까지 준다. 저장이 나가 있는 동안 줄은 가진 행을 그대로 두고 다시 맞추지 않으므로(`holdsRows`), 그동안은 이유도 다 없어질 때까지 줄고 이전 판정 링크는 비킨다. 무엇을 저장하는지는 눌린 낱말의 체크가 말하고, 화면 낭독기는 그 글을 듣는다(`role=status`). 6em을 지키면 두 번째 저장의 글이 [판정 취소]를 행 밖으로 밀어 잘랐다. 상태 글(`판정 #4 채택 · 처리 대기`), `이유 추가`, `판정 취소`는 줄지 않는다. 이유와 `이유 추가`를 감싼 칸은 `display: contents`라 그 안의 버튼도 행의 한 칸으로 재고 줄인다. 쌓을지는 줄의 폭만으로 정한다. 판정 상태 글이 낱말 곁에 들어가지 못할 만큼 좁은 줄(휴대폰, 좁은 쪽, 작게 확대한 쪽)은 지금 무엇을 보이든 쌓고, 그보다 넓은 줄은 한 행을 지키며 넘치는 것을 단계로 비킨다. 지금 보이는 글로 정하면, 이전 판정 링크나 이유나 남의 이름을 들인 누름이 그 자리에서 줄을 쌓아 같은 자리의 다음 누름이 다른 낱말에 닿았다. 쌓인 줄은 버튼 묶음이 쪽 바로 아래의 첫 행을 채우고, 그림 이름이 다음 행, 상태 글이 그다음 행이다. 한 행 줄의 순서대로 버튼을 맨 아래에 두면 버튼이 제 그림보다 다음 그림에 훨씬 가까이 서서 다음 그림의 것으로 읽혔다. 버튼이 맨 위면 상태 글의 행이 늘거나 줄어도 쪽 아래 제자리에 선 줄의 낱말이 움직이지 않는다. 화면의 순서와 Tab·화면 낭독기의 순서가 같게 줄의 자식도 그 순서로 놓는다(`orderLineParts`: 한 행이면 이름 → 상태 글 → 버튼, 쌓이면 버튼 → 이름 → 상태 글). 초점이 있는 쪽은 그대로 두고 다른 쪽을 옮겨 초점을 지킨다. 한 행에 넘치는 것은 모자란 만큼만 한 단계씩 비킨다(`ROW_STEPS`). 마우스에서는 이 차례다. 이전 판정 링크를 수 `+N`만 남긴다(`.pv-tight`, 제 여백 없이). 맡은 이의 이름과 판정한 시각을 뺀다(`.pv-names-out`: `처리 중(Agent B)`가 `처리 중`이 된다). 이유의 글을 빼고 체크와, 내 이유면 연필만 남긴다(`.pv-note-bare`. 만든 사람의 이름은 여기서부터 말줄임으로 준다). 이전 판정 링크를 뺀다(`.pv-early-out`). 누가 맡기 전의 기본 상태인 `처리 대기`를 뺀다(`.pv-wait-out`). 마지막으로 이유를 뺀다(`.pv-note-out`). 터치에서는 `처리 대기`가 가장 먼저이고 이유의 글이 링크보다 먼저다. 온전한 링크는 그 자체로 누를 만한 크기이고 수만 남은 것은 작기 때문이다. 이름과 시각은 카드가 말하므로 이유와 링크보다 먼저 비킨다. 그대로 두었을 때는 에이전트가 맡은 판정의 줄에서 이유와 링크가 사라졌다. 이유의 글은 두 글자 자리가 있거나 아예 없다. 제 아이콘보다 좁게 잘린 이유는 앞의 상태 글 위에 겹쳤고, 반으로 잘린 글자는 얼룩으로 보였다. 그래도 넘칠 때만 쌓는다. 수만 남은 링크의 누름 영역은 마우스에서 수의 오른쪽 끝부터 왼쪽으로 24×32px다(`::after`). 수 가운데에 두면 오른쪽 몫이 상태 글의 자르기(`overflow-x: clip`) 밖이라 20–21px만 받았다. 한 행 줄에서는 링크 앞에 상태 글의 다른 조각처럼 점(`·`, `.pv-ea`)이 서고 링크와 함께 빠진다. 점이 없으면 `+2`가 [✓ 채택 1]의 키 숫자나 [판정 취소] 바로 뒤에서 그 버튼의 수처럼 읽혔다. 쌓인 줄의 링크 앞에는 점이 없다. 쌓인 줄의 상태 글이 꺾이는 자리에 선 점은 어느 조각의 것이든 보이지 않는다(`markLooseDots`). 앞 행의 끝이나 제 행의 처음에 홀로 선 점은 나누는 것이 없다. 줄을 맞추며 숨긴 컨트롤(비킨 이전 판정 링크, 좁아진 행에서 `Enter 이유 쓰기`나 [되돌리기] 곁에서 빠진 링크)에 초점이 있었으면 곧바로 같은 줄의 앞 컨트롤로 옮긴다(`keepFocusOnLine`, 스크롤 없이). 창을 좁히거나 브라우저·쪽을 확대해 행이 문턱을 넘을 때 초점이 아무 데도 없게 되어, 다음 Tab이 맨 위에서 시작했다. 이 행에서 누름이 더한 것(키로 저장한 뒤의 `Enter 이유 쓰기`, 거둔 판정의 줄 [되돌리기])이 있는 동안에는 이전 판정 링크가 빠지고, 그것이 사라지면 돌아온다. 줄이 [되돌리기]를 보이는 동안에는 어느 행에서나 [이유 추가]도 비킨다(확정 대기 글처럼, `초안 있음`은 남는다). 그 버튼에 있던 초점은 [되돌리기]로 옮긴다(`cancelVerdictPin`). 이것들을 이전 판정 링크와 [이유 추가] 곁에 두면 1280×800(패널 열림)의 620px 줄이 행을 7·25px 넘어 누른 자리에서 쌓였고, 세 자리 핀 번호에서는 [되돌리기] 곁의 [이유 추가]만으로도 2px 안팎이었다. 이 화면에서 키로 저장한 판정의 줄(`.pv-kw`, `KEY_SAVED_PINS`)은 읽는 동안 `Enter 이유 쓰기`, 쉬는 동안 [이유 추가]를 보이고, 둘은 한국어에서 40px, 영어에서 15px 차이 난다. 그래서 그 줄은 이유 버튼을 둘 중 넓은 폭으로 재고(`--pv-add-w`, `measureStateNeed`가 두 모양을 그려 잰 `STATE_NEED.add`), 좁은 행에서는 `Enter 이유 쓰기` 곁에서 빠지는 이전 판정 링크까지 넣어 두 상태 가운데 넓은 쪽을 센다(`keySaveStateCut`). 읽는 쪽이 바뀌어도, 다른 쪽에서 키로 저장해도 그 줄의 행은 바뀌지 않는다. 보인 모양으로만 재면 문턱 가까운 줄이 읽는 동안에만(쌓인 줄 91→123px) 또는 쉬는 동안에만 행이 바뀌었다. 데스크톱의 떠 있는 줄은 한 행(마우스 32px)이 원칙이고 둘째 행은 그림을 덮는다. 그림의 가장 좁은 폭은 식별자의 폭이고 먼저 잰다(`--pv-fig-min`). 쌓는 폭의 기준은 누름 뒤의 한 행을 그대로 더한 폭이다. 지금 그린 낱말 묶음(누른 낱말이 아직 없으면 누름이 붙일 체크 표시의 폭 `STATE_NEED.check`를 더한다), 식별자와 그 뒤 점, 그 사람의 새 판정이 보일 상태 글, 그리고 이 넷 사이의 행 간격(줄의 열 간격)이다. 상태 글은 클릭 뒤의 `판정 #0 <가장 긴 낱말> · 처리 대기 · 이유 추가 · 판정 취소`와, 마우스 화면에서 키로 저장한 뒤의 `… · Enter 이유 쓰기 · …` 가운데 넓은 쪽이다. 핀 번호는 다음 핀 번호의 자릿수만큼 0으로 그린다. 여기에 저장 중 글이 들어갈 상태 글 안의 틈 하나를 더한다. 클릭 뒤의 상태만 재면, 문턱 가까운 줄이 키 저장 직후 쌓였다. 여유 값은 더하지 않는다. 8px와 24px의 어림 여유가 점(3px)을 8px로 세고 체크 표시를 세지 않아, 영어 1280×900(패널 열림, 620px 줄)에서 쉬는 줄 셋 중 하나가 0.5px 차이로 쌓이고, 문턱 바로 아래 줄은 첫 누름에 쌓였다. 상태 글의 폭과 체크 표시의 폭은 어림하지 않고 숨긴 줄에 한 번 그려 잰다(`measureStateNeed`, 글자 크기·화면 언어·포인터가 바뀔 때와 웹 글꼴이 들어올 때 다시 잰다). 영어 화면의 글은 이 행에 맞춘다. [판정 취소]는 `Retract`(그 설명·이름·상태 줄의 말도 retract), 키 저장 뒤의 `Enter 이유 쓰기`는 `Enter reason`이다. 키 저장이 초점을 그 [이유 추가]로 옮겨도 설명 상자는 띄우지 않는다. 누름이 띄운 눌린 낱말의 설명(`.pv-onshow`)이 낱말 위에 몇 초 서 있어, 한 행 줄(영어 1280)에서는 두 상자가 39px 겹쳤다. 사람이 옮긴 초점은 그대로 설명을 띄운다. `Cancel verdict`와 `Enter write a reason`이면 620px 줄에서 상태 글이 낱말 곁에 들어가지 않아, 쉬는 줄과 키로 저장한 줄이 모두 쌓였다. 글꼴이 들어올 때마다 그 폭을 버리고 모든 줄을 다시 맞추고, 떠 있는 줄의 자리도 다시 잡는다(`refitForFonts`). 들어온 때는 `onFontsIn`으로 안다(§글꼴). 스크립트가 붙들지 않은 `document.fonts` 객체는 메모리를 정리할 때 거기 단 이벤트 처리와 함께 치우기도 하므로, 변수로 붙들어 둔다(`PAGE_FONTS`). 그 전에는 사파리에서 줄이 대체 글꼴의 폭으로 남았고, 글꼴을 기다리던 저장 칩과 그 [되돌리기]가 길게는 3초 보이지 않았다. 대체 글꼴로 잰 폭이 Pretendard가 온 뒤에도 남아, 문턱 가까운 줄은 첫 저장에 낱말이 옮겨 갈 수 있었다. 넓은 대역에서도 같다. 1280×800에서 66% 이하로 줄인 쪽의 한 행 줄이 첫 저장에 세 행(91px)이 되어 낱말이 59px 내려갔다. `판정 없음` 한 행이던 줄이 누르자마자 `판정 #26 보류 · 처리 대기 · 이유 추가 · 판정 취소`로 쌓여, 손가락 밑의 낱말이 모두 옮겨 갔기 때문이다. 쌓인 줄의 상태 글 첫 행은 처음부터 글 동작이 만드는 높이다(`--pv-row`: 마우스 32px, 터치 44px). 한 행 줄의 행도 이 높이이고, 저장 실패의 글은 그 아래 행에 따로 선다. 그래서 첫 판정의 `이유 추가`·`판정 취소`가 들어와도 줄 높이가 그대로이고, 줄 아래의 쪽도 떠 있는 줄의 낱말도 움직이지 않는다. 떠 있는 줄은 바닥에 붙어 위로 자라므로, 상태 글에 행이 하나 더 생기면 낱말이 손가락 밑에서 한 행 올라간다. 그래서 쌓인 줄은 어느 화면에서나 떠 있는 동안 상태 글의 첫 행까지만 PDF 영역 바닥(휴대폰과 태블릿 시트에서는 시트 막대) 위에 서고, 그다음 행은 그 밑에 든다(`sinkLaterRows`, `--pv-low`). 그 밑의 것은 보이지 않고 초점도 받지 않으며(`.pv-low`), 거기 있던 초점은 그 줄의 앞 컨트롤로 간다. 보이는 한 행에는 지금 알아야 할 것이 들어간다. 휴대폰에서 [판정 취소]는 떠 있는 동안 빠지고(아래 **판정 취소**), 판정을 거둔 뒤의 [되돌리기]나 저장 중 글이 있는 동안에는 이유, 이름과 시각, 이전 판정 링크도 빠지며, 그래도 모자라면 `처리 중(…)`이 말줄임으로 준다. 버튼은 줄지 않는다. 터치 버튼의 최소 폭은 누름 영역(44px)이라 글보다 좁아질 수 있기 때문이다. 쪽 아래 제자리에 서면 모든 행이 보인다. 이유 팝오버의 여백에 붙어 제자리보다 낮게 선 줄(**판정과 함께 이유**)은 바닥이 아니라 윗변으로 서므로, 그다음 행이 바닥 밑에 들 때만 첫 행까지 보인다(`leanFloatingLine`). 줄 높이는 떠 있을 때와 제자리에 설 때가 같다(`--pv-t-h`). `confirm` 낱말이 두 번째 누름을 기다리거나 저장이 나가 있는 줄은 가진 행을 그대로 둔다(`holdsRows`). 두 누름 사이에 낱말이 옮겨 가면 두 번째 누름이 다른 곳에 닿았다. 그동안 줄의 폭이 바뀌면 다시 맞춘다(`FITTED_WIDTHS`). 확정을 기다리는 사이 휴대폰을 세로로 돌리면, 가로에서 한 행이던 줄이 반으로 준 폭에서도 한 행으로 남아 상태 글과 확정 대기 글이 잘렸다. 한 행에 선 낱말들은 기다리는 낱말이 `삭제 확정`으로 넓어져도 그 행을 지킨다(`.pv-words-row`. 낱말마다 양옆 여백을 내준다). 행이 꺾이면 넓어진 낱말이 다음 행으로 내려가고, 같은 자리의 두 번째 누름은 옆 낱말을 눌렀다. 두 행 이상에 선 낱말들(다섯 낱말, 긴 낱말)은 내줄 여백이 없다. 그래서 기다리는 낱말이 제 폭과 자리를 지키고, `교체안 확정`을 그 안에 작은 글자 두 줄로 적는다(`.vd-btns.wrapped`, `.vd-arm`). 쪽 아래 줄의 맨 끝 낱말만 제 행의 빈 자리로 넓어진다.
- **저장 칩의 자리.** 저장 칩은 줄의 흐름에 들지 않고 줄 위에 얹힌다(`placeLineChips`, `--pv-chip-r`, `--pv-chip-y`). 그래서 칩이 오고 가도 줄의 높이와 낱말의 자리가 바뀌지 않는다. 흐름에 들면 휴대폰의 쌓인 줄이 131px에서 251px로 한 행 커지며 낱말이 60px 옮겨 갔고, 0.7초 뒤 옛 `삭제` 자리를 누르면 칩의 [되돌리기]가 눌렸다. 칩은 줄의 어느 컨트롤·상태 글·초점 고리 위에도 서지 않는다(각각에서 8px 떨어진다). 식별자, 지금 판정과 상태, `이유 추가`·`판정 취소`·이유 버튼·이전 판정 링크, 낱말, 이유 팝오버가 그것이다. 자리는 이 순서로 찾는다. 한 행이면 낱말 앞 빈 자리, 쌓인 줄이면 상태 글 마지막 행 끝의 빈 자리, 그다음 식별자 뒤 그림 제목 위다(설명하는 글이라 덮어도 된다). 보이는 PDF 영역의 끝(`areaViewEnd`: 시트 막대, 키보드, 창의 아래끝)을 넘는 자리에는 두지 않고, 스크롤로 칩이 그 밖으로 나가면 자리를 다시 찾는다(`keepChipInSight`). 창 아래끝에 걸린 줄의 낱말을 누르면 칩이 보이지 않는 행에 서서, 저장을 말하는 것도 [되돌리기]도 화면에 없었다. 어느 자리든 글이 든 칩이 들어가면 그 자리이고, 아니면 아이콘과 [되돌리기]로(`.pv-chip-short`), 다시 [되돌리기]만으로(`.pv-chip-bare`) 접는다. [되돌리기]도 들어갈 자리가 없으면 되돌리기는 상태 줄로 간다(`chipAway`). 칩이 `이유 추가`와 `판정 취소`의 누름을 가져갔고, 마우스 자동화의 클릭이 칩을 피해 다시 스크롤하며 문서가 수백 px 뛰었다. 칩 위에 멈춘 마우스는 그 창을 4초까지만 늘린다(`VERDICT_CHIP_HOLD_MAX`, 낱말 곁에 쉬는 손이 30초 동안 붙들었다). 줄은 스크롤 기준(`overflow-anchor`)이 되지 않는다. sticky인 줄을 기준으로 삼으면 그 안의 변화가 문서를 뛰게 했다. 읽는 쪽이 바뀌어 이름이 붙거나 떨어진 줄, 칸에 초점이 오가는 줄은 그 자리에서 다시 잰다. 쌓인 줄에서는 그림 이름이 어느 줄에서나 낱말과 상태 글 사이의 제 행을 가진다. 읽는 줄은 식별자와 제목, 다른 줄은 식별자만이고, 글자 크기가 같아 행 높이가 같다(`components.css`). 그래서 읽는 쪽이 바뀌어도 줄 높이와 낱말·상태 글의 자리가 그대로다. 누를 것이 없는 이 행은 낱말과 `#N`의 44px 누름 영역도 떼어 놓는다. 이름을 줄 밖(떠 있는 줄 위)에 두면 제자리의 읽는 줄이 이름을 잃고, 저장 칩이 줄이 뜨고 내려앉을 때마다 자리를 다시 찾아야 했다. 줄을 한 행으로 둘지 쌓을지는 모든 줄을 읽는 줄로 보고 정한다(`fitPageLines`이 `#doc.pv-measure`로 이름을 읽는 줄의 굵기로 놓고 키 숫자의 자리까지 잰다). 쌓인 줄은 그렇게 잰 상태 글의 높이를 상태 글의 최소 높이로 둔다(`--pv-t-h`). 읽는 동안에만 이유 버튼이 넓은 줄(**한 행과 쌓기**의 `.pv-kw`)의 상태 글이 두 행이 되거나, 확정을 기다리는 동안 상태 글의 조각이 비켜도 줄 높이가 그대로다. 상태 글이 그 높이보다 낮으면 행은 위에, 이름 바로 아래에 붙고 남는 높이는 그 아래다. 그래서 읽는 쪽이 바뀌어도 어느 줄의 행과 높이도 바뀌지 않고, 새 읽는 쪽은 스크롤 없이 화면의 제자리에 남는다. 그 행이 오가면 위의 줄이 휴대폰에서 23px 줄어 읽던 쪽이 그만큼 올라갔고, 두 손가락 확대가 그 쪽에서 기준점을 놓쳤다. 이 잼이 도는 동안 PDF 영역은 스크롤 앵커를 잡지 않는다(`overflow-anchor: none`, `holdPageView`). 확대 여부와 상관없이 늘 그렇다. 앵커는 무엇을 읽기 전에 먼저 놓는다. 잼 바로 앞에서 바뀐 것(이유 칸이 초점을 받으며 접힌 그림 이름)은 잼의 첫 읽기에서 배치되는데, Firefox는 그때 다음 쪽을 기준으로 잡고 있어 휴대폰 폭에서 이유를 열면 판정하던 그림이 10.6px 내려가고 닫으면 다시 올라갔다. 잼은 문서의 모든 줄을 읽는 줄로 놓고 재는데(`#doc.pv-measure`), 잼이 붙잡는 덩어리는 재는 줄의 것뿐이다. 그래서 읽는 쪽 위의 다른 줄도 잼 동안 커졌다가 되돌아간다(쌓인 줄은 한 행 커질 수 있다). 앵커가 그 오감의 일부를 따라가, 핀 패널을 닫은 1440 그림 문서에서 이유 칸을 열 때와 닫을 때마다 쪽이 46px씩 내려갔고 휴대폰에서는 39px 내려갔다. 브라우저 핀치로 확대한 동안에는 PDF 영역이 페이지의 루트 스크롤러라, Chromium이 되돌림의 앵커 보정을 확대한 화면에 옮겨 줄을 그릴 때마다(저장, 판정 취소) 화면이 맨 위로 갔다(#320). 잼이 끝나면 배치를 한 번 갱신한 뒤 앵커를 돌려주므로, 그다음 앵커는 잼이 남긴 자리에서 잡는다. 잼 뒤에 실제로 바뀐 줄 높이는 `letLineBlocks`가 읽는 쪽을 제자리에 둔 채 풀어 준다. 붙잡은 덩어리는 쌓인 줄이 지키는 상태 행(`--pv-t-h`)을 다시 붙인 뒤에 푼다. 그 전에 풀면 그 행을 뗀 채로 보정한 뒤 행이 다시 붙어, 앵커를 잡지 않는 잼에서 읽는 쪽이 그 행만큼 내려갔다. 확대하지 않은 화면에서는 아무것도 바꾸지 않는다. 그 대신 잼이 키운 줄은 제 쪽 덩어리 안에서만 자란다. 잰 줄의 덩어리는 잼 동안 그려진 높이에 묶이고, 다음 덩어리까지의 간격도 제 바깥 여백으로 지킨다(`keepLineBlocks`). 그래서 그 아래의 쪽이 움직이지 않아 어느 엔진의 앵커도 따라갈 것이 없다. WebKit은 키움만 앵커로 따라가고 되돌림은 따라가지 않아, 휴대폰에서 키로 저장하면 쪽이 39px 밀렸다. 마지막 덩어리는 스크롤하는 문서의 끝까지 지킨다. 그 줄이 잼 동안 줄어 문서가 짧아지면 끝까지 내린 PDF 영역이 그만큼 되돌아가 그 자리에 남고, 마지막 그림과 낱말이 누르려던 손 밑에서 내려왔다. 잡아 둔 덩어리를 놓을 때는 읽는 선 아래의 쪽이 서 있던 자리를 손으로 지킨다(`letLineBlocks`, 그동안 PDF 영역의 앵커는 끈다). 읽는 쪽의 덩어리도 잡혀 있어 그 높이를 되돌리면 브라우저의 앵커가 멈추고, 그 순간 위쪽 줄들이 키를 바꾼 만큼 보이는 쪽이 밀렸다. 저장 뒤 창을 문턱 아래로 좁혔다가 곧 다시 넓히면 75쪽이 70쪽이 되었다. 잼이 끝난 뒤 실제로 바뀐 줄 높이는 전처럼 브라우저의 앵커가 받는다. 그만큼 PDF 영역을 스크롤해 메우는 방식은 쓰지 않는다. 그 스크롤이 목차·쪽 목록 이동의 부드러운 스크롤을 중간에 끊었고(4쪽에서 40쪽으로 가다 5쪽에 멈춤), 휴대폰에서 천천히 내리면 위 쪽이 다시 읽는 선 밑으로 와 읽는 쪽이 두 쪽 사이를 오가며 경계를 넘지 못했다.
- **화면에서 먼 줄은 브라우저가 건너뛴다.** PDF 영역의 화면에서 위나 아래로 화면 높이 하나보다 먼 줄은 배치도 그리기도 하지 않는다(`.pv-far`: `content-visibility: auto`, `sortFarLines`). 목록의 먼 카드와 같은 까닭이다(§목록 구획의 **화면에서 먼 카드는 브라우저가 건너뛴다**). PDF.js가 쪽을 처음 그릴 때마다 더하는 글꼴 하나마다 브라우저는 모든 글자를 다시 배치하고, 먼 카드를 건너뛴 뒤에는 줄이 그 배치의 절반을 넘었다(91쪽 그림 문서의 줄 88개). 건너뛰기는 줄의 규칙을 바꾸지 않는다. 건너뛰는 줄은 그려지는 높이 그대로 선다(`--pv-h`, `contain-intrinsic-block-size`. 줄에는 안쪽 여백도 테두리도 없어 그 상자가 곧 내용 상자다). 줄이 보이는 것이나 폭을 바꾸는 일은 모두 다시 맞추기(`fitPageLines`)를 거치고, `fitPageLines`은 재는 줄을 건너뛰었더라도 배치해 재고(`.pv-fitting`, `holdFarLines`) 잰 높이를 둔다(`letFarLinesGo`). 멀어지는 줄은 관찰자가 본 높이가 그보다 나중이면 그것을 둔다. 그래서 줄을 건너뛰거나 다시 그려도 쪽이 움직이지 않고 메우는 스크롤도 없으며, 모든 줄은 여전히 읽는 줄로 보고 잰다. 건너뛰기는 줄을 가둔다(paint containment). 가둔 줄은 그 안을 온 픽셀에 맞춰 그리고 줄 밖으로 나가는 것(초점 고리, 눌린 낱말의 설명, 이유 팝오버, 저장 칩)을 자른다. 그래서 화면 안과 그 가까이의 줄은 건너뛰지 않는다. 가까운지 먼지는 `IntersectionObserver`가 가르고, 기준은 PDF 영역이며 위아래로 그 높이만큼을 px로 더한다. 영역의 높이가 바뀌면 관찰자를 다시 만든다(`ResizeObserver`: 저장한 배율을 지키는 창 크기 변화처럼 줄을 다시 맞추지 않을 때도). 관찰자가 마지막에 무엇이라 했든, 읽는 줄(떠 있다), 초점이 있는 줄, 이유 팝오버나 저장 칩이 있는 줄, `fitPageLines`이 재고 있는 줄은 건너뛰지 않는다(`components.css`). 건너뛴 줄 안을 스크립트가 재면 그때 배치해 맞는 값을 주지만(Tab의 다음 자리 찾기), `innerText`는 비어 있다. `IntersectionObserver`가 없는 브라우저는 건너뛰지 않는다. 목차는 건너뛰지 않는다. 목차의 줄은 장·절 번호와 쪽 번호의 칸을 목록 전체가 함께 쓰는데(subgrid), 가둔 줄은 그 칸에서 빠져 보이는 줄의 칸 폭이 바뀌기 때문이다. 확인은 [`test_viewer_verdict_scroll.py`](../../src/limn/viewer/tests/test_viewer_verdict_scroll.py)의 `ManyLinesWhileThePdfScrolls`다. 60쪽 그림 문서에서 PDF 영역을 스크롤하며 PDF.js처럼 글꼴을 더할 때 한 번의 배치가 모든 줄을 그릴 때보다 줄이 가진 노드의 절반 넘게 작은지(Chrome 추적의 배치 객체 수), 처음부터 끝까지 내리며 화면 안의 줄과 읽는 줄을 건너뛰지 않고 모든 줄이 그려지는 높이로 서며 쪽이 움직이지 않는지, 먼 줄에 판정이 저장되거나 폭이 좁아져 쌓일 때 새 높이로 서고 화면에 들이면 새 내용인지, 초점이 있는 먼 줄은 그려지는지, 저장한 배율에서 창 높이만 줄어도 관찰자의 여백이 새 높이를 따르는지 본다.
- **`:has()`로 상자를 가르는 규칙은 그 안에서 꾸미는 것을 클래스로 부른다.** 판정 줄은 무엇이 들었는지에 따라 모양이 바뀌어 이런 규칙이 많다(`.pv:has(>.pv-t>.pv-arm)>.pv-t>:is(.pv-sep,.pv-st,…)`). 꾸미는 쪽을 `>*`나 `>:not(…)`처럼 이름 없이 적으면, 그런 줄이 하나도 없어도 Chromium은 문서 어디서든 글이 바뀔 때마다 모든 요소의 스타일을 다시 계산한다. 스크롤은 막대의 절 이름과 쪽 수를 바꾸므로 걸음마다 그 값을 치른다. 확인은 `ManyLinesWhileThePdfScrolls`의 `test_a_text_of_the_bar_restyles_fewer_elements_than_are_drawn`이다. 막대의 글이 바뀔 때 다시 계산하는 요소가 그려진 요소보다 적은지 본다(Chrome 추적의 스타일 계산이 센 요소 수).
- **`body`에는 늘 걸리는 `:has()`를 묻지 않는다.** Chromium은 `:has()` 규칙들이 꾸미는 것(버튼, 핀 번호, 카드의 요약)을 한 묶음으로 다루고, 묻는 요소 밑에서 무엇이든 바뀌면 그 밑의 묶음 전체를 다시 계산한다. `body`에 물으면 스크롤 한 걸음마다 모든 카드와 표시의 버튼을 다시 계산하므로 핀이 많을수록 스크롤이 끊긴다. 화면 전체의 상태는 스크립트가 `body`의 클래스나 `data-` 속성으로 적는다(나란히 보기의 방향 `data-split-way`, `applyOrientation`). 확인은 [`test_viewer_split.py`](../../src/limn/viewer/tests/test_viewer_split.py)의 `test_telling_the_launch_button_its_direction_restyles_no_card`이다.
- **누름 영역과 테두리.** 마우스에서는 낱말 버튼, `판정 취소`, 이전 판정 링크가 32px(`--control-h-md`)이고 `#N` 링크는 `::after`로 32×32px을 받는다. 28·24·14px였을 때 그림 위에 뜬 줄에서 맞히기 어려웠다. 낱말 사이는 8px이고, `confirm` 낱말(`삭제`)은 앞 낱말과 16px 떨어져 그 가운데에 1px 구분선(`--border-strong`)을 둔다. 터치에서는 36px로 그리고 `.hit`로 44px을 받으므로, 낱말 사이 8px에서 누름 영역이 맞닿지 않고 `confirm` 낱말 앞은 16px가 빈다(펼친 폴더블에서 `보류`와 `삭제`의 영역이 거의 맞닿았다). 쪽 판정은 테두리 하나로 묶고 글자 색의 55%를 써서 안팎 바탕과 3:1 이상 대비를 유지한다. 마우스를 올리거나 터치로 누를 때, 선택하거나 삭제 확인을 기다릴 때도 배경색은 공통 테두리 안쪽에서 2px 띄워 그린다. 버튼의 누름 영역과 키보드 초점선은 그대로 둔다. 선택한 항목은 체크와 배경색으로, 두 번 눌러야 하는 항목은 구분선과 위험 색 글자로 구별한다. 작성 패널의 판정 줄은 다른 컨트롤과 같은 `--input` 테두리 그대로다. 확정을 기다리는 낱말(`삭제 확정`)은 위험 색을 글자 색 쪽으로 20% 섞은 글자를 위험 색 8% 바탕 위에 쓰고, 기다리는 시간을 말하는 글(`4초 안에 한 번 더 누르면 저장`, `.pv-arm`)도 같은 글자색이다(밝게 6.3·5.8:1. 3.6·4.2:1이었다). 쪽 아래 줄에는 그동안 판정(`판정 #4 채택`)과 그 글만 남는다. 처리 상태, 만든 사람과 시각, 이유, `이유 추가`, `판정 취소`, 이전 판정 링크는 두 번째 누름과 상관없으므로 비키고(거기 있던 초점은 그 줄의 앞 컨트롤로 간다), 그 글은 그래도 폭이 모자랄 때만 잘린다. 이유와 링크를 자투리로 남기면 좁은 행에서 그 글과 맞붙었다. 판정 패널에서는 이유와 링크가 제 행을 가지므로 그대로 있다. 저장한 이유를 고치는 버튼은 글만 말줄임으로 자르고 그 뒤 연필은 늘 보인다. `판정 취소`는 앞의 이유 버튼과 16px 이상 떨어지고, 팝오버의 [지우기]는 [접기]·[닫기]와 16px 떨어져 그 가운데에 구분선을 둔다(3–4px였다). 팝오버의 이유 칸 테두리도 글자 색의 55%다(밝게 4.4, 어둡게 6.0:1. `--input`은 1.5:1이었다). 터치의 `#N`과 상태 줄의 [되돌리기]·[x]는 왼쪽 끝, 가운데, 오른쪽 끝 어디서 재도 44px을 받는다. 줄 끝의 [x]는 누름 영역을 오른쪽으로만 넓힌다(가운데로 두면 [되돌리기]의 오른쪽 6px을 가져갔다). 상태 줄 버튼의 누름 영역은 1px 테두리까지 덮는다.
- **키.** 판정 줄이 있는 문서에서 키 `1`–`5`는 읽는 자리(구획 띠와 쪽 수가 가리키는 쪽, PDF 영역 위끝에서 `readingDepth` 아래)의 쪽 줄에서 낱말 파일 순서의 낱말을 누른다(`verdictKey`). 읽는 선은 정확하다. 쪽의 끝이 선보다 조금이라도 아래면 그 쪽이다(`topAnchor`의 1px 여유는 위끝에만 둔다). 문서 맨 끝에서 선이 마지막 쪽을 지나면 그 마지막 쪽이다(`readingSpot`). 그 쪽은 키를 누른 순간의 배치에서 읽는다(`pageUnderReadingLine`). 스크롤 뒤 다음 프레임 전에 누른 키가 앞 쪽에 가서 그 쪽의 확정 대기 낱말을 확정하면 안 되기 때문이다. 화면의 읽는 쪽 표시는 스크롤과 배율 변경 뒤 다음 프레임에 이 쪽을 따라간다(`stickSoon`, `sizeLinesAtScale`). 문서 맨 위에서는 축소해도 스크롤이 생기지 않는다. 그래서 스크롤에만 맞추면 화면은 1쪽을 읽는 쪽으로 표시한 채 키가 2쪽에 저장했고, 커진 배율에서 떠야 할 줄이 다음 누름의 초점에서야 떠 낱말이 포인터 밑에서 24px 올라갔다. 버튼을 누른 것과 같다: `confirm` 낱말은 첫 키에 `<낱말> 확정`으로 바뀌고 같은 쪽·문서·빌드에서 한 번 더 누르면 저장한다(`verdictPress`). 키로 확정을 기다리는 낱말은 읽는 쪽이 바뀌면 풀린다(`stickReadingLine`). 판정을 받지 않는 쪽에서 누른 키는 아무것도 저장하지 않고 상태 줄에 `이 쪽은 판정을 받지 않습니다`를 잠깐 알린다. 지금 판정의 낱말 키는 버튼처럼 그 판정을 거둔다(**켜고 끄기**). 글 칸에 초점이 있을 때(이유 칸도: 그 숫자는 늘 글이다, 아래 **판정과 함께 이유**), 대화상자·쪽 목록·문서 팝오버가 열렸을 때, 작성 중일 때, 변경 보기에서, Ctrl·Alt·Meta와 함께일 때(Alt+숫자는 문서 전환)는 받지 않는다. 판정 버튼에는 낱말만 적고 키가 닿는 줄에만 단축키 정보(`data-kn`)를 붙인다. `aria-keyshortcuts`와 설명(`… · 단축키 1`, `confirm` 낱말은 `단축키 3 (두 번)`)이 함께 말하고, 도움말의 단축키 표에도 있다. 읽는 자리가 판정 없는 쪽이거나 작성 중이거나 글 칸에 초점이 있으면(그 칸의 숫자는 글이다) 어느 줄에도 키를 달지 않는다(`keyedPageFor`). 쪽들이 점프로 미끄러지는 동안(모든 점프는 `glideTo`·`glideInto`로 시작해 첫 스크롤 전 눌린 키부터 세고, 바로 전의 휠이나 그 스크롤의 끝이 점프를 사람의 스크롤로 만들지 않는다. 끝은 도착한 자리에서다, `JUMP_TARGET`. 목차, 쪽 목록, 카드 [보기]의 부드러운 스크롤: 사람의 휠·터치·누름·스크롤 키 없이 시작한 스크롤이 `scrollend`까지, `isAutoScrolling`. 스크롤 키는 쪽을 움직이는 자리, 즉 PDF 영역과 그 안의 컨트롤이나 아무 데도 아닌 곳에서 누른 것만 센다. 글 칸의 키와 버튼의 Space는 세지 않는다. 그 키가 칸을 벗어나 쪽을 움직이지 않게 하는 것은 `fieldScrollKey`다(§키와 초점). 목차 찾기 칸에서 ↓로 결과에 가서 친 Enter의 점프를 사람의 스크롤로 여겨, 미끄러지는 동안의 숫자가 지나가는 쪽에 저장됐다)에는 키와 Enter를 받지 않고 상태 줄에 `쪽으로 가는 중이라 판정 키를 받지 않았습니다`를 알린다. 점프가 미끄러지는 동안 PDF 영역은 스크롤 앵커를 잡지 않는다(`#left.pv-glide`, `setJumpTarget`). 지나가는 쪽마다 읽는 줄이 바뀌며 줄을 다시 그리는데, WebKit은 그때의 앵커 보정 하나로 부드러운 스크롤을 끝내 버려 휴대폰의 먼 점프가 목표에 닿기 전에 멈췄다(105쪽 그림 문서에서 105쪽으로 가는 점프가 89쪽에서 멈춤, #343). 점프의 자리는 시작할 때 정해지고 가는 동안 그 위의 무엇도 크기가 바뀌지 않으므로, 그동안 앵커가 지킬 것이 없다. 점프가 제자리에 닿거나 사람이 쪽을 잡으면 앵커는 돌아온다. 그동안 읽는 자리의 쪽은 지나가는 쪽이라, 64쪽으로 가는 목차 점프 중의 키가 12쪽에 보류를 저장했다. 사람이 하는 스크롤과 한 번에 끝나는 점프는 그대로 받는다. 초점이 있던 이유 칸이 그 판정이 다른 곳에서 거둬져 사라진 뒤에는, 다음 누름(포인터나 Esc)까지 숫자를 판정 키로 받지 않는다(`isKeyGuarded`). 사람은 글을 치던 중이다. PDF 영역에서 Tab을 누르면 읽는 쪽 줄의 첫 컨트롤로 간다. 쪽이나 그 옆 여백을 눌러 초점이 아무 데도 없을 때도 같다(`PRESSED_ON_PAGES`: 그 누름 뒤 Chromium의 Tab이 다시 그린 캔버스 자리에서 시작해 첫 쪽의 줄로 갔다). 읽는 쪽에 줄이 없거나(그림 문서의 목록 쪽처럼 판정을 받지 않는 쪽) 줄에 멈출 컨트롤이 없으면 쪽을 움직이지 않는다. 휴대폰처럼 쪽 앞에 그려진 칸이 없는 화면에서 아무 데도 초점이 없을 때(처음 연 화면)의 Tab도 같다. 그 쪽부터 문서 순서의 다음 칸(마크 배지, 다음 쪽의 줄)이 PDF 영역 안에 다 보이고 그 위 어디에도 덮인 것이 없으면(가운데와 네 모서리 안쪽 4px를 짚어 본다) 그리로 가고(거기서 누른 Shift+Tab은 읽는 줄의 첫 칸에서처럼 들어온 곳으로 나간다, `STOP_IN_VIEW`), 아니면 쪽 바로 뒤의 첫 칸(`findEdgeStop`, 상태 줄의 동작이나 패널 폭 손잡이)으로 간다(`findStopInView`). 문서 순서에 맡기면 91쪽 그림 문서의 1쪽에서 4쪽 줄로 가며 쪽이 스크롤됐다(처음 연 화면에서도). 읽는 쪽이 바뀌었는데 초점이 떠난 쪽 줄의 컨트롤(PageDown 뒤 아직 보이는 앞 쪽의 낱말)이나 화면 밖으로 나간 다른 쪽 줄의 컨트롤(저장한 이유의 연필, 낱말)에 남아 있으면 초점을 PDF 영역으로 옮긴다(`moveFocusOffPage`). 보이는 다른 쪽 줄로 일부러 옮긴 초점은 그대로다. 그 사이에 눌린 Enter·Space도 떠난 쪽이나 화면 밖의 쪽에서 작동하지 않는다(`stopOffPageKey`): Enter는 읽는 쪽의 이유로 가고, Space는 `보이지 않는 쪽의 단추라 누르지 않았습니다 — 읽는 쪽에서 다시 누릅니다`만 말한다. 전에는 휠로 다음 쪽에 와서 친 이유가 화면 밖 앞 쪽의 메모에 붙었다. PDF 영역 밖(목차 항목, 쪽 목록·구획 띠의 버튼, 문서 탭, 카드)에서 누른 숫자 키는 초점을 곧바로 PDF 영역으로 옮긴다. 저장 중에 친 Enter가 그 컨트롤을 다시 누르지 않고 이유를 열게 하려는 것이고, 저장이 끝나면 초점은 줄의 `Enter 이유 쓰기`로 간다. PDF 영역(`#left`)은 이름이 있는 영역(`role="region"`, `PDF 쪽`)이라 그동안 낭독기는 그 이름을 말한다. 역할도 이름도 없으면 쪽마다의 글을 이어 붙여 읽기 시작했다. 숫자 키로 지금 판정을 거두면 초점은 어디에 있었든(목차, 구획 띠) 그 줄의 [되돌리기]에 간다. 목차에 남았던 초점에서는 Enter가 목차를 다시 눌렀다. 목차, 구획 띠, 패널처럼 쪽 밖에서 Tab(패널에서는 Shift+Tab)으로 쪽에 들어와도 읽는 쪽 줄로 간다. 문서의 다음 칸인 첫 쪽(또는 끝 쪽)의 줄로 가면 문서가 그리로 스크롤됐다. 문서의 첫 줄로 가면 문서가 그리로 수만 px 스크롤했다. 가로채는 것은 쪽의 경계를 넘는 Tab뿐이다. PDF 영역 바로 앞의 마지막 칸(보이면 구획 띠의 쪽 버튼)에서 누른 Tab과 바로 뒤의 첫 칸(패널)에서 누른 Shift+Tab이다. 그 칸은 PDF 영역에서 바깥으로 요소를 하나씩 걸어 찾고, 그리지 않는 부분은 통째로 건넌다(`findEdgeStop`). 쪽 밖의 Tab마다 문서의 모든 컨트롤을 훑으면 쪽 수만큼 느려진다. 나오는 길은 들어온 길이다. 읽는 쪽의 첫 칸에서 Shift+Tab을 누르면 쪽은 움직이지 않고 초점이 들어온 곳으로 돌아간다(`CAME_FROM`). 첫 칸은 줄의 첫 컨트롤이고, 그 쪽에 핀 마크가 있으면 첫 마크의 배지다(줄에서 Shift+Tab을 누르면 문서 순서대로 그 쪽의 배지를 먼저 지난다). 들어온 곳은 Tab을 누른 칸이나 숫자 키를 누른 목차 항목·문서 탭이고, 초점이 쪽 밖으로 나가거나 문서·빌드가 바뀌면 잊는다. 그곳이 이제 Tab 칸이 아니거나 쪽보다 뒤(패널의 카드)이면 쪽 바로 앞의 칸(구획 띠의 쪽 버튼)으로 간다. 휴대폰처럼 쪽 앞에 그려진 칸이 없으면(탐색 줄·목차·구획 띠가 없다) 시트 위 도구 줄에서 들어온 곳으로, 아니면 위치 버튼(`#btn-pos`)으로 간다(`findOutStop`). 카드로는 줄의 `#N`에서 Enter로 돌아간다. 문서 순서의 앞 칸은 앞 쪽의 줄이라, Shift+Tab마다 문서가 한 쪽씩 올라가 목차에 닿지 못했다. 앞 쪽들의 줄로는 PageUp으로 읽는 쪽을 옮겨 간다. 이유 팝오버가 열린 줄은 Tab을 그 줄 안에서 돌린다(아래 **초점과 설명**).
- **실패는 누른 줄에.** 쪽 줄의 저장이 실패하면 상태 줄과 함께 그 줄에 `판정 저장 실패 — <까닭>`을 적는다(`LINE_SAVE_ERROR`, `.pv-err`). 그 글이 들어오고 나갈 때 낱말은 어느 줄에서도 움직이지 않는다. 같은 자리의 다음 누름이 다시 저장하기 때문이다. 글의 행까지 PDF 영역 안에 들어가는 줄은 낱말 아래에 적는다(쌓인 줄은 이름과 상태 글보다 앞에). 떠 있는 줄처럼 아래에 자리가 없으면 낱말 위에 적고 줄의 윗변을 그 행만큼 올린다(`placeSaveError`, `.pv-err-up`, `--pv-err-up`). 떠 있는 줄은 바닥에 붙어 위로 자라므로, 낱말 아래에 적으면 다시 누르려는 낱말이 손가락 밑에서 그 행만큼 올라갔다. 어느 쪽인지는 글이 낱말 아래에 있을 때의 줄 끝으로 정한다. 지금 선 쪽으로 정하면 그릴 때마다 위아래를 오간다. 글이 사라진 줄은 배치를 읽기 전에 윗변을 되돌린다(`settleSaveError`). 늦으면 그 사이 짧아진 문서의 끝에서 PDF 영역이 그 행만큼 되돌아갔다. 그 줄을 다시 누르거나 다른 문서·빌드가 되면 지운다. 상태 줄은 결과를 앞에 둔다: `판정 저장 실패 · <까닭> — <대상>`. 접힌 상태 줄은 ` — ` 앞만 보이기 때문이다. 판정 저장의 두 요청(쪽의 위치, 핀)은 작성 패널의 같은 요청만큼만 답을 기다리고(`API_WAIT.PICK`·`SAVE`), 그 안에 오지 않으면 답을 잃은 것으로 본다. 끝을 두지 않으면 답이 없는 동안 줄이 `저장 중…`에 머물고 그동안의 누름도 묶인다. 판정 저장의 답을 잃으면 작성 패널의 핀처럼 보낸 키로만 저장 여부를 확인한다(`lookupPinSave`, §알림 자리). 같은 쪽에 같은 판정이 있어도 그 핀을 [되돌리기] 대상으로 삼지 않는다. 조회로도 저장 여부를 확인하지 못하거나 저장 뒤 목록을 읽지 못하면 같은 문서를 보고 있는 동안 같은 빌드의 같은 쪽에서 같은 판정을 다시 보낼 때 그 저장 시도의 키를 쓴다. 같은 방문에서 저장 중에 같은 판정을 눌러 받아 둔 경우도 그 시도의 키를 쓴다. 다시 누른 순간 이미 다른 낱말의 더 새 판정이 보였다면 예외가 있다. 핀 목록과 휴지통을 모두 읽어 앞선 저장을 확인하고, 쪽의 위치를 확인한 뒤 쓰기 직전 뷰어의 목록에 두 핀이 모두 있고 휴지통에 없으며 누를 때 본 판정이 여전히 지금 판정이면 새 키로 한 번 저장한다. 누를 때 휴지통에서 본 앞선 핀이 그 더 새 판정 아래로 되살아난 경우도 같다. 쓰기 직전 확인에 실패하거나, 누를 때 몰랐던 삭제가 드러나거나, 쪽의 위치를 확인하는 사이 또 다른 판정이 지금 판정이 되면 새로 저장하지 않고 쪽 줄과 상태 줄에 저장 실패를 알린다. 재요청이 `429` 같은 `4xx`로 거절돼도 첫 요청은 들어갔을 수 있으므로 키를 지킨다. 첫 요청에서 거절을 확인했거나 다른 판정을 보내거나 목록에 그 쪽의 새 판정이 보이면 키를 버린다. 그 새 판정이 내가 남긴 같은 낱말이면 실패라고 한 저장이 들어간 것이므로 쪽 줄과 상태 줄의 실패도 거둔다(`showsSavedVerdict`). 답을 기다리는 사이 목록이 먼저 보였으면 실패를 말하지 않는다. 두 경우 모두 그 줄의 이유는 답을 받은 저장에서처럼 새 판정으로 간다(`moveReasonOnto`, 아래 **판정을 바꾸면 초안이 따라간다**). 키로 한 저장이면 초점도 `Enter 이유 쓰기`로 간다. 눌린 낱말에 남으면 다음 Enter가 방금 저장된 판정을 거둔다. 그때 쓰던 이유는 저장이 답한 때처럼 그 판정으로 이어진다(열린 팝오버는 그 판정에 묶이고, 옮겨 간 팝오버의 글은 그 판정의 메모로 쓴다). 실패를 이미 말했으면 이유를 초안으로 남겼다는 상태 줄의 글도 함께 거두고, 초안은 그 줄의 `초안 있음`으로 남는다. `판정 #N 채택` 곁에 저장 실패가 남아 있으면 다시 누르게 되고, 그 누름은 저장된 판정을 취소한다.
- **재응답으로 돌아온 판정.** 저장을 다시 보내거나 `replay_only`로 물어 `replay: true`를 받으면 핀 목록과 휴지통을 다시 읽는다. 그 결과가 뷰어에 반영되고 같은 번호의 핀이 목록에 있으며 휴지통에 없을 때만 저장 성공과 [되돌리기]를 알리고 그 판정에 이유를 잇는다. 더 새 요청이 앞질렀으면 서버에서 읽어 반영한 최신 목록과 휴지통으로 확인할 수 있다. 캐시는 오프라인 표시에는 쓰되 저장 성공이나 새 저장의 근거로 삼지 않는다. 서버에서 어느 한쪽이라도 읽지 못했거나 번호를 확인할 수 없으면 저장 실패를 알린다. 누른 뒤에 그 핀이 휴지통에 간 것을 처음 확인했을 때도 저장 실패를 알린다. 저장 중 받아 둔 누름에도 누른 순간의 휴지통을 기준으로 삼는다. 사람이 같은 판정을 다시 누르면, 누른 순간에 이미 휴지통에서 본 번호가 재응답으로 돌아오고 새로 읽은 결과에서 그 번호가 휴지통에만 있을 때 새 키로 한 번 저장한다. 이 키는 그 새 저장 시도에 묶인다. 줄에 전에 보이던 판정이 그사이 삭제됐더라도, 새 시도의 저장 답과 조회를 모두 잃거나 저장 뒤 목록을 읽지 못하면 다음 재시도에 새 시도의 키를 쓴다. 두 읽기 사이에 삭제되면 같은 핀이 목록과 휴지통에 모두 보일 수 있다. 이 핀은 판정 순서에서 빼고(`verdictOrder`), [판정 취소]와 저장의 [되돌리기]를 보이지 않으며 그 자리에서 새 핀도 쓰지 않는다.
- **켜고 끄기.** 쪽 줄의 낱말은 켜고 끄는 버튼이다(`aria-pressed`). 지금 판정의 낱말이 눌려 있고(채워진 버튼: 보통 낱말은 강조 색, `confirm` 낱말은 위험 색, 낱말 앞에 선택 체크), 다른 낱말은 눌려 있지 않다. 눌린 낱말은 무엇을 하는지 한 줄로 말한다: `지금 삭제 판정 · 다시 누르면 판정 취소`(남의 판정·처리된 판정은 `… 그대로 둡니다`, `pressedWordHint`). 이 글은 늘 그 버튼의 설명이고(`aria-describedby`), 화면에는 낱말 묶음 위에 띄운다(줄의 흐름 밖이라 줄 높이는 그대로다). 눌린 낱말에 마우스를 올리거나 키보드 초점이 있을 때, 그리고 그 낱말을 누른 뒤 4초 동안(`.pv-onshow`, 터치 포함: 누름으로 판정이 되었을 때와, 거둘 수 없는 판정이라 그대로 두었을 때) 보인다. 저장 칩이나 팝오버가 서 있으면 설명 상자가 없고 터치에는 hover가 없어, 다시 누르면 거둔다는 것을 그것 없이 알게 하려는 것이다. 쌓인 줄에서는 이 글이 눌린 낱말 바로 위에 서고(`--pv-on-at`) 줄의 폭 안에서 행을 바꾼다. 줄 끝에 맞춰 서면 맨 끝 낱말(`삭제`)의 말로 읽혔다. 거기서는 이 글이 그림 아래끝을 덮으므로, 터치에서는 같은 일을 하는 [판정 취소]가 그 줄에 보이는 동안 띄우지 않는다. 확정 낱말이 두 번째 누름을 기다리는 동안에도 비킨다. `삭제 확정` 위에 선 '다시 누르면 판정 취소'는 그 낱말의 말로 읽혔다. 이름은 상태와 관계없이 `채택 판정 — 3쪽`이고 상태는 `aria-pressed`가 말한다. 규칙은 셋이다. ① 눌리지 않은 낱말을 누르면 그 판정을 저장한다(새 핀, `confirm` 낱말은 두 번째 누름에). 그 낱말이 새 지금 판정이 되고 앞의 판정은 `이전 판정`이 된다. ② 눌린 낱말이 내가 찍은 열린 판정이면 다시 누를 때 그 판정을 거둔다. `판정 취소`와 같은 길이고 같은 [되돌리기]가 붙는다(`pressPageVerdict` → `cancelVerdictPin`). `confirm` 낱말도 한 번에 거둔다. 거두는 쪽은 되돌릴 수 있기 때문이다. ③ 지금 판정의 낱말을 눌러 같은 낱말의 핀을 하나 더 만드는 일은 없다. 다른 사람의 판정이나 처리된 판정(검토 대기·처리됨, [확인]이 되돌리기를 기다리는 판정)도 눌려 있지만 누르면 그대로 두고 상태 줄이 까닭을 말한다(`지금 판정 #4 채택 그대로 · 다른 사람의 판정은 여기서 거두지 않습니다`, 처리된 판정은 `처리된 판정은 카드의 [지우기]로 거둡니다`). 키 `1`–`5`도 같다. 거둔 뒤 그 쪽의 같은 낱말은 0.8초 동안 기다린다(`TAKEN_BACK_HOLD`, `aria-disabled`). 같은 낱말의 앞선 판정이 바로 지금 판정이 되어 눌린 채로 서므로, 두 번 누르기가 판정 둘을 거두거나 거둔 판정을 다시 저장하지 않게 하려는 것이다. 방금 저장한 낱말도 저장이 끝난 뒤 0.8초 동안 다시 누름을 받지 않는다(`JUST_SAVED`). 저장의 답이 첫 누름 바로 뒤에 와서, 그다음에 닿은 두 번째 누름이 방금 저장한 판정을 거두고 `판정 없음`을 남겼다. 그 누름은 다른 낱말이 기다리던 확정만 푼다. [판정 취소]와 저장 칩의 [되돌리기]는 저장 직후에도 바로 받는다. 누를 때마다 새 핀이면 같은 낱말을 다시 누를 때 같은 판정이 하나 더 생기고, 그 뒤 `판정 취소` 한 번이 앞의 같은 판정을 다시 세워 취소가 안 된 것처럼 보인다. 작성 패널의 판정 줄은 켜고 끄지 않는다(선택과 메모를 저장하는 버튼이다).
- **저장 중의 누름.** 쪽 줄의 저장이 도는 동안 그 줄은 무엇을 저장하는지 말하고(`· 보류 저장 중…`, `.pv-busy`) 그 낱말을 눌린 모양으로 보인다. 그동안의 누름은 버리지 않는다. 마지막 누름 하나를 받아 두었다가(`NEXT_PRESS`, 눌린 모양도 그 낱말로 옮긴다) 저장이 끝나면 적용한다. 저장 중 상태와 받아 둔 누름은 문서와 쪽으로 묶는다(`pageLineSlot`). 한 문서의 저장이 도는 동안 다른 문서의 같은 쪽 번호 줄은 따로 저장하고, 앞 문서의 저장이 끝나도 그 누름을 지우지 않는다. 저장은 누른 때의 문서·빌드·쪽 크기로 한다(`pageSaveContext`). 그래서 누른 뒤 다른 문서로 가도 그 저장은 끝까지 가고(되돌리기는 상태 줄에 온다), 그동안 받아 둔 누름도 그 문서에 적용한다. 다른 문서로 갔다 돌아와도 같다. 받아 둔 누름을 말없이 버리지 않는다. 저장 중에 같은 낱말을 다시 눌렀는데 첫 저장 결과를 확인할 수 없으면 그사이 다른 문서로 옮겼어도 처음 키로 다시 보낸다. 그때 그 낱말이 이미 지금 판정이면 아무것도 하지 않는다. 그동안은 켜고 끄지 않는다. 저장 중인 낱말은 화면 낭독기에 설명을 주지 않고(빈 `aria-description`), 저장은 줄의 상태 글(`.pv-busy`, `role=status`)이 한 번 말한다. 설명 상자의 글(`이 판정을 저장하는 중입니다`)은 그대로다. 클릭은 낱말을 누르면서 초점도 준다. 그 순간 설명이 저장 중으로 바뀌면 화면 낭독기가 초점에서 한 번, 바뀜으로 또 한 번 읽었다. Orca는 `이 판정을 저장하는 중입니다 · 단축키 2`를 26ms 사이로 두 번 읽었다(`SavingWordSaid`). 그래서 줄은 언제나 마지막으로 누른 낱말에서 끝난다. 그동안의 누름을 버리면 빠르게 누른 채택 → 보류 → 채택이 핀 둘과 지금 판정 보류로 끝나, 마지막에 누른 것과 다르다. `confirm` 낱말은 그동안에도 두 번 누른다.

  대기하던 [채택]이 쪽의 위치를 찾는 동안, 서버에서 확인한 다른 판정이나 `판정 없음`이 쪽 줄에 표시될 수 있다.
  그 상태를 보고 [채택]을 다시 누르면, 위치를 찾은 뒤 마지막에 누른 선택이 여전히 유효한지 확인해 한 번 저장할 수 있다.
  조회에 실패한 상태에서는 새로 저장할 수 없다. 이후 새 상태를 서버에서 확인한 뒤 다시 누르면 그 선택을 별도로 확인한다.
  같은 상태나 서버에서 확인하지 못한 상태에서 다시 누르면 기존 확인 절차를 거친다.
  다시 누른 뒤 처음 확인한 판정 취소나 새 판정에도 그 절차를 적용한다.
  확인을 거쳐야 하는 저장이 `429`로 거절되면, 상태가 그대로이거나 확인되지 않은 동안 같은 낱말을 누른 것은 같은 실패로 처리하며 다시 쓰지 않는다.
  서버에서 확인한 다른 판정이나 `판정 없음`이 보인 뒤 같은 낱말을 누르면 그 선택을 별도로 확인한다.
  같은 번호의 핀을 되살렸다가 다시 거두면 `rev`가 올라가므로 새 판정 취소로 본다.
- **판정과 함께 이유.** 쪽 줄에서 저장하면 판정 핀은 지금처럼 바로 저장되고(되돌리기도 그대로), 그 판정의 이유를 줄 위의 작은 팝오버에 쓴다(`REASON_SESSION`, `.pv-pop`, [`js/verdict/flow-reason.ts`](../../src/limn/viewer/js/verdict/flow-reason.ts)). 팝오버는 줄 안에 있지만 줄 위로 띄운다. 그래서 그림을 밀어 내리거나 떠 있는 줄을 높이지 않는다(줄 아래 한 행에 칸을 열면 떠 있는 줄이 그만큼 그림을 덮는다). 팝오버가 덮는 쪽 끝은 스크롤로 비킬 수 있다. 팝오버가 쪽 줄 위에 열려 있는 동안 그 쪽 덩어리는 줄 아래에 팝오버가 제자리 줄 위에서 쪽을 덮는 높이만큼 여백을 두고(`placePopoverRoom`, `.pv-roomy`, `--pv-room`), 줄의 윗변은 열릴 때 서 있던 자리에 붙는다(`--pv-hold`, sticky). 그래서 더 내리면 줄과 팝오버는 그 자리에 머물고 쪽 끝이 그 여백만큼 팝오버 밑에서 올라온 뒤에야 쪽과 함께 간다. 그림 문서는 그림 바로 아래에 캡션이 있고 저자는 캡션을 읽으며 이유를 쓰는데, 여백이 없으면 줄이 쪽 아래 제자리에 내려앉을 때 팝오버도 함께 올라와 어떤 스크롤에서도 캡션의 끝줄을 덮었기 때문이다. 여백은 줄 뒤의 빈 상자이고 음수 여백으로 제 높이를 되돌린다. 그래서 어느 쪽도 흐름에서 움직이지 않고, 열 때와 닫을 때 아무것도 움직이지 않는다. 스크롤 보정은 없다. 줄은 제자리보다 낮게만 서고 높게 서지 않는다. 다시 올리면 줄은 예전처럼 쪽과 함께 내려가고, 그렇게 제자리에 선 더 낮은 자리(또는 떠 있는 자리)가 새로 붙는 자리가 된다. 칸이 초점을 받으며 줄이 줄어들어 쪽이 움직인 휴대폰에서도 그래서 여백이 줄 아래에 그대로 있다. 제자리보다 낮게 선 줄은 틈과 다음 쪽의 윗부분 위에 떠 있으므로 떠 있는 줄의 모양(`.stuck`)이다. 그동안 다음 쪽의 윗부분을 가릴 수 있는 것은 감수한다. 다음 쪽의 머리 위에 걸친 동안(`.pv-over`, `reachesNextPage`)은 윗변처럼 아랫변에도 1px 구분선(`--border-strong`)과 옅은 그림자를 둔다. 윗변에만 있으면 회색 띠가 다음 쪽 머리의 일부로 읽혔기 때문이다. 제자리에 섰거나 제 쪽 위에 떠 있을 때는 아랫변이 없다. 붙는 자리는 떠 있는 자리보다 낮지 않다. sticky의 `top`은 `bottom`을 이겨서, 키보드가 떠 있는 자리를 올렸을 때 줄이 키보드 밑에 남기 때문이다. 그렇게 줄이 올라가면 같은 프레임에 팝오버를 놓을 쪽(위·아래)과 높이를 다시 고른다(`placePopover`). 올라가기 전의 자리로 고르면 팝오버가 PDF 영역 위로 넘어갔다. 팝오버가 커지거나 줄이 돌아가는 길에 이유를 다시 열면 여백도 커지고, 열려 있는 동안 줄지 않는다. 커지기 전에 줄을 지금 선 자리에 붙인다. 붙는 자리가 그보다 아래에 남아 있으면, 글을 치거나 이유를 다시 여는 사이에 낱말이 늘어난 여백만큼 내려갔다. 닫을 때 줄이 제자리보다 낮게 서 있으면 그 자리에 그대로 둔다. 곧바로 올리면 [저장]을 두 번 누르는 손 밑에 낱말이 온다. 그 뒤로는 쪽이 어느 쪽으로든 1px 움직일 때마다 낮게 선 만큼을 2px씩 줄여(`ROOM_LET_GO`) 줄을 제 쪽으로 돌려보낸다. 여백을 그대로 두었을 때는 이유를 쓰고 다음 그림으로 내려가는 내내 낱말이 제 그림에서 100px 넘게 떨어져 다음 그림 위에 서 있었다. 줄이 제자리에 서거나 화면 밖으로 나가면 여백을 거둔다. 판정 패널(§판정 패널)의 팝오버는 패널 안의 흐름에 있어 쪽을 덮지 않으므로 여백을 두지 않고, 줄이 패널로 옮겨 가면 그 쪽 덩어리의 여백도 거둔다. 쪽 옆의 덩어리는 격자라 빈 상자가 칸 하나가 되기 때문이다. 줄의 시작에서 줄 폭과 약 마흔 글자 가운데 좁은 폭이다. 어떤 저장도 팝오버를 스스로 열지 않는다. 클릭·탭이면 줄이 `이유 추가`를 보인다(휴대폰 키보드를 스스로 올리지 않고, 빈 칸을 펼쳐 두지 않는다). 키로 누른 저장(숫자 키, 버튼의 Enter·Space)이면 키가 닿는 그 줄이 `Enter 이유 쓰기`를 보이고(`aria-keyshortcuts="Enter"`), 초점이 그리로 간다(눌린 낱말의 Enter는 판정을 거두기 때문이다). 그 자리나 PDF 영역·쪽에서 누른 Enter가 읽는 쪽의 내 열린 지금 판정의 팝오버를 열고 칸에 초점을 준다(`openReasonOnEnter`). 다른 컨트롤의 Enter는 그 컨트롤의 것이다. 열리기 전에는 `1`–`5`가 여전히 그 줄의 판정 키라 키 1 뒤 2는 보류다. 열린 뒤에는 칸에 치는 숫자가 모두 글이다. 데이터 그림의 이유는 `12월 값이 튐`, `33개 건물에서 손해`처럼 숫자로 시작하는 일이 많고, 저장 직후 열린 칸의 숫자를 판정 키로 받으면 판정이 바뀌고 친 글을 잃었다. `이유 추가`는 내가 찍은 열린 지금 판정에 이유가 없는 모든 줄에 있다. 읽는 쪽의 줄에만 두면 스크롤로 읽는 쪽이 바뀔 때마다 버튼이 생기고 사라지며, 그 뒤의 `판정 취소`가 옆으로 옮겨 갔다. 팝오버는 칸과 한 행이다. 그 행은 누구의 이유인지(`판정 #16 보류 이유`), 초안의 상태(`저장 안 됨`은 경고 색, 쓴 이유와 같으면 체크 표시와 `저장됨`, 쓰는 동안 `저장 중…`, 마지막 쓰기나 [지우기]가 실패했으면 다음 것을 보낼 때까지 위험 색의 `저장 실패 · <까닭>`·`지우기 실패 · <까닭>`), 키(마우스 화면만: 빈 칸이면 `Enter 저장 · Esc 닫기`, 글이 있으면 `Enter 저장`. 이 줄은 늘 있어 `aria-describedby`가 빈 곳을 가리키지 않는다), [지우기](저장한 이유가 있을 때) [접기](초안이 있고 쓰는 중이 아닐 때) [닫기] [저장]이다. 팝오버는 이름이 붙은 비모달 묶음이다(`role=group`, 제목 행이 이름이다). 초점이 팝오버 안에 있는 동안은 열려 있다(칸에서 Tab으로 버튼에 가도). Tab은 팝오버와 그 줄 안을 돈다. 마지막 컨트롤 다음은 줄의 첫 컨트롤, 첫 컨트롤의 Shift+Tab은 줄의 마지막 낱말이다. DOM의 다음 자리는 다음 쪽의 줄이라, 그리로 간 초점이 읽는 쪽을 바꿔 팝오버를 닫고 고치던 글을 저장했다. 일부러 닫으면(Esc, Enter, [닫기], [지우기], [접기]) 초점이 같은 쪽 줄에 남는다(`focusLine`). 줄의 이유 컨트롤(`초안 있음`, 그것이 없으면 저장한 이유나 `이유 추가`·`Enter 이유 쓰기`. `reasonControl`), 그것도 없으면 눌린 낱말, 그것도 없으면 첫 낱말이다. PDF 영역으로 보내면 다음 Tab이 문서의 첫 줄로 가 수만 px을 스크롤했다. 떠 있는 줄이 이유 컨트롤을 바닥 밑에 둔 동안에만 초점은 PDF 영역으로 간다(`searchToPage`). 거기서도 Enter가 읽는 쪽의 이유를 다시 연다. 눌린 낱말로 보내면 그 Enter가 판정을 거둔다. [접기]는 아무것도 쓰지 않고 팝오버를 접어 그림을 다시 보이게 하고, 초안은 접힌 채(`folded`) 남겨 줄에 `초안 있음`으로 둔다(누르면 다시 연다). 접은 초안은 다시 읽어도 접힌 채이고, 넘어갈 때 쓰지 않는다. 칸은 다섯 줄까지 글을 따라 커진다. Enter는 저장, Shift+Enter는 줄바꿈이다. 팝오버는 그 핀·문서·방문에 묶인 하나의 세션이고 친 글을 지닌다. 그래서 줄을 새로 그려도(새 빌드) 팝오버와 글이 돌아오고, 핀의 대상이 옮긴 쪽을 따라간다. 칸의 글은 마크업이 아니라 그린 뒤에 넣는다(`fillReasonField`). 다시 그리기가 커서나 입력기 조합 밑의 글을 되돌리지 않게 하려는 것이다.
  - **판정이 다른 곳에서 거둬지면.** 이유를 치는 동안 그 판정이 다른 탭이나 다른 사람에게 거둬지면, 목록을 다시 읽을 때 팝오버가 사라지되 친 글은 그 쪽의 초안이 된다(`<문서>:p<쪽>`, `keepLostReason`). 상태 줄이 `판정 #58이 다른 곳에서 거둬졌습니다 · 쓰던 이유는 이 쪽의 초안으로 남겼습니다 — <대상>`을 알리고, 줄이 `초안 있음`을 보이며, 칸에 있던 초점은 그 표시로 간다. 그 쪽에 다음에 저장하는 판정이 그 초안을 받는다. 팝오버 없이 남은 초안(접은 초안, 넘어가며 쓰지 못한 초안)도 같다(`keepLostDrafts`). 내가 거둔 판정은 이 말을 하지 않고, 초안이 되돌리기를 기다린다. 거두는 요청의 답을 잃고 목록도 읽지 못했으면 다음에 읽은 목록이 가른다(`UNHEARD_WITHDRAWALS`). 거기에 없으면 내가 거둔 것이고, 있으면 다른 판정과 같다. 목록이 한 번도 보인 적 없는 판정은 거둬진 것이 아니다. 저장한 뒤 목록을 다시 읽는 사이에 접은 초안은 그 판정에 그대로 있다. 내 판정이 없는 동안 `초안 있음`을 누르면 그렇다고 말한다.
  - **판정을 바꾸면 초안이 따라간다.** 쓰던 이유가 있는 채로 같은 줄에서 다른 낱말을 저장하면, 그 초안은 밀려난 판정에 쓰지 않고 새 판정으로 옮긴다(`followSaveWithReason`). 답을 잃은 저장을 목록이 보여 줄 때도 같다. 칸은 같은 요소로 남아 초점과 입력기 조합도 그대로다. 팝오버는 `판정 #16 보류 이유 · #15 채택에서 옮김`을 말하고, 쓰고 나면 상태 줄이 `이유 저장됨 · 판정 #16 보류 — <대상>`을 알린다. 빈 팝오버는 새 판정을 위해 열린 채 남는다. 팝오버 없이 남은 초안(실패한 쓰기, 접은 초안, 그 쪽의 초안)도 새 판정으로 옮기고 줄이 거기에 `초안 있음`을 보인다. 옮긴 초안은 팝오버의 것이든 아니든 떠난 판정을 기억해, 그 판정에 같은 글이 나중에 쓰이면 사본에서 빠진다(아래 **판정 취소**의 `from`). Enter의 쓰기가 아직 도는 동안의 다른 저장은 그 쓰기를 앞 판정에 마친다.
  - **저장한 이유 고치기.** 줄은 저장한 이유를 체크 표시와 `<첫 줄>`로 보이고(`.pv-note`, 말줄임), 내가 찍은 열린 지금 판정이면 그것이 연필 아이콘을 단 버튼이다(이름 `저장된 이유 수정 — …`). 누르면 팝오버가 그 이유를 담아 열리고 제목이 `판정 #N 채택 · 저장된 이유 수정`이다. Enter는 고친 글을 메모 전체로 쓰되, 팝오버를 연 때의 판(`rev`, 초안에도 함께 둔다)으로 쓴다. 목록이 그사이 새로 읽은 더 새 판으로 쓰면 다른 탭·사람·에이전트가 바꾼 메모를 409 없이 덮어쓴다. 서버가 판이 바뀌었다고 하면(409) 메모가 연 때 그대로일 때만(담당·처리 중 같은 다른 변경) 새 판으로 다시 쓴다. 메모가 바뀌었으면 쓰지 않고 초안을 남기며(`keepConflict`), 팝오버 위에 바뀐 메모 전체(여러 줄이면 스크롤)와 [메모 보기](그 카드) [그 위에 쓰기](바뀐 메모를 본 뒤 이 글로 바꾼다, `writeOverNewer`)를 보인다. 409마다 그때 찾은 메모로 다시 보이고, 줄도 그 메모를 다시 읽는다. 첫 줄만 보이면 둘째 줄의 덧붙임을 보지 못한 채 덮어썼다. [그 위에 쓰기]는 바꾸기 모드(`mode: replace`)로 그 메모의 판에 맞춰 쓴다. 바뀐 메모가 비어 있어도 그렇다(덧붙이기로 바뀌면 판의 보호가 없다). 새 이유를 쓰기 전에는 핀을 서버에서 다시 읽는다. 오래된 목록의 메모를 보고 덧붙이면 그사이 비운 메모에 `(추가 hh:mm)`가 붙었다. 상태 줄은 상태 줄이 `이유 저장 안 함 · 그사이 다른 곳에서 메모가 바뀌었습니다 — <대상>`을 [메모 보기]와 함께 알린다. 그 초안을 나중에 다시 열어도 바뀐 메모를 바로 보인다. [지우기]도 연 때의 판으로 메모를 비우고, 바뀐 메모는 지우지 않는다. 지우는 동안 팝오버와 초안은 그대로 있고 성공한 뒤에만 닫힌다. 실패하면 팝오버가 남고 팝오버의 상태와 상태 줄이 `이유 지우기 실패 · <까닭> — <대상>`을 알린다(서버에 닿지 않았거나 서버 오류 5xx면 [다시 시도]). 답을 잃은 [지우기]는 서버에 들어갔을 수 있다. 그래서 다시 할 때는 메모를 먼저 읽고, 이미 비었으면 지운 것으로 본다. 409에서 메모가 비어 있어도 같다. 그러지 않으면 거짓 충돌 `(빈 메모)`가 서고 [그 위에 쓰기]가 지운 이유를 되살렸다. 성공하면 `판정 #N 채택 이유 지움 — <대상>`을 [되돌리기]와 함께 알린다(되돌리기는 그사이 누가 메모를 쓰지 않았을 때만 되쓴다). 빈 칸에서 Enter는 건너뛰기라 저장한 이유를 그대로 둔다.
  - **초안을 잃지 않는다.** 칸의 글은 입력할 때마다 핀별 초안으로 이 탭에 둔다(`sessionStorage`의 `limnReason:<인스턴스 이름>` 한 기록, `getDraft`·`putDraft`). 쓰고 나면, 두 번 누른 Esc나 [지우기]로 버리면, 새 판정으로 옮기면 지운다. 다시 읽은 뒤에는 어느 초안도 팝오버로 저절로 열지 않는다(`restoreKeptDrafts`). 읽는 자리에서 먼 쪽의 팝오버가 화면 밖에서 열리고 화면 낭독기에만 알려졌기 때문이다. 초안마다 제 줄에 `초안 있음`으로 남고 누르면 이어 쓴다. 상태 줄이 `저장 안 된 이유 초안 N건 · 줄의 [초안 있음]이 엽니다 — <첫 초안의 대상>`과 [보기]를 보이고, [보기]는 첫 초안의 줄을 화면에 들이고 그 `초안 있음`에 초점을 둔다. 다시 읽는 사이에 핀이 목록에서 사라졌으면 그 초안도 버린다. 쓰지 않은 초안이 있으면 페이지를 떠날 때(새로 읽기, 탭 닫기) 브라우저가 먼저 묻는다(`beforeunload`, `hasUnsavedDrafts`). 거둔 판정의 초안은 묻지 않는다. 글이 있으면 Esc는 두 번 누른다. 첫 Esc는 팝오버와 글을 둔 채 초점만 PDF 영역으로 보내고(그러면 숫자 키로 판정을 바꿀 수 있고 초안이 따라간다) `Esc 한 번 더 누르면 이 이유를 버립니다`를 말한다. 두 번째 Esc가 버리고 닫으며, 초점은 같은 쪽 줄에 남는다. 터치에서는 [닫기]가 같다. 글이 없거나 저장한 이유 그대로면 한 번에 닫는다. 팝오버의 단추([접기], [닫기], [저장], [지우기])에서 누른 Esc도 칸에서와 같다. `판정 취소`(또는 눌린 낱말 다시 누르기)와 저장 칩의 [되돌리기]는 쓰던 초안을 거둔 핀에 쓰지 않고 남겨 두며, 그 [되돌리기]가 판정과 초안을 함께 되살린다(`reviveReason`). 카드의 [지우기]로 거둔 내 판정의 초안도 그 핀에 남고, 행의 [되돌리기]로 판정이 돌아오면 줄이 다시 `초안 있음`을 보인다(`withdrawPin`). 서버가 거절하면 판정도 초안도 그대로다. 그사이 다른 사람의 더 새 판정이 왔으면 판정은 되살리되 팝오버를 그 줄 위에 열지 않고 상태 줄이 `판정 #21 채택 되살림 · 지금 판정은 Bob의 #34 보류 — <대상>`을 알린다(`afterVerdictRestore`). 모든 실패가 초안을 남긴다(아래).
  - **쓰기.** Enter는 그 글을 그 핀의 메모로 저장한다(`writeReason`: 판정 핀이 받는 메모 편집, `base_rev`. 그사이 누가 메모를 썼으면 덧붙인다). Enter로 쓰거나 Esc로 닫으면 초점은 같은 쪽 줄에 남는다(위 팝오버 항목, `focusLine`). 글이 있을 때의 첫 Esc만 팝오버를 연 채 초점을 칸 밖 PDF 영역으로 보낸다(아래 **초안을 잃지 않는다**). 넘어가면 닫는다: 팝오버가 있던 쪽을 읽다가 읽는 쪽이 그 쪽을 떠날 때, 다른 쪽의 저장, 다른 문서로 갈 때다. 다른 쪽의 저장은 낱말을 누를 때 열려 있던 팝오버만 닫는다. 저장이 도는 사이에 연 팝오버를 닫으면 치던 이유가 반만 저장되고 이어 친 숫자가 판정이 된다. 쪽 판정 줄이 없는 문서(LaTeX 원고, `page: false`)로 가도 같다. 줄을 그리지 않는 문서에서도 닫는다(`drawPageVerdicts`). 줄이 없다고 먼저 돌아가면 세션이 남아 친 글이 어디에도 저장되지 않았기 때문이다. 친 글이 있으면 Enter처럼 메모로 저장하고 상태 줄에 `이유 저장됨 · 판정 #N 채택 — <대상>`을 한 줄 알린다. 비어 있으면 그냥 닫는다(초점이 비어 있는 칸을 떠날 때도, 팝오버의 버튼을 누르는 때는 빼고). 한 세션은 한 번만 쓴다(`commitReason`). Enter의 쓰기가 아직 도는 동안 넘어가면(읽는 쪽이 떠남, 다른 판정, 다른 문서) 그 쓰기가 곧 넘어갈 때의 저장이고 두 번째 쓰기는 없다. 두 쓰기가 같은 `base_rev`로 나가면 충돌 뒤의 다시 쓰기가 이유를 한 번 더 덧붙였다. 넘어간 쓰기가 도는 동안 그 이유를 다시 열면 쓰고 있는 그 세션이 열린다(`reopenWritingReason`). 칸은 답을 기다리고, 쓰였으면 닫히며 이어 친 숫자는 판정 키로 받지 않는다(`KEY_GUARD`). 실패했으면 글이 칸에 남는다. 초안으로 새 세션을 만들면 그 세션은 도는 쓰기를 몰라 같은 이유를 메모에 한 번 더 덧붙인다. 쓰기가 도는 동안 칸은 기다린다(`readonly`, 다시 그려도 그대로). 초점은 칸에 남아, 그 사이의 숫자는 판정 키가 아니고 Esc도 기다리며, 화살표·`Space`·`Home`·`End`도 쪽을 움직이지 않는다(§키와 초점의 **글 칸의 스크롤 키**). `disabled`이면 초점이 아무 데도 없게 되어 다음 숫자가 판정이 되었다. 쓰기가 실패하면 글을 잃지 않는다. 초안이 이 탭에 남고 줄이 `초안 있음`으로 보인다. 팝오버가 아직 열려 있으면 글이 칸에 남고 초점이 돌아온다. 상태 줄은 결과를 앞에 둔 `이유 저장 실패 · <까닭> — <대상>`을 남기고(누를 때까지, `sayReasonFailed`), 서버에 닿지 않았거나 서버 오류(5xx)면 [다시 시도]를 준다. 팝오버도 상태 자리에 `저장 실패 · <까닭>`을 보인다(`noteReasonFailure`). 칸에 초점이 있는 동안 휴대폰은 상태 줄을 감추므로, 팝오버가 누르기 전과 같은 `저장 안 됨`만 보이면 누름이 먹지 않은 것으로 읽힌다. 화면 낭독기에는 상태 줄의 경보가 한 번만 읽는다. 팝오버의 실패 글은 `aria-live`가 아니고, 다시 눌러 같은 까닭으로 또 실패하면 경보가 다시 읽는다. 쓰기는 다른 저장과 같은 시간(`API_WAIT.SAVE`)만 답을 기다리고, 그 뒤에는 서버에 닿지 못한 것으로 말하며 칸을 다시 연다. [다시 시도]는 세션의 지금 초안을 쓴다. 실패한 Enter 뒤 칸을 고쳤으면 고친 글이다. 쓰는 동안 칸은 기다리고, 쓴 글이 칸의 글과 같을 때만 닫는다. 서버가 거절했으면(4xx) 다시 보내도 거절되므로 [다시 시도]가 없고 초안은 줄에 남는다. 남의 메모에 덧붙일 이유는 2,000자까지라(`note_append`), 그보다 긴 초안은 보내지 않고 `이유 저장 실패 · 덧붙일 이유는 2,000자까지입니다(지금 2,100자) — <대상>`을 알린다(`tooLongReason`, 메모 전체는 4,000자). 답을 받지 못한 쓰기는 서버에 들어갔을 수 있다. 그래서 새 이유의 쓰기는 덧붙이기(`note_append`)까지 모두 읽은 판에 묶어 보낸다(`base_rev`). 그러면 쓰기는 그 판 바로 다음의 변경으로만 들어가고, 그사이 핀이 바뀌었으면 길 위의 사본도 409를 받는다. 답을 잃은 쓰기는 보낸 판과 그것이 만들 메모(앞 메모, 덧붙이기의 `(추가 HH:MM) ` 머리, 글)와 함께 기억한다(`ReasonTry`). 초안에도 함께 두므로(`tried`) 접었다 다시 열거나 새로 읽은 초안도 그것을 안다. 세션에만 두었을 때는 다시 연 초안이 이미 들어간 이유를 한 번 더 덧붙였다. 그 뒤의 쓰기는 핀을 서버에서 다시 읽어 판과 메모만으로 판정한다(`hasLanded`, `reasonEditBody`). 판이 보낸 판 그대로면 들어가지 않았으므로 다시 보낸다(같은 판에 묶인 두 쓰기 가운데 많아야 하나가 들어간다). 판이 지났으면 메모가 그 쓰기가 만들 메모일 때만(뒤에 `\n`이나 `\r\n`으로 덧붙은 줄은 괜찮다) 들어간 것이고, 그 판 뒤의 변경이 하나뿐이면 그것이 내 편집이고 메모가 그 쓰기가 만들 메모와 덧붙은 줄 없이 똑같아야 한다(`edited_by`). 그 하나가 다른 편집이었으면 그 쓰기는 거절되었으므로, 메모를 그대로 다시 쓴 울타리(아래 **판정 취소**의 옮긴 초안, `fenceLostWrites`)를 그 쓰기로 읽지 않는다. 들어갔으면 같은 글은 저장된 것이고, 고친 글(답을 잃은 Enter 뒤 고친 초안)은 그 자리의 글을 바꾼다. 저장한 이유를 고치는 쓰기도 같다. 메모가 정확히 내가 쓴 글이면 그것을 고치는 메모와 판으로 삼아(`rebaseOnLanded`) 내 글을 `그사이 다른 곳에서 메모가 바뀌었습니다`의 `지금 메모`로 보이지 않고 바로 쓴다. 메모에 같은 글이 이미 있다는 것은 증거가 아니다. 전에는 그것으로 판정해, 서버에 닿지도 않은 쓰기가 남이 먼저 쓴 같은 글(또는 내가 전에 쓴 같은 줄) 때문에 덧붙이지 않고 저장됨으로 알려졌고, 고친 초안이 남의 같은 글을 갈아 치웠다(#299). 판 뒤의 변경이 둘 이상이고 그 사이 누가 같은 메모 밑에 바로 그 글을 덧붙인 경우만 메모가 판정하므로 이 쓰기로 읽힌다. 쓰기마다 고유 번호를 붙여 서버가 한 번만 받게 하면 이마저 없어지지만 API를 늘리는 일이다. 409를 받으면 함께 온 지금 핀으로 다시 만들어 보낸다(세 번까지, `CONFLICT_RETRIES`). 판정 취소나 저장의 되돌리기로 이 사람이 거둔 핀의 이유는 실패해도, 핀이 없어도 아무것도 알리지 않는다(`WITHDRAWN_PINS`). 거둔 사람에게 그 이유의 실패는 소식이 아니다. 판정을 만들 수 없는 화면(`viewer`·`agent` 역할)에는 팝오버도 `이유 추가`도 없다. 팝오버는 떠 있는 줄과 함께 떠 있고, 휴대폰 키보드가 올라오면 시트 막대와 함께 그 위에 선다. 메모를 고친 것이므로 `pins.md`에는 `수정됨`이 붙는다.
  - **저장이 도는 동안의 Enter.** 키로 저장한 뒤 그 저장이 끝나기 전에 누른 Enter도 이유를 쓰겠다는 뜻이다(`openPendingReason`). 저장 중인 판정에 묶일 팝오버를 바로 열고(`<낱말> 판정 이유 · 판정 저장 중`) 초점을 칸에 두므로, 뒤이어 친 글자와 숫자는 모두 글이 된다. 전에는 이 Enter가 무시되어 빠르게 친 `12월 값이 튐`의 `1`·`2`가 판정 키로 다른 판정을 저장했다. 저장이 끝나면 팝오버가 그 핀에 묶인다(`followSaveWithReason`). 저장은 답했고 목록만 다시 읽는 사이에 연 팝오버는 처음부터 그 핀의 것이고, 새 판정으로 옮겨 온 초안을 담는다(`SAVED_LINES`). 빈 칸으로 열면 처음 친 글자가 그 초안을 지운다. 묶이기 전에 누른 Enter는 묶이자마자 쓴다(`saveWhenBound`). 저장이 실패하면 쓰던 글은 조합 중이던 음절까지 한 번만 그 쪽의 초안(`초안 있음`)으로 남고 상태 줄이 `판정 저장 실패 · 쓰던 이유는 이 쪽의 초안으로 남겼습니다 — <대상>`을 알린다(`keepUnboundReason`). 칸에 초점이 있었으면 초점은 그 줄의 `초안 있음`으로 가고, 이어 친 숫자는 판정 키로 받지 않는다(`KEY_GUARD`, 이유를 치는 동안 판정이 다른 곳에서 거둬진 때와 같다). 초점이 다른 곳(검색, 작성 패널)에 있었으면 그대로 둔다. 저장이 답하기 전에 다른 쪽이나 다른 문서로 옮겨 가도 그 팝오버는 버려지지 않는다(`DETACHED_SESSIONS`). 글은 그 쪽의 초안으로 기다리고, 저장이 답하면 그 판정에 묶여 친 문서 그대로 메모로 쓰인다(`settleDetachedReason`, 옮겨 갈 때 쓰는 규칙과 같다). 실패하면 초안으로 남고 상태 줄이 알린다. 돌아와 Enter나 `초안 있음`을 누르면 같은 팝오버가 다시 열린다. 저장이 들어오면서 줄의 모양이 바뀌어도 칸은 같은 요소로 남아 글·초점·커서와 입력기 조합이 그대로다. `fillPageLine`는 줄의 노드를 자리로 맞추되 이유 칸을 담은 노드는 제자리에 두고 그 앞뒤만 맞춘다(`morphChildren`). 자리로만 맞추면 저장이 들어올 때 칸 앞에 생기는 눌린 낱말의 설명이 칸을 갈아 끼웠고, 한글 음절을 조합하던 칸이 빈 채로 돌아와 이어 확정한 음절만 이유로 저장되었다. 음절을 조합하는 동안에는 칸을 옮기거나 새로 그리지 않는다(`isComposingNow`). 판정 패널의 문턱을 넘어도 줄은 조합이 끝날 때까지 제자리에 있다가 옮기고(`shouldStandBeside`), 쪽 수가 바뀐 새 빌드도 조합이 끝난 뒤에 쪽을 다시 짓는다(`refreshDoc`, `afterComposition`). 조합을 끝낸 키가 칸을 붙드는 동안에는 그 키가 칸을 놓은 뒤에 옮기고 짓는다. 키가 올라오거나 다른 키가 눌리거나, 길어도 그 키의 마지막 keydown에서 2.5초 뒤다(§조합을 끝내는 키). 기다리는 사이에 더 새 빌드가 오면 기다리던 것은 버린다(`REFRESH_GEN`). 그대로 두면 조합이 끝날 때 옛 빌드가 이미 그린 새 빌드를 덮었고, 빌드 확인은 새 빌드를 이미 셌기 때문에 다시 고치지 않았다. 옮기거나 다시 지은 칸은 새 요소라 옛 칸의 조합이 함께 끝났고, 입력기가 확정한 음절이 옮겨 온 글 위에 한 번 더 들어갔다(`묶이는 이유유`). 그 밖의 까닭으로 칸이 새로 그려지면 새 칸이 쓰던 글을 담는다(`COMPOSING_FIELD`은 조합 중인 칸 자체를 가리킨다). 쪽을 다시 지을 때(쪽 수가 바뀐 새 빌드) 초점이 그 팝오버 안(칸이나 버튼)에 있었으면 다시 그린 팝오버의 같은 자리로 돌아오고, 칸은 선택 범위도 그대로다(`holdReasonFocus`, `restoreReasonFocus`). 전에는 초점이 아무 데도 없게 떨어져 이어 친 글이 사라지고 `2`가 보류 판정을 저장했다. 초점이 다른 곳에 있었으면 그대로 둔다. 팝오버가 다시 그려지지 않으면 이어 친 숫자를 판정 키로 받지 않는다(`KEY_GUARD`).
  - **초점과 설명.** 팝오버가 열린 줄에서 Tab과 Shift+Tab은 그 줄과 팝오버의 컨트롤을 돈다. 첫 컨트롤에서 Shift+Tab은 마지막으로 가고, 앞 쪽의 줄로 빠지지 않는다. 이유를 쓰는 동안(`writing`)은 칸과 묶음이 비어 있는 안내 줄을 `aria-describedby`로 가리키지 않는다. 답을 잃은 이유를 [다시 시도]가 써 내면, 덧붙이기든 저장된 이유 고치기든 앞선 `이유 저장 실패` 알림을 지운다(`sourceOk`).
- **마크와 [보기].** 쪽 판정 줄이 그 핀을 보이고 있을 때만 쪽 크기 마크를 그리지 않고(`isShownOnLine`), 카드 [보기]와 저장 칩은 그 줄로 간다(`jumpToPageLine`, `drawChips`). 줄이 그 핀을 보이지 않으면(`page: false`, 낱말 파일이 없어짐, 더 새 판정이 있음, 줄에서 세지 않는 핀) 평소 마크와 [보기]다.
- **두 번 누르기(D9).** `confirm` 낱말의 첫 누름은 버튼을 4초 동안 `<낱말> 확정`으로 바꾸고 화면 낭독기에 `<낱말> — 4초 안에 한 번 더 누르면 저장합니다`를 알린다(`armedWaitText`). 쪽 줄이면 그 곁에 `4초 안에 한 번 더 누르면 저장`을 보인다(`.pv-arm`, 설명 상자는 띄우지 않는다). 두 번째 누름은 그 문서·빌드(`pages_build`)·쪽(작성 패널이면 선택의 쪽·줄·범위 단계·상자·요소)·낱말이 그대로일 때만 저장한다. Esc, 다른 버튼이나 바깥 누르기, 선택·범위 변경, 문서 전환, 새 빌드, 시간 초과가 풀어 준다(`ARMED_VERDICT`). 시간 초과, Esc, 바깥 누르기로 풀리면 화면 낭독기에 `<낱말> 확정을 풀었습니다`를 알리고 줄의 안내도 지운다. 저장하는 두 번째 누름이나 새 문서·빌드로 풀리면 낭독 영역의 그 문장을 비운다. 어느 쪽이든 풀린 뒤에 `한 번 더 누르면 저장합니다`가 남지 않는다. 대화상자는 없다. 쪽 판정 줄에서 확정을 기다리는 낱말은 설명(`data-tip`)을 달지 않고, 첫 누름이 떠 있던 상자를 닫는다(`verdictButton`, `verdictPress`). 그 상자가 줄의 그림 이름을 덮었고, 버튼 글이 이미 `삭제 확정`이며 이름과 알림이 나머지를 말하기 때문이다. 풀리면 설명이 돌아온다.
- **되돌리기(D10).** 저장 칩은 화면에 하나다. 새 저장 칩이 뜨면 앞선 칩은 [되돌리기]를 지닌 채 상태 줄로 옮긴다(`undoNote`). 옮긴 것은 다시 읽어 주지 않는다(`quiet`). 처음 왔을 때 읽었고, 새 저장의 알림과 같은 때에 앞선 저장을 또 읽으면 무엇이 방금 일인지 흐려졌다. 상태 줄의 글은 제목에서 판정의 대상을 이름으로 말한다(`#17 채택 판정 저장됨 · [후보] PL18 · … — 되돌리면 판정을 거둡니다`, 그림 문서는 그림, 보기 전용 PDF는 쪽). 접힌 상태 줄은 제목만 보이기 때문이다. 칩이 상태 줄로 옮길 때도 제목과 설명이 나뉜 그대로 간다. 여러 쪽이 저마다 칩을 보이면 답할 것이 여럿처럼 읽힌다. 저장 뒤 6초의 `#42 저장됨 · 채택 [되돌리기]`(칩이 낱말까지 보인다)는 핀을 지우고 작성 패널을 다시 열지 않는다(요청 철회). 그 사이 에이전트가 잡았거나 닫았으면 지우고 상태 줄에 `처리 중이던 판정이라 이미 실행됐을 수 있습니다`를 알린다(`verdictUndo`). 한 문장이라 접힌 상태 줄에도 다 보인다(` — ` 뒤는 펼쳐야 보인다). 그 판정에 쓰던 이유가 있었으면 지운 핀에 쓰지 않고 초안으로 남기며, 상태 줄이 `판정 #42 채택 저장 되돌림 · 쓰던 이유 보관 — <대상>`을 [되돌리기]와 함께 알린다. 누르면 판정과 그 초안이 함께 돌아온다. 쓰던 이유가 없으면 예전처럼 조용하다(낱말을 다시 누르면 같다).
- **버튼과 함께 사라지는 초점.** 메시지의 버튼에 초점이 있는 채로 메시지가 끝나면(동작을 누름, 6초 창이 끝남, [x]) 초점은 비지 않는다. 판정 줄이 있는 문서에서는 칩이 있던 쪽의 줄이나 읽는 쪽의 줄로, 없으면 PDF 영역으로 간다(`noticeFocusBack`). 그래야 Tab이 페이지 맨 위에서 다시 시작하지 않는다. 다른 곳으로 옮긴 초점은 건드리지 않는다. 동작을 누른 경우에 판정 줄이 없는 문서에서는 동작이 정한 곳에 맡긴다. 카드의 편집이나 답글이 열려 있으면 초점을 쪽 영역에 넣지 않는다. 쪽 영역 안에서는 숫자가 판정 키이기 때문이다.
- **저장 칩 위에 설명 상자를 띄우지 않는다.** 문서 위 핀의 저장 칩과 떠 있는 쪽 판정 버튼이 겹치면 칩이 버튼 왼쪽으로 비킨다. 가로 공간이 부족하면 버튼 위에 둔다. 스크롤하는 동안 칩의 자리는 그 스크롤의 프레임과 다음 프레임에 잰다(`placeChipsNextFrame`). 사파리의 엔진은 스크롤한 바로 그 프레임에 떠 있는 줄의 자리를 스크롤하기 전 값으로 준다. 줄에 저장 칩이 서 있는 동안 그 줄의 낱말 버튼은 설명(`data-tip`) 없이 그린다(`verdictButton`의 `quiet`, `CHIP_WATCH`). 칩은 낱말 곁에 서고 낱말의 설명 상자도 그 곁에 서서 둘이 겹친다. 누른 클릭의 초점이 상자를 다시 불렀고, 무엇이 상자를 닫은 뒤에도 쉬는 손이 조금만 움직이면 300ms 뒤 다시 떠서 [되돌리기]를 가렸다. 설명이 없으면 상자도 없으므로 hover·초점·그사이의 스크롤이나 다시 그리기가 상자를 부르지 못한다. 누른 낱말만이 아니라 줄의 모든 낱말이다. 옆 낱말의 상자도 칩 위에 선다. 칩이 오면 떠 있던 상자를 닫고, 칩이 가면(6초, 되돌리기) 설명이 돌아온다. 같은 줄의 `판정 취소`도 같다. 이름(`aria-label`)과 단축키(`aria-keyshortcuts`)는 그대로다. 저장을 누르는 순간에도 상자를 닫는다. 확정을 기다리는 낱말(`<낱말> 확정`)은 설명 없이 그린다(아래 **두 번 누르기**). 이 설명은 길게 누르기에는 남긴다(`data-tip-press`, 이전 판정 링크도 같다). hover와 초점은 상자를 부르지 않지만, 길게 누르면 쉬는 줄에서처럼 설명이 뜨고 손을 떼도 아무것도 눌리지 않는다. 설명이 없던 때는 길게 누르기가 잡을 것이 없어 손을 뗀 클릭이 그대로 갔다. 칩이나 이유 팝오버가 열린 동안 누른 낱말을 길게 누르면 판정이 취소됐고, 확정을 기다리는 낱말을 길게 누르면 저장됐다(#320). 그 클릭은 다른 곳 누름도 아니라, 확정을 기다리는 낱말을 풀지 않는다. 길게 누른 설명이 떠 있는 동안 줄 위의 안내(`.pv-onhint`, `지금 채택 판정 · 다시 누르면 판정 취소`)는 비킨다(`html.tip-press`). 같은 말을 하는 상자 둘이 겹쳐 떴기 때문이다. 설명 상자(`#tip`)는 한국어를 낱말 사이에서만 줄 바꾼다(`word-break: keep-all`). `판정 취/소)`처럼 낱말 안에서 끊겼다. 상자보다 긴 토큰만 그 안에서 끊는다(`overflow-wrap: break-word`). 설명이 요소가 밝힌 주소(`data-tip-url`, Markdown 문서의 링크와 그림)로 끝나면 그 주소만 제 조각(`.tip-url`)에 넣어 아무 데서나 끊는다(`word-break: break-all`). 주소 앞의 말은 낱말 사이에서 끊긴다. 어두운 테마의 상자는 어두운 페이지 위에 서므로 1px 테두리(`--tooltip-edge`, `--border`와 같은 색)를 두른다.
- **판정 취소.** 쪽 판정 줄의 지금 판정이 내가 찍은 것이고 아직 열려 있으면(처리 대기·처리 중) 상태 글 뒤에 `· 판정 취소`가 있다(`.pv-cancel`, `canCancelVerdict`, 이름 `판정 취소 — 내 판정 #N`처럼 보이는 글로 시작한다). 잘못 누른 판정을 카드를 찾지 않고 누른 자리에서 거두게 하려는 것이다. 판정을 거두는 동작이지 어디로 가는 링크가 아니므로 파란 링크 색(`#N`, 이전 판정 링크)을 쓰지 않는다. 위험 색을 줄의 글자 색 쪽으로 22% 섞은 차분한 위험 색 글자이고(밝게·어둡게 모두 4.5:1 이상), 굵기는 줄 글과 같으며, 밑줄은 hover·`:focus-visible`에만 생긴다(터치 `.hit` 44px). 휴대폰(`band-phone`)의 떠 있는 줄에서는 빠진다(`.pv-lean`, `leanFloatingLine`). 거기서는 상태 글의 한 행만 보이므로(**한 행과 쌓기**) 그 뒤의 이전 판정 링크(`이전 1건`)가 그 자리를 쓴다. 줄은 제자리에 설 때의 높이를 지킨다(`--pv-t-h`). 빠진 만큼 줄이 낮아지면 쪽 끝을 지날 때 다음 쪽이 손가락 밑에서 한 행 뛴다. 그 쪽 끝에서 줄이 쪽 아래 제자리에 서면 44px 그대로 나오고, 카드의 [지우기]는 늘 있다. 떠 있는 줄에서도 거둘 수 있다. 눌린 낱말을 다시 누르면 `판정 취소`와 같은 일을 한다(**켜고 끄기**). 터치에서 그것을 아는 길은 셋이고 모두 줄 높이를 바꾸지 않는다: 누름으로 판정이 된 뒤 4초 동안 낱말 묶음 위에 뜨는 `지금 채택 판정 · 다시 누르면 판정 취소`(`.pv-onshow`), 눌린 낱말을 길게 누르면 뜨는 설명 상자 `지금 판정입니다 · 다시 누르면 이 판정을 거둡니다(판정 취소)`(누르지는 않는다), 그리고 거둔 뒤 줄과 상태 줄의 [되돌리기]. 91쪽 그림 문서를 390×844 터치로 확인했다(줄 높이 그대로, #299). 줄이 쪽 끝에서 떴다 섰다 하지 않게, 보일 때는 줄이 뜨는 순간 숨기고, 숨었을 때는 줄 전체가 제자리에 들어갈 때만 다시 보인다. 높이는 줄의 지금 높이로 본다. 확대하거나 저장하기 전에 잰 높이로 보면, 제자리에 선 줄이 떠 있을 때처럼 뒤 행을 감춘 채 남는다. 데스크톱과 다른 대역의 떠 있는 줄은 `판정 취소`를 빼지 않는다. 쌓인 줄에서 그것이 상태 글의 둘째 행에 들 때만 떠 있는 동안 바닥 밑에 있다(**한 행과 쌓기**). 다른 사람의 판정, 처리된 판정(검토 대기·처리됨), [확인]이 되돌리기를 기다리는 판정에는 없다. 처리된 판정을 거두면 실행은 그대로인 채 앞선 판정이 다시 지금 판정이 되므로 줄이 한 번에 권하지 않는다. 그런 판정은 카드의 [지우기]로 거둔다. 누르면 그 핀을 카드의 [지우기]와 같은 길(`dropPin`, 휴지통)로 보내고, 서버의 답을 기다리지 않고 줄이 지금 판정을 다시 센다. 같은 대상의 앞선 판정 가운데 가장 새 것이 다시 지금 판정이 되고(D4, 그것도 내 열린 판정이면 그 `판정 취소`가 선다), 없으면 `판정 없음`이다. 상태 줄이 결과를 앞에 둔 `판정 #17 채택 취소 · 지금 판정 #12 보류 — <대상>`(없으면 `판정 #17 채택 취소 · 남은 판정 없음 — <대상>`)을 [되돌리기]와 함께 6초 알린다. 눌린 낱말을 다시 눌러도 같은 길이다(**켜고 끄기**). 데스크톱에서는 패널이 열려 있어도 카드 자리가 아니라 상태 줄이다. 누른 곳이 줄이기 때문이다. [되돌리기]는 휴지통의 [되살리기]와 같은 요청(`restorePin`)이고 그 핀이 다시 지금 판정이 된다. 상태 줄의 [되돌리기]가 있는 동안 그 줄도 `판정 없음 · 되돌리기`처럼 [되돌리기]를 보인다(`LINE_UNDO_OFFERS`). 상태 줄은 Tab으로 수백 번 떨어져 있기 때문이다. 키보드로 거두면 초점이 그 줄의 [되돌리기]로 간다. 줄의 [되돌리기]는 거둔 뒤 0.8초가 지나야 누름을 받는다. `판정 취소`를 누른 자리나 그 키의 초점에 바로 서서, 두 번 누르기의 두 번째가 방금 거둔 판정을 다시 세웠다. 숫자 키로 거뒀으면 바로 받는다. 그 키의 두 번째 누름은 낱말의 것이다(**켜고 끄기**). 상태 줄의 [되돌리기]가 사라지면 줄의 것도 함께 사라지고 그 자리에 [이유 추가]가 돌아온다(`endLineUndo`). 초점이 거기 있었으면 그 줄의 이유 버튼으로, 남은 판정이 없으면 PDF 영역으로 간다. 낱말로 가면 늦게 누른 Enter가 되돌리기 대신 판정을 저장한다. 답을 잃은 취소는 목록을 다시 읽어 핀이 휴지통에 있으면 끝난 것으로 보고(실패 알림과 쓸 데 없는 [다시 시도]를 지운다), 내가 거둔 핀은 다음 목록이 `다른 사람이 삭제함`으로 알리지 않는다(`dropPin`이 보내기 전에 내 동작으로 적는다). 이름 뒤의 조사는 이름의 소리를 따른다(`josaName`: `Bob이`, `Alice가`, `Agent B가`). 그 판정에 쓰던 이유 초안도 팝오버로 돌아온다(`reviveReason`). 에이전트가 잡고 있던 판정이면 거두되 저장의 되돌리기처럼 `처리 중이던 판정이라 이미 실행됐을 수 있습니다`를 알린다. 그 핀의 이유 팝오버는 줄에서 함께 사라지지만 세션은 서버의 답까지 남는다. 취소가 되면 세션을 버리되 친 글은 쓰지 않고 초안으로 남기고([되돌리기]가 되살린다), 실패하면 줄이 그 판정을 다시 보이면서 칸과 친 글도 돌아오고, 상태 줄의 `판정 취소 실패 — <까닭>`이 [다시 시도]를 준다. 그사이 다른 것이 그 자리를 차지했으면(다른 팝오버를 열었음: 다른 쪽, 줄이 보이던 앞선 판정, 그사이 저장한 새 판정. 다른 문서나 새 방문) 칸은 돌아오지 않고 친 글은 줄이 `초안 있음`으로 보이는 초안이 된다(`bringBackReason`). 그 판정이 다시 그 줄의 지금 판정이면 그 판정의 초안으로 남고, 그사이 그 줄에 새 판정을 저장했으면 그 쪽의 초안이 된다. 줄은 지금 판정의 초안만 보이므로 밀린 판정의 초안은 어디에도 보이지 않아 되살릴 길이 없었다(#299). 쪽의 초안은 그것을 연 판정으로 간다(이미 쪽의 초안이 있으면 그 밑에 잇는다). 자리는 바뀔 수 있는 것이 다 끝난 뒤에 정한다(`placeFailedCancelDraft`). 그 판정의 이유 쓰기가 아직 돌면 그 답을 먼저 기다리고(`REASON_WRITES`: 쓰였으면 남길 것이 없고, 실패했으면 다시 초안이다), 그 줄의 새 저장(아직 번호를 기다리는 팝오버의 저장도)이 돌면 그 답을 기다린다(`FAILED_CANCEL_WAITS`). 먼저 정하면 쓰인 글이 쪽의 초안으로 남아 새 판정에 또 쓰이거나, 새 저장이 들어온 뒤 옛 판정의 초안이 어느 줄에도 없었다. 옮긴 초안은 어디서 왔는지 기억한다(`from`, `ReasonPart`). 여러 번 옮겨도(`a → 쪽 → b`, `a → b → c`) 거쳐 온 판정을 모두 기억한다. 마지막 자리만 기억했을 때는 a의 [다시 시도]가 나중에 들어가도 옮긴 사본이 남아 새 판정에 한 번 더 쓰였다(#317). 기억하는 것은 글이 아니라 자리다. 초안 안에서 옮겨 온 부분의 범위를 그 판정의 답을 잃은 쓰기(`tried`)와 함께 두고, 입력할 때마다 범위를 옮긴다(`editParts`). 그 안을 고치면 더는 그 글이 아니므로 놓는다. 고친 것을 거둬 글이 전에 칸에 있던 글과 같아지면 그때의 부분이 돌아온다(`placeParts`). 되돌리기와 다시하기, 붙여넣기의 되돌리기, 그만둔 입력기 조합, 친 글자를 지운 것이 모두 그렇다. 세션이 칸에 있던 글을 그때의 부분과 함께 적어 두기 때문이다(`hist`, 답을 잃은 쓰기의 기록도 함께 맞춘다). 적어 두지 않았을 때는 되돌린 글이 부분을 잃어, 옛 판정에 그 글이 쓰여도 사본에서 빠지지 않고 새 판정에 한 번 더 쓰였다(#327). 기록은 칸의 글이나 부분이 밖에서 정해질 때(열기, 새 판정으로 옮김, 부분이 빠짐) 새로 시작한다. 그 전의 글로 돌아온 것은 다시 친 글과 같아 새 이유이고, 브라우저도 그때 칸의 되돌리기 기록을 버린다. 부분이 빠져 있던 사이 그 판정에 그 글이 쓰였으면, 되돌려 돌아온 부분은 곧바로 빠진다(`followLanded`). 입력기가 조합하는 동안에는 기다렸다가 조합이 끝나면 확정된 글로 판정한다. 조합이 지나가며 잠깐 그 글이 되었을 때 팝오버를 닫으면 치던 글자를 끊었다. 그때 칸에 있었으면 빠졌을 것과 같고, 남는 글이 없으면 팝오버가 닫히며 이유가 있는 판정을 알린다. 기록에 그 쓰기가 없을 때는 돌아온 부분이 그대로 남아 Enter가 같은 글을 새 판정에도 썼다. 부분이 있는 글은 기록이 새로 시작할 때까지 모두 둔다. 개수로 잘랐을 때는 많이 친 뒤의 되돌리기가 부분 없는 글로 돌아왔다. 부분이 없는 글만 모두 20만 자를 넘으면 오래된 것부터 버린다(`HISTORY_CHARS`). 그런 글을 놓쳐도 `editParts`가 자리를 정하므로 부분을 지어내지 않는다. 옛 판정에 쓰여 빠질 때 그 부분이 같은 줄에서 바로 앞이나 뒤에 이어 친 글을 달고 있거나 옆의 줄바꿈이 지워졌으면, 문장이 바뀐 것이라 빼지 않는다(`isOnOwnLines`). 그러면 고친 문장이 통째로 새 판정에 간다. 붙들고 있었을 때는 옛 판정에 들어간 문장을 빼고 이어 친 조각만 새 판정에 말없이 썼다. 공백만 더한 것과 다른 줄에 친 글은 그 부분을 그대로 둔다. 그 판정에 그 부분의 글이 쓰이면 그 부분만, 떼어 놓던 줄바꿈과 함께 빠진다(`cutWrittenParts`, `takeWrittenText`). 같은 문장을 일부러 다시 쳤어도 그 문장은 남고, 부분 뒤의 공백이나 CRLF가 있어도 빠진다. 글로 찾았을 때는 다시 친 문장이 대신 빠지거나, 공백 때문에 찾지 못해 새 판정에 또 쓰였다. 실패해도 옛 자리에 다시 생기지 않는다(`draftsMovedOff`). 사본을 연 팝오버도 함께 맞춘다(`closeTakenReason`). 남는 글이 없으면 닫히고 상태 줄이 `이유는 이전 판정 #15 채택에 저장됨 · 지금 판정은 #16 보류 — <대상>`을 알린다. 팝오버에 초점이 있었으면(친 칸이든, Enter를 누르고 기다리던 칸이든) 초점은 그 줄의 이유 버튼으로 가고, 이어 친 숫자는 판정 키로 받지 않는다(`KEY_GUARD`). 남는 글이 있으면 그 글만 칸에 두고 `이유 일부는 이전 판정 #15 채택에 저장됨 · 초안에는 나머지를 남겼습니다 — <대상>`을 알린다. 전에는 저장된 사본만 지우고 열린 칸의 글은 그대로 두어, Enter나 넘어가기가 그 글을 새 판정에 썼다. 사본을 쓰기 전에는 옛 판정에 아직 들어갈 수 있는 것을 먼저 끝낸다. 옛 판정의 쓰기가 돌면 그 답을 기다리고(`waitForKinWrites`), 답을 잃은 쓰기가 있으면 그 핀을 다시 읽어 판으로 판정한다(`checkLostWrites`, `hasLanded`). 들어갔으면 그 부분이 빠지고 남은 글만 쓴다. 남는 글이 없으면 쓰지 않는다. 판이 그 쓰기를 보낸 판 그대로면 아직 들어가지 않았을 뿐, 길 위에 남은 요청이 나중에 들어갈 수 있다. 그래서 사본을 쓰기 전에 그 핀에 울타리를 친다(`fenceLostWrites`). 그 판에 묶어 메모를 그대로 다시 쓰는 편집이다. 받아들여지면 판이 하나 올라 늦게 도착한 옛 요청은 `409`로 거절되고, 사본을 쓴다. `409`면 그사이 무엇이 먼저 들어간 것이므로 응답의 지금 핀으로 다시 판정한다. 옛 요청이 먼저 들어갔으면 그 부분이 빠진다. 울타리는 지금의 편집 계약(`base_rev`가 다르면 `409`, 받으면 `rev` +1, [api.md](api.md) §핀 수정 (`/api/pins/{id}/edit`))만 쓰고 메모를 바꾸지 않는다. 그 핀에 `edited_at`이 새로 적혀 `pins.md`에 `수정됨`이 붙는다. 다시 읽기만으로 판정했을 때는 판이 그대로인 것을 들어가지 않은 것으로 보아 사본을 새 판정에 썼고, 그 뒤 도착한 옛 요청이 같은 이유를 앞 판정에도 남겼다(#327). 핀을 읽지 못하거나 울타리의 답을 잃으면(5xx, 다른 거절도) 아무것도 쓰지 않고 초안을 그대로 두며, 상태 줄이 `이유 저장 실패 · 서버에 닿지 않습니다`(거절이면 그 까닭)를 [다시 시도]와 함께 알린다. 답을 잃은 울타리가 들어갔으면 다음 판정에서 그 판 뒤의 변경 하나가 메모를 바꾸지 않은 것이므로 옛 쓰기로 읽히지 않는다. 답을 잃은 쓰기의 기록은 옮길 때도(저장 뒤, 실패한 판정 취소, 새로 읽기) 그 부분에 따라간다. 전에는 옮기면서 버려, 옛 판정에 이미 들어간 이유가 새 판정에도 쓰였다. 거꾸로 사본이 새 판정에 먼저 쓰이면 옛 판정의 실패와 그 [다시 시도]가 사라진다(`RETRY_NOTICES`). 누르면 같은 이유를 옛 판정에도 썼다. 사본의 쓰기가 답을 잃어도(5xx도) 사라진다(`handOnCopy`). 그 쓰기는 새 판정에 들어갔을 수 있으므로, 이유는 사본의 [다시 시도]로만 쓴다. 옛 판정의 [다시 시도]를 남겼을 때는 그것이 옛 판정에 쓰고, 길 위의 사본 요청도 새 판정에 들어갈 수 있었다. 옛 판정의 [다시 시도]가 사본의 쓰기가 도는 동안 눌리면 그 답을 기다린 뒤 남은 글만 쓴다. 저장 뒤 앞 판정의 초안을 새 판정으로 옮길 때는 더 엄격하다. 이유는 한 판정에만 남는다. 앞 판정의 이유 쓰기가 아직 돌면 초안은 옮기지 않고 그 쓰기를 먼저 끝낸다(`settleWriteOnto`). 쓰였거나, 답을 잃었어도 핀을 다시 읽어 들어갔으면(판 규칙) 그 이유는 앞 판정에 남고 상태 줄이 `이유는 이전 판정 #15 채택에 저장됨 · 지금 판정은 #16 보류 — <대상>`을 알린다. 들어가지 않았으면(거절, 500, 핀 없음도) 초안이 새 판정으로 가고(새 판정이 줄의 판정이 아니거나 초안·팝오버가 있으면 쪽의 초안) 앞 판정의 실패와 [다시 시도]는 사라지며, 그 쓰기가 아직 들어갈 수 있으면(판이 그대로) 초안은 그것을 앞 판정에서 옮긴 부분의 증거로 지니고 가 새 판정에 쓸 때 위의 울타리를 친다. 지니지 않았을 때는 그 초안이 새 판정에 쓰인 뒤 옛 요청이 앞 판정에 들어갔다. 상태 줄이 `판정 #15 이유는 저장되지 않아 지금 판정의 초안으로 옮겼습니다 · 줄의 [초안 있음]이 엽니다`를 [보기]와 함께 알린다. 다시 읽기가 실패하면 아무것도 정하지 않고 [다시 시도]가 다시 읽는다. 곧바로 옮기면 들어간 쓰기나 그 뒤의 [다시 시도]가 같은 이유를 두 판정에 남겼다(RC 실패 시험, 네 순서 가운데 셋). 저장한 이유를 고치던 팝오버가 새 판정을 따라갈 때는 그 사람의 글만 옮긴다(`ownReasonText`). 저장된 메모에 있던 남의 덧붙인 줄(`(추가 HH:MM) …`)은 옛 판정에 그대로 두고 새 판정의 이유로 베끼지 않는다. 접어 두었거나 팝오버 없이 남은 초안을 옮길 때도 같다(`ownText`, `draftMovedOff`). 전에는 접은 초안이 남의 줄까지 새 판정의 초안으로 가져갔다. 고치지 않았으면 아무것도 옮기지 않는다. [되돌리기]로 되살린 판정이 더 새 판정 밑에 서면 팝오버를 열지 않고 그 초안을 쪽의 초안으로 옮겨 줄이 표시하고 상태 줄이 알린다(`afterVerdictRestore` → `placeFailedCancelDraft`). 다시 읽을 때도 줄의 지금 판정(내 열린 판정)이 아닌 판정의 초안은 쪽의 초안으로 옮긴다(`restoreKeptDrafts`). 그래야 `줄의 [초안 있음]이 엽니다`가 참이고, 떠날 때 묻는다. 상태 줄이 실패 다음에 `판정 #17 이유는 (이 쪽의) 초안으로 남겼습니다 · 줄의 [초안 있음]이 엽니다 — <대상>`을 [보기]와 함께 알린다. [보기]는 그 줄을 화면에 들이고(휴대폰에서는 줄 전체를 시트 막대 위로) `초안 있음`에 초점을 둔다(저장된 이유보다 먼저, `showDraftLine`). 더 새 팝오버는 글과 초점을 그대로 지킨다. 그 팝오버가 같은 줄에 있어도 초점을 줄로 옮기지 않는다. 옮기면 이어 친 숫자가 판정 키가 되었다. 누른 뒤 그 쪽의 `판정 취소`는 0.8초 동안 기다린다(`CANCEL_HOLD`, `aria-disabled`). 같은 자리에 앞선 판정의 `판정 취소`가 바로 서므로, 두 번 누르기나 빠른 두 번 탭이 판정 둘을 거두지 않게 하려는 것이다. [되돌리기]를 누른 뒤에도 그 쪽의 `판정 취소`는 답이 온 지 0.8초가 지날 때까지 기다린다(`holdCancel`). 줄의 [되돌리기] 자리에 앞선 판정의 `판정 취소`가, 이어서 되살린 판정의 것이 서므로, 두 번 누르기의 두 번째가 판정을 다시 거뒀다. 버튼은 그 판정의 요소라(`data-id`) 판정이 바뀌면 새 요소가 되고, 초점이 있었으면 PDF 영역으로 간다. `agent` 역할(D16)과 `viewer` 역할에는 없다. 서버도 에이전트의 판정 핀 삭제를 `403 verdict_human`으로 거절한다.
- **카드와 편집 카드.** 판정 핀의 카드는 태그 줄 맨 앞에 `판정 채택` 배지를 단다(질문 배지와 같은 모양, 색 없이 글자가 뜻을 진다). 그림 문서의 판정 카드는 배지들 뒤에 대상 그림의 이름을 단다(`.vd-target`, `verdictTarget`): 지도의 그 쪽 제목(`[후보] PL26 · …`, 메타 `pages[i].title`), 제목이 없거나 다른 문서의 카드면 `그림 <id>`다. 한 줄에서 말줄임으로 자르고 설명이 그림 id를 말한다. 방금 보류한 그림을 목록에서 찾게 하려는 것이다. 접힌 카드의 배지 줄과 완료 행에도 같다. 검토 대기 카드와 완료 행에도 같다. 낱말의 이름은 그 카드의 문서 낱말 파일에서 찾는다([모든 문서]에서 다른 문서의 카드도 제 문서의 이름). 메모가 비면 메모 줄을 그리지 않는다. 배지가 이미 그 핀이 무엇을 바라는지 말하기 때문이다(접힌 카드의 미리보기 줄은 그 배지다). 메모가 있어도 접힌 카드의 미리보기는 배지와 대상 그림 이름으로 시작하고, 메모 첫 줄은 그 아래 한 줄로 잇는다(`.sum-note`, 말줄임). 메모가 미리보기를 다 차지하면 무슨 판정인지, 어느 그림인지 접힌 카드에서 보이지 않았다. `pins.md`의 `(판정만)`은 계약이라 그대로다. 판정 핀끼리의 겹침 배지(`#4와 같은 범위`)는 쪽 판정 줄이 두 핀을 실제로 보이는 곳에서만 뺀다: 화면의 문서이고 낱말이 `page: true`이며 두 핀이 같은 쪽 줄에 세어질 때다. 줄이 이미 순서를 보인다(`dropPageLineOverlaps`). 줄이 없는 곳(`page: false`, 낱말 파일이 없어짐, [모든 문서]의 다른 문서 카드)에서는 배지가 그대로다. 판정 핀과 보통 핀 사이, 보통 핀끼리의 겹침 배지는 그대로다. 편집 카드는 종류·질문 제안·제안 수정·범위 사다리·범위 발췌·[위치 다시 잡기]를 숨기고 메모와 담당만 고친다(`.edit.verdict`, 서버의 `verdict_fixed`와 같은 규칙). 판정 핀 카드의 [삭제]는 [지우기]다(`cardActs`). 낱말 파일이 `삭제`를 판정 낱말로 쓰면 `판정 삭제` 배지 곁의 [삭제]가 그 판정처럼 읽혔기 때문이다. 하는 일은 [삭제]와 같다(휴지통, 카드 자리의 [되돌리기]). 설명은 판정을 거두는 것이고 같은 대상의 앞선 판정이 다시 지금 판정이 된다고 말한다. 이름은 동작 줄의 다른 이름처럼 두세 음절이다. 넓은 화면의 동작 줄은 같은 폭의 칸이라 `핀 지우기`는 348px 패널에서 두 줄로 꺾였다. 좁은 화면에서는 [삭제]처럼 아이콘만 보이고 이름은 `aria-label`과 설명에 있다.
- **앞선 판정 표시.** 같은 대상에 더 새 판정이 있는 판정 핀의 카드는 판정 배지 곁에 `이전 판정 · #4로 대체됨`을 단다(`로`·`으로`는 번호를 읽은 소리를 따른다). `#4`는 지금 판정의 카드로 가는 링크다(뷰어의 링크 모양 `.pin-ref`, 누르면 그 카드를 펴고 깜빡인다). 열린 카드·검토 대기 카드·완료 행이 모두 같다. 접힌 카드(좁은 화면의 아코디언)는 미리보기 줄이 판정 배지와 이 표시다. 메모가 있으면 그 뒤에 글자로 `메모 있음`을 붙이고(색만으로 말하지 않는다), 메모는 펼치면 보인다. 이때 미리보기 줄은 글을 줄 수로 잘라 내지 않는 배지 줄이라 `#4` 링크가 터치에서 44px을 다 받는다(`.sum-vd`). 펼치면 태그 줄의 것이 보이고, 화면에는 늘 하나만 있다. 완료 행은 폭과 관계없이 두 줄이다. 첫 줄은 번호·판정 배지·이 표시이고 [답글]이 그 끝에 붙는다. 둘째 줄은 쪽·영역(`2쪽 영역`, 다른 카드처럼 `2쪽`)·참조·시각이다. 한 핀의 사실이 여러 줄로 흩어지지 않고, [답글]이 패널 밖으로 밀리지도 않는다. 가장 좁은 화면에서 번호가 길어 첫 줄도 넘치면 그 줄만 접고, [답글]은 여전히 끝에 둔다. 무엇이 지금 판정인지는 쪽 판정 줄과 같은 함수가 정한다(`verdictOrder`, D4: 대상마다 번호가 가장 큰 판정 핀. 지운 것은 빼고 닫힌 것과 [확인]이 되돌리기를 기다리는 핀은 센다). [확인]을 기다리는 핀은 마지막으로 받은 목록에 아직 검토 대기로 있을 때만 센다. 그사이 다른 창에서 지웠으면 다음 목록에서 빠진다. 그 [확인]의 [되돌리기]도 마지막 목록을 따른다. 아직 검토 대기면 그 목록의 핀을 제자리에 되돌리고, 그사이 지워졌으면 되돌리지 않고 상태 줄에 `핀 #N 은 그사이 다른 곳에서 지워졌습니다`를 알린다. 다시 열렸거나 다른 곳에서 확인됐으면 이미 제 목록에 있다. 순서는 목록이 바뀔 때 한 번 세우고, 카드마다 핀 번호로 지금 판정을 찾는다(색인). 대상은 위치로만 푼다(`verdictTargetOf`). 쪽 전체(쪽 판정 줄과 같은 규칙), 그림 문서의 그림(`el.path[0]`, 지도에서 그 그림이 사라져 어느 쪽에도 없어도 같은 그림끼리 순서를 센다), LaTeX 문서의 같은 파일·같은 줄 범위(`lo`·`hi`가 똑같을 때, 영역 핀과 위치가 낡은 핀은 빼고)다. 줄 번호는 후보일 뿐이다. 서버는 열린 핀의 줄만 지금 원문에 다시 맞추고 닫힌 핀의 줄은 그대로 두므로, 두 핀이 모두 열려 있거나 앵커(저장할 때 그 범위의 첫·끝 줄 글)가 같을 때만 같은 줄로 본다(`sameLines`). 그렇지 않은 닫힌 핀은 저만의 대상이라 표시가 붙지 않고, 다른 핀의 지금 판정으로도 세지 않는다. 풀리지 않는 핀에는 달지 않는다. 그래서 이 표시는 에이전트가 대상을 푸는 규칙을 대신하지 않는다([domain.md](domain.md) §판정 핀). 쪽 판정 줄이 없는 곳(`page: false`, LaTeX 문서)에서도, [모든 문서]의 다른 문서 카드에서도 단다(그 문서의 핀끼리 센다). 제 색이 없는 중립 배지이고 글자가 뜻을 진다. 읽개에는 `같은 대상에 더 새 판정 #4가 있습니다 — 에이전트는 가장 새 판정만 실행합니다`, 링크에는 `지금 판정 #4 카드로 갑니다`를 준다. 새 판정이 오거나, 지금 판정을 지우거나, 그 저장을 되돌리면 목록을 다시 그릴 때 따라 바뀐다(`SupersededMarker`).
- **역할과 언어.** `viewer`·`agent` 역할에는 판정 버튼이 없고 쪽 판정 줄의 글만 보인다. `agent` 역할에는 판정 핀 카드의 [지우기], 쪽 판정 줄의 `판정 취소`, 휴지통 행의 [되살리기]도 없다. 서버가 늘 `403 verdict_human`으로 거절하기 때문이다(D16, `isAgentRole`). 판정 없는 핀의 버튼은 그대로다. 낱말은 원고의 말이라 `translate="no"`이고 글자로만 넣는다. 둘레의 말은 `ui_en.json`으로 옮기고, 버튼 이름은 `채택 판정으로 저장 — 3쪽`처럼 대상을 말한다(이름은 그리는 코드가 화면 언어로 만든다).

확인은 [`test_viewer_verdicts.py`](../../src/limn/viewer/tests/test_viewer_verdicts.py)다. 떠 있는 줄(`FloatingLine`: 키 큰 쪽의 위·가운데·끝, 읽는 쪽의 줄만 뜨고 그림을 말함, 줄 안의 저장 칩·마크 위, 작성 중, 휴대폰 시트, 겹친 패널, 초점이 가도 스크롤 없음), 키(`Keys`: 읽는 쪽의 낱말과 표시, 두 번 누르기, 글 칸·대화상자·작성 중, 스크롤 직후의 키가 새 쪽에 감, 스크롤 없이 확대·축소한 뒤에도 표시한 쪽에 가는 키, 문서 맨 끝에서 마지막 쪽을 말하는 쪽 번호와 그 쪽에 가는 키, 읽는 쪽이 바뀌면 풀리는 확정), 이유(`Reason`·`ReasonAgentRole`: 클릭 뒤 `이유 추가`와 Enter, 키 뒤 초점과 칸 안의 숫자, Esc 뒤 같은 쪽 줄의 초점, 확정 뒤의 칸, 되돌리기, 두 번째 저장으로 옮긴 초안, 읽는 쪽이 떠날 때 저장, 다른 문서, 새 빌드, 키보드를 재는 브라우저, 밝은 테마의 구분선, 휴대폰 키보드, `agent` 역할), 그림 대상(`FigureTarget`: 작성 패널의 요소 판정이 그림의 판정, 옛 요소 판정을 줄이 셈, 카드의 그림 이름), 줄의 세부(`LineDetails`: 칩 하나, 누른 줄의 실패, 휴대폰 44px, `verdict: false` 쪽), 줄의 배치(`LineLayout`: 넓은 화면에서 이전 판정과 이유가 있어도 한 행, 마우스 32px과 8px·16px 간격과 구분선, 폴더블에서 16px 떨어진 `confirm` 낱말의 44px, 두 테마의 테두리 3:1, 쪽 왼쪽에서 시작하는 줄, 자르지 않는 그림 식별자, 지금 판정을 덮지 않고 접히는 저장 칩, 확정을 기다리는 낱말의 설명 없음), 펼친 폴더블 세로(`FoldablePortrait`: 펼친 시트 윗변의 줄, 이유를 칠 때 접는 이름·칩·상태 버튼, 초점이 있던 칸이 사라진 뒤 풀리는 접기, 접힌 판정 카드의 배지와 그림 이름), 늦게 오는 웹 글꼴(`LateFont`, Chromium·WebKit·Firefox: 대체 글꼴로 잰 상태 폭을 다시 잼, 글꼴을 기다리던 저장의 [되돌리기]가 글꼴이 오자마자 상태 줄에 섬, WebKit에서 메모리가 정리된 뒤에 온 글꼴로도 다시 잼), RC 재시험의 배치 지적(`RcLayoutFixes2`: 양 끝까지 닿는 터치 영역, 첫 저장에 움직이지 않는 낱말, 도구 막대를 피하는 시트 배너, 위 줄이 이름 행을 잃어도 제자리에 남는 새 읽는 쪽), RC 검수의 배치 지적(`RcLayoutFixes`: 키보드가 올라온 팝오버 버튼의 첫 탭, 낱말을 옮기지 않는 칩, 컨트롤을 덮지 않는 칩과 4초까지의 멈춤, [이유 추가] 뒤 움직이지 않는 문서, 위끝 줄의 팝오버, 확정 대기의 4.5:1, 상태 버튼 누름 영역과 떨어진 낱말, 화면 위 키보드, 연필과 확정 대기 글, 위험 동작 간격, 터치 44px과 이유 칸 테두리, 스크롤마다 배치를 읽지 않는 칩 검사, 빽빽한 행에서 누름이 더한 것에 자리를 내주는 이전 판정 링크, 1280에서 세 자리 핀의 [되돌리기]에 비키는 [이유 추가])도 본다. 줄 다듬기(`LinePolish`)는 키로 저장한 줄이 어느 쪽을 읽든 같은 행인지와, 영어 데스크톱에서 이전 판정 링크가 다 보이거나 수만 보이고 잘리지 않는지를, 쪽 경계 키(`EdgeKeys`)는 줄 없는 쪽에서 누른 Tab이 쪽을 움직이지 않는지를 본다. 줄이 제 쪽의 것으로 읽히는지(`LineBelongsToItsPage`)는 다섯 크기에서 제 쪽에 붙고 다음 쪽에서 먼 낱말, 보이는 순서대로 가는 Tab과 쌓이고 풀릴 때 남는 초점, 누름에 움직이지 않는 낱말과 쪽, 떠 있는 줄에서 바닥 밑으로 가는 행과 그 줄의 초점(Enter로 이유를 다시 여는 것까지)·칩, 화면에 보이는 자리에만 서는 칩, 한 행 줄·쌓인 줄·떠 있는 줄 어디서도 낱말을 옮기지 않는 실패 글, 이유를 쓰는 동안 행을 바꾸지 않는 터치 줄, 남의 판정 위에서도 그 첫 행에 보이는 확정 대기 글과 [되돌리기], 확대한 뒤에도 제자리에서 보이는 모든 행, 꺾인 상태 글에서 홀로 서지 않는 점, 스크롤이나 이유 쓰기로 다시 그려도 맞는 점과 막대 밑 행의 표시, 막대 위에 서는 초안 [보기], 줄마다의 이름과 쪽 번호 없는 그림을 본다. 누름이 겨눈 것에 닿는지(`PressesLandWhereAimed`)는 저장 직후 0.8초의 두 번째 누름과 그 끝, 거둔 판정을 다시 세우지 않는 두 번째 누름, 되살린 판정을 다시 거두지 않는 두 번째 누름, 확정을 기다리는 동안 돌린 화면에서 새 폭에 맞추는 줄, 문서 맨 위에서 확대한 뒤에도 누르는 포인터 밑에 남는 낱말, 읽는 쪽이 바뀌어도 제자리인 `판정 취소`, 눌린 낱말의 글이 비키는 때와 서는 자리, 확정 대기 글이 차지하는 행, 겨우 들어가는 한 행이 누름에 쌓이지 않는 것과 거기서 비키는 차례, 핀 패널을 닫은 화면에서 메시지가 와도 제자리인 낱말, 잘리지 않는 초점 고리, 낱말이 행을 꽉 채운 줄(320px의 다섯 낱말까지)의 `confirm` 낱말을 본다. 다시 맞추는 줄(`LineFittedAgain`, Chromium·WebKit·Firefox)은 다시 맞춰도 같은 꼴과 낱말 자리, 이유를 열고 닫아도 제자리인 그림과 낱말, 문서 끝까지 내린 화면에서 누르고 다시 그려도 움직이지 않는 마지막 그림과 낱말을 본다. 작성 패널의 판정 줄(낱말이 있을 때만, 저장 요청과 레코드, 꺼지는 까닭, 편집 카드), 쪽 판정 줄(쓰던 선택·메모가 남음, 줄 글의 상태와 `이전 판정`, 닫힌 #42가 #41을 되살리지 않음, 눌린 낱말과 다른 낱말의 설명, 마크의 대체 경로, 되돌리기와 처리 중 알림, 쪽에 묶인 두 번 누르기, 쪽 목록과 배지, `page: false`), `viewer` 역할, 320px의 낱말 다섯과 44px 누름 영역, 모든 터치 크기의 키보드, 리뷰 수정(`ReviewFixes`: 실패 뒤 [다시 저장]이 판정을 지키는지, [확인] 되돌리기 동안의 순서, 저장이 끝난 뒤 새 선택의 버튼, 키보드 저장 뒤의 초점, 다른 문서 카드의 낱말 이름, 링크의 밑줄, 휴대폰의 버튼 줄), 의도 세대(`ConfirmationRoundFixes`), 앞선 판정 표시(`SupersededMarker`), 기능 시험 다시 하기의 지적(`RetestFixes`: 모든 크기에서 누를 수 있는 저장 칩, 첫 목록 전의 쪽 줄, `agent` 역할의 [삭제]·[되살리기], 줄을 바꾼 낱말의 폭), 판정 취소(`Cancel`·`CancelAgentRole`: 누르자마자 앞선 판정이 지금 판정, 상태 줄의 [되돌리기], 마지막 판정, 내 열린 판정에만, 잡힌 판정의 알림, 두 번 누르기, 실패와 [다시 시도], 카드의 [지우기], 휴대폰의 떠 있는 줄과 제자리 줄, 휴대폰의 떠 있는 줄에서 눌린 낱말로 거두기, 차분한 위험 색, 칩이 선 동안의 설명, `agent` 역할), 저장 칩 위의 설명 상자(`TipAfterSave`), RC 시험의 지적(`RcFixes`: PDF 영역의 Tab, 미끄러지는 동안의 키, 문서를 오간 뒤의 받아 둔 누름, 다른 곳에서 거둔 판정과 그 뒤의 숫자, 다시 읽은 접은 초안, 답을 잃은 지우기, 메모 전체를 보이는 충돌과 판을 지키는 바꾸기, 새 이유 전의 다시 읽기, 되살렸지만 밀린 판정, 카드 편집의 덮어쓰기, 팝오버 밖 Tab, 카드 삭제 뒤 초점, 조용히 옮긴 되돌리기, 답을 잃은 판정·작성 패널 판정·취소, 쓰는 중의 [접기]와 설명, 이름, 줄의 [되돌리기], #N의 카드), 이유 칸의 드문 순서(`ReasonRaces`: 줄이 없는 문서로 갈 때, Enter의 쓰기가 도는 동안 넘어갈 때 한 번만 씀, 넘어갈 때 실패한 저장의 [다시 시도], 실패한 Enter, 서버가 쓴 뒤 잃은 답과 판 충돌, 고친 초안의 다시 시도, 답을 잃은 초안을 고친 글, 메모에 같은 글이 있어도 닿지 않은 쓰기는 덧붙임, 남의 같은 글을 갈아 치우지 않는 고친 초안, 접거나 새로 읽은 초안이 아는 잃은 쓰기, CRLF 줄이 붙은 들어간 이유, 실패한 취소가 돌려주는 이유, 자리를 빼앗긴 실패한 취소의 초안, 줄의 새 저장과 그 판정 이유의 쓰기를 기다리는 실패한 취소, 이유가 가는 동안의 취소), 켜고 끄기(`OnOff`: 눌린 낱말과 채움, 다시 눌러 거두기와 [되돌리기], 위험 색 채움과 한 번에 거두기, 키, 두 번 누르기, 남의 판정·처리된 판정), 저장 중의 누름(`RapidPresses`: 마지막 누름, 이미 지금 판정인 낱말), 키와 이유(`ReasonKeys`: Enter 전의 숫자는 판정을 바꾸고 연 뒤의 숫자는 글, Esc 뒤 숫자와 따라가는 초안, 빈 칸의 숫자와 입력기 조합), 입력기 조합(`ReasonComposition`: 음절을 조합하는 사이에 들어온 저장에도 남는 같은 칸·글·조합, 음절을 조합하는 동안 기다렸다가 쪽을 다시 지은 새 칸의 쓰던 글과 초점, 이어 친 글의 저장, 조합 중에 실패한 저장이 한 번 남기는 초안), 초안을 잃지 않음(`ReasonDrafts`: 두 번 누르는 Esc, 터치의 [닫기], 다시 읽기와 `beforeunload`, 판정 취소와 저장 칩의 [되돌리기], 거절된 쓰기, 너무 긴 이유), 저장한 이유 고치기(`ReasonEdit`: 다시 열고 바꿈, [지우기]와 [되돌리기], 빈 칸의 Enter), 저장하지 못한 이유(`ReasonNotSaved`: 데스크톱과 휴대폰의 팝오버가 말하는 저장·지우기의 실패와 까닭, 한 번 읽는 경보, 답이 오지 않는 쓰기), 팝오버(`ReasonPopover`: 줄 위에 서고 줄을 높이지 않음, `저장 안 됨`과 체크), 팝오버 밑의 쪽 끝(`ReasonRoom`: 제자리 줄과 떠 있는 줄에서 덮인 만큼 내리면 쪽 끝이 비키고 줄은 그 자리, 열고 닫을 때 움직이지 않는 줄과 다음 쪽, 다시 올리면 제자리와 거둔 여백, 닫은 뒤 어느 쪽으로 스크롤하든 제 쪽으로 돌아가는 줄, 그 길에 다시 열거나 글이 늘거나 저장 실패의 글 위에 열어도 제자리인 낱말, 낮게 선 줄이 그릴 때마다 같은 행을 보이는 것, 떠 있는 자리보다 낮지 않은 붙는 자리, 판정 패널로 옮긴 줄의 덩어리에 남지 않는 여백, 다음 쪽 위에서만 두 테마 모두 아랫변을 두는 줄, 키와 클릭으로 열고 Esc로 닫아도 스크롤하지 않는 쪽과 앵커를 잡지 않는 줄 잼, 지키는 행이 있는 위 줄을 다시 재도 제자리인 읽는 쪽, 펼친 폴더블 터치), 확정의 기다림(`ArmWait`: 4초 안내와 풀린 뒤), 리뷰 수정(`ReviewRound`: 연 때의 판으로 쓰는 고치기와 지우기, 실패한 지우기의 팝오버, 문서별 저장 중 상태, Tab과 닫을 때의 초점, 눌린 낱말의 체크와 설명, [접기], 연필과 이름), 쪽 경계의 키(`EdgeKeys`: 읽는 줄에서 Shift+Tab으로 들어온 곳에 돌아가기, 그 전에 지나는 읽는 쪽의 마크, 휴대폰의 위치 버튼과 도구 줄, 다른 문서에서 들어온 곳은 잊음, 이름 있는 PDF 영역, 경계가 아닌 칸의 Tab은 줄을 읽지 않음), 그리고 기능 시험의 지적(`FunctionalUiFixes`: 마우스로 확대한 쪽의 줄, 줄이 바뀌는 사이와 분 단위 시각을 건너는 누름, `#N`의 44px과 이름, 저장 중 Tab과 번호가 바뀐 링크의 초점, 판정을 버린 뒤의 배너, 다시 고르는 동안 꺼진 버튼과 까닭, 줄이 세는 판정의 마크, 좁은 영어 패널, 확정 풀림 알림, 새 빌드, 칩의 낱말)을 본다.

### 판정 패널

넓은 데스크톱에서 PDF 영역이 쪽 옆에 충분한 여백을 남기면, 쪽 판정 줄은 쪽마다 아래에 서지 않고 쪽 오른쪽 여백의 세로 패널 하나(`#pv-panel`)가 된다. 쪽 아래에는 한 행 요약(`.pv-sum`)만 남는다. 그림 문서는 100%(인쇄 크기)로 열려 2560에서 쪽이 화면의 40%쯤만 쓰는데, 판정 줄은 쪽 아래에 서고 떠 있는 줄은 PDF 영역 바닥에 붙어 그림 아래끝을 가렸다. 쪽 옆의 넓은 여백은 비어 있었다. 실행 정본은 [`js/verdict/view-panel.ts`](../../src/limn/viewer/js/verdict/view-panel.ts)와 [`css/verdict-panel.css`](../../src/limn/viewer/css/verdict-panel.css)이고, 줄의 낱말·상태·이유·칩·키는 §판정 핀의 규칙을 그대로 쓴다.

- **켜는 때.** 넓은 대역(`lay-wide`)에서 쪽 줄이 있는 문서(낱말 파일의 `"page": true`)일 때만 켠다. 여백은 PDF 영역 안쪽 폭에서 쪽 폭(문서에서 가장 넓은 쪽 폭 × 지금 배율)을 뺀 값이다. 문서 하나에 한 값이라 읽는 쪽이 정하지 않고, 폭이 다른 쪽을 지나며 스크롤해도 패널이 켜지거나 꺼지지 않는다. 가장 흔한 폭으로 재면 더 넓은 쪽의 덩어리가 패널 여백까지 더해 PDF 영역보다 넓어졌고, 쪽들의 열이 그만큼 넓어져 모든 쪽이 오른쪽으로 밀려 패널 밑에 들어갔다. 360px 이상이면 패널로 가고, 328px(패널 280 + 간격 24 + 왼쪽 최소 24) 아래로 내려가야 쪽 아래 줄로 돌아온다. 그 사이에서는 지금 모양을 지킨다(`PANEL_ENTER_ROOM`, `PANEL_EXIT_ROOM`, `shouldStandBeside`). 창 폭, 핀 패널을 열고 닫기, 패널 폭 끌기, 목차 접기, 확대가 모두 이 값을 바꾼다. 이유 칸에서 음절을 조합하는 동안에는 모양을 바꾸지 않고 조합이 끝나고 그 조합을 끝낸 키가 올라오면 바꾼다(§판정 핀의 **저장이 도는 동안의 Enter**). 경계에 걸친 폭에서 모양이 오가며 쪽 높이가 깜빡이지 않게 32px를 둔다. 예를 들어 1920은 핀 패널을 열어도 켜지고, 1680은 핀 패널을 닫았을 때만 켜지며, 1440 이하는 켜지지 않는다. 펼친 폴더블·태블릿·휴대폰 대역은 켜지 않는다(지금 동작 그대로). 바뀔 때는 모든 줄이 가고 새 줄이 오므로 사람이 가진 것을 넘긴다(`startBesideTurn`, `settleBesideTurn`, `finishBesideTurn`). 읽는 쪽은 옮기는 동안 잡아 둔다(`HELD_READING_PAGE`). 새 빌드가 쪽을 다시 짓는 동안에도 읽던 자리가 돌아올 때까지 잡아 둔다(`BUILD_READING_PAGE`). 새 열에서 위쪽 요약 줄이 오기 전에 읽으면 다음 쪽이 읽는 쪽이 되어 패널에서 쓰던 이유가 저장되고 닫혔다. 덩어리 높이가 쪽마다 4px씩 달라, 배치에서 읽으면 먼 쪽에서 앞 쪽이 읽는 쪽이 되고 쓰던 이유가 Enter 없이 저장되었다. 읽는 선 아래의 지점을 그대로 되돌리므로(위끝이 아니라 읽는 선에서 잰다) 보이는 쪽이 움직이지 않는다. 읽는 선이 쪽 사이 틈에 있으면 다음 쪽 위끝까지의 거리도 되돌린다. 새 틈이 그보다 좁으면 읽는 쪽이 바뀌지 않는 데까지만 되돌린다. 줄과 요약의 높이가 달라 쪽 사이 틈이 바뀌므로, 읽는 선이 다음 쪽에 있을 때 PDF 영역 위끝에 걸린 앞 쪽은 그 차이만큼 움직인다. 지키는 것은 읽는 쪽이다. 터치에서 대역이 정해지기를 기다리는 200ms 동안은 줄을 옮기지 않는다(`shouldStandBeside`). 옛 대역의 좁아진 폭에서 옮기면 줄이 쌓여 틈이 커지고, 뒤따르는 다시 맞춤이 그 틈 위의 앞 쪽을 자리로 삼아 읽는 쪽이 밀린다. 저장 칩은 그 핀의 새 자리로 가고(없으면 [되돌리기]가 상태 줄로), 열린 이유의 글·캐럿·초점도 새 칸으로 옮겨 이어 치는 숫자는 글이다. 쪽 폭이 다른 새 빌드가 쪽을 다시 지으며 문턱을 넘겨도 같다(`restoreReasonFocus`). 번호를 기다리는 팝오버와 쓰기가 나간 팝오버도 그대로 넘어간다. 줄의 다른 컨트롤(낱말, `#N`, [이유 추가], [판정 취소] 등)에 있던 초점은 옮겨 간 그 쪽 줄의 같은 컨트롤로 간다(`findControlAgain`). PDF 영역으로 보내면 문턱을 오간 뒤 Enter가 그 컨트롤의 뜻을 잃었다. 그 쪽의 줄이 더는 보이지 않으면(패널이 다른 쪽을 보이면) 초점은 PDF 영역으로 간다. 확대가 문턱을 넘기면 줄은 다음 프레임에 옮긴다(`sizePageLines`는 옮기지 않는다). 확대는 호출 뒤에 자리를 되돌리므로, 그 안에서 읽는 쪽을 읽으면 다른 쪽이었다.
- **쪽의 자리.** 쪽마다의 덩어리(`.pgw`)가 [여백 | 쪽 | 여백] 격자가 되고, 오른쪽 여백은 패널과 간격(304px) 이상이다. 두 여백이 다 그만큼 되면 쪽은 지금처럼 가운데에 서고, 모자라면 모자란 만큼만 왼쪽으로 간다. 그래서 2560이나 핀 패널을 닫은 1920에서는 쪽이 움직이지 않는다. 쪽 폭이 섞인 문서에서는 문서 전체에서 가장 넓은 쪽 하나가 패널을 켜는 여백과 패널의 자리를 정한다. 읽는 쪽의 폭은 어느 것도 바꾸지 않는다. 폭이 다른 쪽들은 가장 넓은 쪽의 축에 선다. 좁은 쪽은 오른쪽 여백에 폭 차이의 절반을 더 두므로(`--pg-w`, `--pg-max`), 쪽을 넘겨도 쪽과 패널이 옆으로 움직이지 않는다.
- **패널의 자리와 내용.** 패널은 읽는 쪽(구획 띠와 쪽 수가 가리키는 쪽, 키가 닿는 쪽: PDF 영역 위끝에서 `readingDepth` 아래, §판정 핀의 **키**)의 줄이다. 그 쪽의 축에 선 가장 넓은 쪽의 오른쪽 끝에서 24px, PDF 영역 위 여백 높이에 서서(`placePanel`) 스크롤해도 같은 자리에 있다. 쪽들의 칸 끝에 높이 없는 칸(`#pv-panel-at`)을 두고 PDF 영역 위끝에 붙인다(`position: sticky`). 창에 고정하지 않는 것은 패널이 PDF 영역의 스크롤 사슬에 남아야 하기 때문이다. PageDown·PageUp·화살표·Home·End와 휠이 패널 위에서도 줄에서처럼 브라우저의 보폭으로 쪽을 움직인다. `position: fixed`였을 때는 사슬 밖이라 키 저장 뒤 초점이 패널에 있으면 쪽이 움직이지 않았고, 다음 숫자가 같은 쪽의 판정을 바꾸었다. PDF 영역이 보이는 높이보다 길어질 때만(짧은 창, 긴 충돌 메모) 안에서 스크롤한다(`.pv-tall`). 평소에 스크롤러로 두면 패널 아래에 서는 눌린 낱말의 설명이 잘리고, 그 상자 때문에 스크롤 막대가 생겨 행 폭이 줄었다. 안에서 스크롤하는 동안 휠과 스크롤 키는 패널 안을 끝까지 움직인 뒤 쪽을 움직인다. 키보드가 초점을 둔 컨트롤은 초점 고리까지 통째로 패널의 보이는 곳에 들어온다(`revealFocused`, `scroll-padding`). 핀 패널을 닫으면 그 도구 줄·배너·상태 줄이 PDF 영역 오른쪽 아래에 카드로 뜨는데, 패널은 그 위에서 끝나고 그만큼 안에서 스크롤한다(`findPanelFoot`). 패널 아래쪽이 카드 밑에 들면 상태 줄의 안내가 이유 칸의 마지막 줄과 초점 고리를 가렸다. 누름으로 둔 초점은 패널을 움직이지 않는다. 포인터 아래에서 패널이 움직이면 이유 칸을 누른 자리와 캐럿이 어긋난다. 이유 팝오버의 Tab 고리는 스크롤 없이 초점을 옮겨 첫 낱말과 칩이 보이지 않았고, 브라우저의 Tab은 컨트롤의 가장자리만 패널 가장자리에 맞춰 고리를 잘랐다. 팝오버가 열린 동안 Tab이 팝오버와 그 줄을 도는 것은 줄과 같고, [접기]·[저장]·Esc로 고리를 나간다. 읽는 쪽이 바뀌면 같은 패널을 그 쪽의 줄로 다시 채운다(`fillPanel` → `fillPageLine`). 바뀐 것만 그 자리에서 고치므로 쪽 안에서 스크롤하는 동안 패널은 다시 그려지지 않는다. 안은 위에서부터 쪽 이름(`6쪽 · PL17`, 그 아래 제목 두 행. 제목이 짧아도 두 행 자리를 둔다), 낱말 버튼, 가는 선 아래의 상태(`판정 #7 채택 · 처리 대기`), 이유(제 행), `판정 취소`·이전 판정 링크·`되돌리기`, 실패 글, 저장 칩, 이유 팝오버 순이다. 낱말이 이름 바로 아래에 있어, 91쪽 내내 화면의 같은 자리에서 누른다. 패널은 행을 줄이거나 한 행으로 맞추지 않는다(`fitPanel`): 280px에 모든 것이 다 들어간다. 낱말은 줄의 몫을 똑같이 나눠 가져, 눌린 낱말의 체크가 쪽마다 낱말을 옮기지 않는다. 한 행에 선 낱말들은 확정을 기다리는 낱말이 넓어져도 그 행을 지키고(`.pv-words-row`, `fitPanel`), 두 행에 선 낱말들은 기다리는 낱말이 제 폭을 지킨다(§판정 핀의 **한 행과 쌓기**). 상태 글이 꺾이는 자리의 점은 쌓인 줄에서처럼 보이지 않는다(`markLooseDots`). 패널에서 눌린 낱말은 마우스를 올려도 아무것도 띄우지 않는다. 설명은 길게 누르면 상자로 보이고(`data-tip-press`), 패널 아래의 맥락(`지금 채택 판정 · 다시 누르면 판정 취소`, 그 낱말의 `aria-describedby`)은 누른 직후 몇 초 동안과 키보드 초점이 있을 때만 선다. 상자는 낱말 위, 곧 쪽 이름 위에 서서 이름을 가렸고 아래 맥락과 같은 말을 되풀이했다. 패널의 다른 설명 상자(눌리지 않은 낱말, `#N`, [판정 취소] 등)는 글을 그대로 두고 패널 왼쪽, 그 컨트롤과 같은 높이에 선다(`data-tip-at="left"`). 위에 서면 이름을, 아래에 서면 컨트롤을 가렸다. 쪽과 패널 사이 틈보다 넓어 쪽 위에 걸치므로, 두 테마 모두 테두리와 짙은 그림자로 떠 있는 상자임을 보인다(`.tip-beside`). 왼쪽에 자리가 없으면 평소 자리에 선다. 쪽 아래 줄은 그대로다. 상태·이유·[판정 취소]는 왼쪽 끝이 같다. 판정을 받지 않는 쪽(목록 쪽, 비교판)이 읽는 쪽이면 제목이 어떤 모양이든 한 꼴로 이름을 댄다. 이름 행에는 쪽(`2쪽`)만, 그 아래에는 지도의 제목 전체(있을 때만, 두 행 자리를 잡지 않는다), 그 아래에 `이 쪽은 판정을 받지 않습니다`가 선다(`quietPageTitle`). 판정 쪽처럼 제목을 첫 ` · `에서 나누면 비교판은 `6쪽 · 비교판`, 목록 쪽은 `2쪽`만 보였다. 그런 쪽이 잇달아도 이름은 구획 띠처럼 그 쪽을 따른다(`isPanelStale`). 패널은 문서의 쪽 판정을 모두 대신하므로 어떤 판정 핀도 쪽 크기 마크를 그리지 않는다.
- **칩과 팝오버.** 저장 칩과 이유 팝오버는 패널 흐름 안, 상태 아래에 선다. 그래서 위의 낱말이 움직이지 않고 칩이 컨트롤을 덮지 않는다. 팝오버는 제 테두리를 그리지 않는다(패널이 상자이고, 안의 틀은 칸 하나다). 읽는 쪽이 바뀌어 패널이 다른 쪽을 보이면, 앞 쪽 판정의 칩은 마크가 그려지지 않은 칩처럼 [되돌리기]와 함께 상태 줄로 간다(`chipAway`). 이유 초안 규칙(옮겨 가면 쓴 것을 저장, [접기]는 `초안 있음`, Esc 두 번이면 버림)은 줄과 같다. 저장 안 된 초안의 [보기] 단추(`showDraftLine`)는 그 쪽을 읽는 자리로 가져와 패널의 `초안 있음`에 초점을 둔다. 다른 쪽 판정을 상태 줄의 [되돌리기]로 되살려도 지금 쓰는 칸은 건드리지 않는다. 그 판정의 초안은 제 것으로 남아 요약의 `초안 있음`이 말하고, 그 쪽이 읽는 쪽이 될 때 연다(`reviveReason`). 패널이 보이지 않는 쪽의 세션을 만들면 이 쪽의 글이 저장되고 칸이 닫혔으며, 다음 판정이 그 초안을 앞 쪽에 썼다.
- **키와 초점.** 키 `1`–`5`·Enter·Esc는 지금 읽는 줄과 같다. 키는 누른 순간의 배치에서 읽는 쪽을 읽고, 패널이 아직 그 쪽을 보이지 않으면(스크롤 뒤 다음 프레임 전) 먼저 채운 뒤 누른다. 키의 저장이 나가 있는 동안 그 줄의 어느 컨트롤에서든 Enter는 그 판정의 이유를 연다(`KEY_SAVE_OUT`, `openPendingReason`). 초점이 있던 낱말을 누르면 판정이 하나 더 생겼다(줄에서도 같다). 숫자로 판정을 거두는 답을 기다리는 동안 그 줄의 Enter와 Space는 아무 일도 하지 않는다(`CANCEL_OUT`). 그동안 줄은 앞선 판정을 보이는데, Enter가 그 판정의 이유를 열거나 그 판정까지 거두었다. 답이 8초 안에 오지 않으면 줄은 키를 다시 받고 상태 줄이 그렇게 말한다(`CANCEL_ANSWER_WAIT`, 상태 줄 동작의 `NOTICE_ACT_WAIT`와 같은 상한). 늦은 답은 그대로 처리하되 초점은 옮기지 않는다. 저장이 나가 있는 줄의 `Enter 이유 쓰기`·[이유 추가]도 새 판정을 기다린다(`openReason`). 목록을 다시 읽기 전이면 옛 판정에 묶여 이유가 그쪽에 저장되었다. 낱말이 화면의 같은 자리에 있어도 `confirm` 낱말의 첫 누름은 그 쪽에 묶인다. 첫 누름 뒤 다음 쪽으로 넘어가 같은 자리를 누르면 그 쪽의 첫 누름이 될 뿐 저장되지 않는다. PDF 영역이나 쪽 밖(구획 띠의 쪽 버튼, 목차)에서 Tab을 누르면 패널의 첫 컨트롤(첫 낱말)로 간다. 패널 안 Tab 순서는 보이는 순서(낱말 → `#N` → 이유 → `판정 취소` → 이전 판정 → 칩)다. 패널의 초점은 그 쪽의 것이다. 읽는 쪽이 바뀌면 다시 채우기 전에 초점을 PDF 영역으로 옮긴다(`leavePanelPage`, 줄의 `moveFocusOffPage`와 같은 규칙). 다시 그리기가 초점이 있던 컨트롤을 없애면 초점은 그 줄의 컨트롤로 간다. 상태 줄의 [되돌리기]는 메시지와 함께 사라지므로 키로 누르면 초점이 읽는 쪽 줄로 오고, 이유를 치는 중에 마우스로 눌러도 초점은 칸에 남는다. 채우기는 같은 요소를 다음 쪽의 것으로 바꾸므로, 초점을 두면 Enter·Space가 사람이 고르지 않은 쪽의 판정을 저장하거나 거두었고, 사라지는 컨트롤은 초점을 아무 데도 남기지 않았다. 패널 첫 컨트롤의 Shift+Tab은 읽는 쪽에 핀 마크가 있으면 그 마크로 가고(줄에서처럼. `markStops`), 없거나 첫 마크에서는 들어온 곳으로 돌아간다(`findOutStop`). 마크의 마지막 칸에서 Tab은 패널로 온다. 요약을 눌러 들어왔으면 돌아가는 곳은 그 요약이다. Esc는 패널의 컨트롤에서 초점을 PDF 영역으로 넘긴다(`confirm` 낱말의 대기를 먼저 풀고, 팝오버의 Esc는 팝오버의 것이다). 마지막 컨트롤의 Tab은 쪽을 움직이지 않고 핀 패널(그 손잡이)로 나간다. 다음 쪽 판정은 PageDown으로 다음 쪽을 읽는 쪽으로 만들어 간다. 초점이 패널에 있어도 스크롤 키는 쪽을 움직이고(글 칸의 키는 칸의 것이고, 단추의 Space는 단추를 누른다), 읽는 쪽이 바뀌면 초점은 PDF 영역으로 간다.
- **요약 줄.** 판정을 받는 쪽마다 쪽 아래에 한 행: `6쪽 · PL17 · 판정 #7 채택 · 처리 대기`(없으면 `판정 없음`). 패널은 읽는 쪽만 보이므로, 그 쪽에 저장 안 된 이유 초안이 있으면 줄의 표시 대신 요약이 `초안 있음`을 단다. 높이가 하나라서 판정이 바뀌어도 읽는 쪽이 바뀌어도 쪽이 움직이지 않는다. 폭은 쪽 폭과 같고 제 폭을 보태지 않는다(`width: 0`, `min-width: 100%`). 가운데 칸은 내용 폭이라, 작은 쪽보다 넓은 요약이 칸을 넓혀 저장이나 `초안 있음`이 쪽을 옮기고 문턱이 세지 않는 패널 여백을 먹었다. 넘치는 상태 글은 끝이 말줄임으로 잘리고 식별자는 잘리지 않는다. 이름은 그 글에 `판정 패널로`를 붙인 것이다. 읽는 쪽의 요약은 굵다(`.on`, 굵기만 바뀌고 높이는 그대로). 누르면 그 쪽을 읽는 자리로 가져오고(`bringPage`: 쪽이 읽는 선보다 길면 위끝을 PDF 영역 위 여백에, 짧으면 읽는 선에 가운데를 맞춘다) 초점을 패널로 옮긴다(`goToSummaryPage`). Tab 칸은 아니다(`tabindex=-1`). 키보드는 패널을 쓴다. 터치에서는 44px를 받고 눌린 표시가 있으며, 길게 누르면 그 글을 보이고 뗄 때 움직이지 않는다(`data-tip-press`). 화면에서 먼 요약은 먼 줄처럼 브라우저가 건너뛴다(`.pv-far`, 높이가 정해져 있어 쪽이 움직이지 않는다).
- **터치.** 넓은 대역의 터치 화면에서도 켠다. 행 사이를 넓혀 `#N`과 그 아래 컨트롤이 저마다 44px을 받고, 이유를 치기 시작해도 이름을 접지 않아 낱말이 움직이지 않는다.
- **이동.** 쪽 목록, 목차, 카드 [보기]는 그 쪽을 읽는 선 아래에 놓는다. 그림 쪽은 그 그림 위끝에 도착하고, 읽는 선은 그 그림 안에 떨어진다(§그림 쪽 도착). 먼 쪽으로 미끄러지는 동안(숫자 키와 Enter를 받지 않는 구간, `isAutoScrolling`) 패널은 떠난 쪽을 그대로 보이고, 닿은 뒤 한 번 채운다(`heldPanelPage`). 지나는 쪽마다 채우면 패널이 쉬지 않고 바뀌어 어지러웠다. 패널이 보이는 읽는 쪽, 굵은 요약, 열린 이유, 키의 쪽도 함께 기다리고(그사이 핀 목록을 다시 읽어도 그렇다), 구획 띠는 지나는 쪽을 그대로 말한다. 멈추면(그 미끄러짐의 `scrollend`, 없으면 가드가 끝날 때) 패널과 구획 띠와 키가 같은 쪽을 말한다. 휠·터치·스크롤 키로 사람이 쪽을 잡으면 다음 프레임부터 따라간다. 판정 카드의 [보기]는 그 쪽을 읽는 자리로 미끄러지게 하고, 패널이 그 쪽을 보일 때 깜빡인다(`jumpToPageLine`, `flashPanelOn`). 미끄러지기 시작할 때 깜빡이면 떠나는 쪽이 깜빡이고 닿기 전에 끝났다.
- **돌아가기.** 여백이 모자라면 쪽 아래 줄로 돌아가고, 그 줄은 §판정 핀의 규칙을 따른다(쪽마다 줄, 떠 있는 읽는 줄, 한 행과 쌓기, 먼 줄 건너뛰기). 패널과 요약 줄은 사라지고 덩어리는 다시 한 열이다.

확인은 [`test_viewer_verdict_panel.py`](../../src/limn/viewer/tests/test_viewer_verdict_panel.py)다. 문턱과 히스테리시스(창 폭, 핀 패널, 확대), 쪽 자리(가운데·모자란 만큼 왼쪽), 읽는 쪽 따라가기(다시 그리지 않음, 덩어리 높이 불변), 다음 프레임 전의 키, 패널 안의 Enter·Esc·이유 팝오버와 초안, 스크롤 키와 휠, 문턱을 넘을 때의 이유·칩·읽던 자리(창 폭, 확대, 핀 패널, 쪽을 다시 짓는 새 빌드, 음절을 조합하는 동안 기다리는 이동, 번호를 기다리는 팝오버, 나간 쓰기), 쪽을 다시 지어도 남는 읽는 쪽과 패널의 이유, 저장이 도는 동안의 Enter(패널과 줄 모두), 다른 쪽 [되돌리기], 패널 안 칩과 쪽이 바뀔 때의 칩, `판정 취소`·`되돌리기`, 답이 늦은 [되돌리기](상태 줄의 글, 늦은 성공·실패를 한 번, 초점과 그사이 저장한 판정, `LateAnswer`), 이전 판정 링크의 초점, Shift+Tab·Tab, 요약 줄, 쪽 목록·목차·카드 [보기], 문서 전환, 밝게·어둡게 대비, 저장 실패(끊김·500·409), 판정을 받지 않는 쪽, 다음 쪽의 같은 자리를 누른 `confirm` 낱말, 같은 자리의 두 번째 누름에 닿는 `confirm` 낱말(두 행에 선 낱말도)과 그동안 그대로인 다른 행, 상태 글에서 홀로 서지 않는 점, 요약 줄이 이름을 말하는 쪽의 쪽 번호 없는 그림, 줄이 옮겨 갈 때의 이유 칸·칩·읽던 자리, 다른 쪽의 초안, 설명 상자와 스크롤, 보기 전용 역할, 영어, 1400 화면과 폴더블·휴대폰의 쪽 아래 줄, 판정을 받지 않는 쪽의 이름 꼴, 패널에서 눌린 낱말의 설명, 먼 이동의 한 번 채우기와 카드 [보기]의 깜빡임, 폭이 섞인 문서(가장 넓은 쪽이 정하는 여백, 문턱 근처에서 스크롤할 때의 켜짐·한 축·패널 자리·옆 스크롤), 긴 이유로 안에서 스크롤하는 패널(Tab 고리의 초점 고리, 누름의 초점, 나가는 길, 휠과 키), 마우스로 누른 저장 칩 [되돌리기]의 초점을 본다. CI의 데스크톱(1400×850)은 패널을 켜지 않으므로 이 파일의 시험은 1920×1080을 직접 연다. 먼 요약 건너뛰기는 [`test_viewer_verdict_scroll.py`](../../src/limn/viewer/tests/test_viewer_verdict_scroll.py)의 `ManySummariesWhileThePdfScrolls`다. Firefox와 WebKit에서의 핵심 흐름은 [`test_viewer_cross_browser_panel.py`](../../src/limn/viewer/tests/test_viewer_cross_browser_panel.py)다([verification.md](verification.md) §판정 패널과 목차의 엔진 검사).

### 그림 문서의 판정 대상

그림 문서는 쪽마다 그림 하나다. 그래서 뷰어는 그림 문서의 판정 핀을 그 핀의 그림, 곧 요소 경로의 뿌리 `el.path[0]`에 대한 판정으로 센다(`figureRootOf`). 그림 자체에 찍은 판정(`el.path`가 `[el.id]`)이든 그 안의 요소에 찍은 옛 판정이든 같은 그림이면 한 대상이고, 순서는 번호가 가장 큰 핀이다. 쪽 판정 줄, `이전 판정` 표시, 쪽 크기 마크와 [보기]가 모두 이 규칙을 쓴다. 그 저장소의 에이전트가 대상 ID를 `el.path[0]`으로 풀기 때문에, 화면이 보인 판정과 실행되는 판정이 같아진다. 그림이 지금 어느 쪽에 있는지는 메타 `pages[i].figure`(지도의 쪽 사실)로 찾고, 지도를 읽지 못하면 핀 요소의 지금 쪽(`pinPlace`)으로 찾는다(`figurePageOf`). 지도에서 그 그림이 사라졌으면 어느 줄에도 세지 않는다. 작성 패널의 판정은 처음부터 그림의 쪽 전체 판정으로 저장한다(§판정 핀). 서버의 `pins.md` `(쪽 전체)`는 여전히 `el.path`가 `[el.id]`인 핀만 표시하므로, 옛 요소 판정 핀은 줄에는 세어지되 `(쪽 전체)`가 붙지 않는다. 출처: [ADR-0022 D1–D3](../adr/0022-figure-verdict-target.md#결정).

### 그림 쪽 도착

그림 문서의 쪽은 머리와 글 칸(목적·결과·메모 같은 칸) 아래에 그림이 있다. 쪽 맨 위에 도착하면 그 칸들이 그림을 첫 화면 밖으로 밀어낸다. 그래서 지도가 그 쪽의 그림 몸체를 밝힌 쪽에는 그림 위끝에 도착한다. 그림 몸체는 id가 `<그림 id>/@figure`인 요소다([api.md](api.md) §그림 요소 지도 (`limn-figure-map/1`)). 서버는 그 위끝을 메타 `pages[i].figure_top`으로 준다. 그 위에서 끝나는 요소 가운데 가장 낮은 아래끝도 `pages[i].figure_above`로 준다.

- **도착하는 길.** 목차 항목, 쪽 번호 칸(쪽 목록 팝오버, 이동 시트)의 Enter, 쪽 목록의 줄, 카드 [보기]가 쪽에 도착한다(`arrivePage`). 판정 카드의 [보기]는 도착한 뒤 그 쪽의 판정 줄이, 넓은 데스크톱에서는 판정 패널이 깜빡인다(`jumpToPageLine`). 마크가 그려진 요소 핀의 [보기]는 쪽이 아니라 그 마크로 간다. 손으로 하는 스크롤은 그대로다.
- **자리.** 그림 위끝을 PDF 영역의 비어 있는 위끝(`popoverFreeArea`) 아래에 둔다. 그 사이에 쪽의 24pt까지(`FIGURE_ROOM_POINTS`)를 남긴다. 그림 바로 위의 이름 줄(`PL18 · 지금 판`, `본문 Fig. D3`)은 제 요소가 없어서, 위끝에 바로 붙이면 그 줄이 반쯤 잘려 보였다. 남기는 높이는 위 요소의 아래끝(`figure_above`), 그런 요소가 없으면 쪽 위끝을 넘지 않고, 적어도 8px이다(`figureTop`). 쪽 위끝을 넘겨 남기면 크게 확대했을 때 쪽 위끝이 읽는 선 아래로 내려가, 읽는 선이 앞 쪽을 읽는다. 쪽 단위라 확대해도 이름 줄 하나다. 쪽 끝 가까이에서는 읽는 선이 그 쪽에 남게 덜 올리고, 문서 끝에서는 스크롤이 닿는 데까지만 간다(목차 제목의 자리와 같은 `spotTop`). 확대는 바꾸지 않는다. 짧은 화면에서는 그림 밑 캡션을 보려면 조금 스크롤해야 할 수 있다.
- **멈춘 뒤 다시 잰다.** 미끄러짐의 자리는 출발할 때 정하는데, 가는 동안 위쪽 배치가 움직일 수 있다. 판정을 저장한 뒤 목록을 다시 읽으면 줄 수백 개를 다시 그리느라 미끄러짐이 1초 넘게 멈춘다. 그러면 가드(`JUMP_TARGET`)가 풀려 스크롤 고정(anchoring)이 돌아오고, 그 조정이 그림을 수십~수백 px 어긋나게 했다. 그래서 모든 미끄러짐(쪽 번호·쪽 목록·목차·카드 [보기]의 이동. 그림이 없는 쪽과 그림이 없는 문서도)은 제 자리를 재는 함수와 함께 시작하고, 쪽이 멈출 때마다(스크롤 없이 120ms, 가드가 내려간 뒤) 그 자리를 다시 잰다. 쪽 열(`#doc`)의 높이가 바뀔 때도 스크롤 없이 다시 잰다(`ResizeObserver`). 줄을 다시 그리는 동안 고정을 끄는 줄 그리기(`holdPageView`)나 제 높이로 다시 그려지는 먼 줄은 아래를 밀어도 스크롤을 일으키지 않기 때문이다. 어긋났으면 남은 만큼 다시 미끄러진다(`arrivalSettle`, `glideTo`라 가드와 고정 끄기도 다시 건다). 많아야 세 번이고, 바로잡을 때마다 그 미끄러짐이 멈춘 뒤로 2초를 다시 센다. 바로잡는 미끄러짐이 도중에 끊기면 가드가 2초쯤 뒤에야 풀리므로, 처음 멈춘 때부터 세면 그 자리를 재지 못하고 남은 거리만큼 못 미친 채 끝났다. 미끄러지는 동안에는 줄 맞춤이 읽는 쪽을 손으로 붙들지 않는다(`letLineBlocks`). 스크립트의 스크롤 쓰기는 부드러운 스크롤을 그 자리에서 끝내기 때문이다. 움직인 만큼은 멈춘 뒤에 잰다. 스크립트가 무언가를 보여 주려고 PDF 영역을 스크롤하면(검색 결과, 마크, 고른 상자, 판정 줄, 다른 문서) 입력이 없어도 진행 중인 이동과 함께 놓는다(`endJumpForScroll`). PDF 글을 다 읽는 순간에 나타난 검색 결과가 미끄러지는 도중에 와도 되돌리지 않는다. 화면에 보이는 것을 그대로 두려고 쓰는 스크롤(`restoreAnchor`, `letLineBlocks`, `setSelectMode`, `zoomRestore`, `settleBesideTurn`)은 자리와 함께 움직이므로 놓지 않는다. 새 스크롤 쓰기는 [`test_viewer_scroll_writes.py`](../../src/limn/viewer/tests/test_viewer_scroll_writes.py)의 목록에 분류해 넣어야 한다. 한 번 제자리에 멈춘 뒤에 자리는 그대로인데 쪽만 움직였다면 배치가 아니라 다른 무언가가 옮긴 것이므로 놓는다. 즉시 이동은 지켜볼 미끄러짐이 없고 줄 맞춤이 그 자리에서 쪽을 붙든다. 아무도 시키지 않은 어긋남만 바로잡는다. 그사이 사람이 무엇이든 하면(어디서든 누르기·키·휠·터치·트랙패드 핀치, 창 크기 바꾸기, 모든 확대) 놓는다(`arrivalLetGo`). 카드의 마크, 검색 결과, 확대, 다른 쪽처럼 그 동작이 시작한 이동을 되돌리면 안 되기 때문이다. 쪽 위의 스크롤(`HAND_ON_PAGES`), 다른 문서, 쪽이 숨은 때도 놓는다. 새 도착이 오면 그것으로 바뀐다.
- **쪽 맨 위로.** 쪽 머리부터 읽고 싶으면 같은 곳을 한 번 더 누른다. 쪽이 그 그림의 도착 자리에 멈춰 있을 때 같은 쪽으로 다시 도착하면(같은 목차 항목, 같은 쪽 줄이나 번호, 같은 카드의 [보기]) 쪽 맨 위로 가고, 한 번 더 누르면 그림으로 돌아온다. 미끄러지는 동안 누른 것은 그림으로 간다. 따로 단추를 두지 않았다. 그림을 가리지 않고, 이미 누른 그 자리를 다시 누르면 되기 때문이다.
- **읽는 쪽.** 그림 위끝이 영역 위에 서므로 읽는 선(영역 위끝에서 `readingDepth` 아래, 160px까지)은 그 그림 안에 떨어진다. 그래서 절 표시줄과 쪽 수, 키 `1`–`5`, 떠 있는 판정 줄, 판정 패널이 모두 도착한 쪽을 말한다. 모든 도착은 미끄러짐(`glideTo`·`glideInto`)이라, 닿기 전에 누른 숫자 키는 받지 않는다(§판정 핀의 **키**). 움직임 줄이기면 도착은 그 자리로 바로 가고, 지켜볼 미끄러짐이 없어 키도 기다리지 않는다(§설명과 접근성). 미끄러지는 도중에 설정을 켜고 다른 쪽으로 가면, 그 즉시 이동이 앞 미끄러짐의 가드(`JUMP_TARGET`·`IS_GLIDING`)도 함께 풀어 키를 받는다(`armGlide`). 풀지 않으면 `scrollend` 가 앞 목적지를 기다려 키를 계속 받지 않았다.
- **그림 몸체가 없는 쪽.** 목록·연구 질문 쪽, `@figure` 요소를 내지 않는 그림 저장소의 쪽, LaTeX 원고와 보기 전용 PDF의 쪽은 지금처럼 쪽 맨 위에 도착한다. 다시 눌러도 그 자리다.

확인은 [`test_viewer_figure_arrival.py`](../../src/limn/viewer/tests/test_viewer_figure_arrival.py)(데스크톱·펼친 화면 841×673·882×1104·태블릿 1024×768·768×1024의 네 길, 다시 누르기, 몸체 없는 쪽, 키, 패널, 휴대폰, 연 뒤에 바꾼 움직임 줄이기 `MotionSetLive`), `test_viewer_search.OutlinePickFigure`(실제 PDF 목차), `test_queries`의 쪽 사실이다.

### 패널 폭과 시트 높이

| 항목 | 펼친 화면(`mid`) | 데스크톱(`wide`) |
| --- | --- | --- |
| 최소 | 300px — 터치 도구 줄이 한 줄에 들어가는 폭 | 280px |
| 최대 | 오버레이: 440px(화면 − 240px가 더 작으면 그 값). 문서 옆: 화면 − 488px(본문 480px + 손잡이 8px) | `min(80%, 화면 − 486px)` |
| 기본 | 330px | 348px |
| 단계(좁게·보통·넓게) | 300 · 330 · 50%(한계 안으로 제한) | 300 · 348 · 42%(한계 안으로 제한) |
| 기억 | `pinPrefs.sideMid`, 접힘은 `pinPrefs.midClosed` | `pinPrefs.side`, 접힘은 `pinPrefs.sideClosed` |
| 접는 문턱 T | 150px | 140px |

**손잡이.** 손잡이(`#grip`, `role=separator`)는 wide·mid 공통의 Pointer Events 구현 하나다.

- 폭 6–8px인 조절 영역 가운데에 경계선 한 줄(`--border-seam`)을 그린다. 양쪽 모두 문서와 패널 배경이 이 선에서 만난다. 헤더 아래부터 잰 높이의 정중앙에 20×28px 손잡이(바탕 `--popover`, 테두리 1px `--border-strong`)를 두고, 손잡이 안쪽 꺾쇠도 가운데에 둔다. 잡는 영역은 `::after`로 넓힌다. 터치는 히트 유틸리티(`.hit`)로 44px, 마우스는 12px이다. 막대를 누르면 실제 손잡이에 강조가 붙는다. 나란히 보기의 닫기 버튼은 이 누름 영역을 피해 안쪽에 놓는다. 터치의 44px는 막대의 PDF 쪽에 둔다(패널 손잡이는 왼쪽, 목차 손잡이는 오른쪽). 패널 쪽으로 넓히면 카드의 왼쪽 가장자리를 눌렀을 때 카드가 펼쳐지지 않고 패널 폭이 바뀐다. 그 대신 PDF 스크롤 상자(`#left`)가 오른쪽 여백을 넓혀 쪽이 히트 상자 밖에 놓인다. 문서 옆 패널 옆에서는 40px이고 왼쪽 여백도 같은 40px라 쪽이 칸 가운데에 온다. 작성 중인 오버레이 옆에서는 패널 폭 + 막대 8px + 40px, `wide`에서는 48px이다. 작성하지 않는 오버레이는 PDF 위에 떠 있어 쪽이 손잡이 밑에 놓인다. 그래서 그때의 터치 히트는 막대 가운데 그린 잡는 표시의 44×44px 칸뿐이고, 그 칸 위아래로 막대 왼쪽 36px 띠는 PDF를 고르고 스크롤한다. 막대의 높이 전체를 히트로 두면 그 띠의 PDF를 길게 눌러도 손잡이를 잡았다(`FoldOverlay`). 쪽 폭 맞춤은 터치에서 이 여백을 뺀 폭으로 계산하므로(`pdfAreaInnerWidth`·`fitWidth`, [폭 맞춤] 포함) 쪽 오른쪽 틈이 이 여백과 같다. 확대한 쪽을 오른쪽 끝까지 밀어도 같은 틈이 남는다. 스크롤 상자의 오른쪽 여백은 스크롤 범위에 들지 않으므로, 쪽 묶음(`#doc`)이 같은 값(`--doc-end`)을 제 여백으로 지니고 음수 여백으로 되돌린다. 그래서 쪽 오른쪽 끝을 세로로 밀면 PDF가 스크롤되고, 길게 누르면 고른다. 손잡이 막대는 `touch-action:none`이라 히트가 쪽 위에 있으면 그 끌기가 패널 폭을 바꾼다. 변경 보기에는 이 여백이 없다. 안내 줄과 diff가 손잡이까지 이어지므로, 변경 보기가 열려 있는 동안의 터치 히트는 겹친 패널에서처럼 막대 가운데의 44×44px 칸뿐이다. 막대 높이 전체를 히트로 두면 안내 줄 끝의 [확인]이 제 폭의 일부만 눌리고, diff의 오른쪽 36px 띠를 밀어도 스크롤되지 않고 손잡이가 잡힌다(`RevisionGuideClearOfGrip`). 목차 손잡이의 히트는 `#left`의 왼쪽 여백 44px 안에서 끝난다. 마우스의 여백과 쪽 폭은 그대로다. 마우스를 좁게 둔 것은 본문 스크롤바를 덮지 않기 위해서다. 넓은 화면의 목차 손잡이도 터치 44px, 마우스 24px이다(`TouchHandleHits`).
- 손잡이는 `touch-action:none`이라 끄는 동안 스크롤과 다투지 않는다. `setPointerCapture`로 손잡이 밖까지 따라간다. 끄는 동안 손잡이에 닿은 다른 손가락은 끌기를 넘겨받지 않고, 떼어도 누름으로 치지 않는다.
- 중간 폭에서도 핀 목록을 열면 같은 손잡이를 쓴다.

**끄는 동안.** 누르는 순간 손잡이의 설명(툴팁)을 닫아, 끄는 내내 PDF 위에 남지 않게 한다. 패널 폭만 바꾸고, `body.resizing` 동안에는 ResizeObserver가 다시 맞추지 않는다. 손을 떼면 한 번 `relayout`해 쪽 폭을 다시 맞춘다. 마크·선택 상자는 쪽 안 % 좌표라 저절로 제자리다. 보던 자리는 `topAnchor`로 지킨다.

**접기.** 손잡이를 오른쪽으로 끌어 패널을 접는다(`snapSide`). `requestedWidth`는 끌기 시작 폭 + (시작 x − 지금 x)이고 한계로 자르지 않는다. 문턱 T는 최소 폭의 절반(내림)이다.

| `requestedWidth` | 끄는 동안 | 손을 떼면 |
| --- | --- | --- |
| 최소 폭 이상 | 폭이 따라온다(최대까지) | 그 폭 |
| T 이상, 최소 폭 미만 | 폭은 최소에 멈추고 손잡이 막대가 주 색(`--primary`)이 된다 | 최소 폭 |
| T 미만 | 미리 보기: 패널 **내용**이 40% 불투명도(패널 상자가 아니다 — mid에서는 `#bar1`·`#sheet-grip`을 뺀 자식만), 커서 `w-resize`. T 위로 되돌리면 바로 풀린다 | 0.18초에 밀려 나가 접힌다. 저장 폭은 끌기 시작 폭 그대로라 다시 펴면 그 폭이다 |
| T 미만, 작성·편집·답글·위치 다시 잡기 중 | 접는 구역이 없다. 최소에 멈추고 커서 `not-allowed` | 최소 폭, 알림 없음 |

`pointercancel`이면 끌기 전 폭과 상태로 돌아간다. 놓았다는 이벤트를 시스템 메뉴나 대화 상자가 가져가면(macOS의 Ctrl+클릭), 버튼을 모두 뗀 마우스가 움직이는 순간 같은 길로 끝낸다(`releaseLost`). 목차·시트의 손잡이도 같고, 나란히 보기의 손잡이는 그때의 몫으로 남는다. 끄는 사이 화면을 돌리거나 펴서 패널이 시트로, 시트가 패널로 바뀌면 끌기는 거기서 끝난다. 새 배치는 그 배치의 상태 그대로 서고 폭도 높이도 저장하지 않는다. 끌어 접은 뒤에는 뒤따르는 click을 삼킨다(§모바일 레이아웃 유령 클릭). [핀]을 누르는 것은 분명한 뜻이라 작성 중에도 접힌다. 그때 [핀 N]에 작성 중 점(`.c-dot`, 주 색)이 붙고 이름에 '작성 중'이 붙는다. 메모는 숨었을 뿐 사라지지 않았다는 표시다(`draftOpen`).

**접힌 넓은 패널(`wide`).** 넓은 화면에서도 패널을 접을 수 있고, 접으면 이렇게 된다.

- 오른쪽 가장자리에는 6px 레일이 남고, 가운데에 펼치기 손잡이가 있다. 레일은 `#left` 옆의 flex 항목이다. 레일을 왼쪽으로 T 넘게 끌면 최소 폭으로 펴지고 그 뒤로는 따라온다. 레일을 한 번 누르거나 Enter를 누르면 전에 쓰던 폭으로 편다.
- 위쪽 탐색 줄에서 핀 버튼(`#nav-side`)은 설정 옆에 있다. 버튼을 눌러도 초점은 그 자리에 남는다. Markdown에서도 같다. 도구 줄의 [핀 목록]과 열린 핀 수, 작성 중 점, `aria-expanded`를 공유한다.
- 상태 칩 줄(`#bar2`)은 mid처럼 PDF 영역 오른쪽 아래에 카드로 뜨고, 알림도 그 위 PDF 영역 오른쪽 아래에 뜬다. 도구 줄(`#bar1`)은 문서 헤더에 남아 [PDF 재빌드]와 배율 조절, 메뉴를 그대로 쓸 수 있다.
- 새 선택은 핀 목록을 접어 둔 채로 메모만 받는다. 마크 배지, 알림·`#pin=` 링크, 검토 대기, 글 속 `#N`은 접힌 패널을 편다. 이렇게 편 것은 기억하지 않는다.
- 처음 끌어 접으면 한 번만 안내가 뜬다: '핀 패널은 오른쪽 위 [핀 N] 또는 Ctrl+\ 로 다시 엽니다'.
- 접거나 펴서 PDF 칸의 폭이 달라지면 쪽을 그 칸에 다시 맞춘다(밀려 드나드는 움직임이 끝난 뒤, `setPanelOpen`). 사람이 고른 배율은 그대로 두고, 읽던 자리도 지킨다. 그래서 접힌 채 맞춘 쪽이 패널을 연 뒤 옆으로 잘리지 않는다.
- 접힘은 기기마다 `pinPrefs.sideClosed`에 기억하고, 폭 저장값(`pinPrefs.side`)은 건드리지 않는다. 부팅할 때 `#pin=` 링크나 쓰던 초안이 있으면 접힌 패널을 편다.

**버튼과 키보드.** 핀 패널 경계를 한 번 누르면 패널을 접고, 끌면 폭을 조절한다. 패널 버튼에는 테두리나 그림자를 두지 않는다. 좁은 터치 화면에서는 패널 아이콘과 개수를 남기고, 열린 아래 시트는 [× 닫기]로 접는다. 다시 열면 이전 폭을 쓴다. 손잡이에 초점을 두고 Space를 누르면 좁게 → 보통 → 넓게 순으로 바뀐다.

키보드는 WAI-ARIA Window Splitter를 따른다(`gripKey`). 패널이 주 창이고 `aria-valuenow`가 그 폭이다.

| 키 | 펴져 있을 때 | 접혀 있을 때 |
| --- | --- | --- |
| Enter | 접는다 | 저장 폭으로 편다 |
| Space | 좁게 → 보통 → 넓게 순환 | 저장 폭으로 편다 |
| Home / End | 최소 / 최대 폭 | 최소 / 최대 폭으로 편다 |
| ← / → | 16px 넓히기 / 좁히기(최소 아래로는 접지 않는다) | ←는 최소 폭으로 편다 |

이 표의 키는 혼자 눌렀을 때만 손잡이의 키다. Alt·Ctrl·⌘와 함께 누르면 다른 키라 브라우저에 맡긴다(Alt+←는 뒤로 가기). 목차·시트·나란히 보기의 손잡이도 같다(`test_viewer_handle_keys.py`).

접히면 `aria-valuenow=0`, 이름은 '패널 폭 · 접힘'이다. **Ctrl/⌘+\**는 모든 폭에서 패널(`narrow`는 시트)을 펴고 접는다. 입력 칸 안에서는 받지 않는다. 초점이 패널 안에 있을 때 접으면 초점을 [핀 N]으로 옮긴다.

**화면 폭이 바뀔 때.** 접기·펴기로 화면 폭이 바뀌면 저장값은 두고 보이는 폭만 지금 한계 안으로 맞춘다. 다시 넓은 화면으로 가면 저장한 폭이 돌아온다.

**시트 머리.** 도구 줄은 52px다. 28px 컨트롤 위아래에 12px씩 두고, 위 여백 가운데에 32×4px 손잡이를 그린다. 접힌 상태에서는 가운데 44px 칸이 손잡이 영역이다. 펼치면 위 8px를 손잡이에 남기고 목록 탭의 44px 터치 영역은 그 아래에서 시작한다. 줄 어디를 끌어도 시트 높이가 바뀐다. 목록 도구가 있으면 그 아래에 40px 머리가 붙고 도구가 없으면 빈 줄을 남기지 않는다. 확인은 `PhoneTouchSizes.test_the_sheet_header_fits_in_92px_and_its_buttons_answer_44px`와 `BarChip`이다.

**시트 높이(narrow).** 도구 줄 안의 손잡이(`#sheet-grip`)나 도구 줄(`#bar1`) 전체를 끌면 높이가 바뀐다. 도구 줄의 버튼 위에서 세로로 8px 넘게 움직이면 시트 끌기가 되고 그 버튼의 click은 삼킨다(`#bar1`은 `touch-action: none`). 목록이 맨 위(`scrollTop` 0)일 때 내용을 아래로 끌면 시트가 내려간다(중첩 스크롤 넘기기, `pullDown`). 시트 안에서 따로 스크롤하는 목록(이동 시트의 쪽 목록과 목차)이 내려가 있으면 그 위의 끌기는 목록을 되돌리는 스크롤이고 시트는 그대로 있다. 이동 시트·[보기]·도움말·휴지통을 끌어 닫을 때도 같다(`test_viewer_nested_pull.py`). 포인터 스트림은 브라우저가 스크롤을 시작하면 끊기므로 이 경로는 터치 이벤트로 받는다. 끄는 중에 두 번째 손가락이 닿거나 시스템이 끌기를 가져가면 끌기 전으로 돌아간다. 접힌 시트를 펴던 끌기면 다시 접히고, 작성하느라 올라와 있던 시트면 그 높이로 선다.

손을 떼면 `sheetRelease`가 정한다.

- 화면 25% 아래로 내려놓거나 아래로 튕기면(24px 넘게, 0.5px/ms 이상) 접힌다. 작성·편집·답글 중이면 접지 않고 30%(`SHEET_MIN_FRACTION`)에 멈춘다. 쓰던 메모가 시트와 함께 숨지 않게 하려는 것이다.
- 위로 튕기면 다음 높이 단계로 간다.
- 그 밖에는 놓은 높이에 머문다. 닫기와 튕김은 보이는 높이의 비율로 가린다. 머무는 높이는 따로 정한다. 끝까지 끌어 가장 높은 자리(보이는 높이 − `--sheet-gap`, 문서 줄 바로 아래)에 막힌 채 놓으면 가장 높은 단계(1)다. 가장 높은 자리는 1보다 작은 비율이고 CSS는 높이를 1px 단위로 내려 그리므로, 그 비율로 두면 윗변이 문서 줄보다 1px 아래에 선다. 키보드가 올라온 채 끝까지 놓아도 1이다. 키보드가 있는 동안은 CSS가 보이는 높이 안으로 줄여 같은 자리에 세우고, 키보드가 내려가면 문서 줄 아래까지 다시 편다. 그보다 낮은 자리에서 놓으면 보인 높이에 0.5px를 더한 비율을 1/10000 단위로 둔다. 내려 그려도 놓은 그 픽셀에 서기 때문이다(`shownSheetFraction`, `test_viewer_sheet_release.py`).
- 접힌 시트에서 위로 끌거나 탭하면 펴진다.
- 펴진 시트를 탭하면 낮게(45%) → 보통(64%) → 높게(휴대폰은 화면 − 48px, 태블릿 시트는 화면 − 탐색 줄)로 순환한다. 손잡이에서 Space로도 순환한다.
- 작성하는 동안 휴대폰 시트는 저장된 높이가 80%보다 낮으면 80%로 올라온다(§패널 정리 작성 패널의 순서). 태블릿 시트는 키보드가 올라오거나 제안 문안 칸이 열려 위치 줄부터 메모 칸(판정 줄이 있으면 판정 줄, 열렸으면 제안 문안 칸)까지와 저장 줄이 들어가지 않을 때만 들어갈 만큼, 60%까지 올라온다. 둘 다 기억하지 않는다.
- 기본 높이는 휴대폰 64%, 태블릿 시트 45%다. 높이는 화면 높이 비율로 휴대폰은 `pinPrefs.sheetF`, 태블릿 시트는 `pinPrefs.sheetFTab`에 따로 기억한다. 접은 폴드에서 고른 높이가 펼친 화면의 기본값을 덮지 않게 하려는 것이다. 휴대폰과 태블릿 시트 사이를 오가면 펴짐·접힘은 그대로이고 높이만 각자의 값으로 바뀐다. 키보드가 올라오면 CSS가 보이는 높이 안으로 줄인다.

### 목록 구획

**열린 핀 · 검토 대기 · 완료** 중 하나를 탭으로 고른다. 같은 컨트롤(`#sheet-tabs`)을 옆 패널에서는 목록 위에, 아래 시트에서는 펼친 시트의 도구 줄에 둔다. 아래 시트에서는 탭 위아래 여백을 8px씩 두어 펼치기 전과 닫기 버튼의 높이를 맞춘다. 태블릿 시트의 탭은 글자에 맞춰 묶고, 휴대폰에서는 상태와 닫기 버튼을 뺀 나머지 폭에 펼친다. 시트 위 양 끝은 직각이다. 데스크톱에서 작성 창과 목록을 함께 열면 긴 메모는 작성 창 안에서 스크롤해 목록의 고정 머리 아래에 카드 조작 공간을 남긴다.

**도구 줄(`#list-tools`)은 탭 아래 한 줄이다.** 왼쪽에 순서 메뉴(§목록 순서), 오른쪽에 그 목록에서 쓰는 동작이 선다. 검토 대기의 [골라서 확인], 완료의 [결과로 읽기], [나를 부른 핀 N], [모든 문서], 핀을 찾는 돋보기(§핀 찾기), 데스크톱의 [핀 다시 읽기]다. 카드를 연이어 읽는 동안에는 [이전 핀]·[다음 핀]도 이 줄에 있다. 순서·거르기·동작을 줄마다 나누면 첫 카드가 그만큼 아래로 밀리기 때문이다. 이름은 탭이 이미 말하므로 구획 머리(`.sec-head`)는 보일 동작이 있을 때만 그린다. 보일 도구가 없으면 줄도 없고, 좁은 폭에서 다 들어가지 않으면 둘째 줄로 넘어간다. 줄은 목록 위에 붙어 남는다. 그 높이를 `--tools-h`로 재어, 그 아래 붙는 구획 머리와 목록으로 스크롤하는 이동이 모두 줄 밑에서 멈춘다(`--list-top`).

처음에는 열린 핀을 보인다. 첫 목록에 현재 문서의 열린 핀이 없고 검토 대기가 있으면 검토 대기를 먼저 연다. 탭 선택과 목록별 스크롤 위치는 이 창에서 기억한다. 창 크기 변경이나 주기적인 새로 읽기가 탭을 초기화하지 않는다. 입력 중인 답글의 핀이 다른 탭으로 옮겨 가면 답글을 따라간다.

목록을 다시 읽을 때 `loadPins()`는 핀과 휴지통을 가져오고, `derivePinLists()`는 한 응답의 열린 핀·검토 대기·완료와 현재 문서의 행을 순수하게 가른다. `applyPinLists()`가 전환 알림, 작성 중인 입력, 화면 갱신을 맡는다. 이미 적용한 새 응답보다 늦게 도착한 옛 응답은 버린다. 핀이나 휴지통 읽기 중 하나라도 실패하면 화면을 부분 갱신하지 않는다. 기다리던 이전 성공 응답은 적용할 수 있고, 자동 동기화는 읽지 못한 `pins_rev`를 다음 폴링에서 다시 확인한다. 더 나중에 시작한 읽기가 먼저 적용되면 앞선 읽기는 그 응답을 그리지 않고 `false`로 끝난다. 목록과 스크롤 자리는 새 읽기가 그린 대로 남는다. 자동 동기화도 이 `false`를 그 `pins_rev`를 읽지 못한 것으로 보고 다음 폴링에서 다시 읽는다. 읽은 목록으로 이어서 무언가를 하는 쪽은 `loadPinsNow()`로 읽는다. 이 함수는 자기 읽기든 그것을 앞지른 새 읽기든 호출 뒤에 시작한 읽기가 목록에 적용됐는지를 돌려준다. 그래서 `false`는 읽기가 실패했을 때뿐이다. 둘을 나누지 않으면 호출한 쪽은 5초 폴링에 앞질린 읽기를 실패로 여겨, 기다리던 목록이 이미 와 있는데도 하던 일을 그만둔다.

**목록 전환.** 세 탭은 한 번에 하나만 선택하는 라디오 그룹이다. 키보드로는 Tab으로 들어가 방향키로 고른다. 목록에 있는 핀으로 이동하면 해당 탭을 연다. 패널이 닫혀 있을 때 문서의 핀 번호만 누르면 패널은 닫힌 채로 둔다. 목록의 동작은 탭 아래에 둔다. 이전 버전의 `pinPrefs.sec`는 처음 한 번 읽고, 탭을 전환할 때 저장하지 않는다.

- 휴지통을 다른 문서의 핀 행으로 열면 휴지통만 모든 문서를 보인다. 목록의 문서 필터([모든 문서])는 건드리지 않는다.

**화면에서 먼 카드는 브라우저가 건너뛴다.** 목록의 화면에서 위나 아래로 화면 높이 하나보다 먼 카드(`.pin.card`)는 배치도 그리기도 하지 않는다(`content-visibility: auto`, `pins/view-list-scroll.ts`의 `lazyCards`·`lazySort`). PDF.js는 쪽을 처음 그릴 때마다 그 쪽의 내장 글꼴을 `document.fonts`에 더하고, 글꼴이 하나 더해질 때마다 브라우저는 페이지의 모든 글자를 다시 배치한다. 패널이 열려 있으면 카드도 모두 그 안에 들어, 카드가 수백 장이면 PDF를 처음 훑어 내리는 스크롤이 긴 작업으로 끊겼다. 패널을 접으면 그렇지 않았다. 건너뛰는 카드도 마크업은 늘 지금 내용이다. 목록을 다시 그려도 같은 마크업으로 그린 카드는 앞서 건너뛰던 높이로 선다(`drawCards`). 그래서 남의 변경 하나로 목록을 다시 그릴 때 화면 가까운 카드와 바뀐 카드만 배치한다. 목록의 폭이나 페이지의 배치 클래스가 바뀌었으면 다시 잰다. 가까이 오면 그때의 내용으로 그려지고, 초점·찾기·선택이 닿으면 바로 그려진다. 스크립트가 재는 크기는 맞게 나오지만, 건너뛴 카드의 `innerText`는 비어 있다(테스트는 카드를 화면에 들인 뒤 읽는다).

- 화면 안과 그 가까이의 카드는 건너뛰지 않는다. 건너뛰기는 카드를 가둔다(paint containment). 가둔 카드는 그 안을 온 픽셀에 맞춰 그리고, 카드 밖으로 나가는 것(초점 고리, 터치의 44px 누름 영역)을 자른다. 그래서 보이는 카드는 전과 같은 픽셀로 그려진다. 가까운지 먼지는 `IntersectionObserver`가 가른다. 기준은 목록의 스크롤 상자(compact에서는 `#right`)이고, 위아래로 그 높이만큼을 px로 더한다(`lazyWatch`). `rootMargin`의 백분율은 상자의 너비를 따르기 때문이다. 상자의 높이가 바뀌면(창 크기, 시트를 끌 때) 관찰자를 다시 만든다.
- 건너뛰는 카드는 건너뛰기 시작할 때의 높이로 선다(`--card-h`, `contain-intrinsic-block-size`). 관찰자가 잰 값이라 배치를 따로 하지 않는다. 짐작한 높이로 세우면 목록을 내려 읽는 동안 다시 그릴 때마다 위 카드들의 오차만큼 목록이 움직였고, 카드로 가는 이동(표시의 번호 배지, [검토])도 짐작으로 자리를 잡는다. 높이가 낡는 때, 곧 목록의 폭이 바뀌거나 목록이 보이게 될 때(패널·시트를 열 때, `ResizeObserver`)와 목록의 글꼴이 새로 들어올 때(Pretendard 조각, §글꼴)는 모든 카드를 한 번 그려 다시 가른다(`lazyAgain`). PDF.js가 더하는 글꼴은 목록의 글꼴이 아니라서 세지 않는다. 다시 그리기도 새 카드를 만들어 모두 한 번 그린다.
- 다시 그리기는 그 전에 화면에 있던 카드와 보관 행을 구획과 함께 기억했다가(`listKeep`), 같은 구획에 남은 첫 행을 제자리로 되돌린다. 새 카드는 바뀐 내용 때문에 옛 카드와 높이가 다를 수 있는데(다른 사람이 위 카드를 고침), 새 요소라 브라우저의 스크롤 고정이 붙잡을 것이 없다. 맨 위 카드의 핀이 폴링으로 다른 구획(검토 대기, 완료)으로 갔거나 지워졌으면 그다음 행이 기준이 된다. 옮겨 간 카드를 따라가면 남은 열린 카드를 모두 건너뛰어 화면이 튀었다. 남은 행이 없으면 되돌리지 않는다. 목록이 맨 위에 있을 때도 되돌리지 않는다. 브라우저처럼, 위에 더해진 것이 보이게 둔다.
- 완료 구획의 행(`#done-list>[data-id]`)도 카드와 똑같이 건너뛴다(`LIST_CARDS`, `drawDoneRows`). 보관 행과 [결과로 읽기]의 결과 행이 모두 그렇다. 완료 구획은 지금까지 닫은 핀을 모두 담아 셋 가운데 가장 길어지는 목록이고, 남의 답글 하나에도 다시 그린다. 행을 모두 배치하면 그때마다 닫은 핀 수에 비례해 화면이 멈춘다. 구획을 처음 펼 때는 높이를 알아야 하므로 모든 행을 한 번 배치한다.
- 수정 중인 카드와 답글 칸이 있는 카드는 건너뛰지 않는다. 가두기가 compact의 고정 동작 줄을 카드 안에 가두기 때문이다.
- 확인은 [`test_viewer_list_scroll.py`](../../src/limn/viewer/tests/test_viewer_list_scroll.py)의 `ManyCardsWhileThePdfScrolls`다. 핀 300개에서 PDF 영역을 스크롤하며 PDF.js처럼 글꼴을 더할 때 한 번의 배치가 카드가 가진 노드의 3분의 1을 넘지 않는지 본다. 잣대는 시간이 아니라 Chrome 추적의 `Layout` 이벤트가 센 배치 객체 수다. 화면 안의 카드를 건너뛰지 않는지, 카드가 그려지는 높이로 서는지(시트를 나중에 연 휴대폰 포함), 위 카드가 길어진 다시 그리기와 맨 위 카드가 다른 구획으로 가거나 지워진 폴링에서 화면이 제자리인지, 화면 밖에서 바뀐 카드가 들어올 때 새 내용인지도 본다. 완료 구획의 행은 `ManyDoneRows`가 보관 행과 결과 행 300개로 같은 것을 본다.

### 목록 순서

도구 줄 왼쪽의 순서 메뉴(`#list-order`: 최신순·위치순·번호순)가 카드의 순서를 정한다. 무엇이 새로 왔는지와 원고의 어디에 있는지는 다른 물음이라, 한 순서로 둘 다 답할 수 없기 때문이다. 기본은 최신순이다.

| 순서 | 정렬 |
| --- | --- |
| 최신순 | 핀의 `at`이 새로운 것부터. 같은 분이면 번호가 큰 것부터이고, 읽을 수 없는 시각은 맨 뒤다. 날이 바뀌는 자리마다 날짜 줄(`.day-line`)이 선다 |
| 위치순 | 쪽, 줄, 쪽 위 높이(줄이 없는 영역 핀), 번호 순이다. 쪽은 마크가 지금 있는 쪽이다(`pinPlace`). 쪽이 없는 핀(Markdown 문서의 핀)은 쪽을 0으로 보아 줄 순서로만 선다. 여러 문서의 핀이 함께 있으면(모든 문서, 나를 부른 핀) 문서 목록 순으로 문서마다 묶는다. 문서가 다르면 쪽 번호를 견줄 수 없기 때문이다 |
| 번호순 | 서버가 주는 순서 그대로다 |

- 열린 핀과 검토 대기가 같은 순서를 쓴다(`orderPins`, `cardRows`). 완료 행과 휴지통 행은 순서를 따르지 않는다. 그래서 메뉴는 두 구획 가운데 한 곳이 카드를 보이는 동안만 있다.
- 고른 순서는 이 브라우저에 남고(`pinPrefs.order`) 문서가 바뀌어도 그대로다. 저장값이 순서의 이름이 아니면 기본값이다.
- 거르기와 함께 쓴다. [나를 부른 핀]과 [모든 문서]는 무엇을 보일지를 정하고, 순서는 그 결과에 걸린다.
- 날짜 줄은 `오늘`·`어제`·`10월 31일`이고 다른 해는 연도를 붙인 `YYYY년 M월 D일`이다(`dayName`). 첫 카드 위에도 선다. 목록을 그릴 때마다 다시 계산하므로 날짜가 바뀌면 다음 그리기에서 맞는다.
- 카드를 차례로 따라가는 것은 모두 그려진 순서를 따른다. 카드는 그린 순서대로 DOM에 있어 Tab이 그 순서로 가고, 카드가 떠난 뒤 초점이 가는 옆 카드(`cardNeighbour`)는 날짜 줄을 건너뛴 이웃 카드를 본다. 완료·확인·삭제의 되돌리기 줄은 그 핀을 기억한다(`rec`). 목록을 그릴 때는 핀이 설 자리에 빈 칸을 그리고(`cardRows`, `.nt-slot`) 줄이 그 칸에 든다. 목록을 그린 뒤에 생긴 줄은 다시 그리지 않고 그 자리에 넣는다(`placeRow`). 다시 그리면 화면이 움직여, 누른 자리에 멈춘 포인터 밑으로 줄이 오지 않았다. 자리는 다음 그리기가 칸을 그릴 자리와 같은 순서(`orderPins`)로, 그려진 카드와 이미 선 줄 사이에서 정한다. 그래서 다시 그려도 줄이 움직이지 않고, 연달아 지운 두 카드의 줄도 카드의 순서 그대로 서서 [되돌리기]가 포인터 밑에서 자리를 바꾸지 않는다. 이미 선 줄은 그대로 둔다. 그래서 날의 첫 카드를 지워도 줄은 그날의 날짜 줄 아래, 카드가 있던 자리에 선다. 그날의 마지막 카드였으면 날짜 줄은 줄과 함께 남는다. 줄이 그날의 일이라 앞날의 카드 밑에 두면 다른 날의 일로 읽히기 때문이다. 줄이 끝나면 날짜 줄도 빠지고(`dropBareDayLines`), [되돌리기]로 카드가 돌아오면 그 날짜 줄 아래 제자리다. 번호순에서는 전처럼 앞 카드(`drawnBefore`) 다음이다. 다시 그린 뒤의 초점(`cardFocusBack`)과 카드로 가는 이동(`jumpToCard`·`gotoPinRef`)은 핀 번호로 찾고, 화면 밖 카드 건너뛰기(`lazyCards`)도 그려진 카드를 그대로 본다. 화면 순서를 따로 계산하는 곳은 없다.
- 순서를 바꿔도 메뉴는 제자리에 남고(`setListOrder`) 초점을 지닌다.
- 모양은 지금 순서의 이름과 아래 화살표다. 그 위에 브라우저의 고르개(`<select>`)를 투명하게 덮어, 누르면 그 기기의 목록이 뜨고 키보드와 화면 낭독기도 고르개로 다룬다. 순서는 자주 바꾸지 않으므로 세 이름을 늘 펼쳐 두지 않는다. 대가로 바꿀 때 한 번 더 누른다. 터치 히트는 44px이고, 글자는 16px라 휴대폰이 초점에서 화면을 확대하지 않는다. 데스크톱, 841×673, 1024×768, 휴대폰 시트, 영어에서 가로로 넘치지 않는다.

확인은 [`test_viewer_timeline.py`](../../src/limn/viewer/tests/test_viewer_timeline.py)의 `PinOrder`(순수 정렬과 날짜 이름)와 `OrderControl`(기본값과 기억, 날짜 줄, 초점과 이웃 카드, 거르기, 네 크기의 넘침)이다.

### 쪽 목록

쪽 번호를 치지 않고 쪽으로 가는 길이다(#187, 소유자가 고른 안 A). 데스크톱(`wide`)은 절 표시줄의 `3 / 7쪽 ⌄`(`#section-page`), 펼친 화면과 태블릿 시트, 짧은 화면은 탐색 줄의 쪽 표시(`#nav-page`)가 같은 팝오버(`#page-pop`)를 연다. 휴대폰은 팝오버 없이 이동 시트의 쪽 번호 칸 아래에 같은 줄(`#ns-pages`)을 둔다.

- **줄.** 쪽마다 한 줄이고 세 칸이다: `N쪽`(고정폭 숫자), 그 쪽에서 시작하는 최상위 장의 번호와 이름(`·`로 잇는다. 시작하는 장이 없으면 `… ` 뒤에 이어지는 장, 첫 장 앞은 비움), 지금 쪽의 체크. 이름은 이미 읽은 목차(PDF outline과 `/api/outline-labels`의 번호)에서 오며(`pageSections`, 순수 함수), 원고의 말이라 `translate="no"`다. 보기 전용 PDF는 LaTeX 원고가 아니므로 이름 없이 쪽 번호만 둔다(`pageListNamed`).
- **그림 문서의 줄은 그림의 제목을 보인다.** 그림 문서는 쪽 하나가 그림 하나라 장이 아니라 제목이 쪽을 알아보게 한다(`pageTitles`, 순수 함수). 제목은 먼저 `/api/meta`의 `pages[i].title`(그림 지도가 그 쪽에 적은 제목, 예: `[후보] PL26 · 제목`)이고, 서버가 주지 않으면 그 쪽을 가리키는 목차 항목의 이름(번호가 있으면 번호와 함께)이다. 한 쪽을 가리키는 항목이 여럿이면 가장 깊은 단계, 단계도 같으면 목차에서 앞의 것이다(같은 자리의 항목끼리 고르는 `outlineIndexAt`의 규칙과 같다). 둘 다 없는 쪽은 번호만 둔다. 글자가 아니거나 공백뿐인 제목은 없는 것으로 친다. 제목은 한 줄이고 넘치면 말줄임한다(`.pl-s`). 말줄임으로 잘린 줄만 전체 제목을 설명(`data-tip`)으로 가진다(`tipCutTitles`). 마우스는 가리키면 보이고, 터치는 줄을 길게 누르면 보인다. 길게 눌러도 얼마나 오래 눌렀든 그 쪽으로 가지 않고(§모바일 레이아웃 **툴팁과 포커스**), 짧게 누르면 간다. 설명 상자(`#tip`)는 `popover="manual"`이라 맨 위 층에 그려져 모달 시트 위에도 보인다. 제목이 있는 목록의 팝오버는 폭 380px이다(`.pl-titled`). 제목이 길어 알아볼 자리가 모자라기 때문이다. 같은 줄이 휴대폰의 이동 시트에도 있다. LaTeX 원고의 줄은 지도의 제목이 있어도 장 이름 그대로다.
- **판정.** 쪽 판정 줄(§판정 핀)이 판정을 보이는 쪽은 줄 끝, 체크 앞에 `#42 채택`을 붙인다(그 줄만 네 칸). 판정을 한눈에 훑는 자리다.
- **크기.** 마우스 줄은 28px(`--control-h`), 터치 줄은 44px(`--hit`)이다. 팝오버는 폭 300px(제목이 있으면 380px), 높이는 최대 480px이고 창 아래 8px 안에서 멈춘다(`--pl-room`). 넘치면 목록만 스크롤하고 번호 칸은 남는다. 이동 시트의 목록은 220px(44px 줄 다섯)에서 스크롤한다.
- **열기.** 팝오버는 쪽 표시 아래 4px, 오른쪽 끝을 쪽 표시에 맞추고 창 안 8px로 당긴다. 열 때 목록은 지금 쪽 줄을 가운데에 둔다(`revealPageRow`). 이동 시트도 같다. 마우스·키보드로 열면 번호 칸이 초점을 받아 바로 칠 수 있고, 터치로 열면 지금 쪽 줄이 초점을 받아 키보드가 올라오지 않는다. 열린 동안 쪽 표시는 `aria-expanded="true"`이고 `--accent`로 칠한다.
- **고르기.** 줄을 누르면 확인 없이 그 쪽으로 가고 팝오버가 닫힌다(변경 보기였으면 원고로 돌아간다). 번호 칸의 Enter는 1…N으로 맞춘 쪽으로 간다. 숫자가 아니면 아무 일도 없다. 그림 쪽에서는 그 그림 위끝에 도착한다(§그림 쪽 도착).
- **키보드.** 번호 칸에서 ↓/↑는 지금 쪽 줄로 간다. 줄에서 ↓/↑는 한 줄, Home/End는 끝으로 움직이고 Enter가 고른다. 지금 쪽 줄만 Tab 순서에 있다. 목록은 `role=listbox`, 줄은 `role=option`이고 지금 쪽이 `aria-selected="true"`다. 팝오버는 `role=dialog`이고 쪽 표시는 `aria-haspopup="dialog"`다.
- **초점 고리는 줄 안쪽이다**(`outline-offset: -2px`). 목록은 스크롤하므로 양옆과 위아래로 넘친 것을 자르고, 줄은 목록 폭을 채운다. 다른 컨트롤처럼 상자 밖 1px에 그리면 고리가 줄 밖으로 3px 나가 모든 줄의 양옆과 첫 줄의 윗변, 끝 줄의 아랫변이 잘렸다. 문서 팝오버의 줄(§문서 링크가 넘칠 때)과 같은 규칙이다. 확인은 [`test_viewer_list_focus_ring.py`](../../src/limn/viewer/tests/test_viewer_list_focus_ring.py)다. Chromium과 Firefox에서 스무 쪽짜리 문서의 데스크톱 팝오버, 터치 태블릿의 팝오버, 휴대폰 이동 시트를 키보드로 걸으며, 첫 줄·끝 줄·그 사이 줄에서 고리(2px `--ring`)와 줄이 자르는 조상의 보이는 상자 안에 있는지 본다.
- **닫기.** Esc(다른 Esc 동작보다 먼저), 바깥 누르기, 쪽 표시 다시 누르기, 키보드 문서 전환으로 닫힌다. Esc와 고르기는 초점을 쪽 표시로 돌려준다. 쪽 표시가 사라지면(레이아웃이 바뀌면) 팝오버도 닫힌다.

확인은 `test_viewer_input.PageList`와 `PageSectionsLogic`, 그림 문서의 제목은 `test_viewer_outline_cap.FigurePageList`다.

### 핀 찾기

목록 도구 줄의 돋보기(`#find-open`)가 그 줄을 찾기 칸(`#list-find`)으로 바꾸고, 적은 말을 지닌 핀만 세 탭에 남긴다. 화면이 이미 가진 핀을 거르는 일이라 서버에 묻지 않는다. 끊긴 동안 보내려고 기다리는 메모는 아직 핀이 아니어서 찾지 않고 그대로 보인다.

칸이 목록 안에 있는 까닭은 휴대폰에서도 적는 동안 결과가 보이고, 본문 검색이 없는 Markdown·텍스트 문서에서도 같은 자리에서 열리기 때문이다. 대가는 셋이다. 도구 줄의 아이콘이 하나 늘고, 본문 검색과 핀 찾기가 서로 다른 자리에 있고, 글자마다 목록을 다시 걸러 비용이 핀 수를 따라 는다([ADR-0080](../adr/0080-pin-list-find.md) D1·D2).

**자리.** 평소에는 아이콘 하나이고 첫 카드의 자리는 돋보기가 없을 때와 같다. 칸이 열려 있는 동안 순서 메뉴, 돋보기, [핀 다시 읽기]가 물러나고 나머지는 칸 옆에 남는다. [나를 부른 핀 N]과 [모든 문서]는 찾을 범위를 정하고, [골라서 확인]·[결과로 읽기]·[이전 핀]·[다음 핀]은 찾은 핀에 대고 쓰기 때문이다. 폭이 360px보다 좁으면 적는 동안 칸이 줄을 혼자 쓴다. 터치에서 글자는 16px이고(iOS가 초점에서 화면을 확대하지 않는다) [찾기 닫기]의 누름 영역은 44px이다. 휴대폰과 태블릿의 시트는 적는 동안(`body.find-typing`) 자판 위에 남은 높이를 다 써서 결과가 보인다. 빈 칸은 초점을 잃으면 접힌다. 시트가 내려오는 일과 빈 칸이 접히는 일은 진행 중인 누름이 클릭을 낸 뒤로 미룬다(`leaveField`). 바로 하면 누르던 결과가 손가락 밑에서 움직여 누름이 사라진다. 지금 범위(이 문서, 또는 [모든 문서])에 핀이 하나도 없으면 돋보기가 없고 `/`로도 찾기가 열리지 않는다. `/`는 접힌 패널을 펴고, 작성 패널이 빌린 패널에서는 쓰던 메모를 둔 채 목록을 함께 보인다.

**찾는 글.** 메모, 스레드의 글, 닫은 설명, 인용한 원문, 핀을 만든 사람의 이름, 핀 번호다(`pinPlaces`, `pins/rules-find.ts`). 글을 접는 규칙은 본문 검색과 같다(`searchFold`, `platform/text-fold.ts`). 대소문자, 전각과 반각, 자모로 풀린 한글, 굽은 따옴표를 가리지 않는다. 띄어 쓴 낱말은 모두 있어야 하고 서로 다른 글에 있어도 된다. `#12`·`No. 12`는 그 번호의 핀과 글 속의 `#12`·`No. 12`를 찾고 `#123`은 찾지 않는다. 숫자만 적으면 그 번호의 핀과 그 숫자가 든 글을 함께 찾는다. 지금 범위에 적은 대로 찾은 핀이 하나도 없으면 마지막 글자를 아직 적는 중인 한글로 읽어 한 번 더 찾는다(`미`는 `밀`로, `고`는 `과`로, `갑`은 `가방`으로 가는 길이고 홀로 선 자모는 뺀다). 그러지 않으면 한 음절을 적는 사이에 목록이 비었다가 돌아온다.

**수와 빈 탭.** 탭의 수는 찾은 수다. 완료 탭도 찾는 동안에는 수를 보인다. 0인 탭의 수는 흐리다. 구획의 수, 브라우저 제목, 핀 버튼의 수는 거르기 전 그대로다. 보고 있는 탭에 없으면 `열린 핀에 ‘말’ 없음`과 함께 결과가 있는 다른 탭, 다른 문서([모든 문서]), [나를 부른 핀] 밖으로 가는 버튼을 보이고, [찾기 지우기]는 칸을 비워 다른 말을 적게 한다(`drawFindNone`). 적기를 멈추면 화면 읽기 프로그램이 세 탭의 수를, 어디에도 없으면 없다는 말을 한 번 읽는다. 원문이 앞선 문단 목록은 핀이 아니라 찾는 동안 숨긴다.

**찾은 말 표시.** 카드와 행의 글에 있는 말에 본문 검색의 표시와 같은 색의 바탕을 깐다. CSS Custom Highlight(`limn-pin-find`)라 카드의 마크업은 그대로다. 말이 접힌 카드의 메모, 접힌 답글, 줄여 보이는 인용문처럼 보이지 않는 글에 있으면 누구의 글인지와 앞뒤 글을 한 줄(`.find-in`)로 카드에 보이고, 누르면 카드와 그 글을 제자리에서 펴고 초점은 그 핀의 번호로 간다. 그 글을 펼 자리가 없으면 줄만 보인다. 완료 행의 인용문과 작성자, 결과 줄의 설명 아닌 글이 그렇다.

**찾는 동안의 일.** 카드를 열고, 고치고, 답하고, 확인하고, 카드 사이를 오가도 찾기는 그대로다. 5초 자동 동기화는 칸을 다시 그리지 않으므로 글과 초점과 조합이 남는다.

- 고치거나 답글을 쓰는 핀은 찾는 말을 더 지니지 않아도 그 일이 끝날 때까지 남는다.
- 쪽 위의 번호 배지, 글 속의 `#12`, 알림으로 찾는 말이 없는 핀에 가면 그 핀을 결과 사이에 함께 보인다(`FIND.guest`). 찾기를 풀면 찾던 자리를 잃기 때문이다. 찾은 핀은 아니어서 탭의 수와 [모두 고르기]에 들지 않고, Enter도 건너뛴다. 찾는 말을 바꾸면 빠진다.
- [골라서 확인]과 [결과로 읽기]도 목록이 보이는 핀만 줄로 보인다. 찾은 핀이 하나이거나 없어도 끝나지 않는다. 찾는 말을 바꿔 목록에서 빠진 줄의 고름은 풀린다. 보이지 않는 줄을 함께 확인하지 않게 하려는 것이다.
- [모든 문서]를 켜고 끄거나 문서를 바꿔도 찾는 말은 남고 새 범위에서 다시 찾는다. 새로 고치면 찾기는 닫혀 있다.

**키.** 칸에서 Enter는 보고 있는 탭의 첫 결과로 초점을 옮기고, 터치에서는 자판을 내린다. Esc는 찾기를 지우고 닫으며 초점을 돋보기에 준다. 패널이 펴져 있을 때 목록이나 도구 줄에서, 또는 초점이 어디에도 없을 때의 Esc는 수정·답글·고르기·결과로 읽기를 먼저 끝내고 그다음 찾기를 닫는다. 한글을 조합하는 동안의 Enter와 Esc는 조합만 끝낸다(§조합을 끝내는 키).

확인은 [`test_viewer_find.py`](../../src/limn/viewer/tests/test_viewer_find.py)(동작, 다른 문서와 [나를 부른 핀], 여덟 크기의 첫 카드 자리와 자판 위의 칸)와 `tools/tests/pin_find.test.mjs`(낱말, 번호, 적는 중인 한글, 발췌)다.

### 보관함

**완료 행은 카드가 아니다.** 테두리·바탕·띠 없이 구분선 하나로 나뉘는 납작한 행이고 글자가 흐리다. 상태는 앞머리 아이콘으로 보인다. 휴지통의 행도 같은 모양이다.

- 첫 줄: 아이콘(완료 `check`, 삭제 `trash-2`) · `#번호` · 줄 범위 · 참조(`close_ref`, 예: PR 번호) · 시각(`MM-DD HH:MM`, 닫은 사람은 설명) · [답글] / [되살리기].
- 완료 행의 [답글]은 카드와 같은 답글 칸을 스레드 안에 연다(§스레드와 검토). 사람이 단 답글은 규칙에 따라 핀을 다시 연다. [다시 열기] 버튼은 없다.
- 둘째 줄(완료): 에이전트 답(`close_reply`) 한 줄이다. 넘치면 말줄임하고 누르면 펼친다. 답이 없으면 '설명 없이 닫힘'이다. 원래 요청 메모는 [원래 요청]을 눌러야 펼쳐진다.
- 둘째 줄(삭제): 그 핀의 메모 한 줄이다. 답이 없으니 그것이 알아볼 단서다.
- 펼친 줄은 자동 동기화로 다시 그려도 남는다.

문서 탭과 '모든 문서' 토글은 열린 목록과 같은 목록 함수(`listDone`·`listDropped`)를 쓴다. 모든 문서를 보면 행에 문서 칩이 붙는다.

**결과로 읽기.** 도구 줄의 [결과로 읽기] 버튼(`#done-read`)은 완료 행을 결과 줄(`.rv-row.rv-read`)로 바꾼다. 완료 행은 답을 한 줄로 자르고 원래 요청을 [원래 요청] 뒤에 접어 두어, 끝난 일을 훑으려면 행마다 펼쳐야 하기 때문이다. 결과 줄은 그 셋을 한꺼번에 펼친 채로 보이고 아무것도 고치지 않는다.

- 줄은 검토 대기의 결과 줄(§스레드와 검토 **결과 줄에서 함께 확인**)과 같은 모양이다. 첫 줄은 상자 자리의 체크(14px, 완료 행 아이콘의 `--status-closed`), `#N · 위치 · 쪽`, [모든 문서]일 때 문서 칩이고, 오른쪽 끝에 [변경 보기]가 있다. 그 아래에 배지 줄, `요청`, `설명`, 참조와 `바뀐 줄`이 온다. 상자 자리에 체크를 두어 글이 고르는 줄과 같은 x에서 시작한다.
- `요청`은 메모 전체를 쓴 그대로(줄바꿈과 들여쓰기 포함) 보이고, 끊을 곳 없는 긴 낱말은 줄 안에서 접어 패널 밖으로 나가지 않는다. 고르는 줄은 첫 줄만 보이는데, 읽는 줄은 요청과 결과를 맞대어 보는 것이 목적이기 때문이다. `설명`은 6줄에서 접고 [더 보기]를 둔다. 설명도 참조도 바뀐 줄도 없으면 `설명 없이 닫힘`이다. 참조만 있으면 완료 행처럼 `설명 없음` 아래에 참조가 선다.
- 순서는 완료 행과 같다. 목록 순서를 따르지 않는다.
- 버튼은 구획이 핀을 하나라도 보일 때만 있다(핀을 찾는 동안에는 거르기 전 목록으로 센다). [골라서 확인]처럼 누름 표시 버튼이고, 누르는 동안 이름은 그대로이며 `aria-pressed`가 켜지고 채워지고 앞에 체크가 붙는다. 접힌 구획에서 누르면 구획을 펴고(펴진 상태는 기억한다) 구획을 목록 맨 위로 옮긴다. 초점은 버튼에 남는다.
- 다시 누르거나, 구획을 접거나, 구획 안이나 도구 줄에서 Esc를 누르면 완료 행으로 돌아간다. Esc는 떠 있는 설명 상자·목록·작성 중인 것을 먼저 닫고, 그다음 읽기를 끝내며 초점을 [결과로 읽기]로 돌린다. 구획이 비어도 끝나지만, 찾기가 줄을 모두 거른 것으로는 끝나지 않는다. 읽기는 기억하지 않아 새로 고치면 완료 행이다. 완료 핀에 답글을 쓰던 중에 읽기를 시작하면, 결과 줄에는 답글 칸이 없으므로 쓰던 글을 초안으로 접어 둔다. 그 핀의 [답글]을 다시 누르면 글이 돌아온다. 그래서 보이지 않는 답글 칸이 Esc를 먼저 받지 않는다. 읽는 동안 완료 핀에 답글 칸이 열리면(보낸 답글의 [되돌리기]) 읽기를 끝내고 완료 행에 그 칸과 글을 보인다. 줄에 초점이 있는 채로 읽기가 끝나면 초점은 [결과로 읽기]로 간다.
- 5초 자동 동기화가 줄을 다시 그려도 초점은 같은 줄의 같은 컨트롤로 돌아가고(`findRowFocus`·`restoreRowFocus`), 보이는 첫 줄이 제자리에 선다(`listKeep`). 두 구획은 제 안의 초점만 찾고 돌려준다. 그래서 검토 대기의 고르기가 동기화로 끝나도 완료 줄의 초점을 가져가지 않는다. 글 속 `#N`·알림이 완료 핀을 가리키면 그 결과 줄로 가고, 키보드로 왔으면 [변경 보기]에 초점을 둔다.
- 확인은 [`test_viewer_done_read.py`](../../src/limn/viewer/tests/test_viewer_done_read.py)다. 동작(줄의 내용, 참조만 있는 핀, 들여쓰기와 휴대폰의 긴 낱말, 접힌 구획에서 누르기, 접기·Esc·다시 누르기로 끝내기, 쓰던 답글의 초안과 읽는 중에 열린 답글 칸, 빈 구획, 다시 그린 뒤의 초점과 자리, 고르기가 끝날 때의 초점, `#N`, [변경 보기], 영어)과, 데스크톱(1440·1024)·태블릿·펼친 폴더블·휴대폰에서 체크가 머리의 꺾쇠 가운데 아래에 서는지, 글이 `#N` 아래에서 시작하는지, [변경 보기]가 머리 버튼과 오른쪽 끝이 같은지, 잉크 가운데, 첫 줄 24px, 누름 영역(마우스 24·터치 44), 정수 높이, 넘침을 잰다.

### 휴지통

삭제한 핀은 목록이 아니라 휴지통 대화상자(`#trash`)에 있다. 되살릴 일이 드물어 목록을 늘리지 않으려는 것이다. compact에서는 [메뉴]와 같은 아래 시트다(§모바일 레이아웃 터치의 도움말).

**여는 곳.** 핀 목록 아래 [휴지통]은 삭제한 핀이 있을 때 나타난다. [설정]에서 [핀]으로 이동해 [휴지통]을 열 수도 있다.
- **행.** 보관함 행과 같다. 첫 줄에 시각 · 지운 사람(`Bob Park 삭제`) · 남은 날(`N일 뒤 지워짐`)이 `·`로 나뉘어 있고, [되살리기]가 있으며, 소유자에게만 [영구 삭제](위험 색)가 붙는다. 휴대폰에서는 두 버튼(`.arc-acts`)이 묶음째 메모 줄의 오른쪽 끝에 와서 행이 두 줄이다. 첫 줄에 우겨 넣으면 [영구 삭제]가 잘리고, 버튼만 한 줄을 차지하면 그 핀의 메모와 떨어진다.
- **삭제는 확인 없이 바로.** [삭제](판정 핀 카드는 [지우기], §판정 핀)를 누르면 카드가 그 자리에서 목록에서 빠지고(서버 응답을 기다리지 않는다), 카드가 있던 자리에 점선 줄 `핀 #N 삭제됨 · 휴지통에 30일 보관 · [되돌리기]`가 6초 남는다(§알림 자리). 답이 오기 전에 목록을 다시 읽어 그 핀이 아직 들어 있어도 카드와 쪽 판정 줄에 다시 세우지 않는다(`DELETING`). 답이 오지 않으면 저장과 같은 시간만 기다린다(`API_WAIT.SAVE`). 답을 기다리는 사이 다른 사람이 그 핀을 되살렸으면 목록을 한 번 더 읽어 카드를 다시 세우고, 삭제했다는 줄은 띄우지 않는다. 요청이 실패하면 가장 새로 읽은 목록에 있는 대로 카드를 되돌린다. 답을 잃었으면 목록을 다시 읽어 핀이 휴지통에 있을 때 삭제된 것으로 본다. 키보드로 누르면 초점이 옆 카드의 번호로 간다. 판정 핀 카드도 같다(§스레드와 검토의 **카드의 초점**). 편집 카드의 저장이 `409`를 받았는데 그사이 다른 쪽(에이전트 덧붙임 같은)이 메모를 바꿨으면, 배너가 지금 메모 전체를 보이고 카드의 메모를 저장하지 않는다. [저장]을 다시 눌러도 그렇고, [내 메모로 덮어쓰기]를 눌러야 덮어쓴다(`editTheirs`). 두 번째 [저장]이 보지 못한 덧붙임을 덮어썼기 때문이다.
- **영구 삭제는 되돌리기 뒤로 미룬다.** 행이 바로 빠지고 그 자리에 `핀 #N 영구 삭제 · [되돌리기]` 줄이 6초 남는다. 그 줄이 사라질 때 요청이 나간다(§알림 자리). 확인 대화상자는 없다.
- 휴지통은 모달 대화상자라 바깥이 비활성이 된다. 그래서 휴지통이 열린 동안의 오류 배너는 휴지통 목록 위에 그린다. 휴지통을 닫으면 그 안의 되돌리기 줄은 남은 동작 그대로 상태 줄로 옮긴다. 닫힌 대화상자 안에 두면 [되돌리기]를 누를 수 없다. 휴지통을 닫은 뒤 미뤄 둔 영구 삭제가 실패하면, 그 오류도 닫힌 휴지통이 아니라 상태 줄로 간다(§알림 자리, 원칙 1).
- 휴지통 목록을 다시 그려도 키보드 초점은 목록에 남는다(`trashRefocus`). 행의 [되살리기]를 키로 눌러 답이 오면 그 행이 사라지는데, 초점은 다음 행의 [되살리기]로 간다. 다음 행이 없으면 앞 행의 것, 그것도 없으면 휴지통의 [닫기]다. 실패해 행이 남으면 그 행의 [되살리기]로 돌아온다. 영구 삭제로 행 자리에 되돌리기 줄이 서면 그 줄의 [되돌리기]로 간다. 그사이 사람이 초점을 목록 밖으로 옮겼으면 건드리지 않는다. 초점이 `body`로 떨어지면 Tab과 Esc가 페이지 맨 앞에서 다시 시작했다.
- 열린 휴지통 안에서는 Tab이 밖으로 나가지 않는다. 마지막 컨트롤의 Tab은 첫 컨트롤([닫기])로, 첫 컨트롤이나 대화상자 자체에서 Shift+Tab은 마지막 컨트롤로 간다. 막지 않으면 브라우저가 초점을 제 도구 줄로 내보내고, 휴지통이 열린 채 페이지의 초점이 `body`에 남는다. 마지막 행을 되살린 뒤 [닫기]에서 Tab을 누르면 그랬다.
- 휴지통 행 컨트롤의 설명 상자는 그 행 안, 행의 버튼들 왼쪽에 버튼과 높이를 맞춰 선다(`showTipText`). 버튼 위에 띄우면 앞 행의 메모 줄과 버튼을 덮었다. 행 안에 자리가 없으면 다른 곳처럼 위에 띄운다. 떠 있는 동안 배너가 오거나 가서, 또는 목록을 다시 그려서 그 컨트롤이 움직이거나 사라지면 상자는 닫는다(`tipFollow`). 그대로 두면 밀려 내려간 목록에서 앞 행의 메모 줄 위에 남았다.
- 휴지통 행의 [되살리기]도 답을 기다리는 동작과 같은 상한(`NOTICE_ACT_WAIT`, 8초)을 둔다(`trashRestore`). 넘으면 그 실패가 보일 자리(휴지통이 열려 있으면 휴지통의 배너, 닫혔으면 목록이나 상태 줄)에 `되살리기의 답이 늦습니다 · 핀 #N`을 한 번 알린다(§알림 자리 '답이 늦으면 그렇다고 말한다'). 그동안 휴지통을 닫으면 그 알림을 목록이나 상태 줄로 옮긴다. 상한과 지우는 때는 요청의 답 기준이고, 뒤따르는 목록 다시 읽기는 세지 않는다. 그래서 제때 온 실패의 배너를 늦다는 알림이 밀어내지 않는다. 알림의 [x]에 초점이 있었으면 초점은 그 행의 [되살리기]로 가고, 이어지는 다시 그리기가 위 규칙대로 옮긴다.

### 접근 관리

소유자는 [설정] → `접근 관리`(`#m-access`, 휴지통 항목과 같은 모양: 아이콘 · 이름 · 멤버 수 · 꺾쇠)에서 이 인스턴스에 들어올 수 있는 사람을 본다. 항목은 독립 대화상자 `#access`를 연다. 휴지통처럼 마우스에서는 가운데 카드, compact에서는 아래 시트다. 모든 컨트롤은 서버 쪽 규칙(`security/access_service.py`, [api.md](api.md))을 화면이 되풀이하지 않고 그 답을 그린다. 서버가 어차피 거절할 컨트롤을 화면에 두지 않으려는 것이다.

- **소유자에게만 그린다.** `/api/meta`의 `me.role`이 `owner`이면(`isOwner()`) `GET /api/access`를 읽어 항목과 대화상자 안을 그린다(`access/flow.ts`). 그 관문은 `isOwner()`다. `body.role-owner`는 `drawMeta`가 `role-viewer`와 나란히 붙이는 스타일 고리일 뿐이고 아무것도 거기에 기대지 않는다. 다른 역할에는 항목 자리(`#m-access-host`)와 `#access`가 비어 있고, 그 요청도 보내지 않는다. 숨김 규칙만 쓰면 보이지 않는 버튼이 문서에 남기 때문이다(§역할에 따른 화면). 소유자의 첫 읽기가 서버에 닿지 못하면 상태 줄이 [다시 시도]를 준다. 항목은 첫 답이 와야 생기므로, 그 버튼이 없으면 페이지를 새로 고칠 때까지 접근 관리에 들어갈 길이 없다.
- **열 때마다 다시 읽는다.** 대화상자를 열면 그때까지 쥐고 있던 답으로 곧바로 열리고, `GET /api/access`를 다시 읽어 다시 그린다. 이 화면은 같은 파일을 쓰는 **두 문 가운데 하나**라, `limn member`나 다른 탭이 그사이에 멤버를 더하거나 빼거나 관리를 켰을 수 있다. 페이지를 새로 고쳐야 그것이 보이면 안 된다. 읽기가 실패하면 §실패는 대화상자 안에의 규칙을 따른다.
- **답이 올 때마다 체크를 다시 세우되, 소유자가 손수 정한 줄은 건드리지 않는다.** 답이 오면 `admitted_today`를 체크해 무동작 기본값을 다시 만든다. 그러나 소유자가 체크칸을 눌러 정한 줄(`TOUCHED`, 누를 때마다 적힌다)은 그 답이 켜지도 끄지도 않는다. **읽기가 언제 닿든 같다** — 전환 화면에서 고르는 중에 와도, 닫았다 다시 열어 보낸 읽기여도, 읽기 둘이 함께 떠 있어도 그렇다. 그래서 다른 문이 그사이 더한 멤버는 기본값으로 지켜지고, 소유자가 끈 체크는 말없이 되살아나지 않는다. `Escape`는 결정이 아니다. `TOUCHED`는 그 선택이 **쓰인 뒤에만** 비운다(전환이나 끄기가 서버에 들어간 뒤).
- **남은 체크는 사람을 가리키지 역할을 기억하지 않는다.** 체크가 다시 열어도 남는다고 해서 그때 본 역할이 함께 남는 것은 아니다. 행은 늘 **지금** 역할을 그리고, 누름은 그 역할을 보낸다. 그래서 그사이 다른 문이 역할을 바꿨으면 화면이 먼저 그 역할을 보여 주고, 누름은 저장소를 그대로 둔다. 화면의 마지막 읽기와 누름 사이에 바뀐 역할은 누름이 되돌린다 — 전환 미리 보기가 낡을 수 있다는 [ADR-0055](../adr/0055-access-managed-from-the-viewer.md)의 한계와 같은 것이고, 답의 `changed`가 그 사실을 적는다.
- **멤버 구획.** 행마다 이름 · 로그인 · `보기`/`편집` 분할 컨트롤 · 마지막으로 본 때 · [빼기]다. 소유자 본인의 행, 그리고 `owner`·`agent` 행은 역할을 낱말로만 말하고 컨트롤도 [빼기]도 그리지 않는다(`rowChangeable`). 서버가 바꿀 수 있는 역할은 `viewer`·`editor`뿐이다.
- **관리 중이 아니면 읽기만.** `--allow`로 도는 인스턴스는 서버가 멤버 줄을 고치는 세 쓰기(`/api/members/add`·`/role`·`/remove`)를 `409 not_managed`로 거절하므로 — 전환 자체는 받는다 — 멤버를 읽을 수 있게만 그린다(역할은 낱말, [빼기]·역할 고르개·테일넷 구획·로그인 칸 없음). 그 화면의 동작은 띠의 [화면 관리로 전환] 하나다. 서버가 거절할 컨트롤을 두지 않는 규칙이 역할 축과 관리 축에서 같다.
- **테일넷 구획(관리 중).** 멤버가 아닌 테일넷 사람마다 역할 고르개와 [들이기]를 그린다. 목록은 이 서버의 `tailscaled`가 보이는 사람만 담으므로 구획 첫 줄이 그렇다고 말하고, 데몬을 읽지 못했으면 그 사유와 함께 로그인을 직접 적으라고 말한다. 목록이 비어도 구획 아래의 `목록에 없는 사람` 칸(로그인 입력 · 역할 · [들이기])은 항상 있다. 로그인을 적던 중 역할을 눌러 다시 그려도 적은 글은 남는다.
- **관리 모드.** 관리 중인 인스턴스는 위에 `화면에서 관리 중 · 멤버 N명`과 그 한 줄의 동작 [접근 관리 끄기]를 둔다(`.acc-managed`). 아직 `--allow`로 도는 인스턴스는 띠와 [화면 관리로 전환]을 둔다. 전환 화면은 두 열이다. 왼쪽 `지금 들어오는 사람`, 오른쪽 `전환 뒤 들어오는 사람`에만 체크칸이 있고, 소유자·에이전트 행은 잠금 표시와 `고정`으로 체크할 수 없게 그린다. `--allow`만 아는 공저자(`people.json`에 줄이 없는 로그인)도 서버가 `settable` 행으로 보내므로 두 열에 함께 나오고 체크된 채로 선다 — 체크 집합은 `admitted_today`에서 만들어지고, 전환이 그 줄을 만든다. 한 줄 요약(`3명 유지 · 0명 새로 들어옴`)은 체크에 따라 바뀌는 미리 보기이고, 서버가 `newly_admitted`로 셀 사람(지금은 들어오지 못하는데 전환으로 들어오는 사람, 고정 행 포함)을 같은 규칙으로 미리 센다. 새로 들어오는 사람은 이름으로도 말한다. 전환을 누른 뒤에는 미리 보기가 아니라 서버의 답(`added`·`removed`·`changed`·`kept`·`newly_admitted`)을 결과 블록으로 보이고, `newly_admitted`는 로그인으로 말하며, 미리 본 사람과 다르면 그렇다고 적는다.
- **관리를 끄는 것도 같은 모양으로 먼저 보인다.** [접근 관리 끄기]는 전환과 같은 두 구획·두 열을 열고, 열이 반대 방향으로 읽힌다 — 왼쪽 `지금 들어오는 사람`(멤버 목록), 오른쪽 `끈 뒤 들어오는 사람`(그 실행의 `--allow`·`--members-only`). 넓히는 변경이라 누르기 전에 보이는 것이다. **체크칸은 없다**(끄기는 줄을 하나도 바꾸지 않으므로 본문은 확인 문구만 보내고 멤버 목록을 보내지 않는다). 목록이 없는 실행이면 오른쪽 열은 사람 대신 `테일넷이나 인증 프록시로 로그인한 모두`라고 말한다(`off_preview.after_everyone`, 빈 목록을 "아무도"로 읽지 않게). 새로 들어오는 사람과 못 들어오게 되는 사람을 이름으로 말하고, 한 줄 요약이 뒤따른다. **소유자 자신이 끈 뒤 못 들어오게 되면**(`locks_out_requester`) 그 사실을 누르기 전에 말하고 [접근 관리 끄기] 버튼을 그리지 않는다 — 서버가 `409 locks_out_owner`로 거절할 누름이다. 누른 뒤에는 전환과 같은 결과 블록이 서버의 답을 보인다.
- **실패는 대화상자 안에.** 쓰기가 거절되면(`400`·`409`)뿐 아니라 서버에 닿지 못하거나 다른 오류가 나도 이유를 대화상자 맨 위 줄(`.acc-err`)에 그린다. 모달 대화상자 뒤의 핀 패널이나 상태 줄에 두면 가려진다. 그 이유를 둔 채 목록을 다시 읽는다. 다른 소유자가 먼저 바꿔 거절되었거나, 바뀌었는데 답만 오지 않았을 수 있어서다. 이 읽기까지 실패하면 목록과 이유를 그대로 둔다. 쓰기가 됐는데 이어 읽기가 실패하면 낡은 목록을 그리지 않고 그 사실과 [다시 시도]만 둔다. 누르거나 대화상자를 다시 열면 읽는다. 그 읽기의 답이 올 때까지는 그 말이 그대로 있다. 대화상자가 까닭 없이 비어 있지 않게 하려는 것이다. 쓰기가 되지 않은 이유(`NOTE`)와 목록이 없는 이유(`STALE`)는 따로 둔다. 거절된 뒤 앞서 보낸 읽기가 실패하고 다음 읽기가 성공해도 거절의 이유가 남게 하려는 것이다. 쓰기보다 먼저 보낸 읽기의 답은 그 뒤에 와도 그리지 않는다. 읽기와 쓰기는 정한 시간(`API_WAIT.READ`·`SAVE`) 안에 답이 없으면 서버에 닿지 못한 것으로 말한다. 한 사람에게 마지막으로 보낸 쓰기가 끝나지 않았으면 그와 똑같은 쓰기는 보내지 않는다(`sendOnce`. 전환과 끄기는 둘을 묶어 같은 규칙을 따른다). 두 번 누름의 둘째 답(이미 멤버라는 거절)이 첫째가 이룬 일을 덮지 않게 하려는 것이다. 그사이 다른 쓰기를 보냈으면 같은 누름도 새 요청이라 보낸다. 역할, [빼기], 구획의 [들이기]는 두 번 누름의 둘째 누름을 받지 않는다. 첫 누름으로 행이 옮겨 가거나 위의 결과 블록이 사라져, 같은 자리의 둘째 누름이 다른 사람의 버튼에 닿기 때문이다. 브라우저가 두 번 누름으로 묶지 않는 느린 둘째 누름도, 줄을 새로 그린 뒤 1초 안에 같은 자리를 누른 것이면 받지 않는다. 다른 자리의 버튼은 바로 받는다. 답을 잃은 전환이나 끄기가 실은 됐으면, 다시 읽은 답이 그 비교 화면을 닫는다.
- **키보드.** Esc와 배경 누름이 닫는다(`layout/flow.ts`·`flow-back.ts`가 `#access`를 안다). Tab은 대화상자 안에서만 돈다(`access/input.ts`, §휴지통과 같은 규칙). 쓰기 뒤 다시 그려도 초점은 같은 컨트롤로 돌아가고, 그 컨트롤이 사라졌으면(빠진 행) 대화상자로 간다.
- **크기.** 행은 이름 아래에 로그인이 붙은 두 줄 행이라 마우스는 `--row-h`(48px), 터치는 `--row-h-touch`(56px)다(변경 보기의 커밋 목록과 같다). compact에서는 두 줄(이름·날짜 / 역할·동작)로 더 높다. 확인은 [`test_viewer_access.py`](../../src/limn/viewer/tests/test_viewer_access.py)다. 소유자가 아닐 때 항목과 컨트롤이 문서에 없는 것, 본인·소유자·에이전트 행에 컨트롤이 없는 것, 테일넷 구획의 안내와 로그인 칸, 전환과 끄기 두 방향의 열·요약·경고, Esc·배경·Tab, 기기군 여덟 크기의 넘침·잘림·행 높이를 본다.

## 상태와 표시

### 알림 자리

뷰어에는 토스트가 없다. 떠 있다가 사라지는 상자는 방금 한 일과 떨어진 곳에 떠서 놓치기 쉽고, 6초 뒤에는 다시 볼 길이 없었다. 그래서 메시지마다 그 일이 일어난 자리가 있다(`platform/notices.ts`, #167).

자리를 정하는 데 두 원칙이 앞선다. 아래 표와 문단은 이 둘을 따른다.

1. **오류는 지금 보이는 곳에 나온다.** 실패와 오류는 사람이 지금 볼 수 있는 곳에 나와야 한다. 정한 자리(패널·구획·대화상자 위의 배너)가 화면에 없으면 메시지는 상태 줄에 오류로 간다. 패널을 접었거나, 휴대폰 시트를 접었거나, 대화상자를 닫은 경우다(`bannerShown`). 단언 영역(`#sr-alert`)이 읽고, 그 자리로 가는 칩에 빨간 점이 붙는다. 상태 줄에서는 오류가 정보보다 앞선다. 메시지의 동작이 요청을 보내면 답이 올 때까지 그 메시지를 남긴다. 성공한 것처럼 먼저 지우지 않는다.
2. **되돌리기는 6초 창을 다 산다.** 되돌리기는 6초(`NOTICE_MS`)를 다 살거나, 사람이 닫거나 쓸 때까지 남는다. 다른 곳을 누른다고 끝나지 않는다. 그래서 되돌리기 여러 개가 각자의 창으로 함께 있을 수 있다. 상태 줄의 다섯 개 한도도 되돌리기는 밀어내지 않는다(`lineCap`). 한도는 정보와 오류에만 걸린다. 누른 되돌리기는 요청이 나간 동안 어디에도 다시 내놓지 않는다. 칩에도 상태 줄에도 새 [되돌리기]로 나타나지 않고 처리 중 표시만 남는다. 요청이 되면 그 되돌리기의 흔적은 모두 사라진다.

**배너의 글이 먼저다.** 배너의 버튼은 글 옆에 서되, 그러면 글이 한 줄에 열한 글자보다 좁아질 때는 글 아래 오른쪽으로 내려간다. 좁은 패널에서 긴 버튼(`내 메모로 덮어쓰기`)이 글을 여섯 줄 넘는 좁은 기둥으로 밀지 않게 하려는 것이다.

**오류는 출처마다 하나.** 오류는 출처로 묶는다. 출처는 그 요청(메서드와 URL, 그래서 핀과 문서까지 가른다)에 그 요청이 하려는 일을 더한 것이다. 한 핀의 `POST /api/pins/N/edit`는 메모·범위 수정(`edit`), 위치 바꾸기(`loc`), 덧붙이기(`append`), 덧붙이기 되돌리기(`append-undo`)가 함께 쓰므로 하려는 일로 가른다(`api()`의 `intent`). 그래서 메모 수정이 성공해도 실패한 위치 바꾸기는 남는다. `POST /api/pin`은 작성 중인 메모, 쌓인 핀, 쪽 판정이 함께 쓰므로 작성 중인 메모의 저장은 제 출처(`SAVE_SOURCE`)를 쓴다. 다른 핀이 저장돼도 아직 저장되지 않은 메모의 실패는 남는다. 작성 패널과 편집 카드가 범위를 따라 읽는 원문은 줄 범위를 뺀 파일이 출처다(`sourceReads`). 읽지 못한 뒤 범위를 바꿔 다시 읽히면 앞의 `원문 읽기 실패`가 사라진다. 재빌드는 문서마다 그 요청들이다(`rebuildSources`). 같은 출처의 오류가 다시 나면 새로 쌓지 않고 그 자리를 바꾼다. 글과 버튼이 같으면 그대로 두고 다시 읽지 않는다. 그 [다시 시도]는 마지막에 시도한 것을 보낸다(`saidAgain`). 처음이거나 글이 바뀌었을 때만 읽는다. 같은 출처가 다음에 성공하면(요청에 답이 오면, 그 문서의 새 빌드가 오면) 그 오류는 사라진다(`sourceOk`). 그래서 5초마다 다시 시도하는 핀 읽기가 실패해도 상태 줄에는 `핀 읽기 실패` 하나만 있고, 연결이 돌아오면 사라진다. `PDF 재빌드 실패`도 다음 빌드가 오면 `PDF 재빌드 완료` 위에 남지 않는다.

**멈춤은 멈춘 것보다 오래가지 않는다.** 창을 멈추게 하는 것은 상태 줄이나 그 자리 위의 마우스, 열린 `+N` 목록이다. 마우스는 그 위에서 실제로 움직여야 멈춘다(`pointermove`의 위치가 바뀔 때, `realMove`). 가만히 있는 포인터 아래에 그려진 것은 멈추지 않는다. 마우스로 [확인]을 누르고 손을 떼지 않으면 되돌리기 줄이 바로 그 포인터 아래에 그려지는데, 그 줄도 6초 뒤에 보낸다. 상태 줄이 숨거나 다른 자리로 옮겨질 때, 줄에서 메시지 하나가 빠질 때, 포인터가 어떤 식으로든 떠날 때(벗어남, 취소, 창 밖, 창 포커스 잃음) 그 멈춤은 끝난다(`lineHoverOut`·`lineVisible`). 멈춘 창도 첫 창 뒤로 30초(`NOTICE_HOLD_MAX`)를 넘기지 못한다. PDF 마크와 쪽 판정 줄의 칩은 글을 가리므로 4초(`CHIP_HOLD_MAX`)까지만 연장한다. 미뤄 둔 보내기는 그와 별도로 만든 뒤 6초+30초 안에 반드시 나가고, 페이지가 숨겨지면 그때 바로 나간다(`deferred()`).

| 메시지 | 자리 | 언제까지 |
| --- | --- | --- |
| 되돌릴 수 없는 성공(수정·되살리기·위치 바꾸기·풀기·알림 켜고 끄기) | 그리지 않는다. 바뀐 화면이 결과다. 화면 낭독기에는 읽어 준다(`#sr-news`) | — |
| 복사 | 누른 그 자리. 복사 버튼(위치 글자)이 체크 아이콘과 `복사됨`으로 읽히고, 화면 낭독기에는 `복사함: …`을 읽어 준다(`copiedMark`) | 1.5초(`COPIED_MS`) |
| 핀 저장·메모 덧붙이기의 되돌리기 | 새 핀(덧붙인 핀)의 마크 바로 위 칩 `저장됨 [되돌리기]`·`덧붙임 [되돌리기]`(`.nt-chip`). [×]를 누르면 알림만 사라지고 저장한 핀은 남는다. 휴대폰은 저장 뒤 시트가 접히므로 손가락이 고른 PDF 자리에 남아야 보인다 | 6초(`NOTICE_MS`). 마우스로 가리켜도 처음 뜬 뒤 10초 안에 사라진다. 초점으로는 멈추지 않는다. Ctrl+Enter로 보낸 답글은 초점이 [되돌리기]로 가므로, 초점으로 멈추면 초점을 옮길 때까지 보내지 않는다 |
| 끊긴 채 쌓은 핀의 되돌리기 | 그 핀의 점선 표시 위 칩 `쌓아 둠 [되돌리기]`. 쪽 표시가 없는 줄 핀은 고른 줄 바로 아래(§끊긴 채 보기와 핀 쌓기) | 6초. 핀이 큐에서 나가면 함께 사라진다 |
| 완료·삭제·확인의 되돌리기 | 카드가 있던 자리의 점선 줄 `핀 #N 삭제됨 · 휴지통에 30일 보관 [되돌리기] [x]`(`.nt-row`). 목록 순서에서 그 핀이 설 자리(최신순이면 그날의 날짜 줄 아래), 번호순이면 앞 카드 다음, 없으면 구획 맨 앞(§목록 순서) | 6초. 다른 곳을 눌러도 끝나지 않으며, 줄마다 제 창이 있다 |
| 답글의 되돌리기 | 그 카드 안, 버튼 줄 바로 위의 줄(`.nt-note`) | 6초 |
| 영구 삭제의 되돌리기 | 휴지통에서 그 행이 있던 자리의 줄 | 6초. 휴지통을 닫으면 상태 줄로 옮긴다 |
| 선택 버리기의 되돌리기 | 상태 줄. 버린 자리(작성 패널)가 이미 없다 | 6초 |
| 되살린 초안의 [버리기] | 상태 줄 | 다음에 다른 곳을 누를 때. 되돌리기가 아니라 알림이다 |
| 오류와 충돌 | 관계된 패널·구획 맨 위의 배너(`.nt-banner`). 그 동작([다시 시도], [변경 보기])과 [x]를 단다. 그 자리가 화면에 없으면 상태 줄의 오류(원칙 1) | [x]나 그 동작, 같은 자리의 다음 배너. 작성 패널의 배너는 작성 패널이 닫힐 때까지 |
| 배경 사건(다른 사람·에이전트·다른 문서) | 상태 줄. 그 사건으로 갈 칩에 빨간 점 | 아래 표 |
| 첫 방문 안내 | 상태 줄(`ⓘ`) | [x]나, 안내대로 했을 때(선택을 만들었거나 패널을 열었을 때) |

**되돌리기는 그 자리에 둔다.** 그 자리가 화면에 없으면(패널을 접었거나 구획을 접었을 때, 칩의 마크가 그려지지 않았을 때, 휴지통을 닫았을 때) 같은 동작을 상태 줄로 옮긴다(`offerSeen`·`offerToLine`). 어느 경우든 되돌리기는 닿는다. 저장 칩은 마크의 박스 위 왼쪽 끝에 붙고, 쪽 오른쪽 끝을 넘지 않게 왼쪽으로 민다. Markdown·텍스트 문서에는 마크가 없으므로 줄 왼쪽의 번호 배지 위에 붙고, 문서 첫머리라 위에 자리가 없으면 배지 아래에 붙는다(`.nt-under`). 배지를 다시 그리면 칩도 새 배지로 옮긴다(`drawPinMarks`). 칩이 배지 위에 있는 동안 배지의 설명은 배지 아래에 뜬다. 키보드로 저장하면 초점이 배지로 가서 그 설명이 [되돌리기]를 덮기 때문이다. 마크는 누름을 흘려보내지만 칩은 누름을 받고, 칩을 눌러도 그 아래 쪽에서 선택이 시작되지 않는다. 변경 보기의 [확인]도 같은 줄을 남기며, 원고로 돌아온 뒤 패널이 접혀 있으면 상태 줄이 그 자리다.

**배너는 그 패널·구획 위에 하나.** 자리는 작성 패널(저장 줄 바로 위), 검토 대기 구획(머리 아래. 구획이 비어 숨었으면 목록 맨 위), 목록 맨 위, 휴지통(열려 있는 동안은 다른 곳이 비활성이라 모든 배너가 여기로 온다)이다(`bannerHost`). 새 배너는 같은 자리의 옛 배너를 바꾸고, 보이게 스크롤한다. 새 배너는 보이게 스크롤하되, 시트·패널 위에 붙은 도구 줄들(`--list-top`)과 붙은 구획 머리 아래로 끌어 온다(`scroll-margin-top`). 휴대폰 시트에서 카드 [수정]의 충돌 배너가 도구 줄 밑에 들어가 첫 줄 `핀 #1 메모를 저장하지 않았습니다`가 가려졌다.

그 자리가 지금 화면에 없으면 배너를 그리지 않고 같은 글과 동작을 상태 줄에 둔다(원칙 1, `bannerShown`). 휴지통 배너는 휴지통이 닫혔을 때, 작성 패널 배너는 패널(휴대폰은 시트)이 접혔거나 작성 패널이 없을 때, 목록·검토 대기 배너는 패널이 접혔을 때다. 오류와 경고는 `#sr-alert`가 단언으로 읽는다. 점은 검토 대기 배너면 [검토], 나머지는 [핀 N]에 붙는다. [핀 N]의 점은 패널이 접혀 있을 때만이다. 펼친 패널이면 상태 줄이 이미 그 칩 바로 아래에 있다.

- 요청 실패는 `api()`가 부른 쪽이 정한 자리에 `{무엇} 실패 — {이유}`로 쓴다. 서버에 닿지 않았으면 [다시 시도]를 단다. 문서 열기의 [다시 시도]는 문서만 여는 것이 아니라 누른 일을 다시 한다. 링크의 제목, 보거나 고치려던 핀, 변경 보기까지 간다(`switchDoc`의 `retry`). 거절(`4xx`)을 알리는 메시지에는 [다시 시도]를 달지 않는다. 재빌드·문서 열기·화면 정보 읽기의 실패는 상태 줄(오류는 단언 낭독 `#sr-alert`)이다.
- **첫 화면 정보는 답이 올 때까지 다시 묻는다.** 그 답이 오기 전의 화면에는 문서도 폴링도 없어서, 한 번 묻고 말면 서버가 돌아와도 새로 고칠 때까지 `화면 정보 읽기 실패`에 머문다(느린 회선, 다시 뜨는 서버). 답이 없었거나 `5xx`면 5초(`FIRST_META_AGAIN_MS`) 뒤에, [다시 시도]를 누르거나 브라우저가 네트워크가 돌아왔다고 하거나 탭으로 돌아오면 바로 다시 묻는다(`openFirstDocument`). `4xx`는 서버의 답이므로 다시 묻지 않는다. 기다리는 동안 사람이 다른 문서를 열었으면 그 문서로 시작한다.
- **요청을 보내는 동작은 답을 기다린다.** 메시지의 동작이 요청이면(되살리기, 완료·삭제·저장·덧붙이기의 되돌리기) 답이 올 때까지 그 메시지를 그대로 두고 버튼을 `aria-busy`로 둔다. 그 사이 창도 멈춘다. 답이 오면 메시지가 사라지고, 실패했으면 그 실패가 위 규칙대로 보이는 곳에 남는다. 상태 줄의 [되살리기]가 실패했는데 메시지만 지워져 되살린 것처럼 보이는 일이 없다.
- **답이 늦으면 그렇다고 말한다.** 그 요청이 8초(`NOTICE_ACT_WAIT`, 판정 취소의 `CANCEL_ANSWER_WAIT`와 같은 상한) 안에 답하지 않으면 메시지가 `되돌리기의 답이 늦습니다`를 하던 일 앞에 단다(`noticeLate`. [되살리기]면 `되살리기의 답이 늦습니다`, 검토 대기 결과 줄 배너의 [다시 시도]면 `다시 시도의 답이 늦습니다`). 답이 오기까지 `#N 채택 판정 저장됨 · … [되돌리기]`로만 남으면 누른 것이 먹혔는지 알 길이 없다. 상태 줄의 메시지는 제 글을 `되돌리기의 답이 늦습니다 · #N 채택 판정 저장됨 · …`로 바꾸고 경고 아이콘으로 줄의 맨 앞(가장 새것)에 선다. 이 글은 설명 없는 제목 하나다. 긴 글이 넘치면 줄은 제목만 보이는데(`drawStatus`), 늦다는 말만 제목이면 무엇을 되돌리는지가 사라지고 줄도 좁아진다(떠 있는 줄이 394px에서 244px로). 하나로 두면 끝만 잘려 `되돌리기의 답이 늦습니다 · #12 채택…`까지 읽히고 줄 폭도 그대로다. 핀 패널이 열려 줄의 글 칸이 좁으면(1920에서 약 160px) 대상이 일부 잘릴 수 있다. 따로 메시지를 더하지 않는 것은, 초점이 처리 중인 그 [되돌리기]에 있으면 줄이 그 메시지를 지켜(아래 §상태 줄의 메시지) 새 메시지가 `+N` 뒤에 숨기 때문이다. 칩·카드 자리 줄·휴지통의 되돌리기와 [x]로 닫은 메시지는 상태 줄이 같은 글(`되돌리기의 답이 늦습니다 · <그 메시지>`)을 제 메시지 하나로 말하고, 그 메시지는 답과 함께 사라진다. 동작 하나에 늦다는 메시지 하나라 같은 알림이 둘 생기지 않는다. 이 동작은 아무것도 잠그지 않으므로 다시 풀어 줄 것은 없다. 늦은 답은 성공이든 실패든 한 번 처리한다(메시지가 사라지고, 실패는 위 규칙대로 남는다). 10초가 지나도 답이 없으면 실패로 끝난다(§끊긴 채 보기와 핀 쌓기의 **답이 없는 서버는 끊긴 서버다**). 그동안 사람이 초점을 다른 곳으로 옮겼으면(그 메시지의 버튼이 아닌 곳의 `focusin`) 늦은 답은 초점을 건드리지 않고, 동작도 초점을 가져가지 않는다(`run.away()`). 옮기지 않았으면 제때 온 답처럼 초점이 읽는 쪽 줄로, 목록의 카드 자리 줄이었으면 돌아온 카드로 간다. 다시 그리기가 같은 버튼에 초점을 돌려준 것과, 버튼이 사라져 초점이 갈 곳을 잃은 것은 옮긴 것이 아니다. 카드 자리 줄의 [되돌리기]처럼 답을 처리하는 다시 그리기가 메시지보다 먼저 그 버튼을 지워도 그렇다.
- **저장의 되돌리기는 삭제가 된 뒤에 작성 패널을 연다.** 삭제가 실패하면 핀은 그대로 있고 작성 패널을 다시 열지 않는다. 그래서 다시 저장해 같은 핀이 둘 생기지 않는다. 실패 메시지의 [다시 시도]는 되돌리기 전체를 다시 한다. 삭제가 되면 그때 선택과 메모를 되살린다. 그 답이 늦었고 그사이 사람이 초점을 다른 곳에 두었으면(위 '답이 늦으면 그렇다고 말한다') 작성 패널은 다시 열되 메모 칸이 초점을 가져가지 않는다. 실패 메시지의 [다시 시도]로 다시 한 되돌리기도 같다. [다시 시도]는 답을 기다리는 동작이 아니라서, 그 되돌리기가 제 지켜보기(`focusRun`)로 같은 것을 묻는다.
- **저장 실패**는 저장 줄 바로 위의 배너이고, 그동안 [핀 저장]이 [다시 저장]으로 읽힌다. 메모는 그대로다. 메모 팝오버가 메모를 쥔 동안에는(`body.noting`) 작성 패널이 화면에 없으므로 상태 줄에 뜨고 경고로 읽는다. 접힌 휴대폰 시트와 같은 길이다. 상태 줄은 제목만 보이거나 휴대폰에서는 점 하나라서, 팝오버의 메모 칸과 버튼 줄 사이에도 같은 글을 두 줄로 보인다(`.sp-err`, `drawSaveFailure`: 굵은 제목, 그 아래 까닭). 이 글은 다시 읽어 주지 않는다. 저장이 되거나 선택을 취소해 메모 칸이 닫히면 배너와 상태 줄, 팝오버의 실패가 사라지고 버튼 이름도 돌아온다. 실패의 글은 누를 때마다 그 요청의 까닭이다. 서버나 큐가 거절한 까닭을 말했으면 그것을 보이고, 답을 받지 못했으면 `서버에 닿지 않습니다`를 보인다(`savePin`).
- **저장 여부를 확인할 때** 새 핀의 요청에 실은 키(`idem`)로 서버에 묻는다. 서버가 `pin_idem`을 알리면 일반 핀과 제안 수정, 작성 패널·쪽 줄의 판정에 모두 키를 붙인다. 답을 잃거나 서버 오류(`5xx`)가 나거나 핀 번호를 받지 못하면 같은 문서에 `replay_only`로 묻는다. `200`과 `replay: true`, 양의 정수 핀 번호를 함께 받아야 그 키가 만든 핀을 확인할 수 있다. 서버가 키를 지원하지 않거나 조회로 저장을 확인할 수 없으면 초안을 남긴다. 일반 핀이 시간 제한에 걸리면 큐에 맡긴다(§끊긴 채 보기와 핀 쌓기). 저장이 확인돼도 기다리는 동안 새로 쓴 초안은 남긴다.
- **[다시 저장]**은 같은 탭에서 작성 패널에 남은 같은 요청에만 앞선 키를 쓴다. 첫 저장의 응답과 조회 결과를 받지 못했다면 재요청이 `429` 같은 `4xx`로 거절돼도 키를 지킨다. 재요청의 거절로는 첫 저장이 들어갔는지 알 수 없다. 첫 요청에서 거절을 확인했거나 문서 방문, 사용자, 선택, 작성 내용과 판정 등 요청이 바뀌면 다음 요청에는 새 키를 쓴다. 이 키는 초안과 함께 디스크에 저장하지 않는다.
- **작성 패널에서 저장을 확인할 때 휴지통도 읽는다.** 키를 다시 보내 얻은 핀이 서버에서 읽은 핀 목록에 있고 서버에서 읽은 휴지통에는 없을 때만 초안을 닫고 저장 성공과 [되돌리기]를 알린다. 캐시에 남은 목록으로는 저장을 확인할 수 없다.
  [다시 저장]을 누른 순간에 이미 서버에서 그 핀이 휴지통에 있음을 확인했고, 다시 읽은 결과에서도 같은 번호와 `rev`의 핀이 휴지통에만 있을 때 새 키로 한 번 저장한다.
  확인할 수 없으면 초안을 남기고 [되돌리기]를 보이지 않는다. 그사이 같은 핀이 되살아났다가 다시 휴지통에 들어간 경우에도 초안을 남기며, 새 핀을 저장하려면 [다시 저장]을 다시 눌러야 한다.
- **확인 충돌**(목록에서 새 닫기를 발견하거나 서버가 `409 conflict`로 답할 때)은 두 문장이다. 에이전트가 다시 닫았으면 경고 `핀 #N 은 다시 닫혔습니다 · 새 결과를 보고 확인하세요 [변경 보기]`, 사람이 이미 완료로 닫았으면 정보 `핀 #N 은 이미 완료로 닫혔습니다 · 확인할 것이 없습니다`이다(`confirmConflictText`·`confirmConflictKind`). `409 open`(이미 다시 열림)은 경고다.
- 빈 답글은 답글 칸의 오류 줄(`.r-err`)이 말한다. 보내지 못한 답글도 그 줄 하나가 말한다. 글은 칸에 돌아오고, 같은 실패를 배너로 한 번 더 알리지 않는다. 그 칸이 화면에 없으면(패널을 접었으면) 상태 줄의 오류다. 알림 스위치를 켤 수 없는 까닭은 스위치 아래 줄(`#m-notify-why`)이 말한다.
- 빌드 실패·LaTeX 오류와 연결 끊김은 상태 줄에서 오류 메시지 다음, 다른 메시지보다 앞에 온다. 일어나는 순간 `#sr-alert`가 단언으로 읽는다. 데스크톱의 오류 패널과 칩은 라이브 영역이 아니라서, 읽어 주지 않으면 알 길이 없다.
- 빌드 실패·LaTeX 오류는 오류 패널이 저절로 열리는 것이 그 자리다. 이 탭이 그 문서의 실패한 빌드를 처음 만날 때 열린다. 새로 연 탭도, 다른 문서에서 옮겨 온 탭도 같다. 한 번 본 문서로 돌아오면 칩만 남는다(`BUILD_ERR_BY`). 다른 문서를 보는 사이 그 문서의 새 빌드가 끝났으면 남겨 둔 실패는 버린다. 상태 줄의 실패 항목(compact)과 `빌드 오류 · 다시 보기` 칩(데스크톱, 오류 패널이 화면에 없을 때 — 패널을 접었을 때도)이 다시 여는 길이다. pull 결과 한 줄은 오류 패널 제목에 붙는다. 상태 줄의 [이유](main 동기화 막힘)는 그 문장을 버튼의 설명 상자로 보인다.

**상태 줄의 메시지.** 상태 줄(§모바일 레이아웃, 상태는 한곳에 모은다)은 오류 메시지(상태 줄로 온 오류·경고 배너 포함), 빌드 실패·LaTeX 오류, 연결 끊김, 나머지 메시지(새것부터), 빌드·동기화 항목 순으로 싣는다(`statusList`). 휴대폰·태블릿 시트는 도구 줄 안의 상태 버튼, 펼친 화면은 동작 줄 가운데, 짧은 화면은 위 줄이고, 데스크톱은 상태 칩(`#bar2`) 바로 아래 40px 줄(`#status-wide`)이다. 데스크톱 줄은 메시지와 재빌드의 `변경 없음`만 싣는다. 나머지는 칩이 이미 말한다(`statusShown`). 패널을 접으면 칩과 함께 PDF 영역 오른쪽 아래에 뜬다. 메시지는 되돌리기 말고 다섯 개까지 두고 나머지는 `+N` 목록에 있다. 다섯을 넘으면 가장 오래된 정보 메시지가 먼저 빠지고, 그다음이 가장 오래된 오류다. 되돌리기는 빠지지 않는다. 각각 그 동작과 [x]를 단다.

- 상태 줄의 되돌리기(와 `+N` 목록의 것)는 마우스가 상태 줄에 올라 있는 동안, 그리고 `+N` 목록이 열려 있는 동안 창이 멈춘다. 마우스가 떠나거나 목록이 닫히면 6초가 처음부터 다시 간다. 토스트와 같다(`lineHeld`). 멈춤의 끝과 한도는 위 '멈춤은 멈춘 것보다 오래가지 않는다'를 따른다.
- 키보드 초점이 아직 살아 있는 [되돌리기]에 있으면, 새 메시지가 와도 줄은 그 되돌리기를 그대로 보이고 초점을 지킨다. 새 메시지는 `+N`에 들어가고 `#sr-news`가 읽는다. 그 [되돌리기]의 답이 늦어지면 그 메시지가 제 글로 말한다(위 '답이 늦으면 그렇다고 말한다').

| 메시지 | 점 | 언제까지 |
| --- | --- | --- |
| 검토 대기로 넘어옴 [보기], 다른 사람이 지움 [되살리기]·[휴지통], 위치·요소를 잃음, 다시 열림, 나에게 온 이벤트(부름·담당·답글·삭제) [열기]·[되살리기], 쓰던 핀이 목록에서 빠짐 | 검토 요청은 [검토](데스크톱은 검토 대기 칩), 나머지는 이 문서의 것이면 [핀 N](패널이 접혀 있을 때만) | [x]나 그 동작. 검토 요청은 그 핀이 모두 검토 대기를 떠나면(확인·다시 열림·삭제, 이 탭에서든 다른 곳에서든) 또는 검토 대기 구획을 보면 점과 함께 사라진다(`reviewNewsStale`). 돌아왔을 때 모은 줄에 접힌 것도 같다(§새 소식의 돌아오면 한 줄) |
| 다른 쪽이 완료함, 다른 쪽이 확인함 | [핀 N](패널이 접혀 있을 때) | 6초 |
| 줄 이동(문서가 바뀐 메시지에 들지 않은 것), 이 탭이 누른 재빌드의 완료 | 없음 | 6초 |
| 문서가 바뀜 [변경 보기]·[바뀐 곳]·[열기], 남의 새 핀 [보기]·[열기], 돌아왔을 때 모은 한 줄 [펼치기] | 새 핀은 이 문서의 것이면 [핀 N](패널이 접혀 있을 때만) | [x]나 그 동작. 한도에 밀려나지 않는다(§새 소식) |
| 다른 문서의 빌드 실패·LaTeX 오류 [열기] | 없음 | [x]나 그 동작. 문서마다 한 줄이고, 그 문서의 빌드가 성공하거나 그 문서를 열면 사라진다(`buildFailureSource`) |
| 재빌드 중이라 막힘, 요청 실패 | 없음 | [x]나 그 동작 |

점은 지름 8px의 빨간 원(`--destructive`)이고 둘레 2px는 막대 색이라 칩에서 떨어져 보인다. 핀 버튼에서는 오른쪽 위 숫자와 겹치지 않게 왼쪽 위에 둔다. 사람이 그곳을 보면 없앤다. 패널이 열리면 [핀 N]의 점, [검토]·검토 대기 칩·메시지의 [보기]를 누르면 [검토]의 점과 검토 요청 메시지, 그 점을 단 메시지의 [x]·동작도 지운다(`noticeSeen`). 검토 요청의 핀이 검토 대기를 떠나도 그 메시지가 사라지고, [검토]의 점은 그 점을 단 메시지가 줄에 하나도 없으면 사라진다. 접은 데스크톱의 [핀 N]에 남은 점도 그때 사라진다.

**같은 사건은 한 번만.** 사건이 오는 길은 둘이다. 하나는 나에게 온 이벤트(§브라우저 알림의 흐름)이고, 탭에 포커스가 있거나 알림 스위치가 꺼져 있으면 상태 줄 메시지가 된다. 다른 하나는 목록 비교(`검토 대기로 넘어왔습니다`·`다시 열림`)다. 두 길이 같은 핀의 같은 전환을 8초 안에 알리면 이벤트 쪽이 이긴다(`noticeDupe`, 열쇠 `<이벤트>:<핀>`). 이기고 지는 것은 메시지가 아니라 열쇠마다다. 목록 비교가 여러 핀을 한 메시지로 모았는데 그중 한 핀의 이벤트가 나중에 오면, 그 핀만 목록 비교의 메시지에서 빠지고 나머지는 그 자리에서 다시 말한다(`noticeLess`, 묶음의 `less`). 이때는 새 소식이 아니므로 자리를 옮기지도, 다시 읽지도 않는다. 이벤트가 새 메시지가 아니라 같은 종류의 이벤트 메시지에 합쳐져 와도 같다(`newsDupe`). 거꾸로 이벤트가 먼저 와 있으면 목록 비교는 그 핀을 빼고 말한다(`keysHeld`). 모으는 동안에도, 모은 줄을 아직 펼치지 않았을 때도 같다. 모으는 중인 목록 비교 메시지(`gatheredLess`)와 접힌 줄 안의 목록 비교 메시지(`foldedLess`)에서 그 핀만 빠지고, 남은 것이 없으면 그 메시지가 모음이나 접힌 줄에서 빠진다. 줄에 선 이벤트 메시지가 모으는 사이 같은 종류의 이벤트로 자라도 그렇다. 낮은 쪽이 먼저 모였으니 `keysHeld` 로는 빠지지 않기 때문이다. 접힌 줄에 남은 것이 없으면 그 줄도 사라진다. 같은 종류의 사건이 여러 핀에 일어나면 한 메시지로 모인다(§새 소식의 같은 일은 한 줄).

**보내기를 미루는 되돌리기.** 답글, 검토 대기 핀의 [확인], 휴지통의 영구 삭제는 눌러도 곧바로 서버로 가지 않는다(`deferred()`). 되돌리기 줄이 사라질 때 보낸다. 6초가 지나거나, [x]를 누르거나, 페이지가 숨겨질 때(`visibilitychange`·`pagehide`, `fetch` `keepalive`)다. [되돌리기]를 누르면 아무것도 보내지 않고 글을 입력 칸에, 확인한 카드를 검토 대기 구획에 되돌린다. 줄이 남아 있는 동안에는 에이전트도 다른 사람도 그 변경을 보지 못하므로, 되돌리기가 "보낸 뒤 지우기"가 아니라 "보내지 않기"다. 페이지가 숨겨져 먼저 보낸 경우에는 줄도 함께 없앤다. 취소할 수 없게 된 [되돌리기]가 남아 있으면 취소된 줄 알기 때문이다. 답글이 기다리는 핀에서 [완료]를 누르면 답글을 바로 보내고, 서버가 답한 뒤에 닫는다(`sendWaitingReplies`). 닫힌 뒤에 간 답글은 그 핀을 다시 열기 때문이다. 답글을 보내지 못했어도 핀은 닫고, 글은 답글 칸에 되돌린다. [확인]과 [N건 확인]도 보낼 때 그 핀에서 기다리는 답글을 먼저 보낸다. 그 답글이 핀을 다시 열었으면 확인은 거절되고 배너가 말한다. Ctrl+Enter로 보낸 답글은 초점이 그 줄의 [되돌리기]로 간다.

**접근성.** 오류·경고 배너는 `role="alert"`라 그려질 때 읽힌다. 정보 배너와 되돌리기 칩·줄, 그리지 않는 성공은 늘 있는 `#sr-news`(`aria-live="polite"`)가 읽는다. 상태 줄은 제 낭독 노드(`.st-sr`, polite)가 읽는다. 오류 메시지, 화면에 없는 자리 대신 상태 줄로 온 오류·경고, 빌드 실패·LaTeX 오류, 연결 끊김은 `#sr-alert`(단언)가 읽고 `.st-sr`는 같은 글을 다시 읽지 않는다. 메시지의 글은 이미 화면 언어라 `translate="no"`다. 문서 이름·사람 이름을 인용해도 표의 낱말로 바뀌지 않는다.

모양은 한 벌이다(`.nt`). 앞머리 상태 아이콘(완료 `circle-check` 초록 · 경고 `triangle-alert` 호박 · 오류 `circle-x` 빨강 · 정보 `info` 주 색), 굵은 제목과 흐린 설명(글은 첫 ` — `, 없으면 첫 ` · `에서 가른다, `splitMessage`), 동작 버튼과 닫기 `x`다. 배너는 종류 색으로 옅게 칠한 `--radius-lg` 상자, 되돌리기 줄은 카드 크기의 점선 상자, 칩은 `--popover` 바탕에 `--shadow-sm`인 32px(터치 40px) 상자다. 글과 버튼은 세로 가운데가 0.5px 안에서 맞고, 크기는 4px 격자다. 터치에서 버튼은 그린 크기(`--ctl-touch-sm`)를 두고 44px 히트를 `::after`로 받으며, 글자는 12px 이상이다. 휴대폰의 배너·줄은 12px 가장자리, 글은 24px 선(`--ink`)에서 시작한다.

### 새 소식

다른 사람·에이전트·저장소·Limn 자체가 만든 변화도 상태 줄 하나가 말한다(§알림 자리). 새 상자·띠·토스트는 없다. 판단은 모두 화면이 이미 하는 읽기에서 나온다. 빌드와 `sync`, 문서별 커밋 목록(`/api/revisions`), 원문(`/api/source`), 핀 목록, 나에게 온 이벤트, 설치 버전(`/api/version`)이다. 서버 계약과 저장 형식은 그대로이고 GET은 아무것도 쓰지 않는다([ADR-0033](../adr/0033-update-notices-from-existing-reads.md) D1). 코드는 [`js/documents/flow-updates.ts`](../../src/limn/viewer/js/documents/flow-updates.ts)와 알림 저장소의 묶음·모으기(`platform/notices.ts`)다.

| 사건 | 메시지 | 얼마나 | 동작 |
| --- | --- | --- | --- |
| 문서가 바뀜(인스턴스가 당긴 머지, PR 없는 push, 서버 작업 트리의 수정, 다시 가져온 그림·PDF) | `본문이 바뀌었습니다 — PR #12 서론 다듬기 · Bob Park · 핀 2개 줄 이동 · 핀 1개 위치 잃음`. 커밋이 여럿이면 `커밋 3개 · PR #12, #13 · Bob Park, Carol Lee`, 없으면 `커밋 없이 파일이 바뀌었습니다`(그림 `그림을 새로 가져왔습니다`, 보기 전용 PDF `PDF를 새로 그렸습니다`). 어느 커밋이 새것인지 모르면(§새 소식의 본 것) 커밋을 대지 않고 `본문이 바뀌었습니다` 만 | [x]나 그 동작. 한도에 밀려나지 않는다(`keep`) | 커밋이 있으면 [변경 보기](새 커밋을 모르면 변경 보기를 그대로 연다), 그린 문서는 [바뀐 곳], 다른 문서는 [열기] |
| 남의 새 핀(공저자·에이전트, 판정 핀 포함) | `새 핀 #14 — Bob Park · 3쪽 · 서론 첫 문장…`, 판정은 `새 판정 #15 — … · 채택`, 여럿이면 `새 핀 3개 — #14, #15, #16 · Bob Park, 에이전트`, 다른 문서는 `메모에 새 핀 #5 — …`. 이 문서면 [핀 N]에 점 | [x]나 그 동작 | [보기]·[열기]: 첫 새 핀 |
| 나에게 온 이벤트 | §브라우저 알림의 문구. 스위치와 무관하다 | [x]나 그 동작 | §브라우저 알림 |
| 서버가 다른 Limn을 돌림 | 상태 항목 `Limn 0.4.52(으)로 바뀌었습니다 · 새로 고치면 새 화면을 씁니다`(짧게 `Limn 업데이트됨`). 데스크톱 줄에도 선다 | 새로 고칠 때까지 | [새로 고침] |
| 돌아옴(마지막 답 뒤 2분, `AWAY_MS`) | `자리를 비운 사이 (38분) — 본문이 바뀌었습니다 · 나를 부름 2 · 검토 대기 3`. 연결이 끊겼던 것이면 `연결이 끊긴 사이`, 이 기기가 전에 왔던 새 탭이면 `지난 방문 뒤` | [x]나 그 동작. 밀려나지 않는다 | [펼치기] |

**같은 일은 한 줄.** 메시지에는 묶음 열쇠가 있다(`groupNote`): 문서 변경 `upd:<문서>`, 새 핀 `new:<문서>`, 나에게 온 이벤트 `ev:<종류>`, 목록 비교의 `done`·`review`·`drop`·`confirmed`·`reopened`·`lost`·`el-lost`·`moved`다. 같은 열쇠의 메시지가 줄에 있으면 새 사건은 그 메시지에 합쳐진다. 메시지는 전체를 다시 말하고, 가장 새것으로 서며, 지나가는 메시지는 창이 다시 시작한다(`regroup`). 핀이 셋까지면 번호로, 넘으면 수와 앞의 셋으로 말한다(`핀 12개가 완료되었습니다 — #3, #5, #8 외 9개`). 그래서 에이전트가 핀 12개를 5초 틈으로 하나씩 닫아도 메시지는 하나가 자란다. 줄의 다섯 개 한도에 밀려 사라지지도 않는다. 메시지를 [x]로 닫으면 다음 사건은 새 메시지로 시작한다. 새 소식은 줄에 서 있는 되돌리기 뒤에 선다(`newsSlot`). 되돌리기는 6초 창 동안 누를 수 있는 자리에 있어야 하는데(§알림 자리 원칙 2), 그사이 온 공저자의 핀이 그것을 `+N` 뒤로 밀어냈기 때문이다.

**본 것.** 이 브라우저가 본 것은 `localStorage` 의 `limnSeen` 에 있다(`{v, pin, docs:{<문서>:{ver, rev}}}`). `ver` 는 문서가 보이던 판(빌드하는 문서는 화면 빌드 `build:<pages_build>`, 그리는 문서는 원문 `src:<src_mtime>`)이고, `rev` 는 그 판이 담은 그 문서의 최신 커밋, `pin` 은 새 핀으로 알린 가장 큰 번호다. 빌드하는 문서의 `rev` 는 체크아웃의 최신 커밋이 아니라 화면 빌드가 만들어진 커밋(meta의 `head`)에서 센다(`docBuild`, `shownRows`). 그 커밋이 그 문서의 이력에 있으면 그 행부터다. 없으면(그 커밋이 문서의 파일을 건드리지 않았다) 이력 전체다. 다만 빌드가 체크아웃보다 뒤처졌으면(`stale_build`, 커밋하지 않은 편집도 그렇다) 빌드가 그 가운데 어느 커밋까지 담았는지 읽기로 알 수 없다. 그때는 추정하지 않고 커밋을 적지 않는다(`rev` 가 빈 값). 커밋을 적지 않은 판 다음의 변경은 PR·작성자 없이 `본문이 바뀌었습니다` 로만 말하고, [변경 보기]는 변경 보기를 그대로 연다(`describeCommits` 의 `unknown`). 추정하면 빌드에 이미 있던 PR과 작성자를 새 변경의 것으로 말한다. 커밋을 아는 판을 보면 기준이 다시 선다. 당긴 체크아웃이 쪽보다 앞선 때 처음 와도, 그 커밋들은 빌드가 오면 PR·작성자와 함께 말한다. 기록은 앞으로만 간다(`verAfter`). 옛 탭이 옛 메시지를 닫아도 다른 탭이 적은 더 새 판(원문은 mtime, 빌드는 빌드 id의 시각과 번호)을 덮지 않는다. 탭들은 같은 기록을 쓰므로, 본 것은 그 문서의 이력이 답한 뒤에 다시 읽는다. 그 사이 다른 탭이 이 판이나 더 새 판을 보았으면 아무것도 말하지 않고, 이 탭이 그 변경으로 칠한 줄과 센 줄 이동도 메시지를 본 때처럼 걷는다(`forgetUpdate`). 다른 탭이 본 것이 그 사이의 판이면 그 판의 커밋 위만 센다. 처음 온 방문인지도 그때 다시 정한다. 그 사이 다른 탭이 이 판을 적었으면 처음 온 방문의 늦은 답도 그 기록을 덮지 않는다. 판이 같아도 늦은 답이 댄 커밋은 더 옛것일 수 있고(파일의 mtime을 바꾸지 않는 커밋), 덮으면 다음 변경이 그 커밋을 새것으로 다시 센다. 메시지를 닫을 때도 같다. 메시지는 기록이 더 옛 판일 때만 서므로, 그 메시지의 판을 이미 적은 기록은 다른 탭의 것이고 그대로 둔다. 브라우저 저장소가 읽기나 쓰기를 거절하면(`SecurityError`, 가득 찬 저장소) 본 기록과 이벤트 커서는 그 방문 동안 메모리에 둔다. 부팅은 멈추지 않는다. 서버에 두지 않으므로 다른 브라우저와 기기는 따로 센다([ADR-0033](../adr/0033-update-notices-from-existing-reads.md) D2). 처음 온 브라우저는 지금 것을 본 것으로 적고 아무것도 말하지 않는다. 문서 변경 메시지는 사람이 [x]나 그 동작을 누를 때만 본 것이 된다(`onEnd`). 그래서 보지 않은 변경은 새로 고쳐도, 다른 문서를 갔다 와도, 며칠 뒤 열어도 다시 말한다. 변경 보기의 `limnRevSeen`(§변경 보기)과는 따로다.

**문서가 바뀌었는지.** 확인은 화면에 새 판이 올 때 한다. 이 문서의 빌드가 끝났을 때(`pollBuildOnce`), 그리는 문서의 원문을 다시 그렸을 때와 방문의 첫 그리기(`buildMarkdownDoc`), 다른 문서의 빌드가 끝났거나 원문이 바뀌었을 때(`noteOtherDocs`), 문서를 바꿀 때, 부팅할 때다(`checkDocUpdate`). 첫 그리기도 묻는 것은, 부팅의 확인이 이력을 읽는 사이 원문이 바뀌면 그 확인이 제 판이 아니어서 그만두기 때문이다. 묻지 않으면 다음 변경까지 본 판이 없고, 그 변경을 처음 온 방문으로 여겨 말하지 않는다. 한 판을 읽는 확인이 이미 나가 있으면 같은 판의 확인은 다시 읽지 않는다(`UPDATE_STATE.checking`). 나가 있던 확인이 그만두거나 이력을 읽지 못하면(문서의 상태나 이력을 읽지 못했거나 다른 판이 왔다) 그것이 대신 맡았던 확인을 다시 묻는다. 그래서 끝내 확인되지 않는 판이 없다. 이력(`/api/revisions`)을 읽지 못한 것은 빈 이력이 아니다. 그 확인에 맡겨진 호출이 있으면 다시 묻는다. 없으면 어느 커밋이 새것인지 모르는 것으로 본다. 빌드가 체크아웃보다 뒤처진 때와 같다. 처음 온 브라우저는 그 판을 커밋 없이 본 것으로 적고, 아니면 PR·작성자 없이 `본문이 바뀌었습니다` 로 말한다. `커밋 없이 파일이 바뀌었습니다` 라고 말하지 않는다. 빈 이력으로 여기면 처음 온 방문은 커밋 없이 판을 적고, 본 판이 있으면 커밋이 있는데도 `커밋 없이 파일이 바뀌었습니다` 를 말한다. 화면에 없는 문서의 판은 문서 목록이 말하는 판(`src_mtime`·`pages_build`)이다. 이 탭이 전에 그린 그 문서의 원문은 떠날 때의 것이라 판이 아니다. 화면 판이 이 기기가 본 판보다 앞서지 않으면(`verAfter`) 변경이 아니다. 화면 밖에서 변경을 말하고 본 문서로 돌아오면, 원문을 다시 그리기 전까지 화면은 떠날 때의 줄을 보이기 때문이다. 본 `ver` 와 지금이 다르면 그 문서의 커밋 30개를 읽어, 화면 판이 담은 것 가운데 본 `rev` 위의 것을 센다(`describeCommits`). PR 번호는 커밋 제목에서 읽는다. squash 머지의 끝 `(#12)` 와 머지 커밋의 `Merge pull request #12` 다(`pullRequestOf`). 문서의 이력은 경로로 거른 것이라 머지 커밋이 빠질 수 있고, 그때는 그 PR의 커밋 제목이 보인다. 이 탭이 누른 재빌드가 새 pull 없이 끝났으면 변경이 아니라 그 답이다. `PDF 재빌드 완료 · N쪽 · S초` 가 6초 서고, 보이는 판을 본 것으로 적는다. 다만 보지 않은 변경이 서 있으면 그 메시지에 합쳐진다. 실패한 빌드는 쪽이 그대로이므로 변경이 아니다.

[변경 보기]는 변경 보기를 본 `rev` → 그 메시지가 말한 가장 새 커밋의 범위로 연다(`openUpdateRange`, `REVISION_VIEW.want`). 탭은 목록에서 고른 범위와 같다(§변경 보기). LaTeX·텍스트 문서는 소스 diff이고, Markdown 문서는 [그린 비교]다. 다만 변경 보기에서 마지막으로 본 탭이 [소스 diff]면 그 탭을 지킨다. 끝은 화면 판이 담은 커밋이지 체크아웃의 최신 커밋이 아니다. 체크아웃이 쪽보다 앞섰거나 메시지 뒤에 커밋이 또 들어왔어도, 그 커밋들은 범위에 넣지 않는다. 메시지가 말하지 않은 커밋을 그 변경으로 보이게 되기 때문이다. 그 커밋들은 그 빌드가 올 때 제 메시지로 말한다. 변경 보기가 열린 채 새 빌드가 와 목록을 다시 읽어도 범위는 메시지가 말한 기준과 끝 그대로다(`REVISION_VIEW.range` 의 `base` 와 `endSet`). 그사이 커밋이 30개 넘게 들어와 그 커밋들이 목록이 읽은 첫 쪽에 없어도 그렇다. 서버의 이력 창 밖으로 나가면 서버가 거절하고, 그 말을 보인다. 목록은 서버가 그 범위에 넣은 커밋을 칠한다. 그린 문서(Markdown·텍스트)는 화면이 앞뒤 원문을 모두 가지므로 줄 단위로 비교한다(`lineChanges`, 같은 머리와 꼬리를 떼고 Myers 비교, 500단계를 넘으면 가운데 전체를 한 곳으로). 비교의 기준은 아직 보지 않은 변경이 시작되기 전의 원문이다. 메시지가 서 있는 동안 원문이 또 바뀌면 방금 그린 원문이 아니라 그 기준과 다시 비교하므로, 먼저 바뀐 곳도 칠한 채 함께 센다. 기준은 메시지를 보면 지금 원문으로 넘어간다. 이 기기가 이미 본 변경은 기준을 세우지 않는다. 화면 밖에서 그 메시지를 닫았거나 다른 탭이 보았으면, 그 문서로 돌아와 다시 그려도 칠하지 않는다. 칠한 줄은 그것을 걷어 갈 메시지가 있을 때만 선다. 바뀐 줄은 메시지가 서 있는 동안 옅은 호박색 바탕(`.md-upd`, `--warning` 18%)으로 칠한다. 핀 줄의 초록 바탕과 선택의 파란 바탕과 다른 색이고, 테두리나 띠는 없다. 사라진 줄은 그 자리에 선 다음 줄을 칠한다. [바뀐 곳]은 메시지를 남긴 채 다음 바뀐 곳을 읽는 높이로 스크롤하고 핀으로 갈 때처럼 깜빡이며, 그 자리가 곧바로 읽던 자리가 된다(`goToNextChange`, `showLines`, `stay`, §그리기).

문서가 바뀐 메시지는 그 문서의 줄 이동과 위치 잃음을 센다(`countPinMove`). 메시지가 서 있는 동안과, 원고가 바뀐 것을 본 뒤 2분(`UPDATE_EXPECT_MS`) 동안 그 문서의 메시지를 아직 보지 않았을 때다. 메시지가 모으는 중이거나 모은 줄에 접혀 있어도 그 메시지가 말한다(`groupRedraw`). 모음이 끝나거나 [펼치기]를 누르면 줄 이동이 든 채로 놓인다. 다시 그린 원문의 바뀐 곳 수도 같다. 그 사이의 줄 이동은 따로 말하지 않는다. 메시지를 [x]로 닫은 뒤에 온 이동(유지 작업이 늦게 저장한 자리, [ADR-0028](../adr/0028-saved-pin-positions.md))은 닫힌 메시지에 넣지 않고 따로 말한다(`#3 줄 +2 이동`). 위치나 요소를 잃은 핀은 새 자리가 필요하므로 따로도 말한다.

**남의 새 핀.** 핀 목록을 읽을 때마다 이 탭이 본 가장 큰 번호보다 큰 핀 가운데 내가 만들지 않은 것을 문서마다 한 메시지로 말한다(`noteNewPins`, `freshPins`). 핀 번호는 다시 쓰이지 않으므로 번호로 센다. 첫 목록은 이 브라우저의 `limnSeen.pin` 과 비교한다. 그보다 높은 핀이 그사이 지워져 목록의 가장 큰 번호가 더 낮아도 본 번호는 그대로다. 휴지통에서 되살린 핀은 번호를 지키므로 새 핀이 아니다. 남의 핀의 답글·메모 수정·담당 변경·판정 변경은 알리지 않는다. 카드가 그대로 보이고, 나를 부르거나 내 핀이면 나에게 온 이벤트가 말한다.

**Limn이 바뀜.** 화면은 자기 버전을 안다([메뉴] 아래 `v0.4.51`, 화면을 내준 서버 프로세스가 채운다). 연결이 끊겼다 돌아온 폴링, 탭으로 돌아온 폴링, 그리고 1분마다(`VERSION_EVERY_MS`) `GET /api/version` 을 묻는다(`checkVersion`). 묻는 사이 온 물음은 나가 있던 물음에 맡기고, 그 답이 오면 한 번 더 묻는다. 나가 있던 물음은 재시작으로 내려간 프로세스에 갔을 수 있어, 그 답만 믿으면 돌아온 연결의 물음이 묻히기 때문이다. 8초(`API_WAIT.READ`) 안에 답이 없는 물음은 거기서 끊는다. 소리 없이 끊긴 연결에 갇힌 물음 하나가 뒤의 물음을 모두 막지 않게 하려는 것이다. 그 답은 지금 도는 서버 프로세스가 시작할 때 올린 버전이다([api.md](api.md) §버전·상태·사람). 디스크의 파일만 바뀌고 재시작하지 않은 서버는 옛 버전을 답하므로, 새로 고쳐도 옛 화면만 받는 동안에는 아무것도 말하지 않는다. 다르면 이 탭은 옛 화면으로 새 서버와 말하는 중이므로 상태 항목(`STATUS_KIND.OUTDATED`)이 연결 끊김 다음, 메시지보다 앞에 선다. 자동으로 새로 고치지 않는다. 업데이트 알림의 [새로 고침]은 미뤄 둔 보내기를 먼저 보내고 탭을 다시 연다(`reloadForUpdate`). 핀 목록과 [메뉴]의 [핀 다시 읽기]는 목록만 갱신한다. 작성 패널의 초안과 읽던 자리는 `sessionStorage` 에 남는다. 쓰던 답글·답글 초안·고치던 카드가 있으면 다시 읽지 않고 `쓰던 답글이나 수정이 있습니다 — 보내거나 저장한 뒤 새로 고치세요` 를 말한다. 답글 초안은 메모리에만 있기 때문이다.

**돌아오면 한 줄.** 마지막 답 뒤 2분이 지나 폴링이 답하면(탭을 숨겼거나, 기기가 잠들었거나, 연결이 끊겼던 때) 그 폴링과 그것이 시작한 빌드·문서 확인이 말하는 것을 모은다(`digestBegin`). 폴링 뒤 2.5초(`DIGEST_TAIL_MS`), 길어도 8초(`DIGEST_MAX_MS`) 뒤 끝난다. 하나뿐이면 그대로 말하고, 둘 이상이면 한 줄로 말한다. 어느 쪽이든 줄에 이미 있는 메시지 뒤에 선다. 그사이 온 것이 화면이 스스로 놓은 되돌리기나 안내를 줄 맨 앞에서 밀어내지 않게 하려는 것이다. 설명은 메시지마다의 짧은 이름이고, 이 문서의 것이 다른 문서의 것보다 앞이다. 같은 이름은 한 번만 쓰고 수를 붙인다. 수로 끝나는 이름(문서마다의 `새 핀 1`)은 수를 더한다(`digestLine`). 한 사건이 두 길로 와도 한 번만 모은다(§알림 자리의 같은 사건은 한 번만, 이벤트 쪽이 이긴다). 모으는 것은 묶음이 있는 새 소식뿐이다(문서 변경, 새 핀, 나에게 온 이벤트, 목록 비교). 그 점은 모으는 동안에도 바로 붙는다. 그동안 줄의 다른 메시지를 닫아도, 모으는 중인 메시지가 같은 점을 달고 있으면 점은 남는다(`dotHeld`). 되살린 초안 안내 같은 화면 자체의 메시지와 오류, 되돌리기는 온 대로 말한다. 오류는 지금 보이는 곳에 나와야 하기 때문이다(§알림 자리 원칙 1). [펼치기]는 모은 것을 하나씩 줄에 놓고 `+N` 목록을 연다. [x]로 닫으면 모은 것을 본 것으로 하고, 모은 묶음도 함께 끝난다(`digestClosed`). 그래서 새 핀은 본 번호로 적히고 다음 사건은 새 메시지로 시작한다. 모은 뒤 같은 묶음의 새 사건이 오면 그 묶음을 모은 줄에서 꺼내 합친다(`digestTake`). 접힌 검토 요청도 줄에 선 검토 요청과 같이 사라진다. 돌아온 폴링이 목록보다 먼저 말해 아직 모으는 중인 검토 요청도 같다. 말하지 않고 본 것으로 끝난다. 검토 대기 구획을 보면 모으는 중인 검토 요청도 본 것이 된다. 그 핀이 모두 검토 대기를 떠나거나(`dropStaleReview`) 검토 대기 구획을 보면(`noticeSeen`) 본 것으로 접힌 줄에서 빠지고, 그 묶음도 끝난다(`foldedGone`). 그대로 두면 [펼치기]가 낡은 요청을 점과 함께 다시 놓는다. 무엇이 빠지든(꺼내 합침, 이벤트에 자리를 내줌, 낡은 검토 요청) 접힌 줄은 남은 것만으로 설명과 점을 다시 단다(`digestRetitle`). 그래서 낡은 검토 요청이 빠진 뒤 [검토]의 점은, 그 점을 단 메시지가 줄에 하나도 없으면 사라진다. 하나가 남으면 그 하나를 이름으로 단 접힌 줄로 남고, 하나도 남지 않으면 줄이 사라진다. 이 기기가 전에 왔던 새 탭(`limnSeen` 이나 이벤트 커서가 있다)도 부팅 때 같은 방법으로 `지난 방문 뒤` 를 말한다.

**알리지 않는 것.** 내가 한 일(`markMine`, 이벤트의 `by`), claim과 그 연장·풀기, 변경 없는 재빌드, 사람 목록의 변화, 남의 핀의 대화다.

**접근성.** 새 소식은 모두 정중하게(`#sr-news`, 상태 줄의 `.st-sr`) 읽는다. 합쳐진 메시지는 글이 바뀔 때만 다시 읽는다. 상태 줄이 그 메시지를 앞에 보이면 줄의 `.st-sr` 가, 되돌리기 뒤에 서 있으면 `#sr-news` 가 읽는다. 처음 온 메시지처럼 둘이 함께 읽지 않는다. 오류는 지금처럼 단언(`#sr-alert`)이다.

**시험.** [`test_viewer_updates.py`](../../src/limn/viewer/tests/test_viewer_updates.py)가 순수 규칙(바뀐 줄, 커밋 설명과 PR 번호, 본 판보다 오래된 판, 이력을 읽는 사이 다른 탭이 본 판, 같은 판을 다른 탭이 적은 뒤 온 늦은 답과 닫은 메시지, 읽지 못한 이력, 첫 그리기의 확인과 한 판을 한 번 읽기, 새 핀, 모은 줄, 비운 시간, 맡긴 버전 확인, 상태 항목의 순서)을 node로, 묶음과 모으기(접힌 줄과 모으는 중의 낡은 검토 요청, 모으는 사이 자란 이벤트, 모으는 중이거나 접힌 문서 변경의 줄 이동과 바뀐 곳, 모으는 중인 메시지의 점 포함)를 실제 알림 저장소와 가짜 시계로, 흐름(그린 문서의 변경과 바탕, 보기 전에 또 바뀐 원문, 화면 밖에 둔 그린 문서의 변경과 그리로 돌아옴, 한 탭이 이력을 읽는 사이 다른 탭이 더 새 판을 본 두 탭, 체크아웃이 쪽보다 앞설 때와 그 범위를 연 채 새 빌드가 올 때 [변경 보기]의 범위, 닫은 뒤 늦게 저장된 줄 이동, 공저자의 새 핀, 에이전트가 하나씩 닫은 핀, 스위치를 끈 채 온 답글, 저장소를 거절하는 브라우저, 하나만 읽는 라이브 영역, 돌아왔을 때 한 줄)을 Chromium으로 본다. Markdown 문서에서 메시지의 [변경 보기]가 여는 탭(문서와 [그린 비교]에서는 [그린 비교], [소스 diff]에서는 [소스 diff])은 [`test_viewer_md_compare.py`](../../src/limn/viewer/tests/test_viewer_md_compare.py)가 본다. 새 Limn은 패키지 사본에서 띄운 실제 서버 프로세스로, 파일만 바꾼 때와 재시작한 뒤를 본다.

### 핀 마크의 조각

**인용문과 원고 범위를 구분한다.** 일반 텍스트 핀은 카드의 인용문을 펼치면 원고 범위 전체를 보여 준다. 접어 두면 같은 빌드에서 저장된 사각형의 두 대각선과 내부 글자를 다시 읽고, 저장된 인용문과 일치하는 선택을 줄별로 강조한다. 글자 없이 저장한 영역은 사각형을 표시한다. 다른 빌드에서는 옛 좌표를 쓰지 않는다. 확인된 상자가 한 쪽에 모였을 때만 그 쪽의 PDF 텍스트에서 본문 검색과 같은 방식으로 인용문을 찾는다. 현재 원고 상자 안에서 완전히 일치하는 곳이 한 군데면 그 문구를 강조한다. 같은 쪽의 다른 문단에 있는 일치는 세지 않는다. 쪽 전체에서 한 번만 일치하는 여러 줄 인용문은 바로 앞 줄이 같은 상자 안에 있고 마지막 줄이 같은 단에서 이어질 때 마지막 줄 중심이 상자 아래로 글자 높이 하나까지 벗어나도 허용한다. 위치 추정 표시는 유지한다. 다시 빌드한 뒤 정확한 문구를 찾지 못하면 아래의 구절 찾기를 시도한다. 원고 범위만 확인되면 배경을 칠하지 않고 가는 점선으로 범위를 표시한다. 번호에 마우스를 올리면 정확한 구절을 찾지 못했다고 알린다. 인용문을 직접 펼치면 원고 범위 전체에 색을 입힌다. 그림 요소는 요소 지도를 따른다.

**표 안에서 고른 글자와 다른 곳을 가리키는 상자.** 여러 줄짜리 LaTeX 환경에서 글자로 찾은 핀은 PDF를 다시 만들면 SyncTeX가 표와 무관한 소제목 한 줄만 돌려줄 수 있다. 추정 상자가 하나이고 높이가 쪽의 3% 이내이며 원래 선택과 떨어져 있으면 표시와 이동 모두 현재 PDF의 글자를 확인한다. 새 상자에 인용문 전체가 있으면 그곳을 따른다. 아니면 처음 고른 쪽에서 인용문이나 과반이 남은 짧은 구절이 한 곳에만 있고, 원래 가로 범위와 겹치며 위아래 두 줄 이내일 때 그 글자를 표시한다. 근거가 부족하면 그 상자를 그리거나 그곳으로 이동하지 않는다. 저장한 핀과 편집용 원고 범위는 유지한다.

LaTeX와 Typst 문서의 원고 범위는 쪽 위에 **조각마다 `.mark` 하나**를 그린다. 서버가 그 핀의 줄 범위를 재어 준 조각들(`boxes`, [api.md](api.md) §줄 핀의 상자 (`boxes`))이고, 조각은 쪽 순서로, 쪽 안에서는 위에서 아래로 온다. 마크마다 같은 `data-pin` 을 달아 핀 하나의 표시임을 밝히고, 조각이 가리키는 쪽이 아직 화면에 없으면 그 조각은 아무것도 그리지 않는다. 범위가 문단 하나면 조각도 하나다. 단이나 쪽을 넘는 범위에서만 여럿이 된다. 테두리(2px)는 상자의 경계에 걸쳐 그린다(`outline-offset`이 폭의 절반만큼 안쪽). 촘촘한 글에서 이웃한 두 마크는 상자가 맞닿는데, 테두리가 저마다 상자 안에 있으면 두 줄이 나란히 서서 4px 띠가 글자를 가린다. 경계에 걸치면 두 테두리가 같은 줄에 겹친다.

**기준은 첫 조각이다.** 핀 하나에 번호 배지도 하나여야 하므로 배지는 첫 조각에만 붙이고(그래서 그 배지가 이 핀의 위치를 다시 잡는 손잡이이기도 하다, §위치 다시 잡기의 지름길), 그 핀의 한 자리를 찾는 모든 길이 같은 조각을 찾는다. 저장·덧붙이기의 되돌리기 칩이 서는 자리, 카드 [보기]의 스크롤과 반짝임, 알림이 가리키는 자리다. 작성 중인 선택의 메모 팝오버만은 이 기준을 따르지 않고 화면에 보이는 조각 전부를 따른다. 팝오버는 핀 하나를 가리키는 표시가 아니라 지금 보고 있는 선택 곁의 입력 칸이라, 첫 조각이 화면 밖이어도 보여야 하기 때문이다(§패널 정리의 **선택 상자 곁 메모**, [ADR-0054](../adr/0054-selection-popover-follows-pieces-in-view.md)). 조각은 쪽 순서로 오고 쪽 안에서는 위에서 아래로 오므로, 첫 조각은 그 핀의 문서상 첫 `.mark` 이다. 조각마다 배지를 달면 핀 하나가 번호 여럿으로 읽히고, 아무 조각이나 기준으로 삼으면 [보기]가 범위의 가운데나 끝으로 간다.

**첫 조각이 범위의 머리인 것은 한 단 조판에서다.** 두 단에서 단 1 아래에서 단 2 위로 이어지는 문단은 단 2 조각이 쪽에서 더 위에 있어 먼저 오고, 그러면 배지와 [보기]가 범위의 이어지는 쪽에 선다. 서버의 조각 순서가 `(쪽, y, x)` 이고 박스에는 어느 단인지가 없어 읽는 순서로 세울 수 없기 때문이다([domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역). 기준이 **하나**라는 것과 그것이 **문서상 첫 조각**이라는 것은 그대로다.

**바깥 누름은 조각 전부를 본다.** 선택이 열려 있을 때 상자 밖의 PDF를 짧게 누르면 선택이 취소되는데(§패널 정리의 **상자 밖 누름**), 그 판정은 첫 조각이 아니라 **조각 모두**에 대해 한다. 뒤쪽 조각을 누르는 것도 그 선택을 누르는 것이다. 첫 조각만 보면 단을 넘은 범위의 둘째 덩이를 누른 사람이 쓰던 메모를 잃는다.

**조각은 함께 숨고 함께 두꺼워진다.** `H` 로 표시를 숨기면 조각이 모두 숨고(§핀 표시 숨기기), 카드에 마우스를 올리면 그 핀의 조각이 모두 두꺼워진다. 핀 하나의 표시이므로 일부만 반응하면 조각들이 서로 다른 핀으로 읽힌다.

**점선(`.est`)은 상자가 있어도 그대로다.** 상자를 받은 핀이 그 때문에 추정에서 풀리지는 않는다. 점선이 말하는 것은 "재빌드로 이 자리가 밀렸을 수 있다"이고([build-sync.md](build-sync.md) §위치 추정 (`est`)), 상자가 있다는 것은 "그 범위가 빌드가 읽은 줄에 그대로 서 있다"다. 서로 다른 사실이다. 그림 핀은 지금 빌드의 지도에서 요소를 찾으면 점선을 끄지만, 그것은 지금 빌드에서 요소를 찾은 것이라 추정이 사라진 경우다.

**상자가 없는 핀은 드래그한 사각형을 그린다.** 서버가 영역을 구하지 못했거나 조각 한도를 넘은 핀, 저장된 줄이 더는 핀의 글이 아닌 핀(닫힌 뒤 원고가 고쳐진 핀, 위치 잃은 핀 — [domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역), 영역 핀, 그림 핀, 쪽이 없는 문서의 핀이다. 화면에는 이 둘을 가르는 표시가 없다([domain.md](domain.md) §줄 핀 상자의 한계). 드래그한 사각형은 핀을 찍은 빌드의 자리이고, 위치 추정(`est`)이 거짓이면 화면 PDF가 그 빌드이거나 같은 원고의 빌드라 그 사각형이 핀의 글 자리이기 때문이다.

**상자 없는 줄 핀의 옛 좌표를 재사용하지 않는다.** LaTeX·Typst 원고에서 줄 범위가 있고 요소가 없는 핀에 현재 상자가 없고 `est`가 참이면 본문에 표시할 위치로 옛 사각형과 쪽 번호를 쓰지 않는다(`pastPlace`, [ADR-0057](../adr/0057-line-boxes-where-the-anchor-stands.md) D6). 현재 PDF에서 직접 찾은 구절에 점선 밑줄과 번호를 붙이고 카드에 `인용문 위치 추정`을 표시한다. 문맥으로 찾은 검토 문장은 아래의 별도 표시를 쓴다. 찾지 못하면 카드의 `과거 위치`나 `위치 잃음`으로 알린다. 그림 요소·영역 핀·보기 전용 문서에는 이 자동 표시를 적용하지 않는다. 번호를 누른 뒤에만 시도하는 이동은 아래 과거 위치의 검토를 따른다.

**검토 대기 핀은 누르기 전에도 찾을 수 있다.** 현재 상자가 없는 검토 대기 줄 핀은 일반 구절 찾기로 결정하지 못하면 인용문의 앞·뒤에서 각각 전체의 3분의 1 이상이면서 12자 이상인 고유 구절을 찾는다. 두 구절이 서로 다른 곳을 가리키면 보류한다. LaTeX 목록의 굵은 제목은 인용문과 연속 글자가 충분히 겹치고 현재 PDF에서 제목 전체가 한 번만 나올 때 그 제목을 표시할 수 있다. 자동 탐색은 Git을 읽지 않는다. 위치를 확인하지 못한 검토 핀은 본문에 상자를 그리지 않고 이전 쪽 아래에 `이전 N쪽 · 위치 미확인`과 번호를 모은다. 이전 쪽이 사라졌으면 첫 쪽 아래에 이전 쪽 번호를 명시한다. 번호를 누르면 본문 배지와 같은 검토 창이 열린다.

**문서를 따라 검토하기.** [검토 줄](../../src/limn/viewer/js/pins/view-review-route.ts)은 현재 PDF에 검토 대기 핀이 있을 때 문서 위에 나타난다. 사이드바 필터와 정렬에 관계없이 현재 문서의 핀을 한 번씩 보여 준다. 첫 표시의 쪽, 위에서 아래, 왼쪽에서 오른쪽, 번호 순이다. 쪽만 아는 핀은 해당 쪽의 끝에, 이전 쪽도 없으면 목록 마지막에 둔다. 위치를 확인하지 못한 번호에는 점선과 물음표가 붙는다. 번호나 이전·다음 버튼을 누르면 사이드바를 열지 않고도 검토 창에서 답글과 확인을 할 수 있다. 확인한 핀이 빠지면 다음 버튼은 이어서 볼 핀을 가리킨다.

위치를 특정하지 못하면 카드와 검토 창에 현재 확인한 이유를 표시한다. 문서·쪽·그림 요소가 없거나, 텍스트를 읽지 못했거나, 검색 한도에 걸리거나, 구절을 찾지 못했거나, 단서가 부족하거나, 후보가 여러 개인 경우를 구분한다. 검토 창에서는 저장한 인용문이 있으면 함께 보여 준다. [위치 다시 찾기]는 기존 핀 이동과 같은 경로로 필요할 때만 변경 이력과 원문을 조회하고 원고에 머문다.

**문장이 바뀐 경우.** [문장 색인](../../src/limn/viewer/js/pdf/rules-passage.ts)은 인용문이나 그 구절을 포함한 원문에서 드물게 나타나는 세 글자 조합으로 후보를 좁힌다. 고쳐 쓴 목록은 제목과 내용의 단서를 함께 쓴다. 인용문이 없는 문단은 시작·끝 문장을 단서로 삼는다. 상위 다섯 문장 안에서 글자의 순서, 삽입·삭제, 떨어져 남은 표현을 비교한다. 같은 문장이 여러 번 나오거나 점수가 비슷한 후보가 있으면 보류한다. 단이나 쪽을 넘어 문장을 잇지 않는다. 문장 추정은 50만 자 이내의 문서와 320자 이내의 문장에서만 한다.

검토 대기 핀은 현재 PDF에서 인용문을 찾지 못하면 이 색인으로 추정한 문장에 가는 점선 밑줄과 번호를 붙이고 카드에 `문맥으로 추정한 문장`을 표시한다. PDF를 읽는 동안에는 쪽 단위로 색인 작업을 나누고, 같은 PDF의 다시 그리기에는 색인과 검토 결과를 재사용한다. 완료 핀은 번호를 눌러야 찾는다. Markdown은 본문 줄과 문단의 이동에서 현재 원문과 이력으로 결정하지 못했을 때 원문 전체에서 후보 줄을 찾는다. 추정한 위치는 열람에만 쓴다.

**짧은 인용문.** 한 쪽에 현재 원고 상자가 있으면 48자 이내의 인용문은 앞이나 뒤의 단어가 바뀌었는지도 살핀다. 공백을 뺀 원문 길이의 55% 이상이 남고 서로 다른 글자가 둘 이상인 구절이 대상이다. 한글·한자가 있으면 최소 4자, 그 밖에는 7자다. 상자 안에서 한 곳에만 남은 가장 긴 구절에 점선 밑줄을 긋는다. 후보가 서로 다른 곳을 가리키거나 같은 구절이 반복되면 짧은 구절로 추정하지 않는다.

**구절 찾기.** [`view-recovery.ts`](../../src/limn/viewer/js/pdf/view-recovery.ts)는 PDF.js의 선택용 쪽 읽기를 공유한다. 본문 검색의 정규화 뒤 공백과 부드러운 줄바꿈을 무시하되 단 경계는 보존한다. 인용문 전체(12자 이상)가 한 군데에 있으면 우선한다. 수정된 문구는 인용문 길이의 35%를 기준으로 16~32자씩 대조한 뒤 남아 있는 가장 긴 연속 구절을 표시한다. 반복되거나 서로 먼 곳을 가리키면 보류한다. 원고 상자가 있으면 그 안에서만 인정한다. 문서를 모두 읽어야 중복을 배제할 수 있으므로 96쪽 이하, 인용문 2,048자 이하에서만 이 추가 탐색을 한다. 한 쪽이라도 읽지 못하면 문서 전체에 대한 판정을 생략한다. 검색어·선택 범위·저장한 좌표와 원고 줄은 바꾸지 않는다.

실행 정본은 [`js/pdf/view-quote.ts`](../../src/limn/viewer/js/pdf/view-quote.ts)의 `quoteDrag`·`pinQuotePieces`(인용문 강조), [`js/pdf/view-figure.ts`](../../src/limn/viewer/js/pdf/view-figure.ts)의 `pinPieces`(원고 조각), [`js/pdf/rules-geometry.ts`](../../src/limn/viewer/js/pdf/rules-geometry.ts)의 `isPiece`(조각 판정)와 [`js/pins/flow-list.ts`](../../src/limn/viewer/js/pins/flow-list.ts)의 `marks`(조각마다 `.mark` 를 그리고 첫 조각에 배지를 둔다)다.

### 핀 표시 숨기기

핀의 표시는 그 핀이 가리키는 것 위에 놓인다. PDF 쪽에서는 상태색 2px 테두리와 8% 바탕, 번호 배지이고, Markdown·텍스트 문서에서는 줄의 상태색 바탕과 왼쪽 여백의 배지다(§핀 표시와 목차). 그래서 표시가 있는 채로는 그 아래 것을 제 색으로 볼 수 없다. 고친 그림의 색을 확인하려는 검토 대기 핀이 바로 그 경우다. 표시를 둔 채로는 [확인]으로 판정부터 하거나 변경 보기로 화면을 바꿔야 그 아래를 볼 수 있다. 그래서 핀은 건드리지 않고 표시만 거두는 길을 둔다(`pins/input-hide-marks.ts`).

- **켜고 끄기.** 키 `H`를 짧게 누르면 표시가 꺼지고, 다시 누르면 켜진다. [메뉴]의 `핀 표시` 스위치(`#m-marks`, 보이는 동안 켜짐)도 같은 일을 하고, 상태를 바꿔도 메뉴는 열어 둔다. 터치 화면은 이 스위치로 한다.
- **잠깐 보기.** `H`를 350ms(`MARKS_HOLD_MS`) 넘게 누르고 있으면 누르는 동안만 바뀌고, 떼면 누르기 전으로 돌아간다(`marksAfterPress`). 켜져 있을 때는 표시 없는 쪽을, 꺼져 있을 때는 표시를 잠깐 본다. 표시는 키를 누르는 순간 바뀐다. 떼기를 기다리면 짧은 누름이 늦게 느껴지기 때문이다. 누른 채 창이 초점을 잃거나 탭이 가려지면 그 누름은 잠깐 보기로 끝난다.
- **키.** `h`를 치는 키다(Dvorak에서는 그 자리의 키). 라틴 글자를 치지 않는 배열(한글 자판, 입력기의 `Process`)에서는 자리로 가려 물리적 `H` 키다(`marksKey`). Shift·Ctrl·⌘·Alt와 함께 누른 것은 다른 키다. 입력 칸 안, 열린 대화상자 아래, 변경 보기(표시가 없다)에서는 받지 않는다.
- **꺼진 동안.** 상태 줄에 `핀 표시를 숨겼습니다 [다시 보이기]`가 선다. [x]나 그 동작을 누를 때까지 남고, 상태 줄의 다섯 개 한도에도 밀려나지 않는다(`keep`). 꺼 둔 것을 잊고 핀이 사라졌다고 읽지 않게 하려는 것이다. [x]로 닫으면 표시는 꺼진 채이고, [메뉴]의 스위치가 그 상태를 보인다. 잠깐 보기는 상태 줄에 아무것도 쓰지 않는다.
- **숨는 것과 남는 것.** 숨는 것은 쪽 위의 표시뿐이다. 마크는 조각 전부가 그려지지 않고 배지는 Tab과 화면 낭독기에서 빠진다(`visibility: hidden`). 초점이 배지에 있었으면 문서 영역으로 옮긴다. 핀, 카드, 쪽 판정 줄, 선택 상자, 고르는 중인 줄의 색은 그대로다. 핀 저장·덧붙이기의 되돌리기 칩도 제 마크 자리에 그대로 보인다. 칩은 마크 안에 서므로, 함께 숨으면 되돌리기에 닿을 수 없다. 요청은 보내지 않는다.
- **저절로 켜지는 때.** 카드의 [보기]가 그 핀의 표시로 갈 때 다시 켠다(`marksShow`). 가리키려는 표시가 숨어 있으면 [보기]가 아무것도 보이지 못한다. 목록을 다시 읽거나 쪽을 다시 그리는 일로는 켜지지 않는다.
- **기억하지 않는다.** 꺼짐은 이 화면의 상태다. 다시 읽으면 표시는 모두 보인다. 저장해 두면 며칠 뒤 연 원고에 핀이 없는 것처럼 보인다.

**그림 문서의 마크는 바탕을 칠하지 않는다.** 그림 문서의 쪽은 그림이고 색으로 판단하는 대상이다. 그래서 그 마크는 테두리와 배지만 그리고 8% 바탕을 얹지 않는다(`body.fig-doc .mark`). 밝은 테마에서 검토 대기 마크의 8% 바탕은 흰 면을 `#f3eefc`로, 옅은 노랑 `#fff3b0`을 `#f3e3b3`으로 보이게 한다. LaTeX 문서와 보기 전용 PDF의 마크는 바탕을 그대로 둔다. 글 위에서는 바탕이 영역을 알아보게 하고, 그 아래가 그림인지 뷰어는 알 수 없다. 그런 쪽의 그림은 표시를 숨겨서 본다.

**시험.** [`test_viewer_marks_hide.py`](../../src/limn/viewer/tests/test_viewer_marks_hide.py)가 키의 규칙(자판별 키, 누른 길이)과 실제 뷰어의 동작(끄고 켜기, 잠깐 보기, 창이 키를 잃을 때, 입력 칸과 대화상자, [다시 보이기], [보기], 숨은 마크 위의 되돌리기 칩, 초점이 있던 배지, 휴대폰의 스위치, 영어 문구, Markdown 문서의 줄 바탕과 배지)을 읽는다. 그림 문서 마크의 바탕은 `test_viewer_browser.py`의 `FigureDocuments`가 읽는다.

### 상태 표현

상태는 카드 왼쪽의 세로 색 띠가 아니라 점·아이콘과 글자로 가른다.

- 열린 카드: **머리 맨 앞의 작은 점(8px) 색**과 **같은 뜻의 배지**(글자·아이콘).
- 닫힌·삭제한 핀: 흐린 보관함 행의 **앞머리 아이콘**.

> **핵심**
>
> 어느 상태도 색만으로 가르지 않는다. 점도 `aria-label`과 설명 `상태: …`를 가진다.

배지 문구는 뜻이 드러나는 말로 쓴다. `⏳ 처리 중 · ~04:02`·`#20 안`·`일치 100%` 같은 기호와 줄임말은 뜻이 읽히지 않는다.

| 상태 | 점·아이콘 | 글자(배지) | 모양 |
| --- | --- | --- | --- |
| 열림 | 초록 점 `--status-open` | 없음(기본) | 카드 |
| 처리 중(claim) | 호박 점 `--status-claimed`(다크 `#f0b43c`, 라이트 `#b86e00`) | `clock` `처리 중 · …` | 카드 |
| 검토 대기 | 청색 점 `--status-review`(다크 `#95c5eb`, 라이트 `#285a80`) | `eye` `<작성자>님 확인 필요` | 카드(§스레드와 검토), 검토 대기 구획 |
| 다시 열림 | 초록 점(열림) | `rotate-ccw` `다시 열림`(경고색, 설명에 누가·언제·이유) | 카드 — 스레드의 마지막 닫기·다시 열기 기록이 다시 열기일 때 |
| 위치 잃음 | 경고색 점 `--status-warning` | `triangle-alert` `위치 잃음` | 카드, 테두리도 경고색 |
| 과거 위치 | (상태의 점 그대로) | `square-dashed` `과거 위치` | 카드 — 상태가 아니라 쪽 위 표시의 사정이다. 상자 없는 줄 핀의 위치가 추정이라 쪽 위에 그리지 않을 때(§핀 마크의 조각). 열린 핀과 검토 대기 핀 모두 단다. `위치 잃음` 이 있는 핀에는 달지 않는다 |
| 요소 잃음 | 경고색 점 `--status-warning` | `triangle-alert` `요소 잃음` | 카드, 테두리도 경고색. 그림을 다시 그린 뒤 지도에 핀의 요소가 없다(`el_sync`가 `lost`). 마크는 찍은 때 자리에 경고색으로 남고, 목록이 바뀔 때 `#N 요소를 잃었습니다` 알림이 한 번 뜬다. 요소가 옮겨 간 것(`moved`)은 배지가 없다 |
| 질문 | (열림과 같은 점) | `circle-question-mark` `질문`(주 색) | 카드 — 상태가 아니라 종류다 |
| 완료 | `check` 초록 `--status-closed` | 닫은 시각·답 한 줄 | 보관함 행(§보관함) |
| 삭제 | `trash-2` 회색 `--status-dropped` | 메모 한 줄, 남은 날 | 휴지통의 행(§휴지통), 글자가 더 흐리다(`--subtle-foreground`). 글 속 `#N`은 흐린 `#N 삭제된 핀` |

점·아이콘 색은 두 테마 모두 카드·패널 바탕 대비 3:1(비텍스트) 이상이다(3.7–10.0). 흐린 글자는 4.5:1 이상이다(`--subtle-foreground` 다크 6.4 / 라이트 6.0).

배지:

| 배지 | 뜻 | 보일 때 |
| --- | --- | --- |
| `처리 중 · 약 15분 · 20:40쯤` | 에이전트가 견적(`eta_min`)을 넣고 잡았다. 남은 분·시각 모두 5분 단위로 올림 | 견적 안 |
| `예상보다 늦어짐 (+5분)` | 견적을 넘겼다(초과 분, 5분 단위). 경고 색 | 견적 초과 |
| `처리 중 · 20:02부터 (23분째)` | 견적 없이 잡은 claim | 견적 없는 claim |
| `#20 범위 안` · `#20과 같은 범위` · `#20과 일부 겹침` | 다른 열린 핀과 겹침. 같은 범위 > 범위 안(가장 좁은 바깥 핀) > 일부 겹침 순으로 하나. 조사는 숫자 읽기로 가린다(`#2와`, `#20과`) | 겹칠 때. pins.md 번호 칸도 같은 말 |
| `위치 불확실` | 드래그한 글자가 찾은 줄 범위에 90%보다 적게 있다. 잴 글자가 없으면(`score` 없음) 달지 않는다. 그림 문서에서는 드래그가 고른 요소 안에 90%보다 적게 들어 있다. 30% 미만은 경고 색. 설명은 문장으로, 찾은 방법(PDF 좌표·원문 글자·그림 지도, 모르는 방법은 받은 이름 그대로) → 맞는 정도(줄로 찾았으면 드래그한 글자 중 그 줄들에 있는 몫, 지도면 드래그한 영역 중 요소 안에 든 몫) → 30% 미만이면 많이 어긋났을 수 있다는 말 → 확인할 것 순이다 | 90% 미만일 때만. 지도로 찾은 것은 90% 아래라도 확실하면 숨긴다(아래). 작성 패널의 위치 줄도 같다 |
| `줄 +3 이동` · `위치 잃음` · `수정됨` | 줄 맞춤이 옮김 · 앵커를 잃음 · 저장 뒤 고침 | 그대로. 단 그림 핀은 요소가 제자리(`el_sync`가 `ok`)이면 `줄 +3 이동`을 달지 않는다 |
| `과거 위치` | 이 핀의 줄이 지금 PDF의 어디에 찍히는지 확인하지 못해 쪽 위에 그리지 않았다. 설명은 줄 범위와 메모로 확인하라고 말한다 | 상자 없는 줄 핀의 `est` 가 참일 때(§핀 마크의 조각). `위치 잃음` 과 함께 달지 않는다 |
| `제안 수정` · `제안 수정 · 원문 바뀜` · `제안 수정 · 확인 불가` | 작성자가 바꿀 글을 직접 썼다 · 그사이 그 줄들이 제안의 원문과 달라졌다(`suggest_state` `changed`) · 원문과 대조할 수 없다(`unknown`). 뒤의 둘은 경고 색이고, 설명이 에이전트가 넣지 않고 답글로 알린다고 말한다. 카드는 같은 말을 diff 위의 경고 줄로 화면에 보인다(§제안 수정, §설명과 접근성) | 제안이 있는 열린 핀. 검토 대기·완료는 상태 없이 `제안 수정`만(§제안 수정) |

처리 중 배지의 시각은 보는 기기의 현지 시각이고 30초마다 다시 센다. 잠금 자동 해제 시각(`claim_until`)은 배지에 쓰지 않고 설명에만 둔다. 배지에 쓰면 그것이 예상 완료 시각으로 읽힌다. 잠금은 안전장치일 뿐이다([api.md](api.md) §처리 중 표시).

**지도로 찾은 위치는 확실하면 90% 아래에서도 배지를 숨긴다**(`mapSure`, `viaTag`). 지도 pick의 맞는 정도(`score`)는 고른 요소가 드래그에서 차지하는 몫이라, 범례·축 이름·눈금을 여유 있게 둘러 끈 드래그는 맞게 골라도 90%에 닿지 못해 배지가 섰다. 그렇다고 낮은 `score` 를 일률로 믿으면 안 된다. 작은 요소를 둘러 크게 끌면 그 요소가 후보에서 빠지고 뒤의 큰 상자(패널, 그림 전체)가 63~86%로 골라진다. 그 큰 상자는 제 넓이의 일부만 드래그에 덮인다. 그래서 pick 답이 주는 세 값을 모두 쓴다([api.md](api.md) §그림 문서의 pick·핀). `score` 가 75% 이상(`VIA_SURE_SCORE`)이고, 드래그가 요소를 95% 이상 덮고(`fill`, `VIA_SURE_FILL`), 다투는 요소가 없을(`rival` 이 `false`) 때만 숨긴다. 셋 중 하나라도 어긋나면 90%까지는 배지가 선다. 한계는 두 지도의 실측에서, 틀리게 고른 pick을 하나도 숨기지 않는 가장 낮은 값으로 잡았다(PR 설명에 수치). `fill`·`rival` 은 핀에 `score` 와 함께 저장되어 카드와 작성 패널이 같게 판정하고, 이 값이 없는 옛 핀은 `score` 만 보고 90%에서 숨긴다.

### 뜻과 모양

모든 시각적 구분은 뜻이 있어야 하고, 뜻 있는 것은 모두 눈에 갈려야 한다. 이 원칙에서 나온 규칙은 다음과 같다.

| 무엇 | 모양 |
| --- | --- |
| 누르는 참조(`No. 번호`·줄 범위·`N쪽`·글 속 `#12`·보관함 행의 줄 범위·[원래 요청]·[변경 보기]·[스레드 N]) | 링크 한 벌: 주 색 글자, 쉴 때 밑줄 없음, hover·초점에 실선 밑줄. 흐린 보관함 행에서도 누르는 말만 주 색이다. 회색 글자(작성자·시각·배지 속 `#20과 같은 범위`)는 누를 수 없다. 점선 밑줄은 풀리지 않은 '@말'(`.mention-bad`)만 쓴다 |
| 복사하는 글자(줄 범위 `.loc`) | 같은 링크 모양에 고정폭 글자 + `cursor:copy`, 설명 '누르면 복사'. 화면 낭독기에는 버튼이고(`role="button"`) Enter와 Space가 누른다 |
| 동작 | 맥락마다 강조 하나(작성 패널 [핀 저장] = default, 카드 [완료] = soft). 위험 동작은 가장 눈에 띄지 않는다(카드 [삭제] = 바탕 없는 위험 색 글자). 끈 버튼은 금지 커서(not-allowed), [핀 저장]의 '저장 대기'는 옅은 주 색 + 진행 커서 |
| 마우스로 누르는 넓이 | 작은 컨트롤(카드 머리의 `N쪽`·답글 수, 마크 배지, 카드 버튼, 구획 머리, 검토 대기 칩)은 그린 크기 그대로 `::after`로 24×24px 이상을 받는다(WCAG 2.5.8, `@media (pointer:fine)`). 터치는 44px다. 글 속 `#12`와 메모 줄 같은 글 안의 링크는 예외다 |
| PDF 쪽 위 마우스 커서 | 십자(`crosshair`) — 끌어서 영역을 고르는 곳이라는 표시. 첫 방문한 마우스 사용자에게는 한 번 상태 줄에 'PDF를 끌어서 고칠 곳을 고르세요' 안내가 뜬다(`pinPrefs.coach.mouse`, §알림 자리). 터치에는 길게 누르기 안내가 뜬다 |
| 사람 | 사진 또는 머리글자 원(주 색). 나는 이름 뒤 `(나)`(카드의 첫 댓글·스레드 글쓴이) |
| 에이전트 | `bot` 아이콘의 흐린 원 — 사람의 원과 가른다 |
| 시각 | 카드의 첫 댓글·스레드·상태 기록은 상대 시각과 절대 시각을 함께 쓴다(`14시간 전 · 11-01 20:41`). 상대 시각은 `방금`·`N분 전`·`N시간 전`·`N일 전`이고 7일이 되면 빠져 절대 시각만 남는다. 절대 시각은 `MM-DD HH:MM`, 올해가 아니면 연도를 붙인 `YYYY-MM-DD HH:MM`이다. 고친 메모는 머리에 `수정 <시각>`을 더한다. 접힌 카드의 미리보기는 상대 시각이 있으면 그것, 없으면 절대 시각으로 시작한다(`stampText`). 저장된 값 전체는 설명에 있다. 보관함과 판정 줄은 상대 시각(일주일 넘으면 `M-D`)이고 절대 시각은 설명에 있다(`relTime`). 보관함 행을 펼친 스레드도 같다. 모두 60초마다 다시 센다(`tickRel`). 시각은 말줄임으로 자르지 않는다 |
| 긴 글 | 스레드 글은 6줄에서 접고 [더 보기] 버튼을 둔다 — 접지 않으면 1,000자 답글 하나가 카드를 화면 몇 개 길이로 늘린다 |
| 검토 대기·완료 카드 | 겹침·위치 확실도 배지(`#N과 같은 범위`·`위치 불확실`)를 숨긴다 — 닫힌 핀은 줄 맞춤을 하지 않아 뜻이 없다 |
| 답글 수(`.th-n`) | 누르면 카드를 펴고 답글 칸을 한 번에 연다(접힌 compact 카드) |
| 검토 대기 수 | 검토 대기 탭과 핀 아이콘은 같은 필터를 적용한 수를 쓴다 |
| 나를 부른 핀 거르기 | 목록 도구 줄에서 `@` 아이콘 + 수(이름은 `aria-label`·설명) — 이름을 글자로 쓰면 좁은 패널에서 머리가 두 줄로 꺾인다 |
| 포커스 | 모든 조작 요소가 같은 `:focus-visible` 링(2px `--ring`). 링은 키보드에만 답한다. 누른 뒤(`html[data-input=pointer]`, `keyNavigates`)에는 스크립트가 옮긴 초점에도 링이 없고, 글자 입력 칸만 어디에 쓰는지 보이려고 링을 둔다. 시트는 열 때 스스로 초점을 받지만 닫을 때 초점을 스크립트로 돌려주고(이동 시트는 [본문 1/2 ▾]로, 도움말은 연 곳으로), 크롬은 마지막 입력을 키로 셌으면 그 초점에 링을 그리며 안드로이드에서는 탭이 그 셈을 풀지 않았다(`SheetCloseFocus`). 설명(툴팁)은 뜻이 글자로 다 드러나지 않는 곳에만 — 메시지 닫기 `x`는 `aria-label`만 |

**hover 모양은 마우스에만 있다.** 모든 `:hover` 규칙은 `@media (hover:hover)` 안에 있다. 터치 화면은 누른 컨트롤에 `:hover`를 남기므로, 그러지 않으면 [메뉴]에서 누른 행이 회색으로 남는다(`FrontendHoverForMouse`, `PhoneMoreAndHelp`). 대신 터치에서 누르는 동안만 버튼 면에 글자색 8% 안쪽 그림자가 덮이고(`:active`), 손을 떼면 사라진다. 그 밖의 `:active` 규칙은 하나뿐이고 모양을 바꾸지 않는다. 터치에서 카드의 제안 diff를 누름을 받는 노드로 만들어, 브라우저가 그 위의 누름을 곁의 컨트롤로 옮기지 않게 한다(§모바일 레이아웃 **누름은 받는 노드에 남는다**).

**누를 수 없는 컨트롤은 마우스에도 누름에도 답하지 않는다.** 끈 컨트롤(`:disabled`)과 기다리는 컨트롤(`aria-disabled="true"`)은 마우스를 올려도 쉴 때 모양 그대로다. 채움·글자색·테두리·밑줄 어느 것도 바뀌지 않는다. 기다리는 컨트롤은 쪽 판정 줄의 낱말·[판정 취소]와 이유 팝오버의 [저장]처럼, 저장이나 첫 핀 목록을 기다리는 동안 초점은 지키되 누름은 받지 않는 컨트롤이다(§판정 핀). hover 면은 누르면 된다는 표시다. 그래서 누를 수 없는 컨트롤이 그 면을 받으면 누를 수 있는 것처럼 보인다. [메뉴]의 끈 `브라우저 알림` 행이 `--accent`로 채워졌다.

- 뷰어 CSS의 모든 `:hover`는 `:where(:not(:disabled,[aria-disabled="true"])):hover`로 쓴다. `:where()`는 명시도를 더하지 않으므로, hover 규칙끼리의 우열과 쉴 때 규칙과의 우열은 가드가 없을 때와 같다.
- 터치의 누름 그림자도 두 상태를 건너뛴다(`button:active:not(:disabled,[aria-disabled="true"])`).
- 끈 컨트롤은 불투명도 0.65와 금지 커서로 끈 것을 말한다(위 표의 동작 행).
- 기다리는 컨트롤은 바쁨 커서(`cursor: progress`)로 기다린다는 것을 말한다. hover 면도 없이 화살표만 남으면 고장 난 것처럼 보이기 때문이다. 둘은 마크업이 가른다. 까닭이 있어 끈 컨트롤은 `disabled` 속성이고(`브라우저 알림` 행, 선택 없는 작성 패널의 판정 낱말) 금지 커서를 그대로 둔다. 잠시 기다리는 컨트롤은 `aria-disabled="true"`다. 이유 팝오버의 [저장]이 충돌로 멈춘 동안(더 새 메모를 읽고 [그 위에 쓰기]를 고를 차례)은 기다리는 것이 사람이라 금지 커서다.

확인은 둘이다. `FrontendHoverForMouse`는 내보내는 CSS의 모든 `:hover`에 가드가 있는지, 누름 규칙이 두 상태를 빼는지 본다. [`test_viewer_disabled_hover.py`](../../src/limn/viewer/tests/test_viewer_disabled_hover.py)는 Chromium과 Firefox에서 [메뉴]의 끈 `브라우저 알림` 행, 첫 목록을 기다리는 쪽 판정 줄 낱말, 버튼 변형 일곱(변형 없음·default·secondary·ghost·soft·destructive·badge)의 끈 판과 기다리는 판이 마우스 아래에서 쉴 때 모양과 같은지, 커서가 끈 판은 금지이고 기다리는 판은 바쁨인지 본다. 누를 수 있는 이웃이나 같은 변형은 바뀌는지도 함께 본다. 터치 누름은 정적 검사만 본다. 헤드리스 Chromium에서는 DevTools로 합성한 손가락이 `:active`를 켜지 않기 때문이다.

**[변경 보기]의 안내 줄.** 글이 길면 글이 줄바꿈되고 [원고로]·[확인] 버튼은 잘리지 않는다. [확인]은 검토 대기 핀일 때만 있고 카드의 [확인]과 같은 동작이다. 휴대폰·태블릿 시트에서는 두 버튼이 변경 보기 아래쪽 sticky 줄에 붙는다. [변경 보기]를 누를 때 보던 문서를 기억해(`REV_BACK`) 그 문서로 돌아간다. 다른 문서면 버튼이 `<문서 이름>(으)로`라고 말한다. 소스 diff는 늘 줄을 바꿔 보인다. 문단 하나를 한 줄로 쓰는 원고가 흔해, 줄바꿈 없이는 폰에서 diff가 화면 여러 개 폭이 되기 때문이다. 전에 있던 [줄바꿈] 토글과 그 저장값(`pinPrefs.diffWrap`)은 없앴고, 옛 저장값은 부팅할 때 지운다.

### 설명과 접근성

설명(`data-tip`)은 마우스로 가리키면 뜨는 상자(`#tip`, [`js/platform/tooltip.ts`](../../src/limn/viewer/js/platform/tooltip.ts))다. 같은 설명이 키보드와 화면 낭독기에도 닿는다. 설명은 컨트롤이 무엇을 하는지, 에이전트가 그 핀을 어떻게 다루는지를 말하고, 그 뜻은 마우스가 없는 사람에게도 같기 때문이다.

- **초점을 받는 컨트롤은 설명을 접근 가능한 설명으로 가진다.** 버튼·링크·입력 칸과 `tabindex`가 있는 요소는 설명을 `aria-description`으로 가져, 화면 낭독기가 초점에서 이름 다음에 읽는다. 작성 패널의 [제안 수정] 스위치는 `switch "제안 수정"`에 설명이 붙어 읽힌다. 복사는 설명 속성(`data-tip`, 없으면 `data-tip-press`)이 바뀔 때마다 다시 한다(`tipDescribe`, `MutationObserver`). 설명이 사라지면 복사도 지운다.
- **화면 언어로 읽힌다.** 영어 화면에서는 번역기가 `data-tip`을 바꾼 뒤의 글을 복사한다. `aria-description`은 번역하는 속성(`I18N_ATTRS`)이 아니므로 다시 번역되지 않는다. 그래서 메모를 인용한 설명(`#38 · 완료`)도 쓴 그대로 읽힌다.
- **이름을 되풀이하지 않는다.** 설명이 이름과 같으면 설명을 주지 않고, 이름과 구분자(`:`·`—`·`·`)로 시작하면 그 뒤만 준다(`descriptionBeyondName`). `폭 맞춤: PDF 쪽 폭을 왼쪽 화면 폭에 맞춥니다 (Ctrl/⌘ 0)`는 이름 `폭 맞춤`, 설명 `PDF 쪽 폭을…`으로 읽힌다. 이름은 `aria-label`, 없으면 요소의 글자다. 설명 안에서 이름의 낱말 사이에 쌍점이 있어도 같은 이름으로 본다(`담당: Bob Park — 에이전트는 이 핀을 건너뜁니다`는 `담당 Bob Park`의 설명 `에이전트는 이 핀을 건너뜁니다`). 구분자 없이 이름의 글자로 시작하는 설명(`지금 빌드의 그림을 보입니다`)은 문장이라 그대로 준다.
- **그리는 코드가 정한 설명이 이긴다.** `aria-describedby`가 있는 컨트롤(제안 문안 칸의 아래 줄, 브라우저 알림 스위치의 이유)과, 그리는 코드가 `aria-description`을 직접 쓴 컨트롤(그림 문서의 요소 경로, 저장 중인 판정 낱말의 빈 설명 §판정 핀)은 그대로 둔다.
- **배지는 설명을 낭독용 글자로 함께 가진다.** 초점을 받지 않는 배지(`.badge`)와, 스스로 그렇게 표시한 이름표(`.tip-read`: 작성 패널과 편집 카드에서 [제안 수정] 자리에 서는 이유 `영역에는 제안 수정 없음`)는 설명을 자기 글자 뒤의 낭독용 글자로 가진다. 글자는 속성(`data-tip-sr`)에 두고 1px로 가린 생성 글자(`[data-tip-sr]::after`의 `content`)로 그린다. 화면 낭독기는 카드를 읽으며 `제안 수정: 작성자가 바꿀 글을 직접 썼습니다 — 에이전트가 이 줄 범위에 넣고…`를 듣는다. 가린 글자라 화면의 배지는 그대로이고, Tab 순서도 그대로다. 생성 글자라 선택해 복사해도 따라오지 않고 브라우저의 찾기에도 걸리지 않는다. 가린 글자 노드(`.sr-only` 칸)였을 때는 배지를 걸친 선택이 설명 전체를 복사했고, 찾기가 보이지 않는 결과를 골랐다. 설명이 바뀌면(처리 중 견적) 글자도 따라 바뀐다. 이름을 `aria-label`로 가진 배지(이전 판정 표시, `role="note"`)는 그 이름만 읽히고, 초점을 받는 컨트롤 안의 배지는 글자가 그 컨트롤의 이름이 되므로, 둘 다 더하지 않는다. 사실 줄의 담당 칩(`.as-chip`, §모바일 레이아웃의 사실 줄)도 더하지 않는다. 사실 줄은 종류·담당·상태를 한 줄로 읽히게 지은 글이고, 그 설명(사람에게 맡긴 핀은 에이전트가 건너뛴다)은 그런 카드마다 같은 말이라 되풀이만 된다. 누를 수 있는 담당 칩은 버튼이라 그 설명을 접근 가능한 설명으로 가진다. [제안 수정] 경고 배지(`.tip-shown`)도 더하지 않는다. 카드가 그 설명을 diff 위의 경고 줄로 화면에 보이고, 그 줄이 카드와 함께 읽히기 때문이다(아래 **경고 배지의 설명은 카드에 보인다**).
- **경고 배지의 설명은 카드에 보인다.** `제안 수정 · 원문 바뀜`·`제안 수정 · 확인 불가` 배지의 설명은 낭독용 글자가 아니라 카드의 보이는 한 줄이 말한다(§제안 수정의 경고 줄). 소유자가 정한 것이고, 이유는 셋이다. Limn을 쓰는 사람은 화면 낭독기를 쓰지 않아 낭독용 글자는 아무에게도 닿지 않는다. 그 사람들은 데스크톱·폴더블·태블릿을 대부분 터치로 쓰는데, 터치에서는 설명 상자가 길게 눌러야 떠서 경고가 있는 줄 알아야 찾아볼 수 있다(§모바일 레이아웃 **툴팁과 포커스**). 그리고 이 설명은 에이전트가 그 제안을 넣지 않는다는, 작성자가 손을 써야 하는 경고라 할 일까지 늘 보여야 한다. 그래서 `changed` 줄의 할 일은 편집 카드를 여는 버튼이고, 편집 카드도 같은 경고를 말한다(§제안 수정의 경고 줄의 동작, 편집 카드). 그 대가로 경고 상태의 카드는 모든 사람에게 한 줄 길어지고, `changed` 카드는 Tab이 한 번 늘어난다. 그 버튼은 설명을 띄우려는 초점이 아니라 할 일을 누르는 자리다. 배지의 설명 상자(`data-tip`)는 그대로 있고, 다른 배지와 이름표는 낭독용 글자를 그대로 가진다.
- **설명 때문에 Tab 순서를 늘리지 않는다.** 초점을 받지 않던 요소를 설명 때문에 초점 받게 만들지 않는다. 배지를 `tabindex="0"`으로 만들면 키보드로도 설명 상자를 띄울 수 있지만, 설명이 있는 배지마다 Tab이 한 번씩 늘어 긴 목록을 지나기 어려워진다. 설명을 카드에 늘 보이면 모든 사람의 카드가 바뀌므로, 그렇게 하는 것은 할 일을 말하는 경고 배지뿐이다(위). 낭독용 글자는 화면과 Tab 순서를 그대로 둔다. 그 대가로 눈으로 보는 키보드 사용자는 배지의 설명 상자를 띄울 수 없고 배지의 글자만 본다.
- **키보드 초점이 상자를 띄운다.** WAI-ARIA 툴팁 패턴대로, 키보드로 옮긴 초점은 마우스로 가리킬 때처럼 300ms 뒤 그 컨트롤 곁에 상자를 띄운다. Esc와 초점이 떠나는 것(`focusout`)이 닫는다. hover가 없는 기기(키보드를 붙인 태블릿)도 같다. 터치 직후의 흉내 `focusin`으로는 띄우지 않는다는 규칙(§모바일 레이아웃 **툴팁과 포커스**)은 그대로이고, 키보드의 초점인지는 초점 고리와 같은 `html[data-input]`으로 가린다(§뜻과 모양의 포커스 행). 다시 그린 분절에 페이지가 돌려준 초점(`focusGivenBack`, §디자인 토큰과 컴포넌트)도 같은 기준으로, 마지막 입력이 키일 때만 띄운다. 떠 있는 상자는 Esc 한 번이 먼저 닫는다(§조작 한눈에의 Esc 행). 시트·메뉴·도움말(모달 대화상자) 안 컨트롤의 상자도 그 대화상자보다 먼저 닫히고, 다음 Esc가 대화상자를 닫는다. 키 처리기는 열린 대화상자의 Esc를 브라우저에 맡기는데, 그 닫기 요청이 상자와 시트와 컨트롤의 초점을 한꺼번에 가져갔기 때문이다. 그래서 상자가 떠 있으면 그 Esc의 기본 동작을 막는다(`tipEscKey`, 글자 입력 칸 밖에서만). 아직 뜨기 전(300ms 안)의 상자는 어느 Esc에나 취소되어, 그 키 뒤에 뜨지 않는다.
- **Tab의 스크롤이 상자를 가져가지 않는다.** 스크롤은 상자를 닫는다. 상자가 선 자리가 움직이기 때문이다. 다만 키보드 초점이 띄우려던 상자는, Tab이 그 컨트롤을 화면 안으로 스크롤한 뒤 다시 기다렸다가 뜬다. 목록 아래쪽 카드로 Tab하면 그 스크롤이 상자를 취소해, 키보드로는 화면 밖에서 온 컨트롤의 설명을 볼 수 없었다.
- **움직임 줄이기는 지금 설정을 따른다.** 시스템의 `prefers-reduced-motion: reduce`이면 애니메이션과 전이가 없고(`responsive.css`의 전역 규칙), 패널이 밀려 들어오지 않으며(§펼친 화면 레이아웃), 스크립트의 스크롤은 미끄러지지 않고 바로 간다. 쪽 이동, 목차, 카드 [보기], Markdown 제목, 카드 목록의 카드·검토 구획, 변경 보기의 [바뀐 곳], 목차 패널의 따라가기가 모두 그렇다. 설정은 움직일 때마다 지금 값을 읽는다(`REDUCED_MOTION_QUERY`, 스크롤은 `scrollMotion()`). 탭을 연 채 설정을 바꾸면 다음 움직임부터 따른다. 전에는 스크롤 방식을 불러올 때 한 번 정해(`SMOOTH`), 나중에 켠 설정이 패널과 목차 따라가기에만 닿고 쪽·제목·카드 이동은 계속 미끄러졌다(#418). 변경 보기의 [바뀐 곳]은 설정과 상관없이 미끄러졌다. 새 스크립트 스크롤은 `behavior`를 바로(`'auto'`·`'instant'`) 또는 `scrollMotion()`으로만 쓴다(`test_viewer_scroll_writes.py`). CSS는 `scroll-behavior: smooth`를 두지 않는다.
- 글자 입력 칸(`textarea`)에는 키보드 초점에도 상자를 띄우지 않는다. 쓰는 동안 원문을 가리고, 상자가 첫 Esc를 가져가 취소하려던 핀이 저장됐기 때문이다. 접근 가능한 설명은 그대로 있다.

확인은 [`test_viewer_tips.py`](../../src/limn/viewer/tests/test_viewer_tips.py)다. `TipDescriptionLogic`이 이름을 뺀 설명(`descriptionBeyondName`)을 node로, `TipDescriptions`가 실제 뷰어를 띄워 Chromium이 화면 낭독기에 주는 접근성 트리(CDP `Accessibility.getPartialAXTree`)의 역할·이름·설명을 한국어와 영어 화면에서 본다. `TipKeyboard`는 키보드를 붙인 터치 태블릿에서 Tab이 상자를 띄우고 Esc와 초점이 떠나는 것이 닫는지, 탭은 띄우지 않는지, 뜨기 전의 Esc, 목록을 스크롤한 Tab, [메뉴] 시트(태블릿)·메뉴(데스크톱) 안 상자의 Esc 두 번을 본다. `TipReadAlong`은 [제안 수정] 배지와 스위치 자리의 이유가 접근성 트리에서 글자 뒤에 설명을 읽히는지, 그 글자가 1px로 가려져 배지를 움직이지 않고 초점을 받지 않는지, 배지를 걸쳐 복사해도(Ctrl+C, 붙여넣어 확인) 찾기(`window.find`)로도 설명이 나오지 않는지, 설명이 바뀌거나 사라지면 따라 바뀌는지, 영어 화면에서 영어인지 본다. 경고 배지(`원문 바뀜`·`확인 불가`)는 설명 상자를 지닌 채 글자만 읽히고, 카드가 경고 줄과 함께 읽히는지도 본다.

## 협업 UI

### 스레드와 검토

핀마다 되묻고 답하는 스레드와, 에이전트가 닫은 핀을 사람이 확인하는 검토 대기를 보이는 화면이다. 데이터와 전환은 [api.md](api.md) §스레드와 §검토 대기가 맡는다.

**문서 위에서 검토하기.** 답변은 원래 줄바꿈을 살려 최대 52ch 폭으로 끝까지 보여 준다. 문서 영역의 남은 높이를 넘으면 위쪽 동작 줄은 고정하고 답변 안에서 스크롤한다. 쓰기 권한이 있는 사람이 검토 대기 번호를 누르면 목록을 펼쳐 두었을 때도 원고 위에 처리 답변과 [변경 보기]·[답글]·[확인]이 뜬다. 처리 답변이 비어 있으면 요청을 보여 준다. PDF에서는 검토 범위 안을 짧게 눌러도 같은 창이 열린다. 두 검토 범위가 겹친 곳은 번호로 구분한다. 링크와 드래그, 선택 모드에서의 탭은 기존 동작을 유지한다. 비교를 지원하지 않는 Typst 문서에서는 [변경 보기]를 생략한다. 번호 옆 화살표를 누르면 목록의 카드로 간다. 화면 폭과 관계없이 접힌 핀 목록은 그대로 둔다. 창은 스크롤과 확대·축소에서 번호 곁을 따라간다. 문서에서 답글을 보내거나 확인하면 검토 창 자리에 [되돌리기]가 6초 동안 남는다. 확인으로 번호가 사라져도 문서 영역에 표시하며, 이때 되돌리면 확인을 전송하지 않고 검토 대기 목록과 번호를 복구한다. 목록에서 확인할 때는 카드 자리에 [되돌리기]를 둔다. 답글은 카드와 한 입력기와 초안을 공유한다. 표시했던 처리 기록이 바뀌거나 확인 권한이 사라지면 창을 닫는다.

**문서 위 변경 보기.** 펼칠 때만 해당 핀의 변경을 요청한다. 처리 기록에 전체 커밋 해시가 있으면 바로 그 차이를 읽고, 짧은 해시나 PR 번호는 문서의 최근 이력에서 한 커밋을 찾는다. 문서나 보기 모드를 바꾸거나 비교 PDF를 빌드하지 않는다. 변경 전후의 문장을 이어 놓고 달라진 낱말을 강조한다. Git의 파일 머리와 줄 번호는 생략하고 원문의 명령과 수식은 보존한다. 핀 위치로 범위를 짐작한 경우에는 그 사실을 표시한다. 같은 창에서 접었다 펼치면 읽어 둔 결과를 다시 쓴다. 커밋이나 핀의 범위가 불명확하거나 응답이 잘렸거나 비교가 너무 크면 안내를 보인다. [상세 비교 열기]와 목록 카드의 [변경 보기]는 기존 비교 화면으로 이어진다.

**작성 패널.** 메모 위에 두 칸 분절 컨트롤 `[수정 요청 | 질문]`(`#c-kind`)이 있다. 기본은 수정 요청이고, 저장하거나 취소하면 되돌아간다. 편집 패널에도 같은 컨트롤이 있다. 질문 카드는 `질문` 배지(주 색 테두리)를 단다.

**종류 권하기.** 수정 요청인데 메모가 질문처럼 읽히면, 메모 칸 바로 밑에 `질문처럼 보입니다 — [질문으로 보내기]` 한 줄(`.q-hint`)이 뜬다. 판정은 `looksQuestion`이 한다.

- 질문으로 보는 끝: `?`·`？`, 또는 한국어 물음 어미 는가·나요·까요·인가·건가·니·냐·까.
- 끝의 마침표·말줄임·괄호와 끝에 붙은 @태그는 보지 않는다.
- 누르면 종류가 질문으로 바뀌고 줄이 사라진다. 스스로 바꾸지는 않는다.
- 누른 뒤 초점은 메모 칸 끝으로 돌아간다. 줄이 사라지며 초점이 `<body>`로 빠지면 Ctrl+Enter가 먹지 않기 때문이다. 작성 패널 안이면 초점이 [수정 요청 | 질문] 같은 버튼에 있어도 Ctrl+Enter로 저장한다.
- 질문이 되거나 글이 질문처럼 읽히지 않게 되면 사라진다.
- 작성·편집 패널 둘 다 적용된다.

분절 컨트롤을 못 보고 질문('…표현한 의도가 있는건가?')을 수정 요청으로 저장하는 일을 막으려는 것이다. 줄을 컨트롤 곁이 아니라 메모 칸 밑에 두는 까닭은 커서 때문이다. 쓰는 도중 `?`를 치는 순간 위쪽에 한 줄이 끼어들면 입력 칸이 밀려 커서가 움직인다. 버튼은 링크 한 벌 모양(주 색 글자, 가리키면 밑줄)이고 상자는 없다.

**스레드.** 첫 댓글 아래에 답글과 상태 기록(닫음·다시 엶·확인·담당 바꿈)이 시간순으로 붙는다. 구분선은 없고, 스레드가 한 건이라도 있으면 타임라인이 잇는다.

- **타임라인.** 세로선 하나(2px, `--border`)가 아바타 칸의 가운데를 지나 첫 댓글에서 마지막 기록까지 간다(`.tl-on`). 스레드가 없는 카드에는 선이 없다. 선은 상자마다 제 구간과 그 뒤 틈을 그리는 조각들이다(첫 댓글, [이전 N건 보기] 줄, 기록). 그래서 [이전 N건 보기], 제안 수정, 메모 없는 판정 핀, 기록된 작성자가 없는 옛 핀이 사이에 있어도 끊기지 않고, 선은 마지막 기록의 표시에서 끝난다. 그 글과 그 아래 답글 칸 옆으로는 내려가지 않는다. 표시는 카드 색(`--card`)의 3px 고리를 두르고 선 위에 선다. 편집 카드에는 스레드가 없어 선도 없다. 보관함 행을 펼친 스레드에는 선이 없다. 확인은 `TimelineRail`이다. 두 테마에서 표시 사이의 픽셀을 읽어 선이 끊기지 않는지, 마지막 표시 아래가 카드 바탕인지 본다.
- **상태 기록.** 아바타 자리에 10px 점을 둔다. 닫음은 초록(`--status-closed`), 다시 엶은 경고색(`--status-warning`, 다시 열림 배지의 색), 확인은 검토의 청색(`--status-review`), 담당 바꿈은 사람의 일을 넘긴 것이라 주 색(`--primary`)이고, 모르는 기록은 흐린 글자색이다. 뜻은 점 옆의 낱말이 말하고 색만으로 가르지 않는다. 이름 옆에 답글처럼 시각이 서고, 다음 줄에 무엇을 했는지와 참조(`닫음 · PR #373`)가, 그 아래에 남긴 글이 온다.
- wide는 뒤 3건, compact는 마지막 1건만 보이고 [이전 N건 보기]로 펼친다.
- 접힌 compact 카드는 스레드를 숨기고 머리에 답글 수(말풍선 아이콘)만 둔다. 아이콘과 수 사이는 다른 아이콘과 이름표처럼 4px(`--space-1`)이다.
- [답글]을 누르면 카드 안에 입력 칸이 열린다. 입력 칸 DOM을 들고 있다가, 5초 자동 동기화가 목록을 다시 그리면 제자리에 다시 끼우고 커서를 돌려놓는다(`REPLY`). 편집 카드(`EDITOR`)도 같다. 자동 동기화나 레이아웃이 바뀌어 카드를 다시 그려도 메모 칸의 초점과 고른 글자가 남는다(`RedrawKeepsTheEditCard`). 이 칸에서 음절을 조합하는 동안과 조합을 끝낸 키가 칸을 붙드는 동안에는 목록을 다시 그리지 않는다(`composingInCard`). 칸을 뺐다 끼우면 조합이 끊겨 `한`이 `하ㄴ`으로 갈리기 때문이다. 미룬 목록은 조합이 끝나고 0.5초 동안 새 조합이 없으면 그린다. 다음 음절은 조합이 끝나자마자 시작하므로, 끝난 자리에서 바로 그리면 그 음절이 끊긴다.
- 취소하거나 다른 핀의 답글을 열어 칸을 닫아도 쓰던 글과 글에 남은 @태그의 자동 완성 로그인 힌트를 함께 남긴다. 다시 열면 두 값을 복사해 되살리므로 같은 표시 이름을 가진 사람 중 고른 수신자와 답글 결과가 유지된다. 태그를 지우고 닫으면 그 힌트는 남기지 않는다. 답글 초안은 현재 페이지 안에서만 보관한다.

**카드의 초점.** 목록을 다시 그려도 키보드 초점은 목록 안에 남는다(`cardFocusKeep`·`cardFocusBack`). 폴링, 다른 사람의 변경, 카드에서 누른 동작 모두 카드를 새로 그린다. 초점을 문서로 떨어뜨리면 Tab이 화면 맨 앞에서 다시 시작하고, 화면 낭독기는 읽던 자리를 잃는다.

- 같은 카드에 같은 컨트롤이 있으면 그리로 돌아간다. 열려 있는 편집 카드와 답글 칸의 컨트롤(범위 버튼, 발췌 줄)도 그 안의 같은 컨트롤로 돌아간다.
- 편집 카드나 답글 칸이 닫히면(저장, 취소, Esc) 그것을 연 [수정]·[답글]로 간다. 완료 행의 답글도 같다. 저장하는 동안 [저장]은 `disabled`가 아니라 `aria-disabled`라, 저장이 실패해도 초점이 [저장]에 남는다.
- 누른 버튼만 사라지면([풀기]) 그 카드의 번호로 간다.
- 카드가 구획을 떠나면([완료], [확인], [삭제], 다른 쪽이 닫은 핀) 옆 카드의 번호로 간다(`cardNeighbour`: 다음, 없으면 앞). 남은 카드가 없으면 지금 목록의 탭으로 간다. 버튼이 아니라 번호인 까닭은, 이어서 누른 Enter가 다른 핀을 닫지 않게 하려는 것이다.
- 떠난 카드 자리의 줄에서 [되돌리기]를 누르면 돌아온 카드의 번호로 간다(`noticeFocusBack`).
- 마우스나 손가락으로 눌렀을 때는 첫째 규칙만 쓴다. 다음 키가 쪽을 향한 것일 수 있어 초점을 다른 카드나 버튼으로 옮기지 않는다.

**검토 대기 구획(`#sec-review`).** 열린 핀과 완료 사이에 있다.

- 카드 모양은 열린 핀과 같고 머리의 점이 청색이다(`--status-review`, 다크 `#95c5eb`·라이트 `#285a80`). PDF 마크도 청색이다.
- 배지는 `<작성자>님 확인 필요`이고, 내가 작성자면 `내 확인 차례`다.
- 동작은 `[변경 보기] [답글] [확인]`이다. [변경 보기]는 카드 안에 바뀐 낱말을 편다(§변경 보기 **카드 안의 비교**). [확인]은 쓰기 권한이 있는 사람에게만 그리며, 작성자가 볼 때만 강조(`.btn-soft`)한다. 그런 사람은 누구나 누를 수 있지만 자연스러운 검토자를 권하는 것이다(신뢰 모델). 에이전트 권한 화면에는 사람 신원으로 접속하라는 안내가, viewer에는 편집 권한이 있는 사람이 확인한다는 안내가 보인다. 헤더 없는 기본 루프백 화면도 에이전트다. 개인용 로컬 검토는 `--auth local`을 쓰고, tailscale 방식에서는 사람 신원을 전하는 테일넷 주소로 연다([operations.md](operations.md) §접근 제어 인자). 누르면 카드가 바로 검토 대기 구획에서 빠지고 그 자리에 `핀 #N 확인 · 완료로 옮겼습니다 · [되돌리기]` 줄이 남는다. 요청은 그 줄이 사라질 때(6초) 나간다(§알림 자리). 그사이 누가 핀을 다시 열었으면 검토 대기 구획 위 배너가 `핀 #N 은 이미 다시 열렸습니다`를, 다시 닫혔으면 두 확인 충돌 문장 중 하나를 말한다.
- [확인]은 화면에 보인 닫기의 시각(`done_at`)과 대화에서 마지막 `ev: close` 항목의 번호(`close_id`)를 보낸다. 번호로 같은 초에 다시 닫힌 핀도 구별한다. 둘 중 하나만 있으면 그 값으로 확인하고, 둘 다 없으면 요청을 보내지 않고 닫기 기록을 식별할 수 없다고 알린다. 되돌리기 시간이 끝났을 때 목록에서 닫기가 달라졌으면 요청 없이 충돌을 알린다. 아직 목록에 없던 변경은 서버가 확인을 처리할 때 검사한다.
- [다시 열기] 버튼은 없다. 흐름은 "결과를 본다 → [확인] 또는 [답글]에 틀린 점"이다.

**과거 위치의 검토.** 열린 핀·검토 대기·완료 목록과 [결과로 읽기]에서 핀 번호를 누르면 원고 안에서 위치를 찾는다. 변경 내역은 [변경 보기]로 연다. [`flow-reading.ts`](../../src/limn/viewer/js/pins/flow-reading.ts)는 복원한 PDF 위치를 5초 동안 강조한다. 현재 PDF에 인용문이 없으면 닫기 참조의 변경에서 이전 인용문을 찾고 공통 글자를 따라 양쪽 경계를 옮겨 다시 검색한다. 구절이 사라지고 주변 문맥만 남으면 이를 구분해 알린다. 아래 추정은 읽기에만 쓰며 원래 핀의 위치·상태·편집 범위를 바꾸지 않는다.

- **변경 이력.** [`flow-history.ts`](../../src/limn/viewer/js/pins/flow-history.ts)는 번호를 누른 문서에서 최근 커밋 50개를 읽는다. 핀과 파일·줄 범위가 일치하는 변경에 닫기 참조의 커밋이 하나만 대응하면 그 커밋을 기준으로 삼는다. 그 외에는 빌드나 핀 생성 시각을 단서로 쓴다. 기준과 최신 커밋 사이의 온전한 변경에서 해당 파일의 추가·삭제·이름 변경을 따라간다. Git의 경로는 저장소 기준이고 핀의 경로는 원고 폴더 기준이라, 원고가 저장소의 하위 폴더이면 그 폴더를 떼고 대조한다. 기준이 다르거나 잘린 비교는 쓰지 않는다. 이후 변경에 그림 등의 내용이 없으면 닫기 커밋에서도 원문을 찾는다. 한 줄짜리 본문을 다시 썼다면 삭제된 줄과 저장한 원문이 맞을 때 새 줄의 연속 여섯 글자 조합을 대조한다. 한 번의 비교로 추적이 끊기면 부모가 하나씩 이어지는 최대 여섯 커밋을 순서대로 확인한다. 추가 조회에는 총 1.5초의 대기 예산을 둔다. 후보가 경합하거나 사라지면 변경 덩어리의 첫 줄로 이동하지 않는다. 최종 문구는 현재 원문과 다시 대조한다. Typst에는 Git 비교를 요청하지 않는다.
- **원고에서 만든 PDF.** [`flow-source-place.ts`](../../src/limn/viewer/js/pins/flow-source-place.ts)는 예상 위치 주변 원문을 최대 80줄 읽고 그림·표·수식·환경의 라벨, 이미지 경로, 설명과 본문을 대조한다. 흔한 시작·끝 표지만 남으면 Git으로 옮긴 범위와 현재 요소의 경계도 맞아야 한다. 원문을 다시 읽어 내용과 현재 빌드의 좌표를 검증한다. 이전 빌드에서 [`/api/pick`](api.md)으로 같은 요소의 상자를 읽을 수 있으면 그 안에서 선택한 비율을 현재 상자에 적용한다. 이전 상자가 없으면 현재 상자와 겹치는 부분으로 제한한다. 가로·세로 각각 선택의 75% 이상이 상자 안에 있어야 부분 위치를 추정하고, 이보다 적으면 확인된 요소까지 안내한다.
- **그림 문서와 이미지.** [`flow-figure-recovery.ts`](../../src/limn/viewer/js/pdf/flow-figure-recovery.ts)는 식별자가 사라진 도형의 상위 그림·부모·유일한 인쇄 문구를 찾고 현재 요소의 종류와 경로·이름·원본 정보를 대조한다. 같은 그림 안에서 계층이 바뀌면 고유한 끝 식별자와 이름, 종류를 대조한다. 세부 도형이 불명확하면 확인된 부모나 그림까지만 안내한다. 검토할 도형이 사라지고 그림 식별자만 한 쪽에 남으면 현재 그림 아래에 `N쪽 그림 · 세부 위치 미확인`과 번호를 붙인다. 목록에서 빠진 문서의 검토 핀을 누르면 문서가 없다고 알린다. 영역·스캔 등에서 이전 빌드의 쪽 이미지가 남아 있으면 [`flow-pixels.ts`](../../src/limn/viewer/js/pdf/flow-pixels.ts)가 같은 쪽과 앞뒤 두 쪽을 128×128 명암 격자로 줄여 80%·100%·125% 크기로 비교한다. 대비가 약하거나 다른 위치의 후보가 비슷하면 보류한다. 과거 빌드를 새로 만들지 않는다.
- **Markdown·일반 텍스트.** [`rules-location.ts`](../../src/limn/viewer/js/markdown/rules-location.ts)가 현재 문서의 인용문·앞뒤 줄·이미지 경로를 대조한다. 표·코드·수식·Mermaid 등에서 반복되는 구분자만으로 고르지 않는다. 현재 문맥이나 Git으로 추정한 줄은 그 근거를 알린다.

위치를 특정할 수 없으면 화면을 유지한다. 이전 쪽 번호가 현재 PDF 범위 안에 있으면 [이전 쪽 보기]를 제공한다. 다른 핀을 누르거나 문서·버전·스크롤 위치가 바뀌면 늦게 도착한 답으로 이동하지 않는다. 문서를 막 열어 PDF를 아직 받는 중이면 구절을 찾는 일은 PDF가 열리거나 열리지 못할 때까지 기다린다. 읽지 않은 글을 사라진 글로 말하지 않기 위해서다. 2초가 지나도 열리지 않으면 PDF 없이 알 수 있는 위치를 먼저 보여 준다. 현재 원문의 추정 위치, 그림의 도형, 이전 이미지와 비슷한 부분이 그것이다. 그것을 찾는 사이에 PDF가 열리면 PDF의 글을 먼저 본다. 원문이 바뀐 그림·표 환경은 PDF보다 원문을 먼저 보므로 2초도 기다리지 않는다. 다른 요청이 답하지 않더라도 10초가 지나면 특정할 수 없다고 말하고, 그 뒤에라도 PDF가 열리면 그 말을 거두고 다시 찾아 이동한다. 이미 열어 둔 PDF로 돌아온 문서는 다른 문서의 PDF를 기다리지 않는다. 기다리는 동안 사용자가 PDF 영역을 만지거나 스크롤하면 늦게 열린 PDF로 이동하지 않는다. 비춘 구절은 같은 빌드에서 마크를 다시 그려도 남는다.

**결과 줄에서 함께 확인.** 검토 대기 목록 도구 줄의 [골라서 확인] 버튼(`#review-pick`)은 카드를 결과 줄(`.rv-row`)로 바꾼다. 에이전트가 한꺼번에 닫은 핀이 수십 건 쌓이면 카드마다 [확인]을 누르는 일이 길어지기 때문이다. 사람은 결과를 줄로 모아 읽고, 고른 핀만 함께 확인한다. 줄이 결과를 보이므로, 줄을 보고 고른 것을 사람이 본 닫기로 친다([ADR-0035](../adr/0035-confirm-from-result-rows.md) D1·D3). 서버 경로는 단건 확인 그대로다.

- 버튼은 확인할 수 있는 사람(`canConfirmReview()`)의 화면에, 목록에 핀이 둘 이상이고 결과를 보이는 줄이 하나 이상일 때만 있다. [모든 문서]처럼 누름 표시 버튼이다. 고르는 동안 이름은 그대로이고 `aria-pressed`가 켜지며, 채워지고 앞에 체크가 붙는다. 목록의 거르개([모든 문서]·[나를 부른 핀])와 순서를 따른다.
- 목록이 한 건으로 줄거나 확인할 수 없게 되면 고르기가 끝나고 카드가 돌아온다. 찾기가 줄인 목록은 세지 않는다(§핀 찾기). 구획을 접어도 끝난다. 줄이 보이지 않는 동안 [N건 확인]만 남지 않게 하려는 것이다. 접힌 구획에서 [골라서 확인]을 누르면 구획을 펴고 고른다. 편 상태는 [검토]처럼 기억한다.
- 같은 문서에서 핀을 닫을 때 파일 하나의 변경 범위를 하나씩 기록했고 그 파일·범위·커밋 참조가 모두 같은 요청은 비교 후보가 된다. 고르기를 열 때만 최근 커밋 50개에서 SHA를 확인하고, 목록과 비교를 합해 최대 12회 순서대로 읽는다. 해당 범위와 정확히 맞는 한 덩어리의 교체를 확인하면 바뀌기 전과 후를 한 번 보여 준다. [같은 변경 N건 고르기]로 함께 고르거나 요청마다 따로 고른 뒤 [N건 확인]을 눌러야 완료된다.
- 확인 중이거나 근거가 부족한 후보, 수치·부정·증감 표현이나 삭제 등 주의가 필요한 후보는 일괄 선택에서 뺀다. 확인 결과는 고르기를 끝내면 버린다. 목록의 구성이나 닫은 시각이 달라지면 이전 묶음의 비교 결과를 재사용하지 않는다.
- 결과 줄의 첫 줄은 고를 상자, `#N · 위치 · 쪽`, [모든 문서]일 때 문서 칩이고, 오른쪽 끝에 [변경 보기]가 있다. 그 아래에 판정·이전 판정·판정 대상·질문·제안 수정 배지가 있으면 한 줄이 서고, `요청`(메모 첫 줄, 한 줄로 자름)과 `설명`이 온다. `설명`은 에이전트가 닫으며 남긴 설명이다. 스레드 글처럼 6줄에서 접고 [더 보기]를 둔다(§뜻과 모양 '긴 글'). 그 아래 한 줄에 참조와 `바뀐 줄 L33-L35 +N`이 온다. 한 항목은 통째로 다음 줄로 넘어가 `바/뀐 줄`처럼 쪼개지지 않고, 줄보다 긴 참조(커밋 주소)만 그 안에서 꺾여 패널을 넘지 않는다. 상자는 첫 줄을 이름으로, `설명`을 설명으로 갖는다.
- 설명도 바뀐 줄도 없이 닫힌 핀은 고를 수 없다. 상자가 꺼져 있고, `설명` 칸에 `설명 없이 닫힘`이, 첫 줄의 [변경 보기] 앞에 [카드에서 확인]이 선다(ADR-0035 D2). [카드에서 확인]은 고르기를 끝내고 그 핀의 카드를 펴서 [확인]에 초점을 둔다. 판정 핀과 제안 수정 핀은 고를 수 있다.
- 고르기 줄(`#rv-bar`, 도구 줄 바로 아래의 구획 머리)에는 [모두 고르기 (N)] (일부만 고르면 중간 상태)와 [N건 확인]이 있다. [N건 확인]은 카드에서 작성자가 보는 [확인]과 같은 `.btn-soft`다. 강조 색은 [핀 저장] 하나에만 칠하기 때문이다(§패널 정리). 머리가 sticky라 줄을 내려 읽어도 고르기 줄이 보인다. 고른 수는 [N건 확인]의 이름이 말한다.
- 줄을 고를 때 그 줄의 닫기 시각과 번호, 변경을 가리키는 `close_ref`를 기억한다(`REVIEW_PICK`). 자동 동기화가 줄을 새 결과로 다시 그려도 기억한 값은 바뀌지 않는다. 확인할 때는 각 핀마다 카드와 같은 기준으로 닫기를 검사하고, 고른 때의 시각과 번호를 보낸다.
- [N건 확인]을 누르면 고른 핀이 바로 구획에서 빠지고, 남은 줄은 계속 고르는 중이다. 구획을 목록 맨 위로 옮기므로, 구획 맨 위에 서는 `핀 N건 확인 · 완료로 옮겼습니다 · [되돌리기]` 줄이 늘 보인다. 그 줄은 6초 서고 초점을 받는다(§알림 자리). 줄이 사라질 때, 탭을 숨기거나 닫을 때도, 고른 핀마다 확인 요청을 한꺼번에 시작한다(`keepalive`). 답을 하나씩 기다려 보내면 닫히는 탭에서는 첫 요청만 나간다. 핀은 제 답이 오는 대로 확인 대기에서 풀려 다음 목록 읽기에 서버의 자리로 돌아간다. 15초(`CONFIRM_SEND_MS`) 안에 답이 없는 요청은 끊고 서버에 닿지 않은 것으로 친다. 답의 본문을 읽는 중에 끊겨도, 읽지 못한 답이어도 그렇다. 한 요청을 망이 붙잡아도 나머지 핀과 배너가 기다리지 않게 하려는 것이다. 끊은 요청이 실제로는 서버에 닿았어도, [다시 시도]는 같은 닫기를 가리키므로 이미 완료로 답한다. 결과는 목록을 다시 읽기 전에 말한다. 읽기를 망이 붙잡아도 배너와 [다시 시도]가 선다. 그 읽기가 구획을 비워 숨기면 배너는 목록 맨 위로 옮겨 가고, 배너 버튼의 초점도 함께 간다(`drawBanners`). [다시 시도]는 그사이 읽은 목록이 완료나 열림으로 보인 핀만 빼고 보낸다. 목록이 아직 그 핀을 다시 보이지 않았어도 보낸다.
- [되돌리기]는 아무것도 보내지 않고 핀을 제자리로 되돌린다. 고르는 중이면 그 핀들의 고른 것이 지금 고른 것에 더해지고, 초점은 [N건 확인]으로 간다. 되돌리기 줄이 서 있는 동안 새로 고른 것을 덮어쓰면, 다음 [N건 확인]이 방금 되돌린 핀을 확인한다. 고르기를 끝낸 뒤라면 핀은 카드로 돌아온다.
- 모두 확인되면 화면 낭독기에 `핀 N건 확인했습니다`를 조용히 알린다. 하나라도 빠지면 검토 대기 위 배너 하나가 `N건 중 K건 확인 — #11 다시 닫힘(새 결과를 보고 확인) · #9 그사이 다시 열림`처럼 핀과 까닭을 말한다. 대시는 하나다. 배너는 대시 앞을 제목으로, 뒤를 설명으로 그린다. 서버에 닿지 않은 핀이 있으면 오류 배너이고, [다시 시도]가 그 핀들만 같은 닫기 시각과 번호로 다시 보낸다. [다시 시도]는 답을 기다리는 동작이다. 배너는 답이 올 때까지 서 있고 버튼은 바쁨 표시를 단다(§알림 자리). 답이 오면 새 결과를 말한다. 다시 닫힌 핀이 있으면 경고 배너의 [변경 보기]가 첫 핀의 변경을 연다. 사람이 그사이 완료로 닫은 핀뿐이면 안내 배너다.
- 키보드: Tab은 [골라서 확인] → 도구 줄에 보이는 나머지 단추([@태그], [모든 문서], 돋보기, [핀 다시 읽기]) → [모두 고르기] → [N건 확인] → 줄마다 상자(결과 없는 줄은 [카드에서 확인]), [변경 보기], [더 보기] 순서로 간다. 한꺼번에 고를 수 있는 같은 변경의 줄들 앞에는 [같은 변경 N건 고르기]가 먼저 온다. 찾기가 열려 있으면 찾기 칸과 [찾기 닫기]가 맨 앞에 오고 돋보기와 [핀 다시 읽기]는 없다. Space가 상자를 바꾼다. 구획 안이나 도구 줄에서 누른 Esc는 페이지의 Esc 순서를 따른다. 떠 있는 설명 상자·목록·작성 중인 것을 먼저 닫고, 그다음 고르기를 끝내며 초점을 [골라서 확인]으로 돌린다(`main.ts`). 5초 자동 동기화가 줄을 다시 그려도 초점과 고른 것이 남는다(`findPickFocus`). 초점은 같은 줄의 같은 종류 컨트롤 가운데 같은 자리로 돌아간다. 설명에 `#N`이 둘이면 둘째에 있던 초점이 첫째로 옮지 않는다. 화면의 자리도 카드처럼 남는다. 보이는 첫 줄이 제자리에 서도록 다시 그린다(`listKeep`).
- 고르는 동안 핀으로 가는 길(`#N`·PDF 마크·알림 → `gotoPinRef`·`jumpToCard`)은 카드 대신 그 결과 줄로 간다. 줄을 보이게 하고 깜박이며, 키보드로 왔으면 상자(꺼졌으면 첫 링크)에 초점을 둔다.
- 배치: 결과 줄은 보관함 행과 같은 종류다. 상자 없이 목록 내용 폭에 서고 줄 사이에 구분선 하나가 있다(§한 겹 담기). 고른 줄은 `--primary` 8%로 채운다. 줄은 구획 머리가 내용을 시작하는 자리에서 상자를 시작한다(넓은 패널과 compact는 목록 안쪽 12px, 중간 패널은 0). 그래서 상자(16px)는 머리의 꺾쇠 아이콘(14px, 토글 테두리 1px 안)과 가운데가 같고, 줄의 글은 `#N`과 같은 x에서 시작하며, [변경 보기]는 머리 도구와 오른쪽 끝이 같다. 첫 줄은 24px이다. 상자를 감싼 `label`과 [변경 보기]·[카드에서 확인] 링크(`.arc-orig-t`)가 그 높이에 서고, 터치의 44px 누름 영역은 `.hit`가 그 둘레로 넓힌다(카드 동작과 같다). 글 줄은 메모·스레드 글처럼 `round(down, 1.5em, 1px)`이라 아래 줄이 정수 px에 선다.
- 좁은 화면의 머리는 40px이고 그 안의 32px 도구는 위에서 46px까지 눌린다. 고르는 동안에도 머리의 첫 줄은 제자리에 있다(빈칸이 39px를 지킨다). 고르기 줄은 첫 줄 도구의 누름 영역 아래에서 시작한다. 겹치면 [모두 고르기] 윗부분을 누를 때 구획이 접혔다.
- 확인은 [`test_viewer_review_pick.py`](../../src/limn/viewer/tests/test_viewer_review_pick.py)다.
  - 동작: 줄의 내용과 꺼진 상자, [카드에서 확인], 머리 버튼이 보이는 조건과 접으면 끝나는 고르기, 모두 고르기와 중간 상태를 본다. 되돌리기 동안 요청이 없고, 끝나면 고른 핀마다 그 줄에서 고른 닫기 시각과 번호로 하나씩 보내는지, 되돌리기 줄이 보이는지 본다. [되돌리기]는 아무것도 보내지 않고 그사이 고른 것에 더하는지 본다.
  - 실패와 그 밖의 흐름: 다시 닫힘·다시 열림 배너, 닿지 않은 핀의 [다시 시도], 탭을 숨긴 순간 모든 요청이 시작되는지, 키보드만으로 쓰는 흐름, 다시 그린 뒤의 초점, 휴대폰에서 구획으로 옮긴 뒤 첫 카드·첫 줄이 머리 아래에 서는지 본다.
  - 배치: 데스크톱(1440·1024)·태블릿·펼친 폴더블·휴대폰에서 위 배치와 잉크 가운데(§글자 가운데), 누름 영역(마우스 24·터치 44), 정수 높이, 넘침, 겹친 테두리, 머리 첫 줄이 움직이지 않는지를 잰다. 두 테마에서 상자의 테두리·채움·표시가 3:1인지도 잰다.

**답글 하나와 결과 한 줄.** 닫힌 핀(검토 대기·완료)의 답글 칸 아래에 보내면 무엇이 되는지 한 줄(`.r-outcome`)이 뜬다. 서버의 순수 규칙(`reopens_on_reply`, [api.md](api.md) §답글이 핀을 다시 여는 규칙 (0.2.2))을 뷰어가 같은 함수(`replyReopens`)로 따라 그린다.

| 경우 | 한 줄 | [상태 유지] |
| --- | --- | --- |
| 사람, 사람을 @태그하지 않음 | 보내면 이 핀이 다시 열려 에이전트에게 갑니다(검토 대기 청색) | [상태 유지] |
| 위에서 [상태 유지]를 켬 | 보내도 상태는 그대로입니다 | [상태 유지] 눌림 |
| 사람을 @태그함 | 보내면 Bob Park에게 알림이 가고 상태는 그대로입니다 | [다시 열기] |
| 질문 핀 | 답으로 남고 상태는 그대로입니다 | [다시 열기] |
| 신원 없는 화면(에이전트로 기록됨) | 이 화면은 에이전트로 보내므로 상태는 그대로입니다 | [다시 열기] |
| 위 셋에서 [다시 열기]를 켬 | 보내면 이 핀이 다시 열려 에이전트에게 갑니다 | [다시 열기] 눌림 |
| 열린 핀 | 없음(답글은 상태를 바꾸지 않는다) | 없음 |

- 결과를 뒤집는 토글은 하나(`data-act="reply-flip"`)이고 스위치다(`role="switch"`, `aria-checked`, 이름 앞의 작은 트랙과 손잡이, 켜지면 주 색). 이름은 기본값이 아닌 결과이고 터치 높이는 44px이다. 켜도 결과 한 줄은 알림 받을 사람을 함께 말한다(`보내면 이 핀이 다시 열려 에이전트에게 가고, Bob Park에게 알림이 갑니다`). 규칙이 다시 열면 [상태 유지] `reopen:false`, 규칙이 상태를 두면 [다시 열기] `reopen:true`로 이름이 바뀐다. 드물게 쓰므로 기본으로 꺼져 있다. 글에 태그를 더하거나 빼서 규칙의 방향이 바뀌면 다시 꺼진다. 칸을 닫거나 보내면 꺼진다. [다시 열기] 쪽이 있어야 질문 핀·사람을 부른 답글·신원 없는 화면에서도 뷰어로 닫힌 핀을 다시 열 수 있다.
- 자리표시 글은 결과 한 줄과 같은 계산(`replyPlaceholder`)에서 온다. 태그 없는 답글이 핀을 다시 열 때만 `무엇이 틀렸는지 적으면 다시 열려 에이전트에게 갑니다`이고, 그 밖에는 `답글`이다.
- **미리보기와 요청은 한 계산이다.** @태그는 요청이 실제로 싣는 힌트(`mentionHints`, 글에 이름 전체가 남은 자동 완성 선택)로 푼다. 미리보기가 다른 계산을 쓰면 `@Robin Lee`를 고른 뒤 `@Robin`으로 줄였을 때 미리보기는 'Robin Lee에게 알림'인데 서버는 겹치는 이름이라 아무도 부르지 않고 핀을 다시 연다. 메모·편집 칸의 알림 미리보기도 같은 힌트를 쓴다.
- 보낸 뒤 서버의 결정이 미리보기와 다르면(되돌리기가 남아 있는 동안 다른 사람의 답글이 먼저 다시 열었을 때 등) 응답의 `reopened`·`state`로 목록 위 경고 배너가 한 줄 말한다(`replyServerNote`).
- 보내기가 실패하면(오프라인) 답글 칸이 글과 토글 상태 그대로 다시 열리고, 칸 안에 오류 한 줄(`.r-err`)이 뜬다. 빈 답글도 이 줄이 말한다.
- **보낸 답글은 서버가 답할 때까지 이 브라우저가 갖고 있다**(`state-unsent.ts`, localStorage `limnUnsentReplies`). [보내기]를 누르면 핀 번호, 글, @태그 힌트, 토글, 쓴 사람의 로그인, 그때 알던 스레드의 마지막 번호를 적는다. 서버가 받아들였다고 답하거나, [되돌리기]로 칸에 돌아가거나, 칸에서 글을 비우거나, [글 복사]로 가져가면 지운다. 답의 본문이 끊겨 읽을 수 없으면 답이 없는 것으로 본다. 30일이 지난 것도 지운다. 저장을 막은 브라우저에서는 이 페이지만 기억한다.
- **답이 없으면 거절로 치지 않는다.** 요청은 10초(`API_WAIT.SAVE`)까지 기다린다. 끊기거나 그 안에 답이 없으면 핀 목록을 다시 읽고, 알던 번호 뒤에 같은 사람의 같은 글이 있으면 전해진 것이다(`replyArrived`). 그러면 칸을 다시 열지 않고 상태 줄이 `#N 답글은 전해졌습니다`라고 한다. 글은 서버가 저장하는 꼴로 견준다(`storedText`: 앞뒤 공백과 제어문자를 뺀다). 3초 안에 가리지 못하면 칸을 되돌린다. 그 뒤로도 핀 목록이 새로 올 때마다 대조한다(`afterPins`). 전해진 것이 드러나면 글이 그대로인 칸은 닫고, 고쳐 쓴 칸은 글을 두고 오류 줄만 지운다. 견줄 근거는 이 페이지도 들고 있어서(`KNOWN`), 다른 탭이 보관본을 지워도 칸은 제 답글을 알아본다. 핀이 전해진 뒤 휴지통으로 갔으면 휴지통에 있는 스레드로 대조한다. 되돌린 칸에서 같은 글을 다시 보내면 되돌리기가 끝나 실제로 보내기 직전에 목록을 다시 읽어 두 번 남기지 않는다. 목록을 읽지 못하면 보내지 않고 칸을 되돌린다. 그 목록을 기다리는 동안을 포함해 페이지를 떠나는 중이면 대조하지 않고 바로 보낸다.
- **페이지를 닫아도 글을 잃지 않는다.** 다음에 연 페이지가 서버의 목록과 대조한 뒤(`offerUnsentReplies`) 전해진 것은 말없이 지우고, 전해지지 않은 것은 상태 줄에 `보내지 못한 답글이 있습니다 — #N [답글 열기]`로 말한다. [답글 열기]는 그 핀의 칸을 글·토글·오류 줄과 함께 연다. 그 칸에 이미 다른 글을 쓰고 있으면 덮지 않고 메시지를 남겨 둔다. 메시지는 답글마다 하나이고, 선 뒤에 그 답글이 전해진 것이 드러나면 `#N 답글은 전해졌습니다`로 바뀐다. 칸이 화면에 없어 상태 줄이 말한 실패도 같다. 핀이 휴지통에 있거나 지워졌으면 그렇다고 말하고 [글 복사]를 준다. 보기 권한만 있는 사람에게도 [글 복사]를 준다. 보내는 사이에 핀이 지워져 서버가 받지 못했거나 답이 없는 답글도 이렇게 말한다. 저절로 다시 보내지는 않는다. 서버가 같은 답글의 재전송을 가려내지 못해 두 번 남을 수 있기 때문이다. 이 기기에 저장된 목록만으로는 판단하지 않고 서버에 닿을 때까지 기다린다. 그동안 칸을 직접 열면 글은 주되 보내지 못했다는 오류 줄은 붙이지 않는다. 보낸 페이지가 아직 답을 기다릴 수 있는 동안에는 다른 탭이 그 답글을 말하지 않는다. 다른 사람이 로그인하면 보이지도 지우지도 않고, 전해졌다고 말하지도 않는다.
- 되돌리기나 전송 실패가 도착하기 전에 같은 핀의 새 답글 칸을 열었으면 그 방문이 우선한다. 새 칸의 글·@태그 힌트·토글·초점·커서를 덮지 않고, 이미 닫아 보관한 새 초안도 그대로 둔다. 새 방문을 비우고 닫거나 이미 보낸 뒤에도 이전 글을 다시 입력하지 않는다. 오래된 전송 실패는 새 칸에 오류를 붙이지 않고 상태 줄에 해당 핀 번호와 함께 알린다. 핀마다 현재 페이지의 초안은 하나다. 새 칸에 밀린 이전 전송의 글은 초안이 아니라 보내지 못한 답글로 남아, 초안이 없을 때 칸을 열면 나온다.
- Ctrl+Enter로 보내면 초점이 카드 안 줄의 [되돌리기]로 간다. Enter로 되돌릴 수 있다.
- 보내면 칸이 바로 닫히고 그 카드의 버튼 줄 위에 되돌리기 줄(`핀 #N 다시 열어 에이전트에게 보냄` 또는 `#N 에 답글을 남겼습니다`)이 6초 남는다. 요청은 그 줄이 사라질 때 나간다(§알림 자리). 연결이 끊긴 것을 이미 알면 이 줄은 `연결이 끊겨 있습니다 — #N 답글을 보내 봅니다`이다. [되돌리기]는 글과 [상태 유지] 상태를 칸에 되돌린다.
- @태그 미리보기(`알림 Bob Park`)는 그 위 한 줄에 있다.

**수.** 위아래 핀 아이콘과 브라우저 제목은 열린 핀·검토 대기 탭에 표시할 목록에서 수를 가져온다. 기본은 현재 문서, [모든 문서]를 켜면 전체 문서, [나를 부른 핀]을 켜면 나를 부른 행만 센다. 빈 탭을 눌러도 범위를 바꾸지 않는다. 둘 다 있으면 오른쪽 위에 열린 수, 아래에 청색 검토 수를 붙인다. 한 종류만 있으면 그 수를 오른쪽 위에 두고 0은 생략한다. 아이콘과 탭은 100건부터 `99+`로 줄이며 패널의 접근성 이름과 브라우저 제목에는 실제 수를 쓴다. 높이가 낮은 화면에서는 [검토] 버튼(`#btn-rv`)으로 이동한다.

**카드에서 완료하기.** [완료]는 누를 때 카드에 보인 핀의 판(`rev`, 없으면 0)을 `base_rev`로 보낸다. 응답을 잃은 뒤 [다시 시도]도 같은 판을 보낸다. 그사이 핀이 다시 열리거나 다른 사람이 맡아 열린 핀의 판이 달라지면 서버가 `409 conflict`로 거절한다. 이미 닫힌 핀은 서버가 아무것도 쓰지 않고도 `200`으로 답할 수 있다. 그래서 뷰어는 응답의 판이 처음 보낸 판보다 정확히 하나 크고, 처음 누른 사람과 핀을 닫은 사람(`closed_by`)의 로그인을 둘 다 알 때는 둘이 같아야 [되돌리기]를 내준다. 이 조건을 만족하지 않거나 충돌하면 목록을 다시 읽고 최신 상태를 알린다.

[되돌리기]는 [완료]에 성공한 응답의 판을 기억한다. 누르면 핀을 서버에서 다시 읽는다. 그 판 그대로 닫혀 있고 목록에도 더 새 판이 없을 때만 기억한 판을 `base_rev`로 보내 다시 열기를 요청한다. 조회 뒤 판이 달라져도 서버가 쓰기 직전에 대조해 `409 conflict`로 거절한다. 판이 달라졌으면 목록을 갱신하고 충돌을 알린다. `rev`가 오르면 줄 위치만 바뀌어도 충돌할 수 있다. 조회에 실패해도 다시 열지 않는다. [ADR-0074](../adr/0074-reopen-guards-completed-pin.md)

**신원이 없는 화면.** 로컬 `127.0.0.1`이나 SSH 포워딩처럼 이 화면에 신원이 없으면, [완료]도 에이전트 닫기로 쳐서 검토 대기가 된다. 알림에 그렇게 밝힌다.

### 변경 보기

[원고 | 변경사항]은 문서 탭 전체에 적용된다. 문서 링크·문서 목록·이동 시트·단축키나 브라우저 이력으로 다른 문서를 열면 현재 모드를 유지한다. 변경사항에서는 새 문서의 이력을 읽고, 원고로 돌아가면 그 문서에서 읽던 위치를 복원한다. 원고의 특정 핀이나 문단으로 바로 가면 원고가 열린다. 변경 비교를 지원하지 않는 Typst 문서는 원고로 열고, 비교 가능한 탭으로 옮기면 선택한 모드를 다시 보여 준다.

**카드 안의 비교.** 검토 대기 카드의 [변경 보기]는 원고를 둔 채 카드 안에 그 핀이 고친 구절의 이전·이후를 펴고 달라진 낱말만 칠한다(`toggleCardChange`). 원고 번호를 눌러 여는 검토 말풍선과 같은 비교(`showInlineChange`)다. 다시 누르면 접힌다. 짧은 수정을 확인하려고 원고를 떠나 줄 전체가 칠해진 diff를 읽지 않게 하려는 것이다. 자동 동기화가 목록을 다시 그려도 편 비교는 남고, 읽는 사이 카드가 사라졌다 돌아오거나 그 핀이 다시 열렸다가 새로 닫히면 다시 읽는다. 핀이 검토 대기를 떠나면 닫힌다(`seatCardChanges`). 변경 구간을 특정하지 못하거나 8곳·16KB를 넘으면 그렇게 말하고, 아래 [상세 비교 열기]가 변경사항 탭을 연다. 줄이 없는 영역 핀은 [변경 보기]가 바로 변경사항 탭을 연다.

[상세 비교 열기]와 완료 행의 [변경 보기]가 변경사항 탭을 그 핀에 맞춰 연다. 커밋은 서버가 `close_ref` 를 찾는 규칙 그대로(`matchRevision`, [api.md](api.md) §두 커밋 사이) 아래 순서로 고른다. 해시는 이력 창 전체에서 찾고(읽어 온 행에 없으면 다음 쪽을 더 읽는다), 나머지 단계는 최근 12개(창의 첫 12행) 안에서다. 참조의 해시나 PR 번호가 행에 없거나 행의 제목이 번호를 언급하기만 하면 3단계로 가기 전에 서버에 그 핀의 커밋을 묻는다(`referencedCommit`). 답이 참조의 해시로 시작하는 커밋이면 그대로 받는다. 아니면 서버가 PR 번호로 찾은 커밋이다(번호 옆의 해시가 원고를 건드리지 않은 브랜치 커밋일 때 등). 이때는 답을 받은 뒤 핀을 다시 읽어, [변경 보기]를 누를 때의 닫기가 그대로일 때만 받는다(`sameReviewClose`). 서버는 그 순간의 닫기로 답하므로, 그사이 다시 닫힌 핀이면 다른 닫기의 커밋일 수 있다. 참조에 PR 번호가 없으면 해시로 시작하지 않는 답은 받지 않는다. 목록에 나오지 않는 머지 커밋도 이렇게 찾는다. 그 머지가 `main` 에 가져온 변경이 열리고, 목록에는 그 행이 없으므로 칠한 행이 없고 [다른 커밋과 비교]도 숨는다. 서버가 범위의 끝으로 목록의 커밋만 받기 때문이다. 목록의 행을 누르면 다시 나온다. 카드 안의 비교도 같은 방법으로 커밋을 찾는다.

| 단계 | 고르는 커밋 |
| --- | --- |
| 1 | 닫을 때 남긴 참조(`close_ref`)의 7–40자리 해시 앞부분(`PR #235 (f47c6bf)`) — 이력 창 전체에서 |
| 2 | 참조의 PR 번호를 가진 커밋 — 제목이 `Merge pull request #236` 으로 시작하는 머지나 `(#236)` 으로 끝나는 스쿼시가 먼저이고, 번호를 언급하기만 하는 제목은 그다음 |
| 3 | 핀 파일의 핀 줄 ±5줄을 바꾼 가장 최근 커밋(커밋마다 소스 diff를 받아 hunk로 판정) |
| 4 | 가장 최근 커밋 |

- 줄 대응은 **소스 diff에만** 있다. 그래서 바로 [소스 diff]로 열고, 핀 파일(경로 끝 일치)을 고른다. 새 쪽 줄 번호가 핀 범위에 드는 줄을 청색으로 강조해 가운데로 스크롤한다. 커밋의 diff에 핀 파일이 없으면 강조하는 줄이 없고, 안내 줄이 그렇다고 말한다. 핀의 변경만 보이는 diff에 핀 파일이 없으면 이 핀의 변경은 다른 파일에 있다고 말한다. diff를 읽는 동안과 읽지 못했을 때는 줄에 대해 말하지 않는다. 머리 아래 안내 줄(`#revision-pin`)이 어느 규칙으로 골랐는지와 [원고로]를 보인다. 안내 줄을 다시 그려도(diff가 도착할 때, 핀 목록이 바뀔 때) [원고로]·[확인]의 키보드 초점은 그대로이고, [확인]이 사라졌으면 [원고로]로 간다. Esc도 [원고로]와 같다(찾기가 열려 있으면 찾기를, 겹친 패널이 열려 있으면 패널을 먼저 닫는다). 변경 보기 안에 있던 초점은 변경 보기를 연 핀 카드의 버튼으로 돌아가고, 그 버튼이 화면에 없으면 문서 영역(`#left`)으로 간다.
- 비교 PDF(latexdiff)에는 SyncTeX 대응이 없다. 그 탭을 누를 때 만들고, 핀의 쪽 근처로만 옮기며 '대략'이라고 적는다.
- Markdown·텍스트 문서에는 비교 PDF가 없다. [변경 PDF] 탭이 숨는다. Markdown 문서는 목록에서 고른 커밋과 범위, 문서가 바뀐 메시지의 [변경 보기]가 여는 새 커밋(§새 소식)을 [그린 비교]로 열고(마지막으로 본 탭이 [소스 diff]면 그 탭), 핀의 [변경 보기]는 [소스 diff]로 연다(아래 **그린 비교**). 텍스트 문서는 늘 소스 diff로 연다(`revisionFormatFor`). 이력은 그 파일 하나의 커밋이다.
- 소스 diff는 지운 줄 묶음과 바로 아래 더한 줄 묶음을 낱말로 견주어 한쪽에만 있는 낱말을 칠한다(`changedWords`, [`view-source-diff.ts`](../../src/limn/viewer/js/revisions/view-source-diff.ts)). 문단 하나가 한 줄인 원고에서는 줄의 색만으로 무엇이 바뀌었는지 찾을 수 없기 때문이다. 두 묶음에 같은 낱말이 하나도 없으면 줄 전체가 바뀐 것이라 칠하지 않는다. 한 번에 견주기에 너무 긴 묶음은 두 쪽에 한 번씩만 나오는 낱말에서 나누어 견준다(`wordsAlone`). 그래서 한 줄이 수백 낱말인 문단에서도 고친 낱말만 칠해지고, 뒤 문단의 표시도 그대로다. 파일 머리는 경로만, 떨어진 두 자리 사이는 빈 띠로 보인다. 파일 이름과 줄 번호가 이미 말하는 git의 기록(`index`·`---`·`+++`·`@@`)은 그리지 않고, 이름 변경·모드·새 파일처럼 git만 말하는 줄은 남긴다.
- 소스 diff의 줄은 문서 종류와 상관없이 숨은 문자를 이름 상자로 보인다(§숨은 문자). CRLF 파일의 줄 끝 CR은 줄 끝이라 그리지 않고, 줄 안의 외톨이 CR은 `␍` 다.
- 한 문서는 비교 PDF를 하나씩 만들고, 변경사항을 열면 최신 커밋의 비교가 시작된다. 그동안 다른 커밋을 누르면 서버가 `409 reason:busy` 로 답한다. 화면은 그 답에서 멈추지 않고 앞선 비교가 끝날 때까지 1초마다 다시 요청하며 그렇게 적는다(`revisionStart`, 최대 240초). 다른 커밋을 고르거나 [소스 diff]로 가면 기다림을 멈추고, [변경 PDF]로 돌아오면 다시 요청한다. 비교가 실패하면 상태 줄이 이유를 말한다. [변경 PDF]로 돌아오거나 그 탭을 다시 누르면 다시 요청한다.
- 변경 PDF가 준비되면 도구 줄의 [비교 정보] (`#revision-info`)를 눌러 비교 범위와 색상 설명을 펼친다. 빌드 경고가 있으면 이 자리에 경고 아이콘과 건수가 나오며 누르면 경고 내용도 보인다. 진행 상황과 오류는 그대로 보이고, 핀만 비교할 수 없어 전체 커밋을 표시할 때는 비교 정보를 펼쳐 둔다.
- 도구 줄은 비교 영역이 640px보다 좁으면 [PDF]·[Diff]와 시계 아이콘으로 줄인다. 공간이 있으면 시계 옆에 [커밋]을 붙인다. 360px 미만에서는 배율과 경고 건수를 화면에서 숨기고 접근성 이름과 읽기 정보는 유지한다. 핀의 변경만 볼 때는 [커밋 전체 비교]가 추가된다. 이때는 404px 미만부터 배율을 숨기고, 한 줄에 터치 영역이 다 들어가지 않으면 확대 도구와 비교 정보를 한 묶음으로 다음 줄에 둔다.
- 변경 PDF의 도구 줄은 축소·배율·확대·폭 맞춤을 제공한다. 축소·확대·폭 맞춤은 원고와 같은 아이콘을 쓴다. 버튼은 같은 줄의 [변경 PDF]·[소스 diff]와 같은 표준 outline 버튼이다(마우스 28px, 축소·확대는 정사각 아이콘 버튼, 터치 44px, §컴포넌트 규격). 100%는 비교 스크롤 영역의 가용 폭이며, 원고와 같은 50–500% 범위·1.2배 단계다. 원고의 %가 지면 크기 기준인 것과 달리 이 %는 폭 맞춤 기준이다. 가장 넓은 쪽이 그 폭을 받고 다른 쪽은 지면 폭의 비만큼 받아 가운데에 선다. 세로 쪽 원고에 섞인 가로 쪽의 폭은 원고처럼 세로 쪽의 폭이다(§PDF 영역 전용 확대). 준비 전과 배율 한도에서는 해당 버튼을 비활성화하고, 소스 diff에서는 숨긴다. 원고의 배율·저장 설정과 별개이며 새 커밋·문서·변경 보기 재진입은 폭 맞춤으로 시작한다. 같은 커밋의 소스 탭 왕복·핀/전체 비교 전환은 배율을 유지한다.
- 비교 영역 위 Ctrl/⌘+휠·트랙패드/두 손가락 핀치와 입력 칸 밖 Ctrl/⌘ `+`·`−`·`0`은 비교 PDF만 조절한다. 두 손가락으로 확대할 때는 손가락 사이의 거리에 맞춰 쪽과 기존 캔버스의 크기를 함께 바꾼다. 세 번째 손가락을 뗀 뒤에는 남은 두 손가락의 간격에서 확대를 이어 간다. 마지막 손가락을 떼거나 모든 터치가 취소되면 화면 근처의 쪽을 새 배율로 다시 그린다. 원고의 [100%](지면 크기)는 이 보기에서 숨는다. 이 보기의 %는 폭 맞춤 기준이라 갈 지면 크기가 없기 때문이다. 소스 탭에서는 PDF 확대 단축키를 가로채지 않는다. 확대는 포인터 또는 화면 중심 아래의 쪽·상대 위치를 유지하고, 가로·세로 스크롤로 페이지 끝까지 이동한다. 화면·패널의 폭·높이 변경은 비율을 유지하고 읽던 쪽·상대 위치를 새 화면 중심에 둔다. 100%는 새 폭에 맞는다. 터치 버튼은 최소 44px이다.
- 비교 PDF 쪽의 실제 크기로 배치하고 PDF.js로 화면 근처(세로 1.5 화면 여유)의 쪽만 순차 렌더링한다. 그 밖으로 나간 쪽은 캔버스와 함께 PDF.js가 쥔 데이터도 놓는다(`releaseRevisionPage`). 확대는 PDF 재요청·재빌드 없이 다시 그리며, 캔버스마다 원고와 같은 16,777,216픽셀 상한을 적용한다. 이 상한에서는 해상도를 낮추며 비교 PDF에는 별도 고해상도 부분 캔버스가 없다. 멀어진 쪽의 픽셀은 해제하고 확대·범위 변경·이탈 시 작업을 취소한다. 렌더 세대와 방문 순번으로 오래된 완료가 화면을 바꾸지 못하게 한다.
- 휴대폰에서는 탐색 줄 또는 이동 시트의 `[원고 | 변경사항]`으로 열고 닫는다. 핀에서 열었으면 안내 줄의 [원고로]도 돌아가는 길이다. 휴대폰·태블릿 시트에서는 안내 줄의 [원고로]·[확인]이 아래 엄지 줄에 붙는다.
- 변경 보기가 열려 있는 동안 원고의 쪽은 그려지지 않으므로 쪽 폭을 다시 맞추지 않는다(`autoFitWidth`). 그려지지 않은 칸에 맞추면 쪽이 가장 작은 폭으로 줄고, 원고로 돌아온 뒤의 다시 맞춤이 그 작은 쪽에서 읽던 자리를 잡아 다른 곳으로 스크롤하기 때문이다. 그래서 원고로 돌아오면 쪽 폭과 읽던 자리가 떠날 때 그대로다(`ChangesViewRoundTrip`). 쪽 크기만 바꾼 새 빌드가 그사이 도착해도 배율은 그대로다(§PDF 영역 전용 확대). 읽던 자리는 변경 보기를 열 때 쪽과 그 쪽 안 비율로 기억해 두었다가(`keepSpot`), 원고로 돌아오면 그 자리에 놓는다(`returnToSpot`). 칸이 들고 있던 스크롤 오프셋(px)은 쪽 높이가 달라지면 다른 자리를 가리키기 때문이다. 오프셋이 1px 안에서 같은 자리를 가리키면 칸을 건드리지 않는다.

**두 커밋 사이.** 커밋 목록에서 비교할 커밋을 고른다(이슈 #188, [ADR-0014](../adr/0014-two-commit-comparison.md)). 범위의 서버 규칙은 [api.md](api.md) §두 커밋 사이에 있다.

- 커밋 행을 누르면 그 커밋과 첫 부모를 비교한다. 목록 위에는 지금 고른 커밋을 다른 버전과 비교하거나 비교를 끝내는 버튼이 있다(`#revision-range`). [마지막으로 본 뒤]는 이 브라우저에서 이 문서의 변경 보기를 마지막으로 떠날 때의 최신 커밋부터 지금 최신 커밋까지를 비교한다. N은 서버가 그 범위에서 센 커밋 수(`commits`)다. 당겨 온 병합이 오래된 커밋을 함께 들여오면 그것도 센다.
- 각 행의 [커밋 해시 복사]는 키보드로도 누를 수 있는 독립 버튼이다. 버튼 이름에 해당 행의 짧은 해시를 붙여 어느 행을 복사하는지 알린다. 누르면 그 커밋의 전체 SHA만 클립보드에 복사한다. 성공 표시는 이력 목록을 새로 읽어도 같은 커밋 행에 잠시 보인다. 브라우저 클립보드 API가 실패하면 선택 영역 복사로 다시 시도한다. 두 방식 모두 실패하면 해당 행의 이전 성공 표시를 지우고 상태 줄에 오류를 알린다. 보고 있는 변경과 비교할 커밋 선택은 유지한다.
- 도구 줄의 [커밋 목록 접기]와 [커밋 목록 펼치기] (`#revision-commits-toggle`)으로 목록(`#revision-commits`)을 접고 편다. 선택한 범위와 확대율은 유지하고, 비교 결과가 도착해도 접은 목록이 저절로 열리지 않는다. 비교 영역의 실제 폭이 704px 이상이면 목록이 왼쪽 304px을 차지한다. 폭이 더 좁으면 목록을 비교 결과 위에 두고 높이를 본문 영역의 35% 이내로 제한한다. 아래 시트를 쓰는 화면은 폭과 무관하게 목록을 위에 놓고 비교 결과와 함께 스크롤한다. 행의 첫 줄에 제목을 적고, 둘째 줄에 짧은 해시, 해당하는 경우 `그림 변경` 표시, 작성자, `MM-DD HH:MM`(커밋 시각)을 차례로 적는다. 최신 커밋이 위다. 목록은 조상 관계 순서로 오므로(`/api/revisions` 의 쪽 답), 병합과 그 첫 부모 사이의 행은 병합된 곁가지로 보고 병합 아래에 들여 쓴다(`sideRows`, 첫 부모가 목록에 없으면 들여 쓰지 않는다). 칠하는 행은 서버가 그 비교에 넣은 커밋(범위 답의 `commit_ids`, `paintedIds`)이다. 목록의 자리로 칠하지 않는다. 범위는 조상 관계를 따르므로 곁가지 행에서 시작한 범위는 목록에서 떨어진 행까지 칠하고, 곁가지끼리 고른 범위는 공통 조상부터다. 답이 오기 전에는 칠하지 않는다. 커밋 하나는 그 행만 칠한다. 한 줄기 레일 위에 칠한 행은 주 색 레일과 채운 점, 칠한 행의 처음과 끝은 굵은 제목, 병합은 겹 테두리 점, 실제로 쓴 옛 쪽 커밋은 속이 빈 주 색 점이다. 서버가 마지막으로 본 뒤로 센 커밋에는 `새로` 표가 붙고, 마지막으로 본 행 위에 `10-05 14:10 여기까지 봄` 줄이 선다.
- [다른 커밋과 비교]를 누르면 현재 행에 [선택한 버전]이 붙는다. 이때는 비교를 실행하지 않는다. 다른 행을 고르면 선택 순서에 관계없이 목록에서 아래에 있는 [이전 버전]을 기준으로 위에 있는 [이후 버전]까지의 차이를 보여 준다. 이전 버전 자체에서 생긴 변경은 포함하지 않는다. 서로 다른 줄기에 있으면 서버가 공통 조상부터 비교하고 비교 정보에 그 사실을 적는다.
- 상대를 고르기 전에는 [취소], 선택한 행 다시 누르기, 목록 안에서 Esc 또는 목록 접기로 선택을 취소한다. 비교 중 [비교 종료]를 누르면 이후 버전 하나의 변경으로 돌아간다. 행을 직접 누르면 그 커밋 하나로 이동한다.
- 범위는 언제나 소스 diff로 연다. Markdown 문서는 보던 탭(그린 비교나 소스 diff)을 지킨다. 그린 비교는 아무것도 빌드하지 않기 때문이다. 비교 PDF는 [변경 PDF]를 누를 때만 만든다. 범위의 비교 PDF를 보는 중에 새 빌드가 올라 목록을 다시 읽어도 범위는 소스 diff로 돌아오고 비교 PDF를 새로 만들지 않는다. 넓은 범위는 latexdiff·컴파일이 실패하기 쉬워서다. 커밋 하나는 지금처럼 비교 PDF를 먼저 연다. 범위의 [비교 정보]를 열면 보이는 요약은 `a1b2c3d4 → e5f6a7b8 · 커밋 4개 · 파일 2개` 이고, 곁가지에서 고른 범위면 `공통 조상 …부터 비교`, 바뀐 원고 파일이 60개를 넘거나 diff가 잘렸으면 `범위가 넓어 비교 PDF가 실패할 수 있습니다` 가 붙는다. 범위의 비교 PDF 상태 줄은 `기준 … → …` 으로 시작한다.
- **마지막으로 본 자리**는 브라우저의 `localStorage`(`limnRevSeen`)에 문서별로 둔다. 변경 보기를 떠날 때(원고로, 다른 문서로, 페이지를 닫을 때) 그 문서의 최신 커밋 SHA와 시각을 적는다. 서버에 저장하지 않으므로 다른 브라우저·기기는 따로 센다. 기록이 없으면 `[마지막으로 본 뒤]` 를 숨기고 최신 커밋 하나로 시작한다. 기록이 최신 커밋이면 `[마지막으로 본 뒤 0]` 은 눌리지 않는다. 기록보다 새 커밋이 있으면 그 범위로 시작하고, N은 서버가 답할 때까지 `…` 다. 기록이 읽어 온 30행 밖이어도 서버에 묻는다(범위 diff 하나). 서버가 기록한 커밋을 이 문서의 이력에서 찾지 못하면(이력을 다시 썼거나 강제로 밀어 올렸다, `commit_not_recent`·`no_merge_base`·`base_after_head`) 칸이 `기록한 커밋을 찾을 수 없음` 이라 적고 눌리지 않으며 최신 커밋 하나로 연다. 기록한 커밋이 이력에 있지만 최근 500개보다 오래됐으면(`base_too_old`) 칸이 `기록한 커밋이 최근 500개보다 오래됨` 이라 적고 눌리지 않으며 최신 커밋 하나로 연다(`SEEN_STATE`). 떠날 때 기록을 최신 커밋으로 바꾸는 것은 서버가 그 기록에 답한 뒤(또는 기록이 없을 때)뿐이다. 묻는 중이거나, 서버가 답하지 못했거나, 기록이 창보다 오래됐으면 기록을 그대로 둔다. 그래서 오래 비웠다가 돌아와도 기록이 조용히 사라지지 않는다. 변경 보기가 열린 채 새 빌드가 오르면 보던 범위를 지키고 끝만 최신으로 옮긴다. 끝을 고른 범위(시작 뒤에 누른 끝, 새 소식의 [변경 보기]가 연 범위, §새 소식)는 끝도 지킨다. 핀에서 연 보기에서 다른 커밋을 골랐으면 그 커밋을 지킨다. 답이 올 때까지 화면의 비교를 그대로 두고, 답을 받은 뒤에도 보일 비교가 같으면 목록만 다시 그린다. 그래서 소스 diff와 비교 PDF의 스크롤·배율·펼친 변경이 남는다. 다시 읽기가 실패하면 화면의 비교를 남기고 상태 줄이 그 실패를 말한다. 목록을 읽는 동안 누른 커밋이 있으면 그 커밋을 보인다. [이전 커밋 더 보기]로 읽은 쪽도 새 목록에 이어 두므로, 거기서 고른 커밋도 지킨다.
- 목록은 30개씩 읽는다(`/api/revisions?limit=30`, 서버의 이력 창은 500개). 데스크톱은 변경 왼쪽 304px 열이고 행은 48px(`--row-h`), 끝의 `[이전 커밋 더 보기]` 가 다음 쪽을 읽는다. 키보드로 누른 뒤의 초점은 그 버튼에 남고, 마지막 쪽을 읽어 버튼이 사라지면 새로 온 첫 커밋으로 간다. 읽지 못하면 상태 줄이 그 실패를 말한다(§알림 자리). 휴대폰·태블릿 시트는 목록이 변경 위에 서고 행은 56px(`--row-h-touch`, 곁가지 48px)다. 처음 5행만 보이고 `[이전 커밋 N개 더 보기]` 를 누르면 읽어 온 행 전부가, 그다음엔 다음 쪽이 보인다. 목록과 소스 diff는 한 스크롤이고, 비교 PDF는 목록 아래에 화면 높이의 제 스크롤 상자로 선다. 비교 범위의 각 선택지는 44px 터치 영역을 갖는다.
- 핀의 [변경 보기]는 지금처럼 그 핀의 커밋 하나로 열고, 커밋은 위 표대로 서버가 `close_ref` 를 찾는 규칙과 같은 목록·같은 순서에서 고른다([api.md](api.md) §두 커밋 사이). 범위로 넓히면 핀 단위 컨트롤이 사라진다. 범위 위의 핀 단위 보기는 아직 없다(서버도 `pin` 과 `base` 를 함께 받지 않는다).

**핀의 변경만.** 한 커밋이 핀 여럿을 고쳤으면 [변경 보기]는 그 핀의 hunk만 보인다. 어느 hunk가 그 핀의 것인지는 서버가 정한다([api.md](api.md) §핀 단위 변경 보기). 결정 단계를 늘리지 않는다. 새 대화상자는 없고, 컨트롤은 아래 두 개뿐이다.

- **소스 diff.** 핀의 hunk만 보이고 그 아래에 `이 커밋의 다른 변경 N곳 ▸`(`#revision-other-toggle`, `aria-expanded`)가 접혀 있다. 누르면 같은 자리에서 나머지 hunk(`#revision-other`)가 펼쳐지고, 다시 누르면 접힌다. 다른 핀으로 [변경 보기]를 다시 열면 접힌 채 시작한다. 펼친 diff도 같은 줄바꿈·색 규칙을 따른다. 줄 번호는 커밋의 실제 번호라 핀 범위 강조가 그대로 맞는다. 안내 줄에 `이 핀의 변경 N곳만 보입니다(에이전트가 기록한 줄 | 핀 자리로 추정)` 가 붙는다.
- **비교 PDF.** 옛 판에 핀의 hunk만 넣은 합성 판과 비교한다. 상태 줄이 `핀 #N의 변경만 · 첫 부모 …` 로 시작하고, 컨트롤 줄에 토글 `[커밋 전체 비교]`(`#revision-whole`, `aria-pressed`)가 생긴다. 켜면 커밋 전체 비교, 끄면 다시 핀의 것만이다. 두 비교는 각각 캐시되어 다시 누를 때는 빌드하지 않는다. 쪽 근처로만 옮긴다는 '대략' 안내는 그대로다.
- 핀의 hunk만으로 컴파일이 안 되면 커밋 전체 비교로 넘어가고 상태 줄에 `이 핀의 변경만으로는 비교 PDF를 만들지 못해 커밋 전체를 비교합니다` 를 붙인다. 이때 토글은 숨긴다.
- 핀 단위 보기는 [변경 보기]가 그 핀에 골라 준 커밋 하나에서만이다. 목록(`#revision-commits`)에서 다른 커밋을 고르거나 범위로 넓히면 그것을 통째로 보이고(`pin` 없이 요청), 두 컨트롤도 없다. 핀의 커밋 하나로 돌아오면 다시 핀 단위다(`revisionPinFor`).
- 커밋 전체가 그 핀의 것이거나(핀별 커밋), 핀의 것을 하나도 고르지 못했으면 커밋 전체를 보이고 두 컨트롤도 없다.
- 터치에서 두 컨트롤은 다른 버튼처럼 44px다. 폰 폭에서는 [커밋 전체 비교]가 들어오면 컨트롤 줄이 두 줄로 꺾인다.

**검토는 여기서 끝난다.** 검토 대기 핀에서 열었고 쓰기 권한이 있는 사람 신원으로 접속했으면 안내 줄에 [확인]이 있다. 에이전트·viewer에게는 카드와 같은 확인 권한 안내가 보이며 [확인]을 그리지 않는다. 카드와 같은 `data-act="confirm"`이고 같은 되돌리기다. 안내 줄의 [확인]은 [변경 보기]를 열 때의 핀 번호와 닫기 시각, 닫기 번호, `close_ref`를 기억한다. 누르면 [원고로]와 같은 문서로 돌아간다. 그사이 목록에 새 닫기가 도착했으면 확인하지 않고 충돌을 알린다. 경고의 [변경 보기]에서 새 결과를 열 수 있다. 되돌리기 줄은 검토 대기 구획의 카드 자리에 남고, 패널이 접혀 있으면 상태 줄에 남는다(§알림 자리).

할 수 없는 것도 있다.

- 닫힌 핀은 줄 맞춤을 하지 않는다. 그래서 닫은 뒤 원고가 크게 바뀌면 강조가 빗나갈 수 있다. 못 찾으면 그렇게 적는다.
- 이 문서의 이력 창(최근 500개) 밖의 커밋, 아직 머지 안 된 PR 브랜치의 커밋, 미커밋 수정은 볼 수 없다.
- 보기 전용 PDF 문서와 Git 저장소가 아닌 문서는 탭을 열고 그 이유를 한 줄 적는다. 쓸 수 없는 `[변경 PDF] [소스 diff]`와 비교 안내 줄은 숨긴다. 최근 변경이 없을 때도 같다.

좁은 화면과 터치에서는 다음을 지킨다.

- 핀 패널이 본문 위에 겹쳐 뜨는 대역(`mid-overlay`, 900px 이하의 `short`)에서는 변경사항 보기가 패널 폭(`--side-w`)만큼 오른쪽을 비운다. 본문 PDF와 달리 diff는 옆으로 밀어 볼 수 없어, 줄바꿈한 글의 오른쪽과 안내 줄의 [원고로]가 패널 밑에 가려지기 때문이다.
- 터치에서 커밋 행은 56px, 비교 범위의 칸은 44px 히트, 파일 고르기와 [빌드 경고 보기]는 44px다.
- 핀 범위 줄이 diff에 없고 곁(±5줄)만 바뀌었으면 안내 줄이 그렇게 말한다(`tg.near`). 강조한 줄이 없는데 '강조한 줄이 핀 범위입니다'라고 하지 않으려는 것이다. 파일 메뉴에서 [전체 파일]이나 핀의 파일을 다시 골라도 핀의 파일에 있는 핀 줄만 강조한다. 다른 파일을 골랐으면 강조하지 않고 안내 줄도 줄을 말하지 않는다.
- 안내 줄의 `참조 PR #240`은 누를 수 없는 회색 글이고(링크 한 벌 규칙), 누르는 것은 [원고로] 하나다.

**그린 비교.** Markdown 문서의 변경 보기는 두 판을 Markdown 화면의 렌더러로 그려 블록 단위로 맞대어 보인다([ADR-0031](../adr/0031-markdown-rendered-compare.md)). 정본은 [`revisions/view-rendered-compare.ts`](../../src/limn/viewer/js/revisions/view-rendered-compare.ts)와 `md-compare.css` 다.

- **탭과 기본.** 도구 줄은 `[그린 비교] [소스 diff]` 다(`#revision-rendered-tab`, 텍스트 문서에는 그린 비교가 없다. 소스 diff가 곧 그 문서의 그린 판이다). 변경사항을 열 때, 목록에서 커밋·범위를 고를 때, 문서가 바뀐 메시지의 [변경 보기]로 새 커밋을 열 때(§새 소식) 모두 [그린 비교]로 연다. 다만 마지막으로 본 탭이 [소스 diff]면 그 탭을 지킨다(`revisionFormatFor`, `showRange`). 핀의 [변경 보기]는 [소스 diff]로 연다(그 핀의 hunk만, 아래 **핀의 변경만**). 옆의 [그린 비교]를 누르면 커밋 전체를 비교하고 그 핀의 블록에 청색 테두리를 두른다. 옛 판에 그 핀의 hunk만 넣은 합성 판(비교 PDF가 쓰는 것)은 그린 비교에 아직 없다. 그래서 핀의 기본은 소스 diff다.
- **두 판.** `GET /api/revision-source` 가 소스 diff와 같은 두 쪽(첫 부모 → 커밋, 범위는 옛 쪽 → 커밋, 곁가지는 병합 기준)의 원문 줄을 준다([api.md](api.md) §변경 보기와 비교 PDF). 파서는 화면의 worker와 따로 띄우고, 쪽마다 제 그리기 문맥으로 짓는다(§Markdown 화면의 §그리기). 그래서 비교가 문서 화면의 줄·요소 수·제목을 건드리지 않고, 문서 화면처럼 일 2,000개마다 차례를 넘기며, 새 비교가 오면 짓던 것을 멈춘다. 한도는 쪽마다 Markdown 화면의 것이고(§한도와 원문 줄 보기), NUL이 있는 쪽은 파싱하지 않는다.
- **블록.** 문단, 제목, 목록 항목의 제 글(하위 목록은 제 블록), 표 행, 코드 블록, 따로 선 수식, 머리 정보, 구분선, HTML 자리표시(이어진 묶음은 하나)다. 블록의 열쇠는 그 블록이 보이는 모든 것이다. 보이는 글과 그 인라인 구조(굵게·기울임·취소선·코드·링크, 줄 안의 수식과 인라인 HTML은 코드와 다른 종류, 그림과 대체 글, 숨은 문자 상자와 그 문자, 표 칸의 정렬), 놓인 인용·목록(번호 목록은 시작 번호와 함께), 그림 경로와 양쪽에서 확인한 Git 객체 ID, 링크 대상이다. 목록 항목은 제 글의 것만 담는다. 그 안의 인용·표·하위 목록에 든 그림·링크·대체 글은 그 블록의 열쇠라, 그것만 바뀌면 그 블록이 바뀌고 항목은 그대로다(`isOwnPart`). 코드 블록·따로 선 수식·머리 정보는 줄을 공백까지 그대로 담고, 코드 블록은 펜스의 언어도 담는다. 렌더러가 덧붙이고 아무것도 보이지 않는 것은 구조가 아니다. 원문 줄마다 두르는 span, 강조·링크 안의 줄바꿈 뒤에 다음 줄에서 다시 여는 그 요소의 사본, 줄 안의 수식을 원문 줄마다 나눈 코드 상자가 그렇다. 같은 종류·대상의 요소가 맞닿으면(수식 조각은 공백만 사이에 두고) 한 덩이로 센다. 그래서 원문에서 다른 줄로 다시 감싼 문단은 굵게·링크·수식 안에서 감쌌어도 같은 블록이다. 그림 대체 글도 그려지는 대로 공백을 접어 견준다.
- **대응.** 두 쪽 블록 열의 가장 긴 공통 부분열에서 같은 블록은 그대로다. 그 사이의 같은 틈에서 종류와 그림이 같고 낱말이 40% 넘게 겹치는 뺀 블록과 더한 블록은 고친 블록이다(차례를 지킨다). 다른 곳에 똑같은 블록이 더해진 뺀 블록은 옮긴 블록이다(제목은 길이와 상관없이, 다른 블록은 6자 이상). 나머지는 더함과 뺌이다. 낱말은 글자·숫자의 이어진 묶음과 다른 글자 하나씩이고, 숨은 문자 상자 하나도 낱말이며, 낱말이 놓인 인라인 요소까지 견준다. 줄의 블록은 줄이 낱말이다. 낱말이 그대로인 고친 블록은 무엇이 바뀌었는지 팁과 화면 낭독기의 말로 적는다(`글자 모양(굵게·기울임·코드·링크)이 바뀜`·`인용·목록 안팎으로 자리가 바뀜`·`목록 번호가 바뀜`·`그림 대체 글이 바뀜`·`표 칸 정렬이 바뀜`·`코드 언어가 바뀜`·`코드의 공백·들여쓰기가 바뀜`·`줄의 공백·들여쓰기가 바뀜`). 같은 종류의 인용·목록이 둘로 갈라지거나(인용의 문단 사이 빈 줄, 다른 글머리표) 하나로 합쳐져도 블록의 열쇠는 그대로다. 열쇠는 상자의 종류를 담을 뿐 상자가 어디서 시작하고 끝나는지 담지 않는다. 그래서 두 판 모두에 있는 이웃한 두 블록이 한쪽에서는 한 상자에, 다른 쪽에서는 같은 종류의 두 상자에 있으면 둘을 고친 블록으로 표시하고 `인용·목록이 둘로 갈라짐`·`인용·목록이 하나로 합쳐짐` 이라고 적는다(`markRegroups`). 보는 상자는 인용과 목록(항목 포함)뿐이다(`REGROUP_BOX_TAGS`). 표는 블록이 하나도 바뀌지 않은 채 갈라지거나 합쳐지지 않는다. 둘째 표에는 제 머리 행이 있어야 하므로, 가르면 그 행이 더해지고 합치면 그 행이 빠지거나 바뀌며, 그 행이 변경을 보인다. 그래서 표의 이웃 행에는 인용·목록의 말을 달지 않는다. 사이에 더한 블록이 두 상자 밖에 서서 가른 것(항목 사이에 넣은 문단)은 그 블록의 변경이라 더 표시하지 않는다. 상자의 처음·끝을 열쇠에 넣으면 목록 맨 앞에 항목을 더할 때마다 옛 첫 항목이 고친 블록이 되므로 넣지 않는다. 한 목록의 글머리표를 모두 바꾼 것은 변경이 아니다. 비교 한 번의 일은 대응 표의 칸과 짝을 재는 낱말을 합쳐 800만 걸음, 대응 표 하나는 400만 칸까지다. 넘으면 남은 블록을 짝짓지 않고 더함·뺌으로 바로 그리고 비교 위에 그렇게 적는다.
- **배치.** 한 단이다. 새 판에 뺀 블록을 제자리에 줄 그어 넣고(목록 항목은 목록 안에, 표 행은 표 안에), 옮긴 블록의 옛 자리에 `여기 있던 블록 2개를 L5–L7로 옮김` 한 줄을 둔다. 새 판에서도 붙어 있는 블록끼리만 한 줄로 묶고, 떨어진 곳으로 간 블록은 저마다 한 줄이다. 뺀 블록과 옮긴 자리 줄은 옛 판에서 놓였던 바로 그 상자에 선다. 새 판에서 그 상자를 대신하는 상자(그대로 둔 블록이나 고친 블록이 든 상자, 앞서 넣은 뺀 블록과 상자의 사본)를 찾고, 대신하는 것이 없는 상자만 얕은 사본으로 만든다. 상자를 태그로만 가르지 않으므로 지운 항목의 하위 목록은 그 항목 안에 한 단계 아래로, 느슨한 목록에서 지운 항목은 제 항목으로, 통째로 지운 표는 머리와 몸이 한 표로 선다. 지운 목록 항목의 제 글은 복사하지 않고 옮긴다. 그래서 그 안의 그림이 문서 화면처럼 크기를 얻거나 대체 글로 바뀐다. 고친 블록 안에서는 뺀 낱말을 제자리에 줄 그어 넣고 더한 낱말을 칠한다. 줄의 블록은 뺀 줄을 제 줄로 되돌려 넣는다. 되돌려 넣은 글의 숨은 문자도 이름 상자다. 표시는 블록 바탕의 옅은 색과 단 왼쪽 여백의 말 칩(`더함`·`뺌`·`고침`·`옮김`)이고, 상자 가장자리의 색 띠는 쓰지 않는다. 색만으로 가르지 않게 뺀 글은 취소선이고, 화면 낭독기는 블록 앞에서 `더한 블록:` 처럼 읽는다. 머리의 범례와 칩은 화면 낭독기가 읽지 않는다(블록이 제 종류를 말한다). 어느 기기에서도 옆으로 넘기지 않는다.
- **비교 위의 줄.** 그림이 누락되었거나 참조를 확인할 수 없으면 대체 글을 표시한다는 안내를 붙인다. 이때 원문 블록이 같아도 그림까지 모두 같다고 단정하지 않는다. 그린 단에 숨은 문자 상자가 있으면 문서 화면과 같은 `보이지 않거나 글 순서를 바꾸는 문자 N개를 이름으로 표시했습니다` 다. 일의 한도를 넘었을 때, 그 커밋이 파일을 만들었거나 지웠을 때, 두 판의 그린 문서가 같을 때(줄 끝·공백·HTML 주석처럼 그리지 않는 곳만 바뀌었다)도 한 줄씩 적는다.
- **그릴 수 없을 때.** 한 쪽이 1 MiB를 넘거나 UTF-8이 아니거나 파일이 아니거나 읽지 못했으면, 또는 파싱·요소 한도를 넘었으면 비교 자리에 그 까닭(`새 판이 1.2 MiB라 그려 비교하지 않습니다(한도 1 MiB)`)과 [소스 diff 보기]를 `role="status"` 로 보인다. 두 판을 묻는 요청이 실패했으면 [그린 비교]로 돌아오거나 다시 누를 때 다시 묻는다.
- **그림과 링크.** Markdown의 변경사항에서는 `images=1`로 이력과 두 판을 읽는다. 원문이 그대로이고 그림만 바뀐 커밋에는 [그림 변경]을 붙인다. 각 판의 줄과 트리 경로가 서버의 참조와 일치할 때만 `/api/revision-asset`으로 그 판의 그림을 읽는다([ADR-0070](../adr/0070-markdown-figures.md)). 같은 경로의 그림이 바뀌면 바뀐 블록 한 곳에서 두 판을 나란히 보인다. 그림을 놓을 폭이 30rem 이하면 [이전]과 [이후]로 전환한다. 확대 창에서도 두 판을 전환할 수 있다. 배율과 중심을 유지한다. 경로가 바뀐 그림 문단은 고침으로 짝짓지 않고 옛 그림과 새 그림을 함께 보인다. 다른 출처의 웹 링크와 `mailto` 는 새 탭, 트리 파일 링크는 새 탭의 지금 트리 파일이다. 문서 안 `#제목` 과 다른 등록 문서로 가는 링크는 따라가지 않는 글자다(팁 `비교 화면에서는 문서 안 링크를 따라가지 않습니다`). 따라가면 변경 보기를 떠나 보던 비교를 잃는다. 링크 대상이 바뀐 링크는 표시하고 팁이 새 대상을 말한다.
- **바뀐 곳 이동과 상태 줄.** 도구 줄 오른쪽 `[▲] 바뀐 곳 2/7 [▼]`(`#revision-nav`, `aria-label` 이 있는 단추 묶음)가 이어진 바뀐 블록 묶음을 차례로 화면의 1/3 높이로 옮기고 테두리로 짚는다. 처음에는 `바뀐 곳 7곳` 이다. 단일 글자 단축키는 더하지 않는다. 요약은 기본으로 접혀 있다. [비교 정보]를 누르면 펼쳐지고 ×를 누르면 다시 접힌다. 요약 형식은 `a1b2c3d4 → e5f6a7b8 · 바뀐 블록 5곳 — 고침 2 · 더함 1 · 뺌 1 · 옮김 1` 이고, 범위는 소스 diff의 답이 오면 `커밋 4개 · 파일 1개` 를, 곁가지면 `공통 조상 …부터 비교` 를 함께 적는다. 범위의 목록 칠하기와 `[마지막으로 본 뒤 N]` 도 그린 비교 옆에서 읽는 소스 diff의 답에서 온다. 비교 안의 스크롤은 커밋을 바꾸면 처음부터다.
- **핀.** 핀의 [변경 보기]에서 [그린 비교]를 누르면, 서버가 가른 그 핀의 hunk(`/api/revision-diff?pin=` 의 `scope`, 핀이 커밋 전체를 가지면 커밋의 모든 hunk, 가르지 못했으면 핀의 줄)에 걸친 새 판 블록과 그 hunk가 뺀 블록에 청색 테두리와 `핀 #N` 칩을 두르고 그 바뀐 곳으로 간다. 뺀 블록은 옛 판에만 있으므로 hunk의 옛 쪽 줄로 찾는다. 핀이 문단을 지운 것이면 취소선이 그어진 그 문단이 핀 자리다. hunk의 줄 번호는 git의 것이라 그 쪽의 `git_line_starts` 로 화면 줄로 옮긴 뒤 블록에 맞춘다. 그래서 폼 피드나 U+2028 뒤의 문단도 제 블록이 표시된다. 안내 줄은 `핀 #2 자리의 바뀐 블록 2곳을 청색 테두리로 표시했습니다 (에이전트가 기록한 줄)` 처럼 말하고, 핀이 커밋의 일부만 가지면 `그린 비교는 커밋 전체입니다 — 이 핀의 변경만은 [소스 diff]` 를 붙인다. 다른 커밋이나 범위로 넓히면 `핀 #N의 커밋을 볼 때만 핀 자리를 표시합니다` 다. 핀 배지는 그리지 않는다. 핀의 줄은 지금 원문의 번호라 고른 커밋의 판과 맞지 않을 수 있다.
- **시험.** [`test_viewer_md_compare.py`](../../src/limn/viewer/tests/test_viewer_md_compare.py)가 Chromium에서 표시(옮김과 자리표시, 고친 문단의 낱말, 목록·표 행, 두 판의 그림을 `/api/revision-asset`에서 읽기, 수식 표시와 TeX 변경 보존, 범위의 목록 칠하기와 상태 줄, 바뀐 곳 이동, 비교 안 링크), 핀(기본이 소스 diff이고 [그린 비교]가 옆 탭, 테두리와 커밋 전체라는 말, 폼 피드·U+2028 뒤와 마지막 git 줄 안의 문단), 같은 낱말의 구조 변경과 표 칸 정렬, 목록 항목 안 인용·표의 그림·링크·대체 글, 인용·목록의 갈라짐과 합쳐짐(영어 화면에서도)과 글머리표만 바꾼 목록, 합치거나 가른 표(머리 행만), 문서가 바뀐 메시지의 [변경 보기]가 여는 탭(문서·그린 비교·소스 diff에서), 코드 블록의 본문·언어·빈 펜스, 다시 감싼 문단(강조·링크·수식·대체 글 안에서도), 지운 항목의 하위 목록·느슨한 목록의 항목·통째로 지운 표의 자리, 지운 목록 항목의 그림, 숨은 문자·머리 정보·수식, 1 MiB를 넘는 쪽, 탭의 이름·역할·초점과 낭독되는 말, 제 문맥으로 짓고 차례를 넘기는지, 344×882에서 옆 넘김 없음을 보고, 범위 표시와 숨은 문자·머리 정보·수식은 Firefox에서도 본다. 순수 규칙(대응·고침·옮김·구조 변경·상자의 갈라짐과 합쳐짐·코드 블록의 열쇠·git 줄 → 화면 줄·일의 한도)은 [`test_md_compare.py`](../../src/limn/viewer/tests/test_md_compare.py)가 node에서 본다.

**문단 비교.** HWP·Word 문서의 변경 보기는 바뀐 문단을 이전과 이후 두 글로 보인다([ADR-0091](../adr/0091-paragraph-changes.md)). 정본은 [`revisions/view-paragraph-diff.ts`](../../src/limn/viewer/js/revisions/view-paragraph-diff.ts)(그리기)와 [`revisions/rules-paragraph-diff.ts`](../../src/limn/viewer/js/revisions/rules-paragraph-diff.ts)(패치 읽기와 짝짓기, 순수)다. 서버는 줄 N이 문단 N인 diff를 준다([api.md](api.md) §두 커밋 사이). 읽는 것은 코드가 아니라 문장이므로 고정폭 글꼴, 줄 번호 열, `+`·`-`를 쓰지 않는다.

- **형식은 하나다.** 고를 것이 없으므로 도구 줄에 `[변경 PDF]`·`[소스 diff]`가 없다. 이력 목록, 범위, [마지막으로 본 뒤], 핀의 커밋 고르기는 텍스트 문서와 같다. 이 문서의 말은 줄이 아니라 문단이다(`paragraphWords`).
- **바뀐 문단.** `이전 버전 · 문단 23`과 `이후 버전 · 문단 23` 아래에 본문 글꼴(`--text-lg`)로 글을 두고, 한쪽에만 있는 낱말을 칠한다(`changedWords`). 더하거나 지운 문단은 `추가한 문단 33`·`지운 문단 28` 하나로 보인다. 두 글은 위아래로 서고, 비교 칸이 800px 이상이면 나란히 선다. 한 줄의 폭은 46rem을 넘지 않는다. 한글 낱말은 줄 끝에서 자르지 않는다(`word-break:keep-all`).
- **짝.** 한자리에서 지운 문단과 더한 문단 가운데 낱말이 40% 넘게 겹치는 것끼리 차례를 지켜 짝짓는다. 그 사이에 남은 문단은 수가 같을 때만 차례로 짝짓는다. 견줄 쌍이 40,000을 넘으면 차례만 본다(`pairParagraphs`).
- **나누거나 합친 문단.** 문단 하나를 둘로 나누면 이전 문단 하나 아래에 이후 문단 둘을 함께 두고, 낱말은 두 글을 이어 견준다. 합친 문단은 그 반대다. 짝 바로 옆에 더한 문단의 낱말 가운데 절반 넘게가 짝의 이전 글에서 빠진 것이면 나뉜 조각이다(`regroupedSteps`). 조각을 따로 `추가한 문단`으로 두면 옮긴 글이 지운 글과 새 글로 읽히기 때문이다. 나란히 설 때는 조각들이 한 칸에 모인다.
- **바뀌지 않은 이웃.** 바뀐 곳 앞뒤에서 글이 있는 가장 가까운 문단 하나씩만 흐린 색으로 둔다. 긴 문단은 두 줄만 보이고 누르면 펴진다. 핀이 가리키는 문단은 바뀌지 않았어도 보인다.
- **글 없는 문단.** 잇달아 더하거나 지운 빈 문단은 `글 없는 문단 3개 삭제 · 문단 6–8` 한 줄이다. 바뀌지 않은 빈 문단은 보이지 않는다.
- **비교할 글이 없을 때.** 서식·그림·표 모양만 바뀌었으면(`format_only`) 글은 그대로라고 한 문장으로 말한다. 한쪽을 읽지 못했으면(`unread`) 어느 버전을 왜 읽지 못했는지 말한다(`withoutWords`). 핀의 카드도 같은 문장을 쓴다.
- **[원고에서 보기].** 최신 커밋을 볼 때만 이후 문단에 붙는다. 화면의 쪽은 옛 커밋의 것이 아니기 때문이다. 누르면 그 문단의 상자를 `GET /api/snippet`으로 물어 원고에서 그 자리로 가고 상자가 번쩍인다. 문단의 글이 비교에서 본 글과 다르거나 상자가 없으면 화면을 옮기지 않고 찾지 못했다고 알린다(`showParagraphPlace`).
- **카드와 말풍선.** [변경 보기]를 누르면 카드 안에 그 핀의 문단만 같은 모양으로 편다. 이웃 문단과 [원고에서 보기]는 없다. 8곳·16KB 한도와 `핀 자리로 추정` 표시는 다른 문서와 같다.
- **시험.** [`test_viewer_paragraph_changes.py`](../../src/limn/viewer/tests/test_viewer_paragraph_changes.py)가 Chromium에서 390px와 1440px, 한국어와 영어로 본다. 짝짓기와 패치 읽기는 `tools/tests/paragraph_diff.test.mjs`가 무작위 패치로 확인한다.

**그림 문서의 변경 보기는 겹쳐 보기다.** 그림 문서에는 latexdiff 비교 PDF가 없다. 대신 직전 빌드의 쪽 그림을 지금 빌드의 같은 쪽 위에 겹쳐 둔다. 직전 빌드는 화면 빌드 바로 앞의 쪽 폴더이고, 서버가 그 폴더를 남겨 둔다([build-sync.md](build-sync.md) §그림 문서). 두 빌드의 이름과 쪽은 `GET /api/revisions` 의 `overlay` 로 오고, 그림은 쪽 경로(`/pages/<빌드>/<파일>`)로 받는다([api.md](api.md) §변경 보기와 비교 PDF).

- 도구 줄은 `[겹쳐 보기] [소스 diff] [이전 | 지금]` 이다. `[겹쳐 보기]`(`#revision-overlay-tab`)가 `[변경 PDF]` 자리에 서고 처음 열린다. 핀의 [변경 보기]도 겹쳐 보기로 열고 그 핀의 쪽(요소를 따라간 자리, `pinPlace`)을 위에 둔다. 그림은 줄과 자리가 모두 정확해서, LaTeX 핀처럼 소스 diff를 먼저 열 까닭이 없다. `[소스 diff]`는 Git 이력이 있을 때만 있고, 고른 커밋의 그림 스크립트 diff를 LaTeX 문서와 같은 규칙으로 보인다. 그림 문서의 이력은 화면 빌드의 지도에 나오는 `src.file`·`impl.file`과 지도·PDF 파일을 바꾼 커밋이다.
- 결정 컨트롤은 하나다. 분절 `[이전 | 지금]`(`#revision-side`)이 한 상자 안에 겹친 두 그림 중 하나를 보인다. 처음은 `[지금]` 이고, `[이전]` 을 누르면 같은 자리에 직전 빌드 그림이 선다. 번갈아 누르면 바뀐 곳이 눈에 띈다. 직전 빌드가 없으면 `[이전]` 은 눌리지 않고 상태 줄이 그렇게 말한다.
- `[이전]` 은 직전 가져오기, 곧 화면 빌드 바로 앞의 빌드다. 핀의 `ref` 커밋 이전의 그림도, 고른 커밋의 부모 그림도 아니다. 쪽 폴더는 지금 것과 바로 앞 것 둘만 남는다. 그래서 그 핀을 고친 뒤 그림을 한 번 더 가져왔으면 `[이전]` 은 고치기 전 그림이 아니라 그 사이의 그림이고, 더 오래된 빌드는 볼 수 없다. 핀의 [변경 보기]로 열어도 같다. 커밋 단위의 변경은 `[소스 diff]` 가 보인다.
- 쪽 상자는 두 그림 가운데 넓은 폭과 높은 높이를 갖고, 두 그림은 각자의 크기로 왼쪽 위에 붙는다. 그림 크기가 바뀌었을 때 한쪽을 다른 쪽 크기로 늘이지 않으려는 것이다(`overlayPages`). 쪽 상자끼리도 지면 크기에 비례한다. 가장 넓은 상자가 보기 폭을 받되 지면 크기(`--ov-cap`)를 넘지 않고, 다른 상자는 지면 폭의 비(`--ov-share`)만큼 받아 가운데에 선다. 겹쳐 보기는 옆으로 스크롤되지 않는다. 한 빌드에만 있는 쪽은 다른 쪽 자리에 `이전 빌드에 없는 쪽`·`지금 빌드에 없는 쪽` 을 적는다.
- 상태 줄은 `직전 빌드 09-26 10:00:00 → 지금 09-26 11:00:00 · 2쪽` 처럼 두 빌드를 시각으로 적는다(`buildStamp`). 겹쳐 보기에서는 커밋 고르기와 비교 안내 줄을 숨긴다. 둘은 소스 diff에 관한 것이기 때문이다. 좁은 시트에서는 그때 빈 머리 줄도 숨긴다.
- Git 저장소가 아닌 그림 폴더도 겹쳐 보기는 보인다. 이때 `[소스 diff]` 는 없다.
- 새 빌드가 화면에 오르면 변경 보기를 다시 읽어 새 직전 빌드와 겹친다(`refreshDoc`). 문서를 바꾸거나 원고 보기로 돌아가면 겹쳐 보기를 거둔다. 그래서 LaTeX 문서의 변경 보기에는 겹쳐 보기의 탭·컨트롤·쪽이 남지 않는다.

다른 설계로 투명도 막대(직전 빌드를 0–100% 비침으로 겹치는 슬라이더)가 있다. 한 번 눌러 바꾸는 쪽이 결정 단계가 적고 이미 있는 분절 컨트롤을 그대로 쓰므로 고르지 않았다.

### @태그

**사람 목록.** 메모·편집·답글 칸과 선택 상자 곁 메모 칸에서 `@`를 치면 사람 목록(`#mention-pop`)이 뜬다. 최대 6명이고 나는 뺀다. 자리는 그 칸의 동작 줄을 가리지 않게 고른다(`mentionTop`). 동작 줄은 답글·다시 열기의 [취소][보내기], 편집의 [저장], 상자 곁 메모의 버튼 줄, 작성 패널의 [핀 저장]이다. 고르는 순서는 다음과 같다.

1. 입력 칸 바로 아래에 동작 줄 전까지 들어가면 아래.
2. 아니면 입력 칸 위.
3. 위에도 자리가 없으면 동작 줄 아래.
4. 어디에도 안 들어가면 입력 칸 아래를 화면 안으로 당긴다.

상자 곁 메모 칸은 4로 가지 않는다(`mentionRoom`). 창이 낮아 1–3 어디에도 목록이 다 들어가지 않으면, 셋 가운데 가장 넓은 자리에 그 높이만큼 잘라 띄우고 목록 안을 스크롤한다. ↑/↓로 고른 줄은 목록 안에서 보이게 스크롤된다. 4는 팝오버의 메모 칸과 버튼 줄을 함께 덮어, 쓰는 글도 누를 곳도 가린다. 다른 칸은 4를 그대로 쓴다.

답글 칸은 두 버튼이 입력 칸 바로 밑이라 위로 뜬다. 아래로 뜨면 고르는 동안 [취소][보내기]를 덮기 때문이다. 상자 곁 메모 칸도 버튼 줄이 바로 밑이라 위로 뜨고, 팝오버가 영역 위쪽에 있어 위에 자리가 없으면 동작 줄 아래로 뜬다. PDF를 스크롤하거나 확대해 팝오버가 선택을 따라 움직이면 목록도 함께 움직이고, 팝오버가 숨거나 닫히면 목록도 닫힌다(`placeSelectionPopover`·`closeSelectionPopover`).

- 고른 줄은 목록 폭 전체의 납작한 띠(`--accent`, 모서리 없음 — shadcn Command 모양)다. 틀 안에 또 둥근 상자를 두지 않는다(§한 겹 담기).
- ↑/↓로 움직이고 Enter/Tab으로 고르고 Esc로 닫는다. Esc는 선택 취소보다 먼저 받는다(window capture).
- 열린 목록은 커서를 따라간다. 방향키나 누르기로 커서가 움직이면 그 자리에서 끝나는 `@말`로 목록을 다시 그리고, 그런 말이 없으면 닫는다. 닫힌 뒤의 Enter는 줄을 바꾸고, 목록은 다시 칠 때 뜬다. 목록이 그린 `@말`이 커서 자리에 없으면 Enter/Tab과 누르기도 고르지 않고 목록만 커서를 따라 다시 그린다(`mentionCurrent`). 그러지 않으면 이름이 커서가 옮겨 간 자리에 끼어든다. `Read @Bo`에서 커서를 `@` 앞으로 옮기고 Enter를 치면 `Read @Bob Park  @Bo`가 된다.
- 목록을 눌러도 입력 칸 포커스를 뺏지 않는다. 고르면 `@이름 `을 넣는다.
- 다른 칸의 글을 비추는 칸(`_mirrorOf`)은 태그를 제 것으로 두지 않는다. 상자 곁 메모 칸은 작성 패널 메모 칸을 비추므로, 거기서 고르면 `@이름 `은 그 칸의 커서 자리에 들어가고 힌트와 태그 자리는 패널 메모 칸에 남는다(`mentionModel`). 그래서 미리 보기 줄·담당 줄·초안이 패널에서 고른 것과 똑같이 바뀌고, 팝오버의 [핀 저장]과 ⌘↵ / Ctrl+Enter도 그 힌트를 싣는다. 태그를 두 칸이 따로 가지면, 저장은 패널 메모 칸의 힌트만 실으므로 팝오버에서 고른 사람이 빠진다. 팝오버가 열린 채 패널 메모 칸에서 고르면 그 글이 팝오버 칸에도 바로 보인다(`mentionMirror`). 비추는 칸은 패널 메모 칸에 친 글(`input`)만 따라 받고 고르기는 글을 코드로 바꾸므로, 고르기가 따로 비춘다.

**태그 토큰.** 글 속의 풀린 `@이름`(그 글의 `mentions`에 든 사람)은 **태그 토큰**이다. Slack·GitHub처럼 주 색 글자에 옅은 주 색 틴트 알약(`.mention`)을 입히고, 설명은 `@태그 — <이름>에게 알림이 갑니다`다. 지금 신원을 부른 태그는 한 단계 진한 틴트(`.mention.me`, 설명 `나를 부름`)다. 메모, 스레드 글, 접힌 카드 요약(`.sum`), 보관함의 답 한 줄, 원래 요청, 삭제한 핀 메모에 똑같이 적용한다. 풀리지 않은 `@말`은 평문 그대로다. 부른 것처럼 보이면 안 되기 때문이다.

**찾는 규칙.** 서버 `resolve_mentions()`가 정본이고 뷰어는 그것을 한 단계씩 따라 한다. 미리 보기 줄·답글 결과·담당 고르기가 쓰는 `mentionScan()`과 후보 목록 `mentionTokens()`는 서버의 `mention_hits()`·`mention_tokens()`와 같은 순서로 판단한다. 같은 말뭉치를 양쪽에 돌려 결과가 같은지 [`src/limn/viewer/tests/test_mentions_parity.py`](../../src/limn/viewer/tests/test_mentions_parity.py)가 확인한다.

- 이름 전체, 로그인, 로그인의 `@` 앞, 이름 첫 단어(이름이 두 단어 이상일 때)를 본다. 두 글자(코드 포인트) 미만은 후보가 아니다.
- 긴 것부터, 대소문자 없이 찾는다.
- 한 사람의 후보가 소문자로 겹치면(이름 `Bob`, 로그인 `bob@example.com`) 한 후보다. 여러 사람이 나눠 가진 후보만 힌트(자동 완성으로 고른 사람)가 있어야 풀린다.
- `@` 앞이 어느 문자든 글자·숫자이거나 `._-`면(메일 주소, 단어 속) 건너뛴다(`mentionAfterWord`). 서버의 `str.isalnum()`과 같게 유니코드 글자·숫자를 모두 보고(`é@`, `김@`), astral 글자는 UTF-16 두 단위를 한 글자로 읽는다. 자동 완성(`mentionQuery`)과 태그 토큰(`fmtText`)도 같은 판단을 쓴다.
- 영문으로 끝나는 이름 뒤에 영문·숫자·밑줄이 이어지면 다른 말로 본다.

글은 먼저 `esc()`를 거치고, 토큰은 이스케이프된 글에서 감싼다. 자리표로 바꿔 겹쳐 감싸지 않는다. 그래서 사람이 쓴 글이 HTML로 새지 않는다.

**입력 중 미리 보기.** textarea 안은 색을 칠할 수 없다. 그래서 메모·편집·답글 칸 바로 아래 한 줄(`.m-preview`, `#note-mentions`)에 두 가지를 보인다. 저장하면 알림이 갈 사람(`@ 알림  Bob Park`)과, 풀리지 않을 `@말`(점선 밑줄, `등록된 사람이 아님`)이다. 저장 전에 부른 것이 실제로 알림이 되는지 알 수 있다.

- 작성 패널의 줄은 맨 앞에 담당을 말한다. `담당 Bob Park  @ 알림 Carol Lee`처럼 맡는 사람과 알림만 받는 사람을 가르고, 에이전트가 맡으면 `담당 에이전트  @ 알림 Bob Park`이다. 담당이 된 사람은 `알림` 쪽에 되풀이하지 않는다. 서버는 담당에게도 부름(`mention`)과 담당 알림(`assigned`)을 함께 쓰지만, 그 사람에게는 담당 알림이 앞서므로(§담당 **에이전트와 알림**) 줄에서는 담당으로 한 번만 말한다. `에이전트`는 알약이 아닌 보통 글자다. 알약은 부른 사람이다. 태그가 하나도 없으면 줄도 없다. 편집과 답글은 담당을 정하지 않으므로 알림 받을 사람만 보인다.
- 줄의 라벨·알약·글은 하나씩 배지처럼 한 줄짜리 블록 컨테이너다. 줄을 대문자 높이로 다듬고(`text-box`) 배지와 같은 줄 높이(`--line-label` + 2px, 12px에서 18px)의 상자가 그것을 가운데 둔다. `알림` 앞 `@` 아이콘은 같은 대문자 높이 가운데에 선다(`vertical-align: calc(.5cap - 6px)`). 그래서 어느 글꼴에서도 줄의 모든 항목이 한 대문자 높이 가운데에 선다(§글자 가운데). 본문의 1.55 줄 상자로 두면 한 줄이 18.6px라, 두 줄로 넘친 줄(태블릿 시트의 긴 이름들) 아래 블록이 픽셀 사이에서 시작했고 글은 줄 가운데보다 0.6px 높았다.
- 미리 보기는 저장·보내기가 실어 보내는 힌트(`mentionHints`)로 푼다. 그래서 줄에 뜬 사람이 곧 서버가 적을 사람이다.
- 쓰는 중인 `@말`(커서가 그 끝에 있다)은 아직 알리지 않는다. 커서가 떠나거나(방향키·누르기) 칸을 벗어나면 알린다(`mentionBadSettled`). `@Sa`를 치며 목록에서 고르는 동안 경고가 먼저 뜨지 않게 하려는 것이다. 상자 곁 메모 칸에서 쓰는 `@말`도 작성 패널의 줄이 같은 규칙으로 알린다. JS 모듈의 주석 끝에 코드 문장이 붙지 않았는지 [`src/limn/viewer/tests/test_viewer_source.py`](../../src/limn/viewer/tests/test_viewer_source.py)가 확인한다.
- 나를 쓴 태그는 `(나 — 알림 없음)`이다.
- 표시 이름이 같은 사람이 둘 이상이면, 줄의 알약과 담당 칸의 이름 뒤에 로그인을 흐리게 붙인다(`personLabel`, `.ml`). 카드의 사실 줄(`담당 Sam Jung sam2@example.com`)과 그 설명도 같다. @ 자동 완성 목록이 같은 자리에서 쓰는 구분이다. 이름만 쓰면 `@Sam Jung | @Sam Jung`처럼 누가 누구인지 알 수 없다.

**`#번호` 링크.** 글 속 `#12`는 그 핀이 있으면(열림·검토 대기·완료·삭제) 링크(`.pin-ref`, 링크 한 벌)다. 누르면 그 카드나 보관함 행을 펴고 스크롤해 반짝인다. 다른 문서면 '모든 문서'를 켠다. 없는 번호와 `&#39;` 같은 이스케이프는 건드리지 않는다.

**부름 배지.** 사람을 부른 카드에는 `나를 부름`·`@이름` 배지가 붙는다. 담당이 적히지 않은 옛 핀에 쓴다.

### 담당

'누가 처리하나'를 글에서 짐작하지 않고 명시 값 `assignee`로 둔다([api.md](api.md) §@태그·사람·이벤트). 글만 보면 사람에게 맡긴 수정 요청(`… @Bob Park 확인 부탁합니다`)도 `참고 @Bob Park`로 떠, 에이전트가 자기 일로 읽기 때문이다.

**작성 패널.** 새 핀의 담당은 메모 본문의 @태그가 정한다. 메모 어디에든 동료를 부른 태그가 있으면 그 가운데 처음 나온 사람이 담당이고, 없으면 에이전트다(`assignOutcome`). 핀의 종류(수정 요청·질문)와 태그의 자리(문장 맨 앞·가운데·끝)는 보지 않는다. 동료를 부르는 것이 곧 맡기는 것이라, 메모를 감사·요청으로 가르거나 맡길 사람을 따로 고르는 단계를 두지 않는다.

- 동료는 풀린 @태그의 사람 가운데 작성자가 아닌 사람이다. 풀리지 않은 `@말`, 글에서 지운 태그, 나를 쓴 태그는 아무에게도 맡기지 않는다.
- 처음 나온 동료 뒤에 부른 동료는 참고다. 알림만 받는다.
- 태그는 저장이 실어 보내는 힌트(`mentionHints`)로 푼다(작성 패널·편집 모두). 표시 이름이 같은 사람은 자동 완성으로 고른 로그인 힌트가 가른다. 힌트는 글 속의 태그 하나하나에 묶인다(`ta._tags`: 고른 사람과 그 `@이름`이 시작하는 자리). 글을 고치면 태그가 고친 만큼 자리를 옮기고, 고친 곳에 걸린 태그는 힌트와 함께 빠진다(`mentionShift`). 그래서 같은 이름의 둘 가운데 한 사람의 `@Sam Jung`을 지우면 남은 태그의 사람만 힌트로 남고, 지운 태그는 아무에게도 맡기지 않는다. 이름이 글에 한 번이라도 남아 있으면 두 힌트가 다 남던 때에는 지운 쪽 사람이 계속 담당이었다. 보내는 힌트는 글이 부른 차례이므로 같은 이름의 둘 가운데 먼저 부른 사람이 담당이다. 초안·저장된 핀처럼 밖에서 글과 힌트를 받으면 힌트를 글의 차례대로 그 이름의 다음 태그에 묶는다(`mentionBind`).
- 메모가 동료를 한 명이라도 부르면 미리 보기 줄 아래에 `담당  [에이전트 | @Bob Park | …]` 분절 컨트롤(`#c-assign`)이 뜬다. 기본값을 뒤집는 하나뿐인 컨트롤이다. 부른 동료마다 한 칸이고 나는 빠진다. `에이전트`를 고르면 모든 태그가 참고가 되고, 다른 동료를 고르면 그 사람이 담당이 된다. 동료를 부르지 않았으면 컨트롤이 없다(에이전트).
- 고르기 전에는 메모가 바뀔 때마다 기본값을 다시 고른다. 고른 뒤에는 그 사람이 메모에서 빠질 때만 기본값으로 돌아간다.
- 저장·컨트롤·미리 보기 줄은 한 계산(`assignOutcome`)을 읽는다. 입력은 모두 인자다. 메모, 종류, 힌트, 아는 사람들, 작성자, 저장 방식(새 핀·덧붙이기), 고른 값이다. 답은 종류, 담당, 알림만 받는 동료, 고른 값이 살아 있는지다. 저장은 누르는 그 순간의 입력으로 이 계산을 다시 하고 그 답의 `kind_req`·`assignee`를 보낸다. 앞선 그리기가 남긴 값을 읽지 않는다. 그래서 미리 보기 줄이 말한 담당이 곧 요청의 `assignee`다(§@태그 **입력 중 미리 보기**). 그리기가 남긴 상태를 저장이 읽던 때에는, 사람 목록이 오기 전에 저장한 되살린 초안이 화면에는 `담당 에이전트`로 보이면서 고른 사람을 보냈다.
- 트랙이 줄보다 길면(320px 휴대폰의 긴 이름 셋) 범위 사다리처럼 줄 안에서 가로로 스크롤한다(`.seg.lad`). 담당 줄은 고른 칸을 흐림 밖에 통째로 둔다(`data-reveal="whole"`, `wholeSegmentAt`). 양쪽에 흐림 폭(32px)이 남게 맞추고, 칸이 그만큼 남지 않을 만큼 길면 가운데 둔다. 흐림은 더 스크롤할 것이 있는 쪽에만 그리고, 그 폭은 고른 칸과 줄 끝 사이만큼으로 줄인다(`--fade-l`·`--fade-r`). 고른 이름의 양 끝이 흐림 아래에 깔리면 누가 골라졌는지 끝까지 읽히지 않는다. 이름은 줄이지 않는다. 누를 칸은 누구인지 끝까지 읽혀야 하는데, 넷으로 나눈 칸의 말줄임은 `@Ale…`만 남긴다. 줄을 바꾸면 트랙이 표준 높이(36px)를 벗어난다. 작성 패널과 시트의 폭은 그대로다.
- 라벨 `담당`과 칸의 글은 대문자 높이로 다듬어(`text-box`) 트랙 가운데 선에 선다. 줄 상자로 가운데를 맞추면 12px 라벨이 13px 칸 글보다 0.7–0.9px 높고, 시스템 글꼴에서는 더 벌어진다. 터치에서는 라벨도 칸 글과 같은 13px다. 크기가 다른 둘은 대문자 높이 가운데가 같아도 기준선이 3분의 1픽셀 어긋나고, 기준선을 장치 픽셀에 맞춰 그리면 라벨이 칸보다 0.8px 위에 그려졌다.
- 담당 줄의 칸은 양옆 여백을 8px(`--space-2`)로 둔다. 칸은 트랙을 채우도록 늘어나므로 자리가 남으면 모양은 같고, 줄이 좁을 때 스크롤하기 전에 칸마다 8px를 더 쓴다. 표준 12px에서는 320px 휴대폰의 `Bob Park`·`Carol Lee` 두 칸이 13px `담당` 곁에서 1.09px, 영어의 `Assignee` 곁에서 20px 모자라 트랙이 1px·20px 스크롤했다. 칸이 정말 모자랄 때(긴 이름 셋)만 스크롤하고, 그때는 모자란 만큼 스크롤한다.
- `에이전트` 칸과 `@이름` 칸의 잉크 가운데가 0.6–0.75px 다른 것은 기준 밖이다. `@`는 기준선 아래로 내려오는 글자이고(§글자 가운데: 내림 획), 두 칸의 대문자 높이 가운데는 같다.
- 되살린 초안은 고른 담당을 지킨다(§패널 정리 **쓰던 초안은 탭에 남는다**). 부팅할 때 초안은 사람 목록(`/api/people`)보다 먼저 읽히므로, 목록이 오기 전에는 고른 값을 지우지 않고(`PEOPLE_KNOWN`) 목록이 오면 줄을 다시 그린다. 그러지 않으면 아직 아무 태그도 풀리지 않은 순간에 고른 사람이 '메모에서 빠진 사람'으로 읽혀 지워진다. 다만 지키는 것은 고른 값이지 저장할 값이 아니다. 목록이 오기 전(또는 목록 요청이 실패한 동안) 저장하면 그 순간 화면이 말하는 대로, 아무도 풀리지 않았으므로 에이전트로 저장한다.
- 고른 값은 한 선택의 것이다. 저장하거나 취소하면, 그리고 문서를 바꾸면 기본값으로 돌아간다. 다음 핀이 앞 핀의 '고른 에이전트'를 물려받지 않는다.

**덧붙이기.** 선택이 열린 핀과 겹쳐 겹침 안내가 [덧붙이기]를 내놓는 동안(`appendTarget`), 메모는 그 핀에 붙을 수도 있고 따로 새 핀이 될 수도 있다. 미리 보기 줄은 각 동작이 바꾸는 것만 말한다. `@ 알림 Carol Lee · 따로 저장하면 담당 Carol Lee`다. 앞은 덧붙이면 알림이 갈 사람(메모가 부른 동료 모두), 뒤는 [따로 저장]·[핀 저장]으로 새 핀을 만들면 담당이 될 사람이다. 덧붙이기는 그 핀의 담당을 바꾸지 않으므로 줄은 그 담당을 말하지 않는다. 바뀌지 않는 것까지 말하면(`덧붙이면 담당 에이전트 그대로`) 줄이 390px에서 두 줄로 넘쳤고 읽는 사람에게 필요 없는 말이었다. 동료를 부르지 않은 메모는 새 핀 때와 같은 알림 줄이거나 줄이 없다. 두 묶음(`.m-grp`)은 안에서 줄을 바꾸지 않는다. 줄은 첫 묶음 끝의 ` · ` 뒤에서만 바뀌고, 묶음이 한 줄보다 넓으면 라벨은 그대로 두고 이름을 말줄임으로 자른다. 잘린 이름도 글자 전체가 요소에 남아 화면 낭독기는 전체를 읽는다. 묶음 안에서 줄을 바꾸면 긴 이름에서 `따로 저장하면 담당`이 이름 없이 줄 끝에 남고 줄이 세 줄이 되었다. 담당 컨트롤은 그리지 않는다. 덧붙이기에서는 고를 것이 없다. 그래서 안내가 떠 있는 동안에는 새 핀의 담당을 바꾸는 수단이 없다. [핀 저장]은 메모의 기본값(처음 부른 동료)으로 새 핀을 만들고, 다른 사람에게 맡기려면 먼저 [따로 저장]을 누른다. 그러면 안내가 사라지고 줄과 컨트롤이 새 핀의 것(`담당 Carol Lee`)으로 돌아와 고를 수 있다. 덧붙일 때도 힌트를 함께 보낸다(그 핀의 `mentions`와 이번에 고른 힌트). 같은 이름을 나눈 사람도 줄이 말한 그 사람으로 풀린다. 줄이 `담당 Carol Lee`만 말하고 [덧붙이기]가 그 핀을 에이전트에게 둔 채 Carol에게 부름만 보내던 것을 고친 것이다.
- 편집 카드는 저장된 담당을 그대로 보이고, 작성자가 컨트롤로 바꿀 때만 바꾼다. 새 핀의 기본값은 이미 저장된 핀과 API로 만든 핀에 적용하지 않는다. 담당이 없는 레코드의 추론은 서버 규칙 그대로다([api.md](api.md) §사람에게 물은 핀).

확인은 [`test_viewer_assignee.py`](../../src/limn/viewer/tests/test_viewer_assignee.py)다. `AssigneeOutcomeRule`이 순수 판단을(페이지의 전역 없이 인자만으로), `NewPinAssignee`가 보낸 요청·저장된 레코드·`assigned`와 `mention` 알림·되살린 초안을, `PickLifetime`이 고른 값의 수명(다음 핀, 취소, 사람 목록이 오기 전의 저장, 상자 옆 팝오버)을, `AppendToAnOverlappedPin`이 덧붙이기를, `TwoPeopleWithOneName`이 같은 이름의 차례와 구분을, `PickAcrossDocuments`가 문서 바꾸기를, `AssigneeRowGeometry`가 대역마다 줄의 격자·트랙 규격·대문자 높이 기준·히트와 320px의 스크롤을 본다. 선택은 마우스 드래그나 [선택]을 켠 손가락 드래그로, 메모는 키보드로 친다.

**카드.** 메모 아래 사실 줄에 `담당 이름`을 한 번 적는다. 나면 `담당 나`이고, 담당 값이 없는 옛 핀은 `담당 미지정`이다. 기록된 담당이 에이전트면 기본값이라 그리지 않는다(화면 낭독기는 `담당 에이전트`를 읽는다). 이 표시는 저장된 값을 보여 주며 옛 핀에 새 담당을 추론하거나 기록하지 않는다. 사람 이름은 풀린 신원의 이름이고 사용자 글자로 다뤄 번역하지 않는다. 긴 이름은 줄 안에서 말줄임하고 줄을 늘리지 않는다. 열린 핀의 작성자(또는 신원 없는 로컬 화면)는 이 글을 눌러 [수정]을 열고 기존 담당 컨트롤로 바꾼다. 누를 수 있는 글은 끝에 연필 아이콘이 붙고 hover·키보드 초점에서 밑줄이 생긴다. 읽기만 하는 담당과 같은 모양이면 누를 수 있는지 알 수 없다. 보기 전용 역할과 바꿀 수 없는 카드는 같은 정보를 연필 없는 글자로 읽는다. 누르는 글은 마우스에만 둔다(24px 히트). 터치에서는 접힌 카드와 펼친 카드 모두 글자이고 [수정]으로 바꾼다. 18px 줄에서 44px 히트는 둘 자리가 없다. 접힌 카드에서는 미리보기 줄을 덮어, 펼치려는 누름이 편집을 열었다. 펼친 카드에서는 바로 위의 메모와 바로 아래의 [수정]이 같은 편집을 연다. 편집 중인 카드에서도 글자다. 컨트롤이 편집 카드 안에 있다. 바뀌면 스레드에 `담당 바꿈` 한 줄이 남는다.

**에이전트와 알림.** 담당이 사람이면 에이전트가 건너뛰고(`→ @이름`) 그 사람에게 `assigned` 알림이 간다. 알림 순위는 담당 > 부름 > 다시 엶 > 검토 대기 > 답글이다. 담당이 에이전트면 @태그는 참고(`참고 @이름`)다. 어느 쪽이든 태그된 사람에게 부름 알림은 간다.

**나를 부른 핀.** 목록 도구 줄의 [나를 부른 핀 N] 토글(`#mention-filter`)은 지금 신원을 부른 열린·검토 대기 핀만 모든 문서에서 보인다. 없으면 숨는다. 로컬 신원에는 뜨지 않는다.

### 브라우저 알림

탭이 살아 있는 동안만 쓰는 1단계 알림이다. 웹 푸시, 바깥 서비스, 새 의존성은 없다.

**켜기(기기마다).** [메뉴]의 `브라우저 알림` 스위치(`#m-notify`, `role=switch`)로 켠다. 데스크톱도 도구 줄 끝 [설정]에서 연다. `Notification.requestPermission()`은 이 클릭에서만 부른다. 켠 여부는 `pinPrefs.notify`(localStorage)에 둔다. 상태 표시는 다섯 가지다.

- `켜짐`
- `꺼짐`
- `브라우저에서 차단됨`: 주소창 자물쇠 → 알림 → 허용을 안내한다.
- `이 주소에서는 안 됨`
- `테일넷 주소에서만`: 로컬 신원일 때다(아래).

**로컬 신원은 켤 수 없다.** 테일넷 로그인 없이(`127.0.0.1` 직접 접속 등) 연 탭에는 서버가 이벤트를 아예 싣지 않는다([api.md](api.md) §@태그·사람·이벤트, `events_since`). 그래서 알림이 영영 오지 않는다. 벨과 스위치를 비활성(`disabled`)으로 두고, 스위치 아래 흐린 한 줄과 벨의 설명이 '테일넷 주소로 열면 켤 수 있습니다'라고 말한다. 차단됨·지원 안 됨도 같은 자리에 이유를 쓴다. 브라우저 권한을 얻어도 소용없는 상태를 숨기지 않으려는 것이다.

**보안 컨텍스트.** 서비스 워커와 알림은 https(테일넷 `*.ts.net` 주소)와 `http://127.0.0.1`·`localhost`에서만 된다. 다른 호스트의 plain http(예: LAN IP)는 브라우저가 막는다.

**흐름.** 5초 폴링(`pollLight`)이 `ev=<커서>`를 붙여 나에게 온 이벤트를 받는다([api.md](api.md) §브라우저 알림 커서). 사람의 탭은 스위치와 무관하게 늘 묻고 상태 줄에 말한다. 스위치는 탭이 앞에 없을 때 시스템 알림을 띄울지만 정한다(§새 소식, [ADR-0033](../adr/0033-update-notices-from-existing-reads.md) D3). 커서(`pinNotifyCursor`)는 브라우저의 localStorage에 있다. 그래서 새로고침하거나 탭을 두 개 열어도 같은 이벤트를 다시 알리지 않는다. 이 브라우저가 처음 오면 지금 `ev_seq`부터 센다. 지난 일을 몰아 알리지 않기 위해서다. 그 뒤로는 다음 방문이 그사이 온 것(서버가 싣는 최근 20건)을 말한다.

**무엇을 알리나.**

- 나를 부름(`mention`)
- 내 핀이 검토 대기로 옴(`review_requested`)
- 내가 쓰거나 불린 핀의 답글(`replied`)
- 내 핀이 다시 열림(`reopened`)
- 누가 내 핀을 지움(`dropped`). 탭이 보이면 [되살리기]를 단 경고 알림이다. 브라우저 알림에도 [되살리기] 동작이 붙어(서비스 워커가 탭에 넘긴다), 본문을 누르면 휴지통의 그 행이 열린다. `viewer` 역할이면 [되살리기] 대신 [열기]다

내가 한 일은 알리지 않는다. 서버의 `to`와 뷰어가 둘 다 거른다. 한 번 받은 묶음 안에서는 핀마다 하나만 알린다(삭제 > 담당 > 부름 > 다시 엶 > 검토 대기 > 답글).

**보이기.** 늘 서비스 워커의 `registration.showNotification()`을 쓴다. 안드로이드 크롬은 페이지의 `new Notification()`을 막기 때문이다. 서비스 워커는 [`src/limn/viewer/sw.js`](../../src/limn/viewer/sw.js) 한 파일이고, 서버가 시작할 때 `service_worker()`로 읽어 `GET /sw.js`로 따로 내준다. `fetch` 처리기가 없어 앱 데이터와 쪽 그림을 캐시하지 않는다.

- `tag` = `pin-<번호>`라 같은 핀의 알림은 한 칸으로 겹친다. 에이전트가 답글과 닫기를 5초 틈을 두고 하면 두 번 오지만, 화면에는 나중 것(`검토 대기`)만 남는다.
- 제목은 `핀 #N · <문서 이름>`이다.
- 본문은 `Bob Park님이 불렀습니다: <80자>`(부른 사람의 `name` 그대로 + '님') 또는 `검토 대기: <답 첫 줄>`이다.
- 아이콘은 180px 앱 아이콘 PNG(`apple-touch-icon`, 뼈종이)다. 없으면 첫 파비콘이다. 안드로이드 알림은 SVG 아이콘을 그리지 않는다.
- 탭이 보이고 포커스가 있거나 스위치가 꺼져 있으면 알림 대신 상태 줄 메시지([열기], 삭제는 [되살리기])를 띄우고, 검토 요청이면 [검토]에, 이 문서의 다른 사건이면 [핀 N]에 빨간 점을 붙인다(§알림 자리). 같은 종류는 한 메시지로 모인다(`notifyLine`, 묶음 `ev:<종류>`): `핀 12개가 검토 대기로 넘어왔습니다 — #1, #2, #3 외 9개 · 에이전트` [보기], 여러 삭제는 [휴지통], 그 밖은 가장 새 핀의 [열기]다.
- 탭이 **숨어** 있어도 알림이 켜져 있으면 느린(20초) 이벤트 전용 폴링이 계속 돈다. 이 폴링은 목록을 다시 그리지 않는다.

**누르면.** 서비스 워커가 열린 뷰어 탭을 앞으로 가져와 `postMessage`로 그 핀을 연다. 탭이 없으면 `/#doc=<키>&pin=<번호>`로 새로 연다. `dropped` 알림의 [되살리기]를 눌렀는데 탭이 없으면 `&act=restore`가 붙는다. 부팅은 해시의 `doc=`·`pin=`·`act=`를 **맨 먼저** 읽는다. 해시를 먼저 `#doc=<키>`로 고쳐 쓰면 `pin=`을 잃기 때문이다. 읽은 뒤 곧바로 주소에서 `pin=`·`act=`를 지운다. 새로고침한 `act=restore` 링크가 그사이 다시 지운 핀을 또 되살리지 않게 하려는 것이다. 그다음 그 문서로 바꿔 목록을 다시 읽고(`loadPinsNow()`), 핀을 되살린 뒤(`act=restore`, `viewer` 역할 제외) 카드를 펴서 보인다. 휴대폰에서는 원고의 핀 위치로 이동한 뒤 핀 시트를 열어 카드의 메모를 보여 준다. 탭이 앞으로 오면서 시작한 폴링의 읽기가 링크의 읽기를 앞질러도 카드를 연다. 그때 목록은 링크를 누른 뒤의 것이기 때문이다. 목록 읽기가 실패하면 링크는 아무것도 하지 않는다. 옛 휴지통으로 이미 다시 지운 핀을 되살리지 않게 하려는 것이다. 해시는 그다음 `#doc=<키>`로 줄어든다. 이미 열린 탭의 주소가 `#doc=<키>&pin=<번호>`로 바뀌어도 같다. 그때 문서를 바꾸는 일도 이 링크 처리에 맡긴다(`hashPin`, `followHash`). 주소를 따라가는 쪽이 문서를 먼저 바꾸면 주소를 `#doc=<키>`로 고쳐 써 `pin=`을 잃는다. 주소에 `side=`도 있으면 옆 칸은 그 문서를 열되, 핀 링크를 읽기 전에는 주소를 고쳐 쓰지 않는다(`setSideHash`). 휴대폰의 열린 시트가 히스토리 항목으로 서 있을 때(`CloseWatcher`가 없는 브라우저) 링크를 눌러도 뒤로 가기로 다루지 않는다(`watchBackLayer`). ‘나를 부른 핀’ 필터가 대상 카드를 숨기고 있으면 필터를 푼다.

**검증.** 브라우저 테스트는 Playwright 새 헤드리스(`channel="chromium"`)로 돈다. 헤드리스 셸은 권한을 주어도 `Notification.permission`이 `denied`이기 때문이다. 실기기 안드로이드·iOS에서는 확인하지 않는다. iOS는 홈 화면에 추가한 웹앱에서만 알림을 준다.

## 여러 문서 전환

논문 저장소 하나에는 본문·답변서·커버레터·하이라이트처럼 문서가 여럿 있다. **논문 저장소마다 뷰어 하나·주소 하나**를 두고 그 안에서 문서를 전환한다. 이 결정의 근거와 서버 쪽 규칙(핀 저장소, 문서별 빌드 폴더, 보기 전용 PDF)은 [domain.md](domain.md) §여러 문서가 맡는다. 여기서는 뷰어가 문서를 어떻게 전환해 보이는지만 다룬다.

| 화면 | 전환 수단 |
| --- | --- |
| 데스크톱·펼친 폴드·태블릿 시트(`wide`·`mid`·`tablet-sheet`) | PDF 영역 위의 낮은 줄에서 인라인 문서 링크와 `원고`/`변경사항` 보기를 고른다. 줄에 들어가지 않는 문서는 `[+N ▾]`의 목록에서 고른다(아래 §문서 링크가 넘칠 때). `목차`는 PDF.js에 실제 outline이 있을 때 왼쪽에 펼쳐 쪽으로 이동한다. 쪽·확대·재빌드 도구는 기존 오른쪽 패널에 둔다 |
| 휴대폰(`phone`) | 탐색 줄의 문서 이름 또는 아래쪽 `[3/25 ▾]` → 이동 시트의 문서 목록(이름·경로·핀 수·보기 전용 `PDF`·그림 문서 `그림`). 고르면 그 문서로 바꾸고 시트가 닫힌다. 바깥 누르기, 아래로 시트 높이의 35% 넘게 끌기나 튕기기, 뒤로 가기·Esc·[닫기]로 닫힌다. 탐색 줄은 없다 |
| 문서 하나 | 문서 선택기·문서 버튼·'모든 문서' 토글이 숨는다. 데스크톱의 보기 전환과 목차는 쓸 수 있다 |

**전환이 즉각적이어야 한다.** meta를 문서별로 캐시해, 기다리지 않고 바로 그린다. 뒤에서 최신 meta를 받아 빌드가 바뀌었으면 그 응답으로 쪽만 바꾼다. 그 응답을 기다리는 사이 같은 방문의 새로고침(`refreshDoc`)이 화면의 meta를 바꾸었으면 응답을 버린다. 새로고침이 나중에 물은 것이라, 늦은 응답은 그 전 빌드의 것일 수 있다. 새로고침의 응답도, 기다리는 사이 화면의 meta가 바뀌었고 그 meta보다 `build_seq`가 작으면 버린다. 연결이 없어 이 브라우저의 옛 사본이 답하면 그 빌드를 그리고, 연결이 돌아오면 폴링이 서버의 빌드로 바꾼다([build-sync.md](build-sync.md) §끝난 빌드 세기 (`build_seq`)). 이전 전환에서 시작한 새로고침·상태 폴링·재빌드 응답은 같은 문서로 다시 돌아왔더라도 현재 화면과 버전 기준을 덮지 않는다. 다른 문서 핀의 [보기]·[수정]이나 [변경 보기]도 시작한 전환이 끝나기 전 떠났다가 돌아오면 옛 동작을 이어서 실행하지 않는다. 선택·초안·위치 다시 잡기 배너·작성 패널의 원문 조각·변경 보기 PDF의 비동기 응답은 요청을 시작한 문서 방문과 그때의 화면 객체가 여전히 현재 것일 때만 해당 화면을 바꾼다. 저장·수정·삭제 요청의 서버 결과는 현재 문서와 관계없이 알리고 핀 목록을 다시 읽는다. 문서를 바꿔도 남는 같은 편집 카드에는 수정·위치 변경 응답의 새 개정 번호와 위치, 요청한 범위의 원문 조각을 반영해 다음 저장이 낡은 개정 번호를 보내지 않게 한다. PDF.js 문서 객체는 `문서|빌드`로 최근 3개만 들고 있다. 넘치면 오래 안 쓴 것부터 닫는다(워커 메모리). 되돌아올 때는 PDF를 다시 받지 않고, 보이는 쪽만 벡터로 다시 그린다. 다른 문서의 meta를 기다리는 동안 이동 시트·문서 목록·Alt+숫자로 지금 문서를 다시 고르면 기다리던 전환이 끝난다(`endPendingSwitch`). 쓰던 메모가 바로 돌아오고, 늦게 온 응답은 문서도 주소도 바꾸지 않는다.

**화면 상태의 소유자.** `DOC`와 `SWITCHSEQ`가 현재 문서 방문을 나타내고, 비동기 화면 작업은 그 둘을 직접 비교하거나 `captureVisit()`·`currentVisit()`으로 방문을 확인한다. `app/state.ts`의 `COMPOSE`는 작성 패널의 선택·PDF 상자·위치 찾기·저장 대기·저장 중·겹침 안내 선택을 함께 맡는다. 여러 기능이 읽으므로 공유 상태에 있고, 다른 모듈은 `app/state.ts`가 내보내는 설정 함수(`setComposeCurrent()` 등, 대입 하나만 한다)로만 바꾼다. 편집 카드의 `EDITOR`도 같다. 저장 응답은 `composeOwns()`로 요청 당시 문서 방문과 선택·상자가 여전히 현재 것인지 확인한 뒤 작성 패널을 비운다. 그림 pick이 고른 요소(`COMPOSE.current.elSel`)는 선택의 일부라 선택과 함께 거둬지고, `renderComposer()`가 대기 상자를 그 요소 자리에 맞춘다. 그래서 새 소유자나 요청 번호가 없다. 다른 문서로 옮긴 뒤 도착한 그림 pick 응답은 `PICKSEQ`로 버린다. 선택과 핀 위치 다시 잡기는 PDF 드래그를 한 번에 하나만 맡는다. 위치 다시 잡기를 시작할 때 아직 위치를 찾는 선택·저장 대기·상자와 실패한 위치 찾기 패널은 거두고 메모 글은 초안으로 남긴다. 이미 완료된 작성 패널의 선택은 위치 다시 잡기를 취소해도 남는다. 작성 패널을 취소하면 진행 중인 위치 다시 잡기도 거둔다. 두 작업의 요청 번호 `PICKSEQ`는 이 전환에서 이전 응답을 함께 무효화한다. 편집 카드와 저장 중 여부는 `pins/flow-edit.ts`의 `EDITOR`가 맡는다. 저장하지 않은 편집 카드는 문서를 바꿔도 남으므로, 저장 응답은 `editorOwns()`로 원래 카드가 현재 카드인지 확인해 반영한다. 새 카드를 열거나 취소해 소유자가 바뀌었으면 그 응답은 카드를 건드리지 않는다. 초안의 문서별 저장 열쇠·쓰기 타이머·문서별 되돌리기 보류는 `composer/flow-draft.ts`의 `DRAFT`가 맡는다. 빌드 칩의 폴링 타이머·진행 중 요청·현재 문서의 완료 번호와 오류는 `documents/view-build-chip.ts`의 `BUILD`가 맡고, 문서가 바뀌면 `resetBuildForDoc()`이 그 문서의 기준으로 재설정한다. 변경 보기의 선택 커밋·소스·요청 번호는 `revisions/flow.ts`의 `REVISION_VIEW`가 맡으며, 비교 PDF의 로딩 작업과 범위 토글은 각각 `COMPARISON_PDF`와 `COMPARISON_SCOPE`가 맡는다. 이 객체들은 탭 안의 화면 상태만 담고 저장 형식이나 API 본문에 들어가지 않는다.

**문서마다 보던 자리와 확대를 기억한다.** 기억하는 것은 위쪽 기준 쪽·비율, 쪽 폭, compact의 손 확대 여부, 가로 스크롤이다. Markdown 문서는 쪽 대신 단 위쪽에 걸친 원문 줄과 그 줄이 위로 넘어간 px를 기억하고, 그린 뒤 그 자리로 놓는다(§Markdown 화면). 같은 레이아웃에서 본 폭만 되살린다. 접은 화면에서 맞춘 폭이 데스크톱에 가지 않게 하려는 것이다. 새로고침에도 남게 `sessionStorage`에 둔다. 새로고침한 화면은 핀을 기다리지 않고 첫 문서를 그 자리에 놓는다. 핀이 늦으면 그 사이에 Markdown 원문이 먼저 그려지거나 다른 문서가 열려 있기 때문이다.

**주소.** `#doc=<키>`로 링크를 공유하고 새로고침한다. 탭·고르개·단축키로 바꾼 전환은 주소의 해시만 바꿔 쓴다(`replaceState`). Markdown 문서 안의 링크로 간 전환만 방문 기록에 `#doc=<키>` 항목 하나를 더하므로, 브라우저의 뒤로 가기가 주소 해시 변경(`hashchange`)으로 떠난 문서에 돌아간다(§링크와 관문). 문서를 열지 못하면 주소는 화면에 남은 문서를 가리킨다. 처음 볼 문서는 해시 → 이 기기의 마지막 문서(localStorage) → 첫 문서 순으로 정한다. 페이지를 열 때 문서 목록만 읽지 못하고 문서 정보는 읽었으면 목록을 한 번 더 읽는다. 목록 없이 두면 새로고침할 때까지 문서가 하나뿐인 화면이 되어, 탭이 없고 다른 문서로 가는 링크가 열리지 않으며 주소가 가리킨 문서 대신 첫 문서가 보인다. 다시 읽은 목록으로 주소가 가리킨 문서를 열지 못하면 첫 문서를 그대로 둔다. 나란히 보기가 열린 동안 해시는 `#doc=<주 칸>&side=<옆 칸>`이고, 주 칸 전환이 해시를 다시 쓸 때 `side`를 지킨다(§나란히 보기).

**키보드.** Ctrl+PgUp/PgDn은 이전·다음 문서, Alt+1…9는 번호로 고르기다. Alt+숫자는 `e.code`로 읽는다. 맥의 Option+숫자는 다른 글자를 내기 때문이다. 문서 선택기는 기본 키보드 조작을 쓴다. 입력 칸에서는 전역 단축키가 동작하지 않는다. 대화 상자(도움말·휴지통·[더보기])가 열려 있는 동안에도 동작하지 않는다. 대화 상자가 덮은 화면이 그 뒤에서 바뀌지 않게 하려는 것이고, 패널을 여닫는 Ctrl/⌘ `\`와 PDF 배율 키도 같다. Ctrl/⌘ `\`와 손잡이의 Enter·Space는 누르고 있어도 한 번 누른 것이다. 키 반복마다 패널이 번갈아 여닫히지 않는다. 초점이 쪽 안(줄의 컨트롤, PDF 영역)에 있을 때 문서를 바꾸면 초점은 새 문서의 PDF 영역에 남는다(`switchDoc`). 새 쪽이 초점 있던 요소를 없애 초점이 아무 데도 없으면, 다음 Tab이 첫 쪽의 줄로 가 그리로 스크롤했다.

**사이드바.** 기본은 지금 문서의 핀이다. '모든 문서' 토글을 켜면 전부 보이고 카드에 문서 칩이 붙는다. 다른 문서의 핀 번호나 [보기]를 누르거나 이전·다음 핀으로 넘어가면 목록을 열어 둔 채 그 문서의 해당 위치로 이동한다. `visitPin`은 요청한 문서가 화면에 그려지고 그 문서의 초안을 되살린 뒤 이동한다. 초안을 되살리면 좁은 화면은 선택 상자로 스크롤하므로, 순서가 반대면 핀 대신 초안 자리에 선다. 번역 짝의 자리로 가는 전환도 같은 순서다. [수정]은 `openEdit`이 `viaDoc`으로 문서를 바꾼 뒤 연다. 마크·겹침 배너·편집은 지금 문서의 핀(`PINS`)만 본다. 쪽 좌표는 그 문서의 PDF에서만 뜻이 있기 때문이다.

**빌드.** [PDF 재빌드]는 지금 문서만 빌드한다. LaTeX 문서가 아니면(보기 전용 PDF, 그림 문서, Markdown 문서) 숨긴다. 숨김은 `/api/meta`의 문서 종류(`kind`)로 정하고 `body.no-rebuild`가 맡는다. compact에서는 상태 줄의 [재빌드]와 [문서]의 `PDF 재빌드` 행이 같은 규칙으로 숨는다. 보기 전용 PDF와 그림 문서는 파일이 바뀌면 저절로 다시 그린다. Markdown 문서는 빌드가 없고, 가벼운 폴링의 `src_mtime`이 바뀌면 원문을 다시 읽어 그린다(§Markdown 화면). 어느 쪽이든 그 문서가 바뀌었다는 메시지가 선다(§새 소식). 다른 문서가 낡았거나 빌드 중이면 선택기에 표시한다. 뒤에서 다른 문서가 바뀌면 그 문서의 메시지에 [열기]를 붙인다(`build_seq`를 문서별로 센다).

**변경사항.** 선택한 메인 `.tex`가 있는 폴더 아래의 `.tex`·`.bib`·`.sty`·`.cls`·`.bst` 파일에 손댄 최근 Git 커밋 12개를 보여 준다. 그림 문서는 화면 빌드의 지도에 나오는 스크립트·공통 부품과 지도·PDF 파일에 손댄 커밋이고, 비교는 직전 빌드와의 겹쳐 보기다(§변경 보기). Markdown 문서는 그 `.md` 파일 하나에 손댄 커밋이고, 비교는 소스 diff뿐이다.

- 빌드 루트가 같은 문서라도 메인 파일 폴더가 다르면 이력이 섞이지 않는다.
- 첫 화면은 가장 최근 커밋의 실제 patch다. 커밋과 파일을 고를 수 있다.
- API는 현재 목록에 나온 40자리 커밋 ID만 받고, diff는 256 KiB에서 자른다.
- 별도 작업 트리의 미커밋 수정과 보기 전용 PDF의 바이너리 변경은 표시하지 않는다.

**전환할 때 거두는 것.** 쓰던 선택과 위치 다시 잡기는 거둔다. 떠나는 문서의 메모와 선택은 그 문서의 초안에 남기고, 화면에는 도착한 문서의 초안만 놓는다. 저장 안 한 편집은 닫지 않고 그 카드를 목록에 남긴다. 이전 전환을 기다리던 검토 핀 이동·알림 링크·위치 다시 잡기는 같은 문서로 돌아왔어도 실행하지 않는다. 알림 링크의 핀 읽기나 되살리기를 기다리는 사이 다른 문서로 옮겼을 때도 남은 화면 이동은 실행하지 않는다. 핀이나 휴지통 읽기가 실패해 이전 목록만 남았으면 링크를 열거나 되살리지 않는다.

**번역 짝.** 서버가 번역 짝으로 선언한 두 문서에는 연결 스위치, 같은 문단으로 가는 탭 전환, 핀 카드의 [짝 자리 보기], 원문이 앞선 문단 구획이 더해진다(§번역 짝). 짝을 선언하지 않은 인스턴스는 짝 경로를 부르지 않고 화면도 그대로다. 탭 이름은 `--doc` 의 이름 그대로다.

### 문서 링크가 넘칠 때

탐색 줄의 문서 링크 줄(`#doc-links`)은 아래 사다리를 한 단씩 내려가며 자리에 맞춘다(`docFit`). 어느 단에서도 잘리는 것은 없다. 데스크톱·펼친 화면·태블릿 시트·짧은 화면이 같다. 휴대폰에는 탐색 줄이 없고 이동 시트의 문서 목록을 그대로 쓴다.

1. **링크와 `[+N ▾]`.** 들어가는 만큼의 링크를 DOCS 순서대로 통째로 보이고, 나머지는 마지막 링크 뒤의 `[+N ▾]`(`#doc-more`) 하나로 접는다. 다 들어가면 `[+N ▾]`가 없고 줄은 링크만이다. 지금 문서는 늘 링크로 보인다. 접힐 자리에 있으면 보이는 마지막 자리를 차지하고, 그 앞 링크는 DOCS 순서를 지킨다. 768×1024에서 열두 문서의 마지막을 보면 `본문 원고 · 심사 답변서 · 보충 자료 · 데이터 가용성 진술 · [+8 ▾]`이다.
2. **이름 고르개.** 지금 문서의 링크와 `[+N ▾]`가 함께 통째로 들어가지 않으면 줄은 버튼 하나가 된다. 같은 버튼이 지금 문서의 이름과 아이콘을 보이고(`[본문 원… ▾]`, `data-fit="name"`) 같은 목록을 연다. 이름은 지금 문서 링크처럼 굵고 진한 글자이고, 자리가 모자라면 줄임표로 줄어든다.
3. **아이콘 고르개.** 이름이 3em(세 글자쯤)도 보이지 않을 자리면 같은 버튼이 Lucide `files` 아이콘과 펼침 아이콘만 보인다(`data-fit="icon"`).

- **줄은 쥐어짜이지 않는다.** 줄의 가장 작은 폭은 제 내용의 폭(`min-width: min-content`)이라, 셋째 단보다 좁아질 자리에서는 줄이 아니라 이웃이 물러선다. 물러서는 이웃은 인스턴스 이름표(`#paper-identity`, 줄임표로 줄어든다)와 짧은 화면의 상태 줄이고, 둘 다 줄이 셋째 단까지 내려간 뒤에야 물러선다. 이름표는 첫째·둘째 단보다 앞서고, 상태 줄은 맨 나중에 물러선다는 규칙(§탐색 줄의 검색 칸)을 그대로 지킨다. 상태 줄은 쉬는 줄에서 줄어들지 않고 글을 통째로 보이거나 통째로 뺀다. 한두 글자만 남은 글(`원.`)은 아무것도 말하지 않느니만 못하기 때문이다. 점(아이콘)과 동작([재빌드])은 남고, 화면 낭독기가 읽는 이름은 따로 있는 마디라 그대로다. 667×375 짧은 화면에 '원고 수정됨 [재빌드]'가 있으면 줄은 아이콘 고르개(56px)이고 상태 줄은 `● [재빌드]`다. 740×360에서는 `[본문 원고 ▾]`가 통째로 들어가고 상태 글도 통째로 보인다.
- **줄이 받는 폭.** 탐색 줄의 내용 폭에서 다른 컨트롤의 폭과 그 사이 틈을 뺀 것이다. 셋은 서 있을 모양으로 센다. 검색 칸은 접힌 돋보기의 폭으로 센다. 검색 칸이 이웃보다 먼저 물러선다는 규칙을 지키는 것이고, 그래서 링크가 접히는 줄의 검색 칸은 대개 돋보기다. 이름표는 제 최대 폭(180px)까지, 짧은 화면의 상태 줄은 글이 줄지 않은 폭으로 센다. [나란히 보기]가 있으면 그 폭과 틈을 먼저 확보하고 남은 자리에 문서 링크를 배치한다.
- **`[+N ▾]`와 고르개의 모양.** 글은 지금이 아닌 링크와 같은 크기·색(이름 고르개는 지금 문서 링크와 같은 굵기·색)이고, 링크처럼 대문자 높이로 다듬어 줄 가운데에 선다(§글자 가운데). 펼침 아이콘은 Lucide `chevron-down` 16px이다. 그린 높이는 마우스 28px(`--control-h`), 터치 36px(`--control-h-lg`)이고 터치는 44px(`.hit`)로 누른다. 안쪽 여백은 왼쪽 8px·오른쪽 4px(터치 12·8px), 글과 아이콘 사이 4px다. 목록이 열린 동안 `--accent`로 채운다.
- **이름.** `[+N ▾]`의 이름은 보이는 `+N`으로 시작한다(`+8 문서 더 보기`, 영어 `+8 more documents`). 고르개의 이름은 지금 문서의 이름으로 시작한다(`본문 원고 — 문서 12개 중 고르기`, 영어 `… — choose from 12 documents`). 버튼은 `translate="no"`이고 이 글은 그리는 코드가 옮긴다. `aria-haspopup="dialog"`·`aria-expanded`·`aria-controls`를 갖는다.
- **다시 재는 때.** 탐색 줄이나 그 안 다른 컨트롤의 크기가 바뀌면(창 크기, 핀 패널 여닫기, 쪽 표시의 글, 짧은 화면의 상태 줄, 검색 칸) 다음 프레임에 한 번 잰다. 글꼴이 도착할 때와 문서 목록·이름·쪽 수를 다시 그릴 때(폴링)도 잰다. 링크 줄 자신의 크기는 지켜보지 않는다. 그 크기는 잰 결과라서, 지켜보면 제 결과에 다시 반응한다. 결과가 같으면 아무것도 쓰지 않고, 바뀌면 검색 칸의 폭을 다시 잰다(`searchFit`). 잴 때마다 열린 목록을 버튼 아래로 다시 놓는다.
- **다시 그려도 같은 요소다.** 폴링으로 문서 목록을 다시 그릴 때 문서와 그 차례가 같으면 링크와 목록의 줄을 그 자리에서 고친다. 초점을 가진 링크·버튼·줄은 같은 요소로 남고, focusout·focusin이 나가지 않는다.
- **초점 고리는 온전히 보인다.** 링크·`[+N ▾]`·고르개와 보기 전환 탭의 고리는 버튼 안쪽(`outline-offset: -2px`)에 그린다. 링크는 줄의 띠를 꽉 채우고 줄은 넘친 것을 자르므로, 바깥 고리는 줄에 잘리고 줄 아래 선을 넘었다. 목록의 줄도 같은 이유(목록이 스크롤하며 양옆을 자른다)로 안쪽 고리다. 고리가 글에 닿지 않도록 링크와 보기 탭의 상자는 글 양옆으로 4px(`--space-1`)를 둔다. 글자 자리는 그대로다. 링크 사이 틈은 그만큼 좁고(데스크톱 16px, 터치 4px), 줄은 양끝에서 2px씩 이웃 쪽으로 나가며(`margin-inline: -2px`), 보기 탭은 -2px 바깥 여백으로 상자만 넓힌다. 터치의 가장 작은 폭도 44px에서 48px가 된다. 그래서 고리 안쪽 변과 글 사이가 양옆 2px이고, 쉬는 줄은 전과 픽셀까지 같다. 밑줄은 글 아래 그 폭 그대로(`left`·`right` 2px) 긋는다. `[+N ▾]`와 고르개는 제 상자의 안쪽 여백이 있어 고리와 글 사이가 이미 넉넉하고, 링크 틈이 좁아진 만큼 양옆 2px 바깥 여백으로 제자리를 지킨다.
- **줄은 스크롤 상자로 남는다.** 줄은 가로 스크롤 막대를 숨기고 `overflow-x: auto`를 쓴다. 내용보다 좁아지지 않아 가로로 밀리지 않는다. 줄 자체는 Tab 순서에서 빼고(`tabindex="-1"`) 목차 토글에서 첫 링크로 이동한다. 현재 문서의 2px 밑줄은 줄 안쪽에 그린다. 원고와 변경사항은 한 바탕 안에서 선택한 쪽을 밝은 면과 그림자로 구분한다. 터치 영역은 버튼 높이 전체다.

**문서 목록.** `[+N ▾]`나 고르개를 누르면 그 아래 팝오버(`#doc-pop`)가 열린다. 다시 누르기, Esc, 바깥 누르기, 문서 고르기, Tab·Shift+Tab으로 빠져나가기에 닫힌다.

- 모든 문서를 DOCS 순서로 한 줄씩 보인다. 접힌 문서만이 아니다. 줄은 지금 문서의 체크, 이름(사용자 글이라 `translate="no"`, 길면 줄임표)과 빌드 상태(이동 시트와 같은 스피너·점, `docState`), 쪽 수(`5쪽`), 처음 아홉 문서의 `Alt+1`…`Alt+9`다. 쪽 수와 단축키는 흐린 작은 글자이고, 줄들이 함께 쓰는 열(subgrid)이라 오른쪽 끝이 한 선에 선다. 터치만 있는 기기(`hover:none`·`pointer:coarse`)에는 누를 Alt 키가 없어 단축키 열이 없다.
- 문서가 아홉 개 이상이면 맨 위에 `문서 찾기` 칸이 있다. 이름과 경로를 목차 찾기처럼(대소문자를 가리지 않고 포함하는 것) 거르고, 맞는 것이 없으면 `찾은 문서가 없습니다.`라고 쓴다.
- 줄 높이는 마우스 32px(`--row-h-sm`), 터치 44px(`--hit`)다. 칸의 글은 대문자 높이로 다듬어 줄 가운데에 선다. 지금 문서 줄은 `--accent` 바탕과 굵은 글자다. 겉모습은 쪽 목록과 같은 떠 있는 면(`--popover`, 테두리 `--border`, `--radius-lg`, `--shadow-lg`, 안쪽 여백 4px)이고 한쪽 강조선은 없다.
- 자리는 버튼 아래 4px, 왼쪽 변이 버튼의 왼쪽 변이고 창 안 8px로 맞춘다. 높이는 창 아래 8px까지이고 목록이 그 안에서 스크롤한다(`--dp-room`). 버튼이 움직이면(창 크기, 핀 패널 여닫기, 줄 다시 재기) 따라간다.
- 키보드: 버튼에서 Enter·Space·↓가 연다. 마우스나 키보드로 열면 찾기 칸(없으면 지금 문서 줄)에, 터치로 열면 지금 문서 줄에 초점이 간다. 터치에서 찾기 칸에 초점을 주면 화면 키보드가 올라와 목록을 덮기 때문이다. 찾기 칸의 ↓는 지금 문서 줄(걸러져 없으면 첫 줄)로 가고 Enter는 보이는 첫 줄을 고른다. 줄에서는 ↑/↓·Home/End로 움직이고 첫 줄의 ↑는 찾기 칸으로 간다. Enter·Space가 고른다. Alt+1…9는 찾기 칸에서도 그 문서를 고른다(입력 칸 밖에서만 받는 단축키이지만 목록이 그 숫자를 보이기 때문이다).
- Tab은 앞으로 나간다. 찾기 칸에서는 지금 문서 줄로, 줄에서는 목록을 닫고 탐색 줄에서 버튼 다음 차례(보기 전환 `원고`)로 간다. Shift+Tab은 뒤로 간다. 줄에서는 찾기 칸으로, 찾기 칸(찾기 칸이 없으면 줄)에서는 목록을 닫고 버튼으로 간다. Esc와 고르기도 초점을 버튼에 돌려준다. Chromium과 Firefox가 같다.
- 고르기는 문서 링크와 같은 탭 전환(`switchDocByTab`)이다. 번역 짝이 아니면 `switchDoc` 그대로이고, 다른 전환 길을 만들지 않는다.
- 폴링이 다시 그려도 목록은 닫히지 않고, 찾기 글자·목록의 스크롤·초점(같은 줄 요소)이 남는다.
- 열린 검색 칸이 링크 묶음을 덮으면 버튼도 묶음과 함께 빠진다(§탐색 줄의 검색 칸). 검색 칸에 초점이 가면 목록은 닫힌다.

확인은 [`test_viewer_doc_overflow.py`](../../src/limn/viewer/tests/test_viewer_doc_overflow.py)다. 사람이 정한 기대값(어느 화면에서 사다리의 어느 단이고 어느 링크가 보이는지)과 견주고, 줄이 받는 폭의 규칙을 다시 구현한 계산과 견주지 않는다. 키보드 검사는 Firefox에서도 돈다.

### 나란히 보기

한 인스턴스의 문서 둘을 나란히 놓고 각자 스크롤한다. 한·영 원고를 문단마다 대조하거나, 그림 문서를 본문 옆에 두고 넣을 그림을 고를 때 쓴다. 주 칸(`#pdf-center`)은 지금의 뷰어 그대로이고(핀·고르기·검색·확대·목차·변경 보기·재빌드), 옆 칸(`#split`)은 읽기 전용이다. PDF는 두 칸에서 각각 본문을 검색할 수 있다. 핀을 남기거나 판정하려면 [⇄]로 그 문서를 주 칸에 데려온다. 결정은 [ADR-0066](../adr/0066-side-by-side-read-only-pane.md) D1·D2와 [ADR-0077](../adr/0077-split-pdf-search.md) D1·D2다. 정본은 `js/split/`와 `css/split.css`다.

- **여는 곳.** 문서가 둘 이상이면 탐색 줄의 [나란히 보기] (`#split-open`, Lucide `columns-2`, `aria-pressed`)나 [보기]의 같은 항목(`#m-split`)으로 여닫는다. 문서 링크가 [+N]으로 접혀도 탐색 줄의 단추는 그대로 둔다. 휴대폰의 원고 보기에서는 위 탐색 줄에 같은 단추(`#btn-split`)가 있다. 아래 시트가 열린 채로 나란히 보기를 켜면 두 번째 문서와 구분선이 보이도록 시트를 접는다. 그 뒤에는 핀 시트를 다시 열 수 있다.
- **목차는 자리를 내준다.** 데스크톱(`wide`)에서 나란히 보기를 열 때 원고 자리를 반으로 나눈 폭이 640px보다 좁으면 목차를 접어 그 폭을 두 칸에 준다(`foldOutlineForSplit`). 구분선을 끌어 한 칸을 좁힌 것은 사람이 고른 폭이라 세지 않는다. 640px은 쪽의 글을 80% 안팎으로 읽을 수 있는 폭이다. 저장된 목차 설정은 바꾸지 않으므로 나란히 보기를 닫으면 목차가 돌아온다. 보는 동안 [목차]로 다시 펼 수 있고, 그 선택은 평소처럼 저장된다.
- **처음 여는 문서.** 주 칸 문서가 연결이 켜진 번역 짝이면 그 짝 문서다. 아니면 이 기기에서 옆 칸이 마지막으로 보인 문서(`pinPrefs.splitDoc`)가 아직 있고 주 칸 문서가 아니면 그 문서, 아니면 문서 목록(`DOCS`)에서 주 칸 다음 문서다(`firstSideDoc`). 마지막이면 첫 문서로 돈다. 문서 목록은 부팅 때 한 번 읽으므로 실행 중에 옆 칸 문서가 사라지지 않는다.
- **탭의 칸 이름.** 두 칸이 보일 때 탐색 줄과 접힌 문서 목록에서 열린 문서에 `왼쪽`·`오른쪽` 또는 `위`·`아래`를 표시한다. 같은 문서를 두 칸에서 보면 `양쪽`이다. 주 칸 탭의 밑줄은 그대로 둔다. 쪽 수를 숨겼을 때 탐색 줄에 더 많은 탭이 들어가면 쪽 수를 숨긴다. 태블릿 시트에서 이때 칸 이름은 문서 이름 아래에 놓는다.
- **탭으로 한 칸 바꾸기.** 두 칸이 보일 때 탐색 줄의 문서 탭이나 접힌 문서 목록의 항목을 바꿀 칸으로 끈다. 좌우와 위아래 모두 포인터가 닿은 칸을 강조하고 `주 칸에 열기 · <문서 이름>`이나 `옆 칸에 열기 · <문서 이름>`을 표시한다. 그 칸에서 놓으면 문서를 연다. 주 칸은 기존 탭 전환, 옆 칸은 머리의 고르개와 같은 경로를 쓴다. Esc를 누르거나 칸 바깥에서 놓으면 취소된다. 나란히 보기를 닫거나 변경사항을 열어도 진행 중인 끌기를 거둔다. 터치로 접힌 목록의 항목을 끌 때는 가로로 시작하므로 세로로는 목록을 스크롤할 수 있다. 탭이나 목록 항목의 Shift+클릭과 Shift+Enter는 옆 칸만 바꾼다. 목록의 검색 칸에서는 Shift+Enter로 첫 결과를 옆 칸에 연다. 보통 클릭은 주 칸 문서를 바꾸거나 현재 탭의 문서 메뉴를 연다. 문서 탭이 없는 휴대폰에서는 옆 칸 머리의 고르개를 쓴다.
- **머리.** 절 표시줄과 같은 높이·바탕의 한 줄에 문서 고르개(`#split-doc`, 브라우저의 고르개), PDF 문서의 쪽 표시(`3 / 12`, 칸 위쪽에 걸친 쪽)와 `[−][+]`, `[×]`(`#split-close`)가 선다. 고르개로 어느 문서든 고르고, 주 칸과 같은 문서도 된다(한 문서의 두 자리). 옆 칸이 주 칸 문서의 짝을 보이면 쪽 표시·`[−][+]` 뒤에 `[짝 자리로]`가 선다(아래 **번역 짝**). 고르개가 고른 문서의 이름을 다 보이지 못하면 `[짝 자리로]`가 먼저 글을 내려 아이콘만 남기고(`data-fit="icon"`, 이름은 `aria-label`에 남는다), 그래도 모자라면 `[−][+]`가 빠진다(`tight`). 이름에 드는 폭은 그 이름 하나만 든 고르개를 화면 밖에 그려 엔진에게 잰다(`nameWidth`). 고르개의 화살표 자리를 엔진이 정하고, 휴대폰의 Chromium은 오른쪽 여백보다 넓게 잡는다. 글자 폭만 재면 344px 폴드 겉화면에서 `본문(영어)`가 글자 가운데서 잘린다. 비켜도 고르개가 넓어지지 않으면(이미 가장 넓은 폭 `max-width`에 서 있으면) `[−][+]`는 남는다. 그보다 긴 이름은 고르개 끝에서 잘린다. 고르개의 이름은 화면 언어를 따르고, 문서 이름은 사용자 글이라 `translate="no"`다.
- **PDF 문서**(LaTeX·보기 전용·그림)는 화면 빌드의 쪽 그림(`GET /pages/<빌드>/<쪽>`, `loading="lazy"`)이다. 쪽마다 제 지면 폭에 한 배율을 곱한 크기이고 쪽 표면의 그림자를 갖는다. 문서는 가장 넓은 쪽을 칸 폭에 맞춰 열린다. 그림 문서도 지면 크기가 아니라 칸 폭이다. 옆 칸은 주 칸 문서와 견주어 읽는 자리라, 열자마자 확대부터 하게 하지 않는다. `[−][+]`는 주 칸과 같은 한 단계(`ZOOM_STEP`)씩, 같은 범위(`widthBounds`) 안에서 옆 칸만 바꾼다. 그렇게 고른 폭(가장 넓은 쪽의 화면 폭, `SPLIT.chosen`)은 이 탭에서 옆 칸의 것으로 남아, 칸 폭이 바뀌거나 다른 문서를 고르거나 칸을 닫았다 열어도 그 범위 안에서 지킨다. 지면 크기가 다른 문서도 같은 폭으로 보인다. 고른 적이 없거나 고른 폭이 다시 칸 폭과 같아지면 쪽은 칸 폭을 따라간다. 주 칸의 PDF 영역 전용 확대는 없어서, 옆 칸에서 두 손가락으로 집으면 브라우저가 화면 전체를 확대한다(Markdown 화면·핀 패널과 같다). 마크·고르기·벡터 그리기는 없다. 그린 쪽이 없는 빌드면 `이 문서에는 아직 그린 쪽이 없습니다`를 쓴다.
- **옆 칸 본문 검색.** PDF를 보는 동안 칸 머리의 돋보기(`옆 칸 본문 검색`)로 머리 아래의 검색 칸을 연다. 옆 칸에 초점이 있을 때 ⌘F·Ctrl+F로도 열 수 있다. 입력 칸에서 한 번 더 누르면 브라우저 찾기가 열린다. 입력 칸에서 Enter는 다음, Shift+Enter는 이전 결과로 가며, Esc는 검색을 닫고 돋보기로 초점을 돌린다. 두 칸의 검색어·결과 수·현재 결과는 각각 유지한다. 같은 문서를 두 칸에 열어도 결과를 고른 칸만 스크롤한다.
  - 휴대폰이나 태블릿에서 열린 핀 시트가 문서 위에 놓여 있으면, 돋보기나 단축키로 옆 칸 검색을 열 때 시트를 접어 검색 칸과 결과를 볼 자리를 확보한다. 검색 중에 핀 시트를 다시 열어도 옆 칸 검색 칸으로 초점을 돌리거나 [이전 결과]·[다음 결과]를 누르면 시트가 접힌다. 쓰던 메모는 그대로 남는다.
  - 두 칸을 위아래로 놓은 짧은 휴대폰 화면에서는 주 칸의 검색을 연 채로도 하단 검색 줄 위의 옆 칸 돋보기를 누를 수 있다. 짧은 위아래 배치에서 옆 칸을 가장 작게 줄여도 머리와 검색 줄의 실제 높이에 본문 일부를 볼 높이를 더해 확보한다. 핀 패널을 열어 검색 조작부가 여러 줄로 놓이면 그 높이도 포함한다. 하단 시트가 접힌 태블릿에서는 옆 칸의 결과를 시트 위로 스크롤할 수 있다. 짧은 터치 화면과 태블릿에서는 검색 조작과 목차·핀 손잡이, 자리 바꾸기 버튼의 터치 영역 사이에 여백을 둔다.
  - 양끝 공백을 걷어도 검색어가 남으면 쪽 그림과 같은 빌드의 PDF를 기존 `/pdf`에서 받아 글자 정보를 읽고, 쪽 그림에 일치한 자리를 표시한다. PDF 열기에 실패해도 쪽 그림은 남고, 입력을 바꾸면 다시 시도한다. 글자 정보가 없는 스캔에는 일치 항목이 없다. 공통 규칙은 §본문 검색, 옆 칸의 동작은 [`split/flow-search.ts`](../../src/limn/viewer/js/split/flow-search.ts)에 있다.
  - 검색을 닫으면 그 칸의 검색어와 결과를 지운다. 옆 칸 문서나 빌드가 바뀌거나, 옆 칸을 닫거나 변경사항을 열면 검색용 PDF도 닫는다. 빌드가 바뀌어 검색이 닫힐 때 초점이 검색 칸이나 돋보기에 있었으면 옆 칸 본문으로 옮겨, 다음 키가 주 칸으로 가지 않는다. 검색 결과는 요청을 시작한 옆 칸의 방문에서만 표시한다.
- **Markdown·텍스트 문서**는 원문에서 그린다. Markdown은 화면과 같은 파서와 렌더러를 제 파서·그리기 문맥으로 쓴다(`markdown/flow-apart.ts`, 변경 보기의 그린 비교와 같은 장치). 그래서 문서 화면의 줄·요소 수·제목을 건드리지 않는다. 수식을 그리고, 원고 트리의 그림과 그림으로 가는 링크는 주 칸 문서가 아니라 그 문서의 트리에서 `/api/asset`으로 받는다. 받지 못한 그림이 대체 글로 바뀌어도 주 칸의 읽는 자리는 건드리지 않는다. 문서 안 링크는 따라가지 않고 설명(`옆 칸에서는 문서 안 링크를 따라가지 않습니다`)으로 까닭을 말한다. 텍스트 문서는 원문 줄 그대로다. 한도는 Markdown 화면의 것이고(§한도와 원문 줄 보기), 넘거나 NUL이 있으면 원문 줄로 보인다. 서버가 크기로 거절하면(413) `이 문서는 너무 커서 옆 칸에 그리지 않습니다`를 쓴다.
- **주 칸과 섞이지 않는다.** 옆 칸의 원고 요소에는 `id`가 없다. 쪽 상자는 `.sp-pg`, 원문 단은 `.sp-md`다. 주 칸의 읽는 자리·제목·쪽 장치는 `id`와 `.pg`로 찾는다. 옆 칸은 주 칸의 상태(`DOC`·`META`·`MARKDOWN_VIEW`·문서별 meta 캐시·PDF.js 문서)를 바꾸지 않는다. 읽는 것은 처음 열 문서를 고를 때의 주 칸 문서와, 번역 짝의 `[짝 자리로]`가 짝 자리를 물을 때의 주 칸 문서·빌드·읽는 점뿐이다. 이 기기의 마지막 문서(주 칸)도 바꾸지 않는다. 변경사항을 보는 동안에는 옆 칸의 문서와 읽던 자리를 기억한다.
- **스크롤과 보던 자리.** 두 칸은 따로 스크롤한다(`overscroll-behavior: contain`). 옆 칸 본문(`#split-body`)은 `tabindex="0"`인 `region`이고 이름이 `옆 칸: <문서 이름>`이라, 초점이 있으면 ↑/↓·PgUp/PgDn·Space·Home/End가 옆 칸만 굴린다. 끝 여백은 주 칸과 같은 60vh라 마지막 쪽·줄도 칸 위까지 올라온다. 옆 칸은 이 여백을 안쪽 여백이 아닌 마지막 빈 상자(`::after`)로 두고, 위아래로 놓인 동안 주 칸도 그렇게 둔다. 스크롤 상자는 제 안쪽 여백보다 작아지지 않아, 60vh 여백이 낮은 칸을 제 격자 칸 밖으로 밀어 다른 칸을 덮기 때문이다. 옆 칸은 문서마다 보던 자리(쪽·비율, Markdown·텍스트는 원문 줄과 넘어간 px)를 주 칸과 다른 열쇠(`sessionStorage`의 `splitDocView`)에 둔다. 다른 문서를 골랐다가 돌아오면 그 자리다. 칸 폭이 바뀌면 PDF 문서는 그 쪽·비율에, 원문 문서는 그 줄에 다시 선다.
- **여닫기.** 열고 닫을 때 주 칸은 읽던 쪽·비율을 지킨다(목차를 여닫을 때와 같다). 닫으면 옆 칸의 자리를 남기고, 초점이 칸 안에 있었으면 `[나란히 보기]`(물러나 있으면 PDF 영역)로 간다.
- **자리 바꾸기 [⇄].** 두 칸 사이 구분선의 정중앙에 양쪽 패널 손잡이와 같은 테두리(`--border-strong`)를 두른 버튼(`#split-swap`)을 둔다. 화살표와 [나란히 보기] 아이콘의 구분선은 칸 배치를 따른다. 손잡이를 끌거나 버튼에서 크기 조절 방향으로 8px 이상 끌면 자리 교환 없이 비율을 바꾼다. 클릭하거나 탭하면 비율을 유지한 채 두 칸이 문서를 맞바꾸고, 각 칸은 상대가 보던 자리에 선다. 주 칸은 문서 전환(`switchDoc`)을 거치므로 초안·편집 카드는 제 문서에 남고 늦은 응답의 규칙(§여러 문서 전환)이 그대로다. 옆 칸은 주 칸이 새 문서를 그리는 순간 떠난 문서를 받는다. 이미 읽은 문서라 뒤에서 최신 meta를 받는 중이어도 그것을 기다리지 않는다. 전환이 일어나지 않으면 두 칸 모두 그대로이고, 주 칸이 옆 칸 문서에 대해 남겨 둔 자리도 그대로다(그사이 그 문서의 자리가 새로 남았으면 새 자리). 그 알림의 [다시 시도]는 자리 바꾸기를 다시 한다. 그사이 옆 칸이 바뀌었으면 주 칸만 그 문서로 간다. 전환을 기다리는 사이 옆 칸에서 다른 문서를 고르거나 옆 칸을 닫거나 주 칸에서 또 다른 문서로 옮기면 그 일이 남는다. 그렇게 옮긴 뒤에 누른 [⇄]는 앞의 응답을 기다리지 않고 지금 두 문서를 맞바꾼다. 아무것도 옮기지 않고 다시 누른 [⇄]는 아무 일도 하지 않는다. 주 칸이 넘기는 자리는 누른 순간의 자리다. Markdown 문서의 맨 위면 맨 위이고, 변경 보기가 원고를 가린 동안은 원고로 돌아올 때 설 자리다. 가려진 Markdown 문서는 그 자리의 줄 처음을 넘긴다. 가려진 동안에는 줄 안에서 넘어간 px를 잴 수 없기 때문이다. 옆 칸의 PDF 자리는 배율 없이 넘겨 주 칸이 제 폭에 맞춘다. 옆 칸이 그 문서를 아직 읽는 중이면 이 탭의 옆 칸에서 마지막으로 보던 자리를 넘긴다. 같은 문서를 둔 두 칸은 자리만 맞바꾼다. 변경 보기가 원고를 가린 동안은 옆 칸만 원고의 자리로 가고, 원고가 돌아올 자리는 그대로다.
- **놓는 모양.** 핀 패널이 원고를 덮는 폭에서는 두 칸이 모두 패널과 손잡이 앞에서 끝난다. 변경사항을 보는 동안에는 두 번째 문서와 구분선을 감추고 비교 화면이 그 자리를 쓴다. [원고]로 돌아오면 두 문서와 분할 비율이 복원된다. 문서 영역(`#pdf-body`에서 흐름 안에 선 목차와 그 손잡이를 뺀 폭)이 720px 이상이면 좌우(`body.split-row`), 아니면 위아래(`body.split-stack`)다. 위아래일 때 `#pdf-body`는 격자가 되어 목차가 왼쪽 열 전체, 주 칸이 위, 옆 칸이 아래다. 감싸는 요소를 새로 두지 않으므로 나란히 보기를 열지 않은 화면의 요소 구조와 크기는 그대로다. 휴대폰 390×844는 위아래이고, 핀 패널을 편 1024×768 태블릿(문서 영역 686px)과 673×841 펼친 폴드도 위아래다. 다시 배치는 `areaShared` 단계(§모듈 경계의 **틀의 이음매**)에서 두 칸을 세운 뒤 주 칸의 쪽을 남은 폭에 맞춘다. 휴대폰·태블릿의 아래 시트는 두 칸을 함께 덮는다.
- **손잡이.** 두 칸 사이의 6px 이음선(`#split-grip`, `role="separator"`, `aria-valuenow`는 옆 칸의 몫 %)이 옆 칸의 몫을 25–75%로 바꾼다. 손잡이 가장자리를 잡아도 포인터를 움직인 거리만큼만 이동한다. 끄는 동안 설명을 감춘다. 자리 바꾸기 양쪽에 장식 막대를 두지 않는다. 양쪽 구분선은 그대로 끌 수 있고 키보드 초점을 표시한다. 두 번 누르면 반반으로 돌아간다. 초점이 있으면 화살표 키가 5%씩 바꾼다. 좌우일 때 ←가, 위아래일 때 ↑가 옆 칸을 넓힌다. Home·End는 25%·75%다. 누르는 자리는 마우스 6px 양옆 9px씩, 터치는 이음선 가운데에 선 44px(`.hit`)다. 몫은 이 기기에 남는다(`pinPrefs.splitShare`).
- **주소.** 열린 동안 해시가 `#doc=<주 칸>&side=<옆 칸>`이라 새로고침과 공유한 링크가 같은 두 칸으로 열린다. `side`는 해시에 남은 값이 아니라 옆 칸이 지금 보이는 문서를 따른다. 그래서 주 칸 전환, 문서 안 링크가 만든 새 방문 기록, 시트·메뉴가 방문 기록으로 닫힐 때도 `side`가 맞고(`SplitPane.sideDoc`), 닫으면 빠진다. 해시가 바뀌면(손으로, 방문 기록으로) 주 칸이 전환하기 전에 그 옆 칸 문서를 먼저 열거나 고른다(`SplitPane.addressChanged`). 이미 읽은 문서로의 전환은 주소를 곧바로 쓰기 때문이다. 닫지는 않는다. 해시에 `doc`이나 `side`가 없거나 없는 문서를 가리키면 그 칸은 그대로이고, 해시가 지금 보이는 두 문서로 고쳐진다. 부팅 때 없는 문서를 가리키는 `side`는 해시에서 뺀다. 해시로 연 문서도 `pinPrefs.splitDoc`을 고친다.
- **다시 그리기.** 가벼운 폴링이 문서들의 빌드·원문 시각을 적으면(`SplitPane`, §모듈 경계의 **문서의 이음매**) 옆 칸 문서의 빌드나 원문이 칸에 보이는 것과 다를 때 다시 읽는다. 그리는 자리는 새 그림이 들어가는 순간의 자리라, 읽는 사이 굴린 자리가 남는다. Markdown·텍스트 문서는 주 칸처럼 줄 번호가 아니라 글을 따라간다(`lineOfPlace`, §그리기). 같은 판을 읽는 중이면 다시 시작하지 않는다. 크기로 거절된 문서와 그린 쪽이 없던 빌드는 판이 바뀌면 다시 읽고, 읽지 못한 문서는 다음 폴링에 다시 읽는다. 받지 못한 쪽 그림도 판이 그대로여도 다음 폴링에 다시 받는다. 알림이 칸을 차지한 뒤 다시 그리면 그 전에 보던 자리(`splitDocView`)에 선다. 자리 바꾸기가 넘긴 자리도 문서를 여는 순간 거기 남으므로, 첫 읽기가 실패해도 그 자리다. 알림이 칸을 차지한 동안에는 칸에서 자리를 읽지 않는다(`currentSideSpot`). 쪽이 없는 칸을 읽으면 1쪽이 되어, 다시 그리기와 닫기·전환이 그것을 보던 자리로 삼기 때문이다. 새 그림이 준비될 때까지 옛 그림이 남아 깜박이지 않는다. 변경 보기가 칸을 가린 동안에는 칸에서 폭도 자리도 잴 수 없다. 그래서 보던 자리는 가려질 때의 것이고, 그사이 그린 쪽은 칸이 다시 보일 때 폭과 자리를 맞춘다(`standSidePages`). 늦게 온 응답은 그 요청을 시작한 옆 칸 방문(문서와 순번)이 지금 것일 때만 칸을 바꾼다. 주 칸의 방문 번호(`SWITCHSEQ`)와 따로 센다. 읽지 못하면 `이 문서를 읽지 못했습니다. 연결을 확인해 주세요`를 쓴다.
- **번역 짝.** 옆 칸 자체는 어떤 두 문서든 받는다. 짝에 닿는 일은 `split/flow-pair.ts`가 맡고, 짝 자리는 주 칸과 같은 요청(`GET /api/pair-place`)으로 묻는다([ADR-0066](../adr/0066-side-by-side-read-only-pane.md)).
  - 옆 칸이 주 칸 문서의 연결된 짝을 쪽으로 보이는 동안 머리에 `[짝 자리로]`(`#split-pair`, Lucide `link`)가 선다. 연결이 꺼진 짝이나 짝이 아닌 문서를 보이는 동안에는 없다. 도움말은 `주 칸에서 읽던 문단의 짝 자리로 옆 칸만 옮깁니다`다.
  - 누르면 주 칸의 읽는 점(§번역 짝)으로 짝 자리를 물어 옆 칸만 그리로 옮긴다. 그 자리는 옆 칸 높이의 3분의 1 아래에 서고 옆 칸의 쪽 위에서 깜빡이며(`flashPairBoxes`의 옆 칸 쪽 찾기), 옆 칸의 보던 자리(`splitDocView`)로 남아 다시 그리기와 닫기가 지킨다. 주 칸의 문서·meta·스크롤·보던 자리는 건드리지 않는다.
  - 사람이 직접 누른 것이라 탭 전환의 250ms 제한은 없다. 대신 물은 동안의 옆 칸 방문(문서와 순번: 다른 문서 고르기, 닫기, 새 빌드의 다시 그리기가 새 방문이다)과 주 칸 방문(문서와 `SWITCHSEQ`)이 그대로이고, 연결이 아직 켜져 있고, 옆 칸이 보이는 빌드에서 잰 자리일 때만 옮긴다. 자리를 주지 못한 답은 옆 칸을 그대로 두고 까닭을 상태 줄에 말한다(`arrivalNote`). 실패한 요청은 말없이 지나간다. 답을 기다리는 동안 다시 누르면 묻지 않는다. 어느 칸이든 새 방문이 되면 그 답은 버려지므로, 그 뒤의 누름은 새로 묻는다.
  - 단추는 답을 기다리는 동안 `aria-busy`이고, 연결이 끊긴 동안 `aria-disabled`다.

확인은 [`test_viewer_split.py`](../../src/limn/viewer/tests/test_viewer_split.py)(열고 닫기와 주 칸의 자리, 쪽·확대·좁은 머리와 휴대폰·폴드 머리의 온전한 문서 이름, 원문과 그림 링크, 따로 스크롤과 보던 자리, 자리 바꾸기와 전환이 실패하거나 늦을 때, 변경 보기 중의 자리 바꾸기, 다시 그리기와 그 사이의 스크롤·거절·실패, 주소와 방문 기록으로 닫히는 메뉴, 손잡이 키와 기기 기억, 놓는 모양과 위아래 칸의 누르는 자리·끝 여백, 탐색 줄에서 먼저 물러나기, 영어 화면. 열고 닫기와 쪽은 Firefox에서도 돈다)와 [`test_viewer_split_rules.py`](../../src/limn/viewer/tests/test_viewer_split_rules.py)(놓는 모양·처음 문서·위쪽 자리·몫·해시의 순수 규칙)다.

## 번역 짝

한 논문의 두 언어판처럼 서로 번역인 LaTeX 문서 둘을 서버에 짝으로 선언하면([api.md](api.md) §번역 짝 문서, [ADR-0067](../adr/0067-translation-pair-documents.md)) 뷰어는 연결 스위치, 같은 문단으로 가는 탭 전환, 핀 카드의 [짝 자리 보기], 원문이 앞선 문단 구획을 더한다. 나란히 보기의 옆 칸은 짝 문서로 열리고 `[짝 자리로]`로 옆 칸만 짝 자리에 옮긴다(§나란히 보기의 **번역 짝**). 짝 자리와 목록은 서버가 원고의 구조로 계산하고, 뷰어는 그 답을 그리기만 한다. 짝을 선언하지 않은 인스턴스는 짝 경로를 부르지 않고 화면도 그대로다. 정본은 `js/documents/`의 `*-pair*.ts`, `js/pdf/view-pair-place.ts`, `js/split/flow-pair.ts`다.

**값을 읽는 때.** 문서 항목의 `pair`(짝 문서와 역할, 연결과 그것을 누가 언제 바꿨는지, 원문이 앞선 문단 목록의 상태와 수, `pair_rev`)는 `/api/docs`·`/api/meta`와 가벼운 폴링이 싣는다. 폴링이 실은 `pair_rev`가 지금 것과 다르면 핀을 다시 읽고(핀의 짝 자리가 바뀌었을 수 있다), 기억한 짝 자리를 잊고, 스위치·목록 구획·짝 자리가 있는 핀 카드를 다시 그리며 목록을 처음부터 다시 읽는다. 그래서 다른 사람이 연결을 바꾸거나 원고가 바뀐 것은 다음 폴링에 보인다. 연결이 끊기거나 돌아올 때도 같은 것을 다시 그린다.

**연결 스위치.** 지금 문서가 짝에 들면 연결 스위치(`data-act="pair-link"`, `aria-pressed`) 하나가 선다. 켜지면 Lucide `link`와 `연결 켜짐`, 꺼지면 `unlink`와 `연결 꺼짐`이라 색에 기대지 않고 아이콘과 글로 읽힌다. 이름은 `번역 짝 연결`이다. 도움말은 누가 언제 바꿨는지(`{이름}님이 {시각}에 켰습니다`), 처음부터 켜져 있는지, 연결 상태 파일을 읽지 못해 꺼진 것으로 보는지를 말한다.

- 자리는 한 번에 한 곳이다. 탐색 줄의 문서 링크 줄에서는 원문 링크 옆이다. 원문과 번역문 링크가 나란히 보이면 그 사이에, 아니면 원문 링크 바로 뒤에 선다. 줄을 맞출 때(`docFit`) 스위치 폭을 원문 링크의 폭에 넣어 센다. 원문 링크가 `[+N ▾]`로 접히거나 줄이 고르개가 되면 줄에서 빠지고 문서 목록 팝오버의 줄들 위에 선다. 휴대폰에서는 이동 시트의 문서 목록 위다.
- 누르면 `POST /api/pair-link`로 연결을 반대로 바꾸고 답을 그린다. 답의 연결·바꾼 사람과 때·목록 상태·`pair_rev`는 짝의 두 문서 항목에 함께 쓴다. 그래서 다음 폴링 전에 짝 문서로 바꿔도 새 값이 보인다. 그 폴링은 새 `pair_rev`를 이미 들고 있어 바뀐 것을 보지 못하므로, 스위치의 답이 남긴 표시(`PAIR_PINS_STALE`)를 보고 핀을 다시 읽는다. 연결이 바뀌면 핀의 짝 자리도 바뀌기 때문이다. 답을 기다리는 동안 다시 누른 것은 보내지 않는다. 403·503은 아무것도 바꾸지 않았으므로 상태 줄이 까닭을 말하고 스위치는 그대로다. 500 `pins_md_not_written`은 연결은 바뀐 것이라, 그 사실을 알리고 짝을 다시 읽어 새 값을 그린다.
- 보기 권한과 연결이 끊긴 탭에서는 보이되 누를 수 없다(`aria-disabled`). 보기 권한의 도움말에는 `보기 권한은 바꿀 수 없습니다`가 붙는다. 보기 권한에서는 끝내 누를 수 없으므로 꺼 둔 단추처럼 흐리게(불투명도 .65) 그린다. 연결이 끊긴 탭의 스위치는 잠시 붙잡힌 조작이라 모양을 그대로 둔다(§뜻과 모양).
- 다시 그려도 같은 요소에 바뀐 것만 쓴다. 초점을 가진 스위치는 초점을 지킨다.

**같은 문단으로 전환.** 연결이 켜진 짝의 한 문서에서 짝 문서로 사용자가 탭을 바꾸면 읽던 문단의 짝 문단에 선다(`switchDocByTab`). 사용자의 탭 전환은 문서 링크, 문서 목록 팝오버, 이동 시트의 문서, 문서 고르개, Ctrl+PgUp/PgDn, Alt+숫자다(`DocumentNavigation.openTab`). 핀으로 가기, 알림 링크, [⇄], 주소와 방문 기록, 문서 안 링크는 이 규칙 없이 `switchDoc` 그대로다.

- **읽는 점.** 높이는 핀 패널·시트가 덮지 않는 PDF 영역(`popoverFreeArea`)의 위에서 그 높이의 3분의 1(`PAIR_TIMING.pointDepth`)이다. 쪽은 그 높이에서 영역의 가로 가운데 아래에 있는 쪽이다. 그 쪽의 번호와 쪽 안의 비율, 화면 빌드로 짝 자리를 묻는다(`GET /api/pair-place`의 점 요청). 그 점에 보이는 쪽이 없거나(변경 보기가 쪽을 가린 동안 포함) 화면이 빌드를 보이지 않으면(원문에서 그린 문서) 묻지 않는다. 연결이 꺼졌거나 끊긴 동안에도 묻지 않는다.
  - 가로는 사람이 주 칸의 쪽에서 마지막으로 가리킨 자리다(`pdf/input-pair-point.ts`). 마우스는 쪽 위의 마지막 움직임이다. 손가락·펜은 마지막 탭으로, 누른 자리에서 10px 안에서 뗀 것만 친다. 끌기, 브라우저가 가져간 누르기(스크롤), 둘째 손가락이 더해진 몸짓(뷰어가 직접 처리하는 확대)의 손가락은 치지 않는다. 그 종류의 첫 포인터(`isPrimary`)만 탭이 될 수 있어서다. 펜은 제 종류의 첫 포인터라, 손가락을 댄 채 펜으로 누른 탭도 친다. 기록하는 것은 누른 포인터 하나뿐이고 새로 누를 때마다 바뀐다. 그래서 떼는 이벤트를 놓쳐도 다음 탭을 막지 않는다. 초점이 쪽 안의 요소에 가면 그 요소의 가로 가운데다. 자리는 쪽 폭에 대한 비율로 남아 확대·쪽·문서가 바뀌어도 그대로이고, 옆 칸의 쪽은 치지 않는다. 2단 원고에서는 읽고 있는 단에 서야 그 단 문단의 짝을 물을 수 있다. 가운데에 두면 늘 왼쪽 단이나 두 단 사이를 묻기 때문이다.
  - 아직 아무것도 가리키지 않았거나(키보드만 쓴 경우), 그 자리가 확대·스크롤로 PDF 영역 밖에 있으면 영역의 가로 가운데다.
  - 가리킨 자리로 물었는데 그 높이의 그 단에 글이 없으면(`level: none`, `no_text_here`) 영역의 가로 가운데로 한 번 더 묻는다(`askPlaceAtPoint`). 오른쪽 단이 끝난 쪽 아래처럼 빈 자리를 가리킨 채 전환해도 가운데로 물을 때의 답을 받는다. 그 밖의 답(자리, 다른 까닭의 `none`)은 그대로 쓴다. 미리 묻기의 기억은 가리킨 자리로 센다.
  - 옆 칸의 `[짝 자리로]`도 같은 읽는 점으로 묻는다.
- **기다리지 않는다.** 전환은 늘 즉각적이다(§여러 문서 전환). 기억한 답이 없으면 그 문서의 보던 자리를 `switchDoc`과 똑같이 먼저 그리고, 그때 묻는다. 답은 다음을 모두 채울 때만 화면을 옮긴다(`landingHolds`). 나머지 답은 버린다.
  - 전환한 때부터 250ms(`PAIR_TIMING.waitMs`) 안에 왔다.
  - 같은 방문이다(`SWITCHSEQ`·`NAVGEN`).
  - 전환을 시작한 뒤로 사람의 휠·누르기·터치·키가 없었다(`PAIR_TOUCHES`). meta를 읽는 동안의 입력도 친다. 쪽이 스스로 움직인 스크롤은 치지 않는다.
  - 화면 빌드에서 잰 자리다.
  - 연결이 아직 켜져 있다.

  meta를 아직 읽는 문서라 그리기 전에 온 답은 그리는 순간에 놓인다.
- **미리 묻기.** 짝 문서의 링크에 포인터가 오거나 초점이 가면 그때의 읽는 점으로 미리 묻는다. 답은 하나만 기억하고(`PAIR_MEMO`), 같은 쪽·비율(소수 셋째 자리까지)·빌드·`pair_rev`로 물을 때만 쓴다. 기억한 답이 자리를 주면 전환의 첫 그리기가 바로 짝 자리다. 같은 물음이 나가 있으면 새로 묻지 않고 그 답을 기다린다. `pair_rev`가 바뀌거나 연결을 바꾸면 기억을 지운다.
- **서는 자리와 깜빡임.** 짝 블록의 첫 줄은 떠난 블록의 첫 줄이 서 있던 높이에 선다(`arrivalDepth`). 떠난 블록을 읽는 점의 쪽·빌드에서 잰 것이 아니면 읽는 점의 높이에 선다. 한쪽의 자리는 답의 `page`·`y`, 곧 첫 범위의 첫 줄이 찍힌 자리다. 다만 범위가 하나뿐이고 그 상자가 그 쪽에 하나도 없으면, 곧 조판이 다른 쪽으로 옮긴 떠 있는 그림·표이면, 첫 상자의 쪽과 윗변이 자리다(`placeOnPage`). 첫 줄의 기록은 원고에 쓴 쪽에 남기 때문이다. 범위가 여럿이면 다른 쪽의 상자가 뒤 범위의 것일 수 있어(표시 줄 수를 넘는 첫 범위는 상자를 주지 않는다) 답의 자리 그대로다. 그 쪽에 상자가 하나라도 있어도 그대로다. 다음 단으로 이어지는 문단은 첫 줄보다 위에 상자가 설 수 있다. 서버가 떠 있는 환경으로 아는 그림·표는 답의 `page`·`y` 부터 그 상자의 윗변이라([api.md](api.md) §짝 자리), 같은 쪽 안에서 옮겨진 그림도, 범위가 여럿인 답의 첫 그림도 제 상자에 선다.
- **들어가면 통째로 보인다.** 자리에서 시작하는 상자가 하나뿐이고 PDF 영역의 빈 곳(`popoverFreeArea`, 위아래 8px을 뺀 높이)에 들어가면, 위나 아래가 잘리지 않을 만큼만 높이를 옮긴다(`placeHeight`·`wholeDepth`). 그림은 캡션을 읽다가 바꾸는 일이 많고 그때 떠난 그림의 윗변은 화면 위에 있어, 같은 높이에 놓으면 도착한 그림도 잘린다. 답은 상자가 그림의 것인지 문단의 것인지 말하지 않으므로 문단에도 같은 규칙을 쓴다. 문단은 PDF 영역의 1/3보다 길 때만 높이가 달라진다. 들어가지 않는 상자와 여러 조각인 상자는 떠난 블록의 높이에 그대로 선다. 옆 칸도 자기 높이로 같은 규칙을 쓴다.
- **길마다 같은 규칙이다.** 핀 카드의 [짝 자리 보기], 원문이 앞선 문단의 행, 옆 칸의 `[짝 자리로]`도 같은 규칙으로 자리를 잡는다. 그리기와 함께 온 답은 그 자리에 바로 서고, 늦게 온 답은 미끄러져 간다. 쪽 이동처럼 도착을 지켜봐, 다른 데서 멈추면 남은 길을 마저 간다. 짝 자리의 상자(`to.boxes`)는 작성 상자와 같은 깜빡임(`.sel.flash`)으로 빛나고, 끝나거나 다음 누르기에 사라진다. 이 상자는 선택이 아니다. 움직임 줄이기에서는 깜빡이지 않고 같은 시간 머물다 사라진다.
- **안내.** 짝을 블록이 아니라 구간·절로만 찾았으면 상태 줄에 `짝 문단을 가리지 못해 구간 첫머리로 왔습니다`(절이면 `절 첫머리로`)를 잠깐 쓴다. 자리를 주지 못한 답(`level: none`)과 짝 쪽이 빌드에 없는 답은 보던 자리에 머문 채 까닭을 말한다(`연결이 꺼져 있어 기억한 자리로 왔습니다`, `빌드가 바뀌어 짝 자리를 찾지 못했습니다`, `짝 문서에 빌드가 없어 기억한 자리로 왔습니다` 등, `arrivalNote`). 다음 도착의 안내가 앞의 것을 대신한다.

**핀 카드의 [짝 자리 보기].** 서버가 짝 자리(`pair`)를 실은 핀의 카드에 Lucide `link` 아이콘 단추(`.b-pair`)가 선다. 이름은 `짝 자리 보기`, 도움말은 `{문서 이름} 문서에서 이 핀의 짝 자리를 잠깐 표시합니다`다. 넓은 카드에서는 [보기] 뒤, compact 카드에서는 [답글] 뒤다. 글 없이 아이콘만 두는 것은 다섯 글자가 넓은 줄의 같은 칸에서 세 줄이 되고, compact 카드에서는 [답글]·[완료]를 두 줄로 밀기 때문이다.

- 누르면 그 핀의 줄 범위로 짝 자리를 묻는다(줄 요청). 기다리는 동안 단추가 `aria-busy`다. 같은 문서·파일·줄 범위의 물음이 나가 있으면 다시 묻지 않고, 그 답을 이 누름의 답으로 받는다. 목록을 다시 그려 단추가 새로 생겨도 같다.
- 답이 오면 짝 문서로 바꿔(이미 짝 문서면 그대로) 그 자리를 읽는 점의 높이에 놓고 깜빡인다. 이미 짝 문서인데 변경 보기가 열려 있으면 전환처럼 원고로 돌아온다. 좁은 화면에서는 목록을 열어 두고 시트 위쪽에 짝 자리를 보인다. 자리를 주지 못한 답도 짝 문서를 보이며 까닭을 말한다.
- 다른 누르기(다른 카드의 [짝 자리 보기], 원문이 앞선 문단 행의 단추)·전환·방문 기록 이동 뒤에 온 답은 아무것도 하지 않는다.
- 연결이 끊긴 동안은 `aria-disabled`라 Tab 차례와 도움말이 남는다. 연결이 꺼진 짝의 핀에는 서버가 짝 자리를 싣지 않으므로 단추가 없다.

**원문이 앞선 문단.** 번역문의 그 자리가 마지막으로 바뀐 뒤로 원문이 바뀐 문단의 목록이다(`GET /api/pair`의 `lag`). 연결이 켜진 짝의 두 문서 모두에서, 목록의 검토 대기와 완료 사이에 구획(`#sec-lag`)으로 선다.

- 머리는 다른 구획과 같은 접기 버튼이고, 이름 옆에 수가 붙는다. 서버가 목록을 계산하는 중이면 수 대신 `계산 중`, 계산할 수 없으면 `확인 불가(git 이력을 읽지 못함)`처럼 까닭을 쓴다. 준비됐는데 행이 없거나 연결이 꺼졌으면 구획째 없다. 목록은 후보라서 빈 목록이 두 원고가 같다는 뜻이 아니므로, `0`을 보이지 않는다.
- 행은 서버의 차례대로 서고, 원문 쪽으로 가는 단추와 [짝 자리 보기]로 이뤄진다. 앞 단추에는 원문의 제목(첫 낱말들, 없으면 `main.tex 41–48줄`·`main.tex 41줄 뒤`처럼 원문이 선 자리)이 들고, 그 아래 까닭 배지(`원문 바뀜`·`번역 없음`·`원문에서 지워짐`·`가리지 못함`), 번역문 쪽이 마지막으로 커밋된 날(아직 커밋하지 않았으면 `커밋 전`), 구간·절이면 그 말이 붙는다.
- 제목의 첫 낱말들은 서버가 준 원문 첫머리(`lag[].source.head`, `.tex`에 적힌 그대로)를 읽는 글로 바꾼 것이다(`documents/rules-pair-head.ts` `readableHead`, 순수 함수). 사람이 문단을 알아보는 데 LaTeX 명령은 방해가 되기 때문이다. 링크의 주소와 글자색의 이름(`\textcolor{red}{…}`, `\color{red}`)도 찍히는 글이 아니어서 빠진다. API의 `head`는 원문 그대로다.
  - `\%`·`\&`·`\_` 같은 이스케이프는 그 글자로, `~`와 `\,` 같은 간격 명령은 띄어쓰기로, `--`·`---`는 대시로 바꾼다.
  - 참조(`\ref`·`\cref` 등)는 라벨 키를 그대로 보인다(`그림 fig:pipeline`). `\eqref`는 괄호 안에 둔다(`(eq:loss)`). 인용(`\cite`·`\citep`·`\textcite` 등)은 키를 대괄호로 묶는다(`[iea2023]`). 여러 행에서 어느 그림·문헌인지 가를 수 있게 키를 남긴다.
  - 낱말을 감싼 명령(`\emph{…}`·`\section{…}`)은 그 낱말만, 링크(`\href`)는 주소를 빼고 글만 보인다. 문단을 알아보게 하지 않는 명령(`\label`·`\begin`·`\includegraphics`·인자 없는 명령)은 뺀다. 이때 그 명령의 인자 하나만 빼고, 뒤에 이어진 묶음은 문단의 글로 남긴다. 그리스 문자, `\ldots`, `\in` 같은 수식 기호는 그 글자로 바꾼다. `\times`만은 `x`로 적는다. `×`는 화면에 쓰지 않는 글리프(§아이콘)이기 때문이다. 명령과 인자 사이의 공백은 TeX처럼 건너뛴다(`\citep {a}`). 첫머리는 원문의 줄을 공백으로 이어 붙인 것이라, 줄이 바뀌는 자리에 이런 공백이 생긴다. 대괄호 선택 인자는 그것을 받는 명령(참조·인용, 뺄 명령, 링크, 장·절 제목, `\caption`, `\item`, `\footnote`, 바로 붙은 `\\[…]`)에서만 뺀다. 다른 명령 뒤의 대괄호(`$x \in [0,1)$`)는 닫히지 않았어도 문단의 글이다.
  - 첫머리는 글자 수로 잘린 것이라 끝의 명령이 잘려 있을 수 있다. 잘린 명령은 빼고, 닫히지 않은 묶음 안의 낱말은 남긴다. 명령만 있어 남는 글이 없으면 원문이 선 자리로 제목을 단다.
- 원문 단추는 원문 문서의 그 자리로, [짝 자리 보기]는 번역문 문서의 짝 자리로 간다. 그 문서로 바꿔 읽는 점의 높이에 놓고, 범위가 있는 쪽이면 깜빡인다. 목록이 쪽을 덮는 화면(가장 높게 편 시트, 겹쳐 뜬 패널)에서는 핀을 누를 때처럼 목록이 자리를 내주어 그 문단이 가려지지 않는다. 범위 없이 줄 하나 뒤·앞에 선 쪽(번역이 없는 문단 등)은 그 이웃 블록을 가리키므로 깜빡이지 않는다. 자리가 화면 빌드에 없으면 그 문서로 가서 까닭을 말한다. 지금 문서에 놓을 때 변경 보기가 열려 있으면 원고로 돌아온다. 핀 카드와 같이, 다른 누르기·전환·방문 기록 이동 뒤에 온 답은 버린다.
- 행은 200개씩 읽고(`offset`·`limit`), 남은 것은 [더 읽기]가 더한다. 마지막 쪽을 읽어 [더 읽기]가 사라질 때 초점이 거기 있었으면 새로 더한 첫 행으로 간다. 한 목록이 짝의 두 문서에 함께 쓰여, 둘 사이를 오가도 다시 읽지 않는다. 목록은 한 번에 하나만 두므로, 다른 짝의 문서에 갔다가 돌아오면 그 짝을 위해 나간 읽기의 답은 버린다. `pair_rev`가 바뀌면 처음부터 다시 읽되, 새 행이 올 때까지 앞의 행이 남는다. 읽는 사이 목록이 바뀐 쪽은 버리고 처음부터 다시 읽는다. 들고 있는 목록이 지금 짝의 지금 `pair_rev` 것이 아니면(첫 읽기가 답을 받지 못했으면) 가벼운 폴링마다 처음부터 다시 읽는다(`retryLag`). 목록이 지금 것이거나 읽기가 나가 있으면 묻지 않는다.
- 처음에는 펼쳐 있고, 접힘은 이 창에만 기억한다. 접힌 머리도 수를 그대로 보이고 `새 N`을 달지 않는다. 이 목록은 새 소식이 아니다.
- 연결이 끊긴 동안 읽은 행은 남지만 누를 수 없다. 누를 때마다 서버에 묻기 때문이다.

확인은 [`test_viewer_pair.py`](../../src/limn/viewer/tests/test_viewer_pair.py)(폴링이 실은 짝과 `pair_rev`, 스위치의 자리·상태·도움말·권한·끊김·거절, 읽는 점(마우스·탭·초점이 가리킨 자리, PDF 영역 밖이면 가운데)과 짝 자리의 깜빡임, 같은 문단으로 전환의 250ms·방문·빌드·입력 규칙과 미리 묻기, 핀 카드의 [짝 자리 보기], 옆 칸의 `[짝 자리로]`와 좁은 머리, 원문이 앞선 문단 구획)와 [`test_viewer_pair_rules.py`](../../src/limn/viewer/tests/test_viewer_pair_rules.py)(답을 받을지, 빈 단에서 가운데로 다시 묻기, 도착 안내, 목록 머리와 행의 글, 원문 첫머리를 읽는 글로 바꾸기, 스위치 도움말의 순수 규칙)다.

## 본문 검색

PDF 쪽은 캔버스나 쪽 그림으로 보이므로 뷰어가 PDF의 글자를 직접 찾는다. Markdown과 텍스트 문서는 브라우저가 글자를 그리므로 브라우저의 찾기(⌘F·Ctrl+F)를 쓴다(§Markdown 화면). 검색은 브라우저에서 PDF.js의 `getTextContent()`로 PDF의 글자를 읽는다. 주 칸은 화면을 위해 열어 둔 PDF를 쓰고, 옆 칸은 검색어가 있을 때 같은 화면 빌드의 PDF를 연다(§나란히 보기). 찾는 대상은 PDF에 내장된 본문 글자다. 주 칸의 코드는 [`js/pdf/flow.ts`](../../src/limn/viewer/js/pdf/flow.ts)와 [`css/search.css`](../../src/limn/viewer/css/search.css)에 있다.

### 찾는 규칙

질의와 본문을 같은 함수(`searchFold`)로 바꾼 뒤 견준다. 그래서 양쪽이 늘 같은 규칙을 따른다.

- 대소문자를 가리지 않는다. 공백이 이어지면 하나로 보고, 질의 양 끝의 공백은 뺀다.
- 유니코드를 NFKC로 맞춘다. 자모로 풀려 저장된 한글과 조합된 한글, 결합 부호가 따로 붙은 글자와 합쳐진 글자(`é`), `ﬁ` 같은 합자와 전각 글자가 사람이 치는 글자와 같아진다.
- 둥근 따옴표는 곧은 따옴표로, 줄표와 빼기 기호는 `-`로 본다. 원고의 PDF는 조판된 따옴표와 줄표를 쓰는데 사람은 자판의 글자를 치기 때문이다. 연한 하이픈(U+00AD)과 폭 없는 글자는 뺀다.
- **줄은 한 쪽 안에서 이어 읽는다.** PDF.js가 돌려주는 글자 조각 가운데 줄 끝 표시(`hasEOL`)까지가 한 줄이다(`searchLines`). 글꼴이 바뀌어 조각이 나뉘어도 한 줄이다. pdfLaTeX의 한글은 글자마다 다른 하위 글꼴이라 한 자가 한 조각이므로, 조각 단위로 찾으면 한글 낱말을 하나도 찾지 못한다. 다만 한 줄 안에서 글자 크기보다 넓은 틈을 건너뛰면(표의 칸, 가운데 맞춘 행, `\hfill`, TeX가 늘인 줄) 거기서 조각으로 나뉘고, 조각은 서로도 다른 줄과도 잇지 않는다. 조각이 시작한 자리보다 앞에서 끝나는 글자로 되돌아가도 거기서 나뉜다. 나누지 않으면 조각의 글이 왼쪽에서 오른쪽으로 이어지지 않아, 드래그가 그 줄의 글을 따라가지 못하고 영역으로만 고른다. 여백의 줄 번호는 틈이 얼마든 늘 제 조각이고, 줄의 조각 수에 들지 않는다(아래 줄 번호 항목). 오른쪽에서 왼쪽으로 쓰는 글(히브리어, 아랍어)이 든 줄은 글자 크기보다 넓게 되돌아갈 때만 나눈다. LuaLaTeX는 그런 글을 오른쪽부터 왼쪽으로 적고 낱말 하나도 여러 조각으로 쓰므로, 되돌아갈 때마다 나누면 낱말이 잘려 검색되지 않는다. 한 쪽의 줄은 차례대로 이어 한 흐름이 되고, 줄과 줄 사이에는 둘이 어떻게 만나는지가 표시된다(`searchFlow`, `searchJoin`).
- **여백의 줄 번호는 본문 흐름에서 뺀다**(`searchNumbers`). `lineno` 패키지는 줄의 번호를 그 줄의 글 바로 뒤에 적고 왼쪽이나 오른쪽 여백에 놓는다. 흐름에 두면 줄마다 번호가 끼어 줄 끝을 넘는 말을 하나도 찾지 못한다. 그래서 줄은 번호를 건너 다음 줄의 글과 만나고, 번호는 그 쪽의 글이 끝난 뒤에 하나씩 떨어져 선다. 번호를 치면 그 번호도 찾고, 결과를 넘기는 순서에서는 제 줄의 자리에 온다. 번호와 글을 이어서 친 질의(`record 12`)는 찾지 않는다. 숫자만으로는 표의 칸이나 목차의 쪽 번호와 가릴 수 없으므로 다음을 모두 갖춘 숫자만 줄 번호로 본다.
  - 숫자로만 되어 있고, 그 줄에서 마지막에 적혔고, 글과 같은 기준선에서 글의 왼쪽이나 오른쪽 바깥에 선다.
  - 왼쪽에서 오른쪽으로 쓰는 글의 왼쪽이면 그 순서만으로 충분하다. 글은 그렇게 적히지 않는다. 글이 나아가는 쪽(오른쪽, 히브리어·아랍어 줄에서는 왼쪽)이면 글보다 작은 글자이고 글자 크기의 반 넘게 떨어져 있어야 한다. 표의 마지막 칸과 목차의 쪽 번호는 글과 같은 크기이고, 각주 표시는 글에 붙는다.
  - 오른쪽 끝을 맞춰(1pt) 세로로 늘어서고, 아래로 가며 커지는 폭이 절반 넘게 같다(줄마다든 다섯 줄마다든). 셋 이상이어야 한다. 글의 왼쪽에서는 둘도 받고, 글보다 작은 글자면 하나도 받는다.
  - 가장 긴 줄에서 글자 크기의 4배 안에 서고, 번호가 선 띠를 지나 그 단으로 들어가는 줄이 번호가 세는 줄보다 적다. 단 안의 숫자는 위아래의 본문이 그 띠를 지난다. 옆 단의 줄은 띠 안에서 끝나도 된다. LaTeX의 기본 단 간격이 번호와 글의 거리보다 넓지 않아 오른쪽 단의 번호가 왼쪽 단의 줄 끝에 겹치기 때문이다.
- **질의는 한 문단 안에서 이어지는 두 줄 사이만 넘는다.** 넘지 말아야 할 줄을 넘으면 질의가 없는 글에 하이라이트가 뜬다. 찾을 것을 놓치는 것보다 그쪽이 더 나쁘다. 그래서 두 줄이 줄바꿈한 한 문단의 앞뒤 줄로 보일 때만 잇고, 나머지는 모두 잇지 않는다(`searchJoin`의 HARD). 잇는 조건은 다음과 같다.
  - 두 줄 모두 한 조각이고(위의 넓은 틈도 되돌아간 자리도 없다), 같은 방향, 같은 글자 크기다.
  - 앞 줄은 단의 오른쪽 변까지 닿는다. 단의 변은 그 줄이 속한 덩이의 가장 왼쪽과 가장 오른쪽이고(`searchEdges`, 아래 덩이 항목), 단보다 넓은 줄이 붙은 덩이에서는 단의 너비다(아래 넓은 줄 항목). 닿는다는 것은 3pt(`SEARCH_EDGE_POINTS`) 안이다.
  - 두 줄은 단의 왼쪽 변(3pt 안)이나 들여쓰기(글자 크기의 0.9–2.5배 안쪽)에서 시작한다. PDF에서 좌표와 글자 크기는 따로 반올림되므로 들여쓰기와 줄 간격의 상한·하한에서 0.01pt까지 오차를 허용한다. 문단의 들여쓴 첫 줄과, 목록의 줄이 서는 자리를 함께 받는다. LaTeX 표준 클래스의 `\leftmargini`가 2.5em이라 내어쓴 목록 항목의 둘째 줄이 글자 크기의 2.5배 안쪽에 선다. 본문에서 떨어진 `itemize` 목록은 점이 덩이의 왼쪽 변이고, 둘째 줄은 점과 `\labelsep`만큼 안쪽에 선다. 그 폭이 10pt 문서에서는 글자 크기의 1배, 12pt에서는 0.98배라 아래쪽 한계를 0.9배로 둔다. 사람은 그 줄을 항목의 첫 줄에서 이어 읽는다.
  - 다음 줄은 바로 아래, 그 글꼴의 줄 간격 하나만큼(글자 크기의 1–1.5배) 내려가 있다. 더 넓은 간격은 그 단이 그렇게 조판됐음을 쪽이 보여 줄 때만 줄 간격으로 본다(아래 넓은 줄 간격 항목).

  그래서 제목, 가운데 맞춘 줄과 짧은 줄(문단의 마지막 줄), 표의 행, `\hfill` 줄, 수식, 그림 설명, 다른 단, 본문의 줄 간격보다 벌린 줄은 잇지 않는다. 이전 규칙(다음 줄이 아래에 있고 쪽의 줄 간격 1.5배 안이며 가로로 겹치면 잇고, 위아래 행과 칸이 맞으면 표로 본다)은 검토 세 번에서 매번 새 배치에 틀렸다. 가운데 맞춘 표(`gauge harbour`, `bay delta`), 제목과 목록이 쪽의 줄 간격을 부풀려 수식이나 제목이 다음 줄과 이어진 경우(`shown in h`), `\hfill` 줄(`2010 pier road`)이다. 위·아래·가로는 글줄의 방향으로 잰다. 그래서 옆으로 놓인 쪽(가로 쪽, 돌린 표)의 문단도 바로 선 쪽처럼 잇는다.
- **넓은 줄 간격은 쪽이 보여 줄 때만 줄 간격이다**(`searchWide`). 심사용으로 두 배 간격을 준 원고나 한글·워드 문서(흔히 160% 이상)는 문단의 모든 줄이 글자 크기의 1.5배보다 멀리 선다. 간격만으로는 제목과 본문, 목록의 항목, 표의 행과 가릴 수 없다. 그래서 잇달아 나오며 시작과 끝이 모두 맞는(3pt) 두 줄, 곧 꽉 찬 두 줄이 같은 간격(글자 크기의 0.02배 안)과 같은 오른쪽 변으로 두 번 이상 나온 단만 그 간격으로 조판된 단으로 본다. 한 문단에서 꽉 찬 줄이 셋 이어지면 드러난다. 두 줄은 글자 크기의 10배보다 길고 간격은 3배까지다(`SEARCH_PITCH`).
  - 그 단에서 앞 줄이 그 오른쪽 변에 닿고, 다음 줄이 그 변을 넘지 않고, 두 줄이 시작하는 자리가 글자 크기의 2.5배 안에서 어긋나면 잇는다. 덩이의 변은 쓰지 않는다. 이 간격에서는 줄마다 제 덩이라 언제나 제 변에 닿는다.
  - 왼쪽 변은 묻지 않는다. 한글 보고서는 목록의 수준마다 왼쪽을 들이면서 간격과 오른쪽 변은 같게 둔다.
  - 꽉 찬 줄이 적은 쪽(짧은 문단만 있는 쪽)에서는 드러나지 않아 놓친다. 쪽의 줄 간격을 평균 내어 메우지 않는다. 제목과 목록이 그 값을 부풀려 제목이 본문과 이어진다.
- **단의 변은 덩이에서 구한다**(`searchBlocks`, `searchEdges`). 같은 방향으로 놓이고, 가로로 서로 겹치고, 줄 간격 하나(큰 쪽 글자 크기의 1.5배) 안에 선 두 줄은 이웃이다. 한 줄에서 이웃을 따라 닿는 모든 줄이 그 줄의 덩이다. 그래서 덩이는 한 단의 줄 묶음(붙어 있는 문단들)이거나 표의 한 열이고, 두 단을 가로지르는 제목·저자 줄·그림 설명, 본문보다 넓은 표와 그림, 본문에서 떨어진 쪽 번호는 각자의 덩이에 선다. 잇는 규칙이 이을 수 있는 두 줄은 이웃이므로 반드시 한 덩이에 있고, 줄이 변에 닿는지는 그 줄의 덩이로(넓은 줄이 붙은 덩이에서는 아래 항목대로 단의 너비로) 판단하면 된다. 변을 쪽 전체에서(그 줄과 가로로 겹치는 모든 줄에서) 구하면, 단 안으로 들어오는 줄 하나가 단의 변을 넓혀 그 단의 어느 줄도 오른쪽 변에 닿지 못하고 그 단의 줄바꿈이 전부 끊긴다. 두 단 쪽의 제목과 쪽을 가로지르는 그림 설명이 양쪽 단을, 본문보다 넓은 표가 한 단 쪽의 본문을 그렇게 끊는다.
- **단보다 넓은 줄이 본문에 붙으면 단의 너비로 돌아간다**(`searchGutter`, [ADR-0038](../adr/0038-column-aware-edges.md)). 단보다 넓은 줄(내려받기 스탬프, 문자로 그린 괘선, 쪽폭 표의 행, 바로 붙은 그림 설명)이 본문 줄과 줄 간격 하나 안에 서면 이웃이 되어 본문과 한 덩이가 되고, 두 단 쪽에서는 두 단이 그 줄을 거쳐 한 덩이가 된다. 그러면 덩이의 변이 쪽 너비가 되어 그 덩이의 줄바꿈이 모두 끊긴다. 넓은 줄을 변 계산에서 빼도 두 단이 한 덩이에 있는 한 한쪽 단은 다른 단이 만든 변에 닿지 못하므로, 단이 둘임을 알아야 고칠 수 있다. 그래서 쪽마다 그 쪽의 바로 선 줄만으로 단 사이 여백을 찾는다(줄이 8개 미만인 쪽에서는 찾지 않는다). 쪽을 가로질러 각 자리를 덮는 줄의 수를 세어, 그 수가 가장 많은 자리의 10분의 1 이하로 머무는 가장 넓은 구간을 고른다. 그 구간은 글 안쪽에 있고, 가운데가 글 너비 가운데에서 글 너비의 5분의 1 안에 있으며, 8pt 이상 넓고, 양쪽에 그 쪽 줄 길이의 4분의 1 이상이 놓여야 한다. 여백은 비어 있지 않아도 된다(제목·쪽폭 설명·머리글이 가로지른다). 다른 쪽은 보지 않는다. 그래야 어느 쪽을 먼저 읽었는지에 결과가 기대지 않는다. 여백을 찾은 쪽에서 여백을 가로지르는 줄을 담은 덩이만 바꾼다. 그 덩이에서 여백 한쪽에 선 줄은 왼쪽 변을 그 덩이에서 같은 쪽에 선 줄들로, 오른쪽 변을 **그 쪽에서 같은 쪽에 선 모든 줄**, 곧 단의 너비로 구한다. 둘 다 여백에서 자른다. 오른쪽 변을 덩이의 줄로 구하면 넓은 줄 아래에 붙은 짧은 항목 목록이 제 가장 긴 항목을 변으로 삼아 다음 항목과 이어진다. 단의 너비로 구하면 항목은 변에 닿지 않고, 양쪽 맞춤 본문은 닿는다. 가로지르는 줄 자신과, 아무것도 가로지르지 않는 덩이는 그대로 덩이의 변을 쓴다. 두 줄을 이을지는 둘 다 같은 단의 너비를 받았을 때만 그 너비로 판단하고, 그 밖에는 둘 다 덩이의 변으로 판단한다. 그래서 한 단의 마지막 줄은 그 아래 줄 간격 하나에 선 쪽폭 줄로 이어지지 않는다(쪽폭 줄은 다른 단이나 두 단에 걸쳐 시작한다). 쪽폭 캡션의 첫 줄은 한 단 안에서 끝나는 제 짧은 끝 줄로 전처럼 이어진다.
- **이은 줄바꿈은 둘레의 글자에 따라 넷 가운데 하나다**(`searchPattern`).
  - 두 라틴 글자나 숫자 사이: 질의가 쳐야 하는 낱말 사이 공백이다. TeX는 라틴 낱말을 하이픈 없이 끊지 않기 때문이다. 그래서 `first reading`은 `first` / `reading`에서 찾지만 `firstreading`은 찾지 않고, `in` / `to`를 `into`로, `cat` / `alog`를 `catalog`로 찾지 않는다.
  - 한쪽이라도 한글·한자·가나: 공백이거나 아무것도 아니다. 한글은 낱말 가운데서도 끊기기 때문이다(`바뀌` / `고`를 `바뀌고`로도 `바뀌 고`로도).
  - 줄 끝의 하이픈(`-`, U+2010, 연한 하이픈): 쳐도 되고 빼도 된다. `sta-` / `tion`을 `station`으로도 `sta-tion`으로도 찾는다.
  - 줄 끝의 줄표(en·em dash, `-`로 접힌다): 공백 없이 이어지고 줄표는 쳐야 한다. `2009–` / `2010`은 `2009-2010`으로 찾고 `20092010`으로는 찾지 않는다.

  한 줄 안의 공백은 빼고 칠 수 없다.
- **줄을 넘은 결과도 하나다.** 결과는 놓인 줄마다 상자 하나씩을 그리고(§찾은 곳 표시), 수에는 한 번 든다.
- 겹치지 않게 센다. `aaaa`에서 `aa`는 둘이다. 질의의 글자는 그대로의 글자다(`.`·`*`·`(` 같은 글자도 패턴이 아니다).

찾지 못하는 것은 다음과 같다. 결과가 없을 때 먼저 의심할 자리다.

| 찾지 못하는 것 | 예 | 이유 |
| --- | --- | --- |
| 쪽을 넘어가는 말 | 1쪽 끝의 `harbour`와 2쪽 처음의 `master`를 `harbour master`로 | 쪽마다 따로 읽고, 결과의 상자는 한 쪽 위에 있다. 두 쪽에 걸친 결과는 어느 쪽으로 가야 하는지도 하나로 정할 수 없다 |
| 한 문단의 앞뒤 줄이 아닌 곳으로 이어지는 말 | 짧게 끝난 줄과 다음 줄, 제목과 본문, 표의 칸과 행, `\hfill`로 벌린 줄, 수식 앞뒤, 다른 단, 꽉 찬 줄이 적어 넓은 줄 간격이 드러나지 않는 쪽, 큰 머리글자로 시작한 문단의 첫 두 줄(IEEE 계열의 `\IEEEPARstart`) | 위의 잇는 조건을 모두 갖춘 두 줄만 잇는다. 놓치는 쪽을 골랐다. 큰 머리글자는 그 줄의 글자 크기를 머리글자의 것으로 만들어 크기 조건과 줄 간격 조건에 걸린다 |
| 한 줄 안에서 글자 크기보다 넓은 틈을 넘는 말 | TeX가 낱말 사이를 그만큼 늘인 줄의 `known tide range` | 그 틈 너머는 다른 조각이다. PDF가 돌려주는 글자만 보면 늘어난 양끝 맞춤 줄과 칸이 한 낱말씩인 쪽폭 표는 같다. 둘 다 단의 변까지 차고, 틈마다 PDF.js가 공백 하나를 넣는다. 표의 칸을 이으면 질의가 없는 곳에 하이라이트가 뜨므로(`station north`), 늘어난 줄을 놓치는 쪽을 골랐다 |
| 그 쪽만으로 단 사이 여백을 찾지 못한 쪽에서, 본문에서 줄 간격 하나 안에 선 넓은 줄이 끊은 줄바꿈 | 한쪽 단에 줄이 몇 개뿐인 두 단 쪽(논문의 마지막 쪽, 큰 그림이 한 단을 차지한 쪽), 줄이 8개 미만인 쪽, 단 간격이 8pt보다 좁은 쪽에서 문단 바로 아래에 붙은 쪽폭 그림 설명이나 내려받기 스탬프 | 위의 덩이 항목대로 넓은 줄이 덩이의 변을 넓힌다. 단의 너비로 돌려놓으려면 그 쪽의 여백이 필요한데, 여백은 그 쪽의 줄로만 찾는다. 같은 논문의 다른 쪽이 같은 여백을 보여도 빌려 오지 않는다. 빌려 오면 어느 쪽을 먼저 읽었는지에 따라 결과가 달라진다([ADR-0038](../adr/0038-column-aware-edges.md)) |
| 줄 번호로 가려내지 못한 번호의 앞뒤 줄로 이어지는 말 | 오른쪽 여백에 본문과 같은 크기로 찍은 번호, 오른쪽 여백에 번호가 한둘뿐인 쪽 | 표의 마지막 칸이나 목차의 쪽 번호와 모양이 같다. 표의 칸을 번호로 잘못 보면 행끼리 이어질 수 있으므로 놓치는 쪽을 골랐다 |
| 글자 정보가 없는 글자 | 그림에 외곽선이나 이미지로 들어간 글자, 스캔한 쪽 | PDF가 글자를 돌려주지 않는다. OCR은 하지 않는다 |
| 발음 구별 기호를 빼고 친 글자 | `resume`로 `résumé`를 | 기호를 지우면 다른 글자가 되는 문자가 있다(일본어 탁점). 기호까지 쳐야 찾는다 |
| PDF에 다른 글자로 들어 있는 것 | 수식 글꼴의 기호, 글자 대응표(ToUnicode)가 없는 글꼴 | PDF가 돌려주는 글자 그대로 찾는다 |
| 변경 보기의 비교 PDF와 소스 diff | — | 검색은 원고 보기에만 있다(아래 §키와 초점) |

줄 끝 하이픈을 받는 대가로, 원래 하이픈이 있는 낱말이 줄 끝에서 끊기면 하이픈 없이 쳐도 찾는다(`well-` / `known`을 `wellknown`으로). 조판이 넣은 하이픈인지 원래 글자인지 PDF로는 가릴 수 없어, 찾지 못하는 쪽보다 더 찾는 쪽을 골랐다.

확인은 `SearchBreakRule`과 `SearchTwoColumns`다. 앞은 이 경우들을 담은 쪽(양쪽 맞춘 문단의 줄 끝에서 라틴 낱말이 붙을 자리, 하이픈·U+2010·연한 하이픈·줄표, 한글과 라틴·한글, 짧은 줄, 제목, 내어쓰기 목록, 들여쓴 문단, 오른쪽 맞춤 표, 가운데 맞춤 표, `\hfill` 줄, 넓힌 줄 간격, 옆으로 놓인 문단)을, 뒤는 두 단 쪽(18pt 제목과 가운데 맞춘 저자 줄, 두 단, 쪽을 가로지르는 그림 설명, 단 사이에 선 쪽 번호)을 띄우고, 화면의 수를 질의마다 손으로 정해 이유를 붙인 수(`EDGE_EXPECTED`·`COLUMNS_EXPECTED`)와 견준다. 규칙을 다시 구현한 계산과 견주면 규칙이 틀려도 같이 틀리므로 쓰지 않는다. 덩이와 들여쓰기 띠는 `SearchLogic`이 줄의 자리만 지어 node로도 확인한다.

이 쪽들은 글자 자리를 손으로 놓는다. 그래서 사람이 셀 수 있는 수를 적을 수 있지만, 누군가 놓을 생각을 한 모양만 들어 있다. `SearchRealManuscripts`가 그 공백을 메운다 — 저장소가 가진 두 단 LaTeX(`search_corpus`)을 latexmk로 빌드하고, 담은 PDF.js로 node에서 읽어 같은 함수로 찾는다. 기대값은 규칙이 아니라 소스 문장에서 온다. 소스가 한 문장으로 쓴 말은 TeX가 어디서 줄을 바꾸든 **두 줄 이상에 걸쳐** 찾혀야 하고, 표나 목록의 서로 다른 항목은 어떤 질의로도 이어지지 않아야 한다. 그래서 놓친 결과를 거짓 결과와 바꾸는 규칙은 여기서 걸린다([ADR-0017](../adr/0017-block-edge-limitation-measured.md)). 담긴 모양은 단보다 넓은 줄이 줄 간격 하나 안에 바로 붙은 문단(그 위의 문장은 두 줄 이상에 걸쳐 찾혀야 한다), 단보다 넓은 줄 아래의 짧은 항목들(어느 항목도 다음 항목과 이어지지 않아야 한다), 한 줄짜리 목록 항목, 쪽폭 표의 행과 칸, 수식과 그 번호, 목차의 점 리더, 단 경계, 단 아래로 떠내려간 그림 설명, 여백에 줄 번호를 단 두 단 본문, 두 배 간격으로 벌린 두 단 본문, 그리고 **출판사 자신의 클래스로 조판한 쪽**이다. 앞의 둘이 단의 너비로 돌아가는 규칙을 양쪽에서 잡는다. 덩이의 변을 그대로 두는 규칙은 첫째에서, 변을 덩이의 줄로 다시 구하는 규칙은 둘째에서 걸린다. 마지막 것은 학술지의 좁은 단 폭과 쪽폭 앞머리를 그 클래스가 정하는 대로 받으므로, TeX가 하이픈으로 끊은 줄을 넘는 질의도 실제 조판에서 확인된다. TeX 도구가 필요하므로 `tex` 표시를 달고 `pytest -m tex`가 고르며, 클래스가 없는 설치에서는 그 경우만 건너뛴다(CI의 `tex` 잡은 설치하므로 건너뛰면 실패다).

### 읽기와 세기

주 칸에서 검색할 때의 읽기와 결과 표시 규칙이다.

- **질의가 생긴 뒤에 읽는다.** 검색을 쓰지 않는 방문은 글자를 읽지 않는다.
- **한 번에 한 쪽씩, 쪽 그리기 다음에 읽는다.** 보던 쪽부터 끝까지 읽고 처음으로 돌아가 나머지를 읽는다(`searchRead`). 쪽을 그리는 동안(`VECTOR_PDF.pumping`·`VECTOR_PDF.cur`)에는 읽기를 미룬다. 그리기와 읽기가 PDF.js 워커 하나를 나눠 쓰므로, 읽기가 앞서면 스크롤한 쪽이 늦게 선명해진다.
- **읽은 글자는 빌드마다 한 번만 읽는다.** 글자는 PDF 문서 객체에 붙여 둔다. 문서 객체는 문서·빌드마다 하나이고(§벡터 렌더링), 닫히면 글자도 함께 사라진다. 같은 빌드에서 질의를 바꿔도 쪽을 다시 읽지 않는다.
- **수는 `n/m`이다.** 읽는 중에는 끝에 `…`를 붙이고 쪽을 읽을 때마다 다시 쓴다. 긴 문서에서도 화면이 멈추지 않고 첫 결과가 바로 보인다. 결과가 없으면 `0/0`이고 화살표가 꺼진다.
- **읽지 못한 쪽은 수에 말로 붙인다.** PDF.js가 쪽의 글자를 돌려주지 못하면(오류) 그 쪽을 건너뛰고 나머지 쪽을 끝까지 읽는다. 수는 그 쪽을 빼고 세고, 끝난 뒤에 `1/6 · 못 읽은 쪽 1`처럼 빠진 쪽의 수를 붙인다. 화면 읽기 프로그램에도 `6개 중 1번째 · 1쪽 · 못 읽은 쪽 1`로 읽힌다(영어 `1 page not read`·`2 pages not read`). 실패는 기억하지 않는다. 같은 질의에서는 다시 시도하지 않고, 다음 질의가 그 쪽을 다시 읽는다. 한 번의 실패를 빈 쪽으로 저장하면 그 빌드가 열려 있는 동안 그 쪽에서는 아무것도 찾지 못하고, 수는 그것을 말하지 않는다.
- **지금 결과는 보던 자리에서 정한다.** 빈 칸에서 검색을 시작하면 보던 쪽에서 처음 나오는 결과이고, 그 뒤에 없으면 문서의 첫 결과다. 질의를 고쳐 치면 마지막으로 지금 결과였던 자리에서 다시 찾는다. 고쳐 치는 사이에 결과가 없는 질의를 지나도 그 자리를 잃지 않는다. 한 글자 더 쳤다 지우면 같은 결과로 돌아온다.
- **다른 문서로 가면 검색이 끝난다.** 문서를 바꾸는 모든 길(링크, Ctrl+PgUp/PgDn, Alt+숫자, 이동 시트, 다른 문서의 핀)이 지나는 `switchDoc`이 시작할 때 검색을 닫는다(`searchLeave`). 질의·결과·열린 칸이 함께 가고 줄은 그 프레임에 온전히 돌아온다. 초점이 칸에 있었으면 Esc처럼 돌려준다. 다만 돌려줄 곳이 문서를 바꾸며 다시 그려진 것(목차의 행 같은)이면 그 요소는 이미 없으므로 PDF 스크롤 영역에 초점을 준다. 칸에 초점이 없는 채 문서만 바뀌면 빈 칸이 덮은 이웃을 숨긴 채 남았다.
- **새 빌드가 오면 검색을 비운다.** PDF를 여는 곳(`openVectorDocument`)에서 질의·결과·읽기를 함께 버린다(`searchClear`). 옛 PDF에서 잰 상자가 새 쪽 위에 남으면 엉뚱한 글자를 가리키기 때문이다. 칸은 초점이 있으면 열린 채 남고, 없으면 접힌다.
- **PDF를 읽을 수 없으면 검색을 내놓지 않는다.** PNG로 보는 동안(§벡터 렌더링 폴백)과 PDF가 열리기 전에는 칸과 이동 시트의 행을 숨긴다(`searchOffer`). 찾을 글자가 없는 칸은 늘 `0/0`만 보이기 때문이다.

### 한글 입력

한글은 입력기가 자모를 모아 글자를 만든다. `조류`에 `기`를 더하려고 `ㄱ`을 치면 칸에는 잠시 `조류ㄱ`이 있다. 이 사이 상태는 사람이 찾으려는 말이 아니다.

- **조합 중에 홀로 선 자모는 질의에 넣지 않는다.** 커서 앞의 자모 하나(`ㄱ`)는 빼고 찾는다. 그래서 `ㄱ`을 친 순간 수가 `0/0`으로 떨어지지 않고 앞의 결과가 그대로 있다. 모음까지 쳐서 음절(`기`)이 되면 그 음절까지 넣어 찾는다.
- **조합이 끝나기 전에는 아무것도 알리지 않는다.** 화면의 수는 조합 중에도 바뀌지만 라이브 영역은 조합이 끝난 뒤(`compositionend`)에 한 번 읽는다. 음절마다 `결과 없음`이 읽히지 않는다.
- **조합의 중간 상태는 지금 결과를 바꾸지 않는다.** 위의 '지금 결과는 보던 자리에서 정한다'대로, 조합 중에 결과가 없는 질의를 지나도 마지막 결과의 자리를 지킨다.
- 조합을 끝내는 Enter는 다음 결과로 가지 않고, Esc는 검색을 닫지도 질의를 비우지도 않는다(아래 §키와 초점, §조합을 끝내는 키).

### 탐색 줄의 검색 칸

검색 칸(`#doc-search`)은 데스크톱에서 주 문서 헤더, 중간 폭에서는 탐색 줄에 놓인다. 휴대폰에서는 상단 돋보기로 열고 하단에서 입력한다.

**순서.** 문서 헤더가 있는 화면은 위쪽 탐색 줄 왼쪽에 목차와 문서 탭을 두고, 오른쪽에는 원고·변경사항 전환과 나란히 보기·핀·설정을 구분선으로 나누어 둔다. 그 아래 절 표시줄(`#section-strip`)에서 주 문서의 쪽 이동과 배율, 검색을 조작한다. 옆 문서의 배율은 그 문서의 머리에서 따로 조절한다. 태블릿 시트는 문서 탭 뒤에 쪽 표시(`#nav-page`)를 두고, 보기 전환 뒤에 여유 공간을 남긴다. 오른쪽에는 검색·나란히 보기·핀 목록·설정을 모은다. 검색을 제공하지 않는 문서에서도 도구끼리의 간격을 유지한다. 짧은 화면에서는 쪽 표시 뒤로 검색·나란히 보기·설정을 모은다.

**검색 칸 높이.** 평소 검색 칸의 글자는 보기 전환 라벨과 같은 크기(`--text-sm`)로 맞춘다. 단축키 안내는 `--text-xs`를 쓴다. 돋보기 크기는 16px이고, 터치로 입력할 때 글자 크기는 16px다.

| 포인터 | 평소 높이 | 입력 중 높이 | 누르는 영역 |
| --- | --- | --- | --- |
| 마우스 | 24px | 28px | 그린 크기 |
| 터치 | 28px | 36px | `--hit` 44px |

**폭.** 폭은 토큰 넷이 정한다.

| 토큰 | 값 | 뜻 |
| --- | --- | --- |
| `--search-w` | 168px | 평소 폭 |
| `--search-min` | 136px | 돋보기 버튼으로 접기 전 최소 폭 |
| `--search-open` | 마우스 240px · 터치 336px | 열린 동안의 폭. 터치는 16px 글자와 44px 간격의 버튼 셋이 들어가야 해서 더 넓다 |
| `--search-q-min` | 마우스 80px · 터치 120px | 열린 칸에서 질의가 보이는 가장 좁은 폭. 마우스의 12px 한글 여섯 자, 터치의 16px 한글 일곱 자 |

줄이 좁아지면 이웃이 아니라 검색 칸이 먼저 줄어든다(`searchFit`, `searchWidth`). 이웃(문서 링크는 보이는 링크와 `[+N ▾]`의 폭으로, 줄어들 수 있는 이름표는 줄지 않은 폭으로 잰다)이 제 폭을 다 차지하고 남는 자리가 `--search-w` 이상이면 그 폭이고, `--search-min`까지는 남는 자리만큼 줄어든다. 그보다 좁으면 칸을 접고 돋보기 버튼(`#search-open`)만 남긴다. 돋보기는 목차 토글과 같은 ghost 아이콘 버튼이다. 그래서 검색 칸이 보기 전환을 밀거나 문서 링크를 자르는 일이 없다. 줄의 폭이나 이웃의 크기가 바뀌면(문서 링크를 그림, 쪽 수가 늘어남, 글꼴이 도착함) 다음 프레임에 다시 잰다. 이름표를 눌린 폭으로 세면 칸이 그만큼 넓어지고 넓어진 칸이 이름표를 더 누르는 고리가 생겨, 같은 폭에서도 창을 줄여 왔는지 늘려 왔는지에 따라 이름표가 잘려 남았다. 그래서 이름표는 언제나 줄지 않은 폭으로 센다.
데스크톱은 주 문서 헤더 안의 여유 폭으로 검색 칸을 맞춘다. 절 제목이 길어도 앞부분을 읽을 공간을 남긴다. 헤더 내부 폭이 340px 이하면 검색을 열 때 한 줄에 입력 칸과 닫기, 다음 줄에 결과 수와 이동 버튼을 놓는다. 검색을 열고 닫아도 문서 탭은 움직이지 않는다.


**열린 동안.** 칸에 초점이 가거나 질의가 있으면 칸은 오른쪽 끝을 지킨 채 `--search-open` 폭으로 줄 위에 뜬다. 흐름 밖에 놓이므로 이웃이 움직이지 않는다. 수가 길어(`888/8888`) 질의 자리가 `--search-q-min`보다 좁아지면 칸이 그만큼 왼쪽으로 넓어진다. 질의 자리는 칸 안에서 수·화살표·[검색 닫기]가 남긴 폭이고, 터치에서 그 셋이 132px를 쓰므로 280px 칸은 질의에 79px만 남겼다. 접힌 돋보기를 눌러도 같은 칸이 같은 자리에 열리고, 돋보기는 열린 칸 밑에서 그리지 않는다.

**열린 칸이 덮는 이웃은 줄에서 통째로 뺀다.** 덮인 문서 링크 줄은 그리지 않으므로 제 내용 폭보다 좁게 눌릴 수 있다(평소의 가장 작은 폭은 제 내용의 폭이다, §문서 링크가 넘칠 때). 이웃의 오른쪽 끝은 음수 바깥 여백만큼 덜 잰다. 문서 링크 줄은 링크의 초점 고리를 위해 양끝에서 2px씩 이웃 쪽으로 나가지만, 칸은 그 2px가 아니라 줄의 자리에서 틈 하나 뒤에 선다. 열린 칸의 상자와 겹치거나 줄의 틈(`column-gap`)보다 가까운 이웃은 `.search-covered`로 `visibility:hidden`이 된다(`searchCover`). 그리지 않고, 누를 수 없고, 초점을 받지 않는다. 이웃은 자리를 그대로 지키므로 줄의 다른 것이 움직이지 않고, 칸을 닫으면 모두 원래 자리에 돌아온다. 덮지 않은 이웃은 그대로 다 보인다. 이웃은 탐색 줄의 자식 단위(문서 링크 묶음, 보기 전환, 이름표)로 빼므로, 링크 하나만 덮여도 링크 묶음 전체가 빠진다. 반만 빼면 묶음이 칸 가장자리에서 잘린다.

**상태 줄은 빼지 않는다.** 짧은 화면(`short`)은 상태 줄(`#status`)을 이 한 줄에 둔다(§모바일 레이아웃). 상태 줄과 그 라이브 영역은 어떤 경우에도 숨기지 않는다. 열린 칸이 상태 줄에 닿으면 상태 줄은 왼쪽에 남은 이웃 바로 뒤로 옮겨 서고(flex `order`, `.search-kept`), 칸은 그 한 틈 뒤에서 시작한다. 상태 줄은 말이 중요하므로 자리가 모자랄 때 **맨 나중에** 물러선다. 물러서는 차례는 다음과 같다.

1. 칸이 가장 좁은 폭까지 줄어든다. 열린 칸의 min-content이고, 질의 자리는 `--search-q-min`(터치 120px)을 지킨다.
2. 상태 줄 왼쪽의 이웃(문서 링크, 보기 전환)을 가까운 것부터 뺀다. 줄의 첫 컨트롤(목차 토글)은 남긴다.
3. 상태 줄의 닫기 ×를 뺀다(`.search-tight`). 상태는 검색을 닫은 뒤에 닫을 수 있다.
4. 그래도 모자라면 그때야 상태 줄의 글이 줄임표로 줄어든다. 아이콘과 동작 버튼은 남는다.
5. 글이 다 줄어도 모자라면(아주 좁은 짧은 화면에 긴 메시지) 칸이 가장 좁은 폭 아래로 줄어든다(`.search-squeezed`). 어느 경우에도 칸과 상태 줄은 겹치지 않는다.

상태 줄의 글이 바뀌면(검색 중에 새 메시지가 오면) 다시 잰다. 크기만 지켜보면 놓친다. 칸이 상태 줄의 최대 폭을 정해 둔 동안에는 글이 바뀌어도 상자 폭이 그대로이기 때문이다. 그래서 상태 줄의 내용 변화도 지켜본다. 쉬는 줄에서 문서 링크 줄은 상태 줄에 눌려 사라지지 않는다. 자리가 모자라면 링크 줄이 먼저 아이콘 고르개까지 물러서고, 그 뒤에야 상태 줄의 글이 줄어든다(§문서 링크가 넘칠 때). 그래도 폭이 0으로 눌린 이웃이 있으면 칸 밑에 다시 그려지지 않도록 뺀다. 칸의 오른쪽 끝도 단계마다 다시 잰다. 쉬는 줄보다 넓은 상태 줄은 검색 칸을 오른쪽으로 밀었다가, 줄어든 뒤에 제자리로 돌아오기 때문이다. 720×320·844×390·908×411에서 '원고 수정됨 [재빌드]'와 긴 메시지(+1)로 확인한다.

그래서 검색 중에도 상태 줄의 말이 다 보이고, 읽히고, 동작이 눌린다. 픽스처의 '원고 수정됨 [재빌드]'와 질의 `tide`로 844×390은 `[목차] [⚠ 원고 수정됨 재빌드] [칸] [쪽]`(×를 뺌), 908×411은 ×까지 남는다. 이전에는 상태 줄이 158px을 받아 아이콘과 [재빌드], × 뒤에 글이 `원고 …` 두 자만 남았다.

**열린 칸의 폭.** 데스크톱에서 문서 도구 묶음만 가릴 때는 입력에 필요한 폭만 쓰고 그 왼쪽 여백을 유지한다. 탐색 줄에서 보기 전환이나 문서 탭을 가릴 때는 남은 이웃에서 한 간격 뒤까지 칸을 넓힌다(`--search-span`). 오른쪽 끝은 그대로다. 창 크기가 바뀌면 다시 잰다.

이전에는 칸이 이웃 위에 떠서 가리기만 했다. 그러자 칸 위아래로 이웃의 밑줄과 구분선, 잘린 글자가 보였고, 그 조각이 눌렸다. 760px 창에서 칸 바로 아래 2px를 누르면 덮인 [변경사항]이 열렸다. 칸 뒤에 배경을 깔아 가리는 방법은 쓰지 않았다. 칸보다 큰 배경은 줄의 다른 컨트롤을 가리고, 가린 이웃이 여전히 Tab 순서에 남는다.

**칸 안.** 왼쪽부터 돋보기 글리프(16px), 입력 칸, 그리고 오른쪽 끝의 한 가지다.

- 비어 있을 때: 단축키 안내(`⌘F`, Apple 기기가 아니면 `Ctrl F`). `--text-xs`, `--muted-foreground`이고 칸의 오른쪽 테두리 안 8px에서 끝나며 대문자 높이로 다듬어 칸 가운데에 선다. 안내는 `system-ui`로 그린다. 고정된 키 이름은 본문 컨트롤의 대체 글꼴과 독립된 시스템 UI 글꼴을 쓰므로, 고정폭 라틴 글자와 다른 글꼴의 Command 기호를 섞어 상자와 잉크의 가운데가 벌어지는 것을 피한다. 기본 Pretendard 안내와는 글자 모양·폭이 다를 수 있다. 글자를 하나라도 치면 사라진다. 터치 화면에는 없다. 누를 키가 없기 때문이다.
- 질의가 있을 때: 수(`n/m`), [이전 결과], [다음 결과], [검색 닫기]. 버튼은 테두리 없는 ghost 아이콘이고 마우스 24px, 터치는 칸 높이에 44px 간격이다.

안내의 8px는 실제 테두리 안쪽에서 잰 CSS 픽셀 간격이다. 소수 배율에서는 테두리를 기기 픽셀에 맞춘 폭이 달라지므로 바깥 끝에서 고정된 1px를 빼지 않는다. `SearchBarGeometry`와 `SearchHintInsetChromium`·`SearchHintInsetFirefox`·`SearchHintInsetWebKit`이 실제 안쪽 끝과 안내 사이를 `0.01px` 허용 오차로 확인한다. 세 엔진의 DPR 1·1.25·1.5·2 검사 범위와 화면을 바꾸지 않는 측정 절차는 [verification.md](verification.md#검색-안내의-안쪽-간격)에 있다.

칸의 테두리가 유일한 윤곽선이다(§한 겹 담기). 입력 칸, 수, 버튼에는 테두리가 없고, 입력 칸에 초점이 가면 초점 고리는 칸 전체에 그린다.

**친 글자의 세로 자리는 줄의 잉크 기준을 따른다(§글자 가운데).** 이웃의 라벨은 대문자 높이로 다듬어(`text-box: trim-both cap alphabetic`) 가운데에 선다. 다듬기는 `<input>`의 글자에 닿지 않는다. 그래서 칸이 기준을 직접 품는다. 칸 안에 보이지 않는 다듬은 줄 둘(`#search-ref`)을 라벨처럼 가운데 둔다. 하나는 줄의 라벨 크기(`--text-sm`), 하나는 입력 칸의 글자 크기다. 입력 칸의 글자는 transform으로 옮긴다(`searchInk`, `--search-ink`). 지금 기준선은 입력 칸의 줄을 그대로 다시 놓은 숨은 줄(`#search-probe`)에서 잰다. 옮기는 곳은 글자 크기에 따라 다르다.

- 라벨과 같은 크기(마우스 12px): 다듬은 라벨이 그려지는 기준선으로 옮긴다. 라벨의 기준선은 레이아웃의 기준선을 정수 CSS 픽셀로 반올림한 자리에 그려지므로, 같은 반올림을 거친 칸의 글자가 라벨과 픽셀까지 같게 그려진다.
- 다른 크기(터치 16px, 옆 라벨은 12px): 레이아웃에서 대문자 높이의 가운데가 줄의 기준과 정확히 같도록 옮긴다(0.1px 안). 글자와 라벨은 그릴 때 각자의 방식으로 기기 픽셀에 맞춰지므로, 그려진 잉크는 **한 기기 픽셀 안**에서 맞는다. 16px 대문자와 12px 대문자는 차지하는 픽셀 줄 수의 홀짝이 달라, 배율 1에서는 0.5px 어긋남이 어느 쪽으로든 남는다. 픽셀의 몇 분의 1을 옮기는 transform도 글자를 흐리게 하지 않는다. 글자는 기기 픽셀 격자에 그려진다.

잰 값(Pretendard, 터치 탭 768×1024와 휴대폰 390×844, 배율 1·1.25·1.5·2)은 레이아웃이 0.0px이고, 그려진 잉크가 탭에서 +0.50·+0.40·0.00·+0.25px, 휴대폰의 칸 가운데에 대해 0.00·0.00·−0.33·0.00px이다. 이전의 '그려진 라벨 기준선 + 정수 기기 픽셀' 방식은 레이아웃에서 −0.65·+0.15·+0.02·−0.15px였고, 그려진 잉크가 배율 1.5에서 +0.67px, 휴대폰 배율 1에서 −1.00px였다.

- 마우스에서 입력 칸의 글자는 줄의 라벨과 같은 12px(`--text-sm`)이고 줄 높이는 `--line-field`다. 크기가 같으면 담은 Pretendard에서는 옮기는 양이 0이고, 친 대문자·숫자와 이웃 탭에 쓴 같은 글자의 잉크가 배율 1·1.25·1.5·2에서 같은 기기 픽셀 줄에 선다. 이전의 13px 글자는 자기 대문자 높이를 줄 상자 가운데에 맞췄는데, 배율 1에서 이웃보다 1px 아래였다(`H1080` +1.01px).
- 기준이 글꼴의 줄 치수를 쓰지 않으므로 폴백 글꼴(sans-serif·monospace)에서도 같은 자리다. `text-box-trim`이 없는 브라우저는 기준이 없으므로 옮기지 않고 줄 상자 가운데에 둔다.
- 터치의 입력 글자는 16px이다(아래 휴대폰 확대 방지). 12px 라벨과 크기가 달라, 위의 두 번째 방식으로 옮긴다.
- 칸이 열릴 때, 줄을 다시 잴 때, 글꼴이 도착할 때 다시 잰다.

확인은 `SearchInk`다. 마우스는 배율 1·1.25·1.5·2에서 친 대문자와 숫자는 이웃 탭에 쓴 같은 문자열과, 친 한글은 한글 탭 라벨과, 자리표시자는 보통 굵기 탭 라벨과, 단축키 안내는 줄 가운데와 0.5px 안인지 화면의 픽셀로 잰다. 터치는 같은 배율에서 레이아웃이 0.1px 안인지, 그려진 잉크가 한 기기 픽셀 안인지 잰다.

### 휴대폰의 검색

휴대폰(`phone` 대역)에는 탐색 줄이 없고, 검색 칸은 평소에 보이지 않는다. 쪽이 화면 높이를 다 쓰게 하려는 것이다.

- **여는 곳.** 상단 돋보기 또는 이동 시트의 [본문 검색]에서 연다. 상단은 그대로 두고 `#doc-search`만 아래로 이동한다.
- **행은 시트의 sticky 머리 안에 있다.** 시트는 열리면서 목차의 지금 절이 보이게 스크롤한다(§모바일 레이아웃 `revealSheetOutline`). 행이 스크롤되는 내용의 첫 줄이면 그 스크롤에 밀려 머리 밑으로 들어간다. 실제로 문서가 다섯이면 모든 쪽에서, 문서가 하나여도 목차 아래쪽 절(12쪽, 19쪽)에서 행이 0px 보였다. 그래서 행을 머리에 넣었다. 머리는 시트 맨 위에 붙어 있으므로 문서 수, 쪽, 시트를 얼마나 스크롤했는지와 상관없이 행 44px가 다 보이고 눌린다. 스크롤 자리를 맞춰 행을 보이게 하는 방법은 쓰지 않았다. 지금 절과 지금 문서를 함께 보여야 하는 시트의 스크롤과 다투기 때문이다. 지금 절은 목차의 목록 안에서 보이므로 검색 행 밑에 숨지 않는다. 시트가 함께 스크롤해야 할 때(문서가 다섯이면 390×844에서도) 시트는 온전한 행 단위로 내려가고, 머리의 아래 변(검색 행 아래)에 지금 문서의 행이 붙어 보인다. 머리나 검색 행에 잘린 행은 남지 않는다.
- **열린 모습.** 시트가 닫히고, 아래 막대가 있던 자리에 검색 줄이 놓인다. 검색 칸과 [검색 닫기]가 한 줄이고, 높이가 막대와 같아 쪽이 보이는 높이는 그대로다. 열려 있던 핀 시트는 접었다가 [검색 닫기]나 Esc로 검색을 닫을 때 다시 편다. 쓰던 메모는 그대로 남는다. 주 칸 검색이 빈 상태에서 옆 칸의 돋보기나 검색 칸, 검색 버튼을 누르면 주 칸 검색이 접힌다. 이때 핀 시트는 접힌 채로 두어 옆 칸 검색을 계속 쓸 수 있게 한다.
- **결과 줄.** 질의가 있으면 보통 검색 칸 위에 한 줄이 더 생긴다. 수와 화살표 둘만 있다. 두 줄 사이는 8px다. 줄마다 36px로 그린 버튼의 44px 히트가 겹치지 않고 맞닿는 간격이다. 이 줄의 높이(44px)는 질의가 있는 동안에만 쓴다. 화면이 짧고 두 칸을 위아래로 놓으면 주 칸의 수와 화살표를 검색 칸과 같은 줄에 둬 본문 높이를 확보한다.
- **상태 버튼은 검색 칸과 한 줄에 둔다.** 상태 버튼(`#status-dock`)을 [검색 닫기] 바로 앞으로 옮긴다. 결과 줄과 검색 칸의 높이는 그대로이고 검색 중에도 상태와 동작을 열어 볼 수 있다. 검색을 닫으면 버튼을 시트 도구 줄로 돌려놓는다.
- **닫기.** [검색 닫기]나 Esc가 검색을 비우고 막대를 되돌린다. 돋보기로 열면 돋보기로, 이동 시트로 열면 쪽 버튼으로 돌아간다.
- **빈 검색 줄은 다른 곳을 누르면 접힌다.** 아무것도 치지 않은 채 쪽이나 다른 컨트롤을 누르면(`pointerdown`) 검색 줄이 접히고 막대가 돌아온다. 쪽을 누르는 것은 초점을 옮기지 않아, 초점이 떠날 때만 접던 이전에는 쪽을 눌러도 줄과 키보드가 남았다. 질의가 있으면 누른 뒤에도 남는다. 결과를 넘겨 보는 동안 화살표가 손 아래에 있어야 하기 때문이다. 다른 대역의 빈 칸도 같다.
- 결과로 갈 때는 검색 줄 위의 보이는 자리로 스크롤한다.

### 키와 초점

| 키 | 동작 |
| --- | --- |
| ⌘F(Apple 기기) · Ctrl+F(그 밖) | 검색 칸에 초점을 주고 쳐 둔 질의를 고른다. 어디에 초점이 있든 같다(메모를 쓰던 중에도). 검색 칸에 초점이 있을 때 한 번 더 누르면 가로채지 않아 브라우저의 찾기가 뜬다. 대화상자나 시트가 열려 있을 때와 변경 보기에서도 브라우저의 찾기다. 칸이 실제로 초점을 받을 때만 가로챈다(아래) |
| Enter · Shift+Enter | 다음 · 이전 결과. 끝에서 처음으로, 처음에서 끝으로 돈다. 한글 마지막 음절을 확정하는 Enter는 조합만 끝낸다(§조합을 끝내는 키) |
| Esc | 검색을 비우고 칸을 접고, 초점을 돌려준다(아래) |

- **글 칸의 스크롤 키는 칸의 것이다.** 글 칸에 초점이 있는 동안 `PageUp`·`PageDown`은 어느 호스트에서도, `Home`·`End`는 macOS에서 어떤 스크롤 상자도 움직이지 않는다(`fieldScrollKey`, [`js/layout/flow.ts`](../../src/limn/viewer/js/layout/flow.ts)). 호스트가 칸에 주지 않는 키는 브라우저가 칸 밖 스크롤 상자에 주고, 어느 키가 그런지는 호스트마다 다르다. 쪽 키 둘은 **어디서도 칸의 키가 아니다**(실측 macOS 958px, Linux 194·388px, 패널의 메모에서 Linux 59px). `Home`·`End`는 Linux·Windows에서 캐럿을 옮기는 칸의 키이고 macOS에서는 아니다(실측 −1104px·+6242px). 판정 이유 칸에서는 그 스크롤이 읽는 쪽을 바꾸고, 읽는 쪽이 바뀌면 열려 있던 이유 팝오버가 닫혀 쓰던 칸이 사라졌다. 작성 패널의 메모에서는 패널만 움직였다(태블릿 시트의 `End` +410, `PageDown` +182). 막는 것은 기본 동작뿐이라 캐럿은 선 자리에 그대로 있다 — 그 호스트의 다른 프로그램과 같다. **조합 중에도 같다.** 음절을 조합하는 동안 누른 그 키를 브라우저는 조합 중으로 표시해 보내고(`isComposing`), 그래도 바깥을 스크롤한다. macOS에서 `나`를 조합하던 이유 칸의 `Home`은 쪽을 맨 위로 보내 칸을 닫았고, `PageUp`·`PageDown`은 두 호스트에서 쪽을 움직였다. 그래서 그 키도 기본 동작만 막는다. 조합은 입력기의 것이라 글자를 넣지도, 확정하지도, 캐럿을 옮기지도 않는다. 조합은 열린 채 남고, 그 뒤에 확정한 음절과 다음 음절이 제자리에 들어간다(§조합을 끝내는 키). 입력기가 받아 간 키(`Process`)는 이 키가 아니다. **읽기 전용 칸은 이동 키를 받지 않는다.** 잠시 읽기 전용이 되는 칸이 있다(`readOnly`). 저장이 도는 동안의 판정 이유 칸과, 범위의 원문을 읽기 전까지의 제안 문안 칸이다. 그 칸에는 캐럿을 옮기는 키가 없어서 Chromium은 화살표·`Space`·`Home`·`End`도 칸 밖 스크롤 상자에 준다. 화살표는 쪽을 40px씩(PDF를 넓게 확대했으면 옆으로도), `Space`는 한 화면씩 움직였고, Linux의 `Home`·`End`와 `Shift+Space`는 읽는 쪽을 바꿔 칸을 닫았다. 태블릿 시트에서는 패널이 움직였다. 그래서 읽기 전용 칸에서는 화살표·`Home`·`End`·`PageUp`·`PageDown`·`Space`·`Shift+Space`의 기본 동작을 모든 호스트에서 막는다. Firefox는 바깥을 움직이지 않고 캐럿만 옮겼는데, 그 캐럿도 이제 선 자리에 있다. 셋은 막지 않는다. 수정 키와 함께 눌린 키(`Shift+Home`은 칸의 선택이고 `⌘←`·`⌘↑`는 macOS의 칸 키다. 읽기 전용 칸에서도 Shift와 이동 키는 바깥을 움직이지 않으므로 브라우저에 맡긴다. Firefox는 선택을 넓히고, Chromium은 읽기 전용 칸에서 선택을 그대로 둔다. Ctrl·Alt·⌘는 호스트의 단축키라, 읽기 전용 칸의 `Ctrl+Home`·`⌘↑` 같은 키는 여전히 바깥을 움직일 수 있다), 보이는 것보다 많은 칸이 그 키의 쪽으로 아직 스크롤할 수 있을 때(칸 안을 스크롤하는 것은 칸의 일이다), 칸 밖의 같은 키다. **보이는 것보다 많은 칸도 끝에서는 막는다.** 칸 안 스크롤이 그 키의 방향 끝에 닿아 있으면 Chromium은 그 키를 칸 밖 스크롤 상자에 준다. 그래서 끝에 닿은 방향의 키는 위처럼 기본 동작만 막는다. 위 끝은 `scrollTop <= 0`, 아래 끝은 `scrollTop + clientHeight >= scrollHeight - 1`이고, `←`·`→`는 칸의 가로 끝으로 본다. 그쪽으로 스크롤할 여지가 있으면 칸이 스크롤하고 쪽은 그대로다. 끝에서 반대쪽으로 가는 키(맨 끝의 `↑`, 맨 위의 `↓`)는 칸의 일이라 막지 않는다. **쓸 수 있는 칸의 `PageUp`·`PageDown`은 칸 가운데서도 막는다.** Chromium은 그 키로 캐럿을 한 화면 옮기고 그 줄을 바깥 스크롤 상자의 위끝에 맞추므로, 칸이 스크롤할 수 있는 자리에서도 쪽이 움직인다. 그 대가로 긴 칸을 한 화면씩 넘기는 캐럿 이동은 없고, 화살표와 휠로 넘긴다. **읽기 전용 칸의 `PageUp`·`PageDown`은 칸 가운데서 뷰어가 칸을 한 쪽 넘긴다.** Chromium 157부터 읽기 전용 칸도 그 키로 캐럿을 한 화면(이유 칸에서 다섯 줄) 옮기고 바깥 스크롤 상자를 맞춰, 칸 가운데서 누른 두 키 모두 쪽이 188px 움직였다. 156까지는 칸만 스크롤했다. 그래서 기본 동작을 막고 칸을 Chromium의 한 쪽만큼(보이는 높이의 7/8, 정수 px) 그 방향으로 스크롤한다. 캐럿은 선 자리에 있고, 쪽은 움직이지 않는다. 읽기 전용 칸의 화살표는 Chromium 157부터 캐럿을 옮기고, 캐럿이 보이는 범위를 벗어날 때만 칸을 스크롤한다. 바깥은 움직이지 않으므로 칸의 일로 둔다. 쓸 수 있는 칸의 화살표와 `Space`는 칸의 끝에서도 바깥을 움직이지 않으므로 건드리지 않는다. 쪽 위·패널 위·분절 안의 같은 키는 그대로다(§판정 핀의 **키**, §조작 한눈에의 **분절 키보드**).
- **단축키는 칸이 초점을 받을 때만 가로챈다.** 짧은 화면은 패널의 글 칸(작성 패널의 메모, 수정, 답글)을 치는 동안 맨 위 줄을 숨긴다(`body.typing`). 이때 단축키는 줄을 다시 보이고 칸에 초점을 준다. 초점이 메모를 떠나므로 줄은 어차피 돌아온다. 칸이 초점을 받지 못하면, 즉 검색을 내놓지 않을 때(변경 보기, PDF 없음)나 칸의 줄이 다른 이유로 배치에서 빠졌을 때는 가로채지 않는다. 브라우저의 찾기가 뜨고 검색은 열지 않는다. 초점 없는 열린 검색은 남기지 않는다. 이전에는 짧은 화면에서 메모를 쓰다 Ctrl+F를 누르면 칸이 숨은 채 단축키만 잡혀, 친 질의가 메모에 들어가고 검색이 열린 채 남았으며 다음 Esc가 쓰던 선택을 버렸다(`SearchShortcutFocus`).
- **단축키는 F를 치는 키다.** 키가 라틴 글자를 치면 그 글자가 `f`일 때만 단축키다(`searchKey`). 드보락에서는 F 자리(물리 키 `KeyF`)가 `u`를 치므로 단축키가 아니고, `f`를 치는 Y 자리가 단축키다. 키가 라틴 글자를 치지 않으면(한글 입력기가 켜져 `ㄹ`을 치거나 입력기가 `Process`를 보내면) 물리 F 키가 단축키다. 한글 자판의 사용자가 입력기를 끄지 않고도 쓸 수 있게 하려는 것이다. Shift·Alt가 함께 눌렸거나 다른 플랫폼의 수정 키(Apple의 Ctrl, 그 밖의 ⌘)이면 단축키가 아니다.
- **Esc는 이번에 칸에 들어오기 직전에 초점이 있던 곳으로 초점을 돌려준다.** 칸에 밖에서 들어올 때마다(단축키, 클릭, Tab, 돋보기) 그 자리를 새로 기억한다. 칸 안에서 화살표 버튼으로 옮기는 것은 들어오는 것이 아니다. 창을 떠났다 돌아와 칸에 초점이 다시 오는 것도 아니다. 그래서 쪽 칸에서 Ctrl+F로 검색하고, 질의를 둔 채 목차 찾기 칸으로 갔다가 Ctrl+F로 돌아오면 Esc는 목차 찾기 칸으로 간다.
- **상자 곁 메모나 작성 패널에서 열었으면 그곳을 다시 보여 준다.** 결과로 스크롤하는 사이 선택 상자가 화면 밖으로 나가고 메모만 가장자리에 남았으면, Esc가 선택 상자를 [보기]가 마크를 두는 자리로 되돌려 메모를 그 곁에 두고 메모 칸에 초점을 준다(`searchBringBack`). 작성 패널의 메모 칸은 패널 안에서 보이는 자리로 스크롤한다. 그래서 쓰던 사람이 다음 Esc를 누르는 곳이 쓰던 곳이다. PDF로 보내면 다음 Esc가 쓰던 선택을 버렸다.
- **돌려줄 곳이 화면에 없으면 PDF로 간다.** 기억한 요소가 문서에서 빠졌거나, 그려지지 않거나, 숨었으면 PDF 스크롤 영역(`#left`)에 초점을 준다. 기억한 곳이 없을 때(마우스로 칸을 눌러 들어왔을 때)는 검색으로 이끄는 컨트롤(접힌 돋보기, 휴대폰의 `[3/25 ▾]`)이고, 그것도 없으면 PDF다. 초점은 닫힌 칸에 남지 않는다. 남으면 다음 Esc가 다시 검색 칸에 잡혀 뷰어의 Esc(선택 취소, 패널 접기)에 닿지 않는다. `#left`는 초점을 받는 동안만 `tabindex="-1"`이라 Tab 순서에 들어가지 않고, 초점 고리를 그리지 않는다(`#left:focus-visible`). 이름이 있는 영역(`role="region"`, `aria-label="PDF 쪽"`)이라 초점을 받으면 낭독기는 쪽의 글 대신 그 이름을 말한다. Esc가 키라서 고리가 PDF 영역 전체를 2px로 둘렀는데, 선택 모드의 테두리처럼 보였다. 다음 Tab이 초점을 옮긴 곳에 고리를 그린다(§뜻과 모양의 포커스).
- **검색 칸의 키는 뷰어의 다른 단축키에 닿지 않는다.** 열린 검색에서 Esc와 Enter는 검색 칸에서 멈춘다. 그래서 검색 칸의 Esc가 선택을 취소하거나 쓰던 메모를 버리지 않는다(§조작 한눈에의 Esc 순서는 검색 칸 밖의 Esc다). 닫히고 빈 검색(돋보기에 초점)에서는 끝낼 것이 없으므로 Esc가 뷰어의 것이다. `?`·Ctrl+`=`·Ctrl+`\`도 입력 칸에서는 글자이거나 브라우저의 것이다.
- **검색은 쓰던 것을 건드리지 않는다.** 작성 패널의 메모와 선택 상자, 상자 곁 메모, 선택 모드는 검색을 여닫아도 그대로다. 결과로 가는 스크롤은 쪽만 움직인다.
- **변경 보기에는 검색이 없다.** 들어가면 검색을 비우고 칸을 숨긴다. 거기 보이는 것은 비교 PDF나 소스 diff이고, 원고의 쪽이 아니기 때문이다. 원고로 돌아오면 빈 칸이 다시 보인다.
- 아무것도 치지 않은 칸에서 초점이 떠나거나 다른 곳을 누르면 칸은 평소 모습으로 돌아간다. 질의가 있으면 열린 채 남아 화살표를 쓸 수 있다.

### 찾은 곳 표시

- **결과는 놓인 줄마다 상자 하나다.** 한 줄 안의 결과는 상자 하나, 줄을 넘은 결과는 줄마다 하나씩이다(`searchBoxes`). 지금 결과이면 그 상자가 모두 지금 결과의 색이다. 상자는 쪽 안 비율 좌표이고 마크처럼 쪽 상자에 붙어, 확대하거나 폭을 다시 맞춰도 글자 위에 남는다(`searchPieceBox`, `searchBox`). 위아래는 글꼴의 ascent·descent이고(글꼴이 적지 않았거나 LibreOffice가 때로 그러듯 둘 다 0으로 적었으면 0.8과 −0.2), 좌우는 글자 조각의 폭을 그 안 글자들의 폭 비율로 나눈 값이다. 검색은 문서의 모든 쪽을 읽으므로 그리기 명령까지 읽지 않고 일반 글꼴로 비율을 어림한다. 그래서 한 줄이 통째로 한 조각인 라틴 글에서는 줄 가운데의 상자가 한두 글자 폭만큼 어긋날 수 있다. PDF.js 자체의 찾기 표시와 같은 정확도다.
- **색.** 결과는 `--search-hit`, 지금 결과는 `--search-hit-current`의 옅은 채움이고 지금 결과에는 같은 색 2px 고리를 더한다. 색만으로 가르지 않으려는 것이다. 두 토큰은 두 테마에서 값이 같다. 쪽은 테마와 무관하게 종이 색이기 때문이다. 채움은 곱하기 섞기라 종이 위의 글자가 검은 채 남는다. 상자는 입력을 받지 않아, 그 위를 끌어도 평소처럼 영역을 고른다.
- **보이는 쪽 근처에만 그린다.** 화면에서 한 화면 높이 안에 있는 쪽에만 상자를 두고, 멀어지면 걷는다. 흔한 글자를 긴 문서에서 찾아도 상자가 수천 개씩 쌓이지 않는다. 쪽을 하나 더 읽거나 다음 결과로 갈 때는 바뀐 쪽의 상자만 다시 그린다(`searchPaintPage`). 수는 문서 전체의 것이다. 질의를 비우면 쪽을 지켜보는 것도 멈춘다. 다음 질의는 그때 있는 쪽을 새로 지켜본다.
- **지금 결과로 가기.** 결과의 모든 줄이 PDF 영역의 가려지지 않은 부분(선택 모드 막대 아래, 시트와 검색 줄과 그 위 상태 줄 위, 겹친 패널 왼쪽)에 8px 여유를 두고 다 보이면 스크롤하지 않는다. 아니면 첫 줄이 그 부분의 위에서 30% 자리에 오되, 줄을 넘은 결과의 마지막 줄이 아래로 벗어나면 그만큼 더 올린다. 결과 전체가 그 부분보다 높으면 첫 줄을 그 부분의 위 8px에 둔다. 카드의 [보기]가 마크를 두는 자리와 같다. 확대한 쪽에서 옆으로 벗어나 있으면 가로로도 가운데에 온다.
- **겹친 패널 아래에는 결과를 두지 않는다.** 패널이 PDF 위에 겹치는 대역(`mid-overlay`)에서 패널이 열려 있고 질의가 있으면(`body.searching`) `#left`에 패널 폭만큼 `padding-right`를 준다. 작성 중의 규칙(§펼친 화면 레이아웃의 '고르는 중 가리지 않기')과 같은 규칙이다. 쪽이 패널 왼쪽 자리에 다시 맞춰지므로 쪽 오른쪽 끝의 결과도 패널 밑에 들어가지 않는다. 841×673에서 패널을 연 채 찾으면 쪽 오른쪽의 결과가 패널 밑에 보였고, 스크롤로는 꺼낼 수 없었다. 질의를 비우면 쪽이 원래 폭으로 돌아온다.

### 접근성

- 검색 칸은 이름이 `본문 검색`인 검색 랜드마크(`role=search`)다. 입력 칸(`type=search`)은 실제 `<label>`이 이름을 준다. 라벨 안의 잉크 기준(`#search-ref`)은 글자를 생성 내용(`::before`)으로 가져 이름에 들어가지 않는다.
- [이전 결과]·[다음 결과]·[검색 닫기]와 돋보기는 `aria-label`이 있는 버튼이다. 돋보기는 `aria-expanded`와 `aria-controls`로 칸을 가리킨다. 칸이 열린 동안 돋보기는 칸 밑에서 `visibility:hidden`이라, 화면 읽기 프로그램에도 열린 칸만 남는다. 닫으면 초점이 돋보기로 돌아온다.
- 결과는 늘 그려 두는 라이브 영역(`role=status`, polite)이 읽는다. 모든 쪽을 읽은 뒤와 결과를 옮길 때 `7개 중 4번째 · 2쪽`, 결과가 없으면 `결과 없음`이고, 읽지 못한 쪽이 있으면 `· 못 읽은 쪽 1`을 붙인다. 읽는 중에 늘어나는 수와 한글 조합 중의 결과는 읽지 않는다. 화면의 `n/m`은 `aria-hidden`이라 두 번 읽히지 않는다.
- 열린 칸이 덮은 이웃은 초점을 받지 않으므로(`visibility:hidden`) Tab과 Shift+Tab이 덮인 컨트롤에 멈추지 않는다.
- 문자열은 다른 UI처럼 한국어가 원본이고 영어는 메시지 표로 옮긴다(§뷰어 규칙을 바꿀 때).

확인은 [`test_viewer_search.py`](../../src/limn/viewer/tests/test_viewer_search.py)다. `SearchLogic`이 순수 함수를 node로, 나머지가 손으로 지은 PDF(헬베티카의 라틴 글과, 글자 대응표만 가진 글꼴의 한글)를 실제 Chromium에 띄워 본다. 세 쪽짜리 PDF 말고도 열네 쪽에 목차가 있는 원고와 문서 다섯 개를 띄우는 설정이 있어, 이동 시트의 행·꽉 찬 탐색 줄·겹친 패널을 재현한다. 시험은 사람이 하는 입력(키, 클릭, 탭, 입력기의 조합)으로 검색을 움직이고, 화면에 그려진 것과 화면 읽기 프로그램이 읽는 것(수, 라이브 영역, 상자, 초점, 픽셀)을 본다. 내부 상태를 보는 곳은 화면에 결과가 없는 셋뿐이다. 쪽을 그리는 중에 글자를 읽지 않는지, 같은 빌드의 글자를 다시 읽지 않는지, 읽기가 실패한 쪽을 다음 질의에 다시 읽는지는 PDF.js가 받는 글자 요청의 수로 잰다(`TEXT_GATE`).

## 끊긴 채 보기와 핀 쌓기

서버는 연구실 머신에서 계속 돌고, 사람은 휴대 기기로 테일넷을 거쳐 붙는다. 그 기기가 몇 시간 끊기는 일(비행)이 실제 사용 조건이다. 그래서 뷰어는 연결이 없어도 받아 둔 문서를 보이고, 그동안 찍은 핀을 그 브라우저에 쌓아 두었다가 연결되면 쓴다. 코드는 [`js/offline/flow.ts`](../../src/limn/viewer/js/offline/flow.ts)와 서비스 워커 [`sw.js`](../../src/limn/viewer/sw.js)다. 범위는 **새 핀 만들기**까지다. 완료·답글·메모 수정·판정은 쌓지 않는다. 그것들은 `base_rev` 충돌을 사람이 보고 풀어야 하는 일이라 몇 시간 뒤의 일괄 전송과 성격이 다르다.

**받아 두기.** [메뉴] → `오프라인으로 받기`가 **이 인스턴스의 모든 문서**를 연결 없이 읽을 수 있게 둔다. 비행 중에는 문서 사이를 오가기 때문이다. 받는 것은 페이지 자체, 페이지가 이미 같은 출처에서 불러온 파일(뷰어 스크립트·PDF.js·글꼴·KaTeX·Markdown 파싱 worker), 문서마다 지금 빌드의 PDF와 쪽 그림이다. 문서마다의 읽기(meta, 목차 번호, Markdown·텍스트 문서의 원문)와 모든 문서가 함께 쓰는 목록(문서, 핀, 휴지통, 사람)은 `api()` 로 읽어 그 답이 저장되게 한다(아래 저장해 둔 읽기). 캐시가 쓰기를 거절한 파일(저장 공간)은 받지 못한 파일로 센다. 받은 것으로 세면 쪽이 빠진 빌드가 다 받은 빌드로 기록되고, 따라가기가 마지막 온전한 빌드를 치운다. 파일 목록은 하드코딩하지 않는다. 페이지의 것은 `performance.getEntriesByType('resource')` 에서 읽고, 문서의 것은 그 문서가 화면에 있을 때 뷰어가 묻는 바로 그 주소로 짓는다(`offlineDocFiles`). 사본은 주소로 다시 찾기 때문이다. 파일은 워커에 12개씩 보내고 그때마다 상태 줄이 `받는 중… n/m` 을 말한다. 한 번에 다 보내고 3초를 기다리면 루프백에서는 되지만 테일넷 너머의 휴대 기기에서는 아직 받는 중인 것을 실패라고 한다. 문서마다 서버에 그 빌드를 7일간 붙잡아 달라고 한다(`POST /api/hold`, [build-sync.md](build-sync.md) §쪽 교체). 붙잡지 못해도(그 경로가 없는 옛 서버) 받아 두기는 실패가 아니고, 알림이 자리를 지킨다는 말만 뺀다. 끝나면 `오프라인 준비됨 · 문서 d개 · 파일 n개 · PDF의 자리를 7일간 지킵니다` 다.

**스스로 최신으로.** 한 번 누르면 그 인스턴스는 "받아 둔 인스턴스"가 되고(IndexedDB `limnOffline` 의 `state` 에 `kept` 기록: 문서마다 받아 둔 빌드, 그 빌드의 파일 주소, 붙잡기를 마지막으로 물은 때, Markdown·텍스트 문서는 원문 시각, 그리고 아직 치우지 않은 옛 빌드), 연결된 동안 사본이 스스로 최신을 따라간다. 재빌드 뒤 다시 누르지 않고 끊겨도 새 빌드를 붙잡은 채 떠나게 하기 위해서다. 누르지 않은 인스턴스는 아무것도 스스로 받지 않는다 — 원고가 기기에 남는 것은 사람이 고른 일이어야 한다. 따라가기는 조용하므로, 켜져 있는지는 [메뉴]의 [오프라인으로 받기] 줄 끝이 말한다: 받아 둔 인스턴스면 `받아 둠`, 아니면 아무것도 없다(`offKeptShow`). 따라갈 신호는 따로 묻지 않는다. 뷰어가 이미 받는 meta 답(라이트 폴링의 것 포함)이 문서마다 지금 빌드를 말하고, 그 답이 지나는 `offStash` 가 받아 둔 것과 견준다. 방문을 시작할 때도 기록을 읽어 한 번 견준다. 받아 둔 빌드가 뒤처졌거나, 붙잡기를 다시 물을 때가 됐거나(하루에 한 번, 붙잡기는 7일), 치울 옛 빌드가 있으면 10초 동안 더 바뀌지 않기를 기다렸다가 한 번 따라간다. 빌드가 잇달아 바뀌면 마지막 것만 받는다. 아무것도 뒤처지지 않았으면 요청도 저장소 읽기도 없다. 따라가기는 누를 때 하는 일을 문서 하나에 대해 조용히 하는 것이다 — meta와 목차 번호를 읽어 저장하고, 새 빌드의 PDF와 쪽 그림을 워커에 받고, 새 빌드를 붙잡는다(`POST /api/hold`). Markdown·텍스트 문서는 원문을 다시 읽어 저장한다. 서버 목록에 새로 든 문서도 받고, 빠진 문서는 건드리지 않는다. 규칙은 다섯이다.

- **새 것이 다 온 뒤에만 옛 것을 치운다.** 새 빌드의 파일이 하나라도 오지 않았거나 붙잡기에 답이 없으면(`5xx`, 연결 없음) 새 빌드를 기록하지 않고, 옛 빌드의 사본을 그대로 둔다. 반쯤 받은 빌드로 옛 사본을 지우면 비행기에서 볼 것이 없다. 반쯤 받은 파일은 옛 빌드 목록에 "이 브라우저가 붙잡지 않음"으로 적어 두었다가 서버가 더는 그 빌드를 보이지 않을 때 치운다. 서버가 지금 보이는 빌드의 사본은 치우지 않는다. 붙잡기 경로가 없는 옛 서버의 `404`, 이미 사라진 빌드의 `404`, 붙잡을 수 없는 역할의 `403` 은 답이다. 따라가되 붙잡는 것이 없을 뿐이다.
- **치우는 것은 이 기기의 사본과 이 브라우저 몫의 붙잡기뿐이다. 쌓인 핀이 가리키는 빌드는 둘 다 두고 붙잡기를 이어 간다.** 옛 빌드는 워커의 캐시에서 그 주소의 사본을 지운다(워커의 `drop` 메시지, 문서의 PDF와 쪽 그림만, `offlineDocFiles` 가 지은 바로 그 주소로). 붙잡기는 **붙잡은 쪽마다** 센다([api.md](api.md) `POST /api/hold` 의 `holder`). 브라우저는 제 이름 하나를 만들어 `state` 에 두고(`offHolderId`, 탭과 방문이 같은 이름을 쓴다) 모든 붙잡기에 싣는다. 치우는 옛 빌드는 제 몫만 놓는다(`days: 0` 과 그 이름). 같은 사람의 다른 기기가 끊긴 채 그 빌드에 핀을 쌓고 있으면 그 기기의 몫이 빌드를 지킨다 — 이 브라우저는 자기 큐만 볼 수 있어서, 빌드 전체를 놓으면 그 핀들이 자리를 잃는다. 놓지 않고 쌓아 두는 것도 답이 아니다. 문서당 붙잡기는 8개까지라, 따라간 빌드가 쌓이면 끝이 가장 이른 붙잡기가 밀려나고 그것이 다른 기기의 것일 수 있다. 서버가 몫을 세지 않으면(meta에 `hold_holder` 가 없는 옛 Limn) 아무것도 놓지 않고, 다시 묻지만 않아 7일 뒤 저절로 끝나게 둔다. 놓기에 답이 없으면 그 빌드를 옛 빌드 목록에 두었다가 다음에 놓는다. 반쯤 받아 붙잡은 적 없는 빌드는 놓을 몫이 없다. 큐에 그 문서·그 빌드에 그려진 레코드가 하나라도 있으면 사본도 두고 붙잡기를 하루에 한 번 다시 묻는다(`offFree`). 그 레코드는 그 빌드로 되짚어야 하기 때문이다. 문서가 적히지 않은 레코드는 모든 문서의 그 빌드를 지킨다. 큐를 읽지 못하면 아무것도 치우지 않는다 — 빈 큐로 읽으면 기다리는 핀의 빌드를 치운다.
- **조용하다.** 성공도 진행도 알리지 않는다. 실패하면 30초부터 두 배씩(30분까지) 기다렸다가 다시 하고, 새 빌드가 보이면 바로 다시 한다. 세 번 잇달아 실패하면 그 방문에 한 번 `오프라인용 받기를 마치지 못했습니다 — 다시 시도하세요` 와 [다시 시도]를 보인다. 연결이 끊겨 멈춘 것은 실패로 세지 않는다.
- **끊긴 동안, 누른 받기가 도는 동안에는 하지 않는다.** 문서 하나를 시작하기 전마다 본다. 화면의 문서를 다른 빌드로 바꾸는 것은 뷰어가 이미 하는 일이고, 따라가기는 다음 방문의 사본만 바꾼다.
- **끊긴 채 다시 연 탭은 다 받아 둔 빌드로 열린다.** 저장해 둔 meta 읽기는 마지막에 읽은 것이라, 서버가 막 넘어간 빌드 — 화면이 그리기 시작했을 뿐이거나 따라가기가 아직 다 받지 못한 빌드 — 를 가리킬 수 있다. 그 빌드로 열면 쪽 그림이 군데군데 없다. 그래서 문서를 받아 둔 것으로 기록할 때 그 빌드를 받은 meta를 함께 적고(`kept` 기록의 `meta`), 저장본으로 meta를 답할 때 마지막 읽기의 빌드가 받아 둔 빌드와 다르면 받아 둔 쪽의 meta로 답한다(`offKeptMeta`). 받아 둔 적 없는 인스턴스·문서, 빌드가 없는 Markdown·텍스트 문서, 같은 빌드에서는 마지막 읽기 그대로다.
- **한 번에 하나다.** 한 탭 안에서는 첫 `await` 앞에서 표시를 세운다. 같은 브라우저의 탭들은 캐시와 저장소를 함께 쓰므로 Web Lock(`limn-offline-follow`)을 비어 있을 때만 잡아, 한 탭이 따라가는 동안 다른 탭은 하지 않는다. Web Lock이 없는 브라우저에서는 기록을 한 트랜잭션으로 읽고 써서(`offKeptUpdate`) 서버에 **나중에 물은** 빌드가 이기고, 진 빌드의 파일도 옛 빌드 목록에 들어가 치워진다(`offKeptWith`). 그래서 둘이 함께 따라가도 하나가 따라간 것과 같은 자리에 닿는다.

**답이 없는 서버는 끊긴 서버다.** 닿지 않는 서버가 늘 요청을 거절하지는 않는다. 인터넷이 없는 테일넷에서는 이름이 그대로 풀리고 요청이 터널로 들어간 뒤 아무것도 돌아오지 않는다 — 시스템이 연결을 포기할 때까지 1분 넘게 기다린다. 비행 중의 기기가 바로 이 상태다. 끊김을 가르는 모든 판단은 요청이 **실패하는 것**에 걸려 있으므로, 기다리기만 하는 요청은 뷰어를 "연결됨"에 세워 둔다: 라이트 폴링은 실패를 세지 못하고, 드래그의 작성 패널은 열리지 않고, 저장은 끝나지 않고, 아무것도 큐에 닿지 않는다. 그래서 끊김을 가르는 요청에는 기다림의 한도가 있고(`api()` 의 `wait`, [`js/platform/api.ts`](../../src/limn/viewer/js/platform/api.ts)의 `API_WAIT`), 한도를 넘긴 요청은 끝내고 닿지 않은 서버와 똑같이 다룬다.

| 요청 | 한도 | 넘기면 |
| --- | --- | --- |
| 라이트 폴링, 큐 전송을 시작하는 물음 | 8초 | 폴링 실패 하나로 센다(둘이면 연결 끊김) |
| 저장본이 있는 읽기(부팅 경로의 일곱) | 8초 | 저장본이 답하는 때이면 저장본으로, 아니면 실패로 |
| 드래그의 되짚기 | 8초 | 끊긴 채의 선택으로 연다 |
| 새 핀 저장 | 10초 | 큐에 넣는다(아래 쌓기) |
| 핀에 쓰는 그 밖의 요청(완료, 확인, 다시 열기, 수정, 답글, 풀기, 삭제, 되살리기, 영구 삭제)과 짝 문서 잇기 | 10초(여러 핀을 한꺼번에 확인할 때는 15초) | 실패로 알린다 |
| 큐 전송의 요청, 붙잡기 | 30초 | 답 없는 전송으로 다룬다 |

핀에 쓰는 요청의 한도는 부르는 쪽이 아니라 `api()`가 준다(`POST /api/pin`으로 시작하는 주소). 부르는 곳마다 적게 하면 빠뜨린 동작이 1분 넘게 아무 말도 하지 않는다. 답 없이 끝난 완료·확인·다시 열기·풀기·되살리기·영구 삭제는 서버가 이미 했을 수 있으므로 목록을 다시 읽는다. 핀이 누른 대로 되어 있으면 실패 글을 거두고 한 것으로 알린다([`js/pins/flow-unanswered.ts`](../../src/limn/viewer/js/pins/flow-unanswered.ts)의 `reloadAfterWrite`). 확인은 [`test_viewer_pin_write_wait.py`](../../src/limn/viewer/tests/test_viewer_pin_write_wait.py)다.

한도를 주지 않은 요청(재빌드, 리비전의 diff와 빌드)은 서버가 걸리는 만큼 기다린다. 본문이 오다가 연결이 끊긴 답도 답이 아니다. 요청 하나가 답 없이 끝나면 뷰어는 그것을 적어 둔다(`API_OUT`). 어떤 요청이든 답을 받으면 지운다. 그동안에는 두 가지를 기다리지 않는다. 드래그는 서버에 묻지 않고 바로 끊긴 채의 선택으로 열리고(폴링이 두 번을 세기 전에도), 저장본이 답하는 때의 읽기는 요청 없이 저장본으로 답한다. 방문의 첫 읽기들은 차례로 나가므로, 하나씩 한도를 다 기다리면 화면이 그만큼씩 늦게 그려진다. 라이트 폴링은 늘 묻고, 그 답이 이 상태를 끝낸다.

**캐시는 네트워크가 답하지 못할 때만 답한다.** 서비스 워커는 같은 출처의 `GET`을 늘 네트워크로 먼저 보내고, 성공한 응답의 사본을 둔다. 사본은 네트워크가 실패했거나, 사본이 있는 요청에 4초 안에 답을 시작하지 않았거나, 답의 본문이 4초 넘게 멈췄을 때만 쓰인다. 답이 오는 중에 연결이 끊기면 머리만 오고 본문은 끝나지 않는데, 페이지에 넘긴 답은 되돌릴 수 없다. 그래서 사본이 있는 요청의 답은 워커가 끝까지 읽은 뒤에 넘긴다(조각마다 4초). 사본이 없는 요청은 전과 같이 흘려 넘긴다. 한 번 그렇게 답하면 20초 동안은 사본이 있는 요청을 묻지 않고 사본으로 답한다 — 다시 연 탭이 파일마다 4초씩 기다리지 않게 하기 위해서다. 네트워크의 어떤 답이든 그 창을 닫는다. 사본이 없는 요청은 전과 같이 네트워크를 기다린다. 페이지는 부팅의 첫 읽기 전에 워커에게 지금 그 창 안인지 묻고(`down` 메시지), 그렇다면 저장본에서 바로 시작한다. 그래서 연결된 동안 낡은 화면을 보는 일은, 사본이 있는 파일에 서버가 4초 넘게 답하지 못한 직후의 20초로 한정된다. **`/api/*`는 사본을 두지도, 사본으로 답하지도 않는다.** 낡은 핀 목록이 지금 목록으로 읽히면 안 되기 때문이다. 페이지는 모든 문서에 같은 HTML이고 문서는 쿼리(`?doc=`)로 고르므로, HTML 응답은 쿼리와 무관하게 한 키로 둔다. 페이지가 불러오는 스크립트(`/viewer.js?v=<내용 키>`)는 다른 정적 파일처럼 주소째 사본을 두므로, 사본으로 연 페이지는 그 페이지가 가리키는 판의 스크립트를 받는다. 사본은 응답을 넘기기 전에 뜬다. 넘긴 뒤에는 본문을 이미 읽기 시작해 복제할 수 없다.

**다시 연 탭은 저장해 둔 읽기로 그린다.** 긴 비행에서 휴대 기기는 탭을 버린다. 다시 열면 페이지는 사본으로 오지만 문서 읽기는 API라 사본이 없다. 그래서 부팅 경로의 읽기 일곱(`/api/meta`·`/api/docs`·`/api/pins`·`/api/pins/dropped`·`/api/people`·`/api/outline-labels`·`/api/source`)은 마지막 답을 그 브라우저에 저장해 두고(IndexedDB `limnOffline`의 `state`), 네트워크가 답하지 못한(거절했거나 한도를 넘긴) 그 읽기만 저장본으로 답한다. 규칙은 다섯이다.

- 저장본이 답하는 때는 둘뿐이다. **이 방문의 첫 읽기들**(다시 연 탭은 그것 말고 그릴 것이 없다)과 **연결이 끊긴 것으로 확인된 동안**(라이트 폴링이 두 번 실패했거나 브라우저가 네트워크가 없다고 할 때. 비행 중 문서 전환이 여기에 든다)이다. 연결된 동안 실패한 읽기는 전과 같이 실패다. 핀 읽기는 `핀 읽기 실패`와 [다시 시도]를 보이고 다음 폴링이 다시 읽으며, Markdown 원문은 안내를 보이고 다시 묻는다. 그 실패를 저장본으로 답하면 성공으로 읽혀 낡은 목록이 남고 아무도 다시 묻지 않는다.

- 저장하는 것은 서버가 **성공(2xx)으로 답했고 본문이 있는** 답뿐이다. 호출자가 스스로 다루겠다고 한 거절(그리기 한도를 넘은 Markdown 문서의 413)은 문서가 아니다. 저장하면 다음 방문에 빈 문서로 열린다. 나중에 온 거절이 앞서 저장한 좋은 답을 덮지도 않는다.
- 저장 기록은 스스로 성공이라고 말해야 한다. 상태가 없거나 2xx가 아닌 기록은 쓰지 않고 지운다.
- 정기 조회(평소 `light=1`, 초안 입력 후 `light=0`)와 쓰기는 저장 대상에서 제외한다. 정기 조회가 실패해야 상태 줄이 연결 끊김을 말한다.
- `loadPins()`는 두 읽기가 모두 답해야 목록을 적용하므로, 둘 다 대상에 있어야 한다. 대상 목록은 부팅 경로의 읽기와 정확히 같고, 테스트가 그것을 지킨다.

저장본으로 그린 화면은 상태 줄이 한 번 알린다: `연결이 없어 hh:mm에 읽어 둔 화면입니다 — 핀을 찍으면 쌓였다가 연결되면 반영됩니다`. 서버가 다시 답하면 그 알림을 거두고 핀 목록을 다시 읽는다. 라이트 폴링은 판 번호를 비교하므로, 저장본의 판이 서버의 판과 같아도 읽도록 기준을 비운다.

**끊긴 채의 선택.** 드래그의 되짚기(`POST /api/pick`)가 서버에 닿지 못하면(거절, 한도 8초, 또는 끊긴 것을 이미 알아 묻지 않은 경우) 선택 상자를 지우지 않는다. 작성 패널은 줄이 없는 선택으로 열린다. 보기 전용 PDF의 영역 선택과 같은 모양이라 범위 사다리·원문·제안 수정·판정이 꺼진다. 작성 패널의 자리 줄은 파일 이름 없이 `쪽 N 영역`, 메모 팝오버의 자리는 `N쪽 · 영역 · 글자 포함`이고(파일은 보낼 때 정해진다), 배지는 `보기 전용`이 아니라 `오프라인`이다. 메모 칸은 연결된 때와 같은 자리에 열린다: 상자 옆 메모 팝오버(접힌 패널, 휴대폰 시트를 내린 때 포함)나 작성 패널이다. 끊긴 것을 이미 알아 서버에 묻지 않은 경우에도 선택이 서기 전에는 고르는 중(`COMPOSE.picking`)을 끄지 않는다. 먼저 끄면 팝오버는 선택도 고르는 중도 없다고 보고 바로 닫힌다. 이 사이에 누른 [핀 저장]은 선택이 선 뒤 이어서 큐에 담긴다. 서버의 답을 기다리는 동안 누른 저장 대기는 닿지 못한 순간 취소되고, 메모와 선택은 남아 다시 누르면 된다. 이 실패는 `위치 찾기 실패`로 알리지 않는다(`api()` 의 `quietUnreached`). 상태 줄이 `연결이 끊겨 줄은 뒤에 찾습니다`라고 다음 일을 말하는데, 실패 배너가 그 옆에 서면 두 말이 어긋난다. 다시 고르기(되짚기)와 Markdown·텍스트 문서에는 이 길이 없어 실패를 그대로 알린다. 인용 글자는 열려 있는 PDF에서 읽는다(쪽의 글자를 읽는 곳은 `pdf/flow.ts`의 `pageText` 하나다, §읽기와 세기). 한 단에서 여러 줄의 글을 골랐으면 획 대신 그 줄들을 감싼 상자를 담는다(`keptRegion`). 획은 첫 글자와 끝 글자를 잇는 좁은 띠일 수 있는데, 보낼 때 서버가 상자 안에서 인용을 다시 읽어 줄마다 몇 글자만 남기 때문이다. 서버가 거절한 되짚기(상태 코드가 있는 답)는 전과 같이 실패다. 판정과 제안 수정은 쌓지 않고, 눌러도 저장하지 않으며 그 까닭을 작성 패널의 배너가 말한다. 제안 수정은 쓸 때 원문과 대조하는데 그때의 원문이 쓰던 때의 것이 아닐 수 있다. 스위치를 끄면 메모만 쌓인다.

**쌓기.** [핀 저장]은 연결이 없거나(라이트 폴링이 두 번 실패했거나 브라우저가 네트워크가 없다고 하거나) 선택에 줄이 없으면 핀을 큐에 넣는다(IndexedDB `limnOffline`의 `pins`). 온라인으로 보낸 일반 핀의 저장 요청이 한도(10초)까지 답을 받지 못하면 큐에 **시도한 레코드**로 넣는다. 네트워크가 바로 끊기면 저장 여부를 키로 확인하고, 확인할 수 없으면 [다시 저장]을 준다. 연결이 끊긴 동안 [다시 저장]으로 같은 요청을 큐에 넣을 때도 앞서 보낸 키(`idem`)와 누르기 전의 가장 큰 핀 번호를 함께 기록한다. 큐는 쓰기에 앞서 그 핀이 이미 들어갔는지 먼저 묻는다(아래 보내기). 판정과 제안 수정이 든 저장은 큐가 받지 않으므로 전과 같이 실패로 알린다. 큐에 쓴 것은 트랜잭션이 커밋된 뒤에야 쓴 것이다(`offIn`). 요청이 성공한 뒤에도 커밋에서 되돌려질 수 있고(저장 공간), 그때 쓴 것으로 답하면 작성 패널이 닫히고 메모가 사라진다. 저장 중 표시는 큐가 답할 때까지 둔다. 그 전에 풀면 저장을 한 번 더 눌렀을 때 같은 선택이 다른 키로 둘 쌓인다. 레코드는 **드래그 자체**를 담는다: 쪽, 쪽 대비 비율 상자(`frac`), 그 빌드에서 그 쪽의 지면 크기(pt), 빌드 이름, 인용, 메모, 종류, 담당, @태그다. 되짚기가 이미 답한 줄은 쓰지 않는다. 사람이 없는 동안 원고가 바뀌므로, 그 줄 번호를 나중에 쓰면 핀이 지금 그 자리에 있는 글에 붙는다. Markdown·텍스트 문서의 핀은 쪽이 없고 줄이 곧 자리라, 레코드가 줄과 **그 줄의 글**을 담는다. 글은 탭이 가진 원문에서 읽으므로, 고른 뒤 그 원문이 새 판으로 바뀌었으면 그 번호로 읽지 않는다. 쌓지 않고 작성 패널의 배너가 `고른 뒤 원고가 바뀌었습니다. 자리를 다시 골라 주세요`라고 말한다. 레코드마다 쓰기의 키(`idem`)를 하나 짓는다. 큐는 그 브라우저의 것이고 새로고침·탭 닫기·재시작을 넘어 남는다. 200개까지다. 넘으면 더 쌓지 않고 그 까닭을 말한다. 상태 줄은 `오프라인 핀 N개 · 연결되면 반영합니다`를 보이고(§모바일 레이아웃의 상태 순서에서 연결 끊김 다음), 쌓은 직후에는 그 핀의 점선 표시에 칩 `쌓아 둠 [되돌리기]`가 6초 있고, 누르면 그 레코드를 뺀다. 저장한 핀의 칩과 자리와 규칙이 같다(§알림 자리). 휴대폰의 상태 줄은 점 하나라, 거기 두면 누를 사람이 알 수 없기 때문이다. 쪽 표시가 없는 줄 핀(Markdown·텍스트 문서)의 칩은 고른 줄 바로 아래에 선다. 레코드가 큐에서 나가면(보냈거나 목록에서 버렸으면) 칩도 사라진다. 버린 핀을 되살리는 것은 그 행의 [되돌리기] 하나다. 이미 보내기 시작한 레코드는 핀이 서버에 있거나 있을 수 있으므로 빼지 않고 `이미 보낸 핀이라 되돌리지 못했습니다`라고 말한다. 보내지 않았는데 큐에 없는 레코드(목록에서 버렸거나 [다시 찍기]로 뺐거나 같은 브라우저의 다른 탭이 처리한 것)는 `쌓인 핀 목록에 이미 없어 되돌리지 못했습니다`라고 말한다. 브라우저가 큐를 열어 주지 않으면 레코드가 그대로 남아 나중에 나가므로 `되돌리지 못했습니다 — 이 브라우저가 오프라인 보관을 막고 있습니다`라고 말하고, 쌓인 핀의 개수와 행도 마지막으로 읽은 대로 둔다.

**쌓인 핀을 보고 버리기.** 큐를 읽을 때마다(`offlineSync`가 `offlineUiSync`를 부른다) 쌓인 핀이 쪽 위와 핀 패널에 그려진다([`js/offline/view.ts`](../../src/limn/viewer/js/offline/view.ts)). 큐에서 읽은 값은 쌓기가 쓰는 모양의 레코드일 때만 쌓인 핀이다(`isQueuedPin`). 아닌 값은 세지도 그리지도 보내지도 않고 저장소에 그대로 두며, 지우지 않는다. 그 값이 이름을 대는 빌드는 따라가기가 치우지 않는다. `state`의 기록(`wrote`, 저장해 둔 읽기, `kept`, `holder`)과 워커의 답도 쓰는 쪽의 모양으로 거른다. 모양이 아닌 기록은 없는 것으로 읽는다. 저장해 둔 읽기가 아니면 답하지 않고 네트워크에 묻는다. 받아 둔 기록이 아니면 받은 적 없는 것으로 따라가지 않고, 다음 [오프라인으로 받기]가 그 위에 새 기록을 쓴다. 쪽 위의 표시는 **지금 문서의, 지금 화면의 빌드에 그려진**(`build`가 `META.pages_build`와 같은) 레코드만 그 `frac` 자리에 그린다. 빌드가 다르면 좌표가 다른 지면의 것이라 그리지 않고, 문서에 없는 쪽, 쪽 밖으로 나가는 상자, 쪽이 없는 줄 핀(Markdown·텍스트 문서, `page`가 `null`이고 `lines`가 있다)도 그리지 않는다. 아직 서버에 없는 핀이라 저장된 마크와 갈리게 그린다. 테두리는 회색 점선(`--muted-foreground`)에 옅은 바탕이고, 저장된 마크의 번호 배지 자리에 번호 대신 시계 아이콘을 단 흰 원이 선다. 보류된 핀은 테두리와 배지가 경고색이고 배지가 삼각형이다. 상태는 아이콘과 이름(`쌓인 핀 — 목록에서 보기`·`보류된 핀 — 목록에서 보기`)이 말하고 색만으로 가르지 않는다. 테두리는 누름을 쪽으로 흘려보내 그 위에서도 새 드래그가 되고, 배지만 누름을 받아 패널의 그 행을 보이고 깜빡인다. 배지를 누른 것은 선택을 시작하지 않는다. 핀 표시를 숨기면(§핀 표시 숨기기) 저장된 마크와 함께 숨는다. 페이지 상자가 새로 만들어지면(새 빌드, 문서 전환) 새 상자에 다시 그린다(`#doc`의 자식 변화). 핀 패널에는 큐가 비지 않은 동안 맨 위에 `쌓인 핀 N` 구획(`#sec-queue`)이 선다. 머리는 다른 구획과 같은 접기 버튼이고 보류가 있으면 `보류 M` 배지가 붙는다. 행은 지금 문서의 것부터 쌓인 순서대로, 다른 문서의 것은 그 뒤에 문서 이름과 함께 선다. 행마다 상태(시계와 `대기`, 삼각형과 `보류`), 자리(`3쪽`이나 `intro.md 12–14줄`, 누르면 그 쪽이나 그 문서로 간다), 보류면 그 사유(빈 사유는 `위치를 찾지 못했습니다`), 다른 빌드에서 찍었으면 그 말, 끈 자리의 글(두 줄), 메모(세 줄에서 접는다)가 있다. 행은 균일한 점선 테두리의 상자이고 한쪽 강조선은 없다. 동작은 둘이다. [버리기]는 레코드를 큐에서 빼고 그 자리에 되돌리기 줄을 남긴다. 상태 줄에서는 쌓인 핀 개수가 다른 메시지보다 앞서 되돌리기가 `+N` 뒤에 숨기 때문이다. 줄은 6초(`NOTICE_MS`)를 살고 마우스가 올라 있는 동안 멈추며, [되돌리기]가 같은 레코드를 같은 번호로 되돌린다. [다시 찍기]는 레코드를 빼고 그 메모·@태그·종류·담당을 작성 칸에 둔다. 다음 드래그가 그 메모로 새 핀이 된다(다음 선택을 기다리는 초안, §패널 정리). 보낸 적이 있고 답을 받지 못한 레코드(`sent`)는 [다시 찍기]가 받지 않는다. 그 핀이 서버에 이미 있을 수 있어, 빼서 다시 찍으면 둘이 된다. 다음 전송이 서버에 키로 묻고, 서버가 그 키의 핀이 없다고 답하면 그 표시를 걷는다. 작성 칸에 다른 메모가 있으면 덮지 않고 그 까닭을 말한다. 다른 문서의 레코드는 그 문서로 바꾼 뒤 둔다. 이것도 그 자리에 되돌리기 줄을 남기고, 되돌리면 메모가 작성 칸에서 빠진다. 브라우저가 큐에서 빼 주지 않으면 두 동작 모두 그 까닭을 말하고 행을 그대로 둔다. 되돌리기 줄도 세우지 않고 메모도 옮기지 않는다 — 레코드가 남은 채 메모를 옮기면 핀이 둘이 된다. 그사이 메모가 바뀌었거나(이미 저장했으면) 다른 문서로 옮겼으면 되돌리지 않는다. 작성 칸의 메모는 화면에 있는 문서의 초안이라, 다른 문서에서 지우면 그 문서의 초안을 지운다. 큐를 보내는 중에는 둘 다 기다리라고 말하고 아무것도 하지 않는다. 데스크톱(펼친 화면) 상태 줄도 쌓인 핀 항목을 싣는다(`statusShown`). 쌓인 핀을 세는 칩이 없어, 그 줄이 아니면 넓은 화면에는 개수를 볼 곳이 없다. 확인은 [`test_viewer_offline_ui.py`](../../src/limn/viewer/tests/test_viewer_offline_ui.py)다.

**보내기.** 연결이 돌아오면(라이트 폴링의 복구, `online` 이벤트, 부팅, 상태 줄의 [지금 반영]) 큐를 쌓인 순서대로 보낸다. 전송은 한 번에 하나다. 전송이 도는 동안 새로 쌓인 핀은 그 전송이 끝난 뒤 바로 이어서 보낸다. 쌓인 핀의 행에서 버리거나 [다시 찍기]로 뺀 핀을 [되돌리기]로 큐에 다시 넣을 때도, 연결돼 있으면 바로 보낸다. 보내기 전에 서버에 지금 무엇을 할 수 있는지 묻는다(라이트 meta). 마지막으로 들은 것은 지금의 것이 아니다 — 저장본으로 그린 탭은 이번 방문에 들은 것이 없고, 서버는 키를 모르는 판으로 되돌려졌을 수 있다. 답이 없으면 아무것도 보내지 않는다. 보내는 동안 이 탭의 되돌리기나 같은 브라우저의 다른 탭이 뺀 레코드는 보내지 않고, 보류로도 다시 넣지 않는다(`offMark`: 아직 있는 레코드만 한 트랜잭션에서 고쳐 쓴다). 진행 표시는 첫 `await` 앞에서 세운다. 같은 tick에 방아쇠 둘이 당겨져도 같은 레코드를 두 번 읽지 않는다. 레코드마다 자리를 새로 찾는다. 그림 문서의 되짚기가 요소를 답하면 핀에 그 요소(`el`)와 요소의 상자를 싣는다. 온라인 저장과 같다 — 요소 없는 핀은 요소가 옮겨져도 따라가지 못한다. 드래그는 **그려진 그 빌드로** 되짚고(`pdf_build`), 그 답으로 핀을 쓴다. 되짚기나 원문 읽기의 답에 든 판(`src_mtime`)을 함께 보내므로, 그 답과 쓰기 사이에 바뀐 원고는 서버가 따라간다([api.md](api.md) §고른 판 (`src_mtime`)). 따라가지 못하면 서버가 거절한 레코드처럼 까닭과 함께 보류다. Markdown·텍스트 문서의 줄은 지금 원문에서 찾는다(`linesWhere`). 같은 번호에 같은 글이 있으면 거기다. 아니면 그 줄들이 함께 서 있는 곳이 원문에 하나뿐일 때 거기다 — 위에 글이 더해지거나 빠진, 가장 흔한 변화다. 글이 바뀌었거나 옮겨진 뒤 두 곳에 서 있으면 보류다. 답에 파일이 없으면(보기 전용 PDF, 코드 없이 그린 그림 요소) 영역 핀으로 쓴다. 자리를 찾지 못한 레코드(그 빌드가 없음, 상자도 비율도 없음)는 지우지 않고 보류로 표시해 센다: `오프라인 핀 N개 · M개는 확인이 필요합니다`(서버가 거절한 레코드도 보류이므로 자리만 말하지 않는다). 0으로 채운 상자로 되짚지 않는다. 그것은 쪽의 모서리로 풀린다.

**같은 핀을 두 번 쓰지 않고, 쓰지 않은 핀을 지우지 않는다.** 답을 받지 못한 전송은 서버에 들어갔을 수 있다. 서버가 쓰기를 키로 안다고 말하면(meta의 `pin_idem`, 라이트 폴링에도 실린다) 레코드를 답이 올 때까지 같은 키로 보낸다. 같은 키는 같은 핀이라, 두 번째 시도의 답이 첫 시도가 만든 핀을 가리킨다([api.md](api.md)의 `POST /api/pin`). **이미 시도한 레코드는 자리를 찾기 전에 키만으로 묻는다**(`replay_only`). 첫 시도가 핀을 만들고 답만 잃었는데 그사이 자리가 사라졌을 수 있기 때문이다 — 붙잡은 빌드가 만료됐거나, 그 핀을 처리한 쪽이 그 줄을 고쳤거나. 자리부터 찾으면 그 레코드는 보류로 빠져 키를 써 보지 못하고, 핀은 서버에 있는데 레코드는 큐에 남는다. 조회 요청은 아무것도 쓰지 않는다. `200`과 `replay: true`, 양의 정수 핀 번호를 함께 받으면 저장된 것으로 보고 큐에서 뺀다. `409 idem_unknown`을 받으면 자리를 찾아 전송을 이어 간다. 그 밖의 답이 오거나 답을 잃으면 시도 표시와 레코드를 그대로 둔다. 시도는 하기 전에 레코드에 적는다. 요청 자체를 거절한 답(`4xx`)은 시도 표시를 걷고 서버가 한 말과 함께 보류로 남기며, `5xx` 는 거절이 아니라 표시를 남긴다. 두 길은 서로에게 필요한 것을 남긴다. 키로 보내는 길도 시도할 때의 가장 큰 핀 번호를 적고 쓴 핀 번호를 기록한다(자기는 읽지 않는다). 서버가 되돌려지면 다음 방문은 찾는 길로 가는데, 그 둘이 없으면 오래된 닮은 핀이나 쌍둥이 레코드의 핀이 그 레코드를 대신 끝낸다. 키를 모르는 옛 서버에서만 큐 전송이 목록에서 핀을 찾는다. 전송이 여럿일 수 있어 다음 규칙이 함께 있어야 한다.

- **시도한 레코드만 찾는다.** 전송 시도는 하기 전에 레코드에 적는다(요청 중에 탭이 닫혀도 되찾을 수 있어야 한다). 보낸 적 없는 레코드는 무엇과 닮았든 쓴다.
- **`4xx`만 쓰지 않은 것이다.** 요청이 쓰기 전에 거절된 것이므로 시도 표시를 걷는다. 응답 없음과 `5xx`·게이트웨이의 502·504는 쓰기가 끝난 뒤에도 올 수 있으므로 표시를 남긴다.
- **시도한 뒤에 생긴 핀만 후보다.** 레코드는 시도할 때의 가장 큰 핀 번호를 적어 두고(`topPinId`), 그보다 새 핀만 대조한다.
- **자리는 핀의 종류대로 비교한다.** 줄 핀은 파일과 줄, 영역 핀은 쪽과 상자(허용 오차 `1e-6`)다. 쪽만 보면 한 쪽의 둘째 상자가 첫째 핀으로 읽힌다.
- **이 큐가 쓴 핀은 다른 레코드의 것이 아니다.** 쓴 핀 번호를 `state`의 `wrote`에 두고 대조에서 뺀다. 남은 레코드들의 가장 작은 기준 번호보다 큰 것만 남기고, 큐가 비면 비운다.

찾는 길에는 남는 경우가 하나 있다. 두 레코드가 모두 답을 잃고 둘 다 실제로 쓰였으면 하나를 되찾고 하나를 다시 써서 같은 핀이 둘이 된다. 키를 아는 서버에서는 없다. 사라지는 쪽이 아니라 겹치는 쪽으로 틀리게 둔 것이다. 겹친 핀은 보이고 지울 수 있지만 사라진 핀은 보이지 않는다.

**기기에 남는 것과 한계.** 받아 둔 PDF·쪽 그림·저장한 읽기·쌓인 핀은 그 기기의 브라우저 저장소에 있다. 원고가 그 기기에 남는다는 뜻이다(쪽 그림과 PDF는 전에도 브라우저 HTTP 캐시에 1년 있었다). 서비스 워커는 보안 컨텍스트에서만 등록된다(§브라우저 알림의 보안 컨텍스트와 같다). iOS Safari는 저장 공간이 모자라면 사이트 저장소를 비울 수 있다. 홈 화면에 추가해 쓰면 그 위험이 준다. 다른 탭이 옛 판의 저장소를 열고 있으면 새 판이 필요할 때 놓아 준다(`versionchange`). 브라우저가 열린 저장소를 스스로 닫으면(사이트 데이터를 지웠을 때 등) 다음에 읽거나 쓸 때 다시 연다. 새로고침하지 않아도 그 뒤에 찍은 핀은 쌓인다.

**확인.** [`test_viewer_offline_queue.py`](../../src/limn/viewer/tests/test_viewer_offline_queue.py)가 서빙된 함수를 node로 꺼내 큐 전송(순서, 자기 빌드로 되짚기, 영역 답, Markdown 줄 찾기, 키로 보내기, 시도 표시와 `4xx`·`5xx`, 기준 번호, 쓴 핀 기록, 보류, 동시 전송, 다른 탭), 저장해 둔 읽기(성공만 저장, 거절이 좋은 답을 덮지 않음, 상태 없는 기록, 라이트 폴링과 쓰기), 저장본이 답하는 때(첫 읽기와 끊긴 동안만, 연결된 중의 실패는 실패, 서버가 다시 답하면 거둠), 저장 대상 목록(`loadPins`의 읽기 전부, 부팅 경로와 일치), 따라가기(뒤처진 문서만, 다 받은 뒤에만 기록, 쌓인 핀의 빌드 보호, 제 몫만 놓기와 몫을 세지 않는 서버, 하루 한 번 다시 묻기, 탭 둘, 실패의 기다림), 받아 둔 빌드의 meta로 답하기, 저장소와 워커에서 읽은 값의 가드를 본다. [`test_viewer_offline_ui.py`](../../src/limn/viewer/tests/test_viewer_offline_ui.py)는 쌓인 핀의 화면을 실제 뷰어에서 본다(쪽 위 표시와 그 거르개, 패널의 행, [버리기]와 되돌리기, [다시 찍기]와 보낸 적 있는 레코드, 험한 레코드, 쌓인 핀이 아닌 레코드). 기다림의 한도는 같은 node 검사가 요청 함수에서 본다(한도에 끝나는 읽기, 본문이 오지 않는 읽기, 답 없는 요청 뒤의 첫 읽기들, 한도 없는 요청은 끝내지 않음). 서비스 워커가 사본으로 답하는 것, 네트워크 없이 다시 연 탭, 답이 없는 서버는 가짜 호스트로 서빙하는 브라우저 검사 하네스로는 볼 수 없어(보안 컨텍스트가 아니라 워커가 등록되지 않는다), 실제 소켓에 서버를 띄우는 [`test_viewer_offline_live.py`](../../src/limn/viewer/tests/test_viewer_offline_live.py)가 맡는다([verification.md](verification.md) §실제 소켓의 브라우저 테스트).

## 디자인 토큰과 컴포넌트

색·radius·글자·간격은 [shadcn/ui](https://ui.shadcn.com)의 **체계(토큰 이름·역할·변형 이름)만** 빌린 한 벌의 토큰으로 쓴다. 같은 역할의 버튼과 배지가 곳마다 조금씩 달라지지 않게 하려는 것이다. React·Tailwind·빌드 단계·CDN은 없다. CSS는 `src/limn/viewer/css/` 조각을 이은 인라인 `<style>` 하나이고(§뷰어 규칙을 바꿀 때), 배포는 패키지 설치뿐이다.

### 토큰

테마 색 리터럴은 **두 테마 블록**(`:root` = 다크, `:root[data-theme=light]` = 라이트) 안의 변수 정의에만 있다. 테마와 무관한 색 — 브랜드 색 `--limn-*`과 이름표 위 글자 `--brand-foreground` — 은 세 번째 척도 블록에만 있다. 가드가 블록을 가려 본다(`FrontendDesignTokens.test_a_colour_in_the_wrong_block_is_caught`). 규칙은 모두 `var(--…)`를 쓴다. 옅은 채움(선택 상자·마크·위험 버튼 바탕 등)은 `color-mix(in srgb, var(--토큰) N%, transparent)`로 만든다. 중립색은 zinc 계열이다.

| 묶음 | 토큰 | 쓰임 |
| --- | --- | --- |
| 면 | `--background`·`--foreground` | PDF 영역 바탕(다크는 먹색, 라이트는 흰 쪽과 구별되는 밝은 회색)과 기본 글자 |
| 면 | `--sidebar` | 오른쪽 패널·시트·도구 줄·sticky 머리 |
| 면 | `--card`·`--card-foreground` | 핀 카드·작성 패널·배너 |
| 면 | `--popover`·`--popover-foreground` | 대화상자·알림 |
| 면 | `--muted`·`--muted-foreground`·`--subtle-foreground` | 옅은 면(kbd)·흐린 글자·더 흐린 글자(삭제한 핀) |
| 면 | `--field`·`--code` | 입력 칸 바탕·원문(`pre`) 바탕 |
| 동작 | `--primary`·`--primary-foreground`·`--ring` | 주요 동작·선택·포커스 링(라이트는 주홍색, 다크는 밝은 산호색) |
| 메모 | `--note-paper`·`--shadow-note`·`--quote-ink` | 원고 위 메모와 선택한 카드의 바탕·그림자, 원문 인용 글자 |
| 동작 | `--secondary`·`--secondary-foreground` | 채운 보조 버튼·셈 배지 |
| 동작 | `--accent`·`--accent-foreground` | hover 면 |
| 동작 | `--destructive`·`--destructive-foreground` | 삭제·오류 |
| 선 | `--border`·`--border-seam`·`--border-strong`·`--input`·`--outline-bg`·`--grabber` | 구분선·구획 이음선(아래 §구획 이음선)·강조 선(배지 테두리)·컨트롤 테두리·outline 버튼 바탕·시트와 패널 손잡이 막대(글자색 50%, 두 테마 모두 `--sidebar` 대비 3:1 이상, `FrontendColourRoles`) |
| 상태 | `--success`·`--warning`(+`-foreground`) | 알림 아이콘·경고 글자 |
| 상태 | `--status-open`·`--status-claimed`·`--status-review`·`--status-closed`·`--status-dropped`·`--status-warning` | 마크·열림 점 / 처리 중 점 / 검토 대기 점 / 완료 아이콘 / 삭제 아이콘 / 위치 잃음·늦어짐·다시 열림(§상태 표현) |
| 기타 | `--tooltip`·`--tooltip-foreground`·`--shadow-color`·`--shadow-page` | 툴팁·그림자 색·쪽 그림자 |
| 종이 | `--paper` | 참조 카드에서 쪽을 오려 붙인 자리의 바탕(§PDF 참조 미리보기). 쪽은 테마와 무관하게 종이 색이라 두 테마의 값이 같다 |
| 검색 | `--search-hit`·`--search-hit-current` | 쪽 위에 그리는 검색 결과의 채움과 지금 결과의 채움·고리(§본문 검색). `--paper`처럼 두 테마의 값이 같다. 마크의 초록(`--status-open`)·청색·경고 호박색과 겹치지 않게 따로 둔다 |
| 인스턴스 | `--brand`·`--brand-foreground` | 이름표 색(`--accent` 인자로 서버가 채움, 테마와 무관)·그 위 흰 글자. 맨 위 띠·[메뉴] 이름표의 점·탐색 줄의 현재 문서 밑줄에만 칠하고, 수 배지에는 쓰지 않는다. 붉은 수 배지는 읽지 않은 알림이나 오류로 읽힌다(이동 시트의 현재 문서 수는 중립 `--secondary`) |
| 브랜드 | `--limn-ink`·`--limn-ver`·`--limn-bone`·`--limn-cream` | Limn 브랜드 색. `limn-brand.js`의 `COLOR`과 같은 값이다(먹·주·뼈종이·미색). 테마와 무관해 세 번째 `:root` 블록에 있다. 주는 로고의 점에만 쓴다 |
| 브랜드 | `--mark-tile`·`--mark-stroke` | 로고의 타일·획. 라이트는 뼈종이·먹, 다크는 먹·미색이다(§마크와 파비콘) |

**흐린 글자는 작은 글자다.** `--muted-foreground`와 `--subtle-foreground`는 상대 시각·이름·중립 배지·쪽 번호·줄 번호처럼 11–12px로 쓰는 보조 글자라, 두 테마 모두 실제로 놓이는 모든 면(바탕·입력·원문·카드·패널·팝오버, 배지와 분절 트랙의 `--muted`·`--secondary`, hover와 현재 행의 `--accent`, 변경 줄의 더한 줄·뺀 줄·핀 범위 줄, 칠한 커밋 행, 알림 띠)에서 4.5:1 이상이다. 가장 낮은 짝은 `--accent` 위의 더 흐린 글자(커밋 행 hover의 짧은 해시, 발췌 문맥 줄 hover의 줄 번호)로 밝은 테마 4.7:1, 어두운 테마 4.8:1이다. 밝은 테마의 더 흐린 글자가 zinc-500(`#71717a`)보다 짙은 `#63636b`인 것은 zinc-500이 hover의 `--accent`와 변경 줄 위에서 4.5:1에 못 미치기 때문이다. 중립 배지(`--muted` 위 `--muted-foreground`, 예: `이전 판정 · #4로 대체됨`)는 한눈에 읽히도록 두 테마 모두 7:1 이상이다. 흐린 글자를 밝혀도 위계는 남긴다. 카드 위 대비로 글자는 흐린 글자의 1.5배, 흐린 글자는 더 흐린 글자의 1.25배 이상이다. 세 규칙의 토큰 짝은 `FrontendColourRoles`가 지킨다.

**작은 글자는 불투명도로 더 흐리게 그리지 않는다.** 한 단계 더 흐리게 할 글자는 다음 토큰을 쓴다. 불투명도로 덜어 낸 글자는 토큰 짝이 지키는 4.5:1을 잃고, hover의 `--accent`나 `--primary`처럼 짙은 면에서는 더 잃는다. 그래서 발췌 문맥 줄의 번호(`.xp-row.ctx .ln`)는 불투명한 더 흐린 글자이고, 버튼 안 단축키(`.kh`, [핀 저장]의 `Ctrl+Enter`)는 버튼 글자색 그대로 굵기(400)와 크기(12px)로만 이름과 가른다. 토큰 짝만으로는 이런 자리를 놓친다. 규칙이 토큰을 목록에 없는 면에 놓거나 불투명도로 덜어도 짝 검사는 통과하기 때문이다. 그래서 `RenderedSecondaryContrast`([`test_viewer_contrast.py`](../../src/limn/viewer/tests/test_viewer_contrast.py))가 화면을 그린 그대로 읽는다. 원고·그림·리뷰어 PDF와 문서 여럿, 목차가 있는 PDF, 판정 단어를 두고 두 테마에서 화면을 연다. 데스크톱과 휴대폰에서는 모든 장면을, 펼친 폴더블에서는 목록을 연다. 장면은 카드(제안 수정의 경고 줄도)·완료 행·휴지통·알림 띠·목차·문서 줄과 그 팝오버·이동 시트·검색·작성 패널의 발췌와 판정 줄과 제안 수정(첫 원문 읽기 전의 읽기 전용 편집기도)·쪽 판정 줄·변경 보기의 커밋 목록과 diff·핀이 하나도 없는 인스턴스의 안내다. 작성 패널은 열린 핀과 겹친 범위에서 이름이 같은 두 사람 가운데 하나를 부르는 메모도 쓴다. 미리보기 줄이 덧붙이기와 따로 저장을 가르고 이름 옆에 로그인을 단다. 마우스 hover와 키보드 초점은 실제로 일으킨다. 읽는 글자는 글자 노드(SVG 글자는 `fill`), `::before`·`::after`가 만든 글자, 입력 칸의 값과 자리 표시 글이다. 각 글자의 색과 그 아래 조상들의 바탕·불투명도, 글자를 그리는 가상 요소(자리 표시 글 포함)의 바탕·불투명도를 브라우저가 칠하는 순서대로 합성해, 작은 글자는 4.5:1, 큰 글자는 3:1 이상인지 본다(비활성 컨트롤의 글자는 WCAG처럼 뺀다). 가상 요소나 아래 어느 요소의 바탕 그림·그라데이션·마스크·필터·혼합, SVG 글자의 그라데이션 채움이나 선, 읽지 못하는 색 공간의 글자색·바탕색은 이 합성으로 칠할 수 없다. 그런 것이 있는 글자는 그것을 지닌 요소가 모두 이유와 함께 `UNPAINTED`에 적혀 있지 않으면 실패다. 가장 가까운 하나만 보지 않는다. `UNPAINTED`에 적힌 요소는 걸음이 읽는 글자 아래에 실제로 있어야 한다. 흐린 토큰으로 글자색을 정하는 규칙(그 토큰에 이르는 사용자 정의 속성을 거쳐도 같다)과 불투명도를 주는 규칙은 모두 이 걸음이 실제로 쓴 규칙이거나, 걸음이 닿지 않는 이유와 함께 `NOT_WALKED`에 적힌 규칙이어야 한다. 적힌 규칙은 아이콘, 비활성·대기 중 컨트롤, 글자가 받지 않는 부모의 기본색과 비어 있을 때만 걸리는 입력 칸의 색, 픽스처가 그리지 않는 상태다. 적힌 규칙의 색은 같은 선택자의 불투명도를 곱해 평평한 면과 `--accent` 위에서 글자 4.5:1(아이콘 3:1)을 지킨다. 이 보조 검사는 조상의 불투명도와 상태 바탕을 모르므로, 그릴 수 있는 규칙은 걸음에 넣는다. 새 규칙은 둘 중 하나로 분류될 때까지 검사를 깨뜨린다.

### 구획 이음선

탐색 줄(`#doc-nav`)·목차(`#outline`)·메인 패널 머리(절 표시줄 `#section-strip`, 변경 보기의 `#revision-head`·`#revision-controls`)·오른쪽 패널의 도구 줄(`#bar1`·`#bar2`)은 모두 `--sidebar` 한 면이라, 라이트 테마에서 `--border`(zinc-200) 한 줄만으로는 서로 이어져 보였다. 이 구획들이 **맞닿는 가장자리**는 1px 선을 `--border-seam`으로 긋는다. 값은 `--border`와 `--border-strong` 사이다(라이트 `#bfbfc5`, 다크 `#3f3f45`). 면 색을 더하지 않고 그림자도 쓰지 않는다. 구획 *안쪽*의 구분선(카드·목록 행·대화상자)은 그대로 `--border`다.

- **자리**: 탐색 줄 아래, 목차 오른쪽, 절 표시줄 아래, 오른쪽 패널의 왼쪽과 그 도구 줄들 아래, 변경 보기의 머리·도구 줄 아래. 태블릿에서는 같은 규칙이 있는 가장자리에만 건다: 문서 옆 패널의 왼쪽 손잡이(`#grip`)와 그 아래 동작 줄 위, 목차 오버레이 오른쪽, 가로 짧은 띠의 도구 줄 아래, 시트 높이의 탐색 줄 아래. 폰은 탐색 줄·목차가 없고 시트 위 선(`--border-strong`)이 이미 있어 바뀐 데가 없다.
- **이음선은 자리를 차지하지 않는다**: 탐색 줄 아래 선은 테두리가 아니라 박스 밖 `box-shadow:0 1px 0`이고(테두리는 44px 줄 안의 가운데 맞춤을 0.5px 옮긴다), 데스크톱 목차 오른쪽 선은 안쪽 `inset -1px 0 0`이다(목차가 240px와 안쪽 폭을 그대로 갖는다). 그림자로 그린 선은 뒤따르는 면(목차·절 표시줄·손잡이·쪽 그림자)이 덮지 못하게 탐색 줄을 `position:relative;z-index:7`로 올린다(데스크톱과 시트 높이. 중간 폭에서는 탐색 줄이 이미 `fixed`다).
- **지키는 시험**: `FrontendResponsiveBrowser.test_the_panels_meet_on_a_seam_one_step_stronger_than_the_border`가 두 테마·데스크톱·태블릿 세 띠에서 각 가장자리의 계산된 선(테두리 또는 그림자)이 `--border-seam`이고 그 값이 `--border`와 `--border-strong` 사이임을 보고, 그 자리를 스크린샷 한 픽셀로 찍어 실제로 그 색이 칠리는지 본다. 계산값만 보면 뒤따르는 면이 덮은 선을 놓친다.

테마와 무관한 척도는 세 번째 `:root` 블록에 있다.

| 척도 | 값 |
| --- | --- |
| radius | `--radius-sm` 4px(배지·kbd·작은 막대) · `--radius` 6px(버튼·입력·툴팁) · `--radius-lg` 10px(카드·대화상자·시트 모서리·셈 알약). 원형 점·아바타·스피너만 `50%`, 모서리를 없앨 때만 `0` |
| 글자 | `--text-xs` 11px(배지·쪽 번호, 터치에서는 12px) · `--text-sm` 12px(작은 버튼·보조 글자) · `--text-base` 13px(버튼·입력·알림) · `--text-lg` 14px(본문, 터치 버튼) · `--text-xl` 16px(대화상자 제목, 터치 입력 — iOS 확대 방지) |
| 간격 | `--space-1..6` = 4·8·12·16·20·24px. padding·margin·gap은 모두 이 토큰으로 쓰고, 음수는 `calc(-1 * var(--space-N))`이다. 1–2px 머리카락 선·광학 보정만 리터럴로 둔다. `--list-end` 32px는 핀 목록 마지막 카드 아래 여백이다(패널 아래 끝에서 떨어져 스크롤이 끝나게). 가드 `FrontendSpacingGrid`·`RawCssValues` |
| 컨트롤 높이 | `--control-h-sm` 24 · `--control-h` 28(도구 줄 `--tb-h`) · `--control-h-md` 32(그림 위에 뜨는 마우스 누름, 쪽 판정 줄) · `--control-h-lg` 36(동작 줄) · `--control-h-touch` 44 · `--hit` 44(터치 히트 상자, §모바일 레이아웃) · `--ctl-touch` 40(터치 도구 줄) · `--ctl-touch-sm` 36(터치 작은 컨트롤, 폰 시트에서는 32) · `--row-h` 48 · `--row-h-touch` 56(두 줄 목록 행 — 변경 보기의 커밋 목록) · `--row-h-sm` 32(마우스가 고르는 한 줄 메뉴 행 — 문서 목록 팝오버, 터치는 `--hit`) · `--mark-badge` 15(마크 번호의 지름, 터치에서도 같다) · `--mark-hit` 24(마크 배지의 누름 영역, 터치에서는 `--hit`) · `--check` 16(체크 상자의 그린 크기, 터치에서도 같다 — 누름은 감싼 `label`이 맡는다) |
| 줄 상자 | `--line-label` = 글자 크기 × 1.4를 가장 가까운 짝수 px로(`round(1.4em, 2px)`: 11·12px → 16, 13px → 18, 14px → 20) — 버튼·배지·목차 행 같은 컨트롤의 라벨 · `--line-field` = × 1.55를 짝수 px로 — 한 줄 입력 칸. 줄 상자가 정수라 컨트롤의 높이가 정수 픽셀이고, 짝수라 짝수 높이의 컨트롤 안에서 라벨 상자가 정수 픽셀에서 시작한다. 비율 그대로면(12px × 1.4 = 16.8) 컨트롤 높이에 소수가 붙고, 그 아래의 모든 상자가 픽셀 사이에서 시작한다. 그러면 같은 라벨이 상자의 y 소수부에 따라 한 픽셀 위나 아래로 그려진다. 메모·스레드 같은 본문 글의 줄 높이는 이 토큰을 쓰지 않는다 |
| 그림자 | `--shadow-sm`·`--shadow`·`--shadow-lg` |
| 검색 칸 폭 | `--search-w` 240 · `--search-min` 200 · `--search-open` 240(터치 336) · `--search-q-min` 80(터치 120). 평소 폭, 접히기 전의 가장 좁은 폭, 열린 동안의 폭, 열린 칸에서 질의가 보이는 가장 좁은 폭(§본문 검색) |
| 글꼴 | `--font-sans`(담은 Pretendard Variable이 먼저, §글꼴)·`--font-mono` |

몇 자리는 격자 안에서 좁은 값을 고른다. 데스크톱 [PDF 재빌드]는 좌우 4px다. 8px면 348px 기본 패널에서 [?]가 둘째 줄로 떨어진다. 보관함 첫 줄 틈은 4px이고 줄 범위(`.loc`)는 줄어들지 않는다. 긴 참조(`paper PR #236; code P…`) 옆에서 `L890-L897`이 `L89`로 잘리지 않게 하려는 것이다.

### 컴포넌트

| 컴포넌트 | 클래스 | 쓰는 곳 |
| --- | --- | --- |
| 기본 버튼 | 변형 클래스 없음 | 도구 줄과 카드의 일반 동작. 평소에는 투명하고 마우스를 올리면 중립색으로 채운다 |
| 버튼 default | `.btn-default` | [핀 저장], 편집 [저장], [이 위치로 바꾸기], 원고가 바뀐 뒤 데스크톱의 [PDF 재빌드]와 상태 줄의 [재빌드] |
| 보조 버튼 | `.btn-secondary` | 배율, 취소, 상태 안내. 기본 버튼과 같은 바탕을 쓴다 |
| 강조 글자 버튼 | `.btn-soft` | 완료와 확인. 글자에 강조색을 쓴다 |
| 버튼 ghost | `.btn-ghost` | [원문 펼치기], 카드 접기, 알림·안내 닫기, 위치 줄의 [복사] |
| 버튼 destructive | `.btn-destructive` | 카드의 [삭제] — 카드 안에서는 바탕 없는 위험 색 글자(hover에만 옅은 틴트). 가장 눈에 띄는 버튼이 되지 않는다 |
| 크기 | 기본(28px) · `.btn-sm` · `.btn-icon`(정사각형, `.btn-sm`과 함께면 24px) | 카드·보관함·대화상자 버튼은 sm, 아이콘만 있는 버튼은 icon. 터치에서는 모두 44px 이상 |
| 배지 | `.badge`(= 옅은 채움, 테두리 없음) · `.badge-default` · `.badge-secondary` · `.badge-destructive` · `.badge-claimed`(+`.late`) · `.badge-warning` | 카드 배지, 도구 줄 상태 칩(원고가 더 새롭습니다·PNG 보기·연결 끊김·빌드 오류), 셈(`.dcnt` = secondary 알약), 문서 칩(`.dchip`), 참조(`.arc-ref`)·보기 전용 표시(`.dvo`)·그림 문서 표시(`.dfig`) |
| 카드 | `.card` | 핀 카드(`.pin.card`) |
| 입력 | `input`·`textarea` | 메모·쪽 칸. 도구 줄 쪽 칸은 버튼 높이(`--tb-h`) |
| 체크 상자 | `.ck`(안에 `input type=checkbox`와 Lucide `check`·`minus`) | 검토 대기의 결과 줄과 [모두 고르기] (§스레드와 검토). 브라우저마다 다르게 그리는 기본 상자 대신 토큰으로 그린다 |
| 분절 | `.seg`(범위 사다리와 담당 줄은 `.seg.lad` 안의 `.lad-t`) | 작성 패널·편집 카드의 종류·담당과 범위 사다리, 핀 목록의 순서, [메뉴]의 테마·언어, 이동 시트의 `[원고 \| 변경사항]`, 그림 문서 변경 보기의 `[이전 \| 지금]`. 모두 같은 모양이다(`SegmentedControl`) |

**분절 컨트롤은 하나다.** 공통 `.seg`는 한 트랙 안에 선택지를 나란히 놓고 선택된 칸만 `--popover` 바탕과 `--primary` 글자로 표시한다. 설정의 도구 탭·변경사항의 표시 형식·선택 방식·그림과 원문 전환도 이 모양을 쓴다. 탭과 전환 버튼은 `aria-pressed`로 현재 선택을 알린다. 트랙 높이는 36px, 안쪽 칸은 28px다. 그림자나 테두리를 겹치지 않는다. 터치에서는 그려진 칸이 낮아도 44px 누름 영역을 유지한다.

**라디오 묶음은 Tab 한 자리다.** 값을 고르는 분절은 라디오 묶음(`role="radiogroup"`, 칸은 `role="radio"`와 `aria-checked`)이다. 작성 패널과 편집 카드의 종류(`#c-kind`·`.e-kind`)·담당(`#c-assign`·`.e-assign`)·범위 사다리(`#c-levels`·`.e-levels`), [메뉴]의 테마(`#m-theme`)·언어(`#m-lang`), 이동 시트의 `[원고 | 변경사항]`(`#ns-view`), 변경 보기의 `[이전 | 지금]`(`#revision-side`), 접근 관리의 역할(`보기`/`편집`)이 그렇다. 키는 WAI-ARIA 라디오 묶음의 기본을 따른다(`main.ts`).

- 분절 전체가 Tab 한 자리다. Tab은 고른 칸으로 들어가고, 다음 Tab은 분절을 떠난다. Shift+Tab도 같다. 고른 칸만 `tabindex="0"`이고 나머지 칸은 `-1`이다(roving tabindex). 고른 칸이 끈 칸이거나 숨었으면 첫 칸이 그 자리다.
- 분절 안에서 →·↓는 다음 칸으로, ←·↑는 앞 칸으로 초점을 옮기며 그 칸을 바로 고른다. 끝에서는 반대 끝으로 돈다. Home·End는 첫 칸과 끝 칸이다. 끈 칸과 숨은 칸은 건너뛴다.
- 옮기는 키는 그 칸을 누르는 것과 같은 길로 고른다. 그래서 테마는 키를 누르는 대로 바뀐다. 키가 이미 고른 칸에 닿으면(고른 첫 칸에서 Home) 초점만 옮기고 누르지 않는다. 고른 칸을 다시 누르는 것은 새 선택이 아니다.
- 고르는 순간 맥락이 바뀌는 분절은 키가 고르지 않는다. [메뉴]의 언어는 고르면 페이지를 다시 열고, 휴대폰 이동 시트의 `[원고 | 변경사항]`은 보기를 바꾸고 시트를 닫는다. 초점을 옮기기만 해도 그렇게 되면 키로 둘러볼 수 없다(WCAG 3.2.2). 그래서 이 둘은 탭 목록의 수동 활성화처럼 ←/→·Home·End가 초점만 옮기고, Enter·Space(칸을 누르는 것)가 고른다. 둘러보는 동안 Tab 자리는 초점을 따라가 Tab이 한 번에 분절을 떠나고, 초점이 분절을 떠나면 다시 고른 칸이 Tab 자리다. 구분은 마크업의 `data-seg-manual`이 한다.
- Tab 자리는 분절을 그리거나 고른 칸이 바뀌는 곳마다 다시 정한다(`roveSegment`). 레이아웃을 읽지 않으므로, 닫힌 패널 안에서 그린 분절도 보이기 전부터 한 자리다.
- 칸을 새로 그리는 분절이 셋 있다. 담당 줄은 고를 때와 메모가 바뀔 때마다(`assigneeRowHtml`), 범위 사다리는 범위가 바뀔 때마다(`drawLadder`. 발췌에 없는 끝 줄과 이웃 줄을 읽어 와야 하는 범위면 그 줄이 온 뒤 한 번 더, `excerptFetch`), 패널 폭은 고를 때와 레이아웃이 바뀔 때마다(`renderSizeSegment`) 그린다. 그러면 초점을 가진 칸이 문서에서 빠져 초점이 body로 떨어진다. 방향키로 둘러보던 것이 끊기고, 고른 칸에서 Enter·Space를 눌러도 그랬으며, 다음 Tab은 페이지 처음부터 다시 갔다. 그래서 세 곳은 그리기 전에 초점이 몇째 칸에 있었는지 적어 두고(`segmentFocusAt`), 다시 그린 뒤 같은 자리의 칸으로 초점을 돌려준다(`keepSegmentFocus`, 칸이 줄었으면 마지막 칸). 분절이 사라졌으면 그대로 둔다.
- 돌려준 초점은 새 초점이 아니다. 키로 옮겨 온 초점이면 키보드 초점처럼 설명 상자를 띄우고, 누름 뒤면 띄우지 않는다(`focusGivenBack`, §설명과 접근성). 마우스로 고른 칸을 발췌 줄이 늦게 와서 다시 그리면, 포인터가 이미 떠난 뒤에 돌려준 초점이 그 칸의 설명을 띄웠다. 그 상자는 3초 넘게 남아 범위 설명 줄과 겹침 알림의 버튼을 덮었다.
- 가로로 스크롤하는 분절(범위 사다리와 담당 줄)의 스크롤 상자는 `tabindex="-1"`이다. Firefox는 내용이 넘친 스크롤 상자를 그 자체로 Tab 자리로 만들어, 넘친 사다리는 상자와 고른 칸 두 자리였다(1024×768 편집 카드의 상자 271px, 내용 281px). 키로 고른 칸은 상자 안에 다 보이게 스크롤한다(`revealSegment`). 그래도 두 칸 사이 틈이나 상자 가장자리를 누르면 상자가 초점을 받는다. 그 초점은 묶음의 Tab 자리(고른 칸)로 넘긴다. 설명은 띄우지 않는다(`passLadderBoxFocus`, `focusGivenBack`). 상자에 초점이 남으면 Firefox에서는 다음 Tab이 페이지 처음(`#nav-toc-toggle`)에서 다시 시작했다.

확인은 [`test_viewer_segment_keys.py`](../../src/limn/viewer/tests/test_viewer_segment_keys.py)다. Chromium과 Firefox에서, 그려진 모든 라디오 묶음이 고른 칸 하나만 Tab 자리인지 본다. 테마 분절에서는 →·←·Home·End·↑·↓가 초점과 고름을 함께 옮기고 끝에서 도는지, Tab과 Shift+Tab이 한 번에 분절을 떠나는지, 끈 칸을 건너뛰는지, 이미 고른 칸에 닿은 키가 누르지 않는지 본다. 언어와 휴대폰 이동 시트의 보기는 키가 초점만 옮기고(누름 0, 페이지·보기·시트 그대로) Enter와 Space가 고르는지, Tab이 떠난 뒤 고른 칸이 다시 Tab 자리인지 본다. 작성 패널의 종류 줄은 메모 칸 뒤 Tab 한 자리이고 →가 질문을 고르는지, 담당 줄은 칸을 새로 그려도 초점이 같은 자리에 남는지, 편집 카드는 열 때 종류 줄과 담당 줄이 한 자리씩이고 담당 줄의 →가 초점을 지키는지 본다. 크기 조절은 패널과 아래 시트의 경계에서 Space로 순환하고 초점을 유지하는지 본다. 범위 사다리는 작성 패널과 편집 카드에서 키마다 범위가 그 칸의 줄이 되는지 본다. 발췌가 읽는 줄을 붙잡아 두었다가 놓아 사다리를 늦게 다시 그리게 하고, 마우스로 고른 칸에는 설명이 대기하지도 뜨지도 않는지, 키로 고른 칸에는 그 칸의 설명이 뜨는지 작성 패널과 편집 카드에서 본다. 사다리 둘과 담당 줄을 가장 넓은 칸보다 24px 넓게 좁혀 넘치게 하고, End·Home이 고른 칸을 상자 안에 다 보이는지, Tab과 Shift+Tab이 한 자리씩인지 본다. 상자에서 `tabindex="-1"`을 빼면 Firefox에서 실패한다.

모양만 정하는 표시 전용 클래스(`.p`·`.x`·`.ghost`·`.ib`·`.ico`·`.tag`·`.t`, `.tag.claim`)는 쓰지 않는다. `.b-close`·`.b-drop`·`.arc-b` 같은 이름은 역할 표시로 남고, 모양은 변형 클래스가 정한다. 버튼처럼 눌리지만 모양이 다른 것도 있다. 분절 컨트롤(`.seg`), 범위 발췌의 줄(`.xp-row`), 구획 머리(`.arc-head`), [원래 요청] 글자 버튼(`.arc-orig-t`, 밑줄)이다. 이들은 같은 토큰을 쓰는 별도 모양이다.

### 컴포넌트 규격

새 컨트롤은 아래 규격 중 하나를 그대로 쓴다. 규격의 값은 모두 토큰이고(§토큰), 화면마다 높이·여백·색을 따로 주지 않는다. 데스크톱(마우스) 높이와 터치 높이는 따로 정하지 않아도 된다. 기본 `button` 규칙과 `@media (pointer:coarse)` 규칙이 함께 준다. 높이를 따로 주는 선택자를 새로 만들면 그 컨트롤만 다른 높이가 된다. 변경 PDF 배율 버튼(`#revision-zoom`)이 데스크톱에서 44px가 되어 옆의 28px 버튼과 어긋난 것이 그 예다.

| 컴포넌트 | 높이 | 안쪽 여백 | 반지름 | 색·상태 토큰 |
| --- | --- | --- | --- | --- |
| 버튼 primary(`.btn-default`) | `--control-h` 28 · 터치 `--hit` 44 | `--space-1` `--space-3` · 터치 `--space-2` `--space-3` | `--radius` | `--primary`·`--primary-foreground`. hover는 `--primary` 88%. 대기 중(`data-pending`)은 `--primary` 70%. 패널마다 하나만 둔다 |
| 버튼 secondary(`.btn-secondary`) | 같음 | 같음 | `--radius` | `--secondary`·`--secondary-foreground`, 테두리 없음. hover는 `--secondary` 88% + `--foreground` |
| 버튼 outline(변형 없음) | 같음 | 같음 | `--radius` | `--outline-bg`, 테두리 `--input`. hover는 `--accent`·`--accent-foreground` |
| 버튼 ghost(`.btn-ghost`) | 같음 | 같음 | `--radius` | 바탕·테두리 없음. hover는 `--accent` |
| 작은 버튼(`.btn-sm`) | `--control-h-sm` 24 · 터치 `--hit` 44 (`min-height`) | 2px `--space-2` | `--radius` | 변형 토큰을 그대로 쓴다. 글자 `--text-sm`. 라벨은 대문자 높이로 다듬어 가운데 둔다(§글자 가운데) |
| 아이콘 버튼(`.btn-icon`) | 정사각형 `--control-h` 28(`.btn-sm`과 함께면 `--control-h-sm` 24) · 터치 `--control-h-touch` 44 | 0 | `--radius` | 변형 토큰을 그대로 쓴다. 아이콘 16px |
| 터치에서 작게 그린 버튼 | `--ctl-touch-sm` 36(폰 시트 32) | 0 `--space-3` | `--radius` | 그린 크기는 작게 두고 히트는 `::after`로 `--hit` 44까지 넓힌다(`.hit`) |
| 쪽 판정 줄의 낱말(`.pv .vd-b`) | 마우스 `--control-h-md` 32 · 터치 `--control-h-lg` 36 + `.hit` 44 · 휴대폰 `--hit` 44 | 0 `--space-2`, 낱말 사이 `--space-2`, `confirm` 낱말 앞 `--space-4` | `--radius` | outline, 테두리 `--foreground` 55%(3:1 이상), `confirm` 낱말은 위험 색 글자·테두리 70%. 같은 줄의 `판정 취소`·이전 판정 링크·`#N`도 마우스 32px을 받는다(§판정 핀) |
| 도구 줄 컨트롤 | `--tb-h`(데스크톱·터치 시트 `--control-h` 28, 터치 패널 `--control-h-touch` 44, 펼친 화면 동작 줄 `--ctl-touch` 40) | 0 `--space-2` | `--radius` | 한 줄 안의 버튼·쪽 칸이 같은 높이다. 시트의 줄은 28px로 그리고 히트만 44px로 넓힌다 |
| 체크 상자(`.ck`) | 그린 크기 `--check` 16 정사각형(터치도 같다). 누름은 감싼 `label`이 받는다(마우스 24 · 터치 `--hit` 44) | 0 | `--radius-sm` | 바탕 `--field`, 테두리 `--foreground` 55%(두 테마의 놓이는 면에서 3:1 이상, 쪽 판정 줄의 낱말과 같은 규칙). 고르면·중간 상태면 `--primary` 채움에 `--primary-foreground`의 `check`·`minus` 12px. 꺼진 상자는 불투명도가 아니라 `--muted` 바탕과 `--border` 테두리다. 초점 고리는 키보드에만 그린다 |
| 분절(`.seg`) | 트랙 36 = 칸 `--control-h` 28 + 안쪽 여백 `--space-1` 4 × 2 · 터치 히트 `--hit` 44 | 트랙 `--space-1`, 칸 0 `--space-3`(담당 줄은 0 `--space-2`), 칸 사이 2px | 트랙 `--radius-lg`, 칸 `--radius` | 트랙 `--muted`, 고른 칸 `--popover` + `--shadow-xs`, 글자 `--muted-foreground` → 고르면 `--foreground` |
| 입력(`input`·`textarea`) | 폼 칸은 여백으로 정한다(한 줄 칸의 줄은 `--line-field`). 도구 줄 칸은 `--tb-h` · 터치 최소 `--hit` 44 | `--space-2` | `--radius` | `--field`, 테두리 `--input`, 자리 글자 `--muted-foreground`, 포커스 `--ring`. 터치 글자는 `--text-xl` 16(iOS 확대 방지). 탐색 줄의 검색 칸은 줄의 컨트롤 높이(마우스 `--control-h` 28, 터치 `--control-h-lg` 36에 히트 44)다(§본문 검색) |
| 팝오버·대화상자(`dialog`·`#mention-pop`·`#sel-pop`·`#tip`) | 내용에 따른다 | 대화상자 `--space-4` `--space-6`, 목록 행 `--space-2` `--space-3`, 상자 곁 메모 `--space-2` `--space-3` `--space-3`, 툴팁 `--space-1` `--space-2` | `--radius-lg`(툴팁 `--radius`) | `--popover`·`--popover-foreground`, 테두리 `--border`, 그림자 `--shadow-lg`(툴팁 `--tooltip` + `--shadow`, 상자 곁 메모는 `--note-paper` + `--shadow-note`). 고른 행은 `--accent` |
| 시트(`#more`·`#nav-sheet`·핀 시트) | 내용에 따른다 | 가장자리 `--edge`(폰 12 · 태블릿 16), 상자 없는 글자는 `--ink`(폰 24 · 태블릿 28) | 위 모서리만 `--radius-lg` | 팝오버와 같다. 손잡이 막대는 `--grabber` |
| 배지·칩(`.badge`) | 줄 상자 + 위아래 테두리 1px(`min-height: calc(1lh + 2px)`). 기본 줄은 `--line-label` + 2px라 20 · 제 줄을 정한 변형은 16–20 · 도구 줄 칩 `--control-h-sm` 24 | 0 `--space-2` | `--radius-sm`(셈 알약은 `--radius-lg`) | 옅은 채움 `--muted`, 뜻 있는 배지는 그 색 14% 틴트. 글과 아이콘은 대문자 높이의 가운데에 선다(§글자 가운데). 누를 수 있는 배지는 그린 크기를 두고 히트만 넓힌다(터치 44 · 마우스 24) |

- **간격은 4px 격자 토큰이다.** padding·margin·gap은 `--space-1..6`(4–24px)과 `--edge`·`--ink`로 쓰고, 음수는 `calc(-1 * var(--space-N))`로 쓴다. 1–2px 머리카락 선·광학 보정만 리터럴로 둔다.
- **높이는 글 줄이 아니라 토큰이 정한다.** 규격이 높이를 말하는 컨트롤(24·28·32·36·44)은 4px 격자의 정수 픽셀이고, 그 밖의 컨트롤도 정수 픽셀이다. 글 줄에서 나온 높이(12px × 1.4 + 여백)는 소수가 붙어, 그 아래의 상자를 픽셀 사이에 세운다. 줄 상자는 `--line-label`·`--line-field`(§토큰)로 쓰고, 다듬은 라벨(§글자 가운데)을 가진 컨트롤은 `min-height` 토큰으로 높이를 받는다.
- **히트는 터치 44px, 마우스 24px 이상이다.** 그린 크기를 키우지 않고 `::after`로 넓힌다(§모바일 레이아웃).
- **토큰에 없는 값이 정말 필요하면** 먼저 토큰을 더하고 이유를 한 줄로 적는다. 레이아웃 자리 값처럼 토큰이 될 수 없는 값은 허용 목록(§리터럴 예외)에 이유와 함께 올린다.

### 글자 가운데

컨트롤 안의 글은 **대문자 높이의 가운데**를 상자의 가운데에 둔다. 한 배치로 모든 문자열의 잉크를 가운데 둘 수는 없다. 숫자만 있는 라벨, 라틴 대문자 라벨, 한글 라벨의 잉크 상자가 서로 다르기 때문이다. 그래서 기준을 정해 둔다.

| 글자 | 기준 | 레이아웃 값의 허용 |
| --- | --- | --- |
| 숫자·라틴 대문자 | 잉크의 가운데가 대문자 높이의 가운데와 같다 | 상자 가운데에서 0.5px 안 |
| 한글 | 그 낱말의 잉크 가운데 | 상자 가운데에서 0.5px 안 |
| 내림 획이 있는 라틴 소문자(g·p·y), 괄호, 세로선 | 기준에 넣지 않는다 | 대문자 높이에 맞춰 선다. 잉크 상자는 기준선 아래로 길어 그 가운데가 1px 남짓 낮다 |

- **방법은 다듬기다.** `text-box: trim-both cap alphabetic`로 줄을 대문자 높이와 기준선 사이로 다듬고, 상자가 그 줄을 가운데 둔다. 줄 상자 그대로 가운데 두면 글꼴의 ascent·descent가 자리를 정한다. Pretendard에서는 대문자 높이의 가운데가 상자 가운데보다 0.6–0.9px 위에 서고, 다른 글꼴에서는 다른 만큼 어긋난다. 다듬기는 글꼴의 줄 치수를 쓰지 않으므로 담은 Pretendard에서도 폴백 글꼴에서도 같은 자리다.
- **두 기준은 함께 들어간다.** 숫자와 대문자는 다듬은 상자와 잉크가 같아 0.1px 안이다. 한글은 낱말마다 대문자 높이 위와 기준선 아래로 나가는 양이 달라, UI 낱말의 잉크 가운데가 대문자 높이의 가운데에서 위 0.1px, 아래 0.5px 사이에 선다(Pretendard 11–13px. Noto Sans CJK KR은 위 0.2px, 아래 0.3px). 가장 낮은 낱말은 받침 없이 아래로 긴 `도구`이고, 14px 보통 굵기에서 0.55px다. 이 값은 다듬은 컨트롤의 크기(11–13px) 밖이다.
- **다듬기는 블록 컨테이너와 인라인 상자에만 걸린다.** flex 컨테이너 안의 맨 글자(이름 없는 flex 항목)에는 닿지 않는다. 그래서 글자뿐인 작은 버튼은 블록 컨테이너이고(`button.btn-sm:where(:not(:has(*)))`), 아이콘 옆의 라벨은 `.lbl`로 감싸 다듬는다. 배지는 한 줄짜리 블록 컨테이너이고 아이콘은 `vertical-align: calc(.5cap - 6px)`로 같은 가운데에 선다. 마크 배지의 번호도 블록 컨테이너에서 다듬는다.
- **크기가 다른 글이 같은 기준에 설 때는 그려진 잉크에 한 기기 픽셀을 허용한다.** 다듬기가 닿지 않는 입력 칸의 글자(본문 검색 칸)는 transform으로 기준에 옮긴다. 같은 크기면 라벨과 픽셀까지 같게 그려지고, 크기가 다르면(터치의 16px 글자와 12px 라벨) 레이아웃은 0.1px 안이지만 둘이 기기 픽셀에 맞춰지는 방식이 달라 그려진 잉크는 한 기기 픽셀 안에서 맞는다(§본문 검색의 친 글자의 세로 자리). 16px과 12px 대문자는 차지하는 픽셀 줄 수의 홀짝이 달라, 배율 1에서 0.5px 어긋남은 어떤 배치로도 없앨 수 없다. 크기 맞추기 브랜치가 라벨끼리 닿은 한계와 같은 종류다.
- **다듬은 줄은 대문자 높이만큼만 자리를 차지한다.** 그래서 다듬은 컨트롤의 높이는 `min-height` 토큰이 정한다(§컴포넌트 규격). 높이 토큰 없이 다듬으면 컨트롤이 글자 높이로 줄어든다.
- **다듬는 컨트롤**: 작은 버튼(`.btn-sm`), 배지, 마크 배지, 그리고 줄마다 따로 다듬은 탐색 줄·도구 줄·상태 줄·시트 머리의 라벨(§모바일 레이아웃). 기본 크기 버튼과 분절 칸은 줄 상자로 가운데 둔다. 줄이 `--line-label`이라 12px 라벨은 0.3px, 14px 라벨은 0.1px 안에 서고, 13px 한글 라벨은 0.6–0.8px 위에 선다.
- **재는 법.** 잉크는 `inkMetrics`(캔버스 글자 측정을 64배로 읽는다)로, 기준선은 글자 상자(`Range`)의 윗변에 그 글꼴의 레이아웃 ascent를 더해 잰다. 재려는 요소 안에 요소를 끼워 넣지 않는다. 글자뿐인 버튼은 자식 요소가 생기면 블록 컨테이너가 아니게 되어, 잰 값이 다른 배치의 값이 된다.

확인은 `LabelInkCentre`다. 담은 Pretendard와 넓은 한글 폴백 글꼴에서 작은 버튼·배지·마크 배지의 대문자 높이 가운데와 한글 잉크 가운데가 0.5px 안인지, 배지의 아이콘과 글이 0.5px 안인지 잰다.

`LabelInkCentre`의 대체 글꼴과 `HangulInkInClippingBoxes`의 넓은 한글 검사는 고정된 공식 Noto Sans CJK KR의 한국어 배포본(Noto Sans KR)을 해당 테스트 페이지에서만 로딩한다. 호스트에 적합한 한글 글꼴이 없어도 기존 잉크·자르기 검사를 실행하기 위해서다. 기존 우선순위를 유지하므로 설치된 WenQuanYi가 먼저 선택되는 경우도 있다. 제품이 제공하는 글꼴은 Pretendard 그대로이며 시스템 폴백 화면을 검사하는 다른 페이지에는 이 준비를 적용하지 않는다. 출처·캐시·시작 전 로딩과 격리 검증은 [verification.md](verification.md#고정된-테스트용-한글-글꼴)에 있다.

### 한 겹 담기

담는 층은 하나만 둔다. 테두리 상자 안에 또 테두리 상자를 그리지 않는다. 카드 안의 테두리 배지·버튼, 테두리 분절 컨트롤 안의 테두리 칸, 테두리 원문 상자, 테두리 겹침 안내, 보관함 행 안의 테두리 스레드 상자가 그런 예다.

| 층 | 모양 |
| --- | --- |
| 패널·구획 | 테두리 없음. 구획 머리 + 구분선(`.arc-head` 윗줄) |
| 카드(`.card`) | 가는 `--border` 테두리 하나. 그림자 없음 |
| 카드 안 | 배지 = 옅은 채움(뜻 있는 배지는 그 색 14% 틴트) · 버튼 = 채운 secondary(완료 soft, 삭제 바탕 없는 위험 색) · 스레드 = 구분선 없이 세로선 하나로 잇는 목록 · 편집 = 간격만 |
| 작성 패널 | 상자 없음. 범위 사다리·종류 = shadcn Tabs(채운 틀 + 떠 있는 고른 칸) · [제안 수정] = 테두리 없는 스위치 · 범위 발췌·원문 = `--code` 채움(테두리 없음) · 겹침 안내 = 글 + 버튼 · 테두리는 글 입력 칸(메모, 켰을 때 제안 문안)뿐 |
| 보관함 행 | 상자 없음. 행 사이 구분선 하나, 스레드·원래 요청은 들여쓰기만 |
| 떠 있는 면(대화상자·알림·@목록) | 가는 `--border` + `--shadow-lg`/`--shadow` — 그림자는 여기에만. 안의 버튼은 채운 secondary이고, 머리의 [닫기]는 어느 대역에서나 ghost다(데스크톱의 도움말·휴지통도, `DesktopDialogClose`) |

가드는 둘이다. `FrontendNoNestedOutlines`는 안쪽 컴포넌트 CSS에 테두리 상자가 없는지 본다. 스크린샷 하네스의 DOM 검사는 네 변 테두리를 가진 요소가 네 변 테두리를 가진 조상 안에 있는지 본다(입력 칸 제외). 걸리는 요소는 0이어야 한다.

### 리터럴 예외(허용 목록)

| 자리 | 값 | 이유 |
| --- | --- | --- |
| 토큰 블록 세 개(`:root`·`:root[data-theme=light]`·척도 블록) | 색·px 값 | 정의하는 자리다 |
| 척도 블록의 `--brand:__ACCENT__` | 인스턴스 색 | 서버가 `--accent` 값으로 채우고, 맨 위 띠(`#brand-stripe`)가 `var(--brand)` 로 칠한다. 테마가 바뀌어도 그대로여야 하고 회귀 테스트(`BuildHtmlSubstitution`)가 채운 값과 `style` 속성 없는 띠를 본다. 페이지 정책이 `style` 속성을 막으므로 인라인 `style` 로 두지 않는다(§페이지 정책) |
| `src/limn/viewer/brand/`의 그림 파일(파비콘·홈 화면 아이콘·로고 SVG) | 브랜드 색 | CSS 밖의 이미지이고 브랜드 원본의 바이트 그대로다. 뷰어 안의 인라인 로고는 예외가 아니다 — `parse_svg`가 색을 역할 클래스로 바꾸고 토큰이 칠한다(§마크와 파비콘) |
| PDF 쪽(PNG·PDF.js 캔버스) | 종이 색 | 원고 PDF의 색이다. 테마는 종이 색을 바꾸지 않는다 |
| `src/limn/vendor/pdfjs`·Lucide 원본 | — | 외부 코드다(Lucide는 `currentColor`라 글자색을 따른다) |
| 크기의 자리 값(폭·높이, 위치 좌표, `calc`) | px | 척도로 반올림하면 레이아웃이 움직인다. 간격(padding·margin·gap)과 컨트롤 높이는 예외가 아니다 — 1–2px 머리카락 선만 두고, 나머지는 아래 허용 목록 파일에 있다 |
| [`raw_css_allowlist.json`](../../src/limn/viewer/tests/raw_css_allowlist.json)의 자리 | px·em | 레이아웃 자리(접힌 시트 도구 줄 아래 여백 84·160px), JS가 재는 패널 폭의 대체값(`--side-w`), 글자 줄 수로 정한 입력 칸 높이(em) 같은 값이다. 항목마다 파일·선택자·속성·값·이유가 있다 |

가드는 [`src/limn/viewer/tests/test_viewer.py`](../../src/limn/viewer/tests/test_viewer.py)의 `FrontendDesignTokens`다. 인라인 CSS를 파싱해 다음을 막는다.

- 토큰 블록 밖의 색 리터럴
- 척도 밖의 radius·font-size
- JS의 색·글자 리터럴. 마크업의 `style` 속성은 아예 없어야 한다(§페이지 정책)
- 정의되지 않은 `var()`. 단 JS가 넣는 `--kb`·`--vvh`·`--side-w`·`--sheet-f`·`--stick-top`은 제외한다.
- 두 테마의 색 토큰 불일치

[`test_viewer_raw_css.py`](../../src/limn/viewer/tests/test_viewer_raw_css.py)의 `RawCssValues`는 `tokens.css` 밖의 CSS 조각을 파일마다 읽어 토큰이 있는 자리의 리터럴을 막는다. 대상은 색(`color`·`background*`·`border*-color`), radius, `font-size`, 간격(`padding*`·`margin*`·`gap`), 컨트롤(`button`·`input`·`select`·`textarea`·`.btn-*`·`.seg`가 주어인 선택자)의 `height`·`min-height`다. 머리카락 선(±1–2px)과 허용 목록 파일의 항목만 통과하고, 더는 맞는 선언이 없는 항목도 실패한다. 선택자로 컨트롤을 알아보므로 id만으로 고른 버튼(`#nav-toc-toggle`)의 높이는 잡지 못한다. 그런 자리는 리뷰가 §컴포넌트 규격과 대조한다.

> **주의**
>
> 예외를 늘리면 위 표와 테스트의 허용 목록을 함께 고친다(§뷰어 규칙을 바꿀 때).

### 아이콘

이모지와 기본 문자 아이콘(⏳ ▾ ▸ ☾ ◐ ✓ ✎ ⚠ ⧉ ⋯ ＋ ×)은 기기·글꼴마다 모양이 달라 쓰지 않는다. 꼭 필요한 곳에만 [Lucide](https://github.com/lucide-icons/lucide)(ISC) 아이콘을 쓴다. 출처·버전·아이콘 목록은 [`src/limn/vendor/lucide/README.md`](../../src/limn/vendor/lucide/README.md)에 있다.

- `lucide-static` npm 원본의 `<svg>` 안 요소만 `src/limn/viewer/assemble.py`의 `LUCIDE`에 인라인으로 넣는다. 외부 CDN은 없다.
- `stroke="currentColor"`·`stroke-width="2"`(24 격자)·16px이라 글자색을 따른다. 배지·행 안에서는 12–14px이다.
- 서버가 `{{ic:이름}}` 자리를 채우고, JS는 `lucideIcon(이름)`으로 같은 모양을 그린다.
- 아이콘 없이 뜻이 분명한 버튼은 글자만 둔다. 카드의 [보기]·[수정]·[풀기]·[삭제]·[완료], 보관함 [답글]·[되살리기], 휴지통 [영구 삭제], [원문 펼치기] 등이다. [메뉴]의 핀 묶음 행은 앞머리 아이콘(16px) + 이름이다. [PDF 내려받기]도 `download` 아이콘이 있어 예외가 없고, 아이콘과 글이 다른 행과 같은 x에 선다(`PdfDownloadRow`).
- 아이콘만 두는 버튼(축소·확대·테마·도움말·설정·위치 복사·알림 닫기, 휴대폰 시트의 [⬚])은 `aria-label`로 이름을 준다.
- 산문 속 화살표(→)와 키 이름(⌘ Enter)은 글자로 남긴다. 아이콘이 아니다.

### 글꼴

인터페이스 글은 패키지에 담은 **Pretendard Variable**(SIL OFL 1.1)로 그린다. `--font-sans`의 첫 이름이 `"Pretendard Variable"`이고, 그 뒤의 `-apple-system`, `BlinkMacSystemFont`, `"Pretendard"`, `"Noto Sans KR"`, `sans-serif`는 글꼴이 오기 전이나 오지 못했을 때의 폴백이다. 고정폭 글(`--font-mono`)은 담지 않고 그대로 둔다.

**왜 담는가.** 이 문서의 간격, 대문자 높이 정렬, 잉크 가운데 같은 값은 Pretendard로 재고 맞췄다. 기기에 Pretendard가 없으면 기기의 한글 글꼴이 대신 그린다. 안드로이드 크롬은 Noto Sans CJK로 그리는데, 더 넓고 대문자 높이 위와 기준선 아래로 더 나가서 휴대폰 막대의 한글이 잘렸다(§패널 정리의 `padding-block` 규칙). 글꼴을 담으면 모든 기기가 같은 판으로 그리므로, 재고 맞춘 값이 그 기기에서도 맞다.

**어떻게 싣는가.**

- 공식 배포의 unicode-range 동적 서브셋을 바이트 그대로 담는다. 92조각의 `woff2`이고, 페이지는 화면에 나온 글자가 속한 조각만 받는다. 한 조각이 인터페이스의 모든 굵기(400–700)를 담는 가변 글꼴이다. 출처, 무결성 확인, 이 파일만 고른 이유는 [`src/limn/vendor/pretendard/README.md`](../../src/limn/vendor/pretendard/README.md)에 있다.
- 페이지 머리의 `<link rel="stylesheet" href="/vendor/pretendard/pretendard.css?v=<버전>">`가 `@font-face` 규칙을 싣는다. 스타일시트와 그것이 부르는 조각의 주소는 모두 글꼴 버전을 달고 1년 동안 immutable로 캐시된다([api.md](api.md) §화면·PDF·정적 파일). 규칙을 페이지 안 `<style>`에 넣지 않고 링크로 싣는 것은 첫 그림 비용 때문이다. 링크는 렌더링을 막는 요청이라 첫 방문에만 왕복이 한 번 더 들고, 그 뒤에는 캐시에서 바로 온다. 인라인은 캐시하지 않는 페이지(`GET /`)에 매번 스타일시트만큼(약 55KB) 더 실어 보낸다. 링크가 실패하면 페이지는 폴백 글꼴로 그대로 열린다.
- `src`는 `url()`만 쓰고 `local()`은 쓰지 않는다. 기기에 깔린 Pretendard는 버전이나 정적 굵기가 달라 너비와 힌팅이 다를 수 있다. 어느 기기든 이 판으로 그리게 한다.
- `font-display: swap`이다. 글이 보이지 않는 시간은 없다. 첫 방문에는 첫 그림을 폴백으로 그리고, 조각이 도착하면 Pretendard로 바꾼다(FOUT). 느린 연결일수록 바뀌기 전 시간이 길다. 캐시된 뒤에는 조각이 첫 그림과 거의 같은 때 적용된다.
- 글에서 잰 값은 조각이 도착할 때마다 다시 잰다. 시트 막대의 단계(`fitBarWords`)와 열린 [메뉴]·도움말의 잉크 선(`footInk`·`headInk`)을 다시 계산하고, 검색 칸(`searchFit`), 문서 이름 줄(`docFit`), 쪽의 판정 줄(`refitForFonts`), 목록에서 건너뛴 카드의 높이(`lazyAgain`)도 그렇게 한다. 폴백으로 잰 값이 남지 않게 하기 위해서다. 들어온 때는 모두 `onFontsIn`([`js/platform/fonts.ts`](../../src/limn/viewer/js/platform/fonts.ts))으로 안다. 글꼴을 받기 시작할 때마다(`loading`) 새로 서는 `document.fonts.ready`를 기다린다. 사파리의 엔진(WebKit)은 다 들어왔다는 `loadingdone`을 보내지 않는다.
- 다른 출처에는 요청하지 않는다. 연결된 동안 글꼴은 브라우저의 HTTP 캐시로 온다. 서비스 워커(`/sw.js`)는 같은 출처의 글꼴 응답도 사본으로 두지만, 그 사본은 네트워크가 실패할 때만 답한다(§끊긴 채 보기와 핀 쌓기).

**확인.** `PretendardFiles`는 조각이 `SHA256SUMS`와 같고 스타일시트가 조각마다 버전 붙은 `url()` 하나만 쓰는지, `PretendardRoute`·`VendorReads`는 경로와 접근 규칙이 PDF.js와 같은지, `PageLinksTheFont`는 페이지의 링크와 글꼴 순서를 본다. `BundledFontInBrowser`는 크로미엄이 인터페이스 글을 실제로 웹 글꼴 Pretendard Variable로 그리는지(`CSS.getPlatformFontsForNode`), 요청이 페이지 출처의 `/vendor/pretendard/` 조각뿐인지, 조각을 늦게 보내도 막대 단계와 잉크 선이 글꼴이 처음부터 있던 페이지와 같아지는지를 본다. CI 러너에는 Pretendard가 깔려 있지 않으므로 거기서 담은 글꼴이 그려지는지가 확인된다. 브라우저 테스트의 `settle()`은 글꼴 로딩이 끝날 때까지 기다린다. 글의 잉크 가운데를 재는 검사(`MoreFoot`·`CompactRowCentre`·`ShortRow`·`SymmetryAudit`·`SelectModeBar`)와 막대 단계 검사(`BarChip`)는 `fonts_ready()` 뒤에 화면을 찍으며, 어느 기계에서나 이 글꼴의 같은 너비로 돈다([verification.md](verification.md) §브라우저 테스트의 글자 너비). 다른 글꼴로 일부러 그려 보는 검사는 넓은 한글 글꼴로 자르는 상자를 보는 `HangulInkInClippingBoxes`다.

### 마크와 파비콘

뷰어의 브랜드는 확정된 Limn 로고 하나다. 로고는 앱 아이콘과 워드마크로 되어 있다. 그림은 모두 브랜드 원본 저장소 [dartworklabs/limn-sans](https://github.com/dartworklabs/limn-sans)가 그린다(`site/limn-brand.js`, `make icons`). 이 저장소는 결과 파일을 바이트 그대로 [`src/limn/viewer/brand/`](../../src/limn/viewer/brand/README.md)에 담고 다시 그리지 않는다. 표준 라이브러리만 쓴다는 불변식([architecture.md](architecture.md) §불변식 2)에 맞게, 서버는 시작할 때 이 파일을 읽어 그대로 내보낸다.

**모양.** 앱 아이콘은 연속 곡률 사각형(squircle) 타일 위의 글자 i다. i는 획 하나와 그 위의 점(핀)으로 되어 있다. 워드마크는 Limn 서체로 쓴 소문자 `limn`이다. 그라데이션·그림자·효과는 없다.

| 요소 | 라이트 | 다크 |
| --- | --- | --- |
| 타일 | 뼈종이 `#fbf1e6` | 먹 `#15161a` |
| 획(아이콘의 i, 워드마크 글자) | 먹 | 미색 `#f4ede1` |
| 점(핀) | 주 `#e8452c` | 주 |

주는 점에만 쓴다. 다른 색의 점, 주색 획, 늘이기, 다른 서체나 대문자 L, 그림자·효과는 BI가 막는 사용이다. 주 바탕 아이콘은 홍보물용이라 앱에서 쓰지 않는다.

**쓰는 곳.** 뷰어 안의 로고는 인라인 SVG다.

| 자리 | 그림 | 크기 |
| --- | --- | --- |
| 탐색 줄의 이름표 앞(`#paper-identity-mark`, 데스크톱·펼친 폴드) | 아이콘 | 24px |
| 도움말 머리(`#help-h`) | 워드마크 + `— 사용법` | 높이 20px |
| [메뉴] 바닥(`#more-foot`, compact) | 워드마크 + 버전 | 높이 16px(`--foot-word`) |

- 아이콘 SVG는 그 크기의 광학 보정을 한 벡터 그림이다. 20px 이하에서는 획이 1.45s로 굵고 핀 아래 틈이 0.75(획 기준)로 넓다. 화면 배율과 무관하게 같은 그림을 쓴다.
- 도움말 머리는 워드마크를 쓴다. 제목 줄 상자가 24.8px라 BI의 광학 보정 없는 최소 높이(19px)를 넘는 20px이 들어간다. 워드마크와 `— 사용법`은 [메뉴] 바닥과 같은 규칙으로 잉크 바닥이 한 줄이다. 워드마크가 제목의 기준선에 서고, 제목의 한글 잉크가 기준선 아래로 내려가는 만큼 내려온다(`headInk`). `HelpHeadInk`가 DPR 2.63과 2, 밝게와 어둡게에서 두 잉크 바닥이 0.5px 안인지 잰다. 1배 화면은 글자를 정수 픽셀로 힌팅해, 대체 한글 글꼴에 따라 1px 남짓 어긋날 수 있다. 보호 여백(x높이의 절반, 이 크기에서 약 7px)도 옆 글자와의 8px 간격과 대화상자 여백 안에 든다. 탐색 줄 이름표 앞 자리는 정사각 16px라 아이콘을 쓴다. 프로젝트 이름표에는 Limn 표시를 담지 않는다. 브랜드와 작업 공간을 한 그릇에 같은 무게로 두지 않기 위해서다.
- 워드마크는 제목의 `Limn` 자리에 서므로 `role="img"`·`aria-label="Limn"`이다. 대화상자 이름은 `Limn — 사용법`으로 읽힌다. 아이콘은 장식이라 `aria-hidden`이고, 이름은 옆 이름표가 말한다. 두 워드마크(도움말 머리, [메뉴] 바닥)는 `role="img"`·`aria-label="Limn"`이다.

**색은 토큰이 칠한다.** [`src/limn/viewer/mark.py`](../../src/limn/viewer/mark.py)의 `parse_svg`가 SVG를 닫힌 어휘로 읽는다. `svg`·`g`·`path`·`circle`과 그 기하 속성만 받고, 브랜드 색을 역할로 바꾼다(뼈종이 → 타일, 먹 → 획, 주 → 점). 그 밖의 요소·속성·색·DOCTYPE이 있으면 거절하고, 그러면 서버가 시작하지 않는다. `inline_svg`는 클래스만 달고 색을 넣지 않는다.

- 전체: `limn-mark`(아이콘), `limn-mark-word`(워드마크)
- 부분: `limn-mark-tile`·`limn-mark-stroke`·`limn-mark-pin`
- 칠하는 토큰: 타일 `--mark-tile`, 획 `--mark-stroke`, 점 `--limn-ver`(§토큰)

그냥 `.mark` 는 PDF 위 핀 상자라 `marks()` 가 지우고 다시 그린다. 같은 이름을 쓰면 핀을 그리는 순간 로고가 모두 사라진다(가드 `InlineMarkup.test_mark_classes_are_its_own`, 브라우저 `EnglishChrome.test_the_limn_mark_survives_boot_and_pin_marks`).

**파비콘.** 탭 파비콘은 앱 아이콘과 다른 그림이다. 정사각을 모서리까지 채운 먹 둥근 사각형에 미색 획과 주 핀을 둔 16·32px 픽셀 그림 하나이고, 밝은 탭과 어두운 탭에 똑같이 쓴다. i는 16 중 10(32 중 20) px이다. Chrome의 밝은 탭은 뼈종이와 색이 거의 같아(ΔE 8) 뼈종이 타일은 16px 탭에서 사라지고 2 × 9 px의 i만 남기 때문이다. 홈 화면 아이콘(`apple-touch-icon`)은 180px 뼈종이이고 모서리까지 꽉 찬 네모다. iOS가 모서리를 깎고, 투명한 모서리는 검게 보이기 때문이다. 경로와 파일은 [api.md](api.md) §화면·PDF·정적 파일에 있다.

- `<head>`는 한 묶음(`/favicon.ico`·`/favicon-16.png`·`/favicon-32.png`, `apple-touch-icon`)만 잇는다. `media`도 색 구성 스크립트도 없다. 탭은 16 CSS px라서 1× 화면은 16 그림을, 2× 화면은 32 그림을 고른다.
- 뷰어의 테마 설정(`pinPrefs.theme`)은 인라인 로고의 색만 바꾸고 탭 파비콘은 바꾸지 않는다. 탭 막대는 브라우저가 그린다.
- `/favicon-dark.ico`·`/favicon-dark-16.png`·`/favicon-dark-32.png`는 없다. 폐지를 알린 릴리스(0.3.8)의 다음 릴리스(0.4.0)부터 서버가 이 주소를 내지 않는다. 이 주소는 없는 경로처럼 404이고, 0.3.6–0.3.7 페이지의 어두운 탭은 파비콘 없이 열린다. HTTP API는 경로를 알린 릴리스 뒤에만 뺀다([architecture.md](architecture.md) §불변식 3).
- 주소의 `?v=<내용 키>`는 아이콘 파일 바이트에서 낸 sha256의 앞 12자리다(`limn.viewer.mark.content_key`). 그림이 바뀌면 주소도 바뀌어 옛 그림이 캐시에서 나오지 않는다.
- 파비콘은 인스턴스와 무관하다. 여러 인스턴스의 탭은 제목의 이름표(`Limn · <이름표>`)로 가른다. 인스턴스 색(`--brand`)은 화면 맨 위 띠(`#brand-stripe`)와 [메뉴] 이름표의 점에만 쓴다.

**바꿀 때.** 그림은 브랜드 저장소에서 `make icons`로 다시 만들고, [`src/limn/viewer/brand/README.md`](../../src/limn/viewer/brand/README.md)의 절차대로 파일과 `SHA256SUMS` 줄을 옮긴다. 손으로 고치지 않는다. 가드는 셋이다.

- `VendoredFiles.test_every_file_is_listed_in_sha256sums_with_its_hash`: 모든 파일이 `SHA256SUMS`와 맞는지
- `VendoredFiles.test_the_tab_favicon_is_the_ink_pixel_drawing`: 탭 파비콘이 정사각을 채운 먹 픽셀 그림인지
- `LogoInTheBrowser`: 실제 Chromium에서 크기·테마 색이 맞는지, 파비콘 링크가 색 구성과 무관한지

## 렌더링과 확대

### PDF 참조 미리보기

참조에 마우스를 잠시 올리면 읽던 위치를 유지한 채 가리키는 것을 보여 준다. 참조는 PDF에 든 내부 링크와, 링크 없이 글로만 적힌 그림·표·수식의 이름이다(아래 **글로만 적힌 참조**). 인용은 그 참고문헌 항목만, 그림·표·수식은 그것만 담은 카드로 보이고(아래 **인용 카드**·**그림·표·수식 카드**), 나머지는 대상 쪽의 해당 지점을 연다. 링크를 누르거나 터치 화면에서 탭하면 미리보기를 고정한다. 키보드로는 링크에 초점을 두고 Enter를 누른다. 미리보기 안에서 스크롤하거나 확대해도 원고의 위치와 배율은 유지한다. 닫기 버튼, Escape, 바깥 누르기, 원고의 스크롤과 확대·축소로 닫는다. 쪽이 화면에 다 들어와 스크롤이 없는 확대·축소도 링크를 옮기므로 같다. 초점이 미리보기 안에 있었으면 링크로 돌아간다. 링크 위에서 시작한 드래그와 길게 누르기는 핀 선택에 쓴다.

쪽 미리보기는 문서에서 패널에 가리지 않은 공간의 폭과 높이를 각각 90%까지 활용한다. 폭이 좁으면 760px까지는 문서 칸 안에서 가능한 폭을 쓴다. 링크 옆에 320px 이상이면서 기본 폭의 68% 이상인 자리가 있고 위아래보다 면적이 10% 넘게 크면 옆에 연다. 가로로 긴 창에서도 그림 아래쪽이 보이도록 처음에는 PDF 한 쪽 높이의 약 46%가 들어오게 맞추되, 글자를 읽을 수 있도록 창이 허용하면 480px 이상의 폭을 쓴다. 제목 줄을 끌어 옮기고 오른쪽 아래 모서리를 끌어 크기를 바꾼다. 제목 줄에 초점을 두면 방향키로 이동하고 Shift와 방향키로 크기를 조절한다. 최대화는 문서 칸을 채우고 다시 누르면 직전 크기와 위치로 돌아간다. 확대와 폭 맞춤은 창 안의 PDF에만 적용된다. 다른 링크를 열면 그 링크 곁에서 새로 시작한다.

**PDF의 링크.** 그린 쪽마다 PDF.js가 돌려준 주석 중 처음 512개에서 내부 링크만 읽는다. 이름으로 가리킨 목적지와 쪽 좌표를 직접 지정한 목적지를 같은 문서에서 찾는다. 외부 링크나 동작은 실행하지 않는다. 대상이 없으면 미리보기를 띄우지 않는다. 미리보기는 한 번에 하나만 그리고 닫거나 원고가 바뀌면 그리기를 취소한다. 원고 위 링크의 위치는 쪽의 회전과 크기를 반영한다.

쪽의 왼쪽·위쪽 좌표를 지정한 목적지에서 참고문헌 항목의 첫 줄을 하나만 찾으면 그 줄과 이어지는 들여쓰기 줄을 하이라이트한다. 이름을 붙인 목적지는 `cite.`로 시작하는 인용만 살핀다. 번호가 없는 저자·연도 항목은 글자로 시작하고 첫 줄이나 이어지는 들여쓰기 줄에 연도가 있을 때 인용으로 본다. 연도를 항목 끝에 적는 문헌 양식이 많기 때문이다. 이런 항목의 목적지는 빈 번호 자리에 있어 첫 줄이 최대 2.2em 오른쪽에서 시작한다. 항목이 줄을 바꿔 이어진 줄은 시작으로 보지 않고, `[번호]`가 인쇄된 줄이 있으면 그 줄이 시작이다. 좌표를 직접 지정한 링크는 Typst가 글줄 위에 두는 고정 간격과 글자 크기를 함께 고려한다. 같은 열에서 가장 가까운 `[번호]` 항목이 가까운 줄에 있고 위아래 번호 순서가 맞으며, 해당 항목에서 출판 연도 형식이나 같은 열 위쪽에서 References 또는 Bibliography 표제를 확인할 때 인용으로 본다. 이어지는 줄이 불분명하면 첫 줄만 칠한다. 목적지 좌표나 글자 정보가 부족하거나 항목의 첫 줄이 불분명하면 기본 미리보기로 연다. 하이라이트는 확대할 때 PDF의 글줄을 따라간다.

**인용 카드.** 인용으로 확인하면 쪽 대신 그 항목의 줄만 잘라 링크 아래 카드에 그린다(`drawCitationCard`). 자리가 없으면 링크 위다. 인용에 마우스를 올린 사람은 어느 문헌인지 알고 싶은 것이고, 문서 칸을 덮는 쪽 미리보기는 읽던 문단을 가리기 때문이다. 글자는 항목의 글자 크기가 14px이 되게 그리고, 카드 폭 560px(좁은 화면은 문서 칸의 폭) 안에 들지 않으면 처음에는 자르지 않고 줄인다. 카드의 [쪽 보기]가 하이라이트를 넣은 큰 미리보기를 연다. 키보드로 열면 초점이 카드의 항목 칸으로 간다. 마우스를 올려 이미 뜬 카드에 Enter를 눌러도 같다(`focusReference`). [쪽 보기]로 연 큰 미리보기도 초점을 받는다. Esc는 초점을 링크로 돌려준다. 크기를 바꾸고 옮기는 법은 아래 **카드의 크기와 자리**에 있다.

`[번호]` 인용을 확인하면 제목 줄에 `참고문헌 [5] · 2쪽`처럼 항목 번호와 쪽을 함께 표시한다. 그림·표·수식은 `그림 3 · 5쪽`처럼 이름과 쪽을 쓴다. 카드와 큰 미리보기, 안쪽 스크롤 영역의 접근성 이름도 같은 글을 쓴다. 다른 참조는 기본 제목을 쓴다.

**글로만 적힌 참조.** Word와 한글에서 만든 PDF, `hyperref` 없는 LaTeX PDF에는 `그림 1`이 글자로만 있다. 뷰어는 쪽의 글에서 이 이름을 찾고, 문서 안에서 가리키는 캡션이나 수식 번호가 하나로 정해질 때만 그 위에 링크 버튼을 놓는다. 캡션이 없거나 둘 이상이 맞으면 글자로 둔다. 틀린 것을 여는 링크보다 링크가 없는 편이 낫기 때문이다. 버튼의 이름은 `표 2-3 미리보기`이고, PDF 자체의 링크와 함께 글을 읽는 순서로 선다. 줄의 순서는 쪽의 글을 읽은 순서라 두 단에서는 왼쪽 단이 먼저다(`linksBefore`). PDF의 링크가 이미 있는 자리에는 놓지 않는다(`isTaken`). 누르기·드래그·키보드는 PDF의 링크와 같다.

| 구분 | 규칙 |
| --- | --- |
| 이름 | `그림`·`표`·`식`(`수식`·`방정식`은 번호에 괄호가 있을 때만), `Figure`·`Fig.`·`Table`·`Equation`·`Eq.`·`Eqn.`과 복수형. 같은 종류의 낱말은 서로 같다(`Fig. 3`은 `그림 3` 캡션을 연다) |
| 번호 | `3`, `2-3`, `4.1`, `A1`, `E-1`, `A.1`, 대문자 로마 숫자(`Table IV`). 낱말과 번호 사이의 빈칸은 없어도 된다. `3a`·`3(a)`는 그 이름의 캡션이 없으면 3을 연다 |
| 여러 개 | `Figs. 3 and 4`, `Tables I and II`, `표 2-1, 2-3`, `식 (1)과 (2)`는 적힌 번호마다 링크 하나다. `Figs. 3-5`는 양 끝의 둘이다 |
| 줄 끝에서 나뉜 참조 | 번호가 있는 줄의 부분만 링크다 |
| 참조가 아닌 것 | 개수와 양(`표 2개`, `그림 3장`, `표 3회`, `표 3 kg`, `the table 4 times`, `a figure 8`, `equation 2 + 2`), `별표 1`, 캡션 자신의 이름 |
| 다른 문헌의 것 | 부록 자료(`Supplementary Fig. 1`, `Figure 1 of the Supplementary Material`), 인용이 바로 앞이나 같은 괄호 안에 있는 것(`[3]의 그림 2`, `[3] 그림 2`, `[12, Fig. 1]`, `(Kim et al., 2019, Fig. 1)`), 뒤에 문헌이 이어지는 것(`Fig. 2 of [5]`, `Fig. 3 of Smith (2019)`). 세미콜론 뒤(`(Kim et al., 2019; Fig. 1)`)는 이 문서의 것으로 본다 |
| 그림·표의 캡션 | 같은 종류의 낱말과 번호로 시작하는 줄. 앞에 여는 괄호(`<`, `[`, `(`, `【` 등)가 있으면 번호 뒤에서 닫히고, 없으면 `.`·`:`·`\|`나 제목이 이어진다. 제목은 대문자·한글·숫자·괄호로 시작한다. 이름만 있는 줄도 캡션이다 |
| 캡션이 아닌 것 | 조사로 이어지는 본문 문장(`표 2 는 …`), 앞줄에서 이어진 문단의 줄, 표·그림 목차의 줄(점선, 또는 줄 끝의 쪽 번호가 나란히 이어짐), `(계속)`·`(continued)` 캡션 |
| 같은 이름의 캡션이 둘 이상 | 쪽 맨 위에서 `Table 1. We …`로 시작하는 본문 문장은 캡션과 모양이 같다. 낱말과 기호의 모양이 문서의 다른 캡션과 가장 많이 겹치는 것을 고르고, 같으면 본문에 드문 모양(`:`·`\|`·`<>`)을 고른다. 그래도 하나로 정해지지 않거나 두 기준이 어긋나면 링크를 놓지 않는다(`likeliest`) |
| 수식 번호 | 단의 오른쪽 끝에서 줄을 맺는 괄호 속 번호. 왼쪽에 식이 있어야 하고, `(1) (2) (3)`처럼 나란한 표 머리는 아니다 |

인식은 순수 함수가 한다. 이름은 [`rules-mention.ts`](../../src/limn/viewer/js/pdf/rules-mention.ts), 캡션과 수식 번호는 [`rules-caption.ts`](../../src/limn/viewer/js/pdf/rules-caption.ts)다. 글의 줄은 본문 검색과 같은 함수(`readTextPage`)로 읽는다. 글자가 그림으로만 든 PDF(스캔)에서는 찾지 못한다.

**배경에서 읽기.** 문서 안의 캡션이 하나뿐인지는 모든 쪽을 읽어야 안다. 그래서 첫 그리기가 끝난 뒤 쉬는 시간에 한 쪽씩 끝까지 읽고 나서 링크를 한꺼번에 놓는다(`flow-printed-references.ts`의 `indexReferences`). 쪽을 그리는 중이거나 그 문서를 검색하는 중, 또는 마지막 스크롤·누름·키 입력에서 250ms가 지나지 않았으면 다음 쪽을 읽지 않는다. 검색이 이미 읽은 쪽은 그 글을 쓴다. 읽고 나면 그 쪽의 PDF.js 자료와 글은 놓고, 이름·캡션의 자리와 줄의 자리만 남긴다. 다른 문서로 옮기면 멈추고, 돌아오면 멈춘 쪽부터 잇는다. 1000쪽, 글자 400만 자, 읽는 데 쓴 시간 60초 가운데 하나를 넘은 문서에는 글로만 적힌 참조의 링크를 놓지 않는다. 일부만 읽고는 캡션이 하나인지 알 수 없기 때문이다. 글 조각이 8192개나 글자가 65,536자를 넘는 쪽(점마다 글자가 있는 그래프)은 선택과 같은 한계로 읽지 않고 건너뛴다. PDF 자체의 링크는 이 한계와 무관하다.

**그림·표·수식 카드.** 가리키는 것이 그림·표·수식이면 쪽 대신 그것만 잘라 링크 곁 카드에 그리고, 캡션이나 번호를 인용의 항목처럼 칠한다(`drawObjectCard`). 글로만 적힌 참조와 PDF의 링크가 같은 카드를 쓴다. PDF의 링크가 무엇을 가리키는지는 목적지 이름(`figure.*`·`subfigure.*`·`table.*`·`equation.*`, `fig:`·`tab:`·`tbl-`·`eq:`)이나 링크가 덮은 글로 안다. 목적지가 있는 쪽에 링크의 글이 말하는 이름이 없고, 문서의 다른 곳에 그 이름이 하나 있으면 그쪽을 연다(`printedElsewhere`). LaTeX가 부록의 식 (A.1)과 본문의 식 (1)에 같은 목적지를 주기도 하기 때문이다. 본문 문장일 수도 있는 모양의 캡션으로는, 목적지 쪽에 같은 종류의 다른 캡션이 보일 때만 옮긴다. 목적지 쪽의 캡션을 읽지 못한 것일 수 있어서다. 그 쪽에 같은 이름의 줄이 둘이면 목적지 바로 아래의 것이다.

- 범위: 수식은 위아래 본문 사이의 식 줄과 번호, 표는 캡션부터 마지막 괘선이나 칸과 바로 밑의 주까지, 그림은 캡션과 곁의 그림이다. 그림은 캡션 위를, 표는 아래를 먼저 보고, 그쪽이 본문이면 반대쪽을 본다. 그 단의 폭 안에서 글줄과 빈 곳, 그려진 곳을 가려 정한다([`rules-object-extent.ts`](../../src/limn/viewer/js/pdf/rules-object-extent.ts)). 번호가 따로 있는 식들 사이가 뚜렷이 비지 않으면 함께 보인다.
- 처음 크기: 글자가 14px이 되게 그리고, 카드 폭 760px이나 문서 칸에 들지 않으면 줄인다. 글자가 11px보다 작아질 표와 수식은 11px 이상으로 그리고 카드 안에서 스크롤한다. 그림은 전체를 보인다. 좁은 카드에서는 식과 번호 사이의 빈 폭을 줄인다.
- 범위를 모를 때: 표가 다음 쪽에 있거나 캡션 양쪽 어느 것이 제 것인지 알 수 없으면, 글자로만 된 그림이나 옆으로 누운 캡션이면 큰 미리보기로 쪽을 열고 캡션을 화면 안에 두고 칠한다. [쪽 보기]로 연 쪽도 같다.

**카드의 크기와 자리.** 인용 카드와 그림·표·수식 카드는 [쪽 보기]를 누르기 전에도 읽는 사람이 크기를 바꾸고 옮긴다([`view-reference-card.ts`](../../src/limn/viewer/js/pdf/view-reference-card.ts)). 카드의 크기와 확대는 따로 다루지 않는다. 카드를 키우는 까닭은 안의 것을 크게 보려는 것이라, 따로 두면 두 번 조작해야 한다.

| 조작 | 결과 |
| --- | --- |
| 오른쪽 아래 모서리 끌기, 제목 줄에서 Shift와 방향키 | 카드와 안의 그림이 함께 커지고 작아진다. 카드는 그림의 비율을 지켜 잘리는 곳도 남는 종이도 없다. 가로와 세로 가운데 더 멀리 끈 쪽을 따른다 |
| 한 변이 문서 칸에 꽉 찼을 때 | 다른 변으로 끌면 그림이 계속 커지고 카드 안에서 스크롤한다. 폭이 꽉 찬 휴대폰의 표는 아래로 끌면 글자가 커진다 |
| 일부만 보이는 변을 끌 때 | 배율을 두고 창만 여닫는다. 그림 끝까지 열리면 그때부터 커진다 |
| 두 손가락, Ctrl(⌘)과 휠, 트랙패드 핀치 | 카드 안의 그림만 손가락이나 포인터 아래를 붙잡고 확대한다. 원고의 배율은 그대로다. 휠과 트랙패드는 제목 줄과 여백에서도 듣는다. 줄어드는 카드가 포인터에서 벗어나면 다음 휠이 원고를 확대하므로, 카드가 포인터 아래로 따라간다. 한 손가락과 휠은 스크롤이다 |
| 제목 줄 끌기, 방향키 | 옮긴다. 옮기거나 크기를 바꾼 카드는 링크 곁으로 돌아가지 않고 그 자리에 선다. 문서 칸을 벗어날 만큼 커지면 왼쪽과 위로 물러난다 |
| 제목 줄의 [전체 보기]·[확대] | 잘린 카드는 전체를 보이고, 전체가 읽기에 작은 카드는 읽을 크기로 키운다. 전체가 읽을 만한 크기로 보일 때는 없다. 눌러서 버튼이 사라지면 초점은 제목 줄로 간다 |

그림의 배율은 처음 전체가 보이던 배율의 절반에서 글자가 42px이 되는 배율까지다. 크기를 바꾸고 150ms가 지나면 그 배율에 맞춰 PDF에서 다시 그려 흐려지지 않게 한다. 다시 그린 것이 지금보다 1.2배 이상 촘촘할 때만 그리고, 캔버스는 400만 픽셀을 넘지 않는다. 크기의 규칙은 순수 함수다([`rules-card-size.ts`](../../src/limn/viewer/js/pdf/rules-card-size.ts)). 다른 링크를 열면 카드는 그 링크 곁에서 처음 크기로 시작한다.

확인은 `tools/tests/printed_reference.test.mjs`·`object_extent.test.mjs`·`reference_order.test.mjs`·`card_size.test.mjs`와 브라우저 `test_viewer_printed_references.py`·`test_viewer_reference_cards.py`다.

### 벡터 렌더링

뷰어는 같은 빌드의 PDF를 PDF.js로 캔버스에 직접 그린다. 서버가 그린 `pdftoppm -r 150` PNG(A4 한 쪽 1241×1754px)는 데스크톱 폭 맞춤·DPR 2에서 이미 화면 픽셀보다 거칠고, 확대할수록 더 흐려지기 때문이다. PNG는 첫 화면과 폴백으로 남는다. 벡터 렌더링이 쓰는 서버 경로는 `GET /pdf`·`GET /vendor/pdfjs/…` 둘이다([api.md](api.md)). `vendor` 경로는 `.mjs` 이름 하나만 받고 폴더 밖(심볼릭 링크 포함)을 가리키지 않는다(`limn.files.vendor_file`).

| 항목 | 규칙 |
| --- | --- |
| 라이브러리 | `pdfjs-dist` 6.3.289 `legacy` 빌드를 `src/limn/vendor/pdfjs/`에 담는다(외부 CDN 없음). 출처·sha256·뺀 파일의 근거는 [`src/limn/vendor/pdfjs/README.md`](../../src/limn/vendor/pdfjs/README.md) |
| 문서 | `GET /pdf?build=<META.pages_build>` — 쪽 이미지와 같은 빌드의 PDF. 쪽 수가 화면과 다르면 쓰지 않는다 |
| 백킹 크기 | 쪽 CSS 크기 × `devicePixelRatio` × (브라우저 핀치 배율, 1 이상). 앱 확대는 쪽마다의 CSS 폭(`pt_w × PAGE_SCALE`)에 이미 들어 있다. 그래서 좁은 쪽도 넓은 쪽과 같은 선명도로 그린다 |
| 가로·세로 | 따로 맞춘다(렌더 `transform`의 세로 배율). 쪽 상자 비율은 PNG 픽셀 수에서 왔고 PDF 쪽 비율과 0.1% 안쪽으로 다르다. PNG도 쪽을 그 상자에 꽉 채워 그렸으므로, 이렇게 해야 글자가 PNG 때와 같은 % 자리에 온다 |
| 가시 영역 | `IntersectionObserver`(root `#left`, 위아래 150%) 안의 쪽만 그린다. 밖으로 나간 쪽의 캔버스는 크기를 0으로 줄여 떼어 낸다(사파리도 메모리를 바로 돌려준다). 그 쪽의 그리기 명령과 푼 그림도 PDF.js에서 놓는다(`releasePageData`). PDF.js는 스스로 놓지 않으므로, 글자 자리나 참조 미리보기 때문에 캔버스 없이 읽은 쪽도 읽기가 끝나면 놓는다 |
| 순서 | 화면 안의 쪽을 가운데에서 가까운 순으로, 한 번에 한 장. 쪽 캔버스 → 상세 캔버스 순 |
| 픽셀 상한 | 캔버스 한 장 16,777,216 픽셀(iOS 캔버스 한계, 모바일 메모리). 넘으면 쪽 캔버스를 상한까지 낮추고, 화면에 보이는 부분(+화면 크기의 25% 여유)만 원래 해상도로 그린 **상세 캔버스**(`.dt`)를 쪽 안 % 좌표로 겹친다. 스크롤해 상세 영역을 벗어나면 다시 그린다 |
| 다시 그리기 | 확대·창 크기·DPR이 바뀌면 그리던 것을 취소하고 150ms 뒤 다시 그린다. 그동안에는 옛 캔버스가 CSS로 늘어나 보인다(깜빡임 없음). 끝나면 새 캔버스로 바꿔 끼운다. 새로 연 문서나 빌드에는 늘여 보일 캔버스가 없으므로 기다리지 않고 바로 그린다 |
| 재빌드 | 캔버스를 걷어 새 PNG를 먼저 보이고(옛 PDF 그림이 새 좌표 위에 남지 않게), 새 빌드의 PDF를 열어 다시 그린다. 옛 문서는 `loadingTask.destroy()`로 닫는다 |
| 폴백 | pdf.js를 못 불러오거나(`vendor` 404·네트워크), PDF를 못 열거나, 쪽 수가 다르거나, 그리다 실패하면 캔버스를 모두 걷는다. 밑에 늘 있는 PNG `<img>`가 그대로 보이고, 상태 칩 'PNG 보기'(`#vec-chip`)가 사유를 설명에 싣는다. 아직 읽지 못한 목차는 `이 PDF의 목차를 읽지 못했습니다.`로 바뀐다(`outlineUnread`). 성공한 빌드가 없어 PDF도 없는 문서는 PDF를 청하지 않고 칩도 띄우지 않으며, 목차 자리에 `아직 PDF가 없습니다.`를 보인다. 서버의 `pdftoppm` 렌더는 그대로 둔다(첫 화면·폴백) |
| 텍스트 레이어 | 넣지 않는다. 드래그가 글자 선택이 아니라 영역 선택이라, 글자 선택 레이어가 있으면 끌기와 다툰다. 복사는 원문 스니펫(작성 패널)으로 한다. 본문 검색은 같은 PDF의 글자를 읽기만 하고 레이어 없이 상자만 그린다(§본문 검색) |

**좌표 체계는 PNG와 같다.** 캔버스는 `pointer-events:none`이라 드래그와 길게 누르기는 쪽 상자(`.pg`)가 받는다. `frac`은 쪽 상자 대비 비율이다. 쪽 상자의 크기·비율은 PNG에서 정한다. `pt_w`·`pt_h`도 PNG에서 온다(서버의 `limn.builds.artifacts.page_list`가 PNG 머리의 픽셀 크기와 dpi로 계산한다).

### PDF 영역 전용 확대

PDF 영역의 확대 입력을 가로채 쪽의 배율(`PAGE_SCALE`)만 바꾼다. 가로채지 않으면 브라우저 페이지 확대가 되어 사이드바와 도구 줄까지 커지기 때문이다.

**쪽은 지면 크기에 비례한다.** 쪽 상자의 폭은 그 쪽의 지면 폭(`pt_w`, pt)에 문서 하나의 배율 `PAGE_SCALE`(pt당 CSS px)를 곱한 값이다(`pageWidth`, 정수 px). 그래서 그림 문서의 한 단 그림(약 252pt)은 두 단 그림(522pt)의 절반 폭으로 그려진다. 모든 쪽을 한 폭으로 그리면 작은 그림일수록 크게 늘어나, 지면에서 어떤 크기일지 가늠할 수 없기 때문이다. 가장 넓은 쪽보다 좁은 쪽은 쪽들의 칸 가운데에 선다. 쪽 크기가 모두 같은 원고는 예전과 같은 폭으로 보인다.

**원고의 가로 쪽은 세로 쪽의 폭으로 그린다.** 그림 문서가 아니고 쪽의 절반 이상이 세로인 문서에서, 높이보다 폭이 넓은 쪽은 가장 넓은 세로 쪽의 폭(pt)까지만 넓게 그린다(`drawnWidths`, `pdf/rules-page-widths.ts`). 넓은 표 한 장을 가로로 눕힌 원고에서 그 쪽까지 지면 비례로 그리면 폭 맞춤이 그 쪽에 맞춰지고, 휴대폰에서 나머지 모든 쪽의 글자가 A4 기준으로 29% 작아지기 때문이다. 가로 쪽은 그만큼 작게 보이므로 표의 작은 글자는 확대해서 읽는다. 이 쪽만은 배율 표시와 [100%]가 지면 크기를 뜻하지 않는다. 크기를 견주려고 여는 그림 문서와, 가로 쪽이 더 많은 발표 자료는 모든 쪽이 지면에 비례한다. 나란히 보기의 옆 칸과 비교 PDF도 같다. 아래에서 "가장 넓은 쪽"은 이 폭으로 센 것이다. 확인은 `ActualSize`, `SidePages`와 `test_revision_zoom.py`다.

**배율 %는 지면 크기 기준이다.** 100%는 인쇄한 지면 크기다. 1pt는 1/72in이고 CSS의 1in는 96px이므로 `PAGE_SCALE = 96/72`다(`POINT_PX`). [메뉴]의 배율 표시는 `PAGE_SCALE ÷ POINT_PX`를 반올림한 값이다(`zoomPercent`). 다른 PDF 뷰어의 100%와 같은 기준이다. CSS의 1in는 기기의 실제 화면 밀도와 조금 다를 수 있으므로, 화면에서 자로 잰 크기와 지면이 정확히 같다는 뜻은 아니다.

**폭 맞춤은 가장 넓은 쪽을 맞춘다.** [↔]·Ctrl/⌘ 0은 가장 넓은 쪽이 PDF 칸에 맞는 `PAGE_SCALE`다(`fitScale`). 쪽마다 폭을 맞추면 쪽마다 배율이 달라져 크기를 견줄 수 없기 때문이다. 칸의 폭은 모든 대역에서 `#left`의 안쪽 폭(패딩을 뺀 폭, 정수 px)이다(`fitWidth`). 마우스의 넓은 화면은 `#left` 폭에서 48px를 뺐는데, 패딩이 왼쪽 44px·오른쪽 16px라 맞춘 쪽이 12px 옆으로 스크롤됐기 때문이다. 그래서 폭 맞춤한 쪽과 칸에 들어가는 쪽은 옆으로 스크롤되지 않는다.

**[100%]는 지면 크기다.** 데스크톱 도구 줄의 배율 버튼(지금 배율을 보이는 [↔] 앞 버튼, §패널 정리)과 모든 대역의 [보기] 배율 줄 `[−] 120% [+] [100%] [↔]`이다. 버튼처럼 PDF 칸 가운데를 기준으로 삼는다. 단축키는 없다. Ctrl/⌘ 1은 브라우저의 첫 탭으로 가는 키라 빼앗지 않는다. Ctrl/⌘ `=`·`−`·`0`은 Limn 안에서 브라우저의 페이지 확대를 대신할 뿐이지만, 탭 전환은 Limn 밖의 일이다. 변경 보기에서는 두 버튼이 숨는다. 비교 PDF의 배율은 그 칸의 폭 맞춤 기준이라 갈 지면 크기가 없다.

**문서가 열리는 배율.** 저장된 배율이 없으면 그림 문서는 가장 흔한 쪽 폭(쪽 폭의 최빈값, 같으면 넓은 쪽, `commonWidth`)이 PDF 칸에 들어갈 때 지면 크기로 열린다. 개념도의 522pt 쪽이 들어가면 664pt 그림 두 장은 옆으로 스크롤된다. 흔한 쪽도 들어가지 않으면(휴대폰, 패널을 연 좁은 데스크톱) 흔한 쪽을 칸에 맞춘 배율로 연다(`openScale`). 그림은 지면에서 어떤 크기인지를 보려고 여는 문서이고, 드문 넓은 쪽 하나가 모든 그림을 줄이면 안 되기 때문이다. [↔]는 여전히 가장 넓은 쪽을 맞춰, 스크롤 없이 모두 보는 길로 남는다. LaTeX 원고와 보기 전용 PDF는 예전과 같다. 넓은 화면에서는 가장 넓은 쪽을 안쪽 폭에 맞추되 900px를 넘지 않고, compact에서는 안쪽 폭에 맞춘다.

**저장.** 넓은 화면(`wide`)에서 바꾼 배율은 이 브라우저에 저장되고, 문서 종류마다 따로다. LaTeX 원고와 보기 전용 PDF는 예전처럼 가장 넓은 쪽의 화면 폭(`pinPrefs.w`, px)을 모든 원고가 나눠 쓴다. 그림 문서는 지면 크기에 대한 배율(`pinPrefs.figZoom`, 1 = 100%)을 모든 그림 문서가 나눠 쓴다. 원고를 확대했다고 그림이 지면 크기로 열리지 않게 되면 안 되고, 크기가 다른 그림 문서끼리는 같은 %가 같은 뜻이기 때문이다. 이전 판이 저장한 폭(`w`)은 원고를 읽으며 고른 값이므로 그림 문서는 쓰지 않는다. 그림 문서는 그 폭이 있어도 처음에는 위의 기본 배율로 열린다. 원고는 그 폭을 예전 그대로 쓴다. compact에서 바꾼 배율은 저장하지 않는다. 화면이 고르는 배율과 다른 배율을 고른 동안(`ZOOMED`, `markZoomed`)에만 다시 맞춤에서 살아남는다. 지면 크기로 열린 그림에서 [↔]를 누른 것도 고른 배율이다. 문서를 오가는 동안 보던 배율은 문서마다 탭에 남는다(`VIEW_BY`의 `k`, 이전 판이 남긴 폭 `w`도 읽는다).

| 입력 | 처리 |
| --- | --- |
| Ctrl(⌘)+휠(`#left` 위) | `wheel`을 `passive:false`로 받아 `preventDefault`. 마우스 휠 한 칸(\|dy\|≥50 또는 줄 단위)은 버튼 한 번과 같은 1.2배, 트랙패드 핀치(크롬·파이어폭스는 ctrlKey가 붙은 잘게 나뉜 wheel)는 `exp(−dy/100)`(크롬이 핀치 배율을 휠로 바꾸는 식의 역, 한 이벤트 ±18로 자름). 한 프레임에 모아 한 번 적용한다 |
| 사파리 트랙패드 핀치 | `gesturestart`/`gesturechange`의 `e.scale`(시작 폭 × scale) |
| Ctrl(⌘) + `=`·`+` / `−` / `0` | 확대 / 축소 / 폭 맞춤. 입력 칸에 포커스가 있으면 가로채지 않는다 |
| 두 손가락(터치) | `#left`에 `touch-action: pan-x pan-y` — 브라우저 핀치·두 번 탭 확대를 막고 스크롤만 넘긴다. `touchstart`/`touchmove`(`passive:false`)에서 두 손가락 거리 비율로 `PAGE_SCALE`을 바꾸고, 두 손가락 가운데 점 밑의 자리가 손가락을 따라가게 스크롤한다. 선택 모드의 쪽은 `touch-action:none`(한 손가락 = 선택, 두 손가락 = 같은 앱 확대). 두 번째 손가락이 닿으면 그리던 선택 상자와 길게 누르기를 버린다. PDF 영역에 닿은 손가락만 센다. 태블릿을 쥔 엄지가 패널에 닿아 있을 때 PDF 위의 한 손가락은 확대가 아니라 한 손가락의 조작(스크롤, 길게 누르기, 선택 모드의 끌기)이다. 크로미움은 이 둘을 두 손가락 제스처로 묶어 스크롤하지 않으므로 뷰어가 그 손가락만큼 `#left`를 스크롤한다(`followLone`, 손을 뗀 뒤 미끄러짐은 없다). 세 번째 손가락을 뗀 뒤에는 남은 두 손가락의 간격에서 확대를 이어 간다(`PinchFingers`) |
| 버튼 [＋]·[−]·[100%]·[↔ 폭 맞춤] | 같은 1.2배 단계, 지면 크기, 폭 맞춤(PDF 영역 가운데 기준) |

**기준점을 지킨다.** 확대할 때 포인터 밑의 쪽과 그 쪽 안 비율을 잡아 둔다. 키보드·버튼이면 PDF 영역 가운데가 기준이다. 폭을 바꾼 뒤, 그 비율 자리가 같은 화면 좌표에 오게 `#left`를 스크롤한다. 폭 맞춤은 보던 쪽의 위쪽 자리를 지키고 가로 스크롤을 처음으로 되돌린다.

**다시 그린 빌드에서도 배율은 그대로다.** 쪽 수가 같고 쪽 크기만 바뀐 새 빌드(다시 그린 그림)는 같은 배율 `PAGE_SCALE`로 새 지면 폭을 받는다(`reapplyScale`). 변경 보기가 PDF 칸(`#left`)을 숨기고 있으면 그 칸은 폭이 0이라 한계(아래)에 댈 폭이 없다. 그 폭으로 한계를 적용하면 한계가 최소 160px 기준으로 좁아져, 1800px로 보던 쪽이 지면 크기(letter 쪽이면 816px)로 잘리고 원고로 돌아와도 그대로이므로, 숨은 동안에는 배율을 두고 쪽 상자의 폭만 새 지면 폭으로 바꾼다. 한계는 칸이 다시 보일 때 그 폭으로 적용한다(`boundScale`, 읽던 자리를 지킨다). 확인은 `ActualSize`다.

**한계.** 가장 넓은 쪽의 폭이 폭 맞춤 폭의 0.5–5배이고 최소 160px이다. 이 범위는 지면 크기를 늘 품도록 넓힌다(`widthBounds`). 아주 넓은 화면에서는 폭 맞춤의 절반이 지면 크기보다 커서 [100%]에 닿지 못했고, 160px보다 작은 쪽(72pt는 96px)은 최소 폭 때문에 지면 크기로 볼 수 없었기 때문이다. 한계는 반올림하지 않는다. 반올림한 한계가 지면 크기를 픽셀 일부만큼 밀어내(522pt가 697px) 100%에 닿지 못했다. 쪽이 넘치면 `#left` 안에서만 가로로 스크롤되고 `body`는 넘치지 않는다.

**패널은 영향이 없다.** 사이드바·시트·도구 줄은 `#left` 밖이라 영향을 받지 않는다. 패널 위의 Ctrl+휠은 PDF 영역이 아니므로 가로채지 않는다.

**Markdown 문서는 가로채지 않는다.** 쪽이 없어 바꿀 배율이 없다. Ctrl(⌘)+휠과 Ctrl(⌘) `=`·`−`·`0`은 브라우저의 페이지 확대로 간다. 두 손가락과 사파리 트랙패드의 제스처(`gesture*`)도 막지 않고, `#left`의 `touch-action`에 `pinch-zoom`을 더해 브라우저가 페이지를 확대한다. 글이 단 폭에 맞춰 다시 흐르므로 휴대폰에서도 확대 없이 읽힌다. 배율 버튼과 [보기]의 배율 줄은 숨는다(§Markdown 화면).

**뷰포트 메타는 확대를 막지 않는다.** `maximum-scale`·`user-scalable=no`를 넣지 않는다. 패널 쪽 핀치는 브라우저 확대라, 접근성 확대를 빼앗지 않는다.

## Markdown 화면

Markdown 문서(`kind:"markdown"`, `--doc` 경로가 `.md`)는 PDF가 없다. 뷰어가 원문에서 바로 그리고, 그린 블록마다 원문 줄 범위를 붙인다. 그래서 고른 글이 원문의 `lo..hi`로 곧바로 바뀐다. 탭·패널·목록·작성 패널·카드는 PDF 화면과 같고, `#doc` 안의 문서 영역만 다르다. 문서 읽기와 그리기의 진입점은 [`js/markdown/view.ts`](../../src/limn/viewer/js/markdown/view.ts)다. 파싱은 `flow-parse.ts`가 [`md-parse.mjs`](../../src/limn/viewer/md-parse.mjs)에 맡기고, 블록은 `view-blocks.ts`가 그린다. 선택 입력과 줄 범위 계산은 `input-selection.ts`와 `flow-pick.ts`, 화면 스타일은 [`md-surface.css`](../../src/limn/viewer/css/md-surface.css)에 있다. 결정은 [ADR-0025](../adr/0025-html-document-surface.md) D1·D6·D7이고, 원고 트리의 그림과 문서 사이 링크는 [ADR-0030](../adr/0030-markdown-tree-images-and-document-links.md), 머리 정보와 수식 인식은 [ADR-0032](../adr/0032-markdown-front-matter.md), 수식 그리기는 [ADR-0036](../adr/0036-markdown-drawn-math.md)다. 이 화면에서는 남이 쓴 글을 뷰어와 같은 출처에서, 읽는 사람의 신원으로 그린다. 그래서 아래 규칙은 보안 경계이기도 하다([architecture.md](architecture.md) 불변식 9).

### 그리기

- **줄의 권위는 서버다.** `GET /api/source`가 서버가 센 줄 목록(`str.splitlines()`)을 준다. 뷰어는 그 줄을 `\n`으로 이어 파서에 넣을 뿐 원문 바이트를 다시 나누지 않는다. 그래서 `\r\n`·외톨이 `\r`·폼 피드·`\v`·U+2028·U+2029·`\x1c`–`\x1e`·`\x85`가 있어도 화면의 줄 번호와 핀·`/api/snippet`의 줄 번호가 같다.
- **파싱은 전용 worker에서 한다.** 처음 Markdown 문서를 열 때 같은 출처의 모듈 worker(`GET /md-parse.mjs`)를 띄우고, 그 worker가 번들한 markdown-it을 같은 출처에서 가져온다. 원시 HTML은 따로 토큰으로 받고(`html:true`), 맨 주소를 링크로 바꾸지 않으며(`linkify:false`), 따옴표·줄표를 바꾸지 않는다(`typographer:false`). worker는 토큰을 평범한 객체로 돌려준다. 한도를 넘었으면 토큰 없이 어느 한도인지만 돌려준다(§한도와 원문 줄 보기). 메인 스레드에서 파싱하면 큰 문서가 그동안 화면을 멈추고 중간에 끊을 수 없기 때문이다.
- **DOM 호출로만 짓는다.** 토큰을 따라 `createElement`·`textContent`로 짓는다. markdown-it의 HTML 렌더러는 쓰지 않으므로 `innerHTML` 싱크는 `setHtml()` 하나로 남는다(§마크업 만들기). `style` 속성도 쓰지 않는다. 표 칸의 정렬은 클래스(`md-al-left` 등)로, 배지의 높이와 그림 상자의 비율(§그림)은 CSSOM으로 준다(§페이지 정책).
- **원시 HTML은 그리지 않는다.** HTML 블록은 줄 범위를 가진 자리표시(`HTML N줄 · 그리지 않습니다`와 첫 줄)이고 핀을 받는다. 인라인 태그는 코드 글자로 보인다. 둘 이상 잇달아 선 HTML 블록(README 머리의 가운데 맞춘 로고·배지)은 접힌 자리표시 하나다. 펼침 화살표(`chevron-right`, 펴면 아래로 돈다)와 `HTML 블록 N개 · M줄 · 그리지 않습니다`를 단 단추가 그 묶음을 펴고 접는다(`data-act="md-html-run"`, `aria-expanded`). 펴면 블록마다 제 자리표시가 서고 저마다 핀을 받는다. 줄 범위(`data-lo`·`data-hi`)는 보이는 것에만 붙는다. 접으면 묶음이 그 줄 전체를 맡은 HTML 블록 하나이고, 펴면 블록마다 제 줄을 맡는다(나머지는 `data-r-lo`·`data-r-hi`에 둔다). 그래서 표시·고르기·사다리·읽는 줄이 숨은 것을 읽지 않는다. 펴고 접은 것은 다시 그리면 잊는다. 자리표시 다섯 장이 화면 하나를 채워 본문이 첫 화면 밖으로 밀렸기 때문이다.
- **숨은 문자는 이름 상자다.** 원문의 글이 그려지는 모든 곳(문단, 제목, 목록 항목, 표 칸, 링크의 글, 인라인 코드, 코드 블록의 줄, 머리 정보의 줄, 줄 안의 수식과 따로 선 수식의 줄, HTML 자리표시의 첫 줄, 그림 자리에 선 대체 글)이 보이지 않거나 글 순서를 바꾸는 문자를 텍스트 화면과 같은 목록·예외·이름 상자로 보인다(§숨은 문자, `drawText`). 원문 문자는 상자 안에 그대로 있어 선택·복사·핀의 인용이 원문의 글자를 갖는다. 그래서 그린 줄이 원문과 다른 순서로 읽히지 않는다. markdown-it이 푼 문자 참조(`&#x202E;`)도 그린 글에 든 문자라 같이 표시한다. **그 목록의 문자가 든 수식은 그리지 않는다**(§수식): 그리면 그 문자도 그 표시도 화면에 없기 때문이다. 파일 맨 앞의 BOM은 문법을 읽을 때 뺀다(`md-parse.mjs`의 `parseMarked`). 그래서 첫 줄의 제목·목록·코드 울타리도 그대로 읽힌다. 첫 줄이 문단이나 머리 정보이면 BOM을 텍스트 화면처럼 글의 첫 글자로 둔다(그리기 문맥의 `bom`). 그런 문자가 있으면 첫 블록 위의 알림(`.tx-note[data-note=marks]`, `role="status"`)이 `보이지 않거나 글 순서를 바꾸는 문자 N개를 이름으로 표시했습니다` 라고 말한다. 알림은 글 흐름 밖이라 고르거나 복사되지 않는다. 상자 하나는 그린 요소 둘이고 일 하나다(§한도와 원문 줄 보기). 대부분의 글에는 그런 문자가 없어, 문자열마다 정규식 검사 한 번으로 글자 노드 하나가 된다. 목차의 항목과 절 표시줄은 글자만 들어가는 곳이라 제목의 숨은 문자를 `⟨U+202E⟩` 처럼 글자로 쓰고 120자에서 자른다(`clipMarkedText`, `HEADING_CLIP`).
- **NUL이 있는 문서는 원문 줄 보기다.** markdown-it은 CommonMark 규칙대로 NUL(U+0000)을 U+FFFD로 바꾸고, 인라인 토큰에는 그 자리를 되찾을 열 정보가 없다. 그려 두면 그린 글이 원문과 다른 문자를 갖고 상자도 알림도 없다. 원문에 진짜 U+FFFD가 있을 수 있어 자리를 짐작해 되돌리지도 않는다. 그래서 어느 줄에든 NUL이 있으면 파싱하지 않고 원문 줄 보기로 간다(`nul`, §한도와 원문 줄 보기). 그 보기는 NUL을 `␀` 상자로 남겨 복사와 핀의 인용이 U+0000을 갖는다.
- **머리 정보는 원문 줄 그대로 보인다.** 문서 맨 앞의 YAML 머리 정보는 제 블록(`data-kind="front"`)이다. 문서 자체의 첫 줄이 `---`(앞의 바이트 순서 표시와 끝 공백은 받고, 들여 쓴 줄과 `----` 는 아니다)이고, 둘째 줄이 비지 않고 YAML 매핑을 열며(키와 쌍점, 또는 `#` 주석), 뒤의 한 줄이 `---` 나 `...` 일 때만이다(worker의 `mdFrontMatter`, Pandoc `yaml_metadata_block` 에 둘째 줄 검사를 더함). 인용이나 목록 항목의 첫 줄, 문서 중간의 블록은 아니다. 어긋나면 지금처럼 구분선·setext 제목·문단으로 읽는다. 상자 하나가 두 `---` 줄까지 줄 범위를 가지고, 머리 줄(화면 언어로 `머리 정보 · YAML N줄`) 아래 코드 상자에 안쪽 줄을 서버의 줄 그대로 하나씩(`span[data-line]`) 넣는다(`drawFrontMatter`). YAML은 파싱하지 않으므로 링크·그림·마크업이 없다. 긴 값은 상자 안에서 접는다(`pre-wrap`). 휴대폰에서 옆으로 끌면 글 고르기와 부딪히기 때문이다. 펼쳐 둔다. 핀이 그 줄(제목, 날짜, 태그)에 붙는다. 제목이 아니므로 목차·절 표시줄·절 단계에 들지 않는다. 그래서 스킬 파일의 `name:`·`description:` 이 h2 제목으로, YAML 주석이 h1 제목으로 보이던 일이 없다.
- **TeX 수식을 알아본다.** `$…$`·`$$…$$`(Pandoc `tex_math_dollars`: 여는 `$` 뒤와 닫는 `$` 앞이 공백이 아니고 닫는 `$` 뒤가 숫자가 아님. 그래서 `$5 와 $10` 은 글자다)와 `\(…\)` 는 줄 안의 수식이고, `$$` 나 `\[` 로 시작하는 줄에서 닫는 기호로 끝나는 줄까지는 따로 선 수식이다. 줄 안의 `\[1\]` 은 지금처럼 이스케이프한 대괄호다. 수식 안에서 백슬래시는 다음 글자를 넘기고(`\$` 는 수식을 닫지 않는다), 먼저 시작한 코드 스팬이 이긴다. 코드 스팬 안의 기호는 줄을 넘는 코드 스팬이어도 수식을 닫지 못한다. 빈 줄은 넘지 않는다(worker의 `mdMathInline`·`mdMathBlock`). 그래서 기울임·굵게·이스케이프가 수식 안의 `*`·`_`·`\` 를 가져가지 못한다. 알아본 수식은 **번들한 KaTeX가 그린다**(§수식). 그리지 못하는 수식만 구분 기호까지 원문 글자 그대로 남는다 — 줄 안의 수식은 `code.md-math` 하나이고, 글꼴은 코드 스팬과 같은 고정폭이지만 바탕색이 없다(수식이 많은 표가 얼룩지지 않고 코드 스팬과 구별된다). 따로 선 수식은 코드 블록처럼 줄마다 하나인 상자(`pre.md-math-block`, `data-kind="math"`)이고, 목록·인용 안에서는 들여쓰기와 `>` 를 뺀 글자다. 긴 줄은 상자 안에서 접는다. 따로 선 수식은 펜스처럼 문단을 끊는다. 다만 바깥 인용이 제 문단의 이어짐(게으른 줄)으로 받은 줄에서는 안쪽 인용에서도 열리지 않는다. 그 줄 뒤의 줄을 두 인용이 다른 곳부터 읽어 답이 갈리면, CommonMark가 한 문단으로 두는 글이 끊긴다. 그래서 머리 정보도 수식도 생기지 않는 문서는 번들 그대로의 markdown-it과 같은 블록으로 읽힌다. 글자로 남은 수식에는 따로 표시·툴팁·`aria-label` 을 두지 않는다. `$` 가 이미 수식이라고 말하고, 화면 낭독기는 TeX를 고칠 사람이 들어야 할 글자를 그대로 읽는다. 닫는 기호가 없는 여는 기호는 실패한 훑기를 기억해 한 번만 읽는다. 그래서 닫히지 않은 `\(` 1 MiB나 `\[` 줄 수천 개도 파싱 시간이 번들 그대로의 markdown-it과 비슷하다.
- **단의 폭은 문서 영역을 넘지 않는다.** 단은 문서 영역이 허락하는 만큼, 많아야 46rem이다. PDF의 `#doc`은 가장 넓은 쪽만큼 넓어지지만(`fit-content`), 이 화면에서 그렇게 두면 긴 코드 줄이나 넓은 표가 단을 휴대폰 화면 밖으로 넓힌다. 그래서 긴 줄과 넓은 표는 제 상자 안에서 옆으로 넘긴다.
- **그림은 원고 트리 안의 것만 불러온다.** 규칙은 §그림이다.
- **원문이 바뀌면 다시 그린다.** 빌드가 없으므로 가벼운 meta 폴링([build-sync.md](build-sync.md) §자동 동기화 (가벼운 meta 폴링))의 `src_mtime`이 마지막으로 읽은 원문의 값과 다르면 원문을 다시 읽어 그린다. 읽은 값(`MARKDOWN_VIEW.mtime`)은 답을 받은 읽기만 적는다. 읽기가 나가 있는 동안에는 같은 변경으로 다시 묻지 않고(`MARKDOWN_VIEW.asked`), 읽기가 실패하면 그 표시를 지워 다음 폴링이 다시 읽는다. 폴링이 읽기 전에 값을 적던 때는 읽기 한 번이 실패하면 `원문을 읽지 못했습니다`가 원문이 다시 바뀔 때까지 남았다. 다시 그려도 단 위쪽에 걸친 원문 줄과 그 줄이 위로 넘어간 px를 지켜 읽던 자리에 남는다. 위에 글이 더해지거나 빠지면 줄 번호가 아니라 글을 따라간다(`followedLine`). 두 판이 앞뒤에서 같은 부분을 맞추고, 그 사이에서는 양쪽에 한 번씩만 있는 줄로 자리를 찾는다. 고친 줄은 이웃한 줄 사이의 제자리로, 없어진 줄은 그 앞에 남은 줄로 읽는다. 변경사항 보기에 숨은 채 다시 그려도, 다른 문서를 보는 사이 바뀐 문서로 돌아와도 같다. 새로고침한 뒤에는 앞선 원문이 없어 줄 번호로 돌아간다. 원문을 읽지 못해 알림이 문서 자리에 서 있는 동안에는 읽을 줄도 되돌릴 줄도 없으므로 앞서 읽던 자리를 두었다가, 다음에 그린 문서에서 되돌린다. 문서를 바꿨다 돌아올 때도 그 자리를 기억해 둔다(§여러 문서 전환). 맨 위에서 떠났으면 맨 위로 돌아오고, 변경사항 보기에서 떠났으면 단이 숨기 전에 읽던 줄로 돌아온다.
- **단의 폭이 바뀌어도 읽던 줄에 남는다.** 회전, 옆 패널 접기, 창 크기 바꾸기, 목차 열기는 단을 다시 흘린다. 스크롤 위치만 두면 위끝의 줄이 수십 줄 옮겨 갔다(L247 → L307). 그래서 폭이 그대로인 동안 스크롤할 때마다와 그린 뒤에 위끝의 줄 요소와 그 줄 안에서 위끝이 선 비율을 읽어 두고(`readSpot`), 폭이 바뀌면 그 자리로 되돌린다(`keepReadingSpot`). 위끝이 그 요소의 끝을 지나 줄 사이(행간의 나머지, 블록의 여백)에 섰으면 지난 px도 읽어 둔다(`past`). 그 사이는 폭이 바뀌어도 그대로라 비율이 아니라 px로 둔다. 비율만 두면 줄 사이에 선 위끝이 요소의 끝으로 당겨져 8px까지 어긋났다. 되돌리는 곳은 `relayout`과 단의 `ResizeObserver`다. 후자는 배치 뒤 그리기 전에 돌아 화면이 튀지 않는다. 맨 위는 맨 위로 남는다. 고른 줄(`.md-sel`)이 화면에 보였으면 되돌린 뒤 그 줄도 다시 보이게 한다(`revealBox`, 넓은 화면 포함). 위끝만 지키면 단이 좁아질 때 아래쪽의 고른 줄이 화면 밖으로 밀려 작성 패널만 남았다. PDF 화면이 쪽과 쪽 안의 비율로 자리를 지키는 것(`topAnchor`)과 같은 규칙이다. 핀의 [보기]와 [바뀐 곳]은 페이지가 그 자리에서 끝내는 이동이라, 스크롤한 자리에서 바로 읽는다(`showLines`). 제목 이동이 내려앉을 때(`endLandedJump`)와 같다. 스크롤의 프레임을 기다리면, 그 프레임 전에 폭이 바뀔 때 점프하기 전의 자리로 돌아갔다. 단이 배치되지 않은 동안(변경사항 보기 아래 숨었거나 폭이 0, `isColumnLaidOut`)은 읽지도 되돌리지도 않고 앞서 읽은 자리를 둔다. 숨은 단은 폭 0, 위끝의 줄 없음으로 읽혀, 변경사항 보기에서 돌아오면 문서 처음으로 갔다(L247 → L1). 숨은 사이에 폭이 바뀌었으면(변경사항 보기에서 회전) 다시 보일 때 새 폭에서 그 자리로 되돌린다. 숨은 사이에 원문이 바뀌어 다시 그렸으면(가벼운 폴링) 그 자리는 요소가 아니라 원문 줄과 그 줄 안의 비율로 남고, 다시 보일 때 그 줄의 새 요소를 찾아 폭이 같아도 되돌린다. 숨은 채 읽은 위치로 되돌리거나 자리를 지우면, 앞 문단이 길어진 만큼 위끝이 앞 줄로 갔다(L247 → L81). 그 줄이 원문에서 없어졌으면(원문이 짧아졌으면) 그 앞에서 남은 가장 가까운 줄의 위끝으로 되돌린다(`nearestLineElement`). 화면에 보이는 채 다시 그렸을 때처럼 줄어든 문서의 끝 가까이에 남는다. 없어진 줄을 맨 위로 읽으면 문서 처음으로 갔다(L247 → L1).
- **문서의 언어는 모른다고 말한다.** `#md`는 `lang=""`이다. Markdown은 제 언어를 적지 않고, 화면 언어(`<html lang>`, `?lang=`)는 문서의 언어가 아니다. 물려받게 두면 영어 화면에서 한국어 문서를 영어 음성으로 읽는다. 글자로 언어를 짐작하지 않는다. 한 문서에 여러 언어가 섞이고, 틀린 짐작은 모른다는 말보다 나쁘기 때문이다. 원문 줄 보기의 머리 줄은 뷰어의 말이라 화면 언어다.
- **렌더러는 그리기 문맥을 받는다.** 짓기(`renderTokens`)와 그 아래 함수는 줄을 세고 요소를 세고 제목을 모으는 상태를 그리기 문맥(`RenderContext`: 줄, 지은 요소 수, 상자에 넣은 문자 수, BOM, 제목)에서 읽고 쓴다. 문서 화면의 문맥은 `MARKDOWN_VIEW` 자신이고, 변경 보기의 그린 비교는 쪽마다 제 문맥(`newRenderContext`)으로 짓는다(§변경 보기). 그래서 두 판을 짓는 동안에도 문서 화면의 줄·요소 수·제목이 그대로이고, 두 짓기가 같은 방식으로 차례를 넘긴다. 다 그린 뒤 불러오지 못한 그림의 대체 글은 그 그림이 든 그리기의 문맥에 센다(`renderContextOf`).
- **새로 그리기는 앞선 그리기를 버린다.** 문서를 바꾸거나 새 원문이 오면 기다리던 읽기·파싱·짓기는 다음 기다림에서 멈춘다. 파싱 중이던 worker는 끝내고(`terminate`) 다음 파싱에서 새로 띄운다.

### 수식

알아본 TeX 수식(§그리기)은 번들한 **KaTeX 0.19.1**이 그린다([ADR-0036](../adr/0036-markdown-drawn-math.md)). 모듈·스타일시트·글꼴은 `src/limn/vendor/katex/` 에 있고 같은 출처에서만 온다(출처·판·갱신 절차는 [`vendor/katex/README.md`](../../src/limn/vendor/katex/README.md)).

- **페이지가 그린다.** 파싱 worker는 받은 글을 토큰으로 돌려줄 뿐이다([architecture.md](architecture.md) 불변식 9). 페이지가 `katex.render` 로 DOM을 짓는다 — KaTeX도 `createElement`·`createElementNS`·`createTextNode` 로만 짓고 치수는 CSSOM(`node.style`)으로 주므로, 「DOM 호출로만 짓는다」와 페이지 정책을 둘 다 지킨다(§마크업 만들기). `renderToString` 의 글자를 넣는 길은 쓰지 않는다.
- **수식이 있을 때만 받는다.** 파싱 결과의 토큰에 수식이 있으면 `import('/vendor/katex/katex.mjs?v=<판>')` 한 번과 스타일시트 링크 한 번이다(`hasMath`·`loadTexRenderer`). 받는 사이에 다시 그리는 문서와 옆 칸도 그 한 번을 함께 기다렸다가 그린다. 수식 없는 문서·PDF·텍스트 문서는 한 바이트도 더 받지 않는다. 글꼴은 스타일시트가 부르는 것만 받는다(원고 세 편 189식은 20개 가운데 5개).
- **그릴 수 있으면 그린다.** 되돌림은 그릴 수 없거나 그려서는 안 되는 다섯 경우뿐이다 — 모듈을 받지 못함, 스타일시트가 오지 않음(꾸밈 없는 KaTeX 마크업은 읽을 수 없다), KaTeX가 그 TeX를 거부함(`throwOnError: true`), 수식 글자에 숨은 문자가 있음(§숨은 문자. 그리면 그 문자도 그 표시도 화면에 없다), 수식 하나의 TeX가 10,000자를 넘음(아래 **한도**. 그리는 동안 화면이 멈춘다). 그 다섯 자리에서 **글자는 사라지지 않고** 지금까지처럼 원문 글자 그대로 보인다. 한 문서에서 수식 하나만 글자로 남을 수 있다.
- **줄 끝을 넘는 수식도 한 번에 그린다.** 줄 안의 수식이 원문에서 줄 끝을 넘어 쓰이면(`$a_1 +`⏎`b_2$`) 파싱 worker가 줄마다 조각으로 끊되 어떻게 끊었는지 적고(`info` 가 `whole`·`head`·`tail`), 페이지가 `head` 에서 뒤 조각을 원문의 줄 끝으로 다시 이어 한 번 그린다(`inlineTexRun`). 조각 하나만으로는 그리지 않는다 — `\(a`⏎`\(b\)` 의 둘째 조각처럼 **그 자체로 온전해 보이는** 조각이 따로 그려지면 같은 수식이 두 번 그려지기 때문이다([ADR-0037](../adr/0037-math-over-line-ends.md) D1). 그 수식 자리에 줄 끝을 글자로 다시 쓰지는 않는다. 줄 끝은 `data-tex` 안에 있고, `quote` 는 거기서 되돌려 받는다.
- **자리는 그대로다.** 줄 안의 수식은 줄 span 안의 `code.md-math.md-tex`, 따로 선 수식은 블록 상자 `div.md-math-block.md-tex`(`data-lo`·`data-hi`·`data-kind="math"`)다. 그래서 핀의 줄 범위·`snippet`·`md:math`·목차가 바뀌지 않는다. 줄 끝을 넘는 수식만은 시작한 줄의 span 안에 서면서 **제가 덮는 줄을 스스로 진다**(`data-lo`·`data-hi`·`data-kind="lines"`): 그 수식을 고른 핀은 수식이 실제로 쓰인 줄들을 범위로 갖고, `quote` 는 그 수식 전체의 TeX다 — 둘이 같은 것을 가리킨다(ADR-0037 D2). 세 상자 모두 그 자리의 원문 글자를 `data-tex` 에 지니고, `quote` 가 그것을 쓴다(§고르기와 범위 사다리).
- **KaTeX 설정.** `throwOnError: true`(거부를 위 되돌림으로 받는다 — 거짓이면 KaTeX가 빨간 글씨를 `style` 속성으로 칠해 정책에 막힌다), `strict: false`(`\text{지중}` 처럼 수식 안의 한글을 거부하지 않는다), `trust: false`(`\href`·`\url`·`\includegraphics` 를 글자로 둔다 — 링크·그림 관문을 우회하는 길을 열지 않는다), `displayMode` 는 따로 선 수식만 참(줄 안의 `$$…$$` 를 참으로 그리면 `display:block` 이 문단의 줄을 끊는다), 출력은 KaTeX 기본값인 HTML + MathML이다.
- **모양.** 줄 안의 수식은 문장과 같은 글자 크기에 바탕색이 없고, 그 안에서 KaTeX의 수식 글꼴이 쓰인다. 따로 선 수식은 다른 블록과 같은 아래 여백(`--space-3`)을 가지고, 단보다 넓은 수식은 단을 넓히지 않고 제 블록 안에서 옆으로 구른다(`overflow-x:auto`).
- **단보다 넓은 줄 안의 수식도 제 상자 안에서 구른다.** 그린 수식은 KaTeX가 inline-block 하나로 앉혀 줄바꿈이 되지 않으므로, 단보다 넓으면 화면 밖으로 뻗는다. 뷰어의 `body` 는 가로로 구르지 않아 뻗은 부분에는 닿을 길이 없다 — 글자를 잃는 길이다. 그래서 그리기를 마친 뒤와 단의 폭이 바뀐 뒤(`fitWideFormulas`, 단의 `ResizeObserver`) 그린 줄 안의 수식을 한 번에 재어 **제가 든 블록의 글이 놓이는 폭**(문단·목록 항목·표 칸의 안쪽 폭)보다 넓은 것에만 `md-tex-wide` 를 붙이고, 그 상자만 `display:inline-block`·`max-width:100%`·`overflow-x:auto` 로 제 안에서 구르게 한다. 들어가는 수식에는 붙이지 않는다 — 구르는 상자는 글줄의 기준선이 아니라 제 아래 모서리에 서서 문장에서 들리기 때문이다([ADR-0037](../adr/0037-math-over-line-ends.md) D5). 화면 낭독기를 위한 MathML 사본은 잘린 1px 상자에 있고 `user-select: none` 이라 고르기·복사에 들어가지 않는다.
- **그린 비교는 TeX 원문을 먼저 견준다.** 블록과 낱말을 비교한 다음 화면에 남은 수식을 KaTeX로 그린다. 수식 안에 더하거나 뺀 글자가 있으면 그린 결과와 함께 해당 원문의 변경 표시를 남긴다. 수식을 그릴 수 없거나 요소 한도에 이르면 원문을 유지한다. 소스 diff는 언제나 원문을 보여 준다.
- **한도.** KaTeX가 지은 요소도 `MARKDOWN_LIMITS.elements` 에 센다(§한도와 원문 줄 보기). 수식 하나의 TeX는 10,000자(`MARKDOWN_LIMITS.tex`)까지 그린다. KaTeX는 수식 하나를 한 번의 호출로 앉히고, 그 호출은 차례를 넘기지도 중간에 그치지도 못한다. 그 시간은 수식의 길이보다 훨씬 빨리 늘어난다 — 한 줄에 놓이는 것이 많은 수식과 긴 `\text{…}` 가 그렇다. 그래서 한도보다 긴 수식을 그리면 짓기의 다른 어느 부분도 하지 않는 일, 곧 화면을 초 단위로 멈추는 일을 한다. 넘은 수식은 그 수식만 글자로 남고(따로 선 수식은 줄마다 고를 수 있다) 문서의 나머지는 그대로 그린다([ADR-0039](../adr/0039-formula-length-limit.md)). 한도를 올리려면 KaTeX의 `render` 시간을 길이별로, 한 줄짜리 수식과 긴 `\text` 로 다시 잰다.

### Mermaid

원고·옆 칸·그린 비교에서 언어가 `mermaid`인 코드 블록은 흐름도와 시퀀스 다이어그램으로 읽는다. 이름표의 줄은 `\n`이나 `<br/>`에서 바뀐다. 흐름도의 색과 선 지정(`classDef`·`class`·`style`·`linkStyle`, 노드 뒤의 `:::이름`)은 읽고 지나치고, 다른 그림과 같이 뷰어의 색으로 그린다. 밝은 화면에 맞춘 색은 어두운 테마에서 글자와 겹쳐 읽히지 않기 때문이다. worker는 파서가 읽은 자리에서만 그 문장을 빼고 남은 프로그램을 다시 검사한 뒤 그리므로, 이름표에 든 같은 글자는 남는다. 적힌 색은 [원문]에 그대로 있다. 그 밖의 HTML, 설정·클릭 지시문, 다른 종류의 다이어그램, 16 KiB가 넘는 코드는 그리지 않고 안내와 함께 원문을 보인다. [그림 | 원문]은 하나의 분절로 놓고 옆의 돋보기는 별도 동작으로 둔다. [원문]은 원래 줄과 비교 표시를 그대로 보여 준다. 그림을 누르면 코드 블록에 핀을 달고 원문에서 드래그하면 줄과 인용문을 고른다. 세부 줄 핀으로 돌아갈 때는 원문을 편다. 그린 비교는 두 원문을 먼저 견준 뒤 짝지은 변경을 그린다. 렌더러의 좌표와 화면 크기는 비교에 쓰지 않는다.

그림은 본문 너비와 화면 높이의 44% 안에 비율을 유지하며 들어온다. 코드 블록의 스크롤은 [원문]에서만 쓴다. 보이는 곳 근처(문서 칸의 위아래 250px)부터 한 번에 한 블록씩 그린다. 문서를 다시 그릴 때 프로그램이 그대로인 블록은 앞서 그린 그림을 그 자리에서 바로 놓는다(최근 32개). 한 번에 놓는 그림은 읽던 줄에 가까운 것부터 SVG 256Ki 글자까지고, 남은 것은 새 그림처럼 보이는 곳 근처에 올 때 놓는다. 코드로 줄었다가 다시 커지지 않으므로 그림 안에서 읽던 자리가 편집마다 밀리지 않는다. 고른 줄이 프로그램 안에 있거나 읽는 사람이 [원문]을 펴 두었으면 다시 그린 뒤에도 원문이다. 프로그램당 UTF-8 16 KiB, worker 실행 2초까지다. 실행 시간은 worker가 렌더러를 다 받았다고 알린 때부터 세고, 받는 데는 30초까지 기다린다. 지원하지 않는 문법, 설정·클릭 동작, 한도 초과, 읽기 실패는 해당 블록에 안내와 코드를 남긴다. 다이어그램이나 링크가 없는 그림의 돋보기는 원고 위치와 핀을 유지하면서 확대 창을 연다.

### 그림

그림 주소가 상대 경로이면 문서 자기 경로(`/api/docs` 의 `path`)를 기준으로 원고 트리(`--manuscript`) 안에서 푼다(`treePath`). `/` 로 시작하면 트리의 뿌리 기준이다. GitHub이 저장소의 Markdown을 읽는 방식과 같다. 주소는 한 번 퍼센트 디코드하고 `?…` 는 버린다. 푼 경로가 트리 안에 머물고 그림 접미사(`png`·`jpg`·`jpeg`·`gif`·`webp`·`svg`, 대소문자 무관)를 가지면 `<img>` 로 그린다(`drawImage`). 그 주소는 뷰어가 검사한 경로로 짓는 `/api/asset?doc=<키>&path=<트리 경로>` 하나다(`assetUrl`). 문서의 글은 그 주소의 어느 글자도 정하지 못한다. 서버가 같은 경로를 다시 검사한다([api.md](api.md) §화면·PDF·정적 파일).

| 그림 주소 | 화면 |
| --- | --- |
| 트리 안의 그림 파일 | `<img>`. 대체 글은 `alt` 다 |
| `http(s):`·`//호스트` | `그림: <대체 글>`. 설명은 `원격 그림은 불러오지 않습니다 · <주소>`. 누가 언제 어디서 문서를 열었는지 제3자에게 알리기 때문이다 |
| 트리의 뿌리 위로 오르는 `..`, 점으로 시작하는 부분(`.git`·`.env`), 백슬래시·제어 문자, 트리 밖의 문서 | `그림: <대체 글>`. 설명은 `원고 밖의 그림은 불러오지 않습니다 · <주소>` |
| `data:`, 그림 접미사가 없는 경로, 다른 scheme | `그림: <대체 글>`. 설명은 `이 그림은 불러오지 않습니다 · <주소>`. `data:` 는 페이지 정책의 `img-src` 에 없다(§페이지 정책) |
| 서버가 거절한 그림(없음, 형식이 접미사와 다름, 밖으로 나가는 링크, 8 MiB 또는 8192×8192 화소 초과) | 불러오기에 실패하면 `그림: <대체 글>` 로 바뀐다. 설명은 `그림을 불러오지 못했습니다 · <트리 경로>` |

- **늦게 불러오고 자리를 맡는다.** `loading="lazy"`·`decoding="async"` 다. 크기를 모르는 그림은 12rem×8rem 자리(`--muted` 바탕)를 맡는다. 자리가 없으면 늦게 불러오기가 지켜볼 상자도 없다. 불러오면 제 크기로 서되 단 폭을 넘지 않는다. 그림 하나뿐인 문단(`md-fig`)은 그림을 제 줄에 세운다.
- **불러와도 읽던 자리는 그대로다.** 그림이 불러와져 자리 크기가 바뀌면 단의 폭이 바뀔 때와 같은 읽던 자리(`MARKDOWN_VIEW.spot`, `readSpot` 이 읽은 위끝의 줄과 그 안의 깊이)를 되돌린다(`onImageLoad` → `putSpotBack` → `keepReadingSpot`). 읽던 자리의 모델은 하나다. 그래서 읽는 줄 위의 그림이 커져도 읽던 글이 밀리지 않는다. 실패해 대체 글로 바뀔 때도 같다(`onImageError`). 상자를 바꾸기 직전에는 되돌릴 자리를 한 번 확인한다(`refreshMovedSpot`). 읽던 자리는 스크롤의 애니메이션 프레임에서 읽는데, 바쁜 렌더러에서는 그 프레임보다 그림의 `load`·`error` 가 먼저 온다. 그때 패인이 자리를 읽은 스크롤 위치(`top`)에 있지 않으면 그사이 무언가가 패인을 옮긴 것이다. 프레임이 아직 오지 않은 사람의 스크롤, 브라우저의 찾기, 초점 이동, 다른 스크립트가 그렇다. 그러면 지금 선 자리에서 다시 읽고, 상자를 바꾼 뒤 그 자리를 되돌린다. 확인하지 않으면 링크로 연 문서에서 그림이 불러와지는 동안 누른 Home이 수백–수천 px 아래로 돌아갔고, 찾기로 간 문장이 화면 밖으로 밀렸다. `scroll` 이벤트로는 이 이동을 알 수 없다. 렌더링 갱신에서 `scroll` 이벤트와 애니메이션 프레임은 함께 오므로, 프레임보다 먼저 온 `load` 는 그 이벤트보다도 먼저 온다. 다른 위치 가운데 하나만은 이동이 아니다. 같은 폭에서 단이 다시 흘러 문서가 짧아지면, 브라우저가 더는 닿을 수 없는 위치를 새 끝으로 깎는다. 늦게 온 웹 글꼴로 글이 다른 줄에 놓이면 그렇다. 그래서 앞서 읽은 위치가 지금 스크롤할 수 있는 끝(`scrollHeight − clientHeight`)을 넘고 패인이 그 끝에 1px 안으로 서 있으면, 깎인 것으로 보아 다시 읽지 않는다. 앞서 읽은 자리를 그대로 두고, 상자를 바꾼 뒤 재배치를 넘어 되돌린다. 폭이 바뀐 뒤와 같다. 깎인 위치를 다시 읽으면 끝 가까이에서 되돌린 자리가 깎인 만큼 아래로 어긋났다(Firefox의 번들 글꼴이 늦게 올 때 167px). 같은 프레임 전에 끝으로 간 이동(End, 깎임에 먹힌 스크롤)은 함께 되돌아가지만, 드물어서 받아들인다. 그 밖의 위치는 무엇이 단을 다시 흘렸든 이동이다. 깎인 뒤에 사람이 옮겼으면(글꼴 뒤의 Home) 지금 선 자리를 읽는다. 판정은 스크롤 위치와 스크롤 범위만 보므로, 페이지가 배치를 바꾼 뒤 자리를 다시 읽었는지에 기대지 않는다. `#md` 의 높이로 재배치를 가리면, 자리를 다시 읽지 않고 높이를 바꾸는 길(HTML 블록 묶음 펼치기·접기, `toggleHtmlRun`) 뒤에 누른 Home을 글꼴의 재배치로 보아 되돌렸다. 브라우저의 스크롤 고정이 위치를 옮겼으면 그 위치는 고정한 줄을 가리키므로, 다시 읽어도 읽던 글이 남는다. 고정한 위치가 다시 깎이면 깎임으로 본다. 문서 끝 가까이에서 그림이 줄어 브라우저가 스크롤 위치를 새 끝으로 깎는 일은 바꾼 뒤에 생기고, 되돌리기가 그것을 넘어 읽던 글을 지킨다. 그 깎임이 확인보다 먼저 오면 같은 프레임 전에 누른 End를 함께 되돌리므로, 그림 상자는 처리기 안에서만 바뀌어야 한다. 크기를 아는 그림은 `width`·`height` 속성에 `height:auto` 라서, 브라우저가 새 그림의 크기를 알자마자 `load` 전에 그 비율로 상자를 바꾼다(디스크에서 바뀐 그림, 기억한 크기로 그린 그림). 그래서 상자의 비율을 불러온 크기의 비율로 묶는다(`sizeImage`, CSSOM `--md-pic-r` → `aspect-ratio`). 묶지 않으면 처리기가 시작할 때 이미 위치가 깎여 있어, 그 전에 누른 End가 되돌아가 새 끝에서 217px 위에 섰다. 변경 보기 아래 단이 숨은 동안 불러온 그림은 잴 수 없으니 자리를 되돌릴 것으로 표시만 하고(`again`), 단이 다시 보일 때 되돌린다. 같은 폭이라도 그렇다. 제목으로 가는 중(목차, `#제목` 링크, 다른 문서의 `#제목`)이면 읽던 자리는 스크롤이 지나가는 점일 뿐이라 되돌리지 않는다. 가던 제목의 새 자리를 다시 재서 그리로 이어 가고, 그림이 바꾼 배치에서 패인이 선 자리를 읽어 둔다(`MARKDOWN_VIEW.goTo`, `goOnToHeading`, `afterImageChange`). 읽어 두지 않으면 가는 중에 실패한 그림이 문서를 줄여 위치가 깎인 뒤 누른 End를, 다음 그림 앞의 확인이 그 깎임으로 보아 되돌렸다(끝에서 200px 위). 가는 중에 단의 폭이 바뀌어도(회전, 옆 패널 접기) 같다. 읽던 자리를 되돌리면 그 쓰기가 부드러운 스크롤을 끊어 제목 한참 앞에서 멈췄다. 이동은 제목이 단 위끝 8px 아래에 닿거나(`endLandedJump`) 사람이 휠·터치·누르기·키로 스크롤하면 끝난다(`stopHeadingJump`). 사람의 입력은 이동과 함께 그 부드러운 스크롤도 패인이 선 자리에서 끝낸다. 스크롤이 도는 중이든 요청만 된 상태든 같다. 그래서 키의 한 걸음이나 휠의 한 칸은 그 자리에서 시작한다. 스크롤을 끝낼 때는 패인의 위치를 1px 옮겼다가 곧바로 되돌린다. 두 쓰기는 한 작업 안에서 일어나 그 사이에 화면을 그리지 않는다. 맨 위에서는 아래로, 그 밖에서는 위로 옮긴다. 한쪽으로만 옮기면 맨 위나 끝에서 그 쓰기가 잘려 위치가 바뀌지 않는다. 패인이 이미 선 위치를 다시 쓰는 것만으로는 Firefox의 스크롤이 끝나지 않는다. Firefox는 부드러운 스크롤을 합성기(APZ)에서 돌리는데, 그 스크롤이 패인을 한 번이라도 옮긴 뒤에는 위치가 바뀌지 않는 쓰기를 합성기에 전하지 않는다. 그래서 키·휠·누르기가 이동(`MARKDOWN_VIEW.goTo`)은 끝내도 스크롤은 제목까지 갔고, 화살표 키와 휠의 한 걸음은 그 목적지에 더해졌다(#441). CI에서는 맨 위에서 누른 Home 뒤 패인이 제목 자리로 갔고, 이동 중 누른 End가 끝에 닿지 못했다. 위치를 옮기는 쓰기는 어느 엔진에서든 스크롤을 그 자리에서 끝낸다. 지나가며 불러온 그림이 자리를 되돌려 이동을 멈추면, 제목이 수천 px 아래에 남았다. Chromium과 Firefox는 브라우저의 스크롤 고정(`overflow-anchor`)이 같은 일을 하지만, 고정이 없는 브라우저(WebKit)에서는 뷰어가 맡는다. 불러온 크기는 탭 안에서 트리 경로별로 기억한다(`IMAGE_SIZES`). 다시 그리거나 문서로 돌아오면 그림이 처음부터 제 크기로 선다. 기억한 크기로 그린 그림도 불러온 크기를 다시 보고, 파일이 바뀌어 크기가 다르면 첫 불러오기처럼 고치고 자리를 되돌린다.
- **줄과 핀.** 그림은 제 원문 줄의 줄 span 안에 선다. 그림만의 블록 종류나 핀 `kind` 는 없다. 그림을 누르면 그 줄을 고르고, 사다리의 기본은 그 문단이다. 그림 줄의 핀은 평범한 줄 핀이다. 그림 뒤에 깐 상태색은 보이지 않으므로 핀이 있는 줄의 그림에는 상태색 3px 테두리를, 고른 줄의 그림에는 `--primary` 2px 테두리를 두른다. 번호 배지는 단의 왼쪽 여백에 선다.
- **다크 모드의 밝은 판.** 그림 뒤에 `--image-plate`(다크 `#fafafa`, 라이트 `transparent`)를 깐다. 투명 바탕에 검은 선으로 그린 그림이 어두운 단에서 사라지지 않게 하려는 것이다.
- **바뀐 그림.** 그림 응답은 `private, no-cache` 와 내용 ETag다([api.md](api.md) §화면·PDF·정적 파일). 한 페이지 안에서는 브라우저가 이미 받은 주소의 그림을 다시 받지 않는다(HTML의 받은 그림 목록). 그래서 문서가 열린 동안 가벼운 폴링이(원문이 바뀌지 않은 차례에) 문서 영역 가까이의 그림을 다시 묻는다(`checkTreeImages`). 화면에 보이거나 영역 높이 하나 안에 있는, 불러오기를 마친 그림 가운데 가까운 것부터 많아야 6개이고, 4초에 한 번, 요청은 한 번에 하나다(`IMAGE_CHECK`). 같은 거리의 그림(보이는 그림은 모두 거리 0이다)은 오래전에 물은 것부터, 묻지 않은 것을 가장 먼저 묻는다. 그래서 보이는 그림이 6개를 넘어도 차례로 모두 묻는다. 문서마다 그림을 언제 물었는지 적고, 문서에 더는 없는 그림의 기록은 지운다. 개수로 자르지 않는 것은, 잘라서 잊힌 그림이 묻지 않은 그림처럼 다시 앞에 서면 뒤의 그림이 끝내 묻히지 않기 때문이다. 묻기는 `fetch(…, {cache:'no-cache'})` 로 브라우저가 가진 태그를 보내 재검증하고 `ETag` 만 읽는다. 바뀌지 않은 그림은 서버에서 stat 하나와 `304` 다. 태그가 달라졌으면 그 그림을 같은 경로에 `&v=<새 태그>` 를 붙인 주소로 바꾼다(서버는 `doc`·`path` 만 읽는다). 페이지가 받지 않은 주소라 브라우저가 새 그림을 받고, 크기가 달라지면 처음 불러온 그림처럼 읽던 자리를 되돌린다(`onImageLoad` → `putSpotBack`). 보이는 그림의 태그는 그 그림이 불러와질 때 `<img>` 가 브라우저 캐시에 남긴 응답에서 읽는다(`noteShownTag`, `cache:'only-if-cached'`, 서버에 묻지 않는다). 캐시를 지웠거나 꺼서 남은 응답이 없으면 보이는 태그를 모르는 것으로 보고, 첫 묻기에서 지금 태그의 주소로 한 번 옮긴다. 모르는 태그를 서버의 지금 태그로 메우면, 그 태그가 이미 새 파일의 것일 때 옛 그림이 끝내 남는다. 그림마다 한 번 더 받는 비용은 받아들인다. 바꾼 주소는 문서·경로마다 기억해(`IMAGE_VERSIONS`, 주소와 태그는 각각 많아야 256개) 다시 그리거나 문서로 돌아와도 새 그림이다. 불러오지 못해 대체 글로 바뀐 그림과 늦게 불러오기가 아직 시작하지 않은 그림은 묻지 않는다. 앞의 것은 원문이 바뀌어 다시 그리거나 페이지를 다시 열 때 보인다. 그림만 바꾼 커밋은 그 문서의 변경 보기에 나오지 않는다. 이 다시 묻기와 서버의 stat `304`([api.md](api.md) §화면·PDF·정적 파일)는 [ADR-0030](../adr/0030-markdown-tree-images-and-document-links.md) §Trade-off가 받아들였던 두 비용(다시 열어야 보이는 그림, 파일을 읽는 `304`)을 [ADR-0034](../adr/0034-tree-image-revalidation.md) D1·D2가 부분 대체한 결과다.
- **SVG.** `<img>` 안의 SVG는 스크립트를 돌리지 않고 외부 자원을 받지 않는다. 그림 주소를 직접 열면(그림 링크, 새 탭) 그림 응답의 정책(`sandbox`, `default-src 'none'`) 아래 불투명한 출처의 무력한 문서다([api.md](api.md) §화면·PDF·정적 파일).

### 줄 대응

블록 토큰의 `map`이 원문 줄 범위다. 블록 요소마다 `data-lo`·`data-hi`·`data-kind`를 붙이고, 범위 끝의 빈 줄은 뺀다(느슨한 목록 항목의 `map`은 빈 줄까지 덮는다). 코드 블록은 내용 줄을 하나씩(`span[data-line]`) 감싼다. 표 칸의 인라인 토큰에는 `map`이 없어 행(`tr`)의 범위를 쓴다. 링크 참조 정의(`[이름]: 주소`)는 블록이 아니어서 그리지 않는다. GitHub도 그렇다. 그 줄의 핀은 에이전트가 줄 번호로 만든다.

문단·제목 안에서는 줄마다 `span[data-line]`을 두되, **인라인 토큰의 줄바꿈 토큰(`softbreak`·`hardbreak`) 수가 그 원문의 줄 끝 수와 같을 때만** 둔다(`inlineLines`). 여러 줄에 걸친 코드 표시, 원시 HTML 태그, 링크 주소와 제목, 참조 이름, 그림 대체 글은 줄 끝을 삼킨다. markdown-it은 인라인 자식에 원문 위치를 주지 않으므로 그 뒤의 글을 세면 한 줄씩 앞당겨진다. 그러면 고른 줄과 핀이 다른 줄을 가리키고 제안 수정이 엉뚱한 원문을 바꾼다. 그래서 수가 다르면 그 인라인 전체를 한 범위(`data-lo`..`data-hi`, `data-kind="lines"`)로 두고, 그 안을 고르면 범위 전체가 잡힌다. 줄을 틀리게 매기는 일은 없고, 가릴 수 없는 곳만 범위로 물러선다. 강조나 링크 안의 줄바꿈에서는 열린 요소를 닫고 새 줄의 span 안에 같은 요소를 다시 연다. 그래야 다음 줄의 글이 앞 줄의 span에 들어가지 않는다. 줄을 넘는 인라인 수식은 worker가 원문 줄 끝마다 조각(`math_inline`)으로 끊고 사이에 줄바꿈 토큰을 둔다. 그래서 수식이 줄 끝을 삼키지 않고, 수식 뒤의 글도 제 줄에 선다. 그 수식이 그려질 때는 페이지가 조각을 도로 이어 한 상자로 그리고, 그 상자가 제가 덮는 줄을 `data-lo`..`data-hi`·`data-kind="lines"` 로 진다(§수식). 줄을 읽는 쪽은 **가장 가까운** 표시를 따르므로, 그 상자 안을 고르면 상자가 선 한 줄이 아니라 수식이 실제로 쓰인 줄들이 잡힌다.

### 링크와 관문

모든 링크 토큰(일반 링크, 자동 링크, 참조 링크)은 렌더러의 관문(`linkAction`)을 지난다. 절대 주소는 허용 목록(`linkHref`)이 정하고, 상대 경로는 등록 문서와 트리의 그림만 연다. 뷰어가 새로 짓는 주소는 둘뿐이다. 검사한 트리 경로로 지은 `/api/asset?…` 와 등록 문서의 `#doc=<키>` 다. markdown-it의 `validateLink`는 거부 목록이라(`javascript:`·`vbscript:`·`file:`·`data:`를 막고 `data:image/*`는 통과시키며 `ftp:`와 임의 scheme은 링크가 된다) 기대지 않는다. 그 거부 목록에 걸린 글은 링크 토큰이 되지 않고 글자로 남는다.

| 대상 | 화면 |
| --- | --- |
| 문서 안 `#제목` | 그 제목으로 간다. 제목은 GitHub의 이름 규칙(소문자, 문장 부호와 `²`·`½` 같은 기호 숫자 뺌, 공백은 `-`, 같은 이름은 `-1`·`-2`)으로 찾는다. 이름은 제목의 글에서만 만든다. 원시 HTML 태그와 그림은 이름에 넣지 않고, 수식은 원문 TeX로 읽고, 글자에 붙는 결합 부호는 남긴다. 요소는 `role="link"`·`tabindex="0"`·`data-act="md-anchor"`라 클릭과 Enter가 같은 길로 간다 |
| 다른 출처의 `http:`·`https:` | 새 탭(`target="_blank"`, `rel="noopener noreferrer"`)으로 연다. `href`는 페이지 기준 없이 `URL`로 파싱해 검사한 그 값이다. 날 문자열 `https:/api/meta`는 페이지 기준으로 풀면 뷰어 자신의 출처가 되기 때문이다 |
| `mailto:` | 새 탭으로 연다 |
| 등록된 다른 문서 | 상대 경로를 그림과 같은 규칙(§그림의 `treePath`)으로 풀어 `/api/docs` 의 어느 문서의 `path` 와 같으면 그 문서로 간다(`linkAction`). 종류는 가리지 않는다(Markdown, LaTeX main, 보기 전용 PDF, 그림 지도). `#제목` 은 Markdown 문서에서만 그 문서를 그린 뒤 그 제목까지 간다(`MARKDOWN_VIEW.headTo`). 요소는 `role="link"`·`tabindex="0"`·`data-act="md-doc"`, 설명은 `문서로 이동 · <이름>` 이다. 키보드로 따라가면 링크가 떠난 문서와 함께 사라지므로, 새 문서를 그린 뒤 초점을 그 `#제목` 에(없으면 문서 영역에) 둔다(`goToLinkHeading`). 화면 읽기 프로그램이 그 제목을 읽고 다음 Tab이 그 뒤에서 이어진다. 그동안 사람이 초점을 다른 데 두었으면 그대로다. 이 전환만 방문 기록에 `#doc=<키>` 항목 하나를 더하고(`goToDocLink`), 브라우저의 뒤로 가기가 주소 해시 변경으로 떠난 문서에 돌아간다. 그 문서는 떠날 때의 읽던 자리로 열린다. 휴대폰의 뒤로 가기 층이 열려 있으면 더하지 않는다(§모바일 레이아웃의 **뒤로 가기 제스처**). 전환이 그 문서의 meta를 기다리는 동안 뒤로 가기·앞으로 가기가 일어나면(`NAVGEN`) 늦은 답은 아무 문서도 열지 않고, 떠나려던 문서의 초안도 그대로 둔다. 기다리는 동안 같은 링크를 다시 누르면(두 번 누르기) 항목도 전환도 더하지 않는다(`switchPending`). 기록 이동은 `popstate` 에서도 주소가 가리키는 문서를 연다(`followHash`). 주소가 같은 두 항목 사이의 이동에는 `hashchange` 가 오지 않아, 그 이동이 끝낸 전환 뒤에 화면은 떠난 문서인데 주소는 `#doc=<키>` 로 남았다. 링크가 지금 문서를 가리키면 그 `#제목` 으로만 간다 |
| 트리 안의 그림 파일(등록 문서가 아닌) | 새 탭(`target="_blank"`, `rel="noopener noreferrer"`)에서 `/api/asset` 주소로 연다. 설명은 `그림을 새 탭에서 엽니다 · <트리 경로>` 다 |
| 그 밖의 모두 | 글자로 둔다. 설명에 대상을 적는다(`이 링크는 열지 않습니다 · <대상>`). 상대 경로는 까닭을 말한다. 트리 안이지만 등록 문서도 그림도 아니면 `등록된 문서가 아니라 열지 않습니다 · <대상>`, 트리 밖·점으로 시작하는 부분이면 `원고 밖을 가리켜 열지 않습니다 · <대상>` 이다. 상대 경로의 대상은 글자, 빈칸, 따옴표와 괄호 같은 부호(`"` `<` `>` `[` `]` `{` `}` `\` `^` `|` `` ` ``)의 퍼센트 부호를 풀어 원고에 쓴 글자로 적는다(`shownAddress`, 그리지 않는 그림도 같다). `%23`·`%25`·`%0A`나 숨은 문자의 부호는 그대로 둔다. 점선 밑줄(`--muted-foreground`, 3:1 이상)이고, 보조 기술에는 꺼진 링크다(`role="link"`·`aria-disabled="true"`, 설명은 `aria-description`). Tab으로 닿아 초점이 설명을 띄우고, 손가락으로 누르면 블록을 고르지 않고 설명을 띄운다. 등록 문서도 트리의 그림도 아닌 상대 경로, `//호스트`, 다른 scheme, 뷰어 자신의 출처, 루프백 호스트(`localhost`·`*.localhost`, `127.0.0.0/8`·`0.0.0.0/8`, `::`·`::1`과 그 IPv4 대응·호환 주소), 사용자 이름·비밀번호가 든 주소가 여기 든다 |

같은 출처와 루프백을 열지 않는 까닭은 Limn의 GET이 읽는 사람의 신원으로 답하기 때문이다. GET은 아무것도 쓰지 않지만([architecture.md](architecture.md) §불변식 10) 응답에는 그 사람의 권한으로 보이는 핀·사람이 담긴다. 서버 기계에서 문서를 읽는 사람에게 루프백 주소는 헤더 없는 루프백 요청, 곧 로컬 에이전트로 닿는다. 호스트는 목적지와 뷰어(`location.origin`) 모두 한 철자로 바꾼 뒤 비교한다. 소문자로, IPv6 괄호를 빼고, 끝의 점을 모두 뗀다(`hostKey`). `URL` 파서는 대소문자·전각 글자·퍼센트 이스케이프·IPv4의 모든 표기를 맞추지만 이름 끝의 점은 남기고, Limn의 Host·Origin 검사는 끝의 점을 뗀다. 그래서 `localhost.`·`<호스트>.ts.net.`도 Limn 자신으로 본다. 뷰어 출처를 파싱하지 못하면 같은 출처로 보아 웹 링크를 하나도 열지 않는다.

### 한도와 원문 줄 보기

바이트 한도만으로는 DOM 크기와 파싱 시간을 막지 못한다. 좁은 표 96 KB도 블록 토큰이 13만 개를 넘는다. 그래서 읽기·파싱·짓기에 따로 한도를 둔다(`MARKDOWN_LIMITS`). 넘으면 문서 자리가 원문 줄 보기나 알림으로 바뀌고, `#md`의 `data-limit`(`MARKDOWN_LIMIT`)이 어느 한도인지 말한다. 핀 목록·카드·에이전트 경로는 어느 경우에도 그대로 쓴다.

| 한도 | 값 | 넘으면 |
| --- | --- | --- |
| 원문 바이트 | 1 MiB. 서버가 `read_bounded(1_048_576)`로 읽는다 | 서버가 줄 없이 `413 source_too_large`로 답한다. 문서 자리에 `이 문서는 N MiB라 그리지 않습니다(한도 1 MiB)`(`bytes`) |
| 중첩 | markdown-it `maxNesting: 20` | markdown-it은 한도에 닿으면 남은 줄을 알리지 않고 버린다. 그래서 블록 토큰이나 인라인 자식의 `level`이 19에 닿으면 넘은 것으로 보고 원문 줄 보기로 간다(`nesting`) |
| 블록 토큰 | 30,000 | 원문 줄 보기(`blocks`) |
| 인라인 토큰 | 150,000(모든 인라인 토큰의 자식 수) | 원문 줄 보기(`inlines`) |
| 그린 요소 | 60,000. 줄 span과 숨은 문자 상자(하나에 둘)를 포함해 짓는 동안 센다. 머리 정보와 글자로 남은 수식의 줄 span, 인라인 수식 조각도 하나씩이다. **그린 수식은 KaTeX가 지은 요소를 모두 센다**(식 하나에 평균 37개): 그 요소는 `countedElement` 를 지나지 않으므로 세지 않으면 한도가 뚫린다 | 짓던 것을 버리고 원문 줄 보기(`elements`) |
| 시간 | 파싱 2초. worker가 제 코드와 파서를 다 받았다고 알린 때부터 센다. 지나면 worker를 끝낸다 | 원문 줄 보기(`time`) |
| 수식 하나의 TeX | 10,000자. 구분 기호를 뺀 TeX의 글자 수이고, 줄 끝을 넘는 줄 안의 수식은 이어 붙인 것으로 센다 | 그 수식만 글자로 남는다(§수식). 문서는 그대로 그리고 `data-limit` 은 없다 |
| 짓기 단위 | 일 2,000개마다 브라우저에 차례를 넘기고 새 그리기가 왔는지 본다. 일은 토큰 하나, 인라인 자식 하나, 코드·머리 정보·수식 줄 하나, 그린 수식 하나, HTML 묶음의 블록 하나, 숨은 문자 하나이고 한 셈(`isPauseDue`)으로 센다. 그래서 인라인 자식 12만 개인 문단 하나나 3만 줄 코드 블록 하나도 그 안에서 차례를 넘긴다(짓기는 생성기 `renderTokens`). 넘기는 길은 타이머가 아니라 메시지라, 시험이 멈춘 시계에서도 짓기가 이어진다 | — |
| 원문 줄 보기의 줄 | 50,000(서버가 보낸 줄 목록의 길이) | 줄 보기도 그리지 않는다. `이 문서는 원문이 N줄이라 그리지 않습니다(한도 50,000줄)`(`lines`). 1 MiB 안의 문서라 서버는 줄을 보낸다 |

한 줄의 길이에는 한도를 두지 않는다. 다만 `<a`가 띄어쓰기 없이 되풀이되는 줄은 화면 글꼴(Pretendard)로 놓는 시간이 되풀이 수의 제곱으로 늘어, 10만 번(20만 자)이면 탭을 몇 초에서 십여 초 멈춘다. 같은 길이라도 한 글자만 이어진 줄은 그렇지 않고, 시스템 글꼴에서도 그렇지 않다. 원고에 나오지 않는 입력이라 알려진 한계로 둔다. 글꼴을 가려 쓰면 그 문단만 다르게 보이기 때문이다. 한도를 재는 시험(`test_every_limit_fixture_is_drawn_or_shown_as_lines_in_time`)은 이 줄만 시스템 글꼴로 그려 뷰어의 읽기·파싱·짓기 시간을 잰다.

파서 모듈을 불러오지 못했거나 8초(`API_WAIT.READ`) 안에 다 받지 못했으면(`load`) `Markdown 파서를 불러오지 못해 원문 줄로 보입니다`(다음 가벼운 폴링마다 파서를 다시 청하고, 오면 문서를 그린다. 그때까지 원문 줄은 그대로 둔다. `retryMarkdownParser`, 옆 칸은 `retrySideParser`), 파싱이 예외를 냈으면(`error`) `Markdown을 읽지 못해 원문 줄로 보입니다`가 머리 줄이다. 원문 경로가 다른 까닭으로 답하지 않으면 `원문을 읽지 못했습니다`가 문서 자리에 선다.

**원문 줄 보기.** 파싱하지 않고 서버가 보낸 줄을 번호와 함께 한 줄씩(`span[data-line]`) 그린다. 번호는 CSS(`::before`)가 그리므로 글과 함께 선택되지 않는다. 줄은 텍스트 화면과 같은 조각(`srcLines`)이 짓는다. 숨은 문자는 이름 상자이고, 줄과 상자가 그린 요소 60,000개를 넘으면 모든 줄의 숨은 문자를 `⟨U+200B⟩` 처럼 글자로 쓴다(텍스트 화면의 이름 보기와 같다). 그런 문자가 있으면 한도의 줄 아래 알림이 그 개수를, 글자로 쓴 때는 복사하면 이름이 복사된다는 것도 말한다. 맨 위 한 줄(`.md-limit`, `role="status"`)이 걸린 한도를 말한다(`중첩이 20단을 넘어 원문 줄로 보입니다`, `블록이 너무 많아 원문 줄로 보입니다(한도 30,000개)`, `글 조각이 너무 많아 원문 줄로 보입니다(한도 150,000개)`, `그릴 요소가 너무 많아 원문 줄로 보입니다(한도 60,000개)`, `읽는 데 2초가 넘게 걸려 원문 줄로 보입니다`, `원문에 NUL 문자(U+0000)가 있어 원문 줄로 보입니다. Markdown으로 그리면 그 문자가 U+FFFD로 바뀝니다`). 줄 핀·작성 패널·제안 수정은 그대로 되고, 사다리에는 고른 줄만 있다. 그린 문서에서 고른 선택(파서가 실패하기 전에 남긴 초안)이 이 보기로 오면 그 줄은 그대로 두고 사다리를 이 보기의 것, 곧 그 줄을 고른 줄 하나로 바꾼다(`relevelForLineView`). 이 보기가 보일 수 없는 블록·절 칸을 남기지 않기 위해서다.

### 고르기와 범위 사다리

| 입력 | 고르는 것 | 사다리의 기본 |
| --- | --- | --- |
| 마우스로 글을 끈다 | 끈 글이 걸친 줄. 다음 블록의 맨 앞에서 끝난 선택(세 번 클릭)은 그 줄을 넣지 않고, 끝의 빈 줄은 뺀다. 앞줄의 끝에서 시작한 선택도 그 앞줄을 넣지 않는다(Safari는 줄의 첫 글자에서 시작한 드래그를 앞줄의 끝에 둔다). 글자가 없어도 그림이나 가로줄을 담았으면 그 줄은 넣는다. 한끝이 문서 밖으로 나간 선택은 문서 안의 부분만 본다(`documentPart`). 양끝이 모두 밖인 선택(전체 선택, 옆 패널에서 한 선택)은 전처럼 고르지 않는다. Chromium에서 마지막 문단의 세 번 클릭은 다음 블록이 없어 문서 뒤의 요소에서 끝난다(Firefox는 그 문단 안에서 끝난다). 전에는 그런 선택을 통째로 버려 첫 클릭이 고른 블록이 남았다 | 고른 줄 |
| 열지 않는 링크를 손가락으로 누른다 | 고르지 않는다. 그 링크의 설명을 4초 동안 띄운다 | — |
| 블록을 누른다(마우스·손가락) | 누른 줄과 그 블록 | 블록 |
| 제목을 누른다 | 그 제목 줄과 그 절 | 절 |
| 손가락으로 길게 눌러 손잡이로 고른다 | 선택이 0.5초 멈춘 뒤 그 줄 | 고른 줄 |

**고른 문구와 원고 범위.** Markdown에서 글을 끌어 고르면 브라우저가 잡은 글자에만 바탕색과 밑줄을 입힌다(CSS Custom Highlight). 굵은 글씨나 줄바꿈을 지나도 선택은 이어지고, 그린 수식 안에서 시작하거나 끝나면 그 수식 전체를 포함한다. 작성 패널이나 핀 카드의 인용문을 펼치면 해당 원고 줄 전체를 보고, 접으면 문구로 돌아온다. 블록이나 절을 누르거나 범위를 넓히면 해당 범위 전체를 표시한다. 선택과 핀의 원고 위치는 계속 줄 단위다.

휴대폰·태블릿의 시트가 선택을 덮으면 단을 올려 문구의 시작을 시트 위에 보인다. 줄 범위를 표시할 때는 첫 줄을 기준으로 삼는다. PDF의 선택 상자를 올리는 `revealBox`와 같은 길이다. 링크·버튼·배지·`data-act` 컨트롤과 원문 줄 보기의 머리 줄을 누르면 고르지 않는다. 문서 위의 누르기는 열린 선택을 취소하지 않고 새로 고른다(`pressOutsideSelection`). 마우스를 놓은 뒤의 고르기는 그 누르기가 만든 선택을 읽으려고 한 차례 미뤄 돌고, 그 누르기의 것이다. 그 사이 다음 누르기가 내려오면(두 번·세 번 클릭의 다음 누르기. 바쁜 페이지에서는 브라우저가 입력을 타이머보다 먼저 받는다) 미룬 고르기는 하지 않고, 다음 누르기가 제 놓기에서 고른다(`PRESS_COUNT`). 다음 누르기 뒤에 돌던 고르기는 그 누르기의 선택을 읽었고, 메모 칸이 포커스를 받으며 그 선택이 사라져 뒤따른 클릭이 블록 누르기가 되었다. 세 번 클릭이 고른 줄 대신 블록을 골랐다. 줄 전체를 고른 경우 바탕과 1px `--primary` 테두리로 핀과 구분한다.

사다리는 `고른 줄` → 블록(또는 `블록 N개`) → `절 · <제목>`이다(`markdownLevels`). 범위가 같은 칸은 앞 칸으로 합친다. 다만 누르기로 고른 블록이 누른 줄보다 넓지 않으면(HTML 블록의 자리표시, 한 줄 문단) 블록 칸이 앞에 서고 고른 줄이 그 칸으로 합친다. 누르기는 블록을 고르므로 그 핀도 다른 블록처럼 `md:<종류>`다. 합치는 차례가 반대였을 때는 이런 블록을 누르면 `lines`로 저장됐다. 끌어 고른 것은 그대로 고른 줄이 앞이다. 칸마다 설명이 줄 범위 뒤에 붙는다(고른 줄 `넓히기 전에 끌어 고르거나 누른 줄만 잡습니다`, 블록, 블록 N개, 절).

- **블록.** 선택의 처음과 끝이 같은 블록 안일 때만 있다. 블록은 문단·목록 항목·표·코드 블록·인용·HTML 블록·머리 정보·따로 선 수식이고, 칸 이름은 그 종류(`문단`·`목록 항목`·`표`·`코드 블록`·`인용`·`HTML 블록`·`머리 정보`·`수식`), 저장하는 핀 `kind`는 `md:paragraph`·`md:item`·`md:table`·`md:code`·`md:quote`·`md:html`·`md:front`·`md:math`, `scope`는 `block`이다. 머리 정보는 첫 제목 위라 사다리가 `고른 줄` → `머리 정보` 이고, 따로 선 수식은 `고른 줄` → `수식` → `절` 이다. 둘 다 누르면 블록이 기본이다. 인라인 수식은 따로 칸이 없고 그것이 든 블록을 따른다. **그린 따로 선 수식 안에서는 줄 하나를 고를 수 없다** — 그 블록이 그 자리의 가장 작은 단위라 `고른 줄` 칸이 `수식` 칸과 같은 범위가 되어 하나로 합쳐진다(한 줄짜리 `$$ … $$` 가 이미 그렇다). 글자로 남은 수식은 줄마다 고를 수 있다([ADR-0036](../adr/0036-markdown-drawn-math.md) D3). 표의 행은 그 표로, 목록 항목이나 인용에 바로 든 문단은 그 항목이나 인용으로 올라간다. 제목과 구분선은 블록이 아니다. 그것을 감싼 블록이 있으면 그 블록이다. 줄을 가릴 수 없는 글(§줄 대응)은 그것이 든 블록을 따른다.
- **블록 N개.** 선택의 처음과 끝이 서로 다른 블록에 있어 걸친 블록이 둘 이상일 때 블록 칸 대신 있다. 걸친 블록은 줄이 선택과 겹치는 블록 가운데 그것을 품은 다른 블록이 겹치지 않는 것이다(인용의 문단은 그 인용, 목록의 항목은 저마다 하나). 범위는 그 블록들의 처음부터 끝까지다. 서버의 `scope`에는 여러 블록이 없으므로 줄로 저장한다(`scope`·`kind` 모두 `lines`, `wireScope`).
- **절.** 고른 줄 위의 가장 가까운 제목부터, 같은 수준이나 더 높은 다음 제목 앞 줄까지다(없으면 파일 끝). 끝의 빈 줄은 뺀다. 첫 제목 위의 줄이나 절을 넘는 선택에는 없다. 핀 `kind`는 `md:section`, `scope`는 `section`이다.
- **고른 줄.** `scope`는 `raw`, `kind`는 `lines`다.

**고른 판.** 줄 번호는 화면에 그려진 원문의 것이다. 그래서 고르기는 그 원문의 `src_mtime`을 선택에 적고(`MARKDOWN_VIEW.drawn`) 저장할 때 보낸다(§패널 정리 **고른 뒤 원고가 바뀌면**). 새 원문을 읽었지만 아직 그리지 않은 동안에는 화면의 번호와 읽어 둔 줄이 다른 판이므로, 그 줄로 원문을 보이지 않는다(`lineSnippet`).

저장은 평소의 `POST /api/pin`이고 `page`·`frac`·`pdf_build`를 보내지 않는다(서버도 버린다, [api.md](api.md) §Markdown 문서의 핀). `quote`는 고른 글을 공백 하나로 접어 160자까지 싣는다. 머리 정보를 누른 핀의 `quote` 는 안쪽 줄의 글만이다. 머리 줄은 뷰어의 말이라 원문 인용에 넣지 않는다. 수식의 `quote` 는 그렸든 글자로 남았든 구분 기호와 백슬래시까지 TeX 원문이다. 누르기의 인용과 문서 밖으로 잘린 선택의 글은 화면 밖에 복제해 읽는데(`rangeText`), 숨은 문자 상자는 그 자리의 문자로 읽는다. `innerText` 는 Chromium에서 상자의 숨은 자식을 따로 선 블록으로 읽어 문자 둘레에 줄을 넣고, Firefox에서 양방향 제어 문자를 지운다. 그래서 복제본에서 상자를 목록 안의 문자 U+FFF0(문서의 글에는 상자 밖으로 나오지 않는다)으로 바꿔 읽은 뒤 되돌린다. **그린 수식도 같은 길로 U+FFF1 로 바꿔 읽은 뒤 그 자리의 원문 TeX(`data-tex`)를 되돌려 넣는다** — `innerText` 는 KaTeX가 그린 글리프와 그 옆의 MathML 사본을 읽고, 에이전트는 원고에 든 TeX로 자리를 찾는다. 수식을 그린 문서는 선택이 문서 안에 있을 때에도 `quote` 를 이 길로 읽고, 그린 수식 안에서 시작하거나 끝나는 선택은 그 수식 전체로 넓혀 읽는다(`widenToFormulas`). 선택이 핀 배지를 가로지르면 복제본에서 배지를 빼고 읽는다. 그린 수식이 없고 배지를 지나지 않는 문서 안 선택은 브라우저가 고른 글(`Selection.toString()`)을 그대로 쓴다. 작성 패널의 위치 줄에는 쪽 자리가 없다. 파일 이름과 줄이 위치를 다 말한다.

**편집 카드와 위치 다시 잡기.** Markdown 핀의 편집 카드는 그린 문서에서 그 핀의 줄로 사다리를 만든다(`editCardLevels`). 서버의 `levels=1`은 LaTeX 규칙이라 쓰지 않는다. 화면의 문서가 그 핀의 문서가 아니거나 그려지지 않았으면(원문 줄 보기, 알림) 사다리 없이 지금 범위만 둔다. [위치 다시 잡기]의 배너는 `핀 #N 의 새 위치를 문서에서 고르세요`이고, 문서에서 고른 줄이 바로 후보가 된다(`bannerCompare`). 후보의 줄은 문서에 고른 줄 표시(`.md-sel`)로 칠한다(`shownChoice`). PDF 화면이 후보 상자를 그리는 것과 같다. 전에는 배너의 글자로만 보였다. 위치 다시 잡기를 그만두면 표시는 작성 중인 선택으로 돌아간다. 배너와 위치를 바꾼 뒤의 알림은 줄 범위를 작성 패널처럼 쓴다(`lineRange`: 한 줄이면 `L9`, PDF 화면도 같다).

**판정.** 쪽이 없으므로 쪽 판정 줄과 쪽 판정 패널을 그리지 않는다(`pageVerdictsOn`이 `null`). 작성 패널의 판정 줄은 고른 줄을 대상으로 그대로 돈다(§판정 핀).

### 핀 표시와 목차

- **문구 복원.** 드래그로 만든 핀(`scope=raw`)은 해당 원고 줄 안에서 저장한 인용문이 한 번만 나오면 그 문구를 다시 강조한다. 공백과 줄바꿈은 한 칸으로 보고 그린 수식은 원문 TeX로 찾는다. 고르는 동안에는 같은 문구가 여러 번 나와도 직접 고른 위치를 쓴다. 저장된 인용만으로 위치를 구별할 수 없거나 160자 한도에 닿아 끝이 잘렸을 수 있으면 원고 줄 전체를 표시한다. 위치를 잃은 핀, 검색할 범위가 너무 큰 핀(화면 글자 65,536 코드 단위 초과), 글자 강조를 지원하지 않는 브라우저도 줄 범위를 쓴다.
- **표시.** 문구 또는 핀의 줄에 상태색 바탕을 깐다(열림 초록, 검토 대기 청색, 위치 잃음 주황). 줄 범위는 줄 span이 있으면 그 줄을, 없으면 그 범위에 든 가장 작은 블록을 칠하고, 표 칸의 줄은 행 전체를 칠한다. 강조한 문구나 범위의 첫 줄 높이에 맞춰 단의 왼쪽 여백에 번호 배지를 세운다. 배지 층은 줄 순서로, 그 줄이 든 `#md`의 블록 바로 앞에 선다(`drawPinMarks`). 그래서 Tab과 화면 낭독기가 배지를 그 줄 자리에서 만난다. 단 끝에 붙였을 때는 마지막 링크 뒤에 핀 번호 순으로 왔다(#1 L3 → #2 L55 → #4 L9). 층은 그대로 `#md`의 자식이라 자리가 바뀌지 않고, 블록 안에 들지 않으므로 블록의 글(인용, 누른 블록의 글)에 번호가 섞이지 않는다. 핀이 걸린 줄은 색 말고도 배지의 이름과 설명(`#1 · L3-L5 · 메모`)이 알린다. 높이가 같은 배지는 아래로 쌓인다. 배지는 글 흐름 밖 층이라 글을 밀지 않고, 단 폭이 바뀌면(패널, 회전) 다시 놓인다. 배지는 PDF 마크처럼 `data-act="mark-jump"`이다. 여백에 서서 글을 덮지 않으므로 PDF 마크의 번호보다 크다(`--pin-badge-size`, 마우스 22px·터치 26px). 누름 영역은 배지 가운데를 둘러 `--mark-hit`(마우스 24px, 터치 44px)이다. 쌓인 배지 쪽으로는 2px 틈의 절반까지만 뻗어, 누름이 그 위의 배지에 간다. 전에는 위아래로 11px씩 뻗어 쌓인 배지를 누르면 아래 배지가 열렸고, 휴대폰의 누름 폭은 34px였다.
- **카드의 [보기].** 강조한 문구나 원고 범위의 시작을 읽는 줄(문서 영역 높이의 30%)에 맞추고 그 부분을 1.2초 반짝인다. 다른 문서를 보다가 누르면 문서를 바꾸는 일(`switchDoc`)이 원문을 읽고 그리기 전에 끝난다. 그래서 이동은 그 방문의 그리기(`showDocumentNode`)를 기다렸다가 간다(`MARKDOWN_VIEW.jumpTo`). 그사이 문서를 또 바꾸면 그 이동은 버린다. 전에는 그릴 줄이 없어 이동이 사라지고, 문서가 떠났던 자리에서 열렸다.
- **목차.** 제목에서 만든다. 줄 끝 칸은 쪽 대신 `L<줄>`이다. 항목의 이름은 제목뿐이고, 제목 안의 수식은 원문 TeX로 적는다. 번호 없는 항목의 `·`와 `L<줄>`은 읽지 않고(`aria-hidden`), 줄은 설명(`원문 7번째 줄`)이다. 전에는 `· 목록 L7`로 읽혔다. 고르면 그 제목을 문서 영역 위끝에서 8px 아래로 부드럽게 옮긴다. 움직임 줄이기면 바로 옮기고, 이동은 그 호출 안에서 끝난다(§설명과 접근성). PDF 문서를 여는 중에 Markdown 문서로 넘어오면, 그 PDF를 열고 목차와 쪽을 읽던 일은 그 자리에서 낡은 일이 된다(`openVectorDocument`이 `VECTOR_PDF.gen`을 올리고 `cancelVectorDraw`). 전에는 Markdown 문서에서 세대를 올리지 않고 돌아가, 늦게 끝난 PDF 목차가 제목 목차를 덮었다.
- **위치 표시.** 절 표시줄과 목차의 현재 항목은 읽는 줄 위의 제목이다(첫 제목 위면 `문서 처음`). 목차가 비면 `이 문서에는 이동할 수 있는 제목이 없습니다.`이다. 휴대폰의 위치 단추는 `[L37/164 ▾]`처럼 읽는 줄의 원문 줄과 전체 줄 수를 보인다. 읽는 줄은 줄 요소의 위끝이 문서 순서로 줄지 않는다는 성질로 반 나누어 찾는다. 스크롤마다 모든 요소를 재지 않기 위해서다.

### 숨는 조작과 쪽 없는 핀

`body.md-surface`가 쪽을 전제한 조작을 숨긴다. 절 표시줄과 탐색 줄의 쪽 수와 쪽 목록, 확대 버튼과 [보기]의 배율 줄, [선택]과 그 막대, PNG 칩, [보기]의 `PDF 내려받기`, Limn 검색 칸과 이동 시트의 `[본문 검색]`·쪽 번호 칸·쪽 목록이다. 변경사항 보기는 남는다. [보기]와 상태 줄의 메타는 쪽 수 대신 `Markdown`이고, 빌드 시각과 그 앞의 `·`가 없다. 파일의 설명은 `이 탭의 원문 파일`이다. 화면 낭독기에는 문서 영역(`#left`)이 `Markdown 문서` 영역이다(PDF 문서는 `PDF 쪽`, `drawMeta`). 확대와 찾기는 브라우저에 맡긴다(§PDF 영역 전용 확대, §본문 검색). 빈 목록의 도움말과 첫 방문 안내도 이 화면의 고르는 법을 말한다.

Markdown 핀에는 쪽이 없다. 카드 머리는 `No. N · L3-L5`(접힌 카드에서 고른 글이 있으면 `No. N · “고른 글”`)로 쪽을 말하지 않고, 목록의 위치순은 줄로만 세운다(§목록 순서). 온라인 저장 응답을 잃으면 다른 문서에서처럼 보낸 키로만 확인한다(§알림 자리).

### 키와 조합

- 문서 안 `#제목` 링크의 Enter는 전역 키 처리기의 `role=link` 길로 간다. 그 처리기가 맨 앞에서 `imeKey`를 묻으므로 한글 조합을 끝낸 Enter는 링크를 따라가지 않는다(§조합을 끝내는 키).
- 다시 그리기(`buildMarkdownDoc`)는 `#doc` 안의 글 칸을 통째로 바꾼다. 그래서 `#doc` 안의 칸이 조합 중이거나 조합을 끝낸 키가 그 칸을 붙들고 있으면(`imeHeldIn`) 그리기를 미루고, 칸이 풀릴 때(`IME_ON_FREE`, `compositionend`) 잇는다. 지금 이 화면의 문서 영역에는 글 칸이 없고, 작성 패널은 문서 영역 밖이라 다시 그려도 메모 칸의 조합은 그대로다.

### 시험

[`test_md_followed_line.py`](../../src/limn/viewer/tests/test_md_followed_line.py)가 읽던 줄을 새 원문에서 찾는 규칙을, [`test_viewer_markdown.py`](../../src/limn/viewer/tests/test_viewer_markdown.py)가 그리기(블록·줄 범위, 모든 줄 구분자에서 서버와 같은 줄 번호, 목차와 절 표시줄, 숨는 조작, 문서 전환), 보안 시험 문서(원시 HTML·스크립트·처리기·`javascript:`·`data:` 링크·원격 그림이 무력하고 다른 호스트로 요청이 나가지 않으며, 다른 출처의 웹 링크와 `mailto`만 열린다), 고르기와 저장(블록·드래그·표 행·제목·줄을 가릴 수 없는 글, 쪽 필드 없는 레코드와 `pins.md`의 `—`, 배지와 카드, 응답을 잃은 저장, 목록 순서), 머리 정보와 수식(상자와 서버의 줄, 목차에 들지 않는 머리 정보, 번들을 거절해 글자로 남은 수식이 원문 그대로이고 강조가 없으며 줄을 넘는 수식 뒤의 글이 제 줄에 있음, 두 블록의 사다리와 `md:front`·`md:math` 저장과 `pins.md`), 편집 카드와 위치 다시 잡기, 제안 수정, 다시 그리기와 조합, 한도 시험 문서(긴 한 줄, 구분자 폭탄, 중첩 직전·직후, 좁은·넓은 표, 참조 정의, 인라인 토큰과 요소 한도, 줄 보기 한도 가까이의 머리 정보와 따로 선 수식, 그 줄이 요소로 세어져 요소 한도를 넘는 문서, 닫는 기호 없는 수식 여는 기호, 멈춘 파서, 불러오지 못한 파서, 1 MiB 경계, 50,000줄), 변경 보기의 소스 diff, 휴대폰의 누르기, Firefox의 고르기와 저장을 본다. 고친 뒤 더한 회귀 시험은 실패한 원문 읽기를 다음 폴링이 다시 읽는지, 긴 인라인 하나와 긴 코드 블록 하나 안에서 차례를 넘기고 새 그리기가 옛 그리기를 멈추는지, 파서가 실패한 뒤 남긴 초안과 부팅 중의 고르기, 두 손가락과 제스처, 접힌 HTML 묶음, 여러 블록 칸, 쌓인 배지와 휴대폰 배지의 누름 영역, 열지 않는 링크의 초점과 누르기, 상태 줄·목차·제목의 말과 모양, 회전·패널 접기·창 크기에서 지키는 위끝 줄과 고른 줄(`ReadingSpot`), 문서 영역과 인용 줄의 이름·줄 순서의 배지·문서의 언어·목차 항목의 이름·작성 패널이 닫힌 뒤의 초점(`Accessibility`), 위치 다시 잡기 후보의 표시를 본다. 순수 규칙(`inlineLines`, `linkHref`, 그릴 수 있는 수식을 가리고 줄 끝에 끊긴 조각을 되잇는 `inlineTexBody`·`inlineTexRun`·`blockTexBody`·`hasMath`)은 [`test_md_surface.py`](../../src/limn/viewer/tests/test_md_surface.py)가 번들한 markdown-it의 토큰으로 node에서 본다. 그린 수식은 [`test_viewer_markdown_math.py`](../../src/limn/viewer/tests/test_viewer_markdown_math.py)가, 번들 자체는 [`test_vendor_katex.py`](../../src/limn/viewer/tests/test_vendor_katex.py)가 본다([verification.md](verification.md) §수식 그리기). 그 파일의 `Math` 는 모듈 요청을 거절해 번들 없는 설치의 화면을 본다. 그린 글의 숨은 문자는 [`test_viewer_markdown_hidden.py`](../../src/limn/viewer/tests/test_viewer_markdown_hidden.py)가 Chromium과 Firefox에서 본다. 제목·문단·목록·표 칸·링크·인라인 코드·코드 블록·HTML 자리표시·문자 참조·대체 글의 상자와 원문 순서, 줄의 글이 원문의 글자인지, 파일 맨 앞 BOM과 이모지 연쇄를 그대로 두는지, 알림, 선택과 누르기의 인용, 머리 정보와 수식의 상자와 누르기 인용(`FrontAndMath`), 목차와 절 표시줄의 글자 이름, 상자가 요소 한도에 들고 그 안에서 차례를 넘기는지, 한도를 넘으면 원문 줄 보기가 이름을 글자로 쓰는지, 원문 줄 보기의 상자다. 원고 트리의 그림과 문서 사이 링크는 [`test_viewer_markdown_assets.py`](../../src/limn/viewer/tests/test_viewer_markdown_assets.py)가 Chromium과 Firefox에서 본다. 트리 그림만 `/api/asset` 에서 불러오고 나머지는 까닭을 말하며 다른 호스트 요청이 0건인지, 직접 연 SVG가 강제된 정책 아래 무력한지(정책을 뺀 대조 포함), 다른 출처의 페이지가 실제 루프백 리스너의 그림을 끼워 넣지 못하는지(`Cross-Origin-Resource-Policy` 를 뺀 대조 포함), 그림이 불러와져도 읽던 줄이 2px 안에 있는지(브라우저의 스크롤 고정을 끄고), 그림 줄 핀의 테두리와 그림 누르기, 문서 링크·`#제목`·뒤로 가기, 그림이 이동 중에 불러와져도 다른 문서의 `#제목` 에 닿는지(기본 스크롤 고정 그대로), 기다리는 링크의 두 번 누르기와 주소가 같은 두 항목 사이의 뒤로 가기에서 주소와 화면이 맞는지, 휴대폰의 뒤로 가기 층이 열린 동안의 링크다. 텍스트 문서·읽던 자리·초점 규칙과 겹치는 곳(`OneReadingSpot`·`JumpAcrossReflow`·`HiddenCharsInTips`·`FocusAfterALink`)도 본다. 디스크에서 바뀐 그림(`ChangedOnDisk`)은 가벼운 폴링이 그 그림을 새 주소로 보이고 읽던 줄이 2px 안에 있는지, 다시 그려도 새 그림인지, 문서 영역 가까이의 그림만·많아야 6개·4초에 한 번 묻는지다. 변경 보기 아래에서 불러온 그림 뒤의 읽던 줄, 그림 줄 배지의 자리와 순서, 제목으로 가는 중의 폭 변화, 설명의 글자 이름, 링크를 따라간 뒤 제목에 선 초점, 링크로 연 텍스트 문서가 그림과 링크를 그리지 않는지다. 그 순수 규칙(`treePath`·`imageSource`·`linkAction`, 뷰어와 서버의 접미사 목록 일치)은 [`test_md_tree_refs.py`](../../src/limn/viewer/tests/test_md_tree_refs.py)가 본다. 강제한 페이지 정책 아래의 그리기는 [`test_viewer_csp.py`](../../src/limn/viewer/tests/test_viewer_csp.py)가 본다([verification.md](verification.md) §브라우저 테스트의 페이지 정책).

## 텍스트 화면

텍스트 문서(`kind:"text"`, `--doc` 경로의 확장자가 텍스트 목록에 든 일반 텍스트·소스 코드)는 PDF가 없다. 뷰어는 서버의 줄을 파싱하지 않고 줄마다 그대로 보인다. 원문 읽기, 읽는 자리, 표시와 배지, 고르기, 작성 패널, 편집 카드와 위치 다시 잡기, 다시 그리기, 숨는 조작은 Markdown 화면의 것을 그대로 쓰고(§Markdown 화면), 그리는 법·사다리·안내 말만 다르다. 두 화면의 갈림은 `showsSourceLines(kind)`(`app/state.ts`) 한 곳에서 묻는다. 코드는 [`js/text/view.ts`](../../src/limn/viewer/js/text/view.ts)와 [`css/text-surface.css`](../../src/limn/viewer/css/text-surface.css)다. 결정은 [ADR-0029](../adr/0029-text-documents.md) D1·D3·D5·D6·D8이다. 이 화면도 남이 쓴 글을 뷰어와 같은 출처에서 그리므로, 아래 규칙은 보안 경계이기도 하다.

### 텍스트 그리기

- **파서도 구문 강조도 없다.** 모든 원문 줄이 그대로 글자다. 링크·그림·마크업이 되는 것이 없고, DOM은 `createElement`·`textContent`로만 짓는다. 구문 강조는 번들을 하나 늘리고(멈춤 신호) 토큰을 DOM으로 짓는 보안 면을 늘리는데, 줄 핀에는 필요 없다.
- **줄 하나가 span 하나다.** 서버가 보낸 줄마다 `span.ln[data-line]` 하나를 짓고 글 끝에 `\n` 을 붙인다. 그래서 고른 글의 줄 끝이 남는다. 줄 번호는 CSS(`::before`)가 왼쪽 여백에 그리므로 고르거나 복사할 때 섞이지 않는다. 단은 고정폭 글꼴 하나이고 많아야 56rem이다. 80열 코드가 데스크톱에서 접히지 않는 폭이다.
- **긴 줄은 늘 접는다.** 쪽이 옆으로 넘어가는 일은 없다. 휴대폰과 폴더블 바깥 화면에서 옆으로 끄는 일이 글 고르기와 부딪히기 때문이다. 접힌 이어짐은 그 줄의 들여쓰기만큼 걸린다(`--hang`, `hangColumns`). 탭이 든 줄은 탭 칸(4칸)으로 내려 맞춰, 탭이 편집기와 같은 칸에 선다. 걸림은 많아야 16칸이라 좁은 화면에도 글 자리가 남는다. 한국어 산문은 띄어쓰기에서 접고(`keep-all`, Markdown 단과 같다), 줄보다 긴 낱말은 어디서든 접는다.
- **숨은 문자는 이름 상자다.** 보이지 않거나 글 순서를 바꾸는 문자는 원문 문자를 격리된 span 안에 남긴 채 이름으로 보인다(§숨은 문자). 그래서 화면의 줄은 원문과 다른 순서로 읽히지 않는다. 그런 문자가 있으면 줄 위 알림(`.tx-note[data-note=marks]`, `role="status"`)이 `보이지 않거나 글 순서를 바꾸는 문자 N개를 이름으로 표시했습니다` 라고 말한다.
- **LF가 아닌 줄 끝을 알린다.** `GET /api/source` 의 `line_ends` 가 LF·CRLF가 아닌 줄 끝(폼 피드, U+2028, 외톨이 CR 등)을 세어 오면, 줄 위 알림(`data-note=ends`)이 `줄 끝 3곳이 LF가 아닙니다(U+000C 2, U+2028 1). Limn은 거기서 줄을 나누므로, 줄 번호가 LF만 세는 편집기·git과 다를 수 있고 복사하면 LF로 바뀝니다` 라고 말한다. CRLF만 있는 문서에는 띄우지 않는다. 알림은 글 흐름 밖이라 고르거나 복사되지 않는다.
- **복사는 정규화한다.** 한 줄 안의 글은 그대로 복사된다. 탭과 숨은 문자도 그 문자로 복사되고, 이름 상자의 글자는 CSS가 그려 복사되지 않는다. 줄은 LF로 잇는다. 원래 줄 끝(CRLF, 외톨이 CR, 폼 피드, U+2028)은 되살리지 않는다. 되살리려면 브라우저의 복사를 가로채야 하고, 줄 번호 차이는 그래도 남는다.
- **원문이 바뀌면 다시 그린다.** Markdown 화면과 같은 길이다. 가벼운 폴링의 `src_mtime` 이 바뀌면 다시 읽어 그리고, 읽던 줄을 지킨다. UTF-8이 아닌 파일은 `원문을 읽지 못했습니다` 다.
- **단의 폭이 바뀌어도 읽던 줄에 남는다.** 같은 `#md` 단이라 Markdown 화면의 규칙(`readSpot`·`keepReadingSpot`)이 그대로 걸린다. 긴 줄은 폭마다 다르게 접히므로, 회전·패널 접기·변경 보기에서 돌아오기 뒤에도 위끝의 줄이 그대로다.
- **배지는 그 줄 바로 앞에 선다.** 줄은 모두 블록 하나(`.tx-src`) 안에 있다. 그래서 배지 층을 Markdown처럼 그 블록 앞에 두면 모든 배지가 첫 줄보다 먼저 읽힌다. 층은 그 줄 span 바로 앞에 줄의 형제로 선다(`topBlockOf`). 줄의 글 안에 들지 않고 `user-select:none`이라, 끌어 고른 글과 복사에 번호가 섞이지 않는다.
- **이름과 언어.** 문서 영역의 이름은 `텍스트 문서`(영어 화면 `Text document`)다. 인용 줄은 Markdown처럼 `문서에서 고른 글자`로 읽힌다. `#md`는 `lang=""`이고, 줄 위 알림은 뷰어의 말이라 화면 언어다.

### 한도

| 한도 | 값 | 넘으면 |
| --- | --- | --- |
| 원문 바이트 | 1 MiB(서버) | Markdown 화면과 같은 알림(`bytes`) |
| 줄 | 50,000 | `이 문서는 원문이 N줄이라 그리지 않습니다(한도 50,000줄)`(`lines`) |
| 그린 요소 | 60,000. 줄 하나가 요소 하나, 숨은 문자 하나가 둘(상자와 그 안의 문자)이다. 상자를 더할 때만이 아니라 줄마다 센다. 숨은 문자가 많은 한 줄 뒤에 평범한 줄이 이어져도 한도를 넘으면 이름 보기다 | 이름 보기(`elements`). 줄마다 span 하나이고, 숨은 문자를 `⟨U+200B⟩` 처럼 글자로 보인다. 알림이 까닭(`… 이름을 글자로 보입니다(그릴 요소 한도 60,000개)`)과, 이 보기에서 복사하면 그 문자 대신 이름이 복사된다고 말한다 |
| 짓기 단위 | 일(줄 하나, 숨은 문자 하나) 2,000개마다 브라우저에 차례를 넘긴다. 긴 줄 하나 안에서도 넘기고, 새 그리기가 왔으면 그 자리에서 멈춘다 | — |

한 줄에 U+200B가 100,000개 든 300 KB 문서도 요소 셋의 이름 보기가 되고, 화면을 오래 멈추지 않는다.

### 텍스트 고르기와 범위 사다리

| 입력 | 고르는 것 | 사다리의 기본 |
| --- | --- | --- |
| 줄을 누른다(마우스·손가락) | 그 줄 | 고른 줄 |
| 마우스로 글을 끈다 | 끈 글이 걸친 줄 | 고른 줄 |
| 손가락으로 길게 눌러 손잡이로 고른다 | 선택이 0.5초 멈춘 뒤 그 줄들 | 고른 줄 |

Markdown 화면의 누르기는 블록을 고르지만, 텍스트에서는 줄이 보이는 단위라 누르기가 그 줄을 고른다. 첫 방문 안내와 빈 목록의 도움말도 그에 맞춘다(`누르면 그 줄을, 끌면 그 줄들을 고릅니다`, 손가락은 `줄을 누르면 그 줄을, 길게 눌러 글을 고르면 그 줄들을 고릅니다`).

사다리는 `고른 줄` → `문단`(또는 `문단 N개`) → `블록 · <머리 줄>` 이고, 문단과 블록은 짧은 쪽이 먼저다. 범위가 같은 칸은 앞 칸으로 합친다(`textLevels`). 규칙은 [domain.md](domain.md) §텍스트 문서의 사다리에 있다. 블록 칸의 이름은 머리 줄의 앞 12자이고, 그 안의 숨은 문자는 `⟨U+202E⟩` 처럼 글자로 쓰며 이름 가운데를 자르지 않는다(`clipMarkedText`). 칸마다 설명이 줄 범위 뒤에 붙는다(문단 `고른 줄을 감싸는, 빈 줄 사이의 문단 전체입니다`, 문단 N개, 블록). 저장하는 `scope`·`kind` 는 고른 줄이 `raw`·`lines`, 문단이 `para`·`paragraph`, 문단 N개가 `lines`·`lines`, 블록이 `indent`·`indent` 이고, `page`·`frac`·`pdf_build` 는 보내지 않는다([api.md](api.md) §텍스트 문서의 핀).

### 위치와 숨는 조작

- 제목이 없으므로 목차는 비어 있다(`이 문서에는 이동할 수 있는 제목이 없습니다.`). 절 표시줄에는 파일 이름이 서고, 휴대폰 위치 단추는 `[L35/61 ▾]` 처럼 읽는 줄과 전체 줄 수다.
- [문서]와 상태 줄의 메타는 쪽 수 대신 `텍스트` 이고, 설명은 `브라우저가 원문 줄을 그대로 보이는 문서 형식` 이다. 쪽을 전제한 조작이 숨는 것과 찾기가 브라우저의 찾기인 것은 Markdown 화면과 같다(§숨는 조작과 쪽 없는 핀).
- 변경 보기는 그 파일 하나의 소스 diff다(§변경 보기).

### 텍스트 화면 시험

[`test_viewer_text.py`](../../src/limn/viewer/tests/test_viewer_text.py)가 실제 서버와 브라우저로 숨은 문자의 이름 상자와 원문 순서, 고른 글에 남는 문자, 사다리 이름과 원문 발췌, 카드 인용, 이름 보기와 긴 줄 안의 양보·멈춤, LF가 아닌 줄 끝 알림, 제안 차이와 편집 칸 아래 줄, 누르기·끌기·두 문단·손가락의 누르기와 길게 누른 선택, 사다리 세 단과 합치기, 저장한 핀과 `pins.md`, 344px 폭에서 가로 넘김 없음, 다시 그리기와 읽던 줄, 회전과 변경 보기 속 다시 그리기 뒤의 위끝 줄, 문서 영역의 이름과 `lang`, 줄 바로 앞의 배지와 배지를 넘는 끌기, 닫힌 뒤의 초점을 본다. 고르기, 숨은 문자 표시, 배지를 넘는 끌기는 Firefox에서도 돈다. 순수 규칙(칸 수와 걸림, 문단, 들여쓰기 블록과 닫는 줄, 블록 이름, 숨은 문자 목록과 예외)은 [`test_text_surface.py`](../../src/limn/viewer/tests/test_text_surface.py)가 실제 조각을 node에서 돌려 본다.

## 숨은 문자

보이지 않거나 글 순서를 바꾸는 문자(숨은 문자)는 리뷰하는 화면을 원문과 다르게 보이게 한다. 양방향 덮어쓰기는 줄을 원문과 다른 순서로 그리고(Trojan Source, CVE-2021-42574), 영폭 문자는 똑같아 보이는 두 이름을 만들며, 태그 문자는 사람에게 보이지 않는 지시를 에이전트에게 실어 나른다. 그래서 원문이나 제안의 글을 그대로 보이는 곳은 문서 종류와 상관없이 같은 목록과 같은 표시를 쓴다. 표시는 공용 조각 [`js/platform/hidden-chars.ts`](../../src/limn/viewer/js/platform/hidden-chars.ts) 하나에 있다. 결정은 [ADR-0029](../adr/0029-text-documents.md) D5·D7이다.

- **목록.** 코드 포인트로 정한 한 목록이다(`HIDDEN_RANGES`). Unicode의 `Default_Ignorable_Code_Point`(소프트 하이픈, 결합 자소 결합자, 한글 채움 문자, 영폭 문자와 양방향 표시, 덮어쓰기·끼워 넣기·격리, 단어 결합자와 보이지 않는 연산자, 폐기된 서식 문자, 이체자 선택자, BOM, 태그 문자 등), 탭과 LF를 뺀 C0·C1 제어 문자, U+2028·U+2029, 행간 주석 문자(U+FFF9–U+FFFB)다. 양방향 제어(`Bidi_Control`)는 모두 앞의 것에 들어 있다. 보조 평면 문자(U+E0041 같은 태그)도 한 문자로 센다. Unicode 속성으로 정의하므로 빠진 문자를 찾는 기준이 있다. 시험이 엔진의 Unicode 표와 모든 코드 포인트를 대조하고, 서버의 같은 목록(`pins/suggestion.py` 의 `HIDDEN_RANGES`)과 묶는다.
- **예외.** 그 문자가 필요한 정해진 연쇄만 그대로 둔다(`isKeptInSequence`). 파일 맨 앞의 BOM, 이어 쓰는 문자 체계(아랍·시리아·몽골·데바나가리 등) 두 글자 사이의 ZWJ·ZWNJ, 이모지 연쇄 안의 ZWJ, 그림 문자 뒤의 VS15·VS16과 키캡(`1️⃣`)의 VS16, 한자 뒤의 이체자 선택자, 몽골 글자 뒤의 자유 이체 선택자, 진짜 자모 옆의 한글 초성·중성 채움 문자다. 같은 문자라도 그 밖에서는 표시한다. ASCII나 한글 사이의 ZWJ(`us‍er`)는 똑같아 보이는 다른 이름을 만들기 때문이다. 태그 연쇄(지역 깃발)는 예외로 두지 않는다.
- **두 꼴.** 글이 들어가는 곳은 이름 상자다(`hiddenBox`·`markHiddenHtml`). 원문 문자를 격리된(`unicode-bidi:isolate`) span(`.cc`) 안에 남기고 그 자리에 이름을 보이므로, 복사한 글에는 그 문자가 그대로 있다. 그 문자는 마크업 글자로 넣지 않고 DOM의 글자(`textContent`)로 넣는다. `markHiddenHtml`은 코드 포인트만 `data-cp`에 적고 `setHtml()`이 넣은 뒤 채운다. HTML 파서는 NUL을 버리고 CR을 LF로 바꾸므로, 마크업으로 넣으면 `␀` 상자가 보여도 복사하면 비어 있었다. 이름은 C0 제어 문자면 제어 그림 문자(`␍`), DEL이면 `␡`, 그 밖에는 코드 포인트(`U+202E`)다. 글자만 들어가는 곳(사다리 이름, 설명, 이름 보기)은 `⟨U+202E⟩` 처럼 쓴다(`markHiddenPlain`, 자르는 이름은 `clipMarkedText`). 사다리 이름은 문서 종류마다 그렇다. 텍스트 문서의 블록 이름도, Markdown 문서의 `절 · <제목>`도 제목의 숨은 문자를 이름으로 보인 뒤 자른다.
- **쓰는 곳.** 텍스트 화면의 줄(§텍스트 화면), Markdown 화면이 그린 글과 원문 줄 보기, 목차의 항목과 절 표시줄(글자 이름, §Markdown 화면의 §그리기), 작성 패널과 수정 칸의 원문 발췌, 사다리의 블록 이름, 카드의 인용 줄(설명은 글자 이름), 제안 수정의 줄 차이(열린 카드, 검토 카드, 보관함의 원래 요청, 닫힌 핀의 수정 칸, 409 뒤의 차이, §제안 수정), 변경 보기의 소스 diff와 그린 비교(되돌려 넣은 낱말과 줄도, §변경 보기)다. 편집 칸은 이 표시를 할 수 없어 칸 아래 줄이 대신 알린다(§제안 수정).
- **그리지 않는 곳.** 불러온 그림의 `alt` 속성은 그리는 글이 아니라 원문 그대로 둔다. 불러오지 못해 대체 글로 바뀌면 그 글은 상자다. 그림과 링크의 설명(`data-tip`)은 원문을 다시 보이는 곳이라 글자 이름으로 쓴다(`markHiddenPlain`). 한 번 디코드한 트리 경로와 `#제목`, 문서 이름이다.

확인은 [`test_text_surface.py`](../../src/limn/viewer/tests/test_text_surface.py)(목록을 엔진의 Unicode 표와 모든 코드 포인트에서 대조, 종류별 표시, 예외 연쇄, 이름과 자르기, 상자 마크업, 초안이 더한 문자), [`test_hidden_chars.py`](../../tests/architecture/test_hidden_chars.py)(뷰어와 서버의 목록이 같다), 브라우저의 [`test_viewer_text.py`](../../src/limn/viewer/tests/test_viewer_text.py), [`test_viewer_markdown_hidden.py`](../../src/limn/viewer/tests/test_viewer_markdown_hidden.py)(Markdown 화면이 그린 글, NUL이 있는 문서의 원문 줄 보기)와 [`test_viewer_suggest.py`](../../src/limn/viewer/tests/test_viewer_suggest.py)(LaTeX 제안의 같은 표시), [`test_viewer.py`](../../src/limn/viewer/tests/test_viewer.py)(변경 보기 diff의 표시)다.

## 설정에서 버전 확인

[설정] 하단의 실행 버전 옆에서 [업데이트 확인]을 누른다. 탭을 열기만 하면 외부 조회가 나가지 않는다. 최신이면 확인 시각을(화면의 다른 시각처럼 `HH:MM`이고 브라우저의 언어를 따르지 않는다), 새 버전이 있으면 버전과 릴리스 노트를 표시한다. 확인 실패와 설치 보류를 구분한다.

설치 승인을 받은 소유자에게만 [지금 업데이트]가 나타난다. 현재 버전과 새 버전, 재시작할 서버 수를 보고 [업데이트 및 재시작]으로 승인한다. 보내지 않은 초안이나 저장 중인 작업이 있으면 먼저 마치도록 안내한다. 접수한 뒤에는 상태만 조회하며 연결이 끊겨도 설치를 다시 요청하지 않는다. 같은 요청의 완료 기록과 실행 버전이 일치할 때 [새로 고침]을 제공한다. 자동으로 탭을 새로 고치지 않는다. [인스턴스 관리](instances.md) §설정에서 바로 업데이트와 [HTTP API](api.md) §정식 버전 확인과 설치가 권한과 응답을 정한다.

## 역할에 따른 화면

서버는 `/api/meta`의 `me.role`로 역할을 알려 준다. `viewer` 역할이면 `body.role-viewer`가 붙고, 서버가 어차피 `403`으로 거절할 상태 변경 컨트롤을 숨긴다. 카드의 수정·답글·삭제·완료·되살리기·영구 삭제·처리 중 풀기, 재빌드(상태 줄의 [재빌드]와 [문서]의 행 포함), 작성 패널의 메모·판정 줄·종류 줄(제안 수정 스위치 포함)·제안 문안 칸·담당·[핀 저장]이 그 대상이다. 쪽 판정 줄은 글만 보이고 낱말 버튼을 그리지 않는다(`canVerdict`, `agent` 역할인 사람도 같다). 카드와 변경 보기 안내 줄의 [확인]은 쓰기 권한이 있는 사람에게만 그린다(`canConfirmReview`). 읽기는 그대로다. 보기·쪽 이동, 핀의 메모, 스레드, 닫힌 핀, 그리고 작성 패널의 위치와 원문 줄은 보인다. 열린 핀의 메모 글은 다른 역할에서는 누르면 [수정]을 여는 자리이기도 하지만, `viewer`에게는 그 동작과 설명 없이 글만 그린다. 작성 패널에는 `#c-viewer` 안내(`보기 권한만 있습니다 — …`)가 뜨고, Ctrl+Enter 같은 키 입력으로 저장·답글·수정을 보내려 하면 요청을 보내지 않고 토스트로 알린다(`viewerBlocked`). 휴지통의 [되살리기]는 viewer에게 아예 그리지 않고(`droppedCard`), [영구 삭제]는 소유자에게만 그린다. 숨김 규칙만 쓰면 보이지 않는 버튼이 문서에 남기 때문이다(테스트 `test_viewer_browser.ViewerTrashControls`).

**소유자 전용 화면은 소유자에게만 그린다.** 소유자만 쓰는 면은 숨기는 것으로 끝내지 않고 소유자가 아닌 사람의 문서에는 아예 두지 않는다. [설정]의 `접근 관리` 항목과 그 대화상자 `#access`가 그렇다 — 다른 역할에게는 항목 자리와 대화상자가 비어 있고 `GET /api/access` 요청도 보내지 않는다. 그 역할은 서버가 그 읽기를 `403 owner_only`로 거절하기 때문이다([api.md](api.md) §역할). 규칙과 구획은 §접근 관리에 있다.

**거부된 첫 화면.** 뷰어를 여는 `GET /`가 거부되면(`--members-only` 밖의 사람, `--allow` 밖의 사람, 관리 모드에서 멤버 명단 밖의 사람, `access.json`을 쓸 수 없는 인스턴스의 헤더로 들어온 사람, 테일넷의 헤더 없는 요청) 브라우저(`Accept: text/html`)는 JSON 대신 짧은 HTML 안내를 받는다(`limn/web/errors.py`의 `error_page_html`). 언어는 서버가 `?lang=` → 인스턴스 기본값(`--ui-lang`) → `Accept-Language`의 첫 태그(`ko*`면 한국어, 아니면 영어) 순으로 정한다. `?lang=`이 없고 이 기기에 저장한 선택(`limnLang`)이 쪽의 언어와 다르면 쪽 안의 한 줄 스크립트가 그 언어로 다시 연다. 그래서 순서가 뷰어와 같다. 문구는 뷰어와 같은 메시지 표(`viewer/ui_en.json`)를 거친다. API 경로와 브라우저가 아닌 요청은 그대로 JSON이다.

## 알려진 제약

뷰어 화면·입력·렌더링·측정의 한계만 적는다. 좌표 역변환, 앵커, 여러 문서 서버 쪽 한계는 [domain.md](domain.md)가 맡는다.

**실기기에서 확인하지 않는 것.**

- 밀어서 닫기, 시트 끌기, 두 번 탭, 유령 클릭 삼키기는 헤드리스 크롬의 CDP 터치로만 확인한다. CDP 이동은 약 30ms 간격으로 오므로 튕김 판정(0.5px/ms)도 그 간격에서만 확인된다. 실기기는 입력 빈도가 더 높다.
- 안드로이드의 시스템 뒤로 가기는 흉내 낼 수 없다. `CloseWatcher` 경로는 데스크톱의 닫기 요청(Esc)으로, history 경로는 `CloseWatcher`를 지운 채 `go_back()`으로 확인한다.
- 벡터 렌더링과 PDF 영역 전용 확대는 헤드리스 크롬(Playwright)으로만 확인한다. 사파리의 `gesturechange` 경로, 실기기 핀치(가속·관성), 실제 GPU의 렌더 시간은 재지 않는다.
- 그림 요소 상자·마크와 PDF.js가 그린 요소의 겹침, 그리고 다시 렌더한 뒤 마크가 요소를 따라가는지는 손으로 쓴 표본 그림 세트로 헤드리스 크롬(데스크톱·펼친 폴드·휴대폰, 폭 맞춤·300%, DPR 1·2·3)에서만 잰다. pick 임계값([ADR-0011](../adr/0011-figure-documents.md) D6)은 그림 도구가 실제로 낸 지도 하나에 본뜬 드래그를 얹어 화면 밖에서 잰다([domain.md](domain.md) §그림 문서의 요소 pick). 사람이 실제 화면에서 끈 드래그와, 도구마다 다른 요소 상자의 정확도는 재지 않는다. 사파리와 실기기에서도 재지 않는다.
- 모바일 레이아웃과 패널 폭·시트 높이 손잡이는 헤드리스 크롬 에뮬레이션(Playwright, `isMobile`·`hasTouch`)으로만 확인한다. 끌기는 CDP 터치 이벤트로, 가상 키보드는 visualViewport 높이를 줄이는 흉내로, 핀치 확대는 두 손가락 CDP 터치로 대신한다. 실제 갤럭시 Z 폴드 7에서는 확인하지 않는다. 주 포인터 판정(트랙패드를 붙인 iPad 포함), 회전 중 크기 이벤트의 순서, 흔들림 막기의 값(96px·200ms)도 흉내로만 확인한다.
- 선택 모드 막대의 낭독은 라이브 영역의 속성과 글까지만 확인한다. 실제 화면 낭독기(TalkBack·VoiceOver)가 켤 때 한 번 읽는지는 확인하지 않는다.
- 초점을 받지 않는 배지의 설명 상자는 키보드로 띄울 수 없다. 화면 낭독기는 배지의 설명을 낭독용 글자로 읽지만, 눈으로 보는 키보드 사용자는 배지의 글자만 본다. [제안 수정] 경고 배지만은 카드의 경고 줄이 같은 말을 보인다(§설명과 접근성).
- 설명의 낭독은 Chromium이 내는 접근성 트리(CDP)까지만 확인한다. 배지의 낭독용 글자는 CSS 생성 글자라, 그것을 읽는지는 브라우저·낭독기 조합에 달려 있다. 실제 화면 낭독기(NVDA·VoiceOver·TalkBack)가 `aria-description`을 초점에서 읽는지는 확인하지 않는다. `aria-description`은 ARIA 1.3 속성이라, 읽지 않는 브라우저·낭독기에서는 이름만 읽힌다. 키보드를 붙인 태블릿은 터치 에뮬레이션에 키 입력을 더한 흉내로만 확인한다.
- 담은 글꼴은 헤드리스 크롬(리눅스, 시스템 Pretendard 없음)으로만 확인한다. 사파리와 실기기에서 폴백이 바뀌는 시간과 가변 글꼴의 힌팅은 재지 않는다.
- 여러 문서의 탭 전환은 헤드리스 크롬(데스크톱·펼친 폴드·접은 폴드 터치 에뮬레이션)으로만 확인한다. Ctrl+PgUp/PgDn은 실제 크롬에서 브라우저 탭 전환이 먼저 가져갈 수 있다.
- 판정 패널과 목차 따라가기는 헤드리스 크롬에서 모두, 번들 Firefox·WebKit에서는 핵심 흐름만 확인한다([verification.md](verification.md) §판정 패널과 목차의 엔진 검사).
- 본문 검색의 흐름과 잉크 자리는 헤드리스 크롬으로 확인한다. 단축키 안내의 오른쪽 안쪽 8px 간격만 Chromium·Firefox·번들 WebKit에서 DPR 1·1.25·1.5·2로 확인한다. 휴대폰에서 이동 시트의 행을 눌렀을 때 가상 키보드가 실제로 올라오는지(iOS는 사용자 동작 안의 초점에만 키보드를 띄운다), 실제 한글 입력기의 조합 중 Enter, 사파리·파이어폭스의 입력 칸 글자 자리(대문자 높이 다듬기 `text-box`가 없는 엔진에서는 안내와 수가 줄 상자 가운데에 선다)는 재지 않는다. 번들 WebKit은 실제 Safari 앱이나 iOS 기기 검증이 아니다. 결과 상자의 좌우는 손으로 지은 PDF와 pdfLaTeX 견본 한 편에서만 눈으로 견줬다.

**일부러 가로채지 않는 입력.** 입력 칸에 포커스가 있거나 대화 상자가 열려 있을 때의 Ctrl/⌘ + `=`·`−`·`0`, 그리고 패널 위의 Ctrl+휠·핀치는 가로채지 않는다. 그래서 이때는 브라우저 확대가 된다. 입력 칸의 브라우저 단축키를 빼앗지 않고, 대화 상자의 글을 키울 수 있게 하려는 것이고, 사이드바는 PDF 영역이 아니기 때문이다. 이미 브라우저로 확대해 둔 페이지는 입력 칸 밖에서 Ctrl+0으로 되돌릴 수 없다. 그 키는 PDF 폭 맞춤이 된다. 브라우저 메뉴나 입력 칸 안에서 되돌린다. Ctrl/⌘ 1은 어디서도 가로채지 않는다. 브라우저의 첫 탭으로 가는 키다.

**본문 검색은 PDF가 돌려주는 글자만, 한 쪽 안에서 찾는다.** 한 문단 안에서 이어지는 두 줄 사이로만 줄을 넘는다(라틴 낱말 사이는 공백을 쳐야 한다). 그 밖의 줄바꿈과 쪽을 넘는 말, 글자 정보가 없는 그림 속 글자는 찾지 못하며, 결과 상자의 좌우는 어림이다. 목록과 이유는 §본문 검색의 찾는 규칙과 찾은 곳 표시에 있다. `GET /pdf`를 통째로 받은 뒤에야 글자를 읽으므로 아주 큰 원고에서는 첫 결과도 그만큼 늦다.

**`GET /pdf`는 `Range`를 받지 않는다.** 그래서 PDF를 통째로 받은 뒤 연다. 원고 PDF는 보통 쪽 PNG를 모두 합친 것보다 작지만, 아주 큰 원고에서는 첫 캔버스가 늦을 수 있고, 그동안은 PNG가 보인다.

**상자를 구하지 못하면 마크가 끈 자리만큼이다.** 원고 범위를 표시하는 마크는 그 범위가 차지하는 영역이지만(§핀 마크의 조각), 서버가 그 영역을 구하지 못하면 끈 사각형이 그대로 마크가 된다. 빠른 선택의 작은 상자가 그러면 문단 전체를 칠하지 않고 탭한 자리만 남는다. 어느 쪽인지 화면에는 표시가 없다([domain.md](domain.md) §줄 핀 상자의 한계).

**Markdown 화면의 한계.**

- 원시 HTML을 그리지 않으므로 README류 문서의 머리 HTML(가운데 맞춘 로고, 배지)은 접힌 자리표시로만 보이고, 펴도 블록마다 첫 줄만 보인다. 원격 그림과 문서 밖 상대 링크도 열리지 않아 원문 저장소에서 따로 본다.
- 링크 참조 정의(`[r]: https://…`)의 줄은 그려지지 않는다. markdown-it이 링크에만 쓰고 블록을 내지 않기 때문이다(GitHub과 같다). 그 줄에는 화면에서 핀을 찍을 수 없고, 에이전트는 줄 번호로 찍는다.
- CommonMark와 GFM 표·취소선 밖의 확장은 머리 정보와 수식만 받는다. 수식은 KaTeX가 그리고 그리지 못하는 것만 TeX 원문으로 읽으며, 머리 정보는 표가 아니라 원문 줄이다. 문서 중간의 메타데이터 블록, TOML 머리 정보(`+++`), 각주, 할 일 목록, GFM 알림은 지금처럼 글로 보인다. `\(…\)` 는 GitHub에서 `(…)` 로, 여기서는 `\(…\)` 로 보인다. 표에서는 `|` 가 칸을 먼저 나누므로 수식 안의 `|` 는 `\|` 로 써야 한다(GitHub와 같다).
- 두 손가락 확대는 브라우저의 페이지 확대라 도구 줄과 패널도 함께 커진다. 이 화면에는 PDF처럼 문서만 키우는 배율이 없다.
- 한도의 값은 데스크톱에서 잰 파싱 시간에 맞췄다. 느린 휴대폰에서는 같은 문서가 시간 한도에 걸려 원문 줄로 보일 수 있다.
