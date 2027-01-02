# 시스템 아키텍처 — 청사진과 불변식

이 topic은 Limn의 청사진, 현재 구조, 채택한 설계 축, 불변식, 멈춤 신호를 설명한다. 코드를 놓을 자리를 고르거나 의존성·저장·보안 경계를 건드리기 전에 읽는다. 구조 단위·불변식·채택값이 바뀌면 이 파일을 고친다.

## Typst 도구 경계

[ADR-0068](../adr/0068-typst-documents.md)에 따라 Typst 원고만 별도로 설치한 `limn-typst`를 실행한다. 서버의 Python 런타임은 표준 라이브러리만 쓴다. 도구 경로는 운영자 PATH로 정하며 셸이나 원고가 지정한 명령을 실행하지 않는다. 빌드가 복사한 파일만 Typst의 가상 프로젝트에 등록한다. 도구의 출력은 [빌드 검사](build-sync.md#typst-빌드)를 통과해야 한다. 파일 제한은 프로세스 격리를 대신하지 않으므로 신뢰하는 원고만 등록한다.

## TeX 도구 경계

LaTeX 도구는 PATH에서 이름으로 찾는다. PATH에 `latexmk`가 없고 Docker가 있으면 빌드 기능의 `start_tex`가 같은 이름의 명령을 PATH 앞에 두어 컨테이너로 넘긴다([ADR-0082](../adr/0082-tex-container.md) D1·D5). 엔진과 핀 코드는 도구가 어디서 도는지 묻지 않는다. Docker는 선택 사항이고 서버의 Python 런타임은 표준 라이브러리만 쓴다. 상세는 [build-sync.md](build-sync.md) §컨테이너의 TeX다.

## HWP·Word 도구 경계

HWP와 Word의 문단은 서버가 표준 라이브러리로 읽고, 화면은 외부 도구가 그린다. 도구는 PATH에서 찾고 없으면 Limn의 이미지로 만든 컨테이너를 쓴다([build-sync.md](build-sync.md#hwpword-문서)). 원본을 고치는 코드는 `paragraph_edit/`에 있고 `limn para` 명령만 부른다. 서버의 기능은 이 패키지를 import하지 않으므로 불변식 5가 그대로 지켜진다.

## 한눈에 보는 흐름

```text
[브라우저 뷰어] ──(1) 클릭 좌표(x, y, 쪽)──> [서버: SyncTeX 역변환]
                                                   │
   ┌───────────────────────────────────────────────┘
   ├─(2) 역변환 두 경로를 경쟁시킨 뒤 범위 사다리(드래그 줄·문단·환경)를 계산 → 스니펫
   ├─(3) 사용자가 메모를 붙여 핀으로 저장 → <state_dir>/pins.jsonl (잠금 + 원자적 교체)
   └─(4) <state_dir>/pins.md 재생성 — 에이전트가 읽는 단 하나의 파일
```

빌드를 원본 체크아웃이 아니라 rsync 사본에서 하는 이유는 동시에 편집 중인 원고를 빌드가 중간 상태로 붙잡지 않게 하려는 것이다. 빌드 사본 경로를 원본 경로로 되돌리는 일(`build_dir → manuscript_dir`)은 서버가 안에서 처리한다. 그래서 에이전트는 언제나 원본 경로만 받는다.

상태 디렉터리를 옮기거나 복제해서 SyncTeX가 옛 빌드 경로를 가리키는 경우도 있다. 이때는 경로 꼬리가 원고 트리 안의 파일과 맞을 때만 경로를 고쳐 쓴다. 원고 체크아웃을 옮겨 핀에 저장된 절대 경로가 낡은 경우도 같은 규칙에 원고 폴더 기준 상대 경로 `file_rel` 을 더해 읽을 때 찾는다([api.md](api.md) §핀 파일의 위치). 원고 트리 밖의 파일은 절대 읽지 않는다. 예외는 하나다. 띄우는 문서마다 그 문서를 담은 저장소 뿌리의 문서 담당 선언 `.limn/claims.json` 은 원고 폴더 밖일 수 있어, 고정된 이름 그 하나만 같은 no-follow 걷기와 제한 읽기(`platform/files.py`의 `read_file_bounded`)로 읽고 링크는 따라가지 않는다([api.md](api.md) §문서 담당 선언, [ADR-0058](../adr/0058-document-claims.md)). 원고 읽기는 `platform/files.py`의 검사 생성자가 발급하는 `ManuscriptFile`을 통해서만 수행한다. 읽을 때 파일 디스크립터 기준으로 각 디렉터리와 파일을 no-follow로 열어 검사 뒤 심볼릭 링크 교체도 거부한다. 다른 저장소가 쓰는 작은 생산자 파일(문서의 판정 낱말 파일)과 브라우저가 그리는 문서의 원문(`GET /api/source`, 1 MiB)은 같은 핸들의 제한 읽기(`read_bounded`)로 읽는다. 연 서술자의 크기를 먼저 보고 한도를 넘으면 읽지 않으며, 읽어도 한도 + 1바이트에서 멈춰 읽는 동안 커진 파일도 그 이상 들이지 않는다. 저장·응답에 쓰는 경로 문자열과 파일을 읽을 권한은 별개다. 원고 트리는 `--manuscript` 아래에서 점으로 시작하는 이름(`.git`·`.env` 등) 아래와, 원고 안에 둔 상태 폴더 아래를 뺀 곳이고, 규칙은 `limn/platform/files.py`의 `tree_part` 하나다. 역변환·범위 사다리·줄 맞춤의 규칙은 [domain.md](domain.md)에 있다.

트리 규칙은 경로를 판정할 때마다 원고 뿌리, 상태 폴더, 그 경로의 심볼릭 링크를 푼다. 여러 경로를 한 계산에서 판정하는 호출자는 뿌리와 상태 폴더를 한 번만 풀어(`tree_bounds`) 같은 규칙에 넘긴다(`part_within`·`file_within`). 규칙의 사본을 따로 두지 않으며 `tree_part`·`file_in_tree`도 이 둘을 거친다. 상태 폴더 안인지는 경로의 글자가 아니라 그 경로가 지나는 폴더 자체(장치 번호와 inode)로 가린다(`state_in_tree`). macOS처럼 한 폴더를 대소문자나 한글·악센트 조합이 다른 이름으로도 여는 디스크에서, 이름만 견주면 다른 표기가 규칙을 지나가기 때문이다. 그 폴더가 무엇인지 운영체제가 답하지 않으면 안에 있는 것으로 보고 거절한다. 점으로 시작하는 이름인지는 일부 디스크(HFS+)가 이름을 견줄 때 빼는 보이지 않는 글자를 걷고 본다. 핀 목록, `pins.md` 렌더, 재동기화, 유지 실행은 핀마다 그 파일이 지금 어디 있는지 묻는다. 그 판정은 저장된 `file`·`file_rel`과 핀 문서의 빌드 폴더가 같으면 같으므로, 한 계산 안에서는 한 번만 판정하고 기억한다(`pins/location/lookup.py`의 `Locations`, 조립은 `pins/runtime.py`의 `PinPlaces`). 판정 비용이 핀 수가 아니라 파일 수를 따르게 하기 위해서다. 기억의 수명은 계산 하나다. 목록 한 번, 렌더 한 번, 재동기화 한 번이 각자 새 값을 만들고 끝나면 버린다. 요청 사이에 남기면 그 뒤 링크로 바뀐 파일이나 폴더를 옛 판정으로 답하게 되므로 남기지 않는다. 기억하는 것은 위치이지 읽을 권한이 아니다. 위치를 기억한 뒤에도 내용은 `ManuscriptFile`이 읽을 때마다 no-follow로 열고 그 시점의 트리 규칙으로 다시 본다. `TreeBounds`도 `ManuscriptFile`처럼 `platform/files.py`의 생성 함수만 만든다.

## 현재 구조

Limn은 하나의 `dartwork-limn` 배포 안에서 기능 소유권으로 나눈다. `src/limn/` 바로 아래에는 기능 패키지와 경계 패키지가 있고, Python 파일은 버전 선언과 CLI·서버 진입점만 둔다. 핀의 모델·저장·렌더·위치 계산·요청 처리는 모두 하나의 `pins/`가 소유한다. `features/`나 별도의 공통 핀 패키지를 두지 않는다. 여러 기능에서 읽는다는 이유로 코드를 공용으로 빼지 않고, 소유 기능이 답하는 조회를 조립 지점에서 주입받는다.

| 소유권 | 경로 | 함께 바뀌는 것 |
| --- | --- | --- |
| 핀 | `pins/` | 모델·레코드·스레드 규칙, `store.py`의 트랜잭션과 읽기 전용 발급이 쓰는 줄 기억(`KeptLines`·`PinLines`), `context.py`의 실행 협력자, `revision.py`의 비교용 핀 사실. `application.py`와 `runtime.py`가 조회 계약·실행 협력자·경로를 조립한다. `needs.py`는 주입받는 빌드 조회와 그 답에서 읽는 멤버를 Protocol로, 문서 조회의 판정 낱말 조회를 타입으로 선언하고, `notice.py`는 핀이 내보내는 알림 값 `PinNotice`를 소유한다. 만들기·편집은 `editing/`, 처리 중 표시는 `claims/`, 전이는 `lifecycle/`, 삭제·복원은 `trash/`, 조회·Markdown은 `listing/`, 원문·PDF 위치 계산은 `location/`, 번역 짝의 맞춤·연결 상태·짝 자리는 `pairing/` |
| 빌드 | `builds/` | 결과 값(`values.py`), 화면 빌드의 쪽 폴더·표식·상태(`document_store.py`), 이력(`build_history_store.py`), 원고 파일 목록·지문·수정 시각(`source_list_queries.py`·`source_scan_queries.py`·`source_mtime_store.py`), 오래된 PDF의 판정(`freshness_queries.py`), 화면 빌드의 쪽 기억 `PageFolderCache`(`page_folder_store.py`), 요청 시점의 파일·쪽 사실(`document_facts.py`), 컴파일(LaTeX는 `latex_build.py`, 줄 지도를 쓰는 컴파일러는 `mapped_build.py`)·쪽 그리기와 게시(`page_drawing_service.py`·`page_publication_service.py`)·화면의 쪽이 원고와 맞는지의 판정(`page_validity.py`)·재빌드·PDF 감시·원고 감시·그림 지도 파싱(`figure_map.py`)·PDF/지도 가져오기(`figure.py`)와 응답 |
| 협업 | `collaboration/` | 사람 후보·실제 변경 기록 연결, `events.jsonl`, 멘션 알림·폴링. 핀의 태그·차례 규칙은 핀 소유권에 남고 조립 지점이 주입하는 값·동작으로 받는다. 받는 알림의 필드는 `contracts.py`의 `Notice` Protocol로 선언한다 |
| 문서 조회 | `documents/` | 문서 탭·meta·목차 응답과 파싱, 문서 옆 판정 낱말 파일의 읽기·파싱과 응답 필드(`verdicts.py`). 브라우저가 그리는 문서의 원문 읽기(`source.py`, `GET /api/source`)와 그 문서가 보이는 원고 트리의 그림 읽기(`assets.py`, `GET /api/asset`: 경로 규칙·형식 시그니처·바이트와 화소 한도·응답 정책, 보낸 그림의 내용 태그를 파일 정체로 기억하는 실행별 표 `AssetTags`). `needs.py`는 주입받는 핀 수 조회·빌드 사실 조회와 그 답에서 읽는 멤버를 Protocol로 선언한다. 실행별 문서 자원은 `runtime/documents.py`가 소유한다 |
| 비교 | `revisions/` | Git 이력·원고 diff·격리 비교 PDF·작업 캐시와 응답. `pathspec_service.py`가 문서의 저장소와 이력에 드는 파일(점 이름과 상태 폴더 제외)을, `window_service.py`가 이력 창과 HEAD별 기억을, `history_parse.py`가 이력 행을, `history_access_service.py`가 이력 창 밖의 병합과 범위의 옛 쪽을 읽어도 되는지의 판정을, `range_service.py`가 범위의 두 끝을, `close_ref_service.py`가 닫힘 참조가 가리키는 커밋 찾기를, `git_service.py`가 시간과 크기를 제한한 Git·도구 실행을 소유한다. `source_diff.py`가 소스 diff 답을, `paragraph_compare.py`가 HWP·Word 문서의 문단 비교를, `source_service.py`가 브라우저가 그리는 문서의 두 쪽을, `comparison.py`가 비교 PDF 하나의 정체와 한도·결과를, `comparison_spec.py`가 요청이 가리키는 비교의 검사와 결정을, `commit_scope.py`가 커밋을 읽어 핀의 범위를 정하기를, `context.py`가 요청이 받는 자원과 주입된 답을, `refusal_values.py`가 답할 수 없는 까닭의 타입을 소유한다. `scope.py`가 diff 파싱·핀 범위 귀속·범위 패치와 사본 쓰기 계획을, `macros.py`가 latexdiff에 글 명령으로 넘길 원고 정의 명령의 판정을, `listing_parse.py`가 글을 쓴 그대로 찍는 환경과 줄 안 목록의 판정을, `array_parse.py`가 수식 안 배열 환경의 판정을, `unmarked_parse.py`가 latexdiff 출력에서 강조 없이 바뀐 명령·환경 찾기를, `side_service.py`가 커밋 한쪽의 파일 읽기를, `paragraph_service.py`가 그 파일의 문단 읽기(HWP·Word)를 소유한다. `needs.py`는 주입받는 핀 조회와 그 답에서 읽는 필드를 Protocol로 선언한다 |
| 동기화 | `sync/` | 원격 main 감시·fast-forward·문서별 재빌드 선택 |
| 관리 | `administration/` | 토큰·멤버 명령, 명령 도움말(`command_help_parse.py`), 예제 실행(`demo_service.py`), 핀 기다리기(`wait_{rules,answer_parse,service}.py`), 열기 전 확인(`doctor_{values,rules,scan_service,state_service,answer_parse,service,command_service,application}.py`. 메인 `.tex`을 알아보는 규칙은 `main_file_service.py`를 서버 기동과 함께 쓴다), 스킬 꺼내기(`skill_service.py`. 원본은 저장소의 `skills/limn/` 하나(`SKILL.md`와 `references/`)이고, `skill/`은 옛 경로를 읽는 설정과 링크를 위해 그 파일들로 가는 심볼릭 링크만 둔다. 휠을 만들 때 `administration/skill/`로 담는다)와 설치한 스킬을 서버의 판으로 맞추기(`skill_refresh_service.py`. 펴낸 글의 목록은 `skill_editions.txt`), 문서 실행 인자, 이관, 인스턴스 셸과 `systemd/` 템플릿, 저장소의 문서 담당 선언을 읽고 판단하는 `document_claims_{rules,parse,service}.py`(서버 기동과 인스턴스 셸이 함께 쓴다), 운영자가 아닌 계정의 테일넷 항목을 열고 내리는 도우미(`tailnet_helper_service.py`. 관리자가 root 소유로 따로 설치한다) |
| 홈 | `home/` | 여러 논문을 한 주소에서 여는 서버. 주소와 명단(`front_http.py`·`access_application.py`·`peer_service.py`), 논문으로 넘기기(`target_parse.py`·`forward_service.py`), 논문 서버의 수명(`launch_service.py`·`supervisor_service.py`), 에이전트 허용(`grants_*.py`·`setup_answer.py`), 목록 파일과 상태(`papers_*.py`·`rules.py`), 저장소 받기(`github_*.py`·`clone_service.py`·`credential_run.py`·`catalogue_service.py`·`adding_service.py`), 백업·되살리기·가져오기(`backup_service.py`·`restore_service.py`·`moving_service.py`·`old_doors_application.py`), 이 컴퓨터의 명령(`control_*.py`·`command_application.py`), 화면(`page/`). MCP의 답은 진입점이 연결 기능에서 건넨다. 빌드와 핀을 모르고 논문 서버는 하위 프로세스로만 다룬다([home.md](home.md)) |
| 홈 연결 | `connect/` | 사용자 컴퓨터에서 도는 `limn connect`와 `limn mcp`, 그리고 같은 도구를 홈의 `/mcp`로 내는 `served_message`. 주소·원격·홈의 답을 읽는 파서(`address_parse.py`·`remote_parse.py`·`home_answer_parse.py`·`pin_answer_parse.py`), 작업 폴더가 어느 논문인지의 판단(`paper_rules.py`), 홈마다의 토큰 파일(`links_store.py`), 홈에 보내는 요청(`home_call_service.py`), 홈의 판에 맞는 스킬(`newer_skill_service.py`), MCP의 메시지·도구·실행(`mcp_parse.py`·`tools_parse.py`·`pin_calls_service.py`·`mcp_reply_service.py`, 표준 입출력은 `mcp_service.py`, HTTP는 `served_service.py`), 에이전트가 읽는 글(`guide/`). 스킬 설치와 설정 폴더는 `cli.py`가 관리 기능의 것을 건넨다([instances.md](instances.md) §홈에 연결하기) |
| 문단 고치기 | `paragraph_edit/` | `limn para` 명령: HWP·Word 문서의 문단 하나를 바꾸는 바이트 수정(`hwp_edit_parse.py`·`xml_edit_parse.py`), 결과 대조(`document_edit_service.py`), 백업·잠금·교체(`edit_service.py`). `cli.py`만 부르고 서버의 기능은 쓰지 않는다 |
| 뷰어 | `viewer/` | HTML·CSS, TypeScript로 쓴 ES 모듈(`js/<기능>/*.ts`와 `js/main.ts`)과 그것을 지은 스크립트(`dist/viewer.js`, `tools/build_viewer.mjs`가 짓고 저장소가 둔다), `ui_en.json`, 마크·브랜드 파일(`brand/`), 페이지 조립과 제공 경로. Markdown 문서를 그리는 화면(`js/markdown/view.ts`)과 그 파싱 worker(`md-parse.mjs`, `GET /md-parse.mjs`), 텍스트 문서를 줄 그대로 보이는 화면(`js/text/view.ts`), 모든 문서의 원문·제안 글에서 숨은 문자를 표시하는 조각(`js/platform/hidden-chars.ts`)도 여기 있다 |
| 실행 자원 | `runtime/` | 시작 규칙·인자·얼린 설정, 실행별 문서와 잠금, 상태 파일의 고정 위치(`paths.py`), `resources.py`의 자원 수명과 감시 스레드 정리 |
| 보안 | `security/` | 신원·Host/Origin·역할·권한 발급, 사람 사실, 인증 안내, 감사 파일 |
| 기능 독립 장치 | `platform/` | 원자적 파일 교체·검사된 원고 핸들과 그 제한 읽기, 파일을 열지 않는 정체 stat(`files.py`), Git 프로세스(`git.py`), 명령이 서버에 보내는 요청 하나(`server_call.py`), 토큰 파일의 검사된 읽기(`private_token.py`), JSON 숫자 판정(`values.py`), SyncTeX 파일의 입력 이름·쪽이 나간 줄 읽기(`synctex.py`)와 쪽 묶음 조각(`synctex_pieces.py`), 쪽의 낱말이 온 원고 줄(`traced_pages.py`·`printed_lines.py`. 노드는 `synctex_record.py`·`page_nodes.py`·`turned_boxes.py`·`word_spots.py`, LaTeX 원문은 `tex_order.py`·`tex_code.py`·`tex_macros.py`·`tex_meanings.py`·`tex_reader.py`·`tex_words.py`, 맞춤은 `read_windows.py`·`word_laying.py`·`unspaced_words.py`·`word_matches.py`·`kept_texts.py`·`copied_files.py`. [domain.md](domain.md) §쪽의 기록에서 줄을 찾는다), HWP·Word 파일의 문단 읽기(`paragraphs.py`와 형식별 파서), 두 줄 목록의 비교(`line_diff.py`), 어느 문자로 쓴 줄이든 그 낱말(`script_words.py`), 제한된 텍스트와 자유 글 별칭 `FreeText`, TeX 파일의 바이트를 글로 읽기(`text.py`·`east_asian_text.py`), `match`의 마지막 팔 `assert_never`(`never.py`) |
| HTTP 전송 | `web/` | 처리기·요청 파서·응답과 경로 등록 계약. `WebApplication`은 요청 경계의 구체 협력자만 묶으며 기능 서비스와 오류 표를 소유하지 않는다 |
| 조립·진입점 | `server.py`, `home_server.py`, `cli.py`, `__main__.py` | 자원 생성과 기능 연결·명령 전달. 서버는 기능별 조립 결과를 연결하고 시작·리스닝·종료 순서를 정한다 |

각 기능의 테스트는 같은 패키지의 `tests/`에 있다. 루트 `tests/`에는 여러 기능을 관통하는 계약·아키텍처 검사와 공용 테스트 도우미·고정 입력만 둔다. 경로별 변경 trigger는 [index.md](index.md) §파일 지도에 있다.

나란히 보기의 옆 칸은 읽기 전용이다. PDF 쪽은 이미지로 열고, 비어 있지 않은 검색어가 들어오면 기존 `GET /pdf`에서 해당 문서의 화면 빌드를 읽는다. 옆 칸을 열 때의 전송량을 줄이고, 각 칸의 검색어·결과·읽는 자리를 독립적으로 유지하기 위해서다. 결과는 질의를 시작한 칸의 문서·빌드에만 표시한다. [ADR-0066](../adr/0066-side-by-side-read-only-pane.md) D1, [ADR-0077](../adr/0077-split-pdf-search.md) D1·D2.

## 의존 방향

의존 방향은 폴더 깊이가 아니라 실제 import 그래프로 정한다. 기능은 다른 기능을 import하지 않는다. 공개한 이름이든 내부 모듈이든, 모듈 맨 위든 `TYPE_CHECKING` 아래나 함수 안이든 같다. 다른 기능의 사실이 필요한 기능은 받을 모양을 자기 안에 선언한다. 구조를 가진 값은 읽을 멤버만 담은 읽기 전용 Protocol로 `needs.py`에 두고(협업이 받는 알림은 `contracts.py`), 평범한 값만 받는 조회는 조립 함수의 인자 타입이 선언이다. 값을 내보내는 기능은 그 값을 스스로 소유한다. 조립 지점(`server.py`·`cli.py`)만 기능의 표면을 import해서 공급자를 주입한다. 공급자가 넘기는 값이 소비자의 선언을 충족하는지는 `server.py`와 조립 모듈을 검사하는 basedpyright가 확인한다. 핀의 여섯 동작 폴더는 서로 다른 공용 도메인을 가진 별도 슬라이스가 아니라 하나의 핀 소유권 안의 동작 묶음이다.

```text
server.py / home_server.py / cli.py   실행 자원 생성·기능 조립
        │
        ▼
기능 패키지                       서로 import하지 않고 주입받은 값·동작만 사용
        │
        ▼
runtime/ · security/ · platform/ · web/   기능 구현을 import하지 않는 경계
```

- 기능의 표면은 `__init__.py`의 `__all__`로 선언한다. `__all__`에는 진입점이 import하는 이름(조립 함수와 그 결과 타입, 조립에 필요한 자원 타입, CLI 명령)과 `tools/check_boundaries.py`의 `TEST_EXPORTS`에 사유와 함께 적은 이름만 둔다. `TEST_EXPORTS`의 이름은 다른 슬라이스의 테스트가 공급자의 실제 값을 만들어 넘길 때 쓴다. 조회 계약의 타입과 저장소·파서·렌더·라우트 구현은 정의된 모듈에 남고 프로덕션 코드에서는 같은 기능 안에서만 import한다. 요청한 export만 지연 로드하므로 이름 하나를 가져오는 일이 HTTP나 실행 자원을 초기화하지 않는다. 소유 기능 안에서는 내부 모듈을 직접 import할 수 있다.
- `tools/check_boundaries.py`가 이 규칙을 모든 기능에 집행한다. 기능 모듈이 다른 기능의 것을 import하면 공개한 이름이어도 실패한다. 진입점은 `ENTRYPOINT_IMPORTS`에 적은 이름만 기능 패키지에서 import하고, 진입점을 import하는 것은 진입점뿐이다. `__all__`의 이름마다 승인된 진입점 import나 `TEST_EXPORTS` 항목이 있어야 하고, 쓰이지 않는 승인도 실패하므로 두 목록은 실제 import와 같다. 경계 코드가 기능에 닿는 경로는 공용 모듈 여러 개와 패키지 초기화를 거친 것까지 계산한다([verification.md](verification.md) §10).
- 핀 모델·레코드·스레드·전이 규칙, 위치 계산과 순수 렌더는 I/O·HTTP를 import하지 않는다. 같은 `pins/` 안의 `store.py`·서비스·HTTP 어댑터는 부수효과를 담당한다. 패키지 전체를 순수 도메인이라고 부르지 않는다.
- 슬라이스 안의 계층도 폴더가 아니라 의존 규칙이다. 모듈의 역할(판단·모델·선언·파싱·HTTP·셸·저장·조립·표면과 경계 패키지)은 경로와 파일 이름이 정하고, `tools/check_fitness.py`가 역할마다 import해도 되는 역할, I/O, `isinstance`, `limn.web`, 판단·모델 서명의 원시 타입을 집행한다. 이름이 역할을 말하지 않는 모듈은 위반이며, 지금 있는 위반은 슬라이스별 기준선에 두고 줄여 간다([code-style-roadmap.md](code-style-roadmap.md) §R11, [verification.md](verification.md) §11). 출처: [ADR-0041](../adr/0041-strict-backend-fitness-gates.md) D5.
- `runtime/documents.py`의 문서는 실행별 경로·잠금·상태를 가진다. 문서의 표시 경로(`Doc.rel_path`: 응답의 `path`, `pins.md` 머리말의 문서 경로, 보기 전용 PDF의 pick 응답 `pdf`)는 문서를 만들 때 한 번 푼 경로에서 나오고 요청마다 링크를 풀지 않는다. 가벼운 폴링이 문서마다 이 값을 싣기 때문이다. 기동 뒤 주 파일이나 그 위 폴더를 다른 곳을 가리키는 링크로 바꾸면 재시작할 때까지 기동 때의 경로가 보인다. 변경 보기가 문서의 파일을 이름 붙이는 규칙과 같고, 표시 값일 뿐 읽을 권한은 읽는 자리에서 따로 판정한다. 출처: [ADR-0052](../adr/0052-page-folder-memory-and-display-path.md) D7. 빌드 산출물을 읽는 `DocumentFacts`는 `builds/document_facts.py`에 있고, 실행 설정은 기능 구현을 import하지 않는다.
- 빌드 실패 문구는 `builds/answer.py`, 비교·핀 범위 실패 문구는 `revisions/answer.py`가 소유한다. 공통 HTTP 오류 모듈은 이 기능들을 import하지 않는다.
- 기능 서비스는 실행별 협력자·설정·문서를 인자로 받는다. 서버의 현재 문서·잠금·시계를 전역으로 읽지 않는다. `PinContext`는 저장·시계·알림·감사 협력자를 묶고 `PinStore.transact()`가 쓰기 순서를 집행한다.
- 예상된 거절은 결과 값으로 전달하고 기능의 HTTP 입구가 상태 코드로 바꾼다. 신원·권한 실패와 요청 크기 초과는 `HTTPError`로 처리기에서 즉시 거부한다.
- `RuntimeResources`는 실행별 잠금·캐시·감시 스레드를 소유한다. 그림 지도의 파싱(`figure_maps`), 핀 줄의 파싱(`pin_lines`), 화면 빌드의 쪽(`page_folders`), 핀이 맞춘 원고 판의 줄(`pin_copies`)이 그 캐시이고 모두 메모리에만 있다([domain.md](domain.md) §줄 번호 재동기화 (`anchor`)). `pin_copies` 는 쓰기 경로(동기화)만 채운다. 기능 자원의 구체 타입은 조립 지점에서 연결하므로 실행 경계가 기능을 import하지 않는다. 서버 두 벌의 상태는 서로 공유하지 않는다. 감시 스레드는 넷까지다. 핀 유지와 원고 감시는 실행마다 늘 있고, 파일 문서 감시는 `--doc`가 있을 때, 원격 감시는 `--git-pull`일 때 있다. 모두 기동이 시작하고 실행의 종료 이벤트로 멈춘다. 상태 폴더의 배타 잠금(`.serve.lock`, `platform/files.py` 의 `hold_exclusively`)도 실행이 쥐고(`folder_holds`), 종료 때 그 실행이 폴더를 더 쓸 수 없을 때만 푼다. 등록한 스레드가 모두 끝났고, 쓰는 쪽이 쓰는 동안 쥐는 잠금을 정해진 시간 안에 모두 잡았을 때다. 잡는 순서는 쓰는 쪽과 같다. 문서마다 빌드 잠금, `builds.json` 잠금, `holds.json` 잠금(`Doc.write_fences`)이 먼저이고, 그다음이 핀 잠금(`pin_lock`), 이벤트 잠금(`events_lock`)이다. 문서의 잠금은 기동이 문서를 정한 직후, 빌드를 하나도 시작하기 전에 `write_fences` 에 넣는다. 그래서 뒤 문서의 준비가 실패해 기동이 정리될 때도 앞 문서의 빌드가 끝나기 전에는 폴더를 놓지 않는다. 잡은 잠금은 놓지 않으므로, 멈춘 실행은 아직 돌던 요청 스레드에서도 이 잠금들이 지키는 파일(문서의 빌드 산출물과 이력, `holds.json`, 핀 파일과 휴지통, `events.jsonl`)을 더 쓰지 못한다. 수정본 작업과 사람·접근 파일은 프로세스를 넘는 파일 잠금으로 따로 지키므로 이 울타리에 넣지 않는다. 남은 스레드가 있거나 잠금을 제때 잡지 못하면 잡은 잠금을 돌려주고 폴더 잠금을 쥔 채 둔다. 그 잠금은 프로세스가 끝날 때 커널이 푼다. 한 상태 폴더를 두 서버가 쓰지 않게 하기 위해서다([operations.md](operations.md) §상태 파일 배치). `Doc`은 원고 수정 시각의 기억이 놓이는 자리(기억 칸과 그 잠금, 세대, 요약이 물은 시각, 감시가 잰 시각, 측정 잠금, 그것들을 재는 시계 한 쌍)를 주고, 그 규칙은 빌드가 소유한다([build-sync.md](build-sync.md) §원고 변화 감지). 시작 도중 실패하면 그 실행에서 시작한 감시만 정리한다. 소켓 닫기가 실패해도 감시 스레드를 정리하고 최초 오류를 보존한다.

선택형 TCP 입장 상한은 HTTP 전송인 `web/connection_policy.py`·`web/connections.py`가 소유한다. `runtime/args.py`·`config.py`는 양의 수치 또는 생략(`None`)만 전달하고, `server.listen()`이 기존 `Server`·`Server6` 또는 bounded listener를 고른다. 생략 경로의 admission과 thread 시작 실패 동작은 그대로다. 인증이나 기능별 quota와 분리하는 이유는 연결이 신원 판단 전에 생기고 프록시의 연결 하나에 여러 사람의 요청이 실리기 때문이다. 출처: [ADR-0016 D1–D3](../adr/0016-optional-connection-admission.md#d1-생략하면-기존-동작인-명시적-선택).

bounded listener는 worker 생성 전에 리스너별 불투명 owner와 재사용하지 않는 generation의 lease를 예약한다. pending·active·idle keep-alive를 함께 세고 물리적 소켓 정리가 확인된 뒤 정확히 한 번 반환한다. 오래되거나 다른 listener의 token은 새 연결을 해제하지 못한다. 포화 소켓은 HTTP 전에 즉시 닫고 새 worker나 대기 queue를 만들지 않는다. 커널 backlog와 거부 중인 소켓은 admitted 수 밖이다. 실제 `Thread.start()` 전임을 증명한 실패만 정리 뒤 재개하며, 호출 이후 예외는 native launch 여부를 추측하지 않고 입장·pending 진입을 막고 listener를 닫는다. 이미 claimed인 worker의 lease는 자기 정리 또는 프로세스 종료까지 유지하며 부모 close로 먼저 반환하지 않는다. close·진단·coordination의 후속 오류에도 최초 원인을 보존하고 `server.serve()`는 기존 runtime 정리 뒤 nonzero로 끝낸다. 출처: [ADR-0016 D2·D4](../adr/0016-optional-connection-admission.md#d2-http-전송이-소켓-수명의-lease를-소유한다).

실패 종료는 불확실한 소유권에서 계속 입장하지 않는 안전성을 위해 같은 실행의 다른 요청·daemon 작업 가용성을 포기한다. runtime은 stop event를 세우고 등록 watcher를 각각 한 번 최대 5초 join한다. 렌더 executor의 interpreter exit join은 더 오래 걸릴 수 있어 전체 종료 SLA가 아니며, 새 drain·self-restart·자식 프로세스 정책·rollback을 더하지 않는다. 핀 파생 파일과 알림의 동시 완료, 중단 빌드 완료, 모든 descendant 회수는 보장하지 않는다. 기본 비활성과 주체별 비용 한도의 공백, 운영 예산 뒤 별도 활성화·옵션 제거 rollback은 [operations.md](operations.md) §선택형 연결 입장 상한이 설명한다. 출처: [ADR-0016 D5](../adr/0016-optional-connection-admission.md#d5-기존-정리-비용을-수용하고-활성화는-따로-결정한다).

각 기능의 `assemble_*()`는 자신의 서비스와 HTTP 경로를 묶은 subsystem을 반환한다. `server.py`의 `ServerAssembly`는 이 결과들을 보관하는 값이며 기능 동작을 대신 수행하지 않는다. `WebApplication`에는 보안 검사, 문서 선택, 경로 등록(경로별 고정 응답 정책 `policies` 포함)과 실제 변경 뒤 사람 기록 협력자만 전달한다. 뷰어 오류 메시지와 설정도 명시적인 읽기 함수로 받는다. HTTP 처리기가 저장소나 기능 서비스 전체를 찾아 쓰는 구조를 허용하지 않는다.

기능 사이에 오가는 사실은 아래와 같다. 모든 행에서 조립 지점이 공급자의 조회나 콜백을 주입하고, 소비 기능은 공급 기능을 import하지 않는다. 소비자는 공급자의 자료를 재조립하지 않고 필요한 사실을 질의한다. 쓰기·알림·동기화처럼 import 방향과 별개인 실행 연결은 조립 지점이 구체 명령이나 작은 콜백을 넘긴다. 범용 컨테이너나 이벤트 버스는 두지 않는다.

| 소비 기능 | 공급 기능 | 주입받는 것과 목적 |
| --- | --- | --- |
| 협업 | 핀 | 참여자 조회: `login`·`name`·`pic`만 가진 평탄한 배우 사실. 작성자·스레드의 해석은 핀이 수행하며 원문 위치·메모·저장 레코드는 넘기지 않는다 |
| 문서 조회 | 핀 | 핀 수 조회(핀의 `PinCountQueries`): 문서별 열린 핀 수·상태 요약·변경 토큰. 받는 모양은 `documents/needs.py`의 `PinCounts`다. 파일의 위치와 stat 해석은 핀이 소유한다 |
| 문서 조회 | 빌드 | 빌드 사실 조회(빌드의 `DocumentBuildQueries`): 완성된 문서/meta의 빌드 응답 조각과 크기를 제한한 목차 입력. 받는 모양은 `documents/needs.py`의 `BuildFacts`·`BuildSummary`·`PublishedOutline`이다. 요약은 답할 때 완성되고 meta 조각(쪽 크기·빌드 표식)은 소비자가 처음 물을 때 빌드가 읽으므로, 요약만 쓰는 조회는 그 읽기를 치르지 않는다([build-sync.md](build-sync.md) §폴링 한 번이 읽는 것). 기본 공급자가 없으므로 조회 함수의 호출자가 공급자를 넘긴다. 소비자는 쪽 폴더를 glob하거나 marker를 읽지 않는다 |
| 핀 | 빌드 | 빌드 조회 묶음(빌드의 `PinBuildQueries`): 선택된 발행본의 PDF 자산·상태, 원고가 같은 빌드 집합, 머리말, 선택된 요소·사다리 사실, 요소 따라가기 결과, 입력 파싱용 문서 사실, 한 요소가 그 빌드 지도에서 그 쪽의 뿌리(그림)인지(`page_root`, 그림 문서의 쪽 전체 판정 확인), 원고 파일 하나를 화면의 빌드와 그 앞 빌드가 읽은 줄(`built_versions`, 재시작한 뒤의 재동기화). 받는 모양은 `pins/needs.py`의 묶음 `BuildAnswers`와 그 답 `BuildOnScreen`·`VersionBuilt`·`EstimationFacts`·`HeadingStamps`·`ElementChoice`·`FigureMapUnavailable`·`FigureElement`·`FollowedElement`이며 핀은 자신이 읽는 멤버만 선언한다. 요소 선택의 두 답은 실행 중에 `reason` 멤버의 유무로 가르므로(`FigureMapUnavailable`은 런타임 검사가 되는 Protocol이다) 선택된 요소 쪽 값은 `reason`을 갖지 않는다. 핀은 이 조회 묶음을 직접 만들지 않고 `assemble_pins()`가 받은 것을 필수 인자로 내려 쓴다. 지도 객체·원본 이력·상태는 빌드 안에 남는다 |
| 핀 | 문서 조회 | 판정 낱말 조회(`DocumentsSubsystem.verdict_keys`): 문서가 지금 선언한 판정 `key` 를 파일 순서대로, 쓸 수 있는 낱말 파일이 없으면 빈 튜플로 답한다. 받는 모양은 `pins/needs.py`의 `VerdictKeys`다. 핀은 핀 잠금을 잡기 직전에 이 답을 받고, 새 판정 핀을 저장 트랜잭션 안에서 그 답과 대조한다. 낱말 파일·버튼 이름·`confirm`·파싱 결과와 파일 서명 캐시는 문서 조회 안에 남는다. 낱말 파일이 선언할 수 있는 `key` 와 핀이 저장된 값을 판정으로 읽는 `key` 는 같은 규칙(`[\w-]{1,16}`)이고, 두 기능이 서로 import하지 않으므로 각자 적는다. 둘이 같은지는 `tests/contracts/test_verdict_keys.py`가 확인한다 |
| 핀 | 협업 | 알림 전달 콜백. 핀은 자신이 소유한 값 `PinNotice`(`pins/notice.py`)에 문서·행위자·수신자·본문 사실을 담아 넘긴다. 협업은 읽는 필드만 `Notice` Protocol(`collaboration/contracts.py`)로 선언하고 알림 값을 만들지 않으며, 수신자 필터·발췌·직렬화·전달을 소유하고 핀이나 스레드 레코드를 해석하지 않는다. 조립 지점은 값을 변환하지 않고 그대로 넘긴다 |
| 비교 | 핀 | 핀 조회(`revisions/needs.py`의 `PinQuery`): 현재 위치로 해석한 비교용 투영과 닫힘 참조. 받는 모양은 같은 파일의 `PinProjection`·`LocatedPin`·`PinAnchor`·`PinChange`이며 비교는 자신이 읽는 필드만 선언한다. 순수 귀속 판단(`scope.py`)은 위치 사실(`LocatedPin`)만 받는다. Git/PR 참조 해석·변경 후보 선택·diff 해석·범위 귀속은 비교가 수행하며 Git 이력을 핀에 넘기지 않는다 |
| 동기화 | 빌드 | 발행 커밋·마지막 실패 조회: 재빌드 선택과 상태 정착 판단은 동기화가 수행하며 marker 경로·빌드 상태 표현은 읽지 않는다 |
| 비교 | 빌드 | 그림 문서 조회(빌드의 `RevisionBuildQueries`): 이력을 볼 파일 목록과 겹쳐 보기의 두 빌드(완성된 JSON 조각). 지도·쪽 폴더·빌드 이력은 빌드 안에 남고, Git 범위와 이력 읽기는 비교가 수행한다 |

빌드는 marker·발행본 경로·원고 지문과 지도 그래프를 해석하는 유일한 기능이다. 드래그는 화면에 있던 발행본으로 질의하며 현재 발행본으로 대체하지 않는다. 지도 캐시는 실행별 자원이며 원고를 읽을 때의 검사된 파일 핸들을 대신하지 않는다. 소비자에게 넘기는 PDF 경로는 SyncTeX·텍스트 추출의 실제 입력이고, 다른 산출물 경로를 추측하는 손잡이가 아니다. `BuildView`와 `PinReadView` 같은 여러 소비자의 내부 자료를 한꺼번에 노출하는 공개 조회 표면은 두지 않는다.

Python의 비공개 이름은 런타임 접근을 봉인하지 않는다. 검사기는 정적 import를 집행하고, 계약이 불필요한 원본 데이터나 내부 객체를 반환하지 않는지는 투영 테스트와 리뷰가 확인한다.

## 채택한 설계 축

설계 축은 프로젝트가 기본 청사진에서 어디가 달라지는지를 묻는 질문 목록이다. 아래 값이 **현재 채택값**이다. 표에 없는 축(경제·비용 게이트, 외부 검수 권위)은 Limn에서 달라지지 않아 따로 정하지 않았다.

| 축 | 채택값 | 근거와 적용 |
| --- | --- | --- |
| 1차 구조 | **작은 단일 배포 + 기능별 세로 슬라이스와 테스트 동거.** 기능별 규칙·HTTP·실행 협력자는 §현재 구조의 슬라이스가 소유하고 공통 도메인·저장·신원·실행 수명은 공통 모듈이 소유한다 | 배포 단위·런타임은 하나이며, 세로 슬라이스는 코드와 `tests/`를 함께 소유하며, 공유 모듈·여러 기능의 검사는 루트 `tests/`에서 책임별로 모은다 |
| 도메인 정체 | **핀의 수명 주기와 위치 규칙.** 상태 전이, 역변환·범위 사다리·anchor 재동기화 | [domain.md](domain.md) |
| 함수형 DDD 범위 | **실용적 함수형 + 객체 권한(Object capabilities).** 판단은 순수 함수, 부수효과(파일·git·subprocess·HTTP)는 가장자리. 권한은 검증된 신원에서 값으로 전달하고 신뢰 경계는 닫힌 상태를 유지한다. 의미 있는 수명 주기(핀 상태)에만 상태별 타입과 전이 함수를 쓰고, 계산·파싱은 평범한 함수로 둔다. 예상된 거절은 예외가 아니라 반환 타입의 거절 값으로 돌려준다(`confirm() -> DonePin \| AlreadyDone \| PinStillOpen`, `confirmer() -> Person \| AgentCannotConfirm`) | 우리 코딩 스킬 `code-implement`·`code-security`의 기본값. 규칙과 예는 [code-style-roadmap.md](code-style-roadmap.md) |
| 검수 진실원 | **동작 중심 테스트(리팩토링 내성) + 도메인 불변식 PBT + 에이전트 계약 불변 + 화면 실측.** 자동 테스트 녹색은 필요조건일 뿐이며, 구조가 아닌 관찰 가능한 동작 검증(출력 기반, 성질 기반 PBT, Red 단계)이 진실원이다. pytest·셸 테스트·Playwright 레이아웃 테스트가 통과하고, `pins.md`·HTTP API가 호환을 지키며, 화면 규칙은 실측 스크린샷으로 확인한다 | [verification.md](verification.md) |
| 검수 시점 | **머지 전 게이트.** CI가 막는다 | [verification.md](verification.md) |
| HARD-GATE | **행동 계약 변경 전.** 에이전트 계약·보안 경계·저장 형식을 바꾸는 변경은 설계 승인 뒤 구현한다 | [workflow.md](workflow.md) |
| 정본 매체 | 동작은 **코드**, 에이전트 계약은 **[api.md](api.md)와 [agent skill](../../skills/limn/SKILL.md)**, 데이터는 **상태 디렉터리 파일**. Handbook은 설계 교과서이자 안내판 | [purpose.md](purpose.md) §진실 소스 |
| Handbook 책임 구성 | 목적·구조·도메인·뷰어·빌드·API·운영 두 편·검증·변경 흐름·코딩 규칙으로 나눈다 | [index.md](index.md) |
| 시간축 호환 | **옛 상태 디렉터리와 옛 에이전트를 깨지 않는다.** 옛 레코드는 읽을 때 해석하고 쓰기 마이그레이션을 하지 않는다 | §불변식 3, 6 |

## 불변식

아래 규칙은 구조를 어떻게 바꾸든 유지한다. 각 규칙이 언제 적용되는지, 누가 지키는지, 어기면 무엇이 깨지는지를 함께 적는다.

### 1. 신원 방식 없이 loopback 밖에 열지 않는다

기본 바인드 주소는 `127.0.0.1`이다. `--bind`로 다른 주소를 줄 수 있지만, loopback이 아닌 주소는 신원을 프록시가 보증하는 `--auth trusted-proxy`일 때만 받는다. 그 밖에는 서버가 시작을 거부한다. `--i-know-this-is-insecure`로 넘길 수는 있지만 크게 경고한다. 테일넷 노출은 `tailscale serve`, 그 밖의 노출은 인증 리버스 프록시가 맡고, `tailscale funnel`은 쓰지 않는다. 이 규칙이 깨지면 포트에 닿는 누구나 원고를 읽고 핀을 바꿀 수 있다. 근거와 위협 모델은 [SECURITY.md](../../SECURITY.md), 운영 상세는 [operations.md](operations.md) §보안 제약에 있다.

신원은 인스턴스마다 방식 하나(`tailscale`·`local`·`trusted-proxy`)로 정하고, 에이전트는 API 토큰으로 인증한다. 서버 머신의 에이전트는 토큰 원문을 설정 폴더의 토큰 파일(`<이름>.token`, `0600`, 저장소 밖)에서 읽고, 서버는 그 파일을 읽지 않는다. 권한은 `people.json`의 역할(owner·editor·viewer·agent)이 정하고, 처리기 한 곳에서 집행한다. 접근 제어는 단일 지점 완전 중재(Saltzer & Schroeder Complete Mediation)와 닫힌 기본 상태(closed by default)를 따른다. 모든 경로는 검증된 신원에서 파생된 권한 값(Object capability)으로 처리하며, 외부 입력은 경계에서 완전한 타입으로 파싱(`parse, don't validate`)한다. `security/access.py`는 읽기 경로군과 변경 작업을 명시적으로 허용하며 새 등록은 기본 거부다. POST는 검증된 신원 스냅샷과 작업·대상·실행 범위를 묶은 `PostAuthority`를 만들고, 핀 변경·수동 재빌드·비교 빌드 진입점이 이를 소비한다. 핀 범위는 실행별 잠금 객체와 상태 경로로 구별하므로 매 호출마다 새 `PinStore`를 조립해도 같은 자원이며, 다른 실행이나 상태 폴더로 권한이 넘어가지 않는다. 문서는 이름만 같다고 같은 대상으로 취급하지 않는다. attribution mapping은 저장·알림용 투영이고 권한을 대신하지 않는다. 역할·신원 방식·신원 경로와 접근 관리 플래그는 닫힌 타입(`Role`·`AuthProvider`·`Via`·`ManagedAccess`)이라 이 값과의 비교에 오타가 있으면 타입 검사(basedpyright의 `reportUnnecessaryComparison`·`reportUnnecessaryContains`)에서 실패한다. 밖에서 온 글자(`people.json`의 `role`, 명령줄)는 경계에서 한 번만 이 타입으로 바뀌고, 알 수 없는 역할 값은 `viewer`가 된다. 처리기가 행동마다 묻는 역할 질문(답글이 사람의 것인가, `review` 없는 닫기가 검토 대기로 가는가, 판정 핀을 만들 수 있는가)도 `Principal`이 답하므로 역할 비교는 `security/access.py` 밖에 없다. **판단과 값은 모듈이 둘이다.** 닫힌 보안 값과 그 값으로 한 번 바꾸는 파서 — `Role`·`ManagedAccess`·`AuthorityScope`와 `valid_login`·`is_role`·`role_value` — 는 [`limn/security/values.py`](../../src/limn/security/values.py)에, 신원·입장·역할 판단과 Host/Origin 규칙의 코드(`identify`·`admit`·`check_read`·`check_role`)는 [`limn/security/access.py`](../../src/limn/security/access.py) 한 곳에 있다. 값을 따로 둔 것은 사람 저장소(`security/people_store.py`)와 판단이 서로를 import하는 고리를 끊기 위해서이고, `access.py`가 그 이름들을 그대로 다시 내보내므로 부르는 쪽은 바뀌지 않는다. 이 두 모듈은 실행 설정(`C`)을 읽지 않는다. 조립 지점(`server.py`)이 요청마다 실행 설정 값(`AccessSettings`)과 파일 사실(`AccessLookups`: `tokens.json`·`people.json`을 파일이 바뀔 때만 다시 읽는 캐시, 실행마다 하나씩)과 접근 관리 플래그를 넘긴다. 이 경계의 거절은 값으로 돌려주지 않고 `HTTPError`를 던진다(§의존 방향). 파일 사실도 같은 쪽으로 닫는다. 쓸 수 없는 `tokens.json`은 토큰을 하나도 받지 않고, 쓸 수 없는 `people.json`은 헤더로 들어온 모든 사람을 `viewer`로 두고 멤버 자격을 주지 않으며 다시 쓰이지 않는다. 헤더 없는 요청을 에이전트로 보는 것은 이 기기를 부른 요청(루프백 `Host`)뿐이고, 모든 핀을 지우는 일은 소유자만 한다. 상세는 [api.md](api.md) §인증이다.

**관리 모드는 입장의 정본을 파일 하나로 옮긴다.** 상태 폴더의 `access.json`이 가진 플래그가 켜져 있으면 `people.json`의 명단만으로 들어올 사람이 정해지고 `--allow`·`--members-only`는 판정에 들어오지 않는다. 명단이 비거나 파일이 없으면 들어오는 사람은 아무도 없다. 플래그는 기동에 고정되는 설정이 아니라 요청마다 읽는 사실이므로 `AccessSettings`가 아니라 `admit()`의 기본값 없는 매개변수로 들어간다 — 그래야 시험을 포함한 모든 호출 자리가 그 값을 말한다. 플래그의 타입이 "관리 중·관리 안 함·못 쓰는 파일" 셋인 것도 같은 이유다. 불린이면 못 쓰는 파일이 "오늘 동작"으로 조용히 접혀 명단 밖 사람이 들어온다. **쓸 수 없는 `access.json`은 fail closed다** — 헤더로 신원이 정해진 사람은 전원 `403`이고 토큰과 루프백 소유자만 남아 소유자가 고칠 길이 된다. 전환은 `people.json`과 `access.json`을 한 번에 바꿀 수 없으므로, 두 쓰기 사이에서 끊겨도 전환 전이나 뒤보다 넓게 들이지 않는 순서로 쓴다(`people_store._write_both`). 지금 들어오는 사람의 빠질 줄은 플래그를 쓴 뒤에, 지금 못 들어오는 사람의 빠질 줄은 그 앞에 지운다. 소유자 전용 경로는 변경(`OWNER_POSTS`)뿐 아니라 읽기(`OWNER_READS`)에도 있고, 그 역할 비교 역시 `access.py` 안에 있다. 멤버를 쓰는 기본 연산은 `people.json`의 주인 모듈이 소유해 writer가 늘지 않고, 발급된 작업 권한의 검사는 HTTP 싱크에서만 한다 — 공유 연산 안에서 검사하면 같은 연산을 쓰는 CLI가 만족시킬 수 없다. 관리 모드 같은 변경은 §멈춤 신호의 세 행에 함께 걸린다 — 상태 디렉터리의 새 파일, 역할 기반 권한, API 경로다. 그래서 코드보다 설계와 승인이 먼저다. 상세는 [api.md](api.md) §인증, 운영은 [operations.md](operations.md) §상태 파일 배치다. 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D1·D5·D6·D7.

**홈은 문을 더 좁게 연다.** 홈에서는 문 하나가 모든 논문을 열므로, 명단이 처음부터 입장의 정본이고 헤더 없는 에이전트는 없다. 신원 헤더는 root가 연 연결의 것만 믿는다. 홈이 정한 신원은 논문 서버에 `0700` 폴더의 unix 소켓으로만 넘어가고, 논문 서버는 같은 코드와 같은 파일로 다시 판단한다. 판단 코드는 홈에도 논문 서버에도 `security/` 하나다. 논문마다 볼 사람을 고른 것도 같다. `security/readers_service.py`의 `Sight.sees` 하나가 답하고, 두 문과 목록이 그것에 묻는다. 볼 수 없는 논문은 없는 논문과 똑같이 404이고, 그 선택을 적은 파일을 읽을 수 없으면 `owner`만 본다. 상세는 [home.md](home.md) §들어오는 문, §논문을 볼 수 있는 사람, §요청 하나가 지나는 길이다. 출처: [ADR-0166](../adr/0166-one-home-many-papers.md)·[ADR-0167](../adr/0167-the-home-decides-who.md)·[ADR-0172](../adr/0172-who-sees-a-paper.md).

### 2. 서버 런타임은 표준 라이브러리만 쓴다

`pyproject.toml`의 `dependencies = []`가 이 규칙의 실행 정본이다. Python 3.10 이상에서 돈다. 뷰어도 React·Tailwind 같은 UI 프레임워크와 CDN 없이 번들한 PDF.js, markdown-it, KaTeX, Mermaid, Pretendard 글꼴, Lucide만 쓴다. markdown-it은 Markdown 문서를 열 때만 파싱 worker가 같은 출처에서 가져온다(`src/limn/vendor/markdown-it/`, 번들에 든 의존성의 판과 고지는 그 README와 `THIRD_PARTY_NOTICES.md`). KaTeX는 **수식이 있는** Markdown 문서를 열 때만 페이지가 같은 출처에서 가져온다(모듈·스타일시트·글꼴, `src/limn/vendor/katex/`). 가져오지 못하면 수식을 쓴 글자 그대로 보인다([ADR-0036](../adr/0036-markdown-drawn-math.md) D1·D2). 서버는 Markdown을 파싱하지 않는다. 뷰어의 스크립트는 TypeScript로 쓴 ES 모듈이고, 개발 도구가 타입을 걷어 낸 뒤(`tools/strip_types.mjs`) 번들러(Rollup)가 `js/main.ts`의 정적 import를 따라 지은 고전 스크립트 한 파일(`src/limn/viewer/dist/viewer.js`)을 **저장소에 커밋한다**. 휠에 그 파일이 들고, 서버는 자리표시만 채워 같은 출처의 `GET /viewer.js`로 내보낸다. 그래서 설치와 배포는 Node 없이 끝난다(`uv tool install git+…@<태그>`). CI가 다시 지어 커밋된 바이트와 다르면 실패한다. CSS는 서버가 조각을 이어 인라인 `<style>` 하나로 넣는다. 인라인 요소는 속성 없는 꼴로만 쓰고, 페이지 정책이 그 글의 해시로 허용한다(불변식 9). 배포가 패키지 설치 하나로 끝나야 연구실 머신에서 유지할 수 있기 때문이다. 개발 의존성(pytest, pytest-xdist, hypothesis, Playwright, Ruff, ShellCheck, basedpyright와 그것이 휠로 받는 Node 실행 파일, 그리고 `package.json`의 Rollup·TypeScript·ESLint)은 이 규칙과 무관하다. 다만 뷰어를 고치는 사람에게만 필요하고 정확한 판으로 고정하며, 설치 스크립트를 돌리지 않는다(`npm ci --ignore-scripts`). 결정의 경위는 [ADR-0042](../adr/0042-viewer-es-modules.md)와 [ADR-0043](../adr/0043-viewer-typescript.md)이다.

[Mermaid worker](../../src/limn/vendor/mermaid/README.md)는 같은 출처의 번들 하나로 실행한다. 전용 응답 정책이 외부 연결과 추가 모듈 읽기를 막는다. 설정 지시문, 줄바꿈(`<br/>`) 밖의 HTML, 외부 자원과 상호작용을 제외한 흐름도·시퀀스 문법만 받는다. 흐름도의 색과 선 지정(`classDef`·`class`·`style`·`linkStyle`)은 받지만 적힌 색은 쓰지 않고 뷰어의 색으로 그린다. 뷰어는 결과를 마크업으로 삽입하지 않는다. 크기·깊이·좌표를 검사하고 정적 도형과 글자만 새 SVG 요소로 만든다. 원본 ID, 참조, 스타일과 이벤트는 옮기지 않는다([ADR-0070](../adr/0070-markdown-figures.md)).

### 3. 에이전트 계약은 호환을 깨지 않는다

`pins.md`의 열·표시어·한국어 머리말과 HTTP API의 경로·JSON 필드 이름·상태 이름은 다른 저장소의 에이전트가 읽는다. 새 필드와 경로를 더하는 것은 되지만, 바꾸거나 빼려면 버전이 붙은 이전 계획이 먼저 있어야 한다. UI 언어가 바뀌어도 계약은 번역하지 않는다. 계약의 본문은 [api.md](api.md)다.

### 4. 핀 파일은 한 잠금 아래 정해진 순서로만 쓴다

핀 파일을 만지는 모든 경로는 해당 서버 실행의 핀 잠금(`RT.pin_lock`)을 잡는다. 살아 있는 핀을 변경하는 경로는 **읽기 → 재동기화 → 요청한 변경 적용 → 원본 JSONL·`pins.md` 바이트 준비 → 정해진 순서로 파일 교체**를 지키고, [`limn/pins/store.py`](../../src/limn/pins/store.py)의 `PinStore.transact()`가 요청의 순서를 강제한다. 요청과 독립된 `PinStore.maintain()`도 같은 잠금 아래 읽기·재동기화·전체 바이트 준비를 거쳐 변경한 파일만 교체하며, 준비·교체 실패에는 원본을 보존한다. 삭제는 준비 뒤 휴지통 → 원본 → Markdown, 되살리기는 원본 → Markdown → 휴지통 순서다. 유지 실행은 손상된 파일의 보존본 → 원본 → Markdown → 휴지통 순서라, 교체 사이에서 죽어도 손상 줄의 원래 바이트가 남는다. 휴지통 정리와 전체 지우기도 같은 잠금 아래에서 파일을 읽고 쓰며, 전체 지우기는 빈 Markdown을 임시 파일로 먼저 쓰고, 살아 있는 핀의 휴지통 사본을 정리하고, 원본을 보관한 뒤 그 임시 파일을 제자리에 놓는다. 보관은 이름만 바꾸므로 디스크가 가득 차도 된다. Markdown을 나중에 쓰면 실패했다고 답하면서 핀은 이미 비워진다. 번역 짝의 연결 파일 `pairs.json` 도 핀 파일과 같은 잠금 아래에서만 쓴다(`PinStore.write_link`). 연결 값이 `pins.md` 의 글을 바꾸기 때문이다. 새 `pins.md` 바이트를 그 연결 값으로 먼저 준비하고, 깨진 파일이면 원래 바이트를 `.bak` 으로 남긴 뒤, `pairs.json`, `pins.md` 순서로 바꾼다. `pairs.json` 을 바꾸기 전의 실패는 두 파일 모두 그대로 두고, `pins.md` 교체만 실패하면 새 연결 값이 남고 다음 유지 실행이 `pins.md` 를 고친다([api.md](api.md) §연결 스위치 (`POST /api/pair-link`)). 잠금 안에서는 짝을 맞추지 않는다. 핀 파일(`pins.jsonl`·`pins.md`·`pins.dropped.jsonl`·`pins.dropped.due`·`pins.seq`)과 `pairs.json` 을 쓰는 코드는 모두 `pins/store.py`에 있다. 잠금 없이 동시에 저장하면 각 요청이 같은 옛 내용을 읽고 자기 변경만 얹어 쓰므로, 나중 쓰기가 앞선 쓰기를 덮어 핀이 사라진다. 핀 번호는 `pins.seq`에서 발급하고 삭제 뒤에도 다시 쓰지 않는다. 파일을 바꾸는 순서는 전원이 끊긴 디스크에서도 지켜진다. 상태 파일은 모두 `platform/files.py`의 쓰기를 거치고, 폴더까지 동기화한 뒤에 했다고 답한다. 상세는 [domain.md](domain.md) §저장소 안전성이다.

### 5. 원본 원고는 서버가 고치지 않는다

빌드는 사본에서 하고, `--git-pull`은 `--ff-only`만 한다. 홈이 스스로 받은 저장소는 홈의 것이라 연결된 브랜치에서 당기고 이력이 갈라지면 새로 받지만, 사람의 폴더에는 같은 규칙을 지킨다. 원격 main 자동 확인은 `main`이 원격의 `main`을 따를 때만 당기고, 재빌드의 pull은 지금 브랜치의 업스트림으로 당긴다. rebase나 merge 커밋을 대신 만들지 않는다. git 호출은 모두 `limn/platform/git.py`를 거친다. 셸 없이 인자 목록으로, stdin과 제어 터미널 없이, `GIT_TERMINAL_PROMPT=0`과 서버의 `GIT_*` 변수를 뺀 환경에서, 시간 제한을 두고 돈다. 시간을 넘기면 git이 띄운 프로세스 그룹 전체를 끝낸다(`limn/platform/process.py`). 사용자 입력은 인자에 끼워 넣지 않는다. 상세는 [build-sync.md](build-sync.md) §git 프로세스다.

### 6. 옛 상태 디렉터리는 쓰기 마이그레이션 없이 읽는다

`doc` 필드가 없는 옛 레코드는 첫 문서로 읽고, `review` 필드가 없는 옛 `done:true` 레코드는 그냥 완료로 읽는다. `file_rel` 이 없는 옛 레코드는 저장된 `file` 로 지금 원고 폴더에서 파일을 찾는다. 읽는 쪽이 해석할 뿐 파일을 고쳐 쓰지 않는다. 그래서 옛 버전으로 되돌려도 상태 디렉터리가 그대로 동작한다.

### 7. 앱 이름은 Limn 하나이고 개인정보를 넣지 않는다

옛 이름은 README 역사 절, `limn migrate`, CHANGELOG에만 남는다. 실제 이메일·홈 경로·호스트 이름·논문 이름을 코드와 문서에 넣지 않는다. [`tests/architecture/test_naming.py`](../../tests/architecture/test_naming.py)가 이를 검사한다.

### 8. 사람에게 보이는 문자열과 계약 문자열을 구분한다

뷰어 UI 문자열의 원본은 템플릿 안 한국어이고, 영어 모드는 [`viewer/ui_en.json`](../../src/limn/viewer/ui_en.json) 대응표로 바꾼다. `pins.md`와 API 오류 문자열(`{"error": "<한국어>", "reason": "<코드>"}`)은 계약이라 번역하지 않는다. 뷰어의 영어 화면은 오류 문장을 옮기지 않고 안정 코드 `reason`으로 표의 영어 문장을 찾는다([api.md](api.md) §오류 응답). 코드·주석·docstring·테스트 이름·커밋 메시지·CLI 도움말은 영어로 쓴다.

### 9. Limn의 HTML 페이지에서는 같은 출처의 스크립트와 해시가 맞는 인라인 코드만 돈다

뷰어(`GET /`)와 브라우저에게 보이는 거절 페이지는 자기 Content-Security-Policy를 강제한다.

```text
default-src 'self'; script-src 'self' <인라인 스크립트 해시>; style-src 'self' <인라인 스타일 해시>;
img-src 'self' https:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-src 'none'; frame-ancestors 'none'
```

- **해시는 보내는 글에서 잰다.** 실행의 자리표시(머리 스크립트의 언어, 스타일시트의 색)를 채운 뒤이고, HTML 토크나이저처럼 CR LF와 홀로 선 CR을 LF로 바꾼 뒤다. 계산은 [`limn/web/csp.py`](../../src/limn/web/csp.py)의 `page_policy` 한 곳이다. 뷰어는 `GET /` 가 보내는 그 페이지 객체로 한 번 재어 기억하고(`viewer/routes.py`), 거절 페이지는 보낼 때 잰다. 정책을 따로 저장하지 않으므로 정책과 페이지가 어긋날 수 없다. 조립(`viewer/assemble.py`)은 `limn.web` 을 모른다.
- **읽는 법이 둘일 수 있는 꼴은 거부한다.** 속성 붙은 `<script>`·`<style>`, 글 안의 다른 닫는 태그, `<!--` 는 해시하지 않고 `ValueError` 로 거부한다(그 요청은 `500`). 실행이 바꾸는 값은 이스케이프한 이름·`#rrggbb` 색·`ko`·`en` 뿐이라, 꾸러미 페이지가 어떤 실행 값으로도 읽힌다는 것을 시험이 미리 확인한다. 조립 결함은 운영이 아니라 시험에서 드러난다.
- **뷰어의 스크립트는 같은 출처의 파일이다.** 페이지는 `<script src="/viewer.js?v=<내용 키>"></script>` 하나로 불러오고 `script-src 'self'`가 허용한다. 해시할 글이 없다. `page_policy`가 받는 속성 붙은 요소는 같은 출처 경로 하나를 가리키는 이 꼴뿐이고, 다른 속성·다른 출처·글이 든 꼴은 전처럼 거부한다.
- **스크립트와 스타일은 같은 출처의 파일 또는 페이지의 허용 해시와 내용이 일치하는 인라인 요소만 허용하며, 누가 삽입했는지는 구별하지 않는다.** `'unsafe-inline'`·`'unsafe-eval'`·nonce·보고 주소는 없다. 글이 해시와 다른 인라인 스크립트·`<style>`, 인라인 처리기, `javascript:` 주소, `style` 속성은 막히고 다른 출처의 스크립트는 받지 않는다. `style` 속성과 허용 해시에 맞지 않는 인라인 `<style>`은 막힌다. 같은 출처의 스타일시트와 허용 해시에 맞는 `<style>`은 누가 삽입했든 적용되므로, CSS를 통한 유출을 모두 막는 것은 아니다. 다른 출처는 사람 사진의 `https:` 그림 하나다(`Tailscale-User-Profile-Pic`, 서버가 `https://` 만 받는다). 공급자마다 호스트가 달라 목록으로 좁히지 않았다. 그 대가로 사진 주소를 정한 사람은 그 그림을 받는 요청으로 누가 언제 뷰어를 열었는지 알 수 있다.
- **처음부터 강제하고 끄는 길이 없다.** Report-Only로 내지 않는다. 보고를 받을 경로가 없으면 보고는 사용자의 콘솔에만 남고, 받을 경로를 두면 남이 쓸 수 있는 쓰기 경로가 생긴다. 정책을 끄거나 Report-Only로 바꾸는 실행 인자도 없다. 문제가 생기면 이전 태그로 업데이트한다(`limn update --ref <태그>`). 상태·저장·API가 바뀌지 않아 되돌려도 남는 것이 없다.
- **그 밖의 응답은 `frame-ancestors 'none'` 하나다**(`FRAME_ONLY`). JSON, `pins.md`, PDF, 쪽 이미지, vendor 파일, 뷰어 스크립트, 서비스 워커, Markdown 파싱 worker, 표준 라이브러리의 오류 쪽이 그렇다. 브라우저가 PDF를 자기 보기로 열 때 막지 않고, 에이전트가 받는 헤더는 그대로다. 처리기는 `_send(…, csp=)` 로 받은 정책을 그 응답의 `end_headers` 에서 한 번 쓴다. CSP 헤더가 둘이면 브라우저가 둘 다 지키므로 응답마다 하나만 보낸다.
- **원고 트리의 그림은 자기 정책을 단다.** `GET /api/asset` 의 모든 응답(그림·`304`·모든 거절, 경로에 닿기 전의 거절까지 — 경로에 등록한 `PathPolicy`)은 `FRAME_ONLY` 대신 `default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox; frame-ancestors 'none'`(`ASSET_POLICY`)과 `Cross-Origin-Resource-Policy: same-origin` 을 단다. 뷰어는 그림을 `<img>` 로만 그리고, 그 안의 SVG는 스크립트를 돌리지 않는다. 사용자가 그림 주소를 직접 열면 SVG는 문서가 되는데, `sandbox` 가 그 문서에 불투명한 출처를 주고 스크립트를 막으며 `default-src 'none'` 이 아무것도 받지 않게 한다. CORP는 다른 출처의 페이지가 그림을 끼워 넣어 파일이 있는지와 크기를 알아내지 못하게 한다. 뷰어 페이지의 정책은 넓히지 않는다. 같은 출처 그림은 이미 `img-src 'self'` 에 있고 `data:` 그림은 여전히 없다. 출처: [ADR-0030](../adr/0030-markdown-tree-images-and-document-links.md) D3.
- **worker 안은 worker 응답의 정책을 따른다.** vendor 파일과 `/md-parse.mjs` 의 응답은 `FRAME_ONLY` 라 PDF.js worker와 Markdown 파싱 worker 안의 코드는 이 제한을 받지 않는다. 그래서 worker로는 같은 출처의 파일(번들한 PDF.js worker, 번들한 markdown-it만 가져오는 Limn의 파싱 worker)만 띄우고 `blob:` worker는 쓰지 않는다. 파싱 worker는 받은 글을 토큰으로 돌려줄 뿐 DOM에도 API에도 닿지 않는다.

정책은 주입의 피해를 좁힐 뿐 살균기가 아니다. 같은 출처의 스크립트 파일을 가리키는 `<script>` 요소와, 글이 페이지의 해시와 같은 인라인 스크립트는 누가 넣었든 돈다(CSP3는 해시를 내용으로 맞춘다). 그래서 남의 글이 마크업이 되지 않게 하는 첫 벽은 뷰어의 이스케이프와 렌더러 규율이고([viewer.md](viewer.md) §마크업 만들기), JS 모듈이 `<script>`·`<style>` 요소를 만들지 않는다는 규칙도 정책이 아니라 정적 검사가 지킨다. 이 규칙이 깨지면 렌더러의 규율 하나가 무너질 때 주입된 인라인 스크립트나 다른 출처의 스크립트가 읽는 사람의 신원으로 Limn API를 부른다. 같은 출처에서 남이 쓴 문서를 그리는 화면(ADR-0025의 Markdown 화면)은 이 정책 아래에서만 짓는다. 그 화면은 정책에 기대지 않고도 무력하게 그린다. DOM 호출로만 짓고(markdown-it의 HTML 렌더러를 쓰지 않는다), 원시 HTML은 자리표시로 두며, 그림은 받지 않고, 모든 링크 토큰은 허용 목록을 지난다. 다른 출처의 `http(s)`·`mailto`·문서 안 `#제목` 만 열고, 뷰어 자신의 출처·루프백 주소·자격 증명이 든 주소는 열지 않는다([viewer.md](viewer.md) §Markdown 화면). 뷰어 작성 규칙은 [viewer.md](viewer.md) §페이지 정책, 시험은 [verification.md](verification.md) §브라우저 테스트의 페이지 정책에 있다. 결정의 경위는 [ADR-0026](../adr/0026-viewer-csp.md)이다.

### 10. 어떤 GET도 영속 상태를 바꾸지 않는다

GET(앞으로 생길 HEAD도)은 상태 폴더와 원고 트리의 파일·폴더를 만들거나 바꾸거나 지우지 않고, 그런 작업을 예약하지도 않는다. 한도 있는 메모리 캐시와 실행별 활동 집계, 한도 있는 Git 읽기는 허용한다. Git 조회도 객체 저장이나 인덱스 갱신을 하지 않는다. HTTP 경계가 GET에 저장 수단을 주지 않는 구조로 지키며(§HTTP 읽기 능력과 유지 실행), 쿼리 플래그는 경계가 아니다. 그래서 다른 사이트의 글이 사용자의 브라우저로 GET을 보내거나(그림·스크립트·스타일·no-cors fetch) `/`로 이동시켜 뷰어를 띄워도, 그 뒤 뷰어가 보내는 같은 출처 요청까지 아무것도 쓰지 않는다. 요청 하나의 Fetch Metadata(`Sec-Fetch-Site`)만 보고 막으면 이동 뒤의 같은 출처 요청이 남기 때문에 이 계약을 GET 전체에 건다.

- [ADR-0076](../adr/0076-update-owners.md)에 따라 지정한 각 소유자의 설치 승인 후보와 허가 식별자를 분리한다. 동시에 승인해도 계정 잠금과 단일 작업 파일을 통해 한 건만 접수한다.
- 승인된 요청은 실행별 메모리에 진행 건수, 마지막 사용 시각, 마지막 사람 로그인과 그 직전 다른 사용 시각을 남긴다. 신원은 활동 신호에 싣지 않는다. 수동 설치만 같은 서버에서 승인한 사람의 연속 사용을 대기에서 제외한다([ADR-0075](../adr/0075-viewer-updates.md) D2). 거부한 요청, 버전 확인과 가벼운 메타 조회(`light=1`)는 집계하지 않는다. 자동 조회만으로 계정 전체의 교체가 계속 미뤄지지 않도록, 전체 메타 조회와 업데이트 요청 외의 쓰기만 마지막 사용 시각을 갱신하고 나머지 읽기는 진행 건수에만 넣는다. 수락 루프는 사용자 systemd의 `NotifyAccess=main`으로 버전·PID·단조 시각·마지막 사용 시각·요청 또는 빌드 진행 여부를 5초마다 알리고 변경 시 초당 한 번까지 앞당긴다. 통지 실패는 요청을 막지 않는다. 계정 타이머가 독립적으로 이 신호를 읽는다([ADR-0071](../adr/0071-account-auto-update.md) D2).
- 관리 유닛은 기동할 때 `$XDG_RUNTIME_DIR/limn-readiness/<인스턴스>`에 이 프로세스의 버전 확인용 키를 교체한다. 계정 소유인 런타임 폴더와 하위 폴더는 0700, 단일 링크인 일반 파일은 0600이어야 한다. 종료할 때 자신이 만든 파일만 지운다. 자료가 안전하지 않으면 버전 전용 검사를 끄고 서버의 일반 인증은 유지한다. [ADR-0072](../adr/0072-shared-port-readiness.md) D1–D2.
- 사람은 권한을 검사한 실제 변경 POST에서만 적는다. 열기만 한 사람은 적지 않는다. 그래서 기록도 핀 참여도 없는 새 독자는 사람 목록·@태그 후보·`limn member list`에 없고, `@`로 적어도 알림이 가지 않는다. 편집자는 첫 변경 뒤에, `viewer`는 소유자의 `limn member add` 뒤에 나타난다.
- GET은 저장된 위치·rev만 반환하고 기존 계산 필드는 그 레코드에서 계산한다. 서로 다른 미저장 위치가 같은 rev를 갖지 않게 하기 위해서다. 변경 POST는 재동기화 뒤 base_rev를 대조해 오래된 편집을 409로 거절하고 재동기화를 저장한다. 유지 실행은 시작·60초마다, 원고 변경은 독립된 2초 stat 검사로 감지해 겹침 없이 처리한다. 변경 없으면 쓰지 않고 실패하면 원본 묶음을 둔다. GET 위치와 HTTP·디스크 `pins.md`는 원고 수정 뒤 검사 간격 + 실행 시간만큼 늦을 수 있으며, 느린 실행·실패에는 더 늦는다. 출처: [ADR-0028](../adr/0028-saved-pin-positions.md) 결정 1–4.
- 비교 GET은 이미 있는 비교 폴더만 읽는다. 없으면 idle이나 not-ready로 답하고, 폴더는 권한을 받은 POST만 만든다.
- Fetch Metadata는 요구하지 않는다. 헤더가 없는 curl·구형 브라우저·에이전트도 순수 GET을 받는다.
- 서버 로그는 이 약속 밖이다. 대신 경로 인자 길이를 파싱 전에 제한하고, 같은 원인의 반복 오류·경고는 횟수 상한과 중복 억제를 둔다.

까닭은 메일·채팅·북마크 링크로 바로 뷰어를 여는 흐름과 에이전트의 헤더 계약을 그대로 두면서, 하위 요청과 이동 뒤 기동을 한 계약으로 막기 위해서다. 감수한 비용은 읽기만 한 사람의 자동 등록, 디스크 `pins.md`의 지연, 요청과 독립된 유지 실행이다. 읽기 자원 남용(DoS)까지 막지는 않는다. 근거와 측정은 [ADR-0027](../adr/0027-get-write-guard.md) 결정 1–5와 그 ADR이 가리키는 설계에 있다.

## 멈춤 신호

아래 변경은 코드부터 쓰지 말고 멈춘다. 설계를 먼저 정하고 검토한 뒤 구현하며, 되돌리기 어려운 결정이면 ADR을 남긴다. 절차는 [workflow.md](workflow.md) §기본 경로와 §결정 기록에 있다. 마지막 행(핵심 값이 코드에만 있음)만은 설계를 멈추지 않고, 그 값과 이유를 해당 topic에 적어 푼다.

| 신호 | 예 | 왜 멈추나 |
| --- | --- | --- |
| 런타임 의존성 추가 | `dependencies`에 패키지를 넣거나, 서버가 새 외부 도구·서비스를 요구하거나(설치·실행에 Node가 필요해지는 것 포함 — 뷰어 스크립트는 지어서 커밋한다), `src/limn/vendor`에 번들을 더하거나, 지은 뷰어 스크립트에 개발 의존성의 코드가 실려 나가게 한다(UI 프레임워크, 번들러의 런타임 도우미) | 불변식 2. 배포가 패키지 설치 하나로 끝나지 않게 된다 |
| 새 저장 파일이나 저장 형식 변경 | 상태 디렉터리에 새 파일, 레코드 필드 의미 변경 | 불변식 4, 6. 옛 상태와의 호환을 설계해야 한다 |
| 새 상태 기계·권한·비동기 흐름 | 핀 상태 추가, 역할 기반 권한, 새 백그라운드 스레드 | 수명 주기와 동시성 규칙이 바뀐다 |
| 에이전트 계약 변경 | `pins.md` 열, API 필드·경로·상태 이름 | 불변식 3 |
| 페이지 정책을 넓힘 | `'unsafe-inline'`·`'unsafe-eval'`·nonce, 다른 출처나 `data:`·`blob:` 를 더함, 보고 경로, 정책을 끄는 실행 인자 | 불변식 9. 주입된 스크립트나 CSS가 도는 길이 열린다 |
| 도메인에서 인프라로의 의존 역전 | 핀의 순수 모델·판단 모듈이 HTTP·파일·소켓·git을 직접 import | 의존 방향 위반 |
| 핵심 값이 코드에만 있음 | 핀 번호 체계, 신원 판단 규칙 | 이유를 모르는 값은 다음 변경에서 조용히 바뀐다. 값과 이유를 [domain.md](domain.md)·[operations.md](operations.md)·[verification.md](verification.md) 중 맞는 topic에 적는다 |

## HTTP 읽기 능력과 유지 실행

GET과 향후 HEAD의 읽기 범위는 HTTP 경계에서 정하고 요청에 걸친 협력자에 전달한다. `platform/effects.py`의 요청별 범위는 중첩 조회에도 유지되며, 핀 writer 발급과 보관된 writer의 변경 메서드, 원자적 파일 쓰기·잠금 파일·빌드·runtime 스레드 예약은 이 범위를 거절한다. 조회용 `PinReader`에는 저장 메서드가 없다. 프로세스당 4개인 GET 계산 슬롯은 본문 읽기와 Host/Origin·신원·입장·읽기 권한 검사 뒤에 잡아, 입장 전 연결이 계산 용량을 잠그지 못하게 한다. 슬롯은 기능 경로의 계산만 감싸고, 계산이 끝나면 응답을 보내기 전에 돌려준다. 슬롯이 묶는 것은 계산이고, 응답을 늦게 받는 클라이언트가 슬롯을 쥔 채 다른 읽기를 세우면 안 되기 때문이다. 경로의 거절도 슬롯을 돌려준 뒤에 보낸다. 읽기 경로는 두 묶음으로 등록한다(`web/routes.py`의 `RouteBundle`). 실행이 메모리에 든 뷰어 조립 결과나 번들 라이브러리 폴더의 파일로만 답하는 읽기(`get_packaged`: 뷰어 페이지·스크립트·서비스 워커·파싱 worker·아이콘·번들 라이브러리와 `/api/version`)는 먼저, 슬롯 없이 시도한다. 번들 라이브러리 폴더는 설치된 꾸러미의 것이고, PDF.js만 운영자가 `--pdfjs-dir`로 준 폴더일 수 있다. 어느 쪽이든 그 폴더 바로 아래의 허용된 확장자 파일 하나를 통째로 읽는다. 상태 폴더·원고·빌드를 열지 않고 비용이 저장된 양을 따르지 않는데, 목록 계산 뒤에 줄 서면 화면이 자기 파일을 받지 못해 멈춘다. 그 밖의 읽기(`get`)는 모두 슬롯 안에서 계산한다. 저장된 것을 읽는 경로는 `get_packaged`에 두지 않는다. 문서 선택은 설정된 문서 목록에서 키를 찾는 일이라 두 묶음 모두 슬롯 앞에서 한다. 응답 본문은 경로가 답을 돌려준 때부터 마지막 바이트가 나갈 때까지 통째로 메모리에 있다. 전송이 계산 슬롯 밖이므로, 메모리에 든 GET 응답의 수는 따로 묶는다. 프로세스당 32개인 응답 슬롯(`ANSWER_SLOTS`)이다. 요청은 경로가 본문을 만들기 전에 하나를 잡아 전송이 끝날 때 돌려주고, 두 묶음의 읽기 모두에 걸린다. 이 상한이 없으면 메모리에 든 본문의 수가 연결 수를 따르는데, 연결 수는 `--max-connections`를 주지 않으면 한도가 없다(§의존 방향의 선택형 TCP 입장 상한). 계산 읽기는 계산 슬롯을 잡은 뒤에 응답 슬롯을 잡는다. 계산 차례를 기다리는 요청이 응답 슬롯을 쥐고 뷰어의 자기 파일을 세우지 않게 하기 위해서다. 32는 계산 슬롯의 여덟 배다. 브라우저는 한 출처에 연결을 여섯 개까지만 두고 정상 연결의 전송은 수 ms라서 평소 사용은 닿지 않고, 응답을 받지 않는 연결이 아무리 많아도 메모리에 드는 본문은 32개다. 32개가 모두 쓰이면 다음 GET은 거절되지 않고 하나가 끝나기를 기다린다. 응답은 64 KiB(`SEND_BYTES`)씩 보내고 30초 소켓 시간 제한(`Handler.timeout`)은 그 한 조각에 걸린다. 전체에는 30초에 본문 크기를 초당 64 KiB(`Handler.slowest_rate`)로 나눈 시간을 더한 상한이 있다. 느린 회선에서 큰 PDF를 받는 클라이언트도 이 속도만 넘으면 다 받는다. 한 조각이나 전체의 시간을 넘긴 연결은 끊겨 응답 슬롯이 돌아온다. 전체 상한이 없으면 조금씩만 받는 연결 32개가 다른 읽기를 끝없이 세운다. 경로의 거절과 POST의 응답은 짧은 JSON이라 이 상한 밖이다. 읽기 전용 범위는 이 검사들에도 계속 적용된다. Git 자식 프로세스도 같은 읽기 범위에서 lazy fetch와 선택적 인덱스 갱신을 막는다. 부분 클론에 필요한 객체가 없으면 가져오지 않고 기존 오류·준비 상태로 답한다([build-sync.md](build-sync.md) §git 프로세스). 권한을 받은 POST는 실제 변경을 관찰해 성공 뒤에만 사람을 기록한다. 변경은 저장됐는데 연결이 끊겨 답을 보내지 못한 때도 기록한다. `GetRequest`는 사람 기록 협력자를 받지 않는다. 기존 POST 권한 범위 검사는 별도로 유지한다.

`GET /api/pins`의 답은 함께 기다린 요청끼리 나눠 쓴다(`platform/sharing.py`의 `SharedAnswers`). 핀 하나가 바뀌면 열린 뷰어가 모두 몇 초 안에 같은 목록을 묻는데, 목록 하나는 저장된 핀 전체를 도는 계산이다. 규칙은 하나다. 요청은 자기가 도착한 **뒤에** 시작한 계산의 답만 받는다. 도착은 모든 검사를 통과하고 계산 슬롯을 기다리기 직전이다(`GetRequest.arrived`). 그래서 답은 혼자 계산했을 때만큼 새것이고, 쓰기를 마친 뒤 읽는 쪽은 그 쓰기를 늘 본다. 지난 답이 아직 맞는지는 묻지 않는다. 목록은 핀 파일 말고도 원고 파일, 화면의 빌드, 그림 지도, 번역 짝, 시각에 달려 있어, 그것을 열쇠로 삼으면 하나를 빠뜨렸을 때 낡은 답이 계약으로 나간다. 같은 목록의 계산은 한 번에 하나만 돈다. 실패는 계산한 요청만 받고 기다리던 요청은 스스로 계산한다. 열쇠는 요청마다 다를 수 있는 입력 전부, 곧 `all`과 문서 키다. 누가 묻는지는 열쇠에 없다. 읽을 수 있는지는 경로 앞에서 요청마다 판정하고, 목록을 계산하는 함수는 요청과 principal을 받지 않으므로 답은 읽을 수 있는 모두에게 같은 바이트다. 요청자 줄이 든 `/pins.md`처럼 principal에 달린 답은 나눠 쓰지 않는다. 계산 차례를 기다리는 요청을 위해 마지막 답 본문 하나가 다음 답이 나올 때까지 메모리에 남는다.

읽기 전용 발급은 저장된 핀 줄의 파싱을 실행 동안 기억한다. `pins/store.py`의 `KeptPinReader`는 핀 파일을 읽을 때마다 파일은 다시 읽되, 글자가 지난 읽기와 같은 줄은 다시 풀지 않고 기억한 값을 쓴다(`KeptLines`). 저장된 핀이 그대로인 동안 목록·핀 한 건·`pins.md`·핀 수·사람 조회가 요청마다 모든 레코드를 다시 검사하지 않게 하기 위해서다. 파싱은 줄 글자만의 함수이므로 열쇠는 줄 글자 전체이고, 경로·stat·줄 번호는 열쇠가 아니다. 그래서 무효화 규칙이 없다. 시계의 한 눈금 안에 쓰인 두 판, 다시 쓰인 inode, 밖에서 제자리로 고친 파일에서도 기억한 답은 새로 푼 답과 같다. 파일의 판(stat)을 열쇠로 삼으면 이 경우들을 하나씩 막아야 하고, 쓰기 한 번이 모든 줄을 빗나가게 한다. 기억은 읽을 때마다 그 읽기의 줄들로 통째 바뀌므로 지금 파일보다 커지지 않고, 줄 글자 수의 합이 한도(`KEPT_LINE_CHARS`)를 넘게 하는 줄부터는 담지 않는다. 담지 않은 줄은 읽을 때마다 푼다. `json.loads`가 중첩 깊이 때문에 포기한 줄의 판정은 부른 자리의 스택 깊이에 달려 있어 기억하지 않는다. 살아 있는 핀과 휴지통은 파싱이 달라 기억을 따로 둔다(`PinLines`). 실행마다 하나를 `RuntimeResources.pin_lines`가 소유하고, 서버 두 벌은 공유하지 않으며, 디스크에 쓰지 않는다(불변식 10의 메모리 캐시).

쓰기는 이 기억을 쓰지 않는다. `PinStore`에는 기억이 없어서 트랜잭션·유지 실행·전체 지우기는 읽을 때마다 모든 줄을 풀고, 기억을 채우지도 않는다. 읽은 핀으로 `pins.md`를 쓰는 두 곳(발행 뒤 다시 그리기, 기동 때 렌더)도 `PinStore`로 읽는다. 핀 파일에 쓰이는 값은 어느 것도 기억에서 오지 않으므로, 기억이 잘못돼도 저장된 핀과 `pins.md`는 상하지 않는다. POST 안에서 읽기만 하는 곳(편집 요청의 대상 판정, 담당자로 지정할 수 있는 사람인지의 판정, pick의 겹침 계산)과 유지 실행의 감시 파일 목록은 기억을 쓴다. 트랜잭션이 파일에 적을 값은 그 트랜잭션이 읽은 핀에서 얻는다. 담당자를 지정할 때 스레드에 적는 표시 이름도 트랜잭션의 핀에 있는 사람 가운데서 찾는다.

기억이 내준 핀은 그 실행의 모든 읽기가 함께 본다. 핀은 얼린 값이지만 안에 든 JSON 값(dict·list)은 고칠 수 있으므로, 읽기 전용 발급으로 받은 핀과 그 `record`의 안쪽 값은 고치지 않는다. `record`가 주는 맨 바깥 dict만 호출마다 새것이다. 읽은 것을 고쳐서 쓰려는 호출자는 `PinStore`로 읽는다. 이 규칙은 타입이 막지 못해 시험 하네스가 지킨다([verification.md](verification.md) §공유하는 핀 값의 감사). 파일 위치 판정(§한눈에 보는 흐름의 `Locations`)은 여전히 요청 사이에 기억하지 않는다. 요청 사이에 남는 것은 파싱 결과와, 그것으로 쓴 목록의 글뿐이다. 출처: [ADR-0050](../adr/0050-kept-pin-lines.md) D1–D6.

`GET /api/pins`는 핀마다 지난번에 쓴 JSON 글을 기억해 둔다(`pins/listing/service.py`의 `KeptTexts`). 핀 하나가 바뀔 때마다 열린 뷰어가 모두 목록 전체를 다시 읽는데, 그 시간의 대부분은 전과 같은 핀을 다시 옮겨 적는 데 들었기 때문이다. 지난 답이 아직 맞는지를 짐작하지 않는다. 글은 기억이 내준 핀 객체, 파일의 지금 자리와 제안의 상태(`Shown`), 둘레의 사실(`PinNow`: 겹침, 추정 여부, 문서, 대체한 판정, 요소와 줄의 자리, 짝의 자리, 옛 선점의 시작)만의 함수다. 뒤의 둘은 목록마다 모든 핀에 대해 새로 구하고, 셋이 모두 그 글을 쓸 때와 같은 핀만 기억한 글을 쓴다. 목록의 답에 새 입력을 더하면 `PinNow`나 `Shown`에 넣는다. 기억은 지금 있는 핀만큼이고 글자 수의 합이 `KEPT_TEXT_CHARS`를 넘으면 그 뒤의 핀은 매번 새로 쓴다. 답이 새로 쓴 것과 바이트까지 같은지는 [`test_kept_list_texts.py`](../../src/limn/pins/tests/test_kept_list_texts.py)가 변경마다 본다.

번역 짝의 맞춤은 계산이 비싸서 실행이 짝마다 하나를 메모리에 기억한다(`pins/pairing/service.py` 의 `PairService`, [domain.md](domain.md) §기억). 누가 맞추는지가 정해져 있다. 유지 실행은 핀 잠금을 잡기 전에 맞춘다. `GET /api/pair`·`/api/pair-place`·`/api/pins` 와 연결을 켜는 POST는 기억이 지금 파일에 대한 것이 아니면 그 자리에서 맞춰 기억을 채운다. 이 GET들이 채우는 것은 한도 있는 메모리 캐시라 불변식 10의 예외 안에 있고, 맞춤의 양은 [domain.md](domain.md) §한도가 묶는다. 문서 항목의 `pair`(가벼운 폴링이 싣는다)와 `pins.md` 를 그리는 길은 기억만 읽고 맞추지 않는다. 폴링 한 번의 비용이 원고 크기를 따르지 않게 하고, 잠금 안에서 원고를 읽지 않기 위해서다. 맞춤 규칙(`block_rules.py`·`token_rules.py`·`overlap_rules.py`·`align_rules.py`)은 파일·HTTP를 import하지 않는 순수 모듈이고, 원고 읽기(`reading_service.py`)와 `pairs.json` 읽기(`link_queries.py`)가 가장자리다.

원문이 앞선 문단 목록은 git을 읽어야 해서 더 좁게 둔다. **유지 실행만** 핀 잠금을 잡기 전에 계산하고, 짝마다 하나를 메모리에 둔다([domain.md](domain.md) §원문이 앞선 문단). GET은 어느 것도 목록을 계산하지 않는다. `GET /api/pair`·문서 항목의 `pair`·`pins.md` 는 기억한 목록이 지금 맞춤과 참조 파일에 대한 것인지 stat으로만 보고 읽는다. 그래서 이 기능의 GET은 git을 부르지 않고, 폴링이 목록 상태를 실어도 비용이 이력 크기를 따르지 않는다. 판정 규칙(`lag_rules.py`·`wording_rules.py`)은 순수 모듈이고, git 읽기(`git_queries.py`)와 `HEAD` 마다 기억하는 diff와 옛 판(`lag_service.py` 의 `KeptHistory`, `kept_wording_service.py`)이 가장자리다. git 호출은 유지 실행이 읽기 범위 밖에서 하지만 읽기 전용 환경을 이름으로 청한다([build-sync.md](build-sync.md) §git 프로세스).

원고 읽기는 빈 파일과 읽기 실패를 구별한다. 읽기에 실패한 유지·POST 트랜잭션은 원본 묶음을 저장하지 않으며, GET은 재동기화하지 않고 항상 저장된 레코드를 돌려준다. 실패를 빈 anchor나 0인 동기화 시각으로 바꾸지 않는다.

재동기화 저장·파생 Markdown·휴지통의 실행 주체는 요청이 아니라 `pins/maintenance.py`다. 시작과 완료 후 60초 주기에 더해 2초마다 열린 문서의 핀 대상 파일·main 파일과 핀 집합 변경용 `pins.jsonl`의 mtime_ns·size·inode만 검사한다. 변화 없으면 본문을 읽지 않는다. 바뀐 것이 이 실행이 방금 끝낸 핀 쓰기뿐이면 실행하지 않는다(`OwnWrite`). 그 쓰기가 같은 잠금 안에서 이미 줄을 다시 맞추고 `pins.md`를 그렸으므로, 또 하면 다음 쓰기만 기다린다. 처음 보는 파일을 가리키는 핀이 생겼거나 `pins.md`를 쓰지 못했으면 실행한다. 그 밖의 변화가 있으면 단일 실행, 변경 없으면 무쓰기, 준비 후 교체·실패 원복을 지킨다. 위치·rev는 저장 뒤 함께 노출하며 HTTP와 디스크 위치 모두 검사 간격 + 실행 시간만큼 늦을 수 있다. 뷰어는 이미 `pins_rev` 변경 때만 목록을 다시 읽는다. 출처: [ADR-0028](../adr/0028-saved-pin-positions.md) 결정 1–4. 로그는 별도 제한을 두며 메모리 캐시·bounded Git 읽기만 예외다. 세부 한도와 독자 등록의 비용은 [api.md](api.md) §GET의 영속 무효과, [build-sync.md](build-sync.md) §요청과 독립된 핀 유지에 있다. [ADR-0027](../adr/0027-get-write-guard.md)의 승인된 B를 구현한 경계다.

원고 수정 시각을 재는 주체도 요청이 아니라 원고 감시다(`builds/service.py`의 `watch_sources`). 문서 요약을 답하는 GET은 문서마다 "물은 시각" 숫자 하나를 메모리에 적을 뿐이다. 스레드를 시작하지 않고 파일을 쓰지 않는다. 그 숫자를 보고 일하는 감시는 기동이 시작한 스레드이고 읽기만 한다(`stat`, 폴더 읽기, 화면 빌드의 `.fls`). 불변식 10이 막는 것은 GET이 상태 폴더와 원고 트리를 바꾸거나 그런 작업을 예약하는 일이므로, GET이 읽기를 앞당겨 달라고 알리는 것은 그 안에 있다. 요청이 훑으면 폴링의 지연이 원고의 크기와 뷰어의 수를 따르기 때문에 요청 밖에 둔다. 감시의 값은 답의 근거가 아니다. 감시가 멈추거나 밀리면 요청이 직접 잰다([build-sync.md](build-sync.md) §원고 변화 감지). 출처: [ADR-0053](../adr/0053-manuscript-watch.md) D2·D6·D7.
