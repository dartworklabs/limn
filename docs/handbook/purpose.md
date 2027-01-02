# 목적과 범위

Limn은 LaTeX·Typst 원고, HWP·Word 문서, 벡터 그래픽을 PDF로 띄우고 Markdown 문서와 텍스트 문서(일반 텍스트·소스 코드)는 원문에서 바로 그려, 그 위에 핀을 찍는 리뷰 도구다. 사람이 브라우저에서 PDF나 그린 문서 위에 핀(메모)을 찍으면, 에이전트(또는 다른 사람)가 그 핀을 보고 원고나 그림의 해당 자리를 고치고 핀을 닫는다. 범위를 LaTeX 원고와 벡터 그래픽으로 둔 결정은 [ADR-0011](../adr/0011-figure-documents.md) D1이고, 여기에 Markdown 문서를 더한 결정은 [ADR-0025](../adr/0025-html-document-surface.md) D1, 텍스트 문서를 더한 결정은 [ADR-0029](../adr/0029-text-documents.md) D1·D2, HWP·Word 문서를 더한 결정은 [ADR-0090](../adr/0090-office-documents.md)이다.

## 줄이는 비용

- **위치 찾기 비용.** "3쪽 둘째 문단 수식 아래"를 사람이 설명하고 에이전트가 TeX 소스에서 헤매는 시간을 줄인다. LaTeX는 SyncTeX로, Typst는 배치 지도로 PDF 좌표를 원본 파일과 줄 번호로 바꾼다. HWP·Word에서는 줄 번호 대신 문단 번호를 쓴다.
- **맥락 전달 비용.** 에이전트가 작업할 때 이전 코멘트와 해결 상태(`open`·`closed`·`acknowledged`)를 `pins.md` 파일 하나로 한눈에 읽을 수 있게 한다.
- **협업 마찰.** 사람과 사람, 사람과 에이전트가 같은 뷰어에서 핀을 보고, @멘션으로 알림을 주고받으며, 누가 작업 중인지(`assignee`, `claimed_by`)를 드러낸다.

## 대상 사용자

- **주 사용자 (사람 저자):** 브라우저에서 PDF를 보며 수정 요청 핀을 찍고, 에이전트의 작업 결과(diff, 변경된 PDF)를 검토한다.
- **에이전트 (소프트웨어):** CLI나 HTTP API로 핀 목록을 읽고, TeX 원고를 수정한 뒤 핀을 닫는다.
- **공동 저자 (사람):** 같은 인스턴스에 접속해 코멘트를 남기고 답글을 달며 검토한다.

## 지원 범위

- Typst 원고는 [전용 컴파일러](build-sync.md#typst-빌드)로 PDF와 위치 지도를 함께 만든다.
- LaTeX 원고: `latexmk` 또는 `pdflatex`/`xelatex`/`lualatex` 기반 빌드. SyncTeX(`.synctex.gz`)가 나오는 환경.
- HWP·Word 문서: `.hwp`·`.hwpx`·`.docx` 파일 하나. 화면은 rhwp나 LibreOffice가 그리고 핀은 문단을 가리킨다([build-sync.md](build-sync.md#hwpword-문서)). 원본은 사람이 한글·Word로 고치거나 에이전트가 `limn para`로 고친다([operations.md](operations.md#문단-고치기-limn-para)).
- 벡터 그래픽: 그림 저장소가 그림을 PDF(그림 한 장이 한 쪽)로 렌더하고 요소 지도(`.limnmap.json`)를 함께 낸 그림. Limn은 렌더하지 않고 두 파일을 가져온다([build-sync.md](build-sync.md) §그림 문서). 인스턴스 소유자가 빌드 명령을 정한 그림 문서는 그 명령을 돌린 뒤 가져온다([build-sync.md](build-sync.md) §그림 문서의 빌드 명령). 지도 형식은 [api.md](api.md) §그림 요소 지도 (`limn-figure-map/1`)에 있다.
- Markdown 문서: `.md` 파일 하나. 빌드도 변환도 없이 뷰어가 원문을 그리고(CommonMark와 GFM의 표·취소선, 문서 맨 앞의 YAML 머리 정보는 원문 줄 그대로, TeX 수식은 KaTeX로, 흐름도와 시퀀스 다이어그램은 Mermaid로), 핀은 그 파일의 줄을 가리킨다([viewer.md](viewer.md) §Markdown 화면). 원문은 1 MiB까지 그린다.
- 텍스트 문서: 닫힌 확장자 목록(`.txt`·`.py`·`.json`·`.yaml`·`.bib` 등 48개, [instances.md](instances.md) §여러 문서 (`DOCS=`))에 드는 파일 하나. 파싱도 구문 강조도 없이 뷰어가 원문 줄을 그대로 고정폭으로 보이고, 핀은 그 파일의 줄을 가리킨다([viewer.md](viewer.md) §텍스트 화면). 원문은 1 MiB까지 그린다.
- 네트워크: 로컬 루프백(`127.0.0.1`), 사설망(`tailscale serve`), 인증 리버스 프록시 뒤.
- 브라우저: 최신 데스크톱 브라우저 (Chromium, Firefox, Safari).

## 다루지 않는 상황

- 컴파일되지 않는 원고: PDF가 없으면 핀을 찍을 수 없다. 먼저 빌드가 성공해야 한다.
- SyncTeX가 없는 LaTeX 빌드: PDF 좌표에서 TeX 소스 위치를 역변환할 수 없다. 핀은 찍히지만 파일·줄 정보가 빈다.
- 사용자가 이미 파일과 줄 번호를 알고 있다면 서버를 띄우는 비용이 낭비다. 바로 고친다.
- Typst의 외부 패키지 자동 설치와 변경 비교 PDF는 지원하지 않는다.
- 옛 Word 형식 `.doc`, 암호가 걸린 문서, 배포용 HWP 문서는 받지 않는다. HWP·Word의 화면은 한글이나 Word와 줄바꿈이 다를 수 있어 조판을 확인하는 데에는 맞지 않는다.
- 요소 지도가 없는 그림(사진, 받은 래스터 그림)은 그림 문서가 아니다. 보기 전용 PDF로 띄운다.
- Markdown 문서의 원시 HTML, 원격·트리 밖 그림, 각주 같은 확장은 그리지 않는다. 수식은 그리지만, 그리지 못하는 수식은 TeX 원문으로 보인다([ADR-0036](../adr/0036-markdown-drawn-math.md) D2). 머리 정보의 YAML은 파싱하지 않는다. Quarto·R Markdown·AsciiDoc·Org·reStructuredText·Jupyter는 받지 않는다([ADR-0032](../adr/0032-markdown-front-matter.md)).
- 확장자가 목록에 없는 파일과 확장자 없는 파일(`Makefile`, `LICENSE`)은 문서로 받지 않는다. 따로 화면이 생길 수 있는 `.ipynb` 와 흔히 비밀을 담는 `.env`·`.pem`·`.key` 도 목록에 없다.

## 하지 않는 일

- **공개 인터넷에 직접 열지 않는다.** 신원 방식·에이전트 토큰·멤버 역할은 있지만, 로그인 화면(OIDC)이나 초대 링크는 없다. 사설망(`tailscale serve`)이나 인증 프록시(`--auth trusted-proxy`) 뒤에서만 노출한다.
- **원고를 서버가 직접 고치지 않는다.** 고치는 것은 에이전트나 사람이고, 서버는 위치와 요청을 기록한다.
- **VPN이나 조정 서버를 제품으로 운영하지 않는다.** 테일넷은 지원하는 자체 호스팅 방법 중 하나일 뿐이다.
- **그림을 렌더하지 않는다.** 렌더는 그림 저장소의 코드가 한다. Limn이 그 코드를 돌리는 길은 인스턴스 소유자가 그림 문서에 정한 빌드 명령 하나뿐이고, 저장소가 지목하는 명령은 돌리지 않는다([build-sync.md](build-sync.md) §그림 문서의 빌드 명령). SVG를 래스터화하지도 않는다. 화면에는 그림 저장소가 낸 PDF만 그린다.

## 진실 소스

"지금 값이 무엇인가"를 물을 때 어디가 정답인지 영역별로 정리한다. Handbook이 모든 영역의 정본은 아니다. 직접 절차를 소유하는 영역과, 다른 정본을 가리키는 안내판 역할만 하는 영역을 구분한다.

| 영역 | 현재 정답이 있는 곳 | Handbook의 역할 |
| --- | --- | --- |
| 서버 동작·비즈니스 규칙 | 코드 [`src/limn/__init__.py`](../../src/limn/__init__.py) 패키지와 그것을 고정하는 테스트. 기능 소유권과 공통 경계는 [architecture.md](architecture.md) §현재 구조 | 안내판. 규칙의 이유와 중요한 값(한도·시간·임계치)을 [domain.md](domain.md), [build-sync.md](build-sync.md)에 설명한다 |
| 뷰어 화면 규칙 | `src/limn/viewer/`의 파일과 `src/limn/viewer/tests/test_viewer.py`의 `Frontend*` 가드 | 안내판. 규칙과 근거는 [viewer.md](viewer.md) |
| 에이전트 계약 (`pins.md`, HTTP API) | [api.md](api.md)가 계약 문서이고, 코드가 그 계약을 구현한다. 둘이 어긋나면 결함이다 | **정본.** 계약을 바꾸려면 이 문서부터 바꾼다 |
| 에이전트 작업 절차 | [SKILL.md](../../skills/limn/SKILL.md) | 안내판 |
| 핀·빌드·사람·권한 데이터 | 인스턴스의 상태 디렉터리 (`pins.jsonl`, `pins.seq`, `builds.json`, `people.json`의 멤버와 역할, `tokens.json`의 토큰 해시, `events.jsonl` 등) | 안내판. 파일 배치는 [operations.md](operations.md) §상태 파일 배치 |
| 인스턴스 설정 | 머신의 `~/.config/limn/<이름>.env` | 안내판. 키 목록은 [instances.md](instances.md) |
| 런타임 의존성·지원 파이썬 | [`pyproject.toml`](../../pyproject.toml), [`uv.lock`](../../uv.lock) | 안내판 |
| 구조·불변식 | Handbook [architecture.md](architecture.md) | **정본** |
| 검증 절차와 합격 기준 | Handbook [verification.md](verification.md). 실행 증거는 CI 로그 | **정본** |
| 변경 절차 | Handbook [workflow.md](workflow.md), 기여 조건은 [CONTRIBUTING.md](../../CONTRIBUTING.md)와 [CLA.md](../../CLA.md) | **정본** |
| 코딩 규칙 | 팀 스킬 `code-implement`, `code-testing`, `code-security` | [code-style-roadmap.md](code-style-roadmap.md)가 Limn의 적용 경계와 현재 검증 범위를 설명한다 |
| 현재 설계의 이유 | 각 Handbook topic의 본문 | **정본.** 현재 규칙과 그 이유·감수한 비용을 본문에 완결해 적는다 |
| 결정의 경위와 출처 | [`docs/adr/`](../adr/index.md)의 번호 기록과 [index](../adr/index.md) | 안내판. ADR은 결정 당시의 맥락과 대안을 보존할 뿐 현재 값의 정본이 아니다. 절차는 [workflow.md](workflow.md) §결정 기록 |
| 보안 정책·신고 | [SECURITY.md](../../SECURITY.md) | 안내판 |
| 릴리스 기록 | [CHANGELOG.md](../../CHANGELOG.md), git 태그 `v*` | 안내판 |

> **주의**
>
> 코드와 Handbook 설명이 어긋나면 어느 쪽이 옳은지 추측해서 고르지 않는다. 동작 영역이면 코드와 테스트를 확인하고, 계약 영역이면 [api.md](api.md)를 기준으로 코드가 결함인지 판단한다. 판단이 서지 않으면 멈추고 사람에게 묻는다.
