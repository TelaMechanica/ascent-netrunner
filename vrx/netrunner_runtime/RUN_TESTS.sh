#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
output=${OUT:-$(mktemp -d /tmp/ascent-netrunner-handoff.XXXXXX)}
mkdir -p "$output"
cc=${CC:-cc}
"$cc" -std=c11 -Wall -Wextra -Werror -pedantic -O1 -g \
    -fsanitize=address,undefined -fno-omit-frame-pointer \
    -I"$root" "$root/netrunner_handoff.c" "$root/tests/handoff_test.c" \
    -o "$output/handoff_test"
"$output/handoff_test"
printf 'Retained test binary: %s/handoff_test\n' "$output"
