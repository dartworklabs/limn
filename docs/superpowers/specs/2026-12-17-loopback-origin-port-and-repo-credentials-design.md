# 설계: 루프백 Origin 의 포트를 보고, 저장소 URL 에서 자격 증명을 뺀다

> **상태: 승인됨** (2026-12-17, Limn 소유자, 이 세션의 선택 창). 승인한 판은 커밋 `a6149fcc` 의 이 문서이고, 그 뒤에는 이 상태 줄, §소유자가 고른 것, 재현 문장을 일반화한 한 문장만 고쳤다. 결정 기록은 ADR(번호는 머지 시점의 가장 큰 번호 다음)로 남긴다.

## 의도와 왜

두 결함을 고친다. 둘 다 `main`(`a7955f59`, Limn 0.4.75)의 실서버에서 재현했다.

1. **다른 루프백 포트의 페이지가 본문 없는 POST 로 핀을 바꾼다.** 루프백 `Host` 로 온 요청의 `Origin` 은 루프백 이름이기만 하면 통과하고 포트는 보지 않는다([operations.md](../../handbook/operations.md) §교차 출처 요청). 본문이 없는 POST 는 `Content-Type` 없이도 받는다([api.md](../../handbook/api.md) §요청 형식과 경계 — 에이전트의 `curl -X POST …/close` 때문에 지키는 계약이다). 두 규칙이 겹치면, 같은 기기에서 다른 포트로 뜬 웹 페이지(개발 서버, 노트북 서버 등)가 사용자의 브라우저를 통해 preflight 없는 본문 없는 POST 를 보낼 수 있다. 본문 없이 되는 동작은 닫기·다시 열기·확인·잡기·놓기·지우기·되살리기·영구 삭제·재빌드다. `--auth local` 과 `--auth tailscale` 두 방식에서 모두 재현했다. operations.md §첫 배포와 알려진 한계는 이것을 SSH `-L` 지원과 맞바꾼 한계로 적고 있다.
2. **git origin URL 안의 자격 증명이 모든 독자에게 보인다.** 서버는 시작할 때 `git remote get-url origin` 을 그대로 저장하고, 그 값을 `/api/meta` 의 `repo`, 디스크와 HTTP `pins.md` 의 `논문: … · 저장소: …` 줄로 낸다. origin 이 `https://x-access-token:<토큰>@github.com/…` 이면 `viewer` 를 포함한 모든 독자가 토큰을 읽는다. `limn snippet` 이 찍어 AGENTS.md 에 붙이라고 주는 문단에도 같은 URL 이 그대로 들어간다.

## 첫 결함이 맞바꾼 이유를 다시 확인한 결과

포트를 보지 않게 한 커밋(`8710b9b6`)은 그 전의 규칙 "루프백 Origin 의 포트 = 이 요청이 도착한 `Host` 의 포트"를 걷었다. 근거는 "포워더 18110 → 서버 18106 에서 POST 가 전부 403" 이었다. 그 시험(`test_server.py` 의 `origin_ok("http://127.0.0.1:18110", "localhost:18106")`)은 `Origin` 포트와 `Host` 포트가 **다른** 요청이다. 그런데 SSH `-L` 은 TCP 를 그대로 넘기므로 브라우저가 보낸 `Host`(`localhost:18110`)가 서버에 그대로 닿고, `Origin` 과 같은 포트다. 바인드 포트(18106)는 어느 헤더에도 나오지 않는다. 그러니 그때의 403 은 `Host` 를 바꿔 쓰는 HTTP 포워더에서 났고, SSH `-L` 에서는 나지 않는다. 그 전 규칙도 바인드 포트가 아니라 `Host` 와 비교했으므로, 바인드 포트와 비교해서 생긴 문제는 아니었다.

정리하면 브라우저 기준의 같은 출처는 언제나 `Origin` 의 host:port 와 `Host` 의 host:port 가 같다. `Host` 를 보존하는 경로(SSH `-L`, VS Code 포트 전달, socat·`kubectl port-forward` 같은 TCP 전달, `tailscale serve`)에서는 이 조건이 그대로 선다.

## 목표

1. 루프백 `Host` 로 온 요청의 `Origin` 은 루프백 이름이고, 이름과 포트가 `Host` 와 같을 때만 통과한다. 다른 포트·다른 루프백 이름의 `Origin` 은 `403 bad_origin` 이다.
2. (선택안 A) 상태를 바꾸는 요청(POST)에 `Sec-Fetch-Site` 가 있고 그 값이 `same-origin`·`none` 이 아니면 `403 bad_origin` 이다. 헤더가 없으면(에이전트·curl·옛 브라우저) 이 검사는 아무것도 하지 않는다.
3. 서버가 저장하는 저장소 URL 에는 자격 증명이 없다. `/api/meta` 의 `repo`, 디스크·HTTP `pins.md` 의 `저장소`, `limn snippet` 의 저장소 줄이 모두 같은 지운 값을 쓴다.
4. 에이전트가 `pins.md` 의 저장소를 자기 체크아웃의 origin 과 견줄 때, 자기 쪽 URL 에 자격 증명이 있어도 같은 저장소로 알아본다(안내 줄과 SKILL 의 문장).

## 비목표

- `*.ts.net` `Host` 와 `--public-host` 규칙. 이미 이름·포트를 본다. 바꾸지 않는다.
- `Host` 검사(`host_ok`). 루프백 이름이면 포트와 무관하게 받는 규칙은 그대로다(DNS rebinding 방어는 이름만 본다).
- 본문 없는 POST 를 헤더 없이 받는 에이전트 계약. 그대로다.
- GET 의 Fetch Metadata. GET 은 영속 상태를 쓰지 않는다는 다른 계약(ADR-0027)이 지킨다. 이 설계는 GET 에 `Sec-Fetch-Site` 검사를 더하지 않는다.
- 응답의 모양. `repo` 필드, `pins.md` 의 줄 형식, 오류 코드(`bad_origin`)는 그대로다. 새 오류 코드·필드·경로·실행 인자가 없다.
- 범위 밖으로 넘긴 것: 루프백 신원 헤더를 믿어 생기는 소유자 사칭, `pins.md` 작성자·역할 표시(#479), `viewer` 에게 운영 정보 숨기기, 빌드·동기화, 재동기화 알고리즘, 뷰어 화면.

## 설계

### (a) 루프백 Origin

`security/access.py` 의 `origin_ok` 루프백 갈래만 바꾼다.

| `Host` | 지금 | 바뀐 뒤 |
| --- | --- | --- |
| 루프백 이름 | `Origin` 이름이 루프백이면 통과 | `Origin` 이름이 루프백이고, (이름, 포트)가 `Host` 의 (이름, 포트)와 같을 때만 통과 |
| 없음(HTTP/1.0) | `Origin` 이름이 루프백이면 통과 | 거절. 브라우저는 언제나 `Host` 를 보내므로 `Origin` 이 있는데 `Host` 가 없는 요청은 브라우저의 같은 출처 요청이 아니다 |
| `*.ts.net`, `--public-host` | 이름·포트 비교 | 그대로 |

- **이름 비교.** 둘 다 소문자로, 끝의 점을 뗀 뒤 같은지 본다(지금 `split_host` 와 `urlparse` 의 정규화 그대로). `localhost` 와 `127.0.0.1` 은 서로 다른 출처다. 브라우저의 같은 출처 요청에서는 둘이 언제나 같고, 같은 포트를 IPv4·IPv6 에 따로 묶은 다른 프로세스를 가르는 데 쓴다.
- **포트 비교.** 생략한 포트는 `Origin` 의 scheme 기본값(http 80, https 443)으로 채운다. `*.ts.net` 갈래와 같은 방식이다.
- **`Sec-Fetch-Site`(선택안 A).** `_check_origin` 에서 POST 이고 헤더가 있으면 값을 본다. `same-origin`·`none` 만 통과한다. 다른 포트의 루프백 페이지는 브라우저가 `same-site` 로 표시하므로 (a) 의 `Origin` 검사와 이중으로 막힌다. `--no-origin-check` 는 이 검사도 끈다. 거절은 `403 bad_origin`, 문장은 지금의 "다른 출처의 요청은 받지 않습니다: …" 그대로다.

### (b) 저장소 URL 의 자격 증명

`runtime/startup.py` 의 `git_remote_url` 이 읽은 값을 순수 함수 하나(`redact_remote_url`)에 통과시킨 뒤 돌려준다. 그래서 `RunConfig.repo` 와 그것을 읽는 모든 곳(`/api/meta`, `pins.md` 두 벌, `--label` 기본값)이 지운 값을 본다.

| origin 형태 | 결과 |
| --- | --- |
| `https://user:token@host/path`, `https://token@host/path`(http·https·ftp 등 `://` 가 있는 것) | 사용자 정보 전체를 뺀다 → `https://host/path` |
| `ssh://git@host/path`, `git+ssh://`, `ssh+git://` | 사용자 이름은 남기고 비밀번호만 뺀다. ssh 의 사용자 이름은 비밀이 아니고 접속할 계정이라, 지우면 에이전트의 origin 과 글자가 달라진다 |
| scp 형식 `git@host:path` | 그대로 |
| 사용자 정보가 없는 것, 로컬 경로 | 그대로 |

- 사용자 정보는 netloc 의 **마지막** `@` 앞으로 자른다. 비밀번호에 `@` 가 퍼센트 인코딩 없이 들어간 URL 도 남김없이 지운다.
- 포트·경로·쿼리·조각은 그대로 둔다.
- `limn snippet`(`administration/instance_inspection.sh`)도 같은 규칙으로 지운 값을 찍는다. 셸이 파이썬 함수와 같은 결과를 내는지 같은 표로 시험한다.
- 디스크에 이미 써진 옛 `pins.md` 는 서버가 다시 시작하며 다시 쓸 때 지운 값으로 바뀐다. 옛 판이 남긴 사본(백업, 커밋된 AGENTS.md)은 서버가 고칠 수 없다. 릴리스 노트에 "origin 에 토큰을 넣어 둔 사람은 토큰을 바꾸라"고 적는다.

### 비교 안내

`pins.md` 의 안내 구절 "처리 전 자기 체크아웃의 `git remote get-url origin` 이 위 저장소와 같은지 확인" 에 "URL 의 `사용자:비밀번호@` 부분은 빼고 본다" 를 붙인다. `skill/SKILL.md`·`skill/SKILL.ko.md` 와 `limn snippet` 의 같은 문장도 함께 고친다. 줄과 구절의 자리·구분자는 그대로이고 문장만 늘어난다.

## 깨질 수 있는 사용 형태

| 쓰는 길 | 지금 | 바뀐 뒤 |
| --- | --- | --- |
| 같은 기기의 브라우저가 `http://127.0.0.1:<포트>/` 를 직접 연다 | 통과 | 통과(같은 host:port) |
| SSH `-L <다른 로컬 포트>:127.0.0.1:<포트>` 로 연다 | 통과 | 통과. `Host` 와 `Origin` 이 모두 브라우저 쪽 `localhost:<로컬 포트>` 다 |
| VS Code·socat·`kubectl port-forward` 등 TCP 전달 | 통과 | 통과(SSH `-L` 과 같은 이유) |
| `tailscale serve` | 통과 | 통과(`*.ts.net` 갈래, 바뀌지 않음) |
| `--auth trusted-proxy` + `--public-host` | 통과 | 통과(바뀌지 않음) |
| 에이전트·curl(`Origin` 없음) | 통과 | 통과 |
| **루프백에서 `Host` 를 바꿔 쓰는 HTTP 프록시**(nginx 기본 `proxy_pass`, 개발 서버 프록시의 `changeOrigin`)를 거쳐 브라우저로 연다 | 통과 | **브라우저의 POST 가 `403 bad_origin`**. 프록시가 `Host` 를 보존하게 하거나(nginx `proxy_set_header Host $http_host`), `--no-origin-check` 를 쓴다. 이 길은 Handbook 이 안내한 적이 없다 |
| 같은 기기의 다른 포트 페이지가 보낸 POST | 통과(결함) | `403 bad_origin` |

operations.md §첫 배포와 알려진 한계의 주의 문단(다른 로컬 웹앱의 POST 를 막지 못한다)은 이 변경으로 사라지고, `Host` 를 바꿔 쓰는 프록시의 한계로 바뀐다.

## 시험 계획

실패하는 시험을 먼저 쓰고, 그다음 고친다. 실서버 재현 스크립트는 저장소 밖 작업 폴더에 두고 PR 본문에 결과를 적는다.

단위(`security/tests/test_access_module.py`, `runtime/tests/test_server.py` 의 기존 시험을 고침):

1. 루프백 `Host` 에 다른 포트의 루프백 `Origin`(`http://localhost:5173` → `127.0.0.1:18999`, `http://[::1]:9999` → `[::1]:18999`)은 거절.
2. 같은 host:port 는 통과(`http://127.0.0.1:18999` ↔ `127.0.0.1:18999`, `http://[::1]:9000` ↔ `[::1]:9000`, 생략 포트 `http://localhost` ↔ `localhost`, `localhost:80`).
3. SSH `-L` 꼴(`Origin http://localhost:9000`, `Host localhost:9000`, 서버 바인드 포트는 다름)은 통과. 옛 시험의 `("http://127.0.0.1:18110", "localhost:18106")` 은 거절로 뒤집는다.
4. 다른 루프백 이름·같은 포트(`http://localhost:18999` ↔ `127.0.0.1:18999`)는 거절.
5. `Host` 없음 + 루프백 `Origin` 은 거절.
6. `*.ts.net`·`--public-host` 의 기존 시험은 그대로 통과.
7. (선택안 A) POST + `Sec-Fetch-Site: same-site`·`cross-site` 는 같은 출처 `Origin` 이어도 `403 bad_origin`, `same-origin`·`none`·헤더 없음은 통과, GET 은 값과 무관하게 통과, `--no-origin-check` 면 통과.
8. `Origin`·`Sec-Fetch-Site` 없는 본문 없는 POST(에이전트)는 그대로 통과.

HTTP(실제 `ThreadingHTTPServer` 를 띄우는 기존 시험 틀):

9. 본문 없는 `close`·`drop`·`purge` 를 다른 포트 루프백 `Origin` 으로 보내면 `403 bad_origin` 이고 핀 파일이 바뀌지 않는다(`local`·`tailscale` 두 방식).

저장소 URL(`runtime/tests/`):

10. `redact_remote_url` 의 표: https 사용자+토큰, https 토큰만, 비밀번호에 `@`, 포트 있는 URL, `ssh://git@…`(유지), `ssh://git:pw@…`(비밀번호만 뺌), scp 형식(그대로), 로컬 경로(그대로), 사용자 정보 없음(그대로).
11. 토큰 든 origin 으로 띄운 서버의 `/api/meta` `repo`, 디스크 `pins.md`, HTTP `/pins.md` 어디에도 토큰 글자가 없고, 저장소 이름표(`--label` 기본값)는 그대로다.
12. `limn snippet` 이 같은 표에서 같은 결과를 낸다(`administration/tests/test_instances.sh`).

실브라우저(PR 증거):

13. TCP 포워더를 거쳐 다른 로컬 포트로 연 뷰어에서 핀 닫기·다시 열기가 된다.
14. 다른 로컬 포트에 띄운 페이지의 `fetch(…, {method:"POST", mode:"no-cors"})` 가 닫지 못한다.

전체 게이트는 [CLAUDE.md](../../../CLAUDE.md) §검증을 한 번에 하나씩 돌린다.

## 문서

같은 PR 에서 현재형으로 고친다: [operations.md](../../handbook/operations.md) §교차 출처 요청·§첫 배포와 알려진 한계, [api.md](../../handbook/api.md) §요청 형식과 경계(필요하면)와 `pins.md` 머리 줄 설명, [SECURITY.md](../../../SECURITY.md) 의 방어 목록, `skill/SKILL.md`·`skill/SKILL.ko.md` 의 저장소 확인 문장. [CHANGELOG.md](../../../CHANGELOG.md) 는 이 저장소의 관례대로 릴리스 커밋에서 적는다(호환 안내와 토큰 교체 권고 포함).

## ADR

필요하다. 보안 경계(Origin 검사)를 바꾸고, 이전 결정(포트를 보지 않는다)을 되돌리기 때문이다([workflow.md](../../handbook/workflow.md) §결정 기록). `제안` 으로 쓰고 머지 직전 마지막 커밋에서 `승인됨` 으로 올린다.

## 소유자가 고른 것

1. **Origin 검사: 선택안 A.** 포트 비교에 더해 POST 의 `Sec-Fetch-Site` 를 본다. 포트 비교만 하는 선택안 B 와 허용 Origin 실행 인자는 고르지 않았다.
2. **저장소 URL: ssh 사용자 이름은 남긴다.** 모든 사용자 정보를 지우는 안은 고르지 않았다.
3. **공개 방식: 비공개 보안 공지 초안과 공개 PR.** 보안 공지 초안을 먼저 만들고, 수정은 공개 PR 로 낸다. PR·커밋에는 중립 문구만 쓰고 단계별 재현은 쓰지 않는다. 릴리스 직후 공지에 고친 판과 영향 범위를 채우며, 게시와 CVE 요청은 소유자가 정한다([workflow.md](../../handbook/workflow.md) §릴리스 4번).
