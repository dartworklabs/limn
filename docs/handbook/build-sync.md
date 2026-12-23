# 빌드·자동 동기화·위치 추정

Limn은 원고를 PDF로 빌드해 쪽 이미지로 보여 주고, 그 위에 핀을 찍는다. 원고와 핀은 사람과 에이전트가 동시에 바꾼다. 그래서 세 가지를 맞춰야 한다. 화면의 PDF가 언제 새로 빌드되는지, 다른 사람이 바꾼 핀과 원고가 화면에 어떻게 들어오는지, 옛 PDF 위에서 찍은 핀 좌표를 믿어도 되는지다. 이 문서는 그 세 가지를 다룬다.

재빌드 흐름, 빌드 상태, 폴링 주기, 점선 마크(`est`) 판정을 바꿀 때 이 문서를 읽고 같은 diff에서 고친다. 엔드포인트 목록과 응답 필드 전체는 [api.md](api.md) 에 있다. 뷰어 조작 요약은 [viewer.md](viewer.md) §조작 한눈에가 맡는다.

빌드의 순수 결과 타입·상태 이름은 [`builds/values.py`](../../src/limn/builds/values.py), 공통 상태·이력·지문은 [`builds/artifacts.py`](../../src/limn/builds/artifacts.py)가 소유한다. `builds/artifacts.py`의 결과 타입 import도 같은 타입을 가리킨다. 요청 경로와 HTTP 응답은 [`builds/routes.py`](../../src/limn/builds/routes.py)·[`http.py`](../../src/limn/builds/http.py)가, 실행 연결은 [`service.py`](../../src/limn/builds/service.py)가 맡는다. 같은 기능의 [`completion.py`](../../src/limn/builds/completion.py)는 주어진 결과·시각·원본 기준에서 이력과 화면 상태를 계산한다. [`run.py`](../../src/limn/builds/run.py)는 문서별 잠금·추적·이력을, [`engine.py`](../../src/limn/builds/engine.py)는 원고 복사·컴파일·쪽 교체·보기 전용 PDF 렌더를 맡는다. 잠금·상태·mtime 캐시는 `Doc`이 갖고, 실행 설정은 서비스가 호출 시점에 받는다. 그림 문서의 가져오기와 빌드 명령 실행은 같은 기능의 [`figure.py`](../../src/limn/builds/figure.py)가, 빌드마다 보관한 지도 사본 읽기와 지도 경로 검사는 공통 `builds/artifacts.py`가 맡는다(§그림 문서).

`--git-pull`의 판단은 순수 [`sync/rules.py`](../../src/limn/sync/rules.py)가, git 호출과 원격 감시는 [`run.py`](../../src/limn/sync/run.py)가 맡는다. 규칙은 pull 결과와 다시 빌드할 문서를 정하고, 실행은 원고 경로·문서·Git 실행기·시계를 인자로 받는다.

[`sync/service.py`](../../src/limn/sync/service.py)는 실행별 pull·감시 상태를 받아 빌드와 meta에 연결한다. [`server.py`](../../src/limn/server.py)는 동기화와 PDF 감시를 런타임 스레드로 시작하고 `RT.stop()`으로 끝낸다. `--git-pull`과 보기 전용 렌더는 빌드 단계로 넘긴다.

폴링 응답(`GET /api/meta`·`/api/docs`·`/api/outline-labels`)은 [`documents/`](../../src/limn/documents/http.py)가 소유한다. 순수 읽기는 문서·설정·동기화 상태를 인자로 받는다. 라이트 meta는 핀 동기화 쓰기를 건너뛰고, 전체 meta의 핀 개수만 `snapshot_pins()`를 거친다.

> **한눈에**
>
> 재빌드는 동기(`POST /api/rebuild`)와 비동기(`?async=1` + `GET /api/build`) 두 경로가 같은 빌드 함수를 쓴다. `--git-pull` 을 켜면 빌드 전에 원격 main을 fast-forward로 당긴다. 에이전트용 응답은 로그를 줄여 보낸다. 뷰어는 쓰기가 없는 라이트 meta를 5초마다 폴링해 변화가 있을 때만 핀을 다시 읽는다. 핀 마크를 실선으로 그릴지 점선으로 그릴지는 서버가 빌드 지문으로 판정한다. 보기 전용 PDF는 빌드 대신 파일 변화를 감시하고, 그림 문서는 지도와 PDF가 서로 맞을 때만 가져온다. 인스턴스 소유자가 빌드 명령을 정한 그림 문서는 기동·재빌드 요청과, `--git-pull` 에서 명령이 밀렸을 때(마지막으로 돈 커밋이나 명령의 경로가 지금과 다르거나 실행이 끊겼을 때) 그 명령을 먼저 돌린다.

`src_mtime` 의 2초 캐시와 그 잠금은 각 `Doc` 이 함께 소유한다. 한 문서의 캐시를 읽거나 채우는 동안 다른 문서의 캐시를 막지 않는다. 추적 빌드에서 원고 mtime을 재는 단계가 실패하면 컴파일 단계의 예상 밖 실패와 같이 `BuildAborted("crashed")` 를 기록하고 빌드 상태를 `fail` 로 끝낸다.

새 쪽을 만든 뒤 원고 mtime 기준값이나 빌드 결과를 기록하는 단계가 예상 밖으로 실패하면 원래 오류를 호출자에게 전달하고, 메모리 상태의 `running`·진행 단계·시작 시각은 실패 상태로 정리한다. 이미 공개된 쪽 디렉터리와 `pages.cur` 는 되돌리지 않아 실제로 공개된 빌드의 증거를 남긴다. 정상적인 결과의 기록 순서와 응답은 그대로다.

## Typst 빌드

같은 버전의 소스 배포본 루트에서 `cargo install --locked --path typst`로 `limn-typst`를 설치한다. 서버 계정의 PATH에 이 도구와 Poppler가 필요하다. 시스템 글꼴을 쓰면 Fontconfig도 설치한다. 서비스의 PATH는 `LIMN_UNIT_PATH` 설정을 확인한다. 서버와 도구를 함께 갱신하며, 되돌릴 때는 먼저 Typst 등록을 빼고 이전 버전을 실행한다. 핀과 마지막 정상본은 지우지 않는다.

`--main main.typ`은 원고 루트의 파일이다. 자동 탐지는 기존 LaTeX 후보가 없을 때 루트의 보이는 `.typ` 일반 파일 하나를 고른다. `--doc 'paper=본문:paper::src/main.typ'`은 `paper/` 아래 자료를 사용한다. 기동·수동 빌드와 원고 감시는 같은 문서 잠금을 쓴다. 원고 감시는 후보 파일의 이름·크기·수정 시각·메타데이터 변경 시각과 inode를 비교한다. 실패한 입력은 바뀌거나 수동 요청이 올 때까지 재시도하지 않는다. 빌드 중 바뀐 입력은 다음 순회가 잡는다.

`engine.compile_typst`가 임시 사본에서 `limn-typst --protocol=1`을 실행한다. `artifacts.TYPST_EXTS`의 로컬 소스·그림·자료만 복사한다. 숨긴 경로·링크·상태·빌드 출력 폴더는 제외한다. 사본과 PDF는 각각 256 MiB, 지도는 32 MiB, 원문은 파일당 4 MiB·합계 16 MiB까지다. 외부 패키지는 자동으로 가져오지 않는다. 필요한 파일은 빌드 루트 안에 두고 상대 경로로 불러온다.

한 번 배치한 결과에서 PDF와 글자·그림의 원본 줄, 쪽, 정규화한 사각형을 얻는다. PDF 해시·쪽 수와 입력 경로·줄·좌표가 맞아야 PDF, 쪽 이미지, `source.json`, `typst-inputs.json`, `typst.json`을 한 발행본으로 채택한다. 실패하면 이전 발행본과 핀을 유지한다. API는 지도를 직접 내보내지 않는다.

## 컨테이너의 TeX

LaTeX 문서가 있는데 `latexmk`가 PATH에 없고 Docker가 응답하면, 서버는 `latexmk`·`synctex`·Poppler를 Docker 컨테이너에서 돌린다([ADR-0082](../adr/0082-tex-container.md) D1·D2). 서버 자신은 호스트에 남으므로 신원, 바인드, Git, 토큰의 경계는 같다. 선택 규칙은 순수 모듈 [`tex_rules.py`](../../src/limn/builds/tex_rules.py)가, 실행은 [`tex_container_service.py`](../../src/limn/builds/tex_container_service.py)가 맡는다.

| `--tex` | 동작 |
| --- | --- |
| `auto` (기본) | `latexmk`가 있으면 호스트의 도구를 쓰고 Docker를 부르지 않는다. 없으면 컨테이너를 쓴다. Docker도 없거나 컨테이너를 못 띄우면 경고를 찍고 빌드 없이 뜬다 |
| `host` | 늘 호스트의 도구를 쓴다 |
| `docker` | 늘 컨테이너를 쓴다. 못 쓰면 이유를 알리고 시작을 거부한다. TeX가 있는 컴퓨터에서도 원고 코드를 가두는 데 쓸 수 있다 |

**이미지.** 처음 쓸 때 [`tex_image/Dockerfile`](../../src/limn/builds/tex_image/Dockerfile)로 `limn-tex:<Dockerfile 해시>`를 만든다. 몇 분이 걸리고 디스크를 1.3 GB쯤 쓰며, 진행 상황은 터미널에 나온다. 서비스 관리자가 띄운 서버(`NOTIFY_SOCKET`)는 `auto`에서 이미지를 만들지 않는다. 기동 확인이 기다리다 실패로 끝나기 때문이다. 그때는 `limn serve --tex docker`를 터미널에서 한 번 실행한다. 이미지에 없는 패키지가 필요하면 `--tex-image`로 `latexmk`·`synctex`·Perl·Poppler가 든 다른 이미지를 준다.

**격리.** 컨테이너는 둘이다. `build`는 `latexmk`를 돌리고 빌드 사본만 쓰기로 본다. `read`는 SyncTeX와, 호스트에 없는 Poppler 도구를 돌리고 상태 폴더를 읽기 전용으로 본다. 원고의 `latexmkrc`가 상태 폴더의 토큰 해시를 읽지 못하게 나눈 것이다. 둘 다 네트워크와 capability가 없고 홈 폴더를 보지 못한다. 폴더는 호스트와 같은 경로에 마운트한다. SyncTeX와 `latexmk`가 절대 경로를 기록하고 묻기 때문이다.

**명령과 수명.** `~/.cache/limn/tex/<상태 폴더 해시>/`에 도구 이름의 명령을 쓰고 서버 프로세스의 PATH 맨 앞에 둔다. 명령은 인자를 `docker exec`에 그대로 넘긴다. 명령 파일에는 이미지 ID가 적힌다. 이미지가 바뀌면 파일이 바뀌어 다음 빌드가 처음부터 돌고, 재시작만으로는 바뀌지 않아 따뜻한 빌드가 이어진다. 컨테이너는 서버가 쥔 파이프를 읽고 있어서 서버가 강제로 끝나도 함께 사라진다. 시간을 넘긴 도구는 서버가 `docker` 클라이언트를 끝내면, 컨테이너 안의 [`run.pl`](../../src/limn/builds/tex_image/run.pl)이 표준 입력이 닫힌 것을 보고 프로세스 그룹째 끝낸다. 그러지 않으면 남은 `latexmk`가 다음 빌드의 사본을 고쳐 쓴다.

**세션.** 드래그 한 번은 SyncTeX와 Poppler를 여러 번 부른다. 부를 때마다 `docker exec`를 띄우면 답보다 띄우는 시간이 길어서, 이 도구들은 명령을 거치지 않고 `read` 컨테이너에 열어 둔 세션으로 간다. 부르는 쪽은 [`tool_route.py`](../../src/limn/platform/tool_route.py)의 `run_tool`로 도구를 이름으로 부르고, 경로가 등록되지 않았으면 PATH에서 바로 띄운다. 세션([`tex_sessions_service.py`](../../src/limn/builds/tex_sessions_service.py)) 하나는 컨테이너 안의 [`serve.pl`](../../src/limn/builds/tex_image/serve.pl)과 이어져 한 번에 한 호출을 처리한다. 동시에 온 호출은 세션을 더 열고, 쉬는 세션은 네 개까지 남긴다. 시간을 넘긴 도구는 `serve.pl`이 프로세스 그룹째 끝내고 세션은 이어진다. 쉬는 동안 끊긴 세션은 다음 호출이 새로 연다. SyncTeX나 Poppler를 새로 부르는 코드는 `subprocess` 대신 `run_tool`을 쓴다.

**제한.**

- 호스트의 `~/.latexmkrc`, `TEXINPUTS`, 따로 설치한 글꼴과 `.sty`는 보이지 않는다. 필요한 파일은 원고 폴더에 둔다.
- 원고 밖을 가리키는 심볼릭 링크는 컨테이너에서 끊긴다.
- 변경 비교 PDF는 호스트의 `bwrap`과 TeX가 있어야 만든다([api.md](api.md) §실행 환경과 격리).
- Docker 데몬이 다시 시작하면 빌드가 실패한다. Limn을 다시 시작한다.
- Podman과 다른 기기의 Docker는 지원하지 않는다.

## 신뢰 가정 — 원고 저장소는 믿는 코드다

본 빌드는 원고를 믿는 코드로 다룬다. 서버는 원고 사본에서 `latexmk -pdf -synctex=1 -interaction=nonstopmode <main>` 을 서버 계정의 권한으로 돌린다. 엔진은 원고의 latexmkrc 가 고를 수 있다. latexmk 가 도는 폴더의 `.latexmkrc`·`latexmkrc` 가 `$pdf_mode` 를 정하면 그 길로 PDF를 만든다. 5면 XeLaTeX, 4면 LuaLaTeX, 2·3이면 DVI를 거친다. main 파일 첫 20줄 안의 편집기 엔진 줄(`% !TEX program = xelatex`, TeXShop 의 `TS-program` 도, `engine.magic_pdf_mode`)도 엔진을 고른다. 이름은 `pdflatex`·`xelatex`·`lualatex` 만 알아듣고, 값 전체(뒤에 붙은 `%` 주석 앞까지)를 이름으로 읽으며(`xelatex-dev` 는 `xelatex` 가 아니다), 첫 줄 하나만 본다. 파일 크기와 관계없이 앞 64 KiB 안의 온전한 줄만 읽고(그 끝에서 잘린 줄은 버린다), latexmk 를 돌리기 전에 사본에서 한 번 읽는다. rc 가 빌드 중에 사본의 main 파일을 고쳐도 스위치와 다이제스트는 같은 엔진을 적는다. rc 가 모드를 정하면 rc 가 이긴다. latexmk는 rc 파일을 명령줄 스위치보다 먼저 읽으므로 `-pdf` 를 그냥 주면 rc가 고른 엔진을 pdfLaTeX로 덮는다. 그래서 원고에 rc 가 있으면 `-pdf` 대신 `-e '<PDF 모드 채우기·출력 위치 되돌리기>'`(`engine.after_rc`)를 주고, 시스템 rc 자리(`LATEXMKRCSYS`)에 Limn의 rc(`builds/limn_latexmkrc.pl`, `engine.latexmk_env`)를 둔다. latexmk 는 이 파일을 다른 rc 와 명령줄보다 먼저 읽는다. 이 파일은 먼저 서버가 latexmk 에 준 `LATEXMKRCSYS`(없었으면 없음)와 시스템 rc 목록을 되돌려 놓아, 기계의 rc 와 그것이 띄우는 도구가 Limn 없이 돌 때와 같은 환경을 보게 한다. 그다음 latexmk 자신의 읽기 루틴으로 기계의 시스템 rc, 사용자 rc, 원고 rc 를 latexmk 와 같은 순서·같은 조건(`$auto_rc_use`)·같은 경고로 읽고, 원고 rc 가 실행되기 바로 앞에서 출력 모드를 latexmk 의 미설정 값 0으로 되돌린다. 원고 rc 가 시스템 rc 나 사용자 rc 자리에서 먼저 읽히면 그 앞에서 되돌리고, 그 뒤에 읽히는 기계의 rc 가 출력 모드를 바꿔도 원고 rc 가 남긴 값으로 되돌린다. 같은 파일을 두 번 읽지 않는다. 이 루틴이 없는 latexmk 에서는 rc 를 하나도 읽지 않고 빌드를 멈춘다. 그래서 기계의 `$pdf_mode` 는 엔진을 고르지 못한다. 시스템 rc 하나(`$pdf_mode = 4`)가 그 기계의 모든 원고를 LuaLaTeX로 바꾸지 않게 하려는 것이다. 원고 rc 가 정한 값은 Perl이 그대로 평가하고(`$pdf_mode ||= 5` 도 XeLaTeX다), 마지막 `-e` 코드가 모드가 비었으면 엔진 줄이 고른 모드나 1로 채우고, PDF가 아닌 출력을 끄고, `$out_dir`·`$aux_dir`·`$out2_dir`·`$jobname` 을 비운다. 빌드는 PDF·SyncTeX·`.aux`·`.fls` 를 latexmk 가 도는 폴더에서 main 파일 이름으로 읽기 때문이다. 원고에 rc 가 없으면 스위치는 예전 그대로 `-pdf -synctex=1 -interaction=nonstopmode` 이고, 엔진 줄이 XeLaTeX·LuaLaTeX 를 고르면 `-pdf` 자리에 `-pdfxe -xdv-`·`-pdflua` 가 선다(`-pdfxe` 는 기계 rc 의 `$xdv_mode` 를 끄지 않는다). XeLaTeX·DVI 길의 중간 파일(`.xdv`·`.dvi`·`.ps`)은 다른 부산물처럼 사본에 남고, latexmk 의 최신 줄이 PDF와 함께 그것을 대상으로 적어도 따뜻한 빌드로 인정한다(§따뜻한 LaTeX와 변경 없는 재빌드). `-norc` 를 주지 않고 격리(bwrap)도 없으므로, 원고 저장소에 든 `latexmkrc`·`.latexmkrc`(Perl)가 그 계정으로 그대로 실행되고, TeX은 배포판 기본값의 shell escape 설정으로 돈다. 원고 사본은 점 폴더도 함께 복사한다(§재빌드 (동기)). 그래서 **원고 저장소에 푸시할 수 있는 사람은 서버에서 코드를 돌릴 수 있다.** `--git-pull` 을 켜면 원격 `main` 에 푸시만 해도 1분 안에 자동 재빌드가 그것을 실행한다(§자동 확인). 끄더라도 editor·agent 의 재빌드 요청이나 다음 빌드에서 실행된다.

- Limn은 푸시하는 사람을 모두 믿는 원고 저장소만 가리키게 한다. 자동 확인은 `main` 만 fast-forward 하므로 남의 PR 브랜치가 저절로 빌드되지는 않지만, `main` 에 머지되면 빌드된다.
- 서버 계정에는 원고 빌드에 필요한 것만 둔다. 같은 계정의 다른 저장소 자격 증명이나 토큰 파일은 원고 쪽 코드가 읽을 수 있다.
- 그림 문서의 빌드 명령도 같은 가정 위에 있다. 인스턴스 소유자가 그림 문서에 빌드 명령을 정하면 서버는 원고 트리 안의 그 실행 파일을 서버 계정으로 격리 없이 돌린다(§그림 문서의 빌드 명령). 원고 저장소에 푸시할 수 있는 사람은 그 파일과 그것이 부르는 코드를 바꿀 수 있다. 명령을 정하지 않은 그림 문서에서는 Limn이 그림 저장소의 코드를 돌리지 않는다.
- 비교 PDF 빌드(`/api/revision-build`)는 다르다. 과거 커밋의 스냅샷을 `bwrap` 격리 안에서 `latexmk -norc -no-shell-escape` 로 돌려 원고의 `latexmkrc` 를 읽지 않고, 홈 디렉토리·원본 저장소·네트워크도 보이지 않는다([api.md](api.md) §실행 환경과 격리). 스냅샷은 문서를 등록한 경로의 빌드 루트를 Git 객체에서 만들며, 점으로 시작하는 이름 아래의 파일은 blob을 읽기 전에 뺀다. 빌드 사본이 점으로 시작하는 폴더를 건너뛰는 것과 같은 규칙이고, 이름은 원고 폴더 기준으로 본다. 빌드 루트 자체가 그런 이름 아래이면 스냅샷을 만들지 않는다([api.md](api.md) §비교 PDF 실행과 캐시).
- 컨테이너의 TeX(§컨테이너의 TeX)를 쓰면 본 빌드도 격리된다. `latexmkrc`는 그대로 돌지만 빌드 사본 밖의 파일과 네트워크에 닿지 못한다. 격리가 커널을 공유하므로 믿지 않는 원고를 여는 근거로 삼지는 않는다.
- 본 빌드도 같은 방식(`-norc`, 격리)으로 돌리는 선택 인자는 나중의 후보다. 약속이 아니고 지금 동작은 그대로다. `latexmkrc` 에 기대는 원고가 있어서 기본값으로 켜면 그런 빌드가 깨진다.

이 가정은 [SECURITY.md](../../SECURITY.md) §The manuscript repository is trusted code 와 [operations.md](operations.md) §보안 제약에도 적었다.

## 재빌드 (동기)

`POST /api/rebuild` 는 원고를 다시 빌드하고 끝날 때까지 기다린다. 잠금 하나로 한 번에 하나만 돈다. 이미 빌드 중이면 기다리지 않고 `409 {"ok": false, "busy": true}` 를 준다.

여러 문서(`--doc`)면 잠금, 빌드 상태(`GET /api/build?doc=`), 빌드 이력, `build_seq` 가 **문서마다** 따로다. 그래서 서로 다른 문서는 동시에 빌드된다. 빌드 폴더가 문서마다 따로라 서로의 `.aux` 를 밟지 않는다. `--git-pull` 은 저장소 단위로 한 번이다(§재빌드 전 원격 main 당겨오기 (`--git-pull`)).

### 빌드 상태

| `state` | 조건 | 화면 |
| --- | --- | --- |
| `ok` | 새 PDF가 나왔고 LaTeX 로그에 `! ` 줄이 없다. 또는 원고가 화면 빌드와 같아 아무것도 돌리지 않았다(`unchanged: true`, §따뜻한 LaTeX와 변경 없는 재빌드) | 새 쪽으로 교체. 변경 없음이면 그대로 |
| `ok_errors` | 새 PDF는 나왔지만 `! ` 줄이 있다(nonstopmode의 `\undefinedmacro` 등) | 새 쪽으로 교체 + 오류 패널 |
| `fail` | 원고 사본을 못 믿거나, 새 PDF가 없거나(이번 실행이 PDF를 쓰지 않았다. 실행 전후의 (mtime_ns, 크기, inode)가 같고, latexmk가 남긴 PDF를 믿을 조건(§따뜻한 LaTeX와 변경 없는 재빌드)도 맞지 않는다), 시간 초과, SyncTeX 파일이 없거나, 쪽을 못 그렸다. 그림 문서의 빌드 명령이 실패했거나 맞지 않는 지도와 PDF를 남겼다 | **이전 쪽 그대로** |

비동기 조회(`GET /api/build`)에는 빌드 전의 `idle` 과 진행 중인 `running` 이 더 있다(§비동기 재빌드). 다섯 이름은 `limn/builds/values.py` 의 `BuildState`(`BUILD_STATES`)다.

### 빌드 결과

빌드 한 번은 값 하나로 끝난다. 상태 문자열이 든 dict를 돌려주지 않는다. 경우마다 frozen dataclass가 따로 있고, 코드는 `match` 로 타입을 가른다(타입 검사의 `reportMatchNotExhaustive` 가 빠진 경우를 잡는다). 모두 [`src/limn/builds/values.py`](../../src/limn/builds/values.py)에 있다.

| 값 | 뜻 | `state` |
| --- | --- | --- |
| `BuildOk` | 새 쪽, LaTeX 오류 없음 | `ok` |
| `BuildUnchanged` | 원고 사본이 화면 빌드와 같아 latexmk·쪽 그리기를 하지 않았다. 또는 그림 문서의 빌드 명령이 화면 빌드와 같은 지도와 PDF를 남겼다. 새 쪽도 `build_seq` 도 없다(§따뜻한 LaTeX와 변경 없는 재빌드, §그림 문서의 빌드 명령) | `ok` |
| `BuildOkWithErrors` | 새 쪽, `! ` 줄 있음(`errors`) | `ok_errors` |
| `CopyFailed` | 원고 사본을 못 믿어 컴파일하지 않았다 | `fail` |
| `BuildFailed(kind)` | 컴파일했거나 빌드 명령을 돌렸지만 새 쪽이 없다. `kind` 는 `timeout`(latexmk나 빌드 명령이 시간을 넘김)·`no_pdf`·`no_synctex`·`render`(pdftoppm)·`pdf_copy`(PDF 사본을 쪽 옆에 못 둠)·`figure_build`(그림 문서의 빌드 명령이 0이 아닌 코드로 끝났거나, 시작하지 못했거나, 더 이상 원고 트리의 실행 파일이 아니다)·`figure_unready`(빌드 명령은 성공했지만 지도와 PDF가 맞지 않는다) | `fail` |
| `BuildAborted(kind)` | 아무것도 재기 전에 멈췄다. `kind` 는 `pdf_missing`(보기 전용 PDF가 없다)·`figure_unready`(감시 밖에서 가져오기를 불렀는데 그림 문서의 지도와 PDF가 맞지 않는다. 감시는 여기까지 오지 않고 기다린다)·`crashed`(추적 빌드의 예상 밖 예외)·`worker_crashed`(백그라운드 스레드의 예상 밖 예외) | `fail` |

실패 셋의 이름은 `FailedBuild`, 끝난 빌드 전체는 `FinishedBuild` 다. 빌드를 시작하는 쪽의 값은 따로다. 이미 빌드 중이면 `BuildBusy`, 백그라운드 빌드를 걸었으면 `BuildStarted`, 기동 때 쪽이 이미 맞아 빌드하지 않았으면 `BuildSkipped` 다. 쪽 그리기(`render_pages`)는 새 디렉토리나 `PagesNotRendered(kind)` 를 돌려준다.

실패 로그의 첫 문장은 빌드의 응답 모듈이 소유한다. [`src/limn/builds/answer.py`](../../src/limn/builds/answer.py)의 `BUILD_FAILURES` 표가 `kind` 마다 한국어 문장 하나를 갖고, `build_failure_log` 가 그 문장에 세부(사본 오류, `OSError`, PDF 경로, 빌드 명령의 종료 코드, 예외의 repr)를 채운 뒤 latexmk나 그림 문서의 빌드 명령이 돌았으면 줄바꿈과 그 마지막 줄을 붙인다. 조립 지점(`server.py`)이 이 함수를 추적 빌드(`run_tracked`)와 백그라운드 빌드(`build_in_background`)에 넘기므로, 응답의 `log`, `GET /api/build` 의 `log_tail`, `builds.json` 의 `last.log_tail`, 기동 거절 문구가 모두 같은 글이다. 비교 PDF는 `revisions/answer.py`의 `REVISION_FAILURES`가 같은 역할을 맡는다.

원격 main 감시(`sync/run.py`)는 문서의 마지막 빌드가 실패했는지를 공통 `builds/artifacts.py`의 `last_build_failed` 로 읽는다. 빌드 상태 dict를 직접 들여다보지 않는다.

### 응답

`POST /api/rebuild` 의 본문은 한 곳, [`builds/answer.py`](../../src/limn/builds/answer.py) 의 `finished_build_body` 가 만든다. 키 순서는 `ok`(state≠fail), `state`, `errors: [{"line", "msg"}]`, `log`, `elapsed_s` 이고, 그 뒤로 빌드가 간 데까지만 붙는다. `pull`(`--git-pull` 일 때), `src_mtime`(LaTeX 빌드가 컴파일한 원고의 mtime), `src_hash`(사본의 지문을 잰 뒤. 못 읽었으면 `null`), 새 쪽이 나왔으면 `head`·`build`(새 쪽 디렉토리 이름)·`pages`(새 쪽 수)다. 변경 없는 재빌드는 `ok` 빌드와 같은 키에 `build`(화면에 남은 쪽 디렉토리)와 맨 뒤 `unchanged: true` 가 붙고, `log` 는 빈 글이다. 원고 사본에서 멈춘 실패에는 `src_hash` 가 없고, `BuildAborted` 는 앞의 다섯 키만 있다(`elapsed_s` 0.0). 상태 코드와 다이어트는 `rebuild_answer`(동기)와 `rebuild_started_answer`(비동기)가 정한다.

| 필드 | 뜻 |
| --- | --- |
| `errors` | `! ` 줄과 그 뒤 `l.<n>` 줄을 최대 5건 |
| `head` | 그 빌드가 컴파일한 커밋의 짧은 해시. 원고 사본을 만들기 직전에 읽으므로, latexmk가 도는 사이 다른 문서의 pull이 HEAD를 옮겨도 복사한 커밋이다. 성공 때만 있고 `<state_dir>/head.txt` 와 같은 값이다 |
| `pull` | `--git-pull` 일 때만 채워진다(§재빌드 전 원격 main 당겨오기 (`--git-pull`)) |
| `log` | §에이전트 응답 다이어트를 따른다 |

### 쪽 교체

쪽 이미지는 새 디렉토리 `pages-<build_id>/` 에 먼저 그린다. 그다음 포인터 파일 `pages.cur` 를 원자적으로 바꾼다. 그래서 빌드 중에도, 전환 직후 옛 URL로도 쪽 요청이 끊기지 않는다. 뷰어는 새로고침 없이 이미지만 바꾼다. 보던 쪽과 쓰던 메모는 그대로 유지한다.

쪽 그리기(`engine.render_pages`, phase `render`)는 쪽마다 `pdftoppm` 을 따로 돌린다.

- 쪽 수를 세기 전에 PDF를 숨겨진 쪽 폴더에 한 번 복사한다. `pdfinfo`와 모든 쪽의 `pdftoppm`은 그 사본을 읽고, 같은 사본을 쪽 이미지 옆에 공개한다. 원본이 렌더 중 바뀌어도 한 빌드의 쪽과 PDF가 서로 다른 버전으로 섞이지 않게 하기 위해서다.
- 쪽 수는 `pdfinfo` 로 읽는다. LaTeX 빌드는 이 호출에서 모든 쪽의 회전각과 용지 경계도 함께 읽는다. 서버는 PDF 경로·장치·아이노드·크기·나노초 수정 시각으로 식별한 최근 16개 판의 정보를 보관한다. 재시작이나 캐시 교체 뒤에는 처음 위치를 물을 때 PDF 한 번에서 모든 쪽을 읽는다. 회전한 쪽이 없는 판은 이후 회전용 외부 명령을 부르지 않는다. 쪽마다 `pdftoppm -r <dpi> -f <n> -l <n> -singlefile` 이 PPM을 표준 출력으로 내고, 서버가 그것을 표준 라이브러리(`zlib`)로 PNG로 바꾼다(`builds/png.py`). 모든 줄을 필터 0(None)으로 두고 zlib 수준 1로 압축한다. `pdftoppm -png` 는 시간의 절반을 PNG 압축에 쓰기 때문이다. 픽셀은 `pdftoppm -png` 가 저장하던 것과 같고 바이트만 다르다. 파일 이름도 같은 규칙이다. `page-<n>.png` 의 `n` 은 전체 쪽 수의 자릿수만큼 0을 채운다(9쪽이면 `page-1`, 10쪽이면 `page-01`). `page_list` 의 정렬과 쪽 크기 계산은 그대로다.
- 동시에 도는 `pdftoppm` 은 `min(8, CPU 수)` 개까지다. 1쪽부터 차례로 맡긴다. 한 쪽의 PPM은 150 dpi A4에서 약 6.5 MB라, 순간 메모리는 그 몇 배다.
- 렌더 전체의 시간 한도는 600초다. 쪽마다 남은 시간을 넘겨받는다.
- 한 쪽이라도 못 그리면 빌드는 `BuildFailed("render")` 다. 로그 첫 줄의 세부가 그 쪽 번호와 `pdftoppm`(또는 `pdfinfo`)의 마지막 메시지를 알린다. 아직 시작하지 않은 쪽은 그리지 않는다.
- 그리는 동안의 폴더는 `.pages-<build_id>.part` 다. 이 이름은 클라이언트가 보낼 수 있는 빌드 이름(`valid_build_name`)이 아니므로, 반쯤 그린 폴더를 아무도 요청할 수 없다. 쪽과 PDF·SyncTeX 사본이 모두 들어간 뒤에야 한 번의 rename으로 `pages-<build_id>` 가 된다. 복사·렌더 실패와 예상 밖 예외 모두 이 폴더를 지운다. 프로세스가 죽어 남은 폴더는 그 문서의 다음 렌더가 지운다.
- **쪽 기억.** 시각 이름의 쪽 폴더는 위처럼 숨긴 이름으로 다 쓴 뒤 한 번의 rename으로 발행하고, 화면에 있는 동안 아무도 쓰지 않으며, 그 이름은 다른 빌드에 다시 주지 않는다. 그래서 실행은 화면 빌드의 쪽 폴더가 가진 `page-*.png` 이름의 수와 쪽마다의 픽셀 크기를 한 번 읽어 기억한다(`builds/artifacts.py`의 `PageFolderCache`, 실행마다 하나, 메모리에만). 열쇠는 문서 상태 폴더와 빌드 이름이고 stat도 시계도 쓰지 않는다. 확인할 것이 없기 때문이다. 묻는 것은 문서 요약(`GET /api/meta`·`GET /api/docs`)뿐이고, 이름으로 부른 빌드(pick, 핀의 쪽 검사)는 가볍게 남긴 폴더일 수 있어 전처럼 디스크에서 읽는다. 읽은 것을 담는 조건은 셋이다.
  - 이름이 시각 이름이다. 옛 배치의 `pages` 는 다시 쓰일 수 있는 이름이라 담지 않고 요청마다 읽는다.
  - 읽기가 온전했다. 이름이 하나 이상이고 모든 그림의 크기를 읽었다. 읽지 못한 그림은 한 번의 I/O 오류일 수 있고, 담으면 다음 요청들이 그 오류를 물려받는다.
  - 읽은 뒤에도 `pages.cur` 가 그 이름을 가리킨다. 읽는 동안 쪽이 교체됐다면 그 폴더는 지워지는 중일 수 있고, 반쯤 남은 목록을 그 빌드의 쪽으로 담으면 안 된다.

  문서 하나에는 빌드 하나만 담는다. 문서의 새 빌드를 담을 때 그 문서의 앞 빌드를 버리므로, 기억은 오래 돌아도 화면에 있는 쪽만큼이다. 쪽(행) 수의 합은 `PAGE_ROWS_MAX` 를 넘지 않고, 남은 자리에 들어가지 않는 폴더는 담지 않으며 이미 담은 폴더는 그대로 둔다. 자리를 내려고 앞서 담은 폴더를 버리면, 화면의 쪽이 한도를 넘는 인스턴스에서는 폴링마다 문서들이 서로를 밀어내 아무 문서도 기억에 남지 않는다. 담지 않은 폴더는 요청마다 읽을 뿐 답은 같다. 제품이 하지 않는 일은 보지 못한다. 발행된 폴더 안의 쪽 그림을 손으로 지우거나 바꾸면 그 실행은 처음 읽은 쪽을 다음 빌드나 재시작까지 답한다. 그 주소의 그림을 1년 동안 캐시하는 브라우저와 같은 전제다. 출처: [ADR-0052](../adr/0052-page-folder-memory-and-display-path.md) D1–D3·D5.
- 빌드 이름은 초 단위 시각이다. 같은 초에 이미 있는 폴더나 `builds.json` 이력에 남은 이름이면 `-<n>` 을 붙인다. 지워진 빌드의 이름도 다시 쓰지 않으므로, 빌드 이름이 들어간 URL은 언제나 같은 이미지를 가리킨다. 그래서 그 URL(`/pages/<빌드>/<쪽>`, `/pdf?build=<빌드>`)은 1년 동안 캐시한다([api.md](api.md) §화면·PDF·정적 파일).

### 쪽 폴더 보존과 빌드 붙잡기

새 쪽을 화면에 올리면(`engine.commit_pages`) 지금 폴더와 바로 앞 폴더만 남기고 나머지 쪽 폴더는 지운다. 예외는 붙잡힌 빌드다. 뷰어가 오프라인에서 핀을 모을 때, 내려받아 둔 빌드가 비행 중의 재빌드 몇 번으로 지워지면 돌아와 다시 보낸 pick이 모두 `pdf_build_gone` 이 되기 때문이다.

- **붙잡기 파일.** 문서 상태 폴더의 `holds.json` 이 `{"<빌드 이름>": {"until": "<ISO 8601, 오프셋 포함>", "at": "<ISO 8601>", "by": "<요청자 login>", "holders": {"<holder>": "<ISO 8601, 오프셋 포함>"}}}` 을 담는다. `POST /api/hold` 가 쓴다([api.md](api.md) §빌드). 붙잡기는 붙잡은 쪽(`holder`, 브라우저마다 하나)별 몫으로 센다. 한 기기가 제 몫을 놓아도 다른 기기의 몫이 남아 있으면 빌드는 붙잡힌 채다. `holder` 없는 요청은 이름 없는 몫 `""` 이다. `until` 은 살아 있는 몫들의 끝 가운데 가장 늦은 것이고, 쪽 교체는 이것만 읽는다. `holders` 가 없거나 객체가 아닌 항목은 몫 하나(`"": until`)로 읽는다. 원자적 교체로 쓰고, 읽거나 쓸 때마다 끝난 몫과 모양이 틀린 몫(이름이 `""` 도 `holder` 모양도 아님, 끝이 오프셋 없는 시각), 그리고 살아 있는 몫이 없는 항목과 모양이 틀린 항목을 버린다. 64 KiB를 넘는 파일은 붙잡기가 없는 것으로 읽는다(한도를 다 채운 파일도 16 KiB 안이다).
- **한도.** 붙잡기 하나는 최대 7일이고(더 길게 청하면 7일로 줄인다) 기본도 7일이다. 문서마다 살아 있는 붙잡기는 8개까지다. 9번째가 오면 새 것을 뺀 나머지 가운데 가장 먼저 끝나는 것을 버린다. 한 빌드의 몫은 16개까지이고, 17번째가 오면 새 몫을 뺀 나머지 가운데 가장 먼저 끝나는 몫을 버린다. 같은 몫을 다시 붙잡으면 그 몫의 끝 시각만 옮긴다. `days: 0` 은 그 몫만 놓는다.
- **가볍게 남기기.** 지금도 바로 앞도 아닌 쪽 폴더가 끝나지 않은 붙잡기에 있으면 지우지 않고 `page-*.png` 만 지운다. PDF·`.synctex.gz`·`.aux`·`.fls`·`recipe.json`·`source.json`·그림 지도는 남는다. pick과 새 핀의 쪽 검사에 필요한 것은 PDF와 SyncTeX, 그리고 그 빌드가 읽은 원고 줄(`source.json`, §빌드가 읽은 원고 줄)이고, 쪽 이미지는 뷰어가 제 캐시에 이미 가지고 있어 서버가 수십 MB의 PNG를 남길 까닭이 없다. 지우기 전에 쪽마다의 픽셀 크기를 `slim.json`(`{"pages": [{"name", "w", "h"}]}`)에 적는다. 그래서 그 빌드를 이름으로 부른 pick과 핀은 쪽 크기를 `slim.json` 에서 읽어(`artifacts.page_sizes`) 전과 같은 줄을 답한다. 그 빌드의 `/pages/<빌드>/<쪽>` 은 `404` 다.
- **가볍게 남긴 폴더는 화면 빌드가 되지 않는다.** `pages.cur` 는 새로 그린 폴더만 가리키고, 바로 앞 빌드(`artifacts.previous_pages`)를 고를 때도 `slim.json` 이 있는 폴더는 건너뛴다. 변경 보기의 겹쳐 보기와 다음 보존 판단이 쪽 이미지 없는 폴더를 앞 빌드로 쓰지 않게 하기 위해서다.
- **잠금.** 쪽 교체가 남길 폴더를 고르고 지우는 동안 붙잡기 잠금을 쥐고, `POST /api/hold` 는 같은 잠금 안에서 그 빌드 폴더가 아직 있는지 다시 본다. 그래서 붙잡기가 먼저면 쪽 교체가 그것을 보고, 쪽 교체가 먼저면 붙잡기가 `pdf_build_gone` 으로 끝난다. `200` 을 받은 빌드가 곧바로 지워지는 일은 없다.
- 붙잡기가 끝나면 그 폴더는 다음 쪽 교체 때 여느 옛 폴더처럼 지워진다.

### 빌드가 읽은 원고 줄

SyncTeX이 답하는 줄 번호는 **그 빌드가 읽은 원고**의 줄 번호다. 그 뒤 원고가 고쳐지면 같은 번호에 다른 글이 온다. 문단 위에 다섯 줄을 넣으면 그 문단을 가리키던 번호는 앞의 두 문단을 가리킨다. 옛 빌드에 대한 pick은 흔한 일이다. 끊긴 동안 쌓은 핀은 돌아와서 드래그한 빌드로 되짚고(§쪽 폴더 보존과 빌드 붙잡기), 에이전트가 원고를 고친 뒤 재빌드하기 전의 화면도 옛 빌드다. 그래서 LaTeX 빌드는 자기가 읽은 원고의 줄을 쪽 폴더에 함께 남기고, pick은 SyncTeX의 범위를 그 줄에서 지금 원문으로 옮긴 뒤에 쓴다([domain.md](domain.md) §역변환이 두 경로인 이유). 같은 기록을 반대 방향으로도 쓴다. 줄 핀의 상자는 지금 원문에서 고른 범위를 그 줄로 되읽은 뒤에 SyncTeX에 묻는다([domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역).

그림 문서도 같다. 요소 지도의 `src` 줄 번호는 **그림을 렌더한 스크립트**의 줄 번호라서, 그 뒤 스크립트가 고쳐지면 같은 번호가 다른 코드를 가리킨다. 그림 가져오기는 지도가 가리키는 스크립트의 줄을 쪽 폴더에 함께 남기고, 그림 pick은 사다리 단계마다 그 줄에서 지금 스크립트로 범위를 옮긴다([domain.md](domain.md) §그림 문서의 요소 pick).

- **파일.** 쪽 폴더의 `source.json` 이 `{"format": 1, "files": {"<빌드 루트 아래 경로>": ["<줄>", ...]}}` 을 담는다. 경로는 빌드 사본 안의 POSIX 상대 경로(`paper/main.tex`)이고, 줄은 pick이 원문을 읽는 것과 같은 방법으로 나눈다(UTF-8, 줄바꿈 통일, `splitlines`). 그래야 두 줄 목록을 줄 단위로 견줄 수 있다. LaTeX 빌드는 같은 기록에 선택 필드 `inputs`를 함께 쓴다. 키는 `files`에 담긴 경로이고, 값은 `{"names": ["<SyncTeX 입력 이름>", ...], "overflow": false}`다. 빌드할 때 TeX의 작업 폴더를 기준으로 입력 이름을 풀고, 빌드 사본에서 장치와 아이노드가 같은 파일을 찾는다. 이름은 TeX가 기록한 표기를 유지한다. 입력 이름은 UTF-8 기준 4096바이트까지 받는다. 파일의 입력 이름이 여덟 개를 넘으면 빈 목록과 `"overflow": true`를 기록해 조회에서 그 파일의 정규 경로를 쓰게 한다. 줄을 먼저 담고 이름 묶음은 기록의 33 MiB 한도 안에 들어가는 파일만 담는다. 한 조회에서는 여러 파일이 같은 기록을 공유한다. 서버는 1 MiB 이하의 기록 하나를 다음 요청에도 재사용한다. 게시 폴더나 파일의 장치·아이노드·크기·수정 시각이 바뀌면 다시 읽는다([ADR-0060](../adr/0060-published-synctex-input-names.md) D1·D2).
- **무엇을 담나 — LaTeX 빌드.** 두 갈래다. 첫째는 그 빌드가 읽은 원고 파일 가운데 pick이 줄로 답하는 글 파일(`.tex`·`.sty`·`.cls`)이다. 읽은 파일은 그 빌드의 `.fls`·`.fdb_latexmk` 에서 알고, latexmk 전에 사본을 훑은 목록에 있는 파일만 담는다. 이 목록은 링크를 따라가지 않고 점으로 시작하는 폴더와 상태 폴더를 건너뛰므로, 원고 트리의 규칙([architecture.md](architecture.md))이 그대로 적용된다. `.fls` 가 없는 빌드(recorder를 끈 문서)는 그 목록의 글 파일을 모두 담는다. 둘째는 **그 빌드의 SyncTeX이 입력으로 적은 파일**이다. TeX은 `\input` 으로 읽은 파일마다 접미사와 상관없이 SyncTeX 파일에 `Input:` 줄을 쓰고, SyncTeX의 답은 그 파일들만 가리킨다. `.tikz`·`.pgf`·`.txt`·`.ltx`·`.pdf_tex`, `\lstinputlisting` 으로 찍은 코드 파일이 여기에 든다. 그래서 `.synctex.gz` 의 `Input:` 줄을 읽어, 사본 안에 있고 원고에도 일반 파일로 있는 것을 접미사를 가리지 않고 담는다. `\openin` 으로 읽은 데이터(`\verbatiminput`, pgfplots의 표 파일)와 그림 파일은 SyncTeX의 입력이 아니라 담지 않는다. latexmk가 사본에만 만든 부산물(`.aux`·`.toc`)은 원고에 없으므로 빠진다. 체크아웃에 그 파일이 남아 있으면(거기서 따로 컴파일한 흔적) 담긴다. pick이 그 파일의 줄로 답하기 때문이다. `.bib`·`.bbl` 은 pick이 거절하는 생성 파일이라 어느 갈래로도 담지 않는다. SyncTeX 파일을 읽지 못하면(gzip이 아님, 풀어서 256 MiB 초과) 첫째 갈래만 담는다.
- **무엇을 담나 — 그림 가져오기.** 지도의 요소가 `src.file` 로 가리키는 스크립트다. pick이 줄을 읽을 수 있는 스크립트만 담는다. 곧 심볼릭 링크를 푼 자리가 문서 폴더 안이고, 점으로 시작하는 이름 아래도 상태 폴더 안도 아니어야 한다([domain.md](domain.md) §그림 문서). `impl.file` 은 열리지 않는 데이터라 담지 않는다.
- **어떻게 읽나.** LaTeX 빌드는 latexmk가 끝난 뒤 빌드 사본에서 읽는다. 사본은 그 빌드만 쓰므로 이때의 내용이 SyncTeX이 번호를 매긴 내용이다. 그림 가져오기는 지도와 PDF를 검사한 뒤 문서 폴더에서 읽는다. 그림에는 사본이 없으므로 이것은 **가져올 때의** 스크립트다. 폴더와 파일을 위 폴더의 디스크립터에서 `O_NOFOLLOW` 로 하나씩 열어, 링크를 따라 밖의 파일을 읽지 않는다. 일반 파일이 아니거나 UTF-8이 아니거나 4 MiB를 넘는 파일은 빼고, 한 기록은 원문 16 MiB까지만 담는다. 이름이 UTF-8이 아닌 파일(다른 인코딩으로 지은 이름)도 뺀다. 기록은 UTF-8로 쓰므로 그 이름을 적을 수 없다. 접미사를 보지 않는 갈래는 내용이 글인지(UTF-8)로 가리므로, 입력으로 읽힌 바이너리는 들어가지 않는다. 한도가 모자라면 첫째 갈래의 글 파일을 먼저 담고 나머지를 이름 순으로 담는다. 큰 `.pgf` 그림이 본문 `.tex` 를 밀어내지 않게 하기 위해서다.
- **수명.** 쪽을 다 그린 뒤 폴더 이름을 붙이기 전에 `recipe.json` 과 함께 쓴다. 폴더와 한 번에 공개되고, 가볍게 남길 때 남으며, 폴더와 함께 지워진다. 원고 글은 그 폴더의 PDF에 이미 들어 있으므로 새로 드러나는 것은 없다. 이 파일은 HTTP로 내주지 않는다.
- **없을 때.** `inputs`가 없거나 형식이 잘못된 기록에서도 `files`의 줄은 읽는다. 이 경우 정방향 조회는 빌드 사본의 정규 경로를 쓴다. 이전 판도 형식 1의 `files`를 읽고 모르는 필드는 건너뛴다. 이 규칙 이전에 만든 빌드, 변경 없는 재빌드로 화면에 남은 옛 빌드, 기록에 그 파일이 없는 경우, 읽을 수 없는 기록(링크, 33 MiB 초과, 모양이 다른 JSON)은 모두 기록이 없는 것이다. 그 pick은 SyncTeX의 번호를 그대로 쓰고 낡은 PDF 경고를 붙인다. 그림 pick은 지도의 번호를 그대로 쓴다. 보기 전용 문서·Markdown·텍스트 문서는 줄 번호를 빌드에서 받지 않으므로 기록도 없다.
- **그림 기록의 한계.** 지도에는 스크립트의 내용을 가리키는 값이 없어서, 기록이 지도를 렌더한 그 스크립트인지 Limn은 확인할 수 없다. 렌더와 가져오기 사이(감시 간격 3초, 또는 서버가 꺼져 있던 동안)에 스크립트가 고쳐졌으면 기록은 고친 뒤의 줄이다. 이때 답은 이 규칙이 없을 때와 같고, 그 뒤의 수정만 따라간다. 지도의 줄 범위가 기록의 길이를 넘으면 기록이 그 스크립트가 아닌 것이 드러난 경우라, 그 요소는 줄을 주지 않는다.

실행 정본은 [`builds/built_source.py`](../../src/limn/builds/built_source.py)(기록을 모으고 읽는다), [`platform/synctex.py`](../../src/limn/platform/synctex.py)의 `synctex_inputs`(TeX가 기록한 입력 이름을 읽는다), [`builds/engine.py`](../../src/limn/builds/engine.py)의 `_sources_read`·`_synctex_named`(LaTeX 빌드가 담을 파일 목록), [`builds/figure.py`](../../src/limn/builds/figure.py)의 `map_scripts`·`source_record`(그림 가져오기가 담을 스크립트)다. 핀 쪽은 빌드의 답 `Publication.built_lines` 로만 이 줄을 받는다.

## 따뜻한 LaTeX와 변경 없는 재빌드

빌드 시간의 나머지 절반은 매번 처음부터 도는 LaTeX다. 그래서 사본은 latexmk의 부산물을 빌드 사이에 남기고, 원고가 화면 빌드와 같으면 아무것도 돌리지 않는다. 판단은 순수 [`builds/warm.py`](../../src/limn/builds/warm.py)가, 파일 일은 `engine.compile_tex` 가 맡는다.

부산물은 언제 지워도 다음 빌드가 처음부터 다시 만드는 캐시다.

### 남기는 부산물

- 사본은 메인 파일의 부산물과 PDF를 남긴다. 부산물은 latexmk를 돌리는 폴더의 `<main>` 에 `.aux`·`.bbl`·`.bcf`·`.blg`·`.fdb_latexmk`·`.fls`·`.idx`·`.ilg`·`.ind`·`.lof`·`.log`·`.lot`·`.nav`·`.out`·`.run.xml`·`.snm`·`.spl`·`.toc`·`.vrb`·`.xdv`·`.dvi`·`.ps` 를 붙인 이름이다(`warm.kept_paths`). 복사(`copy_manuscript`)는 이 경로를 rsync에 고정 제외로 넘기므로 지우지도 덮지도 않는다. rsync가 없을 때의 복사도 이 경로를 비워 두고 나머지만 새로 복사한다. 그래서 latexmk는 바뀐 단계만 돈다. 한 문단을 고치면 pdflatex가 한 번 돈다.
- 원고에 커밋된 같은 이름의 PDF(`<main>.pdf`)는 사본으로 오지 않는다. 그래서 빌드가 쓴 PDF를 덮지 못한다.
- 메인 파일 폴더에 부산물 이름의 파일이 원고로 들어 있으면(arXiv용 `main.bbl` 등) 아무것도 남기지 않는다. 그 파일은 다른 원고 파일과 같이 사본으로 복사되어 쓰이고, 빌드는 매번 처음부터 돈다. 복사가 원고에 없는 파일을 이미 모두 지웠으므로, 빌드 방식이 바뀌어도(§빌드 방식이 바뀌면 처음부터) 복사 뒤에 부산물을 지우지 않는다. 지우면 원고의 그 파일이 사라진다.
- 복사는 `rsync -a --checksum --delete` 다. 사본을 빌드 사이에 남기므로 크기와 mtime(초)이 같은 편집, 곧 직전 복사와 같은 초에 한 글자를 바꾼 편집도 내용으로 가려 사본에 넣는다.
- 화면 빌드가 읽은 입력의 다이제스트가 바뀌거나, 그 빌드의 읽은 파일을 알 수 없으면 latexmk에 `-g` 를 넘겨 규칙을 실행한다. latexmk는 파일 크기와 초 단위 mtime이 그대로면 내용 비교를 생략할 수 있어서, 복사만 정확해도 옛 PDF가 남을 수 있기 때문이다. recorder를 껐거나 원고에 딸려 온 옛 `.fls` 를 신뢰하지 못하는 경우도 같은 보정이 필요하다. 빌드 사본에 `<main>.synctex.gz` 가 없을 때도 `-g` 를 넘긴다. latexmk는 SyncTeX 파일을 따지지 않아 사본이 최신이라고 보고, 그 빌드는 `no_synctex` 로 끝나기 때문이다. `-g` 는 `.aux`·`.bbl` 같은 부산물을 지우지 않는다. 한 단어 편집은 남은 `.aux` 로 pdflatex 한 번에 끝나고, 읽은 입력이 그대로인 채 dpi만 바뀐 재빌드는 이 옵션 없이 남은 PDF를 다시 그린다.
- 강제 재빌드(`POST /api/rebuild?force=1`)는 시작 전에 부산물과 PDF·SyncTeX를 지운다. `ok` 로 끝나지 않은 빌드(`ok_errors`·`fail`)와 예상 밖 예외로 죽은 빌드도 끝난 뒤 지운다. 다음 빌드는 처음부터 돈다. 그래서 옛 `.aux`·`.bbl` 이 실패한 빌드를 넘어 남지 않는다.
- 빌드 방식이 바뀐 빌드도 latexmk를 돌리기 전에 지운다(§빌드 방식이 바뀌면 처음부터).

파일이 이번 실행에서 쓰였는지는 실행 전후의 (mtime_ns, 크기, inode)로 가른다. 직전 빌드의 1초 안에 실패한 빌드가 남은 PDF를 새 PDF로 내놓지 않게 하기 위해서다.

latexmk가 아무것도 컴파일하지 않아도 빌드가 남은 파일로 쪽을 그려야 할 때가 있다. dpi만 바꾼 재빌드가 이런 경우다. 이때 사본에 남은 PDF·SyncTeX·`.aux` 를 이번 빌드의 것으로 믿는 조건은 아래가 **모두** 맞을 때뿐이다(`warm.vouched`).

1. 부산물을 남긴 사본이고, latexmk가 종료 코드 0으로 끝났고, 시간 초과가 아니다.
2. 이번 실행이 PDF를 쓰지 않았다. 실행 전에 있던 PDF의 (mtime_ns, 크기, inode)가 그대로다.
3. latexmk 출력의 마지막 `Latexmk: All targets (X) are up-to-date` 줄의 `X` 가 `<main>.pdf` 이거나, 그것과 그리로 가는 중간 파일(`<main>.xdv`·`<main>.dvi`·`<main>.ps`)뿐이다(`warm.main_targets`). XeLaTeX 길은 `main.xdv main.pdf` 를 적는다. 길마다 적는 목록(`main.pdf`, `main.xdv main.pdf`, `main.dvi main.pdf`, `main.dvi main.ps main.pdf`)과 정확히 같아야 한다. 줄은 이름을 따옴표로 감싸지 않으므로, 중간 파일이 있는 목록이면 그 파일이 폴더에 있어야 하고 `X` 전체가 한 파일의 이름이 아니어야 한다. `-jobname` 이 `main.xdv main` 이면 PDF 하나를 같은 줄로 적기 때문이다.

latexmk 4.87은 오류 없이 끝난 모든 실행 뒤에 이 줄을 찍는다. 컴파일한 실행도 그렇다. 그래서 줄만으로는 아무것도 증명하지 않고, 2가 있어야 한다. 원고 rc 의 `$out_dir`·`$aux_dir`·`$jobname` 은 `-e` 코드가 비우므로 그 빌드는 그대로 된다. 3은 그 코드를 지나 출력을 옮기는 설정을 잡는다. 원고 rc 가 `@ARGV` 끝에 붙인 `-outdir`·`-jobname` 스위치, 원고에 rc 가 없을 때 기계·사용자 rc 의 `$out_dir` 이 그렇다. 이런 설정이면 latexmk의 대상이 다른 이름이고, 사본의 `<main>.pdf` 는 latexmk가 만든 PDF가 아니다. 이때 빌드는 `no_pdf` 로 실패하고 화면은 이전 쪽 그대로다. 기계·사용자 rc 가 `$aux_dir` 만 둔 설정은 대상이 여전히 `<main>.pdf` 라 3이 잡지 못한다. 그래도 안전하다. 그 폴더는 원고에 없으므로 사본 복사(`rsync --delete`)가 빌드마다 지우고, 그 안의 `.fdb_latexmk` 가 사라진 latexmk는 매번 PDF를 다시 쓴다. 그러면 2가 맞지 않는다.

조건이 맞아도 사본에 남은 `.fls` 는 그 바이트가 화면 빌드의 쪽 폴더에 있는 `.fls` 와 같을 때만 이번 빌드의 것으로 둔다. 다르면(recorder를 껐거나, 원고에 딸려 온 옛 `main.fls`) `.fls` 를 두지 않고, 빌드 방식 파일에도 읽은 파일을 적지 않는다. 그러면 다음 재빌드는 변경 없음으로 끝나지 않는다.

### 빌드 방식이 바뀌면 처음부터

latexmk는 원고 파일의 변화만 따진다. latexmkrc, 어떤 프로그램이 도는지, 곁도구의 스타일 파일은 보지 않는다. 그래서 이런 것이 바뀐 사본을 그대로 넘기면 latexmk는 대상이 최신이라고 보고 옛 PDF를 둔다. 예를 들어 latexmkrc에 `$pdflatex = 'xelatex %O %S';` 를 넣으면 옛 pdfTeX PDF가, makeindex 스타일(`-s style.ist`)을 고치면 옛 색인이 남는다.

빌드는 latexmk를 돌리기 전에 빌드 방식 다이제스트(`warm.cold_digest`)를 지금 상태로 잰다. 화면 빌드의 `recipe.json` 에 적힌 값과 다르거나, 화면 빌드에 `recipe.json` 이 없으면 부산물을 지우고 처음부터 돈다. 다이제스트에 넣는 값은 다음과 같다.

- **원본 경로.** 등록한 빌드 루트와 메인 파일의 경로를 함께 센다. latexmk는 문서 키마다 한 자리에 두는 사본만 읽으므로, 서로 다른 폴더의 같은 이름을 구분하려면 사본을 만들기 전의 경로가 필요하다. 원본 경로 자체는 `recipe.json`에 추가하지 않는다.
- **latexmkrc.** latexmk 4.87이 실제로 읽는 rc 파일을 latexmk와 같은 규칙으로 고른다(`engine._rc_paths`). 각 목록에서 처음으로 있는 파일 하나만 읽는다.
  - 시스템 파일: `$LATEXMKRCSYS` 가 있으면 그것만 본다(상대 경로는 latexmk 를 돌리는 폴더 기준). 없으면 `LatexMk`, 그다음 `latexmkrc` 의 순서로 `/etc`, `/opt/local/share/latexmk`, `/usr/local/share/latexmk`, `/usr/local/lib/latexmk` 를 차례로 본다.
  - 사용자 파일: `$XDG_CONFIG_HOME/latexmk/latexmkrc`, 그다음 `~/.latexmkrc` 다. 홈은 `$HOME`(없으면 `$USERPROFILE`)이고, 둘 다 없으면 사용자 파일을 읽지 않는다. `$XDG_CONFIG_HOME` 이 비어 있거나 `0` 이면 첫 후보가 없고(Perl 이 거짓으로 읽는 값이다), 아예 없으면 `~/.config` 폴더가 있을 때만 그것을 쓴다.
  - 프로젝트 파일: latexmk를 돌리는 폴더의 `.latexmkrc`, 그다음 `latexmkrc` 다. 사본이 그대로 두므로 빌드 루트에서도 같은 규칙으로 하나를 고른다.

  고른 파일의 경로가 다이제스트에 든다. 그래서 앞 순위의 파일이 새로 생겨도 바뀐 것이다. 원고 rc 가 있으면 그 빌드가 거치는 Limn의 rc(`builds/limn_latexmkrc.pl`)도 내용으로 센다. 내용은 1 MiB 이하의 일반 파일일 때만 읽고, 그 내용을 센다. 심볼릭 링크는 따라가지 않고, 장치·FIFO도 읽지 않는다. 이런 파일은 종류, 링크 대상, stat 결과로 센다. `/dev/zero` 를 가리키는 rc가 빌드를 멈추게 하지 않는다. 도구 이름(아래)도 읽은 일반 파일에서만 찾는다. latexmk 스위치가 예전부터 쓰던 `-pdf -synctex=1 -interaction=nonstopmode` 그대로가 아니면(엔진 줄의 `-pdfxe`·`-pdflua`, 원고 rc 의 `-e` 코드, 뒤에 붙는 스위치가 바뀐 판) 그 스위치도 다이제스트에 든다(`engine.PLAIN_SWITCHES`). latexmk 의 데이터베이스는 스위치를 기억하지 않아 다른 스위치로 만든 대상을 최신으로 보기 때문이다. 기본 스위치는 다이제스트에서 뺀다.
- **도구.** `latexmk` 와 rc가 정한 `$pdflatex`·`$bibtex`·`$biber`·`$makeindex` 의 프로그램(원고에 rc 가 있거나 엔진 줄이 XeLaTeX·LuaLaTeX 를 고르면 다른 엔진 길의 `$lualatex`·`$xelatex`·`$xdvipdfmx`·`$latex`·`$dvipdf`·`$dvips`·`$ps2pdf` 도)(기본은 같은 이름, 따옴표로 둘러싼 단순 대입의 첫 낱말만 읽는다, `warm.tool_names`)을 PATH로 찾아 실제 경로(`os.path.realpath`)와 그 파일의 mtime_ns·크기를 센다. 새 해의 TeX Live를 옛것 옆에 깔고 PATH를 바꾸면 경로가 달라진다. 제자리 업데이트로 프로그램이 바뀌어도 크기나 mtime이 달라진다.
- **곁도구의 스타일 파일.** makeindex의 `.ilg`(`Scanning style file …`)와 bibtex의 `.blg`(`The style file: …`)가 적은 스타일 파일(`warm.log_styles`)이다. latexmk를 돌리는 폴더 기준으로 찾아 있는 파일만, 사본 안이면 내용으로, 밖이면 mtime·크기로 센다. 이름만 적혀 TeX 배포판에서 찾은 `.bst` 는 `.fdb_latexmk` 의 bibtex 원본으로 이미 비교된다. 사본 안의 파일이라도 그 빌드가 읽은 파일 목록(`.fdb_latexmk` 원본 포함)에 있으면 뺀다. latexmk가 스스로 따라가므로 원고에 든 `.bst` 를 고쳐도 사본은 따뜻하다. `.ilg`·`.blg` 는 1 MiB 이하의 일반 파일일 때만 읽고(링크는 따라가지 않는다), 줄 단위로 훑는다. 정규식을 쓰지 않으므로 긴 줄에도 시간이 선형이다.

이 다이제스트는 빌드가 끝날 때 `recipe.json` 의 `cold` 와 스타일 파일 목록 `styles` 로 남는다. `.fls` 가 없는 빌드(recorder를 끈 문서)도 이 값은 남긴다. 그래서 그런 문서도 `.tex` 만 고치면 따뜻하게 돈다. 다만 읽은 파일을 모르므로 변경 없음으로 끝나지는 않는다. 변경 없는 재빌드도 이 값이 같아야 한다. 한 문단을 고친 것처럼 원고만 바뀌면 다이제스트는 그대로이고 사본은 따뜻하다.

### 변경 없는 재빌드

재빌드(동기·비동기, 원격 main 감시와 기동 빌드 포함)는 사본을 만든 뒤 지문을 잰다. 지문은 화면 빌드의 `.fls` 가 알려 준 읽은 파일로 고른다(§원고 변화 감지). 아래가 모두 맞으면 `BuildUnchanged` 로 끝난다(`warm.keeps_pages`).

- 강제 재빌드가 아니다.
- 화면 빌드의 쪽 폴더에 쪽 PNG가 있고, `<main>.pdf` 와 `<main>.synctex.gz` 가 모두 일반 파일이다. PDF나 SyncTeX가 없거나 링크이면 다시 빌드해서 쪽과 함께 공개한다.
- 화면 빌드의 쪽 폴더에 `.fls` 가 있고, 빌드 방식 파일 `recipe.json` 이 읽은 파일을 적고 있다. 어느 하나라도 없으면(recorder를 끈 빌드, 이 규칙 이전의 빌드, 업그레이드 뒤 첫 재빌드) 그 빌드가 무엇을 읽었는지 모르므로 늘 빌드한다.
- 지문이 화면 빌드의 이력 항목 `src_hash` 와 같다.
- `recipe.json` 이 지금도 맞는다(`warm.recipe_matches`). 이 파일에는 쪽 dpi, 메인 파일 경로, latexmk 스위치, 그 빌드가 읽은 파일 목록, 빌드가 끝날 때 잰 두 다이제스트가 들어 있다. 하나는 위의 빌드 방식 다이제스트(`cold`)다. 다른 하나는 읽은 파일의 다이제스트(`digest`)다. 재빌드는 같은 목록으로 둘을 지금 다시 재서 비교한다. 읽은 파일의 다이제스트는 두 묶음이다.
  - 사본 안에서 읽은 파일. 내용을 비교한다. 목록은 그 빌드의 `.fls` 가 읽었다고 적은 파일(`warm.fls_reads`, 같은 `.fls` 가 쓴 `OUTPUT` 파일은 뺀다)에 `.fdb_latexmk` 가 적은 각 규칙의 원본(`warm.fdb_sources`)을 더한 것이다. `.fdb_latexmk` 가 bibtex·biber·makeindex가 읽은 `.bib`·`.bst`·`.ist` 를 알려 준다. 이 파일들은 `.fls` 에 없고, `out/` 아래의 `.bib` 은 지문에도 없다. 확장자를 가리지 않으므로 `\input` 한 파일, pgfplots가 읽는 `.csv`·`.dat` 도 든다. 원고 폴더에 실제로 있는 파일만 센다. latexmk나 도구가 사본에서 만든 파일(epstopdf 변환본 등)은 원고가 아니기 때문이다.
  - 사본 밖에서 읽은 파일(TeX 배포판의 `.cls`·`.sty`·글꼴·서식 파일, `TEXINPUTS` 로 찾은 패키지). mtime_ns와 크기를 비교한다. 읽지 않고 stat만 하므로 수백 개여도 몇 밀리초다. TeX 배포판을 업데이트하면 다시 빌드한다.
- 마지막으로 끝난 빌드가 `ok` 이고, 그 빌드가 화면 빌드다. `ok_errors`·`fail` 뒤에는 늘 빌드한다.

변경 없는 재빌드는 latexmk와 쪽 그리기를 하지 않는다. 새 쪽 폴더, `build_seq`, 이력 항목, 이력의 `last` 를 만들지 않는다. 하는 일은 셋이다.

- 화면 빌드 이력 항목의 `src_mtime` 과 `built_src_mtime.txt` 를 이번에 잰 원고 mtime으로 옮긴다. 내용이 같으므로 화면 빌드가 지금 원고를 나타낸다. mtime만 바뀐 원고의 "원고 수정됨" 배지가 이것으로 꺼진다.
- `head.txt` 를 이번 재빌드가 사본을 만들기 직전에 읽은 커밋(체크아웃한 커밋)으로 쓴다. 원고 밖 파일만 바꾼 커밋을 fast-forward 했을 때 원격 main 감시가 그 커밋을 반영한 것으로 본다.
- 빌드 상태를 `state:"ok"`, `unchanged:true` 로 둔다. `phase`·`start_ts` 는 비우고, `last_s` 와 `last` 는 마지막으로 센 빌드의 값 그대로다. 다음 빌드가 시작하면 `unchanged` 는 빠진다.

뷰어는 이 탭이 누른 재빌드가 같은 `build_seq` 에서 `unchanged:true` 로 끝나면 "변경 없음"을 한 번 알리고 화면은 바꾸지 않는다. 모든 대역에서 상태 줄의 항목이고(데스크톱은 상태 칩 아래 줄) 6초 동안 보인다([viewer.md](viewer.md) §모바일 레이아웃, §알림 자리). 그 [그래도 빌드]는 `POST /api/rebuild?async=1&force=1` 을 보낸다. 늘 보이는 강제 빌드 버튼은 두지 않는다. 다른 탭과 에이전트의 변경 없는 재빌드는 알리지 않는다. 바뀐 것이 없기 때문이다.

`recipe.json` 은 `builds.json` 이 아니라 쪽 폴더에 `.fls` 와 함께 둔다. 쪽을 다 그린 뒤 폴더 이름을 붙이기 전에 써서 폴더와 함께 한 번에 공개되고, 폴더와 함께 지워진다. `.fls` 를 두지 않는 빌드는 이 파일에 읽은 파일을 적지 않고(`digest` 가 `null`) 빌드 방식 다이제스트만 남긴다. 그래서 `builds.json` 에는 새 필드가 없고, 옛 Limn으로 되돌려도 모르는 파일이 하나 남을 뿐이다. 이 파일이 없는 화면 빌드(업그레이드 직후)는 변경 없음으로 끝나지 않는다.

TeX 패키지를 제자리에서 업데이트한 경우(같은 경로의 `.sty` 를 덮어쓴 경우)는 사본 밖 파일의 mtime·크기 비교가 잡는다. 그래서 변경 없음으로 끝나지 않고 빌드하며, latexmk도 `.fdb_latexmk` 의 체크섬으로 그 변화를 알아본다.

그 밖의 것은 `POST /api/rebuild?force=1`(뷰어에서는 변경 없음 답의 [그래도 빌드])로 처음부터 빌드한다. 화면 빌드가 읽지 않았던 파일이 새로 생겨 원고가 조건부로 그것을 읽게 되는 경우(`\IfFileExists`)가 그렇다. 셸 탈출(`\write18`)로 돈 외부 프로그램이나 위 네 변수 밖의 latexmk 규칙이 읽은 파일도 그렇다. 이런 파일은 `.fls` 에도 `.fdb_latexmk` 에도 없을 수 있다.

## 비동기 재빌드

동기 `/api/rebuild` 는 수십 초 동안 요청을 묶는다. `POST /api/rebuild?async=1` 은 빌드 잠금을 얻고 진행 상태를 준비해 데몬 스레드를 시작하면 `202 {"state":"running"}` 을 돌려준다. 잠금과 판정 로직은 동기 경로와 완전히 같다. 이미 도는 중이면 `409` 다. 상태 준비나 스레드 시작이 실패하면 잠금을 풀고 `running` 을 남기지 않는다. 실행 중 스레드가 예상 밖으로 끝나거나 실패 기록까지 실패해도 메모리의 빌드 상태는 `fail` 로 돌아간다.

### 끝난 빌드 세기 (`build_seq`)

끝난 빌드는 `build_seq` 로 센다. 서버가 빌드마다 1씩 올리는 수이고, 재기동 뒤에도 이어진다.

- 뷰어는 자기가 처리한 seq를 기억한다. 라이트 meta의 `build_seq` 가 그와 다르면 상세를 받는다. 그래서 5초 폴링 틈새에 시작부터 끝까지 끝나 `running` 을 한 번도 못 본 빌드도 알아챈다.
- 완료 처리(화면 교체, 상태 줄의 완료 메시지 또는 오류 패널)는 seq 하나당 한 번이다.
- `GET /api/build` 조회는 **단일 비행**이다. 1초 타이머, `visibilitychange`, `focus`, 라이트 폴링이 한꺼번에 불러도 요청은 하나만 나간다. 겹친 조회가 같은 완료를 중복 처리하지 않게 하기 위해서다.
- 새로 연 탭은 마지막 빌드가 `ok_errors`·`fail` 이면 오류 패널을 연다.

### 진행 폴링

진행 상황은 `GET /api/build` 를 1초마다 폴링해서 본다. 단 **실제로 빌드가 도는 동안만** 돈다. 1초 폴러는 다음 세 경우에만 켜진다.

1. 이 탭에서 재빌드를 눌렀을 때(데스크톱 도구 줄의 [PDF 재빌드], 상태 줄의 [재빌드], [⋯]의 `PDF 재빌드` 행)
2. 5초 라이트 meta 폴링이 `build.state==='running'` 을 봤을 때. 다른 세션이나 에이전트가 `curl` 로 시작한 빌드다.
3. 부팅 때 이미 도는 빌드가 있는지 한 번 확인할 때

`state` 가 더 이상 `running` 이 아니면 폴러는 스스로 멈춘다. 탭이 숨어 있으면 폴링 요청 자체를 보내지 않고, 포커스나 `visibilitychange` 로 다시 켠다.

`GET /api/build` 응답의 진행 필드는 다음과 같다.

- `phase` 는 `pull`(업스트림 당겨오는 중, `--git-pull` 일 때만) → `copy`(원고 사본을 만드는 중) → `latex`(latexmk) → `render`(pdftoppm) 순서다. 변경 없는 재빌드는 `copy` 에서 끝난다. 그림 문서의 빌드 명령이 도는 동안은 `figure_build` 이고, 이어지는 가져오기는 `render` 다. 뷰어는 이름을 모르는 단계를 `재빌드 중` 으로 보인다.
- `progress` 는 셀 수 있는 일의 진행이다. 셀 수 있는 일은 쪽 그리기 하나뿐이다(§쪽 교체). `pdfinfo` 가 쪽 수를 세면 `{done: 0, total: N}` 이 되고, 쪽 하나의 PNG를 다 쓸 때마다 `done` 이 1씩 는다. 쪽은 `pdftoppm` 여럿이 동시에 그려 순서 없이 끝나지만, `done` 은 쪽 번호가 아니라 끝난 쪽의 수라 줄지 않는다. `N/N` 뒤에는 PDF 사본을 두고 폴더 이름을 붙이는 짧은 마무리만 남는다. 쪽을 못 그려 실패하면 `N` 에 닿지 않고 끝난다. 그 밖에는 `null` 이다. `pull`·`copy`·`latex` 단계, 쪽 수를 세기 전, 끝난 빌드다. TeX 단계에 퍼센트를 만들지 않는 것은 latexmk가 pdflatex·bibtex를 몇 번 돌릴지 미리 알 수 없어서다. 지난번 걸린 시간으로 채우면 진행이 아니라 예측이 된다. 그래서 그 단계의 막대는 끝을 모르는 막대다. 보기 전용 PDF와 그림 문서의 다시 그리기도 같은 쪽 그리기라 같은 숫자를 준다. 계산은 순수 `completion.render_progress` 이고, 셈은 `engine.draw_pages` 가 쪽마다 알려 빌드 상태에 둔다.
- 뷰어는 단계 이름과 `elapsed_s`, `last_s`가 있으면 지난번 걸린 시간을 보인다. 데스크톱은 진행 칩, 그 밖의 대역은 상태 줄이다([viewer.md](viewer.md) §모바일 레이아웃). 상태 줄의 진행 막대는 `progress` 가 있으면 `done/total` 만큼 차고 글이 `쪽 그리는 중 · 3/9쪽` 이 된다. 없으면(`null`, 또는 이 필드가 없는 옛 서버) 끝을 모르는 막대와 초다. 지난번 시간은 예측이 아니라서 막대를 채우는 데 쓰지 않는다.
- `elapsed_s` 는 지금까지 걸린 시간, `last_s` 는 지난 빌드가 걸린 시간이다. `last_s` 는 진행 중에 참고용으로 쓴다.
- 서버를 다시 띄워도 마지막 빌드 결과(`state`, `errors`, `log_tail`, `seq`, `head`, `pull`)는 `builds.json` 에서 되살린다. 마지막 결과의 개별 필드가 손상됐으면 쓸 수 없는 표시 값만 빈 값으로 두고, 유효한 상태와 순번은 복원한다.
- `builds.json` 을 쓰는 곳(빌드 기록, 변경 없는 재빌드의 기준 시각, 기동 때 화면 빌드 등록)은 쓰기 전에 파일을 다시 읽고 셋을 가른다. 파일이 없으면 빈 이력에서 시작한다. 읽지 못하면(I/O 오류, 권한) 덮어쓰지 않는다. 그 빌드는 이력에 남지 않고 순번만 메모리에서 오르며, 쓰기를 건너뛸 때마다 stderr에 경고한다. 내용이 깨졌으면(UTF-8 JSON 객체가 아님) 읽은 바이트를 그대로 `builds.json.corrupt-<시각>.bak` 에 새로 만들어 보존한 뒤 새 이력을 쓴다. 이름이 겹치면 `-1`, `-2` 를 붙인다. 보존하지 못하면 쓰지 않는다. 기동 때 등록할 화면 빌드가 없으면 쓰지 않으므로 보존도 하지 않는다. 화면과 API는 세 경우 모두 빈 이력을 본다.

### 끝났을 때

- `state` 가 `ok`·`ok_errors`·`fail` 이 되면 뷰어는 동기 경로와 같은 방식으로 제자리 교체를 한다.
- `ok_errors`·`fail` 이면 오류 패널(`#build-err`)이 **자동으로 열린다.** 실패를 알리는 자리가 이 패널이다. 패널을 닫거나 접어도 상태 줄의 실패 항목(compact)과 `빌드 오류 · 다시 보기` 칩(데스크톱)이 다시 여는 길로 남는다. 이 탭이 누른 재빌드가 새 pull 없이 끝났으면 상태 줄에 `PDF 재빌드 완료 · N쪽 · S초`가 6초 남는다([viewer.md](viewer.md) §알림 자리). 그 밖의 새 판(당긴 머지, 다른 세션의 재빌드)은 그 문서가 바뀌었다는 메시지다([viewer.md](viewer.md) §새 소식).
- 패널을 닫아도 다시 여는 길이 남는다. 데스크톱은 상태 칩 줄의 "빌드 오류 · 다시 보기" 칩, 그 밖의 대역은 상태 줄의 `빌드 실패 [보기]`(오류가 있는 성공 빌드는 `LaTeX 오류 N건 [보기]`)다. `BUILD.error` 가 있는 동안, 즉 다음 성공 빌드 전까지 언제든 다시 열 수 있다.
- 다른 사람이 시작한 빌드도 같은 방식으로 잡아낸다. 그래서 페이지를 새로 열었을 때 빌드가 돌고 있으면 진행 표시(데스크톱은 진행 칩, 그 밖의 대역은 상태 줄)가 이어서 보인다.
- 빌드 중(`phase=latex`)에도 pick은 막지 않는다. 대신 응답 `warn` 에 "빌드 중이라 결과가 흔들릴 수 있습니다"를 붙인다.

## 재빌드 전 원격 main 당겨오기 (`--git-pull`)

공저자가 PR을 머지해도 서버 쪽 원고 체크아웃은 저절로 바뀌지 않는다. 그대로 두면 뷰어가 옛 원고를 계속 보여 준다. `--git-pull` 은 이 틈을 메운다.

### 자동 확인

`--git-pull` 을 켜면 기동 직후와 이후 60초마다 원격 main을 확인한다.

- 새 커밋을 fast-forward 하면 각 LaTeX 문서의 PDF 재빌드와, 명령이 밀린 그림 문서의 명령 빌드를 예약한다.
- LaTeX 문서는 현재 커밋과 PDF 기준 커밋이 다르면 기동 때도 재빌드한다. `--no-build` 를 줬어도 그렇다. 빌드 명령이 있는 그림 문서는 화면 쪽의 커밋이 아니라 명령이 마지막으로 돈 커밋과 비교한다(§그림 문서의 빌드 명령의 언제 도는가). 새 커밋이 없는 라운드(`up_to_date`)도 명령이 밀렸으면 돌린다. LaTeX 재빌드의 당기기가 먼저 fast-forward 했을 수 있기 때문이다. 실패한 실행도 그 커밋을 적으므로 실패한 명령을 60초마다 되풀이하지 않는다.
- 다른 빌드가 진행 중이면 3초 뒤 다시 확인한다.
- 작업 트리가 더럽거나, 분기했거나, 업스트림이 없거나, 원격 오류가 나거나, merge가 다른 까닭으로 실패하면(§pull 단계 5) 상단 상태 칩에 사유를 보이고 이전 PDF를 유지한다. 뷰어가 문구를 모르는 사유는 사유 코드 그대로 보인다.
- 자동 확인은 현재 브랜치가 `main` 이고 업스트림도 `*/main` 일 때만 fast-forward 한다. 다른 브랜치는 `blocked:not_main` 으로 보인다.
- 보기 전용 PDF 문서와 빌드 명령이 없는 그림 문서는 Git pull 뒤 재빌드 대상이 아니다. 당긴 체크아웃에서 바뀐 그 파일들은 문서의 감시가 몇 초 안에 다시 그리거나 가져온다(§보기 전용 PDF 문서, §그림 문서). 그래서 머지된 그림 변경은 다음 라운드의 fast-forward와 그다음 감시 차례로 화면에 온다. 그런 그림 문서만 있는 인스턴스도 같은 라운드로 당기고, 빌드는 시작하지 않는다. 빌드 명령이 있는 그림 문서는 LaTeX 문서처럼 라운드가 당기는 동안 빌드 잠금을 쥐고, 그 문서가 빌드 중이면 라운드를 미룬다. 상태 `updating` 은 LaTeX 문서와 명령이 있는 그림 문서가 모두 당긴 커밋을 기준으로 쪽을 낸 뒤 `current` 가 되고, 아직 그 커밋에 뒤처진 문서의 마지막 빌드가 실패했으면 `error`(`build_failed`)가 된다. 새것이 없고 아무것도 시작하지 않은 라운드도 같은 규칙으로 판정한다. 그래서 명령이 지금 커밋에서 실패한 그림 문서가 있으면, 그 명령이 다시 밀리지 않아도 다음 라운드들은 `current` 대신 `error`(`build_failed`)를 그대로 보인다(`sync/run.py` 의 `SyncWatch.once`). 에이전트가 그림 핀을 `ref` 와 함께 닫으면 이 라운드를 그 자리에서 한 번 더 돌린다(§그림 문서).
- 당기는 저장소는 `--manuscript` 를 품은 저장소 하나다. 원고 폴더 안에 그림 저장소를 따로 클론했거나 서브모듈로 두었으면 그 저장소는 당기지 않는다.

수동 재빌드(동기·비동기)도 copy 전에 같은 `pull` phase를 돈다.

> **주의**
>
> 서버가 쓰는 원고 체크아웃은 별도로 깨끗하게 유지해야 한다. 그 체크아웃에서 직접 작업하면 `skipped:dirty` 로 pull이 멈춘다.

### pull 단계

1. `--manuscript` 가 속한 git 저장소 루트를 찾는다(`git -C <ms> rev-parse --show-toplevel`). 저장소가 아니면 `skipped:not_git`.
2. `git fetch --quiet` 로 업스트림 원격을 받는다(timeout 30초). 실패하면 `error:fetch_failed`, 시간을 넘기면 `error:fetch_timeout`.
3. 현재 브랜치에 upstream(`@{u}`)이 없으면 `skipped:no_upstream`.
4. `git status --porcelain --untracked-files=no` 가 비어 있지 않으면 `skipped:dirty`. 이 명령 자체가 실패하면 `error:status_failed`. 자동 확인은 이 앞에서 브랜치를 본다(`skipped:not_main`, §자동 확인).
5. `git merge --ff-only @{u}` 를 한다. 리베이스나 머지 커밋을 대신 만들지 않는다. 실패하면 까닭을 가른다.
   - 시간을 넘겼거나 git을 띄우지 못했다: `error:merge_timeout`.
   - `git merge-base --is-ancestor HEAD @{u}` 가 1로 끝난다(HEAD가 업스트림의 조상이 아니다): `skipped:diverged`. 정말 갈라졌을 때만 이 사유다.
   - 그 검사가 0으로 끝나고(fast-forward가 가능했다) `git rev-parse --git-path index.lock` 이 가리키는 파일이 있다: `error:locked`. 죽은 git이나 다른 git이 남긴 잠금이다. 연결된 워크트리는 자기 잠금을 본다.
   - 그 밖(넘어갈 수 있는 이력인데 git이 거절했다 — 덮어쓸 추적 안 된 파일, 권한 — 또는 조상 검사가 실패했다): `error:merge_failed`.
6. 결과 `{"state": "ok"|"up_to_date"|"skipped"|"error", "reason", "head_before", "head_after"}` 를 빌드 결과의 `pull` 필드에 싣는다. 빌드 결과란 `/api/rebuild` 응답, `/api/build`, `builds.json` 의 마지막 결과다.

`state` 가 `ok` 면 fast-forward로 커밋이 바뀐 것이다. `up_to_date` 는 저장소는 정상이지만 새 커밋이 없었다는 뜻이다. LaTeX 재빌드의 pull이 `ok`·`up_to_date` 로 끝나면 명령이 밀린 그림 문서마다 명령 빌드를 건다(§그림 문서의 빌드 명령). 그 pull이 그림 소스를 함께 당겼어도 그림이 옛것으로 남지 않게 하려는 것이다.
`git rev-parse HEAD`가 성공 상태로 끝나도 해시를 출력하지 않으면 HEAD를 읽지 못한 것으로 보고 빈 해시를 결과에 싣지 않는다.

### 여러 문서에서의 pull

여러 문서면 pull을 공유 잠금 하나(`PullShare.lock`)로 줄 세운다. 20초 안에 다른 문서의 빌드가 이미 당겼으면 다시 당기지 않는다. 그 결과를 재사용하고 `shared: true` 를 붙인다. 그래서 두 문서를 동시에 재빌드해도 fetch·merge가 겹치지 않는다(`.git/index.lock`).

LaTeX 빌드는 pull을 받은 뒤에도 그 잠금을 쥔 채 HEAD를 읽고, 원고 mtime을 재고, 사본을 만든다(`sync/run.py` 의 `held_checkout`, `engine._compile` 의 `copy` 단계). 그래서 한 문서가 복사하는 동안 다른 문서의 pull이 체크아웃을 바꾸지 못하고, 두 문서의 사본 만들기는 줄을 선다. latexmk와 쪽 그리기는 잠금 밖이라 지금처럼 동시에 돈다. 잠금 순서는 빌드 잠금 → 공유 잠금이다. 원격 main 감시도 문서 빌드 잠금들을 먼저 쥐고 공유 잠금을 마지막에 쥔다. 밀린 그림 문서의 명령은 잠금을 놓은 뒤 건다.

단일 문서는 빌드마다 당기고 공유 잠금을 쥐지 않는다. 그 문서의 pull은 그 문서의 빌드 잠금 아래에서만 일어나기 때문이다. `--git-pull` 이 없으면 빌드는 pull 없이 HEAD만 읽는다.

### pull이 실패해도 빌드는 계속한다

pull이 `skipped`·`error` 여도 빌드는 지금 체크아웃으로 계속한다. pull은 있으면 좋은 것이지 빌드의 전제조건이 아니다.

git 호출이 어떤 환경에서 도는지는 §git 프로세스에 있다.

뷰어는 pull 결과를 빌드 완료 메시지(실패면 오류 패널의 제목)에 한 줄 덧붙인다.

| pull `state` | 완료 메시지에 붙는 줄 |
| --- | --- |
| `skipped`·`error` | 사유(`git pull 건너뜀(dirty)` 등) |
| `ok` | `원격 반영 <head_before>→<head_after>` |
| `up_to_date` | 없음. 알릴 변화가 없다 |

### git 프로세스

Limn이 띄우는 git은 모두 [`src/limn/platform/git.py`](../../src/limn/platform/git.py)를 거친다. `--git-pull`의 fetch·merge, 변경 보기의 이력·diff·스냅샷, 빌드의 `head`, 시작 때 라벨을 정하는 origin URL, `limn token create --save`의 저장소 확인이 모두 그렇다. git 명령줄을 다른 모듈이 직접 만들지 않는다(`src/limn/platform/tests/test_gitrun.py`가 검사). 동기화와 비교 기능은 같은 모듈의 `git()` 어댑터를 공유한다. 이 어댑터는 종료 코드·표준 출력·표준 오류를 돌려주고, 시간 초과와 실행 실패는 `(None, "", "")`로 돌려준다.

- 인자는 목록으로만 넘기고 셸을 쓰지 않는다. 사용자 입력은 인자에 넣지 않는다. 호출마다 시간 제한이 있다. 시간을 넘기면 git이 띄운 프로세스 그룹 전체(fetch의 ssh·원격 도우미 포함)를 끝내고(`platform/process.py` 의 `end_group`), 남은 출력은 5초까지만 거둔다. 그룹을 떠난 자손이 출력 파이프를 쥐고 있어도 호출은 그 뒤 끝난다. latexmk와 그림 문서의 빌드 명령의 시간 초과도 같은 함수로 끝낸다.
- stdin은 `/dev/null`이고 새 세션에서 돈다. 제어 터미널이 없으므로 git도, fetch가 부르는 ssh도 `/dev/tty`로 비밀번호·암호 문구·호스트 키를 묻지 못한다.
- `GIT_TERMINAL_PROMPT=0`을 준다. HTTPS 자격 증명이 필요하면 묻지 않고 바로 실패한다(`error:fetch_failed`).
- 서버 환경의 `GIT_*` 변수는 넘기지 않는다. `GIT_DIR`·`GIT_WORK_TREE`·`GIT_INDEX_FILE`·`GIT_CONFIG_*` 같은 변수는 git을 다른 저장소로 보내거나 원고에 없는 설정을 더하고, `GIT_ASKPASS`는 묻는 프로그램을 띄운다. ssh 전송 설정(`GIT_SSH_COMMAND`·`GIT_SSH`·`GIT_SSH_VARIANT`)만 남긴다. systemd 유닛이 `GIT_SSH_COMMAND`로 ssh를 BatchMode로 돌리고([instances.md](instances.md)), 운영자가 배포 키를 거기서 고를 수 있어서다. `HOME`·`PATH`·`SSH_AUTH_SOCK`·로케일·프록시 설정은 그대로 넘긴다.
- 자동 업데이트가 릴리스를 준비할 때는 `HOME`·`PATH`·`XDG_CACHE_HOME`·`XDG_DATA_HOME`만 물려받아 공통 실행기에 넘긴다. 시스템과 사용자 전역 Git 설정을 읽지 않고 공식 HTTPS 원격만 사용하며 리디렉션을 거절한다.
- HTTP 읽기 범위에서는 공통 Git 환경이 `GIT_OPTIONAL_LOCKS=0`으로 선택적 인덱스 갱신을 막고 `GIT_NO_LAZY_FETCH=1`을 준다. Git 2.43에서도 부분 클론의 누락 객체를 저장하지 않도록 `GIT_ALLOW_PROTOCOL`을 빈 허용 목록으로 설정해 모든 전송을 막는다. 이 값은 저장소의 `protocol.*.allow`보다 우선하며 설정 파일을 고치지 않는다. 로컬 객체만 필요한 이력은 그대로 조회하고, 없는 blob이 필요한 diff는 기존 `404 diff_unreadable`로 답한다. 비교 상태는 객체 읽기가 필요 없으면 기존 `idle`을, PDF는 준비되지 않았으면 `404 revision_not_ready`를 유지한다. POST·독립 동기화에는 이 읽기 제한을 적용하지 않는다.
- 유지 실행은 읽기 범위 밖에서 돌지만, 번역 짝의 원문이 앞선 문단 목록을 계산하는 git(`rev-parse`·`symbolic-ref`·`ls-files`·`ls-tree`·`blame`·`rev-list`·`diff`)은 같은 읽기 전용 환경을 이름으로 청해 부른다(`read_git()`, `run_git(…, read_only=True)`). 선택적 잠금이 없어 인덱스를 고쳐 쓰지 않고, 부분 클론의 객체를 가져오지 않는다. 출력은 로케일과 무관하게 UTF-8로 읽고, UTF-8이 아닌 바이트는 대리 문자로 남겨 파일 이름이나 이력의 다른 인코딩이 예외를 내지 않게 한다. `blame` 은 저장소의 무시할 커밋 목록 설정을 비우고 글 변환을 끈다(`--no-textconv`). `diff` 는 외부 diff·글 변환·이름 바꿈 찾기를 끄고(`--no-ext-diff`·`--no-textconv`·`--no-renames`), 이진 파일로 표시된 원고도 글로 읽고(`--text`), 덩어리 사이에 문맥 줄을 넣지 않는다(`--inter-hunk-context=0`). 경로는 글자 그대로 읽는다(`--literal-pathspecs`). 저장소 설정이 목록의 줄을 바꾸지 않게 하기 위해서다([domain.md](domain.md) §원문이 앞선 문단).
- git에 설정한 자격 증명 도우미(credential helper)와 ssh 에이전트는 그대로 쓴다. 꺼지는 것은 사람에게 묻는 일뿐이다.

비교 PDF의 샌드박스 빌드(latexdiff·latexmk)는 이 규칙이 아니라 샌드박스 규칙을 따른다([api.md](api.md) §변경 보기와 비교 PDF).

## 에이전트 응답 다이어트

동기 `/api/rebuild` 는 성공 때도 `log` 에 폰트 경로 등 수 KB를 실어 에이전트 토큰을 낭비했다. 지금은 빌드 상태에 따라 로그를 줄인다. 대상은 `/api/rebuild` 의 `log` 와 `GET /api/build` 의 `log_tail` 이다.

| 상태 | 응답의 로그 |
| --- | --- |
| `ok` | 빠진다 |
| `ok_errors`·`fail` | 마지막 40줄 |
| `?log=1` 을 붙인 요청(두 경로 모두) | 다이어트 없이 전체 꼬리(4000자) |

뷰어의 오류 패널은 `?log=1` 을 항상 붙인다. 그래서 뷰어 동작은 그대로다. 내부 상태(문서의 빌드 상태 `Doc.bstate`, `builds.json`)는 다이어트와 무관하게 전체 로그를 보관한다. 다이어트는 응답을 보내기 직전의 HTTP 층 일이라 [`builds/answer.py`](../../src/limn/builds/answer.py)에 있다. [`builds/http.py`](../../src/limn/builds/http.py)의 `GET /api/build` 입구는 빌드 상태 dict에 `diet_log` 를 적용하고, `/api/rebuild` 는 결과 타입에 `rebuild_answer` 를 쓴다(`BuildOk` 면 `log` 를 빼고 나머지는 자른다). 줄 수는 둘 다 `LOG_TAIL_LINES` 다.

## 자동 동기화 (가벼운 meta 폴링)

에이전트가 `curl` 로 핀을 닫거나 원고를 고치면 몇 초 안에 뷰어 화면에 반영돼야 한다. 모든 GET은 영속 쓰기 없이 답한다. `GET /api/pins`와 전체 meta는 저장된 핀 위치로 답하므로, 가벼운 폴링과 필요한 때의 전체 조회를 나누어 읽기 비용을 줄인다.

기본 폴링에는 `GET /api/meta?light=1`을 쓴다. 메모·답글·수정안·판정 사유를 입력하면 다음 전경 폴링에서 `light=0`으로 전체 메타를 받아 자동 업데이트를 미룬다. 최근 1분 안에 입력이 있을 때만 이 조회를 하며 성공 후 1분 동안은 가벼운 조회를 쓴다. 입력 내용은 보내지 않는다. 입력창에 초점만 두거나 탭을 열어 두면 유휴 시간이 계속 쌓인다.

라이트 meta는 `n_open`·`n_done` 이 빠지고 `snapshot_pins()`(저장 레코드 조회)를 부르지 않는다. 뷰어는 응답의 두 값이 **바뀌었을 때만** `GET /api/pins`(저장 레코드 조회)를 불러 목록을 다시 그린다. 첫 핀 읽기가 실패했거나 이후 핀·휴지통 읽기가 실패·무효화됐으면 읽은 기준값을 갱신하지 않아 다음 폴링에서 재시도한다.

- `pins_rev`: `pins.jsonl` 의 `f"{mtime_ns}:{size}:{inode}"`. 파일이 없으면 `"0"`(`pins/application.py`의 `change_token`). 뷰어는 이 값을 직전 값과 같은지만 비교한다. 핀 파일은 원자적 교체로만 쓰이고 새 파일은 옛 파일이 inode를 쥔 동안 만들어지므로, 같은 시각 틱 안에 같은 크기로 다시 써도 연속한 두 값은 inode가 달라 항상 다르다.
- `src_mtime`: 아래에서 설명한다.

그래서 변화는 몇 초 안에 화면에 들어오고, 아무 변화가 없고 초안도 입력하지 않는 동안은 가벼운 조회가 `pins.jsonl`의 내용을 읽지 않는다.

### 폴링 한 번이 읽는 것

폴링은 열린 뷰어마다 몇 초에 한 번 오고, 폴링이 하는 파일 시스템 호출은 하나하나가 요청 스레드에게서 인터프리터를 내놓게 한다. 그사이 다른 스레드가 계산을 시작하면 되찾는 데 전환 간격만큼 걸리므로, 다른 읽기가 계산 중일 때 폴링의 지연은 폴링이 한 호출 수를 따른다. 그래서 폴링은 같은 것을 두 번 읽지 않고, 바뀌지 않는 것은 실행 동안 한 번만 읽는다.

- **문서의 빌드는 요청마다 한 번 읽는다.** 고른 문서의 요약과 meta 조각은 한 번의 읽기에서 나온다(`builds/queries.py`의 `BuildQueries.summary`). 쪽 포인터 `pages.cur` 를 한 번 읽어 낡음 판정과 쪽 수·쪽 목록에 그대로 쓰므로, 한 응답의 `pages_build`·`n_pages`·`pages` 와 `docs` 안의 그 문서 항목은 한 빌드의 것이다. 포인터를 여러 번 읽으면 쪽 교체가 그사이에 끼어 한 응답에 두 빌드가 섞인다. 빌드 상태는 메모리에서 읽는다.
- **다른 문서는 요약에 드는 것만 읽는다.** 문서가 여럿일 때 `docs` 의 다른 문서와 `GET /api/docs` 는 요약만 쓴다. 빌드가 답하는 요약은 답할 때 완성되고, meta 조각(쪽 크기, `built_at.txt`·`head.txt`·`built_src_mtime.txt`)은 처음 물을 때 읽는다. 요약만 쓰는 호출은 그 파일들을 열지 않는다. `built_src_mtime.txt` 만은 낡음 판정의 기준이 빌드 이력에 없을 때(쪽 교체 직후 이력이 쓰이기 전) 요약도 읽는다.
- **화면 빌드의 쪽 이름과 픽셀 크기는 실행 동안 한 번 읽는다**(§쪽 교체). 빌드가 그대로인 동안 폴링은 쪽 폴더를 훑지 않고 쪽 그림을 열지 않는다. 포인트 크기는 요청마다 지금 dpi로 계산한다.
- **바뀌는 것은 기억하지 않는다.** `pages.cur`, 빌드 표식 세 파일, 빌드 이력 `builds.json`, 빌드 상태는 요청마다 읽는다. 변경 없는 재빌드는 포인터를 그대로 둔 채 `head.txt` 와 이력의 기준 시각을 바꾸고, 표식을 기억하려면 파일의 판을 stat으로 가려야 하는데 굵은 시계의 한 눈금 안에 쓰인 두 판은 그렇게 가를 수 없다.
- **문서의 표시 경로는 파일 시스템에 묻지 않는다.** 응답의 `path` 는 기동 때 한 번 푼 경로에서 나온다([api.md](api.md) §버전·상태·사람의 `GET /api/docs`).

이 절의 규칙은 [ADR-0052](../adr/0052-page-folder-memory-and-display-path.md) D4·D6·D7에서 왔다.

- **원고 수정 시각은 감시가 재 둔 값을 읽는다**(§원고 변화 감지). 요약은 문서마다 그 값을 한 번 읽어 `src_mtime` 으로 답하고, 낡음 판정(`stale_build`)도 그 값으로 한다. 두 번 읽으면 그사이 감시가 새 측정을 넣어, 한 응답의 `src_mtime` 과 `stale_build` 가 서로 다른 측정에서 나올 수 있다. 폴링은 고른 문서뿐 아니라 실행의 모든 문서의 원고 수정 시각을 읽는다(`docs`, `src_sig`). 요청이 그때마다 재면 LaTeX 문서마다 빌드 루트를 훑게 되고, 그 호출 수는 원고의 파일 수와 폴더 수를 따른다(파일마다 `stat` 한 번, 폴더마다 목록 읽기 여러 번). 감시가 재고 있는 문서의 폴링은 훑지 않는다. 원본에서 빌드하지 않는 문서는 주 파일의 `stat` 하나다.

문서마다의 읽기(쪽 포인터, 빌드 이력, 폴더 확인)는 남는다. 그래서 폴링의 호출 수는 원고의 크기가 아니라 문서의 수를 따른다.

### 원고 변화 감지

- **`src_mtime`** 은 LaTeX 문서의 빌드 루트(`Doc.src`) 아래 원고 파일의 최대 mtime이다. 대상은 `*.tex`·`*.bib`·`*.sty`·`*.cls`·`*.bst` 와 그림 확장자(`png`·`jpg`·`jpeg`·`pdf`·`eps`·`svg`)다. 제외하는 것은 다음과 같다.
  - 점(`.`)으로 시작하는 디렉토리
  - 빌드 산출물 디렉토리(`build/`·`out/`)
  - **빌드 rsync가 빼는 디렉토리(`diff/`·`diff_temporary/`)**
  - 원고 안에 둔 상태 폴더(`--state-dir`, [operations.md](operations.md) §상태 파일 배치). 빌드 사본도 이 폴더를 복사하지 않는다
  - 메인 PDF(`<main>.pdf`)
  - **같은 빌드 루트 안에 있는 다른 문서의 파일.** 폴더가 빌드 루트 안에 있는 그림 문서는 그 폴더 아래의 그림 확장자 파일이고, 보기 전용 PDF 문서는 그 PDF 파일 한 개다. 그 PDF를 담은 폴더는 빼지 않는다. 빌드 루트가 같은 다른 LaTeX 문서는 그 문서의 메인 `.tex` 한 개다. 국문본과 영문본처럼 한 폴더에 메인 파일만 따로 둔 문서들이 여기에 든다. 그 밖의 `.tex`·`.bib`·`.sty`·`.cls`·`.bst` 는 어디에 있든 센다. 두 문서가 함께 읽는 프리앰블과 참고문헌, 어느 문서든 `\input` 할 수 있는 파일이 그렇다. Markdown 문서의 `.md` 는 대상 확장자가 아니므로 처음부터 목록에 없다. 그래서 빼 둘 것이 없고, 그 파일을 고쳐도 같은 빌드 루트의 LaTeX 문서가 `stale_build` 가 되거나 재빌드가 latexmk를 돌리지 않는다. 그림 문서의 폴더가 빌드 루트와 같거나, 빌드 루트를 품거나, 이 LaTeX 문서의 메인 `.tex` 를 품으면 그 문서 때문에 빼는 것은 없다. 다른 LaTeX 문서의 폴더는 빼지 않는다. 빌드 루트가 다른 LaTeX 문서(옆 폴더, 안쪽 폴더, 바깥 폴더)는 메인 `.tex` 도 빼지 않는다. 안쪽 폴더에서 따로 빌드하는 장(章)을 바깥 문서가 `\input` 하는 배치에서, 그 장의 편집은 바깥 문서의 원고 변화다. 무엇을 뺄지는 기동 때 `--doc` 목록으로 정해 `Doc.apart` 에 둔다(`runtime/documents.py` 의 `apart_paths`). 경로는 심볼릭 링크를 푼 뒤 빌드 루트 기준 상대 조각으로 비교하므로, 같은 규칙이 `D.src`(`src_mtime`)와 빌드 사본(지문)에 똑같이 적용된다.

  **그 빌드가 실제로 읽은 파일은 위에서 뺐어도 센다.** 그림 세트의 파일이라도 LaTeX가 읽는 것은 다시 렌더하면 LaTeX 출력이 바뀌기 때문이다. 다른 LaTeX 문서의 메인 `.tex` 도 이 문서가 `\input` 하면 이 문서의 원고다. 폴더 단위가 아니라 파일 단위로 본다.
  - 읽은 파일은 latexmk가 사본의 실행 폴더에 남기는 `.fls`(recorder 파일)의 `INPUT` 줄이 알려 준다. 빌드는 이 `.fls` 를 쪽 폴더 `<문서 상태 폴더>/pages-<빌드>/<main>.fls` 에 `.synctex.gz`·`.aux` 와 함께 둔다. 사본의 `.fls` 는 다음 빌드가 다시 쓰거나, 강제·실패 빌드가 지우기 때문이다(§따뜻한 LaTeX와 변경 없는 재빌드). 질의는 화면 빌드의 `.fls`(pick은 그 pick이 난 빌드의 것)를 읽는다. 그래서 읽은 파일을 적는 저장 필드는 `builds.json` 에도 다른 상태 파일에도 없다. 쪽 폴더의 `.fls` 는 옛 Limn 이 모르는 파일이라 되돌려도 안전하고, 쪽 폴더와 함께 지워지며, 밖으로 서빙하지 않는다.
  - 이 실행이 쓴 `.fls` 만 읽고 둔다. 실행 전후의 (mtime_ns, 크기, inode)가 달라진 일반 파일이어야 하고, 원고와 함께 사본에 딸려 온 `main.fls`(recorder를 껐을 때 남는 옛 파일)는 읽지도 두지도 않는다. 하나의 예외는 latexmk가 사본에 남은 파일을 그대로 믿게 해 준 빌드다(조건은 §따뜻한 LaTeX와 변경 없는 재빌드). 그때도 남은 `.fls` 는 그 바이트가 화면 빌드의 쪽 폴더에 있는 `.fls` 와 같을 때만 그 빌드의 것으로 읽고 둔다.
  - `INPUT` 줄에서는 빌드 사본 안의 파일을 확장자와 무관하게 모두 고른다. 원고 목록은 그 가운데 목록에 드는 파일만 묻고, 파일만 준 요청이 문서를 고를 때는 `.tikz`·`.csv` 처럼 목록에 없는 파일도 묻기 때문이다([domain.md](domain.md) §여러 문서). 상대 경로는 latexmk를 돌린 폴더 기준으로 푼다. 읽은 이름에 NUL 바이트가 있으면 그 줄은 버린다. 파싱한 결과는 (경로, mtime_ns, 크기, 실행 폴더, 빌드 사본 폴더)를 키로 `Doc` 마다 둔 캐시에 담는다(`Doc.input_sets`, 최대 32개, 잠금으로 보호). 문서끼리, 서버끼리 이 캐시를 나누지 않는다.
  - `.fls` 는 pdflatex가 연 파일만 적는다. bibtex가 읽는 `.bib` 은 없으므로 `.bib` 은 이 규칙이 아니라 확장자로 센다.
  - `.fls` 가 없거나(이 규칙 이전의 빌드, 지워진 쪽 폴더, `.latexmkrc` 로 recorder를 끈 경우), 일반 파일이 아니거나, 8 MiB를 넘으면 그림 세트 파일과 보기 전용 PDF는 읽은 파일이 없는 것으로 본다. 제외만 적용된다. 그 빌드가 읽은 그림 세트 파일의 재렌더는 다음 빌드까지 알리지 않는다(한 번의 재빌드로 사라진다). 다른 LaTeX 문서의 메인 `.tex` 는 반대로 읽은 것으로 본다(`unrecorded_inputs`). 읽지 않았다는 근거가 없는데 빼면, 그 파일을 `\input` 하는 문서가 편집을 놓치기 때문이다. 그래서 recorder를 끈 문서와 아직 빌드하지 않은 문서는 한 폴더의 다른 메인 파일이 바뀌어도 원고가 바뀐 것으로 본다.
  - **한 폴더를 쓰는 다른 문서만 읽는 파일은 가르지 않는다.** 빼는 것은 다른 문서의 메인 `.tex` 뿐이다. 한 문서만 `\input` 하는 절 파일(영문본만 읽는 `sections/intro_en.tex`)을 고치면 두 문서가 모두 `stale_build` 가 된다. 가르려면 다른 문서의 화면 빌드가 무엇을 읽었는지를 이 문서의 측정에 끌어와야 한다. 그러면 이 문서의 지문이 다른 문서의 빌드에 따라 달라지고, 측정 중에 다른 문서의 잠금을 쥐게 된다(아래 잠금 규칙). 출처: [ADR-0065 D2·D3](../adr/0065-latex-documents-sharing-a-build-root.md#결정).

  값은 2초 캐시한다(`SRC_MEMO_S`). 캐시 키에 어느 빌드 기준인지가 들어 있다(원고 안에 다른 문서가 없는 문서는 빌드와 무관해 키가 하나다). 캐시에 맞으면 쪽 포인터도 `.fls` 도 읽지 않는다. 새 쪽을 화면에 올리는 빌드는 `pages.cur` 를 바꾼 직후(오래된 쪽 폴더를 지우거나 git에 묻기 전에) 캐시를 비운다. 캐시를 비우는 횟수는 문서마다 세어 두고(세대), 비우기 전에 재기 시작한 값은 호출자에게는 돌려주되 저장하지 않는다. 그래서 캐시를 비운 뒤에 시작하는 읽기는 모두 새 빌드 기준이다. `force=True` 로 캐시를 건너뛸 수 있다. 빌드 지문(§위치 추정 (`est`))도 같은 파일 목록을 본다.

  **문서 하나의 측정은 한 번에 하나만 돈다.** 훑는 쪽(요청, 원고 감시, 빌드)이 문서마다의 측정 잠금을 쥐고 훑는다. 캐시가 빗나간 요청은 도는 측정을 기다린 뒤 캐시를 다시 보므로, 동시에 빗나간 요청들 가운데 하나만 훑는다. `force=True` 는 기다린 뒤에도 직접 잰다. 이 순서가 없으면 원고를 고치기 전에 훑은 측정이 고친 뒤에 훑은 측정보다 늦게 저장되어 캐시가 옛 원고로 돌아가고, 응답의 `src_mtime`·`stale_build` 가 새 값과 옛 값을 오간다. 측정 잠금을 쥔 채로는 그 문서 자신의 끝 잠금(캐시의 것, `.fls` 기억의 것) 말고 다른 잠금(빌드 잠금, 이력 잠금, 다른 문서의 잠금)을 잡지 않는다.

  2초 캐시의 날짜는 벽시계로 적고, 아래의 물은 시각과 감시가 잰 시각은 뒤로 가지 않는 시계로 잰다. 벽시계가 뒤로 가도 감시의 값을 한도보다 오래 믿지 않게 하기 위해서다. 두 시계는 문서가 갖고 있다(`Doc.mcache_clock`).

  **원고 감시가 재 두고, 문서 요약은 그 값을 읽는다.** 실행마다 감시 스레드 하나(`builds/service.py` 의 `watch_sources`)가 문서를 차례로 돌며 원본에서 빌드하는 문서의 원고 수정 시각을 화면 빌드 기준으로 재서 위 캐시에 넣는다. 재는 일은 요청이 하던 것과 같고(같은 파일 목록, 같은 `.fls` 규칙, 같은 세대 규칙), 읽기만 한다. 문서 요약(`GET /api/meta`, `GET /api/docs`)의 읽기는 `builds/artifacts.py` 의 `shown_src_mtime` 이다.
  - 요약이 물으면 그 문서의 **물은 시각**을 적는다. 감시는 물은 지 15초(`SRC_WATCH_ASKED_S`) 안인 문서만 잰다. 15초가 지난 문서는 놓는다. 재지 않고, 감시가 잰 시각을 지운다. 15초는 뷰어 하나의 폴링 세 번이라 폴링이 두 번 빠져도 감시가 이어지고, 보는 사람이 없는 문서에는 파일 시스템 호출이 없다. 감시가 잰 시각을 지우지 않으면 놓은 뒤에도 한동안 아무도 갱신하지 않는 값을 요약이 믿는다.
  - 요약은 감시가 그 문서를 **다 잰 지 10초**(`SRC_WATCH_TRUST_S`) 안이고 캐시가 화면 빌드 기준의 값을 들고 있으면 그 값을 답한다. 파일 시스템에 묻지 않는다. 아니면 위의 2초 캐시를 보고, 없으면 직접 잰다. 그래서 감시는 답을 빠르게 할 뿐 답의 근거가 아니다. 감시가 멈췄거나 밀렸거나 그 문서를 재지 않으면 요약은 감시가 없을 때와 같이 잰다. 10초는 폴링 두 번의 간격이고, 감시의 한 바퀴가 그보다 길어지는 부하에서는 그동안 온 요청이 직접 잰다. 한도를 2초로 두면 한 바퀴가 2초를 넘는 부하에서 요청과 감시가 함께 훑는다.
  - 감시의 바퀴는 앞 바퀴가 시작한 지 1초(`SRC_WATCH_EVERY_S`) 뒤에 시작하고, 앞 바퀴가 그보다 오래 걸렸으면 바로 시작한다. 1초는 원고를 고친 사실이 응답에 보이는 시점이 평소 늦어지는 최대다.
  - 쪽 교체가 캐시를 비울 때 감시가 잰 시각도 지운다. 쪽 교체와 겹친 감시의 측정은 저장되지 않고 잰 시각도 남기지 않는다. 그래서 쪽 교체 뒤의 첫 요약은 그 앞에 잰 값을 답하지 않는다.
  - 다른 스레드가 재는 중인 문서는 감시가 그 바퀴에서 건너뛴다. 기다리지 않는다. 한 문서 때문에 다른 문서가 밀리지 않게 하기 위해서다.
  - **빌드의 기준과 pick은 감시의 값을 쓰지 않는다.** 빌드 시작 때의 기준(아래 `build_src_mtime`)은 그 자리에서 잰다. 몇 초 낡은 값으로 기준을 삼으면 빌드 직전의 편집이 "이 빌드가 본 원고"로 적힌다. pick의 낡음 판정(`stale`)은 2초 캐시만 본다. 고른 자리가 어긋났을 수 있다는 유일한 신호이기 때문이다. 다른 문서의 파일을 빼 두는 문서는 pick의 키가 빌드 이름이라 pick마다 재고, 그 측정이 캐시의 한 칸을 차지한다. 감시의 다음 바퀴가 칸을 화면 빌드 기준으로 되돌린다.

  그래서 `src_mtime`·`stale_build`·`src_age_s`·`src_sig` 는 원고를 고친 뒤 감시의 한 바퀴(평소 1초 남짓)만큼 늦게 바뀔 수 있다. 감시가 밀릴 때의 한도 10초는 측정이 끝난 시각부터 세므로, 훑기 도중 먼저 본 파일은 그 훑기에 걸린 시간만큼 더 낡았을 수 있다(2초 캐시도 같은 기준이다). 이 문단들의 규칙은 [ADR-0053](../adr/0053-manuscript-watch.md) D1–D5에서 왔다.
- **`build_src_mtime`** 은 빌드를 **시작할 때** 캐시를 건너뛰고 실측한 `src_mtime` 이다. 이때 다른 문서의 파일(그림 세트 파일, 다른 LaTeX 문서의 메인 `.tex`)은 화면 빌드가 읽었더라도 세지 않는다. 빌드가 그 파일을 읽었으면 그 파일들의 mtime을 뒤에서 이 값에 반영한다. 사본을 훑지 못한 빌드(읽지 못하는 파일이 있을 때)는 시작할 때 잰 그 파일들의 mtime을 쓴다. 화면 빌드가 읽었고 이번 빌드는 읽지 않은 파일이 기준 시각에 남으면, 그 파일보다 앞선 시각의 편집이 '원고 수정됨'으로 보이지 않기 때문이다. 읽은 파일은 컴파일이 끝나야 알기 때문에, 빌드는 컴파일 전에 사본을 한 번 훑어 파일마다 해시와 mtime을 적어 두고 컴파일 뒤에 `.fls` 로 고른다. 이 값에 넣는 mtime은 그 훑기에서 잰 값이다. 해시는 사본에서 구하지만 mtime은 원고 트리(`Doc.src`)의 같은 파일에서 읽는다. 사본 도구가 mtime을 초 단위로만 남길 수 있고(macOS의 rsync), 사본의 값으로 기준을 삼으면 원고가 자기 빌드보다 그 소수부만큼 새롭게 보이기 때문이다. 원고 쪽 값이 사본의 값과 1초 넘게 다르거나 심볼릭 링크면, 복사한 뒤 원고가 바뀐 것이므로 사본의 값을 쓴다. 훑기에 없던 파일(latexmk가 만든 `…-eps-converted-to.pdf` 같은 것)은 읽은 파일로 치지 않는다. 컴파일 중에 건드려진 파일이 기준을 컴파일 중의 원고 편집 뒤로 밀어, 그 편집을 가리는 일이 없게 하려는 것이다. 빌드가 `ok`·`ok_errors` 로 끝났을 때만 `<state_dir>/built_src_mtime.txt` 에 확정해 기록한다. 빌드가 실패하면 화면은 옛 PDF 그대로이므로, 이 값과 "원고 수정됨" 배지도 그대로 남아야 하기 때문이다. 옛 인스턴스는 이 파일이 없어 값이 `null` 이다. 이때 뷰어는 `built_at` 시각과 비교한다.
- **`stale_build`·`src_age_s`** 는 서버가 판정한다. `stale_build` 는 원고가 화면 빌드의 시작 시점 `src_mtime` 보다 2초 넘게 새로운지다. 원고는 위의 파일 목록이다. 같은 빌드 루트 안의 그림 문서나 보기 전용 PDF를 다시 렌더해도, 빌드 루트가 같은 다른 LaTeX 문서의 메인 `.tex` 를 고쳐도 그 LaTeX 문서의 `stale_build` 는 켜지지 않고, 그 빌드가 읽은 파일일 때만 켜진다. 판정이 참이면 "원고 수정됨 · N분 전" 배지가 뜨고, 이때만 [PDF 재빌드] 버튼이 강조된다. 브라우저 시계는 쓰지 않는다.

### 폴링 주기와 연결 끊김

- 뷰어는 탭이 보이는 동안 5초마다 라이트 meta를 부른다. `visibilitychange`(visible)와 `focus` 때도 부른다.
- 탭을 숨기면 요청 자체를 보내지 않는다.
- 두 번 연속 실패하면 연결 끊김 배지를 띄운다.
- 다른 사람이나 에이전트가 바꾼 핀은 이 5초 폴링으로 몇 초 안에 저절로 반영된다. [핀 다시 읽기]는 그 주기를 기다리지 않고 즉시 맞추는 용도로 남아 있다.
- 점선 마크(`.est`)의 판정은 §위치 추정 (`est`)에 있다.

### 완료와 삭제 알림 구분

목록을 다시 그릴 때 직전에 열려 있던 핀이 사라졌으면, 뷰어는 사라진 이유를 가려 상태 줄에 알린다([viewer.md](viewer.md) §알림 자리).

1. `GET /api/pins?all=1`(열림+닫힘) 응답에 `done:true` 로 남아 있으면 "완료"로 알린다.
2. 아예 없으면 다른 사람이 `/drop` 한 것이다. `GET /api/pins/dropped` 로 누가 지웠는지 찾아 "#N 을 〈이름〉 가 삭제함"으로 알린다.

옛 구현은 이 둘을 가리지 않고 전부 "완료"로 알렸다. 그래서 공저자가 지운 핀도 작성자 화면에 "완료"로 떴다(실측).

## 위치 추정 (`est`)

핀 마크의 자리는 쪽 대비 비율이다. 원고가 바뀌어 PDF가 다시 빌드되면 그 자리가 지금 화면의 PDF와 안 맞을 수 있다. 그럴 가능성이 있으면 마크를 점선(`.est`)으로 그린다. **판정은 서버가 하고** `GET /api/pins` 의 `est` 불리언으로 싣는다. 뷰어는 받은 값을 그대로 그린다.

**상자를 받은 줄 핀도 점선이 꺼지지 않는다.** 줄 핀의 마크는 지금 화면 빌드에서 그 범위가 차지하는 영역으로 그리지만([domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역), 그것이 추정을 지우지는 않는다. 점선이 말하는 것은 "재빌드로 이 자리가 밀렸을 수 있다"이고, 상자가 있다는 것은 "그 범위가 빌드가 읽은 줄에 그대로 서 있다"다. 서로 다른 사실이라 한쪽이 다른 쪽을 끄지 않는다. 영역을 구하지 못한 핀은 드래그 당시의 `frac` 을 그대로 그린다. 그 사각형은 핀을 찍은 빌드의 자리라서, `est` 가 거짓이면(화면 PDF가 그 빌드이거나 같은 원고의 빌드이고 줄 맞춤이 핀을 옮기거나 잃지 않았다) 핀의 글 위에 있고, 참이면 다른 글 위에 있을 수 있다. 그래서 뷰어는 상자 없는 줄 핀의 `est` 가 참이면 그 핀을 쪽 위에 그리지 않고 카드에 '과거 위치'를 보인다. 이 판단은 `est` 의 규칙을 바꾸지 않는다([viewer.md](viewer.md) §핀 마크의 조각, [ADR-0057](../adr/0057-line-boxes-where-the-anchor-stands.md) D6).

### 빌드 신원과 핀의 빌드

- **빌드 신원.** 빌드마다 `<state_dir>/builds.json` 에 `{build, src_hash, src_mtime, finished_at, seq}` 를 남긴다. 성공한 빌드를 최근 200개까지 보관한다. `build` 는 쪽 디렉토리 이름(`pages.cur` 값)이다.
- **`src_hash`** 는 빌드 사본의 원고 파일을 (상대경로, 내용)으로 해시한 값이다. 파일 목록은 `src_mtime` 과 같다. 즉 `diff/`·`diff_temporary/`, 점 디렉토리, 메인 PDF, 같은 빌드 루트 안의 다른 문서의 파일을 뺀다. 그 빌드가 읽은 그림 세트 파일과 다른 LaTeX 문서의 메인 `.tex` 는 넣는다. 읽은 파일은 컴파일 뒤에야 알 수 있으므로, 빌드는 사본의 모든 파일을 컴파일 전에 해시해 두고 컴파일 뒤에 `.fls` 로 고른다(위의 훑기와 같은 훑기다). 그래서 빌드 직후의 `src_hash` 는 같은 원고를 질의 때 다시 잰 지문과 같다. mtime은 넣지 않는다. 내용이 같으면 레이아웃도 같기 때문이다.
- **Typst의 `src_hash`** 는 등록한 빌드 루트와 메인 파일의 경로도 함께 해시한다. 입력 목록에는 메인과 그 안에서 불러온 파일이 모두 들어간다. 같은 트리에서 `first/main.typ`가 불러오던 `second/main.typ`를 메인으로 바꾸면 파일 내용과 PDF 이름은 같아도 지면이 달라질 수 있다.
- **핀의 `pdf_build`.** 드래그할 때 화면에 있던 빌드 id다(pick 응답의 `pdf_build`). 핀을 만들 때와 위치를 다시 잡을 때(`loc` 에 `frac` 이 있을 때) 남긴다. 메모나 범위 텍스트 편집은 바꾸지 않는다.

### 판정 규칙

```text
est = (pin.pdf_build ≠ 지금 빌드 그리고 두 빌드의 src_hash 가 다름) 또는 sync 가 moved/lost
```

- 해시가 없으면 빌드 시작 `src_mtime` 으로 비교한다.
- 그 빌드를 이력에서 못 찾으면 추정(점선)으로 본다. 모르는 채 실선으로 그리는 편이 더 해롭기 때문이다.
- `pdf_build` 가 없는 옛 핀은 서버가 epoch 수치로 판정한다. 옛 필드명 `frac_build` 는 `pdf_build` 와 같은 뜻으로 읽는다. 찍은 시각 `at` < `built_at` 이고, 지금 빌드를 시작할 때의 `src_mtime` > `at` 이면 추정이다. `edited_at` 은 보지 않는다.

실행 정본은 [`src/limn/pins/location/position.py`](../../src/limn/pins/location/position.py)의 `pin_est`·`same_source`·`legacy_est`·`est_basis`(순수 판정, 시계를 읽지 않는다)와 문서의 빌드 이력을 한 번 읽어 그 재료(`EstContext`)를 만드는 [`src/limn/pins/location/lookup.py`](../../src/limn/pins/location/lookup.py)의 `est_context`다. `GET /api/pins`가 문서마다 이력을 한 번만, 목록에 핀이 있는 문서만 읽는 것은 [`src/limn/pins/listing/projection.py`](../../src/limn/pins/listing/projection.py)의 `pins_payload`가 정한다.

### 기동 때 지금 빌드 등록

LaTeX·Typst는 이력을 채우기 전에 문서 키에 남은 쪽이 지금 등록한 원고의 것인지 확인한다. 같은 키의 경로를 `First/main.tex`에서 `Second/main.tex`로 바꾸면 PDF 이름과 파일 수정 시각이 같을 수 있다. 그래서 이름과 시각만으로는 재사용하지 않는다.

- LaTeX는 `recipe.json`의 메인 파일 상대 경로와 빌드 방식 다이제스트(`cold`)를 확인한다. 원본 경로는 지금 등록한 값을 쓰고, 엔진 줄과 프로젝트 설정은 마지막 빌드 사본에서 읽는다. 같은 원고에서 본문만 편집하고 `--no-build`로 다시 시작하면 기존 쪽을 그대로 쓴다. 도구가 바뀌는 등 빌드 방식을 확인할 수 없으면 다시 빌드한다.
- 원본 경로를 세지 않은 옛 LaTeX 다이제스트가 일치하면 이력의 마지막 성공본과 원고 지문까지 비교한다. 이런 발행본은 빌드 루트 안의 상대 경로와 원고 내용까지 같은 사본을 구분하지 못한다. 단일 문서의 옛 `pages/` 배치는 [기존 이행 절차](operations.md)를 따른다.
- Typst는 입력 목록에 메인 파일이 있는지 확인하고, 등록 경로를 포함한 원고 지문을 `pages.cur`가 가리키는 발행본의 지문과 비교한다. 이후 컴파일이 실패해도 둘이 같으면 `--no-build` 기동 때 그 PDF와 쪽을 보여 주고 마지막 빌드의 실패 상태도 그대로 알린다. 등록 경로를 세지 않은 옛 지문이나 기동 때 원고에서 추정한 지문으로는 같은 메인이었는지 확인할 수 없어 한 번 새로 빌드한다. 옛 지문을 쓴 발행본의 핀은 새 빌드에서 위치를 추정으로 표시한다.

등록한 원고와 맞지 않거나 확인할 근거가 없는 쪽은 `--no-build`여도 새로 만든다. 그동안 현재 문서의 쪽 목록은 비고, 빌드 이름 없이 받는 PDF는 404를 돌려준다. 빌드가 실패해도 이 상태를 유지한다. 이전 쪽 폴더와 `pages.cur`는 새 발행이 끝날 때까지 그대로 두며, 이름을 지정한 과거 발행본은 원래의 보존 규칙을 따른다.

옛 인스턴스가 만든 지금 빌드는 이력에 없을 수 있다. 기동 때 이 빌드를 이력에 한 번 올린다. 원고가 그 빌드 뒤로 안 바뀌었으면(`src_mtime` ≤ 빌드 기준 시각) 지금 원고의 지문을 그 빌드의 지문으로 삼는다. 그래야 기동 뒤 첫 핀이 원고를 안 바꾼 재빌드에서 점선으로 오탐되지 않는다.

### 왜 서버가 판정하는가

뷰어가 벽시계로 판정하면(`at`·`edited_at` 을 `built_at`·`build_src_mtime` 과 비교) 세 갈래로 틀린다.

1. 시간대 없는 `at` 을 브라우저가 현지 시각으로 푼다. 시간대에 따라 어긋난 마크가 실선으로, 방금 찍은 핀이 점선으로 그려진다.
2. 메모만 고쳐도 점선이 꺼진다.
3. 원고를 고친 뒤 옛 PDF 위에서 찍은 핀은 판정에 들어가지 못한다.

서버가 판정하므로 브라우저의 시간대와 관계없이 같은 마크가 같은 결과를 낸다.

## 보기 전용 PDF 문서

`--doc` 으로 연 `.pdf` 문서는 LaTeX 빌드가 없다. 대신 감시 스레드가 3초마다 그 PDF의 서명 `<mtime_ns>:<크기>:<inode>` 를 본다. 쪽을 그린 때의 값(`docs/<키>/pdf_sig.txt`)과 다르면 백그라운드로 쪽을 다시 그린다.

- 서명에 inode가 들어 있는 이유는 같은 크기의 두 번째 버전이 첫 버전과 같은 시각 틱 안에 떨어질 수 있어서다. 커널은 수정시각을 거친 시계 틱(수 ms) 단위로 올리므로 `mtime_ns:크기` 만으로는 두 버전이 같은 값이 되고, 감시가 첫 버전을 그려 서명을 적은 뒤에 온 두 번째 버전은 파일이 다시 바뀔 때까지 화면에 오르지 못한다. 저장·내보내기 도구는 대개 새 파일을 쓰고 이름을 바꿔 덮어쓴다(원자적 교체). 새 파일은 옛 파일이 inode를 쥔 동안 만들어지므로 연속한 두 버전은 inode가 달라 서명이 다르다. 핀 목록의 변경 표시값 `pins_rev`(§자동 동기화)가 같은 이유로 같은 형식이다.
- **알려진 한계.** 같은 파일을 제자리에서 덮어쓰는 도구(`cp` 로 덮어쓰기 등)가 같은 시각 틱 안에 같은 크기로 두 번 쓰면 세 값이 모두 같아 두 번째 버전을 놓친다. 막으려면 서명을 적을 때 수정시각이 지금과 한 틱 이내인 파일을 불확실로 표시하고 다음 차례에 내용 해시로 다시 확인해야 한다(git이 racy-git 문제를 다루는 방식). 보기 전용 PDF에는 크기 상한이 없어 그 해시가 큰 파일을 되풀이해 읽게 되고, 걸리는 경우는 드물어서 두지 않는다. 제자리 쓰기를 하는 도구가 실제로 걸리면 그때 정한다.
- 서명 형식이 바뀐 버전으로 올리면 `pdf_sig.txt` 의 옛 값은 새 값과 달라 보인다. 첫 감시 차례에 한 번 다시 그리고 새 형식을 적은 뒤로는 조용하다.
- 다시 그리기(`builds/engine.py` 의 `render_pdf_doc`)는 LaTeX 문서와 같은 빌드 경로(`run_tracked`)를 탄다. 그래서 `GET /api/build?doc=<키>` 의 `state`, `phase:"render"`, `build_seq`, 빌드 이력이 LaTeX 문서와 똑같이 움직인다. 뷰어도 재빌드가 끝난 것처럼 화면을 바꾼다.
- 지문은 쪽을 그린 PDF 사본의 내용 해시다. 감시가 기록하는 서명도 그 사본을 만들 때 연 원본 파일에서 잰 값이다. 그래서 빌드 이력과 화면은 같은 버전을 나타내고, 렌더 도중 원본이 다음 버전으로 교체되면 다음 감시 차례가 그 버전을 따로 그린다. 바뀐 PDF 위의 옛 핀은 점선(추정)이 된다(§위치 추정 (`est`)).
- 기동할 때는 원본 PDF와 쪽 폴더에 있는 PDF 사본의 내용 해시를 한 번씩 계산해 비교한다. `pdf_sig.txt`에는 실패한 시도의 서명도 남아 있어 이 값만으로 어느 PDF를 그렸는지 확인할 수 없다. 두 파일이 다르거나 비교할 수 없으면 새 발행 전까지 쪽 목록은 비고 빌드 이름 없는 `/pdf`는 404를 돌려준다. 빌드 이름을 지정한 과거 발행본은 보존 기간 동안 계속 읽을 수 있다.
- 보기 전용 PDF는 발행한 원본 경로를 따로 저장하지 않는다. 그래서 재시작 사이에 같은 경로의 내용이 바뀐 경우도 문서 키가 다른 PDF를 가리키게 된 경우와 똑같이 처리한다. 실행 중 감시가 변경을 발견해 다시 그리다 실패하면 같은 등록이 이어진 것이므로 마지막 성공본을 계속 보여 준다. 실패한 서명 그대로라면 감시가 그리기를 되풀이하지 않으며, 이전 발행본을 가린 채 다시 시작해도 파일이 바뀌어야 다시 시도한다.
- `stale_build` 는 늘 `false` 다. 이 PDF가 LaTeX 문서의 빌드 루트 안에 있어도 그 LaTeX 문서의 `stale_build` 는 이 PDF의 재저장으로 켜지지 않는다. 그 LaTeX 문서가 이 PDF를 읽었을 때만 켜진다(§원고 변화 감지).
- `POST /api/rebuild?doc=<키>` 는 `400` 이다.

보기 전용 문서의 pick과 핀 규칙은 [api.md](api.md) §보기 전용 PDF 문서의 pick·핀에 있다.

## 그림 문서

`--doc` 의 경로가 `.limnmap.json` 인 문서는 그림 저장소가 낸 PDF와 요소 지도를 가져온다. 인스턴스 소유자가 빌드 명령을 정하지 않은 그림 문서에서 Limn은 그림 저장소의 코드를 실행하지 않는다. 정했으면 그 실행 파일 하나를 돌린 뒤 같은 규칙으로 가져온다(§그림 문서의 빌드 명령). 지도 형식은 [api.md](api.md) §그림 요소 지도 (`limn-figure-map/1`), 문서 폴더의 뜻은 [domain.md](domain.md) §그림 문서에 있다.

감시 스레드는 보기 전용 PDF와 같다. 3초마다 지문을 재고, 가져온 뒤나 미룬 뒤에는 그 지문을 `docs/<키>/pdf_sig.txt` 에 적는다.

```text
지문 = <지도 mtime_ns>:<지도 크기>:<지도 inode>:<지도 해시>|<PDF mtime_ns>:<PDF 크기>:<PDF inode>
```

- 지도 쪽은 `mtime_ns:크기:inode` 에 지도 바이트의 SHA-256 앞 32자(`<지도 해시>`)를 붙인 것이다. 지도는 16 MiB 상한이라 매 차례 읽어도 길어야 몇 ms다. 내보내기 도구가 지도를 쓴 바로 뒤 같은 파일을 제자리에서 고쳐 쓰면(`pdf_sha256` 만 바꾸면 16진 문자열의 길이가 같아 크기도 같다) 두 번째 쓰기가 같은 시각 틱에 떨어져도 바이트가 다르므로 지문이 다르다. 해시가 없으면 지문이 같아, 그림 문서는 `pdf_mismatch` 로 미룬 채 다음 변경까지 멈춘다. 지도를 해석하는 일은 지문의 지도 쪽이 바뀐 차례에만 한다.
- PDF는 지도가 가리키는 파일이고 `stat` 만 본다(`mtime_ns:크기:inode`). 원자적 교체는 inode가 달라 보이지만, 같은 시각 틱 안의 같은 크기 제자리 덮어쓰기는 보기 전용 PDF와 같은 한계로 놓친다(§보기 전용 PDF 문서). 지도를 받지 않았거나, 지도가 가리키는 PDF가 문서 폴더 밖이거나 없으면 PDF 쪽은 `-` 다.
- 지도를 받을지는 지도 바이트만으로 정해지므로 지도 파일마다 하나만 기억한다. 기억하는 것은 지도의 지문과 지도의 `pdf` 이름(받지 않은 지도는 없음)뿐이고, 해석한 지도 전체는 들고 있지 않는다. `src.file` 이 문서 폴더 밖으로 이어지는 스크립트를 가리켜도 지도는 받는다. 그 스크립트는 pick이 읽을 때 따로 판정한다([domain.md](domain.md) §그림 문서). `impl.file` 은 열리지 않는 데이터라 모양만 본다. 같은 지도를 폴더가 다른 두 문서로 등록하면 지도 판정은 같고, 문서마다 다른 것은 지도의 `pdf` 가 그 문서 폴더 안인지뿐이다.
- 가져오는 중인 문서(빌드 잠금을 쥔 동안)는 그 차례에 아무 파일도 보지 않는다. 가져오기는 잠금을 놓기 전에 지문을 적으므로, 다음 차례는 그 지문에서 이어 본다. 지문이 바뀌었으면 감시도 그 잠금을 쥔 채 두 파일을 읽고 미룸을 적는다. 그래서 지문은 늘 잠금 아래에서만 적힌다(§그림 문서의 빌드 명령의 실패한 실행이 남긴 쌍).
- 지문이 적힌 값과 다르면 지도와 PDF를 한 번씩 읽어 검사한다. 아래 순서로 보고, 처음 어긋난 것이 서버 로그의 이유 코드가 된다. 지도가 검사를 통과하는지(`map_rejected`, 지도의 모양만 본다), 지도의 `pdf` 가 문서 폴더 안인지(`pdf_outside`), 그 PDF가 있고 열리는 일반 파일인지(`pdf_missing`), 64 MiB를 넘지 않는지(`pdf_too_large`), PDF 바이트의 SHA-256이 `pdf_sha256` 과 같은지(`pdf_mismatch`) 본다.
- 하나라도 어긋나면 이번 차례는 빌드하지 않고 실패도 기록하지 않는다. 화면은 앞 빌드 그대로다. 그때 본 지문만 적고 이유를 서버 로그에 한 줄 남긴다. 적는 지문은 다음 차례의 감시가 재는 값과 같은 규칙으로 만든다. PDF는 잴 수 있지만 열리지 않으면 잰 값을 적고, 다음 차례는 방금 읽은 지도의 판정을 쓴다. 그래서 두 파일 중 하나가 다시 바뀌어야 다시 본다. 생산자가 PDF를 먼저 쓰고 지도를 나중에 쓰는 사이의 틈이 여기에 걸린다. 쓰는 순서가 거꾸로여도 두 파일이 맞는 차례에 가져온다. PDF가 64 MiB를 넘어도 같다 — 지도가 가리키는 파일이므로 해시를 보기 전에 크기부터 보고, 넘으면 그 바이트를 끝까지 읽지 않은 채 미룬다.
- 맞으면 검사한 바이트 그대로 쪽을 그린다. 그래서 검사한 PDF와 화면의 PDF가 어긋날 수 없다. 새 `pages-<build>/` 에는 쪽 이미지, PDF 사본(지도 이름에서 `.limnmap.json` 을 뺀 `<이름>.pdf`), 지도 사본 `figmap.json`, 지도가 가리키는 스크립트의 줄 `source.json`(§빌드가 읽은 원고 줄)이 함께 있다. 쪽 폴더는 지금 것과 바로 앞 것을 남기므로, 옛 빌드 화면에서 한 드래그는 그 빌드의 지도로 읽는다. 변경 보기의 겹쳐 보기도 이 두 폴더를 쓴다. 바로 앞 빌드는 화면 빌드보다 이름(시각, 같은 초면 `-<n>`)이 앞선 쪽 폴더 가운데 가장 늦은 것이다. 그래서 쪽을 다 그렸지만 아직 `pages.cur` 를 옮기지 않은 새 폴더는 앞 빌드가 되지 않는다([viewer.md](viewer.md) §변경 보기).
- 빌드 경로는 보기 전용 PDF와 같은 `run_tracked` 다. 그래서 `build_seq`, 빌드 이력, 뷰어의 쪽 교체가 LaTeX 빌드와 똑같이 돈다. PDF와 지도의 SHA-256을 차례로 이어 다시 해시한 앞 32자가 두 파일의 내용 지문이다. 이력의 `src_hash`는 등록한 문서 폴더와 지도 경로에 이 내용 지문을 더해 해시한 앞 32자다. 같은 지도라도 문서 폴더가 바뀌면 그림을 그린 스크립트의 위치가 달라질 수 있다. 등록 경로나 두 파일 중 하나가 바뀌면 옛 핀은 점선(추정)이 된다(§위치 추정 (`est`)).
- 쪽 그리기가 실패하면 보기 전용 PDF처럼 같은 파일로 되풀이하지 않는다.
- 새 빌드가 화면에 오르면(쪽 폴더가 바뀐 뒤, 그 빌드를 기록하기 전에) 디스크의 `pins.md` 를 한 번 다시 쓴다. 그림 핀의 `요소 잃음` 은 저장하지 않는 읽기 시점 계산이라, 핀을 쓰지 않으면 디스크 파일이 옛 지도 기준으로 남기 때문이다. 쓰는 것은 `pins.md` 하나뿐이고 `pins.jsonl` 과 `rev` 는 그대로다. 다시 쓰기가 실패하면 옛 파일이 남고 가져오기는 그대로 성공한다(오류는 서버 로그에 남는다). 기동 때 가져오기도 같은 경로다. LaTeX 빌드와 보기 전용 PDF 렌더는 이 경로를 타지 않는다([api.md](api.md) §그림 핀의 행).
- 지도의 쪽 수가 PDF의 쪽 수와 달라도 가져온다. PDF에 없는 쪽의 지도 항목은 쓰이지 않는다.
- 지도 파일이 사라지면 아무것도 하지 않는다. 화면은 마지막으로 가져온 그림이다. 지도가 없는 채로는 서버가 뜨지 않는다([instances.md](instances.md) §여러 문서 (`DOCS=`)). 빌드 명령이 있는 문서만 예외다(§그림 문서의 빌드 명령의 새 클론).
- 지도는 등록할 때 심볼릭 링크를 모두 푼 경로에서 읽는다. 그 자리가 나중에 심볼릭 링크로 바뀌면 따라가지 않고, 지도가 없을 때처럼 아무것도 하지 않는다. PDF는 지도의 `pdf` 를 마지막 조각까지 심볼릭 링크를 모두 푼 뒤, 그 대상이 문서 폴더 안이고 점으로 시작하는 이름 아래가 아닐 때만 받는다([domain.md](domain.md) §그림 문서). 그래서 폴더 안의 링크를 거친 PDF는 읽고, 폴더 밖으로 이어지는 링크는 `pdf_outside` 다. 읽을 때는 푼 경로를 링크를 따라가지 않고 연다. 검사한 뒤 그 자리가 링크로 바뀌었으면 이번 차례는 읽지 않는다(`pdf_missing`). 지도는 16 MiB까지만 읽는다. PDF는 64 MiB까지만 읽는다. 실행이 해석해 들고 있는 빌드 지도는 16개, 그 사본의 바이트 합 64 MiB까지이고, 넘으면 오래된 것부터 버리되 가장 새로 읽은 것은 남긴다.
- 기동 때는 먼저 `pages.cur`가 가리키는 쪽 폴더의 PDF와 지도 사본, 지금 등록한 경로로 `src_hash`를 계산해 그 발행본의 이력과 대조한다. 일치하면 새로 내보내는 중에 두 파일이 어긋나거나 나중에 빌드가 실패해도 마지막 정상 그림을 계속 보여 준다. 감시가 미룬 쌍도 `pdf_sig.txt`에 남기므로 이 파일로는 출처를 확인할 수 없다.
- 내용 지문만 있는 옛 발행본은 사본이 이력과 맞고 현재 지도와 PDF도 검사를 통과해 두 사본과 각각 같을 때만 재사용한다. 이 경우 경로만 다른 동일한 사본은 구분하지 못한다. 같은 쌍을 그대로 유지하는 명령 빌드는 옛 지문을 보존한다. 새로 발행하면 경로를 포함한 지문을 쓰므로 옛 핀이 추정으로 표시될 수 있다.
- 출처가 다르거나 확인할 수 없으면 새 발행 전까지 현재 쪽 목록은 비고 빌드 이름 없는 `/pdf`는 404를 돌려준다. 기동 때 추정해 채운 이력도 출처의 근거로 쓰지 않는다. 이름을 지정한 과거 발행본은 기존 보존 규칙에 따라 읽을 수 있다. 이 확인은 기동할 때만 한다. 실행 중 감시가 가져오기를 미루면 마지막 정상 그림을 유지한다.
- 기동 때는 감시 지문이 바뀌었거나 현재 쪽 이미지가 없을 때 가져온다. `--no-build` 는 이 가져오기에 적용하지 않는다. 빌드 명령이 있는 문서는 기동 때 명령을 먼저 돌린다. `--no-build` 면 쪽이 있고, 마지막 빌드가 성공했고, 명령이 밀리지 않았을 때만 명령 없이 이 규칙으로 가져온다(§그림 문서의 빌드 명령의 언제 도는가).
- `stale_build` 는 늘 `false` 다. 이 문서의 폴더가 LaTeX 문서의 빌드 루트 안에 있어도 그 LaTeX 문서의 `stale_build` 는 이 문서의 재렌더로 켜지지 않는다. 그 LaTeX 문서가 그 파일을 읽었을 때만 켜진다(§원고 변화 감지). 빌드 명령이 없는 문서의 `POST /api/rebuild?doc=<키>` 는 보기 전용 문서처럼 `400` 이다. 그림을 고쳤으면 그림 저장소에서 다시 렌더한다. 빌드 명령이 있는 문서는 재빌드 요청을 받아 명령을 돌린다(§그림 문서의 빌드 명령).
- 감시가 아닌 경로로 추적 빌드가 그림 문서를 가져오다 두 파일이 맞지 않으면, 실패를 `BuildAborted("figure_unready")` 로 기록한다(§빌드 결과).
- 이 문서의 핀이 `ref` 와 함께 검토 대기로 닫히면, 닫기를 쓰기 전에 원격 main을 한 번 당기고(`--git-pull` 일 때, §자동 확인의 라운드 규칙 그대로) 감시의 한 차례를 기다린다(`refresh_watched_now`). 이 라운드는 다른 라운드나 LaTeX 빌드가 잠금을 쥐고 있으면 미루지 않고 기다린다. 감시 스레드가 이미 가져오는 중이면 그 빌드 잠금이 풀리기를 기다린다. 지도와 PDF가 맞으면 감시와 같은 배경 가져오기를 시작하고 그것이 끝나기를 기다린다. 맞지 않거나 바뀐 것이 없으면 아무것도 하지 않는다. 빌드 명령이 있는 문서는 그 라운드가 당겼거나 새것이 없었으면(거절이 아니면) 명령이 밀리지도 돌지도 않을 때까지 기다린다. 명령이 밀렸고 잠금이 비었으면 닫기가 명령 빌드를 건다(`sync/run.py` 의 `settle_command`). 앞선 라운드가 당긴 뒤 아직 명령을 걸지 않았거나, LaTeX 재빌드의 당기기가 HEAD를 옮겼을 때도 그렇다. 기다림은 모두 합쳐 30초(`REFRESH_BUDGET_S`)까지이고, 빌드 명령이 있는 문서는 여기에 `--build-timeout` 을 더한다. git 호출마다 남은 시간만 준다. 시간이 다 되면 닫기는 그대로 쓰이고, 하던 가져오기나 명령 빌드는 혼자 끝난다. 그래서 "처리됨" 알림이 60초 자동 확인과 3초 감시를 기다리지 않는다([api.md](api.md) §닫을 때 사유 남기기). 보기 전용 PDF도 같다(바뀌었으면 다시 그린다).

그림 핀을 닫기 위해 파일을 갱신하면 남은 시간 안에 빌드 잠금을 잡고 로컬 PDF와 지도를 다시 검사한다. 감시 지문은 가져오기를 미룬 쌍에도 남고 PDF의 제자리 덮어쓰기를 놓칠 수 있어 발행 여부를 판단하기에 부족하다. 닫기 성공 응답의 `publication`은 다음과 같다.

- `current` — 지도의 `pdf_sha256`이 맞고 두 파일이 현재 쪽 폴더의 사본과 각각 같다.
- `pending` — PDF와 지도가 어긋나거나(`pdf_mismatch`) 지금 쌍이 아직 발행되지 않았음을 확인했다. 쪽 폴더에 지도 사본이 없는 경우도 여기에 든다.
- `unknown` — 당기기·빌드·가져오기가 실패했거나 시간이 다 됐거나 대조할 수 없다.

갱신에 실패해도 마지막 정상 발행본을 유지하고 핀은 닫는다. 이 값은 핀에 저장하지 않으며 원격 `ref`의 결과물이 발행됐는지는 알려 주지 않는다.

### 그림 문서의 빌드 명령

많은 그림 저장소가 렌더한 PDF와 지도를 커밋하지 않는다. 그러면 머지로 서버 체크아웃에 오는 것은 그림 코드뿐이라, 누군가 서버에서 렌더를 돌리기 전까지 화면은 옛 그림이다. 인스턴스 소유자는 그런 그림 문서에 빌드 명령 하나를 정할 수 있다. 결정과 그 이유는 [ADR-0059](../adr/0059-figure-document-builds.md)다.

- **정하는 사람.** 인스턴스 소유자만 정한다. 설정 키 `DOC_BUILDS="<키>=<경로>;…"`, 관리 명령 `limn doc build <이름> <키> <경로>`(지우기는 `--clear`)와 문서를 더하면서 정하는 `limn doc add … --build <경로>`, 서버 인자 `--doc-build KEY=PATH`(반복, `limn run` 이 설정에서 넘긴다)다([instances.md](instances.md) §그림 문서의 빌드 명령 (`DOC_BUILDS=`), [operations.md](operations.md) §실행 인자). 저장소의 파일이나 지도가 명령을 지목하는 길은 없다. 명령이 없는 그림 문서는 이 절 밖의 규칙 그대로다.
- **명령이 될 수 있는 파일.** `--manuscript` 기준 상대 경로이고, 심볼릭 링크를 모두 푼 대상이 원고 트리 안의 실행 가능한 일반 파일이어야 한다. 원고 폴더 밖, 점으로 시작하는 이름 아래, 상태 폴더 안은 원고 트리가 아니다(`platform/files.py` 의 `executable_in_tree`, [api.md](api.md) §요청 형식과 경계). 키는 그 실행의 그림 문서여야 하고 한 번만 온다. 서버는 기동 때 검사해 어긋나면 뜨지 않고(`administration/serve_documents.py` 의 `pick_doc_builds`), 명령을 돌리기 직전에 다시 검사한다. 인스턴스 관리자도 설정할 때와 `limn run` 때 같은 규칙으로 먼저 거른다.
- **실행 계약.** 셸 없이 `argv = [링크를 푼 경로]` 로 돌리고 인자를 주지 않는다. 인자가 필요하면 저장소가 래퍼 스크립트를 둔다. 작업 폴더는 문서 폴더(`ROOT::지도` 의 `ROOT`, 아니면 지도 폴더)다. 표준 입력은 `/dev/null` 이다. 환경은 서버 환경에서 git 호출과 같이 `GIT_*` 변수를 뺀 것이다(§git 프로세스: ssh 전송 변수만 남고 `GIT_TERMINAL_PROMPT=0` 이 붙는다). `PATH`·`HOME` 은 그대로라 홈 디렉토리의 툴체인(가상 환경, 글꼴, 브라우저)을 쓴다. 제한 시간은 `--build-timeout` 이고, 넘으면 latexmk처럼 프로세스 그룹째 죽인다. 표준 출력과 표준 오류를 합친 출력의 마지막 40줄(4000자까지)을 빌드 로그로 남긴다. 빌드 사본이 아니라 서버가 쓰는 체크아웃에서 돈다. 그림 저장소의 상대 경로·캐시·가상 환경과 지도의 `src` 가 그 체크아웃을 기준으로 놓여 있기 때문이다.
- **언제 도는가.** 감시는 명령을 돌리지 않는다.

  | 계기 | 명령 |
  | --- | --- |
  | 기동 | `--no-build` 가 아니면 돈다. `--no-build` 면 LaTeX 문서처럼 화면이 체크아웃에 뒤처졌을 수 있을 때만 돈다(`builds/run.py` 의 `command_due_at_startup`). 가져온 것이 없거나(디스크에 지도가 없거나 지금 해상도의 쪽 이미지가 없다), 마지막 빌드가 실패했거나(재시작마다 한 번 다시 시도한다), 명령이 밀렸으면(아래) 돈다. 그 밖에는 돌지 않고 디스크의 쌍을 기동 규칙으로 가져온다 |
  | `--git-pull` 라운드 | fast-forward(`ok`)든 새것이 없든(`up_to_date`) 명령이 밀렸으면 돈다. 건너뜀·오류 라운드는 돌리지 않는다(§자동 확인) |
  | LaTeX 재빌드의 pull 뒤 | 그 pull이 `ok`·`up_to_date` 이면 명령이 밀린 그림 문서마다 돈다(`sync/run.py` 의 `start_due_commands`) |
  | `POST /api/rebuild?doc=<키>` | 돈다. 권한은 지금의 재빌드 권한 그대로다. `?force=1` 이면 쌍이 화면 빌드와 같아도 새 빌드로 가져온다 |
  | 그림 핀의 `ref` 닫기 | 닫기가 돌리는 라운드가 거절되지 않았으면, 명령이 밀렸을 때 돈다. 닫기는 명령이 밀리지도 돌지도 않을 때까지 기다린다(위 닫기 규칙, 상한은 30초에 `--build-timeout` 을 더한 값) |

  **밀렸다**는 것은 명령이 마지막으로 돈 커밋이 지금 체크아웃한 커밋과 다르거나, 그때 돈 명령의 경로가 지금 정한 경로와 다르거나, 시작한 실행이 끝나지 않았다는 뜻이다(`builds/figure.py` 의 `command_due`). 그 커밋은 실행이 시작할 때 체크아웃한 커밋이고, 실행이 끝날 때(종료, 시간 초과, 시작 실패) 명령의 경로와 함께 상태 폴더의 `docs/<키>/command_head.txt` 에 적는다(첫 줄 커밋, 둘째 줄 경로). 그래서 `limn doc build … --restart` 로 명령을 바꾸면 같은 커밋이어도 `--no-build` 재시작이 새 명령을 돌린다. 경로가 없는 옛 기록은 한 번 밀린 것으로 본다. 성공·실패·시간 초과와 무관하게 적으므로, 실패한 명령은 같은 커밋에서는 밀리지 않고 재빌드 요청이나 다음 커밋을 기다린다. 도는 중에는 적지 않는다. 도는 중임은 빌드 잠금과 빌드 상태가 알리고, 잠금이 두 번째 시작을 막는다. 명령을 시작하기 직전에는 `docs/<키>/command_running.txt` 에 그 커밋을 적고, 실행이 끝나면 기록을 쓴 뒤 지운다. 그래서 서버가 실행 도중 멈추면(재시작, `limn doc build --restart`, `limn update`) 이 표시가 남는다. 같은 커밋에서 이미 성공한 뒤의 재빌드가 끊겼어도 그렇다. 다음 기동은 지금 명령이 정해져 있는지와 무관하게 표시를 보고, 있으면 끊긴 실행이 디스크에 남긴 지도와 PDF를 실패한 실행처럼 거절한다(`reject_interrupted_run`, 빌드 잠금 아래). 명령이 있으면 명령을 밀린 것으로 보아 `--no-build` 여도 다시 돌리고, 표시는 그 실행이 끝날 때 지운다. 명령이 없으면(끊긴 뒤 `limn doc build … --clear --restart`) 다시 돌 실행이 없으므로 표시를 바로 지운다. 그 뒤 손으로 낸 출력은 파일을 바꾸므로 여느 때처럼 가져온다. 실행 도중 LaTeX 재빌드의 당기기가 HEAD를 옮기면 그 실행의 출력은 올리지 않는다(`superseded_run`). 지도의 소스 줄은 체크아웃의 파일을 가리키므로, 올리면 그 그림에 꽂은 핀이 새 커밋의 줄을 잡는다. 명령이 끝난 뒤와 가져오기가 소스 줄을 읽은 뒤에 HEAD를 다시 보고, 시작할 때와 다르면 그 쌍을 거절하고 이전 화면과 `head.txt` 를 둔 채 `figure_build` 실패로 끝낸다(로그 첫 줄 `superseded: …`). 기록은 시작할 때의 커밋이므로 명령은 새 커밋에 대해 밀린 채로 남아 다음 라운드나 닫기가 다시 돌린다. 화면 쪽의 커밋인 `head.txt` 와 따로 두는 것은 실패한 빌드가 `head.txt` 를 옮기지 않기 때문이다. 아직 돈 적이 없으면 밀린 것이다. 어느 계기가 명령을 걸었든 시작이 다른 빌드의 잠금에 막혀(`BuildBusy`) 사라지면, 명령은 그대로 밀린 채라 다음 라운드(60초 안)나 닫기가 다시 건다.

- **한 번에 하나.** 명령 빌드는 그 문서의 추적 빌드(`run_tracked`) 한 번이고 문서의 빌드 잠금 안에서 돈다. 도는 동안 같은 문서의 다른 빌드 요청은 `409`(`BuildBusy`)이고, 감시는 그 문서의 파일을 보지 않는다. Limn은 무엇이 바뀌었는지 비교하지 않고 매번 명령을 돌린다. 할 일이 없으면 짧게 끝내는 것은 명령의 몫이다.
- **끝난 뒤.** 명령이 0으로 끝나면 감시와 같은 검사로 지도와 PDF를 읽는다. 둘이 맞고 그 쌍이 화면 빌드와 같으면(마지막 빌드가 성공했고 그 빌드를 만들었으며 이력의 `src_hash` 가 같다) 쪽을 그리지 않는 변경 없는 재빌드(`BuildUnchanged`, `unchanged: true`)로 끝나고 `head.txt` 만 그 실행의 커밋으로 옮긴다. 다르면 새 빌드로 가져오고, 그 빌드의 로그는 명령의 출력이다. 0이 아닌 종료·시작 실패·검사 실패는 `figure_build`, 시간 초과는 `timeout`, 명령은 성공했지만 두 파일이 맞지 않으면 `figure_unready` 로 실패를 기록한다. 실패는 모두 이전 화면을 그대로 두고, 종료 코드나 이유와 출력의 꼬리를 이력과 `GET /api/build` 의 `log_tail` 에 남긴다. `figure_unready` 는 지문을 적지 않으므로, 생산자가 쌍을 마저 쓰면 감시가 이어서 가져온다.
- **실패한 실행이 남긴 쌍.** 명령이 돌았다가 0이 아닌 코드로 끝나거나 시간을 넘기거나 도는 사이 HEAD가 옮겨지면, 그때 디스크에 있는 지도와 PDF의 지문을 감시가 이미 본 지문(`pdf_sig.txt`)으로 적고 둘째 줄에 `rejected` 를 붙인다(`builds/figure.py` 의 `reject_pair_on_disk`). 그래서 실패하기 전 단계가 맞는 쌍을 썼어도 감시는 그 쌍을 가져오지 않고, 실패한 빌드 상태를 `ok` 로 덮지 않는다. 거절은 가져온 쪽이 없을 때도 이긴다(`settled_rejected`). 쪽 이미지가 없는 문서는 보통 지문이 같아도 다시 가져오지만, 거절한 지문이면 가져오지 않는다. 그래서 새 클론에서 첫 실행이 쌍을 쓰고 실패하면 문서는 빈 채로 남는다. 다른 지문을 적을 때(가져오기, 미룸, 다음 거절) 표시는 사라진다. 두 파일 가운데 하나가 다시 바뀌면(다음 실행, 손으로 낸 출력) 여느 때처럼 가져온다. 명령이 시작하지도 못했으면(실행 파일이 아님, 시작 실패) 파일을 건드리지 않았으므로 적지 않는다. 감시가 본 지문(`pdf_sig.txt`)은 늘 문서의 빌드 잠금 아래에서만 적는다. 가져오기와 실패한 실행의 거절은 추적 빌드 안에서, 맞지 않는 쌍의 미룸은 감시가 잠금을 쥔 채 적는다. 감시는 파일이 바뀌었는지를 잠금 없이 보기만 하고(`files_changed`), 바뀌었으면 잠금을 바로 잡을 수 있을 때만 그 아래에서 읽고 미룸을 적는다(`builds/service.py` 의 `watch_read`). 잡지 못하면 그 차례는 아무것도 하지 않는다. 그래서 감시가 읽는 사이 명령이 시작해 쓰고 실패하며 적은 거절을 감시의 옛 지문이 덮지 못하고, 거절이 풀리는 것은 성공한 실행이나 실패 뒤에 본 파일 변경뿐이다. 감시는 읽은 뒤 잠금을 놓았다가 가져오기 때 다시 잡는다. 그래서 가져오기는 잠금을 쥔 뒤 파일이 아직 읽은 때의 지문이고 적힌 지문이 읽을 때 본 그대로인지 다시 본다(`still_pending`, 비교 후 교체). 아니면 아무것도 하지 않는다. 명령이 잠금을 쥔 동안 감시는 읽지도 가져오지도 않는다. 실패한 실행 직전에 손으로 낸 출력이 들어와 있었으면 그 쌍도 거절된다. 누가 썼는지 가리지 않기 때문이다. `pdf_sig.txt` 를 UTF-8로 읽을 수 없으면 그 쌍이 실패한 실행의 것이었는지 알 수 없다. 기록의 첫 줄이 지문 꼴 그대로 성하고 지금 파일의 지문과 다르면 기록 뒤에 파일이 바뀐 것이므로 여느 때처럼 가져온다. 그 밖에는(첫 줄이 깨졌거나 지문 꼴이 아니거나 지문이 같으면) 감시가 그 쌍을 가져오지 않고, 잠금 아래에서 지금 지문을 거절로 적는다(`pending_import`). 이후로는 거절과 같이 파일이 바뀌어야 가져온다.
- **저장소가 지킬 것.** 명령은 추적하지 않는(무시하는) 파일에만 쓴다. 추적하는 파일을 고치면 체크아웃이 더러워져 다음 라운드부터 `skipped:dirty` 로 당기지 않는다(§pull 단계). 출력의 꼬리는 `GET /api/build?log=1` 로 읽히므로 비밀을 출력하지 않는다.
- **새 클론.** 주된 쓰임은 출력을 커밋하지 않는 저장소를 서버 전용으로 클론한 체크아웃이고, 클론 직후에는 지도가 없다. 빌드 명령이 있는 그림 문서는 지도가 없어도 기동과 `limn run` 이 거절하지 않는다. 그 자리에 아무것도 없고 문서 폴더가 있어야 한다(`administration/serve_documents.py` 의 `map_awaits_build`). 지도 폴더째 없는 `x/out/figures.limnmap.json` 꼴은 명령의 작업 폴더가 없으므로 거절하고, `x::out/figures.limnmap.json` 꼴로 있는 문서 폴더를 정한다. 가져온 것이 없으므로 기동 빌드는 `--no-build` 여도 명령을 먼저 돌리고(`limn add` 의 관리 인스턴스도 손을 더 대지 않는다), 지도와 PDF가 맞으면 가져온다. 기동 줄 아래에 `note   <키> no figure map yet (<지도>) - the startup build runs its build command first` 한 줄을 찍는다(`doc_awaiting_map_line`). 명령이 끝나기 전이나 실패한 뒤에는 가져온 것이 없는 빈 문서(쪽 0개)다. 실패한 실행이 맞는 쌍을 남겼어도 거절하므로 그렇다. 빈 문서도 문서 목록·meta·빌드 상태·`pins.md` 에 답하고, 재빌드 요청이나 새 커밋(명령이 다시 밀린다)이나 재시작이 명령을 다시 돌린다. 등록은 [instances.md](instances.md) §그림 문서의 빌드 명령 (`DOC_BUILDS=`)의 `limn doc add … --build` 다.
- **한계.** 뷰어의 재빌드 단추는 LaTeX 문서에만 있다. 명령은 커밋이나 명령의 경로가 바뀔 때만 밀리므로, 커밋 없이 바뀐 입력(추적하지 않는 파일, 툴체인, 같은 경로의 명령 파일)이나 같은 커밋에서 실패한 명령은 재빌드 요청이나 다음 커밋까지 다시 돌지 않는다. `--no-build` 재시작은 마지막 빌드가 실패했을 때만 한 번 더 돌린다.

## Markdown 문서

`--doc` 의 경로가 `.md` 인 문서는 빌드하지도 가져오지도 않는다. 뷰어가 원문을 그리기 때문이다([viewer.md](viewer.md) §Markdown 화면). 텍스트 문서(`kind:"text"`, [viewer.md](viewer.md) §텍스트 화면)도 같다. 이 절의 규칙은 그 문서에 그대로 걸리고, 아래의 `.md` 는 그 텍스트 파일로 읽는다. 쪽 이미지·PDF 사본·빌드 이력·감시 스레드가 없다.

- 기동 빌드는 이 문서를 건너뛴다(`needs_build`). `--no-build` 와 무관하다. 그래서 기동 로그의 문서 줄에 `(build started)` 가 붙지 않고, 빌드 실패도 기록되지 않는다.
- `src_mtime` 은 그 `.md` 파일 자체의 mtime이다. 빌드하지 않는 문서는 그 파일 하나가 원고이기 때문이다. 같은 값을 `GET /api/source` 도 싣는다. 뷰어는 가벼운 meta 폴링(§자동 동기화 (가벼운 meta 폴링))의 `src_mtime` 이 마지막으로 그린 원문의 값과 다르면 원문을 다시 읽어 그린다. 바뀐 줄은 그 문서가 바뀌었다는 메시지와 함께 칠해진다([viewer.md](viewer.md) §새 소식). 그래서 에이전트가 `.md` 를 고치면 다음 폴링(5초) 안에 화면이 바뀐다.
- `stale_build` 는 늘 `false` 이고 `POST /api/rebuild?doc=<키>` 는 `400 view_only_no_rebuild` 다. 같은 폴더의 LaTeX 문서는 `.md` 를 원고 파일로 세지 않으므로(§원고 변화 감지) 그 문서의 `stale_build` 도 켜지지 않는다. 텍스트 문서도 대개 같지만, `.bib`·`.sty`·`.cls`·`.bst` 는 LaTeX 문서의 원고 파일이기도 하다. 그 파일을 텍스트 문서로 등록하고 고치면 같은 폴더 LaTeX 문서의 `stale_build` 가 켜지고 그 문서의 변경 보기에도 그 커밋이 나온다.
- 핀에는 `pdf_build` 가 없다. 원문이 바뀌면 줄은 다른 줄 핀처럼 anchor 재동기화로 맞춘다([domain.md](domain.md) §줄 번호 재동기화 (`anchor`)).

## 요청과 독립된 핀 유지

서버 시작의 문서 준비 뒤 유지 실행을 한 번 하고, 종료 이벤트로 대기를 즉시 깨우는 감시 스레드가 완료 후 60초마다 다시 실행한다. 그 사이에는 이름 붙인 상수 `CHECK_INTERVAL`(2초)마다 열린 문서의 핀이 가리키는 파일·문서 main 파일의 mtime_ns·size·inode만 검사한다. 핀 집합의 추가·변경을 발견하기 위한 `pins.jsonl` stat도 한다. 변화가 없으면 본문 읽기나 pass가 없다. 2초는 유휴 stat 비용을 작게 두면서 보통 몇 초 안에 위치를 저장하려는 값이다. pass 전에 원고 지문을 잡아 실행 도중 변경을 놓치지 않으며 실패하면 마지막 성공 기준으로 다음 검사에 재시도한다. 출처: [ADR-0028](../adr/0028-saved-pin-positions.md) 결정 1–4. 같은 실행의 유지 잠금은 겹친 호출을 건너뛰며, GET은 호출·예약하지 않는다. 핀 저장 잠금 아래 읽기·재동기화·Markdown 렌더·휴지통 만료/그림자 제거를 먼저 준비한다. 바이트가 같은 파일은 교체하지 않고 Markdown의 갱신 시각만 달라진 경우도 그대로 둔다. 원고를 읽지 못하면 빈 파일로 간주하지 않고 해당 상태 파일의 유지 묶음 전체를 건너뛰어 핀·Markdown·휴지통의 원본을 모두 보존한다. 같은 실패의 경고는 제한된 진단으로 한 번만 남기고 다음 주기에 재시도한다. GET은 재동기화 없이 저장된 레코드를 돌려주며, POST는 재동기화나 새 anchor를 위한 읽기가 실패하면 저장 전에 실패한다. 실제 빈 원고는 정상 읽기로 구별한다. 다른 준비 실패도 아무 파일도 바꾸지 않는다. 교체 중 실패하면 보관한 원본 inode로 되돌리고 다음 주기에 재시도한다. 프로세스 중단까지 여러 파일을 한꺼번에 커밋하는 보장은 아니며 다음 실행이 수렴시킨다.

GET은 저장된 위치·rev만 주고 HTTP `/pins.md`도 같은 레코드에서 렌더한다. GET 위치와 HTTP·디스크 `pins.md` 모두 원고 수정 뒤 검사 간격(2초) + 유지 실행 시간만큼 늦을 수 있다. 긴 실행·실패에는 더 늦는다. 뷰어는 이미 light meta의 `pins_rev`, 즉 `pins.jsonl` 변경 때만 핀을 다시 읽으므로 사람이 보는 변화는 작다. 출처: [ADR-0028](../adr/0028-saved-pin-positions.md) 결정 1–4. 유지 작업은 과거 요청 수·신원을 받지 않고 사람 파일을 갱신하지 않는다. 구현은 `pins/maintenance.py`와 `PinStore.maintain()`이다.

번역 짝을 선언한 인스턴스에서는 유지 실행이 핀 잠금을 잡기 **전에** 연결이 켜진 짝마다 맞춤을 지금 파일에 맞춰 둔다(`PinMaintenance.before_lock`, `PairService.refresh`). 그래서 원고가 바뀐 뒤의 유지 실행은 새 짝 자리로 `pins.md` 를 그린다. 잠금 안에서는 맞추지 않는다. `pins.md` 를 그리는 모든 길(핀 변경, 유지 실행, 전체 지우기, 기동, HTTP `/pins.md`)은 기억한 맞춤이 지금 파일에 대한 것인지 stat으로만 확인하고, 아니면 그 짝의 머리 줄에 `짝 자리: 다시 계산 중` 을 적고 짝 자리를 싣지 않는다([api.md](api.md) §번역 짝의 줄과 절). 원고가 바뀐 직후 유지 실행보다 먼저 끼어든 핀 변경의 `pins.md` 만 이 말을 싣고, 다음 유지 실행이 고친다. 맞춤이 실패해도 경고를 한 번 남기고 핀 파일의 유지는 그대로 한다.

같은 자리에서 원문이 앞선 문단 목록도 계산한다([domain.md](domain.md) §원문이 앞선 문단). 저장소와 `HEAD` 를 git으로 다시 읽고(참조 파일의 stat을 적은 뒤 `HEAD` 를 한 번 더 읽어 둘이 어긋나지 않게 한다), 맞춤·저장소·`HEAD` 커밋이 지난 계산 때와 같으면 계산하지 않는다. 바뀌었으면 다시 계산하되 계속 바뀌는 동안에는 짝마다 15초(`LAG_EVERY`)에 한 번을 넘지 않는다. 15초가 차기를 기다리는 계산이 있으면 파일이 다시 바뀌지 않아도 2초 검사가 그때 유지 실행을 한 번 돌린다(`PinMaintenance.due`, `PairService.lag_due`). `pins.md` 를 그리는 길은 맞춤과 같이 기억한 목록만 쓰고, 그 목록이 지금 맞춤과 참조 파일에 대한 것이 아니면 머리 줄에 `원문이 앞선 문단: 다시 계산 중` 을 적고 목록 절을 싣지 않는다. 목록 계산이 실패해도(예외) 경고를 한 번 남기고 핀 파일의 유지는 그대로 한다.

검사 대상에는 모든 짝의 두 메인 파일, 기억한 맞춤이 읽은 파일, TeX이 먼저 시도했지만 파일이 아니던 이름, 목록을 마지막으로 계산한 저장소의 참조 파일(`HEAD` 파일, 그것이 가리키는 가지 파일, `packed-refs`, reftable 의 `tables.list`)이 더해진다(`PairService.watched`). 그래서 핀이 없는 짝 문서의 절 파일만 고쳐도, 앞 이름에 파일이 새로 생겨도, 원고를 고치지 않고 커밋만 해도 다음 검사에서 유지 실행이 돈다. 연결 값(`pairs.json`)은 핀 저장소가 `pins.md` 와 함께 바꾸므로 검사하지 않는다. 손으로 고친 `pairs.json` 은 60초 주기 실행이 반영한다. 60초 주기 실행은 `HEAD` 도 다시 읽으므로, 검사 대상의 stat이 알아보지 못한 참조의 변화도 그때 반영된다. 맞춤은 git을 부르지 않고, git은 목록 계산만 부른다(§git 프로세스).
