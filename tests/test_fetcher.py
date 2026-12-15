import pandas as pd
import pytest

from fetcher import (
    COACH_BUCKETS,
    COACH_POSITION,
    exclude_players,
    load_coaches,
    load_players,
    load_players_csv,
)


COLUMNS = ["ID", "Name", "Surname", "Active", "Position", "Team", "FPT", "Quotation"]


def write_csv(tmp_path, rows):
    path = tmp_path / "players.csv"
    pd.DataFrame(rows, columns=COLUMNS).to_csv(path, index=False)
    return path


def test_load_cleans_rows_and_adds_value_per_credit(tmp_path):
    path = write_csv(
        tmp_path,
        [
            {"ID": 1, "Name": "Alice", "Surname": "Smith", "Active": 1,
             "Position": "guard", "Team": " AAA ", "FPT": 20, "Quotation": 10},
            {"ID": 2, "Name": "Bob", "Surname": "Jones", "Active": 1,
             "Position": "Center", "Team": "BBB", "FPT": 8, "Quotation": 4},
            {"ID": "-", "Name": "Coach", "Surname": "One", "Active": 1,
             "Position": "Head Coach", "Team": "CCC", "FPT": 5, "Quotation": 5},
            {"ID": "-", "Name": "Zero", "Surname": "Minutes", "Active": 1,
             "Position": "Guard", "Team": "DDD", "FPT": 0, "Quotation": 4},
            {"ID": 3, "Name": "Zero", "Surname": "Price", "Active": 1,
             "Position": "Forward", "Team": "EEE", "FPT": 5, "Quotation": 0},
            {"ID": 4, "Name": "Inactive", "Surname": "Guy", "Active": 0,
             "Position": "Guard", "Team": "FFF", "FPT": 5, "Quotation": 5},
            dict.fromkeys(COLUMNS),
        ],
    )

    players = load_players_csv(path)

    assert list(players.columns) == [
        "ID", "Full Name", "Position", "Team", "FPT", "Quotation", "Value per Credit"
    ]
    assert set(players["ID"]) == {1, 2}
    assert set(players["Full Name"]) == {"Alice Smith", "Bob Jones"}
    assert set(players["Position"]) == {"Guard", "Center"}
    assert players.loc[players["ID"] == 1, "Team"].iloc[0] == "AAA"
    value = players.loc[players["ID"] == 1, "Value per Credit"].iloc[0]
    assert value == pytest.approx(2.0)


def test_duplicate_ids_raise(tmp_path):
    path = write_csv(
        tmp_path,
        [
            {"ID": 1, "Name": "Alice", "Surname": "Smith", "Active": 1,
             "Position": "Guard", "Team": "AAA", "FPT": 10, "Quotation": 5},
            {"ID": 1, "Name": "Bob", "Surname": "Jones", "Active": 1,
             "Position": "Center", "Team": "BBB", "FPT": 10, "Quotation": 5},
        ],
    )

    with pytest.raises(ValueError, match="Duplicate player IDs"):
        load_players_csv(path)


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_players_csv(tmp_path / "missing.csv")


def test_exclude_matches_ids_and_names():
    players = pd.DataFrame(
        [
            {"ID": 1, "Full Name": "Alice Smith", "Position": "Guard",
             "Team": "AAA", "FPT": 10.0, "Quotation": 5.0},
            {"ID": 2, "Full Name": "Bob Jones", "Position": "Center",
             "Team": "BBB", "FPT": 10.0, "Quotation": 5.0},
        ]
    )

    filtered, matched, unmatched = exclude_players(players, ["2", "alice", "nobody"])

    assert filtered.empty
    assert matched == ["2", "alice"]
    assert unmatched == ["nobody"]


def test_load_players_from_xlsx_with_footer_and_truthy_active(tmp_path):
    path = tmp_path / "stats.xlsx"
    rows = [
        {"ID": 1, "Name": "Alice", "Surname": "Smith", "Active": True,
         "Position": "Guard", "Team": "AAA", "FPT": 20, "Quotation": 10},
        {"ID": 2, "Name": "Bob", "Surname": "Jones", "Active": "TRUE",
         "Position": "Center", "Team": "BBB", "FPT": 8, "Quotation": 4},
        {"ID": 3, "Name": "Inactive", "Surname": "Guy", "Active": False,
         "Position": "Forward", "Team": "CCC", "FPT": 5, "Quotation": 5},
        {"ID": "Reference matchdays: 1, 2", "Name": None, "Surname": None,
         "Active": None, "Position": None, "Team": None, "FPT": None, "Quotation": None},
    ]
    pd.DataFrame(rows, columns=COLUMNS).to_excel(path, index=False)

    players = load_players(path)

    assert list(players.columns) == [
        "ID", "Full Name", "Position", "Team", "FPT", "Quotation", "Value per Credit"
    ]
    assert set(players["ID"]) == {1, 2}
    assert set(players["Full Name"]) == {"Alice Smith", "Bob Jones"}


def test_load_coaches_from_xlsx(tmp_path):
    path = tmp_path / "stats.xlsx"
    cols = [
        "ID", "Name", "Surname", "Active", "Position", "Team", "FPT", "Quotation",
        "Plus", *COACH_BUCKETS,
    ]
    row = {c: 0.0 for c in cols}
    row.update({
        "ID": "-",
        "Name": "Alpha",
        "Surname": "Coach",
        "Active": 1,
        "Position": COACH_POSITION,
        "Team": "AAA",
        "FPT": 12.0,
        "Quotation": 5.0,
        "Plus": 1.0,
    })
    row.update(dict(zip(COACH_BUCKETS, [0.5, 0.3, 0.1, 0.0, 0.1, 0.0, 0.0, 0.0])))
    pd.DataFrame([row], columns=cols).to_excel(path, index=False)

    coaches = load_coaches(path)

    assert len(coaches) == 1
    assert coaches.loc[0, "Full Name"] == "Alpha Coach"
    assert coaches.loc[0, "Team"] == "AAA"


def test_unsupported_stats_file_extension_raises(tmp_path):
    path = tmp_path / "stats.xls"
    path.write_text("legacy binary-ish placeholder")

    with pytest.raises(ValueError, match="Unsupported file type"):
        load_players(path)


def test_legacy_alias_loads_players_csv(tmp_path):
    path = tmp_path / "stats.csv"
    pd.DataFrame(
        [{"ID": 1, "Name": "Alice", "Surname": "Smith", "Active": 1,
          "Position": "Guard", "Team": "AAA", "FPT": 20, "Quotation": 10}],
        columns=COLUMNS,
    ).to_csv(path, index=False)

    players = load_players_csv(path)

    assert set(players["ID"]) == {1}
