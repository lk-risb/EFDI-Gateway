# shellcheck shell=bash
# The reader of compose/services.list (format in that file). Parsed as data, never sourced or evaluated.
# compose/control/admin_control.py reads the same file with the same rules.

# efdi_read_services <file>  -> SERVICES (names in file order), SVC_CAT (group), SVC_DESC, SVC_FLAGS. Returns 1 on a bad line.
# shellcheck disable=SC2034  # the arrays are read by the scripts that source this file
efdi_read_services() {
    local line name group script direction flags desc number=0
    declare -ga SERVICES=()
    declare -gA SVC_CAT=() SVC_DESC=() SVC_FLAGS=()
    [[ -r "$1" ]] || { echo "$1: cannot read the service list" >&2; return 1; }
    while IFS= read -r line || [[ -n "$line" ]]; do
        number=$((number + 1))
        [[ -z "$line" || "$line" == \#* ]] && continue
        IFS='|' read -r name group script direction flags desc <<< "$line"
        case "$group" in
            "Infrastructure"|"Open-data bridges"|"Sensor bridges"|"Raw ingress"|"Protocols"|"C2 outputs"|"C2 inputs") ;;
            *) group="" ;;
        esac
        if [[ "${line//[^|]/}" != "|||||" || ! "$name" =~ ^[A-Za-z0-9_-]+$ || -z "$group" || -z "$script" || -z "$desc" ||
              ! "$direction" =~ ^(in|out)?$ || ! "$flags" =~ ^(stop-bridges)?$ || -n "${SVC_CAT[$name]:-}" ]]; then
            echo "$1 line $number: bad service line: $line" >&2
            return 1
        fi
        SERVICES+=("$name")
        SVC_CAT[$name]="$group"
        SVC_DESC[$name]="$desc"
        SVC_FLAGS[$name]="$flags"
    done < "$1"
}
