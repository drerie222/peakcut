"""Where the webcam is in a gaming stream.

The webcam is found by the one thing a webcam always has and a game almost never has: a straight
border that stays in the same place in every frame.

Runs against the code directly, with its own empty data folder."""
import os, shutil, subprocess, sys, tempfile
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-facecam-")
sys.path.insert(0, ".")
from studio import facecam, render
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)

work = tempfile.mkdtemp(prefix="pc-facecam-work-")
FRAMES = "100"          # four seconds at 25 frames. Noise does not compress, so the picture stays small.
# The same seed and one encoder thread every time. Without them the picture is a new random draw on
# every run, and a busy machine may give the encoder a different number of threads, so the edge can
# land a pixel further away than the check allows.
NOISE = "nullsrc=s=1280x720:r=25,noise=all_seed=7:alls=24:allf=t"


def make(name, extra, where="0:0"):
    """A video with a moving background and one still box in it.

    The background is noise, which never repeats, so the only straight line that stays in the
    same place is the edge of the box."""
    path = os.path.join(work, name)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-threads", "1",
                    "-f", "lavfi", "-i", NOISE,
                    "-f", "lavfi", "-i", extra,
                    "-filter_complex", f"[0:v][1:v]overlay={where}[v]", "-map", "[v]",
                    "-frames:v", FRAMES, "-threads", "1",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path], check=True)
    return path


try:
    # ---- a webcam in the top-left: a still, lit box
    cam = make("cam.mp4", "color=c=0xC08050:size=300x170:rate=25")
    box = facecam.detect(cam)
    check("a webcam in the top-left is found", (box or {}).get("corner"), "top-left")
    # the border lies between two pixels, so the box is a pixel short of the drawn one
    check("its size is right", abs((box or {}).get("w", 0) - 300) <= 1, True)
    check("its height is right", abs((box or {}).get("h", 0) - 170) <= 1, True)
    check("it is sure of it", (box or {}).get("conf"), "high")

    # ---- the same box in the bottom-right corner: it touches the right edge and the bottom edge
    cam_br = make("cam_br.mp4", "color=c=0xC08050:size=300x170:rate=25", where="980:550")
    box = facecam.detect(cam_br)
    check("a webcam in the bottom-right is found too", (box or {}).get("corner"), "bottom-right")
    check("its position is right", abs((box or {}).get("x", 0) - 980) <= 1, True)
    check("it starts at the bottom edge of the picture", abs((box or {}).get("y", 0) - 550) <= 2, True)
    check("the bottom corner is not grown past the webcam", abs((box or {}).get("h", 0) - 170) <= 2, True)

    # ---- the same box on the right edge, with the game still visible under it.
    # The frame edge is not a border. The gap must stay outside the box.
    cam_gap = make("cam_gap.mp4", "color=c=0xC08050:size=300x170:rate=25", where="980:500")
    box = facecam.detect(cam_gap)
    check("a webcam on the right edge, short of the bottom, is not called a corner",
          (box or {}).get("corner"), "right")
    check("that gap is not swallowed",
          abs((box or {}).get("y", 0) - 500) <= 2 and abs((box or {}).get("h", 0) - 170) <= 2, True)

    # ---- a video with no webcam in it: nothing that stays still, so nothing is found
    plain = os.path.join(work, "plain.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-threads", "1", "-f", "lavfi", "-i", NOISE, "-frames:v", FRAMES,
                    "-threads", "1", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", plain], check=True)
    check("a video with nothing still in it finds no webcam", (facecam.detect(plain) or {}).get("conf", "none"), "none")

    # Low-contrast game regions can flicker along strong lines without a lasting webcam border.
    flicker = os.path.join(work, "flicker.mp4")
    stripes = "nullsrc=s=320x180:r=6,geq=lum='128+pow(-1,N)*3*(gt(X,79)+gt(Y,44))':cb=128:cr=128"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-threads", "1", "-f", "lavfi", "-i", stripes, "-frames:v", "24",
                    "-threads", "1", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", flicker], check=True)
    check("flickering lines do not make a webcam border", facecam.detect(flicker), None)

    # ---- a file that cannot be read must not stop a job
    check("a file that cannot be read gives nothing, not an error",
          facecam.detect(os.path.join(work, "nope.mp4")), None)

    # ---- the job hands the webcam on to the render
    from studio import jobs
    job = {"source_path": cam}
    box = jobs._facecam(job)
    check("the job finds the webcam for its clips", bool(box), True)
    check("the job keeps it on the job", "facecam" in job, True)
    check("the box is the right size",
          box is not None and abs(box[2] - 300) <= 1 and abs(box[3] - 170) <= 1, True)
    check("a job with no video finds no webcam", jobs._facecam({"source_path": os.path.join(work, "nope.mp4")}), None)

    # ---- a webcam that is square and runs along one edge, not into a corner
    sq = make("cam_sq.mp4", "color=c=0xC08050:size=360x355:rate=25", where="920:165")
    box = facecam.detect(sq)
    check("a square webcam along an edge is found", (box or {}).get("corner"), "right")
    check("it starts where the picture starts", abs((box or {}).get("x", 0) - 920) <= 3, True)
    check("it is as tall as the picture", abs((box or {}).get("h", 0) - 355) <= 6, True)

    # ---- one frame goes to the AI, and its answer is measured again before it is used
    def say(looked, box=None):
        return lambda jpeg: {"looked": looked, "box": box}

    box = facecam.detect(sq, ask=say(True, (0.71, 0.22, 0.29, 0.44)))      # rough, as a model gives it
    check("the box the AI suggests is put onto the borders", abs((box or {}).get("x", 0) - 920) <= 3, True)
    check("a rough box is corrected to the picture's real size", abs((box or {}).get("h", 0) - 355) <= 6, True)
    check("it is still sure of it", (box or {}).get("conf"), "high")
    check("the AI saying there is no webcam is believed", facecam.detect(sq, ask=say(True, None)), None)
    box = facecam.detect(sq, ask=say(True, (0.02, 0.02, 0.06, 0.06)))      # a box on nothing at all
    check("a box that lands on nothing is thrown away and the search carries on",
          abs((box or {}).get("x", 0) - 920) <= 3, True)
    box = facecam.detect(sq, ask=say(False))                              # a model that only reads text
    check("a model that cannot look at pictures changes nothing", abs((box or {}).get("x", 0) - 920) <= 3, True)
    check("a model hint still needs a lasting border",
          facecam.detect(flicker, ask=say(True, (0.0, 0.0, 0.25, 0.25))), None)

    # ---- what the model's one line is turned into
    from unittest.mock import patch
    from studio import brain, ai as _ai
    with patch.object(_ai, "see", return_value=("CAME x=71% y=20% w=29% h=38%", 0, 0)):
        got = brain.look_for_facecam(b"jpeg")
    check("the box in the model's answer is read", [round(v, 2) for v in (got["box"] or ())],
          [0.71, 0.20, 0.29, 0.38])
    with patch.object(_ai, "see", return_value=("NO CAM", 0, 0)):
        check("'no cam' is read as no webcam", brain.look_for_facecam(b"jpeg"), {"looked": True, "box": None})
    with patch.object(_ai, "see", return_value=("I am a text model.", 0, 0)):
        check("an answer that is neither is not believed", brain.look_for_facecam(b"jpeg")["looked"], False)

    # ---- the layout: full gameplay plus a separate, bounded facecam
    f = render._filter("gameplay", 1920, [0, 0, 300, 170])
    check("the entire game fits in the portrait layout", "scale=1080:660:force_original_aspect_ratio=decrease" in f, True)
    check("the webcam is cropped out of the source", "crop=300:170:0:0" in f, True)
    check("the webcam is enlarged separately from the game", "scale=640:384:force_original_aspect_ratio=decrease" in f, True)
    check("without a webcam the gameplay remains uncropped",
          "force_original_aspect_ratio=decrease" in render._filter("gameplay", 1920, None), True)
    check("the layout is offered to the user", "gameplay" in render.LAYOUTS, True)
    _, _, hook_y, caption_y = render.geometry(1920, 1080, "gameplay")
    check("the heading stays above even the tallest facecam", hook_y < 520 - 384 / 2, True)
    check("the captions stay below the gameplay region", caption_y > 1060 + 660 / 2, True)
    check("the centre crop retains its existing heading position", render.geometry(1920, 1080, "crop")[2], 300)
finally:
    shutil.rmtree(work, ignore_errors=True)      # the pictures are big; they must not be left behind

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
