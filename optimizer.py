import math

import numpy as np
import pandas as pd
from scipy.optimize import LinearConstraint, milp


# Variable blocks in the MILP (each has one entry per player):
ROSTER = 0
STARTER = 1
SIXTH_MAN = 2
CAPTAIN = 3
N_BLOCKS = 4

# Scoring multipliers
BENCH_MULTIPLIER = 0.5
STARTER_MULTIPLIER = 1.0
SIXTH_MAN_MULTIPLIER = 1.0
CAPTAIN_MULTIPLIER = 2.0

STARTING_FIVE_SIZE = 5


class EuroLeagueFantasyOptimizer:
    def __init__(self, players_df: pd.DataFrame, budget=100.0, max_per_team=4):
        """
        Args:
            players_df: DataFrame with columns [ID, Full Name, Position, Team, FPT, Quotation]
                        Positions must be 'Guard', 'Forward', 'Center'
            budget: Total credits available (Quotation cap, default 100)
            max_per_team: Max players from the same club (default 4)

        Uses scipy.optimize.milp (bundled HiGHS solver).

        Scoring: the starting five and sixth man score 1x, the captain (one of
        the starting five) scores 2x, and the remaining four bench players
        score 0.5x.
        """
        if budget <= 0:
            raise ValueError("Budget must be positive.")
        if max_per_team < 1:
            raise ValueError("max_per_team must be at least 1.")

        self.players = players_df.copy().reset_index(drop=True)
        self.budget = budget
        self.max_per_team = max_per_team

        # Roster requirements: exactly 4 Guards, 4 Forwards, 2 Centers (10 total)
        self.roster_reqs = {
            'Guard': 4,
            'Forward': 4,
            'Center': 2
        }
        self.roster_size = sum(self.roster_reqs.values())

    def _build_constraints(self, include_budget=True):
        n = len(self.players)
        total_vars = N_BLOCKS * n
        quotation = self.players['Quotation'].to_numpy(dtype=float)
        positions = self.players['Position'].to_numpy()
        teams = self.players['Team'].to_numpy()
        ones = np.ones(n, dtype=float)

        A_rows, lbs, ubs = [], [], []

        def add_row(entries, lb, ub):
            row = np.zeros(total_vars, dtype=float)
            for block, values in entries:
                start = block * n
                row[start:start + n] = values
            A_rows.append(row)
            lbs.append(lb)
            ubs.append(ub)

        if include_budget:
            add_row([(ROSTER, quotation)], -np.inf, self.budget)

        # Roster position and team limits apply to the 10-player roster only.
        for pos, count in self.roster_reqs.items():
            add_row([(ROSTER, (positions == pos).astype(float))], count, count)

        for team in np.unique(teams):
            add_row([(ROSTER, (teams == team).astype(float))], -np.inf, self.max_per_team)

        # Starters must be on the roster; exactly five, at least one per position.
        for i in range(n):
            row = np.zeros(total_vars, dtype=float)
            row[STARTER * n + i] = 1.0
            row[ROSTER * n + i] = -1.0
            A_rows.append(row)
            lbs.append(-np.inf)
            ubs.append(0.0)

        add_row([(STARTER, ones)], STARTING_FIVE_SIZE, STARTING_FIVE_SIZE)
        for pos in self.roster_reqs:
            add_row([(STARTER, (positions == pos).astype(float))], 1, np.inf)

        # Sixth man must be on the roster and not a starter; exactly one.
        for i in range(n):
            row = np.zeros(total_vars, dtype=float)
            row[SIXTH_MAN * n + i] = 1.0
            row[STARTER * n + i] = 1.0
            row[ROSTER * n + i] = -1.0
            A_rows.append(row)
            lbs.append(-np.inf)
            ubs.append(0.0)

        add_row([(SIXTH_MAN, ones)], 1, 1)

        # Captain must be a starter; exactly one.
        for i in range(n):
            row = np.zeros(total_vars, dtype=float)
            row[CAPTAIN * n + i] = 1.0
            row[STARTER * n + i] = -1.0
            A_rows.append(row)
            lbs.append(-np.inf)
            ubs.append(0.0)

        add_row([(CAPTAIN, ones)], 1, 1)

        return np.vstack(A_rows), np.array(lbs, dtype=float), np.array(ubs, dtype=float)

    def _solve(self, c, include_budget=True, no_good_cuts=None):
        n = len(self.players)
        total_vars = N_BLOCKS * n
        A, lb, ub = self._build_constraints(include_budget=include_budget)

        if no_good_cuts:
            cut_A = np.vstack(no_good_cuts)
            A = np.vstack([A, cut_A])
            lb = np.concatenate([lb, np.full(len(no_good_cuts), -np.inf)])
            ub = np.concatenate([ub, np.full(len(no_good_cuts), self.roster_size - 1)])

        constraint = LinearConstraint(A, lb=lb, ub=ub)
        return milp(
            c=c,
            constraints=constraint,
            integrality=np.ones(total_vars),
            bounds=(0, 1)
        )

    def _score_objective(self):
        """
        Objective coefficients (for minimization) yielding effective points:

            bench   0.5 = 0.5 * roster
            starter 1.0 = 0.5 * roster + 0.5 * starter
            sixth   1.0 = 0.5 * roster + 0.5 * sixth man
            captain 2.0 = 0.5 * roster + 0.5 * starter + 1.0 * captain
        """
        n = len(self.players)
        fpt = self.players['FPT'].to_numpy(dtype=float)
        coeffs = np.zeros(N_BLOCKS * n, dtype=float)

        coeffs[ROSTER * n:(ROSTER + 1) * n] = -BENCH_MULTIPLIER * fpt
        coeffs[STARTER * n:(STARTER + 1) * n] = (
            -(STARTER_MULTIPLIER - BENCH_MULTIPLIER) * fpt
        )
        coeffs[SIXTH_MAN * n:(SIXTH_MAN + 1) * n] = (
            -(SIXTH_MAN_MULTIPLIER - BENCH_MULTIPLIER) * fpt
        )
        coeffs[CAPTAIN * n:(CAPTAIN + 1) * n] = (
            -(CAPTAIN_MULTIPLIER - STARTER_MULTIPLIER) * fpt
        )
        return coeffs

    def _extract_lineup(self, x):
        n = len(self.players)
        roster_mask = x[ROSTER * n:(ROSTER + 1) * n] > 0.5
        starter_mask = x[STARTER * n:(STARTER + 1) * n] > 0.5
        sixth_mask = x[SIXTH_MAN * n:(SIXTH_MAN + 1) * n] > 0.5
        captain_mask = x[CAPTAIN * n:(CAPTAIN + 1) * n] > 0.5

        selected = np.where(roster_mask)[0]
        lineup_df = self.players.iloc[selected].copy()

        roles = np.full(len(selected), "Bench", dtype=object)
        multipliers = np.full(len(selected), BENCH_MULTIPLIER, dtype=float)

        chosen_starters = starter_mask[selected]
        chosen_sixth = sixth_mask[selected]
        chosen_captain = captain_mask[selected]

        roles[chosen_starters] = "Starter"
        multipliers[chosen_starters] = STARTER_MULTIPLIER
        roles[chosen_sixth] = "Sixth Man"
        multipliers[chosen_sixth] = SIXTH_MAN_MULTIPLIER
        roles[chosen_captain] = "Captain"
        multipliers[chosen_captain] = CAPTAIN_MULTIPLIER

        lineup_df["Role"] = roles
        lineup_df["Multiplier"] = multipliers
        lineup_df["Effective FPT"] = (
            lineup_df["FPT"].to_numpy(dtype=float) * multipliers
        )
        total_fpt = float(lineup_df["Effective FPT"].sum())

        return lineup_df, total_fpt

    def min_cost(self):
        """
        Returns the minimum achievable cost for a valid roster (ignoring the
        budget cap), or math.inf if no roster satisfies the constraints.
        """
        n = len(self.players)
        quotation = self.players['Quotation'].to_numpy(dtype=float)
        objective = np.zeros(N_BLOCKS * n, dtype=float)
        objective[ROSTER * n:(ROSTER + 1) * n] = quotation
        result = self._solve(objective, include_budget=False)
        if not result.success:
            return math.inf
        return float(result.fun)

    def solve(self):
        """
        Solves the optimization problem.
        Returns: (lineup_df, total_effective_fpt)
        """
        result = self._solve(self._score_objective(), include_budget=True)

        if not result.success:
            raise RuntimeError(
                f"Optimization failed: {result.message}. "
                "Try a larger --budget or a looser --max-per-team."
            )

        return self._extract_lineup(result.x)

    def solve_top_n(self, n=1):
        """
        Return up to *n* distinct-roster lineups, best first, using no-good cuts.

        Each iteration re-solves after forbidding every previously found
        roster; roles (starters, sixth man, captain) are re-optimized for each
        roster.  Returns a list of ``(lineup_df, total_effective_fpt)`` tuples.
        The list may be shorter than *n* if fewer feasible lineups exist.
        """
        num_players = len(self.players)
        total_vars = N_BLOCKS * num_players
        results = []
        no_good_cuts = []

        for _ in range(n):
            result = self._solve(
                self._score_objective(),
                include_budget=True,
                no_good_cuts=no_good_cuts or None,
            )
            if not result.success:
                break

            lineup_df, total_fpt = self._extract_lineup(result.x)
            results.append((lineup_df, total_fpt))

            # Forbid this exact 10-player roster in subsequent solves.
            selected = np.where(
                result.x[ROSTER * num_players:(ROSTER + 1) * num_players] > 0.5
            )[0]
            cut = np.zeros(total_vars, dtype=float)
            cut[selected] = 1.0
            no_good_cuts.append(cut)

        if not results:
            raise RuntimeError(
                "Optimization failed. "
                "Try a larger --budget or a looser --max-per-team."
            )

        return results
