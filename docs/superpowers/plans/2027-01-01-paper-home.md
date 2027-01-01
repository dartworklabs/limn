# 서버 하나에서 여러 논문 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `limn home` 하나를 켜면 여러 논문을 한 주소에서 열고, 화면에서 논문을 더하고, 각자의 에이전트를 잇는다.

**Architecture:** 새 슬라이스 `home/` 이 신원을 정하고 논문마다 `limn serve --home <실행 파일>` 을 하위 프로세스로 띄워 unix 소켓으로 요청을 넘긴다. 논문 서버는 바탕 경로, 접근 폴더, 격리 설정만 새로 받는다. 사용자의 컴퓨터에서 도는 `limn connect`·`limn mcp` 는 슬라이스 `connect/` 다.

**Tech Stack:** Python 표준 라이브러리, 지금의 뷰어 빌드(esbuild), Git, Docker

**Spec:** [설계서](../specs/2027-01-01-paper-home-design.md). 소유자가 실행 방식을 맡겨 한 브랜치에서 세 단계를 이어 구현한다.

## Global Constraints

- 런타임 의존성은 없다. Python 3.10 이상, Linux와 macOS.
- `pins.md` 와 HTTP API는 더하기만 한다. 바탕 경로가 없으면 지금과 글자까지 같다.
- 핀 파일은 `transact()`·`maintain()` 의 잠금으로만 쓴다.
- 서버는 `127.0.0.1` 에만 묶는다. 논문 서버는 포트를 열지 않는다.
- GitHub 토큰은 `github.json`(`0600`)에만 있고 인자·설정·로그·응답·백업에 나오지 않는다.
- 수: 당기기 60초, 요약 대기 2초·보관 5초, 후보 40개·512 KiB, 동시 받기 2, 멈춤 60초, 디스크 5 GB 또는 3배, 재시작 1→60초·10분에 5번, 동시 기동 4, 빌드 CPU/4(최소 2), 코드 10분·50비트·5개·분당 10번, 백업 03:00·14일.
- 지금 도는 인스턴스와 다른 계정의 `tailscale serve` 설정은 건드리지 않는다.

## 홈 HTTP의 모양

화면, `limn connect`, `limn mcp` 가 이 모양에 기댄다. 시각은 `YYYY-MM-DD HH:MM:SS`(서버 시각)이고 모르면 `null` 이다. 오류는 `{"error": "<한국어>", "reason": "<코드>"}`.

```text
GET /api/home
  {"version", "address": "https://limn.example.ts.net",
   "me": {"login", "name", "role": "owner|editor|viewer|agent", "picture": url|null},
   "can": {"add": bool, "access": bool, "connect": bool},
   "sources": {"github": bool, "folders": bool},
   "agents": n,                                   # 내 에이전트 수
   "backup": {"at": t|null, "error": "<한국어>"|null, "reason": code|null, "same_disk": bool}}   # same_disk는 owner에게만 true

GET /api/papers  {"papers": [Paper]}              # 확인할 것이 있는 논문 먼저, 그다음 최근 갱신 순
Paper
  {"id", "url": "/p/<id>/", "title", "main": "paper/main.tex",
   "source": "github|folder", "repository": "example/heat-pump"|null, "branch": "main"|null, "folder": "/srv/papers/x"|null,
   "state": "connecting|failed|ready",
   "step": "fetch|build|link"|null,               # 첫 PDF가 나오기 전에만
   "answering": bool, "starting": bool,           # 둘 다 false면 "지금 불러오지 못했습니다", starting이면 "논문을 여는 중입니다"
   "stopped": bool,                               # 여러 번 죽어 멈췄다. [다시 시작]
   "reason": code|null, "error": "<한국어>"|null,  # failed이거나 stopped일 때
   "updated": t|null, "by": name|null, "review": n, "open": n, "cover": "/p/<id>/…png"|null,
   "building": bool, "stale": bool,               # stale: 마지막 빌드가 실패해 이전 PDF를 보인다
   "sync": {"reason": code, "error": "<한국어>", "diverged": bool}|null,
   "can": {"retry": bool, "restart": bool, "refetch": bool, "remove": bool}}

POST /api/papers/add   {"source": "github", "repository": 123, "main": "paper/main.tex", "build_root"?: "paper"}
                       {"source": "folder", "folder": "/srv/papers/x", "main": "main.tex"}
  202 {"ok": true, "paper": Paper, "restored": bool}
POST /api/papers/{id}/retry|restart|refetch|remove  {}  →  {"ok": true}

POST /api/sources/refresh  {}  또는 {"repository": 123}   →  202 {"ok": true}   # 저장소 목록, 또는 그 저장소의 원고 찾기
GET /api/sources/github
  {"checked": t|null, "busy": bool, "problems": [{"owner", "reason", "error"}],
   "repositories": [{"id": 123, "name": "example/heat-pump", "pushed": t|null, "private": bool, "added": n}]}
GET /api/sources/github/manuscripts?repository=123
  {"checked": t|null, "busy": bool, "truncated": bool, "error": "<한국어>"|null,
   "manuscripts": [{"main", "title"|null, "added": id|null, "former": id|null}]}   # former: 뺐던 논문. 더하면 핀과 함께 되살아난다
GET /api/sources/folders
  {"folders": [{"folder", "main", "title"|null, "added": id|null, "former": id|null}]}

GET  /api/agents               {"agents": [{"id", "device", "owner", "owner_name", "created", "mine": bool}]}   # owner는 모두, 나머지는 자기 것
POST /api/agents/code  {}      {"code", "expires_in": 600, "address", "command"}
POST /api/agents/redeem  {"code", "device"}   {"token", "id", "login", "name", "address"}   # 신원 없이 부른다
POST /api/agents/{id}/revoke  {}   {"ok": true}
```

## Review Focus

- 저장소 이름이 한글이거나 `_` 로만 되어 `<id>` 가 비는 경우: `paper`, `paper-2` 로 떨어진다. (Task 4)
- 논문이 아직 안 뜬 때 `/p/<id>/` 를 여는 사람: JSON이 아니라 읽을 수 있는 안내와 [논문 목록] 링크를 본다. (Task 5)
- 홈을 강제 종료(`SIGKILL`)한 뒤 바로 켜는 경우: 남은 논문 서버가 끝나고 새 서버가 뜬다. (Task 4)
- 두 사람이 같은 저장소를 동시에 추가하는 경우: 하나만 생기고 다른 사람은 "추가됨"을 본다. (Task 6)
- 두 논문을 두 탭에 열고 오프라인으로 핀을 남기는 경우: 각자의 논문에 들어간다. (Task 3)

### Task 1: 논문 서버의 홈 모드

**Files:** create `src/limn/runtime/home_launch.py`, `src/limn/platform/build_turns.py`, `src/limn/web/unix_listener.py`, `src/limn/pins/home_answer.py`; modify `runtime/{args,config,startup}.py`, `security/{access,values,token_parse,http,application}.py`, `web/{handler,app}.py`, `server.py`, `sync/{rules,run,service}.py`

**Interfaces:** Produces `HomeLaunch(paper, socket, access, base, port, provider, public_hosts, pull_branch, turns_folder, turns)`, `read_launch(path) -> HomeLaunch | StartupRefused`, `RunConfig.home: HomeLaunch | None`, `RunConfig.base: str`, `RunConfig.access_dir: Path`, `AuthProvider` 의 `"home"`, 헤더 `X-Limn-Login`·`X-Limn-Name`·`X-Limn-Picture`, `GET /_home/summary`, `POST /_home/snapshot {"to": path}`

- [ ] 소켓이 아닌 상대의 `X-Limn-Login`, 헤더 없는 요청, `paper` 가 다른 토큰, 만든 사람이 없는 토큰이 모두 401임을 시험하고 구현한다
- [ ] `--home` 과 `--port`·`--bind`·`--auth`·`--tex host`·`--doc-build` 를 함께 주면 기동을 거부하는지 시험하고 구현한다
- [ ] 접근 파일은 접근 폴더에, 핀 비우기 기록은 상태 폴더에 남는지 시험하고 구현한다
- [ ] 당길 브랜치를 주면 그 브랜치에서만 당기는지 시험하고 구현한다
- [ ] 표준 입력이 닫히면 끝나는지, 사본이 핀 잠금 아래에서 만들어지는지 시험하고 구현한다

### Task 2: 빌드 격리

**Files:** modify `builds/{manuscript_copy_service,tex_container_service,office_container_service,office_rules,latex_build,service,application}.py`

**Interfaces:** Produces `copy_manuscript(..., sealed: bool)`, `start_tex(..., sealed: bool)`, `start_office(..., sealed: bool)`, `assemble_builds(..., turn)`

- [ ] `.git`, 저장소 밖 파일을 가리키는 링크와 폴더 링크가 사본에 없는지 `rsync` 유무 둘 다에서 시험하고 구현한다
- [ ] 호스트에 Poppler·LibreOffice가 있어도 컨테이너로만 가는지 시험하고 구현한다
- [ ] Docker로 실제 빌드해 `latexmkrc` 가 토큰·`.git`·다른 논문·네트워크에 닿지 못함을 시험한다

### Task 3: 뷰어의 바탕 경로

**Files:** modify `src/limn/viewer/{index.html,sw.js,md-parse.mjs,assemble.py,routes.py}`, `src/limn/viewer/js/**`, `src/limn/web/errors.py`; create `src/limn/viewer/js/platform/base.ts`, `src/limn/viewer/tests/test_viewer_base_path.py`

**Interfaces:** Consumes `RunConfig.base`. Produces `<html data-base="/p/<id>">`, `at(path: string): string`, `own(name: string): string`(브라우저 저장소 이름), `BASE: string`

- [ ] `/p/x/` 아래에서 `/p/x/` 밖으로 나가는 요청이 하나도 없는지 브라우저 시험을 쓰고 구현한다
- [ ] 두 바탕의 쓰던 글, 읽은 자리, 알림 커서, 오프라인 핀이 섞이지 않는지 시험하고 구현한다
- [ ] 바탕이 있을 때만 [← 논문] 링크, [에이전트에 부탁], 접근 화면의 "이 서버의 모든 논문에 적용됩니다"가 보이고 업데이트 단추가 숨는지 시험하고 구현한다

### Task 4: 홈의 뼈대 — 목록 파일, 논문 서버 띄우기

**Files:** create `src/limn/home/{values,rules,contracts,papers_parse,papers_store,supervisor_service,peer_service}.py`, tests beside them

**Interfaces:** Produces `Paper`, `Registry.change(fn)`, `new_id(name, used)`, `Supervisor.start(paper)/stop(id)/condition(id)`, `opened_by(client, local) -> int | None`

- [ ] 상태 전이, `<id>` 만들기, 정렬, 재시작 간격을 순수 함수로 시험하고 구현한다
- [ ] 못 읽는 `papers.json` 이면 뜨지 않고, 모르는 필드가 남는지 시험하고 구현한다
- [ ] 지어낸 상대, 보내자마자 닫은 연결이 `None` 이 되는지 시험하고 구현한다
- [ ] 가짜 논문 서버로 죽음, 다섯 번 죽음, 홈의 강제 종료를 시험하고 구현한다

### Task 5: 전달과 홈 화면

**Files:** create `src/limn/home/{proxy_http,summary_service,routes,page_answer,application}.py`, `src/limn/home/page/{index.html,home.css,home.js,home_en.json}`, `src/limn/home_server.py`

**Interfaces:** Produces `/p/<id>/…` 전달, `GET /api/home`, `GET /api/papers`

- [ ] 지어낸 신원 헤더, 중복 헤더, `/_home/`, `..`, 잘린 본문이 논문 서버에 닿지 않는지 시험하고 구현한다
- [ ] 역할 × 변경 경로 표를 단독 서버와 견주는 시험을 쓰고 통과시킨다
- [ ] 시안의 세 화면을 만들고 브라우저 시험을 쓴다

### Task 6: 논문 추가

**Files:** create `src/limn/home/{github_parse,github_store,github_service,credential_service,clone_service,folders_service,adding_service,manuscript_parse}.py`

**Interfaces:** Produces `POST /api/papers/add`·`/{id}/retry|restart|refetch|remove`, `GET /api/sources/*`, `POST /api/sources/refresh`

- [ ] 가짜 GitHub과 지역 저장소로 더하기, 실패, 다시 시도, 동시에 더하기, 빼고 되살리기를 시험하고 구현한다
- [ ] 받기와 당기기 동안 토큰이 인자·설정·로그·응답에 없는지 시험하고 구현한다
- [ ] 이 서버의 다른 인스턴스와 담당 선언이 막는지 시험하고 구현한다
- [ ] 이력이 갈라진 저장소를 [다시 받기]로 고치고 핀이 남는지 시험하고 구현한다

### Task 7: 백업과 가져오기

**Files:** create `src/limn/home/{backup_service,restore_service,import_service,commands_service}.py`; modify `cli.py`, `administration/instances.sh`, `administration/instance_*.sh`, `administration/{targets,command_help_parse}.py`

**Interfaces:** Produces `limn home init|run|add|roots|github|import|settle|remove|backup|restore|papers`, `KIND=home`

- [ ] 핀을 쓰는 중에 만든 백업이 맞는지, 되살려도 번호가 뒤로 가지 않고 끊은 토큰이 살아나지 않는지 시험하고 구현한다
- [ ] 여러 상태의 핀을 가진 인스턴스를 가져와 레코드가 같고 원본 바이트가 그대로인지, 중간 실패 때 원래 인스턴스가 다시 뜨는지 시험하고 구현한다
- [ ] 옛 포트와 옛 토큰이 그 논문에서만 통하는지 시험하고 구현한다

### Task 8: 에이전트 연결

**Files:** create `src/limn/home/agents_service.py`, `src/limn/connect/{__init__,links_store,connect_service,mcp_parse,mcp_service}.py`; modify `skills/limn/**`

**Interfaces:** Produces `POST /api/agents/code|redeem`, `GET /api/agents`, `POST /api/agents/{id}/revoke`, `limn connect`, `limn mcp`

- [ ] 만료, 두 번 쓰기, 횟수 제한, 사람을 빼거나 내린 뒤의 거절을 시험하고 구현한다
- [ ] MCP 도구 여섯을 실제 홈에 대고 표준 입출력으로 시험하고 구현한다

### Task 9: 문서와 마무리

**Files:** create `docs/handbook/home.md`; modify Handbook topics, `README*.md`, `docs/*`, `SECURITY.md`, `CHANGELOG.md`, `tools/check_{boundaries,fitness}.py`

- [ ] Handbook·사용 안내서·SECURITY·CHANGELOG를 지금 동작에 맞춘다
- [ ] CLAUDE.md의 검증 명령을 모두 돌린다
- [ ] 논문 20개로 메모리와 목록 응답 시간을 잰다
- [ ] 새 리뷰어가 브랜치 전체를 본 뒤 고치고, 네 기기군 PoC를 만든다
