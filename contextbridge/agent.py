"""Windows foreground-app metadata agent. Captures process identity only, never keystrokes or window text."""
from __future__ import annotations
import ctypes, json, os, time, urllib.request
from ctypes import wintypes

API = os.environ.get('CONTEXTBRIDGE_LOCAL_API', 'http://127.0.0.1:8765')
PROJECT = os.environ.get('CONTEXTBRIDGE_PROJECT', '')
INTERVAL = float(os.environ.get('CONTEXTBRIDGE_AGENT_INTERVAL', '4'))


def foreground_app():
    if os.name != 'nt':
        raise RuntimeError('The foreground-app agent is Windows-only.')
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None
    try:
        import psutil
        p = psutil.Process(pid.value)
        return {'process': p.name(), 'pid': pid.value}
    except Exception:
        return {'process': 'unknown', 'pid': pid.value}


def send(payload):
    raw = json.dumps(payload).encode()
    req = urllib.request.Request(API + '/api/activity', data=raw, headers={'Content-Type':'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=3) as response:
        return json.loads(response.read() or b'{}')


def main():
    if not PROJECT:
        raise SystemExit('Set CONTEXTBRIDGE_PROJECT to a project ID before starting the agent.')
    print('ContextBridge Windows Agent running. Capturing foreground app names only. Ctrl+C to stop.')
    last = None
    while True:
        try:
            app = foreground_app()
            if app and app['process'].lower() != last:
                send({'project': PROJECT, 'source':'windows-agent', 'title':'Opened app: ' + app['process'], 'body':'Foreground application changed. Process: ' + app['process'], 'tags':'windows,app-activity'})
                last = app['process'].lower()
        except Exception as exc:
            print('Agent warning:', exc)
        time.sleep(INTERVAL)

if __name__ == '__main__':
    main()
