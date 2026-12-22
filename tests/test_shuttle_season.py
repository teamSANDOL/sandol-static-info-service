"""한 PDF에 방학중(1쪽)·학기중(2쪽)이 함께 있고 기간 표기가 없을 때 계절별로 갈라 내는지 확인."""

import os
import sys
import tempfile
from datetime import date

os.environ["DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config.shuttle_routes import SHUTTLE_DIRECTIONS  # noqa: E402
from app.schemas.shuttle import ShuttleTrip  # noqa: E402
from app.services import shuttle_schedule as sch  # noqa: E402
from app.utils.shuttle_pdf import parse_shuttle_pdf  # noqa: E402

PDF = os.path.join(
    os.path.dirname(__file__), "fixtures", "shuttle_2026_winter_vacation_semester.pdf"
)


def _doc():
    with open(PDF, "rb") as f:
        _, parsed, notes, _ = parse_shuttle_pdf(f.read())
    trips = [
        ShuttleTrip(**t, **SHUTTLE_DIRECTIONS[t["direction"]]).model_dump()
        for t in parsed
    ]
    return {
        "place": "x",
        "source": "pdf",
        "ref_date": "2026-12-22",
        "notes": notes,
        "trips": trips,
    }


def _times(resp, direction):
    d = next(d for r in resp["routes"] for d in r["directions"] if d["id"] == direction)
    return [s["time"] for s in d["segments"] if s["type"] == "fixed"], d["segments"]


def test_pages_are_tagged_by_season():
    seasons = {t["period_note"] for t in _doc()["trips"]}
    assert seasons == {"방학중", "학기중"}


def test_semester_day_has_only_semester_times():
    resp = sch.build_timetable(_doc(), date(2026, 12, 22))  # 화, 학기중 마지막 날
    times, segs = _times(resp, "main_out")
    assert [t for t in times if t.startswith("09:")] == ["09:00", "09:20", "09:40"]
    assert any(s["type"] == "frequent" and s["start"] == "17:00" for s in segs)
    assert "08:41" not in _times(resp, "main_in")[0]


def test_vacation_day_has_only_vacation_times():
    resp = sch.build_timetable(_doc(), date(2026, 12, 24))  # 목, 방학중
    times, segs = _times(resp, "main_out")
    assert [t for t in times if t.startswith("09:")] == [
        "09:00",
        "09:10",
        "09:20",
        "09:30",
    ]
    assert not any(s["type"] == "frequent" for s in segs)
    in_times, in_segs = _times(resp, "main_in")
    assert "08:41" in in_times and not any(s["type"] == "frequent" for s in in_segs)
    assert max(s["end"] for s in in_segs if s["type"] == "arrival_board") == "19:53"
    assert _times(resp, "campus2_from_station")[0] == ["09:00"]


def test_new_semester_switches_back():
    resp = sch.build_timetable(_doc(), date(2027, 3, 2))  # 화, 개강일
    assert _times(resp, "campus2_from_station")[0] == ["08:55", "09:00"]
    assert (
        max(
            s["end"] for s in _times(resp, "main_in")[1] if s["type"] == "arrival_board"
        )
        == "22:17"
    )


def test_unknown_season_before_calendar_shows_everything():
    assert sch.season_on(date(2026, 8, 31)) is None
