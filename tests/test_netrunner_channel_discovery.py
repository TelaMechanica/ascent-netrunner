"""Receiver-channel parser, C nl80211 flags, and AP guard behavior."""
import sys,json,subprocess,shutil
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'host'))
import netrunner_channels as C
import netrunner as N


def report(channels):return json.dumps(dict(source='nl80211_get_wiphy',interface='wlan0',channels=channels))


def test_receiver_report_not_a_three_channel_application_list():
    assert C.parse(report([1,2,3,4,5,6,7,8,9,10,11,12,13,36,149]))['channels']==list(range(1,14))+[36,149]


@pytest.mark.parametrize('text',['',None,'CHANNEL_PROBE_NOT_INSTALLED','{}','{"channels":[7]}',report([True]),report([14]),report(["6"]),report([999])])
def test_unknown_or_malformed_data_never_expands_channel_choices(text):
    assert C.parse(text)['observed']is False
    assert C.parse(text)['channels']==[]


def test_probe_execution_requires_pinned_digest():
    assert C.PATH not in C.command()
    assert C.PATH not in C.command('$(touch /tmp/no)')
    command=C.command('a'*64)
    assert 'sha256sum' in command and 'a'*64 in command
    assert subprocess.run(['sh','-n'],input=command,text=True,capture_output=True).returncode==0


def test_bands_are_configured_from_the_selected_channel():
    assert 'hw_mode=g' in N.build_hostapd_conf(ssid='test',passphrase='12345678',channel=7)
    assert 'hw_mode=a' in N.build_hostapd_conf(ssid='test',passphrase='12345678',channel=149)


