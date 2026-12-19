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
        self.scripted = False
        self.approach = True
        self.approach_prefix = ''
        self.blade = CutterTension.STOCK_BLADE
        self.double_blade = False

    def get_value_by_key(self, key, default):
        return self.variables.get(key, default)

    def cmd_CUT_FILAMENT(self, raw):
        self.calls += 1
        if self.scripted and self.approach:
            self.gcode.run_script_from_command(self.approach_prefix + CutterTension.APPROACH)
        if self.pull:
            self.stepper.do_move(-35, 50, 50)
            self.stepper.dwell(0.5)
            self.stepper.disable_stepper()
        self.events.append('cut')
        if self.scripted:
            self.gcode.run_script_from_command(self.blade)
            if self.double_blade:
                self.gcode.run_script_from_command(self.blade)
            self.gcode.run_script_from_command('G1 Y25 F9000')
        if self.extra_disable:
            self.stepper.disable_stepper()
        if self.fail_cut:
            raise RuntimeError('cut failed')
        return raw


class Gcode:
    def __init__(self, box):
        self.events = box.events
        self.fail_script = None
        box.gcode = self
        original = box.cmd_CUT_FILAMENT
        self.ready_gcode_handlers = {'CUT_FILAMENT': lambda raw: original(raw)}
        self.gcode_handlers = self.ready_gcode_handlers

    def run_script_from_command(self, script):
        self.events.append(('script', script))
        if script == self.fail_script:
            raise RuntimeError('script failed')

    def register_command(self, name, callback, **kwargs):
        self.ready_gcode_handlers[name] = callback


class TestCutterTension(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.stepper = Stepper(self.events)
        self.box = Box(self.stepper, self.events)
        self.gcode = Gcode(self.box)
        self.original = self.gcode.ready_gcode_handlers['CUT_FILAMENT']
        self.move_status = {'absolute_coordinates': True, 'gcode_position': (304, 20, 35, 0),
                            'position': (304, 20, 35, 0)}
        self.tool_status = {'homed_axes': 'xyz', 'axis_minimum': (0, 0, 0),
                            'axis_maximum': (305, 325, 305)}
        self.objects = {'gcode': self.gcode, 'box_extras': self.box,
                        'gcode_move': SimpleNamespace(get_status=lambda now: self.move_status),
                        'toolhead': SimpleNamespace(wait_moves=lambda: self.events.append('wait'),
                                                    get_status=lambda now: self.tool_status)}
        for i in range(4):
            self.objects['box_stepper slot%d' % i] = self.stepper if i == 2 else Stepper([])
        self.printer = SimpleNamespace(lookup_object=self.objects.__getitem__,
                                       register_event_handler=lambda *args: None,
                                       get_reactor=lambda: SimpleNamespace(monotonic=lambda: 0),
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
        self.assertFalse(self.extension.stroke_busy)
        self.assertNotIn('run_script_from_command', vars(self.gcode))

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

    def enable_stroke(self):
        self.ready()
        self.extension.enabled = False
        self.assertTrue(self.extension.stroke_compatible)
        self.assertFalse(self.extension.stroke_enabled)
        self.box.scripted = True
        self.extension.stroke_enabled = True

    def scripts(self):
        return [event[1] for event in self.events
                if isinstance(event, tuple) and event[0] == 'script']

    def test_two_complete_stock_blade_cycles_one_stock_feeder_pull(self):
        self.enable_stroke()
        self.assertEqual(self.run_cut(), 'raw')
        stock_cycle = ('G1 Y4.5 F5000\nG4 P500\nG1 Y8 F9000\n'
                       'G1 Y4.3 F1500\nG4 P500\nG1 Y20 F9000\n')
        self.assertEqual(CutterTension.STOCK_BLADE, stock_cycle)
        expected = stock_cycle * 2
        self.assertEqual(CutterTension.BLADE, expected)
        self.assertEqual(self.scripts(), [CutterTension.APPROACH, expected, 'G1 Y25 F9000'])
        self.assertEqual(self.box.calls, 1)
        self.assertEqual(self.events.count(('move', (-35, 50, 50))), 1)
        self.assertEqual(self.events.count('disable'), 1)
        self.assertNotIn('wait', self.events)
        self.assertIn('cut not verified', self.extension.stroke_last)
        self.assert_restored()

    def test_concatenated_stock_approach_is_preserved(self):
        self.enable_stroke()
        self.box.approach_prefix = 'G1 Y300 F9000\n'
        self.run_cut()
        self.assertEqual(self.scripts(), [self.box.approach_prefix + CutterTension.APPROACH,
                                          CutterTension.BLADE, 'G1 Y25 F9000'])
        self.assertEqual(self.box.calls, 1)
        self.assert_restored()

    def test_approach_requires_line_boundary(self):
        self.enable_stroke()
        self.box.approach_prefix = 'unexpected'
        self.run_cut()
        self.assertIn(CutterTension.STOCK_BLADE, self.scripts())
        self.assertNotIn(CutterTension.BLADE, self.scripts())
        self.assertEqual(self.extension.stroke_reason, 'stock approach block not observed')
        self.assertFalse(self.extension.stroke_enabled)
        self.assert_restored()

    def test_blade_disabled_stock_unchanged(self):
        self.enable_stroke()
        self.extension.stroke_enabled = False
        self.run_cut()
        self.assertEqual(self.scripts(), [CutterTension.APPROACH, CutterTension.STOCK_BLADE,
                                          'G1 Y25 F9000'])
        self.assert_restored()

    def test_blade_geometry_fallback(self):
        for move, tool in [
            ({'absolute_coordinates': False}, {}),
            ({'position': (304.1, 20, 35, 0)}, {}),
            ({'gcode_position': (303, 20, 35, 0)}, {}),
            ({}, {'homed_axes': 'xy'}),
            ({}, {'axis_minimum': (0, 5, 0)}),
        ]:
            with self.subTest(move=move, tool=tool):
                self.setUp()
                self.enable_stroke()
                self.move_status.update(move)
                self.tool_status.update(tool)
                self.run_cut()
                self.assertIn(CutterTension.STOCK_BLADE, self.scripts())
                self.assertNotIn(CutterTension.BLADE, self.scripts())
                self.assertFalse(self.extension.stroke_enabled)
                self.assert_restored()

    def test_blade_missing_approach_and_unmatched_block(self):
        for approach, blade in [(False, CutterTension.STOCK_BLADE),
                                (True, CutterTension.STOCK_BLADE.rstrip())]:
            with self.subTest(approach=approach, blade=blade):
                self.setUp()
                self.enable_stroke()
                self.box.approach = approach
                self.box.blade = blade
                self.run_cut()
                self.assertIn(blade, self.scripts())
                self.assertNotIn(CutterTension.BLADE, self.scripts())
                self.assertFalse(self.extension.stroke_enabled)
                self.assert_restored()

    def test_blade_failure_not_retried_and_hook_restored(self):
        self.enable_stroke()
        self.gcode.fail_script = CutterTension.BLADE
        with self.assertRaisesRegex(RuntimeError, 'script failed'):
            self.run_cut()
        self.assertEqual(self.box.calls, 1)
        self.assertEqual(self.scripts().count(CutterTension.BLADE), 1)
        self.assertNotIn(CutterTension.STOCK_BLADE, self.scripts())
        self.assertFalse(self.extension.stroke_enabled)
        self.assert_restored()

    def test_duplicate_blade_block_refused(self):
        self.enable_stroke()
        self.box.double_blade = True
        with self.assertRaisesRegex(RuntimeError, 'repeated blade block'):
            self.run_cut()
        self.assertEqual(self.scripts().count(CutterTension.BLADE), 1)
        self.assertFalse(self.extension.stroke_enabled)
        self.assert_restored()

    def test_existing_script_hook_retained(self):
        self.enable_stroke()
        original = self.gcode.run_script_from_command
        self.gcode.run_script_from_command = original
        self.run_cut()
        self.assertIs(self.gcode.run_script_from_command, original)
        self.assertFalse(self.extension.stroke_enabled)
        self.assertIn(CutterTension.STOCK_BLADE, self.scripts())

    def test_blade_opt_in_and_tension_mutually_exclusive(self):
        self.ready()
        messages = []
        gcmd = SimpleNamespace(get_int=lambda *args, **kwargs: 1,
                               error=RuntimeError, respond_info=messages.append)
        with self.assertRaisesRegex(RuntimeError, 'disable feeder hold'):
            self.extension.cmd_stroke(gcmd)
        self.extension.enabled = False
        self.extension.cmd_stroke(gcmd)
        self.assertTrue(self.extension.stroke_enabled)
        with self.assertRaisesRegex(RuntimeError, 'Disable blade strokes'):
            self.extension.cmd_status(gcmd)
        self.assertIn('compatible=1 enabled=1', messages[-1])

    def test_blade_hash_mismatch_preserves_stock(self):
        with patch.object(self.extension, 'verify_module', side_effect=ValueError('hash')):
            self.extension.ready()
        self.assertFalse(self.extension.stroke_compatible)
        self.assertFalse(self.extension.stroke_enabled)
        self.assertIs(self.gcode.ready_gcode_handlers['CUT_FILAMENT'], self.original)


if __name__ == '__main__':
    unittest.main()
