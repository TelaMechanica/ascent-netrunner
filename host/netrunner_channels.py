"""Read the MAX wlan0 driver's currently permitted AP channels; never change policy."""
import json
from netrunner import TOOLS_DIR
NAME='ascent_wifi_channels'
PATH=TOOLS_DIR+'/'+NAME
CANDIDATES=tuple(range(1,14))+tuple(range(36,145,4))+(149,153,157,161,165)


def command(expected_digest=None):
    import re
    if not isinstance(expected_digest,str) or not re.fullmatch('[0-9a-f]{64}',expected_digest):
        return 'echo CHANNEL_PROBE_NOT_VERIFIED'
    return (f'if [ -x {PATH} ] && [ "$(sha256sum {PATH} 2>/dev/null | cut -d\' \' -f1)" = {expected_digest} ]; '
            f'then {PATH} 2>/dev/null || echo CHANNEL_PROBE_READ_FAILED; else echo CHANNEL_PROBE_NOT_INSTALLED; fi; true')


def parse(stdout):
    unknown={'observed':False,'channels':[], 'source':None,
             'reason':'Update Netrunner receiver tools to read this radio’s available AP channels.'}
    try:
        value=json.loads((stdout or '').strip())
        channels=value['channels']
        if value.get('source')!='nl80211_get_wiphy' or value.get('interface')!='wlan0':return unknown
        if not isinstance(channels,list)or any(type(c)is not int or c not in CANDIDATES for c in channels):return unknown
        return {'observed':True,'channels':sorted(set(channels)),'source':value['source'],
                'reason':None if channels else 'The driver currently reports no channels available for AP hosting.'}
    except (ValueError,TypeError,KeyError):
        if stdout and 'CHANNEL_PROBE_NOT_INSTALLED'not in stdout and 'CHANNEL_PROBE_NOT_VERIFIED'not in stdout:
            unknown['reason']='Radio channel availability could not be read. Turn the radio on and read available channels again.'
        return unknown
