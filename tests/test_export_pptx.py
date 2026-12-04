"""export_pptx turns the template deck into a PowerPoint with editable text, pictures, tables, notes and videos."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from animus.build import build, data_uri  # noqa: E402

T = ROOT / "template"
EXTRA = """<section id="extra">
  <h2>Table and video</h2>
  <table class="data"><tr><th>name</th><th>value</th></tr><tr><td>alpha</td><td>1.5</td></tr></table>
  <video src="{{vid}}" muted></video>
  <p class="fragment" style="position: absolute; left: 0; top: 0; background: #fff">Overlay after a click</p>
  <aside class="notes">Extra slide notes.</aside>
</section>
"""


def test_template_exports_text_pictures_tables_notes_and_video(tmp_path):
    pytest.importorskip("playwright.sync_api")
    pptx = pytest.importorskip("pptx")
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg makes the test video")
    from animus.export_pptx import export
    mp4 = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x48:d=2", "-pix_fmt", "yuv420p", str(mp4)], check=True)
    src = (T / "src" / "deck.html").read_text()
    end = src.rindex("</div>\n</div>")
    (tmp_path / "deck.html").write_text(src[:end] + EXTRA + src[end:])
    deck = build(deck=tmp_path / "deck.html", scripts=[T / "src" / "figs.js"], styles=[T / "src" / "style.css"],
                 data=T / "data" / "deck_data.json", out=tmp_path / "deck_built.html",
                 replacements={"{{vid}}": data_uri(mp4, "video/mp4")})
    out = export(deck, tmp_path / "deck.pptx")

    prs = pptx.Presentation(str(out))
    slides = list(prs.slides)
    # one slide per click: title, oscillator before and after its two preset clicks, divider, extra before and after
    assert len(slides) == 7
    texts = [" ".join(s.text_frame.text for s in sl.shapes if s.has_text_frame) for sl in slides]
    assert "A damped oscillator, one slider at a time" in texts[0]
    assert all("Damping sets how fast the swing dies" in t for t in texts[1:4])
    pictures = [s for s in slides[1].shapes if s.shape_type == 13]  # the equation and the live figure
    assert len(pictures) >= 2
    assert "Speaker notes go here" in slides[0].notes_slide.notes_text_frame.text
    assert "Guide:" in slides[1].notes_slide.notes_text_frame.text
    table = next(s for s in slides[6].shapes if s.has_table).table
    assert table.cell(1, 0).text == "alpha" and table.cell(1, 1).text == "1.5"
    assert any(s.shape_type == 16 for s in slides[6].shapes)  # MSO_SHAPE_TYPE.MEDIA
    assert "Extra slide notes." in slides[6].notes_slide.notes_text_frame.text
    assert "Overlay after a click" not in texts[5] and "Overlay after a click" in texts[6]
    shapes = list(slides[6].shapes)
    heading = next(k for k, sh in enumerate(shapes) if sh.has_text_frame and sh.text_frame.text == "Table and video")
    panel = next(k for k, sh in enumerate(shapes) if sh.shape_type == 1 and sh.left == 0 and sh.top == 0)
    assert panel > heading  # the overlay's panel is drawn over the heading under it, as in the browser
    final = pptx.Presentation(str(export(deck, tmp_path / "final.pptx", final_only=True)))
    assert len(final.slides) == 4
    fonts = {r.font.name for sl in slides for sh in sl.shapes if sh.has_text_frame
             for p in sh.text_frame.paragraphs for r in p.runs}
    assert fonts <= {"Arial", "Consolas"}  # Office cloud fonts, so PowerPoint for the web draws them too
