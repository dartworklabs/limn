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

<p align="center"><a href="README.md">English</a> | 한국어 | <a href="https://dartworklabs.github.io/limn/ko/guide.html">사용 안내서</a></p>

원고를 읽다가 고칠 곳을 골라 메모를 남기세요. **Limn**(림)이 그 대목의 원본 파일과 줄을 찾아 **핀**으로 묶어 두면,
공저자나 AI 에이전트가 바로 그 줄을 고칩니다.

- **[검토 링크를 받았다면](docs/README.ko.md#첫-핀-남기기)**

  브라우저에서 첫 핀을 남깁니다. Limn은 설치하지 않아도 됩니다.
- **[내 원고를 검토받으려면](#설치)**

  Limn을 설치해 원고를 열고 공저자와 공유합니다. 논문이 여럿이면
  [한 주소에서 열 수 있습니다](#한-주소에서-여러-논문-열기).
- **[AI 에이전트에게 맡기려면](#에이전트에게-수정-맡기기)**

  에이전트가 핀을 읽고 원고를 고치면 결과를 확인합니다.

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/site/static/film/film-desk.ko.dark.jpg">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/site/static/film/film-desk.ko.light.jpg">
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/walkthrough/scene.dark.ko.gif">
    <img src="docs/assets/walkthrough/scene.ko.gif" alt="PDF에서 문장을 골라 메모를 남기자 원본 줄 번호가 붙은 핀이 생기고, 에이전트가 그 줄을 고친 뒤 사람이 확인을 누르는 과정입니다." width="880">
  </picture>
</p>

LaTeX, Typst, 한글(HWP), Word, Markdown, 텍스트, 소스 코드를 열 수 있습니다. PDF에서 고른 대목의 줄은 LaTeX라면
SyncTeX로, Typst라면 컴파일러의 배치 정보로 찾습니다. 한글과 Word 문서에서는 줄 대신 문단을 가리킵니다. TeX를 설치하기 전에 둘러보려면 `limn demo`로 [예제를 엽니다](docs/README.ko.md#tex-없이-시작하기).

## 설치

문서를 띄울 컴퓨터에 Limn을 설치합니다. macOS와 Linux에서 실행되며 Git과
[uv](https://docs.astral.sh/uv/getting-started/installation/)가 필요합니다. LaTeX 원고를 열려면 TeX 배포판과 Poppler도
있어야 합니다. [Markdown과 텍스트 파일](docs/README.ko.md#tex-없이-시작하기)에는 둘 다 필요 없습니다.

TeX 대신 [Docker](https://docs.docker.com/get-started/get-docker/)만 있어도 됩니다. 이때는 아래의 TeX와 Poppler 설치를
건너뜁니다. `limn serve`는 `latexmk`를 찾지 못하면 TeX를 컨테이너에서 실행합니다. 처음에는 이미지를 만드느라 몇 분이
걸리고(회선이 느리면 더 걸립니다) 디스크를 1.4 GB쯤 씁니다. 다음부터는 만들어 둔 이미지를 씁니다.
원본 없이 PDF만 열 때도 Poppler 대신 Docker를 쓸 수 있습니다. 이때 만드는 이미지는 0.7 GB쯤입니다.

### macOS

[Homebrew](https://brew.sh)로 uv와 Poppler를 설치하고 이어서 TeX를 설치합니다.

```bash
brew install uv poppler
brew install --cask mactex-no-gui
```

`mactex-no-gui`는 데스크톱 앱을 뺀 [MacTeX](https://www.tug.org/mactex/)입니다. `latexmk`와 `synctex`가 들어 있는 TeX
배포판이 이미 있으면 건너뜁니다. 설치가 끝나면 셸이 TeX 명령을 찾도록 새 터미널을 엽니다.

### Debian이나 Ubuntu

```bash
sudo apt install git curl latexmk texlive-latex-extra poppler-utils
curl -LsSf https://astral.sh/uv/install.sh | sh
```

이 패키지들은 `pdflatex`로 빌드합니다. 원고가 다른 엔진을 쓰면 그 엔진도 설치합니다. 설치가 끝나면 셸이 `uv`를 찾도록
새 터미널을 엽니다.

Limn을 실제로 써 본 가장 오래된 시스템은 Ubuntu 20.04와 Debian 11입니다. 배포판에 들어 있는 Git 2.25, Poppler 0.86,
latexmk 4.67, TeX Live 2019로 됩니다. Fedora, Arch, Alpine에서 설치할 패키지는
[운영 문서](docs/handbook/operations.md#요구-환경)에 있습니다.

### Limn 설치

```bash
uv tool install git+https://github.com/dartworklabs/limn@v0.9.4
limn version
```

셸이 `limn`을 찾지 못하면 `uv tool update-shell`을 실행하고 새 터미널을 엽니다.
GitHub에 SSH로 접속한다면 이 주소로 설치합니다.

```bash
uv tool install git+ssh://git@github.com/dartworklabs/limn@v0.9.4
```

시스템의 Python이 3.10보다 낮으면 uv가 3.10 이상을 받아 줍니다. 서버는 Python 표준 라이브러리만 사용하고 브라우저
뷰어에는 PDF.js가 들어 있습니다.

### Limn 업데이트

`limn update`는 최신 릴리스를 설치하고 핀과 설정은 그대로 둡니다.
[인스턴스](#서버-계속-실행하기)는 새 버전으로 저절로 다시 시작됩니다. 손수 띄운
`limn serve`는 따로 다시 시작해야 합니다.

```bash
limn update --dry-run
limn update
```

첫 번째 명령은 무엇이 바뀔지 보여 주기만 합니다. 이전 버전으로 돌아가려면 `limn update --ref v<이전 버전>`을 실행합니다.

연결이 끊기는 등으로 업데이트가 중간에 멈췄다면 `limn update`를 다시 실행합니다. 셸이 `limn`을 찾지 못하면
`uv tool uninstall dartwork-limn`을 실행하고 위의 명령으로 다시 설치합니다. 핀과 설정은 그대로 남습니다.

Linux에서 사용자 systemd를 쓰면 인스턴스를 운영하는 계정마다 자동 업데이트를 켤 수 있습니다.
이 명령이 들어 있는 버전을 설치하고 인스턴스를 한 번 재시작한 뒤 `limn auto-update enable`을 실행합니다.
한 시간마다 새 정식 릴리스를 확인합니다. 실행 중인 모든 인스턴스에서 시작이나 문서 열기, 초안 입력, 저장 후
15분이 지나고 빌드와 문서 전송이 끝났을 때 적용합니다. 열어 둔 탭의 자동 조회는 대기 시간을 늘리지 않습니다.
재시작에 실패하면 인터넷 연결 없이 이전 버전으로 돌아갑니다.

설치 전에 `limn auto-update check`로 후보와 보류 사유를 확인할 수 있습니다.
최근 결과는 `limn auto-update status`로 보고, 예약은 `limn auto-update disable`로 끕니다.

**설정 → 업데이트 확인**에서 최신 정식 버전을 볼 수 있습니다. 자동 업데이트를 켠 계정의 운영자는
`limn auto-update allow-viewer paper tailscale alice@example.com bob@example.com`처럼 기존 소유자를 한 명 이상 지정할 수 있습니다.
지정한 소유자 중 한 명이 승인하면 이 계정에서 실행 중인 관리 서버를 함께 업데이트하고 재시작합니다.
다시 지정하면 전체 명단을 교체합니다. 모두의 허가를 철회하려면 `limn auto-update deny-viewer`를 실행합니다.

## 서버 하나 띄우기

어느 파일이 메인인지, 무엇이 없는지 모르겠다면 원고 폴더에서 `limn doctor`를 실행하세요. 바꾸는 것은 없습니다. 문서를
찾고, 필요한 도구가 있는지와 이미 열려 있는지 확인한 뒤 다음에 칠 명령을 보여 줍니다. 파일 하나만 볼 때는
`limn doctor paper.pdf`처럼 씁니다.

기존 원고 폴더에서 터미널을 엽니다. 명령의 `.`은 현재 폴더를 뜻합니다.
`main.tex`는 그 폴더 바로 아래에 있는 LaTeX 메인 파일 이름으로 바꿉니다.

**신뢰하는 원고만 여세요.** 원고에 포함된 빌드 스크립트가 내 계정 권한으로 실행될 수 있습니다.
`--auth local`을 쓰면 같은 컴퓨터에서 브라우저로 접속한 사람은 누구나 소유자 권한을 얻습니다.
혼자 쓰는 컴퓨터에서만 실행하고 이 포트를 공유하거나 외부로 전달하지 마세요.

```bash
limn serve --manuscript . --main main.tex --port 18300 --auth local
```

1. **주소를 엽니다.** 터미널은 열어 둡니다. `address` 옆의 주소를 브라우저에서 열고 PDF가 뜰 때까지 기다립니다.
   Safari 17.4(iOS 17.4), Chrome·Edge 119, Firefox 122나 그보다 새 브라우저를 쓰세요. 더 옛 브라우저에서는 쪽이
   흐린 채 남고 검색이 아무것도 찾지 못합니다.

   <img src="docs/assets/walkthrough/terminal.ko.png" width="376" alt="limn serve를 실행한 터미널에서 address 옆의 주소에 테두리를 둘렀습니다.">

2. **문장을 끌고 메모를 남깁니다.** 메모를 쓰고 **핀 저장**을 누릅니다. **자세히**를 누르면 핀이 가리킬 원문 파일과
   줄이 보입니다.

   <img src="docs/assets/walkthrough/pdf.ko.png" width="376" alt="선택한 문장 아래에 메모 창이 있고 오른쪽 아래에 핀 저장 버튼이 있습니다.">

3. **핀을 엽니다.** 번호를 누르면 메모와 위치가 나옵니다.

   <img src="docs/assets/walkthrough/pdf-pin.ko.png" width="376" alt="핀을 남긴 문장 옆에 번호 1이 있습니다.">

4. **원고를 고치고 다시 빌드합니다.** 편집기에서 `.tex` 파일을 고친 뒤 핀 패널 위쪽의 **재빌드**를 누르면 결과가
   보입니다.

   <img src="docs/assets/walkthrough/pdf-rebuild.ko.png" width="322" alt="핀 패널 위쪽에 원고가 PDF보다 새롭다는 줄과 재빌드 버튼이 있습니다.">

서버를 끄려면 터미널에서 **Ctrl+C**를 누릅니다. 같은 폴더에서 같은 명령을 실행하면 이어서 검토할 수 있습니다.
핀과 빌드 결과를 저장한 폴더는 터미널의 `state` 줄에 나옵니다.

이 주소는 내 컴퓨터에서만 열립니다. 공저자와 함께 보려면
[공저자와 원고 공유하기](#공저자와-원고-공유하기)로 이어 갑니다.

포트가 이미 사용 중이면 `--port 18300`을 빼고 실행하세요. Limn이 빈 포트를 찾습니다.
[서버가 뜨지 않거나 원문 위치가 보이지 않을 때](docs/README.ko.md#문제-해결)

### 원고를 옮기거나 이름을 바꿀 때

핀은 원고 폴더가 아니라 `state` 줄에 나온 폴더에 있고, 그 폴더의 이름은 원고의 경로에서 나옵니다. 옮긴 원고를
옛 상태 폴더로 열면 핀이 모두 제자리에 돌아옵니다.

- **폴더의 이름을 바꾸거나 옮겼을 때.** `limn serve`가 핀 없이 뜨면서 핀이 있는 곳을 알려 줍니다. 서버를 끄고, 알려 준
  `--state-dir`을 붙여 다시 실행하세요. `limn doctor`는 그 옵션을 명령에 넣어 줍니다.
- **`limn add`로 서버를 계속 켜 둘 때.** `~/.config/limn/<이름>.env`의 `MANUSCRIPT`를 새 경로로 고치고
  `limn start <이름>`을 실행하세요.
- **컴퓨터를 바꿨을 때.** 서버를 끄고 상태 폴더를 통째로 새 컴퓨터에 복사한 뒤, 복사한 경로를 `--state-dir`로 주세요.
  원고의 경로는 달라도 됩니다.
- **저장소를 하나 더 복제하거나 worktree를 만들었을 때.** 핀을 따로 두는 두 번째 원고입니다.

원고 안에서는 파일의 이름을 바꾸고 나누고 합쳐도 됩니다. 핀이 글을 따라갑니다. 글이 어디로 갔는지 확실하지 않으면
짐작한 자리로 옮기지 않고, 위치를 잃었다고 표시합니다.

### Typst 원고 검토하기

이 버전의 Limn 소스 폴더에서 서버와 선택 도구를 함께 설치합니다. Rust와 Cargo, Poppler,
원고에 쓰는 글꼴이 필요합니다. 한글 등 시스템 글꼴을 쓰려면 Fontconfig(`fc-list`)도 설치하세요.
서버의 PATH에 Cargo 실행 파일 폴더가 있어야 합니다.

```bash
uv tool install .
cargo install --locked --path typst
limn serve --manuscript /path/to/paper --main main.typ
```

문장, 수식, 표 셀이나 그림을 드래그하면 포함 파일까지 찾아 원문 줄을 보여 줍니다.
메모, 질문 또는 제안 수정을 저장하세요. 파일을 고치면 자동으로 다시 빌드하고, 실패하면
직전 PDF를 유지합니다. 원문 범위가 하나로 정해지지 않아도 영역 핀을 남길 수 있습니다.

여러 폴더의 자료를 함께 쓰면 `--doc 'paper=본문:paper::src/main.typ'`처럼 빌드 루트를 지정합니다.
컴파일러는 그 안의 파일만 읽습니다. 외부 패키지는 내려받지 않으므로 필요한 소스를 원고에 두고
상대 경로로 불러오세요. 자동 생성한 내용은 정의한 줄을 가리킬 수 있습니다. LaTeX용 변경 비교 PDF는
제공하지 않습니다. [빌드 제한과 배포 방법](docs/handbook/build-sync.md#typst-빌드)을 참고하세요.

### 한글이나 Word 문서 검토하기

`.hwp`, `.hwpx`, `.docx` 파일을 한글이나 Word 없이 열 수 있습니다. 화면은
[Docker](https://docs.docker.com/get-started/get-docker/)에 넣은 무료 도구가 그립니다. 처음 한 번 이미지를 만듭니다.
몇 분이 걸리고 디스크를 0.7 GB쯤 씁니다.

```bash
limn para setup
limn serve --manuscript . --auth local --doc 'report=보고서:보고서.hwp'
```

문장, 표 칸, 글상자를 드래그하면 핀이 그 문단을 가리킵니다. 에이전트는 `limn para`로 원본 파일의 그 문단만
고칩니다. 나머지는 그대로이고, 고치기 전 파일을 20개까지 남깁니다. 고치기 전에 한글이나 Word에서 파일을 닫으세요.
머리말과 꼬리말, 따로 선 수식, 자동 번호, 그림 속 글자를 드래그하면 핀이 문단 대신 쪽의 그 영역을 가리킵니다.

```bash
limn para show 보고서.hwp 41-43
limn para set 보고서.hwp 41 --was '지금 글' --text '새 글'
```

한컴과 Microsoft의 글꼴은 배포할 수 없어서 줄바꿈과 쪽 나눔이 다를 수 있습니다. 문서에 쓴 글꼴을 문서 옆
`fonts` 폴더에 넣으면 그 글꼴로 그립니다. 표의 행과 열, 그림, 서식, Word의 글상자는 한글이나 Word에서 고쳐야 합니다.
옛 `.doc` 파일은 `.docx`로 저장한 뒤 여세요. [도구와 제한](docs/handbook/build-sync.md#hwpword-문서)을 참고하세요.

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

열어 둔 문서 둘을 견주려면 [나란히 보기](docs/README.ko.md#문서-나란히-보기)를 사용하세요.

| 열려는 문서 | 여는 방법 |
| --- | --- |
| 상위 폴더의 파일도 읽는 하위 폴더 원고 | `--doc 'main=Manuscript:.::paper/main.tex'`로 원고 폴더 전체를 빌드에 포함합니다. |
| 노트나 코드 | `--doc 'notes=Notes:notes.md'`는 Markdown을 화면에 그립니다. `--doc 'code=Code:plot.py'`는 원문을 줄 단위로 보여 줍니다. 두 경우 모두 핀은 해당 파일의 줄을 가리킵니다. |
| 원본 소스가 없는 PDF | `--doc 'review=Review:review.pdf'`로 보기 전용 탭을 엽니다. |
| 코드로 그린 그림 | `--doc 'fig=Figures:figures.limnmap.json'`으로 PDF와 요소 지도를 엽니다. 두 파일은 그림 저장소가 만듭니다. 처음에 쓸 코드는 [안내](skills/limn/references/figure-map.md)(영어)에 있습니다. 핀은 해당 요소를 그린 코드 줄을 가리킵니다. 그 줄을 찾을 수 없으면 선택한 영역을 표시합니다. Limn에서 그림을 다시 그리려면 `--doc-build 'fig=make_figures.sh'`를 더하고 원고 폴더에 있는 실행 파일 이름을 적습니다. |

### 판정 버튼 두기

검토자가 버튼 하나로 **채택**이나 **보류** 같은 결정을 남기게 할 수 있습니다. 판정 낱말을 적은 파일을
문서 옆에 문서 이름을 따서 둡니다. `main.tex`라면 `main.limnverdicts.json`입니다.

```json
{
  "format": "limn-verdicts/1",
  "verdicts": [
    {"key": "채택"},
    {"key": "보류"},
    {"key": "삭제", "confirm": true}
  ]
}
```

낱말은 한 개에서 다섯 개까지 적습니다. `confirm`을 넣은 낱말은 한 번 더 눌러야 저장됩니다.
그림 문서나 보기 전용 PDF에서 `"page": true`를 넣으면 쪽마다 아래에 판정 버튼 줄이 생깁니다.
파일이 바뀌면 Limn이 다시 읽습니다. Limn은 판정을 기록하기만 하고, 각 판정으로 무엇을 할지는
저장소의 에이전트 규칙이 정합니다.

### 두 언어로 원고 쓰기

한 원고가 다른 원고의 번역이면 둘을 함께 열고 번역 짝으로 선언합니다. 원문을 먼저 적습니다.
인스턴스에서는 `limn doc pair <이름> ms en --restart`가 같은 일을 합니다.

```bash
limn serve --manuscript . --auth local \
  --doc 'ms=본문(한글):paper_kr.tex' --doc 'en=본문(영어):paper_en.tex' --pair ms=en
```

Limn은 두 원고의 구조로 문단을 맞추고, 원고에 표식을 넣지 않습니다. 짝의 연결은 켜진 채로 시작하고
서버가 모두에게 같은 값으로 들고 있습니다. 연결이 켜진 동안 `pins.md`는 위치를 잃지 않고 글 줄에
놓인 열린 줄 핀마다 다른 언어판의 짝 자리를 알려 주고(서버가 두 원고를 읽고 맞출 수 있을 때), 에이전트는 뜻이 바뀌는 수정을 두 원고에 함께
넣어 한 커밋에 담고 표현만 다듬는 수정은 핀이 찍힌 문서만 고칩니다. 한 언어만 작업하는 동안에는 에이전트에게 연결을 꺼 달라고 하세요. 그러면
`pins.md`가 핀이 찍힌 문서만 고치라고 안내합니다.

연결이 켜진 동안 `pins.md`는 번역문의 그 자리가 마지막으로 바뀐 뒤로 원문이 바뀐 문단을
`## 원문이 앞선 문단`에 모읍니다. 앞뒤는 git 커밋의 차례로 가립니다. 에이전트에게 그 문단을 맞춰 달라고
하면 번역문만 고치고 원문은 고치지 않습니다. 이 목록은 후보라서, 목록에 없는 문단도 뜻이 다를 수 있습니다.

브라우저에서는 두 문서 옆의 스위치로 연결을 켜고 끕니다. 연결이 켜진 동안 다른 문서의 탭으로 바꾸면
읽던 문단의 짝 문단에 서고, 핀 카드의 연결 단추가 다른 언어판의 짝 자리를 보여 주며, 핀 목록에
원문이 앞선 문단 구획이 생기고, 나란히 보기는 읽는 문서 옆에 다른 언어판을 엽니다.

## 공저자와 원고 공유하기

공저자는 각자 자기 브라우저에서 검토를 엽니다. [사용 안내서](docs/README.ko.md#검토하고-대화하기)에 나온 대로
핀을 남기고, 답글을 달고, `@`로 다른 사람을 태그하고, 핀을 맡기고, 에이전트가 고친 내용을 확인할 수 있습니다.
삭제한 핀은 30일 동안 휴지통에 남습니다.

Limn은 기본으로 [Tailscale](https://tailscale.com)을 통해 공유합니다. Tailscale은 내 기기와 내가 초대한 사람만
들어올 수 있는 사설망입니다. Limn은 검토를 공개 인터넷에 올리지 않습니다.

### 공유하기 전에

1. **공개할 수 없는 파일은 원고 폴더 밖에 둡니다.** [보안 안내](SECURITY.md)를 읽어 주세요.
2. 이 컴퓨터에 **Tailscale을 설정**하고 테일넷의 [HTTPS 인증서](https://tailscale.com/kb/1153/enabling-https)를 켭니다.
   macOS에서 `tailscale` 명령을 찾지 못하면 [Tailscale CLI 사용법](https://tailscale.com/kb/1080/cli)을 참고합니다.
3. **공저자를 한 명씩 테일넷에 초대합니다**([사용자 초대하기](https://tailscale.com/kb/1371/invite-users)).
   공저자는 각자 Tailscale을 설치하고 로그인합니다. 공저자마다 쓰는 로그인(예: `bob@example.com`)을 적어 둡니다.
4. **`tailscale funnel`은 절대 쓰지 마세요.** 서버가 공개 인터넷에 올라갑니다.

### 한 번만 공유하기

앞서 띄운 로컬 서버를 먼저 끕니다. `--auth local`로 실행한 서버는 절대 공유하지 마세요.
로컬 포트 `18300`이 비어 있는지(`lsof -i tcp:18300`이 아무것도 출력하지 않는지), `tailscale serve status`에서
HTTPS 포트 `18200`에 아무것도 나오지 않는지 확인합니다.

아래 명령은 나만 접근할 수 있는 새 상태 폴더로 검토를 시작하므로, 앞서 혼자 남긴 메모는 공저자에게 보이지 않습니다.
그 메모까지 공유하려면 `shared=$(mktemp …)` 줄을 `shared='<상태 폴더 경로>' &&`로 바꿉니다.
경로에는 로컬 서버의 `state`에 나온 경로를 넣습니다.
이메일 주소를 본인과 공저자의 Tailscale 로그인으로 바꾼 뒤 원고 폴더에서 실행합니다.

```bash
base="${XDG_DATA_HOME:-$HOME/.local/share}/limn/reviews"
mkdir -p "$base" &&
  shared=$(mktemp -d "$base/review.XXXXXXXX") &&
  limn member add --state-dir "$shared" alice@example.com --role owner &&
  limn serve --manuscript . --main main.tex --port 18300 \
    --state-dir "$shared" --auth tailscale --allow alice@example.com,bob@example.com
```

`limn member add`는 본인을 소유자로 등록합니다. 소유자는 접근을 관리하고 휴지통을 비울 수 있습니다.
`--allow` 목록의 나머지 사람은 편집자로 참여합니다.

1. Limn이 `address`를 표시할 때까지 기다린 뒤 Serve를 설정합니다. `state`에 나온 경로도 기록해 둡니다.
   같은 검토를 이어 가려면 `--state-dir`에 이 경로를 넣어 `limn serve` 명령만 다시 실행합니다.
   위 명령을 전부 다시 실행하면 새 검토가 시작됩니다.
2. 다른 터미널에서 `tailscale serve --bg --https=18200 http://127.0.0.1:18300`을 실행하고
   표시된 HTTPS 주소를 공저자에게 보냅니다.
3. 검토가 끝나면 **Limn을 끄거나 포트를 다시 쓰기 전에** `tailscale serve --https=18200 off`로 공유를 종료합니다.

### 참여할 사람 정하기

**`--allow`를 쓰지 않으면 이 컴퓨터에 접속할 수 있는 테일넷 사용자는 누구나 공동 작업에 참여할 수 있습니다.**
`--allow`는 목록에 적은 로그인만 들어오게 합니다. `--members-only`는 `limn member list`에 나오는 사람,
곧 `limn member add`로 등록한 사람과 두 옵션 없이 열려 있던 검토에 핀이나 답글을 남긴 사람을 들어오게 합니다.
두 옵션을 함께 쓰면 어느 한쪽 목록에만 있어도 들어올 수 있습니다. 사람마다 역할이 있습니다.

| 역할 | 할 수 있는 일 |
| --- | --- |
| `owner` | 접근 관리와 휴지통 비우기를 포함한 모든 일 |
| `editor` | 핀 남기기·고치기·닫기·확인·삭제·되살리기, 답글, 재빌드. 역할이 없는 사람은 편집자입니다 |
| `viewer` | 문서, 핀, 답글 읽기 |
| `agent` | API로 핀 처리. 에이전트는 변경을 확인하거나 판정을 남길 수 없습니다 |

역할은 `limn member add`나 `limn member role`로 정합니다. 직접 실행한 `limn serve`에는 `--state-dir`을,
[인스턴스](#서버-계속-실행하기)에는 인스턴스 이름을 씁니다. 소유자는 뷰어에서 **설정** → **접근 관리**를 열고
**화면 관리로 전환**을 누를 수도 있습니다. 다음 화면에서 계속 들어올 사람을 고르고 **화면 관리로 전환**을 한 번 더
누릅니다.

<img src="docs/assets/walkthrough/access.ko.png" width="640" alt="접근 관리 화면에 화면 관리로 전환 버튼과 소유자, 편집자 한 명씩이 보입니다.">

그러면 거기에 적힌 사람만 참여할 수 있고 `--allow`와 `--members-only`는 더 이상 적용되지 않습니다.
Limn이 접근 파일을 읽지 못하면 Tailscale로 로그인해 들어오는 사람은 모두 막습니다.
토큰이 있는 에이전트는 계속 접속할 수 있습니다.

`--auth tailscale`에서는 신원 헤더나 토큰 없이 `127.0.0.1`로 들어온 요청을 에이전트로 처리합니다.
서버를 `--no-agent-loopback`으로 실행하면 이렇게 처리하지 않습니다. 에이전트는 검토를 확인할 수 없습니다.
`--auth local`에서는 같은 요청을 소유자인 본인으로 처리합니다.

**인증 리버스 프록시 뒤에서 실행할 때**는 `--auth trusted-proxy`와 `--trusted-proxies`를 지정합니다.
루프백 밖의 주소에 바인드할 수 있는 방식은 이것뿐입니다.

Limn은 프록시가 알려 준 사람을 그대로 믿으므로 먼저 세 가지를 확인하세요. `--proxy-user-header`로 준 헤더는
방문자가 같은 헤더를 보냈더라도 프록시가 요청마다 직접 써야 합니다. `--proxy-email-header`를 쓴다면 그 헤더와,
`--proxy-name-header`로 준 헤더도 마찬가지입니다. 프록시가 이름 헤더를 쓰지 않으면 두 옵션에 같은 헤더를 주세요. 그러지 않으면 다른 사람에게 보이는
이름을 방문자가 정합니다. 그리고 다른 길로는 서버에 닿을 수 없어야 합니다. `tailscale serve`도, 두 번째 프록시도,
그 컴퓨터의 다른 계정도 안 됩니다. 믿는 주소에서 온 요청은 누구의 이름이든 댈 수 있기 때문입니다.

## 서버 계속 실행하기

systemd와 Tailscale을 쓰는 Linux에서는 원고마다 이름을 붙여 **인스턴스**를 사용자 서비스로 실행할 수 있습니다.
인스턴스는 오류로 멈추면 다시 시작되고, 로그인할 때 시작됩니다. 로그인하지 않아도 부팅할 때 시작되게 하려면
`loginctl enable-linger`를 한 번 실행합니다. 인스턴스의 기본 상태 폴더는 앞서 실행한 로컬 서버의 상태 폴더와 다릅니다.

**macOS에서는** 터미널을 열어 둔 채 `limn serve`를 실행합니다. `caffeinate -i limn serve …`로 실행하면
검토하는 동안 Mac이 잠자기에 들어가지 않습니다. 몇 주씩 이어지는 검토는 Linux 컴퓨터에서 실행합니다.

**새 검토를 시작할 때는 새 인스턴스 이름을 쓰세요.** 아래 예제의 `paper2`를 이전에 사용한 적 없는 이름으로
바꿉니다. `limn remove`로 인스턴스를 지워도 상태 폴더는 남습니다. 같은 이름을 다시 쓰면 예전 핀이 보이고
이전 멤버가 새 원고에 접근할 수 있습니다.

1. 원고 폴더에서 `limn add paper2 --manuscript . --main main.tex --no-start`를 실행합니다.
   서비스를 시작하기 전에 설정만 만듭니다.
2. 멤버만 접속하게 하려면 `~/.config/limn/paper2.env`에 `MEMBERS_ONLY=1`을 설정합니다.
3. `limn member add paper2 alice@example.com --role owner`에서 이메일 주소를 본인의 Tailscale 로그인으로 바꿔
   첫 소유자를 등록합니다. 공저자도 같은 명령에서 로그인과 [역할](#참여할-사람-정하기)을 바꿔 등록합니다.
   핀을 남길 사람은 `editor`, 읽기만 할 사람은 `viewer`로 지정합니다.

| 할 일 | 인스턴스 이름이 `paper2`일 때 쓰는 명령 |
| --- | --- |
| 서비스를 시작하고 Tailscale Serve 설정하기 | `limn start paper2` |
| 서비스 상태나 HTTPS 주소 확인하기 | `limn status paper2` 또는 `limn url paper2` |
| 원고 저장소의 `AGENTS.md`에 넣을 안내문 출력하기 | `limn snippet paper2` |
| Tailscale Serve 설정을 유지한 채 서비스 멈추기 | `limn stop paper2` |
| Limn을 업데이트하고 실행 중인 인스턴스 다시 시작하기 | `limn update` |

**여러 사람이 함께 쓰는 서버에서는** Tailscale Serve 설정을 root와 Tailscale 운영자(operator)로 지정된 계정 하나만
바꿀 수 있습니다. `limn add`나 `limn start`가 `Access denied: serve config denied`로 멈추면 서버 관리자에게
`limn-tailnet`을 설치하고 내 계정에 허용해 달라고 요청하세요. 허용된 뒤에는 `limn start paper2`로 인스턴스를 엽니다.
오류에 함께 나오는 `sudo tailscale set --operator=$USER`는 쓰지 마세요. 지금 운영자인 계정이 권한을 잃습니다.

관리자는 자기 계정에 [Limn을 설치](#limn-설치)하고 `limn tailnet-setup`을 실행해 설치 명령을 확인합니다. 기기마다 한 번
설치하면, 허용한 그룹의 계정은 비밀번호 없이 자기 서버를 테일넷에 열 수 있습니다. Limn이 아닌 서버도 열 수 있으므로,
관리자는 [핸드북의 설치 절](docs/handbook/instances.md#운영자가-아닌-계정의-테일넷-공개)을 읽고 믿는 계정만 있는 그룹을
고릅니다.

다른 인스턴스가 `.limn/claims.json`에서 이미 그 문서를 맡았다면 Limn이 안내하는 주소로 접속합니다.
원격 브랜치에 푸시할 수 있는 사람을 모두 신뢰할 때만 `--git-pull`을 켭니다. 이 옵션을 켜면 Limn은
재빌드하기 전에 업스트림 브랜치에서 머지된 변경을 받아 옵니다. 에이전트의 커밋을 포함해 이 브랜치에
올라온 것은 모두 빌드해서 보여 주므로, GitHub에서 이 브랜치를 보호하고 PR로만 바꾸기를 권합니다.
자동으로 변경을 받으려면 로컬 `main`이 원격 `*/main`을 추적해야 합니다.
수동 재빌드는 다른 브랜치에서도 현재 브랜치의 업스트림에서 변경을 가져오려고 시도합니다.

## 한 주소에서 여러 논문 열기

**홈**은 연구실의 모든 논문을 여는 서버 하나입니다. 한 번 설치하면 사람들은 주소 하나를 열어 브라우저에서 논문을 더하고
골라서 검토하고, 에이전트도 같은 주소로 일합니다. 핀은 논문마다 따로 보관합니다. 홈은 논문을 컨테이너에서만 빌드하므로
[Docker](https://docs.docker.com/get-started/get-docker/)가 필요합니다. 명단은 모든 논문에 하나입니다. 명단에 있는 사람은
모든 논문을 보고, 고른 사람만 보게 할 논문은 따로 정합니다.

```bash
limn home init papers --owner alice@example.com
limn home github add example
limn url papers
```

1. `init`은 본인을 소유자로 명단에 올리고, 실패하면 다시 켜지는 사용자 서비스로 서버를 켭니다. 이메일 주소를 본인의
   Tailscale 로그인으로 바꿉니다. 혼자 쓰는 컴퓨터라면 `--auth local`을 더합니다. 그러면 다른 사람은 열 수 없습니다.
2. `github add`는 그 사용자나 조직의 [fine-grained 토큰](https://github.com/settings/personal-access-tokens/new)을 묻고,
   토큰으로 열 수 있는 저장소를 보여 준 뒤 넣을지 확인합니다. 권한은 **Contents**와 **Metadata** 읽기입니다. 편집자는 그 저장소를 모두
   연결할 수 있으므로, 토큰을 만들 때 저장소를 고르세요.
3. 주소를 열어 **논문 추가**를 누르고 저장소, 브랜치, 원고 파일을 고릅니다. Limn이 저장소를 받아 PDF를 만들고, 1분마다 새 커밋을
   확인합니다. 계산 코드와 원고가 한 저장소에 있어도 됩니다.
4. **사람**을 열어 사람을 들입니다. `limn member add papers bob@example.com --role editor`로도 됩니다. 일부만 볼 논문은 그
   논문의 **···**에서 **볼 수 있는 사람**을 고릅니다. 다른 사람의 목록에는 나오지 않습니다. 자주 함께 고르는 사람은
   그룹으로 묶어 둡니다.

| 할 일 | 명령 |
| --- | --- |
| 쓰던 인스턴스를 핀과 함께 가져오기 | `limn home import paper2`. 옛 주소는 `limn home settle paper2`를 실행할 때까지 그대로 열립니다 |
| 이 서버의 폴더에 있는 원고를 소유자가 고를 수 있게 하기 | `limn home roots add /srv/papers` |
| 폴더를 쓰던 논문을 GitHub에서 받기, 브랜치 바꾸기 | 그 논문의 **···**에서 **GitHub에서 받기**나 **브랜치 바꾸기**, 또는 `limn home follow <논문>`. 핀은 그대로입니다 |
| 논문 목록 보기, 목록에서 빼기 | `limn home papers`, `limn home remove <논문>`. 핀은 남습니다 |
| 따로 켜 둔 Limn을 목록에 넣기 | `limn home link add https://limn.example.ts.net:18015/ --title "히트펌프 리뷰"`. 논문과 핀은 그곳에 그대로 있습니다 |
| 다른 디스크에 백업하기 | `limn home backup --to /mnt/backup`. 매일 하나를 만들고 14일 동안 둡니다 |
| 핀 되살리기 | `limn home restore <파일>` |
| 켜기, 끄기, 업데이트 | `limn start papers`, `limn stop papers`, `limn update` |

에이전트를 연결하려면 홈 화면에서 **에이전트 연결**을 누르고, 글을 복사해 에이전트에게 줍니다. 에이전트가 홈을
[MCP](https://modelcontextprotocol.io) 서버로 등록하고, 열리는 화면에서 **허용**만 누르면 됩니다. MCP 주소를
넣는 앱에는 `https://<홈 주소>/mcp`만 넣으면 됩니다. 그다음 논문 폴더에서 "핀 확인해줘"라고 하세요. 브라우저를
열 수 없는 컴퓨터에서는 **다른 방법**에 있는 일회용 코드 명령을 씁니다. systemd가 없는 Linux에서는
`limn home run`을 씁니다. macOS에서는 혼자 로그인하는 컴퓨터라면 `--auth local`로, 아니면
회사의 로그인 페이지 뒤(`--auth trusted-proxy`)에서 씁니다.

자세한 내용은 [핸드북의 홈 장](docs/handbook/home.md)에 있습니다.

## 에이전트에게 수정 맡기기

Claude Code나 Codex 같은 AI 코딩 에이전트가 핀을 처리할 수 있습니다. 에이전트는 핀을 읽고 원문을 고쳐 커밋한 뒤,
사람이 확인할 메모를 남기고 핀을 닫습니다.

<img src="docs/assets/walkthrough/review.ko.png" width="322" alt="에이전트가 닫은 핀입니다. 답글과 커밋, 이전과 이후 문장이 나오고 아래에 변경 보기, 답글, 확인 버튼이 있습니다.">

1. **Limn 스킬을 설치합니다.** 스킬에는 에이전트가 핀을 읽고 닫는 방법이 적혀 있습니다. 홈이라면
   `limn connect`가 이미 했습니다. 인스턴스이고 Claude Code를 쓴다면 다음 명령을 실행합니다.

   ```bash
   limn skill --install ~/.claude/skills/limn
   ```

   스킬은 영어로 쓰여 있습니다. 다른 에이전트라면 그 에이전트가 읽을 수 있는 폴더에 저장하고 논문 저장소의
   `AGENTS.md`에 그 폴더의 `SKILL.md` 위치를 적습니다. Limn 서버는 시작할 때 자기 계정의 `~/.claude/skills/limn`,
   `~/.codex/skills/limn`, `~/.agents/skills/limn`에 있는 스킬을 자기 버전으로 바꿉니다. 그래서 `limn update`가 서버를
   재시작하고 나면 따로 할 일이 없습니다. 직접 고친 스킬은 그대로 둡니다. 다른 폴더나 계정, 다른 컴퓨터에 설치한
   스킬은 업데이트한 뒤 그곳에서 같은 명령을 다시 실행합니다.
2. **API 토큰을 만듭니다.** 인스턴스라면 `limn token create paper2 --save`가 서버에서 작업하는 에이전트를 위해
   `~/.config/limn/paper2.token`에 토큰을 저장합니다. 다른 컴퓨터에서 작업하는 에이전트라면 `limn token create paper2`를
   실행합니다. 토큰은 이때 한 번만 표시됩니다. 직접 실행한 `limn serve`라면 `limn token create --state-dir <상태 폴더 경로>`를 씁니다.
   저장소에는 토큰을 넣지 마세요. `--auth local`에서는 토큰 없는 요청을 본인으로 처리하므로,
   에이전트가 닫은 핀이 본인의 검토를 거치지 않습니다.
3. **검토가 어디에 있는지 에이전트에게 알려 줍니다.** 인스턴스라면 `limn snippet paper2`의 출력을
   논문 저장소의 `AGENTS.md`에 붙여 넣습니다. 직접 실행한 `limn serve`라면 주소와 토큰을 찾을 위치를 에이전트에게 알려 줍니다.
4. **핀을 처리하라고 요청합니다.** 예를 들어 “열린 Limn 핀을 처리해 줘.”라고 말합니다.
5. **원고를 읽는 동안 계속 맡기려면** “새 핀이 생기는지 계속 지켜봐 줘.”라고 덧붙입니다. 그러면 에이전트가
   `limn wait paper2`를 실행합니다. 다른 컴퓨터에서는 `limn wait --url <주소>`를 씁니다. 이 명령은 에이전트를 기다리는
   핀이 있고 5분 동안 아무도 핀에 손대지 않으면 끝납니다. 그래서 핀을 잇달아 남기는 동안에는 에이전트가 시작하지
   않습니다. Claude Code처럼 뒤에서 돌린 명령이 끝날 때 다시 깨어나는 에이전트에 가장 잘 맞습니다.

에이전트는 스킬에 적힌 대로 일합니다. 무엇이든 쓰기 전에 자기 토큰으로 `GET /pins.md`를 읽고
[`요청자:` 줄](skills/limn/SKILL.md#authentication)에서 신원을 확인합니다. 신원이 예상과 다르면 작업을 멈춥니다.
이미 누군가 맡았거나 사람에게 배정된 핀, 검토를 기다리는 핀은 건너뜁니다. 작업할 수정 요청마다 핀을 맡고,
원문을 고쳐 커밋하고, 빌드할 PDF가 있는 문서면 PDF를 다시 빌드한 뒤 수정 내용(`reply`), 커밋이나 풀 리퀘스트(`ref`),
고친 줄(`changes`)을 남기고 핀을 닫습니다. 질문에는 대화에서 답합니다. 그러면 사람이 [바뀐 내용을 확인하고](docs/README.ko.md#에이전트가-고친-내용-확인하기)
**확인**을 누르거나 **답글**을 보내 핀을 다시 엽니다. **확인**은 사람만 할 수 있습니다.
[다른 종류의 핀을 처리하는 방법](skills/limn/SKILL.md#which-file-to-read)은 스킬에서 확인하세요.

**Limn이 읽는 폴더에 커밋합니다.** 변경 내용과 다시 빌드한 PDF는 Limn이 띄운 원고 폴더에서 나옵니다.
에이전트가 다른 체크아웃이나 브랜치에서 작업한다면 그 커밋을 원고 폴더에 머지하거나, 원고 폴더가 추적하는
브랜치에 푸시하고 서버를 `--git-pull`로 실행합니다. `--git-pull`은 업스트림에서 fast-forward로만 받아 옵니다.

## 문서

- [사용 안내서](https://dartworklabs.github.io/limn/ko/guide.html)([Markdown 원본](docs/README.ko.md))와
  [에이전트 스킬](skills/limn/SKILL.md)
- 사용 안내서를 로컬에서 HTML로 읽으려면 저장소 루트에서 `uv run --locked tools/build_docs.py`를 실행한 뒤
  브라우저에서 `build/docs/ko/guide.html`을 여세요.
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
