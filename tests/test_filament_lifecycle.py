"""Offline Klipper template regression coverage; no printer commands are sent."""
import copy
import json
import re
import unittest
from pathlib import Path
from jinja2 import Environment, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
CFG = (ROOT / 'Fluidd/gcode_macro.cfg').read_text()
ENV = Environment(block_start_string='{%', block_end_string='%}',
                  variable_start_string='{', variable_end_string='}',
                  undefined=StrictUndefined)


def template(name):
    match = re.search(r'^\[gcode_macro ' + re.escape(name) + r'\]\n(.*?)(?=^\[|\Z)',
                      CFG, re.M | re.S)
    body = match.group(1).split('gcode:\n', 1)[1]
    return ENV.from_string(body)


def error(msg):
    raise ValueError(msg)


def render(name, printer, **params):
    return template(name).render(printer=printer, params=params,
                                 action_raise_error=error,
                                 action_respond_info=lambda msg: '')


def fixture(count=1, slot=None, source='AMS_MANAGED'):
    sv = dict(box_count=count, enable_box=int(count > 0), is_tool_change=0,
              retry_step=None, load_retry_num=0, slot_sync='slot-1', last_load_slot='slot-1')
    sv.update({f'slot{i}': int(i < count * 4) for i in range(16)})
    sv.update({f'value_t{i}': f'slot{i}' for i in range(count * 4)})
    if slot is not None:
        sv.update(last_load_slot=f'slot{slot}', slot_sync=f'slot{slot}')
        sv[f'slot{slot}'] = 2
    pos = dict(x=90, y=290, z=155)
    p = {'save_variables': {'variables': sv},
         'pause_resume': {'is_paused': False},
         'print_stats': {'state': 'printing', 'info': {'total_layer': 60, 'current_layer': 60}},
         'virtual_sdcard': {'is_active': True},
         'toolhead': {'homed_axes': 'xyz', 'axis_maximum': {'x':307,'y':325,'z':285},
                      'axis_minimum': {'x':-1.5,'y':-2,'z':-1}},
         'gcode_move': {'position': dict(pos), 'gcode_position': dict(pos), 'homing_origin': {'z': 0}},
         'extruder': {'can_extrude': True},
         'configfile': {'config': {'virtual_sdcard': {'on_error_gcode': '_QIDI_FAIL_CLOSED'}},
                        'settings': {'idle_timeout': {'timeout':43200}}},
         'gcode_macro PRINT_END': {'filament_source': source,'postprint_chamber_exhaust':1},
         'gcode_macro _QIDI_FAIL_CLOSED': {}, 'gcode_macro DISABLE_ALL_SENSOR': {},
         'gcode_macro MOVE_TO_TRASH': {}, 'filament_motion_sensor box_motion_sensor': False,
         'hall_filament_width_sensor': {'Diameter': 1.75 if slot is not None else .05, 'is_active': False}}
    if count:
        p['box_extras'] = {'box_button_state':0,'b_endstop_state':0 if slot is not None else 1,'e_endstop_state':0}
        p.update({f'box_stepper slot{i}': {'runout_button':0} for i in range(count*4)})
    return p


def saved(p):
    return p['save_variables']['variables']


def park(p):
    for k in ('position','gcode_position'):
        p['gcode_move'][k].update(x=95,y=324)


class FilamentLifecycle(unittest.TestCase):
    def test_recovered_retry_all_slots(self):
        for i in range(16):
            with self.subTest(slot=i):
                p=fixture(4); saved(p).update(retry_step=f'QDE_004_009_{i}',load_retry_num=1000)
                with self.assertRaises(ValueError): render('_PLUS_CHECK_START_SOURCE',p,SOURCE='AMS_MANAGED',AMS=1)
                out=render('_PLUS_RECONCILE_UNLOADED_BOX',p)
                self.assertIn('SAVE_VARIABLE VARIABLE=retry_step VALUE=None',out)
                self.assertIn('SAVE_VARIABLE VARIABLE=load_retry_num VALUE=0',out)
                self.assertNotIn('G1 ',out)
                saved(p).update(retry_step=None,load_retry_num=0)
                render('_PLUS_CHECK_START_SOURCE',p,SOURCE='AMS_MANAGED',AMS=1)

    def test_recovered_retry_with_matching_historical_slot(self):
        # Exact second reported recovery: slot3 normal, no synced slot, counter
        # 2000, historical last_load_slot and matching stock unload error.
        for i in range(16):
            for counter in (1000, 2000, 3000):
                for historical in ('slot-1', f'slot{i}'):
                    with self.subTest(slot=i, counter=counter, historical=historical):
                        p=fixture(4)
                        sv=saved(p)
                        sv.update(last_load_slot=historical, retry_step=f'QDE_004_009_{i}',
                                  load_retry_num=counter, ams_loaded_tool=-1, extrude_state=-1)
                        p['hall_filament_width_sensor']['Diameter']=.04
                        out=render('_PLUS_RECONCILE_UNLOADED_BOX',p)
                        self.assertIn('SAVE_VARIABLE VARIABLE=retry_step VALUE=None',out)
                        self.assertIn('SAVE_VARIABLE VARIABLE=load_retry_num VALUE=0',out)
                        self.assertEqual('SAVE_VARIABLE VARIABLE=last_load_slot' in out, historical!='slot-1')
                        self.assertNotIn('G1 ',out)
                        if historical!='slot-1':
                            self.assertLess(out.index('SAVE_VARIABLE VARIABLE=last_load_slot'),out.index('SAVE_VARIABLE VARIABLE=retry_step'))
                        sv.update(last_load_slot='slot-1',retry_step=None,load_retry_num=0)
                        render('_PLUS_CHECK_START_SOURCE',p,SOURCE='AMS_MANAGED',AMS=1)

    def test_recovery_refuses_conflicting_or_missing_evidence(self):
        changes=[lambda p:saved(p).update(last_load_slot='slot2'),
                 lambda p:saved(p).update(load_retry_num=1500),
                 lambda p:saved(p).update(load_retry_num=0),
                 lambda p:saved(p).update(slot_sync='slot3'),
                 lambda p:saved(p).update(slot3=-2),
                 lambda p:saved(p).update(slot2=2),
                 lambda p:saved(p).update(retry_step='QDE_004_008_3'),
                 lambda p:saved(p).update(retry_step='QDE_004_009_4'),
                 lambda p:saved(p).update(load_retry_num=1),
                 lambda p:saved(p).update(enable_box=0),
                 lambda p:saved(p).update(is_tool_change=1),
                 lambda p:saved(p).pop('slot1'),
                 lambda p:p['box_extras'].update(b_endstop_state=0),
                 lambda p:p['box_extras'].update(e_endstop_state=1),
                 lambda p:p['box_extras'].update(box_button_state=1),
                 lambda p:p['box_extras'].pop('e_endstop_state'),
                 lambda p:p['hall_filament_width_sensor'].update(Diameter=1.75),
                 lambda p:p.pop('hall_filament_width_sensor'),
                 lambda p:p.pop('box_stepper slot3'),
                 lambda p:p['pause_resume'].update(is_paused=True)]
        for i,mutate in enumerate(changes):
            with self.subTest(case=i):
                p=fixture();saved(p).update(last_load_slot='slot3',retry_step='QDE_004_009_3',load_retry_num=2000);mutate(p)
                self.assertNotIn('SAVE_VARIABLE',render('_PLUS_RECONCILE_UNLOADED_BOX',p))
                for source,ams in [('AMS_MANAGED',1),('AMS_DIRECT',0),('EXTERNAL',0),('AUTO',0)]:
                    with self.assertRaises(ValueError): render('_PLUS_CHECK_START_SOURCE',p,SOURCE=source,AMS=ams)

    def test_historical_slot_normalized_only_when_clear(self):
        p=fixture();saved(p)['last_load_slot']='slot3'
        self.assertIn('last_load_slot VALUE=',render('_PLUS_RECONCILE_UNLOADED_BOX',p))
        p['box_extras']['b_endstop_state']=0
        self.assertNotIn('SAVE_VARIABLE',render('_PLUS_RECONCILE_UNLOADED_BOX',p))

    def test_finish_tool_mapping_all_slots(self):
        for i in range(16):
            with self.subTest(slot=i):
                p=fixture(4,i)
                out=render('_PLUS_END_FILAMENT',p,SOURCE='AMS_MANAGED',FINISH='UNLOAD',MAX_LAYER_Z=12,TOOL=i)
                self.assertIn(f'CUT_FILAMENT T={i}',out)
                self.assertIn(f'_PLUS_END_UNLOAD SOURCE=AMS_MANAGED SLOT=slot{i}',out)
                wrong=(i+1)%16
                self.assertNotIn('CUT_FILAMENT',render('_PLUS_END_FILAMENT',p,SOURCE='AMS_MANAGED',FINISH='UNLOAD',MAX_LAYER_Z=12,TOOL=wrong))
        p=fixture(1,3);saved(p).update(value_t0='slot3',value_t3='slot0')
        self.assertIn('CUT_FILAMENT T=0',render('_PLUS_END_FILAMENT',p,SOURCE='AMS_MANAGED',FINISH='UNLOAD',MAX_LAYER_Z=12,TOOL=0))
        self.assertIn('CUT_FILAMENT T=0',render('_PLUS_END_FILAMENT',p,SOURCE='AMS_MANAGED',FINISH='UNLOAD',MAX_LAYER_Z=12))
        saved(p)['value_t1']='slot3'
        self.assertNotIn('CUT_FILAMENT',render('_PLUS_END_FILAMENT',p,SOURCE='AMS_MANAGED',FINISH='UNLOAD',MAX_LAYER_Z=12))

    def test_finish_guard_refusals(self):
        mutations=[lambda p:p['pause_resume'].update(is_paused=True),lambda p:p['virtual_sdcard'].update(is_active=False),
                   lambda p:p['toolhead'].update(homed_axes='xy'),lambda p:p['extruder'].update(can_extrude=False),
                   lambda p:p['gcode_move']['position'].update(x=91),lambda p:p['toolhead']['axis_maximum'].update(z=160),
                   lambda p:p['configfile']['config']['virtual_sdcard'].update(on_error_gcode='CANCEL_PRINT'),
                   lambda p:saved(p).update(retry_step='QDE_004_009_3'),lambda p:saved(p).update(enable_box=0),
                   lambda p:p['box_extras'].update(box_button_state=1),lambda p:p['hall_filament_width_sensor'].update(Diameter=0),
                   lambda p:p['gcode_macro PRINT_END'].update(filament_source='AUTO')]
        for i,mutate in enumerate(mutations):
            with self.subTest(case=i):
                p=fixture(1,3);mutate(p)
                out=render('_PLUS_END_FILAMENT',p,SOURCE='AMS_MANAGED',FINISH='UNLOAD',MAX_LAYER_Z=12,TOOL=3)
                self.assertNotIn('CUT_FILAMENT',out); self.assertNotIn('EXTRUDER_UNLOAD',out)
        p=fixture(1,3)
        self.assertNotIn('CUT_FILAMENT',render('_PLUS_END_FILAMENT',p,SOURCE='AMS_MANAGED',FINISH='KEEP',MAX_LAYER_Z=12,TOOL=3))
        self.assertNotIn('CUT_FILAMENT',render('_PLUS_END_FILAMENT',p,SOURCE='AMS_MANAGED',FINISH='UNLOAD',MAX_LAYER_Z=152,TOOL=3))

    def test_external_direct_cutter_only_and_keep(self):
        for source,count,finish in [('EXTERNAL',0,'CUT'),('EXTERNAL',1,'CUT'),('AMS_DIRECT',1,'UNLOAD')]:
            p=fixture(count,source=source)
            out=render('_PLUS_END_FILAMENT',p,SOURCE=source,FINISH=finish,MAX_LAYER_Z=12)
            self.assertIn('G1 X304',out);self.assertNotIn('EXTRUDER_UNLOAD',out);self.assertNotIn('CUT_FILAMENT',out)
            self.assertNotIn('G1 X304',render('_PLUS_END_FILAMENT',p,SOURCE=source,FINISH='KEEP',MAX_LAYER_Z=12))
        p=fixture(1,3,'AMS_DIRECT');saved(p)['slot_sync']='slot-1'
        self.assertIn('CUT_FILAMENT T=3',render('_PLUS_END_FILAMENT',p,SOURCE='AMS_DIRECT',FINISH='UNLOAD',MAX_LAYER_Z=12))

    def test_fresh_unload_and_postcheck_failure_paths(self):
        p=fixture(1,3);park(p)
        self.assertIn('EXTRUDER_UNLOAD SLOT=slot3',render('_PLUS_END_UNLOAD',p,SOURCE='AMS_MANAGED',SLOT='slot3'))
        saved(p)['retry_step']='QDE_004_009_3'
        self.assertIn('_PLUS_END_UNLOAD_ERROR',render('_PLUS_END_UNLOAD',p,SOURCE='AMS_MANAGED',SLOT='slot3'))
        saved(p).update(slot3=1,slot_sync='slot-1',retry_step=None)
        p['box_extras']['b_endstop_state']=1;p['hall_filament_width_sensor']['Diameter']=.05
        out=render('_PLUS_END_UNLOAD_CHECK',p,SOURCE='AMS_MANAGED',SLOT='slot3')
        self.assertIn('Box reports slot3 unloaded',out);self.assertIn('last_load_slot VALUE=',out)
        saved(p).update(last_load_slot='slot-1')
        self.assertIn('Box reports slot3 unloaded',render('_PLUS_END_UNLOAD_CHECK',p,SOURCE='AMS_MANAGED',SLOT='slot3'))
        saved(p).update(last_load_slot='slot3',slot3=-2,retry_step='QDE_004_009_3',load_retry_num=1000)
        p['box_extras']['b_endstop_state']=0
        out=render('_PLUS_END_UNLOAD_CHECK',p,SOURCE='AMS_MANAGED',SLOT='slot3')
        self.assertIn('model finished; Box unload failed',out);self.assertNotIn('SAVE_VARIABLE',out);self.assertNotIn('G1 ',out)
        self.assertIn('TURN_OFF_HEATERS',out);self.assertNotIn('_PLUS_END_UNLOAD_ERROR',out)
        for mutate in (lambda p:p['pause_resume'].update(is_paused=True),lambda p:p['virtual_sdcard'].update(is_active=False),lambda p:p['print_stats']['info'].update(current_layer=59),lambda p:saved(p).update(retry_step='unknown')):
            q=copy.deepcopy(p);mutate(q);out=render('_PLUS_END_UNLOAD_CHECK',q,SOURCE='AMS_MANAGED',SLOT='slot3')
            self.assertIn('_PLUS_END_UNLOAD_ERROR',out);self.assertNotIn('Box reports',out);self.assertNotIn('SAVE_VARIABLE',out)

    def recut_fixture(self, slot=3, source='AMS_MANAGED'):
        p=fixture(1,slot,source);park(p)
        saved(p).update(slot_sync='slot-1', retry_step=f'QDE_004_009_{slot}',load_retry_num=1000)
        saved(p)[f'slot{slot}']=-2
        p['box_extras']['e_endstop_state']=1
        p['gcode_macro PRINT_END']['end_unload_retry']=1
        p['plus4_cutter_tension']={'compatible':True,'busy':False,'stroke_busy':False}
        return p

    def test_unified_end_owns_one_retry_and_final_retreat(self):
        p = self.recut_fixture()
        saved(p).update(slot3=2, slot_sync='slot3', retry_step=None, load_retry_num=0)
        p['plus4_cutter_tension']['retry_compatible'] = True
        args=dict(SOURCE='AMS_MANAGED', SLOT='slot3', TOOL=3, MAX_LAYER_Z=12)
        out=render('_PLUS_END_UNLOAD',p,**args)
        self.assertIn('PLUS_END_UNLOAD SLOT=slot3 TOOL=3',out)
        self.assertNotIn('EXTRUDER_UNLOAD SLOT=',out)
        self.assertIn('ATTEMPT=1',out)
        self.assertNotIn('ATTEMPT=0',out)
        p=self.recut_fixture()
        out=render('_PLUS_END_UNLOAD_CHECK',p,**args,ATTEMPT=1)
        self.assertIn('G1 Y290 F12000',out)
        self.assertIn('G1 X90 Y290 F12000',out)
        self.assertLess(out.index('TURN_OFF_HEATERS'),out.index('G1 Y290'))
        self.assertNotIn('_PLUS_END_RECUT',out)
        self.assertNotIn('SAVE_VARIABLE',out)
        for mutate in (lambda q:q['toolhead'].update(homed_axes='xy'),
                       lambda q:q['gcode_move']['position'].update(y=323),
                       lambda q:q['gcode_move']['gcode_position'].update(z=15),
                       lambda q:q['toolhead']['axis_maximum'].update(y=323),
                       lambda q:q['pause_resume'].update(is_paused=True)):
            q=copy.deepcopy(p); mutate(q)
            self.assertNotIn('G1 Y290',render('_PLUS_END_UNLOAD_CHECK',q,**args,ATTEMPT=1))

    def test_end_recut_default_enabled(self):
        self.assertRegex(CFG, r"(?m)^variable_end_unload_retry: 1$")

    def test_end_recut_once_only_after_stock_failure(self):
        for source in ('AMS_MANAGED','AMS_DIRECT'):
            for i in range(4):
                with self.subTest(source=source,slot=i):
                    p=self.recut_fixture(i,source)
                    args=dict(SOURCE=source,SLOT=f'slot{i}',TOOL=i,MAX_LAYER_Z=12)
                    check=render('_PLUS_END_UNLOAD_CHECK',p,**args,ATTEMPT=0)
                    self.assertIn(f'_PLUS_END_RECUT SOURCE={source} SLOT=slot{i} TOOL={i} MAX_LAYER_Z=12.0 STAGE=0',check)
                    self.assertNotIn('TURN_OFF_HEATERS',check)
                    first=render('_PLUS_END_RECUT',p,**args,STAGE=0)
                    self.assertEqual(first.count(f'CUT_FILAMENT T={i}'),1)
                    self.assertNotIn('EXTRUDER_UNLOAD',first)
                    self.assertLess(first.index('G1 Y290'),first.index('CUT_FILAMENT'))
                    self.assertLess(first.index('CUT_FILAMENT'),first.index('MOVE_TO_TRASH SKIP_Z35=1'))
                    self.assertIn('STAGE=1',first)
                    self.assertNotIn('SAVE_VARIABLE',first)
                    second=render('_PLUS_END_RECUT',p,**args,STAGE=1)
                    self.assertNotIn('CUT_FILAMENT',second)
                    self.assertEqual(second.count(f'EXTRUDER_UNLOAD SLOT=slot{i}'),1)
                    self.assertIn('ATTEMPT=1',second);self.assertNotIn('SAVE_VARIABLE',second)
                    failed=render('_PLUS_END_UNLOAD_CHECK',p,**args,ATTEMPT=1)
                    self.assertNotIn('_PLUS_END_RECUT',failed);self.assertIn('TURN_OFF_HEATERS',failed)
                    p['gcode_macro PRINT_END']['end_unload_retry']=0
                    self.assertNotIn('_PLUS_END_RECUT',render('_PLUS_END_UNLOAD_CHECK',p,**args,ATTEMPT=0))

    def test_end_recut_refuses_unverified_state(self):
        mutations=[
            lambda p:p.pop('plus4_cutter_tension'),
            lambda p:p['plus4_cutter_tension'].update(compatible=False),
            lambda p:p['plus4_cutter_tension'].update(busy=True),
            lambda p:p['plus4_cutter_tension'].update(stroke_busy=True),
            lambda p:p['gcode_macro PRINT_END'].update(end_unload_retry=0),
            lambda p:p['gcode_macro PRINT_END'].update(filament_source='AUTO'),
            lambda p:p['print_stats'].update(state='error'),
            lambda p:p['print_stats']['info'].update(current_layer=59),
            lambda p:p['virtual_sdcard'].update(is_active=False),
            lambda p:p['pause_resume'].update(is_paused=True),
            lambda p:p['extruder'].update(can_extrude=False),
            lambda p:p['toolhead'].update(homed_axes='xy'),
            lambda p:p['toolhead']['axis_maximum'].update(x=303),
            lambda p:p['toolhead']['axis_maximum'].update(z=160),
            lambda p:p['gcode_move']['position'].update(x=96),
            lambda p:p['gcode_move']['gcode_position'].update(z=15),
            lambda p:p['box_extras'].update(b_endstop_state=1),
            lambda p:p['box_extras'].update(e_endstop_state=0),
            lambda p:p['box_extras'].update(box_button_state=1),
            lambda p:p['hall_filament_width_sensor'].update(Diameter=0),
            lambda p:p['box_stepper slot3'].update(runout_button=1),
            lambda p:saved(p).update(box_count=2),
            lambda p:saved(p).update(slot0=2),
            lambda p:saved(p).update(last_load_slot='slot2'),
            lambda p:saved(p).update(slot_sync='slot2'),
            lambda p:saved(p).update(load_retry_num=0),
            lambda p:saved(p).update(retry_step='QDE_004_009_2'),
            lambda p:saved(p).update(value_t3='slot2'),
            lambda p:saved(p).update(is_tool_change=1),
            lambda p:p['configfile']['config']['virtual_sdcard'].update(on_error_gcode='CANCEL_PRINT'),
        ]
        args=dict(SOURCE='AMS_MANAGED',SLOT='slot3',TOOL=3,MAX_LAYER_Z=12)
        for i,mutation in enumerate(mutations):
            for stage in (0,1):
                with self.subTest(case=i,stage=stage):
                    p=self.recut_fixture();mutation(p)
                    out=render('_PLUS_END_RECUT',p,**args,STAGE=stage)
                    self.assertNotIn('CUT_FILAMENT',out);self.assertNotIn('EXTRUDER_UNLOAD',out)
                    self.assertNotIn('SAVE_VARIABLE',out);self.assertIn('TURN_OFF_HEATERS',out);self.assertNotRegex(out,r'(?m)^\s*G1 ')
        for stage in (-1,2):
            self.assertNotIn('CUT_FILAMENT',render('_PLUS_END_RECUT',self.recut_fixture(),**args,STAGE=stage))
        p=self.recut_fixture()
        saved(p).update(slot3=2,retry_step=None)
        self.assertNotIn('CUT_FILAMENT',render('_PLUS_END_RECUT',p,**args,STAGE=0))
        self.assertIn('EXTRUDER_UNLOAD SLOT=slot3',render('_PLUS_END_RECUT',p,**args,STAGE=1))

    def test_end_recut_success_uses_existing_unload_verification(self):
        p=self.recut_fixture()
        args=dict(SOURCE='AMS_MANAGED',SLOT='slot3',TOOL=3,MAX_LAYER_Z=12)
        saved(p).update(slot3=1,last_load_slot='slot-1',retry_step=None)
        p['box_extras'].update(b_endstop_state=1,e_endstop_state=0)
        p['hall_filament_width_sensor']['Diameter']=.05
        out=render('_PLUS_END_UNLOAD_CHECK',p,**args,ATTEMPT=1)
        self.assertIn('Box reports slot3 unloaded',out)
        self.assertNotIn('_PLUS_END_RECUT',out)
        # Never send a second unload if the post-cut path is already clear.
        out=render('_PLUS_END_RECUT',p,**args,STAGE=1)
        self.assertNotIn('EXTRUDER_UNLOAD',out);self.assertIn('ATTEMPT=1',out)

    def test_managed_start_always_flushes_and_checks_before_motion(self):
        for slot in (None,3):
            p=fixture(1,slot)
            for legacy in ('AUTO','SKIP','FULL'):
                out=render('PRINT_START',p,SOURCE='AMS_MANAGED',AMS=1,BED=100,HOTEND=260,PURGETEMP=270,CHAMBER=55,EXTRUDER=3,STARTUP_FLUSH=legacy)
                self.assertEqual(len(re.findall(r'^\s*EXTRUSION_AND_FLUSH HOTEND=270$',out,re.M)),1)
                self.assertLess(out.index('_PLUS_RECONCILE_UNLOADED_BOX'),out.index('_PLUS_CHECK_START_SOURCE'))
                self.assertLess(out.index('_PLUS_CHECK_START_SOURCE'),out.index('G28'))
                self.assertLess(out.rindex('_PLUS_CHECK_START_SOURCE'),out.index('BOX_PRINT_START'))
                self.assertNotIn('SAVE_VARIABLE VARIABLE=retry_step',out)
                self.assertIn('CLEAR_NOZZLE HOTEND=270 PURGE=0',out)
        for source in ('AMS_DIRECT','EXTERNAL'):
            p=fixture(source=source)
            out=render('PRINT_START',p,SOURCE=source,AMS=0,BED=100,HOTEND=260)
            self.assertNotIn('BOX_PRINT_START',out)
            self.assertNotIn('EXTRUSION_AND_FLUSH HOTEND=',out)
            self.assertIn('CLEAR_NOZZLE HOTEND=260',out)

    def test_purge_branch_geometry_and_filament_presets(self):
        cases=[((10,10),(200,200),'G1 X55 Y3'),((10,0),(200,200),'G1 X3 Y25'),
               ((0,0),(300,200),'G1 X55 Y302'),((0,0),(200,300),'G1 X302 Y25'),
               ((0,0),(300,300),None)]
        all_purges=[]
        for path in (ROOT/'Orca_Slicer/printer').glob('*.json'):
            d=json.loads(path.read_text());start=d['machine_start_gcode'];purge=start.split('; PLUS4_STARTUP_PURGE_BEGIN',1)[1].split('; PLUS4_STARTUP_PURGE_END',1)[0]
            all_purges.append(purge)
            # Model Orca's conditionals in the unchanged purge block, with Jinja
            # rendering both material feedrates and each of the four edge choices.
            converted=re.sub(r'\{(if|elsif|else|endif)([^}]*?)\}',lambda m:'{% '+('elif' if m[1]=='elsif' else m[1])+m[2]+' %}',purge)
            tpl=Environment(undefined=StrictUndefined).from_string(converted)
            for low,high,xy in cases:
                for material in ('ABS','TPU'):
                    out=tpl.render(first_layer_print_min=low,first_layer_print_max=high,filament_type=[material],initial_tool=0)
                    self.assertEqual(out.count('G1 Z0.28 F1200'),int(xy is not None))
                    self.assertEqual(out.count('PURGE_ENDPOINT_TWIST_BEGIN'),int(xy is not None))
                    if xy:
                        self.assertIn(xy+' F12000',out)
                        self.assertIn('G1 E2.0 F'+('180' if material=='TPU' else '300'),out)
                        orbit=re.findall(r'G1 (X[0-9.]+ Y[0-9.]+) F6000',out)
                        self.assertEqual(len(orbit),49)
                        self.assertTrue(all(orbit[i]==orbit[0] for i in (12,24,36,48)))
                        self.assertEqual(out.count('G1 E-0.2 F300'),1);self.assertEqual(out.count('G1 E0.2 F300'),1)
                        self.assertIn('G1 Z0.28 F300',out)
            self.assertNotIn('PLUS4_STARTUP_PURGE',d.get('change_filament_gcode',''))
            self.assertNotIn('G1 Z0.28 F1200',d.get('change_filament_gcode',''))
        self.assertTrue(all(p==all_purges[0] for p in all_purges))
        for path in (ROOT/'Orca_Slicer/filament').glob('*.json'):
            self.assertTrue(all(not v.strip() for v in json.loads(path.read_text())['filament_start_gcode']))

    def test_ams_toolchange_lift_guards(self):
        path=ROOT/'Orca_Slicer/printer/Qidi Plus4 0.4 nozzle - AMS MANAGED.json'
        change=json.loads(path.read_text())['change_filament_gcode']
        lift=change.split('; (MOVE_TO_TRASH SKIP_Z35 requires absolute Z >= 5) or for sequential prints.\n',1)[1].split('M400\n\nCUT_FILAMENT',1)[0]
        converted=re.sub(r'\{(if|elsif|else|endif)([^}]*?)\}',lambda m:'{% '+('elif' if m[1]=='elsif' else m[1])+m[2]+' %}',lift)
        tpl=Environment(undefined=StrictUndefined).from_string(converted)
        for sequence,z,expected in [('by layer',0.2,5),('by layer',2.8,5),
                                    ('by layer',4.99,5),('by layer',5,2),
                                    ('by layer',46.4,2),('by layer',270,2),
                                    ('by object',46.4,5)]:
            with self.subTest(sequence=sequence,z=z):
                self.assertEqual(tpl.render(print_sequence=sequence,layer_z=z).strip(),
                                 f'_SAFE_Z_LIFT LIFT={expected} SPEED=900')
        # The existing purge macro rejects physical Z below 5 mm; preserve its
        # guard instead of lowering the minimum or bypassing it.
        p=fixture()
        p['gcode_move']['position']['z']=2.2
        with self.assertRaises(ValueError):
            render('MOVE_TO_TRASH',p,SKIP_Z35=1)
        p['gcode_move']['position']['z']=5.2
        self.assertIn('_MOVE_TO_TRASH_AFTER_HOME SKIP_Z35=1',render('MOVE_TO_TRASH',p,SKIP_Z35=1))

    def test_ams_toolchange_preserves_homed_axes(self):
        for path in (ROOT/'Orca_Slicer/printer').glob('*.json'):
            profile=json.loads(path.read_text())
            change=profile.get('change_filament_gcode','')
            # No direct rehome, coordinate reset, or added homing helper in a
            # routine tool change. Startup and manual/recovery remain intact.
            self.assertNotRegex(change,r'(?mi)^\s*(?:G28|_CG28|_CXY28|SET_KINEMATIC_POSITION)\b')
            self.assertNotIn('XY_REHOME',change)
            if 'AMS MANAGED' in path.name:
                self.assertIn('_SAFE_Z_LIFT LIFT=2 SPEED=900',change)
                self.assertIn('CUT_FILAMENT T=[previous_extruder]',change)
                self.assertIn('MOVE_TO_TRASH SKIP_Z35=1',change)
                self.assertIn('TOOL_CHANGE_END\nM400\n\nG90\nG1 Y305 F9000\nM400\n\nDISABLE_FILAMENT_WIDTH_SENSOR',change)
        p=fixture()
        # MOVE_TO_TRASH calls _CG28, but homed axes must be preserved.
        self.assertNotRegex(render('_CG28',p),r'(?m)^\s*G28\b')
        self.assertNotRegex(render('_CXY28',p),r'(?m)^\s*G28\b')
        p['toolhead']['homed_axes']='z'
        self.assertRegex(render('_CG28',p),r'(?m)^\s*G28\s*$')
        self.assertIn('G28 X',render('_CXY28',p))
        with self.assertRaises(ValueError):
            render('MOVE_TO_TRASH',p,SKIP_Z35=1)
        p['toolhead']['homed_axes']='xy'
        self.assertIn('G28 Z',render('_CG28',p))
        self.assertNotRegex(render('_CXY28',p),r'(?m)^\s*G28\b')

    def test_profiles_and_shutdown(self):
        files=list((ROOT/'Orca_Slicer/printer').glob('*.json'))
        self.assertEqual(len(files),4)
        for path in files:
            d=json.loads(path.read_text());start=d['machine_start_gcode'];end=d['machine_end_gcode']
            self.assertNotIn('STARTUP_FLUSH',start);self.assertNotIn('NO CUT',path.name)
            self.assertEqual(start.count('PLUS4_STARTUP_PURGE_BEGIN'),1)
            self.assertEqual(start.count('PLUS4_STARTUP_PURGE_END'),1)
            if 'AMS MANAGED' in path.name: self.assertIn('TOOL={current_extruder}',end)
            if 'TPU' in path.name: self.assertIn('SOURCE=EXTERNAL FINISH=KEEP',end)
        self.assertNotIn('requested_slot_already_loaded',CFG)
        p=fixture();out=render('PRINT_END',p,SOURCE='AMS_MANAGED',FINISH='UNLOAD',MAX_LAYER_Z=12,TOOL=3)
        self.assertIn('TOOL=3',out);self.assertIn('TURN_OFF_HEATERS',out);self.assertIn('START_POSTPRINT_CHAMBER_EXHAUST',out)
        self.assertNotIn('_PLUS_END_FILAMENT',render('PRINT_END',p))
        self.assertNotIn('CUT_FILAMENT',render('_QIDI_FAIL_CLOSED',p))


if __name__ == '__main__':
    unittest.main()
