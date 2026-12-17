"""Render code.py's animations on the desktop, as the LED panel shows them.

Examples (run from the repo root):
  python3 tools/preview.py peru                      # contact sheet of one 5-min cycle
  python3 tools/preview.py space --at 60 90 125      # single frames at those seconds
  python3 tools/preview.py rain --anim 0 8           # animated PNG (open in a browser)
  python3 tools/preview.py peru --brightness 3       # see a dimmer setting
  python3 tools/preview.py peru --utc 2026-07-04T23:30  # clock at a given UTC time

Output goes to previews/ (git-ignored). Times are seconds after boot.
"""

import argparse
import calendar
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=sim.MODES)
    ap.add_argument("--at", type=float, nargs="+", metavar="T", help="save single frames at these times")
    ap.add_argument("--sheet", type=float, nargs=3, metavar=("START", "END", "STEP"),
                    help="contact sheet from START to END every STEP seconds (default 0 300 25)")
    ap.add_argument("--anim", type=float, nargs=2, metavar=("START", "END"), help="animated PNG")
    ap.add_argument("--fps", type=float, default=12, help="animation frame rate (default 12)")
    ap.add_argument("--brightness", type=int, default=10, choices=range(1, 11), metavar="1-10")
    ap.add_argument("--utc", help="UTC time at boot, e.g. 2026-07-04T23:30 (default: now)")
    ap.add_argument("--cell", type=int, default=10, help="pixels per LED in single frames")
    ap.add_argument("--out", default=os.path.join(sim.REPO, "previews"))
    args = ap.parse_args()

    if not (args.at or args.sheet or args.anim):
        args.sheet = [0, 300, 25]
    utc = calendar.timegm(time.strptime(args.utc, "%Y-%m-%dT%H:%M")) if args.utc else None

    captures = list(args.at or [])
    if args.sheet:
        start, end, step = args.sheet
        n = int((end - start) / step) + 1
        sheet_times = [round(start + i * step, 3) for i in range(n)]
        captures += sheet_times
    if args.anim:
        start, end = args.anim
        anim_times = [round(start + i / args.fps, 3) for i in range(int((end - start) * args.fps) + 1)]
        captures += anim_times
    captures = sorted(set(captures))

    result = sim.run(args.mode, args.brightness, captures=captures, utc_start=utc)
    frames = dict(result.frames)
    os.makedirs(args.out, exist_ok=True)
    tag = "{}_b{}".format(args.mode, args.brightness)
    written = []

    for t in args.at or []:
        path = os.path.join(args.out, "{}_t{:g}.png".format(tag, t))
        sim.led_canvas(frames[round(t, 3)], args.cell).save(path)
        written.append(path)
    if args.sheet:
        path = os.path.join(args.out, "{}_sheet.png".format(tag))
        sim.contact_sheet([frames[t] for t in sheet_times], ["T={:g}S".format(t) for t in sheet_times]).save(path)
        written.append(path)
    if args.anim:
        path = os.path.join(args.out, "{}_anim.png".format(tag))
        sim.save_animation(path, [sim.led_canvas(frames[t], 6) for t in anim_times], int(1000 / args.fps))
        written.append(path)

    for line in result.log.strip().splitlines():
        print("  board:", line)
    for path in written:
        print(path)


if __name__ == "__main__":
    main()
