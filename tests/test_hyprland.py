import subprocess
import unittest
from unittest.mock import Mock
from agentpad.hyprland import SPOTLIGHT, focus_window

TOKEN = 'c958d577-4aee-4a62-b572-02b6a975865b'
TARGET = {'address': '0xabc', 'class': 'com.nousresearch.hermes', 'mapped': True,
          'pid': 123, 'title': 'AgentPad:' + TOKEN}
OTHER = dict(TARGET, address='0xdef', title='Hermes')


class FocusTests(unittest.TestCase):
    def test_exact_window_not_first_window_of_same_process(self):
        dispatch = Mock()
        self.assertTrue(focus_window(TOKEN, windows=lambda: [OTHER, TARGET],
                                     dispatch=dispatch, active=lambda: TARGET, spotlight=Mock()))
        dispatch.assert_called_once_with('0xabc')

    def test_spotlight_only_after_focus_is_confirmed(self):
        spotlight = Mock()
        self.assertTrue(focus_window(TOKEN, windows=lambda: [OTHER, TARGET], dispatch=Mock(),
                                     active=lambda: TARGET, spotlight=spotlight))
        spotlight.assert_called_once_with()
        spotlight.reset_mock()
        self.assertFalse(focus_window(TOKEN, windows=lambda: [TARGET], dispatch=Mock(),
                                      active=lambda: OTHER, spotlight=spotlight, timeout=0))
        spotlight.assert_not_called()

    def test_failed_spotlight_does_not_undo_the_focus(self):
        for error in (FileNotFoundError(), subprocess.TimeoutExpired('hyprctl', 1)):
            self.assertTrue(focus_window(TOKEN, windows=lambda: [TARGET], dispatch=Mock(),
                                         active=lambda: TARGET, spotlight=Mock(side_effect=error)))

    def test_spotlight_restores_itself_without_agentpad(self):
        self.assertIn('hl.timer', SPOTLIGHT)
        self.assertIn('hl.get_config("decoration.dim_inactive")', SPOTLIGHT)

    def test_missing_or_ambiguous_marker_never_dispatches(self):
        for clients in ([OTHER], [TARGET, TARGET], [dict(TARGET, mapped=False)],
                        [dict(TARGET, address='0xabc;exit')], [dict(TARGET, **{'class':'other'})]):
            dispatch = Mock()
            self.assertFalse(focus_window(TOKEN, windows=lambda: clients, dispatch=dispatch))
            dispatch.assert_not_called()

    def test_unavailable_or_wrong_focus_never_acknowledged(self):
        self.assertFalse(focus_window(TOKEN, windows=Mock(side_effect=FileNotFoundError())))
        self.assertFalse(focus_window(TOKEN, windows=lambda: [TARGET], dispatch=Mock(),
                                      active=lambda: OTHER, timeout=0))
        self.assertFalse(focus_window('invalid', windows=Mock(side_effect=AssertionError())))
