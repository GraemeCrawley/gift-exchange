"""Organizer can set who someone always buys for (e.g. they already bought), and re-draws keep it."""

import random
import sqlite3

import pytest

from app import db, repo
from app.draw import DrawImpossible, make_draw
from tests.helpers import add_people, conn_for, create, drawn, exchange_for, people


def set_match(client, admin, giver, receiver_id):
    return client.post(f"{admin}/people/{giver.id}/match", data={"receiver": str(receiver_id or "")})


def test_make_draw_keeps_fixed_pairs():
    ppl = [(i, None) for i in range(1, 7)]
    for seed in range(50):
        result = make_draw(ppl, random.Random(seed), fixed={1: 4})
        assert result[1] == 4
        assert sorted(result.values()) == [1, 2, 3, 4, 5, 6]
        assert all(g != r for g, r in result.items())


def test_make_draw_rejects_impossible_fixed_pairs():
    ppl = [(1, "a"), (2, "a"), (3, None), (4, None)]
    with pytest.raises(DrawImpossible):
        make_draw(ppl, fixed={1: 1})
    with pytest.raises(DrawImpossible):
        make_draw(ppl, fixed={1: 2})  # same household
    with pytest.raises(DrawImpossible):
        make_draw(ppl, fixed={1: 3, 2: 3})  # two people can't both buy for 3


def test_organizer_sets_match_and_redraw_keeps_it(client, app):
    admin = drawn(client, app)
    ps = people(app, admin)
    assert set_match(client, admin, ps["Alex"], ps["Morgan"].id).status_code == 303
    assert people(app, admin)["Alex"].fixed_receiver_id == ps["Morgan"].id
    for _ in range(10):
        client.post(admin + "/draw", data={"confirm": "on"})
        assert repo.get_recipient(conn_for(app), ps["Alex"].id).id == ps["Morgan"].id


def test_clearing_match(client, app):
    admin = drawn(client, app)
    ps = people(app, admin)
    set_match(client, admin, ps["Alex"], ps["Morgan"].id)
    set_match(client, admin, ps["Alex"], None)
    assert people(app, admin)["Alex"].fixed_receiver_id is None


def test_match_rules(client, app):
    admin = drawn(client, app)
    ps = people(app, admin)
    assert set_match(client, admin, ps["Alex"], ps["Alex"].id).status_code == 400  # not themselves
    set_match(client, admin, ps["Alex"], ps["Morgan"].id)
    r = set_match(client, admin, ps["Jordan"], ps["Morgan"].id)  # Morgan is already taken
    assert r.status_code == 400 and "Alex" in r.text
    other = drawn(client, app)
    stranger = people(app, other)["Alex"]
    assert set_match(client, admin, ps["Jordan"], stranger.id).status_code == 404


def test_match_with_own_household_rejected(client, app):
    admin = create(client)
    add_people(client, admin, ["Alex", "Jordan", "Morgan", "Riley"])
    ps = people(app, admin)
    client.post(f"{admin}/households", data={f"hh_{ps['Alex'].id}": "1", f"hh_{ps['Jordan'].id}": "1"})
    r = set_match(client, admin, ps["Alex"], ps["Jordan"].id)
    assert r.status_code == 400 and "household" in r.text


def test_setting_a_different_match_marks_draw_out_of_date(client, app):
    admin = drawn(client, app)
    ps = people(app, admin)
    current = repo.get_recipient(conn_for(app), ps["Alex"].id)
    set_match(client, admin, ps["Alex"], current.id)
    assert exchange_for(app, admin).draw_state == "current"  # already true, nothing to redo
    other = next(p for n, p in ps.items() if p.id not in (ps["Alex"].id, current.id))
    set_match(client, admin, ps["Alex"], other.id)
    assert exchange_for(app, admin).draw_state == "stale"


def test_removing_the_receiver_clears_the_match(client, app):
    admin = drawn(client, app)
    ps = people(app, admin)
    set_match(client, admin, ps["Alex"], ps["Morgan"].id)
    client.post(f"{admin}/people/{ps['Morgan'].id}/remove", data={"confirm": "on"})
    assert people(app, admin)["Alex"].fixed_receiver_id is None


def test_household_change_that_breaks_a_match_is_explained_on_draw(client, app):
    admin = create(client)
    add_people(client, admin, ["Alex", "Jordan", "Morgan", "Riley"])
    ps = people(app, admin)
    set_match(client, admin, ps["Alex"], ps["Jordan"].id)
    client.post(f"{admin}/households", data={f"hh_{ps['Alex'].id}": "1", f"hh_{ps['Jordan'].id}": "1"})
    r = client.post(admin + "/draw")
    assert r.status_code == 400 and "Alex" in r.text and "Jordan" in r.text


def test_organizer_page_shows_match_picker(client, app):
    admin = drawn(client, app)
    ps = people(app, admin)
    page = client.get(admin).text
    assert f'action="{admin}/people/{ps["Alex"].id}/match"' in page
    assert "Always buys for" in page and "Anyone (drawn at random)" in page
    set_match(client, admin, ps["Alex"], ps["Morgan"].id)
    page = client.get(admin).text
    assert f'value="{ps["Morgan"].id}" selected' in page
    assert "Match set" in page


def test_old_database_gets_match_column(tmp_path):
    path = str(tmp_path / "old.db")
    raw = sqlite3.connect(path)
    raw.execute(
        "CREATE TABLE participant(id INTEGER PRIMARY KEY, exchange_id INTEGER NOT NULL, display_name TEXT NOT NULL,"
        " household TEXT, personal_token TEXT NOT NULL UNIQUE, claimed_at TEXT, link_saved_at TEXT,"
        " created_at TEXT NOT NULL)"
    )
    raw.commit()
    raw.close()
    conn = db.connect(path)
    db.init_schema(conn)
    db.init_schema(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(participant)")}
    assert "fixed_receiver_id" in cols
