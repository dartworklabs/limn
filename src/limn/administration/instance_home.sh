#!/usr/bin/env bash
# Sourced by instances.sh: an instance that is a home of many papers (KIND=home in its config, docs/handbook/home.md). Its
# STATE_DIR is the folder of its list, its people and its papers' pins, and it has no MANUSCRIPT: a limn from before homes
# refuses such a config instead of serving it with rules it does not know.

is_home() { [[ "${C_KIND:-}" == home ]]; }

# need_home_data <name>, after load — refuses a home whose folder is not there.
need_home_data() {
    [[ -n "$C_STATE_DIR" && -d "$C_STATE_DIR" ]] \
        || die "the folder of the home is not there: '$C_STATE_DIR' (STATE_DIR in $C_FILE) — is the drive it is on mounted?"
}

# no_home <name> <command> — refuses a home where a command is for the instance of one manuscript.
no_home() {
    ! is_home || die "'$1' is a home of many papers, and limn $2 is for an instance of one manuscript — limn home --help"
}

# home_address <name> — sets HOME_ADDRESS to where people open the loaded home: ADDRESS, else its tailnet address, else its
# first public name, else with AUTH=local the one of this computer; empty when nobody knows. At boot tailscale may not answer
# yet: then the recorded tailnet name counts.
home_address() {
    HOME_ADDRESS=$C_ADDRESS
    [[ -z "$HOME_ADDRESS" ]] || return 0
    if serve_allowed_for "$C_AUTH"; then
        [[ -n "$C_TS_PORT" ]] || return 0
        own_tailnet_host
        HOME_ADDRESS=$(instance_url "$OWN_HOST" "$C_TS_PORT")
    elif [[ -n "$C_PUBLIC_HOSTS" ]]; then
        HOME_ADDRESS="https://${C_PUBLIC_HOSTS%%,*}"
    elif [[ "$C_AUTH" == local ]]; then
        HOME_ADDRESS="http://127.0.0.1:$C_PORT"
    fi
    HOME_ADDRESS=${HOME_ADDRESS%/}
}

run_home() { # run_home <name>, after load
    local n=$1 server=${LIMN_HOME_SERVER:-"$(dirname "$SERVER")/home_server.py"} args
    [[ -f "$server" ]] || die "limn home server not found: $server — reinstall limn"
    need_home_data "$n"
    valid_port "${C_PORT:-x}" || die "PORT is missing or invalid: '$C_PORT'"
    valid_ui_lang "$C_UI_LANG" || die "UI_LANG must be ko or en (or left out — the browser's language decides): '$C_UI_LANG'"
    [[ -z "$C_BUILDS" || "$C_BUILDS" =~ ^[1-9][0-9]{0,2}$ ]] || die "BUILDS takes a number of builds that may run at once: '$C_BUILDS'"
    home_keys_only
    access_args
    args=(--name "$n" --data "$C_STATE_DIR" --port "$C_PORT")
    home_address
    [[ -z "$HOME_ADDRESS" ]] || args+=(--address "$HOME_ADDRESS")
    [[ -z "$C_UI_LANG" ]] || args+=(--ui-lang "$C_UI_LANG")
    [[ -z "$C_BUILDS" ]] || args+=(--builds "$C_BUILDS")
    args+=("${ACCESS_ARGS[@]+"${ACCESS_ARGS[@]}"}")
    if [[ "${LIMN_PRINT_ARGV:-0}" == 1 ]]; then
        printf '%s\n' "$PYTHON" "$server" "${args[@]}"
        return 0
    fi
    exec "$PYTHON" "$server" "${args[@]}"
}

# home_keys_only — refuses the keys of an instance of one manuscript: a home would not do what they say.
home_keys_only() {
    local key val
    for key in MANUSCRIPT MAIN DOCS DOC_BUILDS PAIRS GIT_PULL EXTRA_ARGS AGENT_LOOPBACK TAILNET_AGENT MEMBERS_ONLY; do
        val=$(env_get "$C_FILE" "$key")
        [[ -z "$val" || "$val" == 0 ]] || die "config error: a home takes no $key: $C_FILE"
    done
}

# cmd_home_config <name> <KEY=VALUE>... — reserves the ports of a new home and writes its config (limn home init, which has
# read the command line and made the folder).
cmd_home_config() {
    local n=${1:-} pair port="" ts="" state_c o why text
    need_name "$n"
    shift
    C_KIND=home C_UI_LANG="" C_STATE_DIR="" C_AUTH="" C_BIND="" C_PUBLIC_HOSTS="" C_TRUSTED_PROXIES="" C_ADDRESS=""
    C_PROXY_USER_HEADER="" C_PROXY_NAME_HEADER="" C_PROXY_EMAIL_HEADER="" C_LOCAL_USER="" C_BUILDS=""
    # shellcheck disable=SC2034 # access_args reads them
    C_AGENT_LOOPBACK="" C_TAILNET_AGENT="" C_MEMBERS_ONLY="" C_EXTRA_ARGS=""
    for pair in "$@"; do
        safe_value "${pair#*=}" || die "contains characters not allowed in a config file (quote/backslash/\$/backtick/line break): ${pair#*=}"
        case "$pair" in
            PORT=*) port=${pair#*=} ;;
            TS_PORT=*) ts=${pair#*=} ;;
            STATE_DIR=*) C_STATE_DIR=${pair#*=} ;;
            UI_LANG=*) C_UI_LANG=${pair#*=} ;;
            ADDRESS=*) C_ADDRESS=${pair#*=} ;;
            AUTH=*) C_AUTH=${pair#*=} ;;
            BIND=*) C_BIND=${pair#*=} ;;
            PUBLIC_HOSTS=*) C_PUBLIC_HOSTS=${pair#*=} ;;
            TRUSTED_PROXIES=*) C_TRUSTED_PROXIES=${pair#*=} ;;
            PROXY_USER_HEADER=*) C_PROXY_USER_HEADER=${pair#*=} ;;
            PROXY_NAME_HEADER=*) C_PROXY_NAME_HEADER=${pair#*=} ;;
            PROXY_EMAIL_HEADER=*) C_PROXY_EMAIL_HEADER=${pair#*=} ;;
            LOCAL_USER=*) C_LOCAL_USER=${pair#*=} ;;
            *) misuse "unknown key: $pair" ;;
        esac
    done
    [[ "$C_STATE_DIR" == /* ]] || die "STATE_DIR must be an absolute path: $C_STATE_DIR"
    valid_ui_lang "$C_UI_LANG" || die "--ui-lang must be ko or en: $C_UI_LANG"
    access_args
    [[ -z "$port" ]] || valid_port "$port" || die "--port must be a port number from 1024 to 65535: $port"
    [[ -z "$ts" ]] || valid_port "$ts" || die "--ts-port must be a port number from 1024 to 65535: $ts"
    local data=$C_STATE_DIR
    snapshot_serve
    with_lock
    snapshot_ledger
    [[ ! -e "$(conf_of "$n")" && ! -e "$(src_of "$n")" ]] || die "'$n' config already exists — limn start $n turns it on"
    state_c=$(awaiting_path "$data") || die "could not enter the folder: $data"
    for o in $(instances); do
        o=$(env_get "$(conf_of "$o")" STATE_DIR 2> /dev/null) || continue
        [[ -z "$o" || "$(awaiting_path "$o")" != "$state_c" ]] || die "another instance uses the folder: $data"
    done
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
    mkdir -p "$SOURCE_DIR" || die "could not create the source dir: $SOURCE_DIR"
    text=$(
        # The backticks are literal text in the config header, not a command substitution.
        # shellcheck disable=SC2016
        printf '# limn@%s — created by `limn home init` on %s. Format and keys: https://github.com/dartworklabs/limn/blob/main/docs/handbook/home.md\n' "$n" "$(date +%F)"
        printf '# Not sourced by the shell — do not put shell syntax in values.\n'
        emit KIND home
        emit PORT "$port"
        emit TS_PORT "$ts"
        emit STATE_DIR "$data"
        emit ADDRESS "$C_ADDRESS"
        emit UI_LANG "$C_UI_LANG"
        emit AUTH "$C_AUTH"
        emit BIND "$C_BIND"
        emit PUBLIC_HOSTS "$C_PUBLIC_HOSTS"
        emit TRUSTED_PROXIES "$C_TRUSTED_PROXIES"
        emit PROXY_USER_HEADER "$C_PROXY_USER_HEADER"
        emit PROXY_NAME_HEADER "$C_PROXY_NAME_HEADER"
        emit PROXY_EMAIL_HEADER "$C_PROXY_EMAIL_HEADER"
        emit LOCAL_USER "$C_LOCAL_USER"
    ) || die "could not write the config: $(src_of "$n")"
    save_conf "$(src_of "$n")" "$text" || die "could not write the config: $(src_of "$n")"
    if [[ "$SOURCE_DIR" != "$CONFIG_DIR" ]]; then
        mkdir -p "$CONFIG_DIR" && ln -sfn "$(src_of "$n")" "$(conf_of "$n")"
    fi
    ledger_refresh
    say "config  $(src_of "$n")"
    say "ports  local 127.0.0.1:$port · tailnet :$ts (the config file is the reservation)"
}

# not_in_a_home <manuscript> <action> <ignore 0|1> <state dir> — refuses an instance that became a paper of one of this account's homes, or whose
# folder is one: two servers of one manuscript would split its pins. --ignore-claims goes on with another manuscript of the same folder.
# Without a manuscript only the first is looked at.
not_in_a_home() {
    local o data found manuscript=$1 more=" (--ignore-claims for another manuscript of that folder)"
    [[ "$3" == 0 ]] || manuscript=""
    [[ -n "$manuscript" ]] || more=""
    for o in $(instances); do
        [[ "$(env_get "$(conf_of "$o")" KIND 2> /dev/null)" == home ]] || continue
        data=$(env_get "$(conf_of "$o")" STATE_DIR)
        found=$("$PYTHON" -I -c 'import json, os, sys
with open(sys.argv[1] + "/papers.json", encoding="utf-8") as file:
    papers = json.load(file)["papers"]
for paper in papers:
    if paper["state"] == "removed":
        continue
    folder = paper["source"].get("folder")
    state = (paper.get("instance") or {}).get("state")
    if (state and os.path.realpath(state) == os.path.realpath(sys.argv[3])) or (
        folder and sys.argv[2] and os.path.realpath(folder) == os.path.realpath(sys.argv[2])
    ):
        print(paper["id"])
        break' "$data" "$manuscript" "$4" 2> /dev/null) || continue
        [[ -z "$found" ]] || die "refusing to $2: its manuscript is the paper '$found' of the home '$o', where its pins are now — to go back: limn home remove $found --home $o$more"
    done
}

home_papers() { # home_papers <data folder> → how many papers its list shows
    "$PYTHON" -I -c 'import json, sys
try:
    with open(sys.argv[1] + "/papers.json", encoding="utf-8") as file:
        print(sum(paper.get("state") != "removed" for paper in json.load(file)["papers"]))
except FileNotFoundError:
    print(0)' "$1" 2> /dev/null || printf '?'
}

status_home() { # status_home <name>, after load: the part of limn status that a home has of its own
    local n=$1 code
    code=$(probe_code "$C_PORT")
    case "$code" in
        200 | 401 | 403) say "  local        http://127.0.0.1:$C_PORT/  → up" ;;
        *) say "  local        http://127.0.0.1:$C_PORT/  → $code" ;;
    esac
    home_address
    say "  address      ${HOME_ADDRESS:-(unknown: set ADDRESS in $C_FILE)}$(serve_allowed_for "$C_AUTH" && printf '  (serve: %s)' "$(serve_state "$C_TS_PORT")")"
    say "  papers       $(home_papers "$C_STATE_DIR") — limn home papers --home $n"
    say "  data         $C_STATE_DIR"
    say "  config       $C_FILE"
    say "  log          journalctl --user -u $(unit_of "$n")"
}
