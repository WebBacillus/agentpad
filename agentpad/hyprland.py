"""Optional Hyprland foreground provider. Call off the event loop."""
import json
import re
import subprocess
import time


CLASS = 'com.nousresearch.hermes'

# Lua for Hyprland: dim every other window for a moment. Hyprland runs the timer,
# so the user's own settings return even if AgentPad stops. A repeat extends it.
SPOTLIGHT = '''
if not agentpad_undim then
    local on, strength = hl.get_config("decoration.dim_inactive"), hl.get_config("decoration.dim_strength")
    agentpad_undim = function()
        hl.config({decoration={dim_inactive=on, dim_strength=strength}})
        agentpad_undim = nil
    end
end
if agentpad_timer then agentpad_timer:set_enabled(false) end
hl.config({decoration={dim_inactive=true, dim_strength=0.5}})
agentpad_timer = hl.timer(function() if agentpad_undim then agentpad_undim() end end, {timeout=1200, type="oneshot"})
'''


def _query(command):
    return json.loads(subprocess.check_output(['hyprctl', '-j', command], timeout=0.5))


def _dispatch(address):
    if not re.fullmatch(r'0x[0-9a-f]+', address):
        raise ValueError('Invalid Hyprland address')
    action = f'hl.dsp.focus({{window="address:{address}"}})'
    subprocess.run(['hyprctl', 'dispatch', action],
                   check=True, capture_output=True, timeout=0.5)


def _spotlight():
    subprocess.run(['hyprctl', 'eval', SPOTLIGHT], check=True, capture_output=True, timeout=0.5)


def focus_window(token: str, *, windows=lambda: _query('clients'), dispatch=_dispatch,
                 active=lambda: _query('activewindow'), spotlight=_spotlight, timeout=0.5) -> bool:
    """Accept only a fresh marker from the authenticated requesting window.

    Once it is in front, the other windows are dimmed for a moment.
    """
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
                break
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.025)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        return False
    try:
        spotlight()
    except (OSError, subprocess.SubprocessError):
        pass  # the window is in front, which is what was asked
    return True
