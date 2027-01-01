#!/usr/bin/env bash
# Sourced by instances.sh after its shared environment and operations are defined.

# update — reinstalls the installed limn via uv tool and restarts instances that are running. Never
# touches state dirs. To roll back, reinstall the previous tag (limn update --ref v<previous version>).
# A running server is already loaded into memory, so it doesn't die during the install — it switches
# to the new version only on restart.
#
# Exit status (also in `limn update --help`, command_help_parse.py, and docs/handbook/instances.md §업데이트와 되돌리기):
#   0  nothing failed - including "already vX", --dry-run, --no-restart and no running instance
#   1  an error before any restart: bad arguments, a limn that uv tool did not install, another update is running, no remote tag,
#      an older version that cannot go on with the documents or pins here, a version whose server does not start (try_release),
#      the install failed, the installed limn does not run, the unit file could not be written
#   3  installed, but a restarted instance failed (restart failed, unit failed, not 200, a 200 of another program). Every instance
#      is tried first.
# A 401 from the readiness check is a warning, not a failure: see the text of `limn update --help`.
UPDATE_PARTIAL_RC=3

# "$PYTHON" -I -X utf8 -c "$WITHOUT_LOCKS" <command...> — runs the command without the lock files that this process has open (from
# update_journal_store.manual_update_lock). A lock lasts as long as any process has its file open, and a git that asked for a
# password may leave a daemon that keeps it for minutes (git credential-cache): the next update would be refused all that time.
WITHOUT_LOCKS='import os, sys
os.closerange(3, 256)
try:
    os.execvp(sys.argv[1], sys.argv[1:])
except OSError as e:
    print("limn: %s: %s" % (sys.argv[1], e.strerror), file=sys.stderr)
    sys.exit(127)'

# auto_ready <name> <MainPID> [version] — use the installed package, including during offline recovery.
# Verify this exact connection before reading readiness material. Other addresses can share the port.
auto_ready() {
    [[ ( $# == 2 || $# == 3 ) && "$2" =~ ^[1-9][0-9]{0,9}$ ]] || return 1
    need_name "$1"
    load "$1" && valid_port "$C_PORT" || return 1
    [[ -z "$C_MANUSCRIPT" || -d "$C_MANUSCRIPT" ]] || return 4 # it runs, and would not start again
    "$PYTHON" -I -X utf8 -c 'import sys
sys.path.insert(0, sys.argv[1])
from limn import __version__
from limn.administration.update_fleet_service import probe_main
from limn.platform.readiness import proof_for
version = sys.argv[5] if len(sys.argv) == 6 else __version__
sys.exit(probe_main(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), version, proof_for))' \
        "$_PKG_ROOT" "$1" "$2" "$C_PORT" "${@:3}"
}

# latest_tag — the highest v* tag on the remote. Prints nothing on failure. sort -V puts v1.0.0-rc1 after v1.0.0, but whatever
# follows a ~ before it, and no tag has a ~ in its name: one marks where a pre-release's version ends while the tags are sorted.
latest_tag() {
    local url=${REPO#git+}
    command -v git > /dev/null 2>&1 || return 0
    GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND="${GIT_SSH_COMMAND:-ssh -o BatchMode=yes}" \
        with_timeout 30 "$PYTHON" -I -X utf8 -c "$WITHOUT_LOCKS" git ls-remote --tags --refs "$url" 'v*' 2> /dev/null \
        | sed -E -e 's|.*refs/tags/||' -e 's/^(v[0-9.]*[0-9])(\.?[^0-9.])/\1~\2/' | sort -V | tail -1 | tr -d '~'
}
# running_version <name> — the version the server on the port of the loaded instance says it runs; nothing when none answers, when
# it refuses the question, or when what answers is no limn.
running_version() {
    local how tok url runs
    read -r how tok <<< "$(probe_auth "$1" "$C_PORT")"
    url="http://127.0.0.1:$C_PORT/api/version"
    if [[ "$how" == sent ]]; then
        runs=$(ask_local -H @- "$url" <<< "Authorization: Bearer $tok" || true)
    else
        runs=$(ask_local "$url" || true)
    fi
    sed -n 's/.*"version": *"\([0-9A-Za-z.+-]*\)".*/\1/p' <<< "$runs"
}
# tell_left_behind — a warning for each running instance whose server answers that it runs another version than the installed one:
# an update that was cut off before its restarts, or --no-restart, leaves it there. One that does not answer is not named.
tell_left_behind() {
    local n runs
    for n in $(instances); do
        [[ "$(sysu is-active "$(unit_of "$n")" 2> /dev/null)" == active ]] || continue
        load "$n" || continue
        runs=$(running_version "$n")
        [[ -z "$runs" || "$runs" == "$VERSION" ]] ||
            warn "$n still runs limn $runs — limn update --force restarts the running instances on $VERSION"
    done
}
# try_release <source> — installs the release apart and starts a server of it there (update_trial_service.py), before the installed
# one is touched. Fails, with the reason said, when it does not serve; one that cannot be set up apart is left to the installation.
try_release() {
    local rc=0
    say "trying the new version first, apart from the installed one"
    "$PYTHON" -I -X utf8 -c "$WITHOUT_LOCKS" "$PYTHON" -I -X utf8 -c 'import sys
sys.path.insert(0, sys.argv[1])
from limn.administration.update_trial_service import main
sys.exit(main(sys.argv[2:]))' "$_PKG_ROOT" "$UV" "$1" || rc=$?
    [[ $rc -lt 128 ]] || die "the trial was ended — nothing was installed"
    [[ $rc -ne 3 ]] # FAULTY there
}
cmd_update() {
    local ref="" from="" force=0 restart=1 dry=0
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --ref) (($# >= 2)) || die "$1 needs a value"; ref=$2; shift 2 ;;
            --from) (($# >= 2)) || die "$1 needs a value"; from=$2; shift 2 ;;
            --force) force=1; shift ;;
            --no-restart) restart=0; shift ;;
            --dry-run | -n) dry=1; shift ;;
            *) die "unknown argument: $1" ;;
        esac
    done
    [[ -z "$ref" || -z "$from" ]] || die "--ref and --from cannot be used together"
    # A package that uv tool did not install stays as it is, whatever uv installs beside it, and the servers go on with it.
    case "$_PKG_ROOT" in
        */site-packages | */dist-packages)
            [[ -f "$_PKG_ROOT/../../../uv-receipt.toml" ]] ||
                die "this limn was not installed with uv tool ($_PKG_ROOT), so update cannot replace it — update it the way it was installed, for example: $PYTHON -m pip install --upgrade '${from:-$REPO${ref:+@$ref}}'; then restart each instance: limn stop <name> && limn start <name>"
            ;;
    esac
    local spec
    if [[ -n "$from" ]]; then
        spec=$from
    else
        if [[ -z "$ref" ]]; then
            ref=$(latest_tag)
            [[ -n "$ref" ]] || die "could not read the remote tag($REPO) — specify with --ref <tag>"
        fi
        if [[ "$ref" == "v$VERSION" && "$force" == 0 ]]; then
            say "already $ref — not reinstalling (use --force to override)"
            tell_left_behind
            return 0
        fi
        spec="$REPO@$ref"
        # What an older release cannot do with the documents and pins of an instance is told before it is installed.
        local here=() each
        for each in $(instances); do
            load "$each" && here+=("$each" "$C_STATE_DIR" "$C_DOCS" "$C_MAIN" "$C_KIND")
        done
        if ! "$PYTHON" -I -X utf8 -c 'import sys
sys.path.insert(0, sys.argv[1])
from limn.administration.older_version_service import main
sys.exit(main(sys.argv[2:]))' "$_PKG_ROOT" "$ref" "$VERSION" "${here[@]+"${here[@]}"}"; then
            [[ "$force" == 1 || "$dry" == 1 ]] || die "nothing was installed — do what is said above first, or go back anyway with --force"
        fi
    fi
    local cmd=("$UV" tool install --force "$spec")
    local active=() looping=() n
    if [[ "$restart" == 1 ]]; then
        for n in $(instances); do
            case "$(sysu is-active "$(unit_of "$n")" 2> /dev/null)" in
                active) active+=("$n") ;;
                activating) looping+=("$n") ;; # its server ends and systemd starts it again, by itself on the new version
            esac
        done
    fi
    if [[ "$dry" == 1 ]]; then
        say "(dry-run) current version: $VERSION"
        say "(dry-run) install: ${cmd[*]}"
        if [[ ${#active[@]} -gt 0 ]]; then
            for n in "${active[@]}"; do say "(dry-run) restart: $(unit_of "$n")"; done
        else
            say "(dry-run) no instances to restart"
        fi
        say "(dry-run) rollback: limn update --ref v$VERSION"
        return 0
    fi
    if ! try_release "$spec"; then
        [[ "$force" == 1 ]] || die "nothing was installed — the servers go on with $VERSION (--force installs it all the same)"
    fi
    say "installing: ${cmd[*]}"
    # From here on the update goes through to its end without the terminal: a connection that drops (HUP), or an ssh that no longer
    # reads (PIPE), would leave the package half replaced or the servers on two versions.
    trap '' HUP PIPE
    "$PYTHON" -I -X utf8 -c 'import sys
sys.path.insert(0, sys.argv[1])
from limn.administration.update_leftovers_service import main
sys.exit(main(sys.argv[2:]))' "$_PKG_ROOT" "$UV" || true
    if ! "$PYTHON" -I -X utf8 -c "$WITHOUT_LOCKS" "${cmd[@]}"; then
        "$LIMN_BIN" version > /dev/null 2>&1 ||
            die "install failed, and the limn command does not run now — running servers go on; install again: uv tool uninstall dartwork-limn; ${cmd[*]}"
        die "install failed — staying on the current version($VERSION)"
    fi
    local now
    now=$("$LIMN_BIN" version 2> /dev/null || true)
    [[ -n "$now" ]] ||
        die "installed, but its limn command does not run, so no server was restarted — go back: $UV tool install --force $REPO@v$VERSION"
    say "limn $VERSION → ${now#limn } (rollback: limn update --ref v$VERSION)"
    # Installed under another Python version, the package is in another folder now. Asked from /, so that no folder named limn where
    # the command runs is imported instead.
    [[ -f "$UNIT_TEMPLATE" ]] || UNIT_TEMPLATE=$(cd / && "$PYTHON" -c 'import os, limn
print(os.path.join(os.path.dirname(limn.__file__), "administration", "systemd", "limn@.service"))' 2> /dev/null)
    # A version from before this layout has its template elsewhere: its unit is the one that is there, and the restarts go on.
    if [[ -f "$UNIT_TEMPLATE" ]]; then ensure_unit; else warn "the installed limn has no unit template here, so the unit file stays as it is"; fi
    for n in "${looping[@]+"${looping[@]}"}"; do
        warn "$n did not stay up before the update — see whether it does now: limn status $n"
    done
    [[ ${#active[@]} -gt 0 ]] || {
        say "no running instances"
        return 0
    }
    # Every instance is tried; the ones that did not come back are remembered and decide the exit status.
    local failed=() rc f runs list=""
    for n in "${active[@]}"; do
        if ! load "$n"; then
            warn "  $n: could not read the config — not restarted"
            failed+=("$n (config unreadable)")
            continue
        fi
        if ! sysu restart "$(unit_of "$n")"; then
            runs=$(running_version "$n")
            warn "restart failed: $(unit_of "$n")${runs:+ — it still runs limn $runs}"
            failed+=("$n (restart failed)")
            continue
        fi
        rc=0
        wait_ready "$n" "$C_PORT" || rc=$?
        # A home answers 401 to whoever does not say who they are. That it is this one, in this version, its unit proves.
        if [[ $rc -eq 3 ]] && is_home; then
            if auto_ready "$n" "$(sysu show -p MainPID --value "$(unit_of "$n")" 2> /dev/null)" "${now#limn }"; then
                say "  $n restarted → up"
            else
                warn "  $n: port $C_PORT is answered, but not by limn ${now#limn } — limn status $n"
                failed+=("$n (port answered by another)")
            fi
            continue
        fi
        # A 200 is an answer of whoever has the port. While the unit was down, that may have become another program.
        if [[ $rc -eq 0 ]]; then
            runs=$(running_version "$n")
            if [[ "$runs" != "${now#limn }" ]]; then
                warn "  $n: port $C_PORT is answered by ${runs:+limn }${runs:-another program}, not by limn ${now#limn } — limn status $n"
                failed+=("$n (port answered by another)")
                continue
            fi
        fi
        case $rc in
            0) say "  $n restarted → 200" ;;
            # 401: the server answered, so the restart worked; the check was refused (no usable token file, or a revoked
            # one) and waiting would not change that. Same as `limn start`: a warning, not a failure.
            3) warn "  $n restarted → 401: $(refused_hint "$n" "$READY_HOW")" ;;
            2)
                warn "  $n restarted but its unit failed — journalctl --user -u $(unit_of "$n") -n 50"
                failed+=("$n (unit failed)")
                ;;
            *)
                warn "  $n restarted but not responding — limn status $n"
                failed+=("$n (not responding)")
                ;;
        esac
    done
    [[ ${#failed[@]} -eq 0 ]] && return 0
    for f in "${failed[@]}"; do list+="${list:+, }$f"; done
    printf 'limn: update installed, but %d of %d running instance(s) did not come back: %s\n' \
        "${#failed[@]}" "${#active[@]}" "$list" >&2
    return "$UPDATE_PARTIAL_RC"
}
