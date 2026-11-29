"""Execute process selection against fake argv; never signal a real process."""
import sys,subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'host'))
import netrunner as N
import netrunner_persist as P


def test_only_wifi_processes_are_stopped(tmp_path):
    args={101:['udhcpc','-i','usb0'],102:['udhcpc','-i','eth0'],103:['udhcpc','-i','wlan0'],
          104:['wpa_supplicant','-iwlan0'],105:['hostapd','/tmp/ascent_hostapd.conf'],
          106:['udhcpc','-i','wlan01'],107:['hostapd','/etc/other.conf']}
    for pid,argv in args.items():
        d=tmp_path/str(pid);d.mkdir();(d/'cmdline').write_bytes(b'\0'.join(a.encode()for a in argv)+b'\0')
    command=N.wifi_stop_command(('udhcpc','hostapd','wpa_supplicant')).replace('/proc/',str(tmp_path)+'/')
    prefix='pidof(){ echo "101 102 103 104 105 106 107"; }; kill(){ echo "STOP:$1"; };\n'
    result=subprocess.run(['sh','-c',prefix+command],capture_output=True,text=True,timeout=5)
    assert result.returncode==0,result.stderr
    assert result.stdout.splitlines()==['STOP:103','STOP:104','STOP:105'],result.stderr


def test_ap_verification_requires_enabled_not_just_fork_success():
    step=next(x['command']for x in N.ap_enable_steps(ssid='test',passphrase='12345678')if x['step']=='VERIFY_AP')
    good=subprocess.run(['sh','-c','hostapd_cli(){ echo state=ENABLED; }; '+step],capture_output=True,text=True,timeout=5)
    assert good.returncode==0,good.stderr
    bad=subprocess.run(['sh','-c','hostapd_cli(){ echo state=DISABLED; }; sleep(){ :; }; '+step],capture_output=True,text=True,timeout=5)
    assert bad.returncode!=0


def test_already_powered_radio_is_not_rewritten(tmp_path):
    gpio=tmp_path/'gpio22';gpio.mkdir();(gpio/'direction').write_text('out\n');(gpio/'value').write_text('1\n')
    command=N.radio_prepare_steps()[0]['command'].replace('/sys/class/gpio/gpio22',str(gpio))
    result=subprocess.run(['sh','-c',command],capture_output=True,text=True,timeout=3)
    assert result.returncode==0,result.stderr
    assert (gpio/'direction').read_text()=='out\n'
    assert (gpio/'value').read_text()=='1\n'
    assert 'echo out >'not in command


def test_failed_driver_load_is_not_hidden_by_final_sleep():
    command=N.radio_prepare_steps()[1]['command']
    result=subprocess.run(['sh','-c','lsmod(){ :; }; insmod(){ return 1; }; sleep(){ :; }; '+command],capture_output=True,text=True,timeout=3)
    assert result.returncode!=0


def test_failed_dhcp_acquisition_cannot_report_success():
    command=next(s['command']for s in N.client_connect_steps(ssid='test',passphrase='12345678')if s['step']=='ADDRESS_DHCP')
    result=subprocess.run(['sh','-c','pidof(){ :; }; udhcpc(){ return 1; }; '+command],capture_output=True,text=True,timeout=3)
    assert result.returncode!=0
    assert 'addressing=dhcp'not in result.stdout
    # Default daemonization after acquisition retains lease renewal; -q exits.
    assert ' -q 'not in command and ' -b 'not in command


def test_failed_driver_unload_is_not_hidden():
    command=N.radio_unload_command()
    result=subprocess.run(['sh','-c','lsmod(){ echo "aic8800_fdrv 123 1"; }; rmmod(){ return 1; }; '+command],capture_output=True,text=True,timeout=3)
    assert result.returncode!=0


def test_absent_driver_unload_is_idempotent():
    command=N.radio_unload_command()
    result=subprocess.run(['sh','-c','lsmod(){ :; }; rmmod(){ echo UNEXPECTED_REMOVE; return 1; }; '+command],capture_output=True,text=True,timeout=3)
    assert result.returncode==0
    assert not result.stdout


def test_still_present_driver_after_successful_command_is_not_powered_down():
    command=N.radio_unload_command()
    result=subprocess.run(['sh','-c','lsmod(){ echo "aic8800_fdrv 123 1"; }; rmmod(){ return 0; }; '+command],capture_output=True,text=True,timeout=3)
    assert result.returncode!=0


def test_failed_driver_inspection_prevents_power_removal():
    result=subprocess.run(['sh','-c','lsmod(){ return 1; }; rmmod(){ echo UNEXPECTED_REMOVE; }; '+N.radio_unload_command()],capture_output=True,text=True,timeout=3)
    assert result.returncode!=0
    assert not result.stdout
