import math

import numpy as np
import pandas as pd
import pytest

from optimizer import EuroLeagueFantasyOptimizer


VALID_FORMATIONS = {
    (2, 2, 1),
    (1, 2, 2),
    (2, 1, 2),
    (1, 3, 1),
    (3, 1, 1),
}
ROLE_MULTIPLIERS = {
    "Captain": 2.0,
    "Starter": 1.0,
    "Sixth Man": 1.0,
    "Bench": 0.5,
}


def make_players(quotation=10.0, team="A"):
    rows = []
    player_id = 1
    for position, count in (("Guard", 6), ("Forward", 6), ("Center", 4)):
        for i in range(count):
            rows.append(
                {
                    "ID": player_id,
                    "Full Name": f"{position} {i}",
                    "Position": position,
                    "Team": team,
                    "FPT": 10.0 + i,
                    "Quotation": quotation,
                }
            )
            player_id += 1
    return pd.DataFrame(rows)


def assert_valid_roles(lineup, total_fpt):
    assert lineup["Role"].value_counts().to_dict() == {
        "Captain": 1,
        "Starter": 4,
        "Sixth Man": 1,
        "Bench": 4,
    }

    assert (lineup["Multiplier"] == lineup["Role"].map(ROLE_MULTIPLIERS)).all()
    assert np.allclose(
        lineup["Effective FPT"],
        lineup["FPT"] * lineup["Multiplier"],
    )
    assert total_fpt == pytest.approx(lineup["Effective FPT"].sum())

    # Starting five must follow one of the legal EuroLeague formations.
    starters = lineup[lineup["Role"].isin(["Captain", "Starter"])]
    assert len(starters) == 5
    formation = tuple(
        int((starters["Position"] == pos).sum())
        for pos in ("Guard", "Forward", "Center")
    )
    assert formation in VALID_FORMATIONS

    # Captain is a starter, sixth man is not.
    captain = lineup[lineup["Role"] == "Captain"]
    sixth_man = lineup[lineup["Role"] == "Sixth Man"]
    assert captain["Multiplier"].iloc[0] == pytest.approx(2.0)
    assert sixth_man["Multiplier"].iloc[0] == pytest.approx(1.0)
    assert len(captain) == 1
    assert len(sixth_man) == 1


def test_selects_required_positions_within_budget():
    players = make_players(quotation=4.0)
    players["Team"] = [f"T{i}" for i in range(len(players))]
    optimizer = EuroLeagueFantasyOptimizer(players, budget=40.0, max_per_team=4)

    lineup, total_fpt = optimizer.solve()

    assert len(lineup) == 10
    assert lineup["Position"].value_counts().to_dict() == {
        "Guard": 4,
        "Forward": 4,
        "Center": 2,
    }
    assert lineup["Quotation"].sum() <= 40.0 + 1e-9
    assert_valid_roles(lineup, total_fpt)


def test_respects_max_per_team():
    high = make_players(quotation=5.0, team="A")
    low_b = make_players(quotation=5.0, team="B")
    low_c = make_players(quotation=5.0, team="C")
    low_b["ID"] += 100
    low_c["ID"] += 200
    players = pd.concat([high, low_b, low_c], ignore_index=True)
    players.loc[players["Team"] == "A", "FPT"] += 100

    optimizer = EuroLeagueFantasyOptimizer(players, budget=1000.0, max_per_team=4)
    lineup, total_fpt = optimizer.solve()

    assert (lineup["Team"] == "A").sum() == 4
    assert lineup["Team"].value_counts().max() <= 4
    assert_valid_roles(lineup, total_fpt)


def test_min_cost_and_low_budget_failure():
    players = make_players(quotation=10.0)
    players["Team"] = [f"T{i}" for i in range(len(players))]
    optimizer = EuroLeagueFantasyOptimizer(players, budget=50.0, max_per_team=4)

    assert optimizer.min_cost() == pytest.approx(100.0)
    with pytest.raises(RuntimeError):
        optimizer.solve()


def test_min_cost_infinite_when_roster_infeasible():
    players = make_players(quotation=10.0, team="A")
    optimizer = EuroLeagueFantasyOptimizer(players, budget=1000.0, max_per_team=4)

    assert math.isinf(optimizer.min_cost())


def test_rejects_nonpositive_budget():
    players = make_players()
    with pytest.raises(ValueError):
        EuroLeagueFantasyOptimizer(players, budget=0)


def test_captain_is_highest_fpt_player():
    players = make_players(quotation=4.0)
    players["Team"] = [f"T{i}" for i in range(len(players))]
    players.loc[players["ID"] == 1, "FPT"] = 100.0
    optimizer = EuroLeagueFantasyOptimizer(players, budget=40.0, max_per_team=4)

    lineup, total_fpt = optimizer.solve()

    captain = lineup[lineup["Role"] == "Captain"].iloc[0]
    assert captain["ID"] == 1
    assert captain["FPT"] == pytest.approx(100.0)
    assert_valid_roles(lineup, total_fpt)


def test_auto_picks_best_formation_and_roles():
    players = make_players(quotation=4.0)
    players["Team"] = [f"T{i}" for i in range(len(players))]
    guard_fpts = [100, 90, 80, 70, 10, 5]
    forward_fpts = [60, 50, 40, 30, 10, 5]
    center_fpts = [20, 15, 10, 5]
    players["FPT"] = [float(x) for x in guard_fpts + forward_fpts + center_fpts]

    optimizer = EuroLeagueFantasyOptimizer(players, budget=40.0, max_per_team=4)
    lineup, total_fpt = optimizer.solve()

    assert_valid_roles(lineup, total_fpt)

    # Best formation is 3 Guards, 1 Forward, 1 Center.
    starters = lineup[lineup["Role"].isin(["Captain", "Starter"])]
    assert tuple(
        int((starters["Position"] == pos).sum())
        for pos in ("Guard", "Forward", "Center")
    ) == (3, 1, 1)

    # Highest-FPT player is the captain.
    assert lineup.loc[lineup["Role"] == "Captain", "ID"].iloc[0] == 1

    # Top six full-point players include the best required center (20);
    # the remaining four score half.
    full_points = lineup[lineup["Role"] != "Bench"]
    assert set(full_points["FPT"]) == {100.0, 90.0, 80.0, 70.0, 60.0, 20.0}
    bench = lineup[lineup["Role"] == "Bench"]
    assert set(bench["FPT"]) == {50.0, 40.0, 30.0, 15.0}

    expected = 2 * 100 + 90 + 80 + 70 + 60 + 20 + 0.5 * (50 + 40 + 30 + 15)
    assert total_fpt == pytest.approx(expected)


def test_solve_top_n_returns_distinct_lineups():
    players = make_players(quotation=4.0)
    players["Team"] = [f"T{i}" for i in range(len(players))]
    optimizer = EuroLeagueFantasyOptimizer(players, budget=100.0, max_per_team=4)

    results = optimizer.solve_top_n(3)

    assert len(results) >= 2
    for lineup, total_fpt in results:
        assert len(lineup) == 10
        assert lineup["Position"].value_counts().to_dict() == {
            "Guard": 4, "Forward": 4, "Center": 2,
        }
        assert_valid_roles(lineup, total_fpt)

    # Best first (effective FPT non-increasing)
    fpts = [fpt for _, fpt in results]
    assert fpts == sorted(fpts, reverse=True)

    # All lineups are distinct rosters
    id_sets = [frozenset(lineup["ID"]) for lineup, _ in results]
    assert len(set(id_sets)) == len(id_sets)


def test_solve_top_n_one_matches_solve():
    players = make_players(quotation=4.0)
    players["Team"] = [f"T{i}" for i in range(len(players))]
    optimizer = EuroLeagueFantasyOptimizer(players, budget=40.0, max_per_team=4)

    _single_lineup, single_fpt = optimizer.solve()
    top_results = optimizer.solve_top_n(1)

    assert len(top_results) == 1
    assert top_results[0][1] == pytest.approx(single_fpt)
