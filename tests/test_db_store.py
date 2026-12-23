"""Tests for db_store.py: every change is saved to disk straight away and survives a restart.

Each test uses its own file in a temporary folder, never data/db.json.
"""
import json
import os

import pytest

from db_store import Database


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "data" / "db.json")


def on_disk(path):
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def test_new_database_starts_empty_without_creating_a_file(path):
    db = Database(path)
    assert dict(db) == {}
    assert not os.path.exists(path)


def test_writes_are_saved_and_survive_a_restart(path):
    db = Database(path)
    db["guild_symbols"] = {"123": "$"}
    db["responding"] = True
    assert on_disk(path) == {"guild_symbols": {"123": "$"}, "responding": True}
    again = Database(path)   # like the bot restarting
    assert again["guild_symbols"]["123"] == "$" and again["responding"] is True


def test_nested_changes_are_saved(path):
    db = Database(path)
    db["guild_symbols"] = {}
    db["guild_symbols"]["123"] = "!"           # what $changeprefix does
    assert on_disk(path)["guild_symbols"] == {"123": "!"}
    del db["guild_symbols"]["123"]             # what leaving a server does
    assert on_disk(path)["guild_symbols"] == {}


def test_nested_changes_after_a_restart_are_saved(path):
    Database(path)["guild_symbols"] = {"1": "$"}
    db = Database(path)
    db["guild_symbols"]["2"] = "?"
    assert on_disk(path)["guild_symbols"] == {"1": "$", "2": "?"}


@pytest.mark.parametrize("change, expected", [
    (lambda l: l.append("d"), ["a", "b", "c", "d"]),
    (lambda l: l.extend(["d", "e"]), ["a", "b", "c", "d", "e"]),
    (lambda l: l.insert(0, "z"), ["z", "a", "b", "c"]),
    (lambda l: l.remove("b"), ["a", "c"]),
    (lambda l: l.pop(), ["a", "b"]),
    (lambda l: l.__setitem__(1, "B"), ["a", "B", "c"]),
    (lambda l: l.__delitem__(0), ["b", "c"]),
    (lambda l: l.reverse(), ["c", "b", "a"]),
    (lambda l: l.clear(), []),
])
def test_list_changes_are_saved(path, change, expected):
    db = Database(path)
    db["quotes"] = ["a", "b", "c"]
    change(db["quotes"])
    assert on_disk(path)["quotes"] == expected


@pytest.mark.parametrize("change, expected", [
    (lambda d: d.update({"y": 2}), {"x": 1, "y": 2}),
    (lambda d: d.pop("x"), {}),
    (lambda d: d.setdefault("y", 3), {"x": 1, "y": 3}),
    (lambda d: d.clear(), {}),
])
def test_dict_changes_are_saved(path, change, expected):
    db = Database(path)
    db["d"] = {"x": 1}
    change(db["d"])
    assert on_disk(path)["d"] == expected


def test_values_added_later_are_watched_too(path):
    db = Database(path)
    db["outer"] = {}
    db["outer"]["inner"] = {"list": []}
    db["outer"]["inner"]["list"].append(1)     # a container inside a container added later
    assert on_disk(path) == {"outer": {"inner": {"list": [1]}}}


def test_keys_are_stored_as_text_like_json(path):
    db = Database(path)
    db["guild_symbols"] = {}
    db["guild_symbols"][123] = "$"
    assert "123" in db["guild_symbols"]


def test_save_leaves_no_temp_file_behind(path):
    Database(path)["k"] = "v"
    assert os.listdir(os.path.dirname(path)) == ["db.json"]


def test_unicode_is_kept(path):
    Database(path)["quotes"] = ["Chris Paul 🏀 — “Point God”"]
    assert Database(path)["quotes"] == ["Chris Paul 🏀 — “Point God”"]


def test_tests_are_not_using_the_real_database():
    import db_store
    real = os.path.abspath(os.path.join(os.path.dirname(db_store.__file__), "data", "db.json"))
    assert os.path.abspath(db_store.DB_PATH) != real
    assert "cp3-test-db-" in db_store.DB_PATH
