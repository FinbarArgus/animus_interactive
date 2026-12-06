"""The screencast camera: boxes keep the viewport's aspect inside it, and the camera eases between marks, going out
to the full view and back in for a far move. Run from the repo root: python3 -m pytest tests"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from animus.screencast import FULL, camera, fit_box  # noqa: E402


def test_fit_box_keeps_aspect_min_width_and_viewport():
    x, y, w, h = fit_box(10, 10, 50, 20)
    assert w == pytest.approx(820) and w / h == pytest.approx(1.6)
    assert x == 0 and y == 0  # pushed back inside the viewport
    assert fit_box(0, 0, 1560, 900) == (0, 0, 1600, 1000)  # bigger than the viewport once padded: the full view


def test_camera_holds_full_view_then_eases_to_a_mark():
    box = [400, 300, 800, 500]
    marks = [(10.0, box)]
    assert camera(marks, 5.0) == list(FULL)
    mid = camera(marks, 10.5)
    assert FULL[2] > mid[2] > box[2]  # half way in
    assert camera(marks, 11.5) == box


def test_camera_goes_out_and_back_in_for_a_far_move():
    a, b = [0, 0, 800, 500], [800, 500, 800, 500]
    marks = [(0.0, a), (10.0, b)]
    assert camera(marks, 9.0) == a
    assert camera(marks, 11.0) == pytest.approx(list(FULL))  # out at the half way point
    assert camera(marks, 12.5) == b


def test_camera_pans_between_near_boxes():
    a, b = [100, 100, 800, 500], [200, 150, 800, 500]
    mid = camera([(0.0, a), (10.0, b)], 10.5)
    assert mid[2] == pytest.approx(800)  # no zoom out
    assert a[0] < mid[0] < b[0]
