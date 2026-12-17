# ADR-0062: 루프백 Origin 은 Host 와 같은 이름·포트여야 하고, 저장소 URL 은 자격 증명을 뺀다

| | |
| --- | --- |
| **번호** | ADR-0062 |
| **제목** | 루프백 Origin 은 Host 와 같은 이름·포트여야 하고, 저장소 URL 은 자격 증명을 뺀다 |
| **상태** | 승인됨 (2026-12-17, 소유자 결정 — #595) |
| **결정일** | 2026-12-17 |
| **결정자** | Limn 소유자. 2026-12-17 저장소 전체 진단에서 찾은 두 결함을 두고, Origin 검사 두 안(포트 비교에 `Sec-Fetch-Site` 를 더하기, 포트 비교만) 가운데 앞의 것을, 저장소 URL 두 안(ssh 사용자 이름은 남기기, 사용자 정보를 모두 지우기) 가운데 앞의 것을 골랐다 |
| **출처** | [설계 문서](../superpowers/specs/2026-12-17-loopback-origin-port-and-repo-credentials-design.md). 구현 PR [#595](https://github.com/dartworklabs/limn/pull/595) |

## 맥락

루프백 `Host` 로 온 요청의 `Origin` 은 루프백 이름이기만 하면 통과했고 포트는 보지 않았다. SSH `-L` 로 다른 로컬 포트에 포워딩하면 POST 가 `403` 이 된다는 관찰 때문이었다. 그 관찰의 요청은 `Origin` 과 `Host` 의 포트가 서로 달랐는데, SSH `-L` 은 TCP 를 그대로 넘기므로 브라우저가 보낸 `Host` 가 서버에 그대로 닿고 `Origin` 과 같은 포트가 된다. 포트가 갈린 것은 `Host` 를 바꿔 쓰는 HTTP 포워더 때문이었다.

포트를 보지 않으면, 같은 기기의 다른 포트에서 뜬 웹 페이지가 사용자의 브라우저를 통해 상태를 바꾸는 요청을 보낼 수 있다. 본문 없는 POST 는 `Content-Type` 없이도 받기 때문에(에이전트 계약) preflight 도 없다.

서버는 원고의 `git remote get-url origin` 을 그대로 저장해 `/api/meta` 의 `repo`, `pins.md` 머리 줄, `limn snippet` 에 냈다. origin 에 토큰이 들어 있으면 `viewer` 를 포함한 모든 독자가 그 토큰을 읽는다.

## 결정

| # | 결정 |
| --- | --- |
| D1 | `Host` 가 루프백 이름이면 `Origin` 은 루프백 이름이고, 이름과 포트가 `Host` 와 같아야 한다. 이름은 소문자로 바꾸고 끝의 점을 떼어 비교하며, 생략한 포트는 `Origin` scheme 의 기본 포트로 채운다. `Host` 가 없는 요청의 `Origin` 은 받지 않는다. `*.ts.net` 과 `--public-host` 의 규칙, `Host` 검사는 그대로다 |
| D2 | POST 에 `Sec-Fetch-Site` 가 있고 그 값이 `same-origin`·`none` 이 아니면 `403 bad_origin` 이다. 헤더가 없으면 이 검사는 아무것도 하지 않는다. GET 에는 걸지 않는다(GET 은 영속 상태를 쓰지 않는다는 계약이 따로 지킨다). `--no-origin-check` 는 D1 과 함께 이 검사도 끈다 |
| D3 | 서버가 시작할 때 읽은 origin URL 에서 사용자 정보를 지운 값만 저장한다. `://` 가 있는 URL 은 netloc 의 마지막 `@` 앞을 지운다. `ssh`·`git+ssh`·`ssh+git` scheme 은 사용자 이름을 남기고 비밀번호만 지운다. scp 형식(`user@host:path`)과 사용자 정보가 없는 URL 은 그대로 둔다. `limn snippet` 도 같은 규칙을 쓴다 |
| D4 | 에이전트에게 주는 저장소 비교 안내(`pins.md` 안내 구절, SKILL, `limn snippet`)는 URL 의 `사용자:비밀번호@` 부분을 빼고 비교하라고 말한다. 응답 필드, 줄 형식, 오류 코드는 바꾸지 않는다 |

## Trade-off

루프백에서 `Host` 를 바꿔 쓰는 HTTP 프록시(nginx 기본 `proxy_pass`, 개발 서버 프록시의 `changeOrigin`)를 거친 브라우저의 POST 는 `403 bad_origin` 이 된다. 프록시가 `Host` 를 보존하게 하거나 `--no-origin-check` 로 넘긴다. Handbook 이 이 길을 안내한 적은 없다. 다른 출처에서 Limn 으로 정당하게 POST 하는 기능(CORS)을 만들려면 D2 를 다시 정해야 한다.

D3 은 디스크·백업·커밋된 AGENTS.md 에 이미 남은 옛 값을 고치지 못한다. origin 에 토큰을 넣어 둔 사람은 그 토큰을 바꿔야 한다.

## 대안

| 안 | 범위와 비용 |
| --- | --- |
| B. 포트 비교만 | 결함은 막는다. 코드가 가장 작다. `Origin` 검사 하나에 기대므로, 브라우저가 `Origin` 을 빠뜨리는 예외 경로가 생기면 받쳐 주는 것이 없다 |
| C. 허용 Origin 실행 인자 | `Host` 를 바꿔 쓰는 프록시도 지원한다. 새 실행 인자라 계약이 늘고, 잘못 넣은 값이 다시 같은 구멍을 연다 |
| D. 바인드 포트와 비교 | SSH `-L` 과 TCP 전달이 모두 깨진다 |
| E. 사용자 정보를 모두 지우기 | 규칙이 하나라 단순하다. `ssh://git@…` 로 클론한 에이전트의 비교 문자열이 달라진다 |

## 결과

같은 기기의 다른 포트 페이지가 보낸 요청은 `Origin` 과 `Sec-Fetch-Site` 두 겹으로 막힌다. SSH `-L`, TCP 전달, `tailscale serve`, `--public-host`, 에이전트는 그대로 쓴다. 독자에게 보이는 저장소 URL 에 자격 증명이 없다. 현재 규칙은 [operations.md](../handbook/operations.md) §Host·Origin 검사와 [api.md](../handbook/api.md) §pins.md 형식에 있다.
