"""Screencast videos of a web app for slides, sharp when zoomed, with a camera that follows the action.

Playwright's own video records at CSS pixels whatever the device scale factor, so a crop of it is blurred. This
records Chrome's screencast instead, which sends frames at device pixels, and assembles the video afterwards:

    ctx = browser.new_context(viewport={'width': 1600, 'height': 1000}, device_scale_factor=2)
    pg = ctx.new_page(); ...                       # set up off camera
    rec = Recorder(pg, out)                        # frames start here
    start = time.time(); rec.full()
    rec.focus_rect((x, y, w, h))                   # from now on look at this CSS rect (16:10 box around it)
    ...
    end = time.time(); rec.stop()
    assemble(out, out + '/clip.mp4', start, end)   # 25 fps, each frame cropped to the camera and scaled

The camera eases to each new box over `move` seconds, and goes out to the full view and back in when the new box is
far from the last. Needs Pillow and ffmpeg.
"""
import base64
import json
import os
import subprocess
import time

VW, VH = 1600, 1000
FULL = (0, 0, VW, VH)


def fit_box(x, y, w, h, min_w=820, pad=40, vw=VW, vh=VH):
    """The box of the viewport's aspect around a CSS rect (padded), at least min_w wide, kept inside the viewport."""
    aspect = vw / vh
    pw, ph = w + 2 * pad, h + 2 * pad
    bw = max(min_w, pw, ph * aspect)
    if bw >= vw: return (0, 0, vw, vh)
    bh = bw / aspect
    cx, cy = x + w / 2, y + h / 2
    return (min(max(cx - bw / 2, 0), vw - bw), min(max(cy - bh / 2, 0), vh - bh), bw, bh)


def _ease(u): return u * u * (3 - 2 * u)


def _lerp(a, b, u): return [p + (q - p) * u for p, q in zip(a, b)]


def _far(a, b, full):
    """Whether the camera should go out and back in between two boxes: neither is the full view, and the centre
    moves by more than about half the first box."""
    if list(a) == list(full) or list(b) == list(full): return False
    ca = (a[0] + a[2] / 2, a[1] + a[3] / 2); cb = (b[0] + b[2] / 2, b[1] + b[3] / 2)
    return abs(ca[0] - cb[0]) > 0.45 * a[2] or abs(ca[1] - cb[1]) > 0.45 * a[3]


def _toward(a, b, t0, t, move, full):
    if _far(a, b, full):
        u = (t - t0) / (2 * move)
        if u >= 1: return list(b)
        return _lerp(a, full, _ease(u * 2)) if u < .5 else _lerp(full, b, _ease(u * 2 - 1))
    u = (t - t0) / move
    return list(b) if u >= 1 else _lerp(a, b, _ease(u))


def camera(marks, t, move=1.0, full=FULL):
    """The camera's box at time t, from marks [(time, box), ...] in time order; the full view before the first."""
    full = list(full); here, target, t0 = full, full, None
    for tm, box in marks:
        if tm > t: break
        here = _toward(here, target, t0, tm, move, full) if t0 is not None else target
        target, t0 = list(box), tm
    return _toward(here, target, t0, t, move, full) if t0 is not None else target


class Recorder:
    """Records a page's screencast frames (at device pixels) and the camera marks, into `out`."""

    def __init__(self, pg, out, quality=92):
        self.out = out
        os.makedirs(os.path.join(out, 'frames'), exist_ok=True)
        size = pg.viewport_size; dsf = pg.evaluate('devicePixelRatio')
        self.full_box = (0, 0, size['width'], size['height'])
        self.frames, self.marks = [], []
        self.cdp = pg.context.new_cdp_session(pg)
        self.cdp.on('Page.screencastFrame', self._frame)
        self.cdp.send('Page.startScreencast', {'format': 'jpeg', 'quality': quality,
                                               'maxWidth': round(size['width'] * dsf), 'maxHeight': round(size['height'] * dsf)})

    def _frame(self, ev):
        path = os.path.join(self.out, 'frames', f'{len(self.frames):06d}.jpg')
        with open(path, 'wb') as f: f.write(base64.b64decode(ev['data']))
        self.frames.append((ev['metadata'].get('timestamp') or time.time(), path))
        try: self.cdp.send('Page.screencastFrameAck', {'sessionId': ev['sessionId']})
        except Exception: pass

    def focus(self, box): self.marks.append((time.time(), list(box)))

    def focus_rect(self, rect, **kw):
        self.focus(fit_box(*rect, vw=self.full_box[2], vh=self.full_box[3], **kw))

    def full(self): self.focus(self.full_box)

    def stop(self):
        try: self.cdp.send('Page.stopScreencast')
        except Exception: pass
        with open(os.path.join(self.out, 'rec.json'), 'w') as f:
            json.dump({'frames': self.frames, 'marks': self.marks, 'full': self.full_box}, f)


def assemble(out, mp4, start, end, fps=25, size=None, move=1.0):
    """Writes the recording in `out` between two times as a video: the latest frame at each tick, cropped to the
    camera and scaled to `size` (default the viewport's CSS size)."""
    from PIL import Image
    with open(os.path.join(out, 'rec.json')) as f: rec = json.load(f)
    frames, marks, full = rec['frames'], rec['marks'], rec['full']
    size = size or (full[2], full[3])
    ff = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
                           '-s', f'{size[0]}x{size[1]}', '-r', str(fps), '-i', '-', '-c:v', 'libx264', '-crf', '20',
                           '-pix_fmt', 'yuv420p', '-movflags', '+faststart', mp4], stdin=subprocess.PIPE)
    i, cur, img, scale = 0, None, None, 1
    for k in range(int((end - start) * fps)):
        t = start + k / fps
        while i + 1 < len(frames) and frames[i + 1][0] <= t: i += 1
        if frames[i][1] != cur:
            cur = frames[i][1]; img = Image.open(cur).convert('RGB'); scale = img.width / full[2]
        x, y, w, h = camera(marks, t, move, full)
        box = (round(x * scale), round(y * scale), round((x + w) * scale), round((y + h) * scale))
        ff.stdin.write(img.crop(box).resize(size, Image.LANCZOS).tobytes())
    ff.stdin.close(); ff.wait()
    return mp4
