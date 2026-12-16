"""Record app-handler replay as lossless MKV; not an OS screen recording."""

import argparse
from pathlib import Path
import subprocess

from app import SIZE, click, render
from quote_form import QuoteForm


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New private output directory")
    target = parser.parse_args().output.resolve()
    target.mkdir(mode=0o700)
    form = QuoteForm()
    width, height = SIZE
    # Each event goes through the actual application's hit testing and controller.
    steps = [(None, 25), ((230, 151), 20), ((85, 240), 45)]
    with (target / "case.mkv").open("xb") as sink:
        encoder = subprocess.Popen([
            "ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-video_size", f"{width}x{height}", "-framerate", "20", "-i", "pipe:0",
            "-an", "-threads", "1", "-c:v", "ffv1", "-f", "matroska", "-live", "1", "pipe:1",
        ], stdin=subprocess.PIPE, stdout=sink)
        try:
            with encoder.stdin as frames:
                for point, count in steps:
                    if point is not None:
                        click(form, *point)
                    frame = render(form).tobytes()
                    for _ in range(count):
                        frames.write(frame)
            if encoder.wait(timeout=15):
                raise SystemExit("encoder failed")
        finally:
            if encoder.poll() is None:
                encoder.kill()
                encoder.wait()


if __name__ == "__main__":
    main()
