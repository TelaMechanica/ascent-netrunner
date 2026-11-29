"""One bounded MAX SSH read instead of separate connections for each network field."""
import netrunner as N
import netrunner_channels as C
import netrunner_persist as P
PREFIX='ASCENT_NETWORK_OBSERVATION_V1'


def commands(digest, *,device_name=None,firmware=None):
    return {
        'interfaces':N.nic_read_command(), 'ap':N.ap_status_command(device_name=device_name,firmware=firmware),
        'channels':C.command(digest),'forwarding':N.ip_forward_read_command(),
        'hardware':N.wifi_hardware_probe_command(),'tools':N.tools_probe_command(),
        'client':N.client_status_command(),'startup':P.probe_command(),
    }


def command(digest, *,device_name=None,firmware=None):
    parts=[]
    for name,text in commands(digest,**({'device_name':device_name,'firmware':firmware} if device_name is not None else {})).items():
        parts.append(f"printf '\\n{PREFIX} BEGIN {name}\\n'; ( {text}\n); nr_read_rc=$?; printf '\\n{PREFIX} END {name} %s\\n' \"$nr_read_rc\"")
    return ';\n'.join(parts)+f";\nprintf '{PREFIX} COMPLETE\\n'"


def parse(text,digest, *,device_name=None,firmware=None):
    expected=commands(digest,**({'device_name':device_name,'firmware':firmware} if device_name is not None else {}));values={};name=None;lines=[];complete=False
    for line in (text or '').splitlines():
        if line.startswith(PREFIX+' '):
            words=line.split()
            if words==[PREFIX,'COMPLETE']:
                if name is not None or set(values)!=set(expected)or complete:raise ValueError('Incomplete or duplicate network observation')
                complete=True
            elif len(words)==4 and words[1]=='BEGIN':
                raise ValueError('Malformed network section')
            elif len(words)==3 and words[1]=='BEGIN':
                if complete or name is not None or words[2]not in expected or words[2]in values:raise ValueError('Unexpected network section')
                name=words[2];lines=[]
            elif len(words)==4 and words[1]=='END':
                if complete or name!=words[2]or words[3]!='0':raise ValueError('Network section did not complete')
                values[name]='\n'.join(lines).strip();name=None
            else:raise ValueError('Malformed network observation marker')
        elif name is not None:lines.append(line)
        elif line.strip():raise ValueError('Unexpected network observation data')
    if not complete:raise ValueError('Network observation completion missing')
    return {expected[key]:{'stdout':value}for key,value in values.items()}
