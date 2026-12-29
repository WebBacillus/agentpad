"""Optional Hyprland foreground provider. Call off the event loop."""
import json
import re
import subprocess
import time


CLASS = 'com.nousresearch.hermes'


def _query(command):
    return json.loads(subprocess.check_output(['hyprctl', '-j', command], timeout=0.5))


def _dispatch(address):
    if not re.fullmatch(r'0x[0-9a-f]+', address):
        raise ValueError('Invalid Hyprland address')
    action = f'hl.dsp.focus({{window="address:{address}"}})'
    subprocess.run(['hyprctl', 'dispatch', action],
                   check=True, capture_output=True, timeout=0.5)


def focus_window(token: str, *, windows=lambda: _query('clients'), dispatch=_dispatch,
                 active=lambda: _query('activewindow'), timeout=0.5) -> bool:
    """Accept only a fresh marker from the authenticated requesting window."""
    if not isinstance(token, str) or not re.fullmatch(
            r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}', token):
        return False
    marker = 'AgentPad:' + token
    try:
        matches = [w for w in windows() if w.get('class') == CLASS and w.get('mapped')
                   and w.get('title') == marker]
        if len(matches) != 1:
            return False
        target = matches[0]
        address = target.get('address', '')
        if not re.fullmatch(r'0x[0-9a-f]+', address) or not target.get('pid'):
            return False
        dispatch(address)
        deadline = time.monotonic() + timeout
        while True:
            focused = active()
            if all(focused.get(k) == target[k] for k in ('address', 'pid', 'class')):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.025)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        return False
