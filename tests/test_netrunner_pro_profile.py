"""Exact Pro admission is tied to retained bench cycles, not shared MAX ancestry."""
import hashlib
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'host'))
import netrunner as N
import netrunner_pro as Pro
import netrunner_persist as P

ARGS={'device_name':Pro.DEVICE,'firmware':Pro.FIRMWARE}




def test_pro_profile_uses_its_own_power_driver_and_preflight(tmp_path):
    for steps in (N.ap_enable_steps(ssid='Pro test',passphrase='test-passphrase',channel=6,**ARGS),
                  N.client_connect_steps(ssid='Pro client',passphrase='test-passphrase',**ARGS),
                  N.ap_disable_steps(**ARGS),N.client_disconnect_steps(**ARGS)):
        assert steps[0]['step']=='VERIFY_PRO_RADIO_PROFILE'
        commands='\n'.join(s['command'] for s in steps)
        assert Pro.DRIVER_SHA256 in commands and 'GPIO22' not in commands
        assert 'gpio22' not in commands and 'aic8800' not in commands and 'aic_load_fw' not in commands
        for step in steps:
            subprocess.run(['sh','-n'],input=step['command'],text=True,check=True)
    command=Pro.radio_prepare_steps()[1]['command']
    gpio=tmp_path/'gpio105';gpio.mkdir();(gpio/'direction').write_text('out');(gpio/'value').write_text('1')
    rewritten=command.replace('/sys/class/gpio',str(tmp_path))
    before={p.name:p.read_bytes()for p in gpio.iterdir()}
    subprocess.run(['sh','-c',rewritten],check=True)
    assert {p.name:p.read_bytes()for p in gpio.iterdir()}==before


def test_unknown_pro_firmware_and_non_pro_identities_do_not_gain_profile():
    for name,fw in ((Pro.DEVICE,'unknown'),('Ascent_VRX_Pro',Pro.FIRMWARE)):
        with pytest.raises(N.NetrunnerError,match='exact supported firmware'):N.radio_prepare_steps(device_name=name,firmware=fw)
    assert N.mode_commands_for(Pro.DEVICE,'unknown')is None
    assert N.mode_commands_for(Pro.DEVICE,None)is None
    with pytest.raises(N.NetrunnerError):N.ap_enable_steps(ssid='Pro',passphrase='test-passphrase',channel=36,**ARGS)
    assert 'aic8800' in '\n'.join(s['command'] for s in N.radio_prepare_steps())


def test_pro_startup_and_hash_inspection_select_same_profile():
    script=P.build_boot_script(**ARGS)
    assert 'gpio105' in script and 'RTL8189FU' in script
    assert 'gpio22' not in script and 'aic8800' not in script
    assert script.index(Pro.DRIVER_SHA256)<script.index('start_radio()')
    assert '[HT40+]' not in script
    subprocess.run(['sh','-n'],input=script,text=True,check=True)
    rows=[f'{N.OK_NR} {k}={v}'for k,v in {'script':'yes','conf':'yes','end':'1','script_hash':hashlib.sha256(script.encode()).hexdigest()}.items()]
    observation='\n'.join(rows)
    assert P.parse_probe(observation,**ARGS)['startup_matches_shipped']is True
    assert P.parse_probe(observation)['startup_matches_shipped']is False
    command,payload=P.startup_update_command(**ARGS)
    assert payload==script.encode() and hashlib.sha256(payload).hexdigest() in command
    assert next(x['stdin']for x in P.install_steps('MODE=AP\n',**ARGS)if x['step']=='WRITE_BOOT_SCRIPT')==script










def test_pro_deconfig_runs_stock_hook_only_for_present_wlan_and_propagates_failure(tmp_path):
    wlan=tmp_path/'wlan0';hook=tmp_path/'stock-hook';receipt=tmp_path/'invoked'
    hook.write_text('#!/bin/sh\nprintf "%s %s" "$interface" "$1" > "'+str(receipt)+'"\nexit 0\n')
    hook.chmod(0o700)
    command=Pro.client_deconfigure_command().replace('/sys/class/net/wlan0',str(wlan)).replace('/usr/share/udhcpc/default.script',str(hook))
    subprocess.run(['sh','-c',command],check=True)
    assert not receipt.exists()
    wlan.mkdir()
    subprocess.run(['sh','-c',command],check=True)
    assert receipt.read_text()=='wlan0 deconfig'
    hook.write_text('#!/bin/sh\nexit 9\n')
    after=tmp_path/'must-not-power-down'
    result=subprocess.run(['sh','-c',command+'; touch '+str(after)])
    assert result.returncode!=0 and not after.exists()


def test_all_pro_client_exit_paths_deconfigure_before_later_ssh_or_power_down():
    hook=Pro.client_deconfigure_command()
    groups=(N.client_disconnect_steps(**ARGS),
            N.ap_enable_steps(ssid='test',passphrase='test-passphrase',**ARGS),
            N.client_connect_steps(ssid='test',passphrase='test-passphrase',**ARGS))
    for steps in groups:
        stop=next(s for s in steps if s['step']in ('STOP_CLIENT','STOP_SUPPLICANT'))
        assert hook in stop['command']
        assert stop['command'].index('kill "$nr_pid"')<stop['command'].index(hook)
    startup=P.build_boot_script(**ARGS).split('  stop)')[1]
    assert startup.index(hook)<startup.index('ifconfig wlan0 down')<startup.index('rmmod RTL8189FU')
    assert hook not in P.build_boot_script()
    assert hook not in N.client_stop_command()
