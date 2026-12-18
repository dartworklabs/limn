<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/wordmark-dark.svg">
    <img src="docs/assets/brand/wordmark-light.svg" alt="Limn (림)" height="72">
  </picture>
</h1>

<p align="center"><strong>PDF에서 고칠 곳을 짚으면 소스의 해당 줄을 찾습니다.</strong></p>

<p align="center">
  <a href="https://github.com/dartworklabs/limn/releases/latest"><img alt="최신 릴리스" src="https://img.shields.io/github/v/release/dartworklabs/limn?style=flat-square&amp;label=release&amp;labelColor=6b6a66&amp;color=3b3c42"></a>
  <a href="LICENSE"><img alt="라이선스: AGPL-3.0" src="https://img.shields.io/github/license/dartworklabs/limn?style=flat-square&amp;labelColor=6b6a66&amp;color=3b3c42"></a>
  <a href="https://github.com/dartworklabs/limn/actions/workflows/ci.yml"><img alt="CI 상태" src="https://img.shields.io/github/actions/workflow/status/dartworklabs/limn/ci.yml?branch=main&amp;style=flat-square&amp;label=CI&amp;labelColor=6b6a66"></a>
</p>

<p align="center"><a href="README.md">English</a> | 한국어 | <a href="https://dartworklabs.github.io/limn/ko/">사용 안내서</a></p>

**Limn**(림)으로 PDF를 읽다가 고칠 곳에 메모를 남겨 보세요. 문장을 드래그하고
“이 용어를 여기서 먼저 정의하면 어떨까요?”라고 쓰면 Limn이 SyncTeX로 해당 `.tex` 파일과 줄을 찾습니다.
이렇게 위치와 메모를 함께 저장한 것이 **핀**입니다. 직접 원고를 고치거나 공저자나 에이전트에게
수정을 맡긴 뒤 브라우저에서 결과를 확인할 수 있습니다.

- **검토 링크를 받았다면** 설치할 필요 없이 브라우저에서 링크를 열고 [첫 핀을 남깁니다](docs/README.ko.md#첫-핀-남기기).
- **내 문서로 시작하려면** [Limn을 설치](#설치)한 뒤 [LaTeX 원고를 열거나](#서버-하나-띄우기) [Markdown으로 먼저 써 봅니다](docs/README.ko.md#tex-없이-시작하기).
- **함께 검토하려면** [공저자와 원고를 공유](#공저자와-원고-공유하기)하거나 [에이전트를 연결](#에이전트에게-수정-맡기기)합니다.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/app-dark.png">
    <img src="docs/assets/app-light.png" alt="Limn에서 연 논문과 원문 18행, 20행, 30행에 연결된 핀 세 개" width="880">
  </picture>
</p>

## 설치

서버를 실행할 컴퓨터에 Python 3.10 이상과 Git, [uv](https://docs.astral.sh/uv/)가 필요합니다.
서버는 Python 표준 라이브러리만 사용하고 브라우저 뷰어에는 PDF.js가 들어 있습니다.

```bash
uv tool install git+https://github.com/dartworklabs/limn@v0.4.77
limn version
```

GitHub에 SSH로 접속한다면 설치 주소로 `git+ssh://git@github.com/dartworklabs/limn@v0.4.77`을 써도 됩니다.

**LaTeX 원고를 열려면** `latexmk`, `synctex`, 원고에 맞는 엔진(보통 `pdflatex`)이 포함된 TeX 배포판과
Poppler(`pdfinfo`, `pdftoppm`, `pdftotext`)도 설치합니다.
[Markdown과 텍스트 파일](docs/README.ko.md#tex-없이-시작하기)은 빌드 도구 없이 열 수 있습니다.

## 서버 하나 띄우기

기존 원고 폴더에서 터미널을 엽니다. 명령의 `.`은 현재 폴더를 뜻합니다.
`main.tex`는 그 폴더 바로 아래에 있는 LaTeX 메인 파일 이름으로 바꿉니다.

**신뢰하는 원고만 여세요.** 원고에 포함된 빌드 스크립트가 내 계정 권한으로 실행될 수 있습니다.
`--auth local`을 쓰면 같은 컴퓨터에서 브라우저로 접속한 사람은 누구나 소유자 권한을 얻습니다.
혼자 쓰는 컴퓨터에서만 실행하고 이 포트를 공유하거나 외부로 전달하지 마세요.

```bash
limn serve --manuscript . --main main.tex --port 18300 --auth local
```

1. 터미널은 열어 둡니다. `address` 옆에 표시된 주소를 브라우저에서 열고 PDF가 뜰 때까지 기다립니다.
2. 한 문장을 드래그합니다. **자세히**를 눌러 원문 파일과 줄을 확인하고 메모를 쓴 뒤 **핀 저장**을 누릅니다.
   짧은 메모는 선택 영역 아래에 바로 쓰고 **저장**을 눌러도 됩니다.
3. 번호가 붙은 핀을 열어 메모와 위치를 확인합니다. 편집기에서 `.tex` 파일을 고쳤다면
   **PDF 재빌드**를 눌러 결과를 확인합니다.
4. 서버를 끄려면 터미널에서 **Ctrl+C**를 누릅니다. 같은 폴더에서 같은 명령을 실행하면 이어서 검토할 수 있습니다.
   핀과 빌드 결과를 저장한 폴더는 터미널의 `state` 줄에 나옵니다.

포트가 이미 사용 중이면 `--port 18300`을 빼고 실행하세요. Limn이 빈 포트를 찾습니다.
[서버가 뜨지 않거나 원문 위치가 보이지 않을 때](docs/README.ko.md#문제-해결)

## 다른 문서도 함께 열기

본문과 답변서를 탭으로 나눠 보려면 앞서 띄운 서버를 끄고 파일마다 `--doc`을 하나씩 지정합니다.
두 파일이 모두 있는 폴더에서 실행합니다.

```bash
limn serve --manuscript . --auth local \
  --doc 'main=Manuscript:main.tex' --doc 'reply=Response:response.tex'
```

한 명령에는 `--main`과 `--doc` 중 하나만 씁니다. `--doc`에는 문서를 구별하는 키, 탭에 표시할 이름,
원고 폴더를 기준으로 한 파일 경로를 차례로 적습니다. 기존 본문의 핀과 빌드 이력을 유지하려면
본문을 첫 번째 문서로 두고 키를 `main`으로 지정합니다.

| 열려는 문서 | 여는 방법 |
| --- | --- |
| 상위 폴더의 파일도 읽는 하위 폴더 원고 | `--doc 'main=Manuscript:.::paper/main.tex'`로 원고 폴더 전체를 빌드에 포함합니다. |
| 노트나 코드 | `--doc 'notes=Notes:notes.md'`는 Markdown을 화면에 그립니다. `--doc 'code=Code:plot.py'`는 원문을 줄 단위로 보여 줍니다. 두 경우 모두 핀은 해당 파일의 줄을 가리킵니다. |
| 원본 소스가 없는 PDF | `--doc 'review=Review:review.pdf'`로 보기 전용 탭을 엽니다. |
| 코드로 그린 그림 | `--doc 'fig=Figures:figures.limnmap.json'`으로 [PDF와 요소 지도](docs/handbook/build-sync.md#그림-문서)를 엽니다. 핀은 해당 요소를 그린 코드 줄을 가리킵니다. 그 줄을 찾을 수 없으면 선택한 영역을 표시합니다. 소유자는 `limn doc build`로 빌드 명령을 지정할 수 있습니다. |

## 공저자와 원고 공유하기

공저자와 답글로 질문을 주고받거나 `@`로 다른 사람을 태그할 수 있습니다. 핀마다 담당자를 정하고 변경 내용도 확인할 수 있습니다.
문서에 ‘채택’, ‘보류’ 같은 [판정](docs/handbook/viewer.md#판정-핀)을 다섯 가지까지 지정할 수도 있습니다.
한번 고른 판정은 바뀌지 않습니다. 삭제한 핀은 30일 동안 휴지통에 남습니다.

**공유하기 전에 접근 권한을 확인하세요.** 공개할 수 없는 파일은 원고 폴더 밖에 둡니다.
Limn을 인터넷에 직접 공개하거나 `tailscale funnel`을 사용하지 마세요. 먼저 [보안 안내](SECURITY.md)를 읽어 주세요.

- **Tailscale**은 `limn serve`에서 `--auth`를 생략하면 쓰는 기본 인증 방식입니다.
  Limn은 `127.0.0.1`에서 접속을 받고 [`tailscale serve`](docs/handbook/operations.md#tailscale-serve-뒤에서)가 보낸 신원 헤더를 신뢰합니다.
  [Serve를 설정](#한-번만-공유하기)한 뒤 브라우저에서 테일넷 HTTPS 주소를 여세요.
  로컬 주소로 신원 헤더 없이 직접 접속하면 기본적으로
  에이전트로 인식돼 검토를 마쳐도 **확인**을 누를 수 없습니다.
- **기본 설정에서는 포트에 접속할 수 있는 테일넷 사용자라면 누구나 공동 작업에 참여할 수 있습니다.**
  `--allow`나 `--members-only`로 접근을 제한하고 `limn member`로 역할을 정합니다.
  소유자가 뷰어에서 [관리 모드](docs/handbook/instances.md#뷰어에서-접근을-관리하기)로 전환하면
  두 옵션은 무시되고 `people.json`만으로 접속을 허용할 사람을 정합니다.
  `access.json`을 읽을 수 없으면 신원 헤더를 통해 접속하는 모든 사용자의 요청을 거부합니다.
- **인증 리버스 프록시 뒤에서 실행할 때**는 `--auth trusted-proxy`와 `--trusted-proxies`를 지정합니다.
  루프백 밖의 주소에 바인드할 때는 이 방식만 사용합니다.

### 한 번만 공유하기

앞서 띄운 로컬 서버를 먼저 끕니다. `--auth local`로 실행한 서버는 절대 공유하지 마세요.
사설 테일넷에서 로컬 포트 `18300`이 비어 있고 HTTPS 포트 `18200`에 기존 Serve 설정이 없는지 확인합니다.

**기본 설정으로 같은 원고 폴더를 공유하면 앞서 혼자 남긴 메모도 공저자에게 보입니다.**
아래 명령은 검토할 때마다 내 계정만 접근할 수 있는 새 상태 폴더를 만듭니다.
`base`가 원고 폴더 밖을 가리키는지 확인하고, 이메일 주소 두 개를 본인과 공저자의
Tailscale 로그인으로 바꾼 뒤 원고 폴더에서 실행합니다.

```bash
base="${XDG_DATA_HOME:-$HOME/.local/share}/limn/reviews"
mkdir -p "$base" &&
  shared=$(mktemp -d "$base/review.XXXXXXXX") &&
  limn serve --manuscript . --main main.tex --port 18300 \
    --state-dir "$shared" --auth tailscale --allow alice@example.com,bob@example.com
```

1. Limn이 `address`를 표시할 때까지 기다린 뒤 Serve를 설정합니다. `state`에 나온 경로도 기록해 둡니다.
   같은 검토를 이어 가려면 `--state-dir`에 이 경로를 넣어 `limn serve` 명령만 다시 실행합니다.
   위 명령을 전부 다시 실행하면 새 검토가 시작됩니다.
2. 다른 터미널에서 `tailscale serve --bg --https=18200 http://127.0.0.1:18300`을 실행하고
   표시된 HTTPS 주소를 공저자에게 보냅니다.
3. 검토가 끝나면 **Limn을 끄거나 포트를 다시 쓰기 전에** `tailscale serve --https=18200 off`로 공유를 종료합니다.

### 서버를 계속 실행하려면

systemd와 Tailscale을 쓰는 Linux에서는 원고마다 이름을 붙여 **인스턴스**를 사용자 서비스로 실행할 수 있습니다.
인스턴스의 기본 상태 폴더는 앞서 실행한 로컬 서버의 상태 폴더와 다릅니다.

**새 검토를 시작할 때는 새 인스턴스 이름을 쓰세요.** 아래 예제의 `paper2`를 이전에 사용한 적 없는 이름으로
바꿉니다. `limn remove`로 인스턴스를 지워도 상태 폴더는 남습니다. 같은 이름을 다시 쓰면 예전 핀이 보이고
이전 멤버가 새 원고에 접근할 수 있습니다.

1. 원고 폴더에서 `limn add paper2 --manuscript . --main main.tex --no-start`를 실행합니다.
   서비스를 시작하기 전에 설정만 만듭니다.
2. 멤버만 접속하게 하려면 `~/.config/limn/paper2.env`에 `MEMBERS_ONLY=1`을 설정합니다.
3. `limn member add paper2 alice@example.com --role owner`에서 이메일 주소를 소유자의 Tailscale 로그인으로 바꿔
   첫 소유자를 등록합니다. 공저자도 같은 명령에서 로그인과 [역할](docs/handbook/instances.md#접근-토큰과-멤버)을 바꿔 등록합니다.
   핀을 남길 사람은 `editor`, 읽기만 할 사람은 `viewer`로 지정합니다.

| 할 일 | 인스턴스 이름이 `paper2`일 때 쓰는 명령 |
| --- | --- |
| 서비스를 시작하고 Tailscale Serve 설정하기 | `limn start paper2` |
| 서비스 상태나 HTTPS 주소 확인하기 | `limn status paper2` 또는 `limn url paper2` |
| 원고 저장소의 `AGENTS.md`에 넣을 안내문 출력하기 | `limn snippet paper2` |
| Tailscale Serve 설정을 유지한 채 서비스 멈추기 | `limn stop paper2` |
| 인스턴스 전체의 업데이트 계획 확인하기 | `limn update --dry-run` |

다른 인스턴스가 `.limn/claims.json`에서 이미 그 문서를 맡았다면 Limn이 안내하는 주소로 접속합니다.
원격 브랜치에 푸시할 수 있는 사람을 모두 신뢰할 때만 [`--git-pull`](docs/handbook/build-sync.md#자동-확인)을 켭니다.
자동으로 변경을 받으려면 로컬 `main`이 원격 `*/main`을 추적해야 합니다.
수동 재빌드는 다른 브랜치에서도 현재 브랜치의 업스트림에서 변경을 가져오려고 시도합니다.

## 에이전트에게 수정 맡기기

에이전트에 [Limn 스킬](skill/SKILL.ko.md)과 API 토큰을 설정합니다. 서버 컴퓨터에서 작업하는 에이전트라면
`limn token create paper2 --save`로 `~/.config/limn/paper2.token`에 토큰을 저장합니다.
다른 컴퓨터에서 작업한다면 `limn token create paper2`를 실행합니다. 토큰은 이때 한 번만 표시됩니다.
`limn serve`로 직접 띄운 서버라면 `paper2` 대신 `--state-dir` 뒤에 터미널의 `state` 줄에 나온 경로를 적고
`--save`는 생략합니다. 저장소에는 토큰을 넣지 마세요.

아래는 일반 수정 요청을 처리하는 순서입니다. [다른 종류의 핀을 처리하는 방법](skill/SKILL.ko.md#핀-처리)은 스킬에서 확인하세요.

1. 에이전트는 핀을 맡거나 내용을 바꾸기 전에 작업에 쓸 API 토큰으로 `GET /pins.md`를 읽습니다.
   머리말의 [`요청자:` 줄](skill/SKILL.ko.md#인증)에서 신원을 확인하고 예상과 다르면 작업을 멈춥니다.
   이미 누군가 맡았거나 사람에게 배정된 핀, 검토를 기다리는 핀은 건너뜁니다.
2. 수정 직전에 핀 하나를 맡습니다. 수정 내용(`reply`), 커밋이나 풀 리퀘스트(`ref`),
   고친 줄(`changes`)을 기록하고 핀을 닫습니다.
3. 사람이 수정 내용을 검토하고 **확인**을 누릅니다. 더 고칠 점이 있으면 사람을 태그하지 않고
   **답글**을 보내 핀을 다시 엽니다. **확인**은 사람만 할 수 있습니다.

## 문서

- [사용 안내서](docs/README.ko.md)와 [에이전트 작업 절차](skill/SKILL.ko.md)
- 사용 안내서를 로컬에서 HTML로 읽으려면 저장소 루트에서 `uv run --locked tools/build_docs.py`를 실행한 뒤
  브라우저에서 `build/docs/ko/index.html`을 여세요.
- [보안 안내](SECURITY.md), [기여 방법](CONTRIBUTING.md), [릴리스 기록](CHANGELOG.md)
- `limn serve --help`로 `--state-dir`, `--ui-lang`, `--max-connections` 등 모든 옵션을 확인할 수 있습니다.
- [시스템 핸드북](docs/handbook/index.md)에서 [서버 실행 옵션](docs/handbook/operations.md#실행-인자),
  [연결 수 제한](docs/handbook/operations.md#선택형-연결-입장-상한), [인스턴스 명령](docs/handbook/instances.md#명령),
  [HTTP API와 `pins.md` 형식](docs/handbook/api.md)을 설명합니다. API와 `pins.md` 형식은 화면 언어와 관계없이 같습니다.
- [설계 결정 기록](docs/adr/index.md)에서 [접근 제어](docs/adr/0002-access-control.md)와
  [연결 수 제한](docs/adr/0016-optional-connection-admission.md)을 다룹니다.

## 라이선스

Limn은 [AGPL-3.0-only](LICENSE)로 배포합니다. 상용 라이선스는 GitHub 이슈를 통해 Dartwork에 문의하세요.
[제3자 구성 요소 고지](THIRD_PARTY_NOTICES.md)와 [이름 및 로고 사용 안내](TRADEMARKS.md)도 참고하세요.

## 출처와 이전

Limn은 2026-09-21에 writing-agent-playbook 저장소의 `manuscript-pin-picker` 스킬(서버
`scripts/pin_server.py`)로 시작했습니다. 인스턴스 관리 도구 `bin/pin-viewer.sh`(systemd 유닛
`pin-viewer@<이름>`, 2026-09-23부터)는 dotfiles 저장소에 있었습니다.
2026-09-25에 두 도구를 이력째 이 저장소로 옮기고(`git filter-repo`, `--allow-unrelated-histories`로 병합)
이름을 Limn으로 바꿨습니다. 가져온 이력의 개인 정보는 자리표시자로 바꿨습니다.

### `pin-viewer@<이름>`에서 옮기기

1. [Limn을 설치](#설치)하고 `limn migrate --dry-run`으로 변경 계획을 확인합니다.
2. `limn migrate`로 `~/.config/pin-viewer/`의 설정을 `~/.config/limn/`으로 복사합니다.
   기존 파일은 남겨 두고 기존 상태 폴더를 그대로 사용합니다. 여러 번 실행해도 됩니다.
3. 인스턴스마다 화면에 나온 명령으로 기존 유닛을 끄고 Limn을 시작합니다. 상태 폴더도 옮기려면
   **기존 유닛을 끄고 새 유닛을 시작하기 전에** `limn migrate --move-state paper2`에서
   `paper2`를 해당 인스턴스 이름으로 바꿔 실행합니다. `~/.local/share/pin-viewer/` 아래의 상태 폴더가
   `~/.local/share/limn/` 아래로 옮겨집니다.
4. 화면에 나온 `limn status` 명령으로 서비스가 실행 중이고 로컬 응답이 HTTP 200인지 확인합니다.
   포트와 테일넷 주소, 열린 핀 수도 이전과 같아야 합니다.

모든 인스턴스가 `limn@`으로 실행되면 `~/.config/systemd/user/pin-viewer@.service`,
`~/.config/pin-viewer/`, 예전 `~/.local/bin/pin-viewer`를 지워도 됩니다.
