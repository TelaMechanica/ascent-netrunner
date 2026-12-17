# The existing guardian owns USB recovery and tracks both worker identities.
# Its v1 completion marker has a historical AP name. Emit it only after
# confirmed WPA association, a DHCP address and a fresh ownership check.
ap_trial() {
    printf '%s\n' "$trial_deadline" > "$TX/AP_DEADLINE" || return 1
    printf '%s %s\n' "$BOOT_ID" "$NONCE" > "$TX/AP_ALLOWED" || return 1
    ap_lease || return 1
    "$NOHUP" /bin/sh "$HERE/ap-helper.sh" "$NONCE" "$BOOT_ID" >/dev/null 2>&1 </dev/null &
    client_deadline=$(($(now_cs) + 2300))
    dhcp_requested=0
    while [ "$(now_cs)" -lt "$client_deadline" ] && ap_lease; do
        if [ "$(worker_executing ap)" = live ] &&
           "$HOSTAPD_CLI" -p "$TX/private/ctrl" -i wlan0 status 2>/dev/null | grep -Fxq 'wpa_state=COMPLETED'; then
            if [ "$dhcp_requested" = 0 ]; then
                ap_lease || return 1
                "$NOHUP" /bin/sh "$HERE/dhcp-helper.sh" "$NONCE" "$BOOT_ID" >/dev/null 2>&1 </dev/null &
                dhcp_requested=1
            elif [ "$(worker_executing dhcp)" = live ] &&
                 "$BUSYBOX" ip -o -4 addr show dev wlan0 | grep -Eq 'inet [1-9][0-9]*\.[0-9]+\.[0-9]+\.[0-9]+/' &&
                 [ "$(cached_fw)" = "$FW_EXPECTED" ] && net_is_up && ap_lease; then
                printf '%s %s\n' "$BOOT_ID" "$NONCE" > "$TX/AP_ENABLED_ADDRESS_DHCP_LIVE" || return 1
                event 'client_associated_with_address'
                return 0
            fi
        fi
        "$SLEEP" 0.5
    done
    event 'client_join_unconfirmed'
    return 1
}
