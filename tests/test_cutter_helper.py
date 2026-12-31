import base64
import contextlib
import gzip
import json
import re
import hashlib
import io
from pathlib import Path
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHELL = (ROOT / 'plus4-optional-tuning.sh').read_text()
MANAGER = SHELL.split("<<'PLUS4_CUTTER_PY'\n", 1)[1].split('\nPLUS4_CUTTER_PY\n', 1)[0]


class CutterHelper(unittest.TestCase):
    def setUp(self):
        self.ns = {'__name__': 'helper_fixture'}
        exec(compile(MANAGER, 'cutter-manager', 'exec'), self.ns)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / 'printer.cfg'
        self.original = (b'# User calibration\n[printer]\nkinematics: corexy\n'
                         b'#*# <---------------------- SAVE_CONFIG ---------------------->\n'
                         b'#*# preserved calibration\n')
        self.config.write_bytes(self.original)
        self.macro = self.root / "gcode_macro.cfg"
        self.recut_runtime = None
        self.recovered = False
        self.extra = self.root / 'klipper' / 'klippy' / 'extras'
        self.extra.mkdir(parents=True)
        self.target = self.extra / self.ns['SOURCE_FILE']
        for name in self.ns['FIRMWARE_HASHES']:
            (self.extra / name).write_bytes(name.encode())
        self.ns['FIRMWARE_HASHES'] = {name: hashlib.sha256((self.extra / name).read_bytes()).hexdigest()
                                     for name in self.ns['FIRMWARE_HASHES']}
        self.info = {'state': 'ready', 'config_file': str(self.config),
                     'klipper_path': str(self.root / 'klipper')}
        self.active = None
        self.queued = []
        self.pid = 100
        self.restarts = 0
        self.busy = False
        self.feeder = False
        self.heat = 0
        self.print_state = 'standby'
        self.retry = None
        self.source = (ROOT / 'Fluidd' / 'klipper-extras' / self.ns['SOURCE_FILE']).read_bytes()
        self.ns['api'] = self.api
        self.ns['query'] = self.query
        self.ns['time'] = types.SimpleNamespace(sleep=lambda seconds: None)
        self.ns['unit_pid'] = lambda: self.pid
        self.ns['subprocess'] = types.SimpleNamespace(run=self.restart)

    def api(self, path):
        if path == '/printer/info':
            return self.info
        if path == '/server/job_queue/status':
            return {'queued_jobs': self.queued}
        if path == '/printer/objects/list':
            return {'objects': ['plus4_cutter_tension'] if self.active is not None else []}
        raise AssertionError(path)

    def query(self, *names):
        if names == ('gcode_macro PRINT_END',):
            return {'gcode_macro PRINT_END': {'end_unload_retry': self.recut_runtime} if self.recut_runtime is not None else {}}
        if names == ('hall_filament_width_sensor',):
            return {'hall_filament_width_sensor': {'Diameter': .05}}
        if names == ('plus4_cutter_tension',):
            return {'plus4_cutter_tension': {
                'busy': self.busy, 'stroke_busy': self.busy, 'enabled': self.feeder, 'compatible': True,
                'stroke_compatible': True, 'retry_busy': False,
                'retry_compatible': self.target.exists() and self.target.read_bytes() == self.source,
                'stroke_enabled': self.active.get('repeat_blade') == 'true' if self.active else False,
                'stroke_last': 'not run'}}
        if names == ('extruder', 'heater_bed'):
            return {name: {'target': self.heat} for name in names}
        sv = {'is_tool_change': 0, 'retry_step': self.retry}
        hub = {'box_button_state': 0}
        if self.recovered:
            sv.update(box_count=1, enable_box=1, last_load_slot='slot-1', slot_sync='slot-1',
                      load_retry_num=1000, **{f'slot{i}': 1 for i in range(4)})
            hub.update(b_endstop_state=1, e_endstop_state=0)
        return {'print_stats': {'state': self.print_state}, 'virtual_sdcard': {'is_active': False},
                'pause_resume': {'is_paused': False}, 'heaters': {'available_heaters': ['extruder', 'heater_bed']},
                'box_extras': hub,
                'save_variables': {'variables': sv},
                'configfile': {'config': {'plus4_cutter_tension': self.active} if self.active is not None else {}}}

    def restart(self, args, check):
        self.assertEqual(args, ['systemctl', 'restart', 'klipper.service'])
        self.assertTrue(check)
        self.pid += 1
        self.restarts += 1
        data = self.config.read_bytes()
        self.active = ({'enable': 'false', 'repeat_blade': 'true' if b'repeat_blade: true' in data else 'false'}
                       if b'[plus4_cutter_tension]' in data else None)
        if self.macro.exists():
            m = re.search(rb'^variable_end_unload_retry: ([01])$', self.macro.read_bytes(), re.M)
            self.recut_runtime = int(m[1]) if m else None

    def change(self, install):
        with contextlib.redirect_stdout(io.StringIO()):
            self.ns['change'](install, ROOT, self.root / 'backup')

    def test_source_hash_and_round_trip(self):
        self.assertEqual(hashlib.sha256(self.source).hexdigest(), self.ns['SOURCE_HASH'])
        self.assertEqual(gzip.decompress(base64.b64decode(self.ns['CUTTER_SOURCE'])), self.source)
        # Existing unified retry installations must remain eligible to upgrade.
        self.assertIn('b19d3bc4af0bf8e93e37bc618da2bedeaacbbf4b68edf4b5d3ef8b263cfc26a3',
                      self.ns['KNOWN_HASHES'])
        self.change(True)
        self.assertEqual(self.target.read_bytes(), self.source)
        self.assertIn(b'repeat_blade: true', self.config.read_bytes())
        self.assertIn(b'#*# preserved calibration', self.config.read_bytes())
        self.assertLess(self.config.read_bytes().index(b'[plus4_cutter_tension]'),
                        self.config.read_bytes().index(b'#*# <'))
        self.change(False)
        self.assertFalse(self.target.exists())
        self.assertNotIn(b'[plus4_cutter_tension]', self.config.read_bytes())
        self.assertIn(b'[printer]\nkinematics: corexy', self.config.read_bytes())
        self.assertIn(b'#*# preserved calibration', self.config.read_bytes())
        self.assertEqual(self.restarts, 2)
        self.assertEqual(len(list((self.root / 'backup' / 'double-cut').glob('change-*'))), 2)

    def test_guard_refusals_preserve_files(self):
        for name, value in [('queued', [{}]), ('heat', 50), ('print_state', 'printing'), ('retry', 'QDE_004_009_2')]:
            with self.subTest(name=name):
                previous = getattr(self, name)
                setattr(self, name, value)
                with self.assertRaises(RuntimeError):
                    self.change(True)
                setattr(self, name, previous)
                self.assertEqual(self.config.read_bytes(), self.original)
                self.assertFalse(self.target.exists())
        self.assertEqual(self.restarts, 0)

    def test_unknown_extension_and_included_config_refused(self):
        self.target.write_bytes(b'unknown')
        with self.assertRaisesRegex(RuntimeError, 'Unrecognized'):
            self.change(True)
        self.assertEqual(self.target.read_bytes(), b'unknown')
        self.target.unlink()
        self.active = {'enable': 'false'}
        with self.assertRaisesRegex(RuntimeError, 'included or inconsistent'):
            self.change(True)
        self.assertEqual(self.restarts, 0)
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_uninstall_refuses_active_feeder_hold(self):
        self.change(True)
        self.feeder = True
        old = self.config.read_bytes()
        with self.assertRaisesRegex(RuntimeError, 'feeder hold'):
            self.change(False)
        self.assertEqual(self.config.read_bytes(), old)
        self.assertTrue(self.target.exists())

    def test_firmware_mismatch_refused(self):
        (self.extra / 'box_extras.so').write_bytes(b'unsupported')
        with self.assertRaisesRegex(RuntimeError, 'Unsupported firmware'):
            self.change(True)
        self.assertEqual(self.config.read_bytes(), self.original)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.restarts, 0)

    def test_config_write_failure_restores_extension_before_restart(self):
        original_write = self.ns['atomic_write']
        def fail_config(path, data, metadata):
            if path == self.config:
                raise OSError('simulated failed config write')
            original_write(path, data, metadata)
        self.ns['atomic_write'] = fail_config
        with self.assertRaisesRegex(OSError, 'simulated'):
            self.change(True)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.config.read_bytes(), self.original)
        self.assertEqual(self.restarts, 0)

    def test_status_observes_not_mutates(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.ns['status_report']()
        self.assertIn('not installed', out.getvalue())
        self.change(True)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.ns['status_report']()
        self.assertIn('Runtime enabled: True', out.getvalue())
        self.assertEqual(self.restarts, 1)

    def recut_fixture(self, old=False):
        self.config.write_bytes(b'[include gcode_macro.cfg]\n' + self.original)
        text=(ROOT/'Fluidd/gcode_macro.cfg').read_text()
        versions=json.loads(gzip.decompress(base64.b64decode(self.ns['RECUT_REGIONS'])))
        if old:
            for new, before in zip(versions[-1], versions[0]):
                self.assertEqual(text.count(new), 1)
                text=text.replace(new,before,1)
            self.recut_runtime=None
        else:
            self.recut_runtime=1
        # User calibration outside the managed sections must remain intact.
        text=text.replace('(-0.15 + printer.gcode_move.homing_origin.z)',
                          '(-0.07 + printer.gcode_move.homing_origin.z)')
        self.macro.write_text(text)

    def recut_change(self, enable):
        with contextlib.redirect_stdout(io.StringIO()):
            self.ns['recut_change'](enable, ROOT, self.root/'backup')

    def test_recut_installs_prerequisite_without_double_cut(self):
        self.recut_fixture(old=True)
        self.recut_change(True)
        text=self.macro.read_text()
        self.assertIn('variable_end_unload_retry: 1',text)
        self.assertIn('[gcode_macro _PLUS_END_RECUT]',text)
        self.assertIn('(-0.07 + printer.gcode_move.homing_origin.z)',text)
        self.assertEqual(self.target.read_bytes(),self.source)
        self.assertIn(b'enable: false',self.config.read_bytes())
        self.assertIn(b'repeat_blade: false',self.config.read_bytes())
        self.assertEqual(self.recut_runtime,1)
        before=(self.config.read_bytes(),self.target.read_bytes())
        self.recut_change(False)
        self.assertEqual(before,(self.config.read_bytes(),self.target.read_bytes()))
        self.assertEqual(self.recut_runtime,0)
        self.assertEqual(self.restarts,2)
        self.recut_change(False)
        self.assertEqual(self.restarts,2)

    def test_recut_preserves_double_cut_and_recovered_marker(self):
        self.recut_fixture()
        self.change(True)
        self.retry='QDE_004_009_2'
        self.recovered=True
        before=(self.config.read_bytes(),self.target.read_bytes())
        self.recut_change(False)
        self.recut_change(True)
        self.assertEqual(self.recut_runtime,1)
        self.assertEqual(before,(self.config.read_bytes(),self.target.read_bytes()))
        self.assertEqual(self.retry,'QDE_004_009_2')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.ns['recut_status']()
        self.assertIn('startup: enabled',out.getvalue())

    def test_double_cut_uninstall_retains_enabled_recut(self):
        self.recut_fixture()
        self.change(True)
        before = self.macro.read_bytes()
        self.change(False)
        self.assertEqual(self.macro.read_bytes(), before)
        self.assertEqual(self.target.read_bytes(), self.source)
        self.assertEqual(self.recut_runtime, 1)
        self.assertEqual(self.active['repeat_blade'], 'false')
        self.recut_change(False)
        self.change(False)
        self.assertFalse(self.target.exists())

    def test_recut_refuses_changed_macro_or_active_print(self):
        self.recut_fixture(old=True)
        before=self.macro.read_bytes()
        self.macro.write_bytes(before.replace(b'variable_postprint_chamber_exhaust: 0',
                                             b'variable_postprint_chamber_exhaust: 1',1))
        with self.assertRaisesRegex(RuntimeError,'Unrecognized'):
            self.recut_change(True)
        self.assertFalse(self.target.exists())
        self.macro.write_bytes(before)
        self.print_state='printing'
        with self.assertRaisesRegex(RuntimeError,'not idle'):
            self.recut_change(True)
        self.assertEqual(self.macro.read_bytes(),before)
        self.assertEqual(self.restarts,0)

    def test_recut_matches_previous_installed_revision(self):
        self.recut_fixture()
        versions=json.loads(gzip.decompress(base64.b64decode(self.ns['RECUT_REGIONS'])))
        text=self.macro.read_text()
        for new, prior in zip(versions[-1],versions[1]):
            text=text.replace(new,prior,1)
        data=text.encode()
        self.assertEqual(self.ns['recut_macro_for'](data,True), self.macro.read_bytes())
        self.assertEqual(self.ns['recut_macro_for'](data,False),
                         data.replace(b'variable_end_unload_retry: 1',b'variable_end_unload_retry: 0',1))

    def test_upgrade_current_installed_recut_preserves_configuration(self):
        self.recut_fixture()
        newest = self.macro.read_bytes()
        versions=json.loads(gzip.decompress(base64.b64decode(self.ns['RECUT_REGIONS'])))
        old_macro = self.macro.read_text()
        for new, prior in zip(versions[-1],versions[-2]):
            old_macro=old_macro.replace(new,prior,1)
        self.macro.write_text(old_macro)
        # A prior hash is supported only when its exact bytes match.
        older=b'fixture for recognized prior extension'
        self.ns['KNOWN_HASHES'].add(hashlib.sha256(older).hexdigest())
        self.target.write_bytes(older)
        self.config.write_bytes(self.config.read_bytes().replace(b'#*# <',b'[plus4_cutter_tension]\nenable: false\nrepeat_blade: true\n\n#*# <'))
        self.active={'enable':'false','repeat_blade':'true'}
        before=self.config.read_bytes()
        self.recut_change(True)
        self.assertEqual(self.config.read_bytes(),before)
        self.assertEqual(self.target.read_bytes(),self.source)
        self.assertEqual(self.macro.read_bytes(),newest)
        self.assertEqual(self.restarts,1)

    def test_standalone_source_is_self_contained(self):
        self.assertEqual(self.ns['read_source'](self.root),self.source)

    def test_known_config_preserves_comments_refuses_unknown_options(self):
        original = b'[plus4_cutter_tension]\n# keep this\nenable: false\nrepeat_blade: false\n\n[printer]\n'
        result = self.ns['config_for'](original, {'enable':'false','repeat_blade':'false'}, True)
        self.assertIn(b'# keep this', result)
        self.assertIn(b'[printer]', result)
        self.assertIn(b'repeat_blade: true', result)
        with self.assertRaisesRegex(RuntimeError, 'Unknown'):
            self.ns['config_for'](original, {'enable':'false','unexpected':'x'}, False)


if __name__ == '__main__':
    unittest.main()
