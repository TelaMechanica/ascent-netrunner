import pytest
"""Execute the generated update against a disposable filesystem, not a receiver."""
from pathlib import Path
import hashlib
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'host'))
import netrunner_persist as P


def test_update_retains_settings_and_previous_script_and_verifies_payload(tmp_path,monkeypatch):
    script=tmp_path/'startup';conf=tmp_path/'boot.conf'
    script.write_text('#!/bin/sh\n# previous startup\n');script.chmod(0o755)
    settings=b'MODE=AP\nPSK=private-test-sentinel\n';conf.write_bytes(settings)
    monkeypatch.setattr(P,'BOOT_SCRIPT',str(script));monkeypatch.setattr(P,'BOOT_CONF',str(conf))
    monkeypatch.setattr(P,'STARTUP_BACKUP_DIR',str(tmp_path/'backups'))
    command,payload=P.startup_update_command()
    result=subprocess.run(['sh','-c',command],input=payload,capture_output=True,timeout=30)
    assert result.returncode==0,result.stderr
    assert result.stdout.strip()==b'NETRUNNER_STARTUP_UPDATED'
    assert script.read_bytes()==payload
    assert conf.read_bytes()==settings
    assert (tmp_path/'backups/startup.before-1.3.1.backup').read_text()=='#!/bin/sh\n# previous startup\n'
    assert not (tmp_path/'backups/startup.updating').exists()
    assert not (tmp_path/'backups/startup.before-1.3.1.backup').stat().st_mode & 0o111
    assert b'private-test-sentinel' not in payload


def test_wrong_payload_never_replaces_current_startup(tmp_path,monkeypatch):
    script=tmp_path/'startup';script.write_text('#!/bin/sh\n# previous\n');script.chmod(0o755)
    conf=tmp_path/'boot.conf';conf.write_text('MODE=AP\n')
    monkeypatch.setattr(P,'BOOT_SCRIPT',str(script));monkeypatch.setattr(P,'BOOT_CONF',str(conf))
    monkeypatch.setattr(P,'STARTUP_BACKUP_DIR',str(tmp_path/'backups'))
    command,_=P.startup_update_command()
    result=subprocess.run(['sh','-c',command],input=b'corrupted',capture_output=True,timeout=10)
    assert result.returncode!=0
    assert script.read_text()=='#!/bin/sh\n# previous\n'


def test_startup_version_requires_actual_hash_not_version_comment():
    old=P.parse_probe('ASCENT_NR_OK script=yes\nASCENT_NR_OK conf=yes\nASCENT_NR_OK end=1\n')
    assert old['persistent'] and old['startup_matches_shipped'] is None
    digest=hashlib.sha256(P.build_boot_script().encode()).hexdigest()
    current=P.parse_probe('ASCENT_NR_OK script_hash='+digest+'\nASCENT_NR_OK end=1\n')
    assert current['startup_installed_version']=='1.3.1'
    partial=P.parse_probe('ASCENT_NR_OK script_hash='+digest+'\n')
    assert partial['startup_matches_shipped'] is None and partial['startup_installed_version'] is None


