# HWP·Word 문서 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `.hwp`·`.hwpx`·`.docx`에 핀을 찍고, 에이전트가 핀이 가리키는 문단을 원본에서 고친다.

**Architecture:** 문단 번호가 줄 번호의 자리를 대신한다. 서버는 문단을 직접 읽고, 화면은 빌드가 외부 도구로 그린 뒤 Typst와 같은 줄 지도를 만든다. 원본은 서버 밖의 명령 `limn para`가 고친다.

**Tech Stack:** Python 표준 라이브러리, rhwp 0.9.3, LibreOffice Writer, Poppler, Docker

**Spec:** [설계서](../specs/2026-12-23-hwp-documents-design.md). 소유자가 실행 방식을 맡겨 이 세션에서 바로 구현했다.

## Global Constraints

- 서버 런타임 의존성은 없다. Python 3.10 이상, Linux와 macOS.
- 한도: 파일 256 MiB, 푼 본문 64 MiB, 문단 글 4 MiB, 문단 20만 개, 중첩 32단계. DTD는 거절한다.
- 서버는 원본을 고치지 않는다. 핀 파일은 `transact()`로만 쓴다.
- `pins.md`와 HTTP API는 더하기만 한다.
- 받은 실제 문서는 저장소에 넣지 않는다.

## Review Focus

- 저장 중이라 잘린 파일: 핀이 움직이지 않고, 파일이 온전해지면 다시 따라간다. (Task 3)
- 한 문단에 표와 글상자가 함께 달린 `.hwp`: 글상자가 앞 표의 칸에 들어가지 않는다. (Task 1)
- 워드 프로세서가 문서를 열고 있을 때 고치기: 거절하고 어느 표시 파일 때문인지 말한다. (Task 4)
- 두 명령이 동시에 고치기: 둘 다 남는다. (Task 4)
- 쪽이 모두 앞 빌드와 같은 재빌드: PDF를 다시 만들지 않고 성공한다. (Task 2)

### Task 1: 문단 읽기

**Files:** `src/limn/platform/{paragraph_parts,paragraphs,ole,hwp_text,hwpx_text,docx_text,xml_paragraphs,zip_parts}.py`, test `src/limn/platform/tests/test_paragraphs.py`

**Interfaces:** Produces `read_paragraphs(name: str, raw: bytes) -> list[Paragraph]`, `paragraph_lines(path: Path, raw: bytes) -> list[str]`, `holds_paragraphs(path) -> bool`, `Unreadable`

- [x] 같은 개요를 세 형식으로 쓴 작은 파일에서 글과 자리가 같음을 시험한다
- [x] 잘린 파일, 순환하는 사슬, 압축 폭탄, 깊은 중첩을 생성해 값을 주거나 `Unreadable`을 내는지 시험한다
- [x] 구현하고 실제 문서 세 개로 대조한다

### Task 2: 그리기와 지도

**Files:** `src/limn/builds/{office_rules,office_parse,office_container_service,office_build_service,compiler_run}.py`, `src/limn/builds/office_image/`, `src/limn/platform/docx_marking.py`, tests `src/limn/builds/tests/test_office_{map,build,container}.py`

**Interfaces:** Consumes Task 1. Produces `draw_office(kind, name, home, out, root, seconds) -> CompilerRun`, `start_office(served, state)`, `set_up_office() -> str | None`

- [x] 배치 정보와 색 있는 글을 지도로 바꾸는 시험을 쓰고 구현한다
- [x] 도구 고르기의 모든 조합과 컨테이너 인자를 시험한다
- [x] 실제 이미지에서 세 형식을 그려 표 칸, 글상자, 각주의 문단을 찾는지 시험한다

### Task 3: 핀, `pins.md`, 뷰어

**Files:** `src/limn/runtime/documents.py`, `src/limn/administration/serve_documents.py`, `src/limn/administration/instance_{documents,lifecycle}.sh`, `src/limn/pins/**`, `src/limn/viewer/js/**`, tests `src/limn/pins/tests/test_paragraph_documents.py`, `src/limn/viewer/tests/test_paragraph_documents_browser.py`

**Interfaces:** Produces `Doc.numbers_paragraphs`, `Doc.has_line_map`, `PARAGRAPH_KINDS`

- [x] 핀이 문단을 따라가는지, 제안 수정과 `pins.md` 문구를 시험하고 구현한다
- [x] 뷰어가 "문단"이라고 적고 변경사항 탭을 숨기는지 시험하고 구현한다
- [x] 네 기기군의 전후 화면을 만든다

### Task 4: `limn para`

**Files:** `src/limn/paragraph_edit/`, `src/limn/cli.py`, tests `src/limn/paragraph_edit/tests/`

**Interfaces:** Consumes Task 1과 `Ole.rewritten(changed) -> bytes`. Produces `edited(name, raw, edit) -> tuple[bytes, ParagraphNumber] | Refusal`, `change_file(path, edit) -> Outcome`, `cmd_para(argv, set_up) -> int`

- [x] 아무 문단이나 고쳐도 다른 문단의 글과 바이트가 같다는 성질을 시험하고 구현한다
- [x] 열린 파일, 도중에 바뀐 파일, 동시에 도는 두 명령을 시험하고 구현한다
- [x] 고친 문서를 실제 도구로 그려 새 글이 화면에 나오는지 시험한다

### Task 5: CI와 문서

**Files:** `.github/workflows/ci.yml`, `docs/handbook/`, `docs/adr/0090-office-documents.md`, `skills/limn/`, `README.md`, `README.ko.md`

- [x] `office-container` 작업을 더하고 `verified`가 기다리게 한다
- [x] Handbook, 에이전트 스킬, README 두 벌을 고친다
- [ ] 소유자가 화면 비교를 보고, 고친 파일을 한글과 Word에서 열어 본 뒤 머지한다
