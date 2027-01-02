# 열린 이슈와 PR 정리 (0.9.3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 2027-01-02에 열려 있던 이슈 여덟(#479, #568, #576, #664, #711, #712, #713, #714)과 PR 둘(#690, #715)을 모두 처리하고, 고친 것을 0.9.3 한 판으로 낸다.

**Architecture:** 서버 코드의 결함 넷을 서로 겹치지 않는 PR 셋(이력 읽기, 자동 업데이트, 위치 계산)으로 나란히 고친다. 이어서 같은 부류의 작은 결함 하나를 고치고 릴리스한다. 이미 풀린 이슈는 잰 근거를 적고 닫는다.

**Tech Stack:** Python 표준 라이브러리, Git, SyncTeX, systemd 사용자 유닛, pytest

**Spec:** 결함 수정이라 따로 설계서를 두지 않는다. 요구사항은 이슈 #711, #712, #713, #714, #576의 본문이고, 이 문서는 2027-01-02에 `add4177f`(0.9.2)에서 다시 재현한 결과로 그것을 좁힌다.

**승인 근거:** 2027-01-02에 소유자가 이 계획을 0.9.3 게시까지 승인했다. #690은 Task 10의 문장을 더해 받고, #479는 안내만 더하고 열어 두기로 했다.

## handbook-read 결과

### 현재 권위와 상태

- 이력 읽기의 계약은 [api.md](../../handbook/api.md) "읽지 못한 이력"이다. 실행 정본은 `src/limn/revisions/`다.
- 계정별 자동 업데이트의 규칙은 [instances.md](../../handbook/instances.md) §계정별 자동 업데이트다. 실행 정본은 `src/limn/administration/update_*.py`다.
- 드래그를 줄로 되돌리는 규칙은 [domain.md](../../handbook/domain.md) §역변환이 두 경로인 이유와 §역변환의 한계다. 실행 정본은 `src/limn/pins/location/`이다.
- 검증 기준은 [verification.md](../../handbook/verification.md), 릴리스 순서는 [workflow.md](../../handbook/workflow.md) §릴리스다.

### 지켜야 할 현재 불변식

- `pins.md` 형식과 HTTP API의 경로·필드·상태·이유 이름을 바꾸지 않는다. 이번 수정은 이미 있는 이유(`diff_unreadable`, `no_source_here`)와 0% 경고만 쓴다.
- 저장 형식, 바인드 주소, 신원, 역할 권한을 건드리지 않는다.
- 런타임은 표준 라이브러리만 쓴다. 써 본 가장 낮은 git은 2.25.1이다.
- 모듈의 분기 수는 `tools/check_fitness.py`의 기준선을 넘지 않는다. 기준선을 올려서 통과시키지 않는다.

### 설계 이유와 제약

- git의 "아니오"는 종료 코드만으로 믿을 수 없다. 모르는 ID와 객체를 잃은 커밋이 같은 코드와 문장으로 끝나고, 옛 git은 부모를 읽지 못해도 1로 끝낸다.
- SyncTeX의 `edit`은 가장 가까운 기록을 답한다. 그래서 그 줄이 거기에 찍힌 경우와 거기가 빈 경우에 같은 답을 낸다. `view`는 찍힌 자리의 상자를 주므로 둘이 갈린다.
- systemd의 `Job`은 멈춤부터 시작까지 이어진다. 유닛이 그 사이 잠깐 `inactive`여도 작업이 남아 있으면 재시작은 받아들여진 것이다.

### 충돌·미확인

- ADR-0099 결정 5는 `.bbl` 줄 번호로 항목을 정하지 않는다고 적는다. 지금 코드는 0.8.0부터 그 줄을 쓴다. domain.md만 지금 동작에 맞추고, 부분 대체 ADR을 쓸지는 소유자가 정한다.
- 자동 업데이트 수정은 스텁과 모형, systemd 소스로만 확인했다. 실제 사용자 systemd에서는 Task 8에서 한 번 읽는다.
- 조사한 기기(macOS, TeX Live 2026)에서는 손대지 않은 HEAD도 `pins/location` 시험 28건이 실패한다. 같은 커밋의 CI는 녹색이다. 까닭은 찾지 않았다.

## Global Constraints

- 커밋은 `git commit -s`로 만들고 메시지 끝에 `I agree to the Limn CLA (CLA.md).`를 둔다. 올린 커밋은 고쳐 쓰지 않는다.
- 코드·주석·docstring·커밋 메시지는 영어, Handbook은 한국어다. 경로와 이메일은 예시 형식만 쓴다.
- 수정 PR은 `src/limn/__init__.py`, `CHANGELOG.md`, `README.md`, `README.ko.md`, `skills/limn/references/serving.md`, `src/limn/administration/skill_editions.txt`를 건드리지 않는다. CHANGELOG에 넣을 문장은 PR 본문에 적고 Task 8이 모은다.
- 작업마다 최신 `origin/main`에서 만든 별도 워크트리를 쓴다. 작성자는 push까지 하고, PR과 머지는 계획을 이끄는 세션이 diff를 확인한 뒤 한다.
- 코드 PR은 마지막 커밋을 작성자가 아닌 계열이 한 번 리뷰한다. 지적은 재현한 뒤 고친다.
- 로컬 공통 관문: `uv run pytest -q -rs <아래 범위>`, `uv run ruff check`, `uv run ruff format --check`, `uv run python tools/check_boundaries.py`, `uv run python tools/check_fitness.py`, `uv run python tools/check_types.py`, `uv run python tools/strict_ratchet.py`. Expected: 모두 종료 코드 0.
- 머지 관문: PR의 CI 전체가 성공. 위치 계산(Task 5, 6)은 로컬 결과가 아니라 CI의 `tex` 작업으로 판정한다.
- 조사 때 만든 원형 패치는 참고만 한다. 그대로 옮기면 Task 2의 겹치는 해시 결함과 Task 6의 분기 기준선 위반이 들어온다.

## Review Focus

이슈에 적히지 않았지만 사람이 부딪힐 만한 입력이다. 각 줄의 시험을 해당 작업에 넣었다.

1. 짧게 적은 `close_ref` 해시가 둘 이상의 커밋에 맞는다. 아무 커밋이나 고르지 않고 지금처럼 찾지 못한 것으로 둔다(Task 2).
2. 객체 하나가 계속 깨진 저장소에서 모르는 커밋을 묻는다. 이력 전체를 읽었으면 `commit_not_recent`, 읽지 못했으면 `diff_unreadable`이다(Task 2).
3. `Job=` 줄을 내지 않는 systemd. 업데이트를 보류하지 않고 지금과 같이 동작한다(Task 4).
4. 본문과 참고문헌을 한 번에 두른 드래그. 참고문헌 인쇄 명령 줄로 좁히지 않는다(Task 5).
5. 두 쪽에 걸친 수식에서 글자 하나뿐인 행. 그 수식의 줄과 경고 없는 답을 유지한다(Task 6).

## PR과 순서

| 순서 | PR | 작업 | 함께 돌릴 수 있는 것 |
| --- | --- | --- | --- |
| 1 | #715 머지, 준비 PR | Task 1 | 2의 셋 |
| 2 | 이력 읽기 / 자동 업데이트 / 위치 계산 | Task 2 / Task 3·4 / Task 5·6 | 서로 |
| 3 | 비교 화면의 그림 | Task 7 | 이력 읽기 PR 뒤 |
| 4 | 릴리스 0.9.3 | Task 8 | 없음 |
| 5 | 이슈 정리 | Task 9 | 1–4 |
| 6 | #690 | Task 10 | 결정 뒤 언제나 |

---

### Task 1: 준비 PR과 #715

**Files:**
- Create: `docs/superpowers/plans/2027-01-02-open-issues-and-prs.md` (이 문서)
- Modify: `src/limn/viewer/tests/test_viewer_scroll_keys.py:31`

**Interfaces:** 없음.

- [ ] **Step 1: #715를 머지한다.** 잠금 파일의 minimatch 11.0.13 → 11.0.31뿐이다. 머지 뒤 `npm ci --ignore-scripts && npm audit`. Expected: `found 0 vulnerabilities`.
- [ ] **Step 2: #714의 실패를 본다.** macOS의 WebKit에서 `uv run pytest -q -rs src/limn/viewer/tests/test_viewer_scroll_keys.py -k WebKit`. Expected: 2–3건 실패(건너뛰면 `uv run playwright install webkit` 뒤 다시).
- [ ] **Step 3: `moved()`의 키 입력을 잠깐 누르게 한다.**

```python
        # WebKit on macOS starts no scroll for a key that is released in the same instant.
        page.keyboard.press(key, delay=30)
```

- [ ] **Step 4: Step 2의 명령을 세 번 되풀이한다.** Expected: 세 번 모두 통과. 이어 `-k WebKit` 없이 한 번 돌려 다른 엔진이 그대로인지 본다.
- [ ] **Step 5: 계획 문서와 시험을 커밋 둘로 나눠 PR을 연다.** 본문에 `Closes #714`.

---

### Task 2: 읽지 못한 이력을 "없다"고 답하지 않는다 (#711)

**Files:**
- Modify: `src/limn/revisions/history_access_service.py`, `range_service.py`, `close_ref_service.py`, `window_service.py`, `commit_scope.py`
- Modify: `docs/handbook/api.md` ("읽지 못한 이력", §핀의 hunk를 고르는 순서)
- Test: `src/limn/revisions/tests/test_any_repository.py`, `test_ranges.py`, `test_revisions.py`

**Interfaces:**
- Produces (`history_access_service.py`):
  - `whole_history(repo: Path, head: str) -> frozenset[str] | None` — `git rev-list <head> --`가 0으로 끝났을 때만 집합, 아니면 `None`.
  - `is_ancestor(repo: Path, old: str, new: str) -> bool | None` — 종료 코드 0은 `True`. 1이면서 stderr가 비었을 때만 `False`. 시간 초과와 시그널은 바로 `None`. 그 밖에는 `whole_history(repo, new)`가 끝까지 읽혔고 `old`가 없을 때만 `False`, 나머지는 `None`.
- Changes: `outside_base(...) -> CommitNotRecent | BaseTooOld | DiffFailed`, `_is_shallow(repo) -> bool | None`, `_without_commits(repo) -> bool | None`. `_has_history`는 지운다.

- [ ] **Step 1: `test_any_repository.py`에 실패하는 시험을 쓴다.** 기존 `HistoryGitDoesNotList.drop`으로 객체를 옮기고, git 호출 하나만 실패시키는 방법은 `MergeCommitPins.test_an_answer_git_could_not_give_is_asked_again`을 따른다.

| 시험 | 상황 | 단언 |
| --- | --- | --- |
| `test_a_merge_whose_parent_is_gone_is_unreadable_and_comes_back` | 목록에 없는 병합의 첫 부모 객체가 없다 | `404 diff_unreadable`, 되돌린 뒤 같은 요청이 200 |
| `test_an_unknown_id_in_a_whole_history_is_still_not_recent` | `"12345678" * 5`를 묻는다 | `404 commit_not_recent` |
| `test_an_unknown_id_in_a_broken_history_is_unreadable` | 옛 커밋 객체가 없는 채로 모르는 `base`를 묻는다 | `404 diff_unreadable` |
| `test_a_failed_shallow_check_is_not_remembered` | `--is-shallow-repository`가 한 번 실패한 뒤 `fetch --unshallow` | 다음 `/api/revisions`가 모든 행 |
| `test_a_packed_branch_whose_head_cannot_be_read_has_a_history` | `git pack-refs --all` 뒤 `rev-parse HEAD`가 실패 | `available: false`, `reason: "history_unreadable"` |
| `test_an_empty_window_is_not_called_a_repository_without_commits` | 문서가 없는 저장소에서 확인 호출이 실패 | `available: false`이고 `reason`이 있다 |

- [ ] **Step 2: `test_ranges.py`에 실패하는 시험을 쓴다.** `BaseTooOld.test_a_base_git_could_not_look_up_is_unreadable`: 창을 4로 줄이고 `merge-base --is-ancestor`, `rev-list -1`을 하나씩 실패시키면 `/api/revision-diff`와 `/api/revision-build`가 모두 `404 diff_unreadable`이다. `IsAncestor`는 git 대역으로 표를 확인한다: `(0, "") → True`, `(1, "") → False`, `(1, "error: Could not read …")`와 `(128, …)`은 이력을 읽어 정하고, `(None, "")`과 `(-9, "")`는 `rev-list`를 부르지 않고 `None`.
- [ ] **Step 3: `test_revisions.py`의 `MergeCommitPins`에 실패하는 시험을 쓴다.**
  - `test_a_reference_git_could_not_read_shows_the_whole_commit`: `PR #42`와 `changes`로 닫은 핀에서 병합 제목 조회(`log --merges`)가 실패하면 `scope`가 `{"mode": "commit", "source": "none"}`이다. 다음 요청은 `source: "changes"`다.
  - `test_a_hash_git_refuses_is_looked_for_in_the_history`: 해시로 닫은 핀에서 `rev-parse`가 128로 끝나도 그 커밋을 보인다.
  - `test_a_short_hash_of_two_commits_names_neither`: `whole_history`가 같은 7자로 시작하는 ID 둘을 주면 그 해시로 커밋을 찾지 않는다. 순서를 바꿔 두 번 확인한다.
- [ ] **Step 4: 세 파일을 돌린다.** Run: `uv run pytest -q src/limn/revisions/tests/test_any_repository.py src/limn/revisions/tests/test_ranges.py src/limn/revisions/tests/test_revisions.py`. Expected: 새 시험 가운데 `test_an_unknown_id_in_a_whole_history_is_still_not_recent`만 통과하고 나머지는 실패.
- [ ] **Step 5: 구현한다.** 정해 둘 것은 넷이다.
  - `read_merged_source`는 `is_ancestor`를 먼저 묻고, 그 뒤 `rev-list --parents`가 0이 아니면 `None`이다.
  - `read_referenced_commit`은 `rev-parse`가 0도 시그널도 아니면 `whole_history`에서 그 글자로 시작하는 커밋을 찾는다. **정확히 하나일 때만** 쓴다.
  - `revision_pin_scope`는 가리키는 커밋을 읽지 못하면 `pin_scope(None, projected, ())`를 준다. 핀 범위로 짐작하지 않는다.
  - `_is_shallow`가 `False`일 때만 창을 기억한다. `_without_commits`는 `for-each-ref`로 묶인 브랜치까지 본다.
- [ ] **Step 6: `api.md`를 고친다.** "읽지 못한 이력"에 "git이 조용히 아니라고 답했거나 이력을 끝까지 읽었을 때만 없다고 답한다"를 더한다. §핀의 hunk를 고르는 순서의 표 아래에 "`close_ref`가 가리키는 커밋을 읽지 못하면 2로 가지 않고 커밋 전체를 보인다"를 더한다.
- [ ] **Step 7: 확인하고 커밋한다.** Run: `uv run pytest -q -rs src/limn/revisions`와 공통 관문. Expected: 실패 0. PR 본문에 `Closes #711`, 표의 예외를 문서에 더한 사실, CHANGELOG 문장.

---

### Task 3: 승인한 설치가 한 번 끊긴 연결에 실패하지 않는다 (#712의 1)

**Files:**
- Modify: `src/limn/administration/update_viewer_service.py`, `update_schedule_service.py` (`viewer_systemctl` 삭제)
- Test: `src/limn/administration/tests/test_update_systemd.py`, `test_viewer_update.py`, `test_auto_update.py`

**Interfaces:**
- Consumes: `update_systemd_service.systemctl(*args, once: bool = False, …) -> str` (이미 있음. `once=False`면 2·10·30초 뒤 다시 묻는다).
- Changes: `_available(state: Path, grant: Grant, candidate: str, *, once: bool = False) -> None`.

- [ ] **Step 1: 실패하는 시험을 쓴다.** `test_an_approved_installation_goes_on_when_systemd_drops_a_connection`(매개변수: 첫 확인에서 끊김, 커밋 직전의 둘째 확인에서 끊김): `execute`가 끝까지 가고 `pauses == [2]`. `test_a_request_of_the_dialog_does_not_wait_for_systemd`: `propose`와 `submit`은 끊기면 바로 실패하고 `pauses == []`.
- [ ] **Step 2: 돌려 본다.** Run: `uv run pytest -q src/limn/administration/tests/test_update_systemd.py`. Expected: 첫 시험이 `Transport endpoint is not connected`로 실패.
- [ ] **Step 3: 구현한다.** `viewer_systemctl` 대신 `systemctl`을 쓴다. 설정 창이 기다리는 자리(`configure`, `propose`, `submit`, `_running`, `start --no-block`)는 `once=True`, `execute`의 `validate`는 기본값이다. 새 함수는 줄바꿈을 남기므로 `is-enabled`와 `show`의 답에 `.strip()`을 쓴다. `systemctl` 대역은 `**_options`를 받게 고친다.
- [ ] **Step 4: 확인하고 커밋한다.** Run: `uv run pytest -q -rs src/limn/administration/tests -k update`. Expected: 실패 0, 건너뜀은 Linux 전용뿐.

---

### Task 4: 받아들여진 재시작을 다시 시키지 않는다 (#712의 2)

**Files:**
- Modify: `src/limn/administration/update_fleet_service.py` (`_FIELDS`, `_show`, `_restarted`)
- Modify: `docs/handbook/instances.md` §계정별 자동 업데이트
- Test: `src/limn/administration/tests/test_update_systemd.py`, `test_update_fleet.py`

**Interfaces:**
- Changes: `_show(...)`의 결과에 `"Job"`이 늘 있다. 줄이 없으면 `""`다. `_restarted(name, previous_pid) -> bool`은 120초를 넘기면 `RuntimeError`를 낸다.

- [ ] **Step 1: 실패하는 시험을 쓴다.**
  - `test_a_restart_that_was_taken_is_not_asked_for_twice`에 `"stopped:"`를 더한다. 답을 잃은 뒤 유닛이 `inactive`, `MainPID=0`, `Job=77`이었다가 새 PID로 뜬다. `try-restart`는 인스턴스마다 한 번이다.
  - `test_a_restart_systemd_does_not_finish_is_not_asked_for_again`: 시계를 120초 넘게 보내면 `RuntimeError`가 `systemd did not finish its restart in 120 s`로 나고 `try-restart`는 한 번이다.
  - `test_a_lost_restart_that_was_not_taken_is_asked_again`: 이전 PID 그대로이고 `Job`이 비었으면 한 번 더 시킨다. PID 0이던 유닛의 복구도 같다.
  - `test_a_systemd_that_prints_no_job_line_is_read_as_before`: `Job=`이 없는 상태로 정상 교체가 끝난다.
- [ ] **Step 2: 돌려 본다.** Run: `uv run pytest -q src/limn/administration/tests/test_update_systemd.py`. Expected: `stopped:`와 120초 시험이 실패.
- [ ] **Step 3: 구현한다.** `Job`이 비지 않았거나 상태가 `activating`·`deactivating`이면 1초마다 다시 본다. `_show`의 전체 필드 검사는 `Job`만 빠져도 되게 한다. 다른 필드가 빠지면 지금처럼 거절한다.
- [ ] **Step 4: `instances.md`의 재시작 문장을 고친다.** "유닛이 전이를 마치고"를 "systemd에 남은 작업이 없고 전이도 끝난 뒤"로 바꾸고, 120초 안에 끝나지 않으면 다시 시키지 않고 실패로 끝낸다고 적는다.
- [ ] **Step 5: 확인하고 커밋한다.** Run: Task 3 Step 4의 명령과 공통 관문. Expected: 실패 0. Task 3과 한 PR로 내고 본문에 `Closes #712`, 실제 systemd에서는 아직 돌리지 않았다는 사실을 적는다.

---

### Task 5: 참고문헌의 가려지지 않은 드래그가 본문 전체가 되지 않는다 (#576)

**Files:**
- Modify: `src/limn/pins/location/resolve.py` (`_stands`)
- Modify: `docs/handbook/domain.md` §참고문헌 항목(`.bbl` 줄을 쓰지 않는다고 적은 세 문장)
- Test: `src/limn/pins/location/tests/test_entry_pick.py` (`RealBibliographies`)

**Interfaces:**
- Consumes: `bibliography_command(lines, (lo, hi)) -> tuple[int, int] | None` (이미 있음).

- [ ] **Step 1: 실패하는 시험을 쓴다.** `test_an_undecided_drag_below_body_text_stays_on_the_print_command`: 본문 일곱 줄 뒤에 `\printbibliography`가 같은 쪽에 찍히는 biblatex 문서(`numeric-comp`, `authoryear`)에서 제목만, 모든 항목을 끌면 `lo == hi ==` 인쇄 명령 줄이고 `score == 0.0`, `warn`이 비지 않는다. `test_a_drag_over_body_and_bibliography_keeps_the_body`: 본문 마지막 줄부터 제목까지 끌면 범위에 본문 줄이 든다.
- [ ] **Step 2: 돌려 본다.** Run: `uv run pytest -q -rs src/limn/pins/location/tests/test_entry_pick.py`. Expected: 첫 시험이 본문 전체와 `1.0`으로 실패하고 둘째는 통과. 건너뛰면 biber가 PATH에 있는지 본다.
- [ ] **Step 3: `_stands`의 첫 경우로 더한다.** SyncTeX의 답이 쪽 기록의 범위 안에 있는 인쇄 명령 줄이면 그 답이 선다.

```python
        case Picked(file=file, traced=Traced(raw_lo=lo, raw_hi=hi)), AmongLines() if (
            file == placed.file.path
            and placed.raw[0] <= lo <= hi <= placed.raw[1]
            and bibliography_command(placed.lines, (lo, hi)) == (lo, hi)
        ):
            return True
```

- [ ] **Step 4: domain.md를 지금 코드(`entry_read`)에 맞추고, 시험을 다시 돌려 커밋한다.** Expected: 두 시험 통과.

---

### Task 6: 쪽을 내보낸 줄이 상자에 찍혔을 때만 답이 된다 (#713)

**Files:**
- Modify: `src/limn/pins/location/source.py` (`beside_blank`), `src/limn/pins/location/resolve.py` (`_pick_by_points`)
- Modify: `docs/handbook/domain.md` ("쪽을 내보낸 줄은 파일을 고르지 않는다", §역변환의 한계)
- Test: `src/limn/pins/location/tests/test_pick_built_source.py`

**Interfaces:**
- Produces (`source.py`):

```python
class BoxLine(NamedTuple):
    """The lines SyncTeX gives for a box, and whether what it printed there tells them from the next page's."""

    hit: tuple[str, int, int]
    sure: bool


def beside_blank(pdf, page, chosen, answers, held) -> BoxLine | None: ...
```

- [ ] **Step 1: 실패하는 시험을 쓴다.** 모두 `chapter_after_a_formula(..., kept=False)`를 쓴다.

| 시험 | 행과 상자 | 단언 |
| --- | --- | --- |
| `test_rows_of_one_letter_or_a_number_stay_in_their_file` | `aligned`의 `x \\ y`, `x & 1 \\ y & 2`. 번호까지, 여유 0·3·6pt | `main.tex`의 수식 줄 |
| `test_a_box_whose_points_are_all_blank_asks_its_words` | `align`의 `x \\ y`. 글자부터 번호까지, 세로 여유 3–6pt | `main.tex`의 수식 줄 |
| `test_the_next_formula_of_one_file_is_not_the_answer` | 장의 글을 같은 `main.tex`에 둔 원고. 바로 뒤와 60줄 뒤 | 끌어 잡은 수식의 줄 |
| `test_one_letter_rows_of_a_display_over_two_pages_stay_on_it` | 두 쪽에 걸친 `align`의 글자 하나 행 | 그 수식의 줄, `warn == ""` (고치기 전에도 통과) |
| `test_words_that_tell_nothing_give_no_line` | SyncTeX 답을 고정한 대역 | `beside_blank(...) is None`. 한 낱말 행과 다른 파일의 점이 섞이면 `sure is False` |

- [ ] **Step 2: 돌려 본다.** Run: `uv run pytest -q -rs src/limn/pins/location/tests/test_pick_built_source.py`. Expected: 넷째를 뺀 새 시험이 실패.
- [ ] **Step 3: `beside_blank`를 이 순서로 고친다.** 근거가 되는 낱말 행은 지금의 `_edge_words`·`_highest_and_lowest`·`_level`로 고른다.
  1. 점이 하나뿐이거나, 낱말이 없거나, 한 파일의 여러 줄을 짚은 상자는 지금 답 그대로 `sure=True`.
  2. 쪽 모서리에서 쪽을 내보낸 줄을 묻는다. 그 줄의 파일이 답의 파일이 아니면 그대로.
  3. 그 줄을 짚은 점을 뺀 나머지로 다시 고른다. 나머지가 같은 파일이고 지금 답이 그 한 줄만이 아니면 그대로.
  4. `synctex_view`가 그 줄의 상자로 준 것 가운데 이 쪽에 있고 폭과 높이가 0보다 큰 것만 모은다. 맨 윗행이나 맨 아랫행의 낱말 중심이 그 상자 안(위아래 2pt 여유)이고 `_printed_at`도 참이면 그 줄이 찍은 것이다. 지금 답을 두되, 근거가 한 낱말 행뿐이고 나머지 점이 다른 곳을 짚었으면 `sure=False`.
  5. 아니면 나머지 점의 답. 나머지가 없으면 낱말을 많아야 여덟 골라 묻는다. 그래도 없으면 `None`.
  - 2pt는 글꼴의 낱말 상자가 TeX의 상자보다 조금 높기 때문에 두는 여유다. 이 까닭을 상수의 주석에 적는다.
  - 4와 5는 각각 작은 함수로 뺀다.
- [ ] **Step 4: `_pick_by_points`가 결과를 쓴다.** `None`이면 SyncTeX 답이 없는 것으로 다룬다(글이 맞으면 그 줄, 아니면 `no_source_here`). `sure=False`이고 답이 그 파일이면 `_beside_far` 옆의 작은 함수가 `score=0.0, weak=True, split=None`으로 바꾼다.
- [ ] **Step 5: domain.md를 고친다.** `synctex view`로 확인한다는 것, 파일이 하나인 원고에도 쓴다는 것, 늘어나는 SyncTeX 실행 수를 적는다. §역변환의 한계에 LuaLaTeX의 글자 하나 행은 0% 경고로 답한다고 적는다.
- [ ] **Step 6: 확인하고 커밋한다.** Run: `uv run pytest -q -rs src/limn/pins/location`과 공통 관문. Expected: 실패 목록이 손대지 않은 HEAD와 같고, `check_fitness`가 기준선 그대로. Task 5와 한 PR로 낸다. 본문에 `Closes #576`, `Closes #713`, 틀린 답 대신 0% 경고가 전보다 자주 보인다는 사실, 기록이 없는 옛 빌드는 강제 재빌드하면 기록이 생긴다는 안내를 적는다. Expected(CI): `tex` 성공.

---

### Task 7: 읽지 못한 그림을 "없다"고 답하지 않는다

조사하다 찾은 결함이다. `api.md`는 `/api/revision-asset`도 읽기 실패를 `diff_unreadable`로 거절한다고 적는데, 코드는 `file_not_found`로 답한다. Task 2의 머지 뒤에 시작한다. 늦어지면 다음 판으로 미룬다.

**Files:**
- Modify: `src/limn/revisions/image_service.py` (`ImageReads.asset`), `src/limn/revisions/source_service.py` (`revision_asset`)
- Test: `src/limn/revisions/tests/test_revision_images.py`

**Interfaces:**
- Changes: `ImageReads.asset(...) -> ImageRead | DiffFailed`. `image_answer`는 이미 `DiffFailed`를 받는다.

- [ ] **Step 1: 실패하는 시험을 쓴다.** `test_a_picture_git_could_not_read_is_not_called_missing`: `ls-tree -lz`, `ls-tree -z --full-tree`, `cat-file blob`, `cat-file -s`를 하나씩 실패시키면 `404 diff_unreadable`, 다음 요청은 200. 그 판에 없는 그림은 그대로 `file_not_found`다.
- [ ] **Step 2: 돌려 본다.** Run: `uv run pytest -q src/limn/revisions/tests/test_revision_images.py`. Expected: 네 경우 모두 `file_not_found`로 실패.
- [ ] **Step 3: 구현한다.** `asset`은 찾지 못했을 때 `self.left == 0`이면 `DiffFailed()`, 아니면 `MissingImage()`다. 내용이 `None`이거나 크기가 다르면 `DiffFailed()`다. `revision_asset`은 `{"reason": "source_unreadable"}`만 `DiffFailed()`로 바꾼다. 너무 크거나 UTF-8이 아닌 원문은 `MissingImage()`로 둔다.
- [ ] **Step 4: 확인하고 커밋한다.** Run: `uv run pytest -q -rs src/limn/revisions`와 공통 관문. Expected: 실패 0.

---

### Task 8: 릴리스 0.9.3

**Files:**
- Modify: `src/limn/__init__.py`, `CHANGELOG.md`, `README.md`, `README.ko.md`, `skills/limn/references/serving.md`, `src/limn/administration/skill_editions.txt`
- Modify(문서): `docs/handbook/architecture.md`(Mermaid 문단), `src/limn/vendor/mermaid/README.md`, `docs/handbook/home.md` §GitHub 저장소

- [ ] **Step 1: 실제 Linux의 사용자 systemd에서 한 번 읽는다.** `systemctl --user show --all --no-pager --property=Id,ActiveState,MainPID,Job <도는 유닛>`. Expected: `Job=` 줄이 있고 비어 있다. 줄이 없어도 Task 4가 받아 주므로 막지는 않고, 결과를 릴리스 PR에 적는다.
- [ ] **Step 2: 문서의 어긋난 말을 고친다.** Mermaid 문단의 "모양 지정"을 지금 동작(흐름도의 `classDef`·`style`·`linkStyle`은 받고 적힌 색은 쓰지 않는다)으로 바꾼다. README 두 벌의 `--git-pull` 문장과 home.md에 "Limn이 당기는 브랜치는 보호하고 PR로만 받는다"는 권고를 한 문장씩 더한다.
- [ ] **Step 3: [workflow.md](../../handbook/workflow.md) §릴리스의 1을 따라 판을 올린다.** CHANGELOG에는 각 PR의 문장을 모으고, 에이전트 계약이 그대로라는 것과 0% 경고가 늘 수 있다는 것을 적는다. Run: `uv run pytest -q tests/architecture src/limn/administration/tests/test_skill_refresh.py`. Expected: 통과.
- [ ] **Step 4: §릴리스의 2–3을 따른다.** 머지 커밋의 `main` CI가 성공한 뒤 그 SHA에 `v0.9.3`을 달고 Release를 게시한다. 제목은 `v0.9.3 — Say what could not be read, and keep a formula on its own line`. Expected: 원격 태그가 검사한 SHA를 가리키고 Releases의 Latest가 v0.9.3이다.

게시하면 자동 업데이트를 켠 계정의 서버가 다음 회차에 재시작된다.

---

### Task 9: 이슈 정리

- [ ] **Step 1: #664를 닫는다.** 두 부분 모두 0.6.0에 들어갔다(`b4fbf0fd` 줄 번호를 검색에서 뺌, `60843eb3` 쪽의 한도 8,192조각·65,536자). 줄 끝을 넘는 구절을 찾은 수와 조각 8,138개인 쪽에서 잰 드래그 시간을 적는다.
- [ ] **Step 2: #568을 닫는다.** 앞 댓글을 바로잡는다. `<br/>`는 0.6.0부터, `classDef`·`style`·`linkStyle`은 0.7.0부터 그린다. 지금도 코드로 보이는 종류를 나열하고, 필요한 블록은 새 이슈로 받는다고 적는다.
- [ ] **Step 3: #479에 지금 상태를 올리고 열어 둔다.** 0.9.0의 홈이 푼 것(사람에 묶인 토큰, 논문별 열람, 연결 코드, 컨테이너 빌드, 공개 주소)과 남은 것(다른 사람의 핀을 잡는 에이전트, PR 대기, PR 미리보기)을 나눠 적는다. 소유자가 정한 방향을 함께 적는다.
- [ ] **Step 4: 새 이슈 둘을 연다.** 하나는 교체 도중 누가 서버를 쓰면 정상 판이 격리되는 결함이다. ADR-0071의 결정과 닿아 이번에 고치지 않는다. 다른 하나는 첨자나 분수가 든 줄의 끝을 넘는 구절을 검색하지 못하는 결함이다. 뷰어 코드라 화면 확인이 필요할 수 있다. 둘 다 재현 순서와 잰 값을 붙인다.

Expected: 열린 이슈는 #479와 새 이슈 둘이다.

---

### Task 10: #690 (결정 뒤)

전체 시험을 로컬 대신 PR의 CI에서 한 번만 돌리자는 규칙 변경이다. 받기로 하면 진행한다.

- [ ] **Step 1: PR 브랜치에 `main`을 병합 커밋으로 합친다.** rebase와 force push는 하지 않는다. 충돌은 [verification.md](../../handbook/verification.md) §1 표의 한 자리다. `적용 조건`·`실행` 행은 PR 쪽, `합격 기준`·`보장 범위` 행은 `main` 쪽을 쓴다.
- [ ] **Step 2: `적용 조건` 행에 한 문장을 더한다.** "CI가 돌지 않는 환경(macOS의 WebKit·Firefox, upLaTeX)에 닿는 변경은 그 시험을 로컬에서도 돌린다." #714가 바로 그런 실패였다.
- [ ] **Step 3: CI를 확인하고 머지한다.** Expected: `lint`의 Handbook 발행 검사까지 성공.

## 이번에 하지 않는 것

| 찾은 것 | 까닭 |
| --- | --- |
| 기록이 없는 옛 빌드를 저절로 다시 빌드하기 | Task 6이 틀린 답을 막고, 강제 재빌드나 다음 편집으로 기록이 생긴다 |
| 쪽 기록의 4 MiB 한도를 올리기 | pick이 0.1초대에서 0.3–0.5초가 된다 |
| 그림만 바뀐 커밋이 조회 실패 때 `commit_not_recent`가 되는 것 | 일부러 둔 시간·개수 한도와 실패를 어떻게 나눠 답할지 설계가 먼저다 |
| `git pull`의 거절 문구가 옛 git에서 틀릴 수 있는 것 | 안내 문구만 다르고 데이터는 그대로다 |
| `test_a_stop_during_a_write_sends_its_answer`의 간헐 실패 | 다시 일으키지 못했다. 다음 실패 때 로그를 보존하고 본다 |
| 남은 원격 브랜치 지우기 | 소유자가 시킬 때 한다 |
