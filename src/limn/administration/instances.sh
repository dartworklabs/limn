#!/usr/bin/env bash
# Limn instance manager — brings up and manages one `limn@<name>.service` instance per manuscript (paper).
#
# Each paper has its own repository, and when two papers are being worked on at once, Limn has to run
# separately for each too. So each instance gets its own port, state dir (pins, build, build.log), and
# journal, while sharing a single installed limn package. Structure and procedure: docs/handbook/instances.md.
#
# This script is invoked by the `limn` command (limn.cli). Do not call it directly — the CLI passes the
# server path, Python, and version number in via LIMN_SERVER/LIMN_PYTHON/LIMN_VERSION.
#
# Usage:
#   limn add <name> --manuscript <manuscript dir> [--main <file.tex or file.typ>] [--port N] [--ts-port N]
#                  [--git-pull] [--label <label>] [--accent <#rrggbb>] [--ui-lang <ko|en>] [--state-dir <dir>]
#                  [--extra "<server args>"] [--no-serve] [--no-start] [--auth tailscale|local|trusted-proxy]
#                  [--doc <key>=<display name>:<path> ...]   (not used together with --main. §Multiple documents)
#                  [--ignore-claims]                      (§Document claims)
#                  [--stage auto|initial|revision]        (only for auto-detection without --doc/--main. §Default tab auto-detection)
#
# Default tab auto-detection: if neither --doc nor --main is given and the manuscript dir has the
# standard paper-repo structure (manuscript/<round>/<main>.tex,
# submission/{highlights,cover_letter,review_response}/*.tex), DOCS is built in the order
# ms=body(latest round) · rr=response letter(revision stage only, and only if the file exists) ·
# hl=highlights · cl=cover letter. Default --stage is auto (revision if <manuscript dir>/reviews/
# exists). If the layout doesn't match, falls back to single-MAIN detection.
#   limn doc suggest --manuscript <manuscript dir> [--stage auto|initial|revision]
#                                          prints only the DOCS string the above auto-detection would pick (read-only)
#   limn start <name> [--no-serve] [--ignore-claims]
#                                          turns on an instance whose config already exists (after reboot, new machine, switch)
#   limn stop <name>                       stops only the unit (config, port, serve entry stay as-is)
#   limn update [--ref <tag|branch>] [--from <install source>] [--dry-run] [--force] [--no-restart]
#                                          reinstalls limn (uv tool) and restarts the instances that were on; exits 3 when
#                                          one of them did not come back (limn update --help: the shortcut and exit codes)
#   limn list                              instance table (label, port, status, open pins, doc count, manuscript)
#   limn status [<name>]                   detailed (includes document list)
#   limn url [<name>]                      the address people open
#   limn snippet <name>                    prints the blurb to paste into that paper repo's AGENTS.md (print only)
#   limn doc list <name>                            document key/name/path table
#   limn doc add <name> --doc '<key>=<name>:<path>' [--build <path>] [--doc …] [--restart] [--ignore-claims]
#                                          adds a document to an existing instance. If it was a single
#                                          document (MAIN), moves the body into the first entry main=body:<MAIN> and switches it to DOCS.
#                                          --build gives the figure document of the --doc before it its build command
#                                          (DOC_BUILDS); such a document may have no map yet
#   limn doc remove <name> <key> [--restart]   removes one document from DOCS (refuses to remove the last document)
#   limn doc build <name> <key> <path> [--restart] [--ignore-claims]
#                                          sets the build command of figure document <key> (DOC_BUILDS): an
#                                          executable file of the manuscript tree, <path> relative to MANUSCRIPT
#                                          (§Figure build commands)
#   limn doc build <name> <key> --clear [--restart]  removes it
#   limn doc pair <name> <source key> <translation key> [--restart]
#                                          declares two LaTeX documents of DOCS a translation pair (PAIRS)
#   limn doc unpair <name> <key> [--restart]   removes the pair the document <key> is a side of
#   limn tailnet-setup                     prints the commands with which an administrator installs limn-tailnet once, so
#                                          that the accounts of one group can publish the servers they run (print only)
#   limn remove <name>                     stops and disables the unit, unserves it, deletes the config (= port reservation).
#                                          does not delete the state dir or the token file
#   limn run <name>                        (unit-only) reads the config and execs into the server
#   limn token create|path|list|revoke <name> … agent API tokens (create --save writes <config dir>/<name>.token);
#                                          limn member add|list|remove|role <name> … roles
#                                          (Python, see limn help — they edit the instance's state dir)
#
# Access control (v0.2; every key is explained in docs/handbook/instances.md, in Korean): AUTH, AGENT_LOOPBACK,
# TAILNET_AGENT, BIND, PUBLIC_HOSTS, TRUSTED_PROXIES, PROXY_USER_HEADER/PROXY_NAME_HEADER/PROXY_EMAIL_HEADER,
# MEMBERS_ONLY, LOCAL_USER map to the server flags of the same meaning. Unset keys add no flag, so a v0.1 config runs exactly as before.
#
# Multiple documents (--doc, DOCS=): a single instance switches between tabs for the body, response
# letter, a view-only PDF, a Markdown document (.md), and so on. Format is <key>=<display name>:<path>. Keys are [a-z0-9-]{1,24},
# no duplicates, up to 12 documents, and paths must be inside --manuscript. `<build root>::<main.tex or main.typ>`
# is an extended notation (LaTeX and Typst) that widens the copy scope to the build root. In the config file
# this is written as DOCS="<key1>=<name1>:<path1>;<key2>=..." (split on `;`). MAIN and DOCS are not
# used together — docs/handbook/operations.md, in Korean, has the full contract.
#
# Document claims (docs/adr/0058-document-claims.md): one document is served by one instance. When the manuscript's
# repository holds .limn/claims.json, add, doc add and start refuse a document another instance's URL claims, before
# the config is written or the unit enabled; the server refuses it too. --ignore-claims goes on with a loud warning
# and is kept in EXTRA_ARGS so the server's restarts agree. status shows who serves each document, snippet the claim
# entry to commit.
#
# Figure build commands (DOC_BUILDS=, docs/adr/0059-figure-document-builds.md): DOC_BUILDS="<key>=<path>;..." gives a
# figure document of DOCS one executable of the manuscript tree that the server runs (no shell, no arguments, in the
# document folder, within --build-timeout) at startup, once HEAD is a commit it has not run for and on a rebuild
# request; `limn run` passes each entry as --doc-build. The repository never names it: only this config does. A
# figure document with a build command may have no map yet (a fresh clone of a repository that commits no renders):
# the server's startup build writes it. Such a document is judged by its map's path for document claims all the same,
# and doc add --build and doc build go through the claims check as doc add does.

# Translation pairs (PAIRS=, --pair): PAIRS="<source key>=<translation key>;..." names two LaTeX documents of DOCS, the
# original and its translation; `limn run` passes each entry as --pair. A document is in one pair only, and PAIRS is not
# used without DOCS. `limn doc pair` and `unpair` edit it, `limn doc remove` drops the pairs of the removed document,
# and every command that rewrites the config keeps it. The server checks the pairs again when it starts.

# Security rules (do not change): the server binds 127.0.0.1 unless BIND says otherwise, and a non-loopback
# BIND is refused unless AUTH=trusted-proxy (or EXTRA_ARGS carries --i-know-this-is-insecure). Tailnet
# exposure only via `tailscale serve`, and only for the tailscale provider (AUTH unset or tailscale — under
# trusted-proxy it would hand out identities, and under local the server refuses what comes through it without a
# token). funnel is never used. sudo is invoked for one command only:
# limn-tailnet (tailnet_helper_service.py), which an administrator installs once so that an account that is not the tailscale
# operator can publish its own instance, and only after tailscale itself failed. Without it, such an account gets an
# error (permissions are never changed automatically).

set -uo pipefail
unset CDPATH

# ── paths (can be overridden via LIMN_* — so tests don't touch the real home) ──
_XDG_CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
_XDG_DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
DATA_ROOT="${LIMN_DATA_ROOT:-$_XDG_DATA/limn}"
CONFIG_DIR="${LIMN_CONFIG_DIR:-$_XDG_CONFIG/limn}"
# Config source dir (optional). If configs are version-controlled in another repo (e.g. dotfiles),
# point here — add writes the source there and symlinks it into CONFIG_DIR. Empty means write
# straight into CONFIG_DIR.
SOURCE_DIR="${LIMN_SOURCE_DIR:-$CONFIG_DIR}"
USER_UNIT_DIR="${LIMN_USER_UNIT_DIR:-$_XDG_CONFIG/systemd/user}"
# Port ledger (optional). A file listing ports advertised by other serving units on this machine;
# read and avoided if present. If LIMN_LEDGER_GEN points to a generator (a script that takes
# <unit dir> <config dir> and prints "<port> <unit>" lines), the ledger is regenerated after
# add/remove. If not set, the ledger is never written (so we don't half-overwrite someone else's file).
LEDGER="${LIMN_LEDGER:-$_XDG_CONFIG/served/reserved-ports.txt}"
LEDGER_GEN="${LIMN_LEDGER_GEN:-}"
LEDGER_UNITS_DIR="${LIMN_LEDGER_UNITS_DIR:-$USER_UNIT_DIR}"
# Auto-assign band: pairs tailnet port N with local port N+100 (18005↔18105) — the pairing is obvious from the address alone.
TS_MIN="${LIMN_TS_MIN:-18005}"
TS_MAX="${LIMN_TS_MAX:-18099}"
LOCAL_OFFSET="${LIMN_LOCAL_OFFSET:-100}"
# Passed in by the CLI: the installed limn's Python, server, unit template, executable, and version.
# The server needs Python >= 3.10 (pyproject requires-python; server.py uses `match`, so 3.9 cannot even parse it and
# would die with a bare SyntaxError). The CLI passes the interpreter it runs on, which satisfies that by construction;
# run directly (tests, a checkout), the first python3 / python3.1x on PATH that does is used. macOS ships a
# /usr/bin/python3 3.9, so the first python3 found is not good enough by itself. Every command but help calls the
# interpreter (the helpers below use it), so it is chosen and checked here, once, and main() stops with the reason
# before any command runs.
PY_MIN_MAJOR=3 PY_MIN_MINOR=10
PY_FIX="run it through the installed limn command, or set LIMN_PYTHON to a Python >= $PY_MIN_MAJOR.$PY_MIN_MINOR"
py_version() { # py_version <interpreter> — prints its version (3.9.6); fails when it does not run as Python
    "$1" -c 'import sys; print("%d.%d.%d" % tuple(sys.version_info[:3]))' 2> /dev/null
}
py_new_enough() { # py_new_enough <version> — is <version> (3.9.6) at least PY_MIN_MAJOR.PY_MIN_MINOR?
    local major minor
    IFS=. read -r major minor _ <<< "$1"
    [[ "$major" =~ ^[0-9]+$ && "$minor" =~ ^[0-9]+$ ]] || return 1
    ((major > PY_MIN_MAJOR || (major == PY_MIN_MAJOR && minor >= PY_MIN_MINOR)))
}
# find_python — prints the interpreter to use; fails when there is none, with a one-line reason on stderr that names
# the interpreter, its version and the fix. LIMN_PYTHON is an explicit choice, so a too-old one is an error rather
# than silently replaced.
find_python() {
    local c p v first=""
    if [[ -n "${LIMN_PYTHON:-}" ]]; then
        if ! v=$(py_version "$LIMN_PYTHON"); then
            printf 'LIMN_PYTHON=%s does not run as Python — %s\n' "$LIMN_PYTHON" "$PY_FIX" >&2
            return 1
        fi
        py_new_enough "$v" && {
            printf '%s' "$LIMN_PYTHON"
            return 0
        }
        printf 'LIMN_PYTHON=%s is Python %s, limn needs >= %s.%s — %s\n' \
            "$LIMN_PYTHON" "$v" "$PY_MIN_MAJOR" "$PY_MIN_MINOR" "$PY_FIX" >&2
        return 1
    fi
    for c in python3 python3.14 python3.13 python3.12 python3.11 python3.10; do
        p=$(command -v "$c" 2> /dev/null) || continue
        if ! v=$(py_version "$p"); then
            [[ -n "$first" ]] || first="$p does not run as Python"
            continue
        fi
        py_new_enough "$v" && {
            printf '%s' "$p"
            return 0
        }
        [[ -n "$first" ]] || first="$p is Python $v"
    done
    printf 'no Python >= %s.%s on PATH (%s) — %s\n' \
        "$PY_MIN_MAJOR" "$PY_MIN_MINOR" "${first:-no python3 or python3.1x there}" "$PY_FIX" >&2
    return 1
}
PYTHON=""
PYTHON_WHY="" # why there is none - main() stops with it, except for help
# Bash before 5.1 (macOS has 3.2) hands a <<< over in a temporary file. Without room for one, read gets nothing: every Python
# would look too old here, and later a config would look empty.
if { read -r _ <<< x; } 2> /dev/null; then
    PYTHON=$(find_python 2> /dev/null) || PYTHON_WHY=$(find_python 2>&1 > /dev/null)
else
    PYTHON_WHY="the shell cannot write a temporary file — is the disk full?"
fi
_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# The folder holding the limn package (src/ in a checkout, site-packages when installed), for the Python helpers.
_PKG_ROOT="$(cd "$_HERE/../.." && pwd)"
SERVER="${LIMN_SERVER:-$_HERE/../server.py}"
UNIT_TEMPLATE="${LIMN_UNIT_TEMPLATE:-$_HERE/systemd/limn@.service}"
LIMN_BIN="${LIMN_BIN:-$(command -v limn || printf '%s' "$HOME/.local/bin/limn")}"
VERSION="${LIMN_VERSION:-?}"
# Source that update reinstalls from (the form uv tool install accepts). If --ref is given, @<ref> is appended.
REPO="${LIMN_REPO:-git+https://github.com/dartworklabs/limn}"
UV="${LIMN_UV:-uv}"
WAIT_S="${LIMN_WAIT:-240}"

die() {
    printf 'limn: %s\n' "$*" >&2
    exit 1
}
# misuse <what is wrong> — the command line itself is wrong, as opposed to something that could not be done: exit status 2, as for
# every command that Python reads. limn update answers 1 for it, as its table of exit codes says (instances.md).
misuse() {
    printf 'limn: %s\n' "$*" >&2
    exit 2
}
say() { printf '%s\n' "$*"; }
warn() { printf 'limn: warning: %s\n' "$*" >&2; }

# need_value <the arguments still to read> — dies when the option they start with is the last one, without its value. `shift 2`
# would then remove nothing, and the loop that reads the options would never end.
need_value() { (($# >= 2)) || misuse "$1 needs a value"; }

unit_of() { printf 'limn@%s.service' "$1"; }

# systemctl --user. SSH/non-login shells may not inherit the bus env vars even when the user
# manager is alive — recover the bus address via loginctl's RuntimePath (or /run/user/<uid> if unset).
sysu() {
    local runtime_dir="${XDG_RUNTIME_DIR:-}" user_id
    if [[ -z "$runtime_dir" ]]; then
        user_id=$(id -u)
        if command -v loginctl > /dev/null 2>&1; then
            runtime_dir=$(loginctl show-user "$user_id" -p RuntimePath --value 2> /dev/null) || runtime_dir=""
        fi
        [[ -z "$runtime_dir" && -d "/run/user/$user_id" ]] && runtime_dir="/run/user/$user_id"
    fi
    if [[ -n "$runtime_dir" ]]; then
        XDG_RUNTIME_DIR="$runtime_dir" \
            DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$runtime_dir/bus}" \
            systemctl --user "$@"
        return
    fi
    systemctl --user "$@"
}

# need_service_manager — stops where this account has no systemd user service manager, before a command writes or reserves
# anything for an instance that could not run.
need_service_manager() {
    local said
    if ! command -v systemctl > /dev/null 2>&1; then
        said="systemctl is not installed"
    else
        said=$(sysu show-environment 2>&1 > /dev/null) && return 0
        said=${said%%$'\n'*}
    fi
    die "an instance is a systemd user service, and there is none for this account (${said:-systemctl --user fails}) — run the server in a terminal instead: limn serve (limn doctor <folder> prints the whole command)"
}

# matches_ascii <text> <regex> — whether the text matches, with [a-z] meaning the 26 letters: in a locale such as en_US.UTF-8 it
# takes é too, which neither systemd nor the server takes in a name.
matches_ascii() (
    LC_ALL=C
    [[ "$1" =~ $2 ]]
)

valid_name() {
    matches_ascii "$1" '^[a-z0-9][a-z0-9-]*$' || return 1
    # `serve` collides with DATA_ROOT/serve, where `limn serve` keeps its state dir (the default state dir is DATA_ROOT/<name>).
    [[ "$1" != serve ]]
}
need_name() {
    [[ -n "${1:-}" ]] || misuse "a name is required"
    valid_name "$1" || die "name must match [a-z0-9-]+ (must start with a letter/digit, 'serve' is reserved): '$1'"
}
# No leading zero (bash reads 02000 as 1024, the server as 2000) and at most five digits (a longer number wraps around in (( ))).
valid_port() { [[ "$1" =~ ^[1-9][0-9]{3,4}$ ]] && (($1 >= 1024 && $1 <= 65535)); }

# ── config file ──
# The format is a subset of a systemd EnvironmentFile: one `KEY=VALUE` line, values are bare or
# wrapped in one layer of double quotes. Never sourced by the shell — a config-file line must never
# become code. Writing rejects quotes/backslash/$/backtick/newline, so no two parsers can read it differently.
# Refuses an instance whose manuscript folder is not there (renamed, moved, on a drive that is away), and says what to
# change. Its pins are in its state folder, which does not move with the manuscript.
need_manuscript() { # need_manuscript <name>, after load
    [[ -n "$C_MANUSCRIPT" && -d "$C_MANUSCRIPT" ]] \
        || die "MANUSCRIPT dir does not exist: '$C_MANUSCRIPT' — if the folder was renamed or moved, put its new path after MANUSCRIPT in $C_FILE and run: limn start $1 (its pins are kept)"
}
conf_of() { printf '%s/%s.env' "$CONFIG_DIR" "$1"; }
src_of() { printf '%s/%s.env' "$SOURCE_DIR" "$1"; }

env_get() { # env_get <file> <KEY>; in the C locale, so that every awk takes the same characters for spaces
    LC_ALL=C awk -v k="$2" -v q="'" '
        { sub(/\r$/, "") }
        $0 ~ "^[[:space:]]*" k "=" {
            v = $0; sub("^[[:space:]]*" k "=", "", v); sub(/[[:space:]]+$/, "", v)
            a = substr(v, 1, 1); b = substr(v, length(v), 1)
            if (length(v) >= 2 && a == b && (a == "\"" || a == q)) v = substr(v, 2, length(v) - 2)
            val = v; found = 1
        }
        END { if (found) print val }' "$1"
}

# plain_port <PORT value> — without the leading zeros an older limn took: the server reads the value as a decimal number, bash
# as an octal one. Printed; anything else as it is, for valid_port to refuse.
plain_port() {
    if [[ "$1" =~ ^0+([1-9][0-9]*)$ ]]; then printf '%s' "${BASH_REMATCH[1]}"; else printf '%s' "$1"; fi
}

# Reads an instance's config into C_* globals.
load() { # load <name>
    local f
    f=$(conf_of "$1")
    [[ -f "$f" ]] || f=$(src_of "$1")
    [[ -f "$f" ]] || return 1
    C_FILE=$f
    C_KIND=$(env_get "$f" KIND)
    if [[ -n "$C_KIND" && "$C_KIND" != home ]]; then
        warn "this limn does not know KIND=$C_KIND — a newer one wrote $f"
        return 1
    fi
    C_ADDRESS=$(env_get "$f" ADDRESS)
    C_BUILDS=$(env_get "$f" BUILDS)
    C_LABEL=$(env_get "$f" LABEL)
    C_ACCENT=$(env_get "$f" ACCENT)
    C_UI_LANG=$(env_get "$f" UI_LANG)
    C_MANUSCRIPT=$(env_get "$f" MANUSCRIPT)
    C_MAIN=$(env_get "$f" MAIN)
    C_PORT=$(plain_port "$(env_get "$f" PORT)")
    C_TS_PORT=$(plain_port "$(env_get "$f" TS_PORT)")
    C_STATE_DIR=$(env_get "$f" STATE_DIR)
    [[ -n "$C_STATE_DIR" ]] || C_STATE_DIR="$DATA_ROOT/$1"
    C_GIT_PULL=$(env_get "$f" GIT_PULL)
    C_EXTRA_ARGS=$(env_get "$f" EXTRA_ARGS)
    C_DOCS=$(env_get "$f" DOCS)
    C_DOC_BUILDS=$(env_get "$f" DOC_BUILDS)
    C_PAIRS=$(env_get "$f" PAIRS)
    # Access control (v0.2). All optional — a v0.1 config sets none of them and runs exactly as before.
    C_AUTH=$(env_get "$f" AUTH)
    C_AGENT_LOOPBACK=$(env_get "$f" AGENT_LOOPBACK)
    C_TAILNET_AGENT=$(env_get "$f" TAILNET_AGENT)
    C_BIND=$(env_get "$f" BIND)
    C_PUBLIC_HOSTS=$(env_get "$f" PUBLIC_HOSTS)
    C_TRUSTED_PROXIES=$(env_get "$f" TRUSTED_PROXIES)
    C_PROXY_USER_HEADER=$(env_get "$f" PROXY_USER_HEADER)
    C_PROXY_NAME_HEADER=$(env_get "$f" PROXY_NAME_HEADER)
    C_PROXY_EMAIL_HEADER=$(env_get "$f" PROXY_EMAIL_HEADER)
    C_MEMBERS_ONLY=$(env_get "$f" MEMBERS_ONLY)
    C_LOCAL_USER=$(env_get "$f" LOCAL_USER)
}

# emit_access — the access-control keys of the loaded config (C_*), for rewriting a config without losing them.
emit_access() {
    emit AUTH "$C_AUTH"
    emit AGENT_LOOPBACK "$C_AGENT_LOOPBACK"
    emit TAILNET_AGENT "$C_TAILNET_AGENT"
    emit BIND "$C_BIND"
    emit PUBLIC_HOSTS "$C_PUBLIC_HOSTS"
    emit TRUSTED_PROXIES "$C_TRUSTED_PROXIES"
    emit PROXY_USER_HEADER "$C_PROXY_USER_HEADER"
    emit PROXY_NAME_HEADER "$C_PROXY_NAME_HEADER"
    emit PROXY_EMAIL_HEADER "$C_PROXY_EMAIL_HEADER"
    emit MEMBERS_ONLY "$C_MEMBERS_ONLY"
    emit LOCAL_USER "$C_LOCAL_USER"
}

valid_auth() { [[ "$1" == tailscale || "$1" == local || "$1" == trusted-proxy ]]; }
# UI_LANG / --ui-lang: the viewer's interface languages (limn serve --ui-lang), or empty (the browser's language decides).
valid_ui_lang() { [[ -z "$1" || "$1" == ko || "$1" == en ]]; }

# is_loopback_addr <addr> — the same rule as the server's is_loopback_bind (127.0.0.0/8, ::1, localhost).
is_loopback_addr() {
    [[ "$1" == localhost || "$1" == 127.0.0.1 || "$1" == ::1 ]] && return 0
    "$PYTHON" -c 'import ipaddress, sys
sys.exit(0 if ipaddress.ip_address(sys.argv[1]).is_loopback else 1)' "$1" 2> /dev/null
}
valid_ip() {
    [[ "$1" == localhost ]] && return 0
    "$PYTHON" -c 'import ipaddress, sys; ipaddress.ip_address(sys.argv[1])' "$1" 2> /dev/null
}

# access_args — validates the access keys of the loaded config and fills ACCESS_ARGS with server flags. Dies with
# a clear message on a value the server would refuse (instead of the unit restarting into the same error). Unset
# keys add no flag, so a v0.1 config yields exactly the v0.1 argv.
access_args() {
    ACCESS_ARGS=()
    local auth=${C_AUTH:-tailscale} bind=${C_BIND:-127.0.0.1} loop=1 h
    [[ -z "$C_AUTH" ]] || valid_auth "$C_AUTH" || die "AUTH must be tailscale, local or trusted-proxy: '$C_AUTH'"
    [[ -z "$C_AGENT_LOOPBACK" || "$C_AGENT_LOOPBACK" == 0 || "$C_AGENT_LOOPBACK" == 1 ]] || die "AGENT_LOOPBACK must be 0 or 1: '$C_AGENT_LOOPBACK'"
    [[ -z "$C_TAILNET_AGENT" || "$C_TAILNET_AGENT" == 0 || "$C_TAILNET_AGENT" == 1 ]] || die "TAILNET_AGENT must be 0 or 1: '$C_TAILNET_AGENT'"
    [[ -z "$C_MEMBERS_ONLY" || "$C_MEMBERS_ONLY" == 0 || "$C_MEMBERS_ONLY" == 1 ]] || die "MEMBERS_ONLY must be 0 or 1: '$C_MEMBERS_ONLY'"
    if [[ -n "$C_BIND" ]]; then
        valid_ip "$C_BIND" || die "BIND must be an IP address (or localhost): '$C_BIND'"
    fi
    is_loopback_addr "$bind" || loop=0
    if [[ "$loop" == 0 && "$auth" != trusted-proxy && " $C_EXTRA_ARGS " != *" --i-know-this-is-insecure "* ]]; then
        die "BIND=$bind is not loopback: set AUTH=trusted-proxy (behind an authenticating proxy), or keep 127.0.0.1 and use tailscale serve"
    fi
    if [[ "$C_AGENT_LOOPBACK" == 1 && ("$auth" != tailscale || "$loop" == 0) ]]; then
        die "AGENT_LOOPBACK=1 works only with AUTH=tailscale on a loopback BIND — give agents a token: limn token create <name>"
    fi
    if [[ "$C_TAILNET_AGENT" == 1 && ("$auth" != tailscale || "$loop" == 0 || "$C_AGENT_LOOPBACK" == 0) ]]; then
        die "TAILNET_AGENT=1 needs the loopback agent (AUTH=tailscale, a loopback BIND, AGENT_LOOPBACK not 0) — give remote agents a token instead: limn token create <name>"
    fi
    if [[ -n "$C_PUBLIC_HOSTS" ]]; then
        local hosts=() one
        IFS=',' read -ra hosts <<< "$C_PUBLIC_HOSTS"
        for one in "${hosts[@]}"; do
            [[ "$one" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?$ ]] || die "PUBLIC_HOSTS takes host names with an optional :port, comma-separated: '$one'"
        done
    fi
    [[ -z "$C_TRUSTED_PROXIES" || "$C_TRUSTED_PROXIES" =~ ^[0-9A-Fa-f:.,/]+$ ]] || die "TRUSTED_PROXIES takes IP addresses/CIDR ranges, comma-separated: '$C_TRUSTED_PROXIES'"
    for h in "$C_PROXY_USER_HEADER" "$C_PROXY_NAME_HEADER" "$C_PROXY_EMAIL_HEADER"; do
        [[ -z "$h" || "$h" =~ ^[A-Za-z0-9][A-Za-z0-9-]*$ ]] || die "PROXY_*_HEADER takes an HTTP header name: '$h'"
    done
    [[ -z "$C_LOCAL_USER" || "$C_LOCAL_USER" =~ ^[A-Za-z0-9._@+-]+$ ]] || die "LOCAL_USER takes a login without spaces: '$C_LOCAL_USER'"
    [[ -n "$C_AUTH" ]] && ACCESS_ARGS+=(--auth "$C_AUTH")
    [[ "$C_AGENT_LOOPBACK" == 0 ]] && ACCESS_ARGS+=(--no-agent-loopback)
    [[ "$C_AGENT_LOOPBACK" == 1 ]] && ACCESS_ARGS+=(--agent-loopback)
    [[ "$C_TAILNET_AGENT" == 1 ]] && ACCESS_ARGS+=(--tailnet-agent)
    [[ -n "$C_BIND" ]] && ACCESS_ARGS+=(--bind "$C_BIND")
    [[ -n "$C_PUBLIC_HOSTS" ]] && ACCESS_ARGS+=(--public-host "$C_PUBLIC_HOSTS")
    [[ -n "$C_TRUSTED_PROXIES" ]] && ACCESS_ARGS+=(--trusted-proxies "$C_TRUSTED_PROXIES")
    [[ -n "$C_PROXY_USER_HEADER" ]] && ACCESS_ARGS+=(--proxy-user-header "$C_PROXY_USER_HEADER")
    [[ -n "$C_PROXY_NAME_HEADER" ]] && ACCESS_ARGS+=(--proxy-name-header "$C_PROXY_NAME_HEADER")
    [[ -n "$C_PROXY_EMAIL_HEADER" ]] && ACCESS_ARGS+=(--proxy-email-header "$C_PROXY_EMAIL_HEADER")
    [[ "$C_MEMBERS_ONLY" == 1 ]] && ACCESS_ARGS+=(--members-only)
    [[ -n "$C_LOCAL_USER" ]] && ACCESS_ARGS+=(--local-user "$C_LOCAL_USER")
    return 0
}

# char_count <text> — how many characters the UTF-8 text has, in any locale: ${#x} counts bytes where the locale is not a UTF-8
# one (LC_ALL=C, or a locale this machine does not have), and a Hangul syllable is three. Every byte but the ones that continue a
# character is counted. Printed.
char_count() {
    (
        LC_ALL=C
        leading=${1//[$'\x80'-$'\xbf']/}
        printf '%s' "${#leading}"
    )
}

# safe_value <value> — is this value safe to write to a config file? Not one with a sign the config's readers take for their
# own, nor one the server refuses in a name (startup.name_refusal): bytes that are not UTF-8, or a character that Python
# ends a line at.
safe_value() {
    # '\' below is a pattern for one literal backslash, not an attempt to escape a quote.
    # shellcheck disable=SC1003
    case "$1" in
        *'"'* | *"'"* | *'\'* | *'$'* | *'`'* | *$'\n'* | *$'\r'*) return 1 ;;
    esac
    matches_ascii "$1" '[^ -~]' || return 0
    "$PYTHON" -S -X utf8 -c 'import sys
text = sys.argv[1]
sys.exit(len((text + "x").splitlines()) > 1 or text != text.encode("utf-8", "replace").decode())' "$1"
}

# option_args <option> <value> — fills OPTION_ARGS with the two as the server's parser takes them: in one word
# (--main=-x.tex) for a value that begins with a dash, which it reads as another option when it stands alone.
option_args() {
    if [[ "$2" == -* ]]; then OPTION_ARGS=("$1=$2"); else OPTION_ARGS=("$1" "$2"); fi
}

emit() { # emit <KEY> <value> — emits no line at all if empty
    [[ -n "$2" ]] || return 0
    # Values containing whitespace or `#` get quoted (some parsers read `#` as a comment).
    if [[ "$2" == *[[:space:]]* || "$2" == *'#'* ]]; then printf '%s="%s"\n' "$1" "$2"; else printf '%s=%s\n' "$1" "$2"; fi
}

# save_conf <file> <text> — makes the text the whole content of a config or of the unit, a link followed to its target. It is
# written beside the file, brought to the disk and moved into its place, so a full disk, a killed command or a loss of power
# leaves the old file or the new one, never an empty one. Fails when it cannot. A `sync` that takes no file (macOS) brings
# everything to the disk instead.
save_conf() {
    local f tmp
    f=$(physical_file "$1") || return 1
    tmp="$f.new.$$"
    if { [[ ! -e "$f" ]] || cp -p "$f" "$tmp"; } && printf '%s\n' "$2" > "$tmp" && sync "$tmp" && mv -f "$tmp" "$f"; then
        sync "$(dirname "$f")" || true # the new name; without it a loss of power may bring the old file back, whole
        return 0
    fi
    rm -f "$tmp"
    return 1
}

instances() { # names that have a config (home config + repo source)
    {
        local f
        for f in "$CONFIG_DIR"/*.env "$SOURCE_DIR"/*.env; do
            [[ -e "$f" ]] && basename "$f" .env
        done
    } | sort -u | while IFS= read -r n; do valid_name "$n" && printf '%s\n' "$n"; done
}

# ── port ledger ──
# The source of truth for port reservations is the instance config file (PORT=/TS_PORT=). The ledger
# file (LEDGER) is supplementary data listing ports advertised by other serving units on this
# machine — read if present, and only regenerated when a generator (LEDGER_GEN) is configured. Never
# hand-write the ledger.
own_port_lines() { # ports from instance configs → "<port> limn@<name>"
    local n
    for n in $(instances); do
        load "$n" || continue
        [[ -n "$C_PORT" ]] && printf '%s limn@%s\n' "$C_PORT" "$n"
        [[ -n "$C_TS_PORT" ]] && printf '%s limn@%s\n' "$C_TS_PORT" "$n"
    done
    return 0
}
# generate_ledger — the lines LEDGER_GEN prints for the unit files and for every config that instances reads: also those of
# the source dir, which hold a reservation before they are linked. The generator is asked once per folder, because a script may
# insist on its two arguments. A linked config is seen twice and its lines given once. Fails when the generator does.
generate_ledger() {
    local units=$LEDGER_UNITS_DIR tmp="" rc=0
    if [[ ! -d "$units" ]]; then tmp=$(mktemp -d) && units=$tmp; fi
    {
        "$LEDGER_GEN" "$units" "$CONFIG_DIR" && {
            [[ "$SOURCE_DIR" == "$CONFIG_DIR" || ! -d "$SOURCE_DIR" ]] \
                || "$LEDGER_GEN" "$units" "$SOURCE_DIR" | sed -n '/^[0-9]/p' # its comments are in the ledger already
        }
    } | awk '!/^[0-9]/ || !seen[$0]++' || rc=$?
    [[ -z "$tmp" ]] || rmdir "$tmp"
    return "$rc"
}
ledger_lines() {
    {
        if [[ -n "$LEDGER_GEN" ]]; then
            generate_ledger
        elif [[ -f "$LEDGER" ]]; then
            grep -vE '^[[:space:]]*(#|$)' "$LEDGER"
        fi
        own_port_lines
    } | sort -k1,1n -k2,2 | uniq
    return 0
}
ledger_refresh() { # regenerates the ledger only when a generator is set. Otherwise nothing to do (the config file is already the reservation).
    [[ -n "$LEDGER_GEN" ]] || return 0
    mkdir -p "$(dirname "$LEDGER")" || return 1
    local t
    t=$(mktemp "$(dirname "$LEDGER")/.limn-ledger.XXXXXX") || return 1
    if generate_ledger > "$t"; then
        mv -f "$t" "$LEDGER"
    else
        rm -f "$t"
        warn "could not regenerate the port ledger: $LEDGER"
        return 1
    fi
}

# ts_map [<seconds>] — tailnet serve entries: one line per "<tailnet port> <proxy target or -> <funnel 0|1> <uid or ->". The
# uid is the account limn-tailnet published the entry for (OWNER_PATH in tailnet_helper_service.py). With <seconds>, no lines
# when tailscale takes longer to answer. Fails, without a line, when it does not answer or limn cannot read the answer.
ts_map() {
    command -v tailscale > /dev/null 2>&1 || return 0
    ${1:+with_timeout "$1"} tailscale serve status --json 2> /dev/null | "$PYTHON" -c '
import json, sys
rows, seen = [], set()
try:
    d = json.load(sys.stdin) or {}
    web = d.get("Web") or {}
    fun = d.get("AllowFunnel") or {}
    funnel_ports = {k.rsplit(":", 1)[-1] for k, v in fun.items() if v}
    for hp, cfg in web.items():
        port = hp.rsplit(":", 1)[-1] if ":" in hp else "443"
        h = (cfg or {}).get("Handlers") or {}
        root = h.get("/") or {}
        proxy = root.get("Proxy") or (next(iter(h.values()), {}) or {}).get("Proxy") or "-"
        uid = str((h.get("/.limn-tailnet-uid") or {}).get("Text"))
        seen.add(port)
        rows.append((port, proxy, 1 if port in funnel_ports else 0, uid if uid.isascii() and uid.isdigit() else "-"))
    for port in (d.get("TCP") or {}):
        if port not in seen:
            rows.append((port, "-", 1 if port in funnel_ports else 0, "-"))
except Exception:
    sys.exit(1)
for row in rows:
    print(*row)
'
}
ts_proxy_of() { ts_map "${2:-}" | awk -v p="$1" '$1 == p { print $2; exit }'; } # ts_proxy_of <tailnet port> [<seconds>]
# serve_state <tailnet port> — where the port leads: its target, none, or that tailscale does not say, for people. Printed.
serve_state() {
    local map to
    if map=$(ts_map "$TS_QUERY_S"); then
        to=$(awk -v p="$1" '$1 == p { print $2; exit }' <<< "$map")
        printf '%s' "${to:-none}"
    else
        printf 'unknown, tailscale does not answer'
    fi
}
# other_account_to <local port> — the uid of another account for which an entry of the ts_map on stdin leads to that local
# port, whatever its tailnet port, or nothing.
other_account_to() { awk -v to="http://127.0.0.1:$1" -v me="$(id -u)" '$2 == to && $4 != "-" && $4 != me { print $4; exit }'; }
# ts_other_account_to <local port> [<seconds>] — other_account_to of what tailscale serves now, nothing also when it takes longer
# than <seconds> to answer.
ts_other_account_to() { ts_map "${2:-}" | other_account_to "$1"; }

listening() { # is anything LISTENing on any address (also catches binds to only the tailnet IP)
    if command -v ss > /dev/null 2>&1; then
        [[ -n "$(ss -ltnH "sport = :$1" 2> /dev/null)" ]]
        return
    fi
    # If ss is unavailable (macOS), try binding to all addresses — fails if the port is taken.
    ! "$PYTHON" -c 'import socket,sys
s=socket.socket(); s.bind(("0.0.0.0", int(sys.argv[1]))); s.close()' "$1" 2> /dev/null
}

# Read the ledger and serve list only once while picking a port (re-reading per candidate would mean
# hundreds of generator/tailscale calls for one band scan). Only the LISTEN check runs per candidate.
snapshot_ledger() { _SNAP_LEDGER=$(ledger_lines); }
# snapshot_serve — the other half, asked of tailscale for TS_QUERY_S seconds at most. It does not need the lock: the entry of
# another instance comes after its config, which is in the ledger.
snapshot_serve() {
    _SNAP_TS=$(ts_map "$TS_QUERY_S") \
        || warn "tailscale does not answer, so a tailnet port that something other than limn publishes is not seen as taken"
}
# port_taken <port> [<own name>] — if the ledger, LISTEN, or serve catches it, prints the reason and returns 0.
port_taken() {
    local p=$1 me=${2:-} who
    who=$(awk -v p="$p" -v me="limn@$me" '$1 == p && $2 != me { print $2; exit }' <<< "${_SNAP_LEDGER:-}")
    if [[ -n "$who" ]]; then printf 'reserved in the ledger(%s)' "$who"; return 0; fi
    if listening "$p"; then printf 'already LISTENing'; return 0; fi
    who=$(awk -v p="$p" '$1 == p { print $2; exit }' <<< "${_SNAP_TS:-}")
    if [[ -n "$who" ]]; then printf 'already used by tailscale serve(%s)' "$who"; return 0; fi
    return 1
}

pick_pair() { # one free (tailnet, local) pair
    local ts lp
    for ((ts = TS_MIN; ts <= TS_MAX; ts++)); do
        lp=$((ts + LOCAL_OFFSET))
        port_taken "$ts" > /dev/null && continue
        port_taken "$lp" > /dev/null && continue
        printf '%s %s\n' "$ts" "$lp"
        return 0
    done
    return 1
}

# tailnet_host — this machine's tailnet name as tailscale gives it now, or nothing. A name it gives is recorded
# (record_tailnet_host), so every command that asks tailscale keeps the record current. The question waits at most
# TS_QUERY_S seconds (with_timeout): a tailscaled that hangs at boot must not hold up limn run, or any command.
TS_QUERY_S=3
tailnet_host() {
    local h
    command -v tailscale > /dev/null 2>&1 || return 0
    h=$(with_timeout "$TS_QUERY_S" tailscale status --json 2> /dev/null | "$PYTHON" -c '
import json, sys
try:
    print((json.load(sys.stdin).get("Self") or {}).get("DNSName", "").rstrip("."))
except Exception:
    pass')
    [[ -n "$h" ]] || return 0
    record_tailnet_host "$h"
    printf '%s\n' "$h"
}

# ── this machine's tailnet name, recorded (docs/adr/0058-document-claims.md) ──
# An instance started at boot may run before tailscale answers; without its tailnet name it would not know its own
# address and would refuse the documents it claims. So the last name tailscale gave is kept in the config folder,
# with the machine it was seen on. Never in LIMN_SOURCE_DIR: several machines may share that folder, and another
# machine's name would make an instance take that machine's claims. Not a config key, so in no <name>.env.
host_record_of() { printf '%s/tailnet-host' "$CONFIG_DIR"; }
valid_host() { [[ "$1" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$ ]]; }

# record_tailnet_host <host> — writes the record when it differs, atomically (a temporary file renamed over it).
# Best effort: no config folder, an invalid name or a failed write leave the record as it was, silently.
record_tailnet_host() {
    local f t machine
    valid_host "$1" && [[ -d "$CONFIG_DIR" ]] || return 0
    f=$(host_record_of)
    machine=$(uname -n)
    [[ -n "$machine" ]] && safe_value "$machine" || return 0
    if [[ -f "$f" && "$(env_get "$f" TS_HOST)" == "$1" && "$(env_get "$f" MACHINE)" == "$machine" ]]; then
        return 0
    fi
    t=$(mktemp "$CONFIG_DIR/.tailnet-host.XXXXXX" 2> /dev/null) || return 0
    if {
        printf '# The tailnet name tailscale last gave on this machine, written by limn. limn run uses it while\n'
        printf '# tailscale does not answer (docs/adr/0058-document-claims.md). Not sourced by the shell.\n'
        emit TS_HOST "$1"
        emit MACHINE "$machine"
    } > "$t" && mv -f "$t" "$f" 2> /dev/null; then
        return 0
    fi
    rm -f "${t:?}"
    return 0
}

# recorded_tailnet_host — the recorded tailnet name when it was recorded on this machine (MACHINE is uname -n) and is
# a valid name, or nothing.
recorded_tailnet_host() {
    local f h
    f=$(host_record_of)
    [[ -f "$f" && ! -L "$f" ]] || return 0
    [[ "$(env_get "$f" MACHINE)" == "$(uname -n)" ]] || return 0
    h=$(env_get "$f" TS_HOST)
    valid_host "$h" && printf '%s\n' "$h"
    return 0
}

# own_tailnet_host — sets OWN_HOST to this machine's tailnet name and OWN_HOST_FROM to where it came from: live
# (tailscale answered) or recorded (it did not; the recorded name). Both empty when neither knows the name.
own_tailnet_host() {
    OWN_HOST=$(tailnet_host)
    OWN_HOST_FROM=live
    if [[ -z "$OWN_HOST" ]]; then
        OWN_HOST=$(recorded_tailnet_host)
        OWN_HOST_FROM=recorded
    fi
    [[ -n "$OWN_HOST" ]] || OWN_HOST_FROM=""
    return 0
}
url_of() { # url_of <tailnet port>
    local h
    h=$(tailnet_host)
    if [[ -n "$h" ]]; then printf 'https://%s:%s/' "$h" "$1"; else printf 'https://<device>.<tailnet>.ts.net:%s/' "$1"; fi
}
# instance_url <tailnet host> <tailnet port> — the instance's tailnet URL as url_of prints it, or nothing when the
# host is unknown or the port is not set: the address document claims compare (docs/adr/0058-document-claims.md).
instance_url() {
    [[ -n "$1" ]] && valid_port "${2:-x}" && printf 'https://%s:%s/' "$1" "$2"
    return 0
}

# ── document claims (docs/adr/0058-document-claims.md) ──
# claims_py <check|status|entry|hint|present> <arg...> — limn.administration.document_claims_application's main, run by
# the installed limn's Python in isolated mode (-I: nothing from the current folder, which may be a manuscript, is
# imported).
claims_py() {
    "$PYTHON" -I -X utf8 -c 'import sys
sys.path.insert(0, sys.argv[1])
from limn.administration.document_claims_application import main
sys.exit(main(sys.argv[2:]))' "$_PKG_ROOT" "$@"
}

# redact_url <url> — the origin URL without the credentials it may embed, by the server's own rule
# (limn.runtime.startup.redact_remote_url, docs/adr/0062): the snippet is pasted into a repository's AGENTS.md.
redact_url() {
    "$PYTHON" -I -X utf8 -c 'import sys
sys.path.insert(0, sys.argv[1])
from limn.runtime.startup import redact_remote_url
print(redact_remote_url(sys.argv[2]))' "$_PKG_ROOT" "$1"
}

# sibling_ports <name> — "<other>=<tailnet port>" for every other instance in this config folder published on the
# tailnet (its AUTH lets limn publish it with tailscale serve: serve_allowed_for) with a tailnet port.
sibling_ports() {
    local o
    for o in $(instances); do
        [[ "$o" != "$1" ]] || continue
        (load "$o" && serve_allowed_for "$C_AUTH" && valid_port "${C_TS_PORT:-x}" && printf '%s=%s\n' "$o" "$C_TS_PORT") || true
    done
}

# doc_server_args <manuscript> <DOCS> <MAIN> — appends the server's document arguments to SERVER_ARGS as limn run passes
# them: --manuscript, then --doc for each of DOCS, or else --main MAIN (neither: the server detects the main .tex).
doc_server_args() {
    local d specs=()
    SERVER_ARGS+=(--manuscript "$1")
    if [[ -n "$2" ]]; then
        IFS=';' read -ra specs <<< "$2"
        for d in "${specs[@]}"; do
            option_args --doc "$d"
            SERVER_ARGS+=("${OPTION_ARGS[@]}")
        done
    elif [[ -n "$3" ]]; then
        option_args --main "$3"
        SERVER_ARGS+=("${OPTION_ARGS[@]}")
    fi
}

# config_server_args [DOCS] — fills SERVER_ARGS with the server arguments limn run builds from the loaded config (C_*):
# the documents (doc_server_args; a DOCS given replaces the config's documents, as limn doc add will write it) with a
# --doc-build for each entry of C_DOC_BUILDS when there are DOCS (a caller that changes it sets it first; a figure
# document with a build command is served, and so judged, before its map exists - docs/adr/0059 D8) and a --pair for
# each entry of C_PAIRS, the access
# flags (access_args, PUBLIC_HOSTS among them; none when a key would make run refuse) and EXTRA_ARGS split on
# whitespace, as run splits it. claims_py reads them with the server's own parser and picks the documents by the
# server's own rules, so a --doc, --public-host or --instance-url in EXTRA_ARGS counts for the instance manager as it
# does for the server.
config_server_args() {
    local line extra=() builds=() b pairs=() docs=${1-$C_DOCS}
    SERVER_ARGS=()
    if [[ $# -gt 0 ]]; then
        doc_server_args "$C_MANUSCRIPT" "$1" ""
    else
        doc_server_args "$C_MANUSCRIPT" "$C_DOCS" "$C_MAIN"
    fi
    if [[ -n "$docs" && -n "$C_DOC_BUILDS" ]]; then
        IFS=';' read -ra builds <<< "$C_DOC_BUILDS"
        for b in "${builds[@]}"; do
            option_args --doc-build "$b"
            SERVER_ARGS+=("${OPTION_ARGS[@]}")
        done
    fi
    if [[ -n "$docs" && -n "$C_PAIRS" ]]; then
        IFS=';' read -ra pairs <<< "$C_PAIRS"
        for b in "${pairs[@]}"; do
            option_args --pair "$b"
            SERVER_ARGS+=("${OPTION_ARGS[@]}")
        done
    fi
    while IFS= read -r line; do
        [[ -n "$line" ]] && SERVER_ARGS+=("$line")
    done < <( (access_args && printf '%s\n' "${ACCESS_ARGS[@]+"${ACCESS_ARGS[@]}"}") 2> /dev/null)
    if [[ -n "$C_EXTRA_ARGS" ]]; then
        read -r -a extra <<< "$C_EXTRA_ARGS"
        SERVER_ARGS+=("${extra[@]+"${extra[@]}"}")
    fi
    return 0
}

# claims_args <name> <TS_PORT> <AUTH> <claimed|always> [server arg...] — fills CLAIMS_ARGS with the arguments of
# claims_py for an instance: its name and its server arguments (config_server_args, or what limn add will write), and
# its addresses (claims_url) - with claimed only when a repository of the documents those arguments serve has a claims
# file (claims_py present), so a command does not wait on tailscale for claims that are not there; with always (limn
# snippet, which prints the claim to commit) in any case.
claims_args() {
    local n=$1 ts=$2 auth=$3 when=$4 a
    shift 4
    CLAIMS_ARGS=(--name "$n")
    CLAIMS_URL_ASKED=0
    for a in "$@"; do CLAIMS_ARGS+=(--server-arg "$a"); done
    if [[ "$when" == always ]] || claims_py present "${CLAIMS_ARGS[@]}"; then
        claims_url "$n" "$ts" "$auth"
    fi
    return 0
}

# claims_url <name> <TS_PORT> <AUTH> — adds, once, this instance's tailnet URL and the other instances here
# (<name>=<URL>, sibling_ports) to CLAIMS_ARGS, when this machine's tailnet name is known (from tailscale, or else
# recorded: own_tailnet_host). The tailnet URL only for an instance published on the tailnet - its AUTH lets limn
# publish it with tailscale serve (serve_allowed_for), as limn run's LIMN_INSTANCE_URL: an instance behind its own
# proxy (AUTH=trusted-proxy) is reached at its public host, which claims_py reads from its server arguments.
claims_url() {
    local n=$1 ts=$2 auth=$3 host url o p
    [[ "$CLAIMS_URL_ASKED" == 0 ]] || return 0
    CLAIMS_URL_ASKED=1
    own_tailnet_host
    host=$OWN_HOST
    [[ -n "$host" ]] || return 0
    if serve_allowed_for "$auth"; then
        url=$(instance_url "$host" "$ts")
        [[ -z "$url" ]] || CLAIMS_ARGS+=(--url "$url")
    fi
    while IFS='=' read -r o p; do
        [[ -n "$o" ]] && CLAIMS_ARGS+=(--sibling "$o=$(instance_url "$host" "$p")")
    done < <(sibling_ports "$n")
    return 0
}

# ignores_claims <EXTRA_ARGS> — whether the server arguments already hold --ignore-claims.
ignores_claims() { [[ " $1 " == *" --ignore-claims "* ]]; }

# claims_check <name> <action> <ignore 0|1> <EXTRA_ARGS> — the instance manager's early refusal: dies (the message
# names the claiming URL and what to do) when another instance claims a document of CLAIMS_ARGS, or a claims file
# cannot be used. With ignore, or --ignore-claims already in EXTRA_ARGS, it warns and goes on.
claims_check() {
    local action=$2 ignore=$3 server_args=$4 flag=()
    if [[ "$ignore" == 1 ]] || ignores_claims "$server_args"; then
        flag=(--ignore-claims)
    fi
    claims_py check "${CLAIMS_ARGS[@]}" --action "$action" "${flag[@]+"${flag[@]}"}" || exit 1
}

# ── unit template ──
# Fills in the packaged limn@.service for this machine and writes it to USER_UNIT_DIR (a copy, not a
# symlink — the package path can change when uv reinstalls the tool). Fields filled in: the executable
# (@LIMN_BIN@), the config dir (@LIMN_CONFIG_DIR@), and the unit's PATH (@LIMN_PATH@ — systemd doesn't
# go through shell rc files, so it can't inherit the TeX path).
#
# A unit limn already wrote keeps its PATH unless it reaches only the distribution's pdflatex (or none)
# and this shell's PATH reaches another: `limn update` run over a non-login SSH shell finds the
# distribution's pdflatex (no TeX Live on that PATH), and taking that shell's PATH switched every
# instance's rebuilds to a TeX without the journal classes. The comparison is on the pdflatex each PATH
# reaches, not on whether it reaches one: every PATH here ends in /usr/bin:/bin, so on a machine with
# the distribution's TeX each of them reaches some pdflatex. Both reaching the same pdflatex keeps the
# old PATH too (it may carry directories LIMN_UNIT_PATH added). A new PATH is taken for a first unit,
# when the old one reaches only the distribution's pdflatex (or none) and this shell's is another, and
# through LIMN_UNIT_PATH.
installed_unit_path() { # the PATH line of the unit limn generated, if there is one
    local f="$USER_UNIT_DIR/limn@.service"
    if [[ ! -f "$f" || -L "$f" ]] || ! grep -q '^# limn:generated' "$f"; then return 0; fi
    # Back from how render_unit writes it: quoted and escaped when it has to be, with each % doubled.
    sed -nE -e '/^Environment="PATH=.*"$/{' -e 's/^Environment="PATH=(.*)"$/\1/' -e 's/\\(["\\])/\1/g' -e p -e '}' \
        -e 's/^Environment=PATH=//p' "$f" | sed 's/%%/%/g' | head -n 1
}
tex_on() { # tex_on <PATH> — the pdflatex a lookup along PATH would run, or nothing
    local d dirs
    [[ -n "$1" ]] || return 0
    IFS=: read -r -a dirs <<< "$1"
    for d in "${dirs[@]}"; do
        if [[ -n "$d" && -x "$d/pdflatex" && ! -d "$d/pdflatex" ]]; then
            printf '%s' "$d/pdflatex"
            return 0
        fi
    done
}
distro_tex() { # distro_tex <pdflatex path> — empty, or in a directory the distribution's packages own
    case "$1" in "" | /usr/bin/* | /bin/*) return 0 ;; *) return 1 ;; esac
}
unit_path() {
    if [[ -n "${LIMN_UNIT_PATH:-}" ]]; then
        printf '%s' "$LIMN_UNIT_PATH"
        return
    fi
    local out="" d tex old old_tex new_tex
    tex=$(command -v pdflatex 2> /dev/null || true)
    for d in ${tex:+"$(dirname "$tex")"} /usr/local/bin /usr/bin /bin; do
        case ":$out:" in *":$d:"*) continue ;; esac
        out="${out:+$out:}$d"
    done
    old=$(installed_unit_path)
    if [[ -n "$old" && "$old" != "$out" ]]; then
        old_tex=$(tex_on "$old")
        new_tex=$(tex_on "$out")
        if [[ "$old_tex" == "$new_tex" ]]; then
            out=$old # same TeX: keep the directories a LIMN_UNIT_PATH may have added after it
        elif ! distro_tex "$old_tex"; then
            warn "keeping the unit's PATH=$old (pdflatex ${old_tex}); this shell would give PATH=$out" \
                "(pdflatex ${new_tex:-none}) — set LIMN_UNIT_PATH to change it"
            out=$old
        else
            warn "the unit's PATH=$old reaches pdflatex ${old_tex:-none} — replacing it with PATH=$out" \
                "(pdflatex ${new_tex:-none})"
        fi
    fi
    printf '%s' "$out"
}
# render_unit — the template with this machine's paths, printed. systemd reads % as the start of a specifier, so each one is
# doubled. It splits the values of Environment= and ExecStart= at spaces and takes quotes and backslashes in them as syntax, so a
# value with one of those is quoted and escaped (man systemd.syntax); the path of a condition it takes as it stands. A program
# whose path has a quote or a backslash it does not start in any notation, and a control character fits in no line.
render_unit() {
    [[ -f "$UNIT_TEMPLATE" ]] || die "unit template not found: $UNIT_TEMPLATE"
    local path
    path=$(unit_path)
    [[ "$LIMN_BIN" != *[[:cntrl:]\"\'\\]* ]] \
        || die "systemd cannot start a program whose path has a quote, a backslash or a control character: $LIMN_BIN"
    [[ "$CONFIG_DIR" != *[[:cntrl:]]* ]] || die "a systemd unit cannot hold a config folder with a control character: $CONFIG_DIR"
    [[ "$path" != *[[:cntrl:]]* ]] \
        || die "a systemd unit cannot hold a PATH with a control character — set LIMN_UNIT_PATH to the PATH the unit is to have: $path"
    _bin=$LIMN_BIN _cfg=$CONFIG_DIR _path=$path awk '
        # text with every mark replaced by value, as it is (gsub would read & in it).
        function fill(text, mark, value,    i, done) {
            while ((i = index(text, mark)) > 0) {
                done = done substr(text, 1, i - 1) value
                text = substr(text, i + length(mark))
            }
            return done text
        }
        function paths(text) {
            text = fill(text, "@LIMN_BIN@", fill(ENVIRON["_bin"], "%", "%%"))
            text = fill(text, "@LIMN_CONFIG_DIR@", fill(ENVIRON["_cfg"], "%", "%%"))
            return fill(text, "@LIMN_PATH@", fill(ENVIRON["_path"], "%", "%%"))
        }
        # one word of a value: \047 is the single quote.
        function word(text) {
            if (text !~ /[[:space:]"\047\\]/) return text
            return "\"" fill(fill(text, "\\", "\\\\"), "\"", "\\\"") "\""
        }
        /^Environment=[^"]*@LIMN_/ { print "Environment=" word(paths(substr($0, 13))); next }
        /^ExecStart=@LIMN_BIN@/ { print "ExecStart=" word(paths("@LIMN_BIN@")) substr($0, 21); next }
        { print paths($0) }' "$UNIT_TEMPLATE"
}
ensure_unit() {
    local dst="$USER_UNIT_DIR/limn@.service" want
    want=$(render_unit) || exit 1
    mkdir -p "$USER_UNIT_DIR" || die "could not create dir: $USER_UNIT_DIR"
    if [[ -e "$dst" || -L "$dst" ]]; then
        # Both must hold (a regular file carrying the marker); either failing dies - not an if/else.
        # shellcheck disable=SC2015
        [[ ! -L "$dst" ]] && grep -q '^# limn:generated' "$dst" \
            || die "$dst was not generated by limn — check it by hand"
        [[ "$(cat "$dst")" == "$want" ]] && return 0
    fi
    save_conf "$dst" "$want" || die "could not write the unit: $dst"
    say "installed unit template: $dst"
    # Said, because no later command does it again: the file is right by then.
    sysu daemon-reload || {
        warn "systemd has not read the new unit, so servers start with the old one until you run: systemctl --user daemon-reload"
        return 1
    }
}

ensure_conf_link() { # if only the repo source exists, link it into home
    local n=$1
    [[ -e "$(conf_of "$n")" ]] && return 0
    [[ -f "$(src_of "$n")" ]] || die "no config found: $(src_of "$n")"
    mkdir -p "$CONFIG_DIR" && ln -s "$(src_of "$n")" "$(conf_of "$n")"
}

# ── the agent token file (docs/adr/0007-agent-token-file.md) ──
# Agents on this machine read an instance's token from <config dir>/<name>.token (mode 0600, written by
# `limn token create <name> --save`). This script sends it too when it asks a running instance over HTTP, so
# status checks keep working once the instance refuses headerless requests (AGENT_LOOPBACK=0). Never in SOURCE_DIR.
token_file_of() { printf '%s/%s.token' "$CONFIG_DIR" "$1"; }

# token_of <name> — prints the instance's token from its token file, if that file is safe to use. No file: nothing,
# status 1. A file that is a symlink or not a regular file, belongs to another account, is open to group/others, or
# is not a single `limn_…` line is not used either: a warning says why and how to fix it.
token_of() {
    local f perm mode owner tok re='^limn_[A-Za-z0-9_-]+$'
    f=$(token_file_of "$1")
    [[ -e "$f" || -L "$f" ]] || return 1
    if [[ -L "$f" || ! -f "$f" ]]; then
        warn "$f is not a regular file — not using it (recreate it: limn token create $1 --save --force)"
        return 1
    fi
    perm=$(stat_fmt '%a %u' '%Lp %u' "$f") || perm=""
    read -r mode owner <<< "$perm"
    if [[ ! "$mode" =~ ^[0-7]+$ || "$owner" != "$(id -u)" ]]; then
        warn "$f does not belong to this account — not using it"
        return 1
    fi
    if ((8#$mode & 8#077)); then
        warn "$f is open to group or others (mode $mode) — not using it; fix it: chmod 600 $(shell_path "$f")"
        return 1
    fi
    tok=$(< "$f") || tok=""
    if [[ ! "$tok" =~ $re ]]; then
        warn "$f does not hold one limn_… token line — not using it (recreate it: limn token create $1 --save --force)"
        return 1
    fi
    printf '%s' "$tok"
}

# shell_path <path> — the path as an agent's shell should see it: ~/… under $HOME (the tilde still expands inside
# $(cat …)), else as is. For text people paste, never for this script's own file access.
# The server's shell_path() follows the same rule: ~/ only for a plain rest under a non-empty $HOME, else in single quotes.
# Never printf %q: for a letter this locale does not know it writes $'...', which sh does not read.
shell_path() {
    local rest plain='^[A-Za-z0-9._/@%+=:,-]+$' quote="'\"'\"'" re='^[A-Za-z0-9._/-]+$'
    if [[ -n "${HOME:-}" && "$1" == "$HOME"/* ]]; then
        rest=${1#"$HOME"/}
        if [[ "$rest" =~ $re ]]; then
            # The tilde is literal text for the reader's shell, not an expansion here.
            # shellcheck disable=SC2088
            printf '~/%s' "$rest"
            return
        fi
    fi
    if [[ "$1" =~ $plain ]]; then printf '%s' "$1"; else printf "'%s'" "${1//\'/$quote}"; fi
}

# own_listener <port> — is every socket listening on <port> this account's (and is there one)? The token goes only to
# our own server: while an instance is down another account could listen on its port (ports are predictable, they
# are in the ledger) and read the Authorization header. Linux: the uid column of /proc/net/tcp and tcp6
# (LIMN_PROC_NET points elsewhere in tests). Elsewhere (macOS): lsof, split into this account's listeners and
# anyone else's. Neither available: no. `limn wait` asks it through the internal command _own-listener.
own_listener() {
    local port=$1 uid net=${LIMN_PROC_NET:-/proc/net}
    uid=$(id -u)
    if [[ -r "$net/tcp" ]]; then
        "$PYTHON" -c 'import sys
port, uid, owners = int(sys.argv[1]), sys.argv[2], set()
for name in sys.argv[3:]:
    try:
        rows = open(name).read().splitlines()[1:]
    except OSError:
        continue
    for row in rows:
        c = row.split()
        if len(c) > 7 and c[3] == "0A" and int(c[1].rsplit(":", 1)[1], 16) == port:
            owners.add(c[7])
sys.exit(0 if owners == {uid} else 1)' "$port" "$uid" "$net/tcp" "$net/tcp6" 2> /dev/null
        return
    fi
    # macOS has lsof in /usr/sbin, which the PATH that a program gives its tools may lack.
    local PATH=$PATH:/usr/sbin
    command -v lsof > /dev/null 2>&1 || return 1
    [[ -n "$(lsof -nP -a -u "$uid" -iTCP:"$port" -sTCP:LISTEN -t 2> /dev/null)" ]] \
        && [[ -z "$(lsof -nP -a -u "^$uid" -iTCP:"$port" -sTCP:LISTEN -t 2> /dev/null)" ]]
}

# loopback_taken <port> — does another account's server have 127.0.0.1:<port>, so that this account's cannot listen there? A
# server on all IPv4 addresses has it too, and so has one on [::], unless it takes IPv6 only, which the tables do not say. A
# server on another address leaves it free: tailscaled's for a tailnet port of that number, for one. Only Linux has these
# tables, and units.
loopback_taken() {
    local net=${LIMN_PROC_NET:-/proc/net}
    "$PYTHON" -c 'import ipaddress, sys
port, uid, owners = int(sys.argv[1]), sys.argv[2], set()
for name in sys.argv[3:]:
    try:
        rows = open(name).read().splitlines()[1:]
    except OSError:
        continue
    for row in rows:
        c = row.split()
        if len(c) < 8 or c[3] != "0A" or int(c[1].rsplit(":", 1)[1], 16) != port:
            continue
        words = c[1].rsplit(":", 1)[0]
        at = ipaddress.ip_address(b"".join(int(words[i : i + 8], 16).to_bytes(4, sys.byteorder) for i in range(0, len(words), 8)))
        at = getattr(at, "ipv4_mapped", None) or at
        if at.is_unspecified or str(at) == "127.0.0.1":
            owners.add(c[7])
sys.exit(0 if owners and uid not in owners else 1)' "$1" "$(id -u)" "$net/tcp" "$net/tcp6" 2> /dev/null
}

# probe_auth <name> <port> — how a check of <port> authenticates, as "<how> [token]": sent (the token file's token
# goes with it), withheld (a usable token, but the port is not held by this account - see own_listener), unusable
# (a token file token_of refused, with its warning), or none (no token file).
probe_auth() {
    local tok f
    f=$(token_file_of "$1")
    if tok=$(token_of "$1"); then
        if own_listener "$2"; then printf 'sent %s' "$tok"; else printf 'withheld'; fi
    elif [[ -e "$f" || -L "$f" ]]; then
        printf 'unusable'
    else
        printf 'none'
    fi
}

# ask_local <curl argument>... — curl to a server on this machine: silent, 5 s at most, and never through a proxy of the
# environment (http_proxy, all_proxy), which has no way to this machine's loopback and would be handed the agent token.
ask_local() {
    curl -s -m 5 --noproxy '*' "$@" 2> /dev/null
}
# probe_code <local port> [token] — HTTP code of a read-only route. The token goes to curl on stdin (-H @-), never
# on its command line, where other accounts could read it (ps).
probe_code() {
    local url="http://127.0.0.1:$1/api/meta?light=1"
    if [[ -n "${2:-}" ]]; then
        ask_local -o /dev/null -w '%{http_code}' -H @- "$url" <<< "Authorization: Bearer $2" || true
    else
        ask_local -o /dev/null -w '%{http_code}' "$url" || true
    fi
}
http_code() { # http_code <name> <local port> — probe_code, with the token file's token when probe_auth sends it
    local how tok=""
    read -r how tok <<< "$(probe_auth "$1" "$2")"
    probe_code "$2" "$tok"
}
# refused_hint <name> <how: sent|withheld|unusable|none> — what a 401 from the instance's port means, and the fix.
refused_hint() {
    local f
    f=$(token_file_of "$1")
    case "$2" in
        sent) printf 'the token in %s was refused: it was revoked, or another server answers on the port (limn list shows the ports) — for a new token: limn token create %s --save --force' "$f" "$1" ;;
        withheld) printf 'no process of this account listens on the port, so the token was not sent — is the instance down, or another account on its port?' ;;
        unusable) printf 'the token file %s is not usable (see the warning) — chmod 600 it, or replace it: limn token create %s --save --force' "$f" "$1" ;;
        *) printf 'it refuses requests without a token (AGENT_LOOPBACK=0, or AUTH other than tailscale) and there is no token file — limn token create %s --save' "$1" ;;
    esac
}
# wait_ready <name> <port> — 0 once it answers 200; 2 if the unit failed; 3 on a 401 (it is up but refuses this
# check: no usable token file, or a revoked one - waiting would not change that); 1 when LIMN_WAIT runs out.
# READY_HOW tells the caller how the last check authenticated (for refused_hint). The token file is read once; the
# token goes with a check only while this account holds the port (own_listener), which a starting unit may not yet.
wait_ready() {
    local deadline=$((SECONDS + WAIT_S)) code tok="" t f
    f=$(token_file_of "$1")
    if tok=$(token_of "$1"); then
        READY_HOW=withheld
    else
        tok=""
        READY_HOW=none
        [[ -e "$f" || -L "$f" ]] && READY_HOW=unusable
    fi
    while :; do
        t=""
        if [[ -n "$tok" ]] && own_listener "$2"; then
            t=$tok
            READY_HOW=sent
        fi
        code=$(probe_code "$2" "$t")
        [[ "$code" == 200 ]] && return 0
        [[ "$code" == 401 ]] && return 3
        if [[ "$(sysu is-active "$(unit_of "$1")" 2> /dev/null)" == failed ]]; then
            return 2
        fi
        sleep 1
        ((SECONDS < deadline)) || return 1
    done
}

# Where an administrator installs limn-tailnet. LIMN_TAILNET_HELPER points elsewhere in tests.
TAILNET_HELPER=${LIMN_TAILNET_HELPER:-/usr/local/sbin/limn-tailnet}

# no_certificates [<seconds>] — does tailscale say that HTTPS certificates are off for this tailnet? Its addresses need one. Fails
# when they are on, when tailscale is not running or not connected, and when it takes longer than <seconds> to answer.
no_certificates() {
    ${1:+with_timeout "$1"} tailscale status --json 2> /dev/null | "$PYTHON" -c '
import json, sys
st = json.load(sys.stdin)
sys.exit(st["BackendState"] != "Running" or bool(st.get("CertDomains")))' 2> /dev/null
}

# change_serve on|off <tailnet port> <local port> — changes the serve entry as this account, or, when that fails and
# limn-tailnet is installed, through that. sudo never asks for a password here (-n). Fails with the reason on stderr. Once
# limn-tailnet is there, tailscale's own refusal is left out: it advises to become the operator, which only one account can be.
# Taking an entry down gets TS_CHANGE_S seconds; opening one gets as long as it takes, since tailscale may wait for a person.
# An entry that is still there after tailscale ended without an error counts as a failure: tailscale asks before it takes down
# one with more than one path, as limn-tailnet makes it, and does nothing without a yes. So does one that tailscale does not
# say is gone. An entry that leads elsewhere by then is somebody else's, and this one is gone.
TS_CHANGE_S=30
change_serve() {
    local what=$1 ts=$2 lp=$3 why left also rc=0
    if [[ "$what" == on ]]; then
        # Its stdout is left out: limn reports the entry itself. But with certificates off, tailscale says there how to turn
        # them on, and then waits until somebody has, or ends as if it had published the address. The question has no time limit:
        # tailscale serve asks tailscaled the same, and giving up on a slow one would hide what it says.
        exec 3> /dev/null
        if no_certificates; then
            warn "HTTPS certificates are off for this tailnet — tailscale may say how to turn them on, and wait until they are"
            exec 3>&2
        fi
        why=$(tailscale serve --bg --https="$ts" "http://127.0.0.1:$lp" 2>&1 >&3 3>&-) || rc=$?
        exec 3>&-
    else
        # Nobody sees its question, so nothing on stdin answers it: it would wait there until its time is up.
        why=$(with_timeout "$TS_CHANGE_S" tailscale serve --https="$ts" off 2>&1 > /dev/null < /dev/null) || rc=$?
        [[ $rc -eq 0 || -n "$why" ]] || why="tailscale did not take tailnet :$ts down, and gave no reason (status $rc)"
        if [[ $rc -eq 0 ]]; then
            case "$(serve_state "$ts")" in
                "http://127.0.0.1:$lp") rc=1 left="tailscale left tailnet :$ts open" ;;
                unknown*) rc=1 left="tailscale does not say whether tailnet :$ts is down, so it may still be open" ;;
            esac
            [[ $rc -eq 0 ]] || why="$why${why:+$'\n'}$left — to take it down: tailscale serve --yes --https=$ts off"
        fi
    fi
    if [[ $rc -eq 0 ]]; then
        [[ -z "$why" ]] || printf '%s\n' "$why" >&2 # what tailscale warns about while it does the change
        return 0
    fi
    if [[ -x "$TAILNET_HELPER" ]]; then
        also=$(sudo -n "$TAILNET_HELPER" "$what" "$ts" "$lp" 2>&1 > /dev/null) && return 0
        [[ "$why" != *"Access denied"* ]] || why=""
        why="$why${why:+$'\n'}$also"
        [[ "$also" == *"limn-tailnet: "* ]] \
            || why="$why"$'\n'"if sudo refused: an administrator can add this account to the group that may run limn-tailnet (see limn tailnet-setup); once added, log in again before you retry"
    fi
    printf '%s\n' "$why" >&2
    return 1
}

# cmd_tailnet_setup — prints how an administrator installs limn-tailnet. It changes nothing and needs no root.
cmd_tailnet_setup() {
    [[ $# -eq 0 ]] || misuse "usage: limn tailnet-setup"
    cat << SETUP
# Run once per machine (Linux, with a /usr/bin/python3 of 3.10 or newer), as an administrator, with the limn of your own
# account. The first command installs a program that runs as root: do not paste these lines from somebody else, and do not
# install a file from another account's home.
# Every account in the group users can then publish on tailnet ports 18005-18099, without a password, any server it runs:
# limn-tailnet cannot tell whether it is Limn. To see who that is, also those whose primary group it is:
#   getent passwd | cut -d: -f1 | xargs groups | grep -w users
# Name only a group whose accounts you trust - to let fewer accounts do it, put another group after the %.
sudo install -o root -g root -m 0755 $(printf '%q' "$_HERE/tailnet_helper_service.py") /usr/local/sbin/limn-tailnet
rule='%users ALL=(root) NOPASSWD: /usr/local/sbin/limn-tailnet'
echo "\$rule" | sudo visudo -cf - && echo "\$rule" | sudo install -o root -g root -m 0440 /dev/stdin /etc/sudoers.d/limn-tailnet

# To check it, as an account of that group (it changes nothing and prints "usage: limn-tailnet ..."):
#   sudo -k -n /usr/local/sbin/limn-tailnet
# To undo it. What is published stays until it is turned off with: sudo tailscale serve --yes --https=<port> off
#   sudo rm /etc/sudoers.d/limn-tailnet /usr/local/sbin/limn-tailnet
SETUP
}

# serve_on <name> <tailnet port> <local port> — leaves an identical existing entry as-is. Stops if it belongs to someone else,
# or when tailscale does not say whether it does.
serve_on() {
    local ts=$2 lp=$3 map cur other line note="" want="http://127.0.0.1:$3"
    command -v tailscale > /dev/null 2>&1 || die "tailscale is not installed — use --no-serve to run local-only"
    # tailscale serve replaces what the port leads to, so limn asks for one only once it knows that nothing is there.
    map=$(ts_map) || die "tailscale does not say what it serves (tailscale serve status), so tailnet :$ts, which may be somebody else's, is left as it is — once it answers, limn start opens it"
    # Seen here first when tailscale did not answer refuse_taken_port.
    other=$(other_account_to "$lp" <<< "$map")
    [[ -z "$other" ]] || refuse_address_of "$other" "$1" "$lp"
    cur=$(awk -v p="$ts" '$1 == p { print $2; exit }' <<< "$map")
    if [[ "$cur" == "$want" ]]; then
        note=" (already set)"
        # This is only a hint, so a tailscaled that does not answer must not hold up the start.
        ! no_certificates "$TS_QUERY_S" \
            || warn "HTTPS certificates are off for this tailnet — the address may not open until an admin turns them on (Tailscale's admin console, DNS page)"
    elif [[ -n "$cur" ]]; then
        die "tailnet :$ts is already used by $cur — not overwriting"
    elif ! change_serve on "$ts" "$lp"; then
        [[ ! -x "$TAILNET_HELPER" ]] || die "tailnet :$ts is not open, for the reason above — once that is solved, limn start opens it"
        die "tailscale serve failed — if this account may not change it, an administrator can allow it once (limn tailnet-setup), or use --no-serve to run local-only"
    fi
    # Read it back to confirm it's set and not exposed via funnel (see docs/handbook/operations.md §보안 제약).
    line=$(ts_map | awk -v p="$ts" '$1 == p')
    if [[ "$(awk '{print $2}' <<< "$line")" != "$want" ]]; then
        ! no_certificates || die "tailnet :$ts is not open: HTTPS certificates are off for this tailnet — once they are on, limn start opens it"
        die "could not read back the serve entry(:$ts)"
    fi
    [[ "$(awk '{print $3}' <<< "$line")" == 0 ]] || die ":$ts is exposed via funnel — check this immediately"
    say "tailscale serve :$ts → $want$note"
}
# serve_off <tailnet port> <local port> — only unserves if it's our own pair, and not another account's: one published for it, or
# one without a mark that leads to its server. The operator could take those down too. AUTH is read from the loaded config.
serve_off() {
    local ts=$1 lp=$2 cur owner how map
    command -v tailscale > /dev/null 2>&1 || return 0
    if ! map=$(ts_map "$TS_QUERY_S"); then
        # Nothing to say of an instance limn never publishes.
        serve_allowed_for "$C_AUTH" || return 0
        how="only the tailscale operator can take it down once tailscale answers"
        [[ ! -x "$TAILNET_HELPER" ]] || how="once tailscale answers, take it down with: sudo $TAILNET_HELPER off $ts $lp — or, as the tailscale operator"
        warn "tailscale does not answer, so tailnet :$ts may still lead to local port $lp — $how: tailscale serve --https=$ts off"
        return 0
    fi
    read -r _ cur _ owner <<< "$(awk -v p="$ts" '$1 == p { print; exit }' <<< "$map")"
    if [[ -z "$cur" ]]; then
        say "tailscale serve :$ts not set"
    elif [[ "$cur" != "http://127.0.0.1:$lp" ]]; then
        warn "tailnet :$ts points at $cur — not this instance's, leaving it alone"
    elif [[ "$owner" != - && "$owner" != "$(id -u)" ]]; then
        warn "tailnet :$ts is published for another account (uid $owner) — leaving it alone"
    elif [[ "$owner" == - ]] && loopback_taken "$lp"; then
        warn "tailnet :$ts leads to another account's server — leaving it alone (the operator takes it down with: tailscale serve --https=$ts off)"
    elif change_serve off "$ts" "$lp"; then
        say "tailscale serve :$ts unset"
    else
        warn "failed to unserve(:$ts)"
        # It may be gone nevertheless: tailscale took it down, and only its answer came too late.
        [[ "$(serve_state "$ts")" != none ]] || say "tailscale serve :$ts unset"
    fi
}

open_pins() { # <state dir> → open pin count (pins.md header line. Doesn't hit the server)
    [[ -f "$1/pins.md" ]] || {
        printf '?'
        return
    }
    local n
    n=$(sed -nE 's/.*열린 핀 ([0-9]+)건.*/\1/p' "$1/pins.md" | head -1)
    printf '%s' "${n:-?}"
}

# cut_label <label> — a label nobody typed, cut to LABEL_MAX characters with "…" as the last, as the server cuts the default one
# (limn.runtime.startup.run_label): a long repository name does not stop limn add. Printed.
LABEL_MAX=40
cut_label() {
    local label=$1
    if (($(char_count "$label") > LABEL_MAX)); then
        # One byte at a time where the locale is not UTF-8, so a character goes whole: the count falls with its first byte.
        while (($(char_count "$label") >= LABEL_MAX)); do label=${label%?}; done
        # In a UTF-8 locale of macOS bash takes the first byte of "…" for a letter, and so for a part of a name without braces.
        label="${label}…"
    fi
    printf '%s' "$label"
}

default_label() { # manuscript git repo name — the tail of the origin URL, or the repo dir name if none
    local m=$1 u top
    u=$(git -C "$m" remote get-url origin 2> /dev/null || true)
    if [[ -n "$u" ]]; then
        u=${u%/}
        u=${u##*/}
        u=${u##*:}
        printf '%s' "${u%.git}"
        return
    fi
    top=$(git -C "$m" rev-parse --show-toplevel 2> /dev/null || true)
    [[ -n "$top" ]] && printf '%s' "$(basename "$top")"
}

# main_detection_py <one|candidates> <dir> — use the server's TeX detector from the installed package. Round
# detection receives NUL-delimited paths so it can apply its date tie-break without splitting filenames.
main_detection_py() {
    "$PYTHON" -I -X utf8 -c 'import os
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from limn.administration.serve_documents import detect_main, main_candidates

src = Path(sys.argv[3])
if sys.argv[2] == "candidates":
    for path in main_candidates(src):
        sys.stdout.buffer.write(os.fsencode(path) + b"\0")
else:
    found = detect_main(src)
    if not isinstance(found, Path):
        print(found.message, file=sys.stderr)
        sys.exit(found.status)
    sys.stdout.buffer.write(os.fsencode(found.name))' "$_PKG_ROOT" "$@"
}

# detect_main <dir> — print the unique main filename, or refuse with the same candidate list as limn serve.
detect_main() { main_detection_py one "$1"; }

# stat_fmt <GNU format> <BSD format> <file> — one stat(1) field on GNU (Linux: stat -c) or BSD/macOS (stat -f). BSD
# stat rejects -c, so the GNU form fails there and the BSD form runs; on GNU the -c form succeeds for any existing file.
stat_fmt() { stat -c "$1" "$3" 2> /dev/null || stat -f "$2" "$3" 2> /dev/null; }

# with_lock — keeps two commands from overlapping between what they read of the configs (the free ports, one instance's documents)
# and what they write. Held until unlock or the end of the command. Without flock, or on a file system that has no locks, the
# command goes on without it.
with_lock() {
    local f="$CONFIG_DIR/.lock" rc=0
    mkdir -p "$CONFIG_DIR" || die "could not create dir: $CONFIG_DIR"
    command -v flock > /dev/null 2>&1 || return 0
    { exec 9> "$f"; } 2> /dev/null || die "could not open the lock file: $f (no permission, or no room on the disk)"
    # Asked again and again, not with -w, which the flock of BusyBox does not have.
    local left=150
    while :; do
        rc=0
        flock -n 9 || rc=$?
        [[ $rc -eq 1 && $left -gt 0 ]] || break
        left=$((left - 1))
        sleep 0.2
    done
    case $rc in
        0) ;;
        1) die "another limn holds the lock: $f" ;;
        *) warn "$f cannot be locked, so run no second limn command that changes a config until this one ends" ;;
    esac
}
unlock() { exec 9>&-; }

# with_timeout <seconds> <command...> — runs the command, killed after the given seconds: GNU timeout (Linux),
# gtimeout (Homebrew coreutils), or perl's alarm (every macOS has perl) — macOS has no timeout(1). Without any of
# them the command runs unbounded.
with_timeout() {
    local s=$1
    shift
    if command -v timeout > /dev/null 2>&1; then
        timeout "$s" "$@"
    elif command -v gtimeout > /dev/null 2>&1; then
        gtimeout "$s" "$@"
    elif command -v perl > /dev/null 2>&1; then
        perl -e 'alarm shift; exec @ARGV or exit 127' "$s" "$@"
    else
        "$@"
    fi
}

# shellcheck source=src/limn/administration/instance_home.sh
. "$_HERE/instance_home.sh"

# shellcheck source=src/limn/administration/instance_inspection.sh
. "$_HERE/instance_inspection.sh"

# shellcheck source=src/limn/administration/instance_lifecycle.sh
. "$_HERE/instance_lifecycle.sh"

# shellcheck source=src/limn/administration/instance_documents.sh
. "$_HERE/instance_documents.sh"

# shellcheck source=src/limn/administration/instance_update.sh
. "$_HERE/instance_update.sh"

usage() { sed -n '/^# Usage:/,/^# Security rules/p' "${BASH_SOURCE[0]}" | sed -e '$d' -e 's/^# \{0,1\}//'; }

main() {
    local c=${1:-}
    [[ $# -gt 0 ]] && shift
    case "$c" in
        -h | --help | help | "") ;;
        *) [[ -n "$PYTHON" ]] || die "$PYTHON_WHY" ;;
    esac
    case "$c" in
        add) cmd_add "$@" ;;
        start) cmd_start "$@" ;;
        stop) cmd_stop "$@" ;;
        update) cmd_update "$@" ;;
        _auto-refresh-unit) ensure_unit ;;
        _auto-ready) auto_ready "$@" ;;
        _own-listener) own_listener "$@" ;;
        _home-config) cmd_home_config "$@" ;;
        list | ls) cmd_list "$@" ;;
        status) cmd_status "$@" ;;
        url) cmd_url "$@" ;;
        snippet) cmd_snippet "$@" ;;
        tailnet-setup) cmd_tailnet_setup "$@" ;;
        doc) cmd_doc "$@" ;;
        remove | rm) cmd_remove "$@" ;;
        run) cmd_run "$@" ;;
        -h | --help | help | "") usage ;;
        *)
            printf 'limn: unknown command: %s (limn --help lists the commands)\n' "$c" >&2
            exit 2
            ;;
    esac
}
main "$@"
