# 한 폴더를 함께 쓰는 LaTeX 문서 가르기

> **상태: 계약 문장 승인됨 (2026-12-18, 소유자 결정), 구현 결정은 제안.** 국문본과 영문본을 한 폴더에 둔 원고를 두 문서로 띄웠을 때 나는 결함 셋(기준 커밋 `e6599316`)을 고친다. 소유자는 파일만 준 요청의 마지막 규칙을 바꾸는 계약 문장을 승인했다. 원고 목록과 이력에 관한 구현 결정은 [ADR-0065](../../adr/0065-latex-documents-sharing-a-build-root.md)(`제안`)로 승인을 구한다.

## 문제

한 논문의 국문본 `manuscript/1st/paper_kr.tex` 와 영문본 `manuscript/1st/paper_en.tex` 를 다음처럼 띄운다. 두 문서의 빌드 루트는 `manuscript` 로 같다.

```
--doc 'ms=본문(한글):manuscript::1st/paper_kr.tex' --doc 'en=본문(영어):manuscript::1st/paper_en.tex'
```

1. **`doc` 없는 핀이 다른 언어 문서에 붙는다.** `POST /api/pin` 에 `file=manuscript/1st/paper_en.tex` 만 보내면 핀이 `doc: ms` 로 저장된다. 파일만 준 요청의 규칙(`runtime/documents.py` 의 `doc_for_file`)이 문서 폴더의 깊이와 파일 종류만 보고, 그래도 같으면 목록에서 앞선 문서를 고르기 때문이다.
2. **한 언어만 고쳐도 다른 언어가 '원고 수정됨'이 된다.** `paper_kr.tex` 만 고치면 `/api/build?doc=en` 의 `stale_build` 가 `true` 가 되고 두 문서의 `src_mtime` 이 같다. 영문본의 지문도 바뀌어, 그 뒤 빌드에서 영문본의 핀이 `est: true` 가 된다. 원고 목록(`builds/artifacts.py` 의 `iter_sources`)이 빌드 루트 아래의 `.tex` 를 모두 세기 때문이다.
3. **한 언어의 변경 보기에 다른 언어의 커밋이 나온다.** `/api/revisions?doc=en` 이 `paper_kr.tex` 만 바꾼 커밋을 준다. 그 커밋의 `doc=en` diff에는 파일이 없다. 이력의 범위(`revisions/core.py` 의 `revision_scope`)가 메인 파일 폴더 전체이기 때문이다.

원인은 하나다. 한 빌드 루트 위의 파일이 어느 LaTeX 문서의 것인지 묻는 규칙이 없다. 그림 문서와 보기 전용 PDF에는 이 규칙이 이미 있다(`Doc.apart` 와 화면 빌드의 `.fls`).

## 요구사항

1. 파일만 준 요청은, 깊이와 종류가 같은 LaTeX 문서들 사이에서 다음 순서로 문서를 고른다. 그 파일이 어느 문서의 메인 파일이면 그 문서다(빌드한 적이 없어도). 아니면 화면 빌드가 그 파일을 읽은 문서가 읽지 않은 문서보다 먼저다. 그 밖에는 목록에서 앞선 문서다. 앞의 규칙(브라우저가 그리는 문서의 자기 파일, 가장 깊은 문서 폴더, 파일 종류)은 그대로다.
2. 다른 LaTeX 문서의 메인 파일은, 이 문서의 화면 빌드가 읽지 않았으면 이 문서를 '원고 수정됨'으로 만들지 않고 지문에도 들지 않는다.
3. 이 문서의 화면 빌드가 읽은 파일(함께 쓰는 프리앰블, `references.bib`, 함께 `\input` 하는 파일)은 지금처럼 이 문서를 '원고 수정됨'으로 만든다. 어느 빌드도 읽지 않은 새 파일은 모든 문서를 '원고 수정됨'으로 만든다.
4. `/api/revisions?doc=<LaTeX 문서>` 와 그 diff·비교 PDF는 요구사항 2가 그 문서의 것이 아니라고 한 파일만 바꾼 커밋을 보이지 않는다. 함께 읽는 파일을 바꾼 커밋은 두 문서에 모두 나온다.
5. 단일 문서, LaTeX 문서와 그림 문서, 폴더가 다른 LaTeX 문서들의 동작은 그대로다.
6. 폴링마다 도는 새 디렉토리 훑기나 캐시 없는 기록 파일 읽기를 더하지 않는다. 서버 런타임은 표준 라이브러리만 쓴다.

## 승인된 계약 문장

[api.md](../../handbook/api.md) §문서 매개변수 (`doc=`)와 [domain.md](../../handbook/domain.md) §그림 문서의 마지막 규칙을 다음 문장으로 바꾼다.

> 깊이가 같으면, 그 파일을 화면 빌드가 읽은 문서가 먼저다(메인 `.tex` 포함). 둘 다 읽거나 아무도 안 읽으면 문서 목록에서 앞선 문서다.

그 밖의 계약(필드, 경로, 상태 이름, `pins.md` 형식)은 바꾸지 않는다.

## 설계

### 1. 무엇이 "화면 빌드가 읽은" 파일인가

LaTeX 빌드는 latexmk의 기록 파일(`.fls`)을 그 빌드의 쪽 폴더 `<문서 상태 폴더>/pages-<빌드>/<main>.fls` 에 둔다. 질의는 화면 빌드의 것을 읽고, 파싱한 결과는 `Doc.input_sets` 가 (경로, mtime, 크기)로 캐시한다. 그림 폴더 규칙이 쓰는 장치 그대로다. 달라지는 것은 둘이다.

- `fls_inputs` 가 `INPUT` 줄에서 그림 확장자만이 아니라 원고 확장자 전체(`.tex`·`.bib`·`.sty`·`.cls`·`.bst` 와 그림 확장자)를 고른다. 메인 파일과 `\input` 한 `.tex` 를 알아야 하기 때문이다.
- 기록 파일이 없는 빌드를 "읽은 파일이 없음"과 가른다(`_kept_inputs` 가 `None`). 원고 목록에서는 다른 메인 파일을 읽은 것으로 보고(`unrecorded_inputs`), 파일만 준 요청에서는 읽지 않은 것으로 본다(`build_reads`).

### 2. 원고 목록: 다른 LaTeX 문서의 메인 파일을 뺀다

`ApartPaths` 에 메인 파일 목록 `mains` 를 더한다. 기동 때 `apart_paths` 가, 빌드 루트가 같은 다른 LaTeX 문서의 메인 파일을 거기에 넣는다(자기 메인 파일과 같으면 넣지 않고, 같은 파일은 한 번만 넣는다). 빌드 루트가 다른 LaTeX 문서는 아무것도 넣지 않는다.

`set_apart` 는 `mains` 의 파일을 확장자와 무관하게 뺀다. 그림 폴더의 파일은 지금처럼 그림 확장자일 때만 뺀다. 화면 빌드가 읽은 파일은 어느 쪽이든 빼지 않는다. `src_mtime`, 지문(`doc_fingerprint`), 빌드의 `src_hash` 와 기준 시각(`engine._compile`)이 모두 이 한 규칙을 쓴다. 그래서 빌드 직후의 `src_hash` 는 같은 원고를 질의 때 잰 지문과 같다.

빼는 것은 메인 파일뿐이다. 영문본만 읽는 절 파일은 국문본의 목록에 남는다. 이유는 §고르지 않은 대안에 있다.

### 3. 파일만 준 요청: 메인 파일, 읽은 파일, 목록 순서

`doc_for_file` 이 가장 높은 순위의 문서를 모두 모으고, 그것이 둘 이상의 LaTeX 문서면 `_owner_among` 으로 고른다. 메인 파일을 먼저 보고, 다음으로 문서마다 "화면 빌드가 읽은 파일"을 물어 그 파일을 읽은 첫 문서를 고르고, 없으면 첫 문서다. 순위가 갈리는 배치(다른 폴더, 그림 문서)에서는 빌드에 묻지 않는다.

`runtime` 은 `builds` 를 부를 수 없다(`tools/check_boundaries.py`). 그래서 `doc_for_file`·`request_doc` 이 읽은 파일을 주는 함수(`reads: Callable[[Doc], frozenset[str]]`)를 인자로 받고, 조립 지점(`server.py`)이 `BuildQueries.source_reads` 를 넘긴다. 기본값은 "아무것도 읽지 않음"이라 다른 호출자는 바뀌지 않는다.

### 4. 이력: 원고 목록이 뺀 파일을 뺀다

`BuildQueries.history_apart(doc)` 가 `doc.apart.mains` 가운데 화면 빌드가 읽지 않은 것을 경로로 준다. `mains` 가 비면 디스크를 읽지 않는다. 이 답은 `RevisionBuildQueries.history_apart` → `RevisionContext.history_apart` 로 변경 보기에 들어간다.

`revision_scope` 가 그 경로를 Git 경로 범위의 제외 항목(`:(exclude,literal)<경로>`)으로 더한다. 이력 목록, 커밋 diff, 두 커밋 사이 diff, 비교 PDF의 대상 검사가 모두 `revision_window` 하나를 읽으므로, 그 파일만 바꾼 커밋은 네 길 어디에서도 `commit_not_recent` 다. 이력 창 캐시의 키는 경로 범위라, 화면 빌드가 바뀌어 뺄 파일이 달라지면 새 창을 읽는다.

## 고르지 않은 대안

- **다른 문서만 읽는 파일도 뺀다.** 영문본만 읽는 절 파일을 국문본의 목록에서 빼려면 국문본의 측정이 영문본의 화면 빌드를 읽어야 한다. 측정 잠금을 쥔 채 다른 문서의 쪽 포인터와 `.fls` 캐시(그 문서의 잠금)를 잡게 되어 [build-sync.md](../../handbook/build-sync.md) §원고 변화 감지의 잠금 규칙에서 벗어난다. 국문본의 지문이 영문본의 빌드에 따라 달라져 내용이 같은 두 빌드의 `src_hash` 가 달라질 수 있고, 영문본이 쪽을 바꿀 때 국문본의 2초 캐시를 비울 길이 없다. 재현된 증상 셋은 메인 파일만으로 사라진다. 알려진 한계로 남긴다.
- **이력을 기동 때 고정한다.** 다른 메인 파일을 늘 이력에서 빼면, 그 파일을 `\input` 하는 문서가 그 커밋을 잃고 원고 목록과 어긋난다.
- **기록 파일이 없으면 읽지 않은 것으로 본다.** 다른 메인 파일을 `\input` 하면서 recorder를 끈 문서가 그 편집을 계속 놓친다.
- **빌드 루트가 다른 LaTeX 문서에도 적용한다.** 요구사항 5가 그 배치를 그대로 두라고 한다.
- **`doc` 을 요구하거나 새 필드를 둔다.** 에이전트 계약을 깨거나 늘린다.

## 범위

`src/limn/runtime/documents.py`, `src/limn/builds/artifacts.py`·`engine.py`·`queries.py`·`contracts.py`·`application.py`, `src/limn/revisions/core.py`·`service.py`·`application.py`, `src/limn/server.py` 와 그 시험. Handbook의 api.md·domain.md·build-sync.md, ADR-0065, CHANGELOG.

## 비범위

- 두 탭을 번역 짝으로 묶기, 탭을 바꿀 때 같은 자리로 가기.
- `pins.md` 의 새 줄, 새 API 필드·경로·상태 이름.
- 뷰어 화면의 모양과 조작.
- 한 문서만 읽는 절 파일을 다른 문서의 원고 목록에서 빼기(§고르지 않은 대안).
- 빌드 루트가 다른 LaTeX 문서 사이의 소유(안쪽 폴더의 장과 바깥 문서).
- 언어별로 따로 둔 `.bib` 의 소유. bibtex·biber가 읽는 파일은 `.fls` 에 없다.

## HARD-GATE 판정

[workflow.md](../../handbook/workflow.md) §기본 경로의 행동 계약과 [architecture.md](../../handbook/architecture.md) §멈춤 신호에 대어 본다.

| 항목 | 판정 | 근거 |
| --- | --- | --- |
| 파일만 준 요청의 마지막 규칙 | **해당 — 에이전트 계약** | `doc` 없는 `POST /api/pin` 이 고르는 문서가 바뀐다. 소유자가 문장을 승인했다. 필드·경로·상태 이름은 그대로다 |
| 원고 목록에서 다른 메인 파일 빼기 | **해당 없음** | `stale_build`·`src_mtime`·`src_hash`·`est` 의 뜻과 형식이 그대로이고, 값이 그 문서의 원고를 따르게 된다. 새 파일·필드·스레드·폴링 훑기가 없다 |
| 이력에서 다른 메인 파일 빼기 | **해당 없음** | 응답의 모양과 거절 사유가 그대로다. 그 문서의 것이 아닌 커밋이 목록에서 빠진다 |
| `runtime` → `builds` 의존 | **해당 없음** | 읽은 파일을 인자로 받는다. 경계 검사(`tools/check_boundaries.py`)가 그대로 통과한다 |
| 측정 잠금 규칙 | **해당 없음** | 한 문서의 측정은 그 문서의 `.fls` 만 읽는다. 다른 문서의 잠금을 잡는 대안은 고르지 않았다 |

계약 변경과 원고 목록·이력의 결정은 ADR 하나(`제안` → 머지 직전 `승인됨`)로 남긴다.

## 검증

- 실패 시험 먼저: 두 문서를 기동 경로(`serve_documents.make_docs`)로 만들고 핸들러로 요청하는 통합 시험이 증상 셋을 재현한다(`src/limn/documents/tests/test_latex_documents_sharing_a_folder.py`). 같은 파일이 함께 읽는 파일·새 파일·기록 파일 없는 빌드와, 다른 배치(옆 폴더, 안쪽 폴더, 그림 문서, 단일 문서)의 회귀를 지킨다.
- 규칙 단위: `apart_paths`·`ApartPaths`(`runtime/tests/test_apart_paths.py`), 원고 목록·지문·가짜 latexmk 빌드(`builds/tests/test_apart_sources.py`), `doc_for_file`·`request_doc`(`documents/tests/test_meta.py`).
- 바뀐 줄마다 변이를 넣어 시험이 실패하는지 본다.
- 실서버: 재현 원고의 사본으로 서버를 띄워 증상 셋과 `references.bib` 편집을 HTTP로 확인한다.
- [CLAUDE.md](../../../CLAUDE.md) §검증의 게이트 전체.
