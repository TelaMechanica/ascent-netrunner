"""Compound MAX read integrity and preservation of the older receiver route."""
from pathlib import Path
import sys,subprocess,json
from types import SimpleNamespace
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'host'))
import netrunner_observation as Q
import netrunner as N


def wire(values=None):
    values=values or {}
    lines=[]
    for name in Q.commands('a'*64):
        lines.extend([Q.PREFIX+' BEGIN '+name,values.get(name,'sample'),Q.PREFIX+' END '+name+' 0'])
    return '\n'.join(lines+[Q.PREFIX+' COMPLETE'])+'\n'


def test_observation_parser_requires_every_section_and_terminal_marker():
    assert len(Q.parse(wire(),'a'*64))==8
    for changed in [wire().replace(Q.PREFIX+' COMPLETE',''),wire().replace('END ap 0','END ap 1'),
                    wire()+Q.PREFIX+' COMPLETE\n',wire().replace('BEGIN tools','BEGIN ap')]:
        with pytest.raises(ValueError):Q.parse(changed,'a'*64)


def test_shell_reports_command_failure_instead_of_partial_success(monkeypatch):
    monkeypatch.setattr(Q,'commands',lambda _:dict(interfaces="printf 'partial'; false"))
    result=subprocess.run(['sh','-c',Q.command('a'*64)],capture_output=True,text=True,timeout=5)
    with pytest.raises(ValueError):Q.parse(result.stdout,'a'*64)






