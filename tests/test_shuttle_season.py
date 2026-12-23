"""한 PDF에 방학중(1쪽)·학기중(2쪽)이 함께 있고 기간 표기가 없을 때 계절별로 갈라 내는지 확인."""

import json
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


def test_vacation_user_doc_and_pdf_doc_do_not_overlap_or_duplicate():
    """운영 구성: 방학 기간 관리자 문서(방학중 쪽만) + 기간 없는 PDF 문서가 함께 있을 때."""
    pdf = _doc()
    vac = {
        **pdf,
        "place": "vac",
        "source": "user",
        "valid_from": "2026-12-23",
        "valid_to": "2027-03-01",
        "updated_at": "2026-12-23T02:00:00+00:00",
        "trips": [t for t in pdf["trips"] if t["period_note"] == "방학중"],
    }
    store = {"pdf": pdf, "vac": vac}
    for day, picked in (
        (date(2026, 12, 23), "vac"),
        (date(2027, 3, 1), "vac"),
        (date(2027, 3, 2), "pdf"),
    ):
        assert sch.pick_document(store, day)["place"] == (
            "vac" if picked == "vac" else "x"
        )
        resp = sch.build_timetable(sch.pick_document(store, day), day)
        for r in resp["routes"]:
            for d in r["directions"]:
                keys = [
                    (s.get("time"), s.get("start"), s.get("end")) for s in d["segments"]
                ]
                assert len(keys) == len(set(keys))
    resp = sch.build_timetable(vac, date(2027, 1, 15))
    assert [t for t in _times(resp, "main_out")[0] if t.startswith("09:")] == [
        "09:00",
        "09:10",
        "09:20",
        "09:30",
    ]
    # 3/2 이후 PDF 문서는 학기중만
    resp = sch.build_timetable(pdf, date(2027, 3, 2))
    assert [t for t in _times(resp, "main_out")[0] if t.startswith("09:")] == [
        "09:00",
        "09:20",
        "09:40",
    ]


def test_calendar_file_is_wellformed():
    starts = json.load(open(sch.Config.SHUTTLE_SEASONS_PATH, encoding="utf-8"))[
        "starts"
    ]
    assert starts == sorted(starts)
    assert all(name in sch.SEASONS and date.fromisoformat(d) for d, name in starts)
    assert dict(starts)["2026-12-23"] == "방학중"


def test_admin_doc_with_own_period_ignores_calendar():
    pdf = _doc()
    doc = {
        **pdf,
        "source": "user",
        "valid_from": "2027-06-23",
        "valid_to": "2027-08-31",
    }
    resp = sch.build_timetable(
        doc, date(2027, 7, 1)
    )  # 달력상 학기중이어도 방학중 편이 나온다
    nine = [t for t in _times(resp, "main_out")[0] if t.startswith("09:")]
    assert (
        "09:10" in nine and "09:40" in nine
    )  # 관리자가 정한 기간이면 달력으로 거르지 않는다


def test_vacation_first_day_counts():
    resp = sch.build_timetable(_doc(), date(2026, 12, 23))
    assert len(_times(resp, "main_out")[0]) == 41
    assert len(_times(resp, "main_in")[0]) == 33
