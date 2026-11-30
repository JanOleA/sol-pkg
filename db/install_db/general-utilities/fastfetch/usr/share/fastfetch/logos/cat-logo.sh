#!/bin/sh
# Pick the 16-colour logo on the Linux console, truecolour elsewhere
dir=/usr/share/fastfetch/logos
if [ "$TERM" = linux ]; then
    cat "$dir/cat-16.txt"
else
    cat "$dir/cat.txt"
fi
