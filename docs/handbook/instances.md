# 인스턴스 — 원고마다 Limn 하나

[`limn serve`](operations.md#실행-인자)는 서버 하나를 포그라운드에서 띄운다. 몇 주씩 다루는 원고는 **인스턴스**로 띄운다. 원고가 여럿이고 주소 하나로 모으려면 [홈](home.md)을 쓴다. 인스턴스는 systemd 사용자 유닛 `limn@<이름>` 하나다. 저장소가 다른 논문을 동시에 작업할 수 있도록 원고마다 포트·상태 폴더·journal을 따로 둔다. 설치된 `limn` 패키지는 모든 인스턴스가 함께 쓴다.

> **한눈에**
>
> - **원고 등록** — [새 원고 추가](#새-원고-추가) · [기본 문서 탭 확인](#기본-문서-탭-자동-탐지) · [여러 문서 지정](#여러-문서-docs)
> - **접근 관리** — [에이전트 토큰과 멤버 역할 설정](#접근-토큰과-멤버) · [뷰어에서 권한 관리](#뷰어에서-접근을-관리하기)
> - **운영과 복구** — [명령 목록](#명령) · [설정 키](#설정-키) · [업데이트와 되돌리기](#업데이트와-되돌리기) · [끄기·제거](#끄기제거)
> - **접속이 안 될 때** — [포트 확인](#포트) · [보안 규칙](#보안-규칙) · [문제 해결](../README.ko.md#문제-해결)

명령, 설정, 문서 탭, 포트, 접근 토큰과 유닛 동작을 바꿀 때 이 문서를 읽는다.

서버 프로세스 하나의 계약(실행 인자, `--doc` 규칙, Host·Origin 검사, 상태 파일 배치)은 [operations.md](operations.md)가 맡는다. 인스턴스 관리자의 공통 셸 환경·도구·명령 선택은 [`src/limn/administration/instances.sh`](../../src/limn/administration/instances.sh), 설치·되돌리기와 재시작은 [`instance_update.sh`](../../src/limn/administration/instance_update.sh), `doc` 명령과 `add`가 공유하는 문서 검사·자동 탐지는 [`instance_documents.sh`](../../src/limn/administration/instance_documents.sh), 추가·실행·시작·중지·제거는 [`instance_lifecycle.sh`](../../src/limn/administration/instance_lifecycle.sh), 목록·상태·주소·안내 조각은 [`instance_inspection.sh`](../../src/limn/administration/instance_inspection.sh), 설정이 `KIND=home`인 것은 [`instance_home.sh`](../../src/limn/administration/instance_home.sh)가 구현한다. `limn` 명령이 셸로 넘기는 부분은 [`src/limn/cli.py`](../../src/limn/cli.py)다. 토큰·멤버 명령과 토큰 파일 보호는 [`administration/`](../../src/limn/administration/tokens.py)이 맡는다.

| 무엇 | 어디 |
| --- | --- |
| 유닛 템플릿 | `limn add`·`limn start`가 패키지의 템플릿을 채워 `~/.config/systemd/user/limn@.service`에 쓴다(인스턴스 이름 = 논문 슬러그) |
| 인스턴스 설정 | `~/.config/limn/<이름>.env` (`LIMN_CONFIG_DIR`) |
| CLI | `limn` (`uv tool install`로 설치) |
| 앱 | 설치된 `limn` 패키지. 올리기와 되돌리기는 `limn update` |
| 상태(인스턴스별) | 설정의 `STATE_DIR`, 기본 `~/.local/share/limn/<이름>`. 핀, `build/`, `build.log`, `pins.md`가 여기 있다 |
| 테일넷 이름 기록(기기별) | `~/.config/limn/tailnet-host` — 설정 폴더. tailscale이 마지막으로 답한 이 기기의 테일넷 이름과 기기 이름(`uname -n`). 인스턴스 관리자가 tailscale에 물을 때마다 고쳐 쓰고, `limn run`이 tailscale이 답하지 않을 때 쓴다(아래 '문서 담당 선언' 절). `LIMN_SOURCE_DIR`에는 쓰지 않는다 |
| 에이전트 토큰 파일(인스턴스별) | `~/.config/limn/<이름>.token` — 설정 폴더, 권한 `0600`. 이 머신의 에이전트가 읽는다. `limn token create <이름> --save`가 쓰고, 저장소에는 두지 않는다(아래 '서버 머신의 에이전트: 토큰 파일' 절) |
| 연결한 홈의 토큰 파일(홈별) | `~/.config/limn/connections/<방식>_<호스트>_<포트>.token` — 폴더 `0700`, 파일 `0600`. 사용자 컴퓨터의 에이전트가 읽는다. `limn connect`가 쓰고 `limn connect --forget`이 지운다(아래 '홈에 연결하기' 절) |
| 로그(인스턴스별) | `journalctl --user -u limn@<이름>` · `<STATE_DIR>/build.log` |

## 명령

`limn`은 `serve`·`demo`·`doctor`·`wait`·`connect`·`mcp`·`skill`·`para`·`auto-update`·`version`·`migrate`와 접근 명령 `token`·`member`를 직접 처리하고, 나머지 명령은 인스턴스 관리자로 넘긴다. 인스턴스 이름은 `[a-z0-9-]+`이고 영문 소문자나 숫자로 시작해야 한다. `serve`는 예약어라 쓸 수 없다. `limn serve`의 상태 폴더 `<데이터 루트>/serve`와 겹치기 때문이다.

읽기만 하는 명령도 받지 않는 인자가 있으면 `unknown argument: <인자>`로 끝난다. `limn status a b`가 `a`만 보여 주고 성공한 것처럼 보이지 않게 하려는 것이다. 없는 명령은 `unknown command: <이름>`과 `limn --help`를 가리키는 한 줄로 2로 끝난다.

모든 명령과 하위 명령은 `-h`나 `--help`를 주면 사용법을 내고 0으로 끝난다. 이때는 아무것도 바꾸지 않고, bash·systemd·인스턴스가 없어도 된다. 글은 [`administration/command_help_parse.py`](../../src/limn/administration/command_help_parse.py)에 있다. 명령을 더할 때 이 글도 함께 더한다. [`test_command_help.py`](../../src/limn/administration/tests/test_command_help.py)가 실제 분기에서 명령 이름을 읽어 빠진 도움말과 아래 표에 없는 명령, README·스킬·Handbook이 적은 없는 명령과 옵션을 잡는다.

| 명령 | 하는 일 |
| --- | --- |
| `limn doctor [<폴더\|파일>]` | 그 폴더나 파일을 어떻게 열지 말한다(읽기 전용). 어떤 문서인지, 이미 열려 있는지, 무엇이 없는지, 다음에 칠 명령이 무엇인지 나온다. 아래 '열기 전 확인' 절 |
| `limn add <이름> --manuscript <dir> [...]` | 포트 배정, 설정 작성, 유닛 enable·start, `tailscale serve`, AGENTS.md 조각 출력까지 한 번에 한다. 옵션은 아래 '새 원고 추가' 절 |
| `limn start <이름> [--no-serve] [--ignore-claims]` | 설정이 이미 있는 인스턴스를 켠다(재부팅 뒤, 새 머신, 전환). 유닛이 꺼져 있는데 로컬 포트가 LISTEN 중이면 멈춘다. 다른 계정이 그 로컬 포트를 쓰면 유닛을 끄고 멈춘다(아래 '포트' 절). 다른 인스턴스가 맡은 문서가 있으면 유닛을 켜기 전에 멈춘다(아래 '문서 담당 선언' 절) |
| `limn stop <이름>` | 유닛만 끄고 비활성화한다. 설정·포트·serve 항목은 남는다 |
| `limn update [--ref <tag\|branch>] [--from <설치 원본>] [--dry-run] [--force] [--no-restart]` | `limn`을 다시 설치하고 켜져 있던 인스턴스를 재시작한다. 재시작이나 준비 확인이 실패한 인스턴스가 있으면 3으로 끝난다. 아래 '업데이트와 되돌리기' 절, `limn update --help` |
| `limn auto-update enable` · `disable` · `check` · `status` | 현재 계정의 자동 업데이트를 켜고 끈다. 설치 없이 후보를 확인하거나 예약과 최근 결과를 본다. |
| `limn auto-update allow-viewer <이름> <인증 방식> <로그인> […]` · `deny-viewer` | 설정 화면에서 업데이트를 승인할 소유자를 정하거나 모두 거둔다 |
| `limn list` (`ls`) | 인스턴스 표. 이름, 이름표, 로컬 포트, 테일넷 포트, 상태, 열린 핀 수, 문서 수, 원고 폴더를 보여 준다 |
| `limn status [<이름>]` | 상세 상태. 유닛 상태·enable 여부·PID, 로컬 주소 응답 코드, 테일넷 주소와 serve 항목(tailscale이 답하지 않거나 답을 읽을 수 없으면 `unknown`), 문서 목록, 상태 폴더와 열린 핀 수, 그 폴더에 탈이 있으면 무엇이 잘못됐고 무엇을 할지([operations.md](operations.md) §백업과 되살리기), 문서마다 어느 인스턴스가 맡는지(`claims`), 설정 파일, 로그 위치를 보여 준다 |
| `limn url [<이름>]` | 사람이 여는 주소. 테일넷에 여는 인스턴스는 테일넷 주소, 아니면(`AUTH=trusted-proxy`·`local`) 첫 공개 이름의 주소다. 둘 다 없으면 이 머신의 주소를 출력하고, 다른 기기에서는 열리지 않는다고 표준 오류에 적는다 |
| `limn snippet <이름>` | 그 논문 저장소의 AGENTS.md에 붙일 조각과, 저장소의 `.limn/claims.json`에 커밋할 이 인스턴스의 담당 항목을 출력한다(출력만). 테일넷에 열지 않고 공개 이름도 없는 인스턴스(`AUTH=local` 등)면 이 머신의 주소만 적고, 다른 기기에서는 열리지 않는다고 적는다 |
| `limn tailnet-setup` | 관리자가 `limn-tailnet`을 설치할 명령을 출력한다(출력만). 설치하면 허용한 그룹의 계정이 자기 서버를 테일넷에 연다. 아래 '운영자가 아닌 계정의 테일넷 공개' 절 |
| `limn doc list <이름>` | 문서 키·이름·경로 표. 지금 규칙에 어긋나 서버가 거부할 문서(예전 판이 적은 빈 이름 등)도 적힌 그대로 보여 준다. 빌드 명령이 있는 그림 문서는 경로 뒤에 `(build: <경로>)` 가 붙는다. 번역 짝은 짝마다 `pair <원문 키>=<번역문 키>` 한 줄이다 |
| `limn doc add <이름> --doc '<키>=<이름>:<경로>' [--build <경로>] [--doc …] [--restart] [--ignore-claims]` | 기존 인스턴스에 문서를 더한다. `--build` 는 바로 앞 `--doc` 그림 문서의 빌드 명령이고, 그 문서는 지도가 아직 없어도 된다. 더한 뒤의 문서 가운데 다른 인스턴스가 맡은 것이 있으면 설정을 쓰지 않고 멈춘다 |
| `limn doc remove` (`rm`) `<이름> <키> [--restart]` | `DOCS`에서 적힌 키가 `<키>`인 문서 하나를 뺀다. 그 문서의 빌드 명령도 `DOC_BUILDS` 에서 함께 뺀다. 그 문서가 든 번역 짝도 `PAIRS` 에서 빼고 그렇게 말한다. 마지막 문서는 뺄 수 없다. 남은 문서에 문제가 있어도(파일이 없는 경우 등) 빼고, 그 문제를 경고한다. 이때 `--restart` 는 재시작하지 않고 실패로 끝난다. 돌던 서버가 다시 서지 못하기 때문이다 |
| `limn doc build <이름> <키> <경로> [--restart] [--ignore-claims]` | 그림 문서 `<키>` 의 빌드 명령을 `DOC_BUILDS` 에 정한다(이미 있으면 바꾼다). 정한 뒤의 문서 가운데 다른 인스턴스가 맡은 것이 있으면 설정을 쓰지 않고 멈춘다. 아래 '그림 문서의 빌드 명령 (`DOC_BUILDS=`)' 절 |
| `limn doc build <이름> <키> --clear [--restart]` | 그 빌드 명령을 지운다 |
| `limn doc pair <이름> <원문 키> <번역문 키> [--restart]` | LaTeX 문서 둘을 번역 짝으로 `PAIRS` 에 더한다. 아래 '번역 짝 (`PAIRS=`)' 절 |
| `limn doc unpair <이름> <키> [--restart]` | 문서 `<키>` 가 든 번역 짝을 `PAIRS` 에서 뺀다(원문 쪽 키든 번역문 쪽 키든) |
| `limn doc suggest --manuscript <dir> [--stage auto\|initial\|revision]` | 자동 탐지될 `DOCS` 문자열만 출력한다(읽기 전용) |
| `limn remove` (`rm`) `<이름>` | 유닛 중지·비활성, serve 해제, 설정 삭제. 상태 폴더와 토큰 파일은 지우지 않는다 |
| `limn run <이름>` | 유닛 전용. 설정을 읽고 검증한 뒤 서버로 exec한다 |
| `limn token create`·`path`·`list`·`revoke <이름> …` | 에이전트 API 토큰을 만들고 보고 폐기한다. `create --save`는 토큰을 이 머신 에이전트의 토큰 파일에 쓴다. 아래 '접근: 토큰과 멤버' 절 |
| `limn member add`·`list`·`role`·`remove <이름> …` | `people.json`의 멤버와 역할을 고친다. 아래 '접근: 토큰과 멤버' 절 |
| `limn wait <이름>` · `limn wait --url <주소>` `[--quiet <분>] [--timeout <분>] [--json]` | 에이전트가 맡을 핀이 생기고 사람이 손을 멈출 때까지 기다린다. 아래 '핀 기다리기' 절 |
| `limn home <명령> …` | 여러 논문을 한 주소에서 여는 홈을 만들고 다룬다. 명령은 [home.md](home.md) §관리자 명령 |
| `limn connect <주소> --code <코드> [--device <이름>] [--mcp] [--skill all\|here\|none]` · `limn connect --list` · `limn connect --forget <주소>` | 이 컴퓨터의 에이전트를 홈에 연결하고, 연결한 홈을 보고, 연결을 지운다. 아래 '홈에 연결하기' 절 |
| `limn mcp` | 연결한 홈의 핀을 MCP 도구로 내주는 서버. 에이전트 프로그램이 표준 입출력으로 띄운다. 아래 '홈에 연결하기' 절 |
| `limn skill [references/<이름>.md]` | 에이전트 스킬을 출력한다. 연결한 홈 가운데 이 컴퓨터보다 새 판이 있으면 그 판의 글이고(§에이전트가 읽는 스킬), 아니면 설치한 판의 글이다. 인자가 없으면 `SKILL.md`, 그 글이 링크한 참조 파일의 경로를 주면 그 파일이다. `--install <폴더> [--force]`를 주면 설치한 판의 스킬 전체(`SKILL.md`와 `references/`)를 그 폴더에 쓴다. 쓰기 전에 모든 파일을 먼저 본다. Limn이 펴낸 적 있는 글이면 이전 판의 파일로 보고 바꾼다. 누가 고친 파일이 하나라도 있으면 `--force` 없이는 아무것도 쓰지 않고, 폴더·`references`·파일 가운데 하나라도 심볼릭 링크면 `--force`로도 쓰지 않고 알린다. 스킬에 없는 파일은 그대로 둔다. 저장소의 `AGENTS.md`나 에이전트 설정은 고치지 않는다. 흔히 쓰는 폴더의 스킬은 서버가 새 판으로 바꾼다(§설치한 스킬은 서버를 따라간다). 0.4.98·0.4.99의 `--lang en\|ko`는 받되 무시한다 |
| `limn para show`·`set`·`insert`·`delete`·`setup …` | HWP·Word 문서의 문단을 읽고 고친다([operations.md](operations.md) §문단 고치기) |
| `limn serve` · `limn demo` | 원고 하나나 예제를 터미널에서 연다([operations.md](operations.md) §실행 인자) |
| `limn migrate [--dry-run] [<이름> …]` | 예전 이름으로 설치한 인스턴스의 설정을 옮긴다. 옛 파일은 지우지 않는다 |
| `limn version` | 설치된 판을 출력한다 |

명령은 0으로 끝나면 된 것, 1이면 하지 못한 것(없는 인스턴스, 쓸 수 없는 폴더 등), 2면 명령줄을 잘못 쓴 것이다(모르는 인자나 하위 명령, 빠진 이름, 값이 없는 옵션). 이유는 stderr의 `limn: …` 줄에 나온다. 잘못된 인자를 1로 답하는 `limn update`([종료 코드](#종료-코드))와 78로 끝나는 `limn run`·`limn serve`의 담당 충돌처럼 따로 정한 명령은 그 절을 따른다.

## 설정 키

설정 파일은 `KEY=VALUE`를 한 줄씩 쓴다. systemd `EnvironmentFile` 형식의 부분집합이고, `limn`이 직접 읽는다.

서버를 띄우는 셸 쪽과 토큰·핀을 다루는 Python 쪽은 같은 규칙으로 읽는다. 줄은 LF에서 끝나고 그 앞의 CR 하나는 버린다. 값 끝의 공백과 값을 감싼 따옴표 한 겹을 벗기며, 공백은 ASCII 공백 문자만 뜻한다. 같은 키가 여러 번 나오면 마지막 값을 쓴다.

> **주의**
>
> 설정 파일은 **셸로 source하지 않는다.** 설정 한 줄이 코드가 되면 안 되기 때문이다. 그러니 값에 셸 문법을 쓰지 않는다. 따옴표, 역슬래시, `$`, 백틱, 줄을 끝내는 문자, UTF-8이 아닌 바이트는 `limn add`가 거부한다. 뒤의 둘은 서버도 이름에 받지 않는다([domain.md](domain.md) §파일 이름을 가리는 법).

설정 파일과 유닛은 옆에 새로 써서 디스크까지 내린 뒤 제자리로 옮긴다. 디스크가 가득 차거나 전원이 끊겨도 옛 파일이나 새 파일 가운데 하나가 온전히 남는다.

| 키 | 뜻 |
| --- | --- |
| `MANUSCRIPT` | 원고 폴더(LaTeX 소스 루트, 절대경로) |
| `MAIN` | 최상위 `.tex` 또는 `.typ` 파일 이름(원고 폴더 맨 위) |
| `PORT` / `TS_PORT` | 로컬 포트(`BIND`가 없으면 `127.0.0.1`)와 테일넷 `https` 포트. **실행 때 자동으로 고르지 않는다.** 알린 주소가 바뀌면 안 되기 때문이다. 앞에 0이 붙은 값(`02000`)은 십진수로 읽는다 |
| `STATE_DIR` | 상태 폴더. 다른 인스턴스와 겹치면 `limn add`가 거부한다. 비어 있으면 `<데이터 루트>/<이름>`을 쓴다 |
| `GIT_PULL` | `1`이면 재빌드마다 원고 체크아웃을 `--ff-only`로 당긴다 |
| `LABEL` / `ACCENT` | 뷰어 이름표와 강조색(`#rrggbb`) |
| `UI_LANG` | 뷰어 화면 언어의 인스턴스 기본값 `ko`·`en`. 비우면 브라우저 언어를 따른다. `limn run`이 `--ui-lang`으로 넘긴다 |
| `EXTRA_ARGS` | 그 밖의 서버 인자(공백으로 나눔). `limn add`의 기본값은 `--no-build`다. 산출물이 없으면 서버가 어차피 빌드한다. `limn add`·`doc add`·`doc build`·`start`에 `--ignore-claims`를 주면 여기에 `--ignore-claims`가 더해진다(아래 '문서 담당 선언' 절) |
| `DOCS` | 여러 문서(본문, 답변서, 보기 전용 PDF, Markdown 문서, 텍스트 문서 등)를 탭으로 전환한다. `MAIN`과 함께 쓰지 않는다. 아래 '여러 문서 (`DOCS=`)' 절 |
| `DOC_BUILDS` | `DOCS` 의 그림 문서마다 하나의 빌드 명령 `<키>=<경로>;…`. `DOCS` 없이 쓰지 않는다. `limn run`이 항목마다 `--doc-build`로 넘긴다. 아래 '그림 문서의 빌드 명령 (`DOC_BUILDS=`)' 절 |
| `PAIRS` | `DOCS` 의 LaTeX 문서 둘을 잇는 번역 짝 `<원문 키>=<번역문 키>;…`. `DOCS` 없이 쓰지 않는다. `limn run`이 항목마다 `--pair`로 넘긴다. 아래 '번역 짝 (`PAIRS=`)' 절 |

값에 공백이나 `#`이 있으면 `limn`이 큰따옴표로 감싸 쓴다. `#`을 주석으로 읽는 파서가 있기 때문이다.

### 접근 설정 키

접근 제어 키는 모두 선택이다. 없는 키는 서버 플래그를 하나도 더하지 않는다. 그래서 이 키가 없는 설정은 v0.1과 똑같이 돈다. 각 플래그의 뜻과 신원 방식별 동작은 [operations.md](operations.md) §접근 제어 인자가 정본이고, 토큰과 역할을 다루는 명령은 아래 '접근: 토큰과 멤버' 절에 있다.

| 키 | 서버 플래그 | 뜻 |
| --- | --- | --- |
| `AUTH` | `--auth` | 신원 방식. `tailscale`(없을 때 기본)·`local`·`trusted-proxy`. `limn add --auth <방식>`이 적는다 |
| `AGENT_LOOPBACK` | `0`이면 `--no-agent-loopback`, `1`이면 `--agent-loopback` | `0`이면 헤더 없는 loopback 요청을 거부한다. 에이전트는 토큰을 써야 한다. `1`은 `tailscale` 방식과 loopback `BIND`에서만 된다 |
| `TAILNET_AGENT` | `1`이면 `--tailnet-agent` | `1`이면 `tailscale serve`를 거쳐 온 헤더 없는 요청(태그 장치)도 0.2.0처럼 에이전트로 본다. 두지 않으면(0.2.1부터의 기본) 그런 요청은 `403`이고 원격 에이전트는 토큰을 쓴다. loopback 에이전트가 있어야 한다(`AGENT_LOOPBACK=0`, `AUTH=local`·`trusted-proxy`, loopback이 아닌 `BIND`와 함께 못 쓴다) |
| `BIND` | `--bind` | 들을 주소. 기본 `127.0.0.1`. loopback이 아니면 `AUTH=trusted-proxy`가 있어야 한다. `EXTRA_ARGS`에 `--i-know-this-is-insecure`가 있으면 예외다 |
| `PUBLIC_HOSTS` | `--public-host` | 인스턴스에 닿는 공개 이름 `이름[:포트]`을 쉼표로 잇는다. Host·Origin으로 받고 `pins.md`의 기준 주소로 쓴다 |
| `TRUSTED_PROXIES` | `--trusted-proxies` | `trusted-proxy` 방식이 신원 헤더를 믿는 IP·CIDR 목록(쉼표, 기본 `127.0.0.1,::1`) |
| `PROXY_USER_HEADER` / `PROXY_NAME_HEADER` / `PROXY_EMAIL_HEADER` | `--proxy-user-header` / `--proxy-name-header` / `--proxy-email-header` | `trusted-proxy` 방식의 헤더 이름. 기본은 차례로 `X-Forwarded-User`, `X-Forwarded-Preferred-Username`, 없음 |
| `MEMBERS_ONLY` | `1`이면 `--members-only` | `people.json`(또는 `--allow`)에 있는 사람만 들인다 |
| `LOCAL_USER` | `--local-user` | `AUTH=local`에서 소유자의 로그인(기본 `$USER`) |

`limn run`은 서버를 띄우기 전에 이 값들을 검사한다. 서버가 거부할 값이면 유닛이 같은 오류로 재시작을 되풀이하는 대신 분명한 오류로 멈춘다.

## 열기 전 확인 (`limn doctor`)

`limn doctor`는 원고를 처음 여는 사람과 그 일을 맡은 에이전트의 첫 명령이다. 폴더나 파일 하나를 받아(없으면 현재 폴더) 확인할 수 있는 것을 확인하고, 다음에 할 일을 그대로 칠 수 있는 명령으로 `Next`에 적는다.

읽기만 한다. 파일을 쓰지 않고, 서버를 띄우지 않고, 아무것도 설치하지 않는다. 토큰도 보내지 않는다. 그래서 토큰을 요구하는 서버가 손으로 띄운 것이면 그 문서가 열려 있는지 알아내지 못한다.

| 확인하는 것 | 방법 |
| --- | --- |
| 문서 | 폴더 맨 위에서 `\documentclass`가 있는 `.tex`, `.typ` 순으로 찾고, 없으면 하위 폴더에서 찾는다. 그래도 없으면 그림의 요소 지도, HWP·Word, PDF, Markdown 순이다. HWP·Word 파일과 이름이 같은 PDF는 그 파일을 내보낸 것으로 보고 넘기고, 이름이 다른 PDF는 함께 보인다. 문서를 여는 동안 Word와 LibreOffice가 옆에 두는 잠금 파일(`~$…`, `.~lock.…#`)은 세지 않고, 그 파일을 직접 주면 잠금 파일이라고 말하며 옆의 문서를 댄다. 후보가 여럿이면 `main`이라는 이름이 하나뿐일 때만 그것을 고르고 나머지도 함께 보인다. 아니면 목록을 보이고 사람이 고르게 한다. 절 파일을 주면 그 파일을 읽는 메인을 위쪽 폴더에서 찾는다 |
| 원고 폴더 | 메인의 폴더다. 원고가 `../`로 위 폴더의 파일을 읽으면 그 파일까지 담는 폴더로 넓힌다. 저장소 뿌리보다 위로는 넓히지 않는다. 홈 폴더와 그 위는 원고 폴더로 쓰지 않는다. 메인이 홈 폴더에 바로 있거나 홈 자체가 저장소여도 같다. 빌드마다 그 폴더를 복사하기 때문이다. 이때는 파일을 옮기라고 말한다 |
| 이름 | 서버나 `limn add`가 받지 않는 이름(점이나 `-`로 시작, `::`, 설정 파일에 쓸 수 없는 따옴표·`$`·`;`, 줄을 끝내는 문자, UTF-8이 아닌 바이트, LaTeX 메인의 백틱이나 너무 긴 이름)이면 명령을 내지 않고 바꾸라고 말한다 |
| 이미 열려 있는지 | 이 계정의 인스턴스 설정, 손으로 띄운 이 계정의 서버(루프백 18300–18399), 저장소의 `.limn/claims.json`을 본다. 하나라도 있으면 새 서버를 권하지 않는다. 핀이 둘로 갈라지기 때문이다. `.limn/claims.json`을 읽을 수 없으면 누가 맡았는지 알 수 없으므로 그 파일부터 고치라고 말한다 |
| 도구 | 그 문서 종류가 쓰는 것만 본다. TeX이 없거나 HWP·Word 문서를 그리는 도구가 하나라도 없고 Docker가 답하면 컨테이너로 여는 길을 알린다([build-sync.md](build-sync.md) §컨테이너의 TeX, §HWP·Word 문서). Poppler만 드는 문서도 같다. Docker가 이 계정을 거절하면 권한을 주는 길을 알린다. 서비스로 뜨는 서버는 이미지를 만들지 않으므로, 이미지가 없으면 `limn add` 앞에 할 명령을 함께 보인다. HWP·Word는 `limn para setup`, LaTeX은 `limn serve` 한 번이다 |
| 핀 폴더 | `limn serve`는 상태 폴더의 이름을 원고 폴더에서 만든다. 그래서 한 폴더의 두 문서를 차례로 띄우면 서로의 핀이 보인다. 그 폴더에 다른 문서의 핀만 있거나 다른 서버가 그 폴더를 쓰면, 명령에 `--state-dir`로 따로 쓸 폴더를 넣고 그 까닭을 적는다. 누구의 핀인지는 아래 '핀 폴더의 주인'대로 가린다. 원고 폴더의 이름이 바뀌었으면 옛 경로의 폴더를 넣는다([operations.md](operations.md) §원고를 옮길 때) |
| 핀과 접근 파일의 탈 | 그 문서의 인스턴스와 서버가 쓰는 상태 폴더, 없으면 명령이 쓸 폴더를 읽는다. 깨졌거나 사라진 핀, 쓸 수 없는 접근 파일, 충돌 사본, 틀린 듯한 시계가 있으면 `Pins` 에 할 일과 함께 적는다. 없으면 이 절을 내지 않는다. 종료 코드는 바뀌지 않는다. `limn status` 도 같은 판정을 쓴다([domain.md](domain.md) §저장소 안전성) |
| 들어올 사람 | 명령이 쓸 상태 폴더의 `people.json`과 `access.json`을 본다. `access.json`을 읽을 수 없으면 서버가 아무도 들이지 않으므로, 다른 기기로 여는 명령을 내지 않고 그 파일을 고쳐야 한다고 말한다 |
| 다른 기기 | `tailscale`이 연결됐는지, 이 기기가 사람의 계정으로 들어와 있는지(태그로 등록한 기기는 들일 계정이 없다), systemd 사용자 서비스가 있는지 본다 |
| 에이전트 | 이 계정에 스킬이 설치됐는지, 켜진 인스턴스의 토큰 파일이 있는지 본다 |

| 종료 코드 | 뜻 |
| --- | --- |
| 0 | 열려 있거나, `Next`의 명령을 치면 열린다 |
| 1 | 없는 것이 있거나 사람이 골라야 한다. 없는 경로를 준 때도 이것이다 |
| 2 | 인자가 틀렸다 |

- **폰으로 여는 명령은 자기 계정만 들어오게 한다.** `limn add`의 기본값은 테일넷에 있는 누구나 읽고 쓰는 것이다. 무엇을 여는지 생각하지 않고 붙여 넣는 명령이 그러면 안 되므로 `--members-only --allow <이 기기가 tailscale에 로그인한 계정>`을 붙이고, 다른 사람을 들이는 명령을 함께 보인다.
- **이름은 이 계정이 쓴 적 없는 것으로 정한다.** `limn remove`는 상태 폴더를 남긴다. 같은 이름을 다시 쓰면 옛 핀과 멤버가 돌아온다.
- **손으로 띄운 서버의 핀은 이어진다.** 그 문서의 핀이 이미 있으면 `limn add` 명령에 그 상태 폴더를 `--state-dir`로 넣는다. 서버가 자기 `--doc`으로 떠 있으면 같은 문서 키로 등록하고, 번역 짝이 있으면 `limn doc pair` 명령을 함께 보인다. 핀은 문서 키에 매이기 때문이다. 꺼진 서버가 `main`이 아닌 키로 핀을 남겼으면 명령에도 그 키를 넣는다. 그 폴더에 다른 키의 핀도 있으면 이 명령으로는 보이지 않는다고 말한다. 같은 `--doc`을 알아낼 수 없으면 명령을 지어내지 않고 처음 준 옵션을 쓰라고 말한다.
- **핀 폴더의 주인은 핀이 달린 파일로 가린다.** 상태 폴더에는 어느 문서를 띄웠는지가 적혀 있지 않다. 그래서 핀이 달린 파일을 이 문서가 읽는지, 원고 폴더의 다른 메인이 읽는지 본다. 이 문서만 읽는 파일의 핀이 하나라도 있으면 그 폴더를 쓴다. 두 문서가 함께 읽는 파일의 핀만 있어도 쓴다. 이 문서에도 보이는 글이고, 숨기면 잃어버린 것으로 보이기 때문이다. 다른 문서의 핀이 섞여 있거나 섞였을 수 있으면 그 문서의 이름을 적고, 모두 다른 문서의 것일 수 있으면 빈 폴더로 시작하는 방법도 적는다.
- **상태 폴더를 옮기면 그 안의 멤버도 따라온다.** `people.json`에 적힌 사람은 새 인스턴스에도 들어온다. 그래서 누가 들어오는지와 내보내는 명령을 함께 보인다. 접근 관리를 켠 폴더면 그 멤버 목록이 정한다고 말한다.
- **systemd가 없는 기기(macOS)** 에서는 `limn add` 대신 `limn serve`와 `tailscale serve`를 짝지어 보인다. 두 명령에는 지금 비어 있는 포트를 넣는다(로컬 18300–18399, 테일넷 18200–18299). 번호를 고정하면 그 포트에 먼저 떠 있던 다른 문서의 서버가 밖에 보일 수 있기 때문이다.

판정은 [`administration/doctor_rules.py`](../../src/limn/administration/doctor_rules.py), 확인은 [`doctor_scan_service.py`](../../src/limn/administration/doctor_scan_service.py)(파일)와 [`doctor_service.py`](../../src/limn/administration/doctor_service.py)(기기와 서버)와 [`doctor_state_service.py`](../../src/limn/administration/doctor_state_service.py)(이름과 핀 폴더), 글은 [`doctor_command_service.py`](../../src/limn/administration/doctor_command_service.py)에 있다. 명령이나 옵션의 형식을 바꾸면 이 글이 내는 명령도 함께 바꾼다. [`test_doctor_command.py`](../../src/limn/administration/tests/test_doctor_command.py)가 출력된 명령을 실제로 실행해 확인한다.

## 새 원고 추가

```bash
# 1. 추가 — 포트 배정·설정 작성·유닛 enable·start·tailscale serve·AGENTS.md 조각 출력
limn add paper2 --manuscript ~/papers/paper2 --git-pull --label Paper2
# 2. 출력된 조각을 그 논문 저장소의 AGENTS.md 에 붙인다(다시 보기: limn snippet paper2)
```

`--main`과 `--doc`을 생략하면 문서를 자동 탐지한다(다음 절). 표준 구조가 아니면 `limn serve`와 같은 탐지로 원고 폴더 맨 위에서 주석 밖에 `\documentclass`가 있는 `.tex` 하나를, 없으면 `.typ` 하나를 찾는다. 후보가 하나일 때만 등록한다([operations.md](operations.md) §실행 인자). 탐지 프로그램이 실패하면 설정 파일을 쓰기 전에 멈춘다. `--label`을 생략하면 원고 저장소 이름(`origin` URL 끝)을 쓴다.

`limn add`가 받는 옵션은 다음과 같다.

| 옵션 | 뜻 |
| --- | --- |
| `--manuscript <dir>` | 원고 폴더. 필수 |
| `--main <file>` | 최상위 `.tex`나 `.typ`. 원고 폴더 맨 위에 있어야 한다. 점 파일(`.draft.tex`, 접미사가 없는 `.py` 도 점 파일이다)이나 점으로 시작하는 폴더를 가리키는 링크는 거부한다(찾은 메인도 같다). 이미 그런 메인으로 등록한 인스턴스는 아래 '점 파일 메인을 쓰던 설정'을 본다. `--doc`과 함께 쓰지 않는다. HWP·Word, `.pdf`, `.md`, 그림 지도(`.limnmap.json`), 텍스트 문서의 확장자(`.py`·`.txt` 등. LaTeX 메인일 수 있는 `.bib`·`.sty`·`.cls`·`.bst`는 받는다)는 빌드하지 않고 거절하며 `--doc <키>=<이름>:<경로>` 꼴을 알린다. 이 문서들은 `--doc`으로 더한다 |
| `--doc <키>=<표시 이름>:<경로>` | 문서. 여러 번 준다. `--main`과 함께 쓰지 않는다 |
| `--stage auto\|initial\|revision` | 기본 문서 탭 자동 탐지에만 쓴다. `--doc`·`--main`과 함께 주면 거부한다 |
| `--port N` / `--ts-port N` | 로컬 포트와 테일넷 포트를 직접 준다. 하나만 주면 나머지는 짝 간격(`LIMN_LOCAL_OFFSET`, 기본 `100`)으로 계산한다 |
| `--git-pull` | 설정에 `GIT_PULL=1`을 쓴다 |
| `--label <이름표>` | 40자 이하. 생략하면 저장소 이름(40자를 넘으면 자른다), 그것도 없으면 인스턴스 이름 |
| `--accent <#rrggbb>` | 강조색 |
| `--ui-lang ko\|en` | 설정에 `UI_LANG`을 쓴다. 생략하면 브라우저 언어를 따른다 |
| `--state-dir <dir>` | 상태 폴더. 절대경로여야 한다 |
| `--extra "<서버 인자>"` | `EXTRA_ARGS`에 들어간다. 기본은 `--no-build` |
| `--no-serve` | `tailscale serve`를 걸지 않고 로컬에서만 띄운다 |
| `--auth tailscale`·`local`·`trusted-proxy` | 설정에 `AUTH`를 쓴다. `local`과 `trusted-proxy`는 `--no-serve`와 함께만 받는다(아래 '보안 규칙' 절) |
| `--no-start` | 설정만 쓰고 켜지 않는다. 나중에 `limn start <이름>`으로 켠다 |
| `--ignore-claims` | 다른 인스턴스가 맡은 문서도 큰 경고와 함께 띄운다. `EXTRA_ARGS`에 남는다(아래 '문서 담당 선언' 절) |

같은 이름의 설정이 이미 있으면 `limn add`는 멈춘다. 다시 켜려면 `limn start <이름>`을 쓰고, 새로 만들려면 먼저 `limn remove`한다. 동시에 도는 명령이 설정을 읽고 쓰는 사이에 겹치지 않도록 `add`, 설정을 고치는 `doc` 명령, `start --ignore-claims`, 설정을 지우는 `remove`가 `<설정 폴더>/.lock`에 잠금을 건다(`flock`이 있으면, 최대 30초 대기). 잠금이 없는 파일 시스템이면 경고하고 잠금 없이 이어 간다. 설정 파일은 옆에 새로 쓴 뒤 바꿔 넣으므로, 쓰다가 멈춰도 옛 설정이 그대로 남는다.

시작 뒤에는 `127.0.0.1:<PORT>`의 `/api/meta`가 HTTP 200을 돌려줄 때까지 기다린다. 첫 기동은 빌드를 기다리므로 최대 `LIMN_WAIT`초(기본 240)까지 걸린다. 인스턴스의 토큰 파일이 있으면 이 확인에 그 토큰을 붙인다. `401`이 오면 서버는 떠 있지만 이 확인을 받지 않는 것이다(`AGENT_LOOPBACK=0`인데 토큰 파일이 없거나 그 토큰이 폐기됨). 그때는 더 기다리지 않고 고칠 명령을 알려 준다. `limn status`·`list`·`update`·`doc … --restart`의 확인도 같다.

그다음 `tailscale serve`로 테일넷 주소를 연다. `tailscale serve`는 그 포트에 있던 항목을 덮어쓰므로, tailscale이 지금 무엇을 열고 있는지 답하지 않거나 그 답을 읽을 수 없으면 `limn`은 주소를 열지 않고 오류로 끝난다. 테일넷의 HTTPS 인증서가 꺼져 있으면 Tailscale이 인증서를 켜는 주소를 안내하고, 누가 켤 때까지 기다리기도 한다. 기다리지 않고 끝나면 `limn`은 주소를 열지 못했다는 오류로 끝난다. 이때도 서버는 떠 있으므로, 인증서를 켠 뒤 `limn start <이름>`을 실행하면 주소가 열린다. 주소가 이미 설정돼 있으면 `limn`은 그대로 두고, 인증서를 켤 때까지 그 주소로 접속하지 못할 수 있다고 경고한다.

설정을 다른 저장소(예: dotfiles)에서 관리한다면 `LIMN_SOURCE_DIR`로 그 폴더를 가리킨다. 그러면 `limn add`가 설정 원본을 거기에 쓰고 `~/.config/limn/`에 링크를 건다. 원본 쪽 변경은 그 저장소에서 커밋하라고 `limn`이 알려 준다.

### 화면 기본 언어

원고와 핀을 한국어로 쓰는 인스턴스는 `--ui-lang ko`로 만든다. 설정에는 `UI_LANG=ko`가 들어간다.

```bash
limn add paper2 --manuscript ~/papers/paper2 --ui-lang ko
```

이 값이 없으면 뷰어는 브라우저 언어를 따른다. 그래서 영어 로캘 휴대폰에서는 영어 화면이 뜨고, 사람마다 [더보기]의 언어에서 한국어를 한 번 골라야 한다. 고른 언어는 그 기기의 브라우저에 저장되고 인스턴스 기본값보다 늘 앞선다([viewer.md](viewer.md) §뷰어 규칙을 바꿀 때).

이미 있는 인스턴스는 설정 파일 `~/.config/limn/<이름>.env`에 `UI_LANG=ko` 줄을 넣고 `limn stop <이름> && limn start <이름>`으로 재시작한다. 값은 `ko`·`en`만 받는다. 다른 값이면 `limn run`이 서버를 띄우기 전에 멈춘다.

## 기본 문서 탭 자동 탐지

`--doc`과 `--main` 없이 추가할 때 원고 폴더가 표준 논문 저장소 구조면 탭을 자동으로 만든다.

| 탭 | 키 | 경로 | 포함 조건 |
| --- | --- | --- | --- |
| 본문 | `ms` | `manuscript/<최신 라운드>/<본문>.tex` | 구조가 맞으면 항상 |
| 답변서 | `rr` | `submission/review_response/review_response.tex` | revision 단계이고 파일이 있을 때 |
| 하이라이트 | `hl` | `submission/highlights/highlights.tex` | 파일이 있을 때 |
| 커버레터 | `cl` | `submission/cover_letter/cover_letter.tex` | 파일이 있을 때 |

본문은 다음 순서로 고른다.

1. 라운드는 `manuscript/` 아래에서 맨 앞 숫자가 가장 큰 폴더다(`1st`·`2nd`…). 숫자로 시작하지 않는 폴더는 무시한다.
2. 라운드 폴더에서도 `limn serve`와 같은 탐지로 후보를 찾는다. 주석 밖에 `\documentclass`가 있는 `.tex`가 하나면 그 파일이다.
3. 후보가 여럿이면 가장 최근에 커밋된 파일을 고른다. git 밖이거나 추적되지 않은 파일은 수정 시각으로 비교한다.
4. 시각까지 같으면 추측하지 않고 오류로 멈춘다. 그때는 `--doc`으로 직접 준다.

본문 항목은 빌드 루트를 `manuscript/`로 넓힌 `ms=본문:manuscript::<라운드>/<본문>.tex` 형식으로 기록된다. 라운드 폴더가 옆 라운드의 그림을 읽을 수 있게 하려는 것이다.

순서는 `ms` → `rr` → `hl` → `cl`로 고정이다. 단계는 `--stage auto|initial|revision`으로 정한다. 기본 `auto`는 `<원고 폴더>/reviews/`가 있으면 revision이다. 탭 이름은 위 표의 한국어 이름 그대로 설정에 저장된다. 이름을 바꾸려면 `DOCS`를 고친다.

```bash
limn doc suggest --manuscript ~/papers/paper2      # 읽기 전용 — 자동 탐지될 DOCS 미리 보기
limn add paper2 --manuscript ~/papers/paper2        # 같은 결과를 설정에 쓴다
```

## 여러 문서 (`DOCS=`)

> **예시**
>
> ```bash
> limn add paper2 --manuscript ~/papers/paper2 --label Paper2 \
>   --doc 'ms=본문:manuscript::2nd/main.tex' \
>   --doc 'rr=답변서:submission/review_response/review_response.tex' \
>   --doc 'sub=제출본 PDF:submission/submission_ready/manuscript.pdf'
>
> limn doc add paper2 --doc 'cl=커버레터:submission/cover_letter/cover_letter.tex' --restart
> limn doc add paper2 --doc 'fig=그림:figures::out/figures.limnmap.json' --restart
> limn doc add paper2 --doc 'nt=노트:notes/plan.md' --restart
> limn doc add paper2 --doc 'py=그림 코드:figures/plot_power.py' --restart
> limn doc list paper2
> limn doc remove paper2 cl
> ```

| 항목 | 규칙 |
| --- | --- |
| `--doc` 형식 | `<키>=<표시 이름>:<경로>`. 첫 `=` 앞이 키, 다음 `:`까지가 이름, 나머지가 경로 |
| 키 | `[a-z0-9-]{1,24}`, 중복 금지. 핀에 남으므로 한 번 정하면 바꾸지 않는다 |
| 이름 | 비어 있으면 안 되고 40자 이하 |
| 경로 | `--manuscript` 기준 상대(권장) 또는 절대. 반드시 `--manuscript` 안. `.tex`(LaTeX), `.typ`(Typst), `.hwp`·`.hwpx`·`.docx`(HWP·Word), `.pdf`(보기 전용), `.limnmap.json`(그림 문서), `.md`(Markdown 문서), 텍스트 확장자(텍스트 문서, 아래)만 받는다. 심볼릭 링크를 푼 경로(`::` 의 빌드 루트도)가 `--manuscript` 아래에서 점으로 시작하는 이름 아래이면 거부한다. 서버가 기동할 때 거부하는 것과 같은 규칙이다([operations.md](operations.md) §여러 문서 (`--doc`)) |
| `x/main.typ` 또는 `root::sub/main.typ` | Typst 원고. 빌드 루트는 각각 `x/`와 `root/`다. [전용 도구 설치](build-sync.md#typst-빌드)가 필요하다 |
| `x/report.hwp`, `x/paper.docx` | HWP·Word 문서. 핀은 문단 번호로 찍힌다. 그리는 도구가 없으면 `limn para setup`을 한 번 실행한다. 인스턴스는 이미지를 스스로 만들지 않는다([build-sync.md](build-sync.md) §HWP·Word 문서) |
| `x/main.tex` | LaTeX, 빌드 루트 `x/` |
| `root::sub/main.tex` | LaTeX, 빌드 루트 `root/`(복사 범위를 넓힌다), 메인 `root/sub/main.tex` |
| `x/file.pdf` | 보기 전용(재빌드 없음, 쪽·영역 핀) |
| `x/figures.limnmap.json` | 그림 문서. 지도가 가리키는 PDF를 가져온다(빌드 명령을 정하지 않으면 재빌드 없음, 아래 '그림 문서의 빌드 명령 (`DOC_BUILDS=`)' 절). 문서 폴더는 지도가 있는 `x/` |
| `root::sub/figures.limnmap.json` | 그림 문서. 문서 폴더는 `root/`, 지도는 `root/sub/figures.limnmap.json`. 지도 속 코드 경로(`src`·`impl`)가 `root/` 기준일 때 쓴다 |
| `x/notes.md` | Markdown 문서. 빌드가 없고 뷰어가 원문을 그린다. 핀은 쪽 없는 줄 핀이다. `::` 표기는 받지 않는다 |
| `x/plot.py`, `x/refs.bib`, `x/notes.txt` | 텍스트 문서. 빌드가 없고 뷰어가 원문 줄을 그대로 보인다. 핀은 쪽 없는 줄 핀이다. `::` 표기는 받지 않는다 |
| 개수 | 12개까지 |
| `MAIN`과의 관계 | 함께 쓰지 않는다. `add`와 `run`이 거부한다 |
| 설정 파일 형식 | `DOCS="<키1>=<이름1>:<경로1>;<키2>=…"`. `;`로 나누므로 이름과 경로에 `;` 는 쓸 수 없다. 이름에 공백이 있을 수 있어 따옴표로 싼다 |

텍스트 문서의 확장자는 닫힌 목록 48개다. 대소문자는 가리지 않는다(`Plot.PY` 도 텍스트 문서다).

> `.txt` `.text` `.rst` `.org` `.adoc` `.csv` `.tsv` · `.json` `.toml` `.yaml` `.yml` `.ini` `.cfg` `.xml` · `.py` `.pyi` `.r` `.jl` `.m` `.js` `.mjs` `.cjs` `.ts` `.tsx` `.jsx` `.css` `.scss` `.html` `.sh` `.bash` `.zsh` `.c` `.h` `.cc` `.cpp` `.hpp` `.java` `.kt` `.go` `.rs` `.swift` `.rb` `.lua` `.sql` · `.bib` `.sty` `.cls` `.bst`

목록은 더하기만 한다. 한 확장자의 종류는 한 번 정하면 바꾸지 않기 때문이다. 확장자가 없는 파일(`Makefile`, `LICENSE`), 따로 화면이 생길 수 있는 `.ipynb`, 흔히 비밀을 담는 `.env`·`.pem`·`.key` 는 받지 않는다. 그림 지도 접미사를 대소문자만 틀리게 쓴 이름(`Figures.LIMNMAP.JSON`)은 `.json` 이어도 거절한다. 그림을 뜻한 설정이 조용히 텍스트 문서가 되지 않게 하려는 것이다. `limn` 명령과 서버는 같은 목록을 따로 들고, [`test_text_suffixes.py`](../../tests/architecture/test_text_suffixes.py)가 두 목록이 같은지 본다([ADR-0029](../adr/0029-text-documents.md) D2).

그림 문서는 지도 파일이 있어야 등록된다. 없으면 `limn add`·`limn doc add`와 서버 기동이 거절한다. 보기 전용 PDF가 없을 때와 같다. 빌드 명령과 함께 더한 그림 문서만 예외다(아래 '그림 문서의 빌드 명령 (`DOC_BUILDS=`)' 절). 지도가 가리키는 PDF는 등록 때 보지 않는다. 확장자는 소문자 `.limnmap.json` 그대로여야 한다. 지도 형식은 [api.md](api.md) §그림 요소 지도 (`limn-figure-map/1`), 가져오기는 [build-sync.md](build-sync.md) §그림 문서에 있다.

`limn`은 설정에 쓰기 전에 이 규칙을 먼저 검사한다. 서버도 기동 때 다시 검사하지만, 앞에서 걸러 두면 systemd 재시작 반복 대신 `limn add`나 `limn doc add` 시점에 분명한 오류가 난다.

단일 문서(`MAIN`) 인스턴스에 `limn doc add`를 하면 본문이 첫 항목 `main=본문:<MAIN>`으로 옮겨지고 설정이 `DOCS`로 바뀐다. 키 `main`은 옛 상태 배치를 그대로 쓰므로 빌드 이력과 옛 핀이 이어진다. 서버 쪽 계약은 [operations.md](operations.md) §여러 문서 (`--doc`)에 있다.

문서의 판정 낱말은 설정 키가 아니라 그 문서 옆의 파일 `<이름>.limnverdicts.json` 이다(`x/main.tex` → `x/main.limnverdicts.json`). 그 원고 저장소가 커밋하고, `limn` 명령은 이 파일을 읽거나 쓰지 않는다. 규칙은 [operations.md](operations.md) §여러 문서 (`--doc`)와 [api.md](api.md) §판정 낱말 파일 (`limn-verdicts/1`)에 있다.

`limn doc add`·`limn doc remove`·`limn doc build`·`limn doc pair`·`limn doc unpair`는 `--restart`를 주면 유닛을 재시작하고 HTTP 200을 기다린다. 유닛이 실패하면 `limn start`처럼 실패로 끝난다. 주지 않으면 재시작 방법(`limn stop <이름> && limn start <이름>` 또는 `--restart`)만 알려 준다.

### 그림 문서의 빌드 명령 (`DOC_BUILDS=`)

렌더한 PDF와 지도를 커밋하지 않는 그림 저장소는 머지만으로는 화면이 바뀌지 않는다. 인스턴스 소유자는 그런 그림 문서에 빌드 명령 하나를 정해, 서버가 기동 때·새 커밋이 체크아웃에 들어온 뒤·재빌드 요청 때 그 명령을 돌리고 결과를 가져오게 할 수 있다. 명령이 무엇을 받고 언제 도는지는 [build-sync.md](build-sync.md) §그림 문서의 빌드 명령, 결정은 [ADR-0059](../adr/0059-figure-document-builds.md)다.

> **예시**
>
> ```bash
> # 렌더 결과를 커밋하지 않는 저장소의 새 클론: figures/out/ 이 아직 없다
> limn doc add paper2 --doc 'fig=그림:figures::out/figures.limnmap.json' --build figures/tools/render.sh --restart
> limn doc list paper2          # fig … (build: figures/tools/render.sh)
> limn doc build paper2 fig figures/tools/render2.sh --restart   # 명령 바꾸기
> limn doc build paper2 fig --clear --restart                    # 지도가 생긴 뒤에만
> ```

| 항목 | 규칙 |
| --- | --- |
| 설정 파일 형식 | `DOC_BUILDS="<키1>=<경로1>;<키2>=…"`. 키는 `DOCS` 의 그림 문서(`.limnmap.json`)이고 한 번만 온다. 경로에 `;` 는 쓸 수 없다 |
| 경로 | `MANUSCRIPT` 기준 상대 경로. 심볼릭 링크를 푼 대상이 `MANUSCRIPT` 안의 실행 가능한 일반 파일이어야 한다. 점으로 시작하는 이름 아래나 상태 폴더 안이면 거부한다. 서버가 기동할 때 거부하는 것과 같은 규칙이다 |
| 검사 시점 | `limn doc build` 가 설정에 쓰기 전에, `limn run` 이 서버를 띄우기 전에 검사한다. 서버는 기동 때와 명령을 돌리기 직전에 다시 검사한다 |
| 바꾼 뒤 | `limn doc build … --restart` 로 명령의 경로를 바꾸면 같은 커밋이어도 재시작(기본 `--no-build`)이 새 명령을 한 번 돌린다. 서버는 마지막 실행의 커밋과 경로를 함께 적어 두고 둘 중 하나가 다르면 명령을 다시 돌리기 때문이다. 같은 경로의 파일 내용만 고친 것은 그 변경을 커밋해야 다시 돈다 |
| 설정 쓰기 | `limn doc add`·`limn doc remove`·`limn doc build` 가 설정을 다시 쓸 때 `DOC_BUILDS` 를 지키고, `limn doc remove` 는 뺀 문서의 항목을 함께 뺀다 |
| 함께 더하기 | `limn doc add … --doc '<키>=…' --build <경로>` 는 문서와 그 명령을 한 번에 쓴다. `--build` 는 바로 앞 `--doc` 에 붙고 문서마다 하나다. 명령은 위 경로 규칙으로 먼저 검사하고, 어긋나면 아무것도 쓰지 않는다 |
| 지도 없는 문서 | 명령이 있는 그림 문서는 지도가 아직 없어도 받는다(`limn doc add --build`, `limn run`, 서버 기동). 그 자리에 아무것도 없고 문서 폴더(`ROOT::지도` 의 `ROOT`, 아니면 지도 폴더)가 있어야 한다. 명령 없이 더하는 `limn doc add` 와 `limn add` 는 지금처럼 지도가 있어야 한다. 이미 등록한 문서의 `limn doc build` 는 지도를 보지 않고, 지도가 아직 없는 문서의 `--clear` 는 거절한다. 명령 없이는 서버가 뜨지 않기 때문이다 |
| `MAIN` 인스턴스 | 빌드 명령은 `DOCS` 의 그림 문서에만 정한다. `DOCS` 없이 `DOC_BUILDS` 가 있으면 `limn run` 이 거부한다 |

빌드 명령은 서버 계정으로 원고 체크아웃에서 격리 없이 돈다. 원고 저장소에 푸시할 수 있는 사람은 그 파일을 바꿔 서버에서 코드를 돌릴 수 있으므로, LaTeX 빌드와 같은 신뢰 가정이다([build-sync.md](build-sync.md) §신뢰 가정 — 원고 저장소는 믿는 코드다). 명령은 추적하지 않는 파일에만 써야 한다. 추적하는 파일을 고치면 체크아웃이 더러워져 `GIT_PULL` 이 멈춘다. 출력의 마지막 줄은 빌드 이력에 남고 `GET /api/build?log=1` 로 읽히므로 비밀을 출력하지 않는다. 출력을 커밋하지 않는 저장소를 새로 클론했으면 `--build` 와 함께 문서를 더하고 띄운다. 서버의 기동 빌드가 명령을 먼저 돌려 지도와 PDF를 만들고 가져오며, 기동 로그의 `note` 줄이 그것을 알린다. `--no-build` 인스턴스(`limn add` 의 기본 `EXTRA_ARGS`)도 같다. `--no-build` 는 쪽이 있고 마지막 빌드가 성공했고 명령이 지금 커밋으로 이미 돈 문서에서만 명령을 건너뛴다. 가져온 것이 없거나, 마지막 빌드가 실패했거나, 서버가 내려가 있던 사이 당긴 커밋이 있으면 기동 때 돌린다([build-sync.md](build-sync.md) §그림 문서의 빌드 명령). 명령이 실패한 문서는 빈 문서로 뜨고, 재빌드 요청(`POST /api/rebuild?doc=<키>`)이나 다음 새 커밋이 명령을 다시 돌린다. 실패한 명령이 남긴 출력은 화면에 올리지 않는다.

### 번역 짝 (`PAIRS=`)

한 원고를 한 언어로 쓰고 다른 언어로 옮기는 저자는 두 원고를 `DOCS` 의 LaTeX 문서 둘로 띄우고 번역 짝으로 선언한다. 짝은 설정이고 실행 중에 바꾸지 않는다. 짝마다 켜고 끄는 연결은 설정이 아니라 상태 폴더의 `pairs.json` 에 있다([api.md](api.md) §번역 짝 문서). 짝을 바꾸려면 재시작하고, 연결은 재시작 없이 바꾸기 위해서다.

> **예시**
>
> ```bash
> limn doc pair paper2 ms en --restart   # ms(원문) → en(번역문)
> limn doc list paper2                   # … pair       ms=en
> limn doc unpair paper2 en --restart    # 어느 쪽 키로도 푼다
> ```

| 항목 | 규칙 |
| --- | --- |
| 설정 파일 형식 | `PAIRS="<원문 키1>=<번역문 키1>;<원문 키2>=…"`. 원문 키를 먼저 쓴다 |
| 검사 | 두 키가 `DOCS` 에 있고, 서로 다르고, 둘 다 원고에서 빌드하는 LaTeX 문서(`.tex`)이고, 한 문서는 짝 하나에만 든다. `.md`·`.pdf`·`.limnmap.json`·텍스트 문서는 짝이 될 수 없다 |
| 검사 시점 | `limn doc pair` 가 설정에 쓰기 전에, `limn run` 이 서버를 띄우기 전에 검사하고, 서버가 기동 때 다시 검사한다. 어긋나면 명령은 설정을 바이트까지 그대로 두고, 서버는 시작을 거절한다 |
| 설정 쓰기 | `limn doc add`·`remove`·`build`·`pair`·`unpair` 와 `limn start --ignore-claims` 가 설정을 다시 쓸 때 `PAIRS` 를 `DOC_BUILDS` 바로 뒤에 지킨다. `limn doc remove` 는 뺀 문서가 든 짝을 함께 빼고 `pair <짝> removed too` 로 알린다 |
| `MAIN` 인스턴스 | 짝은 `DOCS` 의 문서에만 정한다. `DOCS` 없이 `PAIRS` 가 있으면 `limn run` 이 거부한다 |
| 탭 이름 | 짝과 무관하다. `DOCS` 의 이름이 그대로 보인다 |

선언한 짝의 연결은 켜진 채로 시작한다. 짝을 선언했다는 것이 두 원고를 잇겠다는 뜻이기 때문이다. 연결이 켜지면 `pins.md` 와 핀 API가 위치를 잃지 않고 글 줄에 놓인 열린 줄 핀마다 다른 언어판의 짝 자리를 알리고(서버가 두 원고를 읽고 맞출 수 있을 때), 뜻이 바뀌는 수정을 두 원고에 함께 반영하라고 안내한다([api.md](api.md) §번역 짝 문서, [domain.md](domain.md) §번역 짝). 원고 폴더가 git 작업 트리 안에 있으면 원문이 번역문보다 앞서 바뀐 문단도 `pins.md` 에 모인다([domain.md](domain.md) §원문이 앞선 문단). 그 계산이 부르는 git은 서버를 띄운 계정의 `PATH` 에서 찾는다.

## 동시 실행

인스턴스마다 포트, 상태 폴더, 빌드 폴더(`<STATE_DIR>/build`), journal이 따로다. 서버는 원고를 `<STATE_DIR>/build`로 복사해 거기서 빌드한다. 그래서 동시에 재빌드해도 서로 건드리지 않는다.

두 인스턴스가 같은 원고 폴더를 보면 `limn add`가 경고한다. 빌드는 따로 돌지만 `--git-pull`이 겹치기 때문이다. 이 경고는 같은 설정 폴더 안에서만 보인다. 계정·체크아웃·기기가 달라도 한 문서를 한 인스턴스만 띄우게 하려면 저장소에 문서 담당을 선언한다(다음 절).

## 문서 담당 선언 (`.limn/claims.json`)

한 문서는 인스턴스 하나가 띄운다. 핀이 둘로 갈라지지 않게 하려는 것이다. 어느 인스턴스가 어느 문서를 맡는지는 원고 저장소가 선언한다. 결정은 [ADR-0058](../adr/0058-document-claims.md), 파일 형식은 [api.md](api.md) §문서 담당 선언 (`limn-claims/1`)에 있다.

- **자리.** 원고 저장소 뿌리의 `.limn/claims.json`. 저장소 뿌리는 문서마다, 문서 파일(링크를 푼 것)의 폴더에서 위로 올라가 처음 만나는 `.git`(`HEAD`가 있는 폴더, 또는 `gitdir:`로 시작하는 파일)의 폴더다. 권한이 없어 안을 볼 수 없는 `.git` 폴더와 파일도 저장소로 본다. 그래서 submodule 안의 문서는 원고 폴더가 상위 저장소여도 submodule의 선언을 따르고, 상위 저장소의 선언 파일은 그 문서를 맡지 못한다. git을 부르지 않는다. 다른 계정의 체크아웃에서 git은 소유자 검사로 저장소를 거절하는데, 바로 그 경우를 막으려는 것이기 때문이다. 저장소가 아니거나 파일이 없으면 선언이 없고, 모든 명령이 전과 같다. 선언의 경로와 문서의 이름은 한글·악센트를 합쳐 썼는지 풀어 썼는지를 가리지 않는다([domain.md](domain.md) §파일 이름을 가리는 법).
- **문서.** 그 문서를 담은 저장소의 뿌리 기준 상대 경로로 가린다. LaTeX는 메인 `.tex`(`root::main`이면 root에 main을 이은 파일), 그림은 `.limnmap.json`, PDF·Markdown·텍스트는 그 파일이다. 빌드 명령이 있어 지도가 아직 없이 뜨는 그림 문서(새 클론)도 그 지도의 경로로 가린다. 링크는 풀고 비교한다.
- **이 인스턴스.** 주소로 가린다. 인스턴스가 실제로 닿는 주소다. 테일넷에 공개되는 인스턴스(`AUTH`가 비었거나 `tailscale`이어서 `limn`이 `tailscale serve`로 여는 인스턴스)는 `limn url <이름>`의 테일넷 주소이고, 자기 프록시 뒤의 인스턴스(`AUTH=trusted-proxy`)에는 테일넷 주소가 없다. 여기에 설정이 서버에 넘기는 `--public-host`(`PUBLIC_HOSTS` 키와 `EXTRA_ARGS` 안의 `--public-host`)의 `https` 출처가 더해진다. `EXTRA_ARGS`의 `--instance-url`은 테일넷 주소 대신 쓴다. 출처(scheme·host·port)만 비교하고 경로는 보지 않는다. 경로가 `/p/<id>/`인 홈의 주소만 경로까지 비교한다([home.md](home.md) §한 원고는 한 곳에서).
- **띄울 문서.** 인스턴스 관리자는 `limn run`이 서버에 넘기는 인자 전체(`MANUSCRIPT`, `DOCS`나 `MAIN`, `DOC_BUILDS` 의 `--doc-build`, 접근 키, `EXTRA_ARGS`)를 서버의 인자 파서와 문서 선택 규칙으로 읽는다. 그래서 `EXTRA_ARGS`의 `--doc`·`--public-host`도 서버가 보는 대로 본다. 서버가 거절할 인자이면 띄울 문서가 없으므로 선언도 막지 않는다. `limn status`는 그 이유를 `claims` 줄에 보인다.
- **막는 자리.** `limn add`(포트를 고른 뒤, 설정을 쓰기 전), `limn doc add`(더한 뒤의 문서 전부, 설정을 쓰기 전. `--build` 로 지도 없이 더하는 그림 문서도), `limn doc build`(명령을 정할 때. 정한 뒤의 문서 전부, 설정을 쓰기 전. `--clear` 는 새로 띄울 문서가 없어 보지 않는다), `limn start`(유닛을 켜기 전), 서버 기동. 다른 주소가 맡은 문서가 하나라도 있으면 멈추고, 그 주소·라벨과 할 일(그 인스턴스에 핀을 꽂거나 그 기기에서 `limn doc add`, 닿지 않으면 소유자에게 묻기, 담당을 옮기려면 PR로 `.limn/claims.json` 고치기)을 알린다. 이 기기의 다른 인스턴스가 맡았으면 그 인스턴스 이름을 대고 `limn start <그 이름>`을 권한다.
- **우회.** `--ignore-claims`. 막을 문서를 큰 경고로 알리고 계속한다. 서버도 재시작 때 같은 판단을 해야 하므로 설정의 `EXTRA_ARGS`에 `--ignore-claims`를 남긴다. 되돌리려면 설정에서 지우고 다시 시작한다.
- **못 쓰는 선언 파일.** 형식이 틀렸거나, 64 KiB를 넘거나, 링크이거나 읽을 수 없으면 `limn add`·`doc add`·`start`는 이유를 대고 멈춘다(고치거나 `--ignore-claims`). 명령을 정하는 `limn doc build` 도 같다. 서버는 크게 경고하고 그 파일이 아무것도 맡지 않은 것처럼 뜬다. 오타 하나가 담당 인스턴스 자신을 내리지 않게 하려는 것이다. 그래서 선언이 깨진 동안 `systemctl --user restart limn@<이름>`으로 직접 켠 유닛은 막히지 않는다.
- **이 계정의 홈.** `limn add`와 `limn start`는 이 계정의 홈에 이미 논문으로 있는 폴더도 거절하고 그 논문을 알린다. 같은 폴더의 다른 원고면 `--ignore-claims`를 준다.
- **보는 때.** 시작할 때와 `limn doc add`에서만 본다. 돌고 있는 인스턴스는 선언이 바뀌어도 그대로다.

담당을 처음 선언할 때는 담당 인스턴스에서 `limn snippet <이름>`을 돌려 나온 항목(파일이 없으면 파일 전체)을 저장소에 커밋한다. 문서를 담은 저장소가 여럿이면 저장소마다 항목이 나온다. 항목의 주소는 테일넷에 공개되는 인스턴스면 테일넷 주소이고, 아니면(자기 프록시 뒤의 인스턴스, 또는 테일넷 이름을 모르는 인스턴스) 첫 공개 이름(`PUBLIC_HOSTS`나 `EXTRA_ARGS`의 `--public-host`)이다. 서버가 자기 주소로 보는 것과 같은 규칙이다. 선언 파일에 이 인스턴스의 다른 주소로 된 항목이 이미 있으면 그 항목에 더하라고 하고, 주소도 그 항목의 것이다. 같은 출력의 AGENTS.md 조각(뷰어 주소, 다른 기기의 `pins.md` 명령)도 이 주소를 쓴다. 주소가 하나도 없을 때만 `https://<device>.<tailnet>.ts.net:<TS_PORT>/` 자리표시를 쓴다. 둘 다 없으면 주소가 생긴 뒤 다시 돌리라고 한다. `limn add`도 저장소 안이면 커밋하라고 한 줄 알린다. `limn status <이름>`의 `claims` 줄은 문서마다 `claimed by this instance`·`claimed by <주소> (<라벨>)`·`unclaimed`를 보인다.

`limn run`은 테일넷에 공개되는 인스턴스이고 테일넷 이름을 알면 이 인스턴스의 테일넷 주소를 `LIMN_INSTANCE_URL`로 서버에 넘긴다. 플래그가 아니라 환경 변수라서 같은 설정은 같은 argv를 낸다. tailscale이 아직 답하지 않는 부팅에서는 기록된 테일넷 이름으로 주소를 정한다. 인스턴스 관리자는 tailscale에 테일넷 이름을 물을 때마다 그 답을 설정 폴더의 `tailnet-host`에 이 기기 이름(`uname -n`)과 함께 적고, 바뀌면 고쳐 쓴다. 기록으로 정했으면 기동 로그에 `instance    <주소> - tailscale does not answer, so from the tailnet name recorded in <파일>`이 남는다. 다른 기기에서 적힌 기록(설정 폴더를 옮겨 온 경우)과 호스트 이름이 아닌 값은 쓰지 않는다. 기록을 `LIMN_SOURCE_DIR`에 두지 않는 것도 다른 기기의 이름으로 그 기기의 담당을 가져가지 않게 하려는 것이다. tailscale도 기록도 없으면 이 값이 없고, 담당 인스턴스도 선언된 문서를 거절한다. 테일넷 주소를 아직 모르는 서버는 공개 이름이 있어도 상태 1로 끝나므로 systemd가 3초마다 다시 시작하고, 테일넷 이름이 보이면 선다. tailscale에 묻는 일은 어느 명령에서나 3초를 넘기지 않는다. 그리고 띄울 문서의 저장소에 선언 파일이 하나도 없으면 `limn run`·`add`·`doc add`·`start`·`status`는 tailscale에 묻지 않는다(`limn run`은 이 값을 지운다). 선언이 없는 인스턴스는 부팅 때도, 명령에서도 tailscale을 기다리지 않는다. 커밋할 항목을 내는 `limn snippet`과 `limn add`의 커밋 안내 한 줄만은 선언 파일이 없어도 주소를 묻는다.

**담당이 다른 인스턴스로 옮겨 간 뒤.** 자기가 닿는 주소를 모두 아는 서버(테일넷에 공개되는 인스턴스는 테일넷 주소까지)가 다른 주소가 맡은 문서 때문에 거절되면 상태 78(`EX_CONFIG`)로 끝난다. 테일넷 주소를 모르는 동안에는 선언이 바로 그 주소를 가리킬 수 있으므로 상태 1이다. 유닛 템플릿의 `RestartPreventExitStatus=78` 때문에 systemd는 다시 시작하지 않고 유닛을 실패 상태로 둔다. 선언은 저장소의 설정이라 다시 시작해도 같은 거절이 나오기 때문이다. 운영자는 `systemctl --user status limn@<이름>`에서 `failed`와 `status=78`, 그 아래 로그의 거절 메시지(맡은 주소와 할 일)를 본다. 전체 로그는 `journalctl --user -u limn@<이름>`이다. 이 기기에서 그 문서를 그만 띄울 것이면 `limn remove <이름>`, 이 인스턴스가 계속 맡을 것이면 PR로 `.limn/claims.json`의 담당을 되돌린 뒤 `limn start <이름>`으로 켠다. 유닛 파일은 패키지 템플릿을 채운 사본이므로 이미 있던 유닛은 다음 `limn update`나 `limn start`가 템플릿을 다시 채울 때 이 줄을 얻는다(아래 '유닛 템플릿' 절). 그때까지는 전처럼 3초마다 다시 시작한다. 테일넷 이름이 바뀐 직후 tailscale보다 먼저 뜬 부팅도 옛 이름의 기록으로 견주어 상태 78로 멈출 수 있다. tailscale이 답한 뒤 `limn start <이름>`으로 켠다. 인스턴스 관리자의 상시 유닛은 systemd 사용자 유닛뿐이다(macOS의 launchd 경로는 없다). systemd 밖에서 서버를 돌보는 감독 프로그램도 상태 78이면 다시 시작하지 않아야 한다.

## 유닛 템플릿

유닛 파일은 패키지 안 템플릿 [`src/limn/administration/systemd/limn@.service`](../../src/limn/administration/systemd/limn@.service)를 채워 만든다. `limn add`, `limn start`, `limn update`가 `~/.config/systemd/user/limn@.service`(`LIMN_USER_UNIT_DIR`)에 쓴다. 심링크가 아니라 사본이다. uv가 도구를 다시 설치하면 패키지 경로가 바뀔 수 있기 때문이다. 파일을 쓴 뒤 systemd가 새 유닛을 읽지 못하면(`daemon-reload` 실패) 직접 돌릴 `systemctl --user daemon-reload`를 경고로 알린다. 파일이 이미 맞으면 다음 명령은 다시 읽게 하지 않기 때문이다.

채우는 자리는 셋이다.

| 자리 | 채우는 값 |
| --- | --- |
| `@LIMN_BIN@` | 지금 실행 중인 `limn` 실행 파일. uv의 bin 폴더(`~/.local/bin/limn`) 경로를 심링크 해석 없이 쓴다. 업그레이드 뒤에도 살아남는 경로라서다 |
| `@LIMN_CONFIG_DIR@` | 설정 폴더 |
| `@LIMN_PATH@` | 유닛 안의 `PATH`. 처음 쓰는 유닛은 그 셸에서 찾은 `pdflatex`의 폴더를 맨 앞에 두고 `/usr/local/bin:/usr/bin:/bin`을 붙인다. 이미 limn이 쓴 유닛이 있으면 아래 규칙으로 그 `PATH`를 지킨다. `LIMN_UNIT_PATH`로 바꾼다 |

값은 systemd가 원래 경로로 읽도록 바꿔 적는다. `%`는 `%%`로 쓴다. `Environment=`에서는 공백, 따옴표, 역슬래시가 있는 값을 큰따옴표로 감싸고 그 안의 큰따옴표와 역슬래시 앞에 역슬래시를 붙인다. `ConditionPathExists=`는 따옴표를 해석하지 않으므로 그대로 쓴다. systemd는 경로에 따옴표나 역슬래시가 있는 프로그램을 띄우지 못하므로, `limn` 실행 파일의 경로가 그러면 유닛을 쓰지 않고 멈춘다. 줄바꿈 같은 제어 문자가 있는 값도 같다. `PATH`가 원인이면 `LIMN_UNIT_PATH`로 정하라고 알린다.

`PATH`를 채우는 이유는 systemd 유닛이 셸 rc 파일을 읽지 않아 대화형 셸의 `PATH`를 물려받지 못하기 때문이다. 이 값이 없으면 재빌드가 배포판의 `pdflatex`를 잡아 저널 클래스(`.cls`)를 못 찾는다.

있는 유닛의 `PATH`를 지키는 이유는 `limn update`·`limn start`를 도는 셸이 늘 대화형 셸은 아니기 때문이다. 비로그인 SSH 셸(`ssh host limn update`)의 `PATH`에는 TeX Live가 없어 배포판의 `pdflatex`가 잡힌다. 그 셸의 값으로 유닛을 다시 쓰면 그 기기의 모든 인스턴스가 다음 재빌드부터 저널 클래스를 못 찾는다.

지킬지는 두 `PATH`가 실제로 잡는 `pdflatex`로 정한다. 닿는지 여부로 정하지 않는 것은 모든 유닛 `PATH`가 `/usr/bin:/bin`으로 끝나, 배포판 TeX가 깔린 기기에서는 어느 `PATH`든 무언가에 닿기 때문이다.

- 있던 `PATH`와 이 셸의 `PATH`가 다른 `pdflatex`를 잡고, 있던 쪽이 배포판 폴더(`/usr/bin`, `/bin`)의 것이 아니면 있던 `PATH`를 지킨다. 경고 한 줄이 두 값과 각자의 `pdflatex`를 알린다.
- 있던 쪽이 배포판의 `pdflatex`만 잡거나 아무것도 잡지 못하면(TeX Live를 지웠거나, 이미 배포판 TeX로 쓰인 유닛) 이 셸의 `PATH`로 바꾸고 경고로 알린다.
- 둘이 같은 `pdflatex`를 잡으면 있던 `PATH`를 그대로 둔다. `LIMN_UNIT_PATH`로 더한 폴더(래퍼 스크립트 등)를 잃지 않기 위해서다. 유닛이 처음이면 이 셸의 `PATH`를 쓴다.
- TeX Live를 새 판으로 옮겼는데 옛 판도 남아 있으면 있던 `PATH`가 지켜진다. 그때는 `LIMN_UNIT_PATH`를 주고 `limn start` 또는 `limn update`를 한 번 돌린다.

템플릿의 나머지 설정은 다음과 같다.

- `ExecStart`는 서버를 직접 부르지 않고 `limn run <이름>`을 거친다. `--git-pull`은 `GIT_PULL=1`일 때만, `LABEL`·`ACCENT`·`UI_LANG`·`DOCS`는 값이 있을 때만 붙는 조건부 인자를 systemd가 표현하지 못하기 때문이다. `limn run`은 설정을 검증한 뒤 서버로 exec한다.
- `ConditionPathExists=<설정 폴더>/<이름>.env`: 설정이 없는 이름을 켜면 실패 반복 대신 여기서 멈춘다.
- `Environment=GIT_TERMINAL_PROMPT=0`과 `GIT_SSH_COMMAND=ssh -o BatchMode=yes`: 유닛 안에는 SSH 에이전트도 tty도 없으므로, 프롬프트를 기다리지 않고 바로 실패한다.
- `Environment=PYTHONUNBUFFERED=1`: 기동 로그(원고, 상태, 주소)가 곧바로 journal에 간다.
- `Restart=on-failure`, `RestartSec=3`, `NoNewPrivileges=true`, `WantedBy=default.target`.
- `RestartPreventExitStatus=78`: 다른 인스턴스가 맡은 문서 때문에 거절된 서버(상태 78)는 다시 시작하지 않고 실패 상태로 둔다(위 '문서 담당 선언' 절).

`limn run`은 서버를 띄우기 전에 다음을 검사하고, 하나라도 어긋나면 멈춘다.

- `MANUSCRIPT` 폴더가 있다.
- `MAIN`과 `DOCS`가 함께 있지 않다.
- `MAIN` 파일이 있다.
- `MAIN` 파일(링크를 따라간 실제 파일)과 `DOCS` 의 경로·`::` 빌드 루트가 원고 폴더 기준으로 점으로 시작하는 이름 아래가 아니다. 서버가 기동할 때 거부하는 것과 같은 규칙이다([operations.md](operations.md) §여러 문서 (`--doc`)).
- `PORT`가 1024–65535 안의 값이다. 비어 있어도 자동으로 고르지 않는다.
- `ACCENT`가 `#rrggbb` 형식이다.
- 접근 설정 키가 위 '접근 설정 키' 표의 규칙을 지킨다. 예를 들어 loopback이 아닌 `BIND`에는 `AUTH=trusted-proxy`가 있고, `AGENT_LOOPBACK=1`은 `tailscale` 방식과 loopback `BIND`에서만 쓴다. `TAILNET_AGENT=1`도 같은 조건에 `AGENT_LOOPBACK=0`이 아니어야 한다.

### 점 파일 메인을 쓰던 설정

이전 판은 `MAIN=.py` 처럼 이름이 점으로 시작하는 메인(`limn add --main .py`)을 받아 LaTeX로 빌드했다. 이 판부터는 그런 메인을 거부한다. 점으로 시작하는 이름 아래의 파일은 원고가 아니어서 Limn이 읽지 않기 때문이다. `limn add` 는 설정을 쓰기 전에 멈추고, 이미 그렇게 등록된 인스턴스는 `limn run` 이 서버를 띄우기 전에 `the main .tex has a dot-named part (.py)` 로 멈춘다. 유닛은 그동안 `Restart=on-failure` 로 재시작을 되풀이한다. `DOCS` 의 경로나 `::` 빌드 루트가 `.private/` 같은 점으로 시작하는 폴더 아래인 설정도 `--doc <키>: the path has a dot-named part` 로 같은 자리에서 멈춘다.

옮기는 방법은 파일을 점으로 시작하는 부분이 없는 이름으로 두고 그 이름으로 등록하는 것이다.

1. 파일 이름을 바꾼다. 예: `git mv .py main.tex`. 점으로 시작하는 폴더 안의 문서는 그 폴더 밖으로 옮긴다(`git mv .drafts/notes.md drafts/notes.md`).
2. 설정 파일 `~/.config/limn/<이름>.env` 의 `MAIN=`(또는 `DOCS=` 의 그 문서 경로)을 새 이름으로 고친다. `MAIN` 은 원고 폴더 맨 위의 이름이다(`MAIN=main.tex`).
3. `limn stop <이름> && limn start <이름>` 으로 다시 띄운다. `limn run` 이 위 검사를 다시 하므로, 남은 점 이름이 있으면 그 이름을 알리며 다시 멈춘다.

> **주의**
>
> 유닛 파일을 손으로 고치지 않는다. 다음 `start`나 `update`가 덮어쓴다. 같은 자리에 심링크가 있거나 `# limn:generated` 표시 줄이 없는 파일이 있으면, `limn`은 덮어쓰지 않고 손으로 확인하라며 멈춘다.

## 업데이트와 되돌리기

```bash
limn update --dry-run          # 무엇을 설치하고 재시작할지 보기만
limn update                    # 가장 최근 v* 태그를 설치하고 켜진 인스턴스를 재시작
limn update --ref v0.1.1       # 특정 태그·브랜치
limn update --from ~/src/limn  # 로컬 체크아웃(개발용)
```

`limn update`는 다음 순서로 돈다.

1. `--ref`가 없으면 원격에서 가장 높은 `v*` 태그를 읽는다. 정식 판(`v1.0.0`)은 그 판의 후보(`v1.0.0-rc1`)보다 높다.
2. 그 판을 `~/.cache/limn` 아래 임시 환경에 따로 설치하고, 한 줄짜리 Markdown 문서로 서버를 한 번 띄워 `/api/version`이 그 판으로 답하는지 본다([`update_trial_service.py`](../../src/limn/administration/update_trial_service.py)). 답하지 않으면 아무것도 설치하지 않는다.
3. `uv tool install --force git+https://github.com/dartworklabs/limn@<ref>`를 실행한다. `LIMN_REPO`로 원본을, `LIMN_UV`로 쓸 `uv`를 바꾼다. SSH로 받으려면 `LIMN_REPO=git+ssh://git@github.com/dartworklabs/limn`을 준다.
4. 유닛 템플릿을 다시 쓴다.
5. 업데이트 직전에 켜져 있던(active) `limn@*` 인스턴스를 모두 재시작하고, 인스턴스마다 HTTP 200과 새 판의 답을 기다린다. 한 인스턴스가 실패해도 나머지를 끝까지 처리한 뒤 결과를 종합한다.

설치하는 동안 도는 서버는 그대로이고, 재시작할 때 새 판으로 바뀐다. **상태 폴더는 건드리지 않는다.**

기본 원본은 0.1.1부터 공개 https 주소다. **0.1.0의 기본값은 `git+ssh://git@github.com/dartworklabs/limn`이었다.** `limn update`는 *설치된* 판의 스크립트로 돌기 때문에, 0.1.0에서 올리는 첫 업데이트만은 SSH로 받는다(GitHub SSH 키가 있어야 한다). 그다음부터는 https다. SSH 키가 없으면 첫 업데이트를 `LIMN_REPO=git+https://github.com/dartworklabs/limn limn update`로 돌린다. SSH를 계속 쓰려면 `LIMN_REPO`를 늘 둔다.

옵션 규칙은 다음과 같다.

- `--ref`와 `--from`은 함께 쓰지 않는다.
- 이미 그 태그가 설치돼 있으면(`--ref`가 설치된 판과 같거나, `--ref`가 없을 때 가장 높은 태그가 설치된 판일 때) `already vX — not reinstalling`을 찍고 **설치도 재시작도 하지 않은 채 0으로 끝난다.** 이미 돌고 있는 서버는 메모리에 올린 판 그대로이므로, 앞선 `--no-restart` 업데이트, 재시작 전에 끊긴 업데이트, 실패한 재시작으로 옛 판에 남은 인스턴스도 이 길로는 바뀌지 않는다. 대신 켜진 인스턴스에 실행 중인 판을 물어, 다른 판이면 `<이름> still runs limn <판>`이라고 경고한다. 답하지 않는 서버는 이름을 대지 않는다. `--force`를 주면 다시 설치하고 재시작한다. `--from`에는 이 검사가 없다.
- 재시작하는 것은 업데이트 직전에 켜져 있던 인스턴스뿐이다. 꺼진 인스턴스는 꺼진 채로 두며, `limn start`로 켤 때 새 판으로 뜬다.
- **시험 기동은 계정의 것을 쓰지 않는다.** 임시 홈 폴더와 루프백의 빈 포트를 쓰고, 환경 변수는 `PATH`와 언어 설정만 넘긴다. 계정의 설정·상태·스킬 폴더, systemd 알림 주소, 토큰은 새 판이 보지 못한다. 문서가 Markdown인 까닭은 LaTeX 문서면 답하기 전에 빌드하기 때문이다. 그러면 TeX가 없는 머신은 멀쩡한 판을 거절하고, Docker로 빌드하는 머신은 이미지부터 만든다. Markdown을 모르는 판(`v0.4.48` 이전)으로 되돌릴 때는 `limn version`만 본다. 설치는 되지만 서버가 뜨지 않는 판이 켜진 서버를 차례로 모두 내리는 일을 막는다. 한 문서로만 보므로 특정 원고나 빌드에서만 실패하는 판은 걸러 내지 못한다. 그런 인스턴스는 재시작 뒤 3으로 알린다. 임시 환경을 만들지 못하거나 그 자리에서 프로그램을 실행할 수 없으면(`noexec`) 시험 없이 설치로 넘어간다. `--force`는 시험에 실패한 판도 설치한다.
- **설치를 시작한 뒤에는 터미널이 끊겨도 끝까지 간다.** SSH 접속이 끊기거나 터미널을 닫아도 남은 서버를 재시작한다. Ctrl-C는 멈춘다.
- 업데이트 직전에 systemd가 되풀이해 다시 띄우던 인스턴스(`activating`)는 재시작 대상이 아니지만 이름을 대고 `limn status`로 확인하라고 알린다.
- 설치한 `limn` 명령이 돌지 않으면 서버를 하나도 재시작하지 않고 `limn` 없이 되돌리는 `uv` 명령을 알린다.
- `--no-restart`를 주면 설치만 하고 인스턴스를 재시작하지 않는다.
- `uv tool`로 설치한 `limn`만 바꾼다. pip 등으로 설치한 패키지(`site-packages`에 있고 `uv-receipt.toml`이 없는 환경)에서는 아무것도 설치하지 않고, 설치한 방법으로 올리라고 알리며 1로 끝난다. `uv`가 옆에 사본을 하나 더 만들어도 돌던 `limn`과 유닛은 옛 패키지를 계속 쓰기 때문이다.
- 설치가 실패하면 현재 판에 머문다. `limn` 명령까지 사라진 실패라면 그 사실과 다시 설치하는 명령을 알린다. 돌던 서버는 계속 돈다.
- **중간에 끊긴 업데이트는 다시 실행하면 이어진다.** `uv`는 옛 판의 파일과 그 목록(`RECORD`)을 지운 뒤 새 판을 놓는다. 그 사이에 SSH 접속이 끊기거나 머신이 꺼지면 목록 없는 메타데이터 폴더가 남는다. 이후의 `uv tool install`은 `limn` 명령을 지운 다음 `failed to open file …/RECORD`로 실패한다. 그래서 `limn update`와 자동 업데이트의 설치·복구는 설치 직전에 `uv` 도구 폴더에서 목록 없는 Limn 메타데이터만 치운다([`update_leftovers_service.py`](../../src/limn/administration/update_leftovers_service.py)). `limn` 명령이 이미 없으면 `uv tool uninstall dartwork-limn`을 실행하고 [operations.md](operations.md)의 설치 명령으로 다시 설치한다. 설정과 핀은 그대로다.
- 한 계정에서 `limn update`는 한 번에 하나만 돈다. 다른 수동 업데이트나 자동 업데이트가 도는 동안에는 아무것도 하지 않고 `another Limn update is running`으로 끝난다. 매시간의 자동 검사가 수동 업데이트와 겹치면 실패로 남기지 않고 다음 검사로 미룬다. 한쪽이 패키지를 바꾸는 사이에 다른 쪽이 서버를 재시작하지 않게 하기 위해서다. 잠금은 `<설정 폴더>/.update-lock`에 건다. 설정 폴더가 없으면 재시작할 인스턴스도 없으므로 걸지 않는다. 잠금이 없는 파일 시스템이면 경고하고 잠금 없이 업데이트한다. 업데이트가 부른 `git`이나 `uv`가 남긴 데몬(`git credential-cache` 등)은 잠금을 이어받지 않으므로 다음 업데이트를 막지 않는다. `--dry-run`은 잠금 없이 돈다.

되돌리기는 이전 태그를 다시 설치하는 것이다. `limn update --ref v<이전 판>`을 실행한다. 업데이트할 때마다 이 명령을 찍어 준다. 수동 업데이트는 별도 앱 사본을 남기지 않는다. 설치된 태그가 곧 판이다. **`--ref`가 지금보다 낮은 정식 판이면 설치하기 전에 그 판이 여기 있는 것을 감당하는지 본다.** 규칙은 [`older_version_service.py`](../../src/limn/administration/older_version_service.py)에 있다. 걸리면 아무것도 설치하지 않고, 인스턴스마다 무엇을 먼저 해야 하는지 알린 뒤 1로 끝난다. `--force`를 주면 알리기만 하고 되돌린다. `--dry-run`도 같은 내용을 보여 준다. 브랜치·커밋·후보 판과 `--from`은 판을 알 수 없어 보지 않는다.

- **그 판이 모르는 종류의 문서.** 설정에 그런 문서가 있으면 옛 서버는 시작하지 않는다. 그림 문서는 0.3.8, Markdown은 0.4.48, 텍스트는 0.4.51, Typst는 0.4.78, HWP·Word는 0.6.0부터 등록할 수 있다. 먼저 `limn doc remove <이름> <키>`로 뺀다.
- **HWP·Word 파일의 열린 핀.** 0.4.50–0.5.3은 핀을 쓸 때마다 열린 핀의 원고를 UTF-8로 읽는다. HWP·Word 파일은 그렇게 읽히지 않으므로, 문서를 설정에서 빼도 이런 핀이 하나라도 열려 있으면 다른 문서의 핀까지 모든 쓰기가 `500`이 된다. 먼저 그 핀을 닫거나 지운다. 이미 되돌렸으면 새 판으로 다시 올려서 닫는다.
- **유니코드 줄 구분 문자(U+2028·U+2029·U+0085)가 든 핀.** 0.5.0까지의 판은 핀 파일을 읽을 때 이 문자에서도 줄을 나누는데, 쓸 때는 날것으로 적는다. 그래서 한 번 쓴 뒤에는 그 핀이 깨진 두 줄로 읽혀 목록과 파일에서 빠지고 `pins.jsonl.corrupt-<시각>.bak`에만 남는다. PDF에서 붙여 넣은 글에 들어 있을 수 있다. 휴지통의 핀도 센다. 되돌리기 전에 그 글을 따로 옮겨 두고 `--force`로 되돌린다.

핀은 상태 폴더에 그대로 남는다([operations.md](operations.md) §여러 문서 (`--doc`)). 번역 짝이 없는 판으로 되돌릴 때는 짝을 먼저 풀 필요가 없다. 옛 관리 스크립트는 `PAIRS` 를 읽지 않아 서버가 짝 없이 선다. 다만 옛 판의 `limn doc add`·`remove`·`build` 가 설정을 다시 쓰면 `PAIRS` 줄이 사라지므로, 다시 올린 뒤 `limn doc pair` 로 다시 선언한다. 상태 폴더의 `pairs.json` 은 남아 그 값이 이어진다.

### 계정별 자동 업데이트

Linux 사용자 systemd에서 공식 저장소의 정식 태그를 `uv tool install`로 설치한 계정이 쓴다. 기본값은 꺼짐이다. 처음에는 이 기능을 포함한 정식 버전으로 `limn update`를 실행하고 서버까지 새 버전으로 재시작한다. 같은 머신이라도 운영 계정이 다르면 따로 켠다. 사용 신호를 보내지 않는 서버를 그대로 두면 자동 교체를 보류한다.

```bash
limn auto-update check
limn auto-update enable
limn auto-update status
limn auto-update disable
```

- `check`는 설치 없이 현재 버전과 후보, 보류 사유를 보여 준다. `enable`은 사용자 유닛 폴더에 `limn-auto-update.service`와 `limn-auto-update.timer`, `limn-update-recovery.service`를 등록한다. 매시 정각부터 5분 안에 검사하고 놓친 검사는 사용자 systemd가 다시 실행될 때 보충한다. 등록만으로 원고 서버를 재시작하지 않는다. `status`는 예약과 다음 실행 시각, 최근 결과와 미완료 작업을 보여 준다. `disable`은 이후 예약을 끄며 진행 중인 교체나 복구를 중단하지 않는다.
- 계정 전체가 같은 설치를 쓴다. 실행 중인 관리 인스턴스 중 하나라도 시작, 전체 메타 조회(문서 열기·초안 입력 반영), 허용된 쓰기 요청 뒤 15분이 지나지 않았으면 다음 검사까지 기다린다. 버전 확인과 가벼운 상태·알림 조회는 사용으로 세지 않는다. 그 밖의 읽기는 응답을 보낼 때까지만, 빌드와 비교 작업은 진행 중에 교체를 막는다. 강제 적용 기한은 없다. 기동 중이거나 실패한 유닛, 출처·설정·버전·PID 불일치, 누락되거나 20초가 지난 신호도 교체를 막는다. 교체 직전에 대상과 사용 여부를 다시 읽는다. 그 직후의 새 요청까지 보호하는 무중단 전환은 보장하지 않는다.
- 공식 GitHub Latest Release에서 현재 버전보다 높은 정식 `vX.Y.Z`만 고른다. 공식 태그가 가리키는 커밋으로 고정하고 현재 설치와 복구용 패키지의 파일을 대조한다. 두 버전 모두 격리한 환경에서 오프라인 설치와 실행을 먼저 확인하고, 후보는 수동 업데이트와 같은 시험 기동까지 통과해야 한다. 출처가 다른 개발 설치는 수동으로 관리한다.
- 수동 교체와 같은 계정 잠금을 잡고 원래 실행 중이던 인스턴스만 순서대로 재시작한다. 새 PID와 버전, 해당 프로세스의 루프백 HTTP 200을 확인한다. 401도 실패다. 하나라도 실패하면(새 프로세스가 뜨지 않음, 버전이 다름, HTTP 200이 아님, 재시작하기 전에 멈춰 있음, systemd 오류) 이전 설치와 유닛 템플릿을 복원하고 실패로 멈춘 대상을 포함해 원래 실행 목록 전체를 다시 확인한다. 이렇게 복구한 후보는 격리해 건너뛴다. 다음 정식 버전은 다시 검사한다.
- 새 판을 설치한 뒤 재시작할 차례인 서버를 누가 쓰고 있으면 실패가 아니라 미룬 것이다. 설치하는 동안 누가 서버를 새로 켰거나 다시 켠 것도 사용이며, 그 프로세스가 아직 신호를 보내지 않았어도 같다. 새 판에는 문제가 없으므로 격리하지 않고, 이전 설치와 유닛 템플릿을 복원한 뒤 다음 검사에서 처음부터 다시 시도한다. 이미 새 판으로 뜬 서버만 이전 판으로 재시작하며, 쓰고 있는 서버와 아직 차례가 오지 않은 서버는 건드리지 않는다. 예를 들어 a와 b를 재시작한 뒤 c가 쓰이고 있으면 a와 b만 되돌리고 c의 프로세스는 그대로 둔다. 되돌릴 서버는 systemd에 남은 사용 신호의 버전으로 가린다. 이전 판이라고 알린 프로세스는 신호가 오래됐어도 그대로 두고, 버전을 알 수 없으면 되돌린다. 교체 중에 새로 켠 서버도 새 판이면 되돌리고, 사람이 끈 서버는 켜지 않는다. 끄는 중이면 끝날 때까지 기다린다. 교체 중에 켰지만 고장으로 멈춘 서버는 이전 판으로 한 번 다시 켜며, 그래도 뜨지 않으면 되돌리기는 마치고 다음 검사가 그 이름을 알린다. 되돌리는 서버를 그사이 누가 쓰기 시작했는지는 다시 보지 않으며, 미루는 횟수에 상한은 없다. 미루기로 정할 때, 새 판으로 확인을 마친 서버가 이미 스스로 죽어 있으면(systemd가 `failed`나 `auto-restart`로 답함) 다른 서버를 쓰는 사람이 있어도 미루지 않고 실패로 본다. 그 뒤에 죽은 것은 가리지 않고 되돌린다. 이 구분의 이유는 [ADR-0174](../adr/0174-in-use-is-not-a-failed-update.md) D1–D4에 있다.
- systemd와의 연결이 잠깐 끊긴 것은 교체 실패로 세지 않는다. `systemctl --user`가 연결이 끊겼거나 받아 주지 않는다고 답하면(`Transport endpoint is not connected`, `Connection refused`, `Connection timed out` 등) 2초, 10초, 30초 뒤에 다시 묻고 네 번째도 실패하면 그 이유와 함께 실패로 끝낸다. 목록·상태 조회와 유닛 다시 읽기는 제한 시간 안에 답이 없을 때도 같다. 재시작은 답만 잃었을 수 있어, 다시 시키기 전에 systemd에 남은 작업이 없고 전이도 끝난 뒤 유닛이 새 PID로 떠 있는지 본다. 재시작의 작업은 멈춤부터 시작까지 이어지므로, 그 사이 유닛이 잠깐 `inactive`여도 기다린다. 새 PID로 떠 있으면 다시 시키지 않고 준비 확인으로 넘어간다. 120초 안에 끝나지 않으면 다시 시키지 않고 실패로 끝낸다. 재시작 명령이 120초 안에 답하지 않을 때도 같다. 다시 시키기 전에 사용 여부를 또 보지는 않는다. 권한 거절이나 없는 유닛, 실패한 작업처럼 systemd가 답한 오류는 바로 실패다. 복구에도 같은 규칙을 쓴다. 예약이 켜져 있는지 보는 매시간의 첫 조회와 설정 화면이 답을 기다리는 요청의 조회는 다시 묻지 않는다. 앞의 것은 그 회차만 건너뛰고, 뒤의 것은 화면이 바로 실패를 알린다. 승인을 받은 뒤의 설치는 화면이 기다리지 않으므로 다시 묻는다.
- 후보를 설치하기 전에 실행 중인 모든 대상의 현재 버전을 같은 준비 검사로 확인한다. 관리자는 설정의 포트로 127.0.0.1에 직접 연결하고 그 연결을 받은 소켓의 소유 계정과 유닛의 MainPID를 대조한다. 다른 주소에 같은 포트 번호를 쓰는 프록시가 있어도 된다. 확인이 안 되면 인증 자료를 보내지 않고 교체를 보류한다. 돌고 있지만 원고 폴더가 사라진 인스턴스가 있어도 보류하고 그 이름을 알린다. 그런 서버는 재시작하면 어느 판으로도 뜨지 않아 복구까지 실패하기 때문이다. 폴더를 되돌리거나 `limn stop <이름>`으로 끄면 다음 검사부터 교체한다. 수동 업데이트의 일반 토큰 전송 규칙은 유지한다.
- 공유 포트를 쓰는 기존 설치는 먼저 `limn update --ref <태그>`로 관리 서버를 한 번 갱신하고 재시작한다. 실행 버전을 확인하고 `limn auto-update enable`로 복구 프로그램과 예약을 갱신한다. 준비 검사에 에이전트 토큰을 발급할 필요가 없다. [ADR-0072](../adr/0072-shared-port-readiness.md) D1–D3을 따른다.
- `$XDG_STATE_HOME/limn/auto-update`(기본 `~/.local/state/limn/auto-update`)에 복구 프로그램, 설치한 wheel과 해시, 최근 결과를 둔다. 교체 중에는 두 패키지와 원래 유닛, 복구 기록 `pending.json`을 보관한다. 이 폴더는 0700, 생성 파일은 0600이다. 예약을 꺼도 현재 설치의 출처 확인에 필요한 자료는 남는다. 원고별 설정과 핀 파일은 교체 대상에서 제외한다.
- 교체 도중 중단되면 다음 실행에서 별도 복구 프로그램이 먼저 동작한다. `limn` 실행 파일을 잃어도 사용자 systemd, 등록한 Python과 uv, 보관 자료가 남아 있으면 네트워크 없이 복구할 수 있다. 머신이 꺼져 중단됐으면 `limn-update-recovery.service`가 사용자 systemd가 뜰 때 바로 복구한다. 이 유닛은 `pending.json`이 있을 때만 돌고, 매시간의 검사가 먼저 복구를 마쳤으면 새 판을 찾지 않고 끝난다. 이 유닛이 없던 판에서 예약을 켠 계정에는 다음 검사가 등록하고, 예약을 꺼도 중단된 교체를 복구하도록 남는다. 켜진 채로 바로 복구하려면 미완료 기록을 확인하고 `systemctl --user start limn-auto-update.service`를 실행한다.
- 복구 중 uv가 이전 판을 설치하지 못하면(디스크 부족, uv의 강제 종료 등) 기록을 `recovering`으로(쓰는 사람이 있어 되돌리던 중이면 `deferring`으로) 남기고 다음 검사나 다음 기동 때 다시 복구한다. 되돌리는 도중에 끊겨도 같다. `deferring`을 이어받은 복구도 후보를 격리하지 않고 이전 판으로 도는 서버를 재시작하지 않는다. 다만 앞의 실행이 되돌리기 시작한 서버(기록의 `begun`)는 이전 판으로 떠 있어도 HTTP 200을 다시 확인한다. 쓰는 사람이 있다는 것을 기록하기 전에 끊긴 교체는 여느 중단처럼 전체를 복구하고 격리한다. 보관한 패키지가 기록과 다르거나 이전 판의 서버가 돌아오지 않으면 `failed`로 끝낸다.
- 복구까지 실패한 `failed` 상태에서는 새 교체를 멈춘다. `limn auto-update status`가 아래 순서를 그 계정의 판과 인스턴스 이름을 넣은 명령으로 보여 준다. `systemctl --user disable --now limn-auto-update.timer`로 예약을 끄고 `journalctl --user -u limn-auto-update.service`에서 원인을 확인한다. 서비스 종료를 확인한 뒤 복구 폴더를 다른 이름으로 보존한다(`<폴더>.failed`). 기록의 `previous`에 해당하는 공식 태그를 uv로 재설치하고 `names`에 적힌 각 인스턴스를 `limn start <이름>`으로 다시 확인한 뒤 예약을 켠다.

예약과 복구 자료를 계정 단위로 두는 이유는 [ADR-0071](../adr/0071-account-auto-update.md) D1–D3에 있다. 그 D3의 전체 복구와 격리는 미룬 교체에는 적용하지 않는다([ADR-0174](../adr/0174-in-use-is-not-a-failed-update.md) D1·D4).

### 설정에서 바로 업데이트

사람은 설정에서 정식 버전을 확인할 수 있다. 설치를 허용하려면 계정 운영자가 자동 업데이트를 켠 뒤 기존 소유자 한 명 이상을 다음과 같이 지정한다.

```bash
limn auto-update allow-viewer paper tailscale alice@example.com bob@example.com
```

첫 인자는 관리 인스턴스 이름이고 둘째는 실제 인증 방식(`tailscale`, `trusted-proxy`, `local`), 셋째부터는 현재 소유자들의 로그인이다. 로컬 방식은 루프백 전용 서버에서만 쓴다. 이 명령은 사람의 역할을 바꾸지 않는다. 다시 지정하면 전체 명단을 교체하고 기존 승인 후보를 무효화한다. 한 명만 남기려면 그 사람만 지정한다. `limn auto-update deny-viewer`로 수동 설치 허가만 철회한다. 다른 계정에는 적용되지 않는다.

- 계정당 서버 한 곳과 인증 방식 하나를 지정한다. 지정한 소유자 중 한 명이 승인하면 **같은 설치를 쓰는 실행 중인 관리 서버 전체**가 재시작된다. 사용자 systemd의 `limn-viewer-update.service`가 서버와 별도로 실행한다. 예약 경로와 같은 잠금, 준비 확인, 패키지 검증, 복구와 격리를 적용한다.
- 지정 소유자가 수동으로 승인한 서버에서 본인의 최근 이용만 유휴 대기에서 제외한다. 기동 직후, 다른 사람·에이전트의 최근 사용, 다른 서버의 최근 사용, 진행 중인 요청과 빌드·비교는 계속 교체를 막는다. 보류된 요청은 재실행하지 않는다. 사유가 사라지면 다시 확인해 승인한다. 새 판을 설치한 뒤에 쓰는 사람이 보여 되돌린 요청도 보류(`busy`)이며, 그 승인은 다시 쓰지 않는다([ADR-0174](../adr/0174-in-use-is-not-a-failed-update.md) D6). 설치하는 동안 누가 다른 서버를 새로 켠 경우도 같다.
- 계정 업데이트 폴더에 `viewer-grant`(허가), `viewer-job`(한 번 소비할 요청), `viewer-result`(최근 결과)를 계정 전용 파일로 교체한다. 웹에서 허가를 추가하거나 설치 출처를 고를 수 없다. 설치하던 서비스가 결과를 남기지 못하고 끝났으면 설정 화면은 남은 복구 기록, 격리한 판과 최근 결과로 `failed`·`rolled_back`·`updated`를 답한다. 미룬 교체를 되돌렸으면 `busy`다. 복구가 남아 있는 동안은 `preparing`이다. 다음 예약 검사는 최근 결과를 덮어쓰기 전에 이 결말을 `viewer-result`에 적으므로, 그 뒤의 검사가 승인의 결과를 바꾸지 않는다. 한 명을 지정하면 단일 허가를 저장한다. 여러 명을 지정하면 로그인별로 서로 다른 허가 식별자를 저장한다. [ADR-0075](../adr/0075-viewer-updates.md) D1–D3과 [ADR-0076](../adr/0076-update-owners.md) D1–D2를 따른다.

### 설치한 스킬은 서버를 따라간다

`limn skill --install`이나 내려받기로 설치한 스킬은 사본이라, 패키지만 바꾸면 옛 글로 남는다. 그래서 `limn serve`는 포트를 연 직후 그 계정의 `~/.claude/skills/limn`, `~/.codex/skills/limn`, `~/.agents/skills/limn`을 보고, 스킬이 있으면 자기 판으로 바꾼다. 업데이트가 켜진 인스턴스를 재시작하므로 업데이트한 사람이 따로 할 일이 없다. 켜진 인스턴스가 없거나 `--no-restart`로 업데이트했으면 다음에 서버를 시작할 때 바뀐다. 코드는 [`skill_refresh_service.py`](../../src/limn/administration/skill_refresh_service.py)다.

- **Limn이 펴낸 글만 바꾼다.** 스킬 파일로 펴낸 모든 글의 SHA-256을 [`skill_editions.txt`](../../src/limn/administration/skill_editions.txt)에 담아 배포한다. 설치된 파일이 하나라도 목록에 없으면 누가 고친 것으로 보고 폴더 전체를 그대로 둔 채 서버 로그에 한 줄을 남긴다. 고친 글을 버리고 새 판을 받으려면 `limn skill --install <폴더> --force`를 실행한다.
- **건드리지 않는 것.** 서버는 스킬이 없는 폴더에 새로 설치하지 않는다(`limn connect`는 한다. 아래 '홈에 연결하기' 절). `limn connect`가 둔 안내 파일은 사본으로 바꾸지 않는다(§에이전트가 읽는 스킬). 폴더나 `SKILL.md`가 심볼릭 링크면 관리하는 쪽에 맡기고, 끊긴 링크면 로그에 한 줄을 남긴다. 스킬에 없는 파일은 남긴다. 다른 폴더(논문 저장소의 `.claude/skills/` 등)와 다른 계정·다른 머신은 보지 않는다. 논문 저장소의 git 작업 트리를 서버가 바꾸지 않게 하기 위해서다. 그런 곳은 `limn skill --install <폴더>`를 다시 실행해 바꾼다.
- **상위 폴더의 링크는 따라간다.** `~/.claude/skills`가 설정 저장소(dotfiles)로 가는 링크면 그 저장소의 사본이 새 판으로 바뀌어 커밋할 변경으로 보인다. 그 사본도 `limn skill --install`이 같은 경로로 쓴 것이기 때문이다. 원하지 않으면 `limn` 폴더 자체를 링크로 둔다.
- **함께 켜지는 서버.** 여러 인스턴스가 동시에 재시작해도 같은 글을 쓰므로 폴더는 온전하다. 파일마다 바꾸기 직전에 다시 읽어, 그 사이 누가 저장한 글은 덮지 않는다.
- **옛 서버는 새 스킬을 되돌리지 않는다.** 자기 목록에 없는 글이기 때문이다. 이전 판으로 되돌린 뒤 스킬도 되돌리려면 `--force`로 설치한다. API는 더하기만 하므로 옛 스킬은 새 서버에서도 동작한다.
- **실패는 서버를 멈추지 않는다.** 권한이 없거나 목록을 읽지 못하면 로그에 한 줄을 남기고 계속 돈다.
- **설치된 패키지만 한다.** 체크아웃에서 띄운 서버와 `limn demo`는 스킬을 바꾸지 않는다. 체크아웃에는 펴내지 않은 글이 있을 수 있고, 그런 글은 다음 판이 고친 글로 본다.

### 종료 코드

스크립트와 에이전트가 다음 종료 코드로 수동 `limn update`의 성패를 판단할 수 있다. 서버가 멈춘 채 0으로 끝나지 않게 하기 위해서다.

| 코드 | 뜻 |
| --- | --- |
| 0 | 실패한 것이 없다. `already vX` 단축, `--dry-run`, `--no-restart`, 켜진 인스턴스가 없는 경우, 재시작한 인스턴스가 401을 답한 경우도 0이다 |
| 1 | 재시작을 시작하기 전의 오류다. 잘못된 인자, `uv tool`로 설치하지 않은 `limn`, 이미 도는 다른 업데이트, 원격 태그를 읽지 못함, 여기 있는 문서나 핀을 감당하지 못하는 옛 판, 시험 기동에 실패한 판, 설치 실패(현재 판에 머문다), 설치했지만 돌지 않는 `limn` 명령, 유닛 파일을 쓰지 못함이 해당한다 |
| 3 | `limn`은 설치됐지만 켜져 있던 인스턴스 가운데 하나 이상이 돌아오지 못했다. 재시작이 실패했거나(`restart failed`), 재시작 뒤 유닛이 실패했거나(`unit failed`), `LIMN_WAIT`(기본 240초) 안에 200을 답하지 않았다(`not responding`). 200을 답한 것이 새 판의 Limn이 아닌 경우(`port answered by another`)와 설정을 읽지 못한 경우(`config unreadable`)도 같다 |

3으로 끝날 때도 모든 인스턴스를 끝까지 시도하며, 마지막에 실패한 인스턴스와 이유를 한 줄로 알린다(`limn: update installed, but 2 of 3 running instance(s) did not come back: paper-a (restart failed), paper-b (not responding)`). 이어서 `limn status <이름>`과 `journalctl --user -u limn@<이름>`으로 원인을 보고, 되돌리려면 위의 `limn update --ref v<이전 판>`을 쓴다. 첫 빌드가 `LIMN_WAIT`보다 오래 걸리는 인스턴스는 서버가 정상이어도 `not responding`으로 센다.

**401은 실패로 세지 않고 경고로 둔다.** 401은 포트가 답했다는 뜻이다. 재시작은 성공했고, 준비 확인이 쓸 수 있는 토큰이 없거나(토큰 파일이 없거나 쓸 수 없음) 폐기된 토큰이어서 거부당했을 뿐이다. 토큰 없는 요청을 거부하는 설정(`AGENT_LOOPBACK=0`이거나 `AUTH`가 `tailscale`이 아님)에서 생긴다. 더 기다려도 바뀌지 않으므로 `limn start`와 같이 이유와 고칠 방법(`limn token create <이름> --save` 등)을 경고로 찍고 0으로 끝낸다.

## 끄기·제거

- `limn stop <이름>`은 유닛을 끄고 비활성화한다. 설정, 포트, serve 항목은 남는다. `limn start <이름>`으로 다시 켠다. 설정의 `MANUSCRIPT` 폴더가 없으면 유닛을 켜지 않고, 고칠 설정 파일을 말하며 실패로 끝난다([operations.md](operations.md) §원고를 옮길 때). 유닛 파일이 없거나 유닛 폴더에 쓸 수 없어 비활성화하지 못해도 유닛은 끈다. 유닛이 계속 돌거나, 껐지만 비활성화하지 못해 다음 부팅이나 로그인 때 다시 켜지거나, systemd가 답하지 않으면 실패로 끝난다. 설정 없이 남은 유닛도 돌거나 켜지는 중이거나 다음 부팅 때 켜질 것이면 끈다. 그런 유닛도 설정도 없는 이름은 실패로 끝난다.
- `limn remove <이름>`은 유닛을 중지·비활성하고, tailscale serve를 해제하고, 설정을 삭제한다. 설정 삭제가 곧 포트 예약 해제다. 설정을 지우지 못해 `limn`이 아직 그 설정을 읽으면, 그 파일을 알리고 상태 1로 끝나며 포트 예약도 그대로 남는다. `limn`이 더 읽지 않는 파일(원본을 잃은 링크, 링크가 가리키던 다른 폴더의 파일)만 남으면 그 파일을 경고로 알리고 정상으로 끝난다. serve 해제는 **그 포트가 이 인스턴스의 로컬 포트를 가리킬 때만** 한다. 그때도 다른 계정의 것으로 보이는 항목은 내리지 않고 경고만 낸다. `limn-tailnet`이 다른 계정을 위해 연 항목과, 누구를 위해 열었는지 적혀 있지 않지만 지금 다른 계정의 서버로 이어지는 항목이 그렇다. 뒤의 경고에는 운영자가 그 항목을 내릴 때 쓸 명령이 함께 나온다. tailscale이 3초 안에 답하지 않으면 항목이 남아 있을 수 있다고 경고하고, 나중에 내릴 명령을 알린다. `limn-tailnet`이 있으면 다른 계정이 쓸 명령도 함께, 없으면 운영자만 내릴 수 있다고 알린다. `limn`이 테일넷에 열지 않는 인스턴스(`AUTH=local`·`trusted-proxy`)에는 이 경고를 내지 않는다. **상태 폴더와 토큰 파일은 지우지 않고** 경로와, 핀을 되가져올 `limn add … --state-dir` 를 알린다. 그 상태 폴더로 다시 추가하면 핀도 토큰도 그대로 이어진다. 유닛이 계속 돌면 아무것도 지우지 않고 실패로 끝난다. 그 포트가 아직 쓰이고 있기 때문이다. systemd가 답하지 않거나 유닛을 껐지만 비활성화하지 못했으면 경고하고 나머지를 지운다. 설정이 없는 유닛은 켜지지 않는다.

설정이 `LIMN_SOURCE_DIR`의 원본을 가리키는 링크면 `remove`는 링크와 원본을 함께 지운다. 둘 다 지워야 포트 장부에서도 빠지기 때문이다. 원본 쪽 삭제는 그 저장소에서 커밋하라고 알려 준다.

## 포트

- 설정 파일이 곧 예약이다. `limn add`는 다음 포트를 거부한다. 포트를 명시해도 같다.
  - 다른 인스턴스 설정이 쓰는 포트
  - 어느 주소에서든 LISTEN 중인 포트
  - `tailscale serve`가 이미 쓰는 포트. `add`는 잠금을 걸기 전에 tailscale에 묻고, 3초 안에 답이 없으면 경고하고 이어 간다. 그때는 Limn이 아닌 프로그램이 연 테일넷 포트를 가려내지 못한다
- 예약은 같은 계정의 `limn`에만 보인다. 서로 다른 계정이 비슷한 때에 `limn add`를 하면 같은 포트를 고를 수 있다. 아래 두 경우에 `limn add`와 `limn start`는 유닛을 끄고(떠 있던 서버도 멈춘다) 오류로 끝난다. `--no-serve`를 줘도 같다. 유닛을 켜 두면 상대 서버가 잠시 멈춘 사이에 그 포트를 잡아, 상대의 테일넷 주소로 이 원고가 보일 수 있기 때문이다.
  - 다른 계정의 서버가 `127.0.0.1`의 그 로컬 포트를 차지했다(`another account's server is on local port <포트>`). 모든 주소(`0.0.0.0`, `::`)에서 듣는 서버도 여기에 든다. IPv6만 받는 `::` 서버는 실제로 겹치지 않지만, 가려낼 수 없어 여기에 넣는다. 테일넷 주소처럼 다른 주소에서만 듣는 서버는 들지 않는다. 그런 서버가 있어도 이미 켜져 있는 유닛은 끄지 않는다.
  - `limn-tailnet`이 다른 계정을 위해 연 항목이 그 로컬 포트로 이어진다(`the tailnet address of another account (uid <번호>) leads to local port <포트>`).
- `BIND`로 `127.0.0.1`과 겹치지 않는 주소를 정한 인스턴스에는 위 두 검사를 하지 않는다.
- 유닛이 꺼져 있을 때 `limn start`는 더 넓게 본다. 위 두 경우가 아니어도 어느 주소에서든 그 로컬 포트를 듣는 서버가 있으면 유닛을 켜지 않고 `local port <포트> is already in use`로 끝난다. `BIND`를 정한 인스턴스도 같다.
- 포트가 겹쳐 멈췄으면 `limn remove <이름>`으로 지우고 다시 추가해 다른 포트를 받는다. 설정도 지워지므로 추가할 때 옵션을 다시 준다. 원고 저장소의 `.limn/claims.json`이 옛 주소를 담당으로 적고 있으면 `limn add`가 거절한다. 이때는 그 파일의 주소를 비어 있는 테일넷 포트로 고치고, `limn add … --ts-port <그 포트>`로 추가한 뒤, 고친 파일을 커밋한다(위 '문서 담당 선언' 절). 부팅이나 `limn update`로 유닛이 다시 뜰 때는 이 검사를 하지 않는다.
- 포트는 1024–65535 안이어야 하고, 로컬 포트와 테일넷 포트가 같으면 안 된다.
- 자동 배정은 테일넷 `18005–18099`(`LIMN_TS_MIN`/`LIMN_TS_MAX`)에서 첫 빈 포트를 고르고, 로컬 포트는 `+100`(`LIMN_LOCAL_OFFSET`)을 짝짓는다(18005 ↔ 18105). 어느 한쪽 번호만 봐도 짝을 알아볼 수 있게 하려는 것이다. 대역이 다 차면 `--port`/`--ts-port`로 직접 달라며 멈춘다.
- 기기 공용 포트 장부(선택): `~/.config/served/reserved-ports.txt`(`LIMN_LEDGER`)가 있으면 그 `<포트> <주인>` 줄도 피한다.
- `LIMN_LEDGER_GEN=<스크립트>`를 주면 `add`와 `remove`가 장부를 다시 만든다. 스크립트는 `<스크립트> <유닛 폴더> <설정 폴더>`로 불리고 `<포트> <주인>` 줄을 찍는다. `LIMN_SOURCE_DIR`가 설정 폴더와 다르면 설정 폴더 자리에 그 폴더를 주어 한 번 더 부르고, 두 번 나온 줄은 한 번만 적는다. 생성기가 없으면 장부를 읽기만 한다. 남의 파일을 반쯤 덮어쓰지 않으려는 것이다.

## 접근: 토큰과 멤버

v0.2부터 에이전트는 API 토큰으로 자신을 밝히고, 사람은 멤버 목록과 역할로 권한을 좁힐 수 있다. 두 가지 모두 `limn` 명령으로 다룬다.

```bash
limn token create paper2 [--name ci]     # 새 에이전트 토큰을 한 번만 찍는다(stdout). 저장되는 건 해시뿐
limn token list paper2                   # id·이름·만든 시각 — 토큰 자체는 절대 안 보인다
limn token revoke paper2 <id 또는 이름>  # 돌고 있는 서버가 다음 요청부터 거부한다
limn member add paper2 <로그인> [--role editor|owner|viewer|agent] [--name "<표시 이름>"]   # 최초 소유자도 이 줄로 만든다
limn member list paper2                  # 로그인·역할·이름·마지막 방문
limn member role paper2 <로그인> viewer
limn member remove paper2 <로그인>
```

두 명령 모두 인스턴스의 `STATE_DIR`에 있는 `tokens.json`과 `people.json`을 고친다. 인스턴스 없이 `limn serve`만 쓴다면 인스턴스 이름 대신 `--state-dir <폴더>`를 준다. 돌고 있는 서버는 다음 요청부터 바뀐 내용을 쓰므로 재시작이 필요 없다.

토큰은 에이전트에게 건넨다(예: `export LIMN_TOKEN=…`). 에이전트는 요청마다 `Authorization: Bearer $LIMN_TOKEN`을 보낸다. 토큰 원문은 만들 때 한 번만 보이고 해시만 저장되므로, 잃어버리면 폐기하고 새로 만든다. 인스턴스를 띄운 머신의 에이전트는 환경 변수 대신 토큰 파일을 쓴다(아래 '서버 머신의 에이전트: 토큰 파일' 절). HTTP 쪽 계약은 [api.md](api.md) §인증에 있다.

| 역할 | 할 수 있는 일 |
| --- | --- |
| `owner` | 전부. 소유자 전용 HTTP 엔드포인트 `POST /api/clear`(모든 핀을 보관본으로 옮기고 비운다, 본문 `{"confirm": "clear all pins"}`, 0.2.1부터)와 휴지통의 영구 삭제 `POST /api/pins/{id}/purge`(0.2.2부터), 그리고 접근 관리의 읽기 `GET /api/access` 와 쓰기 넷(아래 '뷰어에서 접근을 관리하기')도 포함한다. 즉시 설치에는 계정 운영자의 별도 지정이 필요하다. 토큰과 그 밖의 설정은 CLI와 파일 수준이다 |
| `editor` | v0.1에서 사람이 하던 일 중 전체 지우기를 뺀 모두: 핀, 답글, 수정, 닫기, 확인, 다시 열기, 삭제·되살리기, 재빌드. 휴지통의 영구 삭제와 접근 관리는 못 한다. **역할이 없는 사람은 editor다** |
| `viewer` | 읽기만 한다. `/api/pick`과 비교 빌드(`/api/revision-build`), 정식 버전 확인(`/api/update/check`)은 된다. 그 밖의 변경은 모두 `403`이다 |
| `agent` | 에이전트 계약대로 claim, 답글, 검토 대기로 닫기를 한다. 확인(confirm), 판정 핀 만들기·지우기·되살리기, 업데이트 확인, 소유자 전용 작업(전체 지우기, 영구 삭제, 접근 관리)은 못 한다. 토큰으로 들어온 주체는 늘 이 역할이다 |

### 뷰어에서 접근을 관리하기

소유자는 멤버를 CLI 대신 뷰어에서 더하고 바꾸고 뺄 수 있다. 그러려면 그 인스턴스를 한 번 **관리 모드**로 전환한다. 전환 뒤에는 `people.json`이 입장의 정본이고 `--allow`·`MEMBERS_ONLY`는 무시된다([operations.md](operations.md) §상태 파일 배치).

1. **소유자를 만든다 — `limn member add <이름> <로그인> --role owner`.** `--auth tailscale`에서 헤더로 들어온 사람은 모두 `editor`라, 돌고 있는 인스턴스에는 `owner`가 아무도 없을 수 있다. 이 한 줄이 그 상태를 푸는 유일한 길이다. **`limn member role`로는 안 된다** — 그 명령은 `people.json`에 줄이 없는 로그인을 `… is not in …` 으로 거절하고, 갓 만든 인스턴스나 아직 한 번도 들어온 적 없는 공저자가 바로 그 경우다. 이미 줄이 있는 사람을 올릴 때는 `limn member role <이름> <로그인> owner`가 맞다. 화면은 `owner`를 줄 수 없다(`viewer`·`editor`만 준다). 그러지 않으면 테일넷에 닿는 누구나 자기 권한을 올린다.
2. **뷰어에서 [⋯] → `접근 관리`를 연다.** 소유자에게만 보인다. 관리 모드가 아닌 인스턴스에서는 [화면 관리로 전환]이 서 있다.
3. **전환 화면을 읽고 누른다.** 그 화면은 `지금 들어오는 사람`과 `전환 뒤 들어오는 사람`을 나란히 두고, 체크를 바꿀 때마다 유지되는 사람 수와 **새로 들어오게 되는 사람** 수를 다시 센다. 기본 체크 상태는 "지금 들어오는 사람 그대로"이므로 그대로 누르면 들어오는 사람이 늘지 않는다. `owner`·`agent` 줄은 `고정`으로 보이고 체크를 끌 수 없다. 전환이 끝나면 서버가 더한·뺀·바꾼·유지한 로그인과 새로 들어오게 된 로그인을 그대로 보인다.
4. **그 뒤로는 패널에서 한다.** 멤버 행의 역할(`보기`/`편집`)과 [빼기], 테일넷 후보 목록에서 [들이기], 목록에 없는 사람은 로그인을 직접 적어 [들이기]다. 모두 재시작 없이 다음 요청부터 적용되고 `audit.jsonl`에 남는다. `limn member`도 그대로 쓸 수 있다 — 같은 파일을 같은 잠금으로 고친다.

관리 모드를 끄는 것도 같은 패널이다. 끄면 `--allow`·`MEMBERS_ONLY` 판정으로 돌아가므로 들어오는 사람이 바뀔 수 있고, 패널이 그것을 먼저 보인다. 설정 파일의 `--allow`·`MEMBERS_ONLY` 키는 전환이 지워 주지 않는다 — 더 쓰지 않을 값이면 설정에서 지우고 재시작한다.

**소유자를 교체할 때는 새 소유자를 먼저 더한다.** 마지막 `owner`는 뷰어에서도 `limn member`에서도 빼거나 내릴 수 없다. `limn member add <이름> <새 로그인> --role owner` 뒤에 `limn member remove <이름> <옛 로그인>` 순서다. 거꾸로 하면 첫 명령이 거절된다.

테일넷 후보 목록은 그 기기의 `tailscaled`가 보이는 사람만 담는 **부분 목록**이다. 장치가 없는 사용자, 테일넷 접근 규칙으로 가려진 사용자, 초대 대기 중인 사용자는 보이지 않고, 데몬이 없거나 답하지 않으면 목록 없이 까닭만 보인다. 그때도 로그인을 직접 적어 들일 수 있다. `tailscaled`는 Limn의 설치·실행 조건이 아니다.

출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D2·D8·D9·D10. 화면 규칙은 [viewer.md](viewer.md) §접근 관리, HTTP 계약은 [api.md](api.md) §접근 관리 (소유자 전용)에 있다.

### 서버 머신의 에이전트: 토큰 파일

인스턴스를 띄운 머신에서 도는 에이전트는 토큰을 환경 변수 대신 **토큰 파일**에서 읽는다.

```bash
limn token create paper2 --name local --save   # ~/.config/limn/paper2.token 에 쓴다(0600). 토큰은 찍지 않는다
limn token path paper2                          # 경로만 찍는다
curl -s --noproxy '*' -H "Authorization: Bearer $(cat ~/.config/limn/paper2.token)" http://127.0.0.1:<PORT>/pins.md   # 에이전트 쪽
```

`--noproxy '*'` 가 없으면 셸의 `http_proxy` 가 가리키는 프록시가 토큰이 든 요청을 받는다. `limn token create --save` 와 `limn snippet` 이 찍는 이 머신의 줄에도 들어 있다.

| 규칙 | 내용 |
| --- | --- |
| 경로 | `<설정 폴더>/<이름>.token`. 설정 폴더는 `<이름>.env`가 있는 `LIMN_CONFIG_DIR`(기본 `~/.config/limn`)이다. `LIMN_SOURCE_DIR`(설정 원본 저장소)에는 쓰지 않는다 |
| 권한 | 파일 `0600`, 폴더가 없으면 `0700`으로 만든다 |
| 저장소 금지 | 그 폴더가 git 작업 트리 안이고 저장소가 그 파일을 무시하지 않으면 `--save`가 멈춘다. `--force`로도 넘길 수 없다. 심링크는 풀어서 실제 폴더로 판단하고, 호출한 셸의 `GIT_*` 변수는 무시한다. git이 판단하지 못하면(소유권 경고 등) 역시 멈춘다 |
| 덮어쓰기 | 파일이 있으면 멈춘다. `--force`면 원자적으로 바꾸고, 바뀐 토큰이 아직 유효하면 폐기하라고 알려 준다 |
| 화면 | `--save`는 토큰을 찍지 않는다. `--print`를 함께 줄 때만 찍는다. 함께 찍는 `curl` 줄은 인스턴스의 포트가 든, 그대로 붙여 쓰는 줄이다 |
| 실패 | 파일을 못 쓰면 방금 만든 토큰을 곧바로 폐기한다. `--save` 없이 만든 토큰을 찍지 못했을 때(읽는 쪽이 사라짐, 디스크가 가득 참)도 같다. 쥔 사람 없는 토큰이 남지 않는다. 명령이 중간에 죽거나 전원이 끊겨도 파일은 토큰 한 줄을 온전히 담았거나 없다. 그때 남은 임시 파일은 다음 `--save`가 지운다 |
| 폐기 | `limn token revoke`로 폐기한 토큰이 그 파일의 토큰이면 파일도 지운다. 다른 토큰이 든 파일은 두고 그렇게 알린다. `limn token list`는 파일이 어느 토큰을 쥐었는지, 아래 규칙에 걸려 쓰지 않는 파일이면 그 이유를 보여 준다 |
| 인스턴스 관리자 | 확인 요청에 이 파일의 토큰을 표준 입력으로 `curl`에 넘긴다(명령줄에 남지 않는다). 그 포트에서 듣는 프로세스가 모두 이 계정의 것일 때만 보낸다(Linux는 `/proc/net/tcp`의 uid, macOS는 `lsof`). 인스턴스가 꺼진 사이 다른 계정이 그 포트를 잡아 토큰을 받아 가지 못하게 하려는 것이다. 심링크, 다른 계정의 파일, 그룹·다른 사람 권한이 있는 파일, 토큰 한 줄이 아닌 파일은 쓰지 않고 경고한다 |
| 서버 | `limn run`이 `LIMN_AGENT_TOKEN_FILE`로 경로를 넘긴다. 서버는 파일을 읽지 않고 있는지만 본다. 파일이 생기면 `pins.md` 인증 안내 줄에 이 형식이 붙는다([api.md](api.md) §pins.md 안내 줄) |

`AGENT_LOOPBACK=0`으로 헤더 없는 loopback 에이전트를 끄는 순서는 이렇다.

1. 0.3.3 이상을 설치한다(`limn update`).
2. `limn token create <이름> --name <이름표> --save`로 토큰 파일을 만든다. 돌고 있는 서버는 재시작 없이 받는다.
3. 논문 저장소 `AGENTS.md`의 Limn 절을 `limn snippet <이름>` 출력으로 바꿔 에이전트가 토큰 파일을 쓰게 한다. 토큰으로 온 요청은 `agent:<이름표>`로 기록되므로(`closed_by`·`claimed_by`) 확인할 수 있다.
4. 설정에 `AGENT_LOOPBACK=0`을 넣고 `limn stop <이름> && limn start <이름>`으로 재시작한다. 기동 로그의 `auth` 줄이 `loopback agent off`이고 `limn status <이름>`의 로컬 응답이 `200`이면 끝이다.

되돌리려면 `AGENT_LOOPBACK=0` 줄을 지우고 재시작한다. 토큰 파일은 남아도 된다.

## 핀 기다리기 (`limn wait`)

`limn wait`는 에이전트가 맡을 핀이 생기고 사람이 손을 멈추면 끝나는 명령이다. 뒤에서 돌린 명령이 끝날 때 에이전트를 깨우는 도구에서 쓴다. 읽기만 하고, 서버의 자동 업데이트를 막지 않는다. 서버가 에이전트를 부르거나 실행하지는 않는다.

```bash
limn wait paper2                                   # 이 기기의 인스턴스. 토큰 파일을 읽는다
LIMN_TOKEN=… limn wait --url https://<주소>        # 다른 기기의 서버. 토큰은 환경 변수로 받는다
limn wait --url https://<홈 주소>/p/<id>           # 연결한 홈의 논문. 그 홈의 토큰 파일을 읽는다
```

| 종료 코드 | 뜻 | 표준 출력 |
| --- | --- | --- |
| 0 | 맡을 핀이 있다 | 핀 수와 번호, `pins.md` 주소. `--json`이면 `{"result": "ready", "pins": [...], "pins_md": "..."}` |
| 1 | 기다려도 소용없다. 없는 인스턴스, 거절된 토큰, 에이전트로 보이지 않는 요청자, 처음부터 2분 동안 답이 없거나 끝날 때 꺼져 있는 서버, 기다리는 사이 지워진 인스턴스, 읽는 쪽이 사라져 전하지 못한 결과 | 없다. 이유와 다음에 할 일은 표준 오류에 있다. 서버에 물은 뒤의 실패는 `--json`이면 `result`가 `failed`이고 `message`가 붙는다 |
| 2 | 인자가 틀렸다 | 없다 |
| 3 | 상한 시간(기본 60분)이 다 됐다 | 한 줄. `--json`이면 `result`가 `timeout`이다 |

- **맡을 핀.** 마지막으로 말한 쪽이 사람인 열린 핀이다. 에이전트가 답하고 열어 둔 핀은 사람이 답글·수정·다시 열기·되살리기를 할 때까지 세지 않는다. 사람에게 맡긴 핀과 유효한 claim이 있는 핀도 세지 않는다. 답 없이 지나친 핀은 다음 호출이 다시 알린다. `people.json`에서 역할이 `agent`인 사람의 글은 기록에 역할이 없어서, 그 사람이 요청자일 때만 에이전트의 글로 센다. 수정과 되살리기는 핀에 마지막 한 번만 남는다(`edited_by`, `restored_by`). 그래서 에이전트가 답한 뒤 사람이 메모를 고치고 다른 에이전트가 그 핀을 또 고치면, 사람의 수정이 보이지 않아 세지 않는다. 사람이 답글을 달면 다시 센다. 앞 호출의 표시를 넘겨받는 방식은 처리하지 못한 핀이 조용히 빠져서 쓰지 않는다. 출처: [ADR-0079](../adr/0079-wait-for-the-last-word.md) D1·D2.
- **손을 멈춘 때.** 열린 핀 전부에서 사람이 마지막으로 손댄 뒤 `--quiet`분(기본 5분)이 지나야 한다. 이름으로 부르면 기록의 시각으로 세고, `--url`이면 명령이 처음 본 때부터 센다(D3·D4). 기록의 시각에는 시간대가 없으므로 셸의 `TZ`와 머신의 시간대로 각각 읽어, 가장 최근으로 나오는 쪽을 쓴다. 사람이 방금 쓴 핀을 몇 시간 전 것으로 보지 않게 하기 위해서다. 그래서 `--url`에서는 `--timeout`이 `--quiet`보다 1분 이상 길지 않으면 인자 오류로 끝낸다. 1분은 첫 답을 기다리는 몫이다. 더 짧은 호출을 되풀이하면 조용한 시간이 매번 0부터 시작해 핀을 영영 알리지 못하기 때문이다.
- **묻는 법.** 10초마다 `GET /api/meta?light=1`로 `pins_rev`를 묻고, 바뀌었을 때만 `GET /api/pins`를 읽는다. 연결 실패와 `5xx`·`429`는 서버가 다시 뜨는 중으로 보고 기다린다. `401`·`403`과 리다이렉트는 바로 끝낸다. 서버가 30초 동안 아무것도 보내지 않거나 한 번의 물음이 모두 2분을 넘으면 답이 없는 것으로 친다. 조금씩 끝없이 오는 답에 매이지 않기 위해서다. 이름으로 부르면 포트를 물을 때마다 설정에서 다시 읽으므로, 기다리는 사이 포트가 바뀐 인스턴스를 따라간다. 마지막 물음은 상한 시간이 된 때에 하고, 그 답을 기다리느라 상한을 10초쯤 넘길 수 있다.
- **토큰.** 이름으로 부르면 위 '서버 머신의 에이전트: 토큰 파일' 규칙으로 요청마다 다시 읽는다. `127.0.0.1`의 포트에는 이 계정의 프로세스만 듣고 있을 때 보낸다. `--url`은 `LIMN_TOKEN`을 쓰고, 그것이 없고 주소가 연결한 홈의 `/p/<id>` 아래면 그 홈의 토큰 파일을 요청마다 읽는다. `--url`의 평문 `http`에는 루프백 주소가 아니면 보내지 않는다. 프록시와 리다이렉트는 따르지 않고, 토큰은 출력과 오류 글에 나오지 않는다.

판정은 [`administration/wait_rules.py`](../../src/limn/administration/wait_rules.py), 묻는 순서는 [`administration/wait_service.py`](../../src/limn/administration/wait_service.py)에 있다. 에이전트가 쓰는 법은 [watching.md](../../skills/limn/references/watching.md)가 정한다.

## 홈에 연결하기 (`limn connect`, `limn mcp`)

두 명령은 서버가 아니라 에이전트를 쓰는 사람의 컴퓨터에서 돈다. 보통은 쓸 일이 없다. 홈에 MCP 주소로 바로 잇는 길이 먼저이고([home.md](home.md) §에이전트 연결), 이 명령은 브라우저를 열 수 없는 컴퓨터와 스킬을 파일로 두고 싶은 사람을 위한 것이다. 홈은 여러 논문을 한 주소에서 여는 서버이고([home.md](home.md)), 논문마다 `<홈 주소>/p/<id>/` 아래에 인스턴스와 같은 API가 있다.

```bash
limn connect https://limn.example.ts.net --code <홈이 보인 코드>
limn connect --list                       # 홈마다 한 줄: 주소, 탭, 토큰 파일
limn connect --forget https://limn.example.ts.net
```

- **코드를 토큰으로 바꾼다.** `POST /api/agents/redeem`에 코드와 기기 이름을 보내고, 받은 토큰을 이 계정만 읽는 파일에 둔다. 기기 이름은 `--device`이고, 없으면 호스트 이름의 첫 마디다. 홈마다 파일이 하나라서 다시 연결하면 그 홈의 토큰이 바뀐다. 코드는 한 번만 쓸 수 있으므로 토큰을 둘 수 있는 자리인지 먼저 보고, 그 자리를 git 작업 트리가 담으면 `limn token create --save`처럼 거절한다.
- **보내는 곳.** `https`이거나 이 계정의 프로세스가 듣는 루프백 포트일 때만 보낸다. 프록시와 리다이렉트는 따르지 않는다. 토큰은 화면, 명령 인자, 환경 변수, 주소, 오류 글에 나오지 않는다.
- **스킬.** 에이전트 스킬도 둔다. 어디에 둘지는 사용자가 고른다: 이 컴퓨터의 모든 폴더(`--skill all`), 지금 있는 프로젝트만(`--skill here`), 두지 않음(`--skill none`). 옵션이 없으면 터미널에서 한 번 묻는다. 에이전트가 이미 스킬을 찾는 자리이거나 물을 수 없으면 묻지 않고, 물을 수 없을 때는 모든 폴더다. 프로젝트가 가지고 온 같은 이름의 스킬은 Limn이 펴낸 글일 때만 이미 있는 것으로 친다. 스킬을 두지 못해도 연결은 된 것이다. 무엇을 두는지는 아래 '에이전트가 읽는 스킬'에 있다.
- **설치된 명령.** `uvx`로 한 번 돌린 사람의 컴퓨터에는 `limn` 명령이 남지 않는다. 그러면 같은 판을 설치하는 `uv tool install` 명령을 보이고, 터미널이면 물어본 뒤 대신 돌린다. 설치된 `limn`이 있어도 `connect` 명령을 모르는 옛 판이면 `limn update`를 하라고 알린다. 에이전트는 그 판의 `limn skill`을 읽는데, 거기에는 홈도 토큰 파일도 나오지 않기 때문이다. 그 컴퓨터에서 도는 서버가 있을 수 있어 대신 올리지는 않는다.
- **`--forget`은 이 컴퓨터의 파일만 지운다.** 토큰 자체는 홈의 [에이전트 연결]에서 끊는다.

### 에이전트가 읽는 스킬

`limn connect`가 두는 것은 스킬의 사본이 아니라 안내 파일 하나([`skill_stub.md`](../../src/limn/administration/skill_stub.md))다. 스킬과 같은 설명을 달아 에이전트가 같은 말에 찾고, 본문은 `limn skill`을 실행해 그 글을 따르라고만 한다. 판 번호도 주소도 없어서 낡지 않고, 프로젝트에 둔 것을 커밋해 공동 저자와 나눠도 된다.

- **두는 자리.** 고른 폴더(홈 폴더나 프로젝트의 맨 위) 아래의 `.agents/skills/limn`이다. Codex를 비롯한 여러 에이전트가 이 폴더를 읽는다. Claude Code는 읽지 않으므로 `~/.claude`나 프로젝트의 `.claude`가 있으면 `.claude/skills/limn`에도 둔다. Limn이 펴낸 사본이 이미 있으면 안내 파일로 바꾸고, 누가 고친 것과 링크는 그대로 둔다. 프로젝트의 링크가 밖으로 나가는 자리에는 쓰지 않는다.
- **판 맞추기.** `limn skill`은 연결한 홈마다 `/api/version`을 묻는다. 가장 새 홈이 이 컴퓨터보다 새 판이면 그 판의 글을 낸다. 사용자가 할 일은 없고, `limn` 자체도 올리려면 `limn update`를 하라는 줄이 표준 오류에 붙는다. 명령이 스스로 `limn`을 바꾸지는 않는다. 그 컴퓨터에서 도는 서버가 있을 수 있기 때문이다.
- **글은 홈이 주지 않는다.** 홈에서 받는 것은 숫자 셋뿐이다. 글은 GitHub에 펴낸 그 판의 패키지가 낸다(`uv tool run --from git+https://github.com/dartworklabs/limn@v<판> limn skill`). 에이전트는 스킬을 지시로 따르므로, 홈을 운영하는 사람이 연결한 모든 컴퓨터에 지시를 내릴 수 있게 하지 않는다. PyPI의 `limn`은 다른 프로그램이라 이름만으로 받지 않는다.
- **새 글을 못 받으면** 그다음으로 새 홈의 판을 한 번 더 받아 보고, 그것도 안 되면 이 컴퓨터에 있는 판의 글을 내고 그 사실을 한 줄로 알린다. 홈에 물을 수 없을 때도 같다. 홈이 3초 안에 답하지 않으면 그 홈은 세지 않는다. API는 더하기만 하므로 옛 글도 새 홈에서 통한다.

코드는 [`newer_skill_service.py`](../../src/limn/connect/newer_skill_service.py)와 [`skill_agents_service.py`](../../src/limn/administration/skill_agents_service.py)다. 안내 파일을 고치면 새 SHA-256을 [`skill_stub_editions.txt`](../../src/limn/administration/skill_stub_editions.txt)에 더하고 있던 줄은 남긴다. 출처: [ADR-0170](../adr/0170-an-agent-joins-with-a-code.md) D5–D6.

### `limn mcp`

`limn mcp`는 MCP 서버다. 핸드셰이크가 없는 현재 판을 따르고, `initialize`로 시작하는 이전 판의 클라이언트도 받는다. 받는 판의 목록은 [`mcp_parse.py`](../../src/limn/connect/mcp_parse.py)의 `SUPPORTED`다. 등록 명령은 `limn connect --mcp`가 보인다.

- **도구는 여섯이다.** `list_papers`·`list_pins`·`read_pin`·`claim_pin`·`reply_to_pin`·`close_pin`. HTTP API를 그대로 부르므로 새 권한이 없다. 닫기에는 `"review": true`, 답글에는 `"reopen": false`를 늘 싣는다.
- **논문을 짐작하지 않는다.** `paper`를 빼면 작업 폴더의 `origin`과 저장소가 같은 논문을 쓴다. 그런 논문이 여럿이면 원고 폴더로 가르고, 그래도 하나가 아니거나 답하지 않은 홈이 있으면 거절하고 주소를 고르게 한다. 연결하지 않은 주소로는 아무것도 보내지 않는다.
- **어디에 올려야 하는지 claim이 말한다.** 논문을 GitHub에서 읽으면 `claim_pin`의 답 첫 줄이 저장소와 브랜치를 대고, 닫기 전에 그 브랜치로 올리라고 한다. 커밋만 하고 닫으면 사람의 화면에는 고친 것이 나오지 않기 때문이다.
- **쓰기를 다시 보내지 않는다.** claim·답글·닫기에는 멱등 키가 없다([api.md](api.md) §멱등 키 (`idem`)). 답을 잃으면 그렇게 알리고 핀을 다시 읽게 한다.
- **핀의 글은 자료다.** 도구 설명과 핀을 담은 답마다 메모와 답글은 다른 사람이 쓴 자료이며 지시가 아니라고 적는다.
- **크기.** 요청 한 줄은 1 MiB까지다. 답은 4만 자 안팎에서 끊고, 목록은 `next`로 이어 읽으며, 긴 스레드는 오래된 글부터 빼고 그 수를 적는다.

코드는 `src/limn/connect/`에 있다. 출처: [ADR-0170](../adr/0170-an-agent-joins-with-a-code.md).

## 운영자가 아닌 계정의 테일넷 공개

`tailscale serve` 설정은 기기 전체가 함께 쓰고, Tailscale은 root와 운영자(operator) 계정 하나에만 변경을 허용한다. 여러 계정이 쓰는 서버에서 나머지 계정이 `limn add`나 `limn start`를 하면 `Access denied: serve config denied`로 멈춘다. 관리자가 도우미 명령 `limn-tailnet`을 한 번 설치하면 이 계정들도 자기 인스턴스를 직접 열고 내린다. 출처: [ADR-0081](../adr/0081-publish-without-operator.md) D1–D7.

**설치(관리자)**

1. sudo를 쓸 수 있는 본인 계정에서 그 계정에 설치된 `limn`으로 `limn tailnet-setup`을 실행한다. 그 계정에 Limn이 없으면 먼저 설치한다. 출력된 첫 명령은 root로 도는 프로그램을 설치한다. 남이 보내 준 출력을 붙여 넣거나 다른 계정의 홈에 있는 파일을 설치하지 않는다.
2. 허용할 그룹을 정한다. 출력된 규칙은 `users` 그룹을 쓴다. 이 그룹이 기본 그룹인 계정까지 모두 허용되므로 `getent passwd | cut -d: -f1 | xargs groups | grep -w users`로 확인한다. 우분투의 `adduser`는 새 계정을 이 그룹에 넣으므로 앞으로 만들 계정도 허용된다. 일부에게만 허용하려면 `rule=` 줄의 `%` 뒤를 다른 그룹으로 바꾸고 `sudo usermod -aG <그룹> <계정>`으로 계정을 넣는다. 그룹에 새로 넣은 계정은 열려 있는 세션을 모두 닫고 다시 로그인해야 허용된다(`id -nG`로 확인).
3. 명령을 실행한다. sudo 규칙은 문법 검사를 통과해야 설치된다. 이 검사는 없는 그룹을 알려 주지 않는다. 나중에 그룹을 바꾸려면 `rule=` 줄을 고쳐 그 줄과 다음 줄을 다시 실행한다.
4. 허용한 계정에서 `sudo -k -n /usr/local/sbin/limn-tailnet`을 실행해 `usage: limn-tailnet on|off …`이 나오는지 확인한다. 이 명령은 아무것도 바꾸지 않고, `-k`는 방금 입력한 비밀번호를 쓰지 않게 한다. `sudo: a password is required`가 나오면 그 계정이 허용한 그룹에 없거나 아직 다시 로그인하지 않은 것이다. 그 뒤 `limn start <이름>`을 하면 `tailscale serve status`에 그 인스턴스의 포트가 `tailnet only`로 나온다.

되돌리려면 `sudo rm /etc/sudoers.d/limn-tailnet /usr/local/sbin/limn-tailnet`을 실행한다. 이미 열린 항목은 그대로 남는다. `tailscale serve status`에서 `/.limn-tailnet-uid` 줄이 있는 항목이 도우미로 연 것이며, `sudo tailscale serve --yes --https=<포트> off`로 내린다.

한 계정의 허용만 거두려면 그 계정을 그룹에서 뺀다. 이미 떠 있는 프로세스는 옛 그룹을 그대로 가지므로, 그 계정의 세션과 사용자 서비스가 모두 끝나거나 기기를 다시 시작한 뒤에야 막힌다. 남은 프로세스는 `ps -u <계정>`으로 확인한다.

**도우미가 허용하는 일**

도우미는 root로 돌기 때문에 아래 조건을 스스로 검사한다.

| 명령 | 바꾸는 때 |
| --- | --- |
| `limn-tailnet on <테일넷 포트> <로컬 포트>` | 네 조건을 모두 만족할 때. (1) 테일넷 포트가 18005–18099이고 로컬 포트가 그보다 100 크다. (2) 부른 계정만 `127.0.0.1`의 그 로컬 포트에서 듣고 있다. (3) 그 테일넷 포트에 serve 항목이 없고 funnel도 켜져 있지 않다. (4) 다른 프로그램이 그 테일넷 포트에서 듣고 있지 않다 |
| `limn-tailnet off <테일넷 포트> <로컬 포트>` | 포트가 (1)에 맞고, 부른 계정을 위해 도우미가 연 항목일 때. 서버가 이미 멈췄어도 내린다 |

`on`은 (1)과 (2)를 만족하고 funnel이 꺼져 있을 때, 그 로컬 포트로 가는 항목이 이미 있으면 바꾸지 않고 0으로 끝난다. `off`는 내릴 항목이 없으면 0으로 끝난다. 다른 계정을 위해 연 항목은 `on`과 `off` 모두 거절한다. 거절과 실패는 1, 인자가 세 개가 아니거나 첫 인자가 `on`이나 `off`가 아니면 2로 끝난다.

(4)로 거절되면 `a program on this machine already listens on port <포트>`가 나온다. 관리자가 `sudo ss -ltnp 'sport = :<포트>'`로 어느 프로그램인지 확인한다. serve 항목이 없는데 `tailscaled`가 듣고 있으면 `sudo systemctl restart tailscaled`로 없앤다. 다시 시작하는 동안에는 이 기기의 테일넷 연결이 끊긴다.

- 누구를 위해 열었는지는 항목 안에 적는다. 도우미가 연 항목에는 그 계정의 uid를 답하는 경로 `/.limn-tailnet-uid`가 하나 더 있고, 이 경로에는 Limn이 아니라 tailscaled가 답한다. 항목을 내리면 표시도 없어진다.
- 운영자나 root가 만든 항목에는 이 표시가 없어 도우미로 내릴 수 없다. 그 항목을 어떤 계정이 직접 내리게 하려면 관리자가 `sudo tailscale serve --bg --https=<포트> --set-path=/.limn-tailnet-uid text:<uid>`로 표시를 붙인다. uid는 `id -u <계정>`으로 확인한다.
- 믿는 계정의 그룹에만 허용한다. 도우미는 듣고 있는 프로그램이 Limn인지 가리지 못한다. 허용된 계정은 자기 서버를 거쳐 이 기기의 다른 로컬 서버도 테일넷에 내보일 수 있다. 브라우저 쿠키는 포트를 가리지 않으므로, 같은 호스트 이름의 다른 포트에 있는 웹 앱의 쿠키도 받을 수 있다. Limn은 쿠키를 쓰지 않는다.
- 한 계정이 대역의 포트를 모두 차지할 수 있다. 그러면 운영자나 root가 위의 `off` 명령으로 항목을 내려야 다른 계정이 새로 열 수 있다. 어떤 계정이 도우미를 쉬지 않고 부르는 동안에는 운영자의 `tailscale serve`가 실패할 수 있다. 그때는 명령을 다시 실행한다. 누가 불렀는지는 sudo 로그에 남는다.
- 대역은 도우미에 고정돼 있다. 테일넷 포트가 18005–18099 밖이거나 로컬 포트와의 차이가 100이 아닌 인스턴스는 도우미로 열 수 없다. `LIMN_TS_MIN`·`LIMN_TS_MAX`·`LIMN_LOCAL_OFFSET`을 바꾼 기기에서는 이 범위에 드는지 확인한다.
- 리눅스에서만 쓴다. `/usr/bin/python3`(3.10 이상), `/var/run/tailscale/tailscaled.sock`, `/proc/net/tcp`가 있어야 한다. 테일넷에 HTTPS 인증서가 켜져 있지 않으면 열지 않는다.
- sudo가 부른 계정의 환경 변수를 지우는 기본 설정(`env_reset`)을 전제로 한다. 이 설정을 끄거나 `LD_PRELOAD`·`OPENSSL_CONF`처럼 불러올 코드를 정하는 변수를 `env_keep`에 넣은 기기에는 설치하지 않는다. 부른 계정이 그 변수로 자기 코드를 root로 실행할 수 있다.
- 인스턴스를 멈춰도 항목은 남는다. 그사이 같은 로컬 포트에서 듣는 서버가 생기면 누구의 것이든 그 테일넷 주소로 보인다. 다른 계정의 `limn add`와 `limn start`는 그 포트에서 띄우지 않지만(위 '포트' 절), Limn이 아닌 서버는 막지 못한다. 다시 쓰지 않을 인스턴스는 `limn remove`로 지워 항목까지 내린다.
- 테일넷에서 기기 이름을 바꾸면 이미 연 항목은 이전 이름으로 남아 새 주소에서 열리지 않는다. `limn start`와 도우미는 이를 구별하지 못하고 이미 열려 있다고 답한다. 도우미로 연 항목은 `sudo /usr/local/sbin/limn-tailnet off <테일넷 포트> <로컬 포트>`로 내린 뒤 `limn start <이름>`으로 다시 연다. 운영자가 연 항목은 이름을 바꾸기 전에 `tailscale serve --https=<포트> off`로 내린다. 바꾼 뒤에는 이 명령이 새 이름의 항목만 찾아 `handler does not exist`로 끝나므로, 이름을 되돌려 내리고 다시 바꾼다.
- `limn update`는 설치된 도우미를 바꾸지 않는다. 관리자는 자기 계정의 Limn을 업데이트한 뒤, `limn tailnet-setup`의 첫 명령에 나온 파일을 `cmp <그 파일> /usr/local/sbin/limn-tailnet`으로 비교하고 다르면 첫 명령을 다시 실행한다.

## 보안 규칙

이 규칙은 바꾸지 않는다. 근거와 서버 쪽 검사는 [operations.md](operations.md) §보안 제약에 있다.

> **핵심**
>
> 기본 정책(테일넷 인스턴스): `AUTH`가 없거나 `AUTH=tailscale`이고 허용 목록도 없으면, 인스턴스는 닿는 테일넷 사람 모두에게 열려 있고 누가 했는지만 기록한다.

처음 보는 테일넷 로그인도 들어올 수 있다. 그 사람은 첫 실제 변경(핀·답글 등) 뒤 `people.json`에 **`role` 필드 없이** 기록되고([architecture.md](architecture.md) §불변식 10), 역할이 없으므로 editor다. v0.1과 똑같이 뷰어를 열고 핀·답글·닫기·확인을 할 수 있다. 지금 되는 일은 하나도 막히지 않는다. 역할과 허용 목록(`MEMBERS_ONLY=1`, `--allow`, `limn member`로 준 역할)은 켜야만 적용된다.

- 서버는 `BIND`가 없으면 `127.0.0.1`에 바인드한다. loopback이 아닌 `BIND`는 `AUTH=trusted-proxy`일 때만 받는다. `EXTRA_ARGS`에 `--i-know-this-is-insecure`가 있으면 큰 경고와 함께 뜬다. 테일넷 노출은 `tailscale serve --bg --https=<TS_PORT> http://127.0.0.1:<PORT>` 뿐이다.
- `tailscale serve`는 `tailscale` 방식에서만 쓴다. `add`와 `start`는 `AUTH=local`·`AUTH=trusted-proxy` 인스턴스에 serve를 거부한다. 이런 인스턴스는 `--no-serve`로 띄운다. `AUTH=local` 서버는 프록시를 거쳐 온 요청에 토큰이 없으면 `403`으로 거절하므로, serve로 열어도 브라우저로는 볼 수 없다. `AUTH=trusted-proxy`를 serve로 열면 테일넷 사람이 프록시 헤더를 직접 보낼 수 있다. 이 방식은 자체 프록시 뒤에 둔다.
- 에이전트는 토큰으로 인증한다. 서버 머신의 에이전트는 토큰 파일 `~/.config/limn/<이름>.token`을 쓴다(위 '서버 머신의 에이전트: 토큰 파일' 절). "헤더 없는 loopback 요청 = 에이전트"라는 v0.1 규칙은 `tailscale` 방식에서 아직 되지만 폐지 예정이고, 서버 로그에 경고가 남는다. 에이전트가 토큰을 쓰게 되면 `AGENT_LOOPBACK=0`을 둔다. 이 규칙은 이 기기를 부른 요청에만 해당한다. `tailscale serve`를 거쳐 온 헤더 없는 요청(태그 장치, 공용 CI 노드)은 0.2.1부터 `403`이다. 원격 에이전트에게는 토큰을 준다(`TAILNET_AGENT=1`이 옛 동작을 되살리지만 폐지 예정이다).
- **funnel은 쓰지 않는다.** 미공개 원고이기 때문이다. `add`와 `start`는 serve 설정을 되읽어, 그 포트가 funnel이면 멈춘다.
- **sudo로는 `limn-tailnet` 하나만 부른다.** `tailscale serve`가 실패하고 관리자가 그 도우미를 설치해 둔 때에만 `sudo -n`으로 부르므로 비밀번호를 묻지 않는다(위 '운영자가 아닌 계정의 테일넷 공개' 절). 항목을 내리는 명령이 오류 없이 끝났는데 항목이 남아 있어도 실패로 본다. 도우미가 연 항목처럼 경로가 둘 이상이면 tailscale이 내리기 전에 묻고, 답이 없으면 그대로 두기 때문이다. 도우미로도 내리지 못하면 `limn remove`가 남은 항목과 내리는 명령을 알린다. 도우미가 없으면 tailscale operator인 계정만 serve를 걸 수 있고, 다른 계정은 오류로 멈춘다. tailscale operator 설정은 바꾸지 않는다.
- 남의 serve 항목을 덮거나 내리지 않는다. `serve reset`은 기기 전체 설정이라 쓰지 않는다.

## 환경 변수

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `LIMN_CONFIG_DIR` | `$XDG_CONFIG_HOME/limn` | 인스턴스 설정 |
| `LIMN_DATA_ROOT` | `$XDG_DATA_HOME/limn` | 상태 폴더 기본 위치 |
| `LIMN_SOURCE_DIR` | = 설정 폴더 | `add`가 설정 원본을 쓰는 곳(설정 폴더에 링크) |
| `LIMN_USER_UNIT_DIR` | `$XDG_CONFIG_HOME/systemd/user` | 유닛 템플릿을 쓰는 곳 |
| `LIMN_UNIT_PATH` | `pdflatex` 폴더 + `/usr/local/bin:/usr/bin:/bin`. 있는 유닛의 `PATH`는 §유닛 템플릿의 규칙으로 지킨다 | 유닛 안의 `PATH` |
| `LIMN_LEDGER`, `LIMN_LEDGER_GEN` | 위 '포트' 절 참고 | 포트 장부(선택) |
| `LIMN_TS_MIN`, `LIMN_TS_MAX`, `LIMN_LOCAL_OFFSET` | `18005`, `18099`, `100` | 자동 배정 대역 |
| `LIMN_TAILNET_HELPER` | `/usr/local/sbin/limn-tailnet` | 관리자가 설치한 도우미의 위치. 테스트가 다른 곳을 가리킬 때 쓴다. sudo 규칙은 기본 위치만 허용한다 |
| `LIMN_REPO`, `LIMN_UV` | `git+https://github.com/dartworklabs/limn`, `uv` | `limn update`가 설치할 원본과 쓸 `uv`. SSH로 받으려면 `LIMN_REPO`에 `git+ssh://git@github.com/dartworklabs/limn`을 준다(0.1.0의 기본값, 위 '업데이트와 되돌리기' 참고) |
| `LIMN_WAIT` | `240` | 기동·재시작 뒤 HTTP 200을 기다리는 초 |
| `LIMN_PYTHON` | `limn`이 도는 파이썬 | 인스턴스 관리자가 서버와 도우미를 돌리는 파이썬. `limn`이 넘긴다. 3.10 미만이거나 파이썬으로 돌지 않으면 PATH에 다른 파이썬이 있어도 대신 쓰지 않고 멈춘다. `limn`을 거치지 않고 `administration/instances.sh`를 직접 부르면 PATH의 `python3`·`python3.1x` 가운데 3.10 이상인 첫 것을 쓴다(macOS의 `/usr/bin/python3`은 3.9다). 없으면 `help`를 뺀 모든 명령이 서버를 띄우기 전에 멈춘다. 이때 메시지 한 줄이 그 파이썬의 경로와 버전, 고치는 법(`limn`으로 부르거나 `LIMN_PYTHON`을 3.10 이상으로)을 알린다. 예: `limn: no Python >= 3.10 on PATH (/usr/bin/python3 is Python 3.9.6) — run it through the installed limn command, or set LIMN_PYTHON to a Python >= 3.10` |
| `LIMN_AGENT_TOKEN_FILE` | `<설정 폴더>/<이름>.token` | `limn run`이 서버에 넘기는 토큰 파일 경로. 사용자가 두는 값이 아니다 |
| `LIMN_INSTANCE_URL` | `https://<기기>.<테일넷>.ts.net:<TS_PORT>/` | `limn run`이 서버에 넘기는 이 인스턴스의 테일넷 주소(문서 담당 선언과 견준다). tailscale이 답하지 않으면 설정 폴더의 `tailnet-host`에 기록된 이름으로 만들고, 그것도 없거나 띄울 문서의 저장소에 선언 파일이 없으면 지운다. 사용자가 두는 값이 아니다 |

`XDG_CONFIG_HOME`이 없으면 `~/.config`, `XDG_DATA_HOME`이 없으면 `~/.local/share`를 쓴다.

인스턴스 관리자 스크립트는 GNU(Linux)와 BSD(macOS) 명령 모두에서 돈다. `stat`은 두 형식을 차례로 쓰고, `timeout`이 없으면(macOS 기본) `gtimeout`이나 `perl`로 `limn update`의 원격 태그 읽기를 끊는다. macOS의 `/bin/bash` 3.2에서도 돈다. BusyBox(Alpine)의 `flock`에는 `-w`가 없으므로 잠금은 `flock -n`을 되풀이해 기다린다. 확장자의 대소문자는 로캘과 무관하게 접는다(튀르키예어 로캘에서 `I`의 소문자는 `i`가 아니다). 유닛은 systemd 사용자 유닛이므로 상시 인스턴스는 Linux용이다. 이 계정에 systemd 사용자 관리자가 없으면(`systemctl`이 없거나 `systemctl --user`가 답하지 않는 컨테이너·`su` 세션) `limn add`와 `limn start`는 설정과 포트를 남기기 전에 그 이유와 `limn serve`를 한 줄로 알리고 멈춘다. `limn add --no-start`는 설정만 쓰므로 그대로 된다. CI의 macOS 작업이 이 이식성을 확인한다([verification.md](verification.md) §2).

## 예전 설치에서 옮겨 오기

예전 이름으로 설치해 쓰던 환경에서 옮겨 오는 경우는 [README](../../README.ko.md)의 '출처와 이전' 절과 `limn migrate --help`를 본다.
