# bash completion for sol-pkg. sol-pkg itself says what to offer
# (sol-pkg __complete, lib/completion.py); this only hands it the line.
#
# Installed by install.sh as /etc/bash_completion.d/sol-pkg. Without the
# bash-completion package, something has to source that directory:
# bash-startup-files' completions option does it in /etc/bashrc. For a git
# checkout, source this file from ~/.bashrc.

_sol_pkg() {
    local IFS=$'\n' cur=${COMP_WORDS[COMP_CWORD]}
    local -a out
    # the command as typed when it is a path (./lib/sol-pkg in a checkout), else sol-pkg
    local cmd=sol-pkg
    [[ ${COMP_WORDS[0]} == */* ]] && cmd=${COMP_WORDS[0]/#\~/$HOME}
    out=($(command "$cmd" __complete --bash "${COMP_LINE:0:COMP_POINT}" 2>/dev/null)) || return
    case ${out[0]} in
        files) compopt -o filenames 2>/dev/null; COMPREPLY=($(compgen -f -- "$cur")) ;;
        dirs)  compopt -o filenames 2>/dev/null; COMPREPLY=($(compgen -d -- "$cur")) ;;
        users) COMPREPLY=($(compgen -u -- "$cur")) ;;
        atfiles) COMPREPLY=($(compgen -f -- "${cur#@}")); COMPREPLY=("${COMPREPLY[@]/#/@}") ;;
        *)     COMPREPLY=("${out[@]:1}") ;;
    esac
}
complete -F _sol_pkg sol-pkg ./lib/sol-pkg lib/sol-pkg
