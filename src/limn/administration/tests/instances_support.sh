#!/usr/bin/env bash
# What the three parts of the instance manager's tests share, for `source`: fakes of systemctl, tailscale, ss, uv and
# curl, so the real host is never touched, the folders of one part, and the count of its checks. Each part ends with `finish`.
#
# Why stubs: most of what this CLI does is side effects (enabling units, opening tailnet ports,
# installing packages). tailscale serve config is machine-wide shared state, so calling the real one
# would affect other services on the host. All paths are redirected into a temp dir via LIMN_*/HOME/XDG_*.
#
# The parts read what is set here, which shellcheck does not see in this file alone.
# shellcheck disable=SC2034
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT

pass=0 fail=0
ok() {
    printf '  \033[32m✓\033[0m %s\n' "$1"
    pass=$((pass + 1))
}
no() {
    printf '  \033[31m✗\033[0m %s\n' "$1"
    fail=$((fail + 1))
}
chk() { if eval "$2"; then ok "$1"; else no "$1  [$2]"; fi; }
# has <grep arguments> — the reader of `command | has PATTERN`, which reads all of its input. `grep -q` stops at the first
# match and closes the pipe: a writer with more to write (`help` is sed's 4K block and then some) dies of SIGPIPE and
# pipefail fails the check, on a busy machine only, where grep gets there first.
has() { grep "$@" > /dev/null; }

# The real interpreter (resolved before HOME is redirected — some python3 shims depend on HOME). limn needs
# Python >= 3.10, and macOS's /usr/bin/python3 is 3.9, so the first python3 is not enough: LIMN_TEST_PYTHON, then
# python3 / python3.1x on PATH, then this checkout's .venv (uv sync).
py_ok() { "$1" -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 10) else 1)' > /dev/null 2>&1; }
PY=""
for c in "${LIMN_TEST_PYTHON:-}" python3 python3.14 python3.13 python3.12 python3.11 python3.10 "$ROOT/.venv/bin/python"; do
    [[ -n "$c" ]] || continue
    c=$(command -v "$c" 2> /dev/null) || continue
    py_ok "$c" || continue
    PY=$("$c" -c "import sys; print(sys.executable)") && break
done
if [[ -z "$PY" ]]; then
    printf '  · no Python >= 3.10 found (set LIMN_TEST_PYTHON, or uv sync) — skipping (runs fine in CI)\n'
    printf '\n  0 passed, 0 failed\n'
    exit 0
fi
# ends_in <seconds> <command...> — the command's exit status, or 124 (and it is killed) when it has not ended by then. macOS
# has no timeout command.
ends_in() {
    "$PY" -c 'import subprocess, sys
try:
    sys.exit(subprocess.run(sys.argv[2:], timeout=float(sys.argv[1])).returncode)
except subprocess.TimeoutExpired:
    sys.exit(124)' "$@"
}
# mode_of <file> — octal permission bits on GNU (Linux) and BSD (macOS) stat alike.
mode_of() { stat -c %a "$1" 2> /dev/null || stat -f %Lp "$1"; }

# ── stubs ─────────────────────────────────────────────────────────────────────
mkdir -p "$T/bin"
# systemctl: logs each call. is-active reports inactive unless the unit is in STUB_ACTIVE (or is "failed" because it was
# in STUB_DIES_ON_RESTART when restarted); restart fails for the units in STUB_RESTART_FAIL. The unit is the last argument.
# With STUB_TAKEN_AT_START set, start finds the sockets of that file on the machine: another server got there first. With
# STUB_DISABLE_FAILS set, disable fails, as it does also when no unit file is installed. With STUB_STOPS set, a unit that is told
# to stop is inactive from then on. STUB_STATE_NAME is the state of the units in STUB_ACTIVE when it is not active, and
# STUB_ENABLED names the units that start at login.
mkdir -p "$T/stub-state"
cat > "$T/bin/systemctl" << 'STUB'
#!/usr/bin/env bash
echo "systemctl $*" >> "$STUB_LOG"
for u; do :; done
case " $* " in
    *" is-active "*)
        [[ -e "$STUB_STATE/dead.$u" ]] && { echo failed; exit 3; }
        [[ -e "$STUB_STATE/stopped.$u" ]] && { echo inactive; exit 3; }
        for x in $STUB_ACTIVE; do [[ "$x" == "$u" ]] && { echo "${STUB_STATE_NAME:-active}"; exit 0; }; done
        echo inactive
        exit 3
        ;;
    *" is-enabled "*)
        for x in ${STUB_ENABLED:-}; do [[ "$x" == "$u" ]] && { echo enabled; exit 0; }; done
        echo disabled
        exit 1
        ;;
    *" stop "*) [[ -z "${STUB_STOPS:-}" ]] || : > "$STUB_STATE/stopped.$u" ;;
    *" restart "*)
        for x in $STUB_RESTART_FAIL; do [[ "$x" == "$u" ]] && exit 1; done
        for x in $STUB_DIES_ON_RESTART; do [[ "$x" == "$u" ]] && : > "$STUB_STATE/dead.$u"; done
        ;;
    *" start "*) [[ -z "${STUB_TAKEN_AT_START:-}" ]] || cp "$STUB_TAKEN_AT_START" "$LIMN_PROC_NET/tcp" ;;
    *" disable "*) [[ -z "${STUB_DISABLE_FAILS:-}" ]] || exit 1 ;;
esac
exit 0
STUB
# ss: reports LISTEN only for ports listed in STUB_LISTEN.
cat > "$T/bin/ss" << 'STUB'
#!/usr/bin/env bash
a="$*"
p=${a##*:}
for x in $STUB_LISTEN; do [[ "$x" == "$p" ]] && echo "LISTEN 0 5 100.64.0.1:$p 0.0.0.0:*"; done
exit 0
STUB
# tailscale: keeps serve config in STUB_SERVE (JSON), and logs calls that change it. With STUB_TS_DOWN set, status fails
# as it does before tailscaled is up; with STUB_TS_HANG set, it never answers (a tailscaled stuck at boot), or, with
# STUB_TS_HANG=status, it answers everything but that. With STUB_TS_DENIED set, it refuses changes as it does to an account
# that is neither root nor the operator, and with STUB_TS_FAILS set, for the reason given there. STUB_TS_WARNS is what it
# says while a change works. STUB_TS_STATE is its state when it is not connected. With STUB_TS_NO_CERTS set, HTTPS
# certificates are off for the tailnet: it says how to turn them on and ends without a change, as if it had worked. Or, when
# that is the file with limn's output, it goes on once its words are there, as if somebody had followed them. Asked to take down
# an entry with more than one path, which is what limn-tailnet makes, it asks whether to, waits for the answer, and without a yes
# ends as if it had worked; so it does with STUB_TS_KEEPS set. STUB_TS_SAYS is its whole answer about what is served, or, with
# STUB_TS_KEEPS set, its answer once it was asked to take an entry down.
cat > "$T/bin/tailscale" << 'STUB'
#!/usr/bin/env bash
echo "tailscale $*" >> "$STUB_LOG"
if [[ "$*" == "serve --bg "* && -n "${STUB_TS_NO_CERTS:-}" ]]; then
    printf '\nServe is not enabled on your tailnet.\nTo enable, visit:\n\n         https://login.tailscale.com/f/serve?node=nTEST\n\n'
    [[ -f "$STUB_TS_NO_CERTS" ]] || exit 0
    for _ in {1..100}; do grep -q login.tailscale.com "$STUB_TS_NO_CERTS" && break; sleep 0.1; done
    grep -q login.tailscale.com "$STUB_TS_NO_CERTS" || exit 1
fi
if [[ "$*" == "serve --"* ]]; then
    if [[ -n "${STUB_TS_DENIED:-}" ]]; then
        printf '%s\n' "sending serve config: Access denied: serve config denied" "" "Use 'sudo tailscale $*'." \
            "To not require root, use 'sudo tailscale set --operator=\$USER' once." >&2
        exit 1
    fi
    [[ -z "${STUB_TS_FAILS:-}" ]] || { echo "$STUB_TS_FAILS" >&2; exit 1; }
    [[ -z "${STUB_TS_WARNS:-}" ]] || echo "$STUB_TS_WARNS" >&2
fi
case "$*" in
    "status --json")
        [[ -n "${STUB_TS_HANG:-}" ]] && exec sleep 60
        [[ -n "${STUB_TS_DOWN:-}" ]] && exit 1
        [[ -n "${STUB_TS_STATE:-}${STUB_TS_NO_CERTS:-}" ]] && certs=null || certs='["box.tail0000.ts.net"]'
        echo '{"BackendState":"'"${STUB_TS_STATE:-Running}"'","Self":{"DNSName":"box.tail0000.ts.net."},"CertDomains":'"$certs"'}'
        ;;
    "serve status --json")
        [[ "${STUB_TS_HANG:-status}" == status ]] || exec sleep 60
        if [[ -n "${STUB_TS_SAYS+set}" ]] && { [[ -z "${STUB_TS_KEEPS:-}" ]] || grep -q 'serve --https=.* off' "$STUB_LOG"; }; then printf '%s' "$STUB_TS_SAYS"; else cat "$STUB_SERVE"; fi
        ;;
    serve\ --bg\ --https=*)
        a=${3#--https=}; "$PY" -c 'import json,sys
d=json.load(open(sys.argv[1])); d.setdefault("TCP",{})[sys.argv[2]]={"HTTPS":True}
d.setdefault("Web",{})["box.tail0000.ts.net:"+sys.argv[2]]={"Handlers":{"/":{"Proxy":sys.argv[3]}}}
json.dump(d,open(sys.argv[1],"w"))' "$STUB_SERVE" "$a" "$4"
        echo "Serve started and running in the background."
        ;;
    serve\ --https=*\ off)
        a=${2#--https=}
        [[ -z "${STUB_TS_KEEPS:-}" ]] || exit 0
        if "$PY" -c 'import json,sys
site=json.load(open(sys.argv[1])).get("Web",{}).get("box.tail0000.ts.net:"+sys.argv[2]) or {}
sys.exit(len(site.get("Handlers",{})) < 2)' "$STUB_SERVE" "$a"; then
            printf 'Are you sure you want to delete 2 handlers under port %s? [y/n] ' "$a"
            asked=$SECONDS answer=""
            read -r -t 6 answer
            ((SECONDS - asked < 4)) || echo "tailscale waited for an answer" >> "$STUB_LOG"
            [[ "$answer" == y ]] || exit 0
        fi
        "$PY" -c 'import json,sys
d=json.load(open(sys.argv[1])); d.get("TCP",{}).pop(sys.argv[2],None)
d.get("Web",{}).pop("box.tail0000.ts.net:"+sys.argv[2],None); json.dump(d,open(sys.argv[1],"w"))' "$STUB_SERVE" "$a" ;;
    *funnel*) echo "funnel was called" >&2; exit 99 ;;
esac
STUB
# sudo: logs the call, then runs the command. Anything but `sudo -n <helper>` fails, and so does every call with
# STUB_SUDO_DENIED set (an account the sudoers rule does not name).
cat > "$T/bin/sudo" << 'STUB'
#!/usr/bin/env bash
echo "sudo $*" >> "$STUB_LOG"
[[ "$1" == -n && "$2" == "$LIMN_TAILNET_HELPER" && -z "${STUB_SUDO_DENIED:-}" ]] || { echo "sudo: a password is required" >&2; exit 1; }
shift
exec "$@"
STUB
# limn-tailnet: the change it makes, with the account it makes it for, or a refusal for the reason in STUB_HELPER_DENIED.
# When it refuses is tested in test_tailnet_helper_service.py. Not installed until its own section.
cat > "$T/limn-tailnet.stub" << 'STUB'
#!/usr/bin/env bash
[[ -z "${STUB_HELPER_DENIED:-}" ]] || { echo "limn-tailnet: $STUB_HELPER_DENIED" >&2; exit 1; }
"$PY" -c 'import json, sys
what, port, local, uid, path = sys.argv[1:]
d = json.load(open(path))
if what == "on":
    d["TCP"][port] = {"HTTPS": True}
    d["Web"]["box.tail0000.ts.net:" + port] = {"Handlers": {
        "/": {"Proxy": "http://127.0.0.1:" + local}, "/.limn-tailnet-uid": {"Text": uid}}}
else:
    del d["TCP"][port], d["Web"]["box.tail0000.ts.net:" + port]
json.dump(d, open(path, "w"))' "$@" "$(id -u)" "$STUB_SERVE"
STUB
chmod +x "$T/bin/"*

# limn: the real CLI from this checkout (python -m limn), so cli.py's env hand-off is exercised too.
cat > "$T/bin/limn" << STUB
#!/usr/bin/env bash
PYTHONPATH="$ROOT/src\${PYTHONPATH:+:\$PYTHONPATH}" exec "$PY" -m limn "\$@"
STUB
# uv: records the call; a later `limn version` reports the version in STUB_NEW_VERSION.
cat > "$T/bin/uv" << 'STUB'
#!/usr/bin/env bash
echo "uv $*" >> "$STUB_LOG"
exit "${STUB_UV_RC:-0}"
STUB
chmod +x "$T/bin/"*
PV="$T/bin/limn"
# curl for the readiness checks of `update` only (the update tests put it first on PATH): it answers with the code in
# STUB_HTTP_<port> for the port of the URL (its last argument), 000 when there is none - what curl prints when nothing listens.
# Asked for its version, a server that answers 200 says STUB_RUNS_<port>, or without that the version of limn itself.
mkdir -p "$T/curlstub"
cat > "$T/curlstub/curl" << 'STUB'
#!/usr/bin/env bash
for u; do :; done
p=${u#http://127.0.0.1:}
p=${p%%/*}
v=STUB_HTTP_$p
c=${!v}
c=${c:-000}
if [[ "$u" == */api/version && "$c" == 200 ]]; then
    v=STUB_RUNS_$p
    printf '{"name": "limn", "version": "%s"}' "${!v-$LIMN_VERSION}"
    exit 0
fi
printf '%s' "$c"
[[ "$c" == 000 ]] && exit 7
exit 0
STUB
chmod +x "$T/curlstub/curl"

export PATH="$T/bin:$PATH" PY STUB_LOG="$T/calls" STUB_SERVE="$T/serve.json" STUB_LISTEN=""
export HOME="$T/home" XDG_CONFIG_HOME="$T/home/.config" XDG_DATA_HOME="$T/home/.local/share"
export LIMN_DATA_ROOT="$T/data" LIMN_CONFIG_DIR="$T/config" LIMN_SOURCE_DIR="$T/src"
export LIMN_TAILNET_HELPER="$T/sbin/limn-tailnet"
export LIMN_USER_UNIT_DIR="$T/user-units" LIMN_LEDGER="$T/served/reserved-ports.txt"
export LIMN_TS_MIN=18005 LIMN_TS_MAX=18012 XDG_RUNTIME_DIR="$T/run"
export LIMN_WAIT=1 # doc add/remove --restart wait for HTTP 200; there is no server, so keep the loop short
export LIMN_UV="$T/bin/uv" LIMN_REPO="git+ssh://git@example.invalid/limn" LIMN_UNIT_PATH="/opt/tex/bin:/usr/bin:/bin"
# The socket tables of own_listener and loopback_taken, empty: a server on the host is not on a port of these made-up instances.
export LIMN_PROC_NET="$T/proc-net"
mkdir -p "$T/run" "$T/served" "$HOME" "$LIMN_PROC_NET"
: > "$LIMN_PROC_NET/tcp"
: > "$LIMN_PROC_NET/tcp6"
# The port ledger already lists a unit advertising local 18105 → the 18005↔18105 pair is unusable.
printf '# generated\n18105 other-serve.service\n' > "$LIMN_LEDGER"
cp "$LIMN_LEDGER" "$T/ledger.orig"
# 18006 is already served by tailscale → the 18006↔18106 pair is unusable too.
echo '{"TCP":{"18006":{"HTTPS":true}},"Web":{"box.tail0000.ts.net:18006":{"Handlers":{"/":{"Proxy":"http://127.0.0.1:9999"}}}}}' > "$STUB_SERVE"
# Someone is LISTENing on 18107 → 18007↔18107 is unusable. The first free pair is 18008↔18108.
export STUB_LISTEN="18107"
export STUB_STATE="$T/stub-state" STUB_ACTIVE="" STUB_RESTART_FAIL="" STUB_DIES_ON_RESTART=""

ms="$T/ms/paper-x/manuscript"
mkdir -p "$ms"
printf '%s\n' '\newcommand{\pct}{\%} \documentclass{article}' '\begin{document}x\end{document}' > "$ms/main.tex"
printf '%% \\documentclass{article} (comment)\n' > "$ms/notes.tex"
printf '%20000s\\documentclass{article}\n' '' > "$ms/late.tex"

# v01_config — the config of an instance v01, as limn v0.1 wrote it.
v01_config() {
    mkdir -p "$T/config" "$T/data/v01"
    cat > "$T/config/v01.env" << EOF
# limn@v01 — a config as v0.1 wrote it
LABEL="Paper V"
MANUSCRIPT=$ms
MAIN=main.tex
PORT=19130
TS_PORT=19030
STATE_DIR=$T/data/v01
GIT_PULL=1
EXTRA_ARGS=--no-build
EOF
}

# finish — print how many checks of this part passed and failed; its status says whether all did. A part calls it last.
finish() {
    printf '\n  %d passed, %d failed\n' "$pass" "$fail"
    [[ $fail -eq 0 ]]
}
