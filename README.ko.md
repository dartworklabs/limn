<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/wordmark-dark.svg">
    <img src="docs/assets/brand/wordmark-light.svg" alt="Limn (림)" height="72">
  </picture>
</h1>

<p align="center"><strong>PDF 의 한 곳을 가리키면, 소스의 그 줄에 닿는다.</strong></p>

<p align="center">
  <a href="https://github.com/dartworklabs/limn/releases/latest"><img alt="최신 릴리스" src="https://img.shields.io/github/v/release/dartworklabs/limn?style=flat-square&amp;label=release&amp;labelColor=6b6a66&amp;color=3b3c42"></a>
  <a href="LICENSE"><img alt="라이선스: AGPL-3.0" src="https://img.shields.io/github/license/dartworklabs/limn?style=flat-square&amp;labelColor=6b6a66&amp;color=3b3c42"></a>
  <a href="https://github.com/dartworklabs/limn/actions/workflows/ci.yml"><img alt="CI 상태" src="https://img.shields.io/github/actions/workflow/status/dartworklabs/limn/ci.yml?branch=main&amp;style=flat-square&amp;label=CI&amp;labelColor=6b6a66"></a>
</p>

<p align="center"><a href="README.md">English</a> | 한국어</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/app-dark.png">
    <img src="docs/assets/app-light.png" alt="예시 논문을 연 Limn 뷰어: 열린 핀 셋과 각 핀이 닿는 소스 줄(L18, L20, L30)" width="880">
  </picture>
  <br>
  <sub>뷰어에서 연 예시 논문: 핀 셋, 각각 소스의 어느 줄에 닿는지 함께 보인다.</sub>
</p>

**Limn**(림, "또렷이 그려 내다")은 LaTeX 원고를 사람과 에이전트가 함께 퇴고하는 사이클을 닫는다.
PDF 에서 고칠 곳을 드래그하고 메모를 남기면 Limn 이 그것을 **핀**으로 만든다 — SyncTeX 로 되찾고
본문 글자로 교차 확인한 `.tex` 파일·줄 범위와 메모다. 에이전트는 핀을 짧은 작업 목록(`pins.md`, 핀 하나에
약 35 토큰 — 스크린샷 한 장은 1,500 토큰)으로 읽어 소스를 고치고, 무엇을 고쳤는지 남기며 핀을 닫는다.
사람이 확인하면 끝난다. 같은 사설망의 공저자도 핀을 남기고, 누가 남겼는지 기록된다.

- 표준 라이브러리만 쓰는 Python 서버 하나, PDF 를 벡터로 그리는 브라우저 뷰어(PDF.js 동봉)
- 원고 하나에 여러 문서(본문·답변서·보기 전용 리뷰어 PDF·그림 문서·Markdown 노트·텍스트 파일)를 탭으로
- 그림 문서: 코드로 그린 그림 모음(그림 한 장이 PDF 한 쪽, 요소 지도 `limn-figure-map/1`)을 탭으로 연다. 드래그하면 요소와 그 요소를 그린 스크립트 줄을 찾고, 그림을 다시 렌더해도 핀 표시가 요소를 따라간다. 저장소가 렌더 결과를 커밋하지 않으면 인스턴스 소유자가 그 문서에 빌드 명령 하나를 정할 수 있고(`limn doc build`), 서버가 기동 때·새 커밋을 당긴 뒤·재빌드 요청 때 그 명령을 돌린다
- Markdown·텍스트 문서: `.md` 파일은 원문에서 바로 그리고, 일반 텍스트·소스 코드 파일(`.py`·`.bib`·`.yaml`·`.txt` 등 확장자 48개)은 파싱하지 않고 줄 그대로 보인다. 핀은 그 파일의 줄이고 빌드가 없다. 보이지 않거나 글 순서를 바꾸는 문자(Trojan Source)는 원문이나 제안을 보이는 곳마다 이름으로 보인다
- 요청하거나 업스트림 브랜치가 움직이면 재빌드(`--git-pull`)
- 스레드·질문·@태그·담당·완료 전 검토·핀별 변경 보기
- 판정 핀: 문서 옆 파일(`<이름>.limnverdicts.json`)에 판정 낱말을 다섯까지(예: 채택·보류·삭제) 선언하면, 사람이 버튼 한 번으로 그중 하나를 고르고(메모 칸 아래는 고른 자리, 그림 문서·보기 전용 PDF의 쪽 아래는 그 쪽 전체) 핀이 그것을 `verdict` 로 담는다. 판정은 만든 뒤 바뀌지 않고, 그 저장소의 에이전트가 그 저장소의 규칙대로 실행한다
- 닫힌 핀에는 [답글] 하나: 사람이 단 답글은 핀을 에이전트에게 되돌린다(보내기 전 한 줄로 알리고, 보낸 뒤 되돌릴 수 있다). 삭제한 핀은 30일 동안 휴지통에
- 원고마다 오래 도는 **인스턴스** 하나(systemd 사용자 유닛), `tailscale serve` 로 노출

## 설치

Python 3.10 이상, [uv](https://docs.astral.sh/uv/), SyncTeX 가 되는 TeX 배포판(`latexmk`/`pdflatex`),
Poppler(`pdftoppm`·`pdfinfo`)가 필요하다.

```bash
uv tool install git+https://github.com/dartworklabs/limn@v0.4.75
limn version
```

GitHub SSH 접근이 있으면 `git+ssh://git@github.com/dartworklabs/limn@v0.4.75` 도 된다.

## 서버 하나 띄우기

자기 머신에서 혼자 검토할 때는 로컬 신원 방식을 쓴다. 브라우저는 로컬 소유자로 접속해 에이전트가
처리한 핀을 확인할 수 있고, 에이전트는 API 토큰으로 접속한다.

```bash
limn serve --manuscript ~/papers/paper2 --main main.tex --port 18300 --auth local
```

`http://127.0.0.1:18300/` 을 연다. 테일넷에서 공동 작업할 때는 기본 tailscale 신원 방식을 쓴다.

```bash
limn serve --manuscript ~/papers/paper2 --main main.tex --port 18300
# 여러 문서를 탭으로:
limn serve --manuscript ~/papers/paper2 \
  --doc 'ms=본문:manuscript/main.tex' --doc 'rr=답변서:submission/review_response/review_response.tex'
```

`--main`에는 원고 폴더 맨 위의 LaTeX 파일을 준다. 하위 폴더의 `.tex`가 공용 파일을 읽으면
`--doc 'main=본문:.::manuscript/main.tex'`처럼 원고 루트를 복사 범위로 유지한다. 다른 확장자의
LaTeX 메인이 하위 폴더에 있으면 그 폴더를 `--manuscript`로, 파일 이름을 `--main`으로 준다.

기본으로 `127.0.0.1` 에만 붙는다. tailscale 인스턴스를 나누려면
`tailscale serve --bg --https=18200 http://127.0.0.1:18300` 으로 노출하고, 사람 신원이 전달되는 테일넷 HTTPS
주소를 연다. 기본 신원 방식에서 신원 헤더 없이 루프백 주소를 열면 옛 로컬 에이전트 신원으로 접속해
검토를 확인할 수 없다. 옵션은 `limn serve --help`. 상태(핀·빌드)는
`--state-dir` 또는 `~/.local/share/limn/serve/<원고>-<해시>` 에 쌓인다.

직접 `limn serve --max-connections N`에 양의 정수 N을 주면 리스너별 admitted TCP 연결 수를 제한한다.
pending worker·active 요청·idle keep-alive 소켓을 물리적 정리까지 센다. 포화 소켓은 HTTP 전에 닫고
HTTP 오류 응답을 보내지 않는다. 옵션을 생략하면 기존 무제한 입장과 worker 시작 실패 동작을 유지한다.

켠 상태에서 worker 시작이 불확실하면 입장을 막고 기존 runtime 정리 뒤 nonzero로 끝내며 다른 요청·daemon
빌드·비교가 중단될 수 있다. watcher join은 전체 종료 시간 한도가 아니고 drain·rollback·모든 자식 정리를
더하지 않는다. 운영자가 호스트 한도·합법적 수요·프록시 동작·되돌리기 예산으로 활성화와 N을 따로 결정하며,
옵션을 빼면 무제한 입장으로 돌아간다. 주체별 작업 비용 한도나 완전한 DoS 방어는 아니다.
[운영 설명](docs/handbook/operations.md#선택형-연결-입장-상한)과 [ADR-0016](docs/adr/0016-optional-connection-admission.md)을 본다.

> **보안:** 신원 방식(identity provider) 없이 Limn 을 밖에 열지 않는다. 기본값(`--auth tailscale`)은
> `127.0.0.1` 에 붙고 `tailscale serve` 가 붙여 주는 신원 헤더를 믿는다. 포트에 닿는 테일넷 사람은 누구나
> 공동 작업자이며, 좁히려면 `--members-only` 와 `limn member` 역할을 쓴다. `--auth local` 은 자기 머신의 한
> 사람용이고, `--auth trusted-proxy` 는 인증 리버스 프록시 뒤에서 쓰며 loopback 이 아닌 주소에 `--bind` 할 수
> 있는 유일한 방식이다. 에이전트는 API 토큰(`limn token create`)을 쓴다. 소유자는 인스턴스를 뷰어에서
> **관리 모드**로 전환할 수도 있다. 그 뒤로는 `people.json` 만으로 입장이 정해지고, ssh 로 설정 파일을
> 고치는 대신 화면에서 공저자를 들인다 — 전환은 한 번 누르는 일이고 기본값은 지금 들어오는 사람 그대로이며,
> 쓸 수 없는 `access.json` 은 헤더로 들어온 사람을 전원 거절한다. 프록시 없는 공개 주소도,
> `tailscale funnel` 도 안 된다. [SECURITY.md](SECURITY.md) 참고.

## 인스턴스 (원고마다 하나)

```bash
limn add paper2 --manuscript ~/papers/paper2 --git-pull   # 포트·설정·systemd 유닛 limn@paper2·tailscale serve
         [--ui-lang <ko|en>]                               # 뷰어 화면 언어의 기본값(사람이 고른 언어가 이긴다)
limn list                                                  # 이름표·포트·상태·열린 핀·문서 수
limn status paper2 · limn url paper2 · limn snippet paper2 # 자세히 · 테일넷 주소 · AGENTS.md 조각
limn update [--dry-run] [--ref vX.Y.Z]                     # uv tool 로 다시 설치, 켜진 인스턴스 재시작
limn stop paper2 · limn start paper2 · limn remove paper2
limn token create paper2 · limn member add paper2 <login> --role viewer   # 에이전트 토큰(한 번만 보임) · 역할
limn member add paper2 <login> --role owner                 # 최초 소유자 — CLI 만 만든다
limn token create paper2 --save                            # 이 머신 에이전트의 토큰 파일 ~/.config/limn/paper2.token
```

설정은 `~/.config/limn/<이름>.env`, 상태는 기본 `~/.local/share/limn/<이름>`.

**문서 하나에 인스턴스 하나.** 원고 저장소는 뿌리의 `.limn/claims.json`(형식 `limn-claims/1`: 인스턴스 주소마다
맡은 문서를 저장소 기준 상대 경로로)에 어느 인스턴스가 어느 문서를 띄우는지 적을 수 있다. 그러면 `limn add`·
`limn doc add`·`limn doc build`·`limn start` 와 서버 자신이 다른 인스턴스가 맡은 문서를 거절하고, 그 인스턴스의
주소를 대며 그쪽으로 안내한다. `--ignore-claims` 는 큰 경고를 남기고 계속한다. `limn snippet <이름>` 은 커밋할
이 인스턴스의 항목을, `limn status <이름>` 은 문서마다의 담당을 보인다. 이 파일이 없는 저장소는 지금과 같다.

자세히: [docs/handbook/instances.md](docs/handbook/instances.md).

## 에이전트에게

에이전트는 `pins.md`(`curl -s <base>/pins.md`) 또는 `GET /api/pins` 를 읽고, 고치기 직전에 그 핀 하나만
claim 한 뒤, `reply`(무엇을 고쳤는지)와 `ref`(커밋·PR)를 남겨 닫는다. 사람이 확인하거나, 틀린 점을
답글로 달면 핀이 다시 열려 열린 표로 돌아온다. 인증은
`limn token create <인스턴스>` 로 받은 토큰(`Authorization: Bearer …`)으로 한다. 인스턴스를 띄운 머신의
에이전트는 토큰을 `~/.config/limn/<인스턴스>.token`(`limn token create <인스턴스> --save`)에서 읽는다. 에이전트는
확인(confirm)하지 않고, 남이 claim 한 핀·검토 대기 핀·담당이 사람인 핀은 건너뛴다. 전체 절차는
[skill/SKILL.ko.md](skill/SKILL.ko.md), API 계약은 [docs/handbook/api.md](docs/handbook/api.md). `pins.md` 형식과 HTTP API 는
고정된 계약이라 UI 언어와 상관없이 바뀌지 않는다.

## 문서

| | |
|---|---|
| [skill/SKILL.ko.md](skill/SKILL.ko.md) | 에이전트 절차(에이전트 런타임에 스킬로 설치) |
| [docs/handbook/](docs/handbook/index.md) | System Handbook: 목적·구조·핀 도메인·뷰어·빌드와 동기화·HTTP API 와 `pins.md` 형식·운영·인스턴스·검증·변경 흐름·코딩 규칙 |
| [docs/adr/](docs/adr/) | 설계 결정 기록(ADR) |
| [SECURITY.md](SECURITY.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [CHANGELOG.md](CHANGELOG.md) | |

접근 제어 설계: [ADR-0002 접근 제어·협업 경계·동기화](docs/adr/0002-access-control.md) (v0.2 단계는 구현됨, 이후 단계는 제안).

## 라이선스

Limn is licensed under AGPL-3.0-only. Commercial licenses are available from Dartwork (contact via GitHub issues for now).
동봉한 제3자 구성 요소: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). 이름과 로고: [TRADEMARKS.md](TRADEMARKS.md).

## 출처와 이전

Limn 은 2026-09-21 writing-agent-playbook 저장소의 `manuscript-pin-picker` 스킬(서버
`scripts/pin_server.py`)로 시작했고, 논문별 인스턴스 관리 도구 `bin/pin-viewer.sh`(systemd 유닛
`pin-viewer@<이름>`, 2026-09-23부터)는 dotfiles 저장소에 있었다. 2026-09-25 둘을 이력째 이 저장소로
옮기고(`git filter-repo`, `--allow-unrelated-histories` 로 합침) 이름을 Limn 으로 바꿨다. 가져온 이력의
개인 정보는 자리표시자로 바꿨다.

### `pin-viewer@<이름>` 에서 옮기기

아무 것도 지우지 않는다. 포트·테일넷 주소·핀이 그대로 이어진다.

```bash
uv tool install git+https://github.com/dartworklabs/limn@v0.4.75
limn migrate --dry-run            # 계획: ~/.config/pin-viewer/<이름>.env -> ~/.config/limn/<이름>.env
limn migrate                      # 설정 복사(여러 번 불러도 같다, 옛 파일은 남는다)
# 인스턴스마다:
systemctl --user disable --now pin-viewer@<이름>.service
limn start <이름>                 # limn@.service 를 쓰고 limn@<이름> 기동, 200 대기. serve 항목은 그대로
limn status <이름>                # active, 로컬 200, 테일넷 주소, 열린 핀 수가 같은지
```

상태 폴더는 제자리에 둔다(새 설정이 그 경로를 가리킨다). `~/.local/share/pin-viewer/<이름>` 의 상태를
`~/.local/share/limn/<이름>` 으로 옮기려면 옛 유닛을 끈 뒤, `limn start` 전에
`limn migrate --move-state <이름>` 을 실행한다. 모든 인스턴스가 `limn@` 으로 돌면
`~/.config/systemd/user/pin-viewer@.service`·`~/.config/pin-viewer/`·옛 `~/.local/bin/pin-viewer` 는 지워도 된다.
