"""The .zshrc setups the zsh suites run (e2e/zsh_setups_terminal.py on Windows, e2e/zsh_unix_pty.py
in CI on macOS and Linux). "REMAN" marks where `reman init zsh` goes."""

# oh-my-zsh's lib/key-bindings.zsh, the parts that touch Up (keypad mode, and Up in every keymap)
OMZ = r'''
if (( ${+terminfo[smkx]} )) && (( ${+terminfo[rmkx]} )); then
  function zle-line-init() { echoti smkx }
  function zle-line-finish() { echoti rmkx }
  zle -N zle-line-init
  zle -N zle-line-finish
fi
bindkey -e
autoload -U up-line-or-beginning-search
zle -N up-line-or-beginning-search
for km in emacs viins vicmd; do
  bindkey -M $km "^[[A" up-line-or-beginning-search
  [[ -n "${terminfo[kcuu1]}" ]] && bindkey -M $km "${terminfo[kcuu1]}" up-line-or-beginning-search
done
'''
# zsh-history-substring-search, bound to Up as its README says
HSS = r'''
hss-up() { zle up-line-or-history }
zle -N hss-up
bindkey '^[[A' hss-up
bindkey '^[OA' hss-up
'''
# macOS's /etc/zshrc: keys from terminfo, Up to up-line-or-search
APPLE = r'''
typeset -g -A key
[[ -n "$terminfo[kcuu1]" ]] && key[Up]=$terminfo[kcuu1]
[[ -n "$terminfo[kcud1]" ]] && key[Down]=$terminfo[kcud1]
[[ -n ${key[Up]} ]] && bindkey "${key[Up]}" up-line-or-search
[[ -n ${key[Down]} ]] && bindkey "${key[Down]}" down-line-or-search
'''
SETUPS = {
    "plain": ["REMAN"],
    "apple": [APPLE, "REMAN"],
    "omz-before": [OMZ, "REMAN"],
    "omz-after": ["REMAN", OMZ, HSS],
    "vi-before": ["bindkey -v\n", "REMAN"],
    "vi-after": ["REMAN", "bindkey -v\n"],
}
# prints "KB <keymap> <Up form> <widget>" for Up's two forms in emacs and viins
PROBE = """for km in emacs viins; for s in '^[[A' '^[OA'; print -r -- "KB $km $s ${${(z)$(bindkey -M $km $s)}[2]}" """
