# Optional cutter-only override for the verified stock QIDI Box build.
# Independent feeder hold, repeated blade strokes, and guarded unload retry.
# No additional feeder movement or deeper blade travel.
import hashlib
import logging
import re
import sys


class CutterTension:
    HASHES = {
        'box_extras': '5365ce78cff4d0e5fb480ee1366addfae227606ee7b28f16d97da3224d490cd3',
        'box_stepper': 'd3168f9067cf81bad1b5ad86c2219b72de66a5a8d68bea10e141fbe407cda867',
    }
    COMMAND = 'CUT_FILAMENT'
    # Exact strings at 0x787f8 and 0x78470 in the pinned box_extras.so.
    # Both are passed to gcode.run_script_from_command by cmd_CUT_FILAMENT.
    APPROACH = 'M400\nG1 X304 F24000\nG1 Y20 F24000\n'
    STOCK_BLADE = ('G1 Y4.5 F5000\nG4 P500\nG1 Y8 F9000\n'
                   'G1 Y4.3 F1500\nG4 P500\nG1 Y20 F9000\n')
    # Repeat only the exact stock blade block, not the CUT_FILAMENT handler.
    # Each complete cycle ends at the stock Y20 release position.
    BLADE = STOCK_BLADE * 2

    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.requested = config.getboolean('enable', False)
        self.enabled = False
        self.compatible = False
        self.busy = False
        self.reason = 'not checked'
        self.last = 'not run'
        self.original = None
        self.stroke_requested = config.getboolean('repeat_blade', False)
        self.stroke_enabled = False
        self.stroke_compatible = False
        self.stroke_busy = False
        self.stroke_last = 'not run'
        self.stroke_reason = 'not checked'
        self.retry_compatible = False
        self.retry_busy = False
        self.retry_last = 'not run'
        self.retry_reason = 'not checked'
        self.tool_cut = None
        self.unload_originals = {}
        self.gcode.register_command('PLUS_END_UNLOAD', self.cmd_end_unload,
                                    desc='Guarded end-of-print native unload and one recut')
        self.gcode.register_command('PLUS_CUTTER_STROKE', self.cmd_stroke,
                                    desc='Report or enable/disable repeated blade strokes')
        self.gcode.register_command('PLUS_CUTTER_TENSION', self.cmd_status,
                                    desc='Report or enable/disable cutter tension')
        self.printer.register_event_handler('klippy:ready', self.ready)

    def verify_module(self, obj, name):
        module = sys.modules[type(obj).__module__]
        path = module.__file__
        with open(path, 'rb') as source:
            digest = hashlib.sha256(source.read()).hexdigest()
        if digest != self.HASHES[name]:
            raise ValueError('%s firmware hash not supported: %s' % (name, digest))

    @staticmethod
    def verify_stepper(stepper):
        # Refuse existing instance hooks; never overwrite another extension.
        attrs = vars(stepper)
        for name in ('do_move', 'disable_stepper', 'dwell', 'sync_print_time'):
            if name in attrs or not callable(getattr(stepper, name, None)):
                raise ValueError('stepper method unavailable or already overridden: ' + name)

    @staticmethod
    def verify_writable(stepper):
        # A no-motion probe detects Cython classes that reject instance hooks.
        for name in ('do_move', 'disable_stepper'):
            original = getattr(stepper, name)
            try:
                setattr(stepper, name, original)
                if vars(stepper).get(name) is not original:
                    raise ValueError('instance hook unavailable: ' + name)
            finally:
                if vars(stepper).get(name) is original:
                    delattr(stepper, name)

    @staticmethod
    def is_stock_handler(handler, box):
        candidates = [handler]
        for cell in getattr(handler, '__closure__', None) or ():
            try:
                candidates.append(cell.cell_contents)
            except ValueError:
                pass
        return any(getattr(item, '__self__', None) is box and
                   getattr(item, '__name__', '') == 'cmd_CUT_FILAMENT'
                   for item in candidates)

    def ready(self):
        try:
            self.box = self.printer.lookup_object('box_extras')
            self.verify_module(self.box, 'box_extras')
            for i in range(4):
                stepper = self.printer.lookup_object('box_stepper slot%d' % i)
                self.verify_module(stepper, 'box_stepper')
                self.verify_stepper(stepper)
                self.verify_writable(stepper)
                if sys.modules[type(stepper).__module__].DISABLE_DELAY != 0.05:
                    raise ValueError('unexpected feeder disable delay')
            if not callable(self.printer.lookup_object('toolhead').wait_moves):
                raise ValueError('toolhead wait_moves unavailable')
            handlers = self.gcode.ready_gcode_handlers
            original = handlers[self.COMMAND]
            if not self.is_stock_handler(original, self.box):
                raise ValueError('CUT_FILAMENT is not the original QIDI handler')
            if self.gcode.gcode_handlers is not handlers:
                raise ValueError('ready G-code dispatcher not active')
            # Keep the original dispatcher wrapper (including parameter parsing).
            self.original = original
            handlers[self.COMMAND] = self.cut
        except Exception as error:
            self.reason = str(error)
            self.stroke_reason = self.reason
            logging.warning('plus4_cutter_tension: stock cutting retained: %s', error)
            return
        self.compatible = True
        self.enabled = self.requested
        self.reason = 'verified firmware and stock handler'
        logging.info('plus4_cutter_tension: ready, enabled=%s', self.enabled)
        try:
            self.verify_script_hook()
            self.stroke_compatible = True
            self.stroke_enabled = self.stroke_requested and not self.enabled
            self.stroke_reason = ('disable feeder hold before enabling blade strokes'
                                  if self.enabled else 'verified firmware and script hook')
        except Exception as error:
            self.stroke_reason = str(error)
            logging.warning('plus4_cutter_tension: stock blade retained: %s', error)

        self.install_unload_retry()

    def verify_script_hook(self):
        name = 'run_script_from_command'
        if name in vars(self.gcode) or not callable(getattr(self.gcode, name, None)):
            raise ValueError('blade script method unavailable or already overridden')
        original = getattr(self.gcode, name)
        try:
            setattr(self.gcode, name, original)
            if vars(self.gcode).get(name) is not original:
                raise ValueError('blade script instance hook unavailable')
        finally:
            if vars(self.gcode).get(name) is original:
                delattr(self.gcode, name)

    def blade_geometry_safe(self):
        # The verified stock approach must have placed the commanded toolhead
        # at X304 Y20 with absolute, unshifted XY coordinates.
        now = self.printer.get_reactor().monotonic()
        move = self.printer.lookup_object('gcode_move').get_status(now)
        toolhead = self.printer.lookup_object('toolhead').get_status(now)
        pos, physical = move['gcode_position'], move['position']
        lo, hi = toolhead['axis_minimum'], toolhead['axis_maximum']
        checks = (
            (move['absolute_coordinates'], 'relative coordinates'),
            (all(axis in toolhead['homed_axes'] for axis in 'xyz'), 'axes not homed'),
            (abs(pos[0] - 304) <= 0.05 and abs(pos[1] - 20) <= 0.05,
             'unexpected commanded XY: %s,%s' % (pos[0], pos[1])),
            (abs(physical[0] - pos[0]) < 0.05 and abs(physical[1] - pos[1]) < 0.05,
             'shifted XY coordinates'),
            (lo[0] <= 304 <= hi[0] and lo[1] <= 4.3 <= 20 <= hi[1],
             'cutter outside axis limits'),
        )
        failed = [reason for ok, reason in checks if not ok]
        if failed:
            self.stroke_reason = '; '.join(failed)
        return not failed

    def cmd_stroke(self, gcmd):
        requested = gcmd.get_int('ENABLE', None, minval=0, maxval=1)
        if requested is not None:
            if self.stroke_busy or self.busy or self.retry_busy:
                raise gcmd.error('Cutter is busy')
            if requested and (not self.stroke_compatible or self.enabled):
                raise gcmd.error('Blade stroke unavailable: ' +
                                 ('disable feeder hold first' if self.enabled else self.stroke_reason))
            self.stroke_enabled = bool(requested)
            if requested:
                self.stroke_reason = 'verified firmware and script hook'
        gcmd.respond_info('PLUS_CUTTER_STROKE compatible=%d enabled=%d last=%s reason=%s'
                          % (self.stroke_compatible, self.stroke_enabled,
                             self.stroke_last, self.stroke_reason))

    def cut(self, raw_gcmd):
        # During a retry the second cut must not arm another tool-change retry.
        ctx = self.record_tool_cut(raw_gcmd)
        result = self.cut_impl(raw_gcmd)
        if ctx is not None:
            self.tool_cut = ctx
        return result

    def cut_impl(self, raw_gcmd):
        if self.stroke_busy or self.busy:
            raise self.printer.command_error('Nested CUT_FILAMENT refused')
        if not self.stroke_enabled:
            self.stroke_last = 'stock (disabled)'
            return self.cut_with_tension(raw_gcmd)

        # Scope the script hook to one invocation of the original stock handler.
        # Do not modify unrelated scripts, feeder calls, or another command.
        try:
            self.verify_script_hook()
        except Exception as error:
            self.stroke_enabled = False
            self.stroke_last = 'stock (script hook unavailable)'
            self.stroke_reason = str(error)
            return self.cut_with_tension(raw_gcmd)

        original = self.gcode.run_script_from_command
        approached = False
        replaced = False
        seen_blade = False
        self.stroke_busy = True
        self.stroke_last = 'stock (no matching blade block)'

        def script_hook(script):
            nonlocal approached, replaced, seen_blade
            # The pinned firmware concatenates the approach onto a preceding
            # positioning script (PyNumber_InPlaceAdd at 0x4f8a0).
            # Match it only as the exact final block on a line boundary.
            if (isinstance(script, str) and
                    (script == self.APPROACH or script.endswith('\n' + self.APPROACH))):
                result = original(script)
                approached = True
                return result
            if script != self.STOCK_BLADE:
                return original(script)
            if replaced:
                raise self.printer.command_error('Unexpected repeated blade block refused')
            if seen_blade:
                return original(script)
            seen_blade = True
            try:
                if not approached:
                    self.stroke_reason = 'stock approach block not observed'
                safe = approached and self.blade_geometry_safe()
            except Exception as error:
                safe = False
                self.stroke_reason = 'blade preflight exception: ' + str(error)
                logging.warning('plus4_cutter_tension: blade preflight failed: %s', error)
            if not safe:
                self.stroke_enabled = False
                self.stroke_last = 'stock (blade preflight failed)'
                logging.warning('plus4_cutter_tension: %s', self.stroke_reason)
                return original(script)
            replaced = True
            result = original(self.BLADE)
            self.stroke_last = 'blade block substituted (cut not verified)'
            return result

        try:
            self.gcode.run_script_from_command = script_hook
            if vars(self.gcode).get('run_script_from_command') is not script_hook:
                raise ValueError('blade script hook unavailable')
            result = self.cut_with_tension(raw_gcmd)
            if not replaced:
                self.stroke_enabled = False
            return result
        except BaseException:
            self.stroke_enabled = False
            self.stroke_last = 'error (blade override disabled)'
            raise
        finally:
            try:
                if vars(self.gcode).get('run_script_from_command') is script_hook:
                    del self.gcode.run_script_from_command
            except BaseException:
                self.stroke_enabled = False
                self.stroke_last = 'error (blade hook cleanup failed)'
                self.printer.invoke_shutdown('Plus4 blade script hook cleanup failed')
                raise
            finally:
                self.stroke_busy = False

    # The pinned box_stepper.so cmd_EXTRUDER_UNLOAD failure path saves
    # QDE_004_009_<slot> and slot=-2 before its exact "PAUSE" script
    # (0x38130, 0x382b0, 0x385dc/0x38864), then disables the feeder
    # (0x3866c). Defer ONLY that exact, corroborated pause until the native
    # call has returned. Never retry inside the script callback.
    def install_unload_retry(self):
        try:
            self.verify_script_hook()
            if not callable(self.gcode.create_gcode_command):
                raise ValueError('G-code command factory unavailable')
            if self.gcode.gcode_handlers is not self.gcode.ready_gcode_handlers:
                raise ValueError('ready dispatcher unavailable')
            key, handlers = self.gcode.mux_commands['EXTRUDER_UNLOAD']
            if key != 'SLOT' or set(handlers) != {'slot%d' % i for i in range(4)}:
                raise ValueError('unexpected stock unload mux')
            dispatcher = self.gcode.ready_gcode_handlers['EXTRUDER_UNLOAD']
            # QIDI/Klipper register_mux_command registers a lambda that
            # closes over (cmd,self); register_command wraps extended commands
            # in a second lambda that parses their arguments. Verify those
            # actual code objects, not just an arbitrary callable or name.
            registration = self.gcode.register_mux_command.__func__.__code__
            extended_registration = self.gcode.register_command.__func__.__code__
            candidates = [dispatcher]
            if getattr(dispatcher, '__code__', None) in extended_registration.co_consts:
                candidates.extend(cell.cell_contents for cell in dispatcher.__closure__ or ())
            verified = False
            for cb in candidates:
                code = getattr(cb, '__code__', None)
                if code is None or code not in registration.co_consts or '_cmd_mux' not in code.co_names:
                    continue
                closed = dict(zip(code.co_freevars, (cell.cell_contents for cell in cb.__closure__ or ())))
                if closed.get('self') is self.gcode and closed.get('cmd') == 'EXTRUDER_UNLOAD':
                    verified = True
                    break
            if not verified or not callable(self.gcode._cmd_mux):
                raise ValueError('stock unload mux dispatcher not recognized')
            originals = dict(handlers)
            for slot, callback in originals.items():
                stepper = self.printer.lookup_object('box_stepper ' + slot)
                if (getattr(callback, '__self__', None) is not stepper or
                        getattr(callback, '__name__', '') != 'cmd_EXTRUDER_UNLOAD'):
                    raise ValueError('unrecognized stock unload handler: ' + slot)
            wrappers = {slot: self.make_unload_wrapper(slot, callback)
                        for slot, callback in originals.items()}
            # Complete verification before changing any handler.
            handlers.update(wrappers)
            self.unload_originals = originals
            self.retry_compatible = True
            self.retry_reason = 'verified stock unload handlers and pause script hook'
        except Exception as error:
            self.retry_reason = str(error)
            logging.warning('plus4 cutter retry: stock unloading retained: %s', error)

    def status(self, name):
        return self.printer.lookup_object(name).get_status(
            self.printer.get_reactor().monotonic())

    def retry_snapshot(self):
        # Status only: no saved-variable modifications and no motor commands.
        move, head = self.status('gcode_move'), self.status('toolhead')
        return dict(sv=dict(self.status('save_variables')['variables']),
                    hub=self.status('box_extras'), hall=self.status('hall_filament_width_sensor'),
                    print=self.status('print_stats'), sd=self.status('virtual_sdcard'),
                    pause=self.status('pause_resume'), extruder=self.status('extruder'),
                    end=self.status('gcode_macro PRINT_END'), config=self.status('configfile')['config'],
                    move=move, head=head, pos=move['gcode_position'], physical=move['position'])

    @staticmethod
    def print_identity(s):
        info = s['print'].get('info', {})
        return (s['print'].get('filename'), info.get('total_layer'), info.get('current_layer'))

    @staticmethod
    def same_slot_failure(s, slot):
        sv = s['sv']
        active = [f'slot{i}' for i in range(16)
                  if sv.get(f'slot{i}', -99 if i < 4 else 0) not in (0, 1)]
        retry = sv.get('load_retry_num', 0)
        return (sv.get('last_load_slot') == slot and active == [slot]
                and sv.get(slot) == -2 and sv.get('slot_sync') == 'slot-1'
                and sv.get('retry_step') == 'QDE_004_009_' + slot[4:]
                and type(retry) is int and retry >= 1000 and retry % 1000 == 0)

    @staticmethod
    def state_of(s, slot):
        sv, hub = s['sv'], s['hub']
        active = [f'slot{i}' for i in range(16)
                  if sv.get(f'slot{i}', -99 if i < 4 else 0) not in (0, 1)]
        identity = sv.get('last_load_slot') == slot and active == [slot]
        occupied = (hub.get('box_button_state') == 0 and hub.get('b_endstop_state') == 0
                    and hub.get('e_endstop_state') == 1 and s['hall'].get('Diameter', -1) > 0.5)
        clear = (hub.get('box_button_state') == 0 and hub.get('b_endstop_state') == 1
                 and hub.get('e_endstop_state') == 0 and 0 <= s['hall'].get('Diameter', -1) <= 0.5)
        retry = sv.get('load_retry_num', 0)
        if occupied and CutterTension.same_slot_failure(s, slot):
            return 'failed'
        if (identity and occupied and sv.get(slot) == 2 and sv.get('retry_step') is None
                and sv.get('slot_sync') in (slot, 'slot-1')):
            return 'loaded'
        if (clear and not active and sv.get(slot) == 1 and sv.get('slot_sync') == 'slot-1'
                and sv.get('last_load_slot') in (slot, 'slot-1')):
            if sv.get('retry_step') is None:
                return 'clear'
            # A successful native recovery can leave the same historical
            # marker behind. Do not normalize it here; the owned retry must
            # also have observed the original occupied failed state.
            if (sv.get('retry_step') == 'QDE_004_009_' + slot[4:]
                    and type(retry) is int and retry >= 0 and retry % 1000 == 0):
                return 'resolved'
        return 'unknown'

    @staticmethod
    def partial_recut_failure(s, slot, counter):
        # A recut can clear the extruder path before the filament leaves the
        # Box hub. This is NOT an unloaded state. Only an owned end-of-print
        # retry can use this exact transition to request the native unload.
        hub = s['hub']
        return (CutterTension.same_slot_failure(s, slot)
                and s['sv'].get('load_retry_num') == counter
                and hub.get('box_button_state') == 0
                and hub.get('b_endstop_state') == 0 and hub.get('e_endstop_state') == 0
                and 0 <= s['hall'].get('Diameter', -1) <= 0.5)

    def end_failure_retreat_allowed(self, s, ctx, counters):
        # Delegate to PRINT_END's fresh, guarded retreat, never to the generic
        # motionless error handler. Filament sensor agreement is not required
        # to retain a known same-slot fault; no feeder action or clearing of
        # the retry marker is authorized by this predicate.
        return (ctx['mode'] == 'end' and self.retry_context(s, ctx)
                and s['hub'].get('box_button_state') == 0
                and self.same_slot_failure(s, ctx['slot'])
                and s['sv'].get('load_retry_num') in counters)

    def retry_context(self, s, ctx, parked=True):
        slot, tool, mode = ctx['slot'], ctx['tool'], ctx['mode']
        sv, h, pos, physical = s['sv'], s['head'], s['pos'], s['physical']
        source = s['end'].get('filament_source')
        lo, hi = h['axis_minimum'], h['axis_maximum']
        same_job = (self.print_identity(s) == ctx['job'] and bool(ctx['job'][0])
                    and type(ctx['job'][1]) is int and ctx['job'][1] > 0
                    and type(ctx['job'][2]) is int and 0 <= ctx['job'][2] <= ctx['job'][1])
        if not (self.retry_compatible and s['end'].get('end_unload_retry') == 1
                and source == ctx['source'] and source in ('AMS_MANAGED', 'AMS_DIRECT')
                and s['print'].get('state') == 'printing' and s['sd'].get('is_active') is True
                and s['pause'].get('is_paused') is False and same_job
                and getattr(self.gcode, 'abort_epoch', None) == ctx['epoch']
                and sv.get('box_count') == 1 and sv.get('enable_box') == 1
                and sv.get('is_tool_change') == (1 if mode == 'tool' else 0)
                and sv.get('value_t%d' % tool, 'slot%d' % tool) == slot
                and s['extruder'].get('can_extrude') is True
                and self.status('box_stepper ' + slot).get('runout_button') == 0
                and s['config']['virtual_sdcard'].get('on_error_gcode', '').strip() == '_QIDI_FAIL_CLOSED'
                and not self.busy and not self.stroke_busy
                and s['move'].get('absolute_coordinates') is True
                and all(a in h['homed_axes'] for a in 'xyz')
                and abs(pos[0]-physical[0]) < .05 and abs(pos[1]-physical[1]) < .05
                and all(lo[i] <= physical[i] <= hi[i] for i in range(3))
                and lo[0] <= 82.5 and hi[0] >= 304 and lo[1] <= 4.3 and hi[1] >= 324
                and physical[2] >= ctx['z']-.05 and physical[2] >= 5
                and physical[2]+7 <= hi[2]):
            return False
        if mode == 'end' and not (ctx['job'][1] == ctx['job'][2] and physical[2] >= 35
                                  and ctx['max_layer_z'] >= 0
                                  and pos[2]-ctx['max_layer_z'] >= 4.99):
            return False
        if mode == 'tool' and (source != 'AMS_MANAGED' or self.box.tool_change.exclude_tool):
            return False
        return not parked or (abs(pos[0]-95) <= .1 and abs(pos[1]-324) <= .1)

    def record_tool_cut(self, gcmd):
        self.tool_cut = None
        if not self.retry_compatible or self.retry_busy:
            return
        try:
            # CUT_FILAMENT is intercepted before Klipper's normal extended
            # parameter parser. Inspect the exact emitted command line, without
            # touching the raw command or assuming T has already been parsed.
            matched = re.fullmatch(r'\s*CUT_FILAMENT\s+T\s*=\s*([0-3])(?:\s*;.*)?\s*',
                                   gcmd.get_commandline(), re.I)
            if not matched:
                return
            tool = int(matched[1])
            s = self.retry_snapshot()
            slot = s['sv'].get('value_t%d' % tool, 'slot%d' % tool)
            if slot not in self.unload_originals:
                return
            ctx = dict(mode='tool', slot=slot, tool=tool, job=self.print_identity(s),
                       source=s['end'].get('filament_source'), z=s['physical'][2],
                       epoch=getattr(self.gcode, 'abort_epoch', None),
                       stamp=self.printer.get_reactor().monotonic())
            # A cut at a verified, already-lifted mid-print position is the
            # authorization for retry travel. Do not invent another lift.
            if self.retry_context(s, ctx, parked=False) and self.state_of(s, slot) == 'loaded':
                return ctx
        except Exception as error:
            logging.info('plus4 cutter retry: no tool-change context: %s', error)

    def make_unload_wrapper(self, slot, original):
        def unload(gcmd):
            ctx, self.tool_cut = self.tool_cut, None
            if self.retry_busy:
                raise gcmd.error('Nested native unload refused during cutter retry')
            if ctx is None or ctx['slot'] != slot:
                return original(gcmd)
            try:
                s = self.retry_snapshot()
                eligible = (self.printer.get_reactor().monotonic()-ctx['stamp'] <= 120
                            and self.retry_context(s, ctx) and self.state_of(s, slot) == 'loaded')
            except Exception:
                eligible = False
            if not eligible:
                return original(gcmd)
            return self.retry_unload(gcmd, original, ctx)
        return unload

    def cmd_end_unload(self, gcmd):
        slot = gcmd.get('SLOT')
        tool = gcmd.get_int('TOOL', -1)
        max_z = gcmd.get_float('MAX_LAYER_Z', -1.)
        if self.retry_busy or not self.retry_compatible or slot not in self.unload_originals or not 0 <= tool < 4:
            raise gcmd.error('End unload retry unavailable')
        native = self.gcode.create_gcode_command('EXTRUDER_UNLOAD',
                                                 'EXTRUDER_UNLOAD SLOT='+slot, {'SLOT': slot})
        original = self.unload_originals[slot]
        s = self.retry_snapshot()
        ctx = dict(mode='end', slot=slot, tool=tool, job=self.print_identity(s),
                   source=s['end'].get('filament_source'), z=s['physical'][2], max_layer_z=max_z,
                   epoch=getattr(self.gcode, 'abort_epoch', None))
        if not self.retry_context(s, ctx) or self.state_of(s, slot) != 'loaded':
            # Native behavior, including its ordinary pause, is retained.
            return original(native)
        return self.retry_unload(native, original, ctx)

    def native_unload(self, gcmd, original, ctx, defer, final_counter=None):
        # Only the first known failure (or a known final end-of-print
        # failure) may defer the literal stock PAUSE. Nested scripts and
        # unknown pauses execute immediately. On exceptions fail closed;
        # never replay motion after a motion/firmware exception.
        if not defer:
            original(gcmd)
            return False, False
        self.verify_script_hook()
        script = self.gcode.run_script_from_command
        deferred, other_pause = False, False

        def hook(command):
            nonlocal deferred, other_pause
            if command == 'PAUSE' and not deferred and not other_pause:
                try:
                    s = self.retry_snapshot()
                    known_failure = self.state_of(s, ctx['slot']) == 'failed'
                    # Only the final owned end retry may defer a same-slot
                    # partial failure with the next native retry counter.
                    partial_final = (ctx['mode'] == 'end' and final_counter is not None
                                     and self.partial_recut_failure(s, ctx['slot'], final_counter))
                    eligible = self.retry_context(s, ctx) and (known_failure or partial_final)
                except Exception:
                    eligible = False
                if eligible:
                    deferred = True
                    return None
            if isinstance(command, str) and any(line.strip().split(' ',1)[0].upper() == 'PAUSE'
                                               for line in command.splitlines()):
                other_pause = True
            # The native unload also calls stock CUT_FILAMENT on some
            # recovery paths. Release our hook while forwarding its script:
            # the independent Double Cut override can then install its own
            # temporary hook, and nested/other pauses execute normally.
            if vars(self.gcode).get('run_script_from_command') is not hook:
                raise gcmd.error('Unload script hook ownership lost')
            del self.gcode.run_script_from_command
            try:
                return script(command)
            finally:
                if 'run_script_from_command' in vars(self.gcode):
                    self.printer.invoke_shutdown('Plus4 nested script hook not restored')
                    raise gcmd.error('Nested script hook cleanup failed')
                self.gcode.run_script_from_command = hook

        try:
            self.gcode.run_script_from_command = hook
            if vars(self.gcode).get('run_script_from_command') is not hook:
                raise gcmd.error('Unload pause hook unavailable')
            original(gcmd)
        finally:
            if vars(self.gcode).get('run_script_from_command') is hook:
                del self.gcode.run_script_from_command
            else:
                self.printer.invoke_shutdown('Plus4 unload script hook changed unexpectedly')
                raise gcmd.error('Unload script hook cleanup failed')
        return deferred, other_pause

    def retry_unload(self, gcmd, original, ctx):
        if self.retry_busy:
            raise gcmd.error('Nested unload retry refused')
        self.retry_busy = True
        slot = ctx['slot']
        self.retry_last = 'checking native unload: ' + slot
        script = self.gcode.run_script_from_command
        try:
            deferred, other_pause = self.native_unload(gcmd, original, ctx, True)
            self.printer.lookup_object('toolhead').wait_moves()
            s = self.retry_snapshot()
            if s['pause'].get('is_paused') is True:
                self.retry_last = 'stock pause retained'
                return
            if other_pause:
                raise gcmd.error('Unexpected stock pause; no recut or next tool')
            if self.state_of(s, slot) != 'failed':
                if (deferred or s['sv'].get('retry_step') is not None
                        or s['sv'].get(slot) not in (0, 1)):
                    raise gcmd.error('Unload failure state not corroborated; recover manually')
                self.retry_last = 'stock unload (no eligible failure)'
                return
            if not self.retry_context(s, ctx):
                if s['pause'].get('is_paused') is True:
                    self.retry_last = 'stock pause retained'
                    return
                raise gcmd.error('Unload retry refused; recover using stock Box controls')
            failure_counter = s['sv']['load_retry_num']
            self.retry_last = 'recutting ' + slot
            logging.info('plus4 cutter retry: one %s recut for %s', ctx['mode'], slot)
            # Same released park and cutter sequence used by the existing
            # end-of-print retry. No rehome, no additional Z travel.
            script('G90\nG1 Y290 F12000\nG1 X90 Y290 F12000\nM400\nM83\nCUT_FILAMENT T=%d\nM400' % ctx['tool'])
            s = self.retry_snapshot()
            if not self.retry_context(s, ctx, parked=False):
                raise gcmd.error('Post-recut position or print context changed')
            script('MOVE_TO_TRASH SKIP_Z35=1\nM400')
            s = self.retry_snapshot()
            if not self.retry_context(s, ctx):
                raise gcmd.error('Post-recut park not verified')
            state = self.state_of(s, slot)
            if state not in ('clear', 'resolved'):
                partial = (ctx['mode'] == 'end'
                           and self.partial_recut_failure(s, slot, failure_counter))
                if state not in ('loaded', 'failed') and not partial:
                    logging.info('plus4 cutter retry: unverified post-recut state for %s: hub=%s extruder=%s hall=%s counter=%s',
                                 slot, s['hub'].get('b_endstop_state'), s['hub'].get('e_endstop_state'),
                                 s['hall'].get('Diameter'), s['sv'].get('load_retry_num'))
                    if self.end_failure_retreat_allowed(s, ctx, (failure_counter,)):
                        self.retry_last = 'post-recut state ambiguous; end retreat requested: ' + slot
                        return
                    raise gcmd.error('Post-recut filament state ambiguous; refusing second unload')
                if partial:
                    logging.info('plus4 cutter retry: post-recut extruder path clear, hub occupied; one native unload for %s', slot)
                # A completed model can leave the rear park on known final
                # failure; tool changes must retain the native second pause.
                _, other_pause = self.native_unload(gcmd, original, ctx, ctx['mode'] == 'end',
                                                     final_counter=failure_counter+1000)
                self.printer.lookup_object('toolhead').wait_moves()
                s = self.retry_snapshot()
                if other_pause and s['pause'].get('is_paused') is not True:
                    raise gcmd.error('Unexpected stock pause during retry')
                state = self.state_of(s, slot)
            if state == 'resolved' and self.retry_context(s, ctx):
                # Same corroboration as startup reconciliation, but only
                # after observing the occupied same-slot native failure and
                # then completing the owned recovery. Clear the retry code
                # last; never clear an active, different, or ambiguous fault.
                commands = []
                if s['sv'].get('last_load_slot') == slot:
                    commands.append("SAVE_VARIABLE VARIABLE=last_load_slot VALUE='\"slot-1\"'")
                commands.extend(('SAVE_VARIABLE VARIABLE=load_retry_num VALUE=0',
                                 'SAVE_VARIABLE VARIABLE=retry_step VALUE=None'))
                script('\n'.join(commands))
                s = self.retry_snapshot()
                state = self.state_of(s, slot)
            if state == 'clear' and self.retry_context(s, ctx):
                self.retry_last = 'retry verified unloaded: ' + slot
                return
            self.retry_last = 'retry not confirmed: ' + slot
            if s['pause'].get('is_paused') is True:
                return
            if state == 'failed' and self.retry_context(s, ctx):
                if ctx['mode'] == 'end':
                    # PRINT_END owns final guarded retreat and shutdown.
                    return
                script('PAUSE')
                if self.status('pause_resume').get('is_paused') is True:
                    return
            if self.end_failure_retreat_allowed(s, ctx, (failure_counter, failure_counter+1000)):
                self.retry_last = 'retry not confirmed; end retreat requested: ' + slot
                return
            raise gcmd.error('Unload retry not confirmed; next tool blocked')
        except BaseException:
            self.retry_last = 'retry aborted; stock recovery required'
            raise
        finally:
            self.retry_busy = False

    def cmd_status(self, gcmd):
        requested = gcmd.get_int('ENABLE', None, minval=0, maxval=1)
        if requested is not None:
            if self.busy or self.stroke_busy or self.retry_busy:
                raise gcmd.error('Cutter tension is busy')
            if requested and self.stroke_enabled:
                raise gcmd.error('Disable blade strokes before enabling cutter tension')
            if requested and not self.compatible:
                raise gcmd.error('Cutter tension unavailable: ' + self.reason)
            self.enabled = bool(requested)
        gcmd.respond_info('PLUS_CUTTER_TENSION compatible=%d enabled=%d last=%s reason=%s'
                          % (self.compatible, self.enabled, self.last, self.reason))

    def get_status(self, eventtime):
        return {'compatible': self.compatible, 'enabled': self.enabled,
                'last': self.last, 'reason': self.reason, 'busy': self.busy,
                'stroke_compatible': self.stroke_compatible,
                'stroke_enabled': self.stroke_enabled, 'stroke_busy': self.stroke_busy,
                'stroke_last': self.stroke_last, 'stroke_reason': self.stroke_reason,
                'retry_compatible': self.retry_compatible, 'retry_busy': self.retry_busy,
                'retry_last': self.retry_last, 'retry_reason': self.retry_reason}

    def cut_with_tension(self, raw_gcmd):
        if not self.enabled:
            self.last = 'stock (disabled)'
            return self.original(raw_gcmd)
        if self.busy:
            raise self.printer.command_error('Nested CUT_FILAMENT refused')
        fallback = None
        try:
            slot = self.box.get_value_by_key('last_load_slot', 'slot-1')
            if (self.box.get_value_by_key('enable_box', 0) != 1 or
                    self.box.get_value_by_key('slot_sync', 'slot-1') != slot or
                    not isinstance(slot, str) or not re.fullmatch(r'slot[0-3]', slot) or
                    self.box.tool_change.exclude_tool):
                fallback = 'no eligible synced slot'
            else:
                stepper = self.printer.lookup_object('box_stepper ' + slot)
                self.verify_stepper(stepper)
                delay = sys.modules[type(stepper).__module__].DISABLE_DELAY
                if delay != 0.05:
                    raise ValueError('unexpected feeder disable delay')
                toolhead = self.printer.lookup_object('toolhead')
                if not callable(toolhead.wait_moves):
                    raise ValueError('toolhead wait_moves unavailable')
        except Exception as error:
            self.enabled = False
            fallback = 'preflight failed'
            logging.warning('plus4_cutter_tension: disabled: %s', error)
        if fallback:
            self.last = 'stock (' + fallback + ')'
            return self.original(raw_gcmd)

        move = stepper.do_move
        disable = stepper.disable_stepper
        armed = False
        deferred = False
        needs_release = False
        self.busy = True

        def tracked_move(distance, speed, accel=50):
            nonlocal armed, needs_release
            # Only the exact verified stock cutter pull may arm the hook.
            armed = False
            matching = (distance, speed, accel) == (-35, 50, 50)
            if matching:
                needs_release = True
            result = move(distance, speed, accel)
            armed = matching
            return result

        def defer_disable():
            nonlocal armed, deferred, needs_release
            if armed and not deferred:
                armed = False
                # Stock disable_stepper also synchronizes the feeder dwell
                # with the toolhead queue. Preserve that timing, omit only
                # motor_disable, and finish the pending pull before cutting.
                stepper.dwell(delay)
                stepper.sync_print_time()
                toolhead.wait_moves()
                deferred = True
                return None
            # Do not suppress any additional disable calls.
            result = disable()
            needs_release = False
            return result

        try:
            stepper.do_move = tracked_move
            stepper.disable_stepper = defer_disable
            if (stepper.do_move is not tracked_move or
                    stepper.disable_stepper is not defer_disable):
                raise ValueError('instance hooks not writable')
            result = self.original(raw_gcmd)
            if deferred and needs_release:
                # Stock command only queues its final blade-release move.
                # Wait for physical completion before releasing the motor.
                toolhead.wait_moves()
                self.last = 'held through cutter: ' + slot
            elif deferred:
                self.last = 'stock (additional disable during cut)'
                self.enabled = False
            else:
                self.last = 'stock (no matching pull/disable)'
            return result
        except BaseException:
            self.enabled = False
            self.last = 'error (override disabled)'
            raise
        finally:
            try:
                # Restore only our own temporary attributes.
                if vars(stepper).get('do_move') is tracked_move:
                    del stepper.do_move
                if vars(stepper).get('disable_stepper') is defer_disable:
                    del stepper.disable_stepper
                if needs_release:
                    disable()
                    logging.info('plus4_cutter_tension: feeder released: %s', slot)
            except BaseException:
                self.enabled = False
                self.last = 'error (release failed)'
                logging.exception('plus4_cutter_tension: cleanup failed')
                self.printer.invoke_shutdown('Plus4 cutter tension cleanup failed')
                raise
            finally:
                self.busy = False


def load_config(config):
    return CutterTension(config)
