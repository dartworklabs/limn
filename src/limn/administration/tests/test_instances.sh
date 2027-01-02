#!/usr/bin/env bash
# Tests for the Limn instance manager (`limn add|start|…`, src/limn/administration/instances.sh): runs its four parts at the
# same time, each in a temp dir of its own, then prints what they printed, in order, and how many checks passed in all. One part
# runs alone as `bash src/limn/administration/tests/test_instances_<part>.sh`.
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
parts="commands documents hosts homes"
said=$(mktemp -d)
trap 'rm -rf "$said"' EXIT

for part in $parts; do
    {
        bash "$here/test_instances_$part.sh" > "$said/$part" 2>&1
        echo $? > "$said/$part.status"
    } &
done
wait

status=0 passed=0 failed=0
for part in $parts; do
    printf '══ %s ══\n' "$part"
    cat "$said/$part"
    # A part that stopped before its end has no count, and fails the run whatever its status was. macOS's sed ends at a
    # byte that is no letter of the locale, and a check's name may hold one.
    count=$(LC_ALL=C sed -n 's/^  \([0-9]*\) passed, \([0-9]*\) failed$/\1 \2/p' "$said/$part" | tail -n 1)
    if [[ -n "$count" ]]; then
        passed=$((passed + ${count% *})) failed=$((failed + ${count#* }))
    else
        printf '\n  %s stopped before its end\n' "$part"
        status=1
    fi
    [[ "$(cat "$said/$part.status")" == 0 ]] || status=1
done
printf '\n  all parts: %d passed, %d failed\n' "$passed" "$failed"
exit "$status"
