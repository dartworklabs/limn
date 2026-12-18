# 한 폴더를 함께 쓰는 LaTeX 문서 가르기 — 구현 계획

> **에이전트 작업자에게:** 과제는 위에서 아래로 한다. 과제마다 실패하는 시험을 먼저 쓰고 실패를 본 뒤 구현한다. 단계는 체크박스(`- [ ]`)로 따라간다.

**목표:** 한 빌드 루트를 쓰는 LaTeX 문서 둘(국문본·영문본)에서, `doc` 없는 핀이 자기 문서에 붙고, 한 언어의 메인 파일 편집이 다른 언어를 '원고 수정됨'으로 만들지 않으며, 한 언어의 변경 보기에 다른 언어만 바꾼 커밋이 나오지 않는다.

**구조:** 소유 규칙 하나를 세 곳이 쓴다. 기동 때 `apart_paths` 가 빌드 루트가 같은 다른 LaTeX 문서의 메인 파일을 `ApartPaths.mains` 에 넣는다. 원고 목록(`builds/artifacts.py`)은 그 파일을 화면 빌드의 `.fls` 가 읽었다고 하지 않는 한 뺀다. 파일만 준 요청(`runtime/documents.py` 의 `doc_for_file`)과 이력(`revisions/core.py` 의 `revision_scope`)은 빌드 쪽의 답을 인자로 받는다. `runtime` 과 `revisions` 는 `builds` 의 구현을 부르지 않고, 조립 지점 `server.py` 가 잇는다.

**기술:** Python 3 표준 라이브러리, pytest/unittest, basedpyright, ruff.

**설계 문서:** `docs/superpowers/specs/2026-12-18-latex-documents-sharing-a-folder-design.md`. 결정 기록: `docs/adr/0065-latex-documents-sharing-a-build-root.md`(`제안`).

## 전체 제약

- 서버 런타임은 표준 라이브러리만 쓴다(`dependencies = []`).
- 바뀌는 계약은 파일만 준 요청의 마지막 규칙 하나다. 필드·경로·상태 이름·`pins.md` 형식·상태 폴더의 파일은 그대로다.
- `runtime` 은 `builds` 를 import하지 않는다(`tools/check_boundaries.py`). 읽은 파일은 함수 인자로 받는다.
- 측정 잠금을 쥔 채로는 그 문서 자신의 끝 잠금만 잡는다. 다른 문서의 쪽 포인터나 `.fls` 를 읽지 않는다.
- 폴링마다 도는 새 디렉토리 훑기, 캐시 없는 기록 파일 읽기를 더하지 않는다.
- 단일 문서, LaTeX 문서와 그림 문서, 빌드 루트가 다른 LaTeX 문서들의 동작은 그대로다. 회귀 시험으로 지킨다.
- 새 코드는 `Any` 를 쓰지 않는다. basedpyright 기준선은 줄기만 한다(`tools/check_types.py`).
- 뷰어의 모양과 조작을 바꾸지 않는다.
- 코드·주석·docstring·커밋 메시지는 영어, Handbook·ADR·설계 문서는 한국어(현재형, 날짜와 전후 수치 없음).
- 커밋은 모두 `git commit -s` 이고 메시지 끝에 `I agree to the Limn CLA (CLA.md).` 줄을 둔다.
- 시험과 문서에 실제 이름·이메일·홈 경로·호스트 이름을 넣지 않는다(`tests/architecture/`).

## 리뷰에서 볼 곳

- 빌드 직후의 `src_hash` 가 같은 원고를 질의 때 잰 지문과 같은가: 다른 메인 파일을 읽은 빌드, 읽지 않은 빌드, 기록 파일이 없는 빌드 셋 모두. → `CompileBesideAnotherMainFile::test_the_fingerprint_of_the_build_is_what_a_query_computes_over_the_same_tree`.
- 기록 파일이 없는 빌드가 다른 메인 파일의 편집을 놓치지 않는가. → `EditsOfOneLanguage::test_a_build_without_a_recorder_file_keeps_the_other_main_file`, `HistoryOfOneLanguage::test_a_build_without_a_recorder_file_keeps_the_whole_folder`.
- 다른 문서의 메인 파일을 `\input` 하는 문서가 그 편집과 커밋을 잃지 않는가. → `EditsOfOneLanguage::test_a_main_file_the_other_build_read_still_stales_it`, `HistoryOfOneLanguage::test_a_main_file_the_build_read_keeps_its_commits`.
- 빌드 루트가 다른 LaTeX 문서가 아무것도 빼지 않는가. → `OtherLatexDocuments::test_a_nested_latex_document_sets_nothing_apart`, `OtherLayouts::test_a_latex_document_inside_anothers_folder_is_still_part_of_the_outer_one`.
- 순위가 갈리는 배치에서 빌드에 묻지 않는가. → `Lookups::test_doc_for_file_asks_no_build_unless_latex_documents_are_level`.
- 이력의 네 길(목록, 커밋 diff, 두 커밋 사이 diff, 비교 PDF)이 같은 창을 읽는가. → `HistoryOfOneLanguage` 의 목록·diff·비교 PDF 거절 시험.

---

### 과제 1: 증상 셋을 재현하는 통합 시험

**파일:** 새 파일 `src/limn/documents/tests/test_latex_documents_sharing_a_folder.py`

- [x] 두 문서를 `serve_documents.make_docs` 로 만들고 핸들러로 요청하는 `Fixture` 를 쓴다. 빌드는 TeX 없이, 끝난 빌드가 남기는 쪽 폴더와 `.fls` 로 화면에 올린다.
- [x] `FileOnlyRequests`(증상 1), `EditsOfOneLanguage`(증상 2), `HistoryOfOneLanguage`(증상 3)를 쓴다. 함께 읽는 파일·새 파일·기록 파일 없는 빌드의 사례를 같이 둔다.
- [x] 구현 전에 돌려 증상 시험이 실패하는 것을 본다.

### 과제 2: 다른 LaTeX 문서의 메인 파일을 원고 목록에서 뺀다

**파일:** `src/limn/runtime/documents.py`, `src/limn/builds/artifacts.py`, `src/limn/builds/engine.py`, 시험 `src/limn/runtime/tests/test_apart_paths.py`·`src/limn/builds/tests/test_apart_sources.py`

- [x] `ApartPaths.mains` 와 `is_main` 을 더하고 `empty`·`covers` 가 그것을 센다.
- [x] `apart_paths` 가 빌드 루트가 같은 LaTeX 문서의 메인 파일을 `mains` 에 넣는다. 자기 메인 파일, 빌드 루트 밖, 빌드 루트가 다른 문서는 넣지 않는다.
- [x] `fls_inputs` 가 원고 확장자 전체를 고른다. `set_apart` 가 `mains` 의 파일을 확장자와 무관하게 뺀다.
- [x] 기록 파일이 없는 빌드는 다른 메인 파일을 읽은 것으로 본다(`unrecorded_inputs`, `build_inputs`). 빌드(`engine._compile`)가 같은 규칙으로 `src_hash` 와 기준 시각을 잡는다.
- [x] 가짜 latexmk 빌드 시험(`CompileBesideAnotherMainFile`)으로 빌드와 질의의 지문이 같은지 본다.

### 과제 3: 파일만 준 요청이 메인 파일과 읽은 파일로 고른다

**파일:** `src/limn/runtime/documents.py`, `src/limn/builds/queries.py`·`application.py`, `src/limn/server.py`, 시험 `src/limn/documents/tests/test_meta.py`

- [x] `doc_for_file` 이 최고 순위 문서를 모두 모으고, 둘 이상의 LaTeX 문서면 `_owner_among`(메인 파일 → 읽은 문서 → 첫 문서)으로 고른다. `request_doc` 이 `reads` 를 넘긴다.
- [x] `BuildQueries.source_reads` 와 `build_reads`(기록 파일이 없으면 빈 집합)를 더하고, `server.py` 가 `DocumentSelector` 에 잇는다.

### 과제 4: 이력에서 그 파일을 뺀다

**파일:** `src/limn/builds/queries.py`·`contracts.py`, `src/limn/revisions/core.py`·`service.py`·`application.py`, `src/limn/server.py`

- [x] `BuildQueries.history_apart` 와 `RevisionBuildQueries.history_apart` 를 더한다.
- [x] `revision_scope` 가 `apart` 를 Git 경로 범위의 제외 항목으로 더하고, `revision_window`·`revision_history`·`revision_diff`·`range_diff`·`range_ends`·`revision_spec` 이 그것을 넘긴다. `RevisionContext.history_apart` 의 기본값은 "없음"이다.

### 과제 5: 다른 배치의 회귀와 변이 검사

- [x] `OtherLayouts`(옆 폴더, 안쪽 폴더, 그림 문서와 보기 전용 PDF, 단일 문서)를 쓴다.
- [x] 바뀐 줄마다 변이를 하나씩 넣어 시험이 실패하는지 본다. 살아남는 변이가 있으면 시험을 더한다.

### 과제 6: Handbook, ADR, CHANGELOG

- [x] api.md §문서 매개변수 (`doc=`)와 변경 보기 행, domain.md §그림 문서와 §알려진 제약, build-sync.md §원고 변화 감지와 §위치 추정을 고친다.
- [x] ADR-0065(`제안`)와 `docs/adr/index.md` 의 행을 쓴다. 번호는 커밋 직전에 `origin/main` 에서 다시 확인한다.
- [x] CHANGELOG 맨 위 `## Unreleased` 에 적는다.

### 과제 7: 게이트와 실서버 확인

- [x] [CLAUDE.md](../../../CLAUDE.md) §검증의 명령을 한 번에 하나씩 모두 돌린다.
- [x] 재현 원고의 사본으로 서버를 띄워 증상 셋과 `references.bib` 편집을 HTTP로 확인하고, 띄운 서버를 내린다.

### 과제 8: 리뷰와 머지

- [ ] 마지막 커밋을 독립 리뷰에 건다.
- [ ] 소유자가 ADR-0065를 승인하면 상태를 `승인됨`으로 올리는 커밋을 마지막에 두고 PR을 연다.
