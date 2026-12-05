# 한 문서는 한 인스턴스가 띄운다 — 저장소가 선언하는 문서 담당

> **상태: 승인됨 (2026-12-05, 소유자 결정 — #559).** 이슈 [#559](https://github.com/dartworklabs/limn/issues/559). 소유자가 목표, 선언 파일의 자리와 모양, 문서의 식별, "이 인스턴스"의 뜻, 막는 자리, 우회, 범위 밖을 정했다. 못 쓰는 선언 파일을 서버가 어떻게 다루는지, 서버가 자기 주소를 어떻게 아는지는 맡겼고 여기서 정한다(§내가 정한 것). 결정 기록은 [ADR-0058](../../adr/0058-document-claims.md).

## 문제

Limn은 원고 폴더 하나를 인스턴스 하나가 띄운다고 가정하지만 그것을 막지 않는다. 같은 원고를 다른 계정, 다른 체크아웃, 다른 기기가 각자 `limn add` 하면 인스턴스가 둘이 되고 핀이 둘로 갈라진다. 사람은 어느 주소에 핀을 꽂았는지 기억해야 하고, 에이전트는 자기가 본 주소의 핀만 처리한다. `limn add` 의 "같은 원고 폴더" 경고는 같은 기기의 같은 설정 디렉터리 안에서만 보이고, 체크아웃 경로가 다르면 그것도 없다.

## 의도와 왜

한 문서의 핀은 한 곳에 모여야 한다. 어느 인스턴스가 그 문서를 맡는지는 문서와 함께 버전 관리되는 저장소가 말하는 것이 가장 자연스럽다 — 공동 저자 모두가 같은 답을 본다. Limn은 그 선언을 읽고, 선언과 어긋나는 인스턴스를 시작하지 않는다.

## 목표

- 한 문서는 계정·체크아웃·기기와 상관없이 인스턴스 하나가 띄운다. 우회를 명시할 때만 예외다.
- 기준은 **문서 파일**이다. 원고 폴더가 아니다.
- 선언이 없는 저장소와 저장소 밖의 원고는 지금과 똑같다.
- 막을 때는 어디에 핀을 꽂으면 되는지(주소·이름)와 다음 할 일을 말한다.
- 에이전트는 인스턴스를 다시 쓰거나 띄우기 전에 선언을 읽는다.

## 비목표

- 접근 제어. 선언은 누가 볼 수 있는지와 무관하다.
- 핀 동기화. 갈라진 핀을 합치지 않는다.
- 담당 인스턴스를 최신으로 유지하기(#558, ADR-0059 쪽 일).
- 뷰어 변경. 화면은 그대로다.
- 실행 중 감시. 선언은 시작할 때와 `limn doc add` 에서만 본다.

## 안티목표 (이것이 되면 기술적으로 작동해도 실패다)

- 누가 선언 파일에 오타를 커밋했다고 담당 인스턴스가 조용히 내려간다.
- 막는 메시지가 무엇이 막았는지만 말하고, 어디에 핀을 꽂아야 하는지 말하지 않는다.
- 선언 없는 사용자의 `limn add` 가 느려지거나 출력이 바뀐다(마지막 안내 한 줄 말고).
- 에이전트 계약의 기존 필드가 바뀐다.

## 제약

- 서버 런타임은 표준 라이브러리만 쓴다. 새 의존성, 새 상태 디렉터리 파일, 새 백그라운드 스레드가 없다.
- git은 `limn/platform/git.py` 로만 부른다. 이 설계는 git을 부르지 않는다(§저장소 뿌리).
- 시작 거절은 `StartupRefused` 값이고, 프로세스를 끝내는 곳은 `server.main()` 하나다.
- 모듈의 역할은 파일 이름이 정한다(`tools/check_fitness.py`). 기능끼리는 import하지 않는다(`tools/check_boundaries.py`).
- 에이전트 계약은 더하기만 한다.

## 현재 권위와 상태

| role | path | 내용 |
| --- | --- | --- |
| 인스턴스 | `docs/handbook/instances.md` §동시 실행 | 같은 원고 폴더를 보는 두 인스턴스는 `limn add` 가 경고만 한다 |
| 인스턴스 | `docs/handbook/instances.md` §유닛 템플릿 | `ExecStart=limn run %i`, `Restart=on-failure`, `RestartSec=3`. `limn run` 이 설정을 검사하고 서버를 exec한다 |
| 실행 인자 | `docs/handbook/operations.md` §실행 인자 | `--public-host` 는 `이름[:포트]`, 그 이름의 `https` Origin(포트 생략 시 443)을 받는다 |
| 구조 | `docs/handbook/architecture.md` §불변식 | 원고 트리 밖의 파일은 읽지 않는다. 원고 파일은 검사된 읽기로만 연다 |
| 계약 | `docs/handbook/api.md` §판정 낱말 파일 | 저장소가 만드는 파일 형식(`limn-verdicts/1`)의 선례: 크기 한도, 반복 이름 거절, 모르는 키 무시 |
| 스킬 | `skill/SKILL.md` §인스턴스 | "같은 `--manuscript` 의 이전 인스턴스면 다시 쓴다" — 원고 폴더 기준이다 |

### 충돌·미확인

- architecture.md의 "원고 트리 밖의 파일은 읽지 않는다"와 선언 파일(`<저장소 뿌리>/.limn/claims.json`)이 부딪친다. 원고 폴더가 저장소의 하위 폴더이면 선언 파일은 원고 트리 밖이다. 고정된 이름 하나를 같은 no-follow 검사로 읽는 예외로 적는다(§읽기).

## 설계

### 선언 파일

저장소 뿌리의 `.limn/claims.json`. 형식은 `limn-claims/1`:

```json
{
  "format": "limn-claims/1",
  "instances": [
    {
      "url": "https://host.example.ts.net:18011/",
      "label": "Heat pump paper",
      "documents": ["paper/main.tex", "paper/figures/figures.limnmap.json"]
    }
  ]
}
```

| 키 | 규칙 |
| --- | --- |
| `format` | 정확히 `"limn-claims/1"`. 다른 값은 못 쓰는 파일이다 |
| `instances` | 배열. 항목 하나가 인스턴스 하나다 |
| `url` | `http` 또는 `https` URL. 비교는 출처(scheme·소문자 host·port, 생략 시 443/80)로 하고 경로와 끝 `/` 는 무시한다. 사용자 정보(`user@`), 질의, 조각, 유효하지 않은 host(`<device>` 같은 자리표시자 포함)는 못 쓰는 파일이다. 같은 출처가 두 항목에 나오면 못 쓰는 파일이다 |
| `label` | 선택. 80자 이하의 출력 가능한 글자. 메시지에 주소와 함께 나온다 |
| `documents` | 저장소 뿌리 기준 상대 경로(POSIX `/`)의 배열. 빈 칸, `.`·`..` 조각, 앞의 `/`, 역슬래시, 제어 문자는 못 쓴다. 한 문서가 두 인스턴스에 나오면 못 쓰는 파일이다 |

모르는 키는 무시한다(뒤에 더할 자리). 파일은 64 KiB까지, BOM 없는 UTF-8, 이름이 반복된 객체와 NaN·Infinity는 못 쓴다(`limn-verdicts/1` 과 같은 엄격함).

### 저장소 뿌리

문서마다 찾는다. 문서 파일을 심볼릭 링크까지 푼 뒤 그 파일의 폴더에서 위로 올라가며 `.git` 이 있는 첫 폴더다. 그래서 submodule이나 안에 둔 다른 클론의 문서는, 원고 폴더(`--manuscript`)가 상위 저장소여도 그 저장소의 선언을 따른다. 상위 저장소의 선언 파일은 submodule 안의 문서를 맡지 못한다. `.git` 은 `HEAD` 가 든 폴더이거나 `gitdir:` 로 시작하는 일반 파일이어야 한다. 빈 `.git` 이나 다른 것은 지나친다(공유 `/tmp` 에 누가 둔 `.git` 이 그 아래 모든 원고의 저장소가 되지 않게). 그런 폴더가 없으면 선언이 없다. 일반 클론(`.git` 폴더), worktree·submodule(`.git` 파일) 모두 `git rev-parse --show-toplevel` 과 같은 답이다.

git을 부르지 않는 이유: 선언이 막으려는 상황이 바로 **다른 계정**이 같은 체크아웃을 띄우는 경우인데, 그때 git은 소유자가 다른 저장소를 `dubious ownership` 으로 거절한다. git에 묻으면 그 경우에 선언이 없는 것으로 보여 정작 막아야 할 때 열린다. 시작마다 프로세스 하나를 덜 띄우는 것도 덤이다.

### 문서의 식별

그 문서를 담은 저장소, 그리고 그 저장소 뿌리 기준 상대 POSIX 경로(심볼릭 링크를 푼 뒤의 것)다.

- LaTeX: 메인 `.tex`. `root::main` 이면 root에 main을 이은 파일.
- 그림: `.limnmap.json`.
- PDF·Markdown·텍스트: 그 파일.

`--doc` 이 없는 단일 문서는 `--main`(또는 찾아낸 메인)이다. 링크는 풀어서, 링크가 가리키는 파일을 담은 저장소의 선언으로 본다. 어느 저장소에도 들지 않는 문서는 선언될 수 없다(선언 없음으로 본다). 비교는 글자 그대로다(대소문자 구분).

### "이 인스턴스"

인스턴스는 **주소**로 가린다.

- `limn add/start/run <name>`: 인스턴스가 실제로 닿는 주소다. 테일넷에 공개되는 인스턴스(`AUTH` 가 비었거나 `tailscale` 이어서 `limn` 이 `tailscale serve` 로 여는 인스턴스)는 `limn url <name>` 이 내는 테일넷 주소 `https://<기기>.<테일넷>.ts.net:<TS_PORT>/` 이고, 자기 프록시 뒤의 인스턴스(`AUTH=trusted-proxy`)에는 테일넷 주소가 없다. 설정이 서버에 넘기는 `--public-host`(`PUBLIC_HOSTS` 키, `EXTRA_ARGS` 안의 `--public-host`)의 `https://이름[:포트]` 도 이 인스턴스다. 인스턴스 관리자는 `limn run` 이 서버에 넘기는 인자 전체(`MANUSCRIPT`, `DOCS`나 `MAIN`, 접근 키, `EXTRA_ARGS`)를 서버의 인자 파서·접근 규칙·문서 선택 규칙(`limn.runtime.args`, `access_options`, `pick_documents`)으로 읽어 서버와 같은 문서와 주소를 본다. 그래서 `EXTRA_ARGS` 의 `--doc` 도 판정에 든다. 서버가 거절할 인자이면 띄울 문서가 없으므로 선언도 막지 않는다. `limn snippet` 이 내는 항목의 `url` 과 AGENTS.md 조각의 주소도 같은 규칙이다(테일넷 주소가 있으면 그것, 없으면 첫 공개 이름, 둘 다 없으면 자리표시). `EXTRA_ARGS` 의 `--instance-url` 은 서버에서처럼 테일넷 주소 대신 쓴다.
- 손으로 띄운 `limn serve`: `--instance-url URL` 과 `--public-host` 이름들의 `https` 출처.
- 둘 다 없는 손 서버는 담당 인스턴스일 수 없다. 선언된 문서를 띄우려 하면 거절한다.

서버가 `limn run` 으로 시작될 때 자기 주소를 아는 방법: `limn run` 이 테일넷에 공개되는 인스턴스의 테일넷 이름을 알면 `LIMN_INSTANCE_URL` 환경 변수로 넘기고, 서버는 그것을 `--instance-url` 의 기본값으로 읽는다. 플래그가 아니라 환경 변수인 것은 `LIMN_AGENT_TOKEN_FILE` 과 같은 이유다 — 설정이 같으면 argv(`LIMN_PRINT_ARGV=1`)도 그대로다. tailscale이 답하지 않으면(부팅 때 tailscale보다 먼저 뜬 경우) 마지막으로 답한 테일넷 이름을 쓴다. 인스턴스 관리자는 tailscale에 테일넷 이름을 물을 때마다(`limn add`·`start`·`doc add`·`status`·`url`·`snippet`·`run` 등) 그 답을 설정 폴더의 `tailnet-host`(`TS_HOST=`·`MACHINE=` 두 줄, `MACHINE` 은 `uname -n`)에 적고, 바뀌면 고쳐 쓴다. `LIMN_SOURCE_DIR` 에는 쓰지 않는다. 여러 기기가 함께 쓰는 폴더일 수 있고, 다른 기기의 이름을 쓰면 그 기기의 담당을 가져가기 때문이다. 같은 이유로 `MACHINE` 이 이 기기의 `uname -n` 과 다른 기록(설정 폴더를 통째로 옮겨 온 경우)과 호스트 이름이 아닌 값은 쓰지 않는다. 기록으로 주소를 정했으면 `limn run` 이 기동 로그에 `instance    <주소> - tailscale does not answer, so from the tailnet name recorded in <파일>` 한 줄을 남긴다. tailscale도 기록도 없으면 변수를 지운다. 그런 서버는 선언된 문서를 맡을 수 없다. tailscale에 묻는 일은 어느 명령에서나 3초를 넘기지 않는다(`with_timeout`). 그리고 `limn run`·`add`·`doc add`·`start`·`status` 는 띄울 문서의 저장소 가운데 선언 파일이 있는 것이 없으면 묻지 않는다(`limn run` 은 변수를 지운다). 선언이 없는 인스턴스가 부팅 때나 명령에서 멈춘 tailscaled를 기다리지 않게 하려는 것이다. 커밋할 항목을 내는 `limn snippet` 과 `limn add` 의 커밋 안내는 선언 파일이 없어도 묻는다.

다른 주소가 맡은 문서로 거절된 서버는 상태 78(`EX_CONFIG`)로 끝난다. 유닛 템플릿의 `RestartPreventExitStatus=78` 때문에 systemd는 그 유닛을 다시 시작하지 않고 실패 상태로 둔다. 담당이 다른 기기로 옮겨 간 뒤 옛 유닛이 3초마다 같은 거절을 되풀이하지 않게 하려는 것이다. 운영자는 `systemctl --user status limn@<name>` 에서 거절 메시지를 보고 `limn remove <name>` 하거나, PR로 담당을 되돌린 뒤 `limn start <name>` 한다. 이미 있던 유닛은 다음 `limn update`·`limn start` 가 템플릿을 다시 채울 때(`ensure_unit`) 이 줄을 얻는다. 78은 서버가 닿는 주소를 모두 알 때만이다. 테일넷에 공개되는 서버가 테일넷 주소를 모르면(테일넷 이름도 기록도 없음 — 공개 이름이 있어도) 또는 주소가 하나도 없으면 거절은 상태 1이다. 선언이 아직 모르는 자기 주소를 가리킬 수 있고, 이름이 보이면 다시 시작해 서야 하기 때문이다. 인스턴스 관리자의 상시 유닛은 systemd 사용자 유닛뿐이고 macOS의 launchd 경로는 없다.

### 판정

선언에 문서마다 하나를 묻는다.

| 판정 | 조건 | 결과 |
| --- | --- | --- |
| 이 인스턴스가 맡음 | 문서의 주소가 이 인스턴스의 주소 가운데 하나 | 통과 |
| 이 기기의 다른 인스턴스가 맡음 | 주소의 host가 이 기기의 테일넷 이름(이 인스턴스 주소의 host)이거나, 같은 설정 디렉터리의 다른 인스턴스 주소 | 거절. 그 인스턴스(이름을 알면 이름)를 쓰거나 띄우라고 한다 |
| 다른 인스턴스가 맡음 | 그 밖의 주소 | 거절. 주소·라벨을 대고, 그 인스턴스에 `limn doc add` 하거나 소유자에게 묻거나 PR로 선언을 바꾸라고 한다 |
| 선언 없음 | 어느 항목에도 없음, 저장소 밖, 선언 파일 없음 | 통과(지금과 같음) |

한 문서라도 거절이면 시작 전체를 거절한다. 문서별로 빼고 띄우지 않는다 — 사람이 아는 문서 목록이 조용히 바뀌지 않게 한다.

### 막는 자리

- **`limn add`**: 포트를 고른 뒤, 설정을 쓰기 전. 거절이면 설정도 유닛도 없다.
- **`limn doc add`**: 더한 뒤의 문서 전부를 본다. 거절이면 설정을 쓰지 않는다.
- **`limn start`**: 유닛을 켜기 전.
- **서버 시작**(`limn run` → 서버, 손으로 띄운 `limn serve`): `configure_run` 에서 문서를 고른 직후, 상태 디렉터리를 만들기 전. 거절은 `StartupRefused`.

CLI의 앞선 거절은 친절함을 위한 것이고, 마지막 문은 서버다(`systemctl` 로 직접 띄워도, `limn update` 가 다시 띄워도 걸린다).

### 우회

`--ignore-claims`. 거절할 문서를 큰 경고로 알리고 계속한다.

- `limn serve --ignore-claims`: 그 실행만.
- `limn add|doc add|start --ignore-claims`: 설정의 `EXTRA_ARGS` 에 `--ignore-claims` 를 더해 남긴다. 서버가 다시 시작될 때도 같은 판단이어야 하기 때문이다(새 설정 키나 상태 파일 없이). `limn status` 가 그것을 보이고, 지우려면 설정에서 지운다.

### 못 쓰는 선언 파일

크기 초과, 읽기 실패(심볼릭 링크, 일반 파일 아님 포함), 형식 위반은 "못 쓰는 파일"이다.

- **CLI(`add`·`doc add`·`start`)는 거절한다.** 이유와 파일 위치를 대고, 고치거나 `--ignore-claims` 를 쓰라고 한다. 새 인스턴스가 생기는 길이라, 확인할 수 없을 때 만들지 않는다.
- **서버(`limn run`·`limn serve`)는 큰 경고를 stderr에 남기고 그 파일이 아무것도 맡지 않은 것처럼 계속한다.** 서버는 담당 인스턴스 자신이 도는 곳이다. 누가 오타를 커밋한 뒤 담당 인스턴스가 재시작되면(갱신, 재부팅, 실패 재시작) 거절은 바로 그 인스턴스를 내리고, systemd가 3초마다 다시 띄우며 같은 거절을 되풀이한다. 선언이 지키려던 핀의 자리가 사라진다. 그래서 서버는 열고, 크게 알린다.

이 비대칭의 빈틈: 선언이 깨진 동안 손으로 띄운 `limn serve` 나 `systemctl` 로 직접 켠 유닛은 막히지 않는다. 경고는 남는다.

### 읽기

선언 파일은 원고 트리 밖일 수 있다. 원고 파일과 같은 방식으로 읽는다 — 파일 시스템 뿌리부터 no-follow로 한 단계씩 걷고, 끝 파일도 no-follow·nonblocking으로 열어 일반 파일인지 보고, 한도 + 1바이트까지만 읽는다(`limn.platform.files.read_file_bounded`). 저장소 뿌리는 이미 푼 경로이므로, `.limn` 이나 `claims.json` 이 심볼릭 링크이면 못 쓰는 파일이다. 저장소 밖을 가리키는 링크를 따라가지 않는다. 파일이나 `.limn` 폴더가 없으면 선언이 없다.

### 보이는 것

- **`limn status <name>`**: 문서마다 `claimed by this instance` / `claimed by <url> (<label>)` / `unclaimed`. 선언이 없거나 못 쓰면 그 이유 한 줄. `EXTRA_ARGS` 에 `--ignore-claims` 가 있으면 그것도.
- **`limn snippet <name>`**: AGENTS.md 조각 다음에 이 인스턴스의 선언 항목(문서를 담은 저장소마다 하나). 항목의 주소는 테일넷 주소, 그것이 없으면 첫 공개 이름(`--public-host`)이고, 파일에 이 인스턴스의 주소 가운데 하나를 쓴 항목이 이미 있으면 그 항목에 더한다. 파일이 없으면 파일 전체, 있으면 더할 항목, 이미 다 맡고 있으면 그렇다고. AGENTS.md 조각에는 에이전트가 인스턴스를 쓰거나 띄우기 전에 `.limn/claims.json` 을 읽으라는 줄이 하나 는다.
- **`limn add`**: 저장소 안이고 아직 이 인스턴스가 다 맡지 않았으면 선언을 커밋하라는 한 줄.
- **서버 시작 로그**: 선언 파일이 있으면 `claims` 한 줄(맡은 문서 수, 파일).

### 메시지

거절(서버, CLI 공통 본문. `<할 일>` 은 서버가 `start`, CLI가 `add 'paper'`·`add documents to 'paper'`·`start 'paper'`):

```
limn: refusing to start: a document is claimed by another Limn instance in ~/papers/x/.limn/claims.json:
  paper/main.tex (main): claimed by https://host.example.ts.net:18011/ (Heat pump paper)
One document is served by one Limn instance.
Put your pins on the instance that claims it (an agent: use that URL), or add your document to that instance with limn doc add on its machine; if you cannot reach it, ask its owner. To move a claim, change .limn/claims.json in a pull request.
--ignore-claims starts anyway.
```

이 기기의 다른 인스턴스가 맡았으면 문서 줄 끝에 ` - instance 'paper' on this machine` 이 붙고, 할 일은 `Use instance 'paper' instead (limn start paper).` 다. 이름을 모르면(손 서버, 같은 설정 폴더에 없는 인스턴스) `- on this machine` 과 함께 `limn list` 로 찾거나 그 주소의 포트로 이 인스턴스를 다시 만들라고 한다(`limn add <name> --ts-port 18012 ...`). 거절할 문서가 여럿이면 첫 줄이 `N documents are` 가 되고 문서마다 한 줄이다. 문서들이 서로 다른 선언 파일에서 왔으면 첫 줄에 파일을 대지 않고, 문서 줄마다 ` in <파일>` 을 붙인다. CLI에서는 마지막 줄이 `--ignore-claims goes on anyway.` 다.

`--ignore-claims` 의 경고:

```
limn: WARNING: --ignore-claims: serving documents another Limn instance claims in ~/papers/x/.limn/claims.json:
  paper/main.tex (main): claimed by https://host.example.ts.net:18011/ (Heat pump paper)
Pins made here are split from that instance's. Remove --ignore-claims (EXTRA_ARGS in the instance's config) to follow the claims again.
```

### 모듈

| 파일 | 역할 | 하는 일 |
| --- | --- | --- |
| `administration/document_claims_rules.py` | decision | 출처·선언·판정 값과 판정 함수 |
| `administration/document_claims_parse.py` | parse | 바이트 → 선언 또는 못 씀, URL → 출처, 경로 검사 |
| `administration/document_claims_service.py` | service | 저장소 뿌리 찾기, 파일 읽기, 메시지, 서버 시작용 `startup_claims`, 셸이 부르는 `command` |
| `platform/files.py` | platform | `read_file_bounded`, `FileAbsent` |

서버는 `limn.administration.startup_claims` 하나를 import한다. 셸은 `"$PYTHON" -I` 로 서비스의 `command(argv)` 를 부른다(`check`, `status`, `entry`). 패키지 경로는 `instances.sh` 의 자리에서 구한다.

## 내가 정한 것 (소유자가 뒤집을 수 있다)

1. **못 쓰는 파일: CLI는 거절, 서버는 경고하고 계속.** 위 §못 쓰는 선언 파일.
2. **서버가 자기 주소를 아는 방법: `LIMN_INSTANCE_URL` 환경 변수와 `--instance-url`.** argv를 바꾸지 않는다.
3. **저장소 뿌리는 `HEAD` 가 든 `.git` 폴더나 `gitdir:` 파일을 찾아 올라간다.** git의 소유자 검사에 막혀 다른 계정의 경우에 열리지 않게 한다. `GIT_DIR`·`core.worktree` 로 작업 트리를 다른 데 두는 드문 구성은 따르지 않는다.
4. **우회는 `EXTRA_ARGS` 에 남는다.** 재시작이 같은 판단을 하게 하려면 어딘가 남아야 하고, 새 키·파일 없이 기존 키에 둔다.
5. **한 문서라도 거절이면 전부 거절.**
6. **같은 출처가 두 항목, 한 문서가 두 인스턴스: 못 쓰는 파일.** 합치거나 하나를 고르지 않는다.
7. **tailscale이 답하지 않는 부팅은 기록된 테일넷 이름으로 선다.** 선언 전에는 담당 인스턴스가 루프백에서 그냥 떴다. 기록이 없으면 3초마다 거절과 재시작을 되풀이하게 되므로, 마지막 이름을 설정 폴더(`tailnet-host`)에 기기 이름과 함께 적어 둔다. 인스턴스 설정 키(`<이름>.env`)로 두지 않은 것은 그 파일이 `LIMN_SOURCE_DIR` 의 원본이면 여러 기기가 함께 읽기 때문이다. 이름도 기록도 없는 서버는 여전히 담당 인스턴스일 수 없다.
8. **테일넷에 공개되는 인스턴스는 설정의 `AUTH` 로 가린다.** `tailscale serve` 매핑을 묻지 않으므로 부팅 때도 tailscale 없이 정해지고, 서버(`LIMN_INSTANCE_URL`)와 `limn snippet`·`status`(`--url`)가 같은 규칙을 쓴다. `AUTH=tailscale` 인스턴스는 신원 헤더를 `tailscale serve` 로만 받으므로 `--no-serve` 로 띄웠어도 다른 주소로는 쓰이지 않는다.
9. **선언 거절의 종료 상태는 78이고 유닛은 그 상태에서 다시 시작하지 않는다.** 닿는 주소를 다 알지 못하는 서버(테일넷에 공개되는데 테일넷 주소를 모르거나 주소가 없음)는 상태 1(재시작으로 풀릴 수 있다).

## 실패 모드

| 상황 | 결과 |
| --- | --- |
| tailscale이 늦게 뜬 부팅 | 담당 인스턴스는 기록된 테일넷 이름으로 주소를 정하고 선다(기동 로그에 한 줄). 이 기기에서 tailscale이 한 번도 답한 적 없으면(기록 없음) 거절하고 재시작을 되풀이하다가 이름이 보이면 선다 |
| 테일넷 이름이 바뀜 | 다음에 tailscale에 묻는 명령이 기록을 고친다. tailscale이 답하지 않는 동안에는 옛 이름의 주소로 견준다. 그 사이 부팅한 유닛이 옛 이름으로 거절되면 상태 78로 멈추고, tailscale이 답한 뒤 `limn start` 로 켠다 |
| 담당이 다른 기기로 옮겨 감 | 옛 기기의 유닛은 다음 시작에서 상태 78로 거절되고 실패 상태로 멈춘다(`systemctl --user status`). `limn remove` 하거나 담당을 되돌리고 `limn start` |
| submodule의 문서를 상위 저장소를 원고 폴더로 띄움 | submodule의 선언으로 판단한다. 메시지는 그 선언 파일을 댄다 |
| tailscaled가 멈춤 | 묻는 일은 3초 뒤 끊기고 기록된 이름을 쓴다. 선언 파일이 없는 인스턴스의 `limn run`·`add`·`doc add`·`start`·`status` 는 묻지 않는다 |
| 선언 파일 오타 커밋 | 서버는 경고하고 계속, 새 `limn add`·`start` 는 거절 |
| 다른 기기에서 `git pull` 로 선언이 바뀜 | 다음 시작·`doc add` 에서 반영. 돌고 있는 인스턴스는 그대로 |
| 담당 인스턴스가 꺼져 있음 | 다른 인스턴스는 여전히 거절. 에이전트는 소유자에게 묻는다(스킬) |
| 손 서버가 `--public-host` 없이 시작 | 선언된 문서를 띄우지 못한다 |
| `--ignore-claims` 가 설정에 남음 | 선언이 바뀌어도 그 인스턴스는 계속 무시한다. `limn status` 가 보인다 |

## 대안

- **원고 폴더 기준.** 같은 폴더에서 다른 문서를 띄우는 정당한 경우(본문과 답변서를 다른 인스턴스로)를 막고, 같은 문서를 다른 폴더 이름으로 띄우면 못 막는다. 소유자가 문서 파일을 골랐다.
- **상태 디렉터리나 홈의 등록부.** 기기 하나 안에서만 보인다. 다른 계정·기기를 못 막는다.
- **담당 인스턴스에 물어보기(네트워크).** 시작이 네트워크에 묶이고, 꺼진 담당 인스턴스를 "없음"으로 오해한다.
- **못 쓰는 파일에서 서버도 거절.** 담당 인스턴스를 오타 하나로 내린다(안티목표).
- **`git rev-parse --show-toplevel`.** 다른 계정의 체크아웃에서 `dubious ownership` 으로 실패해 선언이 사라진다.

## 검증

- 순수 규칙: 출처 정규화, 판정 네 가지, 거절 모음(pytest, `administration/tests/test_document_claims.py`).
- 파싱: 형식, 반복 이름, NaN, BOM, URL·경로·라벨 규칙, 중복 출처·문서, 모르는 키 무시, 크기 한도.
- 서비스: 저장소 뿌리(폴더·파일 `.git`, 없음), 링크된 `.limn` 거절, 파일 없음, 메시지에 주소·라벨·할 일, `startup_claims` 의 거절·경고·우회, `command` 의 종료 코드.
- 플랫폼: `read_file_bounded` 의 없음·링크·한도.
- 서버: `configure_run` 거절과 통과, 못 쓰는 파일 경고, `--instance-url`·`--public-host` 로 맡음, 실제 `limn serve` 프로세스의 거절 종료 상태(78)와 메시지, 닿는 주소를 다 알지 못하는 서버(공개 이름만 아는 테일넷 서버 포함)의 상태 1.
- 인스턴스 관리자(`test_instances.sh`): `add`·`doc add`·`start` 거절과 설정 미작성, `--ignore-claims` 경고와 `EXTRA_ARGS` 기록, 못 쓰는 파일 거절, 선언 없는 통과, 같은 기기의 다른 인스턴스 이름, `status`·`snippet`, `limn run` 의 `LIMN_INSTANCE_URL`, 테일넷 이름의 기록(설정 폴더에만, 이 기기 이름과 함께), tailscale이 답하지 않을 때 기록으로 넘기는 주소와 기동 로그 한 줄, 다른 기기의 기록·잘못된 값 무시, 둘 다 없을 때 변수를 지우고 실제 서버가 거절하는 것, 답하지 않는 tailscale에서 몇 초 안에 기록으로 넘어가는 것, 선언 파일이 없는 인스턴스의 `limn run` 이 tailscale에 묻지 않는 것, 상위 저장소를 원고 폴더로 둔 submodule 문서의 거절, `--extra` 의 `--public-host`·`PUBLIC_HOSTS` 로 맡는 인스턴스의 `add`·`start`·`status`, 공개 이름만 있는 인스턴스의 `snippet`, `EXTRA_ARGS` 의 `--doc` 을 판정하는 `add`·`start`·`doc add`·`status`·`run`, tailscale이 답하는 기기에서도 공개 이름을 내는 `AUTH=trusted-proxy` 인스턴스의 `snippet` 과 테일넷 주소를 넘기지 않는 `run`, 선언 파일이 없을 때 멈춘 tailscale을 기다리지 않는 `doc add`, 유닛 템플릿의 `RestartPreventExitStatus=78`, 공개 이름이 있고 테일넷 주소로 선언된 인스턴스가 tailscale도 기록도 없이 상태 1로 거절되고 tailscale이 답하면 담당으로 서는 것, `AUTH=trusted-proxy` 인스턴스의 AGENTS.md 조각이 공개 이름을 쓰는 것.

## 이 변경에서 함께 고칠 문서

- Handbook: `instances.md`(명령, 새 절, 동시 실행, `limn run` 환경 변수), `operations.md`(실행 인자), `api.md`(`limn-claims/1` 형식), `architecture.md`(원고 트리 밖 읽기의 예외), `index.md`(파일 지도).
- README.md·README.ko.md: 인스턴스 사용법에 한 단락.
- `skill/SKILL.md`·`skill/SKILL.ko.md`: 인스턴스를 다시 쓰거나 띄우기 전에 선언을 읽는다.
- CHANGELOG.md `Unreleased`.
- ADR-0058과 ADR index 행.
