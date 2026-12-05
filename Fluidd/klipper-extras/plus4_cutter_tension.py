# Optional cutter-only override for the verified stock QIDI Box build.
# No additional feeder movement: retain the stock pull and defer its disable.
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
            logging.warning('plus4_cutter_tension: stock cutting retained: %s', error)
            return
        self.compatible = True
        self.enabled = self.requested
        self.reason = 'verified firmware and stock handler'
        logging.info('plus4_cutter_tension: ready, enabled=%s', self.enabled)

    def cmd_status(self, gcmd):
        requested = gcmd.get_int('ENABLE', None, minval=0, maxval=1)
        if requested is not None:
            if self.busy:
                raise gcmd.error('Cutter tension is busy')
            if requested and not self.compatible:
                raise gcmd.error('Cutter tension unavailable: ' + self.reason)
            self.enabled = bool(requested)
        gcmd.respond_info('PLUS_CUTTER_TENSION compatible=%d enabled=%d last=%s reason=%s'
                          % (self.compatible, self.enabled, self.last, self.reason))

    def get_status(self, eventtime):
        return {'compatible': self.compatible, 'enabled': self.enabled,
                'last': self.last, 'reason': self.reason, 'busy': self.busy}

    def cut(self, raw_gcmd):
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
