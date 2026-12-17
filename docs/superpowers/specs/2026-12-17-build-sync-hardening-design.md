# 빌드·동기화 결함 네 건 고치기

> **상태: 승인됨 (2026-12-17, 소유자 결정).** 저장소 전체 진단(기준 커밋 `a7955f59`)에서 찾은 빌드·동기화 결함 네 건을 한 묶음으로 고친다. 소유자가 이 묶음의 착수를 골랐고, 아래 설계와 HARD-GATE 판정을 승인했다. 결정은 넷이다. 설계 전체를 승인하고 계약·저장 형식에 닿는 세 항목을 ADR 하나([ADR-0063](../../adr/0063-build-sync-hardening.md))로 남긴다. 결함 1은 pull·HEAD 읽기·복사를 공유 잠금 아래에 둔다(복사 배타). 결함 4의 깨진 이력은 보존한 뒤 새 이력으로 이어 쓴다. 새 pull 사유의 뷰어 문구는 뒤 PR(네 기기군 PoC 포함)로 미룬다.

## 문제

1. **[P1] 여러 문서 + `--git-pull` 에서 `head.txt` 가 빌드한 커밋이 아닌 커밋을 적는다.** LaTeX 빌드는 쪽을 교체할 때(`engine.commit_pages`·`keep_head`) `git rev-parse` 로 HEAD를 읽는다. 문서 B의 수동 재빌드는 B의 빌드 잠금과 공유 pull 잠금(`PullShare.lock`)만 쥐고 fast-forward 하므로, 문서 A가 커밋 X를 복사해 latexmk를 도는 사이 HEAD가 Y로 옮겨질 수 있다. 그러면 A의 `head.txt` 는 Y를 적고, 다음 감시 라운드는 `behind(Y, Y)` 가 거짓이라 A를 다시 빌드하지 않는다. A는 X의 내용을 Y로 표기한 채 동기화 상태가 `current` 가 된다. 20초 공유 창이 지난 뒤면 A가 사본을 rsync 하는 도중에도 당길 수 있어, "한 문서가 복사하는 중에 트리가 바뀌지 않는다"는 [build-sync.md](../../handbook/build-sync.md) §여러 문서에서의 pull 의 문장과도 어긋난다. 실제 git 저장소 두 문서 인스턴스에서 재현했다(`test_gitsync.py` 의 `PullDuringAnotherBuild`: A의 latexmk 시작 시점에 B가 당기면 `head.txt` 가 당긴 뒤 커밋이 된다).
2. **[P2] git 시간 초과가 git 프로세스만 죽이고, merge 실패를 모두 `diverged` 로 보고한다.** `platform/git.py` 의 `run_git` 은 `subprocess.run(timeout=…, start_new_session=True)` 라 시간이 넘으면 git의 pid 하나만 죽인다. fetch가 띄운 ssh·remote-helper는 고아로 남고 `.git/*.lock` 이 남을 수 있다. `merge --ff-only` 가 0이 아닌 코드로 끝나면 까닭과 상관없이 `skipped:diverged` 다. 남은 `index.lock` 이나 시간 초과도 "갈라졌다"로 보여 운영자가 엉뚱한 곳을 본다.
3. **[P2] 상태 폴더를 두 서버 프로세스가 함께 쓰는 것을 막지 않는다.** 핀 잠금(`RT.pin_lock`)은 프로세스 안의 잠금이다. `people`·`tokens`·`audit` 에는 프로세스 사이 잠금이 있지만 상태 폴더 전체에 거는 잠금은 없다. `limn serve` 를 손으로 한 번 더 띄우면 두 프로세스가 같은 `pins.jsonl` 을 각자 읽고 덮어 핀 쓰기가 조용히 사라진다([domain.md](../../handbook/domain.md) §저장소 안전성: 잠금 없이 30건을 동시에 저장하면 2건만 남는다).
4. **[P3] `builds.json` 을 한 번 못 읽으면 빌드 이력이 지워진다.** `load_builds` 는 읽기 실패(OSError)나 깨진 JSON을 빈 이력으로 돌려주고, `record_build`·`confirm_build`·`seed_builds` 는 그 위에 새 항목만 얹어 덮어쓴다. 핀 파일과 달리 원본 보존이 없어, 이력 최대 200건을 잃고 그 문서의 핀이 모두 점선(`est`)이 된다.

## 요구사항

1. LaTeX 빌드는 자기가 복사한 커밋을 `head.txt` 와 응답 `head` 에 적는다. 그 사이 다른 문서의 pull이 HEAD를 옮겨도 그렇다. 그래서 그런 문서는 다음 감시 라운드에서 뒤처진 것으로 보이고 다시 빌드된다.
2. 여러 문서 + `--git-pull` 에서, 한 문서가 원고를 복사하는 동안 다른 문서의 pull이 체크아웃을 바꾸지 않는다.
3. git 호출이 시간을 넘기면 그 git이 띄운 프로세스 그룹 전체를 끝낸다.
4. `merge --ff-only` 실패는 정말 갈라졌을 때만 `skipped:diverged` 다. 그 밖의 실패는 까닭을 가르는 새 사유로 보고한다.
5. 한 상태 폴더를 쓰는 `limn serve` 는 한 번에 하나다. 두 번째는 분명한 오류로 기동을 거절한다.
6. `builds.json` 이 없는 것과 못 읽는 것을 가른다. 못 읽는 이력을 빈 이력으로 덮어쓰지 않는다.

## 설계

### 1. 빌드한 커밋을 적는다

- `engine._compile` 은 pull 직후, 사본을 만들기 전에 HEAD를 읽는다(`checked_out_head`). 그 값을 `commit_pages(head=…)` 와 변경 없는 재빌드의 `keep_head(D, head)` 에 넘긴다. 쪽 교체 때 다시 읽지 않는다. 그림 문서의 빌드 명령이 이미 쓰는 방식(돌기 시작한 커밋을 적는다)과 같다.
- 빌드가 받는 pull 단계를 "체크아웃이 멈춰 있는 구간"으로 바꾼다. 조립 지점은 지금 `pull: Callable[[], Json]` 을 넘기는데, 이것을 컨텍스트 관리자를 돌려주는 호출로 바꾼다. 들어갈 때 pull(또는 20초 안의 공유 결과)을 얻고, 나올 때까지 체크아웃을 바꾸는 다른 pull을 막는다. 빌드는 그 구간 안에서 HEAD를 읽고, `src_mtime` 을 재고, 사본을 만든다. latexmk와 쪽 그리기는 구간 밖이다.
  - 여러 문서면 구간 동안 `PullShare.lock` 을 쥔다. 한 문서의 사본 만들기와 다른 문서의 pull이 서로 배타가 되고, 두 문서의 사본 만들기는 줄을 선다(latexmk는 지금처럼 동시에 돈다).
  - 단일 문서면 잠금을 더 쥐지 않는다. 그 문서의 pull은 그 문서의 빌드 잠금 아래에서만 일어나기 때문이다(빌드 자신, 감시 라운드).
  - `--git-pull` 이 꺼져 있으면 구간은 pull 없이 HEAD만 읽는다.
- 잠금 순서는 지금과 같다. 빌드 잠금 → `PullShare.lock`. 감시 라운드도 문서 빌드 잠금들을 먼저, 공유 잠금을 마지막에 쥔다. 공유 잠금을 쥔 채 빌드 잠금을 기다리는 경로가 없으므로 교착이 생기지 않는다.
- LaTeX 재빌드의 pull 뒤 밀린 그림 문서의 명령을 거는 일(`start_due_commands`)은 구간을 나온 뒤에 한다.

### 2. git 프로세스 그룹과 merge 실패의 까닭

- `run_git` 은 `Popen` + `communicate(timeout)` 으로 바꾸고, 시간이 넘으면 `os.killpg` 로 그룹 전체를 죽인 뒤 정해진 짧은 시간만 출력을 거둔다. 호출자에게는 지금처럼 `subprocess.TimeoutExpired` 를 던진다(계약 유지).
- `merge --ff-only` 가 0이 아닌 코드로 끝나면 `git merge-base --is-ancestor HEAD @{u}` 로 까닭을 가른다. git의 답을 읽는 일이라 `pull()` 의 다른 단계처럼 셸(`sync/run.py` 의 `refused_merge`)이 한다.

| 경우 | 결과 |
| --- | --- |
| merge가 시간을 넘겼다 | `error:merge_timeout` (새 사유) |
| HEAD가 업스트림의 조상이 아니다(`is-ancestor` 종료 1) | `skipped:diverged` (지금 사유, 뜻을 좁힌다) |
| fast-forward가 가능한데 실패했고 `git rev-parse --git-path index.lock` 의 파일이 있다 | `error:locked` (새 사유) |
| 그 밖(넘어갈 수 있는데 실패, 또는 `is-ancestor` 자체가 실패) | `error:merge_failed` (새 사유) |

- 새 사유 셋은 `pull.reason`(빌드 결과)과 `sync.reason`(meta)에 **더해질 뿐**이다. 상태 이름(`ok`·`up_to_date`·`skipped`·`error`)은 그대로다. [api.md](../../handbook/api.md)와 [build-sync.md](../../handbook/build-sync.md) §pull 단계를 같은 PR에서 고친다.
- 뷰어는 모르는 사유를 사유 코드 그대로 칩의 도움말에 보인다(`view-meta.ts` 의 `SYNC_REASON` 폴백). 이 PR은 뷰어를 고치지 않는다(아래 결정 4).

### 3. 상태 폴더 하나에 서버 하나

- 기동은 설정을 읽은 직후, 핀 저장소와 빌드를 준비하기 전에 `<state_dir>/.serve.lock` 을 열어(없으면 만들고 `0600`) `flock(LOCK_EX | LOCK_NB)` 을 건다. 잡지 못하면 `another limn serve is using the state folder <state_dir> (it holds .serve.lock); …` 를 알리고 상태 1로 끝난다. 상태 1이므로 systemd 유닛은 다시 시도한다 — 재시작 중 옛 프로세스가 아직 끝나지 않은 경우를 넘기기 위해서다.
- 잠금은 프로세스가 살아 있는 동안 쥐고, 실행의 종료(`RT.stop()`)에서 서술자를 닫아 푼다. 프로세스가 죽으면 커널이 푼다. 파일은 비어 있고 지우지 않는다.
- `limn token`·`limn member` 같은 CLI는 이 잠금을 보지 않는다. 이들은 지금처럼 파일별 잠금(`.people.lock` 등)으로 서버와 함께 쓴다.
- 판 섞기의 한계: 이 잠금을 모르는 옛 판 서버와 새 판 서버가 같은 폴더를 쓰면 막지 못한다.

### 4. `builds.json` 을 못 읽으면 덮지 않는다

- 읽는 쪽(`load_builds`)은 지금처럼 빈 이력을 답한다(위치 추정은 보수적으로 남는다).
- 쓰는 세 곳(`record_build`·`confirm_build`·`seed_builds`)은 쓰기 전용 읽기를 거친다.
  - 파일이 없음: 빈 이력에서 시작해 쓴다(지금과 같음).
  - 읽기 실패(`FileNotFoundError` 밖의 `OSError`): 이번에는 쓰지 않는다. 쓰기를 건너뛸 때마다 stderr에 경고한다. `seq` 는 지금처럼 메모리에서 오른다. 다음 쓰기가 다시 읽는다. 일시적 I/O 오류가 이력을 지우지 않게 하기 위해서다.
  - 깨진 내용(UTF-8·JSON이 아님, 객체가 아님): 원본을 `builds.json.corrupt-<시각>.bak` 으로 복사해 보존한 뒤 빈 이력에서 시작해 쓴다. 보존이 실패하면 쓰지 않는다. 핀 파일의 `pins.jsonl.corrupt-<시각>.bak` 과 같은 방식이다.

### 선택 항목

- 넣는다: `engine.run_logged` 가 그룹을 죽인 뒤의 두 번째 `communicate()` 에 시간 제한을 둔다. 그룹 밖으로 나간 손자 프로세스가 출력 파이프를 쥐고 있으면 빌드 스레드가 끝나지 않기 때문이다. 같은 파일을 1번에서 고친다.
- 넣지 않는다: `events.jsonl` 읽기 캐시 열쇠의 inode(`collaboration/events.py`). 다른 기능의 파일이라 보고에만 적는다.

## 범위

`src/limn/builds/engine.py`·`artifacts.py`·`service.py`, `src/limn/sync/run.py`·`rules.py`·`service.py`, `src/limn/platform/git.py`·`files.py`·`process.py`(새 파일, 프로세스 그룹 끝내기), `src/limn/runtime/resources.py`·`paths.py`, `src/limn/server.py` 와 각 시험, Handbook(build-sync.md, api.md, operations.md, domain.md, architecture.md 의 해당 문장), ADR 하나.

## 비범위

- `/api/pins` 의 gzip·ETag·`?rel=0`, 상자 계산 캐시 같은 성능 개선.
- 핀 재동기화 알고리즘(`pins/location/**`, `pins/listing/projection.py`)과 보안(`security/access.py`, `web/handler.py`, `runtime/startup.py`). 상태 폴더 잠금은 `runtime/startup.py` 를 건드리지 않고 `server.py` 와 `platform/files.py` 에 둔다.
- 뷰어 화면 변경. 새 사유의 한국어·영어 문구는 뒤 PR(네 기기군 PoC 포함)로 미룬다.
- 그림 문서 빌드 명령이 도는 동안의 pull. 명령은 돌기 시작한 커밋을 적으므로 다음 라운드가 다시 돌린다(지금 동작).
- 원고 체크아웃을 Limn 밖에서(사람이 손으로) 바꾸는 경우. 빌드는 복사 직전 HEAD를 적을 뿐이다.
- `fetch` 가 시간 초과로 남긴 ref 잠금의 분류. 지금처럼 다음 fetch의 `fetch_failed` 다.

## HARD-GATE 판정

[workflow.md](../../handbook/workflow.md) §기본 경로의 행동 계약(에이전트 계약, 보안 경계, 저장 형식)과 [architecture.md](../../handbook/architecture.md) §멈춤 신호에 대어 본다.

| 항목 | 판정 | 근거 |
| --- | --- | --- |
| 1. 빌드한 커밋 적기, 복사와 pull 배타 | **해당 없음** | `head.txt` 의 형식과 뜻(그 빌드가 컴파일한 커밋)은 그대로이고 그 뜻을 되찾는다. 새 파일·필드·스레드가 없다. 복사가 공유 잠금 아래로 들어가는 것은 기존 잠금의 범위를 넓히는 일이다 |
| 2a. git 프로세스 그룹 종료 | **해당 없음** | 시간 초과의 결과(실패로 읽힘)는 같고, 남는 프로세스만 없어진다 |
| 2b. 새 pull 사유 `merge_timeout`·`locked`·`merge_failed`, `diverged` 의 뜻 좁힘 | **해당 — 에이전트 계약** | `pull.reason`·`sync.reason` 은 [api.md](../../handbook/api.md)의 계약이다. 사유 이름을 **더하기만** 한다. 다만 지금 `skipped:diverged` 로 보이던 경우 일부가 `error:*` 로 바뀐다(state도 `skipped` → `error`). 사유 코드로 분기하는 에이전트가 이 셋을 모르면 일반 오류로 읽으면 된다 |
| 3. `.serve.lock` 과 기동 거절 | **해당 — 저장 형식(상태 폴더의 새 파일)** | 상태 폴더에 새 파일이 생긴다. 옛 판은 이 파일을 열지 않으므로 되돌려도 동작한다. 기동 거절이 하나 늘어난다 |
| 4. `builds.json.corrupt-<시각>.bak` | **해당 — 저장 형식(상태 폴더의 새 파일)** | 조건부로 생기는 보존 파일이다. 옛 판은 이 파일을 읽지 않는다 |

해당하는 세 항목은 소유자 승인 뒤에 구현하고, 결정은 ADR 하나(`제안` → 머지 직전 `승인됨`)로 남긴다.

## 검증

- 실패 시험 먼저: 두 문서 인스턴스에서 A의 latexmk 중 B가 당기는 경우(`head.txt` 가 복사한 커밋), A가 복사하는 동안 B의 pull이 기다리는 경우, 시간 초과한 git이 띄운 자식이 남지 않는 경우(셸 별칭이 띄운 `sleep`), 그룹을 떠난 손자가 출력 파이프를 쥐어도 시간 초과한 빌드가 끝나는 경우, `index.lock` 이 남은 merge·갈라진 merge·시간 초과 merge의 사유, 두 번째 서버의 기동 거절과 첫 서버 종료 뒤의 기동, 깨진 `builds.json` 의 보존과 읽기 실패 때 쓰지 않음.
- [CLAUDE.md](../../../CLAUDE.md) §검증의 게이트 전체(셸 시험과 shellcheck 포함).
