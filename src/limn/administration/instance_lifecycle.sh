#!/usr/bin/env bash
# Sourced by instances.sh to own instance creation, run, start, stop, and removal.

# ─────────────────────────────── commands ───────────────────────────────

cmd_run() {
    local n=${1:-}
    need_name "$n"
    load "$n" || die "no config found: $(conf_of "$n")"
    if is_home; then
        run_home "$n"
        return
    fi
    [[ -f "$SERVER" ]] || die "limn server not found: $SERVER — reinstall limn"
    need_manuscript "$n"
    [[ -z "$C_DOCS" || -z "$C_MAIN" ]] || die "config error: MAIN and DOCS cannot be used together: $C_FILE"
    if [[ -n "$C_MAIN" ]]; then
        local main_file
        main_file=$(listed_file "$C_MANUSCRIPT/$C_MAIN")
        [[ -f "$main_file" ]] || die "MAIN file does not exist: $C_MANUSCRIPT/$C_MAIN"
        main_check_dot "$(cd "$C_MANUSCRIPT" && pwd -P)" "$main_file"
    fi
    valid_port "${C_PORT:-x}" || die "PORT is missing or invalid: '$C_PORT' (never left to auto-pick — the advertised address would break)"
    [[ -z "$C_ACCENT" || "$C_ACCENT" =~ ^#[0-9a-fA-F]{6}$ ]] || die "ACCENT must be in #rrggbb format: '$C_ACCENT'"
    valid_ui_lang "$C_UI_LANG" || die "UI_LANG must be ko or en (or left out — the browser's language decides): '$C_UI_LANG'"
    [[ -z "$C_DOC_BUILDS" || -n "$C_DOCS" ]] || die "config error: DOC_BUILDS needs DOCS (a build command belongs to a figure document): $C_FILE"
    [[ -z "$C_PAIRS" || -n "$C_DOCS" ]] || die "config error: PAIRS needs DOCS (a pair names two documents of DOCS): $C_FILE"
    local args=(--manuscript "$C_MANUSCRIPT" --port "$C_PORT" --state-dir "$C_STATE_DIR")
    if [[ -n "$C_DOCS" ]]; then
        local doc_specs=() d builds=() pairs=()
        IFS=';' read -ra doc_specs <<< "$C_DOCS"
        await_maps_of "$C_DOC_BUILDS"  # their figure maps may not exist yet (ADR-0059 D8)
        validate_doc_specs "$C_MANUSCRIPT" "${doc_specs[@]}"
        for d in "${doc_specs[@]}"; do
            option_args --doc "$d"
            args+=("${OPTION_ARGS[@]}")
        done
        validate_doc_builds "$(cd "$C_MANUSCRIPT" && pwd -P)" "$C_DOCS" "$C_STATE_DIR" "$C_DOC_BUILDS"
        IFS=';' read -ra builds <<< "$C_DOC_BUILDS"
        for d in "${builds[@]+"${builds[@]}"}"; do
            option_args --doc-build "$d"
            args+=("${OPTION_ARGS[@]}")
        done
        validate_pairs "$C_DOCS" "$C_PAIRS"
        IFS=';' read -ra pairs <<< "$C_PAIRS"
        for d in "${pairs[@]+"${pairs[@]}"}"; do
            option_args --pair "$d"
            args+=("${OPTION_ARGS[@]}")
        done
    elif [[ -n "$C_MAIN" ]]; then
        option_args --main "$C_MAIN"
        args+=("${OPTION_ARGS[@]}")
    fi
    [[ "$C_GIT_PULL" == 1 ]] && args+=(--git-pull)
    option_args --label "$C_LABEL"
    [[ -n "$C_LABEL" ]] && args+=("${OPTION_ARGS[@]}")
    [[ -n "$C_ACCENT" ]] && args+=(--accent "$C_ACCENT")
    [[ -n "$C_UI_LANG" ]] && args+=(--ui-lang "$C_UI_LANG")
    access_args
    args+=("${ACCESS_ARGS[@]+"${ACCESS_ARGS[@]}"}")
    if [[ -n "$C_EXTRA_ARGS" ]]; then
        local extra
        read -r -a extra <<< "$C_EXTRA_ARGS"
        args+=("${extra[@]+"${extra[@]}"}")
    fi
    mkdir -p "$C_STATE_DIR" || die "could not create the state dir: $C_STATE_DIR"
    # Its unit may have been on while a backup brought its paper back: a start at boot is the home's then.
    if [[ "${LIMN_PRINT_ARGV:-0}" != 1 ]] && ! ignores_claims "$C_EXTRA_ARGS"; then
        (not_in_a_home "" "run '$n'" 0 "$C_STATE_DIR") || exit 78 # the unit does not try again (RestartPreventExitStatus)
    fi
    if [[ "${LIMN_PRINT_ARGV:-0}" == 1 ]]; then
        printf '%s\n' "$PYTHON" "$SERVER" "${args[@]}"
        return 0
    fi
    # Where agents on this machine keep the token (ADR-0007). An environment variable, not a flag, so a config
    # without access keys still yields exactly the v0.1 argv. The server only checks whether the file exists.
    LIMN_AGENT_TOKEN_FILE=$(token_file_of "$n")
    export LIMN_AGENT_TOKEN_FILE
    # The instance's tailnet URL (limn url), which the server matches against the repository's document claims
    # (ADR-0058) - an environment variable for the same reason. At boot tailscale may not answer yet: then the
    # tailnet name recorded when it last did (own_tailnet_host), said in the startup log. Neither: unset, and a
    # claimed document is refused.
    # Only for an instance published on the tailnet (its AUTH lets limn publish it with tailscale serve - the rule
    # claims_url gives limn snippet and limn status; one behind its own proxy is named by its public host), and only
    # when a repository of the documents these arguments serve has a claims file: without one the server needs no
    # address, and an instance does not wait on tailscale at boot for nothing.
    local own_url="" a present_args=()
    for a in "${args[@]}"; do present_args+=(--server-arg "$a"); done
    if serve_allowed_for "$C_AUTH" && claims_py present "${present_args[@]}"; then
        own_tailnet_host
        own_url=$(instance_url "$OWN_HOST" "$C_TS_PORT")
    fi
    if [[ -n "$own_url" ]]; then
        export LIMN_INSTANCE_URL=$own_url
        if [[ "$OWN_HOST_FROM" == recorded ]]; then
            printf '%-12s%s\n' instance "$own_url - tailscale does not answer, so from the tailnet name recorded in $(host_record_of)"
        fi
    else
        unset LIMN_INSTANCE_URL
    fi
    exec "$PYTHON" "$SERVER" "${args[@]}"
}

# unit_enabled <unit> — does the unit start by itself, at boot or login?
unit_enabled() { [[ "$(sysu is-enabled "$1" 2> /dev/null)" == enabled* ]]; }

# unit_is_on <unit> — is there anything to stop: does the unit run, start, stop, or come up by itself?
unit_is_on() {
    case "$(sysu is-active "$1" 2> /dev/null)" in
        active | activating | deactivating | reloading) return 0 ;;
    esac
    unit_enabled "$1"
}

# stop_unit <name> — stops and disables the instance's unit. Fails with the reason in STOP_WHY: 1 when it goes on running, 2 when
# systemd does not answer (no user manager), so that nothing is known, 3 when it stopped but starts again at the next boot or login.
stop_unit() {
    local unit state
    unit=$(unit_of "$1")
    sysu disable --now "$unit" > /dev/null 2>&1 && return 0
    # It stops a unit only once it is disabled, which cannot be done without its file or in a folder that cannot be written.
    sysu stop "$unit" > /dev/null 2>&1
    state=$(sysu is-active "$unit" 2> /dev/null)
    case "$state" in
        inactive | failed | unknown) ;; # before the first instance of an account there is no unit file to disable
        "") STOP_WHY="systemd does not say whether $unit stopped"; return 2 ;;
        *) STOP_WHY="$unit is still $state"; return 1 ;;
    esac
    unit_enabled "$unit" || return 0
    STOP_WHY="$unit is stopped, but systemd could not disable it, so it starts again at the next boot or login"
    return 3
}

# refuse_taken_port <name> [<seconds>] — stops when another account has the instance's local port: its server listens there, or
# its tailnet address leads there and would show this instance (asked of tailscale, for <seconds> at most). Neither concerns an
# instance that BIND puts on another address than 127.0.0.1.
refuse_taken_port() {
    local other
    case "${C_BIND:-127.0.0.1}" in
        127.0.0.1 | localhost | 0.0.0.0 | ::) ;;
        *) return 0 ;;
    esac
    if loopback_taken "$C_PORT"; then
        refuse_pair "$1" "another account's server is on local port $C_PORT, so '$1' cannot run there"
    fi
    other=$(ts_other_account_to "$C_PORT" "${2:-}")
    [[ -z "$other" ]] || refuse_address_of "$other" "$1" "$C_PORT"
}
# refuse_address_of <uid> <name> <local port> — refuse_pair, because that account's tailnet address leads to the port.
refuse_address_of() { refuse_pair "$2" "the tailnet address of another account (uid $1) leads to local port $3 and would show '$2'"; }
# refuse_pair <name> <why> — turns the instance's unit off and stops, for that reason. Left on, the unit would try again and
# again, and get the port, and with it the other account's address, as soon as the other server pauses.
refuse_pair() {
    local off="its unit is off"
    stop_unit "$1" || off="its unit could not be turned off (limn stop $1)"
    # Two accounts can choose the same pair: each reserves it only in its own config files. The later one needs another.
    die "$2; $off — to get another port pair, limn remove $1 and limn add it again"
}

start_instance() { # start_instance <name> <serve 0|1>
    local n=$1 serve=$2 rc=0
    ensure_conf_link "$n"
    load "$n" || die "could not read the config: $n"
    refuse_taken_port "$n" "$TS_QUERY_S"
    ensure_unit
    sysu enable "$(unit_of "$n")" > /dev/null 2>&1 || die "enable failed: $(unit_of "$n")"
    sysu start "$(unit_of "$n")" || die "start failed: journalctl --user -u $(unit_of "$n")"
    say "$(unit_of "$n") starting — waiting for 127.0.0.1:$C_PORT to respond (the first boot waits for the build, up to ${WAIT_S}s)"
    wait_ready "$n" "$C_PORT" || rc=$?
    refuse_taken_port "$n" "$TS_QUERY_S"
    case $rc in
        0) say "127.0.0.1:$C_PORT 200" ;;
        2) die "the unit failed: journalctl --user -u $(unit_of "$n") -n 50" ;;
        3)
            # A home tells a request without a person or a token no more than that.
            if is_home; then
                say "127.0.0.1:$C_PORT is up"
            else
                warn "127.0.0.1:$C_PORT is up but answers 401: $(refused_hint "$n" "$READY_HOW")"
            fi
            ;;
        *) warn "not 200 yet (may still be building) — limn status $n" ;;
    esac
    if [[ "$serve" == 1 ]]; then
        serve_allowed_for "$C_AUTH" || die "$(serve_refusal "$C_AUTH") — start it with --no-serve"
        valid_port "${C_TS_PORT:-x}" || die "TS_PORT is not set — start with --no-serve or add it to the config"
        # Again, however long tailscale takes: serve_on waits for it too, and looks at this instance's tailnet port alone.
        refuse_taken_port "$n"
        serve_on "$n" "$C_TS_PORT" "$C_PORT"
    fi
}

# Only the tailscale provider (or no AUTH, which is tailscale) may be exposed with tailscale serve. Under AUTH=local the
# server answers 403 to what comes through a proxy without a token, so nobody could open the viewer in a browser there. Under
# AUTH=trusted-proxy a tailnet user could send the proxy identity headers themselves, since tailscale serve connects from
# loopback.
serve_allowed_for() { [[ -z "${1:-}" || "$1" == tailscale ]]; }
serve_refusal() {
    case "$1" in
        local) printf 'AUTH=local is for this machine only: the server answers 403 to a browser that comes through tailscale serve (AUTH=tailscale is for a tailnet)' ;;
        *) printf 'AUTH=%s trusts identity headers from loopback, and tailscale serve would pass headers a tailnet user sets — put it behind its own proxy instead' "$1" ;;
    esac
}

cmd_add() {
    local n=${1:-}
    need_name "$n"
    shift
    local manuscript="" main="" port="" ts="" gitpull=0 label="" accent="" ui_lang="" state="" extra_args="--no-build" serve=1 start=1
    local docs=() stage=auto auth="" ignore=0
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --manuscript) need_value "$@"; manuscript=$2; shift 2 ;;
            --ignore-claims) ignore=1; shift ;;
            --auth) need_value "$@"; auth=$2; shift 2 ;;
            --main) need_value "$@"; main=$2; shift 2 ;;
            --doc) need_value "$@"; docs+=("$2"); shift 2 ;;
            --stage) need_value "$@"; stage=$2; shift 2 ;;
            --port) need_value "$@"; port=$2; shift 2 ;;
            --ts-port) need_value "$@"; ts=$2; shift 2 ;;
            --git-pull) gitpull=1; shift ;;
            --label) need_value "$@"; label=$2; shift 2 ;;
            --accent) need_value "$@"; accent=$2; shift 2 ;;
            --ui-lang) need_value "$@"; ui_lang=$2; shift 2 ;;
            --state-dir) need_value "$@"; state=$2; shift 2 ;;
            --extra) need_value "$@"; extra_args=$2; shift 2 ;;
            --no-serve) serve=0; shift ;;
            --no-start) start=0; serve=0; shift ;;
            *) misuse "unknown argument: $1" ;;
        esac
    done
    [[ -n "$manuscript" ]] || misuse "--manuscript <manuscript dir> is required"
    [[ -d "$manuscript" ]] || die "manuscript dir does not exist: $manuscript"
    manuscript=$(cd "$manuscript" && pwd -P)
    [[ -z "$port" ]] || valid_port "$port" || die "--port must be a port number from 1024 to 65535: $port"
    [[ -z "$ts" ]] || valid_port "$ts" || die "--ts-port must be a port number from 1024 to 65535: $ts"
    [[ -z "$auth" ]] || valid_auth "$auth" || die "--auth must be tailscale, local or trusted-proxy: $auth"
    serve_allowed_for "$auth" || [[ "$serve" == 0 ]] || die "$(serve_refusal "$auth") — add it with --no-serve"
    [[ -z "$main" || ${#docs[@]} -eq 0 ]] || die "--main and --doc cannot be used together"
    if [[ ${#docs[@]} -gt 0 ]]; then
        [[ "$stage" == auto ]] || die "--stage is only used for auto-detection without --doc/--main"
        validate_doc_specs "$manuscript" "${docs[@]}"
    elif [[ -n "$main" ]]; then
        [[ "$stage" == auto ]] || die "--stage is only used for auto-detection without --doc/--main"
        [[ "$main" != *.[mM][dD] ]] || die "--main takes the main file of a LaTeX (.tex) or Typst (.typ) manuscript — a Markdown document is added with --doc <key>=<name>:$main"
        ! main_is_figure_map "$main" || die "--main takes the main file of a LaTeX (.tex) or Typst (.typ) manuscript — a figure document is added with --doc <key>=<name>:$main"
        [[ ! "$(name_suffix "$main")" =~ ^\.(hwp|hwpx|docx)$ ]] || die "--main takes the main file of a LaTeX (.tex) or Typst (.typ) manuscript — a HWP or Word document is added with --doc <key>=<name>:$main"
        [[ "$(name_suffix "$main")" != .pdf ]] || die "--main takes the main file of a LaTeX (.tex) or Typst (.typ) manuscript — a PDF document is added with --doc <key>=<name>:$main"
        [[ "$(name_suffix "$main")" != .doc ]] || die "--main takes the main file of a LaTeX (.tex) or Typst (.typ) manuscript — save the old Word format (.doc) as .docx in Word, and add that with --doc <key>=<name>:<path>"
        ! main_is_text_doc "$main" || die "--main takes the main file of a LaTeX (.tex) or Typst (.typ) manuscript — a text document is added with --doc <key>=<name>:$main"
        [[ "$main" == */* ]] || main=$(basename "$(listed_file "$manuscript/$main")")
        [[ "$main" != */* && -f "$manuscript/$main" ]] || die "the main file is not at the top of the manuscript dir: $manuscript/$main"
        main_check_dot "$manuscript" "$manuscript/$main"
    elif detect_docs_layout "$manuscript" "$stage"; then
        docs=("${DETECTED_DOCS[@]}")
        validate_doc_specs "$manuscript" "${docs[@]}"
        say "auto-detected documents:"
        local d
        for d in "${docs[@]}"; do say "  $d"; done
    else
        main=$(detect_main "$manuscript") || die "automatic main file detection failed"
        main_check_dot "$manuscript" "$manuscript/$main"
    fi
    [[ -z "$accent" || "$accent" =~ ^#[0-9a-fA-F]{6}$ ]] || die "--accent must be in #rrggbb format: $accent"
    valid_ui_lang "$ui_lang" || die "--ui-lang must be ko or en: $ui_lang"
    [[ -n "$label" ]] || label=$(cut_label "$(default_label "$manuscript")")
    [[ -n "$label" ]] || label=$(cut_label "$n")
    (($(char_count "$label") <= LABEL_MAX)) || die "--label must be $LABEL_MAX characters or fewer: $label"
    [[ -n "$state" ]] || state="$DATA_ROOT/$n"
    if [[ "$ignore" == 1 ]] && ! ignores_claims "$extra_args"; then
        extra_args="${extra_args:+$extra_args }--ignore-claims"
    fi
    local docs_str=""
    ((${#docs[@]} == 0)) || docs_str=$(join_semi "${docs[@]}")
    local v
    for v in "$manuscript" "$main" "$label" "$state" "$extra_args" "$docs_str"; do
        safe_value "$v" || die "contains characters not allowed in a config file (quote/backslash/\$/backtick/line break, or bytes that are not UTF-8): $v"
    done
    [[ "$state" == /* ]] || die "--state-dir must be an absolute path: $state"

    [[ "$start" == 0 ]] || need_service_manager
    snapshot_serve # before the lock, which remove and the doc commands wait for
    with_lock
    snapshot_ledger
    [[ -e "$(conf_of "$n")" || -e "$(src_of "$n")" ]] \
        && die "'$n' config already exists — to turn it back on use limn start $n, to recreate it, remove first"
    local o state_c
    state_c=$(awaiting_path "$state") || die "could not enter the state dir: $state"
    for o in $(instances); do
        load "$o" || continue
        [[ "$(awaiting_path "$C_STATE_DIR")" != "$state_c" ]] || die "state dir collides with '$o': $state"
        [[ "$C_MANUSCRIPT" != "$manuscript" ]] || warn "'$o' also points at the same manuscript dir — builds happen in separate state dirs, but --git-pull may collide"
    done

    local why
    if [[ -z "$port" && -z "$ts" ]]; then
        read -r ts port <<< "$(pick_pair)"
        [[ -n "$port" ]] || die "no free pair in the $TS_MIN-$TS_MAX band — specify with --port/--ts-port"
    else
        [[ -n "$port" ]] || port=$((ts + LOCAL_OFFSET))
        [[ -n "$ts" ]] || ts=$((port - LOCAL_OFFSET))
    fi
    valid_port "$port" || die "local port is invalid: $port"
    valid_port "$ts" || die "tailnet port is invalid: $ts"
    [[ "$port" != "$ts" ]] || die "local port and tailnet port are the same: $port"
    why=$(port_taken "$port" "$n") && die "local port $port: $why"
    why=$(port_taken "$ts" "$n") && die "tailnet port $ts: $why"
    # Document claims (ADR-0058): refused here, before the config exists, when another instance claims a document.
    local extra_split=()
    SERVER_ARGS=()
    doc_server_args "$manuscript" "$docs_str" "$main"
    [[ -z "$auth" ]] || SERVER_ARGS+=(--auth "$auth")
    read -r -a extra_split <<< "$extra_args"
    SERVER_ARGS+=("${extra_split[@]+"${extra_split[@]}"}")
    claims_args "$n" "$ts" "$auth" claimed "${SERVER_ARGS[@]}"
    claims_check "$n" "add '$n'" "$ignore" "$extra_args"
    not_in_a_home "$manuscript" "add '$n'" "$ignore" "$state"

    mkdir -p "$SOURCE_DIR" || die "could not create the source dir: $SOURCE_DIR"
    local text
    text=$(
        # The backticks are literal text in the config header, not a command substitution.
        # shellcheck disable=SC2016
        printf '# limn@%s — created by `limn add` on %s. Format and keys: https://github.com/dartworklabs/limn/blob/main/docs/handbook/instances.md\n' "$n" "$(date +%F)"
        printf '# Not sourced by the shell — do not put shell syntax in values.\n'
        emit LABEL "$label"
        emit ACCENT "$accent"
        emit UI_LANG "$ui_lang"
        emit MANUSCRIPT "$manuscript"
        emit MAIN "$main"
        emit DOCS "$docs_str"
        emit PORT "$port"
        emit TS_PORT "$ts"
        emit STATE_DIR "$state"
        emit GIT_PULL "$gitpull"
        emit EXTRA_ARGS "$extra_args"
        emit AUTH "$auth"
    ) || die "could not write the config: $(src_of "$n")"
    save_conf "$(src_of "$n")" "$text" || die "could not write the config: $(src_of "$n")"
    if [[ "$SOURCE_DIR" != "$CONFIG_DIR" ]]; then
        mkdir -p "$CONFIG_DIR" && ln -sfn "$(src_of "$n")" "$(conf_of "$n")"
    fi
    ledger_refresh
    say "config  $(src_of "$n")"
    [[ "$SOURCE_DIR" == "$CONFIG_DIR" ]] || say "link  $(conf_of "$n") → source"
    say "ports  local 127.0.0.1:$port · tailnet :$ts (the config file is the reservation)"
    unlock # don't block other adds during the boot wait (up to a few minutes)

    if [[ "$start" == 1 ]]; then
        start_instance "$n" "$serve"
    else
        say "not started — limn start $n"
    fi
    if [[ "$SOURCE_DIR" != "$CONFIG_DIR" ]]; then
        say ""
        say "the config source lives in $SOURCE_DIR — commit it in that repo: $(src_of "$n")"
    fi
    claims_url "$n" "$ts" "$auth"
    claims_py hint "${CLAIMS_ARGS[@]}"
    say ""
    cmd_snippet "$n"
}

cmd_start() {
    local n=${1:-} serve=1 ignore=0
    need_name "$n"
    shift
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --no-serve) serve=0; shift ;;
            --ignore-claims) ignore=1; shift ;;
            *) misuse "unknown argument: $1" ;;
        esac
    done
    [[ "$ignore" == 0 ]] || with_lock # it may rewrite the config
    load "$n" || die "no config found — limn add $n ..."
    if is_home; then need_home_data "$n"; else need_manuscript "$n"; fi
    need_service_manager
    if [[ "$(sysu is-active "$(unit_of "$n")" 2> /dev/null)" != active ]] && listening "$C_PORT"; then
        refuse_taken_port "$n" "$TS_QUERY_S"
        die "local port $C_PORT is already in use — is an old unit still running? (ss -ltnp 'sport = :$C_PORT')"
    fi
    # Document claims (ADR-0058): refused here, before the unit is enabled, when another instance claims a document.
    # A home looks at the claims of each paper itself.
    if ! is_home; then
        config_server_args
        claims_args "$n" "$C_TS_PORT" "$C_AUTH" claimed "${SERVER_ARGS[@]+"${SERVER_ARGS[@]}"}"
        claims_check "$n" "start '$n'" "$ignore" "$C_EXTRA_ARGS"
        not_in_a_home "$C_MANUSCRIPT" "start '$n'" "$ignore" "$C_STATE_DIR"
    fi
    if [[ "$ignore" == 1 ]] && ! is_home && ! ignores_claims "$C_EXTRA_ARGS"; then
        C_EXTRA_ARGS="${C_EXTRA_ARGS:+$C_EXTRA_ARGS }--ignore-claims"
        rewrite_conf "$n" start "$C_MAIN" "$C_DOCS"
        say "EXTRA_ARGS now holds --ignore-claims — the server ignores document claims until it is removed: $C_FILE"
    fi
    unlock
    start_instance "$n" "$serve"
    # Without serve nothing has looked at the tailnet port, and it may lead to somebody else's server.
    if [[ "$serve" == 1 || "$(ts_proxy_of "$C_TS_PORT" "$TS_QUERY_S")" == "http://127.0.0.1:$C_PORT" ]]; then
        say "$(url_of "$C_TS_PORT")"
    fi
}

cmd_stop() {
    local n=${1:-}
    need_name "$n"
    (($# == 1)) || misuse "unknown argument: $2"
    # A unit left behind when its config was deleted by hand can still be stopped.
    load "$n" || unit_is_on "$(unit_of "$n")" || die "no config found: $n; limn list shows the instances there are"
    stop_unit "$n" || die "$STOP_WHY — systemctl --user status $(unit_of "$n")"
    say "$(unit_of "$n") stopped and disabled (config, port reservation, and serve entry stay as-is — turn back on: limn start $n)"
}

cmd_remove() {
    local n=${1:-}
    need_name "$n"
    (($# == 1)) || misuse "unknown argument: $2"
    load "$n" || die "no config found: $n; limn list shows the instances there are"
    local state=$C_STATE_DIR port=$C_PORT ts=$C_TS_PORT rc=0
    stop_unit "$n" || rc=$?
    case $rc in
        0) say "$(unit_of "$n") stopped and disabled" ;;
        # Its ports are still in use, so the config that reserves them stays.
        1) die "$STOP_WHY, so nothing was removed — systemctl --user status $(unit_of "$n")" ;;
        *) warn "$STOP_WHY" ;;
    esac
    [[ -n "$ts" && -n "$port" ]] && serve_off "$ts" "$port"
    # A command that is rewriting the config ends first, or it would bring the config back; one that waits finds none. Where the
    # lock file cannot be opened, no command rewrites a config.
    ! { mkdir -p "$CONFIG_DIR" && : >> "$CONFIG_DIR/.lock"; } 2> /dev/null || with_lock
    # config = port reservation. Both the home link and its target (the file the link points to —
    # possibly a different checkout) must be deleted together for it to drop out of the ledger.
    local f kept=() targets=()
    if [[ -L "$(conf_of "$n")" ]]; then
        f=$(readlink "$(conf_of "$n")")
        [[ "$f" == /* ]] || f="$CONFIG_DIR/$f" # a relative link starts at its own folder, not at the current one
        [[ "$(basename "$f")" == "$n.env" && -f "$f" ]] && targets+=("$f")
    fi
    [[ -e "$(conf_of "$n")" || -L "$(conf_of "$n")" ]] && targets+=("$(conf_of "$n")")
    [[ -f "$(src_of "$n")" && "${targets[0]:-}" != "$(src_of "$n")" ]] && targets+=("$(src_of "$n")")
    for f in "${targets[@]+"${targets[@]}"}"; do
        [[ -e "$f" || -L "$f" ]] || continue
        if ! rm -f "$f"; then
            kept+=("$f")
            continue
        fi
        say "deleted config: $f"
        case "$f" in
            "$SOURCE_DIR"/"$n".env)
                [[ "$SOURCE_DIR" == "$CONFIG_DIR" ]] || say "  commit this deletion in the config source repo: $f"
                ;;
        esac
    done
    ledger_refresh
    unlock
    if [[ ${#kept[@]} -gt 0 ]]; then
        [[ ! -f "$(conf_of "$n")" && ! -f "$(src_of "$n")" ]] \
            || die "could not delete ${kept[*]}, so '$n' is still there and holds its ports — once its folder can be written: limn remove $n"
        warn "could not delete ${kept[*]} — limn does not read it any more, so delete it by hand once its folder can be written"
    fi
    say "freed the port reservation: $port/$ts (config deleted)"
    sysu reset-failed "$(unit_of "$n")" > /dev/null 2>&1 || true
    say "state dir was not deleted: $state"
    if is_home; then
        say "  its papers, people and pins come back with: limn home init <name> --data $(printf '%q' "$state")"
        return 0
    fi
    say "  its pins come back, under this name or another, with: limn add <name> --manuscript <dir> --state-dir $(printf '%q' "$state")"
    f=$(token_file_of "$n")
    [[ ! -e "$f" && ! -L "$f" ]] || say "token file was not deleted: $f (its token works again once an instance uses that state dir)"
}
