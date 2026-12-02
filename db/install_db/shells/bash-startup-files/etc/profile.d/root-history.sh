# Begin /etc/profile.d/root-history.sh
# Not from the book: /etc/profile unsets HISTFILE for root, so a root login
# shell (e.g. over ssh) neither loads nor saves ~/.bash_history. This sets it
# again, after /etc/profile, and keeps more of it.

if [ -n "$BASH_VERSION" ] && [ $EUID -eq 0 ] ; then
        HISTFILE=~/.bash_history
        HISTSIZE=10000
        HISTFILESIZE=10000
        shopt -s histappend
fi

# End /etc/profile.d/root-history.sh
