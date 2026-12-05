import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from plus4_cutter_tension import CutterTension

DISABLE_DELAY = 0.05


class Stepper:
    def __init__(self, events):
        self.events = events
        self.fail_disable = False

    def do_move(self, *args):
        self.events.append(('move', args))

    def dwell(self, delay):
        self.events.append(('dwell', delay))

    def sync_print_time(self):
        self.events.append('sync')

    def disable_stepper(self):
        self.events.append('disable')
        if self.fail_disable:
            raise RuntimeError('disable failed')


class Box:
    def __init__(self, stepper, events):
        self.stepper = stepper
        self.events = events
        self.tool_change = SimpleNamespace(exclude_tool=False)
        self.variables = {'last_load_slot': 'slot2', 'slot_sync': 'slot2', 'enable_box': 1}
        self.pull = True
        self.fail_cut = False
        self.extra_disable = False
        self.calls = 0

    def get_value_by_key(self, key, default):
        return self.variables.get(key, default)

    def cmd_CUT_FILAMENT(self, raw):
        self.calls += 1
        if self.pull:
            self.stepper.do_move(-35, 50, 50)
            self.stepper.dwell(0.5)
            self.stepper.disable_stepper()
        self.events.append('cut')
        if self.extra_disable:
            self.stepper.disable_stepper()
        if self.fail_cut:
            raise RuntimeError('cut failed')
        return raw


class Gcode:
    def __init__(self, box):
        original = box.cmd_CUT_FILAMENT
        self.ready_gcode_handlers = {'CUT_FILAMENT': lambda raw: original(raw)}
        self.gcode_handlers = self.ready_gcode_handlers

    def register_command(self, name, callback, **kwargs):
        self.ready_gcode_handlers[name] = callback


class TestCutterTension(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.stepper = Stepper(self.events)
        self.box = Box(self.stepper, self.events)
        self.gcode = Gcode(self.box)
        self.original = self.gcode.ready_gcode_handlers['CUT_FILAMENT']
        self.objects = {'gcode': self.gcode, 'box_extras': self.box,
                        'toolhead': SimpleNamespace(wait_moves=lambda: self.events.append('wait'))}
        for i in range(4):
            self.objects['box_stepper slot%d' % i] = self.stepper if i == 2 else Stepper([])
        self.printer = SimpleNamespace(lookup_object=self.objects.__getitem__,
                                       register_event_handler=lambda *args: None,
                                       command_error=RuntimeError,
                                       invoke_shutdown=lambda reason: self.events.append('shutdown'))
        config = SimpleNamespace(get_printer=lambda: self.printer,
                                 getboolean=lambda *args: False)
        self.extension = CutterTension(config)

    def ready(self):
        with patch.object(self.extension, 'verify_module'):
            self.extension.ready()
        self.assertTrue(self.extension.compatible)
        self.extension.enabled = True

    def run_cut(self):
        return self.gcode.ready_gcode_handlers['CUT_FILAMENT']('raw')

    def assert_restored(self):
        self.assertNotIn('do_move', vars(self.stepper))
        self.assertNotIn('disable_stepper', vars(self.stepper))
        self.assertFalse(self.extension.busy)

    def test_console_command_dispatch(self):
        self.ready()
        self.extension.enabled = False
        responses = []
        # QIDI Klipper v0.12 dispatches using this tokenization before
        # parsing the extended command's KEY=VALUE arguments.
        def dispatch(line):
            parts = re.split(r'([A-Z_]+|[A-Z*/])', line.upper())
            command = parts[1] + parts[2].strip()
            params = dict(token.split('=', 1) for token in line.split()[1:])
            gcmd = SimpleNamespace(
                get_int=lambda key, default, **kw: int(params[key]) if key in params else default,
                respond_info=responses.append, error=RuntimeError)
            self.gcode.ready_gcode_handlers[command](gcmd)

        dispatch('PLUS_CUTTER_TENSION')
        self.assertIn('compatible=1 enabled=0', responses[-1])
        dispatch('PLUS_CUTTER_TENSION ENABLE=1')
        self.assertTrue(self.extension.enabled)
        self.assertIn('compatible=1 enabled=1', responses[-1])
        dispatch('PLUS_CUTTER_TENSION ENABLE=0')
        self.assertFalse(self.extension.enabled)
        self.assertEqual(self.events, [])

    def test_hold(self):
        self.ready()
        self.assertEqual(self.run_cut(), 'raw')
        self.assertEqual(self.events, [('move', (-35, 50, 50)), ('dwell', 0.5),
                                      ('dwell', 0.05), 'sync', 'wait', 'cut', 'wait', 'disable'])
        self.assertEqual(self.extension.last, 'held through cutter: slot2')
        self.assert_restored()

    def test_disabled(self):
        self.ready()
        self.extension.enabled = False
        self.run_cut()
        self.assertEqual(self.events[-2:], ['disable', 'cut'])
        self.assert_restored()

    def test_no_pull(self):
        self.ready()
        self.box.pull = False
        self.run_cut()
        self.assertEqual(self.events, ['cut'])
        self.assertEqual(self.extension.last, 'stock (no matching pull/disable)')
        self.assert_restored()

    def test_excluded_slot(self):
        self.ready()
        self.box.tool_change.exclude_tool = True
        self.run_cut()
        self.assertEqual(self.events[-2:], ['disable', 'cut'])
        self.assert_restored()

    def test_stock_error_not_retried(self):
        self.ready()
        self.box.tool_change.exclude_tool = True
        self.box.fail_cut = True
        with self.assertRaisesRegex(RuntimeError, 'cut failed'):
            self.run_cut()
        self.assertEqual(self.box.calls, 1)
        self.assert_restored()

    def test_cut_error_release(self):
        self.ready()
        self.box.fail_cut = True
        with self.assertRaisesRegex(RuntimeError, 'cut failed'):
            self.run_cut()
        self.assertEqual(self.events[-2:], ['cut', 'disable'])
        self.assertFalse(self.extension.enabled)
        self.assert_restored()

    def test_release_failure_shutdown(self):
        self.ready()
        self.stepper.fail_disable = True
        with self.assertRaisesRegex(RuntimeError, 'disable failed'):
            self.run_cut()
        self.assertEqual(self.events[-2:], ['disable', 'shutdown'])
        self.assertFalse(self.extension.enabled)
        self.assert_restored()

    def test_extra_disable_not_suppressed(self):
        self.ready()
        self.box.extra_disable = True
        self.run_cut()
        self.assertEqual(self.events[-2:], ['cut', 'disable'])
        self.assertFalse(self.extension.enabled)
        self.assert_restored()

    def test_hash_mismatch_keeps_stock(self):
        with patch.object(self.extension, 'verify_module', side_effect=ValueError('hash')):
            self.extension.ready()
        self.assertFalse(self.extension.compatible)
        self.assertIs(self.gcode.ready_gcode_handlers['CUT_FILAMENT'], self.original)

    def test_unexpected_handler_keeps_stock(self):
        fake = lambda raw: None
        self.gcode.ready_gcode_handlers['CUT_FILAMENT'] = fake
        with patch.object(self.extension, 'verify_module'):
            self.extension.ready()
        self.assertFalse(self.extension.compatible)
        self.assertIs(self.gcode.ready_gcode_handlers['CUT_FILAMENT'], fake)


if __name__ == '__main__':
    unittest.main()
