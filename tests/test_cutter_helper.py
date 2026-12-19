import contextlib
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
        if names == ('plus4_cutter_tension',):
            return {'plus4_cutter_tension': {
                'busy': self.busy, 'stroke_busy': self.busy, 'enabled': self.feeder,
                'stroke_compatible': True,
                'stroke_enabled': self.active.get('repeat_blade') == 'true' if self.active else False,
                'stroke_last': 'not run'}}
        if names == ('extruder', 'heater_bed'):
            return {name: {'target': self.heat} for name in names}
        return {'print_stats': {'state': self.print_state}, 'virtual_sdcard': {'is_active': False},
                'pause_resume': {'is_paused': False}, 'heaters': {'available_heaters': ['extruder', 'heater_bed']},
                'box_extras': {'box_button_state': 0},
                'save_variables': {'variables': {'is_tool_change': 0, 'retry_step': self.retry}},
                'configfile': {'config': {'plus4_cutter_tension': self.active} if self.active is not None else {}}}

    def restart(self, args, check):
        self.assertEqual(args, ['systemctl', 'restart', 'klipper.service'])
        self.assertTrue(check)
        self.pid += 1
        self.restarts += 1
        data = self.config.read_bytes()
        self.active = ({'enable': 'false', 'repeat_blade': 'true'}
                       if b'[plus4_cutter_tension]' in data else None)

    def change(self, install):
        with contextlib.redirect_stdout(io.StringIO()):
            self.ns['change'](install, ROOT, self.root / 'backup')

    def test_source_hash_and_round_trip(self):
        self.assertEqual(hashlib.sha256(self.source).hexdigest(), self.ns['SOURCE_HASH'])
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
