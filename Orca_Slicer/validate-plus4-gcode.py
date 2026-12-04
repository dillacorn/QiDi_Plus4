#!/usr/bin/env python3
"""Reject known unsafe Plus4 bed-purge duplication; never modify G-code."""
import argparse
import re
import sys
from pathlib import Path

BEGIN = '; PLUS4_STARTUP_PURGE_BEGIN'
END = '; PLUS4_STARTUP_PURGE_END'
LAYER = {';LAYER_CHANGE', ';CHANGE_LAYER', ';BEFORE_LAYER_CHANGE'}
STARTS = {(55., 3.), (3., 25.), (55., 302.), (302., 25.)}


def validate(path):
    errors = []
    inside = False
    begins = ends = 0
    layer_seen = False
    candidate = None
    with Path(path).open(encoding='utf-8-sig', errors='strict') as stream:
        for number, raw in enumerate(stream, 1):
            line = raw.strip()
            if line.startswith('; filament_start_gcode ='):
                if 'first_layer_print_' in line and 'G1 Z0.28' in line:
                    errors.append(f'line {number}: stale embedded filament startup purge')
            if line == BEGIN:
                begins += 1
                if inside or layer_seen or begins != 1:
                    errors.append(f'line {number}: unexpected startup purge begin')
                inside = True
                candidate = None
            elif line == END:
                ends += 1
                if not inside or layer_seen:
                    errors.append(f'line {number}: unexpected startup purge end')
                inside = False
                candidate = None
            elif line in LAYER:
                layer_seen = True
                if inside:
                    errors.append(f'line {number}: layer begins inside startup purge')
            code = line.partition(';')[0].strip().upper()
            if not re.match(r'^G0?[01](?:\s|$)', code):
                continue
            words = {k: float(v) for k, v in re.findall(r'([XYZEF])\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))', code)}
            if candidate is not None and (words.get('X'), words.get('Y')) in STARTS:
                if not inside or layer_seen:
                    errors.append(f'line {candidate}: bed-level purge outside startup block (XY at line {number})')
            candidate = number if words.get('Z') == 0.28 and words.get('F') == 1200 and 'X' not in words and 'Y' not in words else None
    if begins != 1 or ends != 1 or inside:
        errors.append(f'expected exactly one complete startup purge block; found {begins} begin, {ends} end')
    if not layer_seen:
        errors.append('no recognized layer boundary; cannot validate this file')
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('gcode', type=Path)
    args = parser.parse_args()
    try:
        errors = validate(args.gcode)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f'PLUS4 PURGE CHECK FAILED: {exc}', file=sys.stderr)
        return 1
    if errors:
        print('PLUS4 PURGE CHECK FAILED: do not print', file=sys.stderr)
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print('PLUS4 PURGE CHECK PASSED (known duplicate purge pattern only)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
