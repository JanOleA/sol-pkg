# Begin texlive setup

TEXLIVE_PREFIX=/opt/texlive/2026
export TEXLIVE_PREFIX

pathappend $TEXLIVE_PREFIX/texmf-dist/doc/info INFOPATH
pathappend $TEXLIVE_PREFIX/bin/$(uname -m | sed -e 's/i.86/i386/' -e 's/$/-linux/')

TEXMFCNF=$TEXLIVE_PREFIX/texmf-dist/web2c
export TEXMFCNF

# End texlive setup
