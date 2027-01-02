#!/usr/bin/env bash
# Sourced by instances.sh to own instance list, status, URL, and agent guidance.

cmd_list() {
    local n state code
    (($# == 0)) || misuse "unknown argument: $1"
    printf '%-14s %-16s %-6s %-6s %-9s %-5s %-4s %s\n' NAME LABEL LOCAL TAILNET STATUS PINS DOCS MANUSCRIPT
    for n in $(instances); do
        load "$n" || continue
        state=$(sysu is-active "$(unit_of "$n")" 2> /dev/null)
        [[ -n "$state" ]] || state="?"
        code=""
        [[ "$state" == active ]] && code=$(http_code "$n" "$C_PORT")
        [[ -n "$code" && "$code" != 200 ]] && state="$state/$code"
        if is_home; then
            # It answers 401 to a check without a person, which says that it is up.
            printf '%-14s %-16s %-6s %-6s %-9s %-5s %-4s %s\n' "$n" "${C_LABEL:--}" "$C_PORT" "$C_TS_PORT" \
                "${state%/401}" - "$(home_papers "$C_STATE_DIR")" "(home) $C_STATE_DIR"
            continue
        fi
        printf '%-14s %-16s %-6s %-6s %-9s %-5s %-4s %s\n' "$n" "${C_LABEL:--}" "$C_PORT" "$C_TS_PORT" \
            "$state" "$(open_pins "$C_STATE_DIR")" "$(doc_count "$C_DOCS")" "$C_MANUSCRIPT"
    done
}

# state_check <state dir> — what is wrong with the pins and the access files there, with what to do about it, by the rule
# `limn doctor` uses (limn.cli.state_check); prints nothing when all is well. It reads the files, not the server.
state_check() {
    "$PYTHON" -I -X utf8 -c 'import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from limn.cli import state_check
for line in state_check(Path(sys.argv[2])):
    print("    " + line)' "$_PKG_ROOT" "$1"
}

cmd_status() {
    local names n
    (($# <= 1)) || misuse "unknown argument: $2"
    if [[ -n "${1:-}" ]]; then
        need_name "$1"
        names=$1
    else
        names=$(instances)
    fi
    [[ -n "$names" ]] || {
        say "no instances — limn add <name> --manuscript <manuscript dir>"
        return 0
    }
    say "limn     $VERSION ($SERVER)"
    for n in $names; do
        load "$n" || die "no config found: $n; limn list shows the instances there are"
        local unit
        unit=$(unit_of "$n")
        say ""
        say "[$n] ${C_LABEL:-}"
        say "  unit         $unit  $(sysu is-active "$unit" 2> /dev/null) / $(sysu is-enabled "$unit" 2> /dev/null)  pid=$(sysu show -p MainPID --value "$unit" 2> /dev/null)"
        if is_home; then
            status_home "$n"
            continue
        fi
        local how tok="" code f
        f=$(token_file_of "$n")
        read -r how tok <<< "$(probe_auth "$n" "$C_PORT")"
        code=$(probe_code "$C_PORT" "$tok")
        if [[ "$code" == 401 ]]; then
            say "  local        http://127.0.0.1:$C_PORT/  → 401 ($(refused_hint "$n" "$how"))"
        else
            say "  local        http://127.0.0.1:$C_PORT/  → $code"
        fi
        case "$how" in
            sent) say "  token file   $f (sent with the check above)" ;;
            withheld) say "  token file   $f (not sent: no process of this account listens on 127.0.0.1:$C_PORT)" ;;
            unusable) say "  token file   $f (not usable, see the warning)" ;;
            *) say "  token file   none — agents here use a token file once the owner runs: limn token create $n --save" ;;
        esac
        say "  tailnet      $(url_of "$C_TS_PORT")  (serve: $(serve_state "$C_TS_PORT"))"
        if [[ -n "$C_DOCS" ]]; then
            say "  manuscript   $C_MANUSCRIPT"
            say "  docs         $(doc_count "$C_DOCS"): $(doc_keys "$C_DOCS")"
        else
            say "  manuscript   $C_MANUSCRIPT/${C_MAIN:-(auto)}"
        fi
        say "  state        $C_STATE_DIR  (open pins $(open_pins "$C_STATE_DIR"))"
        state_check "$C_STATE_DIR"
        local ignored=()
        ignores_claims "$C_EXTRA_ARGS" && ignored=(--ignore-claims)
        config_server_args
        claims_args "$n" "$C_TS_PORT" "$C_AUTH" claimed "${SERVER_ARGS[@]+"${SERVER_ARGS[@]}"}"
        claims_py status "${CLAIMS_ARGS[@]}" "${ignored[@]+"${ignored[@]}"}"
        say "  config       $C_FILE"
        say "  log          journalctl --user -u $unit · $C_STATE_DIR/build.log"
    done
}

# address_of <name> — sets ADDRESS to where people open the loaded instance: its tailnet address when its AUTH lets limn
# publish it there, else its first public host (claims_py address), else this machine's own address, which no other
# device can open.
address_of() {
    if is_home; then
        home_address
        ADDRESS=${HOME_ADDRESS:-http://127.0.0.1:$C_PORT}/
        return
    fi
    if serve_allowed_for "$C_AUTH"; then
        ADDRESS=$(url_of "$C_TS_PORT")
        return
    fi
    config_server_args
    claims_args "$1" "$C_TS_PORT" "$C_AUTH" always "${SERVER_ARGS[@]+"${SERVER_ARGS[@]}"}"
    ADDRESS=$(claims_py address "${CLAIMS_ARGS[@]}")
    [[ -n "$ADDRESS" ]] || ADDRESS="http://127.0.0.1:$C_PORT/"
}

cmd_url() {
    local n
    (($# <= 1)) || misuse "unknown argument: $2"
    if [[ -n "${1:-}" ]]; then
        need_name "$1"
        load "$1" || die "no config found: $1; limn list shows the instances there are"
        address_of "$1"
        say "$ADDRESS"
        [[ "$ADDRESS" != "http://127.0.0.1:$C_PORT/" ]] || warn "limn does not publish $1 (AUTH=$C_AUTH): this address opens on this machine only"
        return
    fi
    for n in $(instances); do
        load "$n" || continue
        address_of "$n"
        printf '%-14s %s\n' "$n" "$ADDRESS"
    done
}

cmd_snippet() {
    local n=${1:-}
    need_name "$n"
    (($# == 1)) || misuse "unknown argument: $2"
    load "$n" || die "no config found: $n; limn list shows the instances there are"
    ! is_home || die "'$n' is a home of many papers: each person connects their own agents with [에이전트 연결] on its page"
    local url origin tokfile viewer far far_list
    # The address agents are given is the one the claim entry names (claims_py address: the tailnet URL of an instance
    # published on the tailnet, else the first public host); the placeholder only when it has no address at all.
    config_server_args
    claims_args "$n" "$C_TS_PORT" "$C_AUTH" always "${SERVER_ARGS[@]+"${SERVER_ARGS[@]}"}"
    url=$(claims_py address "${CLAIMS_ARGS[@]}")
    # An instance that limn does not publish and that names no public host opens on its own machine alone.
    if [[ -z "$url" ]] && ! serve_allowed_for "$C_AUTH"; then
        url="http://127.0.0.1:$C_PORT"
        viewer="$url/ on the machine that serves it; it has no address for other devices"
        far="nothing: this instance has no address there."
        far_list="From elsewhere it cannot be read."
    else
        [[ -n "$url" ]] || url="https://<device>.<tailnet>.ts.net:$C_TS_PORT/"
        url=${url%/}
        viewer="$url/"
        far="\`-H \"Authorization: Bearer \$LIMN_TOKEN\"\` with a token the owner creates (\`limn token create $n\`)
    and hands over. Through the tailnet address it is required unless the machine is signed in as a person: a request with neither gets 403."
        far_list="\`curl -s -H \"Authorization: Bearer \$LIMN_TOKEN\" $url/pins.md\` from elsewhere."
    fi
    tokfile=$(shell_path "$(token_file_of "$n")")
    if [[ ! -d "$C_MANUSCRIPT" ]]; then
        warn "the manuscript folder is not there: $C_MANUSCRIPT — run limn snippet $n again once it is, for the repository to compare with"
        origin='(the manuscript folder was not there when this was written)'
    elif origin=$(git -C "$C_MANUSCRIPT" remote get-url origin 2> /dev/null); then
        origin=$(redact_url "$origin") || die "could not read the manuscript's origin URL"
    elif git -C "$C_MANUSCRIPT" rev-parse --git-dir > /dev/null 2>&1; then
        origin='(this git repo has no origin remote)'
    else
        origin='(manuscript dir is not a git repo)'
    fi
    local doclist=""
    if [[ -n "$C_DOCS" ]]; then
        doclist=$'\n'"- Docs: $(doc_keys "$C_DOCS") — \`pins.md\` is split into per-document subsections. To open a specific document directly, use \`$url/#doc=<key>\`"
    fi
    cat << EOF
--- Snippet to paste into this paper repo's AGENTS.md (limn snippet $n) ---
## Limn manuscript instance (${C_LABEL:-$n})

- Viewer: $viewer — co-authors drag on the PDF to leave pins marking where to fix things.$doclist
- Every request carries this instance's agent token:
  - on the machine that serves it: \`-H "Authorization: Bearer \$(cat $tokfile)"\` — the file the owner writes once with
    \`limn token create $n --save\`. Never print that file or copy it into a repository.
  - from another machine: $far
- Pin list: \`curl -s --noproxy '*' -H "Authorization: Bearer \$(cat $tokfile)" http://127.0.0.1:$C_PORT/pins.md\` on the serving machine
  (\`--noproxy '*'\` keeps the token from a proxy that the shell names),
  $far_list
- **Check this first**: does the repo (manuscript path) at the top of pins.md match \`git remote get-url origin\` for this checkout,
  leaving out its user info (\`user@\` or \`user:password@\`; an ssh user name stays)? If not, this is the viewer for a different paper — don't act on it.
  This viewer's manuscript repo: \`$origin\`
- **One instance per document**: before reusing or starting a Limn instance for this repo, read \`.limn/claims.json\` at
  the repo root. Use the URL that claims the document; never start another instance for a claimed document. If that
  URL does not answer, ask the owner.
- Division of labor: whoever was asked handles **all** open pins but two kinds, which the number column of pins.md marks:
  \`처리 중(<name>, …)\` (somebody else is working on it) and \`→ @<name>\` (assigned to a person). Skip those.
- Close pins you've handled per the instructions at the top of pins.md (reply with what you fixed, referencing the commit/PR).
---
EOF
    claims_py entry "${CLAIMS_ARGS[@]}" --label "${C_LABEL:-$n}"
}
