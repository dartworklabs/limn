# 운영 — 서버 하나 띄우기, 보안, 배포

서버 하나를 직접 띄울 때는 `limn serve`를 쓴다. 원고마다 서버를 상시로 돌리려면 [인스턴스 관리](instances.md)를, 여러 원고를 한 주소에서 열려면 [홈](home.md)을, 공저자에게 화면 조작을 안내하려면 [기기별 조작법](viewer.md#조작-한눈에)을 본다.

> **한눈에**
>
> - **서버 시작** — [요구 환경](#요구-환경) · [예제로 열어 보기](#예제로-열어-보기-limn-demo) · [설치와 버전 교체](#설치와-버전-교체) · [실행 인자](#실행-인자) · [포트 충돌 피하기](#포트-충돌-회피-강제)
> - **여러 문서 열기** — [주소 하나에 탭으로 열기](#여러-문서---doc) · [원고마다 서버 따로 띄우기](#여러-논문-인스턴스를-동시에-띄울-때)
> - **공저자와 공유** — [접근 제어](#접근-제어-인자) · [보안 제약](#보안-제약) · [Host·Origin 검사](#hostorigin-검사) · [테일넷에서 공유하기](#tailscale-serve-뒤에서)
> - **상시 운영** — [인스턴스 유닛 설정](instances.md#유닛-템플릿) · [상태 파일 위치](#상태-파일-배치) · [문제 해결](../README.ko.md#문제-해결)

이 문서는 서버 프로세스 하나의 동작과 운영 규칙을 정한다. 서버 CLI 플래그, 인스턴스 설정 키, 유닛 템플릿, 상태 파일 배치 가운데 하나라도 바뀌면 이 문서를 같은 변경에서 고친다.

IPv4·IPv6 리스너는 바인딩한 주소를 서버 이름으로 쓰며, 듣기 전에 주소를 호스트 이름으로 되찾는 역방향 DNS를 기다리지 않는다. DNS 응답이 늦거나 없어도 이미 정한 로컬 주소에서 기동할 수 있게 하기 위해서다. 실행 정본은 [`web/handler.py`](../../src/limn/web/handler.py)의 `Server.server_bind`이고, 포트가 사용 중이거나 주소가 없으면 실제 바인딩 오류를 그대로 보고한다. 이 서버 이름은 표시용이며 요청의 Host·Origin 허용은 설정과 보안 경계가 별도로 판단한다.

## 요구 환경

서버는 Python 3.10 이상의 표준 라이브러리만 쓴다. 외부 패키지, CDN, 빌드 단계가 없다. 뷰어가 PDF를 벡터로 그릴 때 쓰는 PDF.js는 패키지 안 `src/limn/vendor/pdfjs/`에, 인터페이스 글꼴 Pretendard는 `src/limn/vendor/pretendard/`에 담겨 기본으로 제공된다. 그래서 가상환경 없이 시스템 Python 3.10으로도 돈다. 3.10은 하한이다. 3.9 이하는 `server.py`가 가져오는 `limn.*` 모듈(`match` 문, `typing.TypeAlias`)을 읽지 못해 시작하자마자 `ImportError`나 `SyntaxError`로 멈춘다. macOS의 `/usr/bin/python3`이 3.9다.

로캘의 인코딩이 UTF-8이 아니면(`ko_KR.EUC-KR`, `en_US.ISO-8859-1`) `limn`과 서버는 시작할 때 자신을 Python의 UTF-8 모드로 다시 실행한다. 원고와 파일 이름, 로그가 UTF-8이라서, 그대로 두면 이름이 다른 글자로 읽히고 로캘에 없는 글자를 찍는 순간 서버가 끝난다. `PYTHONUTF8`을 직접 정했으면 그 값을 따른다. 실행 정본은 [`platform/utf8_mode.py`](../../src/limn/platform/utf8_mode.py)다.

재빌드에는 외부 도구가 필요하다.

- `latexmk`
- `synctex`
- `pdftoppm`·`pdfinfo` (poppler의 같은 패키지)
- `pdftotext`
- `rsync` (있으면 쓴다)

실제로 써 본 가장 낮은 판은 Ubuntu 20.04의 것이다. Git 2.25.1, Poppler 0.86.1, latexmk 4.67, TeX Live 2019다. 더 낮은 판을 막지는 않는다. 배포판의 도구만으로 원고를 빌드하고, 고르고, 핀을 달고, 이력을 읽는 것까지 된 곳은 다음과 같다.

| 배포판 | 패키지 |
| --- | --- |
| Debian 11·12, Ubuntu 20.04·24.04 | `git latexmk texlive-latex-extra poppler-utils` |
| Fedora | `git latexmk texlive-synctex texlive-collection-latexrecommended texlive-collection-fontsrecommended poppler-utils` |
| Arch | `git texlive-basic texlive-latex texlive-latexextra texlive-fontsrecommended texlive-binextra poppler` |
| Alpine | `git bash texlive-full poppler-utils` |

Fedora에서는 `synctex` 명령이 TeX 패키지와 따로 있다. 이 명령이 없으면 고른 자리의 줄은 찾지만 쪽 위에 표시가 나오지 않으며, 서버가 시작할 때 그렇게 알린다. Limn의 명령 가운데 `limn wait`와 인스턴스 명령은 `bash`를 쓰는데 Alpine에는 처음부터 있지 않다.

LaTeX 문서에서 `latexmk`가 없으면 `rsync`를 뺀 도구를 Docker 컨테이너에서 돌릴 수 있다([build-sync.md](build-sync.md) §컨테이너의 TeX). HWP와 Word 문서를 그리는 도구도 같은 식으로 컨테이너에서 돈다. 원본 없는 PDF와 그림, Typst 문서에 드는 Poppler도 그렇다([build-sync.md](build-sync.md) §HWP·Word 문서).

회귀 테스트는 처리기의 socketpair와 실제 loopback TCP·자식 프로세스를 함께 쓴다. 저장소 루트에서 다음처럼 실행한다. 검사별 도구 요구와 CI 범위는 [verification.md](verification.md)가 정한다.

```bash
uv run pytest -q -rs
```

## 예제로 열어 보기 (`limn demo`)

`limn demo`는 원고, TeX, Poppler 없이 짧은 Markdown 예제를 연다. 예제에는 열린 핀, 검토 대기 핀, 완료 핀이 하나씩 있다. 서버는 `limn serve`에 `--auth local`을 준 것과 같아서 이 컴퓨터의 루프백 주소로만 열리고, 앞에서 돌다가 Ctrl+C로 끝난다. SIGTERM을 받거나 터미널이 닫혀도 같은 길로 끝난다.

| 선택 | 동작 |
| --- | --- |
| 없음 | 임시 폴더에서 돌고, 끝나면 문서와 핀을 지운다 |
| `--keep <폴더>` | 새 폴더나 빈 폴더에 `source/`와 `state/`를 만들고 끝난 뒤에도 남긴다. 다시 여는 `limn serve` 명령을 알려 준다. 비어 있지 않은 폴더는 거절한다 |
| `--ui-lang ko\|en` | 뷰어 언어와 예제 메모의 언어를 정한다. 생략하면 화면은 브라우저 언어를 따르고 메모는 영어다 |

예제 핀은 저장 파일로 담지 않고 뜬 서버의 HTTP API로 만든다. 저장 형식이 바뀌어도 예제가 낡지 않게 하려는 것이다. 검토 대기 핀을 만드는 데 쓴 에이전트 토큰은 핀을 만든 직후 폐기한다. 실행 정본은 [`administration/demo_service.py`](../../src/limn/administration/demo_service.py)다.

## 실행 인자

전체 인자와 기본값은 `limn serve --help`와 [`runtime/args.py`](../../src/limn/runtime/args.py)의 `serve_parser`와 `ServeOptions`가 정한다. 공통 인자의 거절은 [`runtime/startup.py`](../../src/limn/runtime/startup.py), 문서 선택의 거절은 [`administration/serve_documents.py`](../../src/limn/administration/serve_documents.py)가 정한다. 운영과 안전에 영향을 주는 값은 다음과 같다.

| 선택 | 현재 동작과 이유 |
| --- | --- |
| `--manuscript`, `--main`, `--doc` | 원고 루트를 지정한다. `--main`과 `--doc`을 생략하면 읽을 수 있는 최상위 `.tex` 파일마다 처음 20,000자에서 주석 밖의 `\documentclass`를 찾고, 그런 파일이 없으면 최상위 `.typ` 파일을 찾는다. `\%`로 이스케이프하지 않은 `%`부터 줄 끝까지는 주석이며, 후보가 하나일 때만 기동한다. 이 탐지는 TeX 명령을 실행하지 않으므로 같은 줄의 `\verb!%!` 또는 `\url{a%20b}` 뒤에 클래스 선언이 있으면 놓칠 수 있다. 이때는 `--main`으로 직접 지정한다. `--main`은 원고 폴더 바로 아래의 LaTeX 또는 Typst 메인 파일이다. 하위 폴더의 메인이 심볼릭 링크를 푼 뒤에도 `.tex`이면 `--doc 'main=본문:.::paper/main.tex'`처럼 원고 루트를 복사 범위로 유지하는 형식을 안내한다. `.sty`처럼 `--main`으로 빌드할 수 있는 다른 확장자는 파일이 있는 폴더를 `--manuscript`로 지정하고 파일 이름을 `--main`으로 준다. `.typ`은 Typst 메인으로 받는다. HWP·Word(`.hwp`·`.hwpx`·`.docx`), `.pdf`, `.md`, 그림 지도(`.limnmap.json`), 텍스트 문서의 확장자(`.py`·`.txt` 등. LaTeX 메인일 수 있는 `.bib`·`.sty`·`.cls`·`.bst`는 받는다)를 주면 빌드하지 않고 `--doc <키>=<이름>:<경로>` 꼴을 알리며 기동을 거절한다. 옛 Word 형식(`.doc`)은 `.docx`로 저장하라고 알린다. 메인(찾은 것도)이 심볼릭 링크를 푼 뒤 점으로 시작하는 이름 아래이면 `--doc` 경로처럼 기동을 거절한다. 메인 파일 이름 자체가 점으로 시작해도(`--main .py`, `--main .draft.tex`) 같다. 이전 판은 접미사가 없는 점 파일(`.py`)을 LaTeX 메인으로 받았으므로, 그런 메인으로 등록한 인스턴스는 이 판부터 `limn run` 에서 멈춘다. 파일 이름을 점으로 시작하지 않게 바꾸고(`git mv .py main.tex`) 그 이름으로 등록하면 된다([instances.md](instances.md) §점 파일 메인을 쓰던 설정). 찾을 때 점 파일(`.draft.tex`)은 후보가 아니다. 여러 문서와 Markdown·텍스트 문서는 `--doc`을 쓰며 `--main`과 함께 쓰지 않는다(§여러 문서 (`--doc`)) |
| `--port` | 생략하면 loopback의 18300–18399에서 비어 있는 첫 포트를 고른다. 첫 빌드가 도는 사이 다른 서버가 그 포트를 먼저 열면 다음 빈 포트로 옮기고, 요약과 `pins.md` 에는 실제로 연 포트를 적는다. 대역이 다 차거나 명시한 포트가 사용 중이면 멈춘다(§포트 충돌 회피 (강제)) |
| `--max-connections N` | 양의 정수 N을 주면 리스너별 admitted 연결 수를 제한한다. 생략하면 기존 무제한 입장과 worker 시작 실패 처리를 유지한다. 잘못된 값은 argparse가 리스닝 전에 거부하며 기본 숫자나 별도 숫자 최대값은 없다(§선택형 연결 입장 상한) |
| `--state-dir` | 기본은 `${XDG_DATA_HOME:-~/.local/share}/limn/serve/<slug>`이고 slug는 원고 폴더의 이름과 원고 경로의 해시다. 이름이 길어 255바이트를 넘으면 앞부분만 쓴다. 서로 다른 원고와 worktree의 상태가 섞이지 않게 한다. 상시 인스턴스의 기본 위치는 [instances.md](instances.md)가 정한다 |
| `--tex` / `--tex-image` | `auto` / Limn의 이미지. LaTeX 도구를 호스트에서 돌릴지 Docker 컨테이너에서 돌릴지와 그 이미지를 정한다. `auto`는 `latexmk`가 PATH에 없을 때만 컨테이너를 쓴다. 상시 인스턴스는 `EXTRA_ARGS`로 준다([build-sync.md](build-sync.md) §컨테이너의 TeX) |
| `--build-timeout` | 초로 세는 양의 정수다. `latexmk`와 그림 문서의 빌드 명령은 기본 900초 뒤 프로세스 그룹째 종료하고 빌드를 `fail`로 기록한다. 도는 중에 서버가 Ctrl+C·`SIGTERM`·`SIGHUP`으로 끝나면 그 그룹도 함께 끝낸다. 빌드 명령이 있는 그림 문서의 `ref` 닫기는 이 시간만큼 더 기다릴 수 있다([build-sync.md](build-sync.md) §그림 문서의 빌드 명령) |
| `--dpi` | 양의 정수이고 기본 150이다. PDF 벡터 렌더링 전의 첫 화면과 폴백 PNG에 쓰인다([viewer.md](viewer.md) §벡터 렌더링) |
| `--float-envs` | 기본은 `figure,table,algorithm,equation,align,itemize,enumerate,minipage`다. 이 환경 안의 선택은 범위 사다리의 기본 단계를 환경으로 둔다. 목록 항목 위의 선택은 목록이 여기 있어도 그 항목이 기본이다([domain.md](domain.md) §범위 사다리) |
| `--doc-build KEY=PATH` | 그림 문서 `KEY` 의 빌드 명령이다(반복). `PATH` 는 `--manuscript` 기준 상대 경로이고, 링크를 푼 대상이 원고 트리 안의 실행 가능한 일반 파일이어야 한다. 키가 그 실행의 그림 문서가 아니거나 파일이 어긋나면 기동을 거절한다. 그 그림 문서는 지도가 아직 없어도 기동한다(문서 폴더는 있어야 한다). 출력을 커밋하지 않는 저장소의 새 클론이다. 셸 없이 인자 없이 문서 폴더에서 `--build-timeout` 안에 기동 때(`--no-build` 면 가져온 것이 없거나, 마지막 빌드가 실패했거나, 명령이 밀렸을 때만), `--git-pull` 에서 명령이 밀렸을 때(마지막으로 돈 커밋이나 명령의 경로가 지금과 다르거나 실행이 끊겼을 때), 재빌드 요청 때 돌고, 그 뒤 지도와 PDF를 늘 같은 규칙으로 가져온다. 계약과 한계는 [build-sync.md](build-sync.md) §그림 문서의 빌드 명령, 인스턴스 설정 키는 `DOC_BUILDS` 다. `EXTRA_ARGS`에 넣지 않는다. 이전 버전으로 되돌리면 모르는 인자라 시작이 멈춘다 |
| `--pair SOURCE=TRANSLATION` | 그 실행의 LaTeX 문서 둘을 번역 짝(원문 → 번역문)으로 선언한다(반복). 두 키가 `--doc` 문서에 있고, 서로 다르고, 둘 다 원고에서 빌드하는 LaTeX 문서이고, 한 문서는 짝 하나에만 들어야 한다. 어기면 그 값과 규칙을 대고 기동을 거절한다. 주지 않은 실행은 짝이 없고, `pins.md` 와 API 응답이 짝 기능이 생기기 전과 바이트까지 같다. 인스턴스 설정 키는 `PAIRS` 다([instances.md](instances.md) §번역 짝 (`PAIRS=`)). 연결 값은 상태 폴더의 `pairs.json` 에 있다(§상태 파일 배치). `EXTRA_ARGS`에 넣지 않는다. 이전 버전으로 되돌리면 모르는 인자라 시작이 멈춘다 |
| `--no-build` | 기동 때 [등록한 원고의 발행본](build-sync.md#기동-때-지금-빌드-등록)이 있고 PDF와 쪽 이미지가 있으면 재빌드를 건너뛴다. TeX 도구나 latexmkrc가 바뀐 LaTeX 문서와 서버가 꺼진 동안 고친 Typst 문서는 그 쪽을 보이면서 빌드한다. 같은 키로 다른 원고를 등록하면 이전 쪽을 숨기고 새로 빌드한다. 그림 문서의 빌드 명령도 같은 뜻으로 건너뛰되, 가져온 것이 없거나, 마지막 빌드가 실패했거나, 명령이 밀렸으면(마지막으로 돈 커밋이나 명령의 경로가 지금과 다르거나 실행이 끊겼으면) 돌린다([build-sync.md](build-sync.md) §그림 문서의 빌드 명령) |
| `--home <실행 파일>` | 홈이 논문 서버를 띄울 때만 쓴다. 사람이 적는 인자가 아니다([home.md](home.md) §홈과 논문 서버 사이) |
| `--git-pull` | 원격 main을 fast-forward로 확인하고 빌드 전에 당긴다. 실패·인증·감시 조건은 [build-sync.md](build-sync.md) §재빌드 전 원격 main 당겨오기 (`--git-pull`)가 정한다 |
| `--pdfjs-dir` | 패키지에 든 PDF.js를 다른 디렉터리로 바꾼다. 필수 파일이 없으면 기동 때 경고하고 뷰어는 PNG를 쓴다. 허용된 파일 경로는 [api.md](api.md) §화면·PDF·정적 파일이 정한다 |
| `--allow`, `--no-origin-check` | 사람 입장 목록을 좁히거나 Host·Origin 검사를 끈다. 우회 범위와 경고는 아래에서 설명한다 |
| `--instance-url URL`, `--ignore-claims` | 원고 저장소의 문서 담당 선언(`.limn/claims.json`, [ADR-0058](../adr/0058-document-claims.md))을 따른다. 기동은 문서를 고른 직후, 상태 폴더를 만들기 전에 문서마다 그 문서를 담은 저장소의 선언을 읽고, 다른 인스턴스가 맡은 문서가 있으면 그 주소·라벨과 할 일을 대고 거절한다. 이 서버의 주소는 `--instance-url`(기본 `$LIMN_INSTANCE_URL`, `limn run`이 테일넷에 공개되는 인스턴스에만 테일넷 주소로 채운다. tailscale이 답하지 않으면 설정 폴더에 기록된 테일넷 이름으로 채우고 기동 로그에 그렇다고 남긴다)과 `--public-host` 이름들의 `https` 출처다. 기록은 [instances.md](instances.md) §문서 담당 선언. 둘 다 없는 서버는 선언된 문서의 담당일 수 없다. 다른 인스턴스가 맡은 문서로 거절하면 상태 78로 끝난다. 유닛 템플릿의 `RestartPreventExitStatus=78`이 그 유닛을 다시 시작하지 않고 실패 상태로 두므로, 운영자는 `systemctl --user status limn@<이름>`에서 거절 메시지를 보고 `limn remove <이름>`으로 내리거나 담당을 되돌린 뒤 `limn start <이름>`으로 켠다. 자기가 닿는 주소를 다 알지 못하는 서버(`--auth tailscale` 인데 `--instance-url` 이 없거나, 주소가 하나도 없는 서버)의 거절은 상태 1이다. 선언이 아직 모르는 자기 주소를 가리킬 수 있고, 테일넷 이름이 보이면 다시 시작해 서야 하기 때문이다. `--ignore-claims`는 그 문서를 큰 경고로 알리고 뜬다. 선언 파일을 쓸 수 없으면(형식 위반, 64 KiB 초과, 링크, 읽기 실패) stderr에 큰 경고를 남기고 그 파일이 아무것도 맡지 않은 것처럼 뜬다. 담당 인스턴스가 오타 하나로 내려가지 않게 하려는 것이다. 선언이 있으면 기동 로그에 `claims` 한 줄(이 인스턴스가 맡은 문서 수와 파일)이 남는다. 선언 파일 형식은 [api.md](api.md) §문서 담당 선언 (`limn-claims/1`), 인스턴스 쪽 동작은 [instances.md](instances.md) §문서 담당 선언 |
| `--ui-lang` | 뷰어 화면 언어의 인스턴스 기본값(`ko`·`en`)이다. 주지 않으면 기본값이 없고 브라우저 언어를 따른다. 사람이 [더보기]에서 고른 언어가 늘 이긴다. 거부된 첫 화면도 같은 순서를 쓴다([viewer.md](viewer.md) §뷰어 규칙을 바꿀 때). 인스턴스 설정 키는 `UI_LANG`이다. `EXTRA_ARGS`에 넣지 않는다. 이전 버전으로 되돌리면 모르는 인자라 시작이 멈춘다 |

`--doc` 경로 앞뒤의 공백은 그 이름의 파일이 있을 때만 이름의 일부다. 없으면 떼고 찾는다.

전할 수 없거나 빌드할 수 없는 이름은 시작할 때 거절한다. 거절문은 어느 이름이 왜 안 되는지와 그 이름을 댄다.

- 문서의 표시 이름이나 `--label` 이 UTF-8이 아니면 거절한다. 원격 저장소 이름에서 온 기본 이름표는 거절하지 않고 그 바이트 자리에 U+FFFD를 둔다.
- 원고 폴더, 문서, 상태 폴더의 경로에 UTF-8이 아닌 바이트나 줄을 끝내는 문자가 있으면 거절한다([domain.md](domain.md) §파일 이름을 가리는 법).
- LaTeX 메인의 이름에 백틱이 있거나 접미사를 뺀 이름이 241바이트를 넘으면 거절한다(`limn.platform.tex_names.main_name_fault`). latexmk가 백틱을 받지 못하고, TeX이 메인 옆에 쓰는 `<이름>.synctex(busy)` 가 파일 이름의 한계 255바이트를 넘는다. 둘 다 빌드 로그로는 까닭을 알 수 없다. `%`·`$`·`~` 처럼 TeX이 받지 않는 다른 글자는 빌드 로그가 말한다.

`--allow`와 `--members-only`는 **관리 모드가 아닌 인스턴스에서만** 입장을 정한다. 상태 폴더의 `access.json`이 관리 모드를 켜 두었으면 둘은 무시되고 `people.json`이 정본이다(아래 '접근 제어 인자'와 §상태 파일 배치). 아래 설명은 관리 모드가 아닌 인스턴스의 동작이다.

`--allow`를 지정하면 `Tailscale-User-Login` 헤더가 **있는데** 목록 밖인 요청은 `403`을 받는다. 신원 헤더 없이 루프백 `Host`로 온 요청(에이전트의 `curl`)은 목록을 거치지 않고, loopback 에이전트가 켜져 있을 때만 들어온다(아래 '접근 제어 인자' 소절). 토큰을 단 요청도 목록을 거치지 않는다. 신원 헤더 없이 `*.ts.net` `Host`로 온 요청은 `--allow`·`--members-only` 설정과 무관하게 `403`이다. tailscale은 **태그 장치**와 funnel 요청에 신원 헤더를 붙이지 않으므로, 이런 요청을 로컬로 치면 목록을 우회할 수 있기 때문이다. `--tailnet-agent`는 이런 요청을 `로컬/에이전트`로 받게 하지만, 목록이 있으면 여전히 막힌다.

`--no-origin-check`는 앞의 프록시가 `Host`나 `Origin`을 예상 밖의 값으로 넘겨 UI 요청이 `403`으로 거부될 때만 쓴다. `tailscale serve`의 MagicDNS 짧은 이름이나 `*.ts.net`이 아닌 사용자 도메인, 그리고 `Host`를 보존하게 고칠 수 없는 루프백 HTTP 프록시(§Host·Origin 검사)가 그런 경우다. 뒤의 경우는 화면은 열리고 변경(POST)만 `403`이다. 이 인자는 `Host`·`Origin`·`Sec-Fetch-Site` 검사를 모두 끈다.

`--git-pull`의 자동 동기화가 더러운 작업 트리, 분기, 업스트림 없음 같은 이유로 막히면 뷰어 화면에 사유를 표시한다.

### 선택형 연결 입장 상한

`limn serve --max-connections N`은 직접 서버 CLI에서 켜는 선택형 제어다. 운영 수요와 호스트 한도를 재지 않은 설치에 숫자를 강요하지 않도록 기본은 꺼져 있다. N은 양의 정수이며 변환할 수 없거나 0 이하인 값은 시작 전에 사용법 오류로 끝난다. `RunConfig.max_connections`는 생략을 명시적 `None`으로 전달한다. 생략하면 기존 `Server`·`Server6`를 그대로 쓴다. 인스턴스 관리자 키나 서비스 템플릿은 이 옵션을 자동 전개하지 않는다. 출처: [ADR-0016 D1](../adr/0016-optional-connection-admission.md#d1-생략하면-기존-동작인-명시적-선택).

켜면 리스너가 worker 생성 전에 예약한 pending 연결, 요청을 처리하는 active 연결, 다음 요청을 기다리는 idle keep-alive 연결을 모두 센다. 본문을 읽지 않고 거절한 연결도 클라이언트가 닫을 때까지, 길어도 30초 동안 센다([api.md](api.md) §요청 형식과 경계). 소켓의 물리적 정리가 확인된 뒤에만 자리를 한 번 돌려준다. 리스너별 불투명 owner와 재사용하지 않는 generation이 다른 리스너나 오래된 정리의 잘못된 반환을 막는다. 상한에 찬 새 소켓은 HTTP를 읽거나 worker를 만들거나 기다리지 않고 즉시 EOF 또는 reset으로 닫힌다. HTTP 상태·JSON 오류·새 `reason`은 없으며 프록시가 이를 변환하거나 재시도하는 방식은 Limn의 계약이 아니다. 커널 backlog와 거부 중인 소켓은 admitted 수 밖이라 N은 전체 FD 한도가 아니다. 입장 뒤 신원·역할·본문·오류와 소켓 시간 제한(30초, 본문과 응답 전체는 크기에 따라 더. [api.md](api.md) §요청 형식과 경계)은 그대로다. 출처: [ADR-0016 D2–D3](../adr/0016-optional-connection-admission.md#d2-http-전송이-소켓-수명의-lease를-소유한다).

실제 `Thread.start()` 호출 전임이 소유 경계에서 증명되고 소켓 정리가 확인된 실패만 자리를 반환하고 입장을 재개한다. 실제 호출 뒤의 모든 시작 예외나 확인할 수 없는 정리는 입장을 막고 listener를 닫으며, 기존 runtime 정리 뒤 프로세스를 0이 아닌 값으로 끝낸다. 예외 종류나 thread 이벤트만으로 native 실행이 없었다고 판단할 수 없기 때문이다. pending worker는 handler 진입을 막고 이미 claimed인 worker의 자리는 자기 정리 또는 프로세스 종료까지 보유한다. 부모가 소켓을 닫았다고 불확실한 자리를 먼저 반환하지 않는다. 후속 close·logging·coordination·정리 오류는 처음 원인을 보존한다. 출처: [ADR-0016 D4](../adr/0016-optional-connection-admission.md#d4-실제-threadstart-호출-이후의-모든-시작-예외는-실패-종료한다).

이 실패 종료는 같은 프로세스의 다른 요청·daemon 빌드·비교 작업을 끊을 수 있다. 정리는 stop event와 등록 watcher별 한 번의 최대 5초 join을 유지한다. 페이지 렌더의 `ThreadPoolExecutor`는 interpreter exit에서 더 오래 기다릴 수 있고 렌더의 기존 timeout은 600초이므로 5초는 전체 종료 SLA가 아니다. 새 drain·self-restart·자식 정리 정책은 없다. 중단된 작업의 완료·rollback·알림 전달·모든 파생 파일의 동시 일관성을 보장하지 않는다. JSONL 뒤 Markdown이 낡은 경우는 기존 시작 복구가 처리한다([domain.md](domain.md) §저장소 안전성). 출처: [ADR-0016 D5](../adr/0016-optional-connection-admission.md#d5-기존-정리-비용을-수용하고-활성화는-따로-결정한다).

활성화는 운영자가 호스트의 FD·thread 한도, 메모리와 다른 프로세스의 여유, 합법적 동시 수요, 프록시 동작, 되돌리기 예산을 확인한 뒤 따로 결정한다. 권장 N은 정하지 않는다. 옵션을 빼고 다시 시작하면 기존 무제한 설정으로 되돌아간다. 이 연결 제어는 기본 비활성이고 주체별 공정성이나 요청·작업 비용을 제한하지 않으므로 완전한 DoS 대책이 아니다. 남은 공백은 [code-style-roadmap.md](code-style-roadmap.md) §경계 집행과 검증의 한계, 검사 범위는 [verification.md](verification.md) §선택형 연결 입장과 실패 종료가 설명한다.

### 접근 제어 인자

서버는 요청한 사람이 누구인지 가리는 방법을 인스턴스마다 하나 고른다. 이 방법을 **신원 방식**이라 부른다. 에이전트는 API 토큰으로 자신을 밝히고, 사람은 멤버 목록과 역할로 들어올 수 있는 범위와 바꿀 수 있는 일을 좁힌다. 아래 인자를 하나도 주지 않으면 `tailscale` 방식의 기본 동작이다. 테일넷에서 닿는 사람은 누구나 들어와 `editor`가 되고, 헤더 없는 루프백 요청은 에이전트다. 실행 정본은 [`src/limn/runtime/args.py`](../../src/limn/runtime/args.py)의 인자 정의, [`src/limn/runtime/startup.py`](../../src/limn/runtime/startup.py)의 `access_options`, [`src/limn/security/access.py`](../../src/limn/security/access.py)의 `identify`·`admit`·`check_role`이다.

| 인자 | 기본값 | 설명 |
| --- | --- | --- |
| `--auth` | `tailscale` | 신원 방식. `tailscale`·`local`·`trusted-proxy` 가운데 하나다. 방식별 동작은 바로 아래 표 |
| `--no-agent-loopback` / `--agent-loopback` | `tailscale`에서 켜짐 | 신원 헤더도 토큰도 없는 loopback 요청을 에이전트(`로컬/에이전트`)로 볼지 정한다. 폐지 예정인 동작이라 서버가 시작 때와 첫 요청 때 경고를 남긴다. `--no-agent-loopback`이면 끄고 그런 요청은 `401`이다. `local`·`trusted-proxy`·loopback이 아닌 `--bind`에서는 늘 꺼져 있고, 거기서 `--agent-loopback`을 주면 시작을 거부한다. 이 기기를 부른 요청(루프백 `Host`)에만 해당한다 |
| `--tailnet-agent` | 끔 | `tailscale serve`를 거쳐 온 신원 헤더 **없는** 요청(`Host`가 `*.ts.net`이나 `--public-host`, 예: 태그 장치)도 에이전트로 본다. 끄면(기본) 그런 요청은 토큰을 쓰라는 안내와 함께 `403`이다. 켜 두면 신원 없이 테일넷 주소에 닿는 누구나(태그 장치, 공용 CI 노드) 핀을 바꿀 수 있다. loopback 에이전트가 켜져 있어야 하고, `--no-agent-loopback`·`--auth local`·`--auth trusted-proxy`·loopback이 아닌 `--bind`와 함께 주면 시작을 거부한다. 기동 로그에 폐지 예정 경고가 남는다. 인스턴스 설정 키는 `TAILNET_AGENT=1`이다 |
| `--bind` | `127.0.0.1` | 들을 주소(IPv4·IPv6·`localhost`). loopback이 아니면 `--auth trusted-proxy`나 `--i-know-this-is-insecure` 없이는 시작을 거부한다. loopback이 아닌 바인드는 신원 방식을 밝힌 `warning` 줄을 기동 로그에 찍는다 |
| `--i-know-this-is-insecure` | 꺼짐 | `tailscale`·`local`인데도 loopback이 아닌 `--bind`로 띄운다. 큰 경고가 찍힌다. 완전히 믿는 망에서만 쓴다 |
| `--public-host` | 없음 | 인스턴스에 닿는 공개 호스트 이름 `이름[:포트]`. 여러 번 주거나 쉼표로 잇는다. 이 이름을 `Host`로, 같은 출처의 `Origin`(`https`, 포트를 안 주면 443)으로 받는다. `GET /pins.md`의 기준 주소로도 쓴다 |
| `--trusted-proxies` | `127.0.0.1,::1` | `trusted-proxy` 방식이 신원 헤더를 믿는 요청 상대의 IP·CIDR 목록(쉼표) |
| `--proxy-user-header` / `--proxy-name-header` / `--proxy-email-header` | `X-Forwarded-User` / `X-Forwarded-Preferred-Username` / 없음 | `trusted-proxy` 방식이 읽는 헤더 이름. 사용자 헤더는 필수다. 이메일 헤더를 주면 값이 있을 때 이메일이 로그인이 된다 |
| `--members-only` | 꺼짐 | `people.json`(`limn member add`)이나 `--allow`에 있는 사람만 들인다. 나머지는 `403`이고 `people.json`에 기록하지 않는다. 토큰과 로컬 소유자는 늘 들어온다. `people.json`을 쓸 수 없는 동안은 `--allow`에 있는 사람만 들인다(§상태 파일 배치). 관리 모드인 인스턴스에서는 이 인자가 무시된다(바로 아래) |
| `--local-user` | `$USER`, 없으면 `owner` | `--auth local`에서 소유자의 로그인 |
| `--agent-token-file` | `$LIMN_AGENT_TOKEN_FILE`, 없으면 없음 | 이 머신의 에이전트가 이 인스턴스의 토큰을 두는 파일. `limn run`이 `<설정 폴더>/<이름>.token`을 환경 변수로 넘긴다. 서버는 **읽지 않고** 있는지만 본다. 파일이 있으면 `pins.md` 인증 안내 줄과, 헤더 없는 loopback 에이전트가 꺼졌을 때 이 기기의 헤더 없는 요청이 받는 `401` 메시지가 그 파일을 쓰라고 알려 준다([api.md](api.md) §인증). 기동 로그의 `auth` 줄에 경로와 `present`·`absent`가 찍힌다 |

세 신원 방식은 신원을 읽는 곳과 그 밖의 요청을 다루는 방식이 다르다.

| 방식 | 신원을 읽는 곳 | 신원이 없는 요청 |
| --- | --- | --- |
| `tailscale` | `Tailscale-User-*` 헤더. TCP 상대가 loopback일 때만 믿는다. `tailscale serve`가 loopback에서 붙기 때문이다 | loopback 에이전트가 켜져 있으면 헤더 없는 loopback 요청은 에이전트다. 그 밖은 `401` |
| `local` | 자기 머신을 쓰는 한 사람. loopback 요청은 모두 소유자이고, 사람이므로 확인(confirm)도 할 수 있다. Tailscale 헤더는 무시한다 | loopback이 아닌 상대는 `401`. 에이전트는 토큰을 써야 한다 |
| `trusted-proxy` | `--proxy-*-header` 헤더. 요청이 `--trusted-proxies`에서 왔을 때만 믿는다 | 유효한 토큰이 없으면 `401` |

`trusted-proxy`는 믿는 주소에서 온 헤더를 그대로 신원으로 삼는다. 서버가 확인할 수 없는 것이 셋이고, 띄우는 사람이 맞춰야 한다.

- **사용자 헤더와 이메일 헤더는 앞단이 요청마다 덮어쓴다.** 이메일 헤더를 주면 그 값이 로그인이 되므로 둘은 같은 무게다. 방문자가 보낸 같은 이름의 헤더를 그대로 넘기는 앞단이면 누구나 소유자가 된다.
- **이름 헤더도 앞단이 덮어쓴다.** 그러지 않으면 방문자가 자기 이름을 정한다. 앞단이 이름 헤더를 쓰지 않으면 `--proxy-name-header`에 사용자 헤더와 같은 이름을 준다. 로그인과 역할은 이름 헤더에 기대지 않는다.
- **믿는 주소에서 다른 길로 닿지 않는다.** 기본값 `127.0.0.1`을 믿으면 그 기기의 다른 계정과, 그 포트를 가리키는 `tailscale serve`나 다른 프록시도 믿는 것이 된다. 여러 사람이 쓰는 기기라면 앞단을 다른 기기에 두고 그 주소만 믿는다.

어느 방식이든 `Authorization: Bearer <토큰>`을 받는다. 토큰은 `limn token create`로 만든다. 유효한 토큰은 신원 헤더보다 앞선다. 틀리거나 폐기된 토큰은 다른 신원으로 넘어가지 않고 곧바로 `401`이다.

> **핵심**
>
> 바인딩 기본값은 `127.0.0.1`이다. loopback이 아닌 `--bind`(예: `0.0.0.0`)는 인증 리버스 프록시 뒤에서 `--auth trusted-proxy`로 띄울 때만 받는다. 그 밖에는 서버가 시작을 거부한다. `--i-know-this-is-insecure`로 넘길 수 있지만 크게 경고한다. 근거는 아래 '보안 제약' 절이다.

**관리 모드에서 `--allow`와 `--members-only`는 무시된다.** 상태 폴더의 `access.json`이 관리 모드를 켜 두었으면 입장은 `people.json`만으로 정해지고 이 두 인자는 판정에 들어오지 않는다. 명단에 줄이 없는 사람은 `--allow`에 있어도 `403`이고, 명단이 비면 아무도 들어오지 못한다. 전환이 설정 파일의 `--allow`·`MEMBERS_ONLY` 키를 지워 주지는 않으므로 그 인자는 그대로 남아 있고 기동 로그가 무시된다고 말한다. 전환 자체는 소유자가 뷰어에서 누르며 판올리기만으로는 일어나지 않는다(§상태 파일 배치, [api.md](api.md) §입장). 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D1.

기동 로그에는 `auth` 줄이 찍힌다. 신원 방식, 토큰 수, loopback 에이전트 켬·끔, (loopback 에이전트가 켜져 있으면) tailnet 에이전트 켬·끔, members-only 여부가 이 한 줄에 모인다. 관리 모드면 같은 줄에 `access managed (people.json decides)`가, 쓸 수 없는 `access.json`이면 `access.json unusable (header-identified people refused)`가 붙는다. 관리 모드인데 `--allow`나 `--members-only`가 주어져 있으면 그 아래에 어느 인자가 무시되는지 말하는 `warning` 줄이 한 줄 더 찍힌다. 관리 모드가 아닌데 `--allow`가 비어 있지 않고 그 항목이 모두 로그인으로 받아들여지지 않으면(공백이 낀 항목, 예약어 `local`·`agent:…` 등 — 쉼표 대신 공백으로 나눈 오타가 흔하다) `--allow holds no login that can be admitted (rejected: …)` 경고가 한 줄 찍히고 거절된 항목이 나열된다. 그 목록은 아무도 들이지 못하지만 서버는 기동한다. 항목이 하나라도 받아들여지면 경고하지 않고, 관리 모드·읽을 수 없는 `access.json`에서는 `--allow`를 보지 않으므로 이 경고도 없다.

역할은 `people.json`에 사람마다 적는다. 역할별로 할 수 있는 일은 다음과 같다.

- `viewer`: 읽기와 `/api/pick`·`/api/revision-build`·`/api/update/check`만 한다.
- `agent`: 확인(confirm), 소유자 전용 작업, 판정 핀 만들기·지우기·되살리기, 업데이트 확인을 빼고 전부 한다. 토큰으로 들어온 주체는 늘 이 역할이다.
- `editor`: 소유자 전용 작업을 빼고 전부 한다. 역할이 적히지 않은 사람의 기본값이다.
- `owner`: 전부 한다. 즉시 설치(`POST /api/update/apply`)만은 계정 운영자가 따로 지정한 소유자가 한다([api.md](api.md) §정식 버전 확인과 설치).

즉시 설치 말고 소유자 전용 변경 HTTP 엔드포인트는 여섯이다. `POST /api/clear`(확인 본문 필요), 휴지통의 영구 삭제 `POST /api/pins/{id}/purge`, 그리고 멤버 관리 넷 — 전환 `POST /api/access/managed`(확인 본문 필요)와 `POST /api/members/add`·`/role`·`/remove`다. 그 가운데 멤버를 바꾸는 **셋**(`/api/members/add`·`/role`·`/remove`)은 관리 모드인 인스턴스에서만 받고, 아니면 `409 not_managed`다. **전환은 그 상태를 요구하지 않는다** — 관리 모드를 켜는 동작이라, 접근 관리의 네 쓰기 가운데 관리 모드가 아닌 인스턴스에서 받는 것은 이 하나다. 나머지 둘(`POST /api/clear`와 휴지통의 영구 삭제)은 접근 관리와 무관하게 어느 인스턴스에서나 돈다. 읽기 가운데 소유자만 보는 경로는 `GET /api/access`(멤버 목록과 들일 수 있는 사람)와, 지정한 소유자만 보는 `GET /api/update/status` 둘이다. 토큰과 그 밖의 설정은 그대로 CLI와 파일 수준이다(`limn token`). 화면은 `viewer`·`editor` 역할만 줄 수 있고 `owner`·`agent`는 `limn member`로만 만든다. 명령과 역할 표는 [instances.md](instances.md) §접근: 토큰과 멤버, HTTP 쪽 계약은 [api.md](api.md) §인증에 있다. 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D6·D9.

**테일넷 후보 목록의 한도 세 값.** `GET /api/access`가 보여 줄 후보를 모을 때 서버는 이 기기의 `tailscaled`를 로컬 API로 한 번 읽는다([api.md](api.md) §테일넷 후보 목록). 그 읽기에 걸린 값은 셋이고, 각각 까닭이 있다.

| 값 | 지금 | 왜 이 값인가 |
| --- | --- | --- |
| 한 번 읽기의 예산 | **1초** | 그 읽기는 소유자 전용 GET **안에서** 돈다. 데몬이 멈춰 있으면 그만큼 요청을 붙잡으므로, 로컬 데몬이 밀리초로 답한다는 전제에서 가장 짧게 둔다. 이 값은 벽시계 상한이 아니다 — 머리말을 보낸 뒤 본문이 멈추는 응답은 답을 받기 전에 걸어 둔 읽기 제한에 걸리므로 한 번 읽기가 **약 두 배까지** 걸릴 수 있다. 조금씩 들어오는 본문은 예산 시점에 끊는다 |
| 응답 본문 상한 | **4 MiB** | 상대가 로컬 데몬이어도 답은 한도 아래에서 읽는다. peer가 수백인 상태 문서가 수백 KB이므로 이보다 큰 답은 상태 문서가 아니고, 한도가 없으면 잘못 도는 데몬 하나가 서버의 메모리를 먹는다 |
| 답을 기억하는 시간 | **5초** | 패널을 여닫거나 변경 뒤 다시 읽는 일이 잇따르므로, 한 번 읽은 답(실패도 함께)을 이만큼 돌려써 두 번 누름이 두 번 읽기가 되지 않게 한다. 기억은 실행마다 하나이고 디스크에 쓰지 않으며, 새로 고치는 스레드는 없다 |

세 값은 요청을 멈추지 않게 하는 한도이고 목록의 내용이나 정확도와는 무관하다. 고칠 때는 값과 함께 위 까닭이 달라졌는지 적는다. 실패를 "목록 없음 + 이유"로 돌려주는 규칙은 [api.md](api.md) §테일넷 후보 목록에 있다.

## 여러 문서 (`--doc`)

논문 저장소 하나에 문서가 여럿일 수 있다. 본문, 답변서, 커버레터, 하이라이트, 보기 전용 리뷰어 코멘트 PDF, Markdown으로 쓴 계획이나 노트, 그림 스크립트·참고문헌·설정 같은 텍스트 파일이 그런 예다. 이때 뷰어 하나와 주소 하나로 띄우고 문서를 골라 본다. 데스크톱은 PDF 영역 위 선택기를 쓰고, 좁은 모바일 화면은 기존 도구 줄의 문서 버튼을 쓴다. 설계와 근거는 [domain.md](domain.md) §여러 문서다.

> **예시**
>
> 문서 다섯 개를 둔 논문 저장소(이름표 DEMO-B)의 설정이다.
>
> ```bash
> limn serve \
>   --manuscript <저장소 루트> --state-dir <state_dir> --port <port> --git-pull --label DEMO-B \
>   --doc 'ms=본문:manuscript::2nd/2nd_manuscript_en.tex' \
>   --doc 'rr=답변서:submission/review_response/review_response.tex' \
>   --doc 'cl=커버레터:submission/cover_letter/cover_letter.tex' \
>   --doc 'hl=하이라이트:submission/highlights/highlights.tex' \
>   --doc 'sub=제출본 PDF:submission/submission_ready/manuscript.pdf'
> ```
>
> 본문은 `\graphicspath{{./images/}{../1st/images/}}`로 옆 폴더의 그림을 읽는다. 그래서 빌드 루트를 `manuscript/`로 넓히고(`::`) 빌드는 `2nd/`에서 돈다. 나머지 문서는 `.tex`가 있는 폴더 하나로 충분하다.

| 항목 | 규칙 |
| --- | --- |
| 형식 | `<키>=<표시 이름>:<경로>`. 첫 `=` 앞이 키, 그 뒤 첫 `:` 앞이 이름, 나머지가 경로 |
| 키 | `[a-z0-9-]{1,24}`, 중복 금지. URL 해시(`#doc=<키>`), API(`doc=<키>`), pins.md 소절에 쓰인다. 핀 레코드에 남으므로 **한 번 정한 키는 바꾸지 않는다** |
| 이름 | 탭, 목록, pins.md 소절 머리에 보인다. 40자 이하, `:` 없이 |
| 경로 | `--manuscript` 기준 상대(권장) 또는 절대. 어느 쪽이든 `--manuscript` 안이어야 한다. 밖이면 기동에 실패한다. 핀이 가리킬 수 있는 파일은 원고 트리 안뿐이기 때문이다. 심볼릭 링크를 푼 경로가 `--manuscript` 아래에서 점으로 시작하는 이름(`.private/`·`.draft.tex` 등) 아래여도 기동에 실패하고, 오류가 그 이름을 알린다. `::` 의 빌드 루트도 같다. 그런 파일은 원고 트리가 아니어서(§보안 제약) Limn이 읽지 않으므로 문서가 될 수 없다 |
| `x/main.tex` | LaTeX 문서. 빌드 루트(사본으로 복사하는 범위)는 `x/`, 빌드도 `x/`에서 돈다 |
| `root::sub/main.tex` | LaTeX 문서. 빌드 루트는 `root/`, 메인은 `root/sub/main.tex`, 빌드는 `root/sub/`에서 돈다. 메인이 `../`로 빌드 루트 안의 다른 폴더를 읽을 때 쓴다. `::`는 한 번만 쓰고, 메인은 빌드 루트 안에 있어야 한다. 그림 지도에도 쓴다(아래 줄) |
| `x/report.hwp`, `x/report.hwpx`, `x/paper.docx` | HWP·Word 문서. 핀은 문단 번호로 찍힌다. `::` 표기는 받지 않는다. 이 문서 하나만 열 때도 `--main`이 아니라 `--doc`을 쓴다([build-sync.md](build-sync.md) §HWP·Word 문서) |
| `x/file.pdf` | 보기 전용. 재빌드가 없고, 파일이 바뀌면(3초마다 확인) 쪽을 다시 그린다. 핀은 쪽과 영역으로 찍는다 |
| `x/figures.limnmap.json` | 그림 문서. 그림 저장소가 낸 PDF와 요소 지도를 가져온다. 재빌드가 없고, 두 파일이 바뀌고 서로 맞으면(3초마다 확인) 쪽을 다시 그린다. 핀은 그 그림을 그린 코드의 줄 핀이다(코드 줄이 없는 요소는 쪽·영역 핀). `--doc-build` 로 빌드 명령을 정한 그림 문서는 재빌드가 있다. 그 명령을 돌린 뒤 가져온다(§실행 인자) |
| `x/notes.md` | Markdown 문서. 빌드가 없고, 뷰어가 원문을 그린다([viewer.md](viewer.md) §Markdown 화면). 원문을 고치면 몇 초 안에(가벼운 폴링) 다시 그린다. 핀은 쪽 없는 줄 핀이다([api.md](api.md) §Markdown 문서의 핀). 확장자는 `.md` 하나이고 대소문자를 가리지 않는다. `::` 표기는 받지 않는다. 원문은 1 MiB까지 그린다 |
| `x/plot.py`, `x/refs.bib` | 텍스트 문서. 확장자가 닫힌 목록 48개(대소문자 무관, [instances.md](instances.md) §여러 문서 (`DOCS=`))에 드는 일반 텍스트·소스 코드다. 빌드가 없고, 뷰어가 원문 줄을 그대로 보인다([viewer.md](viewer.md) §텍스트 화면). 원문을 고치면 몇 초 안에 다시 그린다. 핀은 쪽 없는 줄 핀이다([api.md](api.md) §텍스트 문서의 핀). `::` 표기는 받지 않는다. 원문은 1 MiB까지 그린다 |
| `root::sub/figures.limnmap.json` | 그림 문서. 문서 폴더(지도 속 코드 경로의 기준)가 `root/`다. 그림 세트가 LaTeX 문서의 빌드 루트 안에 있을 때 그 LaTeX 문서의 `src_mtime` 에서 빠지는 범위도 이 폴더다([build-sync.md](build-sync.md) §원고 변화 감지) |
| 개수 | 12개까지. Alt+1…9는 앞의 아홉 개에 대응한다 |
| 판정 낱말 | 문서 옆의 `<이름>.limnverdicts.json`(메인 파일의 `.tex`·`.pdf`·`.limnmap.json`·`.md`·텍스트 확장자를 바꾼 이름, 예: `x/main.tex` → `x/main.limnverdicts.json`, `x/plot.py` → `x/plot.limnverdicts.json`)이 그 문서의 판정 낱말이다. 단일 문서도 같다. 인자나 설정 키는 없고, 그 저장소가 파일을 커밋하며, 고친 파일은 재시작 없이 다음 읽기부터 쓴다. 형식은 [api.md](api.md) §판정 낱말 파일 (`limn-verdicts/1`) |
| `--doc` 없음 | `--manuscript`·`--main`의 문서 하나(키 `main`)를 띄운다. 상태 폴더는 아래 '상태 파일 배치' 절의 단일 문서 배치다 |
| 기동 빌드 | 여러 문서면 문서마다 백그라운드로 빌드하고 서버는 바로 뜬다. 한 문서가 실패해도 기동은 계속되고, 그 탭이 오류 패널을 보여 준다. `--no-build`는 지금 등록한 원고의 쪽이 이미 있는 문서만 건너뛴다. `--doc` 없이 띄운 LaTeX 문서 하나는 빌드를 기다리고, 실패했을 때 보일 쪽이 없으면 기동을 거절한다. 쪽이 있는 문서라도 TeX 도구나 latexmkrc가 바뀐 LaTeX 문서와 서버가 꺼진 동안 고친 Typst 문서는 그 쪽을 보이면서 다시 빌드한다([build-sync.md](build-sync.md) §기동 때 지금 빌드 등록). 빌드 명령이 있는 그림 문서는 기동 때 명령을 돌린다. `--no-build` 면 쪽이 있고 마지막 빌드가 성공했고 명령이 지금 커밋으로 이미 돈 문서만 건너뛴다. Markdown·텍스트 문서는 빌드하지 않는다 |
| 되돌리기 | `.md` 등록이 없는 판(0.4.47 이하)은 Markdown 문서가 있는 설정으로 시작하지 않는다. 그 판으로 되돌리기 전에 그 문서를 `--doc`(인스턴스는 `limn doc remove`)에서 뺀다. 상태 폴더의 핀은 그대로 읽히고 `pins.md` 의 `## 설정에 없는 문서` 소절로 간다([api.md](api.md) §Markdown 문서의 핀). 텍스트 문서 등록이 없는 판(0.4.50 이하)도 같다. 그 판으로 되돌리기 전에 텍스트 문서를 뺀다([api.md](api.md) §텍스트 문서의 핀) |
| `--git-pull` | 저장소 단위로 한 번 돈다. 두 문서를 동시에 재빌드해도 fetch·merge가 겹치지 않는다. 재빌드 요청 뒤에 시작한 pull이 있으면 다시 당기지 않고 그 결과(`pull.shared: true`)를 쓴다 |

### 그림 문서와 다른 사본

그림 문서가 보여 주는 것은 그림 저장소가 낸 PDF와 요소 지도다. 같은 그림이 디자인 도구(예: Figma)의 프레임이나 원고의 그림 파일로도 쓰이면 그것들은 그림 코드의 사본이고, Limn 은 그 사본을 읽거나 고치지 않는다. 사본을 함께 맞추는 일은 그림 저장소가 맡는다. 그림 핀을 고친 에이전트는 그 저장소의 명령으로 사본을 함께 바꾼다. 원고에 실린 그림이 그림 문서에도 있으면, 원고 문서에서 그 그림 위에 꽂은 핀도 그림 저장소의 도구로 그림 요소까지 찾아갈 수 있다(그림을 배치 크기 그대로 실었을 때 좌표가 1:1 로 맞는다).

Limn 은 디자인 도구의 코멘트를 읽지 않는다. 공저자가 Figma 에 코멘트를 남기는 팀이면, 그림 저장소의 도구가 Figma REST API 로 코멘트를 읽어 그림 요소로 바꾼다. 이때 Figma 개인 토큰이 필요하다.

1. Figma 에서 계정 메뉴(왼쪽 위) → Settings → Security → Personal access tokens → Generate new token.
2. 이름과 만료를 정하고 권한을 켠다. **Comments: Read·Write**(코멘트 읽기와, 고친 뒤 답글)와 **File content: Read**(코멘트를 그림 프레임에 놓기)다. 나머지는 쓰지 않는다.
3. 토큰은 만든 직후 한 번만 보인다. 사람이 그 도구를 돌리는 머신에 직접 저장한다. 채팅이나 저장소에 붙여 넣지 않는다.

   ```bash
   mkdir -p ~/.config/figma && read -rs -p 'Figma token: ' t && printf '%s' "$t" > ~/.config/figma/token && chmod 600 ~/.config/figma/token && unset t
   ```

4. 만료되면 같은 방법으로 새로 만든다. 위 권한보다 넓히지 않는다.

Figma API 로는 코멘트를 해결 처리할 수 없다. 에이전트는 고친 뒤 답글만 달고, 해결 표시는 사람이 누른다. 프레임 자체를 고치는 일은 이 토큰을 쓰지 않는다.

토큰은 Limn 의 접근 토큰(`limn token`)과 별개다. Limn 서버는 이 토큰을 받지도 쓰지도 않는다.

### 단일 문서 인스턴스에 문서를 더할 때

본문을 첫 번째 `--doc main=<이름>:<본문 경로>`로 둔다. 키가 `main`인 LaTeX 문서는 단일 문서와 같은 상태 폴더 루트를 쓴다. 그래서 빌드 이력과 쪽 이미지가 이어지고, `doc` 필드가 없는 핀은 첫 문서(= 본문)로 읽힌다.

> **주의**
>
> 본문에 `main`이 아닌 키를 주면 본문이 `docs/<키>/`에서 새로 빌드된다. 이때 이미 있던 핀의 마크는 한 번 점선(추정)이 된다.

### 인스턴스 관리자와의 계약

여러 논문을 상시로 띄우고 관리할 때는 이 문서가 아니라 **인스턴스 관리자**를 쓴다. 인스턴스 관리자는 `limn add|start|stop|update|list|status|url|snippet|doc|remove` 명령과 systemd 사용자 유닛 `limn@<이름>`으로 이루어지며, 포트·상태 디렉토리·유닛 배선을 자동으로 맞춘다.

다음 내용의 정본은 [instances.md](instances.md)다.

- 논문별 설정 키(`MANUSCRIPT`·`MAIN`·`DOCS`·`DOC_BUILDS`·`PORT`·`STATE_DIR`·`LABEL`·`ACCENT`·`UI_LANG`·`GIT_PULL`·`EXTRA_ARGS`, 파일 `~/.config/limn/<이름>.env`)
- 접근 설정 키(`AUTH`·`AGENT_LOOPBACK`·`TAILNET_AGENT`·`BIND`·`PUBLIC_HOSTS`·`TRUSTED_PROXIES`·`PROXY_*_HEADER`·`MEMBERS_ONLY`·`LOCAL_USER`)
- 서버 머신 에이전트의 토큰 파일(`~/.config/limn/<이름>.token`, `limn token create <이름> --save`)과 `limn run`이 넘기는 `LIMN_AGENT_TOKEN_FILE`
- 문서 담당 선언을 견줄 이 인스턴스의 주소로 `limn run`이 넘기는 `LIMN_INSTANCE_URL`과, `limn add`·`doc add`·`doc build`·`start`의 앞선 거절
- 설정 키와 서버 인자의 대응
- 새 논문 추가·업데이트·제거 절차

서버 쪽 `--doc`/`--main` 인자 자체의 계약(형식, 키 규칙, 경로 규칙)은 위 표가 정본이며 인스턴스 관리자를 써도 바뀌지 않는다.

## 문단 고치기 (`limn para`)

HWP와 Word 문서는 텍스트 편집기로 고칠 수 없다. `limn para`가 핀의 문단 번호로 원본을 읽고 고친다. 서버와 따로 도는 명령이고, `setup` 말고는 Docker가 필요 없다. 인자는 `limn para --help`가 정한다.

```bash
limn para show 보고서.hwp 41-43
limn para set 보고서.hwp 41 --was '지금 글' --text '새 글'
limn para insert 보고서.hwp --after 41 --text '새 문단'
limn para delete 보고서.hwp 42 --was '지금 글'
limn para setup
```

- **그 문단만 바꾼다.** 나머지 바이트는 그대로다. 문단 안에서도 바뀌지 않은 글자는 서식을 지킨다. 넣은 문단은 앞 문단의 모양을 따른다. 문단 끝의 각주·메모 표시, 링크, 필드, 위·아래 첨자의 모양은 따르지 않고 그 앞 글의 모양을 따른다. 앞 문단이 그런 글뿐이면 HWP와 HWPX에서는 문단 스타일의 글자 모양을 쓴다. 링크 바로 앞이나 뒤에 넣은 글은 링크에 들어가지 않는다. 주소나 영문 낱말이 그대로 이어지는 글(`https://a.b`에 붙인 `/c`)만 링크에 남는다.
- **어긋나면 거절한다.** 문단이 `--was`와 다르거나, 파일이 읽기 전용이거나, 그사이 바뀌었거나, 한글을 뺀 워드 프로세서가 파일을 열어 둔 표시(`~$…`, `.~lock.…#`)가 있으면 고치지 않는다. 한글이 연 파일은 표시가 없어 알 수 없으므로 닫고 고친다.
- **고친 뒤 다시 읽는다.** 그 문단 말고 다른 문단의 글이나 자리가 달라졌으면 원본을 바꾸지 않는다.
- **앞 판을 남긴다.** `~/.cache/limn/para-backup/<경로 해시>/`에 문서마다 마지막 20개를 소유자만 읽게 두고, 고칠 때마다 경로를 찍는다. `XDG_CACHE_HOME`이 있으면 그 아래다.
- **함께 쓰는 사람이 그대로 연다.** 새 파일이 옛 파일의 자리에 들어가며 그룹, 권한, 접근 목록(ACL)을 물려받는다. macOS에서는 Python이 접근 목록을 옮기지 못한다. 하드 링크로 만든 다른 이름은 옛 글을 그대로 갖는다. 고치기는 하고, 그 이름을 stderr에 한 줄로 알린다. 같은 폴더의 이름은 그대로 대고, 다른 폴더의 것은 수만 댄다. 심볼릭 링크로 연 파일은 링크가 가리키는 파일을 고친다.
- **고치지 않는 것.** 표의 행과 열, 그림, 수식, 서식, 각주 번호, 계산된 필드의 글(상호 참조, 수식, 날짜 등), 변경 추적이 걸린 글, Word의 글상자, 문서 제목처럼 파일의 다른 곳에 있는 값을 보여 주는 Word 콘텐츠 컨트롤(`w:dataBinding`)의 글이다. 그 글을 바꿔도 Word는 묶인 값을 찍는다. 한글이나 Word로 고친다. 필드와 변경 추적의 바깥 글은 같은 문단이어도 고친다. HWP의 누름틀, 링크, 책갈피, 메모에 든 글은 저자가 쓴 글이라 고친다.

종료 코드는 0이 성공, 1이 거절(아무것도 바뀌지 않음), 2가 잘못 쓴 명령이다. 실행 정본은 [`paragraph_edit/`](../../src/limn/paragraph_edit/para_command_service.py)다.

## 포트 충돌 회피 (강제)

포트에 바인딩하기 전에 그 포트를 쓰는 프로세스가 있는지 먼저 확인한다. 확인 없이 바로 바인딩을 시도하지 않는다.

```bash
ss -ltnp 2>/dev/null | grep ":<port> " || lsof -i tcp:<port>
```

포트가 점유돼 있으면 둘 중 하나를 한다.

1. `--port`를 지정하지 않았다면 서버가 자동으로 다음 빈 포트를 고르게 둔다.
2. 점유 프로세스가 이 도구의 이전 인스턴스인지 확인하고 재사용한다. 같은 `--manuscript`면 기존 서버를 그대로 쓰고 새로 띄우지 않는다.

> **주의**
>
> 서버를 내릴 때 `pkill -f "limn serve"`로 죽이지 않는다. 이 패턴은 자기 자신의 명령줄까지 매칭해 무관한 세션을 죽일 수 있다. 그 포트를 듣는 PID를 찾아 종료한다. `-sTCP:LISTEN`이 없으면 그 포트에 접속해 있는 브라우저까지 나온다.
>
> ```bash
> pid=$(lsof -t -iTCP:<port> -sTCP:LISTEN); [ -n "$pid" ] && kill $pid
> ```

## 설치와 버전 교체

`limn`은 `uv tool install git+https://github.com/dartworklabs/limn@v<버전>`처럼 설치해 쓰는 독립 패키지다. 레포를 체크아웃해 스크립트를 직접 실행하지 않는다. `vendor/pdfjs/`와 `vendor/pretendard/`는 패키지 안에 같이 설치되므로 옆에 따로 둘 필요가 없다.

새 버전으로 올리려면 그 버전을 다시 설치하고 상시 인스턴스를 재시작한다. `limn update`가 이 두 단계를 한 번에 한다([instances.md](instances.md) §업데이트와 되돌리기).

사람은 뷰어 설정에서 버전을 확인한다. 사용자 systemd 환경에서 계정 운영자가 지정한 소유자는 같은 계정의 관리 서버를 함께 업데이트할 수 있다([인스턴스 관리](instances.md) §설정에서 바로 업데이트).

> **주의**
>
> 레포만 새로 받고 설치를 갱신하지 않으면 옛 버전이 계속 돈다.

버전을 바꿀 때 상태 디렉토리는 그대로 둔다. `--doc` 없이 시작한 단일 문서 서버는 `pages.cur`·`pins.seq`가 없는 상태 폴더(`pages/`, `pins.jsonl`, `built_at.txt`, `head.txt`만 있는 배치)도 `--no-build`로 재빌드 없이 읽는다. 기동 때 다음 일이 일어난다.

1. `pages.cur`(내용 `pages`)를 만든다.
2. `pins.seq`가 없거나 숫자를 담고 있지 않거나 디스크에 남은 최대 id보다 작으면 그 최대 id로 맞춘다. `pins.seq`나 핀 파일을 읽지 못하면 그대로 두고 그 파일을 밝힌 경고 한 줄을 남긴다([domain.md](domain.md) §저장소 안전성).
3. `<state_dir>/pins.md`를 다시 그린다.

`pages/`는 다음 재빌드가 `pages-<build_id>/`로 교체한다. 교체된 뒤에는 직전 1개로 남았다가 그다음 재빌드에서 지워진다.

## 여러 논문 인스턴스를 동시에 띄울 때

논문마다 인스턴스가 따로 도는 것이 전제다. 논문마다 저장소, 포트, 테일넷 주소가 다르다. 서버 프로세스 하나는 `--manuscript` 하나만 다루므로, 논문 N개를 동시에 보려면 프로세스도 N개다.

### 동시 실행 조건 — 겹치면 안 되는 세 가지

| 자원 | 규칙 |
| --- | --- |
| 포트 | 인스턴스마다 다른 `--port`를 쓴다. 비우면 자동 배정된다(위 '포트 충돌 회피' 절). 같은 포트를 두 인스턴스가 쓸 수 없다 |
| 상태 디렉토리(`--state-dir`) | 인스턴스마다 다른 경로를 쓴다. 기본값의 `<slug>`는 원고 경로에서 나오므로 `--manuscript`가 다르면 자동으로 갈린다. 같은 폴더에서 브랜치만 바꿔 열면 슬러그가 같아 핀이 섞인다. 그때는 `--state-dir`을 명시해 분리한다 |
| 빌드 폴더(`<state_dir>/build/`) | `--state-dir`을 분리하면 자동으로 따라 갈린다. `latexmk` 두 개가 같은 `build/`를 밟으면 서로의 `.aux`를 덮어쓴다([build-sync.md](build-sync.md) §재빌드 (동기)) |

`limn add <이름> --manuscript <dir>`(인스턴스 관리자, [instances.md](instances.md))를 쓰면 포트와 상태 디렉토리를 논문별로 자동 분리한다. 위 표는 `limn serve`를 직접 띄울 때만 손으로 맞춘다.

같은 문서를 두 인스턴스가 띄우면 핀이 갈라진다. 원고 저장소가 `.limn/claims.json`으로 문서마다 담당 주소를 선언하면 다른 주소의 기동은 거절된다(위 '실행 인자'의 `--instance-url`, [instances.md](instances.md) §문서 담당 선언).

### `--label`·`--accent` — 탭을 헷갈리지 않게

인스턴스가 여러 개 뜨면 화면이 똑같아 탭을 헷갈리기 쉽다. 그래서 두 값이 화면 여러 자리에 나타난다.

- `--label`: 이름표. 기본은 `--manuscript`의 git origin 저장소 이름이고, 없으면 폴더 이름이다.
- `--accent`: 강조색 `#rrggbb`. 기본은 이름표 해시로 고른 고정 팔레트 색이다. 같은 이름표는 항상 같은 색이 된다.

| 자리 | 무엇이 보이나 |
| --- | --- |
| 탐색 줄(데스크톱) · [더보기] 머리(휴대폰·태블릿·펼친 화면) | 탐색 줄은 Limn 아이콘 + 이름표, [더보기] 머리는 강조색 점 + 이름표 |
| 화면 맨 위 | 강조색 얇은 띠(4px) |
| 브라우저 탭 제목 | `<이름표> · 원고 핀 · 열린 N` |
| 파비콘 | 이름표도 강조색도 싣지 않는다. 모든 인스턴스가 같은 Limn 파비콘(먹 둥근 사각형 위 i)이고 탭은 제목으로 가른다([viewer.md](viewer.md) §마크와 파비콘) |
| `GET /api/meta` | `label`·`accent`·`repo`(git origin URL, 없으면 `null`) 필드 |
| `<state_dir>/pins.md` 머리(디스크와 `GET /pins.md` 둘 다) | `원고:` 줄 다음에 `논문: <이름표> · 저장소: <repo 또는 (없음)>` 한 줄. repo는 원고의 git origin URL에서 사용자 정보(`사용자@`·`사용자:비밀번호@`)를 뺀 값이다(ssh 사용자 이름은 남긴다). 모든 독자가 읽는 값이라 토큰이 실리지 않게 한다([ADR-0062](../adr/0062-loopback-origin-port-and-repo-credentials.md) D3). `저장소`가 있으면 안내 문단에 "처리 전 `git remote get-url origin` 확인, 다르면 멈춘다"가 붙는다. 다른 논문의 핀을 잘못 처리하는 사고를 막기 위해서다 |

기본 이름표는 40자에서 잘리고, 직접 준 `--label`이 40자를 넘으면 기동을 멈춘다. 둘 다 HTML 이스케이프한다. `--accent`는 `#` 뒤 6자리 16진수만 받고, 그 외 형식이면 기동을 멈춘다.

## 보안 제약

Limn은 미공개 원고와 공저자의 메모를 다룬다. 그래서 기본은 노출 범위를 테일넷 안으로 묶고, 테일넷 자체를 인증 경계로 쓴다. 인증 리버스 프록시 뒤에 두는 길(`--auth trusted-proxy`)도 있다. 아래 규칙 가운데 바인딩 주소 규칙만 `--i-know-this-is-insecure`로 넘길 수 있고, 나머지는 실행 인자로도 풀 수 없다.

| 항목 | 규칙 |
| --- | --- |
| 바인딩 주소 | 기본 `127.0.0.1`. loopback이 아닌 `--bind`(예: `0.0.0.0`)는 인증 프록시 뒤의 `--auth trusted-proxy`일 때만 받는다. 아니면 서버가 시작을 거부한다. `--i-know-this-is-insecure`로 넘길 수 있지만 크게 경고한다 |
| 외부 노출 | `tailscale serve`(`tailscale` 방식)나 인증 리버스 프록시(`--auth trusted-proxy`)를 쓴다. **`tailscale funnel`은 금지**다. funnel은 공인 인터넷에 노출한다 |
| 노출 권한 | 기기의 serve 설정은 root와 tailscale operator만 바꾼다. 다른 계정은 관리자가 설치한 `limn-tailnet`으로 정해진 대역에서 자기 포트만 열고 내린다. Limn은 다른 sudo 명령을 부르지 않는다([instances.md](instances.md) §운영자가 아닌 계정의 테일넷 공개) |
| 노출 후 검증 | 두 가지를 확인해야 "노출됐다"고 보고한다. (1) 테일넷 안에서 그 URL에 `curl`하면 `200`이다. (2) 공인 IP나 테일넷 밖 경로로는 연결이 실패한다. 즉 `tailscale serve status`가 "Funnel"이 아니라 "tailnet only"로 뜬다 |
| 인증 | 인스턴스마다 신원 방식 하나(`--auth`). 기본 `tailscale`은 테일넷이 경계이고 헤더로 누가 했는지 기록한다. 에이전트는 API 토큰(`limn token create`)을 쓴다. 서버 머신의 에이전트는 토큰 파일(`limn token create <이름> --save`)을 쓰고, 그 뒤 인스턴스마다 `AGENT_LOOPBACK=0`을 둔다([instances.md](instances.md) §서버 머신의 에이전트: 토큰 파일). 들어올 사람은 `--allow`·`--members-only`로, 바꿀 수 있는 일은 역할(`limn member`)로 좁힌다 |
| 요청 경계 | 응답 전에 본문을 끝까지 읽고 오류 뒤에는 연결을 닫는다(요청 밀반입 차단). `Transfer-Encoding`은 거부한다. 교차 출처 `Origin`과 낯선 `Host`는 `403`이다. 본문 있는 POST는 JSON만 받는다. 상세는 [api.md](api.md) §요청 형식과 경계와 아래 'Host·Origin 검사' 절 |
| 경로 | 핀과 스니펫이 가리킬 수 있는 파일은 `--manuscript` 트리 안뿐이다. 밖이면 `400`이다. 심볼릭 링크는 풀어서 보고, 트리 안이라도 점으로 시작하는 이름 아래(`.git`·`.env`·`.ssh`·`.latexmkrc` 등)는 트리가 아니다. 거절 이유는 트리 밖과 같다([api.md](api.md) §요청 형식과 경계) |
| 응답 헤더 | 모든 응답에 `X-Frame-Options: DENY`와 `frame-ancestors 'none'`이 든 `Content-Security-Policy`를 붙여 다른 사이트가 뷰어를 프레임에 넣지 못하게 한다(클릭재킹). 뷰어 페이지와 거절 페이지의 CSP는 페이지 자신의 인라인 해시와 같은 출처만 허용한다. 해시가 맞지 않는 인라인 코드·`style` 속성과 다른 출처의 스크립트는 막지만 살균기는 아니고(같은 출처의 스크립트 파일은 돈다), 끄는 실행 인자가 없다([architecture.md](architecture.md) 불변식 9). 그 밖의 응답은 `frame-ancestors 'none'` 하나다. 쪽 이미지와 PDF는 `Cache-Control: private`이다 |
| 접근 상태 파일 | `people.json`이 있는데 쓸 수 없으면 닫힌다. 헤더로 들어온 사람은 모두 `viewer`, `--members-only`는 `--allow`만 들이고, 서버는 그 파일을 다시 쓰지 않는다. `tokens.json`을 못 읽으면 토큰을 하나도 받지 않는다 |
| 원고 저장소 | 믿는 코드로 다룬다. 본 빌드의 `latexmk`는 `-norc`도 격리도 없이 서버 계정으로 돌아 원고의 `latexmkrc`(Perl)를 실행한다. 인스턴스 소유자가 정한 그림 문서의 빌드 명령도 원고 트리 안의 실행 파일을 같은 계정으로 격리 없이 돌린다. 푸시하는 사람을 모두 믿는 저장소만 가리키게 한다. 비교 PDF 빌드만 격리된다([build-sync.md](build-sync.md) §신뢰 가정 — 원고 저장소는 믿는 코드다) |
| 종료 | 세션을 끝낼 때 `tailscale serve --https=<port> off` 등으로 노출을 내린다. 서버 프로세스를 계속 띄워 둘지는 사용자가 판단한다. 재사용 이점과 유휴 자원 비용의 트레이드오프다 |

보안 제보 절차와 지원 범위는 [SECURITY.md](../../SECURITY.md)에 있다.

## Host·Origin 검사

이 검사는 두 공격을 막는다. 하나는 다른 사이트가 사용자 브라우저를 통해 요청을 보내는 교차 출처 요청(CSRF)이다. 다른 하나는 공격자 도메인이 `127.0.0.1`을 가리키게 바꿔 로컬 서버를 읽는 DNS rebinding이다.

### 교차 출처 요청

`Origin`이 있으면 **Host 종류에 따라** 검사를 가른다. 조건을 못 맞추면 `403 bad_origin`이다.

| Host | Origin 조건 |
| --- | --- |
| 루프백 | Origin이 루프백 이름이고, 이름과 포트가 Host와 같아야 한다. 이름은 소문자로 바꾸고 끝의 점을 떼어 비교하며, 생략된 포트는 Origin scheme의 기본값으로 채운다(`http://localhost` = `localhost:80`). `localhost`와 `127.0.0.1`은 서로 다른 출처다 |
| `*.ts.net` | Origin이 그 호스트와 이름·포트가 같아야 한다. 생략된 포트는 scheme 기본값으로 정규화한다(`https://h.ts.net` = `https://h.ts.net:443`) |
| `--public-host` 이름 | Origin이 `https://<그 이름>`이고 설정한 포트(주지 않았으면 443)여야 한다 |
| 없음(HTTP/1.0) | Origin이 있으면 받지 않는다. 브라우저는 언제나 Host를 보낸다 |

루프백 Host에서 포트까지 보는 이유는 같은 기기의 다른 포트에 뜬 웹 페이지(개발 서버 등) 때문이다. 본문 없는 POST는 `Content-Type` 없이도 받으므로(에이전트 계약, [api.md](api.md) §요청 형식과 경계) 브라우저가 preflight 없이 보낸다. 포트를 보지 않으면 그런 페이지가 사용자 브라우저를 통해 `close`·`drop`·`purge` 같은 요청을 보낼 수 있다.

SSH `-L`과 그 밖의 TCP 전달(VS Code 포트 전달, socat, `kubectl port-forward`)은 이 규칙에 걸리지 않는다. 이런 전달은 브라우저가 보낸 Host를 그대로 넘기므로 Host와 Origin이 모두 브라우저 쪽 포트를 싣고 서로 같다. 서버의 바인드 포트는 어느 쪽과도 비교하지 않는다. 걸리는 것은 루프백에서 Host를 바꿔 쓰는 HTTP 프록시(nginx 기본 `proxy_pass`, 개발 서버 프록시의 `changeOrigin`)뿐이다. 그런 프록시는 Host를 보존하게 하거나(nginx `proxy_set_header Host $http_host`) `--no-origin-check`로 띄운다.

루프백 Host에 `*.ts.net` Origin은 이름이 달라 통과하지 못한다. `tailscale serve`는 Host를 보존하므로 이 조합은 정상 경로가 아니다. 받으면 다른 tailnet의 Funnel 공개 페이지가 로컬 사용자 브라우저를 통해 본문 없는 POST를 preflight 없이 보낼 수 있다.

**POST의 `Sec-Fetch-Site`.** POST에 `Sec-Fetch-Site`가 있고 그 값이 `same-origin`·`none`이 아니면 Origin이 맞아도 `403 bad_origin`이다. 브라우저는 다른 사이트에서 보낸 요청에 `cross-site`를, 같은 호스트의 다른 포트에서 보낸 요청에 `same-site`를 단다. Origin 검사에 겹쳐 두는 두 번째 방어다. 헤더가 없는 요청(에이전트·curl·옛 브라우저)은 이 검사를 받지 않고, GET은 값과 무관하게 지난다(GET은 영속 상태를 쓰지 않는다, [architecture.md](architecture.md) 불변식 10). `--no-origin-check`는 이 검사도 끈다.

규칙과 그 이유의 결정 기록은 [ADR-0062](../adr/0062-loopback-origin-port-and-repo-credentials.md) D1·D2다.

### 모든 요청의 Host

**모든 요청**의 `Host`는 루프백 이름(`127.0.0.1`·`localhost`·`::1`, **포트는 보지 않는다**)이거나 `*.ts.net`이어야 한다. `--public-host`로 준 이름도 받고, 그 이름의 `https` Origin도 같은 출처로 본다. 이 고정 목록과 `--public-host` 밖의 이름은 받지 않는다. DNS rebinding으로 핀 메모나 원고 스니펫이 새지 않게 하려는 것이다.

`Tailscale-User-*` 헤더가 있어도 이 검사를 면제하지 않는다. rebinding 페이지는 같은 출처 GET에 그 헤더를 preflight 없이 실을 수 있기 때문이다. `tailscale serve`는 원래 `Host`(`<기기>.<tailnet>.ts.net`)를 보존해 넘기므로 정상 테일넷 요청은 통과한다.

Host에서 포트를 보지 않는 이유도 SSH `-L`이다. `-L 9000:127.0.0.1:<port>`로 다른 로컬 포트에 포워딩하면 브라우저가 보내는 `Host`는 `localhost:9000`처럼 포워딩 쪽 포트가 된다. 포트까지 요구하면 이런 요청이 전부 `403`이 된다. DNS rebinding 방어의 핵심은 Host 이름이 루프백 이름인가이고, 포트와는 무관하다. rebinding 공격의 `Host`는 애초에 루프백 이름이 아니라 공격자 도메인이다. 그래서 포트를 빼도 방어는 약해지지 않는다. 교차 출처 방어는 `Origin` 검사가 맡는다.

### 첫 배포와 알려진 한계

첫 배포 때 공저자 브라우저에서 저장이 `403`("허용되지 않은 Host" 또는 "다른 출처")이면 그 메시지에 찍힌 값을 기록한다. 그리고 `--no-origin-check`로 임시 우회한다.

> **주의**
>
> 루프백에서 Host를 바꿔 쓰는 HTTP 프록시를 거쳐 브라우저로 열면 POST가 `403 bad_origin`이다(§교차 출처 요청). 프록시가 Host를 보존하게 하는 것이 먼저이고, `--no-origin-check`는 `Host`·`Origin`·`Sec-Fetch-Site` 검사를 모두 끄므로 다른 로컬 웹앱의 요청과 DNS rebinding도 다시 막지 못한다.

## `tailscale serve` 뒤에서

`tailscale serve`는 요청마다 신원 헤더를 붙이고 `*.ts.net` Host를 그대로 넘긴다. 그 뒤에서 요청은 다음처럼 처리된다.

| 요청 | 결과 |
| --- | --- |
| 테일넷에서 `GET /` | `200`. `GET /api/meta`의 `me`가 `{login, name, pic}`로 채워진다 |
| 브라우저처럼 `Origin: https://<host>.ts.net:<port>`를 붙인 `POST` | `200` |
| 다른 출처(`Origin: https://evil.example`)의 `POST` | `403` |
| 신원 헤더를 위조하고 낯선 `Host`로 보낸 `POST` | `403`. 헤더가 Host 검사를 건너뛰게 하지 않는다 |
| 공인 IP로 접근 | 연결 실패 |

> **핵심**
>
> `--auth tailscale`에서 신원 헤더는 **TCP 상대가 loopback일 때만 믿는다.**

`tailscale serve`는 loopback에서 서버에 붙는다. 그래서 다른 상대가 보낸 신원 헤더는 무시한다. 다른 상대는 loopback이 아닌 `--bind`에서만 생긴다.

`127.0.0.1`에 직접 붙은 요청이 `Tailscale-User-Login`을 달면 그 사람으로 기록된다(`/api/meta`의 `me`). 회귀·브라우저 검증은 이 성질로 두 사람을 흉내 낸다(Playwright `extra_http_headers`).

같은 기기의 로컬 프로세스는 헤더를 스스로 붙일 수 있다. 또 loopback 에이전트가 켜져 있으면 헤더 없는 로컬 요청(루프백 `Host`)은 에이전트로 처리된다. `tailscale serve`를 거친 헤더 없는 요청(`*.ts.net` `Host`)은 그렇지 않다. `--tailnet-agent`가 아니면 `403`이다. 여럿이 쓰는 머신이라면 에이전트에게 토큰을 주고 `--no-agent-loopback`을 켠다. 그리고 `--members-only`와 역할로 들어올 사람과 할 일을 좁힌다. 기본 바인딩에서는 테일넷을 거치지 않은 요청이 그 기기 안에서만 온다.

## 상시로 띄울 때 — systemd 사용자 유닛

상시 인스턴스는 systemd 사용자 유닛 `limn@<이름>`으로 관리한다. 유닛 생성, 설정(`~/.config/limn/<이름>.env`), 시작, 정지, 재시작은 인스턴스 관리자의 `limn add|start|stop|update`가 맡는다. 유닛 파일의 정확한 형식과 TeX 배포판 PATH 설정 같은 상세 절차는 [instances.md](instances.md) §유닛 템플릿이 정본이다.

서버 자체는 표준 라이브러리만 쓰지만 **재빌드는 외부 명령에 의존한다.** `latexmk`·`pdftoppm`·`pdfinfo`·`pdftotext`·`synctex`가 그 명령이다. systemd는 로그인 셸의 rc를 거치지 않는다. 그래서 TeX 배포판이 `/usr/local/texlive/...`처럼 기본 PATH 밖에 있으면 유닛이 그 경로를 명시해야 한다. 인스턴스 관리자가 이 일을 처리한다.

> **주의**
>
> 유닛에 TeX 경로가 빠지면 **뷰어는 멀쩡히 뜨는데 재빌드만 실패한다.**

확인은 두 줄이면 된다.

```bash
tr '\0' '\n' < /proc/$(systemctl --user show -p MainPID --value limn@<이름>)/environ | grep ^PATH=
curl -s -X POST http://127.0.0.1:<port>/api/rebuild | head -c 200   # state 가 ok 여야 한다
```

## 상태 파일 배치

상태 폴더(`<state_dir>`)는 핀, 빌드 산출물, 로그를 담는다. 원고 체크아웃은 건드리지 않는다.

상태 폴더는 원고 밖에 두는 것이 기본이다(기본값과 `limn add` 의 자리 모두 원고 밖이다). `--state-dir` 이 `--manuscript` 안을 가리켜도 서버는 뜨지만 네 가지가 달라진다.

- **원고 트리에서 빠진다.** 파일 이름을 받는 경로(`/api/snippet`·`/api/overlaps`·새 핀·편집의 `loc`·닫기의 `changes`)는 폴더 이름이 점으로 시작하지 않아도 상태 폴더 아래 파일을 트리 밖으로 보고 `400 file_outside_manuscript`·`change_outside_manuscript` 로 거절한다. 심볼릭 링크를 풀고 폴더 자체를 견주어 판단하므로, 원고 안의 평범한 이름이 상태 폴더를 가리켜도, 디스크가 같은 폴더로 여는 다른 표기(대소문자 등)로 불러도, Linux에서 원고 안에 바인드 마운트한 자리로 불러도 같다([api.md](api.md) §요청 형식과 경계). 가려지는 것은 상태 폴더 자체를 마운트했을 때다. 그 안의 폴더나 파일 하나만 원고 안에 마운트하면 가리지 못하므로 그렇게 두지 않는다. 거꾸로 원고 안의 폴더를 밖에 마운트하고 그 자리를 `--state-dir` 로 주지도 않는다. 파일 이름을 받는 경로는 거절하지만, 빌드 사본과 이력은 그 폴더가 원고의 어디인지 알 수 없어 빼지 못한다. 그림 지도의 `pdf` 와 `limn doc build` 의 명령도 상태 폴더 안의 파일을 가리킬 수 없다. 그렇지 않으면 `viewer` 도 스니펫으로 `people.json`·`tokens.json`(해시)·`audit.jsonl`·`events.jsonl` 을 읽을 수 있다.
- **빌드 사본과 원고 감시에서 빠진다.** 빌드는 원고를 사본으로 복사할 때 상태 폴더를 빼고(그 안의 `build/` 가 빌드마다 한 단계씩 제 안에 복사되지 않게), 원고 지문·`src_mtime` 도 그 폴더를 보지 않는다. `--state-dir` 의 표기가 폴더 목록에 적힌 이름과 달라도 같은 폴더를 뺀다([build-sync.md](build-sync.md) §원고 변화 감지).
- **변경 이력에서 빠진다.** 상태 폴더의 파일을 커밋했더라도 이력 목록, 원문 diff, 비교 PDF의 두 스냅숏은 그 폴더를 읽지 않는다. HEAD의 이력에 적힌 이름을 읽어, 폴더 목록의 이름이나 `--state-dir` 에 적은 이름과 같으면 뺀다. 한글·악센트의 조합이 달라도 같은 이름이고, 디스크가 대소문자를 구별하지 않으면 대소문자가 달라도 같은 이름이다. 폴더를 아예 다른 이름으로 옮겼으면 옛 이름으로 커밋한 파일은 가리지 못한다. 이미 커밋한 파일은 저장소에 남으므로, 저장소를 보는 사람에게까지 가리려면 이력에서 따로 지워야 한다.
- **기동 때 stderr에 경고가 한 줄 찍힌다.** 상태 폴더가 원고와 함께 버전 관리나 파일 동기화로 옮겨지지 않게 `.gitignore` 에 넣거나 원고 밖으로 옮기라는 뜻이다. 상태 폴더가 띄울 문서의 메인 파일을 품으면(`--state-dir` 이 `--manuscript` 자신이거나 `--doc` 문서의 폴더면) 그 문서에는 핀을 걸 파일이 남지 않으므로 기동을 거절한다.

### 단일 문서

`--doc` 없이 띄우면 다음처럼 둔다.

```text
<state_dir>/
├── build/                    # rsync 사본 + latexmk 산출물 (원본 체크아웃 아님)
├── pages.cur                 # 지금 쪽 이미지 디렉토리 이름(포인터, 원자적 교체)
├── builds.json               # 빌드 이력(build id·원고 지문·seq·마지막 결과) — 위치 추정·build_seq 원천
├── builds.json.corrupt-*.bak  # 빌드 이력이 깨졌을 때 다음 쓰기 전 원본 보존(조건부, 권한 0600)
├── pages-<build_id>/         # page-*.png + 짝이 맞는 PDF·synctex·aux 사본, latexmk 의 .fls, 빌드 방식 recipe.json, 빌드가 읽은 원고 줄 source.json, 긴 LaTeX 문서는 synctex 를 쪽 묶음으로 나눈 synctex-pages/(그림 문서는 지도 사본 figmap.json 과 지도가 가리키는 스크립트의 줄 source.json) (현재와 직전 1개만 유지, 붙잡힌 빌드는 PNG 를 지우고 slim.json 을 둔 채 남김)
├── holds.json                # 빌드 붙잡기 — 빌드 이름별 끝 시각·설정 시각·요청자·붙잡은 쪽(holder)별 끝(빌드 8개·빌드당 몫 16개·7일, 끝난 몫은 읽고 쓸 때 버림, 원자적 교체)
├── pages/                    # 옛 배치 — pages.cur 가 없거나 유효한 쪽 폴더를 가리키지 않으면 이 경로를 쓴다
├── pins.jsonl                # 현재 핀 전체(매번 원자적으로 다시 씀)
├── pins.seq                  # 마지막으로 발급한 id
├── pins.dropped.jsonl        # 휴지통: 삭제한 핀(restore 원천). 30일 지난 항목은 숨고, 유지 실행이 7–14일 뒤 뺀다
├── pins.dropped.due          # 유지 실행이 30일 지난 항목을 처음 본 시각(epoch 초, 그런 항목이 있는 동안만)
├── pins.jsonl.corrupt-*.bak  # 깨진 줄이 있을 때 첫 쓰기 전 원본 보존(조건부)
├── pins_<ts>.jsonl.bak       # /api/clear 보관본
├── pins.md                   # 에이전트 진입점 — 이 한 장만 읽는다
├── pins.md.lost-*.bak        # 핀 파일에서 사라진 핀을 적고 있던 pins.md(조건부, domain.md §저장소 안전성)
├── pairs.json                # 번역 짝의 연결(limn-pairs/1) — 핀 잠금 아래 pins.md 보다 먼저 원자적으로 교체. 짝을 선언하고 연결을 처음 바꾸기 전에는 없다
├── pairs.json.corrupt-*.bak  # 깨진 pairs.json 을 다음 스위치가 새로 쓰기 전 원본 보존(조건부)
├── people.json               # @태그 후보이자 멤버 — 실제 변경 POST를 한 사람과 `limn member` 로 넣은 사람(선택 `role`, 에이전트 제외, 원자적 교체, 권한 0600)
├── access.json               # 접근 관리 플래그 — 켜져 있으면 `people.json` 이 입장의 정본이다(원자적 교체, 권한 0600, 전환 전에는 없다)
├── tokens.json               # 에이전트 API 토큰 — SHA-256 해시만, 권한 0600, `limn token` 이 쓴다(첫 토큰 전에는 없다)
├── .people.lock · .tokens.lock   # 위 세 파일의 프로세스 간 잠금(서버와 CLI 가 동시에 쓸 수 있다. `access.json` 은 `.people.lock` 아래에서 쓴다)
├── .serve.lock               # 이 폴더를 쓰는 서버의 배타 잠금 — 비어 있는 파일, 권한 0600, 지우지 않는다
├── events.jsonl              # mention·review_requested·replied·reopened·assigned·dropped·cleared·purged 기록(추가 전용, 최근 5000건, 바깥으로 보내지 않는다)
├── audit.jsonl · .audit.lock # 감사 기록 — clear·purge·토큰 발급/폐기·멤버 추가/역할/제거(덧붙이기만, 자르지 않음, 권한 0600, 첫 기록 전에는 없다)
├── build.log
├── built_at.txt
├── built_src_mtime.txt       # 빌드 시작 시각의 src_mtime — 자동 동기화 배지 기준(없어도 동작)
└── head.txt                  # 빌드 시점 커밋(짧은 해시) — 원고 repo 가 git 이면
```

`built_src_mtime.txt`가 쓰이는 자동 동기화 배지는 [build-sync.md](build-sync.md) §자동 동기화에서 설명한다.

**상태 폴더 하나에 서버 하나.** `limn serve` 는 설정을 읽은 직후 `<state_dir>/.serve.lock` 을 열고(없으면 만들고) 배타 `flock` 을 건다. 이미 다른 프로세스가 쥐고 있으면 `another limn serve is using the state folder <state_dir> (it holds .serve.lock); stop that server, or give this one another --state-dir` 를 알리고 상태 1로 끝난다. 두 서버가 같은 폴더를 쓰면 각자 읽은 `pins.jsonl` 을 덮어써 핀이 사라지기 때문이다([domain.md](domain.md) §저장소 안전성). 폴더의 파일 시스템이 파일 잠금을 지원하지 않으면(일부 네트워크·FUSE 마운트) 두 번째 서버를 막을 길이 없으므로 기동을 거절하고, `its file system has no file locks (…); give a --state-dir on a local disk` 로 까닭과 할 일을 알린다. systemd 유닛은 상태 1을 다시 시도하므로, 재시작 때 옛 프로세스가 아직 끝나지 않았어도 뒤의 시도가 폴더를 얻는다. 잠금은 그 실행이 폴더를 더 쓸 수 없게 된 뒤(감시 스레드가 끝나고, 빌드·빌드 이력·빌드 붙잡기·핀·이벤트를 쓰는 쪽이 쥐는 잠금을 모두 잡은 뒤)에 풀리고, 그렇지 않으면 프로세스가 끝날 때 커널이 푼다. 수정본 작업과 사람·접근 파일은 프로세스를 넘는 파일 잠금으로 따로 지킨다([architecture.md](architecture.md) §의존 방향). 남은 파일은 잠금이 아니므로 지우지 않아도 된다. `limn token`·`limn member` 는 이 잠금을 보지 않고 파일별 잠금으로 서버와 함께 쓴다. 이 잠금을 모르는 옛 판 서버와 새 판 서버는 서로 막지 못한다. 출처: [ADR-0063](../adr/0063-build-sync-hardening.md) D3.

**강제로 끝난 실행이 남긴 임시 파일은 다음 기동이 지운다.** 상태 파일은 같은 폴더의 임시 파일(`.<이름>.tmp<프로세스>.<스레드>`)이나 작업 폴더(`.maintenance-*`)에 먼저 쓰므로, 쓰는 도중에 프로세스가 죽으면 그것이 남는다. 아무도 읽지 않지만 로그인과 이미 영구 삭제한 핀의 메모까지 담을 수 있다. 서버는 `.serve.lock` 을 쥔 뒤 다른 스레드를 시작하기 전에 상태 폴더와 문서별 폴더에서 이 이름의 파일과 폴더를 지우고 그 수를 stderr에 한 줄 적는다. 그 순간 함께 쓸 수 있는 것은 `limn member`·`limn token` 뿐이라 `.people.lock`·`.tokens.lock` 을 잡고 지우며, 쓰고 있는 명령의 파일은 건드리지 않는다. 지우지 못하면 경고만 찍고 기동을 계속한다.

`builds.json` 을 읽지 못하면(권한, I/O 오류) 서버는 그 파일을 덮어쓰지 않는다. 그동안 끝난 빌드는 이력에 남지 않고 stderr에 경고가 찍힌다. 내용이 깨졌으면 다음 쓰기가 원본을 `builds.json.corrupt-<시각>.bak` 으로 보존하고 새 이력을 시작한다. 되살리려면 서버를 멈추고 보존본을 고쳐 `builds.json` 으로 되돌린다([build-sync.md](build-sync.md) §비동기 재빌드).

`people.json`·`access.json`·`tokens.json`은 접근 제어의 상태다. `people.json`의 각 사람에게는 `role` 필드가 있을 수 있고(`owner`·`editor`·`viewer`·`agent`), 없으면 editor다. `access.json`은 `{"version":1,"managed":<불린>,"managed_at":"<시각>","managed_by":"<로그인>"}` 모양이고, 입장 판정이 읽는 것은 `managed`뿐이다. 켜져 있으면 그 인스턴스는 **관리 모드**이고 `people.json`이 입장의 정본이 된다(아래 '관리 모드'). 파일이 없으면 관리하지 않는 것이고 판정은 `--members-only`·`--allow` 그대로다. `tokens.json`에는 토큰 원문이 아니라 해시만 남으므로 토큰을 잃으면 새로 만든다. 세 파일 모두 권한 `0600` 으로 쓴다. 이미 있는 `people.json` 을 남이 쓸 수 있으면 서버가 기동 때 `0600` 으로 좁히고 한 번 기록한다. 서버와 `limn token`·`limn member` 명령이 이 파일들을 동시에 고칠 수 있어서 `.people.lock`·`.tokens.lock`으로 프로세스 사이 쓰기를 잠근다(`access.json`은 `people.json`과 같은 `.people.lock` 아래에서 쓴다. 전환은 새 `access.json`을 준비하고, 더하거나 바꿀 줄을 `people.json`에 쓰고, `access.json`을 놓고, 빠질 줄을 뺀다. 어디서 멈춰도 목록에 있던 사람이 모르는 사람이 되어 더 큰 권한을 얻지 않는다). 돌고 있는 서버는 다음 요청부터 바뀐 내용을 읽으므로 재시작이 필요 없다. 권한만 바꿔도(`chmod`) 다시 읽는다. 읽지 못한 결과는 붙들지 않는다. 열 수 있는 파일 수가 모자라 한 번 실패한 것처럼 파일과 무관하게 지나가는 실패라면, 파일이 그대로여도 다음 요청이 다시 읽어 역할과 토큰이 돌아온다.

`people.json`이 있는데 쓸 수 없으면(읽기 권한 없음, 대상이 없는 심볼릭 링크, 서버가 도는 동안 사라진 상태 폴더, 잘림, 빈 파일, 깨진 JSON, `{"people": [...]}`가 아닌 모양) 서버는 닫힌 쪽으로 동작한다. 헤더로 들어온 사람은 명단의 역할과 관계없이 모두 `viewer`이고, `--members-only`는 `--allow`에 있는 사람만 들이며, 실제 변경 때도 사람을 기록하지 않아 파일을 다시 쓰지 않는다. stderr에 경고가 한 번 찍힌다. 이런 파일을 빈 명단으로 읽으면 모두를 `editor`로 들이고, 첫 변경자 한 명만 담아 덮어써 소유자까지 모든 역할을 잃기 때문이다. `limn member`도 같은 판단으로 이 파일을 고치기를 거부하므로 손으로 되살리거나 백업에서 돌려놓는다. 고치면 재시작 없이 다음 요청부터 원래 역할이 적용된다. 토큰과 `--auth local`의 소유자는 이 파일을 읽지 않아 영향이 없다. 전에 읽은 역할을 계속 쓰지 않는 것은 답이 프로세스 이력에 달리고(재시작하면 바뀐다) `tokens.json`과도 어긋나기 때문이다.

**관리 모드.** `access.json`의 `managed`가 참이면 입장은 `people.json`만으로 정해진다. 명단에 줄이 있는 로그인은 들어오고 나머지는 `403`이며, `--allow`와 `--members-only`는 **무시된다**(§접근 제어 인자). 명단이 비어 있거나 파일이 없으면 들어오는 사람은 아무도 없다 — 관리 모드에서 빈 명단은 "전원 허용"이 아니라 "아무도"다. 모르는 사람이 들어오지 못하므로 첫 변경 때의 자동 기록(`editor`)도 일어나지 않고, 멤버는 소유자가 `limn member add`나 뷰어의 접근 관리 화면으로 명시해서만 생긴다. 토큰과 `--auth local`의 소유자는 이 플래그와 무관하게 늘 들어온다. 관리 모드로 들어가는 전환은 소유자가 뷰어에서 누르는 일회 동작이고 기본값에서 아무것도 바꾸지 않는다. 판올리기만으로는 켜지지 않는다([instances.md](instances.md) §접근: 토큰과 멤버). 옛 판으로 되돌리면 그 서버는 `access.json`을 읽지 않고 `--allow`·`--members-only`로 돌아간다 — **닫히는 쪽인 것은 `--allow`가 있을 때뿐이다.** `--allow`가 있으면 전환 뒤에 더한 사람이 들어오지 못하고, `--members-only`면 `people.json`이 다시 입장을 정하므로 그 사람도 줄로 계속 들어오며, 둘 다 없으면 신원 방식이 확인한 모든 사람에게 다시 열린다. 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D1·D2·D4.

**쓸 수 없는 `access.json`.** 파일이 있는데 읽을 수 없거나(권한, 대상이 없는 심볼릭 링크, 서버가 도는 동안 사라진 상태 폴더), UTF-8 JSON이 아니거나, 객체가 아니거나, `version`이 1이 아니거나, `managed`가 불린이 아니면 서버는 닫힌 쪽으로 동작한다. 헤더로 신원이 정해진 사람은 명단과 관계없이 전원 `403`(`reason` 코드 `access_unreadable`)이고 stderr에 경고가 한 번 찍히며, 기동 로그의 `auth` 줄도 그렇게 적는다. 플래그를 읽을 수 없을 때 "관리하지 않음"으로 보면 그 순간 `--allow`·`--members-only` 판정으로 조용히 내려앉아 명단 밖 사람이 들어오기 때문이다. 토큰과 `--auth local`의 소유자는 이 파일을 읽지 않으므로 소유자가 고칠 길이 남는다. 고치는 길은 둘이다 — 파일을 올바른 모양으로 되돌리거나, **파일을 지운다**(그러면 관리하지 않는 인스턴스로 돌아가 `--allow`·`--members-only` 판정이 다시 쓰인다. 전환 뒤 더한 멤버는 그 인자에 없으면 못 들어온다). 어느 쪽이든 재시작 없이 다음 요청부터 적용된다. 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D5.

**소유자를 교체하는 순서는 더하기가 먼저다.** 마지막 `owner`는 뷰어에서도 `limn member`에서도 빼거나 내릴 수 없다(`limn member remove`·`limn member role` 모두 `limn: …` 한 줄로 거절하고, HTTP는 `409 last_owner`다). 그래서 소유자를 바꿀 때는 **새 소유자를 `limn member add <인스턴스> <로그인> --role owner`로 먼저 더한 뒤** 옛 소유자를 지운다. 거꾸로 하면 첫 명령이 거절된다. 소유자가 자기를 잠그는 상태를 두 문 모두에서 막는 규칙이고, `people.json`을 손으로 고치는 길은 막지 않는다(파일은 소유자의 것이다. 그렇게 소유자가 없어진 파일의 복구는 바로 위 '쓸 수 없는 `people.json`'과 같은 자리에서 `limn member add … --role owner`로 한다). 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D8·D9.

`audit.jsonl`은 누가 되돌릴 수 없는 일을 했는지 남기는 감사 기록이다. 서버는 `/api/clear`·영구 삭제와 소유자가 화면에서 한 멤버 추가·역할 변경·제거(전환이 한 변경도 하나씩)를 그 소유자의 로그인으로, `limn token`·`limn member` 명령은 토큰 발급·폐기와 멤버 추가·역할 변경·제거를 명령을 돌린 OS 계정 이름으로 덧붙인다. 두 문이 같은 세 가지 행동 이름(`member_added`·`member_role`·`member_removed`)을 쓴다. 접근 관리 플래그 자체는 화면에만 있는 동작이라 행동 이름이 하나 더 있다 — 성공한 전환마다 한 줄인 `access_managed`(켠 값과 그 소유자)다. `events.jsonl` 과 달리 회전하지 않으므로 오래 운영한 인스턴스에서는 필요할 때 옮겨 보관한다. 이 파일을 모르는 이전 버전으로 되돌려도 서버는 이 파일을 열지 않고 그대로 돈다. 레코드 모양은 [api.md](api.md) §감사 기록 (`audit.jsonl`)에 있다.

### 백업과 되살리기

상태 폴더 하나를 통째로 복사하면 백업이다. 파일 하나하나는 원자적으로 바뀌므로 서버가 돌아도 반쯤 쓰인 파일을 복사하지는 않지만, 파일끼리 맞으려면 서버를 끄고 복사한다. 다시 만들 수 있는 것(`build/`, `pages-*/`)은 빼도 된다. 토큰 해시와 사람 목록이 들어 있으므로 백업도 같은 권한으로 지킨다.

되살릴 때는 이 순서를 지킨다.

1. 서버를 끈다(`limn stop <이름>`). 도는 서버 아래에서 파일을 바꾸면 그사이의 핀을 잃고, 서버가 번호만 지킨다.
2. 지금 폴더를 지우지 말고 이름을 바꿔 둔다. 백업 뒤에 단 핀은 거기에만 있다.
3. 백업을 제자리에 복사한다.
4. **`pins.seq` 의 수를 그동안 낸 가장 큰 번호 이상으로 올린다.** 옛 폴더의 `pins.seq` 를 그대로 가져오면 된다. 그 파일도 잃었으면 넉넉히 큰 수를 적는다. 올리지 않으면 이미 대화와 커밋에 쓴 번호가 다른 핀에 붙는다.
5. 서버를 켜고 `limn status <이름>` 이 상태 폴더 아래에 아무 탈도 적지 않는지 본다.

**상태 폴더를 Dropbox·Syncthing 같은 동기화 폴더에 두지 않는다.** `.serve.lock` 은 다른 기기의 서버를 막지 못한다. 두 기기가 함께 쓰면 한쪽의 핀이 충돌 사본(`pins.sync-conflict-….jsonl`)으로 밀려난다. `limn doctor` 와 `limn status` 가 그 사본과 거기에만 있는 핀을 말한다.

**`access.json` 이 없어지면 입장이 넓어진다.** 없는 파일은 관리 모드가 아니라는 뜻이라, 명단 밖 사람이 `--allow`·`--members-only` 대로 들어온다. 서버는 이것을 막지 않는다. `limn doctor` 와 `limn status` 는 `audit.jsonl` 의 마지막 전환이 켜는 것이었는데 파일이 없으면 알린다. 옛 `people.json` 을 되살려 누가 마지막으로 적힌 변경보다 큰 역할을 얻었을 때, 준 역할이 있는데 `people.json` 이 없을 때도 같다. 작은 역할은 말하지 않는다. 판정은 [`administration/state_folder_service.py`](../../src/limn/administration/state_folder_service.py)에 있다.

### 원고를 옮길 때

핀은 원고 폴더가 아니라 상태 폴더에 있다. 핀은 파일을 원고 폴더 아래의 상대 경로로도 적으므로, 원고를 어디로 옮기든 **옮긴 원고를 옛 상태 폴더로 열면** 핀이 모두 제자리에 선다. 놓치기 쉬운 것은 상태 폴더의 이름이다.

| 한 일 | 핀을 잇는 법 |
| --- | --- |
| 원고 폴더의 이름을 바꾸거나 옮겼다 (`limn serve`) | 상태 폴더의 이름이 원고 경로에서 나오므로 새 경로는 빈 폴더로 열린다. 서버가 요약 끝에 옛 경로와 줄 `--state-dir` 을 적는다. `limn doctor` 는 그 폴더를 명령에 넣는다 |
| 원고 폴더의 이름을 바꾸거나 옮겼다 (`limn add` 로 만든 인스턴스) | 설정 파일의 `MANUSCRIPT` 를 새 경로로 고치고 `limn start <이름>`. 상태 폴더는 인스턴스 이름에 매여 그대로다. 옛 경로가 없으면 `limn start` 가 고칠 파일을 말하고 멈춘다 |
| 새 컴퓨터로 옮겼다 | 서버를 끄고 `state` 줄의 폴더를 통째로 복사한 뒤, 새 컴퓨터에서 `--state-dir` 로 준다. 원고의 경로는 달라도 된다 |
| 인스턴스를 지우고 다시 더했다 | 같은 이름이면 그대로 이어진다. 다른 이름이면 `limn remove` 가 적어 준 폴더를 `limn add … --state-dir` 로 준다 |
| 저장소를 하나 더 복제했거나 worktree를 만들었다 | 이어지지 않는다. 두 사본은 따로 고쳐지는 다른 원고라 핀도 따로 둔다. 한 상태 폴더를 두 서버가 함께 쓸 수도 없다 |

서버가 옛 폴더를 말하는 것은 다음이 모두 맞을 때다([`earlier_state_service.py`](../../src/limn/administration/earlier_state_service.py)). `--state-dir` 없이 떴고, 지금 폴더에 핀이 없고, 기본 위치의 다른 폴더에 핀이 있다. 그 핀을 남긴 원고 폴더는 이제 없고, 핀 하나 이상의 첫 줄이 지금 원고의 같은 파일에 서 있다. `main.tex` 처럼 이름만 같은 다른 논문의 핀은 권하지 않는다. 폴더를 저절로 옮기거나 열지는 않는다.

원고 안에서 파일을 옮기고 합치고 나누는 일은 따로 할 것이 없다([domain.md](domain.md) §파일이 사라진 핀, §다른 파일로 간 글). 한 가지, 크게 옮기기 전에 한 번 빌드해 두면 다른 파일로 간 글까지 따라간다. 닫은 핀의 [변경 보기]는 닫을 때 적은 커밋을 찾으므로, 이력을 다시 쓰거나(rebase, squash, `filter-repo`) 얕게 복제하면 그 커밋이 없을 수 있다. 그때는 핀의 줄을 고친 다른 커밋이나 가장 최근 커밋을 보이며, 적힌 커밋을 찾지 못했다고 말한다.

### 여러 문서

`--doc`으로 띄우면 핀 파일은 루트에 하나 두고, 문서별 빌드 산출물은 `docs/<키>/`에 둔다. 키가 `main`인 LaTeX 문서만 위 단일 문서 자리(루트)를 쓴다.

```text
<state_dir>/
├── pins.jsonl · pins.seq · pins.dropped.jsonl · pins.md   # 문서 전체에 하나(핀 번호가 문서를 가로질러 유일)
├── pairs.json                # 번역 짝의 연결 — 인스턴스에 하나(짝이 있을 때만)
└── docs/
    ├── rr/                   # build/ · pages.cur · pages-<build_id>/ · builds.json · holds.json · built_at.txt · head.txt …(위와 같은 이름)
    └── rv/                   # 보기 전용: pages.cur · pages-<id>/(쪽 PNG + PDF 사본) · builds.json · pdf_sig.txt(그린 PDF 의 mtime_ns:크기:inode)
```

## 조회와 유지 작업의 운영 계약

GET은 상태·원고 파일과 폴더를 바꾸거나 쓰기 작업을 예약하지 않는다. `/`와 전체 meta도 사람을 등록하지 않는다. 새 독자는 저장된 기록·핀 참여 이력이 없으면 사람 목록·멘션 후보에 없고 알림 대상으로 풀리지 않는다. 관리 모드가 아닌 인스턴스에서 편집자는 첫 실제 변경 POST 뒤 등록되며 viewer는 소유자가 `limn member add`로 넣는다. **관리 모드에서는 그 자동 등록이 아예 일어나지 않는다** — 명단 밖 사람은 들어오지 못해 첫 변경을 할 수 없고, 기록기 자체도 관리 중에는 줄을 만들지 않으므로(들어온 사람의 요청도, `--auth local`의 루프백 소유자도 마찬가지다) 멤버는 소유자가 `limn member add`나 접근 관리 화면으로 명시해서만 생긴다(위 '관리 모드'). 있는 줄의 이름·사진·`last_seen`은 그대로 갱신된다. 어느 쪽이든 기존 멤버·역할은 보존하고 `last_seen`은 방문이 아닌 기록된 변경 시각이다.

유지 실행은 서버 시작과 완료 후 60초마다 핀 위치·파생 Markdown·휴지통을 맞추며, 요청과 독립된 2초 stat 검사에서 원고 변경을 찾으면 같은 실행을 당긴다. 열린 문서의 핀 대상·main 파일과 핀 집합 변경용 `pins.jsonl`만 검사하고 변화 없으면 본문을 읽지 않는다. 겹치지 않고 변경 없는 파일은 교체하지 않으며 실패하면 원본과 마지막 성공 기준을 보존하고 다음 검사에 재시도한다. GET은 저장된 위치·rev만 준다. GET 위치와 HTTP·디스크 `pins.md` 모두 원고 수정 뒤 검사 간격(2초) + 유지 실행 시간만큼 늦을 수 있고 긴 실행·실패에는 더 늦는다. 줄을 고치기 전 원문을 다시 읽는다. 출처: [ADR-0028](../adr/0028-saved-pin-positions.md) 결정 1–4. 이전 서버로 되돌리면 GET 쓰기도 돌아오므로 보안 개선을 유지하는 되돌리기가 아니다.

로그는 GET 무쓰기 보장 밖이다. 반복 500·손상 핀 경고는 원인별 한 번, 프로세스당 최대 64개·각 8 KiB다. 운영 중 같은 원인의 추가 발생 횟수는 출력하지 않는다. **쓸 수 없는 로그는 일을 막지 않는다.** 로그 파일의 디스크가 찼거나, 파이프로 읽던 프로그램이 끝났거나, 터미널이 닫혔으면 그 줄만 버리고 요청에 답하며 감시도 계속한다([`platform/lasting_output.py`](../../src/limn/platform/lasting_output.py)). 자리가 다시 나면 다음 줄부터 남는다. 그동안의 경고는 어디에도 없다. **다 쓴 메모리는 운영체제에 돌려준다.** glibc는 큰 버퍼를 한 번 돌려받고 나면 스레드마다 그만한 빈 자리를 계속 쥔다. 서버는 시작할 때 그 조정을 끄고 128 KiB부터 돌려주게 한다([`platform/spare_memory.py`](../../src/limn/platform/spare_memory.py)). 이 설정이 없는 macOS와 musl에서는 그대로 둔다. 프로세스당 GET 계산 4개 상한은 읽기 프로세스 동시성을 제한할 뿐 연결 수·공정성·모든 읽기 DoS를 해결하지 않는다.
