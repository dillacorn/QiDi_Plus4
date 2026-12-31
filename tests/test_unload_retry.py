"""Offline sequence simulation using the pinned native call ordering.

The simulated firmware saves the exact failure marker and slot state, calls
PAUSE, then disables the feeder. It is not a physical firmware emulator.
"""
import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from plus4_cutter_tension import CutterTension

DISABLE_DELAY = .05


class Command:
    def __init__(self, params=None, line=None):
        self.params = params or {}
        self.line = line or 'CUT_FILAMENT' + (' T='+str(self.params['T']) if 'T' in self.params else '')

    def get_commandline(self):
        return self.line

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, **_):
        return int(self.params.get(name, default))

    def get_float(self, name, default=None):
        return float(self.params.get(name, default))

    error = staticmethod(RuntimeError)


class Stepper:
    def __init__(self, rig, slot):
        self.rig, self.slot = rig, slot

    def do_move(self, *args):
        pass

    def disable_stepper(self):
        self.rig.events.append(('disable', self.slot))

    def dwell(self, delay):
        pass

    def sync_print_time(self):
        pass

    def get_status(self, now):
        return dict(runout_button=0)

    def cmd_EXTRUDER_UNLOAD(self, gcmd):
        r = self.rig
        self.assert_slot(gcmd)
        outcome = r.outcomes.pop(0)
        r.events.append(('unload', self.slot, outcome))
        if outcome == 'exception':
            raise RuntimeError('native unload exception')
        if outcome == 'nested_cut_failure':
            # The firmware may run a stock cut while its unload is active.
            r.gcode.run_script_from_command('CUT_FILAMENT\nMOVE_TO_TRASH\nM400')
            outcome = 'failure'
        if outcome in ('success','success_stale','success_stale_zero','success_other_marker'):
            r.sv.update({self.slot: 1, 'slot_sync': 'slot-1'})
            if outcome == 'success':
                r.sv.update(retry_step=None, load_retry_num=0)
            elif outcome == 'success_stale_zero':
                r.sv['load_retry_num']=0
            elif outcome == 'success_other_marker':
                r.sv['retry_step']='QDE_004_009_0'
            r.hub.update(b_endstop_state=1, e_endstop_state=0)
            r.hall['Diameter'] = .05
        else:
            r.sv.update({self.slot: -2, 'slot_sync': 'slot-1',
                         'retry_step': 'QDE_004_009_'+self.slot[4:],
                         'load_retry_num': r.sv['load_retry_num']+1000})
            if outcome == 'unknown':
                r.sv['retry_step']='QDE_004_008_'+self.slot[4:]
            if outcome == 'sensor_disagreement':
                r.hub['e_endstop_state'] = 0
            if outcome in ('partial_failure', 'partial_no_pause'):
                r.hub['e_endstop_state'] = 0
                r.hall['Diameter'] = .1
            if outcome == 'wrong_slot':
                r.sv['retry_step'] = 'QDE_004_009_0'
            if outcome == 'unsafe_park':
                r.set_position(95, 310)
            if outcome not in ('no_pause', 'partial_no_pause'):
                r.gcode.run_script_from_command('PAUSE')
            if outcome == 'second_pause':
                r.gcode.run_script_from_command('PAUSE')
            if outcome == 'cancel_after_failure':
                r.gcode.abort_epoch += 1
        # This occurs after the native failure requests its pause.
        self.disable_stepper()

    def assert_slot(self, gcmd):
        if gcmd.get('SLOT') != self.slot:
            raise AssertionError('native command slot lost')


class Box:
    def __init__(self, rig):
        self.rig = rig
        self.tool_change = SimpleNamespace(exclude_tool=False)

    def get_status(self, now):
        return self.rig.hub

    def get_value_by_key(self, key, default):
        return self.rig.sv.get(key, default)

    def cmd_CUT_FILAMENT(self, gcmd):
        r = self.rig
        r.events.append(('cut', gcmd.get('T')))
        r.gcode.run_script_from_command(CutterTension.APPROACH)
        r.gcode.run_script_from_command(CutterTension.STOCK_BLADE)


class Gcode:
    def __init__(self, rig):
        self.rig = rig
        self.abort_epoch = 0
        self.ready_gcode_handlers = {}
        self.gcode_handlers = self.ready_gcode_handlers
        self.mux_commands = {}
        self.register_command('CUT_FILAMENT',rig.box.cmd_CUT_FILAMENT)
        for k,s in rig.steppers.items():
            self.register_mux_command('EXTRUDER_UNLOAD','SLOT',k,s.cmd_EXTRUDER_UNLOAD)

    def register_mux_command(self,cmd,key,value,func):
        if cmd not in self.mux_commands:
            handler = lambda gcmd: self._cmd_mux(cmd,gcmd)
            self.register_command(cmd,handler)
            self.mux_commands[cmd]=(key,{})
        self.mux_commands[cmd][1][value]=func

    def _cmd_mux(self,command,gcmd):
        key,values=self.mux_commands[command]
        return values[gcmd.get(key)](gcmd)

    def cmd_mux(self,gcmd):
        return self.ready_gcode_handlers['EXTRUDER_UNLOAD'](gcmd)

    def _get_extended_params(self,gcmd):
        # Match the QIDI parser boundary: the raw command has '=2', the
        # registered extended handler sees '2'.
        if gcmd.get_commandline().startswith('CUT_FILAMENT T='):
            gcmd.params['T']=int(gcmd.get_commandline().split('=')[1])
        return gcmd

    def register_command(self, name, callback, **_):
        origfunc=callback
        self.ready_gcode_handlers[name]=lambda params:origfunc(self._get_extended_params(params))

    def create_gcode_command(self, name, line, params):
        return Command(params)

    def run_script_from_command(self, script):
        r = self.rig
        r.events.append(('script', script))
        for line in script.splitlines():
            if line == 'PAUSE':
                r.pause['is_paused'] = True
                r.events.append('stock pause')
            elif line.startswith('CUT_FILAMENT'):
                t = re.search(r'T=(\d+)', line)
                self.ready_gcode_handlers['CUT_FILAMENT'](Command({'T': int(t[1])} if t else {}))
            elif line.startswith('MOVE_TO_TRASH'):
                r.set_position(95,324)
                if line == 'MOVE_TO_TRASH SKIP_Z35=1' and r.post_recut is not None:
                    r.post_recut(r)
            elif line.startswith('SAVE_VARIABLE '):
                import ast
                parts=dict(x.split('=',1) for x in line.split()[1:])
                value=ast.literal_eval(parts['VALUE'])
                if parts['VARIABLE']=='last_load_slot':
                    value=ast.literal_eval(value)
                r.sv[parts['VARIABLE']]=value
                r.events.append(('save',parts['VARIABLE'],value))
            elif line.startswith('G1 '):
                x = re.search(r'\bX(-?\d+(?:\.\d+)?)',line)
                y = re.search(r'\bY(-?\d+(?:\.\d+)?)',line)
                if x or y:
                    r.set_position(float(x[1]) if x else r.move['position'][0],
                                   float(y[1]) if y else r.move['position'][1])


class Rig:
    def __init__(self, mode='tool', outcomes=('failure','success'), slot=2, flag=1):
        self.events, self.outcomes = [], list(outcomes)
        self.post_recut = None
        self.mode, self.slot = mode, 'slot%d' % slot
        self.tool, self.now = slot, 10
        self.sv = dict(box_count=1, enable_box=1, is_tool_change=int(mode=='tool'),
                       last_load_slot=self.slot, slot_sync=self.slot, retry_step=None, load_retry_num=0)
        self.sv.update({f'slot{i}': (2 if i == slot else 1) for i in range(4)})
        self.sv.update({f'value_t{i}': f'slot{i}' for i in range(4)})
        self.hub=dict(box_button_state=0, b_endstop_state=0, e_endstop_state=1)
        self.hall=dict(Diameter=1.75)
        self.print=dict(filename='model.gcode', state='printing',
                        info=dict(total_layer=100,current_layer=50 if mode=='tool' else 100))
        self.sd=dict(is_active=True)
        self.pause=dict(is_paused=False)
        self.end=dict(filament_source='AMS_MANAGED',end_unload_retry=flag)
        self.extruder=dict(can_extrude=True)
        self.head=dict(homed_axes='xyz', axis_minimum=(-1.5,-2,-1,0), axis_maximum=(307,325,285,0))
        z=8 if mode=='tool' else 50
        self.move=dict(absolute_coordinates=True, position=(90,290,z,0),gcode_position=(90,290,z,0))
        self.box=Box(self)
        self.steppers={f'slot{i}':Stepper(self,f'slot{i}') for i in range(4)}
        self.gcode=Gcode(self)
        objs={'gcode':self.gcode, 'box_extras':self.box,
              'toolhead':SimpleNamespace(get_status=lambda now:self.head, wait_moves=lambda:self.events.append('wait')),
              **{'box_stepper '+k:v for k,v in self.steppers.items()}}
        status={'gcode_move':self.move, 'save_variables':{'variables':self.sv},
                'hall_filament_width_sensor':self.hall, 'print_stats':self.print,
                'virtual_sdcard':self.sd, 'pause_resume':self.pause, 'extruder':self.extruder,
                'gcode_macro PRINT_END':self.end,
                'configfile':{'config':{'virtual_sdcard':{'on_error_gcode':'_QIDI_FAIL_CLOSED'}}}}
        objs.update({k:SimpleNamespace(get_status=lambda now,v=v:v) for k,v in status.items()})
        printer=SimpleNamespace(lookup_object=objs.__getitem__,register_event_handler=lambda *a:None,
                                get_reactor=lambda:SimpleNamespace(monotonic=lambda:self.now),
                                command_error=RuntimeError,invoke_shutdown=lambda reason:self.events.append('shutdown'))
        self.ext=CutterTension(SimpleNamespace(get_printer=lambda:printer,getboolean=lambda *a:False))

    def ready(self):
        with patch.object(self.ext,'verify_module'):
            self.ext.ready()

    def set_position(self,x,y):
        z=self.move['position'][2]
        self.move.update(position=(x,y,z,0),gcode_position=(x,y,z,0))

    def initial_cut(self):
        self.gcode.ready_gcode_handlers['CUT_FILAMENT'](Command({'T':'='+str(self.tool)}, 'CUT_FILAMENT T='+str(self.tool)))
        self.set_position(95,324)

    def unload(self):
        if self.mode=='end':
            self.set_position(95,324)
            self.ext.cmd_end_unload(Command({'SLOT':self.slot,'TOOL':self.tool,'MAX_LAYER_Z':40}))
        else:
            self.gcode.cmd_mux(Command({'SLOT':self.slot}))

    def count(self, event):
        return sum(isinstance(e,tuple) and e[0]==event for e in self.events)


class UnloadRetry(unittest.TestCase):
    def rig(self, *args, **kw):
        rig=Rig(*args,**kw); rig.ready()
        self.assertTrue(rig.ext.retry_compatible,rig.ext.retry_reason)
        return rig

    def clean(self,r):
        self.assertFalse(r.ext.retry_busy)
        self.assertNotIn('run_script_from_command',vars(r.gcode))

    @staticmethod
    def partial_recut(r):
        # Captured December 31 end failure: same slot=-2, marker/counter
        # retained, B=0 E=0. Hall .1 is the corroborating simulated reading;
        # the actual after-error Hall sample may have been cleared.
        r.hub.update(b_endstop_state=0, e_endstop_state=0)
        r.hall['Diameter'] = .1

    def assert_final_macro_retreat(self, r):
        # Pass the exact returned Python state through the shipped Jinja
        # finish macro, not a stand-in retreat implementation.
        from test_filament_lifecycle import fixture, render
        p = fixture(1, r.tool, r.end['filament_source'])
        p['save_variables']['variables'].update(r.sv)
        p['box_extras'].update(r.hub)
        p['hall_filament_width_sensor'].update(r.hall)
        p['print_stats'].update(r.print)
        p['virtual_sdcard'].update(r.sd)
        p['pause_resume'].update(r.pause)
        for key in ('position', 'gcode_position'):
            p['gcode_move'][key] = dict(zip('xyz', r.move[key][:3]))
        p['toolhead']['homed_axes'] = r.head['homed_axes']
        p['gcode_macro PRINT_END'].update(r.end)
        out = render('_PLUS_END_UNLOAD_CHECK', p, SOURCE=r.end['filament_source'],
                     SLOT=r.slot, TOOL=r.tool, MAX_LAYER_Z=40, ATTEMPT=1)
        self.assertIn('TURN_OFF_HEATERS', out)
        self.assertIn('DISABLE_BOX_HEATER', out)
        self.assertIn('G1 Y290 F12000', out)
        self.assertIn('G1 X90 Y290 F12000', out)
        self.assertLess(out.index('G1 Y290'), out.index('G1 X90'))
        self.assertIn('Box unload failed', out)
        self.assertNotIn('Box reports', out)
        self.assertNotIn('CUT_FILAMENT', out)
        self.assertNotIn('EXTRUDER_UNLOAD', out)
        self.assertNotIn('_PLUS_END_RECUT', out)
        self.assertNotIn('SAVE_VARIABLE', out)

    def test_owned_end_recut_partial_path_runs_one_native_unload(self):
        for source in ('AMS_MANAGED', 'AMS_DIRECT'):
            for slot in range(4):
                with self.subTest(source=source, slot=slot):
                    r = self.rig('end', ('failure', 'success_stale'), slot=slot)
                    r.end['filament_source'] = source
                    r.post_recut = self.partial_recut
                    r.unload()
                    self.assertEqual(r.count('unload'), 2)
                    self.assertEqual(r.count('cut'), 1)
                    self.assertIsNone(r.sv['retry_step'])
                    self.assertIn('retry verified unloaded', r.ext.retry_last)
                    self.assertNotIn('stock pause', r.events)
                    self.clean(r)

    def test_partial_second_end_failure_returns_to_verified_retreat(self):
        for outcome in ('partial_failure', 'partial_no_pause'):
            with self.subTest(outcome=outcome):
                r = self.rig('end', ('failure', outcome), slot=3)
                r.post_recut = self.partial_recut
                r.unload()
                self.assertEqual(r.count('cut'), 1)
                self.assertEqual(r.count('unload'), 2)
                self.assertEqual(r.count('save'), 0)
                self.assertEqual(r.sv['retry_step'], 'QDE_004_009_3')
                self.assertEqual(r.sv['load_retry_num'], 2000)
                self.assertFalse(r.pause['is_paused'])
                self.assert_final_macro_retreat(r)
                self.clean(r)

    def test_ambiguous_post_recut_same_slot_returns_without_another_unload(self):
        # E clears but the pre-error Hall reading is missing or disagrees.
        for diameter in (-1, 1.75):
            with self.subTest(diameter=diameter):
                r = self.rig('end', ('failure',), slot=3)
                def changed(r):
                    self.partial_recut(r)
                    r.hall['Diameter'] = diameter
                r.post_recut = changed
                r.unload()
                self.assertEqual(r.count('cut'), 1)
                self.assertEqual(r.count('unload'), 1)
                self.assertEqual(r.count('save'), 0)
                self.assertEqual(r.sv['load_retry_num'], 1000)
                self.assert_final_macro_retreat(r)
                self.clean(r)

    def test_partial_initial_failure_and_midprint_recut_remain_blocked(self):
        r = self.rig('end', ('partial_failure',))
        r.unload()
        self.assertEqual(r.count('unload'), 1)
        self.assertEqual(r.count('cut'), 0)
        self.assertTrue(r.pause['is_paused'])
        self.clean(r)
        r = self.rig('tool', ('failure',))
        r.post_recut = self.partial_recut
        r.initial_cut()
        with self.assertRaisesRegex(RuntimeError, 'Post-recut filament state ambiguous'):
            r.unload()
        self.assertEqual(r.count('unload'), 1)
        self.assertEqual(r.count('cut'), 2)
        self.assertEqual(r.count('save'), 0)
        self.clean(r)

    def test_partial_recut_refuses_changed_context_and_unknown_fault(self):
        changes = [lambda r: r.sv.update(retry_step='QDE_004_009_0'),
                   lambda r: r.sv.update(load_retry_num=2000),
                   lambda r: r.sv.update(slot0=2),
                   lambda r: r.hub.update(box_button_state=1),
                   lambda r: r.head.update(homed_axes='xy'),
                   lambda r: r.set_position(95, 310),
                   lambda r: setattr(r.gcode, 'abort_epoch', 1),
                   lambda r: r.print.update(state='error'),
                   lambda r: r.print['info'].update(current_layer=99),
                   lambda r: r.end.update(filament_source='EXTERNAL')]
        for i, mutate in enumerate(changes):
            with self.subTest(case=i):
                r = self.rig('end', ('failure',), slot=3)
                def changed(r):
                    self.partial_recut(r)
                    mutate(r)
                r.post_recut = changed
                with self.assertRaisesRegex(RuntimeError, 'Post-recut'):
                    r.unload()
                self.assertEqual(r.count('unload'), 1)
                self.assertEqual(r.count('cut'), 1)
                self.assertEqual(r.count('save'), 0)
                self.clean(r)

    def test_second_end_exception_does_not_request_retreat(self):
        r = self.rig('end', ('failure', 'exception'), slot=3)
        r.post_recut = self.partial_recut
        with self.assertRaisesRegex(RuntimeError, 'native unload exception'):
            r.unload()
        self.assertEqual(r.count('unload'), 2)
        self.assertEqual(r.count('cut'), 1)
        self.assertNotIn('retreat requested', r.ext.retry_last)
        self.clean(r)

    def test_all_slots_midprint_and_end_recover_once(self):
        for mode in ('tool','end'):
            for slot in range(4):
                with self.subTest(mode=mode,slot=slot):
                    r=self.rig(mode,slot=slot)
                    if mode=='tool': r.initial_cut()
                    r.unload()
                    self.assertEqual(r.count('unload'),2)
                    self.assertEqual(r.count('cut'),2 if mode=='tool' else 1)
                    self.assertNotIn('stock pause',r.events)
                    native_done=r.events.index(('disable',r.slot))
                    recut=r.events.index(('cut',r.tool),native_done)
                    self.assertLess(native_done,recut)
                    self.assertIn('retry verified unloaded',r.ext.retry_last)
                    self.assertIsNone(r.sv['retry_step'])
                    self.clean(r)

    def test_first_success_does_not_retry(self):
        for mode in ('tool','end'):
            r=self.rig(mode,('success',))
            if mode=='tool':r.initial_cut()
            r.unload()
            self.assertEqual(r.count('unload'),1)
            self.assertEqual(r.count('cut'),1 if mode=='tool' else 0)
            self.clean(r)

    def test_second_failure_preserves_stock_midprint_pause(self):
        r=self.rig('tool',('failure','failure'))
        r.initial_cut();r.unload()
        self.assertEqual(r.count('unload'),2)
        self.assertEqual(r.count('cut'),2)
        self.assertEqual(r.events.count('stock pause'),1)
        self.assertTrue(r.pause['is_paused'])
        self.assertEqual(r.sv['retry_step'],'QDE_004_009_2')
        self.clean(r)

    def test_second_end_failure_leaves_verified_park_for_macro_retreat(self):
        r=self.rig('end',('failure','failure'));r.unload()
        self.assertEqual(r.count('unload'),2)
        self.assertEqual(r.count('cut'),1)
        self.assertFalse(r.pause['is_paused'])
        self.assertEqual(r.sv['retry_step'],'QDE_004_009_2')
        self.assertEqual(r.move['position'][:2],(95,324))
        self.clean(r)

    def test_only_exact_known_failure_defers_pause(self):
        for outcome in ('unknown','sensor_disagreement','wrong_slot','unsafe_park','second_pause'):
            with self.subTest(outcome=outcome):
                r=self.rig('tool',(outcome,))
                r.initial_cut();r.unload()
                self.assertEqual(r.count('unload'),1)
                self.assertEqual(r.count('cut'),1)
                self.assertTrue(r.pause['is_paused'])
                self.clean(r)

    def test_no_pause_known_failure_still_retries(self):
        r=self.rig('tool',('no_pause','success'))
        r.initial_cut();r.unload()
        self.assertEqual(r.count('unload'),2)
        self.assertEqual(r.count('cut'),2)
        self.clean(r)

    def test_no_pause_second_failure_explicitly_pauses_toolchange(self):
        r=self.rig('tool',('failure','no_pause'));r.initial_cut();r.unload()
        self.assertTrue(r.pause['is_paused'])
        self.assertEqual(r.count('unload'),2)
        self.clean(r)

    def test_resolved_stale_marker_is_cleared_only_after_corroborated_recovery(self):
        for mode in ('tool','end'):
            for outcome in ('success_stale','success_stale_zero'):
                r=self.rig(mode,('failure',outcome))
                if mode=='tool':r.initial_cut()
                r.unload()
                self.assertEqual(r.count('unload'),2)
                self.assertEqual(r.sv['retry_step'],None)
                self.assertEqual(r.sv['last_load_slot'],'slot-1')
                self.assertEqual(r.sv['load_retry_num'],0)
                writes=[e[1] for e in r.events if isinstance(e,tuple) and e[0]=='save']
                self.assertEqual(writes,['last_load_slot','load_retry_num','retry_step'])
                self.clean(r)
        r=self.rig('tool',('failure','success_other_marker'));r.initial_cut()
        with self.assertRaisesRegex(RuntimeError,'next tool blocked'):
            r.unload()
        self.assertEqual(r.sv['retry_step'],'QDE_004_009_0')
        self.assertEqual(r.count('save'),0)
        self.clean(r)

    def test_cancellation_after_deferred_native_pause_stops_retry(self):
        r=self.rig('tool',('cancel_after_failure',));r.initial_cut()
        with self.assertRaisesRegex(RuntimeError,'retry refused'):
            r.unload()
        self.assertEqual(r.count('unload'),1)
        self.assertEqual(r.count('cut'),1)
        self.assertEqual(r.sv['retry_step'],'QDE_004_009_2')
        self.clean(r)

    def test_unexpected_second_exception_is_not_retried(self):
        r=self.rig('tool',('failure','exception'));r.initial_cut()
        with self.assertRaisesRegex(RuntimeError,'native unload exception'):
            r.unload()
        self.assertEqual(r.count('unload'),2)
        self.assertEqual(r.count('cut'),2)
        self.clean(r)

    def test_toggle_and_nonprinting_or_no_prior_cut_preserve_stock(self):
        for reason in ('disabled','manual','no_cut','stale','shifted','not_homed','different_job'):
            with self.subTest(reason=reason):
                r=self.rig('tool',('failure',),flag=0 if reason=='disabled' else 1)
                if reason!='no_cut':r.initial_cut()
                else:r.set_position(95,324)
                if reason=='manual':r.print['state']='standby'
                if reason=='stale':r.now+=121
                if reason=='shifted':r.move['position']=(95,323,8,0)
                if reason=='not_homed':r.head['homed_axes']='xy'
                if reason=='different_job':r.print['filename']='different.gcode'
                r.unload()
                self.assertEqual(r.count('unload'),1)
                self.assertTrue(r.pause['is_paused'])
                self.clean(r)

    def test_nested_native_cut_preserves_double_cut_hook(self):
        r=self.rig('tool',('nested_cut_failure','success'))
        r.ext.stroke_enabled=True
        r.initial_cut();r.unload()
        self.assertEqual(r.count('unload'),2)
        self.assertEqual(r.count('cut'),3) # initial, native recovery, one additional
        self.assertEqual(r.events.count(('script',CutterTension.BLADE)),3)
        self.assertTrue(r.ext.stroke_enabled)
        self.clean(r)

    def test_mismatched_mux_preserves_stock_handlers(self):
        r=Rig()
        original=r.gcode.mux_commands['EXTRUDER_UNLOAD'][1].copy()
        r.gcode.ready_gcode_handlers['EXTRUDER_UNLOAD']=lambda cmd: None
        r.ready()
        self.assertFalse(r.ext.retry_compatible)
        self.assertEqual(original,r.gcode.mux_commands['EXTRUDER_UNLOAD'][1])
        self.assertTrue(r.ext.compatible)


if __name__=='__main__':
    unittest.main()
