"""Grab what the live panel is showing, over Wi-Fi, as an image.

Reads the board's /frame endpoint (the raw RGB565 framebuffer) and renders it
the same way preview.py does.

  python3 tools/snap.py --host 192.168.1.50              # one frame
  python3 tools/snap.py --host 192.168.1.50 --count 8 --interval 2   # sheet + animation

The host can also come from the MATRIX_HOST environment variable.
Output goes to snapshots/ (git-ignored).
"""

import argparse
import os
import struct
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim  # noqa: E402


def grab(host, swap=False):
    with urllib.request.urlopen("http://{}/frame".format(host), timeout=10) as r:
        data = r.read()
    if len(data) != sim.W * sim.H * 2:
        raise SystemExit("unexpected reply ({} bytes): {!r}".format(len(data), data[:120]))
    return list(struct.unpack("{}{}H".format(">" if swap else "<", sim.W * sim.H), data))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=os.environ.get("MATRIX_HOST"), help="board IP or hostname")
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--interval", type=float, default=1.0, help="seconds between frames")
    ap.add_argument("--swap", action="store_true", help="byte-swap pixels if colors look wrong")
    ap.add_argument("--cell", type=int, default=10)
    ap.add_argument("--out", default=os.path.join(sim.REPO, "snapshots"))
    args = ap.parse_args()
    if not args.host:
        ap.error("give --host or set MATRIX_HOST")

    os.makedirs(args.out, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    frames, times = [], []
    for i in range(args.count):
        if i:
            time.sleep(args.interval)
        frames.append(grab(args.host, args.swap))
        times.append(time.strftime("%H:%M:%S"))

    if args.count == 1:
        path = os.path.join(args.out, "snap_{}.png".format(stamp))
        sim.led_canvas(frames[0], args.cell).save(path)
        print(path)
    else:
        sheet = os.path.join(args.out, "snap_{}_sheet.png".format(stamp))
        sim.contact_sheet(frames, times).save(sheet)
        anim = os.path.join(args.out, "snap_{}_anim.png".format(stamp))
        sim.save_animation(anim, [sim.led_canvas(f, 6) for f in frames], int(args.interval * 1000))
        print(sheet)
        print(anim)


if __name__ == "__main__":
    main()
