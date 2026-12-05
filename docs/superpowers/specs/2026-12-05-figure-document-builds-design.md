# 그림 문서의 빌드 명령 — 인스턴스 소유자가 정한 실행 파일을 Limn이 돌린다

> **상태: 승인됨 (2026-12-05, 소유자 결정 — #558).** 이슈 [#558](https://github.com/dartworklabs/limn/issues/558). 소유자가 범위(문서마다 하나, 소유자가 설정, 원고 트리 안의 실행 파일, 셸 없음, 당긴 뒤·요청·닫기에서 돈다, 가져오기 규칙은 그대로)와 비범위를 정해 승인했다. 결정 기록은 [ADR-0059](../../adr/0059-figure-document-builds.md).

## 문제

그림 문서는 그림 저장소가 낸 PDF와 요소 지도를 가져오기만 한다([build-sync.md](../../handbook/build-sync.md) §그림 문서). 그런데 그림 출력물(PDF·지도)을 커밋하지 않는 저장소가 많다. 에이전트가 그림 코드를 고쳐 머지하면 서버 체크아웃에는 새 코드만 오고, 누군가 서버 쪽에서 렌더 명령을 돌리기 전까지 화면은 옛 그림이다. `ref` 와 함께 닫은 그림 핀도 옛 그림 위에서 작성자에게 알려진다.

- 서버 머신에서 사람이 렌더 명령을 손으로 돌리거나, 저장소 밖의 감시 스크립트를 따로 띄워야 한다.
- 손으로 돌린 렌더는 Limn의 빌드 잠금 밖이라 감시의 가져오기와 겹칠 수 있고, 빌드 이력에 실패가 남지 않는다.

## 요구사항

1. **선택이다.** 명령이 없는 문서는 지금과 똑같이 동작한다. 기본값은 없음이다.
2. **인스턴스 소유자가 정한다.** 설정 키와 `limn doc build` 명령, 서버 인자 `--doc-build KEY=PATH` 로만 정한다. 저장소가 명령을 지목하지 않는다.
3. **명령은 원고 트리 안의 실행 가능한 일반 파일 하나다.** 경로는 `--manuscript` 기준 상대 경로이고, 링크를 푼 뒤 원고 트리 안이어야 한다(점으로 시작하는 이름 아래도, 상태 폴더 안도 아니다 — `tree_part` 규칙). 키는 이 실행의 그림 문서여야 한다. 기동 때와 설정할 때 검사하고, 틀리면 분명한 문장으로 거절한다.
4. **실행 계약.** 셸 없이 `argv = [링크를 푼 경로]`(인자 없음), 작업 폴더는 문서 폴더(`ROOT::지도` 의 `ROOT`, 아니면 지도 폴더), 표준 입력은 닫힌 `/dev/null`, 환경은 LaTeX 빌드처럼 서버 환경을 물려받되 git 호출처럼 서버의 `GIT_*` 변수를 뺀다(`PATH`·`HOME` 은 남는다). 제한 시간은 `--build-timeout` 이고, 넘으면 프로세스 그룹째 죽인다. 출력(표준 출력과 표준 오류를 합친 것)을 모아 꼬리를 빌드 이력에 남긴다. 빌드 사본이 아니라 서버가 쓰는 체크아웃에서 돈다.
5. **언제 도나.** (1) 기동 때(`--no-build` 면 요구사항 12의 경우에만), (2) HEAD를 움직인 당기기 라운드(`Pulled`) 뒤마다, (3) `POST /api/rebuild?doc=<키>`(오늘의 재빌드와 같은 권한), (4) 그림 핀을 `ref` 와 함께 닫을 때 도는 당기기 라운드. (4)의 닫기는 그 빌드까지 기다리며, 기다림의 상한은 빌드 제한 시간만큼 늘어난다.
6. **Limn은 비교하지 않는다.** 바뀐 것이 없을 때 짧게 끝내는 일은 명령이 한다.
7. **한 문서의 빌드는 한 번에 하나다.** 문서의 빌드 잠금이 명령을 덮는다.
8. **가져오기는 그대로다.** 명령이 끝나면 지도와 PDF가 서로 맞을 때만 가져온다. 명령이 실패하거나 시간을 넘기면 이전 가져오기를 화면에 두고, 종료 상태와 로그 꼬리를 이력에 남긴다.
9. **보고는 더하기만 한다.** 빌드 상태의 새 단계 이름, `GET /api/build?doc=` 와 이력의 로그 꼬리다. `pins.md` 는 바뀌지 않는다. 기존 계약 필드는 바뀌지 않는다.
10. **신뢰.** 명령은 [build-sync.md](../../handbook/build-sync.md) §신뢰 가정에 든다. 원고 저장소에 푸시할 수 있는 사람은 그 파일을 바꿔 서버에서 코드를 돌릴 수 있다.
11. **새 클론에서 동작한다(후속 지시).** 주된 쓰임은 출력물을 커밋하지 않는 저장소를 서버 전용으로 클론한 체크아웃이다. 클론 직후에는 `.limnmap.json` 이 없다. 명령이 있는 그림 문서는 지도가 없어도 기동하고, 기동 빌드가 명령을 먼저 돌린다(`--no-build` 여도, 요구사항 12). 기동 안내를 찍는다. `limn doc add` 는 같은 호출에서 명령을 받고(`--build <경로>`), 그때만 없는 지도를 받는다. 다른 검사는 그대로다.
12. **`--no-build` 는 LaTeX의 기동 규칙을 따른다(후속 지시).** LaTeX 문서는 현재 커밋이 PDF 기준 커밋과 다르면 `--no-build` 여도 기동 때 재빌드한다([build-sync.md](../../handbook/build-sync.md) §자동 확인). 명령이 있는 그림 문서도 `--no-build` 일 때 (a) 가져온 것이 없거나(디스크에 지도가 없거나 지금 해상도의 쪽 이미지가 없다), (b) 화면 쪽의 커밋(`head.txt`)을 모르거나(없거나, 마지막 빌드가 실패해 커밋을 남기지 않았다), (c) 그 커밋이 지금 체크아웃한 커밋과 다르면 기동 때 명령을 돌린다. 그 밖에는 `--no-build` 가 명령을 건너뛴다. `--no-build` 가 아니면 늘 돌린다. 그래서 `limn add` 가 만든 관리 인스턴스(기본 `--no-build`)도 새 클론에서 손을 더 대지 않고 뜬다.

## 비범위

- 저장소가 지목하는 명령(저장소 안 설정 파일, 지도 필드 등).
- 격리(bwrap)와 자원 제한. 툴체인 설치. 새 런타임 의존성.
- 보기 전용 PDF 문서의 명령. Markdown·텍스트 문서의 명령.
- 출력물 커밋. 뷰어(브라우저 화면) 변경. 새 상태 폴더 파일. 새 상주 스레드.
- 명령에 인자를 넘기는 일, 셸 문자열.

## 현재 권위와 불변식

| role | path | 내용 |
| --- | --- | --- |
| 목적 | `docs/handbook/purpose.md` §하지 않는 것 | "그림 저장소의 코드를 실행하지 않는다" |
| 빌드·동기화 | `docs/handbook/build-sync.md` §신뢰 가정·§빌드 결과·§진행 폴링·§자동 확인·§그림 문서 | 그림 문서는 당긴 뒤 재빌드 대상이 아니고 `POST /api/rebuild` 가 `400` 이며, Limn은 그림 저장소의 코드를 실행하지 않는다 |
| 운영 | `docs/handbook/operations.md` §실행 인자·§여러 문서 (`--doc`) | 서버 인자, 그림 문서 행, 기동 빌드 |
| 인스턴스 | `docs/handbook/instances.md` §명령·§설정 키·§여러 문서 (`DOCS=`) | 설정 키와 `limn doc` 명령, `limn run` 검사 |
| API | `docs/handbook/api.md` §빌드·§닫을 때 사유 남기기·§그림 문서의 pick·핀 | `phase` 값, 그림 문서 재빌드 `400`, 닫기 대기 30초 |
| 도메인 | `docs/handbook/domain.md` §문서 종류와 능력 | 능력 표 |
| 결정 | ADR-0011 D3 | "Limn은 PDF와 지도를 가져오기만 하고, 외부 코드나 외부 API를 실행하지 않는다" |

지키는 불변식: 서버 런타임은 표준 라이브러리만 쓴다. git 호출은 `limn/platform/git.py` 만 만든다(명령은 git이 아니므로 그 규칙의 대상이 아니지만, 환경은 같은 `git_env` 규칙으로 만든다). `pins.md` 와 HTTP API는 더하기만 한다. 핀 파일은 `transact()` 로만 쓴다(이 변경은 핀을 쓰지 않는다).

## 설계

### 설정

| 자리 | 이름 | 형식 |
| --- | --- | --- |
| 인스턴스 설정 키 | `DOC_BUILDS` | `DOC_BUILDS="<키1>=<경로1>;<키2>=<경로2>"`. `DOCS` 처럼 `;` 로 나눈다. 경로는 `--manuscript` 기준 상대 경로 |
| 관리 명령 | `limn doc build <이름> <키> <경로> [--restart]` | 그 문서의 명령을 정하거나 바꾼다 |
| 관리 명령 | `limn doc build <이름> <키> --clear [--restart]` | 그 문서의 명령을 지운다. 마지막 항목을 지우면 키 줄이 사라진다 |
| 서버 인자 | `--doc-build KEY=PATH` (반복) | `limn run` 이 `DOC_BUILDS` 의 항목마다 하나씩 넘긴다 |
| 관리 명령 | `limn doc add <이름> --doc '<키>=<이름>:<경로>' --build <경로> [--restart]` | 문서를 더하면서 바로 앞 `--doc` 의 명령을 정한다. 그 문서는 지도가 아직 없어도 된다 |

- `limn doc build` 는 설정을 쓰기 전에 서버와 같은 규칙으로 검사한다. 키가 `DOCS` 에 있고 그 경로가 그림 지도(`.limnmap.json`)여야 하고, 경로는 상대 경로이고, 링크를 푼 실제 파일이 원고 폴더 안이며 점으로 시작하는 이름 아래가 아니고, 실행 권한이 있는 일반 파일이어야 한다. 상태 폴더 안이면 거절한다.
- `limn run` 은 `DOC_BUILDS` 를 같은 규칙으로 다시 검사하고 항목마다 `--doc-build` 를 붙인다. `DOCS` 없는 설정(단일 문서)에 `DOC_BUILDS` 가 있으면 멈춘다.
- `limn doc remove` 로 문서를 빼면 그 키의 `DOC_BUILDS` 항목도 함께 뺀다. 남기면 다음 `limn run` 이 그 키를 거절하기 때문이다.
- `limn doc list` 는 명령이 있는 문서의 경로 칸 뒤에 `(build: <경로>)` 를 붙인다.
- 설정을 다시 쓰는 `write_conf_docs` 는 `DOC_BUILDS` 를 보존한다.
- `--doc` 경로 검사(`doc_check_path`)는 명령이 있는 키(`DOC_BUILD_KEYS`, `await_maps_of` 가 `DOC_BUILDS` 에서 정한다)의 그림 지도가 없으면, 그 자리에 아무것도 없고 문서 폴더(`ROOT::지도` 의 `ROOT`, 아니면 지도 폴더)가 있을 때 받는다. 경로는 있는 가장 깊은 폴더를 `pwd -P` 로 푼 뒤 나머지를 붙여 원고 트리·점 이름·빌드 루트 검사를 그대로 한다. `limn run`·`limn doc add`·`limn doc remove` 가 이 키를 정하고, `limn doc build --clear` 는 지운 뒤의 키로 다시 검사해 지도 없는 문서를 명령 없이 남기지 않는다. `limn add` 는 명령을 받지 않으므로 지도 없는 그림 문서를 받지 않는다(`limn doc add … --build` 로 더한다).

서버는 `--doc-build` 를 `configure_run` 에서 상태 폴더가 정해진 뒤에 검사한다(`serve_documents.pick_doc_builds`). 거절은 문장 하나로 기동을 멈춘다. 그보다 앞선 `--doc` 파싱(`pick_documents` → `parse_doc_arg`)은 `--doc-build` 값의 키를 받아, 그 키의 그림 지도가 없으면 `map_awaits_build`(지도 접미사이고, 그 자리에 아무것도 없고, 문서 폴더가 있다)일 때 `DocFileMissing` 대신 받는다. 명령 자체는 그 뒤 `pick_doc_builds` 가 검사하므로, 명령이 틀리면 기동은 여전히 멈춘다.

| 거절 | 조건 |
| --- | --- |
| `DocBuildNotKeyed` | `=` 가 없다 |
| `DocBuildPathEmpty` | `=` 뒤가 비었다 |
| `DocBuildAbsolute` | 경로가 절대 경로다 |
| `DocBuildUnknownKey` | 이 실행에 그 키의 문서가 없다(`--doc` 없는 실행은 문서가 `main` 하나) |
| `DocBuildNotFigure` | 그 키의 문서가 그림 문서가 아니다 |
| `DocBuildRepeated` | 같은 키가 두 번 나온다 |
| `DocBuildOutsideTree` | 링크를 푼 경로가 원고 트리 밖이다(원고 폴더 밖, 점으로 시작하는 이름 아래, 상태 폴더 안) |
| `DocBuildNotExecutable` | 일반 파일이 아니거나 실행 권한이 없다 |

순수한 앞부분(형식·키·절대 경로·중복·문서 종류)은 파일 시스템을 읽지 않고, 뒷부분만 `tree_part` 와 `os.stat`·`os.access` 로 파일 메타데이터를 읽는다.

### 문서

`Doc` 은 키워드 인자 `build_command: Path | None`(원고 폴더 기준 상대 경로, 푼 경로가 아니다)을 받는다. 능력 둘이 는다.

| 능력 | 뜻 |
| --- | --- |
| `runs_build_command` | 그림 문서이고 소유자가 빌드 명령을 정했다 |
| `rebuildable` | `POST /api/rebuild` 와 당긴 뒤 재빌드를 받는다. `builds_from_source` 이거나 `runs_build_command` 다 |

`builds_from_source` 의 뜻(latexmk가 빌드한다)은 그대로다. 종류에서 오는 능력이 아니라 설정에서 오는 능력이라 능력 표에는 "명령이 있을 때"로 적는다.

### 빌드 한 번

명령 빌드는 다른 빌드와 같은 추적 빌드(`run_tracked`)이고 그 문서의 빌드 잠금 안에서 돈다. `BuildRequests.build_step` 은 그림 문서이고 검증된 쌍(`ready`)이 없고 명령이 있으면 `figure.command_build` 를 부른다. 감시와 기동의 가져오기(`ready` 가 있는 경우)는 그대로 `import_now` 다.

1. 상태 단계를 `figure_build` 로 둔다(새 단계 이름).
2. 명령 경로를 다시 검사한다(기동 뒤 파일이 바뀌었을 수 있다). 틀리면 `BuildFailed("figure_build", <이유>)`.
3. `engine.run_logged` 로 돌린다. 이 함수는 키워드 인자 `env`·`stdin` 을 더 받는다. 기본값은 지금과 같아 LaTeX 빌드는 바뀌지 않는다. 명령은 `env=git_env()`, `stdin=DEVNULL`, 작업 폴더 `D.src`, 제한 시간 `cfg.timeout` 으로 돈다. 시작하지 못한 `OSError`(실행 형식 오류 등)는 실패로 받는다.
4. 꼬리는 LaTeX 와 같이 마지막 40줄, 4000자 안이다. 문서 폴더에 `build.log` 는 쓰지 않는다(새 상태 파일을 만들지 않는다).
5. 시간을 넘기면 `BuildFailed("timeout", "", 꼬리)`. 종료 코드가 0이 아니거나 시작하지 못하면 `BuildFailed("figure_build", "exit N" | "could not start: …", 꼬리)`.
6. 성공하면 지도와 PDF를 읽고 검사한다(`read_figure_import`).
   - 맞지 않으면 `BuildFailed("figure_unready", "<이유>: <세부>", 꼬리)`. 서명은 정하지 않으므로 감시가 계속 본다.
   - 맞고, 그 쌍의 지문(`figure_src_hash`)이 화면 빌드의 이력 지문과 같고, 지금 dpi의 쪽이 있고, `force` 가 아니면 `BuildUnchanged` 다. 서명을 정하고 `head.txt` 를 지금 커밋으로 둔다. 쪽도 `build_seq` 도 늘지 않는다.
   - 그 밖에는 `render_figure_doc` 로 가져온다. 결과의 `log` 는 명령 꼬리, `elapsed_s` 는 명령과 가져오기를 합친 시간이다.

`figure_unready` 는 `BuildAborted` 에 더해 `BuildFailed` 도 싣는다(`OutputFailureKind` 에 든다). 새 실패 종류 `figure_build` 의 문장은 "그림 빌드 명령이 실패했습니다: {detail}" 이다.

### 언제 도나

| 때 | 동작 |
| --- | --- |
| 기동, `--no-build` 아님 | 명령 빌드를 백그라운드로 건다(그림 문서는 늘 `--doc` 이라 기다리지 않는다) |
| 기동, `--no-build`, 가져온 것이 없음·화면 쪽의 커밋을 모름·그 커밋이 체크아웃과 다름 | 위와 같이 명령 빌드를 건다(`run.command_due_at_startup`, 요구사항 12) |
| 기동, `--no-build`, 화면 쪽이 체크아웃한 커밋 그대로 | 명령은 돌지 않는다. 지금처럼 지도와 PDF가 바뀌었거나 쪽이 없을 때만 가져온다 |
| 당기기 라운드 `Pulled` | 명령 빌드를 건다 |
| 당기기 라운드 `UpToDate`·거절 | 명령은 돌지 않는다 |
| `POST /api/rebuild?doc=<키>` | 명령 빌드. `async=1`·`force=1` 은 LaTeX와 같다. `force` 는 바뀐 것이 없어도 다시 가져온다 |
| 감시(3초) | 지금처럼 파일이 바뀌면 가져온다. 명령은 돌리지 않는다 |

당기기 라운드(`SyncWatch.once`)는 `rebuildable` 문서 모두의 빌드 잠금을 쥐고 당긴다. 명령이 체크아웃을 읽는 동안 fast-forward가 내려앉지 않게 하려는 것이다. 다시 빌드할지는 LaTeX 문서는 지금 규칙(`needs_rebuild`), 명령이 있는 그림 문서는 새 규칙 `needs_figure_build`(오직 `Pulled`)가 정한다. `updating` 상태의 마무리(`settled`)도 `rebuildable` 문서를 센다. 명령이 실패하면 `head.txt` 가 움직이지 않아 `error:build_failed` 로 끝난다.

### 닫을 때의 기다림

`SyncService.refresh_watched` 는 닫는 핀의 문서에 명령이 있으면 기다림의 상한을 `REFRESH_BUDGET_S`(30초) + `--build-timeout` 으로 늘린다. 당기기가 `Pulled` 이면 그 라운드가 명령 빌드를 걸고, 뒤이은 `refresh_now` 가 그 문서의 빌드 잠금이 풀리기를 기다린다. 명령 빌드는 끝에 서명을 정하므로 `refresh_now` 는 따로 가져오지 않는다. 명령이 없는 문서는 지금과 같이 30초다. `SyncContext` 는 `build_timeout` 을 받는다.

### 보고

- `GET /api/build?doc=` 의 `phase` 에 `figure_build` 가 더해진다. 뷰어는 모르는 단계를 "재빌드 중"으로 보이므로 화면을 고치지 않는다.
- 실패의 `log_tail` 은 `BUILD_FAILURES` 문장 다음 줄부터 명령 꼬리다. 성공의 `log` 는 명령 꼬리다(에이전트 다이어트는 그대로).
- `POST /api/rebuild` 는 명령이 있는 그림 문서에 `200`/`202` 로 답한다. 명령이 없는 그림 문서는 그대로 `400 view_only_no_rebuild` 다.
- `pins.md`, 핀 레코드, `GET /api/docs` 는 그대로다.

## 이탈과 위험

- **이탈 없음(당기기 규칙).** LaTeX는 `UpToDate` 이어도 PDF가 뒤처지면 다시 빌드하지만, 명령은 `Pulled` 뒤에만 돈다. 실패한 명령을 60초마다 되풀이하지 않기 위해서이고 승인된 "언제" 목록 그대로다. 뒤처진 화면을 맞추는 비교는 기동 때 한 번만 한다(요구사항 12). 대가로 커밋 없이 바뀐 입력(추적하지 않는 파일, 툴체인)은 `--no-build` 로 다시 띄워도 다음 `Pulled` 나 요청 전까지 화면에 오지 않는다.
- **잃는 방아쇠.** `Pulled` 라운드가 잠금을 놓은 순간 감시의 가져오기가 그 문서를 잡으면 명령 빌드는 `BuildBusy` 로 걸리지 않는다. 출력물을 커밋하지 않는 저장소에서는 당기기만으로 파일이 바뀌지 않아 드물다. 다음 `Pulled` 나 요청이 돌린다.
- **닫기가 길어진다.** 명령이 있는 문서의 닫기는 최대 30초 + `--build-timeout` 걸린다. 에이전트 셸이 그 전에 명령을 끊어도 서버는 닫기를 쓴다. 다시 보내도 안전하다(이미 닫힌 핀은 그대로 `200`). SKILL이 이를 알린다.
- **수동 LaTeX 재빌드의 당기기.** LaTeX 문서의 수동 재빌드는 `repo_pull` 로 당기며 그림 문서의 잠금을 쥐지 않는다. 그 사이 도는 그림 명령은 움직이는 체크아웃을 읽을 수 있다. 오늘 LaTeX 문서 둘 사이와 같은 정도의 위험이다.
- **로그 꼬리 노출.** 꼬리는 `GET /api/build?log=1` 로 읽힌다. 명령은 비밀을 출력하지 않아야 한다. Handbook에 적는다.
- **추적 파일에 쓰는 명령.** 명령은 서버 체크아웃에서 돈다. 추적하는 파일을 고치면 트리가 더러워져 다음 라운드부터 `skipped:dirty` 로 당기지 않는다. 출력은 추적하지 않는(무시하는) 파일이어야 한다. Handbook과 인스턴스 안내에 적는다.
- **새 클론의 빈 문서.** 명령이 있는 그림 문서는 지도가 없어도 뜬다(요구사항 11). 기동 빌드가 끝날 때까지, 그리고 명령이 실패하면 다음 재빌드 요청이나 HEAD를 움직인 당기기까지 빈 문서다. 기동 안내(`note   <키> no figure map yet …`)가 명령이 먼저 돈다는 것을 알린다. 지도 폴더 자체가 없는 평범한 꼴(`x/out/figures.limnmap.json` 에 `x/out` 이 없음)은 명령의 작업 폴더가 없으므로 거절한다. `ROOT::지도` 꼴로 있는 문서 폴더를 정한다.
- **환경은 git 호출과 같다.** 명령의 환경은 `git_env()` 그대로다. `GIT_*` 를 빼되 ssh 전송 변수(`GIT_SSH_COMMAND`·`GIT_SSH`·`GIT_SSH_VARIANT`)는 남기고 `GIT_TERMINAL_PROMPT=0` 을 더한다. 명령 안에서 부르는 git이 서버의 저장소 설정 대신 문서 폴더의 저장소를 보게 하는 데는 이것으로 충분하다.
- **뷰어의 재빌드 단추.** 단추는 LaTeX 문서에만 있다(뷰어 변경은 비범위). 명령이 있는 그림 문서의 수동 재빌드는 API(`POST /api/rebuild?doc=`)로만 한다.

## 테스트

| 층 | 대상 | 오라클 |
| --- | --- | --- |
| 순수 규칙 | `parse_doc_build_arg`·`pick_doc_builds`, `needs_figure_build`, 능력 | 거절 종류와 문장, 받은 경로 |
| 기동 | `init_doc`(`--no-build` 유무) | 새 클론과 쪽 이미지가 없을 때는 `--no-build` 여도 명령을 돌림, 화면 쪽의 커밋이 체크아웃과 같으면 건너뜀, 다르거나 모르면(`head.txt` 없음, 마지막 빌드 실패) 돌림, `--no-build` 가 아니면 늘 돌림 |
| 실행 | 대역 실행 파일(셸 스크립트)로 `command_build` | 성공해 새 쪽, 실패해 이전 화면 유지와 이력의 종료 코드·꼬리, 시간 초과에 프로세스 그룹째 종료(손자 프로세스까지), 한 문서에 동시에 둘이 돌지 않음, `GIT_*` 빠짐·`PATH`·`HOME` 남음, 표준 입력 닫힘, 작업 폴더 |
| 동기화 | `SyncWatch.once` | `Pulled` 뒤 명령 빌드를 걸고 `UpToDate`·거절 뒤에는 걸지 않음, 잠금 |
| HTTP | `POST /api/rebuild?doc=` | 명령 있는 그림 문서는 빌드, 없는 그림 문서는 `400 view_only_no_rebuild` |
| 닫기 | `refresh_watched` | 상한이 빌드 제한 시간만큼 늘고 빌드가 끝날 때까지 기다림 |
| 관리 CLI | `test_instances.sh` | `limn doc build` 설정·지우기·거절, `doc remove` 가 항목을 뺌, `limn run` 이 `--doc-build` 를 넘김 |

## 검증 게이트

[verification.md](../../handbook/verification.md)의 게이트 전부: `uv run pytest -q -rs`, `test_instances.sh`, ruff, shellcheck, `check_boundaries.py`, `check_fitness.py`, `check_types.py`, mypy(두 플랫폼), npm typecheck·build:check·format:check·test, `page_elements.py --check`, `strict_ratchet.py`.
