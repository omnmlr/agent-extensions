# Investigate a parcel quote from a recording

A local shop's toy quote screen has two services and no backend. The
report is simply: “I chose Express for a 2 kg parcel, but the quote
looked wrong.” Start from the pixels, not the fixture's source comments.
All names, prices, interactions and media are generated for this example.

## 1. Generate and inspect the report

Use an installed build with Perception's `--review-pack`, FFmpeg/ffprobe,
Python with Pillow, and the DejaVu Sans font. Use a trusted local scratch
folder; the commands create fresh subdirectories.

```sh
example="$PWD/examples/perception-parcel"
scratch=$(mktemp -d)
python "$example/record_replay.py" "$scratch/broken"
agent-extensions perception watch "$scratch/broken/case.mkv" \
  --timeline --seconds 4.5 --frames 6 --review-pack --output "$scratch/broken-review"
```

The video is a **headless replay of the actual sample app's input
dispatcher and renderer**, not an OS screen recorder, browser recording,
model analysis or user session. The desktop UI is optional:
`python "$example/app.py"` opens the same renderer and dispatcher in
Tk. Click a choice and Get quote, or press 1/2 and Return. The replay
itself needs neither Tk nor a display server.

Open `overview.png` and `review.json` in `broken-review`. The pack finds
a localized change in the approximate 64 × 36 grid box
`[32, 24, 56, 30]` (right-side result card), between frames F03 at
**2.00 s** and F04 at **2.25 s** in the observed Linux fixture. For
typing-sized detail inspect F04's original PNG (listed in the index).
It shows **Express selected**, with **Ground / $8.00** in the result.
The sampling bracket is not proof of the exact click time, and the
pack did not read the labels or infer causality. Verify its index
against the successful command's digest as for other review packs.

## 2. Check a hypothesis in code

The juxtaposition suggests the result calculation received the default
service instead of the chosen one. The visual evidence cannot decide
whether the cause is UI state, calculation, or rendering. Trace
`app.py:click` to `quote_form.py:QuoteForm.submit` before changing
anything. `select()` records the choice; `submit()` passes a hard-coded
Ground to the independent `pricing.py` calculation.

```sh
python "$example/check_quote.py"  # expected red: Express gets Ground / 800 cents
mkdir "$scratch/fixed-src"
cp "$example/"*.py "$scratch/fixed-src/"
(cd "$scratch/fixed-src" && patch -p1 < "$example/fix.patch" && python check_quote.py)
python "$scratch/fixed-src/record_replay.py" "$scratch/fixed"
agent-extensions perception watch "$scratch/fixed/case.mkv" \
  --timeline --seconds 4.5 --frames 6 --review-pack --output "$scratch/fixed-review"
```

The test independently checks both price rules and the selected service
through the real form. After the one-line change it passes for both
services. The second review still finds a change in the same bracket:
it now shows **Express / $20.00**. Change detection alone cannot tell
a correct result from a wrong one. There is no audio in either clip
and no claim of automatic semantic debugging or provider execution.
