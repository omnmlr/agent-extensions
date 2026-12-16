"""Generate a static-frame recording of a deliberately faulty local UI.

This evidence fixture is not an app capture API. Pillow, DejaVu Sans and
FFmpeg are optional benchmark dependencies, never runtime dependencies.
"""
import argparse
import pathlib
import subprocess
from PIL import Image, ImageDraw, ImageFont

def save_record(form, *, corrected):
    # The UI writes the memo key. The old handler checks the wrong field.
    key = "memo" if corrected else "message"
    return "FAILED" if not form.get(key, "").strip() else "SAVED"

def render(status, path):
    canvas = Image.new("RGB", (640, 360), "#101829")
    draw = ImageDraw.Draw(canvas)
    def font(size):
        return ImageFont.truetype("DejaVuSans.ttf", size)

    draw.rounded_rectangle((48, 40, 592, 320), radius=20, fill="#243149")
    draw.text((84, 76), "Invoice note", fill="white", font=font(32))
    draw.text((84, 134), "Customer memo", fill="#bcc9dc", font=font(17))
    draw.rounded_rectangle((84, 161, 556, 212), radius=8, fill="#e5e9f3")
    draw.text((102, 173), "Deliver next Friday", fill="#26344c", font=font(19))
    draw.rounded_rectangle((84, 247, 197, 284), radius=7, fill="#456ce0")
    draw.text((116, 256), "Save", fill="white", font=font(17))
    draw.rounded_rectangle((408, 245, 568, 300), radius=7,
                           fill="#fecc40" if status == "FAILED" else "#273955")
    draw.text((429, 260), status, fill="#142847" if status == "FAILED" else "white",
              font=font(22))
    canvas.save(path)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=pathlib.Path, help="New output folder")
    parser.add_argument("--corrected", action="store_true")
    args = parser.parse_args()
    folder = args.output
    folder.mkdir(mode=0o700, exist_ok=False)
    state = {"memo": "Deliver next Friday"}
    render("READY", folder / "before.png")
    render(save_record(state, corrected=args.corrected), folder / "after.png")
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error",
        "-loop", "1", "-framerate", "20", "-t", "2.25", "-i", str(folder / "before.png"),
        "-loop", "1", "-framerate", "20", "-t", "3.75", "-i", str(folder / "after.png"),
        "-f", "lavfi", "-i",
        r"aevalsrc=if(between(t\,2.16\,2.24)\,0.5*sin(2*PI*500*t)\,0):d=6:s=16000",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map", "[v]", "-map", "2:a", "-c:v", "ffv1", "-threads", "1",
        "-c:a", "pcm_s16le", str(folder / "case.mkv"),
    ], check=True, timeout=30)


if __name__ == "__main__":
    main()
