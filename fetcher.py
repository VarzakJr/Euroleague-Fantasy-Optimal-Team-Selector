import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent
DATA_DIR = PROJECT_ROOT / "data"
_STATS_FILENAME_RE = re.compile(
    r"^players?_stats(?:_(?:week|w)_?(\d+))?\.(xlsx|csv)$",
    re.IGNORECASE,
)
VALID_POSITIONS = ["Guard", "Forward", "Center"]
COACH_POSITION = "Head Coach"
COACH_BUCKETS = [
    "Win 1-10",
    "Win 11-20",
    "Win 20",
    "Win ot",
    "Loss 1-10",
    "Loss 11-20",
    "Loss 20",
    "Loss ot",
]
STALE_DAYS = 14

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StatsFile:
    path: Path
    week: int | None = None

    @property
    def label(self):
        if self.week is None:
            return self.path.name
        return f"Week {self.week} — {self.path.name}"

    @property
    def display_path(self):
        try:
            return str(self.path.resolve().relative_to(PROJECT_ROOT))
        except ValueError:
            return str(self.path)


def week_from_filename(filename):
    """Return the week number encoded in a stats filename, or None."""
    match = _STATS_FILENAME_RE.match(Path(filename).name)
    if match and match.group(1):
        return int(match.group(1))
    return None


def discover_stats_files(data_dir=DATA_DIR):
    """
    List archived stats files, newest week first.

    Numbered week files are sorted by descending week number (with .xlsx
    preferred over .csv when a week has both), followed by unnumbered legacy
    files. Non-matching files are ignored.
    """
    directory = Path(data_dir)
    if not directory.is_dir():
        return []

    files = []
    for path in directory.iterdir():
        if not path.is_file():
            continue
        if not _STATS_FILENAME_RE.match(path.name):
            continue
        files.append(StatsFile(path=path, week=week_from_filename(path.name)))

    files.sort(
        key=lambda f: (
            f.week is None,
            -(f.week or 0),
            0 if f.path.suffix.lower() == ".xlsx" else 1,
            f.path.name.lower(),
        )
    )
    return files


def resolve_data_file(week=None, data_dir=DATA_DIR):
    """Pick a stats file: the requested week, or the latest available week."""
    files = discover_stats_files(data_dir)
    if not files:
        raise FileNotFoundError(
            f"No stats files found in {data_dir}. "
            "Add a file like players_stats_w17.xlsx."
        )

    if week is not None:
        matches = [f for f in files if f.week == week]
        if not matches:
            weeks = sorted({f.week for f in files if f.week is not None})
            available = ", ".join(str(w) for w in weeks) if weeks else "none"
            raise FileNotFoundError(
                f"No stats file found for week {week} in {data_dir}. "
                f"Available weeks: {available}."
            )
        return matches[0]

    numbered = [f for f in files if f.week is not None]
    if numbered:
        return numbered[0]
    return files[0]


def resolve_data_selection(data=None, week=None, data_dir=DATA_DIR):
    """Resolve CLI/UI data selection: explicit file, requested week, or latest."""
    if data is not None and week is not None:
        raise ValueError("Specify either a data file or a week, not both.")
    if data is not None:
        path = Path(data)
        if not path.exists():
            raise FileNotFoundError(f"Could not find {path}")
        return StatsFile(path=path, week=week_from_filename(path.name))
    return resolve_data_file(week=week, data_dir=data_dir)


def _warn_if_stale(filepath, stale_days):
    age_days = (time.time() - os.path.getmtime(filepath)) / 86400
    if age_days > stale_days:
        logger.warning(
            "%s is %.1f days old (threshold %d). Prices may be out of date.",
            filepath,
            age_days,
            stale_days,
        )


def _read_raw_table(filepath, stale_days):
    """Read a raw CSV or XLSX stats file, strip column names and drop empty rows."""
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Could not find {filepath}")

    _warn_if_stale(filepath, stale_days)

    suffix = Path(filepath).suffix.lower()
    if suffix == ".csv":
        df = pd.read_csv(filepath)
    elif suffix == ".xlsx":
        df = pd.read_excel(filepath, engine="openpyxl")
    else:
        raise ValueError(
            f"Unsupported file type '{suffix or '(none)'}' in {filepath}. "
            "Use a .csv or .xlsx file (for legacy .xls files, save as .xlsx first)."
        )

    df.columns = [str(c).strip() for c in df.columns]
    return df.dropna(how="all")


def _active_mask(series):
    """Treat numeric 1 and common truthy spreadsheet values as active."""
    numeric = pd.to_numeric(series, errors="coerce")
    truthy = series.astype(str).str.strip().str.lower().isin({"true", "yes", "y"})
    return (numeric == 1) | truthy


def load_players(filepath=None, stale_days=STALE_DAYS):
    """
    Loads, validates and cleans the player stats CSV or XLSX file.

    When filepath is omitted, the latest week in data/ is used.
    Expected columns: ID, Name, Surname, Active, Position, Team, FPT, Quotation (+ other stats).
    Returns a DataFrame with only active players in valid positions (coaches etc. are dropped).
    """
    if filepath is None:
        filepath = resolve_data_file().path
    df = _read_raw_table(filepath, stale_days)

    required_cols = ["ID", "Name", "Surname", "Active", "Position", "Team", "FPT", "Quotation"]
    missing = [c for c in required_cols if c not in df.columns]
    if missing:
        raise ValueError(f"Missing expected columns in {filepath}: {missing}")

    df["Position"] = df["Position"].astype(str).str.strip().str.capitalize()

    active_mask = _active_mask(df["Active"])
    position_mask = df["Position"].isin(VALID_POSITIONS)
    players_df = df[active_mask & position_mask].copy()
    if players_df.empty:
        raise ValueError(f"No active players found in {filepath}")

    ids = pd.to_numeric(players_df["ID"], errors="coerce")
    valid_id_mask = ids.notna() & (ids % 1 == 0)
    dropped_ids = int((~valid_id_mask).sum())
    if dropped_ids:
        logger.warning(
            "Dropped %d active player rows with a missing or non-numeric ID.",
            dropped_ids,
        )
    players_df = players_df[valid_id_mask].copy()
    players_df["ID"] = ids[valid_id_mask].astype(int)

    duplicate_ids = players_df["ID"].duplicated(keep=False)
    if duplicate_ids.any():
        duplicates = sorted(players_df.loc[duplicate_ids, "ID"].unique())
        raise ValueError(f"Duplicate player IDs in {filepath}: {duplicates}")

    players_df["Full Name"] = (
        players_df["Name"].astype(str).str.strip()
        + " "
        + players_df["Surname"].astype(str).str.strip()
    ).str.strip()
    players_df["Team"] = players_df["Team"].astype(str).str.strip()

    players_df["FPT"] = pd.to_numeric(players_df["FPT"], errors="coerce")
    players_df["Quotation"] = pd.to_numeric(players_df["Quotation"], errors="coerce")
    before = len(players_df)
    players_df = players_df.dropna(subset=["FPT", "Quotation"])
    players_df = players_df[players_df["Quotation"] > 0]
    dropped_values = before - len(players_df)
    if dropped_values:
        logger.warning(
            "Dropped %d active players with invalid FPT or non-positive Quotation.",
            dropped_values,
        )

    players_df["Value per Credit"] = players_df["FPT"] / players_df["Quotation"]

    return players_df[
        ["ID", "Full Name", "Position", "Team", "FPT", "Quotation", "Value per Credit"]
    ].reset_index(drop=True)


def load_coaches(filepath=None, stale_days=STALE_DAYS):
    """
    Loads, validates and cleans the head-coach rows of the stats CSV or XLSX file.

    When filepath is omitted, the latest week in data/ is used.
    Expected columns: Name, Surname, Active, Position, Team, FPT, Quotation, Plus and
    the eight margin buckets (Win/Loss 1-10, 11-20, 20, ot).

    Returns one row per active head coach with columns:
    Full Name, Team, FPT, Quotation, Plus and the eight margin-bucket frequencies.
    """
    if filepath is None:
        filepath = resolve_data_file().path
    required_cols = [
        "Name", "Surname", "Active", "Position", "Team", "FPT", "Quotation", "Plus",
        *COACH_BUCKETS,
    ]
    df = _read_raw_table(filepath, stale_days)

    missing = [c for c in required_cols if c not in df.columns]
    if missing:
        raise ValueError(f"Missing expected coach columns in {filepath}: {missing}")

    position = df["Position"].astype(str).str.strip().str.lower()
    active_mask = _active_mask(df["Active"])
    coaches = df[active_mask & (position == COACH_POSITION.lower())].copy()
    if coaches.empty:
        raise ValueError(f"No active head coaches found in {filepath}")

    coaches["Full Name"] = (
        coaches["Name"].astype(str).str.strip()
        + " "
        + coaches["Surname"].astype(str).str.strip()
    ).str.strip()
    coaches["Team"] = coaches["Team"].astype(str).str.strip()

    numeric_cols = ["FPT", "Quotation", "Plus", *COACH_BUCKETS]
    for col in numeric_cols:
        coaches[col] = pd.to_numeric(coaches[col], errors="coerce")

    before = len(coaches)
    coaches = coaches.dropna(subset=numeric_cols)
    dropped_values = before - len(coaches)
    if dropped_values:
        logger.warning(
            "Dropped %d head-coach rows with invalid numeric stats or margin buckets.",
            dropped_values,
        )

    duplicate_teams = coaches["Team"].duplicated(keep=False)
    if duplicate_teams.any():
        duplicates = sorted(coaches.loc[duplicate_teams, "Team"].unique())
        raise ValueError(f"Multiple head coaches found for team(s) in {filepath}: {duplicates}")

    return coaches[
        ["Full Name", "Team", "FPT", "Quotation", "Plus", *COACH_BUCKETS]
    ].reset_index(drop=True)


def exclude_players(players_df, tokens):
    """
    Removes players matching any exclusion token.

    A token matches when it equals a player's ID or appears (case-insensitively)
    in the player's full name. Returns (filtered_df, matched, unmatched).
    """
    if not tokens:
        return players_df.copy(), [], []

    ids = players_df["ID"].astype(str)
    names = players_df["Full Name"].str.lower()
    excluded_mask = pd.Series(False, index=players_df.index)
    matched, unmatched = [], []

    for token in tokens:
        token = str(token).strip()
        if not token:
            continue
        match = (ids == token) | names.str.contains(token.lower(), regex=False)
        if match.any():
            excluded_mask |= match
            matched.append(token)
        else:
            unmatched.append(token)

    return players_df[~excluded_mask].copy(), matched, unmatched


# Backwards-compatible names (both loaders accept .csv and .xlsx).
load_players_csv = load_players
load_coaches_csv = load_coaches
