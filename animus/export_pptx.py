"""
Convert a built deck to PowerPoint, laid out as the browser draws it.

    python -m animus.export_pptx dist/deck.html dist/deck.pptx [--scheme light|dark] [--scale 2] [--final-only]

Each slide is opened headless at 1280x720 and rebuilt from what is on screen, once before its first click and again
after each click (fragments, overlays, presets), so a click becomes the next .pptx slide. Plain slides show the same
in desktop PowerPoint, PowerPoint for the web and LibreOffice, with no animation to set up. --final-only gives one
.pptx slide per deck slide, at its last click. Each slide becomes:

- text (headings, paragraphs, list items, captions, labels) as editable text boxes, with their fonts, sizes, colours
  and bold or italic runs;
- tables as native PowerPoint tables;
- panels with a background colour (cards, callouts) as rectangles;
- images, live figures (SVG plots), equations and canvases as pictures, taken from the rendered page;
- videos as embedded movies, with their current frame as the poster;
- the slide's background image or colour;
- the speaker notes (`aside.notes`), followed by the slide's guide text.

Needs Playwright with Chromium, python-pptx and ffmpeg. Fonts are mapped to Office cloud fonts (OFFICE_FONTS), which
PowerPoint for the web, desktop PowerPoint and LibreOffice (as the metric-compatible Liberation fonts) all draw at the same width; --keep-fonts keeps the CSS names.
"""
import argparse
import base64
import io
import subprocess
import tempfile
import re
import sys
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Pt

sys.path.insert(0, str(Path(__file__).resolve().parent / "checks"))
from common import step_fragments  # noqa: E402

PX = 9525  # EMU per CSS pixel: a 1280x720 canvas is a 13.333 x 7.5 inch slide
# The deck's web fonts, mapped to fonts every PowerPoint has, including PowerPoint for the web, which cannot use a font
# installed on the computer. Arial and Liberation Sans share metrics, so a LibreOffice render previews the layout.
OFFICE_FONTS = {"Space Grotesk": "Arial", "Public Sans": "Arial", "JetBrains Mono": "Consolas"}
ALIGN = {"left": PP_ALIGN.LEFT, "start": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT,
         "end": PP_ALIGN.RIGHT, "justify": PP_ALIGN.JUSTIFY}

# What is on the current slide, in slide pixels. Rasters get a data-xp index to screenshot them by.
EXTRACT = r"""() => {
  const s = deck.getCurrentSlide(), sc = deck.getScale(), R = s.getBoundingClientRect();
  for (const e of document.querySelectorAll("[data-xp]")) delete e.dataset.xp;
  const box = (q) => ({ x: (q.left - R.left) / sc, y: (q.top - R.top) / sc, w: q.width / sc, h: q.height / sc });
  const cs = (e) => getComputedStyle(e);
  const shown = (e) => { for (let a = e; a && a !== s.parentElement; a = a.parentElement) { const c = cs(a);
    if (c.display === "none" || c.visibility === "hidden" || +c.opacity === 0) return false; } return true; };
  const SKIP = "aside.notes, .guide, .guide-q, dl.tips, .fragment.preset, script, style";
  const skipped = (e) => !!e.closest(SKIP);
  const RASTER = "img, .plot, mjx-container, canvas, svg";
  const out = { id: s.id, rects: [], rasters: [], videos: [], tables: [], texts: [] };
  const bgEl = deck.getSlideBackground(deck.getIndices().h, deck.getIndices().v);
  const bgc = bgEl && bgEl.querySelector(".slide-background-content");
  const bimg = bgc ? cs(bgc).backgroundImage : "none";
  out.bgImage = bimg && bimg.startsWith("url(") ? bimg.slice(4, -1).replace(/^"|"$/g, "") : null;
  out.bgColor = cs(s).backgroundColor !== "rgba(0, 0, 0, 0)" ? cs(s).backgroundColor : cs(document.querySelector(".reveal-viewport") || document.body).backgroundColor;
  // Paint order: positioned elements (an overlay, a pinned label) after the normal flow, then document order.
  const all = [...s.querySelectorAll("*")], idx = new Map(all.map((e, k) => [e, k]));
  const z = (e) => { let lift = 0; for (let a = e; a && a !== s; a = a.parentElement) if (cs(a).position === "absolute" || cs(a).position === "fixed") lift = 1;
    return lift * 1e6 + idx.get(e); };
  let n = 0;
  for (const e of all) {
    if (skipped(e) || !shown(e)) continue;
    const q = e.getBoundingClientRect(); if (q.width < 2 || q.height < 2) continue;
    const c = cs(e);
    if (e.matches("video")) { out.videos.push({ ...box(q), src: e.currentSrc || e.src, i: n, z: z(e) }); e.dataset.xp = n++; continue; }
    if (e.matches(RASTER) && !e.parentElement.closest(RASTER)) { out.rasters.push({ ...box(q), i: n, z: z(e) }); e.dataset.xp = n++; continue; }
    if (e.closest(RASTER)) continue;
    if (e.matches("table")) {
      out.tables.push({ ...box(q), z: z(e), rows: [...e.rows].map((r) => [...r.cells].map((td) => {
        const t = cs(td); return { text: td.innerText.trim(), w: td.getBoundingClientRect().width / sc, h: td.getBoundingClientRect().height / sc,
          bold: +t.fontWeight >= 600, size: parseFloat(t.fontSize), color: t.color, font: t.fontFamily, fill: t.backgroundColor !== "rgba(0, 0, 0, 0)" ? t.backgroundColor : cs(r).backgroundColor }; })) });
      continue;
    }
    if (e.closest("table")) continue;
    if (c.backgroundColor !== "rgba(0, 0, 0, 0)" && !c.backgroundColor.endsWith(", 0)"))
      out.rects.push({ ...box(q), fill: c.backgroundColor, radius: parseFloat(c.borderTopLeftRadius) || 0, z: z(e) });
    if (parseFloat(c.borderLeftWidth) >= 3 && c.borderLeftStyle !== "none")
      out.rects.push({ x: box(q).x, y: box(q).y, w: parseFloat(c.borderLeftWidth), h: box(q).h, fill: c.borderLeftColor, radius: 0, z: z(e) + 0.5 });
  }
  // text blocks: the nearest non-inline ancestor of every visible text node
  const blockOf = (node) => { for (let a = node.parentElement; a; a = a.parentElement) if (!cs(a).display.startsWith("inline")) return a; };
  const blocks = new Map();
  const tw = document.createTreeWalker(s, NodeFilter.SHOW_TEXT);
  for (let t = tw.nextNode(); t; t = tw.nextNode()) {
    const p = t.parentElement;
    if (!t.textContent.trim() || skipped(p) || p.closest("table, " + RASTER + ", video") || !shown(p)) continue;
    const b = blockOf(t); if (!blocks.has(b)) blocks.set(b, []); blocks.get(b).push(t);
  }
  for (const [b, nodes] of blocks) {
    const c = cs(b), runs = [];
    let tb = Infinity, bb = -Infinity; const tops = new Set();
    for (const t of nodes) {
      const r = document.createRange(); r.selectNodeContents(t);
      for (const q of r.getClientRects()) { tb = Math.min(tb, q.top); bb = Math.max(bb, q.bottom); tops.add(Math.round(q.bottom / 4)); }
      const pc = cs(t.parentElement);
      let txt = t.textContent.replace(/\s+/g, " ");
      if (pc.textTransform === "uppercase") txt = txt.toUpperCase();
      runs.push({ text: txt, bold: +pc.fontWeight >= 600, italic: pc.fontStyle === "italic", color: pc.color,
                  size: parseFloat(pc.fontSize), font: pc.fontFamily, sup: pc.verticalAlign === "super", sub: pc.verticalAlign === "sub" });
    }
    if (runs.length) { runs[0].text = runs[0].text.replace(/^ /, ""); runs[runs.length - 1].text = runs[runs.length - 1].text.replace(/ $/, ""); }
    if (b.matches("li")) {
      const ol = b.parentElement.matches("ol");
      runs.unshift({ ...runs[0], text: ol ? ([...b.parentElement.children].indexOf(b) + 1) + ". " : "– ", bold: false, italic: false });
    }
    const q = b.getBoundingClientRect(), pl = parseFloat(c.paddingLeft) + parseFloat(c.borderLeftWidth || 0), pr = parseFloat(c.paddingRight);
    const rot = c.writingMode.startsWith("vertical") || /matrix\(0, -1|rotate\(-90/.test(c.transform);
    out.texts.push({ z: z(b), x: (q.left + pl - R.left) / sc, y: (tb - R.top) / sc, w: Math.max(8, (q.width - pl - pr) / sc), h: (bb - tb) / sc,
                     align: c.textAlign, lh: parseFloat(c.lineHeight) / parseFloat(c.fontSize) || 1.2, runs, rot, lines: tops.size });
  }
  const notes = s.querySelector("aside.notes"), guide = s.querySelector(".guide");
  out.notes = [notes && notes.innerText.trim(), guide && "Guide: " + guide.innerText.trim()].filter(Boolean).join("\n\n");
  return out;
}"""

HIDE_UI = """() => { const st = document.createElement('style'); st.textContent =
  '.reveal .controls, .reveal .progress, .reveal .slide-number, .reveal .guide-q, .reveal .guide { display: none !important; }';
  document.head.appendChild(st); }"""


def rgb(css: str):
    """RGBColor and alpha (0-1) from a computed CSS colour."""
    v = [float(x) for x in re.findall(r"[\d.]+", css)]
    if len(v) < 3:
        return RGBColor(0, 0, 0), 1.0
    return RGBColor(*(int(round(c)) for c in v[:3])), (v[3] if len(v) > 3 else 1.0)


FONTS = dict(OFFICE_FONTS)


def family(css: str) -> str:
    name = css.split(",")[0].strip().strip("\"'")
    return FONTS.get(name, name)


def blob(src: str, deck: Path) -> bytes:
    """Bytes of a data: URI, or of a file path relative to the deck."""
    if src.startswith("data:"):
        return base64.b64decode(src.split(",", 1)[1])
    if src.startswith("file://"):
        return Path(src[7:]).read_bytes()
    return (deck.parent / src).read_bytes()


def poster(movie: bytes):
    """A PNG of the movie's frame at 1 s (ffmpeg), or None for PowerPoint's default poster.

    Chromium without proprietary codecs cannot draw an H.264 frame, so the page cannot supply one."""
    with tempfile.TemporaryDirectory() as tmp:
        src, png = Path(tmp) / "m.mp4", Path(tmp) / "p.png"
        src.write_bytes(movie)
        for ss in ("1", "0"):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", ss, "-i", str(src), "-frames:v", "1", str(png)], capture_output=True)
            if png.exists():
                return io.BytesIO(png.read_bytes())
    return None


def at(shapes_fn, it, *args, **kw):
    return shapes_fn(*args, Emu(int(it["x"] * PX)), Emu(int(it["y"] * PX)), Emu(int(max(it["w"], 1) * PX)),
                     Emu(int(max(it["h"], 1) * PX)), **kw)


def add_rect(slide, r):
    color, alpha = rgb(r["fill"])
    if alpha < 0.05:
        return
    shape = at(slide.shapes.add_shape, r, MSO_SHAPE.ROUNDED_RECTANGLE if r["radius"] else MSO_SHAPE.RECTANGLE)
    if r["radius"]:
        shape.adjustments[0] = min(0.5, r["radius"] / max(1, min(r["w"], r["h"])))
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    if alpha < 1:  # python-pptx has no alpha API: set it on the colour element
        from pptx.oxml.ns import qn
        clr = shape.fill._xPr.find(qn("a:solidFill"))[0]
        a = clr.makeelement(qn("a:alpha"), {"val": str(int(alpha * 100000))})
        clr.append(a)
    shape.line.fill.background()
    shape.shadow.inherit = False


def style_run(run, r):
    f = run.font
    f.size = Pt(r["size"] * 0.75)
    f.bold, f.italic = r["bold"], r["italic"]
    f.name = family(r["font"])
    f.color.rgb = rgb(r["color"])[0]
    if r.get("sup") or r.get("sub"):
        run._r.get_or_add_rPr().set("baseline", "30000" if r.get("sup") else "-25000")


def add_text(slide, t):
    # Fonts render a little wider in PowerPoint than in Chromium. A one-line label gets 30% more room on the side
    # its alignment leaves free (inside the slide), so it stays on one line; a paragraph gets 4% more width.
    x, w = t["x"], t["w"]
    if t["lines"] <= 1:
        extra = 0.3 * w
        x = x - extra / 2 if t["align"] == "center" else (x - extra if t["align"] in ("right", "end") else x)
        x = max(0, x); w = min(w + extra, 1280 - x)
    else:
        w *= 1.04
    box = at(slide.shapes.add_textbox, {**t, "x": x, "w": w})
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.TOP
    p = tf.paragraphs[0]
    p.alignment = ALIGN.get(t["align"], PP_ALIGN.LEFT)
    p.line_spacing = round(t["lh"] / 1.2, 2)
    for r in t["runs"]:
        run = p.add_run()
        run.text = r["text"]
        style_run(run, r)
    if t["rot"]:
        box.rotation = 270


def add_table(slide, tb):
    rows, cols = len(tb["rows"]), max(len(r) for r in tb["rows"])
    gt = at(slide.shapes.add_table, tb, rows, cols)
    tbl = gt.table
    widths = [c["w"] for c in max(tb["rows"], key=len)]
    for j, w in enumerate(widths):
        tbl.columns[j].width = Emu(int(w * PX))
    for i, row in enumerate(tb["rows"]):
        tbl.rows[i].height = Emu(int(max(c["h"] for c in row) * PX))
        for j, c in enumerate(row):
            cell = tbl.cell(i, j)
            cell.margin_left = cell.margin_right = Emu(int(6 * PX))
            cell.margin_top = cell.margin_bottom = Emu(int(2 * PX))
            color, alpha = rgb(c["fill"])
            if alpha > 0.05:
                cell.fill.solid(); cell.fill.fore_color.rgb = color
            else:
                cell.fill.background()
            p = cell.text_frame.paragraphs[0]
            run = p.add_run(); run.text = c["text"]
            style_run(run, {**c, "italic": False})
    tbl.first_row = False  # keep the deck's own header styling, not PowerPoint's banded theme
    tbl.horz_banding = False


def add_slide(prs, blank, pg, deck: Path, label: str):
    """A .pptx slide rebuilt from what the page shows now."""
    info = pg.evaluate(EXTRACT)
    slide = prs.slides.add_slide(blank)
    bg = slide.background.fill
    bg.solid(); bg.fore_color.rgb = rgb(info["bgColor"])[0]
    if info["bgImage"]:
        slide.shapes.add_picture(io.BytesIO(blob(info["bgImage"], deck)), 0, 0, prs.slide_width, prs.slide_height)
    items = [(it["z"], kind, it) for kind in ("rects", "rasters", "videos", "tables", "texts") for it in info[kind]]
    for _, kind, it in sorted(items, key=lambda x: x[0]):  # in the page's paint order, so an overlay covers what is under it
        if kind == "rects":
            add_rect(slide, it)
        elif kind == "rasters":
            png = pg.locator(f'[data-xp="{it["i"]}"]').first.screenshot(animations="disabled")
            at(slide.shapes.add_picture, it, io.BytesIO(png))
        elif kind == "videos":
            movie = blob(it["src"], deck)
            at(slide.shapes.add_movie, it, io.BytesIO(movie), poster_frame_image=poster(movie), mime_type="video/mp4")
        elif kind == "tables":
            add_table(slide, it)
        else:
            add_text(slide, it)
    if info["notes"]:
        slide.notes_slide.notes_text_frame.text = info["notes"]
    print(f"{label} {info['id'] or '-':<22} text {len(info['texts']):3d}  pictures {len(info['rasters']):2d}  "
          f"videos {len(info['videos'])}  tables {len(info['tables'])}")


def export(deck: Path, out: Path, scheme: str = "light", scale: float = 2.0, keep_fonts: bool = False,
           final_only: bool = False) -> Path:
    from playwright.sync_api import sync_playwright
    deck, out = Path(deck).resolve(), Path(out)
    FONTS.clear()
    FONTS.update({} if keep_fonts else OFFICE_FONTS)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(1280 * PX), Emu(720 * PX)
    blank = prs.slide_layouts[6]
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1280, "height": 720}, color_scheme=scheme, device_scale_factor=scale)
        pg.goto(deck.as_uri())
        pg.wait_for_function("window.deck && window.deck.isReady && window.deck.isReady()", timeout=60000)
        pg.evaluate(HIDE_UI)
        for i in range(pg.evaluate("deck.getTotalSlides()")):
            pg.evaluate(f"deck.slide({i}, 0, -1)")
            pg.wait_for_timeout(700)
            if final_only:
                step_fragments(pg, 150)
                pg.wait_for_timeout(500)
            step = 0
            while True:  # one .pptx slide per click: before the first, then after each
                add_slide(prs, blank, pg, deck, f"{i:2d}.{step}")
                if final_only or not pg.evaluate("deck.nextFragment()"):
                    break
                step += 1
                pg.wait_for_timeout(500)
        b.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(out)
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB)")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("deck", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--scheme", default="light", choices=["light", "dark"])
    ap.add_argument("--scale", type=float, default=2.0, help="pixel density of the pictures")
    ap.add_argument("--keep-fonts", action="store_true", help="keep the deck's web font names instead of Office fonts")
    ap.add_argument("--final-only", action="store_true", help="one .pptx slide per deck slide, at its last click")
    a = ap.parse_args()
    export(a.deck, a.out, a.scheme, a.scale, a.keep_fonts, a.final_only)
