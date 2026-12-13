"""LAN-only power controls for the monitor's existing HTTP server."""
import hmac
import ipaddress
import json
from pathlib import Path
import secrets
import subprocess
import threading
from urllib.parse import urlsplit

TOKEN = secrets.token_urlsafe(32)
LOCK = threading.Lock()
CONFIG = Path('/etc/v100-power-limit-watts')


def allowed(handler):
    try:
        addr = ipaddress.ip_address(handler.client_address[0])
        local = addr.is_loopback or addr in ipaddress.ip_network('192.168.1.0/24')
    except ValueError:
        return False
    forwarded = any(handler.headers.get(k) for k in ('CF-Ray', 'CF-Connecting-IP', 'X-Forwarded-For', 'Forwarded'))
    host = urlsplit('//' + handler.headers.get('Host', '')).hostname
    return local and not forwarded and host in ('192.168.1.53', '127.0.0.1', 'localhost', 'v100-s23')


def status(handler):
    output = subprocess.check_output(['/usr/bin/nvidia-smi',
        '--query-gpu=index,power.limit,power.min_limit,power.max_limit',
        '--format=csv,noheader,nounits'], text=True, timeout=8)
    data = []
    for line in output.splitlines():
        index, current, low, high = [v.strip() for v in line.split(',')]
        data.append({'index': int(index), 'watts': float(current), 'min': float(low), 'max': float(high)})
    control = allowed(handler)
    return {'ok': True, 'gpus': data, 'can_control': control,
            'token': TOKEN if control else None,
            'boot_watts': int(CONFIG.read_text().strip()) if CONFIG.exists() else None}


def get(handler):
    try:
        handler._json(status(handler))
    except Exception as exc:
        handler._json({'ok': False, 'error': str(exc)}, 503)


def post(handler):
    # Token never enters a URL or log. Cross-origin pages cannot read this token.
    origin = urlsplit(handler.headers.get('Origin', ''))
    if not allowed(handler) or origin.netloc != handler.headers.get('Host') or origin.scheme not in ('http', 'https'):
        handler._json({'ok': False, 'error': '仅允许从局域网监控页面修改功耗'}, 403)
        return
    if not hmac.compare_digest(handler.headers.get('X-Power-Token', ''), TOKEN):
        handler._json({'ok': False, 'error': '页面已更新，请刷新后重试'}, 403)
        return
    try:
        length = int(handler.headers.get('Content-Length', '0'))
        if not 0 < length <= 1024 or handler.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            raise ValueError('需要有效的JSON请求')
        body = json.loads(handler.rfile.read(length))
        watts, persist = body.get('watts'), body.get('persist', True)
        if type(watts) is not int or not 150 <= watts <= 300 or type(persist) is not bool:
            raise ValueError('请输入150–300之间的整数瓦数')
    except (ValueError, TypeError, AttributeError) as exc:
        handler._json({'ok': False, 'error': str(exc)}, 400)
        return
    if not LOCK.acquire(blocking=False):
        handler._json({'ok': False, 'error': '正在应用另一项功耗设置，请稍后重试'}, 409)
        return
    try:
        command = '/usr/local/sbin/v100-power-limit.py ' + str(watts) + (' --persist' if persist else '')
        result = subprocess.run(['/usr/bin/python3', '/home/ubuntu/bin/sudo_do.py', command],
                                capture_output=True, text=True, timeout=90)
        if result.returncode:
            # Never forward arbitrary helper output into the browser.
            raise RuntimeError('功耗设置失败，已尝试恢复原值；请检查服务器日志和当前值')
        state = status(handler)
        if any(abs(g['watts'] - watts) > 0.5 for g in state['gpus']):
            raise RuntimeError('功耗回读不一致，请刷新检查')
        if persist and state['boot_watts'] != watts:
            raise RuntimeError('开机设置回读不一致，请刷新检查')
        handler._json(state)
    except Exception as exc:
        handler._json({'ok': False, 'error': str(exc)}, 503)
    finally:
        LOCK.release()
