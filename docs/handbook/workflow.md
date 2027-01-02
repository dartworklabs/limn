# 변경 흐름 — 설계에서 릴리스까지

이 topic은 Limn에 변경이 들어오는 순서를 설명한다. 설계와 승인, 구현, 검수, 문서 동기화, 릴리스가 어떤 순서로 이어지는지, 그리고 경로가 달라지는 경우(설계 이탈, 탐색, 긴급 수정)를 적는다. 작업을 시작하기 전과 PR을 올리기 전에 읽는다. 절차나 기여 조건이 바뀌면 이 파일과 [CONTRIBUTING.md](../../CONTRIBUTING.md)를 같이 고친다.

## 기본 경로

변경은 다음 순서로 흐른다. 작은 변경은 단계를 짧게 거치지만 순서를 건너뛰지는 않는다.

1. **관련 규칙 읽기.** [index.md](index.md) 목록에서 작업과 관련된 topic만 골라 읽는다. 구조를 건드리면 [architecture.md](architecture.md), 핀 규칙이면 [domain.md](domain.md), 화면이면 [viewer.md](viewer.md)다.
2. **설계.** 새 기능이나 동작 변경이면 요구사항·범위·비범위를 먼저 정리한다. 무엇을 만들지 소유자와 합의되기 전에는 구현하지 않는다. 설계 문서는 `docs/superpowers/specs/`에 둔다.
3. **계획.** 설계가 승인되면 검증 지점이 붙은 작업 단위로 나눈다. 계획은 `docs/superpowers/plans/`에 둔다.
4. **구현.** 팀 코딩 스킬(`code-implement`, 테스트는 `code-testing`, 신뢰 경계는 `code-security`)을 따른다. 기존 코드의 관례와 스킬이 부딪히면 **스킬이 우선**이다. Limn의 적용 경계와 검증 범위는 [code-style-roadmap.md](code-style-roadmap.md)에 있다.
5. **위반 검사.** 구현 중이나 직후에 diff가 [architecture.md](architecture.md) §멈춤 신호에 걸리는지 본다. 걸리면 멈추고 설계 판단을 받는다.
6. **검수.** [verification.md](verification.md)의 해당 게이트를 돌리고, 설계와 계획의 의도대로 됐는지 대조한다. 테스트 녹색만으로 합격이 아니다.
7. **문서 동기화.** 시스템의 현재 상태가 바뀌었으면 해당 Handbook topic을 같은 PR에서 고친다(§문서 동기화).
8. **머지와 릴리스.** CI가 녹색이고 리뷰가 끝나면 `main`에 머지한다. 릴리스는 §릴리스를 따른다.

> **핵심**
>
> 행동 계약을 바꾸는 변경은 **설계 승인 뒤에만** 구현한다(HARD-GATE). 여기서 행동 계약은 에이전트 계약(`pins.md`, HTTP API), 보안 경계(바인드 주소, Host·Origin 검사, 신원 신뢰, 역할 권한), 저장 형식(상태 디렉터리 파일과 레코드 필드)이다. 이 세 가지는 한번 퍼지면 되돌리기 어렵다.
>
> 승인은 소유자가 설계 문서·이슈·PR 가운데 하나에서 그 설계를 명시적으로 승인한 기록이다. 논의나 브레인스토밍이 끝났다는 것만으로는 승인이 아니다. 그 밖의 동작 변경은 2단계의 합의로 구현을 시작한다.

## 경로가 달라지는 경우

| 상황 | 경로 |
| --- | --- |
| 기본 청사진이나 채택한 설계 축에서 벗어나야 한다 | 멈추고 설계를 다시 검토한다. 승인되면 ADR을 쓰고(§결정 기록) [architecture.md](architecture.md)의 채택값을 같은 변경에서 고친다 |
| 해 보기 전에는 설계를 정할 수 없다 (탐색) | 시작 전에 알아낼 질문, 범위, 멈출 조건(시간·결과)을 적고 버릴 수 있는 브랜치에서 시도한다. 결과는 설계 문서로, 되돌리기 어려운 결정이면 ADR(§결정 기록)로 사후에 적고 승인받은 뒤 정식으로 구현한다. 탐색 코드를 그대로 머지하지 않는다 |
| 운영 중인 인스턴스가 망가졌다 (긴급) | 먼저 `limn update --ref <이전 태그>`로 되돌린다 ([instances.md](instances.md) §업데이트와 되돌리기). 원인을 고치는 변경은 기본 경로로 들어온다 |
| 화면의 모양이나 조작을 바꾼다 | 크기와 무관하게, `main`에 넣기 전에 네 기기군 PoC를 소유자에게 보인다(§화면 변경은 PoC를 먼저 보인다) |
| 문서만 고친다 (뜻이 같다) | 오탈자, 문장 다듬기, 의미와 권위를 그대로 둔 topic 이동·분할에는 설계 단계가 없다. [verification.md](verification.md) §1을 돌린다. 일부 테스트가 문서 문장을 확인하기 때문이다 |
| 문서만 고친다 (규칙이 바뀐다) | [api.md](api.md)의 계약, 검증 기준, 불변식, topic의 책임 범위처럼 정본 문서의 규칙을 바꾸면 코드를 고치지 않아도 기본 경로를 따른다 |

## 화면 변경은 PoC를 먼저 보인다

뷰어의 모양이나 조작을 바꾸는 변경은 크기와 무관하게, `main`에 넣기 전에 PoC를 소유자에게 보인다. 여백 몇 px, 문구 한 줄, 아이콘 하나도 해당한다. 화면은 글로 설명해서는 판단할 수 없고, 한 대역에서 맞춘 크기와 정렬이 다른 대역에서 어긋나는 일이 잦기 때문이다.

- **PoC는 실제로 렌더한 화면이다.** 바꾸기 전과 후를 같은 배율로 나란히 놓고, 달라진 곳이 작으면 확대 컷을 붙인다. 글 설명과 도식은 PoC가 아니다.
- **네 기기군에서 보인다.** 아래 표의 화면 크기를 쓴다. 변경이 닿지 않는 대역도 달라지지 않았음을 같은 표로 확인한다.
- **고를 것이 있으면 후보마다 화면을 만든다.** 추천안을 첫째에 두고 근거를 한 줄 적는다.
- **크기와 정렬은 잰 값으로 보인다.** 간격 토큰, 같은 줄에 놓인 것들의 잉크 중심, 누름 영역, 넘침과 잘림을 [viewer.md](viewer.md) §컴포넌트 규격에 대어 잰다. 눈으로 본 인상은 근거가 아니다.
- **에뮬레이션은 실기기 증거가 아니다.** 폭과 포인터를 바꾼 브라우저 화면과 실제 터치 기기에서 본 것을 구별해 적는다.
- **PoC 이미지는 저장소에 넣지 않는다.** PR 본문에는 어느 기기군에서 무엇을 보였고 소유자가 무엇을 골랐는지 적는다. PoC 서버는 `127.0.0.1`에만 묶고, 확인이 끝나면 내린다.

| 기기군 | 화면 크기(CSS px) | 포인터 |
| --- | --- | --- |
| 데스크톱 | 1440×900 | 마우스 |
| 휴대폰 | 390×844, 320×720 | 터치 |
| 태블릿 | 768×1024, 1024×768 | 터치 |
| 폴더블 | 바깥 344×882, 안쪽 673×841·841×673 | 터치 |

소유자가 PoC를 본 뒤에 머지한다. 해 보기 전에는 정할 수 없어 만든 PoC 코드는 §경로가 달라지는 경우의 탐색 규칙을 따르고, 그대로 머지하지 않는다.

## 문서 동기화

시스템의 현재 상태를 바꾼 변경은 해당 Handbook topic을 같은 PR에서 고친다. 무엇을 고칠지는 [index.md](index.md)의 "read or update when" 열이 알려 준다. 경로의 책임이 바뀌었으면 [index.md](index.md) §파일 지도의 행도 함께 고친다.

> **핵심**
>
> topic은 **지금의 상태와 규칙을 현재형으로** 쓴다. 날짜, 옮기기 전후의 수치, PR마다의 진행 기록, 모듈별 줄 수는 topic에 넣지 않는다. 그런 기록이 필요하면 성격에 맞는 곳에 둔다.
>
> - 이번 변경의 범위와 시공 순서: 설계 문서와 계획(`docs/superpowers/specs/`, `docs/superpowers/plans/`)
> - 이번 변경의 측정값·차등 비교 결과: PR 설명
> - 사용자에게 보이는 변경: [CHANGELOG.md](../../CHANGELOG.md)
> - 되돌리기 어려운 결정과 그 이유: [`docs/adr/`](../adr/index.md)의 결정 기록(§결정 기록)
> - 그 밖의 경위: git 이력

결함을 막는 현재 규칙은 실패 조건과 이유로 설명한다(예: "핀 쓰기는 잠금 아래에서 한다. 동시 요청이 서로의 변경을 덮어쓰지 않게 하기 위해서다"). 사건의 경위와 수치는 PR·커밋 기록에 둔다. [`tests/architecture/test_handbook_refs.py`](../../tests/architecture/test_handbook_refs.py)는 topic 산문의 ISO 날짜, 깨진 `§절 제목` 참조와 상대 링크, 코드에 없는 이름을 잡는다. 다른 프로그램의 이름을 새로 인용하면 그 파일의 `FOREIGN`에 더한다.

## 결정 기록

되돌리기 어렵거나 대안과 trade-off가 있던 결정은 [`docs/adr/`](../adr/index.md)에 번호 기록(ADR)으로 남긴다. 에이전트 계약·보안 경계·저장 형식의 변경, 외부 의존성 추가, [architecture.md](architecture.md)의 채택 설계 축에서 벗어나는 선택, 멈춤 신호에 걸려 설계 판단을 받은 경우가 해당한다. 명백하고 되돌리기 쉬운 작은 결정에는 쓰지 않으며, 애매하면 쓰는 쪽을 고른다. ADR의 필요 여부와 내용은 소유자와 함께 정하고 에이전트가 임의로 채우지 않는다.

- **번호와 이름.** `docs/adr/NNNN-<kebab-case-제목>.md`로 쓰고, 번호는 기존 번호 기록 중 가장 큰 번호의 다음이다. 본문은 맥락·결정·Trade-off·대안·결과로 쓴다.
- **상태.** 새 ADR은 `제안`으로 시작한다. 리뷰 지적을 반영할 수 있게 하기 위해서다. 결정이 확정되어 머지할 때 `승인됨`으로 올린다.
- **동결.** `승인됨`이거나 `main`에 이미 있는 ADR은 고치지 않는다. 오타·용어·링크 정리도 마찬가지이며, 저장소 전체 일괄 수정에서도 번호 ADR은 뺀다. 허용되는 수정은 `제안 → 승인됨` 전이와, 후속 ADR이 전체를 대체했을 때 `상태` 행을 `슈퍼시드됨 — ADR-NNNN`으로 바꾸는 한 줄뿐이다. 과거 기록이 바뀌면 결정의 경위를 다시 읽을 수 없기 때문이다. 고치기 전 `git diff --name-status main...HEAD -- ':(glob)docs/adr/[0-9][0-9][0-9][0-9]-*.md'`에서 `A`가 아닌 줄이 있으면 동결 대상을 건드린 것이다.
- **결정 바꾸기.** 기존 결정을 바꾸려면 새 ADR을 쓰고, 헤더에 `슈퍼시드`(전체), `부분 대체`(일부 조항), `명료화`(해석 확정), `과거 운영 조항 대체` 중 맞는 행으로 대상과 범위를 적는다. 대체 관계는 새 ADR의 헤더만 소유하며 과거 ADR에 후속 결정 문장을 덧붙이지 않는다.
- **같은 변경에서 함께 고칠 것.** 결정의 현재 결론·핵심 이유·감수한 비용·제약을 해당 Handbook topic 본문에 풀어 쓰고, 그 문단에 ADR 파일과 결정 절 또는 조항 범위를 짧게 인용한다. 인용을 지워도 본문만으로 규칙이 완결되어야 한다. [`docs/adr/index.md`](../adr/index.md)의 행도 원문에 맞춰 더하거나 고친다. 승인은 목표를 확정할 뿐 구현 완료의 증거가 아니므로, 구현 전에는 Handbook에 현재 실재와 채택한 목표를 나눠 적는다.

일상 작업은 Handbook과 코드에서 현재 규칙을 읽고 끝낸다. ADR은 결정을 바꾸거나 출처·경위를 확인할 때 index에서 찾아 필요한 기록만 읽는다.

## PR과 기여 조건

- 변경은 작게 유지하고, 동작이 바뀌면 테스트를 더하거나 고친다.
- PR 템플릿의 체크 항목을 채운다. 테스트 통과, 에이전트 계약 불변(또는 이슈에서 먼저 논의), CLA 동의다.
- 기여는 [CLA.md](../../CLA.md) 조건에서만 받는다. 커밋마다 `git commit -s`로 서명하고, CLA 동의 줄을 덧붙인다. 정확한 문구는 [CONTRIBUTING.md](../../CONTRIBUTING.md)에 있다.
- 코드·주석·docstring·테스트 이름·커밋 메시지·CLI 도움말·로그는 영어로 쓴다. Handbook과 [README.ko.md](../../README.ko.md)는 한국어, [README.md](../../README.md)와 에이전트 스킬([SKILL.md](../../skills/limn/SKILL.md)와 `references/`)은 영어다. 스킬은 영어 한 벌만 두고, `pins.md`가 찍는 한국어 표시는 그대로 인용한다.

## 사용 안내서 게시

저장소의 Pages 설정에서 게시 소스를 **GitHub Actions**로 둔다. `main`에 푸시하면 [Publish user guide](../../.github/workflows/pages.yml)가 [검증 절차](verification.md#사용-안내서-html-빌드)와 같은 명령으로 두 언어를 빌드한다. 빌드가 성공하면 `build/docs`만 GitHub Pages에 올린다. 소개 페이지와 안내서를 함께 싣는 [영어판](https://dartworklabs.github.io/limn/)과 [한국어판](https://dartworklabs.github.io/limn/ko/)을 다시 게시하려면 Actions에서 이 워크플로를 골라 `main`으로 실행한다.

PR에서는 안내서 빌드와 검증만 실행한다. 빌드 스크립트가 게시 권한을 쓸 수 없도록 `github-pages` 환경의 배포 작업에만 `pages: write`와 `id-token: write`를 준다. 이 작업은 저장소를 체크아웃하지 않고 같은 실행에서 만든 안내서만 게시한다.

## 릴리스

버전의 정본은 [`src/limn/__init__.py`](../../src/limn/__init__.py)의 `__version__`이다. `pyproject.toml`은 hatch로 이 값을 읽는다.

### 버전 번호

번호는 `X.Y.Z`이고, 올릴 자리는 쓰는 사람과 에이전트에게 닿는 영향으로 정한다. 한 판에 여러 변경이 섞이면 가장 왼쪽 자리를 따르고, 올린 자리의 오른쪽은 0으로 되돌린다.

| 자리 | 올리는 때 | 예 |
| --- | --- | --- |
| `X` | 쓰던 사람이나 에이전트가 손을 대야 한다. 호환이 깨진다 | HTTP API의 경로·필드·상태 이름이나 `pins.md` 형식을 바꾸거나 뺌, 명령·옵션·설정 키를 뺌, 옛 상태 폴더를 읽지 못함 |
| `Y` | 쓰는 방식이 달라질 만큼 큰 기능이 생기거나 화면 구성·기본 동작이 크게 달라진다. 쓰던 것은 그대로 된다 | 새로운 일을 맡는 화면이나 명령 묶음, 화면 배치 개편, 기본 동작 변경 |
| `Z` | 있던 것을 바로잡거나 작은 것을 더한다 | 버그·보안 수정, 성능 개선, 문서와 스킬의 문장 수정, 새 옵션이나 API 필드 몇 개 |

- `X`가 0인 동안에도 같은 기준을 쓴다. 호환을 깨는 첫 판이 `1.0.0`이다. 계약을 바꾸는 변경은 번호와 별개로 먼저 설계 승인을 받는다([architecture.md](architecture.md) §멈춤 신호).
- `Y`와 `Z` 사이가 애매하면 `Z`를 올린다. 새로 할 수 있는 일은 번호가 아니라 CHANGELOG가 알린다.
- 이 기준은 `0.4.100` 다음 판부터 매기는 번호에 쓴다. 그 이전 번호는 끝자리만 올린 것이라 변경의 크기를 말하지 않는다.
- 각 자리는 십진수 한 자리가 아니라 정수다. `0.4.99` 다음은 `0.4.100`이고, 업데이트는 자리마다 숫자로 비교한다.
- 사용자에게 닿지 않는 변경(테스트·CI·내부 구조)만으로는 판을 내지 않는다.

### 판 내기

1. `__version__`을 올리고 [CHANGELOG.md](../../CHANGELOG.md)에 날짜와 변경 요약을 적는다. 에이전트 계약이 바뀌지 않았다면 그 사실도 적는다. 같은 커밋에서 [README.md](../../README.md)·[README.ko.md](../../README.ko.md)·[serving.md](../../skills/limn/references/serving.md)의 설치 명령 태그(`dartworklabs/limn@vX.Y.Z`)도 새 버전으로 올린다. 사람과 에이전트가 이 명령으로 설치하므로, 남은 태그는 옛 릴리스를 계속 설치시킨다. [`test_install_tag.py`](../../tests/architecture/test_install_tag.py)가 `__version__`과 다른 설치 태그를 거부한다. 태그를 올리면 `serving.md`의 글이 달라지므로, 새 SHA-256을 [`skill_editions.txt`](../../src/limn/administration/skill_editions.txt)에 더하고 있던 줄은 지우지 않는다. 다음 판이 이 목록으로 설치된 스킬을 알아본다([instances.md](instances.md) §설치한 스킬은 서버를 따라간다). [`test_skill_refresh.py`](../../src/limn/administration/tests/test_skill_refresh.py)가 빠진 글을 거부한다.
2. 같은 트리의 [PR 검사 결과를 재사용](verification.md#같은-머지-트리의-검사-결과-재사용)할 때도 머지 커밋의 설치 검사와 전체 워크플로의 성공을 확인한다. 태그 푸시에서는 CI가 돌지 않으므로, 릴리스할 머지 커밋의 `main` 푸시 CI가 끝나고 성공했는지 확인한 뒤 **검사한 SHA에** 태그를 단다. 해당 실행이 없거나 진행 중이거나 실패했으면 멈춘다. 조회 오류도 마찬가지다. 아래 함수는 태그를 달 때와 Release를 게시할 때 같은 셸에서 쓴다. [검증 절차](verification.md)

   ```bash
   main_ci_passed() {
     local result
     result=$(gh run list --repo dartworklabs/limn --workflow ci.yml --branch main \
       --event push --commit "$1" --limit 1 --json headSha,status,conclusion \
       --jq '.[0] | [.headSha, .status, .conclusion] | join(" ")') || return 1
     test "$result" = "$1 completed success"
   }

   tag=vX.Y.Z
   release_sha=$(git rev-parse --verify '<머지 커밋 SHA>^{commit}') &&
     main_ci_passed "$release_sha" &&
     git tag -a "$tag" "$release_sha" -m "$tag" &&
     git push origin "refs/tags/$tag"
   ```

3. GitHub Release를 게시하기 직전에 원격 태그가 가리키는 커밋을 확인하고 그 SHA의 CI 결과를 다시 조회한다. 제목은 `vX.Y.Z — <이 판을 한 줄로 요약한 영어>`이고, 본문은 CHANGELOG의 그 판 절 그대로다. README의 최신 릴리스 배지와 Releases 페이지의 Latest가 이것을 읽으므로, 빠뜨리면 공개 페이지가 옛 판을 최신으로 보인다.

   ```bash
   (
     set -e -o pipefail
     git fetch origin "refs/tags/$tag:refs/tags/$tag"
     tag_sha=$(git rev-parse --verify "refs/tags/$tag^{commit}")
     test "$tag_sha" = "$release_sha"
     notes=$(mktemp)
     trap 'rm -f "$notes"' EXIT
     git show "$tag_sha:CHANGELOG.md" |
       awk -v h="## ${tag#v} " 'index($0,h)==1{f=1;next} /^## /{f=0} f' > "$notes"
     test -s "$notes"
     main_ci_passed "$tag_sha"
     gh release create "$tag" --repo dartworklabs/limn --verify-tag --title "$tag — <한 줄 요약>" --notes-file "$notes"
   )
   ```

   머리줄이 맞지 않으면 awk는 오류 없이 빈 파일을 만든다. `test -s`가 빈 본문의 Release를 막는다. 더 새 판이 이미 있는데 옛 판의 Release를 낼 때는 `--latest=false`를 붙인다. 그래야 Latest가 옛 판으로 옮겨 가지 않는다.

4. 비공개 보안 공지(GitHub Security Advisory)로 받은 결함을 이 판이 고쳤다면, Release를 만든 직후 그 공지 초안에 고친 판(`patched_versions`)과 영향 범위(`vulnerable_version_range`), 고친 방법을 채운다. 공개와 CVE 요청은 바깥으로 나가는 일이라 소유자가 정한다([SECURITY.md](../../SECURITY.md) §Reporting a vulnerability). 초안을 그대로 두면 이미 고친 결함이 고쳐지지 않은 것으로 남고, 옛 판을 쓰는 사람은 올려야 하는지 알 수 없다.
5. 자동 업데이트를 켠 계정은 GitHub Latest Release 게시 뒤 다음 유휴 검사에서 새 버전을 적용한다. 태그만 올린 상태에서는 자동 적용하지 않는다. 수동으로 관리하는 각 머신의 운영자는 `limn update`로 최신 태그를 설치하고 실행 중인 인스턴스를 재시작한다. `--dry-run`으로 계획을 먼저 볼 수 있다. 상세는 [instances.md](instances.md)다.

> **참고**
>
> 배포 상태의 정본은 머신마다 `uv tool`로 설치된 패키지 버전이다. 설치된 판은 `limn version`으로, 인스턴스가 실제로 돌리는 판은 `GET /api/version`(프로세스가 시작할 때 올린 코드의 버전)으로 확인한다. 둘이 다르면 그 인스턴스는 재시작하지 않았다.
