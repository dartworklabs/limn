---
handbook_format: markdown
catalog_schema: 1
---

# Limn System Handbook

Limn을 처음 쓴다면 [사용 안내서](../README.ko.md)에서 [첫 핀 남기기](../README.ko.md#첫-핀-남기기)부터 시작한다. 설치와 실행 방법은 [한국어 README](../../README.ko.md)와 [영어 README](../../README.md)에도 있다.

이 Handbook은 Limn의 동작과 설계 근거를 설명한다. 하려는 일에 맞춰 필요한 절부터 읽을 수 있다.

- **원고 검토** — [기기별 조작법](viewer.md#조작-한눈에) · [핀 찾기](viewer.md#목록-구획) · [변경 보기](viewer.md#변경-보기)
- **여러 논문을 한 주소에서** — [홈 켜기](home.md#설치와-수명) · [논문 추가](home.md#논문-추가) · [쓰던 인스턴스 옮기기](home.md#쓰던-인스턴스-옮기기) · [백업](home.md#백업)
- **서버 운영** — [서버 실행](operations.md#실행-인자) · [테일넷에서 공유](operations.md#tailscale-serve-뒤에서) · [새 원고 추가](instances.md#새-원고-추가)
- **에이전트 연동** — [핀 처리 절차](../../skills/limn/SKILL.md) · [HTTP API와 `pins.md` 형식](api.md)

> **핵심**
>
> 무엇의 현재값이 어디에 있는지 모르겠으면 [purpose.md](purpose.md) §진실 소스부터 본다. 구조를 바꾸기 전에는 [architecture.md](architecture.md) §멈춤 신호를 확인한다. 코드를 쓰기 전에는 팀 코딩 스킬과 [code-style-roadmap.md](code-style-roadmap.md)의 Limn 적용 경계를 확인한다.

## 목록

아래 순서가 처음 읽는 사람을 위한 읽기 순서다. role 열의 `purpose`·`architecture`·`verification`은 반드시 있어야 하는 세 책임이 어느 파일에 있는지 표시한다.

<!-- handbook-catalog:start -->
| role | file | responsibility | read or update when |
| --- | --- | --- | --- |
| purpose | [purpose.md](purpose.md) | Limn이 줄이는 비용, 사용자, 범위, 영역별 진실 소스 | 처음 읽을 때, 현재값의 정본 위치가 헷갈릴 때 / 제품 범위나 정본 위치가 바뀔 때 |
| architecture | [architecture.md](architecture.md) | 현재 구조(기능 소유권과 공통 경계), 의존 방향, 채택한 설계 축, 불변식, 멈춤 신호 | 코드를 놓을 자리를 고르거나 의존성·저장·보안 경계를 건드리기 전 / 구조 단위·불변식·채택값이 바뀔 때 |
|  | [domain.md](domain.md) | 핀 용어, 상태와 전이, 역변환·범위 사다리·읽을 때 계산하는 줄 핀의 상자·그림 문서의 요소 pick·anchor 재동기화·읽을 때 계산하는 요소 위치, 저장소 안전성, 작성자 귀속, 여러 문서 서버 규칙(보기 전용 PDF·그림 문서·Markdown 문서·텍스트 문서와 그 사다리), 알려진 제약 | 핀 규칙이나 위치 계산을 고치기 전 / 상태·전이·위치 규칙·한도가 바뀔 때 |
|  | [viewer.md](viewer.md) | 뷰어 조작 요약, 레이아웃, 패널, 상태 표시, 협업 UI, 디자인 토큰·컴포넌트, 벡터 렌더링·확대, Markdown 화면(줄 대응·링크 관문·한도), 텍스트 화면(줄 그대로·사다리·한도), 숨은 문자 표시, 번역 짝(연결 스위치·같은 문단 전환·짝 자리·원문이 앞선 문단), 화면 쪽 제약 | 뷰어 HTML·CSS·JS를 고치기 전 / 화면 규칙이나 가드 테스트가 바뀔 때 |
|  | [build-sync.md](build-sync.md) | 동기·비동기 재빌드, git pull, 자동 동기화 폴링, 위치 추정 est, 응답 다이어트, 보기 전용 PDF 감시, 그림 문서 가져오기와 빌드 명령, 빌드 없는 Markdown·텍스트 문서 | 빌드·동기화·추정 코드를 고치기 전 / 빌드 상태나 폴링 규칙이 바뀔 때 |
|  | [api.md](api.md) | 에이전트 계약: HTTP API 전체, 요청 경계, 핀 레코드 스키마, pins.md 형식, 그림 문서의 pick·핀, 그림 요소 지도 형식, Markdown·텍스트 문서의 핀, `pins.md` 의 숨은 문자 줄, 판정 핀과 판정 낱말 파일 형식 | 에이전트 연동을 만들거나 요청 처리를 고치기 전 / 경로·필드·상태·pins.md 형식이 바뀔 때 |
|  | [operations.md](operations.md) | 서버 하나 실행: 요구 환경, 실행 인자, 포트, 보안 제약, tailscale serve, systemd, 상태 파일 | 서버를 띄우거나 운영 문제를 볼 때 / 실행 인자·상태 파일·보안 제약이 바뀔 때 |
|  | [instances.md](instances.md) | 원고별 인스턴스 관리자: limn 명령, 설정 키, 문서 탭, 업데이트·되돌리기, 포트, 환경 변수 | 인스턴스를 추가·업데이트·제거할 때 / limn 명령·설정 키·유닛 템플릿이 바뀔 때 |
|  | [home.md](home.md) | 서버 하나에서 여러 논문을 여는 `limn home`: 신원과 명단, 논문 추가와 수명, 전달, 빌드 격리, 백업, 가져오기, 에이전트 연결 | 홈을 켜거나 고치기 전 / 홈의 명령·경로·저장 형식·보안 경계가 바뀔 때 |
| verification | [verification.md](verification.md) | 게이트별 측정 대상·적용 조건·실행·합격 기준·보장 범위, 없는 게이트 | PR 전과 리뷰할 때 / 테스트·CI 단계·합격 기준이 바뀔 때 |
|  | [workflow.md](workflow.md) | 설계에서 릴리스까지의 변경 흐름, 예외 경로, PR·CLA, 릴리스 | 작업을 시작하거나 PR·릴리스를 할 때 / 절차나 기여 조건이 바뀔 때 |
|  | [code-style-roadmap.md](code-style-roadmap.md) | 팀 코딩 스킬의 Limn 적용 경계와 현재 검증 범위 | 코드를 쓰거나 리뷰하기 전 / 적용 경계나 검증 범위가 바뀔 때 |
<!-- handbook-catalog:end -->

## 파일 지도

어느 경로를 고치면 어느 topic을 함께 봐야 하는지 적는다. 전체 파일 목록이 아니라 의미 있는 경로만 담는다.

<!-- handbook-filemap:start -->
| 경로 패턴 | 책임 | 수정 trigger | 갱신 주체 |
| --- | --- | --- | --- |
| `src/limn/pins/**` | 핀 값·전이·레코드·저장·조회 reader와 독립된 60초 유지·2초 원고 변경 검사(`maintenance.py`)·문맥·멘션·변경 범위와 여섯 동작. 읽기 전용 reader가 실행 동안 쓰는 저장된 줄의 파싱 기억(`store.py`의 `KeptLines`·`KeptPinReader`). 순수 판단과 I/O는 같은 기능 안에서 의존 방향으로 구별한다. 빌드가 선택한 요소 사실의 pick 응답과 원고 사다리 단계(`location/figure.py`), 그림 핀의 요소 필드 모양(`element.py`), 읽을 때 계산하는 `mark`·`el_sync`와 줄 핀의 `boxes`(`listing/projection.py`), 줄 범위가 PDF에서 차지하는 영역의 정방향 SyncTeX 호출과 묻는 줄 고르기(`location/source.py`)·거르기·여백·조각 합치기(`location/mark_boxes.py`), pins.md의 그림 핀 행(`listing/render.py`), 제안 수정의 필드 모양과 상태(`suggestion.py`)와 그 판단(`editing/rules.py`)·`suggest_state`(`listing/projection.py`)·`## 제안 문안` 절(`listing/render.py`), 판정 필드를 읽는 규칙과 쪽 전체 대상(`verdict.py`)·판정 핀 만들기와 편집의 판단(`editing/rules.py`)·pins.md의 판정 표시(`listing/render.py`), 파일 종류별 주석 줄(`location/tex_lines.py`의 `comment_marker`)을 포함한다 | 상태·전이·위치·쓰기·알림·pins.md 변경 | domain.md, api.md, build-sync.md, architecture.md |
| `src/limn/pins/pairing/**` | 번역 짝: 맞춤 블록 나누기(`block_rules.py`)·번역해도 남는 토큰과 무게(`token_rules.py`)·견줄 만한 블록끼리의 점수(`overlap_rules.py`)·문단 맞춤과 짝 자리·상수(`align_rules.py`)는 순수 모듈이고, 문서 읽기(`reading_service.py`)·`limn-pairs/1` 파싱과 다음 바이트(`link_parse.py`)·`pairs.json` 읽기(`link_queries.py`)·실행의 맞춤 기억과 연결 쓰기·짝 자리 계산·목록의 기억(`service.py`)·HTTP 입력과 답(`input.py`·`http.py`·`place_answer.py`·`routes.py`). 원문이 앞선 문단의 판정(`lag_rules.py`)과 문단이 하는 말(`wording_rules.py`)은 순수 모듈이고, 그 git 읽기(`git_queries.py`), `HEAD` 마다 기억하는 diff(`lag_service.py`), 글이 그대로인 커밋을 가리는 옛 판 읽기(`kept_wording_service.py`)가 가장자리다 | 블록·토큰·맞춤 규칙과 상수, 목록의 판정·한도·다시 계산하는 때, 연결 파일 형식, 짝 경로·필드·오류 코드, `pins.md` 의 번역 짝 줄·목록 절 변경 | domain.md, api.md, build-sync.md, architecture.md, skills/limn/** |
| `src/limn/builds/tex_rules.py`, `src/limn/builds/tex_container_service.py`, `src/limn/builds/tex_sessions_service.py`, `src/limn/platform/tool_route.py`, `src/limn/builds/tex_image/` | LaTeX 도구를 호스트에서 돌릴지 Docker 컨테이너에서 돌릴지의 판단, 컨테이너의 시작·마운트·수명, 짧은 도구를 열어 둔 세션으로 보내는 경로, 이미지의 Dockerfile과 컨테이너 안에서 도구를 돌리는 `run.pl`·`serve.pl` | `--tex` 규칙·격리·이미지 패키지 변경 | build-sync.md, operations.md |
| `src/limn/builds/sealed_copy_service.py`, `src/limn/platform/build_turns.py` | 논문 여럿을 둔 서버의 봉인한 빌드: 저장소와 밖으로 나가는 링크가 없는 원고 사본, 프로세스끼리 나누는 빌드 자리 | 사본에서 빼는 것, 자리의 순서와 수 변경 | build-sync.md, home.md |
| `src/limn/builds/office_*.py`, `src/limn/builds/office_image/`, `src/limn/platform/docx_marking.py`, `src/limn/platform/docx_colours.py` | HWP·Word 문서를 그리는 도구를 고르고 돌리는 일, 이미지의 Dockerfile과 스크립트, 도구의 배치 정보와 글자색을 문단 지도로 바꾸는 파서 | 도구 판, 이미지, 지도 규칙 변경 | build-sync.md, verification.md, operations.md |
| `src/limn/platform/paragraphs.py`, `src/limn/platform/paragraph_parts.py`, `src/limn/platform/hwp_text.py`, `src/limn/platform/hwpx_text.py`, `src/limn/platform/docx_text.py`, `src/limn/platform/ole.py`, `src/limn/platform/xml_paragraphs.py`, `src/limn/platform/zip_parts.py`, `src/limn/platform/open_fields.py` | HWP·HWPX·DOCX 파일에서 번호 순서의 문단을 읽는 파서와 한도. 읽지 못한 문서를 빈 문서로 답하지 않는다 | 문단을 세는 규칙(저장된 핀이 움직인다), 한도, 형식의 지원 범위 변경 | build-sync.md, domain.md |
| `src/limn/paragraph_edit/**` | 서버 밖에서 문단 하나를 고치는 `limn para`: 형식별 바이트 수정, 결과 대조, 백업과 잠금 | 명령의 인자·종료 코드, 고치는 범위, 거절 조건 변경 | operations.md, `skills/limn/references/hwp-word-pins.md` |
| `src/limn/builds/**` | 빌드 결과·산출물·원고 지문·이력·DocumentFacts·컴파일·PDF 감시·원고 수정 시각의 측정과 원고 감시(`source_mtime_store.py`의 `shown_src_mtime`·`watch_src_mtime`, `service.py`의 `watch_sources`)·그림 지도 파싱/가져오기·그림 문서의 빌드 명령 실행(`figure.py`의 `command_build`)과 요청 응답. 소비자별 완성 질의(`queries.py`·`contracts.py`), 화면 빌드의 쪽 이름·크기의 실행별 기억(`page_folder_store.py`의 `PageFolderCache`), 지도 사본의 실행별 파싱 캐시(`published_maps.py`의 `BuildMapCache`)와 요소 고르기·사다리·따라가기 규칙(`figure_map.py`), 줄 범위의 상자를 한 답에 묶어 내주는 질의(`queries.py`의 `BuildQueries.boxes`)와 그 실행별 캐시(`mark_store.py`의 `RangeBoxCache`)·목록이 기다리지 않은 상자를 뒤에서 재는 일(`mark_store.py`의 `MarkBacklog`)를 포함한다 | 빌드 상태·파일 선택·실행·실패 문구 변경 | build-sync.md, api.md, architecture.md |
| `src/limn/collaboration/**` | 평탄한 참여자 사실의 병합·후보 조회·실제 변경 뒤 사람 기록 연결, `Notice`의 수신자 필터·직렬화·이벤트 파일·멘션 알림·폴링 | 사람 조회·이벤트 순서·기록·알림 변경 | api.md, viewer.md, architecture.md |
| `src/limn/documents/**` | 문서 탭·meta·목차 조회와 순수 목차 파서, 문서 옆 판정 낱말 파일의 자리·검사된 제한 읽기·순수 파서와 docs·meta의 `verdicts` 필드(`verdicts.py`) | 문서 응답·폴링·목차·판정 낱말 형식 변경 | api.md, domain.md, viewer.md, build-sync.md |
| `src/limn/documents/assets.py`, `src/limn/documents/http.py` | Markdown 문서가 보이는 원고 트리의 그림 읽기 `GET /api/asset`(`http.py` 의 `asset`): 정규화된 경로만 받는 규칙, 형식 시그니처, 래스터 머리의 가로·세로, 8 MiB·8192×8192 화소 한도, 그림 응답의 정책(`sandbox`)·CORP·ETag, 바뀌지 않은 그림의 304를 stat 하나로 답하는 실행별 내용 태그 표(`AssetTags`). 남이 쓴 글이 같은 출처에서 무언가를 불러오게 하는 보안 경계 | 경로 규칙·형식·한도·응답 헤더·역할 변경 | api.md, architecture.md, viewer.md, verification.md, SECURITY.md |
| `src/limn/revisions/**` | Git 이력(그림 문서는 빌드가 답한 파일 목록의 범위)·핀 닫힘 참조 해석·변경 후보 선택·diff 파싱·핀 범위 귀속·격리 비교 PDF·캐시·실패 응답, 브라우저가 그리는 문서 파일의 두 쪽 읽기(`source_service.py`, `GET /api/revision-source`: 등록한 경로, 1 MiB, `git_line_starts`), HWP·Word 문서의 문단 비교(`paragraph_compare.py`)와 읽지 못한 쪽의 까닭(`paragraph_service.py`) | 비교 실행·범위·응답·캐시·두 쪽 읽기 변경 | api.md, architecture.md, verification.md |
| `src/limn/sync/**` | 원격 main 감시·pull 순서·빌드 소유자가 답한 발행 커밋에 따른 재빌드 선택·정착 판단 | 동기화 거절·감시·재빌드 변경 | build-sync.md, api.md |
| `src/limn/administration/**` | 토큰·멤버·문서 인자·이관·인스턴스 셸·systemd 템플릿·계정별 자동 업데이트와 복구 | 명령·설정 키·유닛·업데이트 흐름 변경 | instances.md, operations.md, api.md |
| `src/limn/home/**`, `src/limn/home_server.py`, `src/limn/runtime/home_*.py`, `src/limn/web/unix_listener.py`, `src/limn/administration/home_*.py`, `src/limn/administration/instance_home.sh` | 홈: 신원과 명단, 논문 목록과 수명, 전달, 저장소 받기, 백업, 가져오기, 관리자 명령, 홈 화면 | 홈의 경로·필드·명령·저장 형식·보안 경계·화면 변경 | home.md, architecture.md, SECURITY.md, README, skills/limn/** |
| `src/limn/connect/**` | 사용자 컴퓨터의 `limn connect`(홈 연결, 토큰 파일, 스킬 설치 안내)와 `limn mcp`(MCP 메시지·도구·홈 호출), 홈이 `/mcp`로 내는 같은 도구와 안내 글 | 연결 명령, 토큰 파일 자리, MCP 판이나 도구, 홈 API의 모양 변경 | instances.md, api.md, home.md |
| `src/limn/administration/tailnet_helper_service.py` | 관리자가 root 소유로 설치하는 `limn-tailnet`. 운영자가 아닌 계정이 자기 서버의 테일넷 항목을 열고 내리게 하며, 무엇을 거절하는지도 여기서 정한다. 표준 라이브러리만 쓴다 | 여는 대역, 소유 판정, 거절 조건, 설치 위치 변경 | instances.md, operations.md |
| `src/limn/administration/document_claims_*.py` | 저장소 뿌리의 문서 담당 선언 `.limn/claims.json`(`limn-claims/1`): 저장소 뿌리 찾기와 검사된 읽기(`service`), 순수 파서와 출처 비교(`parse`), 문서마다의 담당 판단(`rules`), 서버 기동의 거절·경고(`startup_claims`)와 인스턴스 셸의 `check`·`status`·`entry`·`hint` | 선언 형식·문서 식별·주소 비교·거절과 경고 문구 변경(형식은 더하기만 한다) | instances.md, operations.md, api.md, architecture.md, skills/limn/** |
| `src/limn/viewer/**` | HTML·CSS·JS·번역·마크·브랜드 파일·조립·화면 제공 경로 | 화면 동작·조각 순서·번역·캐시 정책 변경 | viewer.md, api.md, verification.md |
| `src/limn/viewer/js/markdown/view.ts`, `src/limn/viewer/js/markdown/rules-links.ts`, `src/limn/viewer/css/md-surface.css`, `src/limn/viewer/md-parse.mjs` | Markdown 문서를 원문에서 그리는 화면: 파싱 worker와 한도, Limn 자체 규칙(머리 정보, 수식 인식), 번들한 KaTeX로 수식 그리기와 그리지 못할 때의 되돌림, DOM으로만 짓기(렌더러는 그리기 문맥 `RenderContext` 를 받고 문서 화면의 문맥은 `MARKDOWN_VIEW`), 줄 대응, 링크 관문(허용 목록, 등록 문서로 가는 링크와 그 방문 기록, 트리의 그림 링크), 원고 트리의 그림(상대 경로 풀기, 늦게 불러오기, 읽던 자리, 디스크에서 바뀐 그림 다시 묻기), 그린 글의 숨은 문자 상자, 고르기·사다리·표시·목차, 원문 줄 보기. 남이 쓴 글을 뷰어의 출처에서 그리는 보안 경계 | 그리기·링크 관문·그림·한도·줄 대응·고르기 변경, 블록 종류(`BLOCK_KINDS`, 핀 `md:<블록>`) | viewer.md, architecture.md, api.md, verification.md, 스킬의 `references/markdown-text-pins.md` |
| `src/limn/viewer/js/revisions/view-rendered-compare.ts`, `src/limn/viewer/css/md-compare.css` | Markdown 문서의 변경 보기 [그린 비교]: 두 쪽을 Markdown 화면의 렌더러로 제 그리기 문맥에서 짓기(그 문맥은 수식을 그리지 않는다), 블록과 열쇠(숨은 문자 상자·머리 정보·수식 글자 포함), 대응·고침·옮김과 일의 한도, 한 단 배치와 낱말 표시, 바뀐 곳 이동, 핀의 블록 테두리, 그림 안내와 그릴 수 없을 때의 안내 | 비교 규칙·배치·한도·안내 변경 | viewer.md, api.md, verification.md |
| `src/limn/viewer/js/revisions/view-paragraph-diff.ts`, `src/limn/viewer/js/revisions/rules-paragraph-diff.ts` | HWP·Word 문서의 변경 보기: 패치에서 바뀐 문단 읽기와 짝짓기, 이전·이후 글과 낱말 표시, 이웃과 빈 문단, 비교할 글이 없을 때의 문장. 카드와 말풍선도 같은 그리기를 쓴다 | 문단 비교의 모양·짝짓기·한도·문장 변경 | viewer.md, api.md |
| `src/limn/viewer/js/text/view.ts`, `src/limn/viewer/css/text-surface.css` | 텍스트 문서를 원문 줄 그대로 보이는 화면: 줄 span과 걸림, 한도와 이름 보기(Markdown 원문 줄 보기와 함께 쓰는 `srcLines`), 숨은 문자·줄 끝 알림, 고른 줄 → 문단 → 들여쓰기 블록 사다리, 안내 말. 파싱하지 않고 DOM으로만 짓는다 | 텍스트 화면의 그리기·사다리·한도·안내 변경 | viewer.md, domain.md, api.md, verification.md |
| `src/limn/viewer/js/split/**`, `src/limn/viewer/css/split.css`, `src/limn/viewer/js/markdown/flow-apart.ts` | 나란히 보기: 읽기 전용 옆 칸을 열고 닫기, 머리(문서 고르개·쪽 표시·확대·본문 검색·자리 바꾸기·닫기), PDF 문서의 쪽 그림과 원문 문서 그리기(Markdown은 문서 화면과 다른 파서·그리기 문맥에서 짓는다. 변경 보기의 [그린 비교]도 같은 장치를 쓴다), 질의가 있을 때 가져오는 PDF와 독립 검색, 문서마다 보던 자리, 놓는 모양과 손잡이, 주소의 `side`, 가벼운 폴링 뒤 다시 그리기, 번역 짝의 짝 문서 먼저 열기와 `[짝 자리로]`(`split/flow-pair.ts`). 주 칸의 상태를 바꾸지 않는다 | 옆 칸의 그리기·검색·자리·배치·주소 변경, 번역 짝 기능과의 이음매 | viewer.md, verification.md |
| `src/limn/viewer/js/access/**`, `src/limn/viewer/css/access.css` | 소유자의 접근 관리 화면: [⋯]의 항목과 대화상자, 멤버 구획과 테일넷 구획, 관리 모드로의 전환 화면. 소유자에게만 그리고 서버가 거절할 컨트롤은 문서에 두지 않는다. 쓰기는 `/api/members/*`·`/api/access/managed`로만 보낸다 | 이 화면의 구획·컨트롤·전환 요약·거절 표시 변경 | viewer.md, api.md, verification.md |
| `src/limn/viewer/js/platform/hidden-chars.ts`, `src/limn/pins/suggestion.py` | 보이지 않거나 글 순서를 바꾸는 문자의 목록과 예외, 이름 상자·글자 이름 표시(뷰어), 제안이 더한 숨은 문자의 셈(`pins.md`, `suggestion.py` 의 `HIDDEN_RANGES`). 두 목록은 `tests/architecture/test_hidden_chars.py` 가 묶는다. 리뷰 화면이 원문과 다르게 보이지 않게 하는 보안 경계다 | 목록·예외·표시하는 곳·`pins.md` 숨은 문자 줄 변경 | viewer.md, api.md, skills/limn/**, verification.md |
| `src/limn/runtime/documents.py`, `src/limn/administration/instance_documents.sh` | 문서 종류와 능력, 그리고 텍스트 문서로 받는 닫힌 확장자 목록(서버의 `TEXT_SUFFIXES` 와 셸의 `DOC_TEXT_SUFFIXES` 두 벌, `tests/architecture/test_text_suffixes.py` 가 묶는다) | 문서 종류·능력·받는 확장자 변경(확장자는 더하기만 한다) | instances.md, operations.md, domain.md, purpose.md, skills/limn/** |
| `src/limn/runtime/**` | 시작·설정·실행별 문서·잠금·캐시·감시 수명·사용 신호·고정 상태 경로 | 실행 수명·설정·문서 경로 변경 | architecture.md, operations.md, domain.md |
| `src/limn/security/**` | 신원·Host/Origin·역할·권한 발급·사람 사실·감사·인증 안내. 닫힌 보안 값과 그 파서는 `values.py`(`Role`·`ManagedAccess`·`AuthorityScope`, `valid_login`·`is_role`·`role_value`)에, 판단은 `access.py`(`identify`·`admit`·`check_read`·`check_role`·Host/Origin)에 있고 `access.py`가 값을 다시 내보낸다. `people.json` 의 형식·읽기·쓰기와 멤버 편집·마지막 `owner` 규칙·한 번 잡는 트랜잭션은 `people_store.py`, 접근 플래그 파일 `access.json` 은 `access_store.py`, 멤버 변경과 관리 모드 전환의 연산은 `access_service.py`, 그 경로들의 요청·응답과 경로 묶음은 `http.py`·`routes.py` | 신뢰·권한·사람 기록·감사·관리 모드 변경 | architecture.md, api.md, operations.md, viewer.md, verification.md, SECURITY.md |
| `src/limn/platform/tailnet.py` | 소유자에게 보이는 테일넷 후보 목록의 전송: 그 기기의 `tailscaled` LocalAPI를 표준 라이브러리로 읽고(리눅스 유닉스 소켓, 맥의 포트·토큰 파일), 타임아웃·본문 상한·실행별 짧은 기억을 두며, 실패를 모두 "목록 없음 + 이유"로 돌려준다. 읽기만 하고 누가 사람인지는 판단하지 않는다 | 전송·후보·한도·실패 이유 코드 변경 | api.md, operations.md, SECURITY.md, verification.md |
| `src/limn/platform/**` | 원고 핸들(크기를 제한한 읽기 `read_bounded` 포함)·원고 밖 고정 이름 파일의 같은 검사 읽기(`read_file_bounded`)·원자적 쓰기·실패 원복 교체·파일 잠금·읽기 효과 범위(`effects.py`)·제한된 진단(`diagnostics.py`)·Git 프로세스·서버에 보내는 요청(`server_call.py`)·토큰 파일 읽기(`private_token.py`)·숫자와 텍스트 장치·`match`의 마지막 팔 `assert_never`(`never.py`) | 파일 접근·프로세스 인자/환경·JSON 값 판정 변경 | domain.md, build-sync.md, architecture.md |
| `src/limn/web/**` | 공통 HTTP 처리기·요청 경계 협력자·요청 파서·응답·경로 계약 | 요청 한도·디스패치·공통 오류 형식 변경 | api.md, architecture.md |
| `src/limn/server.py`, `src/limn/cli.py`, `src/limn/__main__.py` | 실행 자원 생성·기능 조립·명령 전달 | 시작/종료 연결·기능별 조립 계약 변경 | architecture.md, operations.md, 연결된 기능 topic |
| `src/limn/*/__init__.py` | 진입점과 다른 슬라이스의 테스트가 import하는 기능 표면, 요청한 값만 불러오는 지연 export | 진입점이 import하는 이름·테스트용 export·기능 소유권 변경 | architecture.md, code-style-roadmap.md, verification.md |
| `tools/check_boundaries.py`, `tests/architecture/test_boundaries.py` | 기능 사이의 import 금지·진입점 import 승인 목록·테스트용 export 목록·승인된 importer가 없는 표면 이름·경계 코드의 기능 의존 검사 | import 해석·소유권·검증 규칙 변경 | verification.md, architecture.md |
| `tools/check_fitness.py`, `tools/fitness-baseline/*`, `tests/architecture/test_fitness.py` | 파일 이름과 경로가 정하는 모듈 역할과 역할별 규칙(import·I/O·`isinstance`·`limn.web`·원시 타입, `cast`·무시 주석·와일드카드 `case`·함수의 분기 수)의 검사와 슬라이스별 기준선 | 역할 어휘·역할 규칙·검토한 별칭·기준선 변경 | code-style-roadmap.md, verification.md, architecture.md |
| `tools/check_types.py`, `tests/architecture/test_type_gate.py` | basedpyright 타입 게이트의 두 플랫폼 실행, 오류를 적어 두는 파일의 거부, 검사기 설정의 보장 시험 | 타입 규칙·끈 규칙 변경 | code-style-roadmap.md, verification.md |
| `src/limn/vendor/**` | 번들한 PDF.js, markdown-it(번들에 든 의존성의 고지 `licenses/` 포함), KaTeX(모듈·스타일시트·글꼴), Pretendard 글꼴 조각과 스타일시트, Lucide 출처 | 버전 교체·파일 추가 | viewer.md, api.md, architecture.md, 해당 vendor README, `THIRD_PARTY_NOTICES.md` |
| `src/limn/**/tests/**`, `tests/**` | 소유 패키지의 동작과 교차 기능 계약·구조 게이트 | 검사 추가·이동·합격 기준 변경 | verification.md |
| `package.json`, `package-lock.json`, `tsconfig.json`, `tools/strict_ratchet.py`, `tools/strict-baseline.json`, `src/limn/viewer/types/*` | 뷰어 JS 타입 검사 도구와 그 설정·선언(서버와 휠에 들어가지 않는다) | 검사 범위·도구 버전·전역 선언 변경 | viewer.md, verification.md |
| `pyproject.toml`, `uv.lock`, `.github/workflows/*`, `.github/dependabot.yml` | 지원 Python·의존성·수집/패키징·병렬 실행·정적 게이트·CI 액션 고정과 갱신 | 실행 환경·검증 구성 변경 | architecture.md, verification.md, workflow.md |
| `skills/limn/**` | 에이전트 절차 계약(영어). `SKILL.md`는 모든 핀에 쓰는 절차, `references/`는 핀 종류·상황별 절차 | 에이전트 행동 규칙 변경. 글을 고치면 그 SHA-256을 `src/limn/administration/skill_editions.txt`에 더한다 | api.md, instances.md |
| `src/limn/administration/skill_stub.md` | `limn connect`가 두는 안내 파일. 설명은 `skills/limn/SKILL.md`와 같다 | 스킬의 설명 변경. 고치면 그 SHA-256을 `skill_stub_editions.txt`에 더한다 | instances.md |
| `docs/handbook/book.json`, `tools/handbook-publish/*` | Handbook 출판 설정과 출판기 | 폰트·도구 버전·출판기 교체 | verification.md |
<!-- handbook-filemap:end -->

## 알려진 공백

- HTML 출판은 로컬 폰트(`.handbook/fonts/`, git 밖)에 기대고, CI에서 출판을 검사하지 않는다. 방법은 [verification.md](verification.md) §7 Handbook 출판에 있다.
- Handbook 안의 `[파일](파일) §절 제목` 참조와 코드 주석의 `docs/handbook/파일 §절 제목` 참조는 [`tests/architecture/test_handbook_refs.py`](../../tests/architecture/test_handbook_refs.py)가 검사한다. 같은 파일 안의 `§절 제목`만 쓴 참조는 검사하지 않는다 ([verification.md](verification.md) §6).
