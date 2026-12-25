#!/bin/sh
# Move os arquivos de media para fora do código (/app), onde o local.yml os
# monta. Não sobrescreve: o que já existe no destino permanece na origem.
# As pastas vazias que sobram na origem podem ser ignoradas.
#
# Uso: move_media.sh [origem] [destino]
set -eu

from="${1:-core/media}"
to="${2:-../core_media_2}"

if [ ! -d "$from" ]; then
    echo "Nada a mover: $from não existe."
    exit 0
fi

mkdir -p "$to"
to="$(cd "$to" && pwd)"
cd "$from"

find . -type d -exec sh -c '
    to="$1"; shift
    for dir; do mkdir -p "$to/$dir"; done
' sh "$to" {} +

find . ! -type d -exec sh -c '
    to="$1"; shift
    for file; do
        if [ -e "$to/$file" ] || [ -L "$to/$file" ]; then continue; fi
        mv "$file" "$to/$file"
    done
' sh "$to" {} +

left="$(find . ! -type d | wc -l | tr -d ' ')"
if [ "$left" -gt 0 ]; then
    echo "$left arquivo(s) não movido(s) de $from: já existem em $to."
    echo "Compare as duas versões antes de descartar a da origem."
    exit 1
fi
echo "Arquivos de $from movidos para $to."
