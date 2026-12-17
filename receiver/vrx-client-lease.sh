#!/bin/sh
# BusyBox udhcpc callback. Change only the receiver Wi-Fi interface. Never
# replace USB routes, the default route or DNS from an untrusted DHCP reply.
set -eu
[ "${interface:-}" = wlan0 ] || exit 1
case "$1" in
    deconfig) /bin/busybox ifconfig wlan0 0.0.0.0 up ;;
    bound|renew)
        case "${ip:-}:${subnet:-}" in *[!0-9.:]*|:*|*:|0.*|127.*|169.254.*) exit 1 ;; esac
        /bin/busybox ifconfig wlan0 "$ip" netmask "$subnet" up ;;
esac
