"""Real HTTP acceptance, restores both current and boot limits to 220W."""
import json
from pathlib import Path
import urllib.request
import urllib.error

BASE = 'http://127.0.0.1:8770'


def request(body=None, extra=None):
    headers = {'Content-Type':'application/json','Origin':BASE}
    headers.update(extra or {})
    req = urllib.request.Request(BASE+'/api/power',headers=headers,
        data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


result = {}
code, state = request()
assert code == 200 and state['can_control']
token = {'X-Power-Token':state['token']}
try:
    for watts in (149,301,'220;reboot'):
        code, _ = request({'watts':watts},token)
        assert code == 400
    result['invalid'] = 400
    code, _ = request({'watts':220})
    assert code == 403
    result['missing_token'] = code
    code, public = request(extra={'CF-Ray':'acceptance-test'})
    assert code == 200 and not public['can_control'] and public['token'] is None
    code, _ = request({'watts':220},{**token,'CF-Ray':'acceptance-test'})
    assert code == 403
    result['tunnel_write_blocked'] = code
    code, transient = request({'watts':215,'persist':False},token)
    assert code == 200 and all(g['watts']==215 for g in transient['gpus']) and transient['boot_watts']==220
    result['transient_215'] = {'status':code, 'gpus':transient['gpus'], 'boot_watts':transient['boot_watts']}
    code, saved = request({'watts':220,'persist':True},token)
    assert code == 200 and all(g['watts']==220 for g in saved['gpus']) and saved['boot_watts']==220
    result['saved_220'] = {'status':code, 'gpus':saved['gpus'], 'boot_watts':saved['boot_watts']}
finally:
    code, final = request({'watts':220,'persist':True},token)
    assert code == 200 and all(g['watts']==220 for g in final['gpus'])
with urllib.request.urlopen('http://127.0.0.1:8084/health',timeout=10) as response:
    result['inference_health'] = response.status
assert result['inference_health']==200
Path('power-ui-acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps(result))
