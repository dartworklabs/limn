#!/usr/bin/env bash
# Tests for the Limn instance manager (`limn add|start|…`, src/limn/administration/instances.sh) — with fake
# systemctl/tailscale/ss/uv so the real host is never touched.
#
# Why stubs: most of what this CLI does is side effects (enabling units, opening tailnet ports,
# installing packages). tailscale serve config is machine-wide shared state, so calling the real one
# would affect other services on the host. All paths are redirected into a temp dir via LIMN_*/HOME/XDG_*.
#
# `chk` evals its check expression from a string, so shellcheck sees result variables as unused.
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
mkdir -p "$T/curlstub"
cat > "$T/curlstub/curl" << 'STUB'
#!/usr/bin/env bash
for u; do :; done
p=${u#http://127.0.0.1:}
p=${p%%/*}
v=STUB_HTTP_$p
c=${!v}
c=${c:-000}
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

echo "── 1. name validation ──"
for bad in Bad serve -x 'a/b' 'a b' ''; do
    chk "rejects: '$bad'" "! '$PV' add '$bad' --manuscript '$ms' --no-start >/dev/null 2>&1"
done
# In this locale [a-z] takes accented letters too, where the machine has it.
for args in "café --main main.tex" "ok1 --doc thèse=Text:main.tex"; do
    # shellcheck disable=SC2086 # the words of a command line
    chk "rejects a letter outside a-z in any locale: add $args" \
        "! LC_ALL=en_US.UTF-8 '$PV' add $args --manuscript '$ms' --no-start >/dev/null 2>&1 && [[ -z \$(ls '$T/src' 2>/dev/null) ]]"
done
chk "rejects a manuscript dir that doesn't exist" "! '$PV' add ok1 --manuscript '$T/none' --no-start >/dev/null 2>&1"
chk "rejects a main .tex that doesn't exist" "! '$PV' add ok1 --manuscript '$ms' --main nope.tex --no-start >/dev/null 2>&1"
chk "rejects a label containing \$ (so the config file can't become code)" "! '$PV' add ok1 --manuscript '$ms' --label 'a\$(id)' --no-start >/dev/null 2>&1"
chk "rejects an accent that isn't #rrggbb" "! '$PV' add ok1 --manuscript '$ms' --accent red --no-start >/dev/null 2>&1"
chk "rejects a --ui-lang other than ko|en" "! '$PV' add ok1 --manuscript '$ms' --ui-lang fr --no-start >/dev/null 2>&1"
for args in "--port abc" "--ts-port abc" "--port 80" "--ts-port 65536" "--port 048010" "--ts-port 18446744073709570000"; do
    # shellcheck disable=SC2086 # the words of a command line
    out=$("$PV" add ok1 --manuscript "$ms" $args --no-start 2>&1)
    rc=$?
    chk "rejects $args, says why, and nothing else" \
        "[[ $rc -eq 1 && \"\$out\" == 'limn: ${args% *} must be a port number from 1024 to 65535: ${args#* }' ]]"
done
chk "a rejected add leaves no config behind" "[[ ! -e '$T/src/ok1.env' && ! -e '$T/config/ok1.env' ]]"

echo "── 1b. an option at the end of the command without its value ──"
for args in "add ok1 --manuscript" "add ok1 --manuscript $ms --label" "add ok1 --manuscript $ms --port" \
    "add ok1 --manuscript $ms --doc" "update --ref" "update --from" "doc suggest --manuscript" "doc add ok1 --doc"; do
    # shellcheck disable=SC2086 # the words of a command line
    out=$(ends_in 20 "$PV" $args 2>&1)
    rc=$?
    want=2
    [[ "$args" != update* ]] || want=1 # its table of exit codes gives 1 for a wrong argument
    chk "limn ${args/"$ms"/<dir>} ends at once with $want and names the option" \
        "[[ $rc -eq $want ]] && grep -qx -- 'limn: ${args##* } needs a value' <<< \"\$out\""
done
chk "an option without its value leaves no config behind" "[[ ! -e '$T/src/ok1.env' && ! -e '$T/config/ok1.env' ]]"

echo "── 2. add: config, link, automatic port assignment ──"
out=$("$PV" add paper-a --manuscript "$ms" --label "Paper A" --accent '#1f77b4' --git-pull --no-start 2>&1)
rc=$?
chk "add --no-start succeeds" "[[ $rc -eq 0 ]]"
env_a="$T/src/paper-a.env"
chk "the source config is created in the source dir" "[[ -f '$env_a' ]]"
chk "the home config is a symlink pointing at the source" "[[ -L '$T/config/paper-a.env' && \$(readlink '$T/config/paper-a.env') == '$env_a' ]]"
chk "auto-detects the class after an escaped percent and ignores commented or late classes" "grep -qx 'MAIN=main.tex' '$env_a'"
chk "picks the first free pair (18008↔18108), avoiding the ledger/serve/LISTEN" "grep -qx 'TS_PORT=18008' '$env_a' && grep -qx 'PORT=18108' '$env_a'"
chk "wraps values containing whitespace in quotes" "grep -qx 'LABEL=\"Paper A\"' '$env_a'"
chk "wraps values containing # in quotes too" "grep -qx 'ACCENT=\"#1f77b4\"' '$env_a'"
chk "--git-pull → GIT_PULL=1" "grep -qx 'GIT_PULL=1' '$env_a'"
named=$(sed -nE '1s#.* (https://github.com/dartworklabs/limn/blob/main/)([^ ]+)$#\2#p' "$env_a")
missing=""
while IFS= read -r key; do
    grep -q "^|[^|]*\`$key\`" "$ROOT/$named" 2> /dev/null || missing="$missing $key"
done < <(sed -nE 's/^([A-Z_]+)=.*/\1/p' "$env_a")
chk "the config's first line names a document that explains every key in it" "[[ -n '$named' && -z '$missing' ]]"
chk "the default state dir is DATA_ROOT/<name>" "grep -qx 'STATE_DIR=$T/data/paper-a' '$env_a'"
chk "without LIMN_LEDGER_GEN the shared ledger file is left untouched" "cmp -s '$LIMN_LEDGER' '$T/ledger.orig'"
chk "prints the AGENTS.md snippet" "grep -qF 'https://box.tail0000.ts.net:18008/pins.md' <<< \"\$out\" && grep -q 'git remote get-url origin' <<< \"\$out\""
# The words pins.md prints in its number column (docs/handbook/api.md): an agent that knows only the snippet looks for these.
chk "the snippet names the marks of the pins to skip as pins.md prints them" \
    "grep -qF '처리 중(' <<< \"\$out\" && grep -qF '→ @' <<< \"\$out\" && ! grep -q '⏳' <<< \"\$out\""
chk "the snippet tells remote agents to send a token" "grep -qF 'Authorization: Bearer \$LIMN_TOKEN' <<< \"\$out\" && grep -q 'limn token create' <<< \"\$out\""
chk "the snippet tells agents on this machine to send the token file (ADR-0007), never a token" \
    "grep -qF 'Authorization: Bearer \$(cat $T/config/paper-a.token)' <<< \"\$out\" && grep -qF 'limn token create paper-a --save' <<< \"\$out\" && ! grep -q 'limn_' <<< \"\$out\""
chk "--no-start doesn't touch the unit or serve" "! grep -qE 'systemctl .*(enable|start)|tailscale serve --' '$STUB_LOG'"

# The snippet is pasted into a repository's AGENTS.md, so the origin it names carries no credentials (ADR-0062): the
# same rule as the server's redact_remote_url (REMOTE_URL_REDACTIONS in src/limn/runtime/tests/test_startup.py).
git -C "$ms" init -q
for pair in \
    'https://x-access-token:ghp_FAKE123@github.com/example/paper.git https://github.com/example/paper.git' \
    'ssh://git:secret@github.com:2222/example/paper.git ssh://git@github.com:2222/example/paper.git' \
    'git@github.com:example/paper.git git@github.com:example/paper.git'; do
    read -r given kept <<< "$pair"
    git -C "$ms" remote remove origin 2> /dev/null
    git -C "$ms" remote add origin "$given"
    out=$("$PV" snippet paper-a 2>&1)
    chk "the snippet names the origin $given as $kept" "grep -qF \"manuscript repo: \\\`$kept\\\`\" <<< \"\$out\" && ! grep -qE 'FAKE123|secret' <<< \"\$out\""
done
chk "the snippet tells agents to compare origins without their user info" "grep -qF 'user@\` or \`user:password@' <<< \"\$out\""
git -C "$ms" remote remove origin
# An agent compares this line with its own checkout, and a repository without a remote is still a repository.
out=$("$PV" snippet paper-a 2>&1)
chk "the snippet of a repository without a remote says so, not that it is no repository" \
    "grep -qF '(this git repo has no origin remote)' <<< \"\$out\" && ! grep -qF 'not a git repo' <<< \"\$out\""
# The label the server would show for the same repository: its name, cut to 40 characters (limn.runtime.startup.run_label).
for name in proceedings-of-the-example-society-2025-paper "논문 가나다라마바사아자차카타파하 가나다라마바사아자차카타파하 가나다라마바사아"; do
    git -C "$ms" remote add origin "https://example.com/lab/$name.git"
    want=$("$PY" -c 'import sys; print(sys.argv[1][:39] + "…")' "$name")
    for loc in C en_US.UTF-8; do
        LC_ALL=$loc "$PV" add long-l --manuscript "$ms" --no-start > "$T/long.out" 2>&1
        chk "a repository name over 40 characters makes a cut label ($loc): $name" \
            "[[ \$(sed -nE 's/^LABEL=\"?([^\"]*)\"?$/\1/p' '$T/src/long-l.env') == '$want' ]]"
        "$PV" remove long-l > /dev/null 2>&1
    done
    git -C "$ms" remote remove origin
done
rm -rf "${ms:?}/.git"

out=$("$PV" add paper-b --manuscript "$ms" --no-start 2>&1)
chk "the second add gets the next free pair (18009↔18109)" "grep -qx 'TS_PORT=18009' '$T/src/paper-b.env' && grep -qx 'PORT=18109' '$T/src/paper-b.env'"
chk "label omitted → falls back to the name when it's not a git repo" "grep -qx 'LABEL=paper-b' '$T/src/paper-b.env'"
chk "warns when it sees the same manuscript" "grep -q 'same manuscript dir' <<< \"\$out\""
chk "the same name cannot be added again" "! '$PV' add paper-a --manuscript '$ms' --no-start >/dev/null 2>&1"
chk "another instance's port is rejected even if given explicitly" "! '$PV' add paper-c --manuscript '$ms' --port 18108 --ts-port 18010 --no-start >/dev/null 2>&1"
chk "a port already used by serve is rejected even if given explicitly" "! '$PV' add paper-c --manuscript '$ms' --port 18110 --ts-port 18006 --no-start >/dev/null 2>&1"
chk "rejects when the state dir collides" "! '$PV' add paper-c --manuscript '$ms' --state-dir '$T/data/paper-a' --no-start >/dev/null 2>&1"

mkdir -p "$T/st/deep"
ln -s "$T/st" "$T/st-link"
"$PV" add st-t --manuscript "$ms" --state-dir "$T/st" --port 19150 --ts-port 19050 --no-start > /dev/null 2>&1
for dir in "$T/st" "$T/st/" "$T/st/deep/.." "$T/st-link" "$T/none/../st" "$T/none/../st-link" "$T/st/none/a/../../."; do
    out=$("$PV" add st-u --manuscript "$ms" --state-dir "$dir" --port 19151 --ts-port 19051 --no-start 2>&1)
    rc=$?
    chk "another instance's state dir is refused, written as ${dir#"$T/"}" "[[ $rc -eq 1 ]] && grep -q \"state dir collides with 'st-t'\" <<< \"\$out\""
    "$PV" remove st-u > /dev/null 2>&1
done
"$PV" remove st-t > /dev/null 2>&1
# A link to a folder that no server has made yet.
ln -s st-later "$T/st-ahead"
"$PV" add st-t --manuscript "$ms" --state-dir "$T/st-later" --port 19150 --ts-port 19050 --no-start > /dev/null 2>&1
out=$("$PV" add st-u --manuscript "$ms" --state-dir "$T/st-ahead" --port 19151 --ts-port 19051 --no-start 2>&1)
rc=$?
chk "...also while that folder is missing and the state dir is a link to it" \
    "[[ $rc -eq 1 ]] && grep -q \"state dir collides with 'st-t'\" <<< \"\$out\""
"$PV" remove st-u > /dev/null 2>&1
"$PV" remove st-t > /dev/null 2>&1
ln -s st-round "$T/st-round"
out=$("$PV" add st-u --manuscript "$ms" --state-dir "$T/st-round" --port 19151 --ts-port 19051 --no-start 2>&1)
rc=$?
chk "a state dir that is a link to itself is refused" "[[ $rc -eq 1 && ! -e '$T/src/st-u.env' ]] && grep -q 'could not enter the state dir' <<< \"\$out\""
"$PV" remove st-u > /dev/null 2>&1

# This tailscale notes when it is asked for the entries while limn holds its lock.
mkdir -p "$T/locked"
cat > "$T/locked/tailscale" << STUB
#!/usr/bin/env bash
[[ "\$*" != "serve status --json" ]] || flock -n "$T/config/.lock" true || echo held >> "$T/lock-held"
exec "$T/bin/tailscale" "\$@"
STUB
chmod +x "$T/locked/tailscale"
if command -v flock > /dev/null 2>&1; then
    PATH="$T/locked:$PATH" "$PV" add asks-t --manuscript "$ms" --no-start > /dev/null 2>&1
    chk "add asks tailscale before it takes the lock that remove and doc wait for" "[[ -f '$T/src/asks-t.env' && ! -e '$T/lock-held' ]]"
    "$PV" remove asks-t > /dev/null 2>&1
fi
out=$(STUB_TS_HANG=1 ends_in 25 "$PV" add asks-t --manuscript "$ms" --no-start 2>&1)
rc=$?
chk "add does not wait for a tailscaled that never answers, and says what it does not know then" \
    "[[ $rc -eq 0 && -f '$T/src/asks-t.env' ]] && grep -q 'warning: tailscale does not answer' <<< \"\$out\""
"$PV" remove asks-t > /dev/null 2>&1

echo "── 3. run: arguments from the config ──"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run paper-a 2> "$T/run.err")
chk "run execs the packaged server with the interpreter that runs limn" "[[ \$(sed -n 1p <<< \"\$argv\") == '$PY' && \$(sed -n 2p <<< \"\$argv\") == '$ROOT/src/limn/server.py' ]]"
chk "run builds the arguments from the config" "grep -qx -- '--port' <<< \"\$argv\" && grep -qx 18108 <<< \"\$argv\" && grep -qx -- '--git-pull' <<< \"\$argv\" && grep -qx -- '--no-build' <<< \"\$argv\""
chk "run passes the state dir" "grep -qx '$T/data/paper-a' <<< \"\$argv\""
chk "run passes the label as one argument" "grep -qx -- '--label' <<< \"\$argv\" && grep -qx 'Paper A' <<< \"\$argv\""
chk "run passes the accent" "grep -qx -- '--accent' <<< \"\$argv\" && grep -qx '#1f77b4' <<< \"\$argv\""
chk "the packaged server accepts every argument run builds" "\"$PY\" '$ROOT/src/limn/server.py' --help | has -- '--label' && \"$PY\" '$ROOT/src/limn/server.py' --help | has -- '--doc'"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run paper-b 2> /dev/null)
chk "GIT_PULL=0 means no --git-pull" "! grep -qx -- '--git-pull' <<< \"\$argv\""
sed -i.bak '/^PORT=/d' "$T/src/paper-b.env" && rm -f "$T/src/paper-b.env.bak"
chk "run fails without PORT (never auto-pick)" "! LIMN_PRINT_ARGV=1 '$PV' run paper-b >/dev/null 2>&1"
# An empty array is an unset variable to bash before 4.4 (macOS has 3.2), and EXTRA_ARGS of only spaces splits into one.
"$PV" add blank-x --manuscript "$ms" --main main.tex --extra "  " --no-start > "$T/blank.out" 2>&1
argv=$(LIMN_PRINT_ARGV=1 "$PV" run blank-x 2>> "$T/blank.out")
rc=$?
chk "run and snippet take EXTRA_ARGS of only spaces" \
    "[[ $rc -eq 0 ]] && grep -qx 'EXTRA_ARGS=\"  \"' '$T/src/blank-x.env' && grep -qx -- --port <<< \"\$argv\" && ! grep -q unbound '$T/blank.out' && '$PV' snippet blank-x >/dev/null 2>&1"
"$PV" remove blank-x > /dev/null 2>&1
# A port an older limn took: the server reads it as a decimal number, and so does every command.
cp "$T/src/paper-b.env" "$T/paper-b.env"
sed -e 's/^TS_PORT=.*/TS_PORT=021900/' "$T/paper-b.env" > "$T/src/paper-b.env"
printf 'PORT=022000\n' >> "$T/src/paper-b.env"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run paper-b 2> "$T/run.err")
rc=$?
chk "run takes a port written with a leading zero as the server reads it" "[[ $rc -eq 0 ]] && grep -A1 -x -- --port <<< \"\$argv\" | has -x 22000"
chk "...and so do the tailnet address and the port reservation" \
    "'$PV' url paper-b | has -F ':21900/' && ! '$PV' add paper-z --manuscript '$ms' --port 22000 --no-start >/dev/null 2>&1"
cp "$T/paper-b.env" "$T/src/paper-b.env"
printf 'PORT=18109\n' >> "$T/src/paper-b.env"

echo "── 4. list·url ──"
lst=$("$PV" list 2>&1)
chk "list shows both instances and labels" "grep -qE '^paper-a +Paper A +18108 +18008' <<< \"\$lst\" && grep -qE '^paper-b +paper-b +18109 +18009' <<< \"\$lst\""
chk "url prints the tailnet address" "[[ \$('$PV' url paper-a) == 'https://box.tail0000.ts.net:18008/' ]]"

for args in "list paper-a" "ls --json" "status paper-a paper-b" "url paper-a paper-b" "snippet paper-a paper-b" \
    "doc list paper-a paper-b"; do
    # shellcheck disable=SC2086 # the words of a command line
    out=$("$PV" $args 2>&1)
    rc=$?
    chk "limn $args is refused, not answered as if the last word were not there" \
        "[[ $rc -eq 2 && \"\$out\" == 'limn: unknown argument: ${args##* }' ]]"
done

echo "── 5. remove ──"
# fake paper-b's tailnet port as used by someone else → remove must not take it down.
"$PY" -c 'import json,sys
d=json.load(open(sys.argv[1])); d["TCP"]["18009"]={"HTTPS":True}
d["Web"]["box.tail0000.ts.net:18009"]={"Handlers":{"/":{"Proxy":"http://127.0.0.1:7777"}}}
json.dump(d,open(sys.argv[1],"w"))' "$STUB_SERVE"
mkdir -p "$T/data/paper-b" && echo keep > "$T/data/paper-b/pins.jsonl"
: > "$STUB_LOG"
out=$("$PV" remove paper-b 2>&1)
chk "disables the unit with --now" "grep -q 'disable --now limn@paper-b.service' '$STUB_LOG'"
chk "does not take down someone else's serve entry" "! grep -q 'serve --https=18009 off' '$STUB_LOG' && grep -q '7777' '$STUB_SERVE'"
chk "the config source and link both disappear" "[[ ! -e '$T/src/paper-b.env' && ! -L '$T/config/paper-b.env' ]]"
chk "remove frees the ports (a new add may take them)" "! grep -q '^PORT=' '$T/src/paper-b.env' 2>/dev/null"
chk "leaves the state dir behind" "[[ \$(cat '$T/data/paper-b/pins.jsonl') == keep ]] && grep -q 'was not deleted' <<< \"\$out\""
# paper-a has our own pair set → remove must take it down.
"$PY" -c 'import json,sys
d=json.load(open(sys.argv[1])); d["TCP"]["18008"]={"HTTPS":True}
d["Web"]["box.tail0000.ts.net:18008"]={"Handlers":{"/":{"Proxy":"http://127.0.0.1:18108"}}}
json.dump(d,open(sys.argv[1],"w"))' "$STUB_SERVE"
"$PV" remove paper-a > /dev/null 2>&1
chk "takes down our own serve entry" "grep -q 'serve --https=18008 off' '$STUB_LOG' && ! grep -q '18108' '$STUB_SERVE'"
chk "funnel was never called" "! grep -q funnel '$STUB_LOG'"

# A link written by hand or by a dotfiles tool may name its source relative to the config folder, wherever limn is run.
mkdir -p "$T/dots"
"$PV" add rel-t --manuscript "$ms" --port 19141 --ts-port 19041 --no-start > /dev/null 2>&1
mv "$T/src/rel-t.env" "$T/dots/rel-t.env"
ln -sfn ../dots/rel-t.env "$T/config/rel-t.env"
mkdir -p "$T/elsewhere/dots" "$T/elsewhere/cwd"
echo keep > "$T/elsewhere/dots/rel-t.env"
(cd "$T/elsewhere/cwd" && "$PV" remove rel-t > "$T/rel.out" 2>&1)
chk "remove deletes the source a relative config link names, not a file of that name near the current folder" \
    "[[ ! -e '$T/dots/rel-t.env' && ! -L '$T/config/rel-t.env' && \$(cat '$T/elsewhere/dots/rel-t.env') == keep ]]"

echo "── 5b. stop and remove when systemd does not stop the unit ──"
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
out=$("$PV" stop no-such 2>&1)
rc=$?
chk "stop of a name that has no config and no running unit says so" "[[ $rc -eq 1 ]] && grep -q 'no config found: no-such' <<< \"\$out\""
out=$(STUB_ACTIVE=limn@no-such.service "$PV" stop no-such 2>&1)
rc=$?
chk "...but a unit that still runs without a config can be stopped" "[[ $rc -eq 0 ]] && grep -q 'limn@no-such.service stopped' <<< \"\$out\""
for state in activating deactivating reloading; do
    out=$(STUB_ACTIVE=limn@no-such.service STUB_STATE_NAME=$state "$PV" stop no-such 2>&1)
    rc=$?
    chk "...as can one that is $state" "[[ $rc -eq 0 ]] && grep -q 'limn@no-such.service stopped' <<< \"\$out\""
done
: > "$STUB_LOG"
out=$(STUB_ENABLED=limn@no-such.service "$PV" stop no-such 2>&1)
rc=$?
chk "...and one that does not run but starts at login" "[[ $rc -eq 0 ]] && grep -q 'disable --now limn@no-such.service' '$STUB_LOG'"
out=$(STUB_DISABLE_FAILS=1 "$PV" stop off-t 2>&1)
rc=$?
chk "stop succeeds when disable fails and nothing runs (no unit file is installed yet)" "[[ $rc -eq 0 ]] && grep -q 'stopped and disabled' <<< \"\$out\""
out=$(STUB_DISABLE_FAILS=1 STUB_ACTIVE=limn@off-t.service "$PV" stop off-t 2>&1)
rc=$?
chk "stop fails when the unit goes on running" "[[ $rc -eq 1 ]] && grep -q 'limn@off-t.service is still active' <<< \"\$out\" && ! grep -q 'stopped and disabled' <<< \"\$out\""
out=$(STUB_DISABLE_FAILS=1 STUB_ACTIVE=limn@off-t.service "$PV" remove off-t 2>&1)
rc=$?
chk "remove of an instance that goes on running fails and keeps its config and ports" \
    "[[ $rc -eq 1 && -f '$T/src/off-t.env' && -L '$T/config/off-t.env' ]] && grep -q 'limn@off-t.service is still active' <<< \"\$out\" && ! grep -q 'freed the port' <<< \"\$out\""
# Its unit file was deleted by hand, or the unit folder cannot be written: disable fails, and with it goes its --now.
out=$(STUB_DISABLE_FAILS=1 STUB_STOPS=1 STUB_ACTIVE=limn@off-t.service "$PV" stop off-t 2>&1)
rc=$?
chk "a unit that disable leaves running is told to stop" "[[ $rc -eq 0 ]] && grep -q 'limn@off-t.service stopped' <<< \"\$out\""
rm -f "$T"/stub-state/stopped.*
out=$(STUB_DISABLE_FAILS=1 STUB_STOPS=1 STUB_ACTIVE=limn@off-t.service STUB_ENABLED=limn@off-t.service "$PV" stop off-t 2>&1)
rc=$?
chk "...and stop fails, and says so, when it is stopped but starts again at the next login" \
    "[[ $rc -eq 1 ]] && grep -q 'limn@off-t.service is stopped, but .* starts again' <<< \"\$out\" && ! grep -q 'stopped and disabled' <<< \"\$out\""
rm -f "$T"/stub-state/stopped.*
out=$(STUB_DISABLE_FAILS=1 STUB_STOPS=1 STUB_ACTIVE=limn@off-t.service STUB_ENABLED=limn@off-t.service "$PV" remove off-t 2>&1)
rc=$?
chk "...which does not keep remove from deleting it: without its config the unit does not start" \
    "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && grep -q 'warning: limn@off-t.service is stopped, but' <<< \"\$out\""
rm -f "$T"/stub-state/stopped.*
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
for args in "remove off-t --dry-run" "remove off-t other" "stop off-t other"; do
    : > "$STUB_LOG"
    # shellcheck disable=SC2086 # the words of a command line
    out=$("$PV" $args 2>&1)
    rc=$?
    chk "limn $args is refused before anything is stopped or removed" \
        "[[ $rc -eq 2 && \"\$out\" == 'limn: unknown argument: ${args##* }' && -f '$T/src/off-t.env' ]] && ! grep -q disable '$STUB_LOG'"
done
# The folder of the config cannot be written: the file that reserves the ports is still there.
chmod u-w "$T/src"
out=$("$PV" remove off-t 2>&1)
rc=$?
chmod u+w "$T/src"
chk "remove fails and names the config that it cannot delete, instead of saying that its ports are free" \
    "[[ $rc -eq 1 && -f '$T/src/off-t.env' ]] && grep -qF 'could not delete $T/src/off-t.env' <<< \"\$out\" && ! grep -q 'freed the port' <<< \"\$out\""
chk "...and finishes when it is run again after that" \
    "'$PV' remove off-t > /dev/null 2>&1 && [[ ! -e '$T/src/off-t.env' && ! -L '$T/config/off-t.env' ]]"
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
# The instance is gone once limn reads no config of it, also when a file of it is left behind.
"$PV" remove off-t > /dev/null 2>&1
mkdir -p "$T/repo"
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
mv "$T/src/off-t.env" "$T/repo/off-t.env"
ln -sfn "$T/repo/off-t.env" "$T/config/off-t.env"
chmod u-w "$T/repo"
out=$("$PV" remove off-t 2>&1)
rc=$?
chmod u+w "$T/repo"
chk "remove succeeds when only the file that the config was a link to stays, and names it" \
    "[[ $rc -eq 0 && ! -L '$T/config/off-t.env' && -f '$T/repo/off-t.env' ]] && grep -qF 'warning: could not delete $T/repo/off-t.env' <<< \"\$out\" && grep -q 'freed the port' <<< \"\$out\" && ! grep -q 'still there' <<< \"\$out\""
for lock in kept missing; do
    "$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
    [[ $lock == kept ]] || rm -f "$T/config/.lock"
    chmod u-w "$T/config"
    out=$("$PV" remove off-t 2>&1)
    rc=$?
    chmod u+w "$T/config"
    chk "...and when only its link stays, in a config folder that cannot be written (lock file $lock)" \
        "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' && -L '$T/config/off-t.env' ]] && grep -qF 'warning: could not delete $T/config/off-t.env' <<< \"\$out\" && grep -q 'freed the port' <<< \"\$out\""
    rm -f "$T/config/off-t.env"
done
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
# systemctl without an answer, as over an SSH login that has no user manager.
mkdir -p "$T/nobus"
printf '#!/bin/sh\necho "Failed to connect to bus" >&2\nexit 1\n' > "$T/nobus/systemctl"
chmod +x "$T/nobus/systemctl"
out=$(PATH="$T/nobus:$PATH" "$PV" stop off-t 2>&1)
rc=$?
chk "stop fails when systemd does not answer" "[[ $rc -eq 1 ]] && grep -q 'does not say whether limn@off-t.service stopped' <<< \"\$out\""
out=$(PATH="$T/nobus:$PATH" "$PV" remove off-t 2>&1)
rc=$?
chk "remove goes on then, with a warning in place of 'stopped'" \
    "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && grep -q 'warning: .*does not say whether limn@off-t.service stopped' <<< \"\$out\" && ! grep -q 'stopped and disabled' <<< \"\$out\""

# tailscaled is not running: its entries come back with it, so nothing may be said about them.
mkdir -p "$T/notailscaled"
printf '#!/bin/sh\necho "failed to connect to local tailscaled" >&2\nexit 1\n' > "$T/notailscaled/tailscale"
chmod +x "$T/notailscaled/tailscale"
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
chk "status says that no tailnet entry leads to the instance" "'$PV' status off-t | has -F '(serve: none)'"
chk "...but not when tailscale does not answer, or not in time" \
    "PATH='$T/notailscaled:$PATH' '$PV' status off-t 2>/dev/null | has -F '(serve: unknown, tailscale does not answer)' && STUB_TS_HANG=1 ends_in 25 '$PV' status off-t 2>/dev/null | has -F '(serve: unknown'"
out=$(PATH="$T/notailscaled:$PATH" "$PV" remove off-t 2>&1)
rc=$?
chk "remove warns that the tailnet entry may still be there when tailscale does not answer" \
    "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && grep -q 'warning: .*tailscale serve --https=19040 off' <<< \"\$out\" && ! grep -q 'not set' <<< \"\$out\""
chk "...and that only the tailscale operator can take it down" "grep -q 'only the tailscale operator' <<< \"\$out\" && ! grep -q sudo <<< \"\$out\""
chk "...and says nothing of a token file when there is none" "! grep -q token <<< \"\$out\""
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
out=$(STUB_TS_HANG=1 ends_in 25 "$PV" remove off-t 2>&1)
rc=$?
chk "...and does not wait for a tailscaled that never answers" \
    "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && grep -q 'warning: .*tailscale serve --https=19040 off' <<< \"\$out\""
# tailscaled stops answering while remove asks it: STUB_TS_HANGS_AT names the call from which on it does.
mkdir -p "$T/stalls"
cat > "$T/stalls/tailscale" << STUB
#!/usr/bin/env bash
[[ "\$*" != \$STUB_TS_HANGS_AT ]] || : > "$T/stalled"
[[ ! -e "$T/stalled" ]] || exec sleep 60
exec "$T/bin/tailscale" "\$@"
STUB
# timeout: the time limits of limn, cut to two seconds.
printf '#!/bin/sh\nshift\nexec %s 2 "$@"\n' "$(command -v timeout || command -v gtimeout || echo false)" > "$T/stalls/timeout"
chmod +x "$T/stalls/tailscale" "$T/stalls/timeout"
if command -v timeout > /dev/null 2>&1 || command -v gtimeout > /dev/null 2>&1; then
    "$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
    tailscale serve --bg --https=19040 http://127.0.0.1:19140 > /dev/null
    out=$(PATH="$T/stalls:$PATH" STUB_TS_HANGS_AT='serve --https=19040 off' ends_in 25 "$PV" remove off-t 2>&1)
    rc=$?
    rm -f "$T/stalled"
    chk "...nor for one that stops answering when it is to take the entry down, which it does not call unset then" \
        "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && grep -q 'warning: failed to unserve(:19040)' <<< \"\$out\" && ! grep -q '19040 unset' <<< \"\$out\""
    tailscale serve --https=19040 off
fi
printf '#!/bin/sh\n' > "$T/helper"
chmod +x "$T/helper"
printf 'limn_x\n' > "$T/config/off-t.token"
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
out=$(PATH="$T/notailscaled:$PATH" LIMN_TAILNET_HELPER="$T/helper" "$PV" remove off-t 2>&1)
chk "...or, where limn-tailnet is installed, how another account does" "grep -qF 'sudo $T/helper off 19040 19140' <<< \"\$out\""
chk "remove names the token file it leaves behind" \
    "[[ -f '$T/config/off-t.token' ]] && grep -qF 'token file was not deleted: $T/config/off-t.token' <<< \"\$out\""
rm "$T/config/off-t.token"
for auth in local trusted-proxy; do
    "$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --auth $auth --no-serve --no-start > /dev/null 2>&1
    out=$(PATH="$T/notailscaled:$PATH" "$PV" remove off-t 2>&1)
    rc=$?
    chk "...and says nothing of it for AUTH=$auth, which limn never publishes" \
        "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && ! grep -q tailscale <<< \"\$out\""
done

echo "── 6. update: reinstall through uv tool, restart running instances ──"
: > "$STUB_LOG"
out=$("$PV" update --ref v9.9.9 --dry-run 2>&1)
chk "update --dry-run shows the uv command" "grep -qF 'uv tool install --force git+ssh://git@example.invalid/limn@v9.9.9' <<< \"\$out\""
chk "update --dry-run shows the rollback command" "grep -qE 'limn update --ref v[0-9]' <<< \"\$out\""
out=$(env -u LIMN_REPO "$PV" update --ref v9.9.9 --dry-run 2>&1)
chk "update defaults to the public https source" "grep -qF 'uv tool install --force git+https://github.com/dartworklabs/limn@v9.9.9' <<< \"\$out\""
chk "update --dry-run installs nothing" "! grep -q '^uv ' '$STUB_LOG'"
git init -q "$T/tags"
git -C "$T/tags" -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m x
newest() { LIMN_REPO="git+file://$T/tags" "$PV" update --dry-run 2>&1 | sed -n 's/^(dry-run) install: .*@//p'; }
for pair in "v9.9.9 v9.9.9" "v9.10.0-rc2 v9.10.0-rc2" "v9.10.0-rc10 v9.10.0-rc10" "v9.10.0 v9.10.0" "v9.9.10 v9.10.0" \
    "v9.11.0rc1 v9.11.0rc1" "v9.11.0 v9.11.0"; do
    git -C "$T/tags" tag "${pair% *}"
    chk "update takes the highest tag, a release before its candidates: ${pair#* } once ${pair% *} is there" "[[ \$(newest) == '${pair#* }' ]]"
done
# An install under another Python version puts the package, and with it the unit template, in another folder.
mkdir -p "$T/oldpkg" "$T/uvmove"
cp "$ROOT/src/limn/administration/systemd/limn@.service" "$T/oldpkg/limn@.service"
printf '#!/bin/sh\nrm -r "%s"\n' "$T/oldpkg" > "$T/uvmove/uv"
chmod +x "$T/uvmove/uv"
mkdir -p "$LIMN_USER_UNIT_DIR"
printf '# limn:generated by an older version\n' > "$LIMN_USER_UNIT_DIR/limn@.service"
out=$(LIMN_UV="$T/uvmove/uv" LIMN_UNIT_TEMPLATE="$T/oldpkg/limn@.service" "$PV" update --ref v9.9.9 2>&1)
rc=$?
chk "update refreshes the unit when the package moved to another folder" \
    "[[ $rc -eq 0 ]] && grep -q '^ExecStart=' '$LIMN_USER_UNIT_DIR/limn@.service'"
rm -f "$LIMN_USER_UNIT_DIR/limn@.service"
ver=$("$PV" version)
out=$("$PV" update --ref "v${ver#limn }" 2>&1)
chk "update to the installed tag is a no-op" "grep -q '$(printf '%s' "${ver#limn }")' <<< \"\$out\" && ! grep -q '^uv ' '$STUB_LOG'"
out=$("$PV" update --ref v9.9.9 --no-restart 2>&1)
chk "update runs uv tool install --force <repo>@<ref>" "grep -qx 'uv tool install --force git+ssh://git@example.invalid/limn@v9.9.9' '$STUB_LOG'"
chk "update --from <spec> installs that source" "'$PV' update --from '$ROOT' --no-restart >/dev/null 2>&1 && grep -qx 'uv tool install --force $ROOT' '$STUB_LOG'"
chk "update refuses --ref with --from" "! '$PV' update --ref v1 --from x >/dev/null 2>&1"
STUB_UV_RC=1 "$PV" update --ref v9.9.8 --no-restart > /dev/null 2> "$T/upd.err"
chk "a failed install stops with an error" "[[ \$? -ne 0 ]] || grep -q . '$T/upd.err'"
chk "update never touches state dirs" "[[ \$(cat '$T/data/paper-a/pins.jsonl' 2>/dev/null || echo keep) == keep ]]"

rm -f "$LIMN_USER_UNIT_DIR/limn@.service"
# systemd does not read the unit again: a restart would go on with the old one, and the next update writes no unit.
mkdir -p "$T/noreload"
printf '#!/bin/sh\ncase " $* " in *" daemon-reload "*) echo "Failed to reload daemon: Connection timed out" >&2; exit 1 ;; esac\nexec "%s" "$@"\n' \
    "$T/bin/systemctl" > "$T/noreload/systemctl"
chmod +x "$T/noreload/systemctl"
out=$(PATH="$T/noreload:$PATH" "$PV" update --ref v9.9.9 --no-restart 2>&1)
chk "update says what to run when systemd does not take in the new unit" \
    "grep -q 'warning: .*systemctl --user daemon-reload' <<< \"\$out\""
# A git or uv that fetches with a password may start a daemon that keeps it for minutes (git credential-cache).
mkdir -p "$T/keeps"
for tool in git uv; do
    printf '#!/usr/bin/env bash\nsleep 60 > /dev/null 2>&1 < /dev/null &\necho $! >> "%s"\necho "x refs/tags/v9.9.9"\n' "$T/keepers" > "$T/keeps/$tool"
done
chmod +x "$T/keeps/git" "$T/keeps/uv"
for args in "" "--ref v9.9.8"; do
    # shellcheck disable=SC2086 # the words of a command line
    out=$(PATH="$T/keeps:$PATH" LIMN_UV="$T/keeps/uv" "$PV" update $args --no-restart 2>&1)
    rc=$?
    chk "update $args goes on while a daemon of the last one's git or uv still runs" \
        "[[ $rc -eq 0 ]] && grep -q 'installing:' <<< \"\$out\" && ! grep -q 'another Limn update' <<< \"\$out\""
done
while IFS= read -r pid; do kill "$pid"; done < "$T/keepers"

echo "── 6b. update: the exit status says whether the instances came back ──"
# Three instances that were running before the update. run_upd runs `update --ref v9.9.9` with KEY=value stub settings and the
# curl stub first on PATH: STUB_ACTIVE (units that were active), STUB_RESTART_FAIL, STUB_DIES_ON_RESTART, STUB_HTTP_<port>
# (the code the readiness check gets; none set = 000 = nothing answers, which LIMN_WAIT=1 gives up on after a second).
for u in a b c; do
    port=$((19130 + $(printf '%d' "'$u") - 96)) # 19131, 19132, 19133
    "$PV" add "upd-$u" --manuscript "$ms" --port "$port" --ts-port "$((port - 100))" --no-serve --no-start > /dev/null 2>&1
done
UA=limn@upd-a.service UB=limn@upd-b.service UC=limn@upd-c.service
ALL="$UA $UB $UC"
run_upd() { env PATH="$T/curlstub:$PATH" "$@" "$PV" update --ref v9.9.9; }
restarted() { grep -c "^systemctl --user restart $1\$" "$STUB_LOG"; } # how many times the stubbed systemctl restarted a unit
rm -f "$T"/stub-state/dead.*

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_HTTP_19131=200 STUB_HTTP_19132=200 STUB_HTTP_19133=200 2>&1)
rc=$?
chk "update exits 0 when every running instance came back with 200" "[[ $rc -eq 0 ]] && grep -q 'upd-a restarted → 200' <<< \"\$out\" && grep -q 'upd-c restarted → 200' <<< \"\$out\" && ! grep -q 'did not come back' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_RESTART_FAIL="$UA" STUB_HTTP_19131=200 STUB_HTTP_19132=200 STUB_HTTP_19133=200 2>&1)
rc=$?
chk "a failed restart makes update exit 3" "[[ $rc -eq 3 ]]"
chk "...after the other instances were restarted and checked" "[[ \$(restarted $UA) -eq 1 && \$(restarted $UB) -eq 1 && \$(restarted $UC) -eq 1 ]] && grep -q 'upd-b restarted → 200' <<< \"\$out\" && grep -q 'upd-c restarted → 200' <<< \"\$out\""
chk "...and one line names the instance that failed, and why" "[[ \$(grep -c 'did not come back' <<< \"\$out\") -eq 1 ]] && grep -qF '1 of 3 running instance(s) did not come back: upd-a (restart failed)' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_HTTP_19131=200 STUB_HTTP_19132=200 2>&1)
rc=$?
chk "an instance that does not answer 200 in time makes update exit 3" "[[ $rc -eq 3 ]] && grep -qF 'upd-c (not responding)' <<< \"\$out\" && ! grep -qF 'upd-a (' <<< \"\$out\" && ! grep -qF 'upd-b (' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_DIES_ON_RESTART="$UB" STUB_HTTP_19131=200 STUB_HTTP_19133=200 2>&1)
rc=$?
chk "a unit that fails after its restart makes update exit 3, and the instances after it are still handled" "[[ $rc -eq 3 ]] && grep -qF '1 of 3 running instance(s) did not come back: upd-b (unit failed)' <<< \"\$out\" && grep -q 'upd-c restarted → 200' <<< \"\$out\""
rm -f "$T"/stub-state/dead.*

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_RESTART_FAIL="$UA" STUB_HTTP_19132=000 STUB_HTTP_19133=200 2>&1)
rc=$?
chk "two failures are both named in the one line" "[[ $rc -eq 3 ]] && grep -qF '2 of 3 running instance(s) did not come back: upd-a (restart failed), upd-b (not responding)' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_HTTP_19131=200 STUB_HTTP_19132=401 STUB_HTTP_19133=200 2>&1)
rc=$?
chk "a 401 from the readiness check is a warning: update exits 0" "[[ $rc -eq 0 ]] && grep -q 'upd-b restarted → 401' <<< \"\$out\" && ! grep -q 'did not come back' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_RESTART_FAIL="$UC" STUB_HTTP_19131=200 STUB_HTTP_19132=401 2>&1)
rc=$?
chk "a 401 next to a real failure is not counted in the summary" "[[ $rc -eq 3 ]] && grep -qF '1 of 3 running instance(s) did not come back: upd-c (restart failed)' <<< \"\$out\" && grep -q 'upd-b restarted → 401' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$UB" STUB_HTTP_19132=200 2>&1)
rc=$?
chk "only instances that were running before the update are restarted" "[[ $rc -eq 0 ]] && [[ \$(restarted $UB) -eq 1 && \$(restarted $UA) -eq 0 && \$(restarted $UC) -eq 0 ]]"

: > "$STUB_LOG"
out=$(env PATH="$T/curlstub:$PATH" STUB_ACTIVE="$ALL" STUB_RESTART_FAIL="$ALL" "$PV" update --ref v9.9.9 --no-restart 2>&1)
rc=$?
chk "--no-restart restarts nothing and exits 0" "[[ $rc -eq 0 ]] && ! grep -q ' restart ' '$STUB_LOG' && grep -q '^uv tool install' '$STUB_LOG'"

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_UV_RC=1 2>&1)
rc=$?
chk "a failed install exits 1 and restarts nothing" "[[ $rc -eq 1 ]] && grep -q 'install failed' <<< \"\$out\" && ! grep -q ' restart ' '$STUB_LOG'"

: > "$STUB_LOG"
out=$(env PATH="$T/curlstub:$PATH" STUB_ACTIVE="$ALL" STUB_RESTART_FAIL="$ALL" "$PV" update --ref "v${ver#limn }" 2>&1)
rc=$?
chk "the 'already vX' shortcut exits 0 and neither installs nor restarts, even with running instances" "[[ $rc -eq 0 ]] && grep -q 'already v' <<< \"\$out\" && ! grep -q '^uv ' '$STUB_LOG' && ! grep -q ' restart ' '$STUB_LOG'"

: > "$STUB_LOG"
out=$("$PV" update --help 2>&1)
rc=$?
chk "update --help prints the shortcut, the restart rule and the exit codes, and does nothing" "[[ $rc -eq 0 ]] && grep -q 'already vX' <<< \"\$out\" && grep -q 'active before the install' <<< \"\$out\" && grep -q '^  3  ' <<< \"\$out\" && ! grep -q . '$STUB_LOG'"
for u in a b c; do "$PV" remove "upd-$u" > /dev/null 2>&1; done
chk "the update tests' instances are gone again" "[[ -z \$(ls '$T'/src/upd-*.env 2>/dev/null) ]]"

echo "── 6c. the wait for a server is as long as LIMN_WAIT says ──"
# A server that takes the connection and does not answer: each try then lasts as long as curl waits.
mkdir -p "$T/slowcurl"
printf '#!/bin/sh\necho try >> "%s"\nsleep 3\nprintf 000\nexit 28\n' "$T/tries" > "$T/slowcurl/curl"
chmod +x "$T/slowcurl/curl"
"$PV" add slow-t --manuscript "$ms" --port 19142 --ts-port 19042 --no-start > /dev/null 2>&1
out=$(PATH="$T/slowcurl:$PATH" LIMN_WAIT=3 "$PV" start slow-t --no-serve 2>&1)
chk "a wait of 3 seconds ends after one try of 3 seconds, not after three" \
    "[[ \$(grep -c try '$T/tries') -eq 1 ]] && grep -q 'not 200 yet' <<< \"\$out\""
"$PV" remove slow-t > /dev/null 2>&1

echo "── 7. unit template ──"
U="$ROOT/src/limn/administration/systemd/limn@.service"
chk "the template reads no EnvironmentFile (limn run reads the config)" "! grep -q '^EnvironmentFile' '$U'"
chk "ExecStart is '<limn> run %i'" "grep -qx 'ExecStart=@LIMN_BIN@ run %i' '$U'"
chk "git runs non-interactively inside the unit" "grep -qx 'Environment=GIT_TERMINAL_PROMPT=0' '$U' && grep -q 'BatchMode=yes' '$U'"
chk "Restart=on-failure" "grep -qx 'Restart=on-failure' '$U'"
chk "a start refused by a document claim (status 78) is not restarted into the same refusal" \
    "grep -qx 'RestartPreventExitStatus=78' '$U'"
chk "no 0.0.0.0 and no funnel" "! grep -vE '^#' '$U' | has -E '0\\.0\\.0\\.0|funnel'"
"$PV" add unit-t --manuscript "$ms" --port 19110 --ts-port 19010 --no-start > /dev/null 2>&1
: > "$STUB_LOG"
"$PV" start unit-t --no-serve > "$T/start.out" 2>&1
R="$T/user-units/limn@.service"
chk "start writes the rendered unit" "[[ -f '$R' ]] && grep -q '^# limn:generated' '$R'"
chk "rendered ExecStart points at this limn" "grep -qx 'ExecStart=$T/bin/limn run %i' '$R'"
chk "rendered config dir and PATH" "grep -qx 'ConditionPathExists=$T/config/%i.env' '$R' && grep -qx 'Environment=LIMN_CONFIG_DIR=$T/config' '$R' && grep -qx 'Environment=PATH=/opt/tex/bin:/usr/bin:/bin' '$R'"
chk "start enables and starts limn@unit-t" "grep -q 'enable limn@unit-t.service' '$STUB_LOG' && grep -q 'start limn@unit-t.service' '$STUB_LOG'"
printf 'x\n' > "$T/user-units/limn@.service.foreign"
cp "$T/user-units/limn@.service.foreign" "$R"
chk "a unit file limn did not write is not overwritten" "! '$PV' start unit-t --no-serve >/dev/null 2>&1 && [[ \$(cat '$R') == x ]]"
rm -f "$R" "$T/user-units/limn@.service.foreign"
# A disk that is full, here a file size limit, must not leave an emptied unit: it has no marker, so every later command would
# take it for a file limn did not write. The limit of 1 KiB is less than the unit and more than any <<< of the command, which
# bash before 5.1 hands over in a temporary file.
"$PV" start unit-t --no-serve > /dev/null 2>&1
cp "$R" "$T/unit.before"
out=$(trap '' XFSZ; ulimit -f 1; LIMN_UNIT_PATH="/opt/other/bin:/usr/bin:/bin" "$PV" start unit-t --no-serve 2>&1)
rc=$?
chk "a unit that cannot be written ends the command and keeps the old one" \
    "[[ $rc -eq 1 ]] && grep -qF 'could not write the unit: $R' <<< \"\$out\" && cmp -s '$R' '$T/unit.before'"
out=$(trap '' XFSZ; ulimit -f 0; LIMN_UNIT_PATH="/opt/other/bin:/usr/bin:/bin" "$PV" start unit-t --no-serve 2>&1)
rc=$?
chk "...nor does a disk without any room, which is not taken for a Python that is too old" \
    "[[ $rc -eq 1 ]] && grep -qE 'could not write the unit: |cannot write a temporary file' <<< \"\$out\" && ! grep -q LIMN_PYTHON <<< \"\$out\" && cmp -s '$R' '$T/unit.before'"
chk "...with nothing left beside it, and the next start writes it" \
    "[[ -z \"\$(find '$T/user-units' -name 'limn@.service.*')\" ]] && LIMN_UNIT_PATH=/opt/other/bin:/usr/bin:/bin '$PV' start unit-t --no-serve > /dev/null 2>&1 && grep -qx 'Environment=PATH=/opt/other/bin:/usr/bin:/bin' '$R'"
rm -f "$R" "$T/unit.before"
# The unit's PATH outlives a shell that finds another pdflatex: `limn update` over a non-login SSH shell sees the
# distribution's TeX, and taking that PATH switched rebuilds to a TeX without the journal classes.
mkdir -p "$T/texlive/bin" "$T/distro/bin"
printf '#!/bin/sh\n' > "$T/texlive/bin/pdflatex"
printf '#!/bin/sh\n' > "$T/distro/bin/pdflatex"
chmod +x "$T/texlive/bin/pdflatex" "$T/distro/bin/pdflatex"
LIMN_UNIT_PATH="$T/texlive/bin:/usr/bin:/bin" "$PV" start unit-t --no-serve > /dev/null 2>&1
chk "LIMN_UNIT_PATH sets the PATH of a first unit" "grep -qx 'Environment=PATH=$T/texlive/bin:/usr/bin:/bin' '$R'"
out=$(env -u LIMN_UNIT_PATH PATH="$T/distro/bin:$PATH" "$PV" start unit-t --no-serve 2>&1 > /dev/null)
chk "a shell that finds another pdflatex keeps the unit's PATH" "grep -qx 'Environment=PATH=$T/texlive/bin:/usr/bin:/bin' '$R'"
chk "... and says which PATH it kept" "grep -qF \"keeping the unit's PATH=$T/texlive/bin:/usr/bin:/bin\" <<< \"\$out\""
# Every unit PATH ends in /usr/bin:/bin, so on a host with the distribution's TeX the old PATH still reaches a
# pdflatex after its own is gone; what decides is which pdflatex it reaches.
rm "$T/texlive/bin/pdflatex"
out=$(env -u LIMN_UNIT_PATH PATH="$T/distro/bin:$PATH" "$PV" start unit-t --no-serve 2>&1 > /dev/null)
chk "a unit PATH that lost its own pdflatex is replaced by this shell's" "grep -q '^Environment=PATH=$T/distro/bin:' '$R'"
chk "... and the replacement is reported" "grep -qF \"the unit's PATH=$T/texlive/bin:/usr/bin:/bin reaches pdflatex\" <<< \"\$out\""
LIMN_UNIT_PATH="/usr/bin:/bin" "$PV" start unit-t --no-serve > /dev/null 2>&1
env -u LIMN_UNIT_PATH PATH="$T/distro/bin:$PATH" "$PV" start unit-t --no-serve > /dev/null 2>&1
chk "a unit that reaches only the distribution's TeX takes this shell's other TeX" "grep -q '^Environment=PATH=$T/distro/bin:' '$R'"
LIMN_UNIT_PATH="$T/distro/bin:$T/tools:/usr/bin:/bin" "$PV" start unit-t --no-serve > /dev/null 2>&1
env -u LIMN_UNIT_PATH PATH="$T/distro/bin:$PATH" "$PV" start unit-t --no-serve > /dev/null 2>&1
chk "the same pdflatex keeps the unit's PATH with the directories LIMN_UNIT_PATH added" "grep -qx 'Environment=PATH=$T/distro/bin:$T/tools:/usr/bin:/bin' '$R'"
LIMN_UNIT_PATH="/opt/tex/bin:/usr/bin:/bin" "$PV" start unit-t --no-serve > /dev/null 2>&1
chk "LIMN_UNIT_PATH still replaces a kept PATH" "grep -qx 'Environment=PATH=/opt/tex/bin:/usr/bin:/bin' '$R'"
rm -f "$R"
rm -rf "${T:?}/texlive" "${T:?}/distro"
# Paths a unit file needs written in another way (man systemd.syntax): a space splits a value, and % starts a specifier. The unit
# reads back as the paths that were given.
odd="$T/a b&c%i"
mkdir -p "$odd/config" "$odd/tex"
printf '#!/bin/sh\n' > "$odd/tex/pdflatex"
chmod +x "$odd/tex/pdflatex"
LIMN_CONFIG_DIR="$odd/config" LIMN_SOURCE_DIR="$odd/config" LIMN_UNIT_PATH="$odd/tex:/usr/bin:/bin" LIMN_BIN="$odd/limn" LIMN_PYTHON="$PY" \
    LIMN_WAIT=1 bash "$ROOT/src/limn/administration/instances.sh" add odd-t --manuscript "$ms" --port 19160 --ts-port 19060 \
    --no-serve > "$T/odd.out" 2>&1
want=$(printf '%s\n' "ConditionPathExists=$T/a b&c%%i/config/%i.env" "Environment=\"LIMN_CONFIG_DIR=$T/a b&c%%i/config\"" \
    "Environment=\"PATH=$T/a b&c%%i/tex:/usr/bin:/bin\"" "ExecStart=\"$T/a b&c%%i/limn\" run %i")
chk "a unit holds paths with a space, & and % so that systemd reads them back" \
    "[[ \"\$(grep -E '^(ConditionPathExists|Environment=\"?(LIMN_CONFIG_DIR|PATH)=|ExecStart)' '$R')\" == \"\$want\" ]]"
: > "$STUB_LOG"
out=$(env -u LIMN_UNIT_PATH PATH="$odd/tex:$PATH" LIMN_CONFIG_DIR="$odd/config" LIMN_SOURCE_DIR="$odd/config" LIMN_BIN="$odd/limn" \
    LIMN_PYTHON="$PY" LIMN_WAIT=1 bash "$ROOT/src/limn/administration/instances.sh" start odd-t --no-serve 2>&1)
chk "...and limn reads the unit's PATH back: the same one is neither replaced nor warned about" \
    "! grep -q \"unit's PATH\" <<< \"\$out\" && ! grep -q daemon-reload '$STUB_LOG'"
rm -rf "$odd" "$R"
# A value of Environment= can hold quotes and backslashes too, escaped. The path of a condition is taken as it stands.
odd="$T/a\"b'c\\d"
mkdir -p "$odd/config" "$odd/tex"
printf '#!/bin/sh\n' > "$odd/tex/pdflatex"
chmod +x "$odd/tex/pdflatex"
# odd_limn <arguments> — limn with the config folder in $odd.
odd_limn() {
    LIMN_CONFIG_DIR="$odd/config" LIMN_SOURCE_DIR="$odd/config" LIMN_BIN="${ODD_BIN:-$T/bin/limn}" LIMN_PYTHON="$PY" LIMN_WAIT=1 \
        bash "$ROOT/src/limn/administration/instances.sh" "$@"
}
LIMN_UNIT_PATH="$odd/tex:/usr/bin:/bin" odd_limn add odd-t --manuscript "$ms" --port 19160 --ts-port 19060 --no-serve > "$T/odd.out" 2>&1
cat > "$T/odd.want" << UNIT
ConditionPathExists=$T/a"b'c\\d/config/%i.env
Environment="LIMN_CONFIG_DIR=$T/a\\"b'c\\\\d/config"
Environment="PATH=$T/a\\"b'c\\\\d/tex:/usr/bin:/bin"
UNIT
chk "a unit holds a config folder and a PATH with quotes and backslashes, escaped as systemd reads them" \
    "grep -E '^(ConditionPathExists|Environment=\"?(LIMN_CONFIG_DIR|PATH)=)' '$R' | cmp -s - '$T/odd.want'"
: > "$STUB_LOG"
out=$(unset LIMN_UNIT_PATH; PATH="$odd/tex:$PATH" odd_limn start odd-t --no-serve 2>&1)
chk "...and limn reads that PATH back as well" "! grep -q \"unit's PATH\" <<< \"\$out\" && ! grep -q daemon-reload '$STUB_LOG'"
rm -f "$R"
out=$(ODD_BIN="$odd/limn" odd_limn start odd-t --no-serve 2>&1)
rc=$?
chk "...but not a program there, which systemd does not start: the message names its path only" \
    "[[ $rc -eq 1 && ! -e '$R' ]] && grep -qF \"cannot start a program\" <<< \"\$out\" && grep -qF \"\$odd/limn\" <<< \"\$out\" && ! grep -qF '/usr/bin' <<< \"\$out\""
out=$(LIMN_UNIT_PATH=$'/opt/a\nb:/usr/bin' odd_limn start odd-t --no-serve 2>&1)
rc=$?
chk "a PATH with a line break is refused, and the message names the setting that changes it" \
    "[[ $rc -eq 1 && ! -e '$R' ]] && grep -q 'LIMN_UNIT_PATH' <<< \"\$out\""
rm -rf "$odd" "$R"

echo "── 7b. ledger generator (optional) ──"
cat > "$T/gen.sh" << 'GEN'
#!/usr/bin/env bash
printf '18105 other-serve.service\n'
for d in "${@:2}"; do for f in "$d"/*.env; do [[ -e "$f" ]] && sed -nE "s/^(TS_)?PORT=([0-9]+)$/\\2 limn@$(basename "$f" .env)/p" "$f"; done; done
GEN
chmod +x "$T/gen.sh"
# A config that is only in the source dir (this machine has not started it yet) reserves its ports as well.
printf 'PORT=19121\n' > "$T/src/paper-h.env"
LIMN_LEDGER_GEN="$T/gen.sh" "$PV" add paper-g --manuscript "$ms" --port 19120 --ts-port 19020 --no-start > /dev/null 2>&1
chk "with LIMN_LEDGER_GEN, add regenerates the ledger" "grep -qx '19120 limn@paper-g' '$LIMN_LEDGER' && grep -qx '18105 other-serve.service' '$LIMN_LEDGER'"
chk "...from the configs of the source dir too, each port once" \
    "[[ \$(grep -cx '19121 limn@paper-h' '$LIMN_LEDGER') == 1 && \$(grep -cx '19120 limn@paper-g' '$LIMN_LEDGER') == 1 ]]"
rm "$T/src/paper-h.env"
LIMN_LEDGER_GEN="$T/gen.sh" "$PV" remove paper-g > "$T/rm.out" 2>&1 || cat "$T/rm.out"
chk "remove regenerates it without the instance" "! grep -q 'limn@paper-g' '$LIMN_LEDGER'"
# A generator that takes <unit dir> <config dir> and nothing else.
{ printf '#!/usr/bin/env bash\n[[ $# -eq 2 ]] || exit 2\n'; sed 1d "$T/gen.sh"; } > "$T/gen2.sh"
chmod +x "$T/gen2.sh"
printf 'PORT=19121\n' > "$T/src/paper-h.env"
out=$(LIMN_LEDGER_GEN="$T/gen2.sh" "$PV" add paper-g --manuscript "$ms" --port 19120 --ts-port 19020 --no-start 2>&1)
chk "a generator of exactly two arguments works too, and sees both config folders" \
    "grep -qx '19120 limn@paper-g' '$LIMN_LEDGER' && grep -qx '19121 limn@paper-h' '$LIMN_LEDGER' && ! grep -q 'could not regenerate' <<< \"\$out\""
rm "$T/src/paper-h.env"
"$PV" remove paper-g > /dev/null 2>&1
cp "$T/ledger.orig" "$LIMN_LEDGER"

echo "── 8. multiple documents (DOCS=): add --doc validation ──"
mkdir -p "$ms/submission/review_response" "$ms/submission/submission_ready" "$ms/wide/deep"
printf '\\documentclass{article}\n\\begin{document}rr\\end{document}\n' > "$ms/submission/review_response/review_response.tex"
: > "$ms/submission/submission_ready/manuscript.pdf"
printf '\\documentclass{article}\n\\begin{document}wide\\end{document}\n' > "$ms/wide/deep/main2.tex"
: > "$ms/readme.txt"
: > "$ms/readme.docx"
: > "$ms/report.HWP"
: > "$ms/form.hwpx"
: > "$ms/old.doc"
: > "$ms/sheet.xlsx"
: > "$ms/Plot.PY"
printf '# Notes\n\nA plan.\n' > "$ms/readme.md"

chk "--main and --doc together are rejected" \
    "! '$PV' add docs-x --manuscript '$ms' --main main.tex --doc 'rr=답변서:submission/review_response/review_response.tex' --no-start >/dev/null 2>&1"
chk "rejects a format error (no '=')" "! '$PV' add docs-x --manuscript '$ms' --doc 'badspec' --no-start >/dev/null 2>&1"
chk "rejects a format error (no ':')" "! '$PV' add docs-x --manuscript '$ms' --doc 'rr=답변서 없는콜론' --no-start >/dev/null 2>&1"
chk "rejects a blank display name, which the server refuses" "! '$PV' add docs-x --manuscript '$ms' --doc 'rr= :main.tex' --no-start >/dev/null 2>&1"
chk "rejects a key rule violation (uppercase)" "! '$PV' add docs-x --manuscript '$ms' --doc 'RR=답변서:submission/review_response/review_response.tex' --no-start >/dev/null 2>&1"
chk "rejects a duplicate key" \
    "! '$PV' add docs-x --manuscript '$ms' --doc 'rr=답변서:submission/review_response/review_response.tex' --doc 'rr=중복:main.tex' --no-start >/dev/null 2>&1"
chk "rejects a path outside the manuscript (../ is compared after normalization)" "! '$PV' add docs-x --manuscript '$ms' --doc 'out=밖:../outside.tex' --no-start >/dev/null 2>&1"
chk "rejects an unsupported extension" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=문서:sheet.xlsx' --no-start >/dev/null 2>&1"
dout=$("$PV" add docs-x --manuscript "$ms" --doc 'x=문서:old.doc' --no-start 2>&1)
drc=$?
chk "an old Word document is refused with what to do" "[[ $drc -ne 0 ]] && grep -q 'save it as .docx' <<< \"\$dout\""
hout=$("$PV" add docs-x --manuscript "$ms" --main report.HWP --no-start 2>&1)
hrc=$?
chk "--main refuses a HWP document (any case) and names the --doc form" "[[ $hrc -ne 0 ]] && grep -q -- '--doc <key>=<name>:report.HWP' <<< \"\$hout\""
for args in "readme.docx" "submission/submission_ready/manuscript.pdf"; do
    hout=$("$PV" add docs-x --manuscript "$ms" --main "$args" --no-start 2>&1)
    hrc=$?
    chk "--main refuses $args, names LaTeX and Typst and the --doc form" \
        "[[ $hrc -ne 0 ]] && grep -q -- 'LaTeX (.tex) or Typst (.typ) .*--doc <key>=<name>:$args' <<< \"\$hout\""
done
chk "HWP and Word documents are registered (any case)" \
    "'$PV' add office --manuscript '$ms' --doc 'a=보고서:report.HWP' --doc 'b=서식:form.hwpx' --doc 'c=계약:readme.docx' --no-serve --no-start >/dev/null 2>&1"
rm -f "$T/src/office.env" "$T/config/office.env"
chk "the '::' form rejects a Markdown document" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=노트:.::readme.md' --no-start >/dev/null 2>&1"
mout=$("$PV" add docs-x --manuscript "$ms" --main readme.md --no-start 2>&1)
mrc=$?
chk "--main refuses a Markdown file and names the --doc form" "[[ $mrc -ne 0 ]] && grep -q -- '--doc <key>=<name>:readme.md' <<< \"\$mout\""
printf '= Section\n' > "$ms/paper.typ"
chk "a Typst main can be registered without TeX" "'$PV' add typst-main --manuscript '$ms' --main paper.typ --no-serve --no-start >/dev/null 2>&1"
chk "a Typst document accepts a build root alongside LaTeX" \
    "'$PV' add typst-mixed --manuscript '$ms' --doc 'ty=Paper:.::paper.typ' --doc 'ms=Body:main.tex' --no-serve --no-start >/dev/null 2>&1"
# Free both allocated port pairs before the next fixture fills its test range.
rm -f "$T/src/typst-main.env" "$T/src/typst-mixed.env" "$T/config/typst-main.env" "$T/config/typst-mixed.env"
# tool.PY, not plot.PY: on a case-insensitive file system (macOS) plot.PY is the fixture's Plot.PY, which later checks use.
printf 'x = 1\n' > "$ms/tool.PY"
tout=$("$PV" add docs-t --manuscript "$ms" --main tool.PY --no-start 2>&1)
trc=$?
chk "--main refuses a text document's suffix (any case), names the --doc form and writes no config" \
    "[[ $trc -ne 0 ]] && grep -q -- '--doc <key>=<name>:tool.PY' <<< \"\$tout\" && [[ ! -e '$T/config/docs-t.env' && ! -e '$T/src/docs-t.env' ]]"
printf '\\documentclass{article}\\begin{document}x\\end{document}\n' > "$ms/paper.sty"
chk "--main still takes LaTeX's own source suffix (.sty) as a LaTeX main" "'$PV' add docs-s --manuscript '$ms' --main paper.sty --no-start >/dev/null 2>&1"
printf '{"format": "limn-figure-map/1"}\n' > "$ms/Figures.LIMNMAP.JSON"
fout=$("$PV" add docs-f --manuscript "$ms" --main Figures.LIMNMAP.JSON --no-start 2>&1)
frc=$?
chk "--main refuses a figure map (any case), names the --doc form and writes no config" \
    "[[ $frc -ne 0 ]] && grep -q -- 'figure document is added with --doc <key>=<name>:Figures.LIMNMAP.JSON' <<< \"\$fout\" && [[ ! -e '$T/config/docs-f.env' && ! -e '$T/src/docs-f.env' ]]"
# A dotfile is no manuscript file, whatever its suffix: --main refuses .py and ..py (dotfiles with no suffix) and a
# main.tex that is a link into a dot-named folder, as the server does (serve_documents.main_dot_refusal).
printf '\\documentclass{article}\\begin{document}x\\end{document}\n' > "$ms/.py"
cp "$ms/.py" "$ms/..py"
mkdir -p "$ms/.Private"
cp "$ms/.py" "$ms/.Private/main.tex"
ln -s .Private/main.tex "$ms/alias.tex"
for m in .py ..py alias.tex; do
    dout=$("$PV" add docs-d --manuscript "$ms" --main "$m" --no-start 2>&1)
    drc=$?
    chk "--main refuses $m (a dot-named part, its link followed) and writes no config" \
        "[[ $drc -ne 0 ]] && grep -q -- 'has a dot-named part (' <<< \"\$dout\" && [[ ! -e '$T/config/docs-d.env' && ! -e '$T/src/docs-d.env' ]]"
done
for d in 'pp=논문:.Private/main.tex' 'pp=논문:.Private::main.tex' 'pp=논문:.::.Private/main.tex' 'pp=논문:alias.tex'; do
    dout=$("$PV" add docs-d --manuscript "$ms" --doc "$d" --no-start 2>&1)
    drc=$?
    chk "--doc refuses $d (a dot-named part below the manuscript) and writes no config" \
        "[[ $drc -ne 0 ]] && grep -q -- 'has a dot-named part (.Private)' <<< \"\$dout\" && [[ ! -e '$T/config/docs-d.env' && ! -e '$T/src/docs-d.env' ]]"
done
for n in docs-s docs-d docs-e; do "$PV" remove "$n" > /dev/null 2>&1; done
rm -rf "$ms/tool.PY" "$ms/paper.sty" "$ms/Figures.LIMNMAP.JSON" "$ms/.py" "$ms/..py" "$ms/alias.tex" "$ms/.Private"
chk "rejects a nonexistent file" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=문서:no-such.tex' --no-start >/dev/null 2>&1"
mkdir -p "$ms/figs/out"
printf '{"format": "limn-figure-map/1"}\n' > "$ms/figs/out/figures.limnmap.json"
printf '{}\n' > "$ms/figs/out/figures.json"
chk "rejects a figure map suffix in another case (.LIMNMAP.JSON is neither a map nor text)" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=그림:figs/out/Figures.LIMNMAP.JSON' --no-start >/dev/null 2>&1"
chk "rejects a figure map that does not exist" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=그림:figs/out/none.limnmap.json' --no-start >/dev/null 2>&1"
chk "the '::' form still rejects a view-only PDF" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=제출본:submission::submission_ready/manuscript.pdf' --no-start >/dev/null 2>&1"
printf 'x = 1\n' > "$ms/a;b.py"
for d in 'x=A;B:main.tex' 'x=코드:a;b.py'; do
    dout=$("$PV" add docs-x --manuscript "$ms" --doc "$d" --no-start 2>&1)
    drc=$?
    chk "--doc refuses $d (';' separates the documents of DOCS)" \
        "[[ $drc -eq 1 ]] && grep -qF \"cannot contain ';'\" <<< \"\$dout\""
done
chk "a rejected --doc add leaves no config behind" "[[ ! -e '$T/src/docs-x.env' ]]"

docs13=()
for i in $(seq 1 13); do docs13+=(--doc "d$i=문서$i:main.tex"); done
"$PV" add docs-13 --manuscript "$ms" "${docs13[@]}" --no-start > /dev/null 2>&1
rc13=$?
chk "13 is rejected (max is 12)" "[[ $rc13 -ne 0 ]]"
chk "leaves no config behind after rejecting 13" "[[ ! -e '$T/src/docs-13.env' ]]"

out=$("$PV" add docs-1 --manuscript "$ms" --label DEMO-B-test --no-serve \
    --doc 'ms=본문:main.tex' \
    --doc 'rr=답변서:submission/review_response/review_response.tex' \
    --doc 'sub=제출본 PDF:submission/submission_ready/manuscript.pdf' \
    --doc 'wd=넓게:wide::deep/main2.tex' \
    --no-start 2>&1)
rc=$?
chk "multiple --doc add succeeds (spec examples: name with spaces · :: extended notation · .pdf mixed)" "[[ $rc -eq 0 ]]"
env_docs="$T/src/docs-1.env"
chk "DOCS is stored joined by ';'" \
    "grep -qx 'DOCS=\"ms=본문:main.tex;rr=답변서:submission/review_response/review_response.tex;sub=제출본 PDF:submission/submission_ready/manuscript.pdf;wd=넓게:wide::deep/main2.tex\"' '$env_docs'"
chk "no MAIN line when DOCS is used" "! grep -q '^MAIN=' '$env_docs'"
chk "add output (snippet) shows the doc key list and the #doc= link" "grep -q 'Docs: ms,rr,sub,wd' <<< \"\$out\" && grep -q '#doc=<key>' <<< \"\$out\""

out=$("$PV" add docs-fig --manuscript "$ms" --no-serve \
    --doc 'ms=본문:main.tex' \
    --doc 'fig=그림:figs::out/figures.limnmap.json' \
    --doc 'fg=그림 폴더:figs/out/figures.limnmap.json' \
    --no-start 2>&1)
rc=$?
chk "a figure map is accepted in the ROOT:: form and as a plain path" "[[ $rc -eq 0 ]]"
chk "DOCS keeps the figure entries as given" \
    "grep -qx 'DOCS=\"ms=본문:main.tex;fig=그림:figs::out/figures.limnmap.json;fg=그림 폴더:figs/out/figures.limnmap.json\"' '$T/src/docs-fig.env'"
"$PV" remove docs-fig > /dev/null 2>&1

# A name typed composed (NFC) finds the file and the folder the disk holds taken apart (NFD), as macOS hands names out.
nfc=$(printf '\xea\xb0\x80')                         # 가
nfd=$(printf '\xe1\x84\x80\xe1\x85\xa1')             # the same syllable in two letters
mkdir -p "$ms/$nfd"
printf '%s\n' '\documentclass{article}' > "$ms/$nfd/$nfd.tex"
printf '%s\n' '\documentclass{article}' > "$ms/$nfd.tex"
out=$("$PV" add docs-nfd --manuscript "$ms" --no-serve --doc "a=A:$nfc/$nfc.tex" --doc "b=B:$nfc::$nfc.tex" --no-start 2>&1)
rc=$?
chk "a document typed in another Unicode spelling of its name is added" "[[ $rc -eq 0 ]]"
out=$("$PV" doc add docs-nfd --doc "c=C:$nfc/$nfc.md" 2>&1)
rc=$?
chk "a document in no spelling there is refused as missing" "[[ $rc -ne 0 ]] && grep -q 'file does not exist' <<< \"\$out\""
"$PV" remove docs-nfd > /dev/null 2>&1
out=$("$PV" add main-nfd --manuscript "$ms" --no-serve --main "$nfc.tex" --no-start 2>&1)
rc=$?
chk "--main in another Unicode spelling of its name is added" "[[ $rc -eq 0 ]]"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run main-nfd 2>&1)
rc=$?
chk "an instance with such a main starts" "[[ $rc -eq 0 ]]"
"$PV" remove main-nfd > /dev/null 2>&1
rm -r "${ms:?}/$nfd" "${ms:?}/$nfd.tex"

out=$("$PV" add docs-md --manuscript "$ms" --no-serve \
    --doc 'ms=본문:main.tex' \
    --doc 'nt=노트:readme.md' \
    --no-start 2>&1)
rc=$?
chk "a Markdown document (.md) is accepted as a plain path" "[[ $rc -eq 0 ]]"
chk "DOCS keeps the Markdown entry as given" "grep -qx 'DOCS=ms=본문:main.tex;nt=노트:readme.md' '$T/src/docs-md.env'"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-md 2> "$T/docs-md-run.err")
chk "run passes the Markdown document as a --doc argument" "grep -qx 'nt=노트:readme.md' <<< \"\$argv\""
"$PV" remove docs-md > /dev/null 2>&1

out=$("$PV" add docs-tx --manuscript "$ms" --no-serve \
    --doc 'ms=본문:main.tex' \
    --doc 'tx=노트:readme.txt' \
    --doc 'py=그림 코드:Plot.PY' \
    --no-start 2>&1)
rc=$?
chk "text documents (.txt, an upper-case .PY) are accepted as plain paths" "[[ $rc -eq 0 ]]"
chk "DOCS keeps the text entries as given" "grep -qx 'DOCS=\"ms=본문:main.tex;tx=노트:readme.txt;py=그림 코드:Plot.PY\"' '$T/src/docs-tx.env'"
"$PV" remove docs-tx > /dev/null 2>&1

echo "── 8b. a name is measured in characters, whatever the locale ──"
# Each Hangul syllable is three bytes: 20 of them are 60 bytes, and 40 characters are the limit.
k20=가나다라마바사아자차카타파하거너더러머버
"$PV" add loc-t --manuscript "$ms" --label "$k20$k20" --doc "ms=$k20$k20:main.tex" --no-serve --no-start > /dev/null 2>&1
for loc in C POSIX en_US.UTF-8; do
    argv=$(LC_ALL=$loc LIMN_PRINT_ARGV=1 "$PV" run loc-t 2> "$T/loc.err")
    rc=$?
    chk "run under LC_ALL=$loc takes a document name and a label of 40 Hangul syllables" \
        "[[ $rc -eq 0 ]] && grep -qx 'ms=$k20$k20:main.tex' <<< \"\$argv\" && grep -qx '$k20$k20' <<< \"\$argv\""
done
# An ideographic space and a no-break space: white space to the server (str.split), but to bash only in some locales, if at all.
for loc in C en_US.UTF-8; do
    for blank in $'\xe3\x80\x80' $'\xc2\xa0'; do
        out=$(LC_ALL=$loc "$PV" doc add loc-t --doc "b=$blank$blank:main.tex" 2>&1)
        rc=$?
        chk "doc add under LC_ALL=$loc refuses a name of only $(printf %q "$blank")" \
            "[[ $rc -eq 1 && \"\$out\" == 'limn: --doc b: display name is empty' ]]"
    done
done
chk "add under LC_ALL=C takes a label of 40 syllables" \
    "LC_ALL=C '$PV' add loc-u --manuscript '$ms' --label '$k20$k20' --main main.tex --no-serve --no-start >/dev/null 2>&1"
chk "...and refuses one of 41, as it does a document name" \
    "! LC_ALL=C '$PV' add loc-v --manuscript '$ms' --label '$k20${k20}가' --main main.tex --no-start >/dev/null 2>&1 && ! LC_ALL=C '$PV' doc add loc-t --doc 'b=$k20${k20}가:main.tex' >/dev/null 2>&1"
for n in loc-t loc-u; do "$PV" remove "$n" > /dev/null 2>&1; done

echo "── 9. doc list/add/remove: single document ↔ multi-document switch ──"
"$PV" add single-1 --manuscript "$ms" --main main.tex --no-serve --no-start > /dev/null 2>&1
chk "doc list on a single-document instance reports MAIN" "'$PV' doc list single-1 | has 'single document (MAIN=main.tex)'"
chk "doc add on a nonexistent instance is rejected" "! '$PV' doc add nope --doc 'x=문서:main.tex' >/dev/null 2>&1"
chk "doc remove on a nonexistent instance is rejected" "! '$PV' doc remove nope x >/dev/null 2>&1"
chk "an unknown doc subcommand is rejected" "! '$PV' doc frobnicate single-1 >/dev/null 2>&1"

out=$("$PV" doc add single-1 --doc 'rr=답변서:submission/review_response/review_response.tex' 2>&1)
rc=$?
env_single="$T/src/single-1.env"
chk "doc add succeeds" "[[ $rc -eq 0 ]]"
chk "MAIN becomes main=본문:<MAIN>, the first entry in DOCS (where build history carries over)" \
    "grep -qx 'DOCS=main=본문:main.tex;rr=답변서:submission/review_response/review_response.tex' '$env_single'"
chk "the MAIN line disappears" "! grep -q '^MAIN=' '$env_single'"
chk "without a restart, only a hint is printed" "grep -q 'a restart is required' <<< \"\$out\" && ! grep -q 'restart limn@single-1' '$STUB_LOG'"
dl=$("$PV" doc list single-1 2>&1)
chk "doc list shows both documents" "grep -qE '^main[[:space:]]' <<< \"\$dl\" && grep -qE '^rr[[:space:]]' <<< \"\$dl\" && grep -q 'submission/review_response/review_response.tex' <<< \"\$dl\""
chk "doc add refuses a name with ';' and leaves a config that can still be read" \
    "! '$PV' doc add single-1 --doc 'x=A;B:readme.md' >/dev/null 2>&1 && '$PV' doc list single-1 >/dev/null 2>&1"
chk "doc add is rejected when it collides with an existing key" "! '$PV' doc add single-1 --doc 'rr=중복:main.tex' >/dev/null 2>&1"

: > "$STUB_LOG"
"$PV" doc add single-1 --doc 'sub=제출본 PDF:submission/submission_ready/manuscript.pdf' --restart > /dev/null 2>&1
chk "--restart restarts the unit" "grep -q 'restart limn@single-1.service' '$STUB_LOG'"
chk "the third document is reflected after restart (quoted because the name has a space)" \
    "grep -qx 'DOCS=\"main=본문:main.tex;rr=답변서:submission/review_response/review_response.tex;sub=제출본 PDF:submission/submission_ready/manuscript.pdf\"' '$env_single'"

out=$("$PV" doc remove single-1 main 2>&1)
chk "doc remove succeeds (main removed, rr/sub remain)" \
    "grep -qx 'DOCS=\"rr=답변서:submission/review_response/review_response.tex;sub=제출본 PDF:submission/submission_ready/manuscript.pdf\"' '$env_single'"
chk "without a restart, doc remove also only prints a hint" "grep -q 'a restart is required' <<< \"\$out\""
chk "removing a nonexistent key is rejected" "! '$PV' doc remove single-1 nope >/dev/null 2>&1"
"$PV" doc remove single-1 sub > /dev/null 2>&1
chk "removing the last document is refused" "! '$PV' doc remove single-1 rr >/dev/null 2>&1"
chk "refusing to remove the last document leaves DOCS unchanged" "grep -qx 'DOCS=rr=답변서:submission/review_response/review_response.tex' '$env_single'"

out=$(STUB_DIES_ON_RESTART=limn@single-1.service "$PV" doc add single-1 --doc 'nt=노트:readme.md' --restart 2>&1)
rc=$?
chk "--restart fails when the unit fails, as limn start does" \
    "[[ $rc -eq 1 ]] && grep -q 'the unit failed: journalctl --user -u limn@single-1.service' <<< \"\$out\""
rm -f "$T"/stub-state/dead.*
"$PV" doc remove single-1 nt > /dev/null 2>&1

# Three documents whose files are gone (a renamed folder, say): each can be removed although the others are missing too.
for i in 1 2 3; do
    printf 'x\n' > "$ms/gone$i.txt"
    "$PV" doc add single-1 --doc "g$i=사라짐:gone$i.txt" > /dev/null 2>&1
done
rm "$ms"/gone?.txt
out=$("$PV" doc remove single-1 g1 2>&1)
rc=$?
chk "doc remove works while another document's file is missing, and names that file" \
    "[[ $rc -eq 0 ]] && ! grep -q 'g1=' '$env_single' && grep -q 'warning: .*gone2.txt' <<< \"\$out\""
chk "...and does not advise a restart, after which no server would run" "! grep -qE 'restart|limn st(op|art)' <<< \"\$out\""
: > "$STUB_LOG"
out=$("$PV" doc remove single-1 g2 --restart 2>&1)
rc=$?
chk "...but --restart leaves the running server alone when it could not start again, and fails" \
    "[[ $rc -eq 1 ]] && ! grep -q 'g2=' '$env_single' && ! grep -q ' restart ' '$STUB_LOG' && grep -q 'not restarted.*gone3.txt' <<< \"\$out\""
out=$("$PV" doc remove single-1 g3 2>&1)
rc=$?
chk "...and removing the last missing one says nothing of the kind" \
    "[[ $rc -eq 0 ]] && ! grep -q 'warning' <<< \"\$out\" && grep -qx 'DOCS=rr=답변서:submission/review_response/review_response.tex' '$env_single'"

echo "── 9b. a config is rewritten whole, by one command at a time ──"
"$PV" add whole-t --manuscript "$ms" --label "Whole T" --main main.tex --port 19170 --ts-port 19070 --no-start > /dev/null 2>&1
env_whole="$T/src/whole-t.env"
cp "$env_whole" "$T/whole.before"
# The header's date is asked for in the middle of the writing. This one kills the shell that writes the text, the child of the
# command among its ancestors: its parent alone can be a shell in between, which bash 3.2 starts for the $(date). With
# STUB_KILLS=all it kills the whole command at once, as a power cut would.
mkdir -p "$T/killdate" "$T/slowdate"
cat > "$T/killdate/date" << 'STUB'
#!/bin/sh
[ "$STUB_KILLS" != all ] || kill -9 0
command=$(ps -o pgid= -p $$ | tr -d ' ')
writer=$$
while up=$(ps -o ppid= -p "$writer" | tr -d ' ') && [ -n "$up" ] && [ "$up" != "$command" ]; do writer=$up; done
kill -9 "$writer"
STUB
# killed_by_date <writer|all> <limn arguments> — runs limn with that date, as the first process of its own group, by which the
# stub knows it. 1 when limn failed or was killed, 0 when it did not.
killed_by_date() {
    STUB_KILLS=$1 PATH="$T/killdate:$PATH" "$PY" -c 'import subprocess, sys
sys.exit(subprocess.run(sys.argv[1:], start_new_session=True).returncode != 0)' "$PV" "${@:2}"
}
# shellcheck disable=SC2016 # the stub's own variables
printf '#!/bin/sh\nsleep 2\nexec /bin/date "$@"\n' > "$T/slowdate/date"
chmod +x "$T/killdate/date" "$T/slowdate/date"
for kills in writer all; do
    killed_by_date "$kills" doc add whole-t --doc 'nt=노트:readme.md' > "$T/whole.out" 2>&1
    rc=$?
    chk "a doc add killed while it writes fails and leaves the config as it was ($kills)" \
        "[[ $rc -ne 0 ]] && cmp -s '$env_whole' '$T/whole.before'"
    chk "...and an add killed there leaves no half config ($kills)" \
        "! killed_by_date $kills add whole-u --manuscript '$ms' --main main.tex --no-start >/dev/null 2>&1 && [[ ! -e '$T/src/whole-u.env' ]]"
    # What a failed check leaves does not fail later ones: whole-u would hold a pair of the few ports there are.
    cp "$T/whole.before" "$env_whole"
    rm -f "$T/src/whole-u.env" "$T/config/whole-u.env"
done
chmod 640 "$env_whole"
if command -v flock > /dev/null 2>&1; then
    # Both read the config long before either writes it, unless the second waits for the first.
    PATH="$T/slowdate:$PATH" "$PV" doc add whole-t --doc 'n1=하나:readme.md' > "$T/whole.1" 2>&1 &
    PATH="$T/slowdate:$PATH" "$PV" doc add whole-t --doc 'n2=둘:readme.txt' > "$T/whole.2" 2>&1 &
    wait
    chk "two doc adds at once keep both documents" "grep -q ';n1=' '$env_whole' && grep -q ';n2=' '$env_whole'"
    # A doc add that has read the config and writes it only once remove has deleted it - or, when remove waits for it, after 5 s.
    "$PV" add gone-t --manuscript "$ms" --main main.tex --port 19171 --ts-port 19071 --no-start > /dev/null 2>&1
    mkdir -p "$T/heldate"
    printf '#!/bin/sh\n: > "%s"\nfor i in 1 2 3 4 5; do [ -e "%s" ] && sleep 1; done\nexec /bin/date "$@"\n' \
        "$T/writing" "$T/src/gone-t.env" > "$T/heldate/date"
    chmod +x "$T/heldate/date"
    PATH="$T/heldate:$PATH" "$PV" doc add gone-t --doc 'n1=하나:readme.md' > "$T/gone.1" 2>&1 &
    for _ in {1..200}; do [[ -e "$T/writing" ]] && break; sleep 0.1; done
    "$PV" remove gone-t > "$T/gone.2" 2>&1
    rc=$?
    wait
    chk "remove waits for a doc add that is writing the config, so that it does not come back" \
        "[[ -e '$T/writing' && $rc -eq 0 && -z \$(ls '$T/src' '$T/config' | grep gone-t) ]]"
    # flock on a file system that has no locks, such as some NFS mounts.
    mkdir -p "$T/nolocks"
    printf '#!/bin/sh\necho "flock: 9: No locks available" >&2\nexit 71\n' > "$T/nolocks/flock"
    chmod +x "$T/nolocks/flock"
    out=$(PATH="$T/nolocks:$PATH" "$PV" add lock-t --manuscript "$ms" --main main.tex --no-start 2>&1)
    rc=$?
    chk "a config folder that takes no locks does not keep add from working, and is not taken for one another command holds" \
        "[[ $rc -eq 0 && -f '$T/src/lock-t.env' ]] && grep -q 'warning: .*cannot be locked' <<< \"\$out\" && ! grep -q 'another limn' <<< \"\$out\""
    "$PV" remove lock-t > /dev/null 2>&1
    mkdir -p "$T/badlock/.lock"
    out=$(LIMN_CONFIG_DIR="$T/badlock" LIMN_SOURCE_DIR="$T/badlock" "$PV" add lock-t --manuscript "$ms" --main main.tex --no-start 2>&1)
    rc=$?
    chk "a lock file that cannot be opened is named, not taken for one another command holds" \
        "[[ $rc -eq 1 && ! -e '$T/badlock/lock-t.env' ]] && grep -qF 'limn: could not open the lock file: $T/badlock/.lock' <<< \"\$out\" && ! grep -q 'another limn' <<< \"\$out\""
    # The readiness check of --restart can last minutes. This one adds another document while it waits.
    mkdir -p "$T/addcurl"
    printf '#!/bin/sh\n[ -e "%s" ] || { : > "%s"; "%s" doc add whole-t --doc n4=D:readme.md > "%s" 2>&1; }\nprintf 200\n' \
        "$T/added" "$T/added" "$PV" "$T/whole.4" > "$T/addcurl/curl"
    chmod +x "$T/addcurl/curl"
    out=$(PATH="$T/addcurl:$PATH" ends_in 25 "$PV" doc add whole-t --doc 'n3=셋:readme.md' --restart 2>&1)
    rc=$?
    chk "another command can change the config while --restart waits for the server" \
        "[[ $rc -eq 0 && -e '$T/added' ]] && grep -q ';n3=.*;n4=' '$env_whole'"
else
    "$PV" doc add whole-t --doc 'n1=하나:readme.md' > /dev/null 2>&1
    printf '  · no flock here — two commands at once not tested\n'
fi
chk "a rewritten config keeps its permissions and the link to its source" \
    "[[ \$(mode_of '$env_whole') == 640 && -L '$T/config/whole-t.env' && -z \$(ls '$T/src' | grep -v '\.env\$') ]]"
"$PV" remove whole-t > /dev/null 2>&1

echo "── 9c. a document an older limn registered, which the rules refuse now ──"
"$PV" add old-t --manuscript "$ms" --doc 'x=X:main.tex' --doc 'y=Text:main.tex' --port 19180 --ts-port 19080 --no-start > /dev/null 2>&1
env_old="$T/src/old-t.env"
sed 's/^DOCS=.*/DOCS="x= :main.tex;y=Text:main.tex"/' "$env_old" > "$T/old.env" && cat "$T/old.env" > "$env_old"
out=$("$PV" doc list old-t 2>&1)
rc=$?
chk "doc list shows a document with a blank name, and the ones after it" \
    "[[ $rc -eq 0 ]] && grep -qE '^x +main.tex$' <<< \"\$out\" && grep -qE '^y +Text +main.tex$' <<< \"\$out\""
chk "status and snippet name its key with the others" \
    "'$PV' status old-t 2>&1 | has -E '^  docs +2: x,y$' && '$PV' snippet old-t 2>&1 | has -F 'Docs: x,y'"
out=$("$PV" run old-t 2>&1)
rc=$?
chk "run refuses it, as the server does, and names it" "[[ $rc -eq 1 && \"\$out\" == 'limn: --doc x: display name is empty' ]]"
chk "doc add refuses another one" \
    "! '$PV' doc add old-t --doc 'z=  :main.tex' > '$T/old.out' 2>&1 && grep -qx 'limn: --doc z: display name is empty' '$T/old.out'"
cp "$env_old" "$T/old.env"
out=$("$PV" doc remove old-t y 2>&1)
rc=$?
chk "a healthy document beside it can be removed, with a warning about the one that stays" \
    "[[ $rc -eq 0 ]] && grep -qx 'DOCS=\"x= :main.tex\"' '$env_old' && grep -q 'warning: .*--doc x: display name is empty' <<< \"\$out\""
cat "$T/old.env" > "$env_old"
out=$("$PV" doc remove old-t x 2>&1)
rc=$?
chk "...and so can the one with the blank name" "[[ $rc -eq 0 ]] && grep -qx 'DOCS=y=Text:main.tex' '$env_old' && ! grep -q warning <<< \"\$out\""
"$PV" remove old-t > /dev/null 2>&1

echo "── 10. run with DOCS; MAIN/DOCS conflict; documents in list/status/snippet ──"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-1 2> "$T/docs-run.err")
rc=$?
chk "run builds four --doc arguments and no --main" \
    "[[ $rc -eq 0 ]] && grep -qx -- '--doc' <<< \"\$argv\" \
     && grep -qx 'ms=본문:main.tex' <<< \"\$argv\" \
     && grep -qx 'rr=답변서:submission/review_response/review_response.tex' <<< \"\$argv\" \
     && grep -qx 'sub=제출본 PDF:submission/submission_ready/manuscript.pdf' <<< \"\$argv\" \
     && grep -qx 'wd=넓게:wide::deep/main2.tex' <<< \"\$argv\" \
     && ! grep -qx -- '--main' <<< \"\$argv\""

printf 'MAIN=main.tex\n' >> "$T/src/docs-1.env"
chk "run refuses a config with both MAIN and DOCS" \
    "! LIMN_PRINT_ARGV=1 '$PV' run docs-1 > /dev/null 2> '$T/docs-conflict.err' && grep -q 'MAIN' '$T/docs-conflict.err'"
sed -i.bak '/^MAIN=/d' "$T/src/docs-1.env" && rm -f "$T/src/docs-1.env.bak"

lst2=$("$PV" list 2>&1)
chk "list's docs column shows 4 for docs-1" "awk '\$1==\"docs-1\"{print \$7}' <<< \"\$lst2\" | has -x 4"
st=$("$PV" status docs-1 2>&1)
chk "status shows the document count and key list" "grep -q 'docs         4: ms,rr,sub,wd' <<< \"\$st\""
snip=$("$PV" snippet docs-1 2>&1)
chk "snippet shows the doc key list, the #doc= link, and the pins.md subsection hint" \
    "grep -q 'Docs: ms,rr,sub,wd' <<< \"\$snip\" && grep -q '#doc=<key>' <<< \"\$snip\" && grep -q 'pins.md' <<< \"\$snip\""

echo "── 10b. figure build commands (DOC_BUILDS=, limn doc build, run --doc-build) ──"
mkdir -p "$ms/figs/out" "$ms/figs/tools" "$ms/.tools" "$ms/limn-state"
printf '{"format": "limn-figure-map/1"}\n' > "$ms/figs/out/figures.limnmap.json"
for f in "$ms/figs/build.sh" "$ms/.tools/build.sh" "$ms/limn-state/build.sh" "$ms/../outside.sh"; do
    printf '#!/bin/sh\n' > "$f"
    chmod 755 "$f"
done
printf '#!/bin/sh\n' > "$ms/figs/plain.sh"
chmod 644 "$ms/figs/plain.sh"
ln -s ../build.sh "$ms/figs/tools/inside"
ln -s "$ms/../outside.sh" "$ms/figs/tools/outside"
"$PV" add docs-fb --manuscript "$ms" --no-serve --doc 'ms=본문:main.tex' --doc 'fig=그림:figs::out/figures.limnmap.json' \
    --no-start > /dev/null 2>&1
env_fb="$T/src/docs-fb.env"
chk "a new instance has no DOC_BUILDS line" "! grep -q '^DOC_BUILDS=' '$env_fb'"
out=$("$PV" doc build docs-fb fig figs/build.sh 2>&1)
rc=$?
chk "doc build sets the figure document's command in DOC_BUILDS" "[[ $rc -eq 0 ]] && grep -qx 'DOC_BUILDS=fig=figs/build.sh' '$env_fb'"
chk "doc build keeps DOCS as it was" "grep -qx 'DOCS=ms=본문:main.tex;fig=그림:figs::out/figures.limnmap.json' '$env_fb'"
chk "without a restart, doc build only prints a hint" "grep -q 'a restart is required' <<< \"\$out\""
chk "doc list shows the build command next to its document" "'$PV' doc list docs-fb | has -E '^fig .*\(build: figs/build.sh\)$'"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-fb 2> "$T/docs-fb-run.err")
rc=$?
chk "run passes the command as --doc-build <key>=<path>" \
    "[[ $rc -eq 0 ]] && grep -A1 -x -- '--doc-build' <<< \"\$argv\" | has -x 'fig=figs/build.sh'"
"$PV" doc build docs-fb fig figs/tools/inside > /dev/null 2>&1
chk "setting it again replaces the entry (a link inside the tree is accepted)" "grep -qx 'DOC_BUILDS=fig=figs/tools/inside' '$env_fb'"
for bad in "ms figs/build.sh|only a figure document" \
    "nope figs/build.sh|no document has the key" \
    "fig $ms/figs/build.sh|relative to MANUSCRIPT" \
    "fig figs/plain.sh|not an executable regular file" \
    "fig figs/missing.sh|not an executable regular file" \
    "fig figs/out|not an executable regular file" \
    "fig ../outside.sh|outside MANUSCRIPT" \
    "fig figs/tools/outside|outside MANUSCRIPT" \
    "fig .tools/build.sh|dot-named part (.tools)"; do
    read -r bkey bpath <<< "${bad%%|*}"
    bout=$("$PV" doc build docs-fb "$bkey" "$bpath" 2>&1)
    brc=$?
    chk "doc build refuses $bkey=$bpath (${bad#*|}) and leaves DOC_BUILDS as it was" \
        "[[ $brc -ne 0 ]] && grep -qF -- '${bad#*|}' <<< \"\$bout\" && grep -qx 'DOC_BUILDS=fig=figs/tools/inside' '$env_fb'"
done
printf 'STATE_DIR=%s\n' "$ms/limn-state" >> "$env_fb"
bout=$("$PV" doc build docs-fb fig limn-state/build.sh 2>&1)
brc=$?
chk "doc build refuses a file inside the state dir" "[[ $brc -ne 0 ]] && grep -q 'inside the state dir' <<< \"\$bout\""
# The state dir is told by the folder itself: a link to it stands for another letter case, which only some disks open.
ln -s limn-state "$ms/state-too"
for bstate in "$ms/state-too" "$ms/LIMN-State" "$ms"; do
    [[ -d "$bstate" ]] || continue
    sed -i.bak "s|^STATE_DIR=.*|STATE_DIR=$bstate|" "$env_fb" && rm -f "${env_fb:?}.bak"
    bout=$("$PV" doc build docs-fb fig limn-state/build.sh 2>&1)
    brc=$?
    chk "doc build refuses a file inside the state dir named ${bstate##*/}" \
        "[[ $brc -ne 0 ]] && grep -q 'inside the state dir' <<< \"\$bout\""
done
sed -i.bak "s|^STATE_DIR=.*|STATE_DIR=$(dirname "$ms")|" "$env_fb" && rm -f "${env_fb:?}.bak"
chk "a state dir above the manuscript takes no file from it, as at the server" \
    "'$PV' doc build docs-fb fig figs/tools/inside > /dev/null 2>&1"
rm -f "${ms:?}/state-too"
sed -i.bak '/^STATE_DIR=/d' "$env_fb" && rm -f "${env_fb:?}.bak"
"$PV" doc add docs-fb --doc 'sub=제출본 PDF:submission/submission_ready/manuscript.pdf' > /dev/null 2>&1
chk "another doc command rewriting the config keeps DOC_BUILDS" "grep -qx 'DOC_BUILDS=fig=figs/tools/inside' '$env_fb'"
chmod 644 "$ms/figs/build.sh"
chk "run refuses a configured command that is no longer executable" \
    "! LIMN_PRINT_ARGV=1 '$PV' run docs-fb > /dev/null 2> '$T/docs-fb-bad.err' && grep -q 'not an executable regular file' '$T/docs-fb-bad.err'"
chmod 755 "$ms/figs/build.sh"
: > "$STUB_LOG"
"$PV" doc build docs-fb fig --clear --restart > /dev/null 2>&1
chk "doc build --clear removes the entry (no DOC_BUILDS line left) and --restart restarts the unit" \
    "! grep -q '^DOC_BUILDS=' '$env_fb' && grep -q 'restart limn@docs-fb.service' '$STUB_LOG'"
chk "--clear on a document without a command is refused" "! '$PV' doc build docs-fb fig --clear >/dev/null 2>&1"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-fb 2> /dev/null)
chk "without DOC_BUILDS run passes no --doc-build" "! grep -qx -- '--doc-build' <<< \"\$argv\""
"$PV" doc build docs-fb fig figs/build.sh > /dev/null 2>&1
"$PV" doc remove docs-fb fig > /dev/null 2>&1
chk "doc remove drops the removed document's build command" \
    "! grep -q '^DOC_BUILDS=' '$env_fb' && grep -qx 'DOCS=\"ms=본문:main.tex;sub=제출본 PDF:submission/submission_ready/manuscript.pdf\"' '$env_fb'"
"$PV" add single-fb --manuscript "$ms" --main main.tex --no-serve --no-start > /dev/null 2>&1
chk "doc build refuses an instance without DOCS" "! '$PV' doc build single-fb fig figs/build.sh >/dev/null 2>&1"
printf 'DOC_BUILDS=fig=figs/build.sh\n' >> "$T/src/single-fb.env"
chk "run refuses DOC_BUILDS without DOCS" \
    "! LIMN_PRINT_ARGV=1 '$PV' run single-fb > /dev/null 2> '$T/single-fb.err' && grep -q 'DOC_BUILDS needs DOCS' '$T/single-fb.err'"
# A fresh clone of a repository that commits no renders (ADR-0059 D8): fresh/out/ - the map - does not exist yet.
mkdir -p "$ms/fresh"
printf '#!/bin/sh\n' > "$ms/fresh/render.sh"
printf '#!/bin/sh\n' > "$ms/fresh/render2.sh"
chmod 755 "$ms/fresh/render.sh" "$ms/fresh/render2.sh"
docs_before=$(grep '^DOCS=' "$env_fb")
bout=$("$PV" doc add docs-fb --doc 'nf=새 그림:fresh::out/figures.limnmap.json' 2>&1)
brc=$?
chk "doc add without --build still refuses a missing figure map" \
    "[[ $brc -ne 0 ]] && grep -q 'file does not exist' <<< \"\$bout\" && grep -qxF -- '$docs_before' '$env_fb'"
bout=$("$PV" doc add docs-fb --build fresh/render.sh --doc 'nf=새 그림:fresh::out/figures.limnmap.json' 2>&1)
brc=$?
chk "doc add refuses --build before any --doc" \
    "[[ $brc -ne 0 ]] && grep -q 'follows the --doc' <<< \"\$bout\" && grep -qxF -- '$docs_before' '$env_fb'"
bout=$("$PV" doc add docs-fb --doc 'nf=새 그림:fresh::out/figures.limnmap.json' --build fresh/missing.sh 2>&1)
brc=$?
chk "doc add refuses a --build that is not an executable of the tree, writing nothing" \
    "[[ $brc -ne 0 ]] && grep -q 'not an executable regular file' <<< \"\$bout\" && grep -qxF -- '$docs_before' '$env_fb' && ! grep -q '^DOC_BUILDS=' '$env_fb'"
bout=$("$PV" doc add docs-fb --doc 'nf=새 그림:fresh/out/figures.limnmap.json' --build fresh/render.sh 2>&1)
brc=$?
chk "doc add refuses a missing map whose folder is missing too (plain form)" \
    "[[ $brc -ne 0 ]] && grep -q 'neither does its folder' <<< \"\$bout\" && grep -qxF -- '$docs_before' '$env_fb'"
bout=$("$PV" doc add docs-fb --doc 'nt=새 본문:fresh/gone.tex' --build fresh/render.sh 2>&1)
brc=$?
chk "a --build does not excuse a missing file that is not a figure map" \
    "[[ $brc -ne 0 ]] && grep -q 'file does not exist' <<< \"\$bout\" && grep -qxF -- '$docs_before' '$env_fb'"
bout=$("$PV" doc add docs-fb --doc 'nf=새 그림:fresh::out/figures.limnmap.json' --build fresh/render.sh 2>&1)
brc=$?
chk "doc add with --build accepts a figure document whose map does not exist yet, writing both entries" \
    "[[ $brc -eq 0 ]] && grep -q 'nf=새 그림:fresh::out/figures.limnmap.json' '$env_fb' && grep -qx 'DOC_BUILDS=nf=fresh/render.sh' '$env_fb' && grep -q 'build command of nf: fresh/render.sh' <<< \"\$bout\""
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-fb 2> "$T/docs-fb-fresh.err")
rc=$?
chk "run starts a fresh clone: the mapless figure document and its --doc-build are passed" \
    "[[ $rc -eq 0 ]] && grep -A1 -x -- '--doc-build' <<< \"\$argv\" | has -x 'nf=fresh/render.sh' && grep -A1 -x -- '--doc' <<< \"\$argv\" | has -x 'nf=새 그림:fresh::out/figures.limnmap.json'"
"$PV" doc build docs-fb nf fresh/render2.sh > /dev/null 2>&1
chk "doc build replaces the command of a document whose map does not exist yet" "grep -qx 'DOC_BUILDS=nf=fresh/render2.sh' '$env_fb'"
bout=$("$PV" doc build docs-fb nf --clear 2>&1)
brc=$?
chk "doc build --clear refuses to leave a mapless figure document without its command" \
    "[[ $brc -ne 0 ]] && grep -q 'file does not exist' <<< \"\$bout\" && grep -qx 'DOC_BUILDS=nf=fresh/render2.sh' '$env_fb'"
"$PV" doc remove docs-fb nf > /dev/null 2>&1
chk "doc remove drops the mapless document and its command" "! grep -q 'nf=' '$env_fb'"
rm -rf "${ms:?}/fresh"
for n in docs-fb single-fb; do "$PV" remove "$n" > /dev/null 2>&1; done
rm -rf "${ms:?}/figs/tools" "${ms:?}/figs/build.sh" "${ms:?}/figs/plain.sh" "${ms:?}/.tools" "${ms:?}/limn-state" "${ms:?}/../outside.sh"

echo "── 10c. translation pairs (PAIRS=, limn doc pair, unpair, list, run --pair) ──"
mkdir -p "$ms/pairs"
for f in ko en ja fr zh x1; do printf '\\documentclass{article}\n\\begin{document}%s\\end{document}\n' "$f" > "$ms/pairs/$f.tex"; done
printf '# notes\n' > "$ms/pairs/notes.md"
printf '%%PDF-1.4\n' > "$ms/pairs/view.pdf"
printf '{"format": "limn-figure-map/1"}\n' > "$ms/pairs/figures.limnmap.json"
printf '#!/bin/sh\n' > "$ms/pairs/build.sh"
chmod 755 "$ms/pairs/build.sh"
"$PV" add docs-pr --manuscript "$ms" --no-serve --doc 'ko=본문(한글):pairs/ko.tex' --doc 'en=본문(영어):pairs/en.tex' \
    --doc 'ja=일문:pairs/ja.tex' --doc 'fr=불문:pairs/fr.tex' --doc 'nt=메모:pairs/notes.md' --doc 'pd=PDF:pairs/view.pdf' \
    --doc 'fg=그림:pairs/figures.limnmap.json' --doc 'zh=중문:pairs/zh.tex' --no-start > /dev/null 2>&1
env_pr="$T/src/docs-pr.env"
chk "a new instance has no PAIRS line" "[[ -f '$env_pr' ]] && ! grep -q '^PAIRS=' '$env_pr'"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-pr 2> /dev/null)
chk "without PAIRS run passes no --pair" "! grep -qx -- '--pair' <<< \"\$argv\""
out=$("$PV" doc pair docs-pr ko en 2>&1)
rc=$?
chk "doc pair writes PAIRS=<source>=<translation>" "[[ $rc -eq 0 ]] && grep -qx 'PAIRS=ko=en' '$env_pr'"
chk "doc pair keeps DOCS as it was" "grep -q '^DOCS=' '$env_pr' && grep -qF 'ko=본문(한글):pairs/ko.tex;en=본문(영어):pairs/en.tex;ja=' '$env_pr'"
chk "without a restart, doc pair only prints a hint" "grep -q 'a restart is required' <<< \"\$out\""
"$PV" doc pair docs-pr ja fr > /dev/null 2>&1
chk "a second pair is appended with ';'" "grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr'"
dl=$("$PV" doc list docs-pr 2>&1)
chk "doc list shows one line per pair" "[[ \$(grep -cE '^pair ' <<< \"\$dl\") -eq 2 ]] && grep -qE '^pair +ko=en( |\$)' <<< \"\$dl\" && grep -qE '^pair +ja=fr( |\$)' <<< \"\$dl\""
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-pr 2> "$T/docs-pr-run.err")
rc=$?
chk "run passes one --pair <source>=<translation> per entry" \
    "[[ $rc -eq 0 && \$(grep -cx -- '--pair' <<< \"\$argv\") -eq 2 ]] && grep -A1 -x -- '--pair' <<< \"\$argv\" | has -x 'ko=en' && grep -A1 -x -- '--pair' <<< \"\$argv\" | has -x 'ja=fr'"
sum_pr=$(cksum < "$env_pr")
for bad in "nope en|no document has the key" \
    "ko nope|no document has the key" \
    "ko ko|different documents" \
    "nt zh|not a LaTeX document" \
    "pd zh|not a LaTeX document" \
    "fg zh|not a LaTeX document" \
    "ko ja|already in a pair" \
    "zh en|already in a pair" \
    "ko en|already in a pair"; do
    read -r bs bt <<< "${bad%%|*}"
    bout=$("$PV" doc pair docs-pr "$bs" "$bt" 2>&1)
    brc=$?
    chk "doc pair refuses $bs=$bt (${bad#*|}) and leaves the config byte-identical" \
        "[[ $brc -ne 0 ]] && grep -qF -- '${bad#*|}' <<< \"\$bout\" && [[ \"\$(cksum < '$env_pr')\" == '$sum_pr' ]]"
done
# Keys that would smuggle a second entry or a second line into the config: refused before they are joined into PAIRS.
for bad in "ko|en;ja=fr" "ko|en
ja=fr" "ko|EN" "ko|en=ja" "Ko|en"; do
    bout=$("$PV" doc pair docs-pr "${bad%%|*}" "${bad#*|}" 2>&1)
    brc=$?
    chk "doc pair refuses a malformed key (a ';' or '=' joining two entries, a newline, capitals) and leaves the config byte-identical" \
        "[[ $brc -ne 0 ]] && grep -qF 'must match [a-z0-9-]' <<< \"\$bout\" && [[ \"\$(cksum < '$env_pr')\" == '$sum_pr' ]]"
done
chk "doc pair takes a source and a translation key" "! '$PV' doc pair docs-pr ko >/dev/null 2>&1 && [[ \"\$(cksum < '$env_pr')\" == '$sum_pr' ]]"
chk "doc pair on a nonexistent instance is rejected" "! '$PV' doc pair nope ko en >/dev/null 2>&1"
bout=$("$PV" doc unpair docs-pr zh 2>&1)
brc=$?
chk "doc unpair refuses a key that is in no pair and leaves the config byte-identical" \
    "[[ $brc -ne 0 ]] && grep -q 'in no pair' <<< \"\$bout\" && [[ \"\$(cksum < '$env_pr')\" == '$sum_pr' ]]"
"$PV" doc add docs-pr --doc 'x1=추가:pairs/x1.tex' > /dev/null 2>&1
chk "doc add keeps PAIRS" "grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr' && grep -q 'x1=추가:pairs/x1.tex' '$env_pr'"
"$PV" doc remove docs-pr x1 > /dev/null 2>&1
chk "doc remove of an unpaired document keeps PAIRS" "grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr' && ! grep -q 'x1=' '$env_pr'"
"$PV" doc build docs-pr fg pairs/build.sh > /dev/null 2>&1
chk "doc build keeps PAIRS" "grep -qx 'DOC_BUILDS=fg=pairs/build.sh' '$env_pr' && grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr'"
"$PV" doc build docs-pr fg --clear > /dev/null 2>&1
chk "doc build --clear keeps PAIRS" "! grep -q '^DOC_BUILDS=' '$env_pr' && grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr'"
"$PV" start docs-pr --ignore-claims --no-serve > /dev/null 2>&1
chk "the rewrite of limn start --ignore-claims keeps PAIRS" \
    "grep -qx 'EXTRA_ARGS=\"--no-build --ignore-claims\"' '$env_pr' && grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr'"
: > "$STUB_LOG"
out=$("$PV" doc unpair docs-pr fr --restart 2>&1)
rc=$?
chk "doc unpair removes the pair by either of its keys; --restart restarts the unit" \
    "[[ $rc -eq 0 ]] && grep -qx 'PAIRS=ko=en' '$env_pr' && grep -q 'restart limn@docs-pr.service' '$STUB_LOG'"
chk "doc unpair keeps DOCS and the other pair" "grep -q 'fr=불문:pairs/fr.tex' '$env_pr' && grep -qx 'PAIRS=ko=en' '$env_pr'"
"$PV" doc pair docs-pr ja fr > /dev/null 2>&1
out=$("$PV" doc remove docs-pr fr 2>&1)
chk "doc remove of a paired document drops its pair and says so" \
    "grep -qx 'PAIRS=ko=en' '$env_pr' && ! grep -q 'fr=' '$env_pr' && grep -qF 'pair ja=fr removed' <<< \"\$out\""
"$PV" doc unpair docs-pr ko > /dev/null 2>&1
chk "unpairing the last pair leaves no PAIRS line" "! grep -q '^PAIRS=' '$env_pr'"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-pr 2> /dev/null)
chk "without pairs run passes no --pair again" "! grep -qx -- '--pair' <<< \"\$argv\""
printf 'PAIRS=ko=nt\n' >> "$env_pr"
chk "run refuses a hand-written PAIRS the rules refuse, before the server starts" \
    "! LIMN_PRINT_ARGV=1 '$PV' run docs-pr > /dev/null 2> '$T/docs-pr-bad.err' && grep -q 'not a LaTeX document' '$T/docs-pr-bad.err'"
sed -i.bak '/^PAIRS=/d' "$env_pr" && rm -f "${env_pr:?}.bak"
printf 'PAIRS=ko=en;ko=ja\n' >> "$env_pr"
chk "run refuses a hand-written PAIRS naming a document twice" \
    "! LIMN_PRINT_ARGV=1 '$PV' run docs-pr > /dev/null 2> '$T/docs-pr-bad.err' && grep -q 'already in a pair' '$T/docs-pr-bad.err'"
"$PV" add single-pr --manuscript "$ms" --main main.tex --no-serve --no-start > /dev/null 2>&1
chk "doc pair refuses an instance without DOCS" "! '$PV' doc pair single-pr main main >/dev/null 2>&1"
printf 'PAIRS=ko=en\n' >> "$T/src/single-pr.env"
chk "run refuses PAIRS without DOCS, naming both keys" \
    "! LIMN_PRINT_ARGV=1 '$PV' run single-pr > /dev/null 2> '$T/single-pr.err' && grep -q 'PAIRS needs DOCS' '$T/single-pr.err'"
for n in docs-pr single-pr; do "$PV" remove "$n" > /dev/null 2>&1; done
rm -rf "${ms:?}/pairs"

echo "── 11. default document tab auto-detection (manuscript/<round> + submission/{...}) ──"
std="$T/std-paper"
mkdir -p "$std/manuscript/1st" "$std/manuscript/2nd" "$std/manuscript/changes" \
    "$std/submission/highlights" "$std/submission/cover_letter" "$std/submission/review_response"
printf '\\documentclass{article}\n\\begin{document}v1\\end{document}\n' > "$std/manuscript/1st/main_v1.tex"
printf '\\documentclass{article}\n\\begin{document}v2\\end{document}\n' > "$std/manuscript/2nd/main_v2.tex"
: > "$std/manuscript/changes/notes.tex" # a folder that doesn't start with a number → excluded from round candidates
printf '\\documentclass{article}\n\\begin{document}hl\\end{document}\n' > "$std/submission/highlights/highlights.tex"
printf '\\documentclass{article}\n\\begin{document}cl\\end{document}\n' > "$std/submission/cover_letter/cover_letter.tex"
printf '\\documentclass{article}\n\\begin{document}rr\\end{document}\n' > "$std/submission/review_response/review_response.tex"

sug=$("$PV" doc suggest --manuscript "$std" 2>&1)
chk "doc suggest (initial stage, no reviews/): latest round (2nd) · rr excluded · hl, cl order" \
    "[[ \"\$sug\" == 'ms=본문:manuscript::2nd/main_v2.tex;hl=하이라이트:submission/highlights/highlights.tex;cl=커버레터:submission/cover_letter/cover_letter.tex' ]]"
chk "doc suggest writes nothing" "[[ ! -e '$T/src/std-paper.env' && ! -e '$std/limn.env' ]]"

mkdir -p "$std/reviews"
sug=$("$PV" doc suggest --manuscript "$std" 2>&1)
chk "doc suggest (revision stage, reviews/ present): ms, rr, hl, cl order" \
    "[[ \"\$sug\" == 'ms=본문:manuscript::2nd/main_v2.tex;rr=답변서:submission/review_response/review_response.tex;hl=하이라이트:submission/highlights/highlights.tex;cl=커버레터:submission/cover_letter/cover_letter.tex' ]]"
sug=$("$PV" doc suggest --manuscript "$std" --stage initial 2>&1)
chk "--stage initial drops rr even if reviews/ exists" \
    "[[ \"\$sug\" == 'ms=본문:manuscript::2nd/main_v2.tex;hl=하이라이트:submission/highlights/highlights.tex;cl=커버레터:submission/cover_letter/cover_letter.tex' ]]"
sug=$("$PV" doc suggest --manuscript "$std" --stage revision 2>&1)
chk "explicit --stage revision gives the same result" \
    "[[ \"\$sug\" == 'ms=본문:manuscript::2nd/main_v2.tex;rr=답변서:submission/review_response/review_response.tex;hl=하이라이트:submission/highlights/highlights.tex;cl=커버레터:submission/cover_letter/cover_letter.tex' ]]"

std2="$T/std-paper-no-optional"
mkdir -p "$std2/manuscript/1st" "$std2/submission/review_response" "$std2/reviews"
printf '\\documentclass{article}\n\\begin{document}v1\\end{document}\n' > "$std2/manuscript/1st/main.tex"
printf '\\documentclass{article}\n\\begin{document}rr\\end{document}\n' > "$std2/submission/review_response/review_response.tex"
sug=$("$PV" doc suggest --manuscript "$std2" 2>&1)
chk "missing hl/cl files just drop those tabs (only ms, rr remain)" \
    "[[ \"\$sug\" == 'ms=본문:manuscript::1st/main.tex;rr=답변서:submission/review_response/review_response.tex' ]]"

chk "doc suggest is rejected for a non-standard layout (non-standard → provide --doc by hand)" \
    "! '$PV' doc suggest --manuscript '$ms' >/dev/null 2>&1"
# The adds below give explicit --port/--ts-port because §2/§8/§9 have already used up most of the
# TS_MIN-TS_MAX (18005-18012) auto-assign pool — this avoids unrelated failures from pool exhaustion
# (this section's focus is DOCS content, not ports).
"$PV" add nonstd --manuscript "$ms" --port 19101 --ts-port 19001 --no-serve --no-start > /dev/null 2>&1
chk "add also falls back to single MAIN without --main/--doc on the same manuscript (no manuscript/<round> structure) — same as the old behavior" \
    "grep -qx 'MAIN=main.tex' '$T/src/nonstd.env' && ! grep -q '^DOCS=' '$T/src/nonstd.env'"

out=$("$PV" add std-auto --manuscript "$std" --port 19102 --ts-port 19002 --no-serve --no-start 2>&1)
rc=$?
env_std="$T/src/std-auto.env"
chk "add auto-detects the standard layout without --doc/--main" "[[ $rc -eq 0 ]]"
chk "prints the auto-detected result line by line" \
    "grep -q 'auto-detected documents:' <<< \"\$out\" && grep -qF '  ms=본문:manuscript::2nd/main_v2.tex' <<< \"\$out\" && grep -qF '  rr=답변서:submission/review_response/review_response.tex' <<< \"\$out\""
chk "DOCS is stored in ms, rr, hl, cl order" \
    "grep -qx 'DOCS=ms=본문:manuscript::2nd/main_v2.tex;rr=답변서:submission/review_response/review_response.tex;hl=하이라이트:submission/highlights/highlights.tex;cl=커버레터:submission/cover_letter/cover_letter.tex' '$env_std'"
chk "the auto-detect path also leaves no MAIN line" "! grep -q '^MAIN=' '$env_std'"

# The root document makes falling back from a broken round scan look like a successful registration.
scan_ms="$T/scan-paper"
mkdir -p "$scan_ms/manuscript/2nd"
printf '%s\n' '\documentclass{article}' > "$scan_ms/other.tex"
printf '%s\n' '\documentclass{article}' > "$scan_ms/manuscript/2nd/paper.tex"
printf '%s\n' '\documentclass{article}' > "$scan_ms/manuscript/2nd/unreadable.tex"
chmod 000 "$scan_ms/manuscript/2nd/unreadable.tex"
if [[ ! -r "$scan_ms/manuscript/2nd/unreadable.tex" ]]; then
    out=$("$PV" add scan-readable --manuscript "$scan_ms" --port 19429 --ts-port 19329 --no-start 2>&1)
    rc=$?
    chk "an unreadable sibling does not hide the readable round main" \
        "[[ $rc -eq 0 ]] && grep -qx 'DOCS=ms=본문:manuscript::2nd/paper.tex' '$T/src/scan-readable.env' && ! grep -q 'PermissionError' <<< \"\$out\""
else
    printf '  · this user can read mode-000 files — skipping the unreadable sibling check\n'
fi

cat > "$T/bin/python-scan-fails" << 'STUB'
#!/usr/bin/env bash
if [[ "$1" == -I && "$2" == -c && "$3" == *'from limn.administration.serve_documents import detect_main'* && "$5" == "$SCAN_FAIL_MODE" ]]; then
    printf 'scanner interpreter failed\n' >&2
    exit 23
fi
exec "$PY" "$@"
STUB
chmod +x "$T/bin/python-scan-fails"
out=$(SCAN_FAIL_MODE=candidates LIMN_PYTHON="$T/bin/python-scan-fails" \
    "$PV" add scan-broken --manuscript "$scan_ms" --port 19430 --ts-port 19330 --no-start 2>&1)
rc=$?
chk "a failed round scanner stops registration before writing a config" \
    "[[ $rc -ne 0 && ! -e '$T/src/scan-broken.env' && ! -e '$T/config/scan-broken.env' ]] && grep -q 'automatic main .* detection failed' <<< \"\$out\""
out=$(SCAN_FAIL_MODE=one LIMN_PYTHON="$T/bin/python-scan-fails" \
    "$PV" add scan-broken-root --manuscript "$ms" --port 19431 --ts-port 19331 --no-start 2>&1)
rc=$?
chk "a failed top-level scanner stops registration before writing a config" \
    "[[ $rc -ne 0 && ! -e '$T/src/scan-broken-root.env' && ! -e '$T/config/scan-broken-root.env' ]] && grep -q 'automatic main .* detection failed' <<< \"\$out\""

out=$("$PV" add std-explicit --manuscript "$std" --port 19103 --ts-port 19003 --no-serve --no-start \
    --doc 'x=문서:submission/highlights/highlights.tex' 2>&1)
chk "an explicit --doc skips auto-detection" "grep -qx 'DOCS=x=문서:submission/highlights/highlights.tex' '$T/src/std-explicit.env'"
chk "the explicit --doc path doesn't print 'auto-detected documents:'" "! grep -q 'auto-detected documents:' <<< \"\$out\""

chk "--stage is only allowed for auto-detection without --doc/--main (rejected together with explicit --main)" \
    "! '$PV' add std-bad --manuscript '$std' --main manuscript/2nd/main_v2.tex --stage initial --no-start >/dev/null 2>&1"

echo "── 12. when there are multiple body candidates inside a round folder: git commit time → mtime → fail on tie ──"
GITBIN=$(command -v git || true)
if [[ -z "$GITBIN" ]]; then
    printf '  · git not found — skipping section 12\n'
else
    # 12a. outside a git repo (untracked): picked by mtime.
    mt="$T/mtime-tie"
    mkdir -p "$mt/manuscript/1st"
    printf '\\documentclass{article}\n\\begin{document}old\\end{document}\n' > "$mt/manuscript/1st/old.tex"
    printf '\\documentclass{article}\n\\begin{document}new\\end{document}\n' > "$mt/manuscript/1st/new.tex"
    touch -d '2020-01-01 00:00:00' "$mt/manuscript/1st/old.tex" 2> /dev/null || touch -t 202001010000 "$mt/manuscript/1st/old.tex"
    touch -d '2024-01-01 00:00:00' "$mt/manuscript/1st/new.tex" 2> /dev/null || touch -t 202401010000 "$mt/manuscript/1st/new.tex"
    sug=$("$PV" doc suggest --manuscript "$mt" 2>&1)
    chk "outside a git repo (untracked), picks the candidate with the more recent mtime" \
        "[[ \"\$sug\" == 'ms=본문:manuscript::1st/new.tex' ]]"

    # 12b. inside a git repo: even with mtime faked the other way, git commit time wins.
    gt="$T/git-tie"
    mkdir -p "$gt/manuscript/1st"
    printf '\\documentclass{article}\n\\begin{document}a\\end{document}\n' > "$gt/manuscript/1st/a.tex"
    printf '\\documentclass{article}\n\\begin{document}b\\end{document}\n' > "$gt/manuscript/1st/b.tex"
    (
        cd "$gt" && "$GITBIN" init -q && "$GITBIN" config user.email t@t && "$GITBIN" config user.name t \
            && "$GITBIN" add manuscript/1st/a.tex \
            && GIT_AUTHOR_DATE='2020-01-01T00:00:00' GIT_COMMITTER_DATE='2020-01-01T00:00:00' "$GITBIN" commit -q -m a \
            && "$GITBIN" add manuscript/1st/b.tex \
            && GIT_AUTHOR_DATE='2024-01-01T00:00:00' GIT_COMMITTER_DATE='2024-01-01T00:00:00' "$GITBIN" commit -q -m b
    ) > /dev/null 2>&1
    # mtime is reversed: a.tex is faked to look more recent — git commit time (b is more recent) must win.
    touch -d '2030-01-01 00:00:00' "$gt/manuscript/1st/a.tex" 2> /dev/null || touch -t 203001010000 "$gt/manuscript/1st/a.tex"
    sug=$("$PV" doc suggest --manuscript "$gt" 2>&1)
    chk "git commit time takes priority over mtime (picks b.tex, the more recently committed, even though mtime says a.tex is newer)" \
        "[[ \"\$sug\" == 'ms=본문:manuscript::1st/b.tex' ]]"

    # 12c. added together in the same commit, so even the commit times tie — fails instead of guessing.
    tie="$T/git-equal"
    mkdir -p "$tie/manuscript/1st"
    printf '\\documentclass{article}\n\\begin{document}x\\end{document}\n' > "$tie/manuscript/1st/x.tex"
    printf '\\documentclass{article}\n\\begin{document}y\\end{document}\n' > "$tie/manuscript/1st/y.tex"
    (
        cd "$tie" && "$GITBIN" init -q && "$GITBIN" config user.email t@t && "$GITBIN" config user.name t \
            && "$GITBIN" add manuscript/1st/x.tex manuscript/1st/y.tex \
            && GIT_AUTHOR_DATE='2022-01-01T00:00:00' GIT_COMMITTER_DATE='2022-01-01T00:00:00' "$GITBIN" commit -q -m both
    ) > /dev/null 2>&1
    err=$("$PV" doc suggest --manuscript "$tie" 2>&1)
    rc=$?
    chk "exits non-zero instead of guessing when even the commit times tie (doc suggest)" "[[ $rc -ne 0 ]]"
    chk "the failure message shows both candidate filenames" "grep -q 'x.tex' <<< \"\$err\" && grep -q 'y.tex' <<< \"\$err\""
    chk "the failure message points to --doc" "grep -q -- '--doc' <<< \"\$err\""

    out=$("$PV" add git-equal --manuscript "$tie" --port 19104 --ts-port 19004 --no-serve --no-start 2>&1)
    rc=$?
    chk "add also fails on a tie and leaves no config behind" "[[ $rc -ne 0 ]] && [[ ! -e '$T/src/git-equal.env' ]]"
    chk "add's failure message also shows the candidates and points to --doc" "grep -q 'x.tex' <<< \"\$out\" && grep -q 'y.tex' <<< \"\$out\" && grep -q -- '--doc' <<< \"\$out\""
    # A .tex at the top of the folder is not the manuscript the round folder holds, so it does not settle the tie.
    cp "$tie/manuscript/1st/x.tex" "$tie/slides.tex"
    out=$("$PV" add git-equal --manuscript "$tie" --port 19104 --ts-port 19004 --no-serve --no-start 2>&1)
    rc=$?
    chk "...and it does not register a .tex outside the round folder in place of the two" \
        "[[ $rc -ne 0 ]] && [[ ! -e '$T/src/git-equal.env' ]] && [[ \$(grep -c '^limn: ' <<< \"\$out\") -eq 1 ]]"
fi

echo "── 13. access control keys (v0.2): AUTH, AGENT_LOOPBACK, BIND, … → server flags ──"
# A v0.1-style config written by hand (no access keys) must give exactly the v0.1 argv.
mkdir -p "$T/data/v01"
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
argv=$(LIMN_PRINT_ARGV=1 "$PV" run v01 2> "$T/v01.err")
want=$(printf '%s\n' "$PY" "$ROOT/src/limn/server.py" --manuscript "$ms" --port 19130 --state-dir "$T/data/v01" \
    --main main.tex --git-pull --label "Paper V" --no-build)
chk "a v0.1 config (no access keys) yields exactly the v0.1 argv" "[[ \"\$argv\" == \"\$want\" ]]"

acc="$T/config/acc.env"
cp "$T/config/v01.env" "$acc"
sed -i.bak 's#^STATE_DIR=.*#STATE_DIR='"$T"'/data/acc#' "$acc" && rm -f "$acc.bak"
cat >> "$acc" << 'EOF'
AUTH=trusted-proxy
AGENT_LOOPBACK=0
BIND=0.0.0.0
PUBLIC_HOSTS=limn.example.com,alt.example.com:8443
TRUSTED_PROXIES=10.0.0.5,::1
PROXY_USER_HEADER=X-Auth-User
PROXY_NAME_HEADER=X-Auth-Name
PROXY_EMAIL_HEADER=X-Auth-Email
MEMBERS_ONLY=1
LOCAL_USER=alice
EOF
argv=$(LIMN_PRINT_ARGV=1 "$PV" run acc 2> "$T/acc.err")
rc=$?
pair() { grep -A1 -x -- "$1" <<< "$argv" | sed -n 2p; }
chk "run with access keys succeeds" "[[ $rc -eq 0 ]]"
chk "AUTH → --auth" "[[ \$(pair --auth) == trusted-proxy ]]"
chk "AGENT_LOOPBACK=0 → --no-agent-loopback" "grep -qx -- '--no-agent-loopback' <<< \"\$argv\" && ! grep -qx -- '--agent-loopback' <<< \"\$argv\""
chk "BIND → --bind" "[[ \$(pair --bind) == 0.0.0.0 ]]"
chk "PUBLIC_HOSTS → --public-host" "[[ \$(pair --public-host) == 'limn.example.com,alt.example.com:8443' ]]"
chk "TRUSTED_PROXIES → --trusted-proxies" "[[ \$(pair --trusted-proxies) == '10.0.0.5,::1' ]]"
chk "PROXY_*_HEADER → the header flags" "[[ \$(pair --proxy-user-header) == X-Auth-User && \$(pair --proxy-name-header) == X-Auth-Name && \$(pair --proxy-email-header) == X-Auth-Email ]]"
chk "MEMBERS_ONLY=1 → --members-only" "grep -qx -- '--members-only' <<< \"\$argv\""
chk "LOCAL_USER → --local-user" "[[ \$(pair --local-user) == alice ]]"
chk "the packaged server accepts every access flag run builds" \
    "\"$PY\" '$ROOT/src/limn/server.py' --help > '$T/help.txt' && for f in --auth --no-agent-loopback --agent-loopback --tailnet-agent --bind --public-host --trusted-proxies --proxy-user-header --proxy-name-header --proxy-email-header --members-only --local-user --i-know-this-is-insecure; do grep -q -- \"\$f\" '$T/help.txt' || exit 1; done"

badrun() { # badrun <label> <KEY=VALUE lines...> — the v0.1 config plus these lines must be refused with a message
    local label=$1
    shift
    cp "$T/config/v01.env" "$T/config/bad.env"
    printf '%s\n' "$@" >> "$T/config/bad.env"
    chk "$label" "! LIMN_PRINT_ARGV=1 '$PV' run bad > /dev/null 2> '$T/bad.err' && grep -q . '$T/bad.err'"
}
badrun "rejects an unknown AUTH" "AUTH=oidc"
badrun "rejects AGENT_LOOPBACK other than 0/1" "AGENT_LOOPBACK=yes"
badrun "rejects MEMBERS_ONLY other than 0/1" "MEMBERS_ONLY=true"
badrun "rejects a BIND that is not an IP address" "BIND=example.com"
badrun "refuses a non-loopback BIND without AUTH=trusted-proxy (no restart loop)" "BIND=0.0.0.0"
badrun "refuses AGENT_LOOPBACK=1 under AUTH=local" "AUTH=local" "AGENT_LOOPBACK=1"
badrun "refuses AGENT_LOOPBACK=1 with a non-loopback BIND" "AUTH=trusted-proxy" "BIND=0.0.0.0" "AGENT_LOOPBACK=1"
badrun "rejects TAILNET_AGENT other than 0/1" "TAILNET_AGENT=on"
badrun "refuses TAILNET_AGENT=1 with AGENT_LOOPBACK=0" "TAILNET_AGENT=1" "AGENT_LOOPBACK=0"
badrun "refuses TAILNET_AGENT=1 under AUTH=local" "AUTH=local" "TAILNET_AGENT=1"
badrun "rejects a malformed PUBLIC_HOSTS" "PUBLIC_HOSTS=https://x.example.com/"
badrun "rejects a malformed TRUSTED_PROXIES" "TRUSTED_PROXIES=proxy.example.com"
badrun "rejects a malformed proxy header name" "PROXY_USER_HEADER=X User"
badrun "rejects a UI_LANG other than ko|en (like ACCENT)" "UI_LANG=fr"
cp "$T/config/v01.env" "$T/config/insec.env"
printf 'BIND=0.0.0.0\nEXTRA_ARGS="--no-build --i-know-this-is-insecure"\n' >> "$T/config/insec.env"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run insec 2> /dev/null)
chk "a non-loopback BIND is accepted with --i-know-this-is-insecure in EXTRA_ARGS" "grep -qx -- '--i-know-this-is-insecure' <<< \"\$argv\" && [[ \$(grep -A1 -x -- --bind <<< \"\$argv\" | sed -n 2p) == 0.0.0.0 ]]"
cp "$T/config/v01.env" "$T/config/lb1.env"
printf 'AGENT_LOOPBACK=1\n' >> "$T/config/lb1.env"
chk "AGENT_LOOPBACK=1 → --agent-loopback (tailscale, loopback)" "LIMN_PRINT_ARGV=1 '$PV' run lb1 2>/dev/null | has -x -- '--agent-loopback'"
cp "$T/config/v01.env" "$T/config/tn1.env"
printf 'TAILNET_AGENT=1\n' >> "$T/config/tn1.env"
chk "TAILNET_AGENT=1 → --tailnet-agent (v0.2.1 opt-in)" "LIMN_PRINT_ARGV=1 '$PV' run tn1 2>/dev/null | has -x -- '--tailnet-agent'"
chk "a v0.1 config adds no --tailnet-agent" "! LIMN_PRINT_ARGV=1 '$PV' run v01 2>/dev/null | has -- '--tailnet-agent'"

"$PV" add acc-add --manuscript "$ms" --port 19131 --ts-port 19031 --auth local --no-serve --no-start > /dev/null 2>&1
chk "add --auth local writes AUTH=local" "grep -qx 'AUTH=local' '$T/src/acc-add.env'"
chk "add without --auth writes no AUTH line (server default = tailscale)" "! grep -q '^AUTH=' '$T/src/nonstd.env'"
chk "add rejects an unknown --auth" "! '$PV' add acc-bad --manuscript '$ms' --port 19132 --ts-port 19032 --auth oidc --no-start >/dev/null 2>&1 && [[ ! -e '$T/src/acc-bad.env' ]]"
chk "add --auth local refuses tailscale serve (no browser could open the viewer through it)" \
    "! '$PV' add acc-ser --manuscript '$ms' --port 19133 --ts-port 19033 --auth local >/dev/null 2>&1 && [[ ! -e '$T/src/acc-ser.env' ]]"
chk "start refuses to serve an AUTH=local instance" "! '$PV' start acc-add > /dev/null 2> '$T/acc-start.err' && grep -q 'answers 403' '$T/acc-start.err' && ! grep -q 'serve --bg' '$STUB_LOG'"
"$PV" doc add acc-add --doc 'rr=답변서:submission/review_response/review_response.tex' > /dev/null 2>&1
chk "doc add keeps the access keys when it rewrites the config" "grep -qx 'AUTH=local' '$T/src/acc-add.env' && grep -q '^DOCS=' '$T/src/acc-add.env'"

"$PV" add ui-a --manuscript "$ms" --port 19141 --ts-port 19041 --ui-lang en --no-serve --no-start > /dev/null 2>&1
chk "add --ui-lang en writes UI_LANG=en" "grep -qx 'UI_LANG=en' '$T/src/ui-a.env'"
chk "add without --ui-lang writes no UI_LANG line (the browser's language decides)" "! grep -q '^UI_LANG=' '$T/src/acc-add.env'"
sed -i.bak 's#^UI_LANG=.*#UI_LANG=ko#' "$T/src/ui-a.env" && rm -f "$T/src/ui-a.env.bak"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run ui-a 2> /dev/null)
chk "UI_LANG=ko → --ui-lang ko" "[[ \$(grep -A1 -x -- --ui-lang <<< \"\$argv\" | sed -n 2p) == ko ]]"
chk "the packaged server accepts --ui-lang" "\"$PY\" '$ROOT/src/limn/server.py' --help | has -- '--ui-lang'"
"$PV" doc add ui-a --doc 'rr=답변서:submission/review_response/review_response.tex' > /dev/null 2>&1
chk "doc add keeps UI_LANG when it rewrites the config" "grep -qx 'UI_LANG=ko' '$T/src/ui-a.env' && grep -q '^DOCS=' '$T/src/ui-a.env'"

echo "── 14. limn token / limn member resolve the instance's state dir ──"
tok=$("$PV" token create v01 --name ci 2> "$T/tok.err")
chk "token create prints the token on stdout only" "[[ \"\$tok\" == limn_* && \$(wc -l <<< \"\$tok\") -eq 1 ]]"
chk "the token lands in STATE_DIR from the config, hashed and 0600" \
    "[[ -f '$T/data/v01/tokens.json' && \$(mode_of '$T/data/v01/tokens.json') == 600 ]] && ! grep -qF \"\$tok\" '$T/data/v01/tokens.json' && grep -q '\"name\": \"ci\"' '$T/data/v01/tokens.json'"
chk "token list shows the name, never the token" "'$PV' token list v01 | has ' ci ' && ! '$PV' token list v01 | has -F \"\$tok\""
chk "token revoke by name" "'$PV' token revoke v01 ci >/dev/null && ! grep -q '\"name\": \"ci\"' '$T/data/v01/tokens.json'"
chk "token on an unknown instance fails" "! '$PV' token list nope >/dev/null 2>&1"
chk "member add/role/list via the instance name" \
    "'$PV' member add v01 alice@example.com --role viewer >/dev/null && '$PV' member role v01 alice@example.com editor >/dev/null && '$PV' member list v01 | has -E '^alice@example.com +editor'"
chk "member remove" "'$PV' member remove v01 alice@example.com >/dev/null && ! grep -q alice '$T/data/v01/people.json'"
chk "--state-dir instead of an instance" "'$PV' member add --state-dir '$T/data/plain' bob@example.com >/dev/null && grep -q bob@example.com '$T/data/plain/people.json'"
"$PV" help > "$T/help.out" 2>&1
chk "limn help lists token and member" "grep -q 'limn token create' '$T/help.out' && grep -q 'limn member add' '$T/help.out' && grep -q -- '--auth' '$T/help.out'"

echo "── 15. token file (ADR-0007): path, run's LIMN_AGENT_TOKEN_FILE, status with BSD stat ──"
chk "token path prints <config dir>/<name>.token" "[[ \$('$PV' token path v01) == '$T/config/v01.token' ]]"
printf '%s\n' 'import os, sys' \
    'print("token-file=" + os.environ.get("LIMN_AGENT_TOKEN_FILE", "(unset)"))' \
    'print("argv=" + " ".join(sys.argv[1:]))' > "$T/fake-server.py"
out=$(LIMN_SERVER="$T/fake-server.py" "$PV" run v01 2>&1)
chk "run hands the server the token file path in LIMN_AGENT_TOKEN_FILE" "grep -qx 'token-file=$T/config/v01.token' <<< \"\$out\""
chk "...and adds no flag for it (a v0.1 config keeps the v0.1 argv)" "! grep -q -- '--agent-token-file' <<< \"\$out\""
# A BSD/macOS-style stat (no -c; -f takes %Lp %u %m) in front of the real one: the token file checks must still work.
mkdir -p "$T/bsd"
cat > "$T/bsd/stat" << 'STUB'
#!/usr/bin/env bash
[[ "$1" == -f ]] || { echo "stat: illegal option -- ${1#-}" >&2; exit 1; }
exec "$PY" -c 'import os, sys
st = os.stat(sys.argv[2])
print(sys.argv[1].replace("%Lp", "%o" % (st.st_mode & 0o7777)).replace("%u", str(st.st_uid)).replace("%m", str(int(st.st_mtime))))' "$2" "$3"
STUB
chmod +x "$T/bsd/stat"
tokf="$T/config/v01.token"
"$PV" token create v01 --name local --save > /dev/null 2>&1
chk "token create --save writes the token file 0600" "[[ \$(mode_of '$tokf') == 600 ]]"
out=$(PATH="$T/bsd:$PATH" "$PV" status v01 2>&1)
chk "status accepts a 0600 token file (BSD stat), and sends it to no one: nothing of ours listens on the port" \
    "grep -q 'not sent: no process of this account listens' <<< \"\$out\" && ! grep -q 'not using it' <<< \"\$out\""
chmod 640 "$tokf"
out=$(PATH="$T/bsd:$PATH" "$PV" status v01 2>&1)
chk "status refuses a token file open to the group (BSD stat)" "grep -q 'open to group or others (mode 640)' <<< \"\$out\" && grep -q 'chmod 600' <<< \"\$out\""
chmod 600 "$tokf"
out=$(PATH="$T/bsd:$PATH" "$PV" token revoke v01 local 2>&1)
chk "revoking the saved token removes its file" "[[ ! -e '$tokf' ]] && grep -q 'removed' <<< \"\$out\""

echo "── 15b. document claims (ADR-0058): add, doc add, doc build, start and run follow .limn/claims.json ──"
# Limn prints claims files by their real path; macOS's temp folder is behind a symlink (/var -> /private/var).
TR=$(cd "$T" && pwd -P)
# A repository (a folder holding .git with a HEAD, as limn looks for it) whose manuscript folder paper holds two documents.
cr="$TR/claims/repo"
mkdir -p "$cr/.git" "$cr/paper" "$cr/.limn"
echo 'ref: refs/heads/main' > "$cr/.git/HEAD"
printf '\\documentclass{article}\n\\begin{document}x\\end{document}\n' > "$cr/paper/main.tex"
printf '\\section{Response}\n' > "$cr/paper/review.tex" # not a main: add detects main.tex alone
# claim <url> <document...> — the repository's claims file: url serves the documents.
claim() {
    local url=$1 docs="" d
    shift
    for d; do docs="$docs${docs:+, }\"$d\""; done
    printf '{"format": "limn-claims/1", "instances": [{"url": "%s", "label": "Paper", "documents": [%s]}]}\n' \
        "$url" "$docs" > "$cr/.limn/claims.json"
}
claim "https://host.example.ts.net:18011/" paper/main.tex
"$PV" add cl-a --manuscript "$cr/paper" --port 19121 --ts-port 19021 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "add refuses a document another instance claims, naming its URL, label and what to do" \
    "[[ $rc -ne 0 ]] && grep -qF \"limn: refusing to add 'cl-a'\" '$T/cl.err' && grep -qF 'paper/main.tex (main): claimed by https://host.example.ts.net:18011/ (Paper)' '$T/cl.err' && grep -q 'limn doc add' '$T/cl.err' && grep -q 'ask its owner' '$T/cl.err' && grep -q 'pull request' '$T/cl.err'"
chk "...and leaves no config behind" "[[ ! -e '$T/src/cl-a.env' && ! -e '$T/config/cl-a.env' ]]"
"$PV" add cl-a --manuscript "$cr/paper" --port 19121 --ts-port 19021 --no-start --ignore-claims > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "add --ignore-claims warns loudly and goes on" "[[ $rc -eq 0 ]] && grep -q 'WARNING: --ignore-claims' '$T/cl.err'"
chk "...and keeps the override in EXTRA_ARGS for the server's restarts" "grep -qx 'EXTRA_ARGS=\"--no-build --ignore-claims\"' '$T/src/cl-a.env'"
out=$("$PV" status cl-a 2>&1)
chk "status names the claims file, the override and who serves each document" \
    "grep -qF 'claims       $cr/.limn/claims.json (ignored: --ignore-claims)' <<< \"\$out\" && grep -qE 'main +claimed by https://host.example.ts.net:18011/ \\(Paper\\)' <<< \"\$out\""

claim "https://host.example.ts.net:18011/" paper/review.tex
"$PV" add cl-b --manuscript "$cr/paper" --port 19122 --ts-port 19022 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "an unclaimed document is added as before, without a warning" "[[ $rc -eq 0 ]] && ! grep -q 'claim' '$T/cl.err'"
chk "add says to commit the claim" "grep -qF \"claim   commit this instance's entry to $cr/.limn/claims.json\" '$T/cl.out'"
chk "the snippet tells agents to read .limn/claims.json first" "grep -qF 'read \`.limn/claims.json\`' '$T/cl.out'"
chk "the snippet prints the entry to add, with this instance's tailnet URL" \
    "grep -qF 'Add this entry to \"instances\" in $cr/.limn/claims.json' '$T/cl.out' && grep -qF '\"url\": \"https://box.tail0000.ts.net:19022/\"' '$T/cl.out' && grep -qF '\"paper/main.tex\"' '$T/cl.out'"
cp "$T/src/cl-b.env" "$T/cl-b.before"
"$PV" doc add cl-b --doc 'rr=Response:review.tex' > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "doc add refuses a document another instance claims" "[[ $rc -ne 0 ]] && grep -qF \"refusing to add documents to 'cl-b'\" '$T/cl.err' && grep -qF 'paper/review.tex (rr)' '$T/cl.err'"
chk "...and leaves the config as it was" "cmp -s '$T/src/cl-b.env' '$T/cl-b.before'"
"$PV" doc add cl-b --doc 'rr=Response:review.tex' --ignore-claims > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "doc add --ignore-claims warns, adds the document and keeps the override" \
    "[[ $rc -eq 0 ]] && grep -q 'WARNING: --ignore-claims' '$T/cl.err' && grep -q '^DOCS=' '$T/src/cl-b.env' && grep -qx 'EXTRA_ARGS=\"--no-build --ignore-claims\"' '$T/src/cl-b.env'"

"$PV" add cl-c --manuscript "$cr/paper" --port 19123 --ts-port 19023 --no-start > /dev/null 2>&1
claim "https://host.example.ts.net:18011/" paper/main.tex
: > "$STUB_LOG"
"$PV" start cl-c --no-serve > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "start refuses before the unit is enabled once the document is claimed elsewhere" \
    "[[ $rc -ne 0 ]] && grep -qF \"refusing to start 'cl-c'\" '$T/cl.err' && ! grep -q 'enable limn@cl-c' '$STUB_LOG'"
"$PV" start cl-c --ignore-claims --no-serve > "$T/cl.out" 2> "$T/cl.err"
chk "start --ignore-claims warns, starts and keeps the override (MAIN kept)" \
    "grep -q 'WARNING: --ignore-claims' '$T/cl.err' && grep -q 'enable limn@cl-c' '$STUB_LOG' && grep -qx 'EXTRA_ARGS=\"--no-build --ignore-claims\"' '$T/src/cl-c.env' && grep -qx 'MAIN=main.tex' '$T/src/cl-c.env'"
chk "start takes its flags in any order and refuses an unknown one" "! '$PV' start cl-c --bogus >/dev/null 2>&1"

claim "https://box.tail0000.ts.net:19022/" paper/main.tex
"$PV" add cl-d --manuscript "$cr/paper" --port 19124 --ts-port 19024 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "a document claimed by another instance on this machine names it" \
    "[[ $rc -ne 0 ]] && grep -qF \"instance 'cl-b' on this machine\" '$T/cl.err' && grep -qF \"Use instance 'cl-b' instead (limn start cl-b)\" '$T/cl.err'"

claim "https://box.tail0000.ts.net:19025/" paper/main.tex
"$PV" add cl-e --manuscript "$cr/paper" --port 19125 --ts-port 19025 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "the claimed instance is added by its tailnet URL" "[[ $rc -eq 0 ]] && ! grep -q 'claim' '$T/cl.err'"
chk "...its snippet says the claim is complete, and add asks for no commit" \
    "grep -q 'already claims every document of this instance for https://box.tail0000.ts.net:19025/' '$T/cl.out' && ! grep -q '^claim   commit' '$T/cl.out'"
out=$("$PV" status cl-e 2>&1)
chk "status shows the document claimed by this instance" "grep -qE 'main +claimed by this instance' <<< \"\$out\""
printf '%s\n' 'import os, sys' \
    'print("instance-url=" + os.environ.get("LIMN_INSTANCE_URL", "(unset)"))' \
    'print("argv=" + " ".join(sys.argv[1:]))' > "$T/fake-claims-server.py"
out=$(LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
chk "run hands the server its tailnet URL in LIMN_INSTANCE_URL, not as a flag" \
    "grep -qx 'instance-url=https://box.tail0000.ts.net:19025/' <<< \"\$out\" && ! grep -q -- '--instance-url' <<< \"\$out\""
chk "...with no recorded-name note while tailscale answers" "! grep -q '^instance ' <<< \"\$out\""
hr="$T/config/tailnet-host"
chk "the tailnet name tailscale gave is recorded in the config folder with this machine - not in LIMN_SOURCE_DIR, not in the config" \
    "grep -qx 'TS_HOST=box.tail0000.ts.net' '$hr' && grep -qxF \"MACHINE=\$(uname -n)\" '$hr' && [[ ! -e '$T/src/tailnet-host' ]] && ! grep -q TS_HOST '$T/src/cl-e.env'"
# The instance boots before tailscale answers: run falls back to the recorded name.
out=$(STUB_TS_DOWN=1 LIMN_INSTANCE_URL=https://stale.example.ts.net/ LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
chk "while tailscale does not answer, run hands the server the URL from the recorded name and says so in the startup log" \
    "grep -qx 'instance-url=https://box.tail0000.ts.net:19025/' <<< \"\$out\" && grep -qxF 'instance    https://box.tail0000.ts.net:19025/ - tailscale does not answer, so from the tailnet name recorded in $hr' <<< \"\$out\""
out=$(STUB_TS_DOWN=1 "$PV" status cl-e 2>&1)
chk "...and status still shows the document claimed by this instance" "grep -qE 'main +claimed by this instance' <<< \"\$out\""
printf 'TS_HOST=other.tail0000.ts.net\nMACHINE=not-%s\n' "$(uname -n)" > "$hr"
out=$(STUB_TS_DOWN=1 LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
chk "a name recorded on another machine (a copied config folder) is not used" "grep -qx 'instance-url=(unset)' <<< \"\$out\""
printf 'TS_HOST=bad_name\nMACHINE=%s\n' "$(uname -n)" > "$hr"
out=$(STUB_TS_DOWN=1 LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
chk "...nor a recorded value that is not a host name" "grep -qx 'instance-url=(unset)' <<< \"\$out\""
"$PV" url cl-e > /dev/null 2>&1
chk "a command that asks tailscale rewrites the record when it differs" \
    "grep -qx 'TS_HOST=box.tail0000.ts.net' '$hr' && grep -qxF \"MACHINE=\$(uname -n)\" '$hr'"
rm -f "${hr:?}"
out=$(STUB_TS_DOWN=1 LIMN_INSTANCE_URL=https://stale.example.ts.net/ LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
chk "with neither tailscale nor a recorded name, run unsets LIMN_INSTANCE_URL and prints no note" \
    "grep -qx 'instance-url=(unset)' <<< \"\$out\" && ! grep -q '^instance ' <<< \"\$out\""
to=()
command -v timeout > /dev/null 2>&1 && to=(timeout 60)
STUB_TS_DOWN=1 "${to[@]+"${to[@]}"}" "$PV" run cl-e > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "...so the real server refuses the document claimed by this instance's URL, which it cannot know (status 1: restarted until it can)" \
    "[[ $rc -eq 1 ]] && grep -q 'limn: refusing to start: a document is claimed' '$T/cl.err' && [[ ! -e '$hr' ]]"

# limn run asks tailscale only when a repository of its documents has a claims file, and never waits long.
"$PV" url cl-e > /dev/null 2>&1
: > "$STUB_LOG"
SECONDS=0
out=$(STUB_TS_HANG=1 LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
took=$SECONDS
chk "a tailscale that never answers holds run up for a few seconds at most, then the recorded name is used" \
    "[[ $took -lt 10 ]] && grep -qx 'instance-url=https://box.tail0000.ts.net:19025/' <<< \"\$out\" && grep -q '^instance ' <<< \"\$out\""
: > "$STUB_LOG"
out=$(STUB_TS_HANG=1 LIMN_INSTANCE_URL=https://stale.example.ts.net/ LIMN_SERVER="$T/fake-claims-server.py" "$PV" run v01 2>&1)
chk "an instance whose documents have no claims file does not ask tailscale at all when it runs" \
    "grep -qx 'instance-url=(unset)' <<< \"\$out\" && ! grep -q '^tailscale ' '$STUB_LOG'"

# A document in a submodule (or a nested clone) is judged by that repository's claims, from the superproject too.
sp="$TR/claims/super"
mkdir -p "$sp/.git" "$sp/sub/.limn"
echo 'ref: refs/heads/main' > "$sp/.git/HEAD"
echo 'gitdir: ../.git/modules/sub' > "$sp/sub/.git"
printf '\\documentclass{article}\n\\begin{document}x\\end{document}\n' > "$sp/sub/main.tex"
printf '{"format": "limn-claims/1", "instances": [{"url": "https://host.example.ts.net:18011/", "documents": ["main.tex"]}]}\n' \
    > "$sp/sub/.limn/claims.json"
"$PV" add cl-g --manuscript "$sp" --doc 'main=Body:sub/main.tex' --port 19127 --ts-port 19027 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "add from the superproject refuses a document its submodule claims, naming the submodule's file" \
    "[[ $rc -ne 0 ]] && grep -qF 'main.tex (main): claimed by https://host.example.ts.net:18011/' '$T/cl.err' && grep -qF \"in $sp/sub/.limn/claims.json:\" '$T/cl.err' && [[ ! -e '$T/src/cl-g.env' ]]"
"$PV" add cl-g --manuscript "$sp/sub" --port 19127 --ts-port 19027 --no-start > /dev/null 2> "$T/cl.err"
rc=$?
chk "...as add from the submodule itself does" "[[ $rc -ne 0 ]] && grep -qF \"in $sp/sub/.limn/claims.json:\" '$T/cl.err'"
"$PV" add cl-g --manuscript "$sp" --doc 'main=Body:sub/main.tex' --port 19127 --ts-port 19027 --no-start --ignore-claims > /dev/null 2>&1
: > "$STUB_LOG"
LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-g > /dev/null 2>&1
chk "...and run of that instance asks tailscale, since the submodule has a claims file" "grep -q 'tailscale status' '$STUB_LOG'"

# A --doc in EXTRA_ARGS is a document the server serves, so every check sees it as the server does - here the
# submodule's document, whose claims file the superproject's own document does not reach.
printf '\\documentclass{article}\n\\begin{document}x\\end{document}\n' > "$sp/top.tex"
cp "$sp/top.tex" "$sp/extra.tex"
"$PV" add cl-j --manuscript "$sp" --doc 'top=Top:top.tex' --port 19160 --ts-port 19060 --no-start \
    --extra '--no-build --doc sub=Sub:sub/main.tex' > /dev/null 2> "$T/cl.err"
rc=$?
chk "add refuses a document claimed elsewhere that EXTRA_ARGS serves with --doc" \
    "[[ $rc -ne 0 ]] && grep -qF 'main.tex (sub): claimed by https://host.example.ts.net:18011/' '$T/cl.err'"
mv "$sp/sub/.limn/claims.json" "$T/sub-claims.json"
"$PV" add cl-j --manuscript "$sp" --doc 'top=Top:top.tex' --port 19160 --ts-port 19060 --no-start \
    --extra '--no-build --doc sub=Sub:sub/main.tex' > /dev/null 2>&1
mv "$T/sub-claims.json" "$sp/sub/.limn/claims.json"
"$PV" start cl-j --no-serve > /dev/null 2> "$T/cl.err"
chk "...as start does, once the claim is there" "grep -qF 'main.tex (sub): claimed by' '$T/cl.err'"
"$PV" doc add cl-j --doc 'ex=Extra:extra.tex' > /dev/null 2> "$T/cl.err"
chk "...and doc add" "grep -qF 'main.tex (sub): claimed by' '$T/cl.err' && ! grep -q 'ex=' '$T/src/cl-j.env'"
out=$("$PV" status cl-j 2>&1)
chk "...and status shows who serves it" "grep -qE 'sub +claimed by https://host.example.ts.net:18011/' <<< \"\$out\""
: > "$STUB_LOG"
LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-j > /dev/null 2>&1
chk "...and run asks tailscale for its URL, since that document's repository has a claims file" \
    "grep -q 'tailscale status' '$STUB_LOG'"

# A public host - PUBLIC_HOSTS, or --public-host in EXTRA_ARGS - names this instance for the instance manager as it
# does for the server, and an instance reached only through it claims by that name.
claim "https://review.example.org/" paper/main.tex
"$PV" add cl-h --manuscript "$cr/paper" --port 19128 --ts-port 19028 --no-start \
    --extra '--no-build --public-host review.example.org' > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "add with --public-host in --extra is the instance a claim on that public URL names" \
    "[[ $rc -eq 0 ]] && ! grep -q 'refusing' '$T/cl.err' && [[ -e '$T/src/cl-h.env' ]]"
: > "$STUB_LOG"
"$PV" start cl-h --no-serve > "$T/cl.out" 2> "$T/cl.err"
chk "...start of that config is not refused" "! grep -q 'refusing' '$T/cl.err' && grep -q 'enable limn@cl-h' '$STUB_LOG'"
out=$("$PV" status cl-h 2>&1)
chk "...and status shows the document claimed by this instance" "grep -qE 'main +claimed by this instance' <<< \"\$out\""
claim "https://host.example.ts.net:18011/" paper/review.tex
"$PV" add cl-i --manuscript "$cr/paper" --port 19129 --ts-port 19029 --no-start > /dev/null 2>&1
echo 'PUBLIC_HOSTS=review.example.org' >> "$T/src/cl-i.env"
rm -f "${hr:?}"
out=$(STUB_TS_DOWN=1 "$PV" snippet cl-i 2>&1)
chk "snippet of an instance with no tailnet URL names its public host in the entry" \
    "grep -qF 'Add this entry to \"instances\"' <<< \"\$out\" && grep -qF '\"url\": \"https://review.example.org/\"' <<< \"\$out\" && ! grep -q 'no URL to claim with' <<< \"\$out\""
claim "https://review.example.org/" paper/main.tex
out=$(STUB_TS_DOWN=1 "$PV" status cl-i 2>&1)
chk "...and, claimed by it, status shows the document claimed by this instance (PUBLIC_HOSTS)" \
    "grep -qE 'main +claimed by this instance' <<< \"\$out\""
"$PV" start cl-i --no-serve > /dev/null 2> "$T/cl.err"
chk "...and start is not refused" "! grep -q 'refusing' '$T/cl.err'"

# An instance behind its own proxy (AUTH=trusted-proxy) is reached at its public host, never at a tailnet URL, even
# while tailscale answers: snippet's entry names the public host, and run hands the server no tailnet URL.
claim "https://host.example.ts.net:18011/" paper/review.tex
"$PV" add cl-k --manuscript "$cr/paper" --auth trusted-proxy --no-serve --port 19161 --ts-port 19061 --no-start > /dev/null 2>&1
echo 'PUBLIC_HOSTS=review.example.org' >> "$T/src/cl-k.env"
out=$("$PV" snippet cl-k 2>&1)
chk "snippet of a trusted-proxy instance names its public host in the entry while tailscale is up" \
    "grep -qF '\"url\": \"https://review.example.org/\"' <<< \"\$out\" && ! grep -qF '\"url\": \"https://box.tail0000.ts.net:19061/\"' <<< \"\$out\""
chk "...and its AGENTS.md block gives agents that same address, never the tailnet one" \
    "grep -qF 'Viewer: https://review.example.org/ ' <<< \"\$out\" && grep -qF 'https://review.example.org/pins.md' <<< \"\$out\" && ! grep -q 'ts.net:19061' <<< \"\$out\""
claim "https://review.example.org/" paper/main.tex
out=$(LIMN_INSTANCE_URL=https://stale.example.ts.net/ LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-k 2>&1)
chk "...run hands its server no tailnet URL" "grep -qx 'instance-url=(unset)' <<< \"\$out\""
out=$("$PV" status cl-k 2>&1)
chk "...and, claimed by its public URL, status shows the document claimed by this instance" \
    "grep -qE 'main +claimed by this instance' <<< \"\$out\""

# A command asks tailscale for this instance's URL only when a repository of its documents has a claims file.
pr="$TR/claims/plain"
mkdir -p "$pr/.git"
echo 'ref: refs/heads/main' > "$pr/.git/HEAD"
cp "$sp/top.tex" "$pr/main.tex"
printf '\\section{Notes}\n' > "$pr/notes.tex"
"$PV" add cl-l --manuscript "$pr" --port 19162 --ts-port 19062 --no-start > /dev/null 2>&1
: > "$STUB_LOG"
STUB_TS_HANG=1 "$PV" doc add cl-l --doc 'nn=Notes:notes.tex' > /dev/null 2> "$T/cl.err"
rc=$?
chk "doc add with no claims file asks a tailscale that never answers nothing, so it does not wait for it" \
    "[[ $rc -eq 0 ]] && ! grep -q '^tailscale ' '$STUB_LOG' && grep -q '^DOCS=.*nn=Notes:notes.tex' '$T/src/cl-l.env'"

# A tailnet-claimed instance with a public alias, booting before tailscale ever answered on this machine (no recorded
# name): the alias is not its whole address, so the claim may name its own tailnet URL - the refusal is retried
# (status 1, restarted by the unit), never final (78), and once tailscale answers the instance is the claimed one.
claim "https://box.tail0000.ts.net:19063/" paper/main.tex
"$PV" add cl-m --manuscript "$cr/paper" --port 19163 --ts-port 19063 --no-start > /dev/null 2>&1
echo 'PUBLIC_HOSTS=review.example.org' >> "$T/src/cl-m.env"
rm -f "${hr:?}"
STUB_TS_DOWN=1 "${to[@]+"${to[@]}"}" "$PV" run cl-m > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "a tailnet-published instance whose tailnet URL is not known yet is refused with status 1, not 78, even with a public alias" \
    "[[ $rc -eq 1 ]] && grep -q 'limn: refusing to start: a document is claimed' '$T/cl.err'"
out=$(LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-m 2>&1)
chk "...and once tailscale answers, run hands it the claimed URL" "grep -qx 'instance-url=https://box.tail0000.ts.net:19063/' <<< \"\$out\""
out=$("$PV" status cl-m 2>&1)
chk "...so it serves the document it claims" "grep -qE 'main +claimed by this instance' <<< \"\$out\""

claim "https://host.example.ts.net:18011/" paper/main.tex
"${to[@]+"${to[@]}"}" "$PV" run cl-e > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "the real server started by run refuses a document claimed elsewhere (exit 78, the message, no traceback)" \
    "[[ $rc -eq 78 ]] && grep -q 'limn: refusing to start: a document is claimed by another Limn instance' '$T/cl.err' && ! grep -q Traceback '$T/cl.err'"

# A figure document with a build command is served before its map exists (ADR-0059 D8), so the checks judge it by
# its map's path: doc add --build and doc build go through them as doc add does, and status shows who serves it.
mkdir -p "$cr/paper/figs"
printf '#!/bin/sh\n' > "$cr/paper/figs/build.sh"
chmod +x "$cr/paper/figs/build.sh"
claim "https://host.example.ts.net:18011/" paper/review.tex
"$PV" add cl-n --manuscript "$cr/paper" --port 19164 --ts-port 19064 --no-start > /dev/null 2>&1
claim "https://host.example.ts.net:18011/" paper/figs/out/figures.limnmap.json
cp "$T/src/cl-n.env" "$T/cl-n.before"
"$PV" doc add cl-n --doc 'fig=Figures:figs::out/figures.limnmap.json' --build figs/build.sh > /dev/null 2> "$T/cl.err"
rc=$?
chk "doc add --build refuses a figure document claimed elsewhere before its map exists, judged by the map's path" \
    "[[ $rc -ne 0 ]] && grep -qF 'paper/figs/out/figures.limnmap.json (fig): claimed by https://host.example.ts.net:18011/' '$T/cl.err' && cmp -s '$T/src/cl-n.env' '$T/cl-n.before'"
claim "https://host.example.ts.net:18011/" paper/review.tex
"$PV" doc add cl-n --doc 'fig=Figures:figs::out/figures.limnmap.json' --build figs/build.sh > /dev/null 2>&1
claim "https://host.example.ts.net:18011/" paper/figs/out/figures.limnmap.json
out=$("$PV" status cl-n 2>&1)
chk "...and once added, status shows who serves the figure document whose map does not exist yet" \
    "grep -qE 'fig +claimed by https://host.example.ts.net:18011/' <<< \"\$out\""
cp "$T/src/cl-n.env" "$T/cl-n.before"
"$PV" doc build cl-n fig figs/build.sh > /dev/null 2> "$T/cl.err"
rc=$?
chk "doc build refuses while a document it serves is claimed elsewhere, leaving the config as it was" \
    "[[ $rc -ne 0 ]] && grep -qF \"refusing to set a build command in 'cl-n'\" '$T/cl.err' && cmp -s '$T/src/cl-n.env' '$T/cl-n.before'"
"$PV" doc build cl-n fig figs/build.sh --ignore-claims > /dev/null 2> "$T/cl.err"
rc=$?
chk "doc build --ignore-claims warns, sets the command and keeps the override" \
    "[[ $rc -eq 0 ]] && grep -q 'WARNING: --ignore-claims' '$T/cl.err' && grep -qx 'DOC_BUILDS=fig=figs/build.sh' '$T/src/cl-n.env' && grep -qx 'EXTRA_ARGS=\"--no-build --ignore-claims\"' '$T/src/cl-n.env'"
chk "doc build --clear takes no --ignore-claims" "! '$PV' doc build cl-n fig --clear --ignore-claims >/dev/null 2>&1"

printf '{"format": "limn-claims/1", "instances": [' > "$cr/.limn/claims.json"
"$PV" add cl-f --manuscript "$cr/paper" --port 19126 --ts-port 19026 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "add refuses while the claims file cannot be used, saying why and how to go on" \
    "[[ $rc -ne 0 ]] && grep -qF \"$cr/.limn/claims.json cannot be used\" '$T/cl.err' && grep -q -- '--ignore-claims' '$T/cl.err' && [[ ! -e '$T/src/cl-f.env' ]]"
"$PV" add cl-f --manuscript "$cr/paper" --port 19126 --ts-port 19026 --no-start --ignore-claims > "$T/cl.out" 2> "$T/cl.err"
chk "...and goes on with a warning under --ignore-claims" "[[ \$? -eq 0 ]] && grep -q 'WARNING' '$T/cl.err' && [[ -e '$T/src/cl-f.env' ]]"
out=$("$PV" status cl-f 2>&1)
chk "status says the claims file cannot be used" "grep -qF 'claims       $cr/.limn/claims.json cannot be used' <<< \"\$out\""
out=$("$PV" status v01 2>&1)
chk "an instance outside any repository (or one without a claims file) shows no claims and works as before" \
    "grep -qF 'claims       none (' <<< \"\$out\""
for c in cl-a cl-b cl-c cl-e cl-f cl-g cl-h cl-i cl-j cl-k cl-l cl-m cl-n; do "$PV" remove "$c" > /dev/null 2>&1; done
chk "the claims tests' instances are gone again" "[[ -z \$(ls '$T'/src/cl-*.env 2>/dev/null) ]]"

echo "── 16. portability: Python >= 3.10, timeout without GNU coreutils ──"
mkdir -p "$T/py39" "$T/py310" "$T/pynew" "$T/pyother"
# Fake interpreters that answer the version query: server.py uses `match`, so a 3.9 would die on it with a bare
# SyntaxError; the instance manager must refuse it first, naming it, its version and the fix.
printf '#!/bin/sh\n# a Python 3.9: too old for limn\necho 3.9.6\n' > "$T/py39/python3"
printf '#!/bin/sh\n# exactly the floor: 3.10 must pass (not compared as the string "3.10" < "3.9")\necho 3.10.0\n' > "$T/py310/python3"
chmod +x "$T/py39/python3" "$T/py310/python3"
ln -s "$(command -v dirname)" "$T/py39/dirname"
ln -s "$(command -v sed)" "$T/py39/sed" # for `help`
ln -s "$PY" "$T/pynew/python3.12"
ln -s "$PY" "$T/pyother/python3"
IM="$ROOT/src/limn/administration/instances.sh"
fix='run it through the installed limn command, or set LIMN_PYTHON to a Python >= 3.10'
out=$(env -u LIMN_PYTHON LIMN_PRINT_ARGV=1 PATH="$T/py39:$T/pynew:$PATH" bash "$IM" run v01 2>&1)
chosen=$(sed -n 1p <<< "$out")
chk "run directly: skips a python3 older than 3.10 for a newer python3.1x on PATH" "[[ '$chosen' != '$T/py39/python3' && -x '$chosen' ]] && py_ok '$chosen'"
out=$(env -u LIMN_PYTHON LIMN_PRINT_ARGV=1 PATH="$T/py39" "$BASH" "$IM" run v01 2>&1)
chk "run directly with only an old python3: refused before the server starts, naming it, its version and the fix" \
    "grep -qxF 'limn: no Python >= 3.10 on PATH ($T/py39/python3 is Python 3.9.6) — $fix' <<< \"\$out\" && [[ \$(wc -l <<< \"\$out\") -eq 1 ]]"
out=$(env -u LIMN_PYTHON PATH="$T/py39" "$BASH" "$IM" list 2>&1)
chk "the refusal holds for every command but help" "grep -qF '$T/py39/python3 is Python 3.9.6' <<< \"\$out\""
out=$(LIMN_PYTHON="$T/py39/python3" PATH="$T/pynew:$PATH" bash "$IM" list 2>&1)
chk "an explicit LIMN_PYTHON that is too old is an error naming its version, not silently replaced" \
    "grep -qxF 'limn: LIMN_PYTHON=$T/py39/python3 is Python 3.9.6, limn needs >= 3.10 — $fix' <<< \"\$out\""
out=$(LIMN_PYTHON="$T/nonexistent/python3" bash "$IM" list 2>&1)
chk "an explicit LIMN_PYTHON that does not run is an error" \
    "grep -qxF 'limn: LIMN_PYTHON=$T/nonexistent/python3 does not run as Python — $fix' <<< \"\$out\""
out=$(LIMN_PYTHON="$T/py310/python3" LIMN_PRINT_ARGV=1 bash "$IM" run v01 2>&1)
chk "Python 3.10.0, exactly the floor, is accepted" "[[ \$(sed -n 1p <<< \"\$out\") == '$T/py310/python3' ]]"
out=$(LIMN_PYTHON="$T/pynew/python3.12" LIMN_PRINT_ARGV=1 PATH="$T/pyother:$PATH" bash "$IM" run v01 2>&1)
chk "LIMN_PYTHON wins over a good python3 earlier on PATH" "[[ \$(sed -n 1p <<< \"\$out\") == '$T/pynew/python3.12' ]]"
chk "help still works without a Python" "env -u LIMN_PYTHON PATH='$T/py39' '$BASH' '$IM' help | has 'limn add'"
# with_timeout: no timeout(1)/gtimeout (stock macOS) -> perl's alarm still bounds the command.
if command -v perl > /dev/null 2>&1; then
    mkdir -p "$T/notimeout"
    ln -s "$(command -v perl)" "$T/notimeout/perl"
    ln -s "$(command -v sleep)" "$T/notimeout/sleep"
    sed -n '/^with_timeout()/,/^}/p' "$IM" > "$T/with_timeout.sh"
    chk "with_timeout without timeout(1) still stops a hung command (perl alarm)" \
        "PATH='$T/notimeout' '$BASH' -c '. \"\$1\"; type with_timeout > /dev/null && s=\$SECONDS && { with_timeout 1 sleep 5 2> /dev/null; rc=\$?; (( rc != 0 && SECONDS - s < 4 )); }' x '$T/with_timeout.sh' 2> /dev/null"
    chk "with_timeout without timeout(1) passes a quick command's status through" \
        "PATH='$T/notimeout' '$BASH' -c '. \"\$1\"; with_timeout 5 sleep 0' x '$T/with_timeout.sh'"
fi

echo "── limn-tailnet: an account that is not the tailscale operator ──"
"$PV" add tn-a --manuscript "$ms" --no-start > /dev/null 2>&1
tn_ts=$(sed -n 's/^TS_PORT=//p' "$T/config/tn-a.env") tn_lp=$(sed -n 's/^PORT=//p' "$T/config/tn-a.env")
# served — what the instance's tailnet port leads to, and the account limn-tailnet published it for.
served() { "$PY" -c 'import json, sys
site = json.load(open(sys.argv[1]))["Web"].get("box.tail0000.ts.net:" + sys.argv[2])
paths = site["Handlers"] if site else {}
print(paths["/"]["Proxy"] if site else "nothing", paths.get("/.limn-tailnet-uid", {}).get("Text", "unmarked"))' "$STUB_SERVE" "$tn_ts"; }
# publish <uid> [<tailnet port> <local port>] — the entry as limn-tailnet makes it for that account: this instance's pair.
publish() { "$PY" -c 'import json, sys
path, port, local, uid = sys.argv[1:]
d = json.load(open(path))
d["TCP"][port] = {"HTTPS": True}
d["Web"]["box.tail0000.ts.net:" + port] = {"Handlers": {
    "/": {"Proxy": "http://127.0.0.1:" + local}, "/.limn-tailnet-uid": {"Text": uid}}}
json.dump(d, open(path, "w"))' "$STUB_SERVE" "${2:-$tn_ts}" "${3:-$tn_lp}" "$1"; }
# socket <address> <uid> — the row of /proc/net/tcp, or tcp6, for that account listening on the instance's local port there. The
# address is as a little-endian Linux writes it.
socket() { printf '   0: %s:%04X 00000000:0000 0A 00000000:00000000 00:00000000 00000000 %5d        0 1 1 0\n' "$1" "$tn_lp" "$2"; }
# listens <uid...> — those accounts, and nobody else, listen on 127.0.0.1 there; its server answers 200 then.
listens() {
    local uid
    echo head > "$LIMN_PROC_NET/tcp"
    for uid; do socket 0100007F "$uid"; done >> "$LIMN_PROC_NET/tcp"
    export "STUB_HTTP_$tn_lp=$([[ $# -eq 0 ]] && echo 000 || echo 200)"
}
# tn <limn arguments> — runs limn with curl answering as listens says -> $rc, the output in tn.out, the calls in STUB_LOG.
tn() {
    : > "$STUB_LOG"
    PATH="$T/curlstub:$PATH" "$PV" "$@" > "$T/tn.out" 2>&1
    rc=$?
}
me=$(id -u) other=$(($(id -u) + 4242))
listens "$me"
STUB_TS_DENIED=1 tn start tn-a
chk "refused by tailscale, without the helper: start fails" "[[ $rc -ne 0 && \$(served) == 'nothing unmarked' ]]"
chk "...says what tailscale said and names limn tailnet-setup" \
    "has 'Access denied' < '$T/tn.out' && has 'limn tailnet-setup' < '$T/tn.out'"
chk "...and never calls sudo" "! grep -q '^sudo' '$STUB_LOG'"
mkdir -p "$T/sbin"
install -m 0755 "$T/limn-tailnet.stub" "$LIMN_TAILNET_HELPER"
STUB_TS_DENIED=1 STUB_SUDO_DENIED=1 tn start tn-a
chk "an account the sudoers rule does not name: start fails, says so and names limn tailnet-setup" \
    "[[ $rc -ne 0 && \$(served) == 'nothing unmarked' ]] && has 'sudo: ' < '$T/tn.out' && has 'may run limn-tailnet' < '$T/tn.out' && has 'limn tailnet-setup' < '$T/tn.out'"
chk "...and that a new member of the group has to log in again" "has 'log in again' < '$T/tn.out'"
printf '#!/bin/sh\necho "SyntaxError: invalid syntax" >&2\nexit 1\n' > "$LIMN_TAILNET_HELPER"
STUB_TS_DENIED=1 tn start tn-a
chk "a helper that cannot run here: its error is shown, and the group only as advice for a refusal by sudo" \
    "[[ $rc -ne 0 ]] && has 'SyntaxError' < '$T/tn.out' && has 'if sudo refused' < '$T/tn.out'"
install -m 0755 "$T/limn-tailnet.stub" "$LIMN_TAILNET_HELPER"
STUB_TS_DENIED=1 STUB_HELPER_DENIED='tailnet port taken' tn start tn-a
chk "refused by the helper: start fails with the helper's reason, and last with what to run then" \
    "[[ $rc -ne 0 && \$(served) == 'nothing unmarked' ]] && has 'limn-tailnet: tailnet port taken' < '$T/tn.out' && tail -n 1 '$T/tn.out' | has 'limn start opens it'"
chk "...and neither tailscale's advice to become the operator nor a second installation" \
    "! has 'operator' < '$T/tn.out' && ! has 'sudo tailscale' < '$T/tn.out' && ! has 'tailnet-setup' < '$T/tn.out'"
STUB_TS_FAILS='tailscaled is not running' STUB_HELPER_DENIED='tailscaled did not answer' tn start tn-a
chk "tailscale fails for another reason and so does the helper: both are shown" \
    "[[ $rc -ne 0 ]] && has 'tailscaled is not running' < '$T/tn.out' && has 'tailscaled did not answer' < '$T/tn.out'"
STUB_TS_DENIED=1 tn start tn-a
chk "with the helper: start publishes the instance's own pair for this account" "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp $me' ]]"
chk "...through one sudo call that cannot ask for a password" \
    "[[ \$(grep '^sudo' '$STUB_LOG') == 'sudo -n $LIMN_TAILNET_HELPER on $tn_ts $tn_lp' ]]"
chk "...and does not show the refusal it got around" "! has 'Access denied' < '$T/tn.out'"
STUB_TS_DENIED=1 tn start tn-a
chk "started again: its own entry is left as it is" "[[ $rc -eq 0 ]] && has 'already set' < '$T/tn.out' && ! grep -qE '^sudo|serve --' '$STUB_LOG'"
STUB_TS_DENIED=1 STUB_HELPER_DENIED='not now' tn remove tn-a
chk "refused by the helper: remove says that the entry stays, and why" \
    "[[ \$(served) == 'http://127.0.0.1:$tn_lp $me' ]] && has 'limn-tailnet: not now' < '$T/tn.out' && has 'failed to unserve(:$tn_ts)' < '$T/tn.out'"
"$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > "$T/tn.out" 2>&1
chk "...and its port pair is not given out again" "has 'already used by tailscale serve' < '$T/tn.out' && [[ ! -e '$T/config/tn-a.env' ]]"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
"$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
publish "$me"
STUB_TS_DENIED=1 tn remove tn-a
chk "with the helper: remove takes the entry down" \
    "[[ \$(served) == 'nothing unmarked' && \$(grep '^sudo' '$STUB_LOG') == 'sudo -n $LIMN_TAILNET_HELPER off $tn_ts $tn_lp' ]]"
"$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
publish "$me"
tn remove tn-a < <(sleep 8)
chk "the operator's own entry from the helper, which tailscale takes down only after a question: remove does it through the helper" \
    "[[ $rc -eq 0 && \$(served) == 'nothing unmarked' && \$(grep '^sudo' '$STUB_LOG') == 'sudo -n $LIMN_TAILNET_HELPER off $tn_ts $tn_lp' ]] && has 'tailscale serve :$tn_ts unset' < '$T/tn.out'"
chk "...without waiting for an answer to a question that nobody sees" "! grep -q 'waited for an answer' '$STUB_LOG'"
"$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
publish "$me"
STUB_TS_KEEPS=1 STUB_TS_SAYS='try again later' tn remove tn-a < /dev/null
chk "...and when tailscale no longer says what it serves, remove takes the helper's word that the entry is down" \
    "[[ $rc -eq 0 && \$(served) == 'nothing unmarked' ]] && has 'tailscale serve :$tn_ts unset' < '$T/tn.out' && ! has 'warning' < '$T/tn.out'"
for keeps in "" 1; do
    "$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
    publish "$me"
    STUB_TS_KEEPS=$keeps STUB_SUDO_DENIED=1 tn remove tn-a < /dev/null
    chk "tailscale ends as if it had worked and the entry stays${keeps:+, without a question}: remove says so, and what takes it down" \
        "[[ \$(served) == 'http://127.0.0.1:$tn_lp $me' ]] && has 'failed to unserve(:$tn_ts)' < '$T/tn.out' && has 'tailscale serve --yes --https=$tn_ts off' < '$T/tn.out' && ! has 'unset' < '$T/tn.out'"
    echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
done
for says in 'try again later' '{"Web":{"box.tail0000.ts.net:1":{"Handlers":{"/":"x"}}}}'; do
    "$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
    STUB_TS_SAYS="$says" tn status tn-a
    chk "tailscale answers what limn cannot read ('$says'): status does not say that nothing leads to the instance" \
        "has '(serve: unknown' < '$T/tn.out' && ! has 'Traceback' < '$T/tn.out'"
    STUB_TS_SAYS="$says" tn remove tn-a
    chk "...and remove does not say that there is no entry, but how one goes down" \
        "[[ $rc -eq 0 ]] && ! has 'not set' < '$T/tn.out' && ! has 'Traceback' < '$T/tn.out' && has 'tailscale serve --https=$tn_ts off' < '$T/tn.out'"
    "$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
    publish "$other" "$tn_ts" 9999
    STUB_TS_SAYS="$says" tn start tn-a
    chk "...and start does not put its address over what may be somebody else's" \
        "[[ $rc -ne 0 && \$(served) == 'http://127.0.0.1:9999 $other' ]] && ! grep -q 'serve --bg' '$STUB_LOG' && tail -n 1 '$T/tn.out' | has 'limn start opens it'"
    echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
    publish "$me"
    STUB_TS_KEEPS=1 STUB_TS_SAYS="$says" STUB_SUDO_DENIED=1 tn remove tn-a < /dev/null
    chk "...and remove, once it asked for the entry to go, says that it may still be there" \
        "[[ \$(served) == 'http://127.0.0.1:$tn_lp $me' ]] && has 'may still be open' < '$T/tn.out' && has 'tailscale serve --yes --https=$tn_ts off' < '$T/tn.out' && ! has 'unset' < '$T/tn.out'"
    echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
done
"$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
STUB_TS_WARNS='a newer client is recommended' tn start tn-a
chk "the operator's own start does not call sudo even when the helper is installed" \
    "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp unmarked' ]] && ! grep -q '^sudo' '$STUB_LOG'"
chk "...and passes on what tailscale warns about, but not its report" \
    "has 'a newer client is recommended' < '$T/tn.out' && ! has 'Serve started' < '$T/tn.out' && ! has 'certificates' < '$T/tn.out'"
tn start tn-a
chk "started again: the operator's own entry, which has no mark, is left as it is" \
    "[[ $rc -eq 0 ]] && has 'already set' < '$T/tn.out' && ! has 'certificates' < '$T/tn.out'"
"$PY" -c 'import json, sys
d = json.load(open(sys.argv[1]))
d["AllowFunnel"] = {"box.tail0000.ts.net:" + sys.argv[2]: True}
json.dump(d, open(sys.argv[1], "w"))' "$STUB_SERVE" "$tn_ts"
tn start tn-a
chk "an entry that funnel opens to the internet: start does not pass over it" "[[ $rc -ne 0 ]] && has 'exposed via funnel' < '$T/tn.out'"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
# This timeout gives up at once: tailscale answers, but always later than the questions with a time limit wait.
mkdir -p "$T/gives-up"
printf '#!/bin/sh\nexit 124\n' > "$T/gives-up/timeout"
chmod +x "$T/gives-up/timeout"
PATH="$T/gives-up:$PATH" STUB_TS_NO_CERTS=yes tn start tn-a
chk "HTTPS certificates are off, and a slow tailscale ends as if it had worked: start shows how to turn them on, and fails for that reason" \
    "[[ $rc -ne 0 && \$(served) == 'nothing unmarked' ]] && has 'login.tailscale.com' < '$T/tn.out' && tail -n 1 '$T/tn.out' | has 'certificates are off' && ! has 'tailscale serve :' < '$T/tn.out'"
STUB_TS_NO_CERTS="$T/tn.out" STUB_TS_DENIED=1 tn start tn-a
chk "...or tailscale waits until they are on: start shows how while it waits, and then opens the address, here through the helper" \
    "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp $me' ]] && has 'certificates are off' < '$T/tn.out' && has 'login.tailscale.com' < '$T/tn.out' && ! has 'Access denied' < '$T/tn.out'"
STUB_TS_NO_CERTS=yes tn start tn-a
chk "...or they are off once the address is set: start leaves it as it is, and says that it may not open" \
    "[[ $rc -eq 0 ]] && has 'already set' < '$T/tn.out' && has 'may not open' < '$T/tn.out' && ! grep -q 'serve --' '$STUB_LOG'"
SECONDS=0
PATH="$T/gives-up:$PATH" STUB_TS_HANG=status tn start tn-a
chk "...but a start with an address that is set does not wait for a tailscale that never says whether they are off" \
    "[[ $rc -eq 0 && $SECONDS -lt 20 ]] && has 'already set' < '$T/tn.out'"
for how in STUB_TS_DOWN=1 STUB_TS_STATE=Stopped; do
    echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
    export "${how?}"
    tn start tn-a
    unset "${how%%=*}"
    chk "tailscale does not know whether they are on ($how): start does not say that they are off" "! has 'certificates' < '$T/tn.out'"
done

echo "── two accounts with the same port pair ──"
# unit_calls — what the last tn did to the unit, in order. A unit left on would get the port when the other server pauses.
unit_calls() { sed -nE 's/^systemctl .*(enable|start|disable --now) limn@tn-a.*/\1/p' "$STUB_LOG" | tr '\n' ' '; }
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
listens "$other"
tn start tn-a
chk "another account's server answers on the local port: start fails and publishes nothing, also for the operator" \
    "[[ $rc -ne 0 && \$(served) == 'nothing unmarked' ]] && ! grep -qE '^sudo|serve --' '$STUB_LOG'"
chk "...and turns the unit off without ever turning it on" "[[ \$(unit_calls) == 'disable --now ' ]]"
chk "...and says whose server it is and how to get another pair" \
    "has \"another account's server\" < '$T/tn.out' && has 'limn remove' < '$T/tn.out' && ! has '$tn_lp 200' < '$T/tn.out'"
STUB_LISTEN="$tn_lp" tn start tn-a
chk "...also while this account's unit is off" \
    "[[ $rc -ne 0 && \$(unit_calls) == 'disable --now ' ]] && has \"another account's server\" < '$T/tn.out'"
STUB_DISABLE_FAILS=1 tn start tn-a
chk "...and before this account's first instance, when there is no unit to turn off" "[[ $rc -ne 0 ]] && has 'its unit is off' < '$T/tn.out'"
STUB_DISABLE_FAILS=1 STUB_ACTIVE="limn@tn-a.service" tn start tn-a
chk "...but a running unit that systemd does not turn off is not called off" \
    "[[ $rc -ne 0 ]] && has 'could not be turned off (limn stop tn-a)' < '$T/tn.out' && ! has 'its unit is off' < '$T/tn.out'"
listens "$other"
mv "$LIMN_PROC_NET/tcp" "$T/tcp.other"
for how in "" --no-serve; do
    echo head > "$LIMN_PROC_NET/tcp"
    STUB_TAKEN_AT_START="$T/tcp.other" tn start tn-a ${how:+"$how"}
    chk "...and when it gets there while this one starts${how:+ with $how}: the unit is turned off again, nothing is published and its 200 is not taken for this one's" \
        "[[ $rc -ne 0 && \$(unit_calls) == 'enable start disable --now ' && \$(served) == 'nothing unmarked' ]] && has \"another account's server\" < '$T/tn.out' && ! has '$tn_lp 200' < '$T/tn.out'"
done
listens "$me"
STUB_LISTEN="$tn_lp" tn start tn-a
chk "...while a server of this account there is taken for its old unit" \
    "[[ $rc -ne 0 ]] && has 'old unit' < '$T/tn.out' && ! has \"another account's\" < '$T/tn.out'"
listens "$other"
publish "$other"
tn start tn-a
chk "...also when that account has published it" "[[ $rc -ne 0 ]] && ! has 'already set' < '$T/tn.out'"
listens
tn start tn-a --no-serve
chk "its server is down but its tailnet address still leads here: that would show this instance, so start refuses, also with --no-serve" \
    "[[ $rc -ne 0 && \$(unit_calls) == 'disable --now ' ]] && has 'uid $other' < '$T/tn.out' && has 'limn remove' < '$T/tn.out'"
# Tried on Linux: a server on an address marked yes keeps another one from 127.0.0.1, and one marked no does not.
sed -n '/^loopback_taken()/,/^}/p' "$IM" > "$T/loopback_taken.sh"
while read -r address table written taken; do
    echo head | tee "$LIMN_PROC_NET/tcp" > "$LIMN_PROC_NET/tcp6"
    socket "$written" "$other" >> "$LIMN_PROC_NET/$table"
    # shellcheck disable=SC2016 # the inner shell expands them
    PYTHON="$PY" "$BASH" -c '. "$1"; loopback_taken "$2"' x "$T/loopback_taken.sh" "$tn_lp" && got=yes || got=no
    chk "another account's server on $address: is 127.0.0.1 taken? $taken" "[[ $got == $taken ]]"
done << 'ADDRESSES'
127.0.0.1 tcp 0100007F yes
0.0.0.0 tcp 00000000 yes
[::] tcp6 00000000000000000000000000000000 yes
[::ffff:127.0.0.1] tcp6 0000000000000000FFFF00000100007F yes
127.0.0.2 tcp 0200007F no
100.64.0.1 tcp 01004064 no
[::1] tcp6 00000000000000000000000001000000 no
ADDRESSES
echo head > "$LIMN_PROC_NET/tcp6"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
listens
socket 01004064 0 >> "$LIMN_PROC_NET/tcp"
STUB_LISTEN="$tn_lp" tn start tn-a
chk "tailscaled on the tailnet address with that port number: a unit that is off is not started, as with any server on that port" \
    "[[ $rc -ne 0 && -z \$(unit_calls) ]] && has 'already in use' < '$T/tn.out' && ! has \"another account's\" < '$T/tn.out'"
STUB_LISTEN="$tn_lp" STUB_ACTIVE="limn@tn-a.service" tn start tn-a
chk "...but one that is on, and still building, is not turned off for it" \
    "[[ $rc -eq 0 && \$(unit_calls) == 'enable start ' ]] && has 'not 200 yet' < '$T/tn.out'"
listens "$me"
socket 01004064 "$other" >> "$LIMN_PROC_NET/tcp"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
publish "$other" 18098 18198
STUB_LISTEN="$tn_lp" STUB_ACTIVE="limn@tn-a.service" tn start tn-a
chk "another account on the same port of another address does not stop it, nor does its tailnet address for another port" \
    "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp unmarked' ]]"
listens
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
tn start tn-a
chk "nobody listens yet (still building): start goes on" "[[ $rc -eq 0 ]] && has 'not 200 yet' < '$T/tn.out'"
listens "$me"
SECONDS=0
STUB_TS_HANG=1 tn start tn-a --no-serve
chk "a tailscaled that never answers does not hold up a start without a tailnet address" "[[ $rc -eq 0 && $SECONDS -lt 20 ]]"
publish "$other"
PATH="$T/gives-up:$PATH" tn start tn-a
chk "a slow tailscale: an entry published for another account is still not taken for this one's, and this server goes off" \
    "[[ $rc -ne 0 && \$(unit_calls) == 'enable start disable --now ' ]] && has 'uid $other' < '$T/tn.out' && ! has 'already set' < '$T/tn.out'"
tn start tn-a
chk "an entry published for another account is not taken for this one's" "[[ $rc -ne 0 ]] && has 'uid $other' < '$T/tn.out' && ! has 'already set' < '$T/tn.out'"
chk "...and this account's running server goes off, so that the address does not show it" "[[ \$(unit_calls) == 'disable --now ' ]]"
# tailscaled comes back while start goes on: it leaves the first three questions about its entries without an answer.
mkdir -p "$T/late"
cat > "$T/late/tailscale" << STUB
#!/usr/bin/env bash
if [[ "\$*" == "serve status --json" && \$(wc -l < "$T/late/asked") -lt 3 ]]; then
    echo >> "$T/late/asked"
    exit 1
fi
exec "$T/bin/tailscale" "\$@"
STUB
chmod +x "$T/late/tailscale"
: > "$T/late/asked"
PATH="$T/late:$PATH" tn start tn-a
chk "...also when tailscale says so only once start is about to open the address" \
    "[[ $rc -ne 0 && \$(wc -l < '$T/late/asked') -eq 3 && \$(unit_calls) == 'enable start disable --now ' ]] && has 'uid $other' < '$T/tn.out' && ! has 'already set' < '$T/tn.out'"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
publish "$other" 18098
: > "$T/late/asked"
PATH="$T/late:$PATH" tn start tn-a
chk "...and when that account's address is at another tailnet port: this instance gets none of its own" \
    "[[ $rc -ne 0 && \$(unit_calls) == 'enable start disable --now ' && \$(served) == 'nothing unmarked' ]] && has 'uid $other' < '$T/tn.out'"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
publish "$other"
tn remove tn-a
chk "...and remove leaves it alone, also for the operator" \
    "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp $other' ]] && has 'leaving it alone' < '$T/tn.out' && ! grep -qE '^sudo|serve --' '$STUB_LOG'"
# again [<local port>] — tn-a with the same pair once more. Its tailnet port then leads to that local port, without a mark.
again() {
    echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
    "$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
    [[ -z "${1:-}" ]] || tailscale serve --bg --https="$tn_ts" "http://127.0.0.1:$1" > /dev/null
}
again "$tn_lp"
listens "$other"
tn remove tn-a
chk "an entry without a mark that leads to another account's server: remove leaves that alone too, and says how it goes down" \
    "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp unmarked' ]] && has 'tailscale serve --https=$tn_ts off' < '$T/tn.out' && ! grep -qE '^sudo|serve --' '$STUB_LOG'"
again
publish "$me"
tn remove tn-a
chk "...but takes down one published for this account, which would show that server" "[[ $rc -eq 0 && \$(served) == 'nothing unmarked' ]]"
again "$tn_lp"
listens
tn remove tn-a
chk "...and one without a mark that leads to no server" "[[ $rc -eq 0 && \$(served) == 'nothing unmarked' ]]"
again 19999
listens "$me"
tn start tn-a --no-serve
chk "with --no-serve, start does not name a tailnet address that leads to another server" "[[ $rc -eq 0 ]] && has '$tn_lp 200' < '$T/tn.out' && ! has 'ts.net' < '$T/tn.out'"
"$PV" remove tn-a > /dev/null 2>&1
again "$tn_lp"
tn start tn-a --no-serve
chk "...and names the one that leads here" "[[ $rc -eq 0 ]] && has 'ts.net:$tn_ts/' < '$T/tn.out'"
echo AUTH=trusted-proxy >> "$T/config/tn-a.env"
listens "$other"
for bind in 192.0.2.5:0 ::1:0 localhost:1 0.0.0.0:1 :::1; do # <address>:<does another account on 127.0.0.1 stop it?>
    sed '/^BIND=/d' "$T/config/tn-a.env" > "$T/tn-a.env"
    printf 'BIND=%s\n' "${bind%:*}" >> "$T/tn-a.env"
    cat "$T/tn-a.env" > "$T/config/tn-a.env"
    want='enable start '
    [[ "${bind##*:}" == 0 ]] || want='disable --now '
    STUB_LISTEN="$tn_lp" STUB_ACTIVE="limn@tn-a.service" tn start tn-a --no-serve
    chk "BIND=${bind%:*}, and another account on 127.0.0.1: the unit is told: $want" "[[ $rc -eq ${bind##*:} && \$(unit_calls) == '$want' ]]"
done
publish "$other"
sed 's/^BIND=.*/BIND=192.0.2.5/' "$T/tn-a.env" > "$T/config/tn-a.env"
tn start tn-a --no-serve
chk "...nor does an entry that leads to 127.0.0.1 concern an instance on another address" "[[ $rc -eq 0 && \$(unit_calls) == 'enable start ' ]]"
"$PV" remove tn-a > /dev/null 2>&1
listens
# tailnet-setup, pasted whole into an administrator's shell. This sudo logs each command and the rule it is given, and
# `visudo` judges as STUB_VISUDO_RC says.
mkdir -p "$T/admin-bin"
cat > "$T/admin-bin/sudo" << 'STUB'
#!/usr/bin/env bash
echo "sudo $*" >> "$STUB_LOG"
case "$*" in
    visudo*) cat >> "$STUB_LOG"; exit "${STUB_VISUDO_RC:-0}" ;;
    *" /dev/stdin "*) cat >> "$STUB_LOG" ;;
esac
STUB
chmod +x "$T/admin-bin/sudo"
"$PV" tailnet-setup > "$T/setup.txt"
tn_rule='%users ALL=(root) NOPASSWD: /usr/local/sbin/limn-tailnet'
tn_file="sudo install -o root -g root -m 0755 $ROOT/src/limn/administration/tailnet_helper_service.py /usr/local/sbin/limn-tailnet"
: > "$STUB_LOG"
PATH="$T/admin-bin:$PATH" bash "$T/setup.txt" > /dev/null 2>&1
printf '%s\n' "$tn_file" "sudo visudo -cf -" "$tn_rule" \
    "sudo install -o root -g root -m 0440 /dev/stdin /etc/sudoers.d/limn-tailnet" "$tn_rule" > "$T/setup.want"
chk "tailnet-setup pasted whole installs this package's file and the checked rule, and undoes nothing" \
    "cmp -s '$T/setup.want' '$STUB_LOG'"
: > "$STUB_LOG"
STUB_VISUDO_RC=1 PATH="$T/admin-bin:$PATH" bash "$T/setup.txt" > /dev/null 2>&1
chk "...and a rule visudo rejects is not installed" "! grep -q 'sudoers.d' '$STUB_LOG'"

printf '\n  %d passed, %d failed\n' "$pass" "$fail"
[[ $fail -eq 0 ]]
