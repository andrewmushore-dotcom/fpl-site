"""
FPL Assistant - version 4

Reads the official FPL data and your squad, then plans your transfers and chips
several weeks ahead, picks a captain and line-up, ranks every player, and tests
itself on past weeks. Uses bookmaker odds for the coming gameweek when published.

Run it again before each deadline. Nothing extra to install.
It creates these beside itself:
  fpl_assistant.html   the page that opens in your browser
  my_team_id.txt       your FPL team ID (delete it to change team)
  my_notes.txt         your own team news and eye test, read on every run
  team_news.txt        optional: press conference news, in the same format
  fpl_cache/           saved past gameweeks, so later runs are quicker
"""

import csv
import io
import json
import math
import re
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path

# ------------------------------ SETTINGS ------------------------------
WEEKS_AHEAD = 6
FREE_TRANSFERS = None      # Put a number here if the page gets yours wrong
LATER_WEEK_WEIGHT = 0.9    # Each later week counts a little less than the last
MIN_GAIN = 2.0             # Points a transfer must add to be worth using
HIT_CAUTION = 2.0          # Extra points a hit must earn, on top of the 4 it costs
CHIP_SAVE_VALUE = {"wildcard": 14, "freehit": 14, "bboost": 14, "3xc": 9}
                           # Points a chip must add now to beat saving it for a
                           # double gameweek later. Ignored if it is about to expire.

# These were chosen by testing on 2024-25, 2025-26 and gameweeks 1-16 of 2026-27.
RATE_HALF_LIFE = 10        # Gameweeks until a performance counts half as much
TEAM_HALF_LIFE = 20        # The same for team strength
MINUTES_HALF_LIVES = (1.2, 3)   # Minutes: the average of a fast and a slower view
SCEPTICISM_MINUTES = 360   # Pulls small samples towards the average
PRICE_PRIOR_MINUTES = 700  # How much a player's price counts as evidence
LAST_SEASON_SHARE = 0.25   # How much last season's minutes count as evidence
ODDS_WEIGHT = 0.75         # Bookmaker odds against the model, for the next gameweek
MATCHUP_CAUTION = 20       # Higher = smaller adjustments for weak spots by position
ACTUAL_GOALS_SHARE = 0.2   # Weight on real goals/assists; the rest is xG/xA
# ----------------------------------------------------------------------

API = "https://fantasy.premierleague.com/api/"
HERE = Path(__file__).resolve().parent
ODDS_FEED = "https://www.football-data.co.uk/fixtures.csv"
ODDS_NAMES = {"Man United": "Man Utd", "Tottenham": "Spurs", "Nottm Forest": "Nott'm Forest",
              "Sheffield United": "Sheffield Utd"}
# Minutes model, fitted on about 45,000 player gameweeks from 2023-24 to 2026-27.
# FPL's injury percentages are too hopeful. This is how often flagged regulars really played a
# normal match, compared with fit ones (about 500 cases, 2025-26 and 2026-27).
FLAG = {75: 0.60, 50: 0.30, 25: 0.07}
# "next" is for the coming gameweek and "later" for the ones after it.
MINUTES_MODEL = {"next": {"full": [-2.3524, 0.1033, -0.1257, -0.2457, 0.1457, -0.0348, 2.5421, 0.6043, 1.4293, 0.043, -0.8975, 0.2985, 0.0237, 0.4004],
                          "some": [-0.6421, -0.0546, 0.4122, 0.3521, 0.2232, -0.0256, 1.0975, -0.4407, 0.626, -0.4024, -0.4853, -0.0407, 0.1331, -0.2382],
                          "share": [-0.0041, 0.8057, 0.1828]},
                 "later": {"full": [-1.7827, 0.123, -0.0439, -0.2772, -0.043, -0.1358, 1.1426, 0.5504, 1.647, 0.129, -0.2895, 0.2457, 0.0372, 0.2748],
                          "some": [-0.5328, 0.0357, 0.3474, 0.0855, -0.0335, -0.0804, 0.2576, -0.3423, 0.9864, -0.0938, -0.1766, -0.014, 0.1393, -0.2249],
                          "share": [-0.013, 0.8013, 0.1998]}}
# Average bonus points by position for (goals, assists), from the same seasons.
BONUS = {1: [[0.23, 1.17], [2.5, 2.8], [3, 3]], 2: [[0.12, 0.76], [1.17, 1.73], [2.08, 3.0]], 3: [[0.02, 0.55], [1.41, 2.4], [2.79, 2.92]], 4: [[0.0, 0.12], [1.53, 2.26], [2.92, 3.0]]}
POS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
GOAL = {1: 10, 2: 6, 3: 5, 4: 4}
CLEAN = {1: 4, 2: 4, 3: 1, 4: 0}
DEFCON = {2: 10, 3: 12, 4: 12}
STATS = ["minutes", "goals_scored", "assists", "expected_goals", "expected_assists",
         "bonus", "saves", "defensive_contribution", "yellow_cards", "red_cards",
         "total_points"]
NOTES_HELP = """# Your own knowledge goes here. One line per player, then run the program again.
# Put a line like [GW17] above notes that should only count for that gameweek.
# Lines starting with # are ignored, so remove the # to use one.
#
# Chance of playing next gameweek (press conference news), from 0 to 100:
# Saka = 50
#
# Your eye test: nudge a player's estimate up or down (up to 30%):
# Saka +10%
# Saka -10%
#
# Transfers you have already made this week (FPL hides these until the deadline):
# Out Name > In Name
"""


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


# ---------------------------- downloading -----------------------------

class NotFound(Exception):
    pass


def download(path):
    url = API + path
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NotFound(path)
        first = e
    except Exception as e:
        first = e
    try:   # Some Mac Python installs lack certificates; curl has its own.
        r = subprocess.run(["curl", "-sS", "-m", "30", "-A", "Mozilla/5.0",
                            "-w", "\n%{http_code}", url], capture_output=True, check=True)
        body, code = r.stdout.decode("utf-8").rsplit("\n", 1)
        if code == "404":
            raise NotFound(path)
        return json.loads(body)
    except NotFound:
        raise
    except Exception:
        raise RuntimeError("Could not download the FPL data. Check your internet. The FPL site "
                           "also goes offline for a while around each deadline, so try again "
                           f"in an hour.\nDetails: {first}")


def load_history(events, fixtures):
    """Every player's numbers for each completed gameweek."""
    cache = HERE / "fpl_cache"
    cache.mkdir(exist_ok=True)
    live = {}
    for e in events:
        gw = e["id"]
        games = [f for f in fixtures if f["event"] == gw]
        if not games or not all(f["finished"] or f["finished_provisional"] for f in games):
            continue
        season = events[0]["deadline_time"][:4]
        saved = cache / f"{season}_gw{gw}.json"
        week = None
        if saved.exists():
            try:
                week = json.loads(saved.read_text())
            except ValueError:
                pass
        if week is None:
            print(f"  gameweek {gw}")
            raw = download(f"event/{gw}/live/")
            week = {str(x["id"]): dict({s: num(x["stats"].get(s)) for s in STATS},
                                       fx=[g["fixture"] for g in x.get("explain", [])])
                    for x in raw["elements"]}
            if e.get("data_checked"):
                saved.write_text(json.dumps(week))
        live[gw] = {int(k): v for k, v in week.items()}
    return live


# ------------------------------- model --------------------------------

def at_least(k, mean):
    if mean <= 0:
        return 0.0
    return max(0.0, 1 - sum(math.exp(-mean) * mean ** i / math.factorial(i) for i in range(k)))


def fetch_text(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return r.read().decode("utf-8", "replace")
    except Exception:
        return subprocess.run(["curl", "-sSfL", "-m", "30", url],
                              capture_output=True, check=True).stdout.decode("utf-8", "replace")


EYE = ("touches_opposition_box", "chances_created", "total_shots")


def load_eye_stats(events, fixtures, live):
    """What you would notice watching: box touches, chances created and shots, per gameweek.
    From the public FPL Core Insights dataset on GitHub (github.com/olbauday)."""
    year = int(events[0]["deadline_time"][:4])
    out = {}
    for gw in sorted(live):
        saved = HERE / "fpl_cache" / f"{year}_eye_gw{gw}.json"
        if saved.exists():
            try:
                out[gw] = {int(k): v for k, v in json.loads(saved.read_text()).items()}
                continue
            except ValueError:
                pass
        try:
            text = fetch_text("https://raw.githubusercontent.com/olbauday/FPL-Core-Insights/main/data/"
                              f"{year}-{year + 1}/By%20Tournament/Premier%20League/GW{gw}/playermatchstats.csv")
        except Exception:
            continue
        week, matches = {}, set()
        for x in csv.DictReader(io.StringIO(text)):
            matches.add(x["match_id"])
            row = week.setdefault(int(num(x["player_id"])), [0.0] * 4)
            for i, k in enumerate(("minutes_played",) + EYE):
                row[i] += num(x.get(k))
        if not week:
            continue
        out[gw] = week
        if len(matches) >= sum(f["event"] == gw for f in fixtures):
            saved.write_text(json.dumps(week))
    if len(out) < len(live):
        print(f"  (Eye test data is missing for {len(live) - len(out)} gameweeks.)")
    return out


def eye_test(players, eye, live):
    """Score 0-100 against others in the same position over the last 4 gameweeks, and
    whether the player's threat is rising. Attacking play only."""
    gws = sorted(live)
    recent, before = gws[-4:], gws[:-4]
    if sum(g in eye for g in recent) < 3:
        return {}

    def total(pid, group):
        rows = [eye[g][pid] for g in group if g in eye and pid in eye[g]]
        return [sum(x[i] for x in rows) for i in range(4)] if rows else [0.0] * 4
    out = {}
    for pos in (2, 3, 4):
        now = {i: total(i, recent) for i, p in players.items() if p["element_type"] == pos}
        now = {i: t for i, t in now.items() if t[0] >= 180}
        if len(now) < 10:
            continue
        z = dict.fromkeys(now, 0.0)
        for k, weight in ((1, 0.45), (2, 0.35), (3, 0.2)):
            rate = {i: t[k] / t[0] for i, t in now.items()}
            mean = sum(rate.values()) / len(rate)
            sd = math.sqrt(sum((x - mean) ** 2 for x in rate.values()) / len(rate)) or 1
            for i in now:
                z[i] += weight * (rate[i] - mean) / sd
        for n, i in enumerate(sorted(z, key=z.get), 1):
            score, old = round(100 * n / len(z)), total(i, before)
            was = (old[1] + 2 * old[2]) / old[0] if old[0] >= 270 else 0
            out[i] = (score, score >= 60 and was > 0 and (now[i][1] + 2 * now[i][2]) / now[i][0] > 1.3 * was)
    return out


def goals_from_odds(home, draw, away, over, under):
    """Expected goals for each side implied by match and over/under 2.5 odds."""
    t = 1 / home + 1 / draw + 1 / away
    edge = (1 / home - 1 / away) / t
    p_over = (1 / over) / (1 / over + 1 / under)
    lo, hi = 0.5, 7.0
    for _ in range(40):
        m = (lo + hi) / 2
        lo, hi = (m, hi) if at_least(3, m) < p_over else (lo, m)
    total = lo
    lo, hi = 0.02, 0.98
    for _ in range(40):
        x = (lo + hi) / 2
        a, b = ([math.exp(-m) * m ** i / math.factorial(i) for i in range(11)]
                for m in (total * x, total * (1 - x)))
        got = sum(a[i] * sum(b[:i]) - b[i] * sum(a[:i]) for i in range(11))
        lo, hi = (x, hi) if got < edge else (lo, x)
    return total * lo, total * (1 - lo)


ODDS_STATE = {}            # what happened the last time the odds were downloaded, for the data check


def load_odds(teams, fixtures, gw):
    """Bookmaker odds from football-data.co.uk: free, no account. Usually out on Friday
    afternoon UK time for weekends and Tuesday for midweek. {} if not published yet."""
    try:
        text = fetch_text(ODDS_FEED)
        if "HomeTeam" not in text[:2000]:
            raise ValueError("not the odds file")
    except Exception as problem:
        print("ODDS", type(problem).__name__, problem)
        ODDS_STATE.clear()
        ODDS_STATE.update(read=False)
        return {}
    games = {(f["team_h"], f["team_a"]): f["id"] for f in fixtures if f["event"] == gw}
    ids = {t["name"]: t["id"] for t in teams}
    for t in teams:                       # "Hull City" is just "Hull" in the odds file
        first = t["name"].split()[0]
        if sum(u["name"].split()[0] == first for u in teams) == 1:
            ids.setdefault(first, t["id"])
    out, days, unknown = {}, [], set()
    for x in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        if (x.get("Div") or "").strip("\ufeffï»¿") != "E0":
            continue
        pair = tuple(ids.get(ODDS_NAMES.get(x[k], x[k])) for k in ("HomeTeam", "AwayTeam"))
        unknown |= {x[k] for k, i in zip(("HomeTeam", "AwayTeam"), pair) if i is None}
        days.append(x.get("Date") or "")
        for maker in ("Avg", "B365", "Max"):
            o = [num(x.get(maker + k)) for k in ("H", "D", "A", ">2.5", "<2.5")]
            if pair in games and min(o) > 1:
                out[games[pair]] = goals_from_odds(*o)
                break
    ODDS_STATE.clear()
    ODDS_STATE.update(read=True, listed=len(days), days=days, unknown=sorted(unknown))
    return out


def odds_report(odds, games):
    """The odds line of the data check: working, not published yet, or broken."""
    name, usual = "Bookmaker odds (football-data.co.uk)", ("New odds usually appear by 5 PM UK time on Friday for "
                                                          "weekends and 1 PM on Tuesday for midweek.")
    if odds and len(odds) >= games * 0.7:
        return [name, "ok", f"{len(odds)} of {games} matches."]
    if ODDS_STATE.get("read") is False:
        return [name, "bad", "The file could not be read, so estimates use the model alone."]
    if ODDS_STATE.get("unknown"):
        return [name, "bad", f"Some club names were not recognised: {', '.join(ODDS_STATE['unknown'])}."]
    if odds:
        return [name, "wait", f"Only {len(odds)} of {games} matches so far. {usual}"]
    n, when = ODDS_STATE.get("listed", 0), []
    for d in ODDS_STATE.get("days", []):
        for style in ("%d/%m/%Y", "%d/%m/%y"):
            try:
                when.append(datetime.strptime(d, style))
                break
            except ValueError:
                pass
    if n and when:
        a, b = (f"{x.day} {x:%B}" for x in (min(when), max(when)))
        return [name, "wait", f"The source is working. It still lists the {n} matches from {a}{'' if a == b else ' to ' + b}, "
                              f"not this gameweek's. {usual}"]
    return [name, "wait", f"Not out yet for this gameweek. {usual}"]


def load_last_season(events):
    """Last season's minutes, goals and assists by player (public FPL archive on GitHub)."""
    year = int(events[0]["deadline_time"][:4])
    name = f"{year - 1}-{str(year)[2:]}"
    saved = HERE / "fpl_cache" / f"last_season_{name}.json"
    if saved.exists():
        try:
            return {int(k): v for k, v in json.loads(saved.read_text()).items()}
        except ValueError:
            pass
    url = ("https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/master/data/"
           f"{name}/players_raw.csv")
    try:
        text = fetch_text(url)
        a = ACTUAL_GOALS_SHARE
        out = {int(x["code"]): [num(x["minutes"]),
                                (1 - a) * num(x["expected_goals"]) + a * num(x["goals_scored"]),
                                (1 - a) * num(x["expected_assists"]) + a * num(x["assists"])]
               for x in csv.DictReader(io.StringIO(text))}
        saved.write_text(json.dumps(out))
        return out
    except Exception:
        print("  (Could not get last season's numbers, so carrying on without them.)")
        return {}


class Model:
    """Learns from gameweeks before `cutoff` only, so it can be tested fairly."""

    def __init__(self, data, fixtures, live, cutoff, last=None, odds=None):
        self.last = last or {}
        self.odds = odds or {}
        self.players = {p["id"]: p for p in data["elements"] if p["element_type"] in POS}
        self.teams = [t["id"] for t in data["teams"]]
        self.gws = [g for g in live if g < cutoff]
        self.live, self.cutoff = live, cutoff
        self.games = {}
        for f in fixtures:
            if f["event"]:
                self.games.setdefault((f["team_h"], f["event"]), []).append(f)
                self.games.setdefault((f["team_a"], f["event"]), []).append(f)
        self.rate_teams(fixtures)
        self.rate_players()
        self.rate_matchups()

    def rate_teams(self, fixtures):
        made = {}
        for g in self.gws:
            for pid, s in self.live[g].items():
                p = self.players.get(pid)
                if p and len(s["fx"]) == 1:
                    key = (s["fx"][0], p["team"])
                    made[key] = made.get(key, 0) + s["expected_goals"]
        rows = []
        for f in fixtures:
            if f["event"] in self.gws and f["team_h_score"] is not None:
                w = 0.5 ** ((self.cutoff - f["event"]) / TEAM_HALF_LIFE)
                side = []
                for t, goals in ((f["team_h"], f["team_h_score"]), (f["team_a"], f["team_a_score"])):
                    xg = made.get((f["id"], t), 0)
                    side.append(0.85 * xg + 0.15 * goals if xg > 0 else goals)
                rows.append((f["team_h"], f["team_a"], side[0], side[1], w))
        n = sum(r[4] for r in rows)
        home = sum(r[2] * r[4] for r in rows) + 1.55 * 5
        away = sum(r[3] * r[4] for r in rows) + 1.3 * 5
        self.avg = (home + away) / (2 * (n + 5))
        self.home = math.sqrt(home / away)
        self.att = {t: 1.0 for t in self.teams}
        self.dfn = {t: 1.0 for t in self.teams}
        prior = 3 * self.avg      # like three average matches
        for _ in range(25):
            af, ae = {t: prior for t in self.teams}, {t: prior for t in self.teams}
            df, de = dict(af), dict(ae)
            for h, a, gh, ga, w in rows:
                eh, ea = self.avg * self.home * w, self.avg / self.home * w
                af[h] += gh * w; ae[h] += eh * self.dfn[a]
                af[a] += ga * w; ae[a] += ea * self.dfn[h]
                df[a] += gh * w; de[a] += eh * self.att[h]
                df[h] += ga * w; de[h] += ea * self.att[a]
            self.att = {t: af[t] / ae[t] for t in self.teams}
            self.dfn = {t: df[t] / de[t] for t in self.teams}

    def rate_players(self):
        a = ACTUAL_GOALS_SHARE
        self.r = {}
        totals = {pos: [0.0] * 7 for pos in POS}
        for pid, p in self.players.items():
            weeks = []
            for g in self.gws:
                s = self.live[g].get(pid)
                n = len(self.games.get((p["team"], g), []))
                if s and n:
                    weeks.append((g, s, n))
            # Someone currently injured: ignore the recent weeks they missed.
            if p.get("status") != "a" and any(s["minutes"] for _, s, _ in weeks):
                while weeks and weeks[-1][1]["minutes"] == 0:
                    weeks.pop()
            sums = [0.0] * 7      # minutes, goals, assists, bonus, saves, defcon, cards
            mins = {h: [0.0] * 4 for h in MINUTES_HALF_LIVES}   # share, 60+, played, total
            for g, s, n in weeks:
                w = 0.5 ** ((self.cutoff - g) / RATE_HALF_LIFE)
                vals = (s["minutes"],
                        (1 - a) * s["expected_goals"] + a * s["goals_scored"],
                        (1 - a) * s["expected_assists"] + a * s["assists"],
                        s["bonus"], s["saves"], s["defensive_contribution"],
                        s["yellow_cards"] + 3 * s["red_cards"])
                for i, v in enumerate(vals):
                    sums[i] += w * v
                each = s["minutes"] / n
                for h, t in mins.items():
                    m = 0.5 ** ((self.cutoff - g) / h) * n
                    for i, v in enumerate((min(1, each / 90), each >= 60, each > 0, 1)):
                        t[i] += m * v
            for i, v in enumerate(sums):
                totals[p["element_type"]][i] += v
            # +0.15 is a pinch of doubt about anyone's minutes
            share, full, some = (sum(t[i] / (t[3] + 0.15) for t in mins.values()) / len(mins)
                                 for i in range(3))
            basic = (share, full, some)
            self.r[pid] = dict(sums=sums, share=share, full=full, some=some,
                               next=basic, later=basic)
            self.minutes_model(pid, [min(1, s["minutes"] / n / 90) for _, s, n in weeks])
        for pid, p in self.players.items():
            t, r = totals[p["element_type"]], self.r[pid]
            mins = r["sums"][0] + SCEPTICISM_MINUTES
            typical = [x / t[0] if t[0] else 0 for x in t]
            r["p90"] = [(r["sums"][i] + SCEPTICISM_MINUTES * typical[i]) / mins * 90
                        for i in range(1, 7)]

        self.add_price_and_last_season()

    def minutes_model(self, pid, past):
        """Better odds of playing, from the pattern of recent minutes."""
        if len(past) < 2 or not sum(past[-6:]):
            return
        p, r, h = self.players[pid], self.r[pid], [0] * 5 + past

        def logit(x):
            x = min(0.98, max(0.02, x))
            return math.log(x / (1 - x))
        x = [1, logit(r["full"]), logit(r["some"]), h[-1] >= .66, h[-2] >= .66, h[-3] >= .66,
             h[-1], sum(h[-5:]) / 5, sum(v >= .66 for v in past) / len(past), h[-1] == 0,
             h[-1] == 0 and h[-2] == 0, 0 < h[-1] < .66, p["now_cost"] / 10, p["element_type"] == 1]
        for when, c in MINUTES_MODEL.items():
            full, some = (1 / (1 + math.exp(-sum(a * b for a, b in zip(x, c[k])))) for k in ("full", "some"))
            some = max(some, full)
            a, b, d = c["share"]
            r[when] = (min(1, max(0, a + b * full + d * some)), full, some)
        r["share"], r["full"], r["some"] = r["next"]

    def add_price_and_last_season(self):
        """Goals and assists: lean on price, then last season, when evidence is thin."""
        for pos in (2, 3, 4):
            group = [i for i, p in self.players.items()
                     if p["element_type"] == pos and self.r[i]["sums"][0] > 0]
            if len(group) < 10:
                continue
            cost = {i: p["now_cost"] / 10 for i, p in self.players.items() if p["element_type"] == pos}
            w = {i: self.r[i]["sums"][0] for i in group}
            total = sum(w.values())
            mx = sum(w[i] * cost[i] for i in group) / total
            for j in (1, 2):
                rate = {i: self.r[i]["sums"][j] / w[i] * 90 for i in group}
                my = sum(w[i] * rate[i] for i in group) / total
                var = sum(w[i] * (cost[i] - mx) ** 2 for i in group)
                slope = sum(w[i] * (cost[i] - mx) * (rate[i] - my) for i in group) / var if var else 0
                for i in cost:
                    guess = max(0.3 * my, my + slope * (cost[i] - mx))
                    r, k = self.r[i], PRICE_PRIOR_MINUTES
                    value = (r["sums"][j] * 90 + k * guess) / (r["sums"][0] + k)
                    old = self.last.get(self.players[i].get("code"))
                    if old and old[0] > 0:
                        now = r["sums"][0] + k
                        then = min(old[0], 3000) * LAST_SEASON_SHARE
                        value = (value * now + old[j] / old[0] * 90 * then) / (now + then)
                    r["p90"][j - 1] = value

    def rate_matchups(self):
        """How much each team gives up to defenders, midfielders and forwards,
        compared with what those same players would normally produce."""
        got, usual = {}, {}
        for g in self.gws:
            w = 0.5 ** ((self.cutoff - g) / 12)
            for pid, s in self.live[g].items():
                p = self.players.get(pid)
                if not p or len(s["fx"]) != 1 or not s["minutes"]:
                    continue
                f = next((f for f in self.games.get((p["team"], g), []) if f["id"] == s["fx"][0]), None)
                if not f:
                    continue
                home = f["team_h"] == p["team"]
                opp = f["team_a"] if home else f["team_h"]
                boost = self.dfn[opp] * (self.home if home else 1 / self.home)
                r, key = self.r[pid]["p90"], (opp, p["element_type"])
                got[key] = got.get(key, 0) + w * (s["expected_goals"] * 1.5 + s["expected_assists"])
                usual[key] = usual.get(key, 0) + w * s["minutes"] / 90 * (r[0] * 1.5 + r[1]) * boost
        k = MATCHUP_CAUTION
        self.soft = {key: (got[key] + k) / (usual[key] + k) for key in got}

    def score(self, f):
        """Expected goals for the home and away side, blended with odds if there are any."""
        h, a = f["team_h"], f["team_a"]
        mine = (self.avg * self.home * self.att[h] * self.dfn[a],
                self.avg / self.home * self.att[a] * self.dfn[h])
        odds = self.odds.get(f["id"])
        if not odds:
            return mine
        return tuple(m ** (1 - ODDS_WEIGHT) * o ** ODDS_WEIGHT for m, o in zip(mine, odds))

    def match_points(self, pid, f):
        p, r = self.players[pid], self.r[pid]
        share, full, some = r["next" if f["event"] == self.cutoff else "later"]
        pos, team = p["element_type"], p["team"]
        at_home = f["team_h"] == team
        opp = f["team_a"] if at_home else f["team_h"]
        scored, conceded = self.score(f) if at_home else self.score(f)[::-1]
        boost = scored / (self.avg * self.att[team])
        goals, assists, bonus, saves, defcon, cards = r["p90"]
        soft = self.soft.get((opp, pos), 1)
        goals, assists = goals * soft, assists * soft
        pts = some + full
        pts += share * (goals * boost * GOAL[pos] + assists * boost * 3 + bonus - cards)
        pts += full * math.exp(-conceded) * CLEAN[pos]
        if pos <= 2:
            pts -= share * sum(at_least(k, conceded) for k in (2, 4, 6))
        if pos == 1:
            pts += share * saves * conceded / (self.avg * self.dfn[team]) / 3
        else:
            pts += full * 2 * at_least(DEFCON[pos], defcon)
        return pts, math.exp(-conceded)

    def risk(self, pid, gw, available=1.0):
        """Chance of 10 or more points, and of 2 or fewer, in a gameweek."""
        p, r = self.players[pid], self.r[pid]
        pos, team, total = p["element_type"], p["team"], {0: 1.0}

        def poisson(m, top):
            out = [math.exp(-m) * m ** k / math.factorial(k) for k in range(top)]
            return out + [max(0.0, 1 - sum(out))]
        for f in self.games.get((team, gw), []):
            share, full, some = r["next" if gw == self.cutoff else "later"]
            home = f["team_h"] == team
            opp = f["team_a"] if home else f["team_h"]
            scored, conceded = self.score(f) if home else self.score(f)[::-1]
            boost = scored / (self.avg * self.att[team]) * self.soft.get((opp, pos), 1)
            goals, assists = r["p90"][0] * boost, r["p90"][1] * boost
            sub = some - full
            brief = min(0.6, max(0.1, (share - 0.95 * full) / sub)) if sub > 0.01 else 0.3
            one = {0: 1 - some * available}
            for chance, mins, long in ((full * available, 0.95, True), (sub * available, brief, False)):
                extras = [(0, 1.0)]
                if long:
                    clean = math.exp(-conceded)
                    lost = [(-(k // 2), q / (1 - clean)) for k, q in enumerate(poisson(conceded, 6)) if k]
                    extras = [(CLEAN[pos], clean)] + [(x if pos <= 2 else 0, q * (1 - clean)) for x, q in lost]
                    if pos == 1:
                        m = r["p90"][3] * conceded / (self.avg * self.dfn[team])
                        extras = [(x + k // 3, q * w) for x, q in extras for k, w in enumerate(poisson(m, 9))]
                    else:
                        d = at_least(DEFCON[pos], r["p90"][4])
                        extras = [(x + y, q * w) for x, q in extras for y, w in ((2, d), (0, 1 - d))]
                for g, pg in enumerate(poisson(goals * mins, 4)):
                    for a, pa in enumerate(poisson(assists * mins, 3)):
                        bonus = BONUS[pos][min(g, 2)][min(a, 1)] if long else 0
                        low = int(bonus)
                        for x, q in extras:
                            for b, w in ((low, 1 - bonus + low), (low + 1, bonus - low)):
                                k = (2 if long else 1) + g * GOAL[pos] + a * 3 + x + b
                                one[k] = one.get(k, 0) + chance * pg * pa * q * w
            both = {}
            for x, q in total.items():
                for y, w in one.items():
                    both[x + y] = both.get(x + y, 0) + q * w
            total = both
        return sum(q for x, q in total.items() if x >= 10), sum(q for x, q in total.items() if x <= 2)

    def week_points(self, pid, gw):
        return sum(self.match_points(pid, f)[0]
                   for f in self.games.get((self.players[pid]["team"], gw), []))


def recent_trend(pid, live):
    """Last 4 gameweeks against the ones before: chances and minutes."""
    gws = sorted(live)
    if len(gws) < 8:
        return ""

    def total(group, *keys):
        return sum(live[g][pid][k] for g in group if pid in live[g] for k in keys)
    new, old = gws[-4:], gws[:-4]
    mn, mo = total(new, "minutes"), total(old, "minutes")
    notes = []
    if mn >= 180 and mo >= 270:
        change = (total(new, "expected_goals", "expected_assists") / mn
                  - total(old, "expected_goals", "expected_assists") / mo) * 90
        if abs(change) >= 0.15:
            notes.append("Chances up" if change > 0 else "Chances down")
    change = mn / len(new) - mo / len(old)
    if abs(change) >= 25:
        notes.append("Minutes up" if change > 0 else "Minutes down")
    return ", ".join(notes)


def backtest(data, fixtures, live, last):
    """Predict each past gameweek using only what came before it."""
    gws = sorted(live)
    score = {k: [0.0, 0.0, 0.0, 0] for k in ("model", "form", "season")}
    healthy = dict(data, elements=[
        dict(p, status="a", now_cost=p["now_cost"] - p.get("cost_change_start", 0))
        for p in data["elements"]])
    tested = 0
    for gw in [g for g in gws if g >= 6]:
        m = Model(healthy, fixtures, live, gw, last)
        past = [g for g in gws if g < gw]
        guess = {k: {} for k in score}
        actual = {}
        for pid in m.players:
            hist = [live[g][pid] for g in past if pid in live[g]]
            if pid not in live[gw] or not hist or not m.games.get((m.players[pid]["team"], gw)):
                continue
            if not sum(h["minutes"] for h in hist[-4:]):
                continue
            actual[pid] = live[gw][pid]["total_points"]
            guess["model"][pid] = m.week_points(pid, gw)
            guess["form"][pid] = sum(h["total_points"] for h in hist[-4:]) / len(hist[-4:])
            guess["season"][pid] = sum(h["total_points"] for h in hist) / len(hist)
        if len(actual) < 30:
            continue
        tested += 1
        for k, g in guess.items():
            order = sorted(g, key=lambda i: -g[i])
            score[k][0] += actual[order[0]]
            score[k][1] += sum(actual[i] for i in order[:20]) / 20
            score[k][2] += rank_match(g, actual)
    if not tested:
        return None
    names = {"model": "This model", "form": "Last 4 weeks' points", "season": "Season average"}
    return dict(weeks=tested, rows=[
        dict(name=names[k], captain=v[0] / tested, top=v[1] / tested, match=v[2] / tested)
        for k, v in score.items()])


def rank_match(a, b):
    def ranks(d):
        order, out, i = sorted(d, key=d.get), {}, 0
        while i < len(order):
            j = i
            while j < len(order) and d[order[j]] == d[order[i]]:
                j += 1
            for k in range(i, j):
                out[order[k]] = (i + j - 1) / 2
            i = j
        return out
    ra, rb = ranks(a), ranks(b)
    mid = (len(ra) - 1) / 2
    cov = sum((ra[i] - mid) * (rb[i] - mid) for i in ra)
    va = sum((x - mid) ** 2 for x in ra.values())
    vb = sum((x - mid) ** 2 for x in rb.values())
    return cov / math.sqrt(va * vb) if va and vb else 0


# --------------------------- availability -----------------------------

def return_date(news, today):
    m = re.search(r"(?:back|until)\s+(\d{1,2})\s+([A-Z][a-z]{2})", news or "")
    if not m:
        return None
    try:
        d = datetime.strptime(f"{m[1]} {m[2]} {today.year}", "%d %b %Y").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    if (today - d).days > 180:
        d = d.replace(year=d.year + 1)
    return d


def chances(p, deadlines, today):
    """Chance of being available in each coming gameweek."""
    first = p.get("chance_of_playing_next_round")
    if first is None:
        first = 100 if p.get("status") == "a" else 0
    first /= 100
    back = return_date(p.get("news"), today)
    # FPL dates a ban by the match he can return for, which may be days after that gameweek's deadline.
    ends = list(deadlines[1:]) + [deadlines[-1] + timedelta(days=4)]
    banned = p.get("status") == "s" and back
    out = [0.95 if banned and back < ends[0] else FLAG.get(round(first * 100), first)]
    for i, d in enumerate(deadlines[1:], 1):
        if banned:
            out.append(0.95 if back < ends[i] else 0.0)
        elif first == 1:
            out.append(1.0)
        elif back:
            out.append(0.8 if d >= back else first)
        else:
            out.append(min(1.0, first + (0.25 if first else 0.12) * i))
    return out


# ------------------------------ my notes ------------------------------

def plain(s):
    s = s.replace("ø", "o").replace("Ø", "O").replace("ł", "l").replace("đ", "d")
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def find_player(name, players):
    want = plain(name)
    hits = [p for p in players.values()
            if want in (plain(p["web_name"]), plain(p["first_name"] + " " + p["second_name"]))]
    if not hits:
        hits = [p for p in players.values() if want and want == plain(p["second_name"])]
    return max(hits, key=lambda p: num(p["selected_by_percent"]))["id"] if hits else None


def read_notes(players, gw, typed=None):
    """Notes from the files, or (on the website) team_news.txt plus what the visitor typed."""
    path = HERE / "my_notes.txt"
    if typed is None and not path.exists():
        path.write_text(NOTES_HELP, encoding="utf-8")
    chance, nudge, moves, problems = {}, {}, [], []
    lines = []
    for file in (HERE / "team_news.txt", path):      # yours comes last, so it wins
        if file == path and typed is not None:
            lines += ["[ALL]"] + typed.splitlines()
        elif file.exists():
            lines += ["[ALL]"] + file.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    active = True
    for line in lines:
        line = line.split("#")[0].strip()
        head = re.fullmatch(r"\[\s*(?:GW\s*(\d+)|ALL)\s*\]", line, re.I)
        if head:
            active = head[1] is None or int(head[1]) == gw
            continue
        if not active:
            continue
        if not line:
            continue
        ok = False
        if ">" in line:
            a, b = (find_player(x, players) for x in line.split(">", 1))
            if a and b:
                moves.append((a, b)); ok = True
        elif (m := re.fullmatch(r"(.+?)\s*=\s*(\d{1,3})\s*%?", line)):
            pid = find_player(m[1], players)
            if pid:
                chance[pid] = min(100, int(m[2])) / 100; ok = True
        elif (m := re.fullmatch(r"(.+?)\s*([+-])\s*(\d{1,2})\s*%?", line)):
            pid = find_player(m[1], players)
            if pid:
                nudge[pid] = 1 + min(30, int(m[3])) / 100 * (1 if m[2] == "+" else -1); ok = True
        if not ok:
            problems.append(line)
    return chance, nudge, moves, problems


# ------------------------------ my squad ------------------------------

def team_id():
    path = HERE / "my_team_id.txt"
    if path.exists() and path.read_text().strip().isdigit():
        return int(path.read_text())
    print("\nTo advise on your own squad I need your FPL team ID. On the FPL website, open the\n"
          "Points page. The address looks like .../entry/1234567/event/... and the number\n"
          "after 'entry' is your ID. You can paste the number or the whole address.")
    try:
        text = input("Team ID (or just press Return to skip): ").strip()
    except EOFError:
        return None
    m = re.search(r"entry/(\d+)", text) or re.fullmatch(r"(\d+)", text)
    if not m:
        return None
    return int(m[1])


def load_squad(tid, data, moves):
    players = {p["id"]: p for p in data["elements"]}
    entry = download(f"entry/{tid}/")
    history = download(f"entry/{tid}/history/")
    transfers = download(f"entry/{tid}/transfers/")
    last = max((h["event"] for h in history["current"]), default=None)
    if last is None:
        raise RuntimeError("That team has not played a gameweek yet.")
    used = {c["event"]: c["name"] for c in history["chips"]}
    source = last
    while used.get(source) == "freehit" and source > 1:   # free hit squads vanish
        source -= 1
    picks = download(f"entry/{tid}/event/{source}/picks/")
    squad = [x["element"] for x in picks["picks"]]
    bank = next(h["bank"] for h in history["current"] if h["event"] == source)

    ft = 1
    for i, h in enumerate(sorted(history["current"], key=lambda h: h["event"])):
        if i == 0 or used.get(h["event"]) in ("wildcard", "freehit"):
            continue
        ft = min(5, max(0, ft - h["event_transfers"]) + 1)
    paid = {}
    for t in sorted(transfers, key=lambda t: t["time"]):
        if used.get(t["event"]) != "freehit":
            paid[t["element_in"]] = t["element_in_cost"]
    warnings = []

    def sell(pid):
        p = players[pid]
        cost = paid.get(pid, p["now_cost"] - p.get("cost_change_start", 0))
        gain = p["now_cost"] - cost
        return cost + gain // 2 if gain > 0 else p["now_cost"]
    selling = {i: sell(i) for i in squad}
    for a, b in moves:
        if a in squad and b not in squad and players[a]["element_type"] == players[b]["element_type"]:
            squad[squad.index(a)] = b
            bank += selling.pop(a) - players[b]["now_cost"]
            selling[b] = players[b]["now_cost"]
            ft = max(0, ft - 1)
        else:
            warnings.append(f"{players[a]['web_name']} > {players[b]['web_name']}")
    if FREE_TRANSFERS is not None:
        ft = FREE_TRANSFERS
    return dict(name=entry["name"], ids=squad, bank=bank, selling=selling, ft=ft,
                used=used, warnings=warnings)


FORMATIONS = [(d, m, 10 - d - m) for d in range(3, 6) for m in range(2, 6) if 1 <= 10 - d - m <= 3]


def best_team(ids, pts, pos):
    """Best starting 11, bench and captain for one gameweek."""
    by = {k: sorted((i for i in ids if pos[i] == k), key=lambda i: -pts[i]) for k in POS}
    best, pick = -1e9, None
    for d, m, f in FORMATIONS:
        if len(by[2]) < d or len(by[3]) < m or len(by[4]) < f or not by[1]:
            continue
        xi = by[1][:1] + by[2][:d] + by[3][:m] + by[4][:f]
        s = sum(pts[i] for i in xi)
        if s > best:
            best, pick = s, xi
    order = sorted(pick, key=lambda i: -pts[i])
    inside = set(pick)
    bench = ([i for i in ids if i not in inside and pos[i] == 1]
             + sorted((i for i in ids if i not in inside and pos[i] != 1), key=lambda i: -pts[i]))
    return best, pick, order[:2], bench


def squad_value(ids, weekly, pos):
    total = 0
    for i, pts in enumerate(weekly):
        s, xi, cap, bench = best_team(ids, pts, pos)
        total += LATER_WEEK_WEIGHT ** i * (s + pts[cap[0]] + 0.1 * sum(pts[b] for b in bench))
    return total


def suggest_transfers(sq, players, weekly, pos):
    """The best number of transfers to make now, and which. There is no upper limit, but each
    one must earn its keep: a free transfer could be saved, and a hit costs 4 points."""
    ids, bank, selling, ft = sq["ids"], sq["bank"], sq["selling"], sq["ft"]
    total = {i: sum(LATER_WEEK_WEIGHT ** k * w[i] for k, w in enumerate(weekly)) for i in weekly[0]}
    owned = set(ids)
    clubs = {}
    for i in ids:
        clubs[players[i]["team"]] = clubs.get(players[i]["team"], 0) + 1
    base = squad_value(ids, weekly, pos)
    pools = {k: sorted((i for i in total if pos[i] == k and i not in owned and total[i] > 0),
                       key=lambda i: -total[i]) for k in POS}

    def short(outs, ins):
        """How much money the move is short by (0 if affordable), or None if it breaks the club limit."""
        c = dict(clubs)
        for o in outs:
            c[players[o]["team"]] -= 1
        for n in ins:
            c[players[n]["team"]] = c.get(players[n]["team"], 0) + 1
        if any(c[players[n]["team"]] > 3 for n in ins):
            return None
        return max(0, sum(players[n]["now_cost"] for n in ins) - bank - sum(selling[o] for o in outs))

    def option(outs, ins):
        gain = squad_value([i for i in ids if i not in outs] + list(ins), weekly, pos) - base
        return dict(outs=list(outs), ins=list(ins), gain=gain, hit=4 * max(0, len(outs) - ft))

    singles, one = [], []
    for o in ids:
        pool = pools[pos[o]]
        afford = [n for n in pool if short([o], [n]) == 0][:12]
        cheaper = [n for n in pool if players[n]["now_cost"] <= selling[o] - 5][:4]
        for n in dict.fromkeys(pool[:6] + afford + cheaper):
            singles.append((total[n] - total[o], o, n))
            if n in afford:
                one.append(option([o], [n]))
    singles.sort(reverse=True)
    one.sort(key=lambda x: -x["gain"])
    best = {1: one}
    beam = [(g, (o,), (n,)) for g, o, n in singles]
    for size in range(2, 16):
        grown = {}
        for g, outs, ins in beam:
            for g2, o, n in singles[:None if size == 2 else 90]:
                if o in outs or n in ins or g + g2 <= 0:
                    continue
                key = (frozenset(outs + (o,)), frozenset(ins + (n,)))
                if key not in grown:
                    grown[key] = (g + g2, outs + (o,), ins + (n,))
        legal, close = [], []
        for x in sorted(grown.values(), reverse=True):
            gap = short(x[1], x[2])
            if gap == 0 and len(legal) < (600 if size == 2 else 160):
                legal.append(x)
            elif gap and gap <= 20 and len(close) < 25:
                close.append(x)          # a later downgrade may pay for this
        found = sorted(((option(x[1], x[2]), x) for x in legal), key=lambda y: -y[0]["gain"])
        if not found:
            break
        best[size] = [y[0] for y in found]
        beam = [y[1] for y in found[:25]] + close
        if size > ft + 1 and found[0][0]["gain"] - best[size - 1][0]["gain"] < 4:
            break                        # even the best extra move cannot repay a hit

    def worth(x):
        n = len(x["ins"])
        free = min(n, ft)
        lose = min(free, 1) if ft >= 5 else 0          # a sixth transfer cannot be saved
        return x["gain"] - (free - lose) * MIN_GAIN - 0.5 * lose - (n - free) * (4 + HIT_CAUTION)
    tops = [x[0] for x in best.values() if x]
    choice = max(tops, key=worth, default=None)
    if choice and worth(choice) <= 0:
        choice = None
    shown, seen = [], set()
    for x in one:                        # one line per incoming player
        if x["ins"][0] not in seen:
            seen.add(x["ins"][0]); shown.append(x)
        if len(shown) == 4:
            break
    more = best.get(2, [])[:2] + [x[0] for k, x in best.items() if 2 < k <= max(ft, 3)]
    return choice, shown, [x for x in more if x is not choice]


def improve_squad(ids, money, weekly, players, pos, start=0, rounds=25):
    """Rebuild a whole squad (Wildcard or Free Hit) by repeated best swaps.
    Kept players are charged their full price, which leaves a little money spare. Spending it
    added under 0.1 points a week in tests, so it is better kept as cover for price rises.
    `money` is the bank plus what the current squad sells for."""
    weeks = weekly[start:]
    total = {i: sum(LATER_WEEK_WEIGHT ** k * w[i] for k, w in enumerate(weeks)) for i in weekly[0]}
    pools = {}
    for k in POS:
        group = [i for i in total if pos[i] == k and total[i] > 0]
        best = sorted(group, key=lambda i: -total[i])[:14]
        value = sorted(group, key=lambda i: -total[i] / players[i]["now_cost"])[:8]
        cheap = sorted(group, key=lambda i: (players[i]["now_cost"], -total[i]))[:4]
        pools[k] = list(dict.fromkeys(best + value + cheap))
    cost = lambda x: sum(players[i]["now_cost"] for i in x)

    def fits(x):
        clubs = {}
        for i in x:
            clubs[players[i]["team"]] = clubs.get(players[i]["team"], 0) + 1
        return len(x) == 15 and max(clubs.values()) <= 3 and cost(x) <= money

    def climb(ids):
        ids = list(ids)
        now = squad_value(ids, weeks, pos)
        for _ in range(rounds):
            swaps = [(total[n] - total[o], o, n) for o in ids for n in pools[pos[o]] if n not in ids]
            swaps.sort(reverse=True)
            tries = [((o,), (n,)) for _, o, n in swaps[:90]]
            down = sorted(swaps, key=lambda x: (x[0] / max(1, players[x[1]]["now_cost"]
                                                           - players[x[2]]["now_cost"]))
                          if players[x[1]]["now_cost"] > players[x[2]]["now_cost"] else -1e9, reverse=True)[:14]
            tries += [((a, c), (b, d)) for _, a, b in swaps[:40] for _, c, d in down if a != c and b != d]
            best, pick = now + 1e-6, None
            for outs, ins in tries:
                new = [i for i in ids if i not in outs] + list(ins)
                if fits(new):
                    v = squad_value(new, weeks, pos)
                    if v > best:
                        best, pick = v, new
            if not pick:
                break
            now, ids = best, pick
        return now, ids
    starts = [list(ids)] if fits(ids) else []
    for greed in (0.0, 0.12, 0.2):       # from scratch: points minus a charge for price
        squad, need = [], {1: 2, 2: 5, 3: 5, 4: 3}
        order = sorted((i for k in pools for i in pools[k]),
                       key=lambda i: -(total[i] - greed * len(weeks) * (players[i]["now_cost"] - 40) / 10 * 3))
        floor = {k: min(players[i]["now_cost"] for i in pools[k]) for k in POS}
        for i in order:
            k = pos[i]
            rest = sum(need[j] * floor[j] for j in POS) - floor[k]
            if (need[k] and sum(players[x]["team"] == players[i]["team"] for x in squad) < 3
                    and cost(squad) + players[i]["now_cost"] + rest <= money):
                squad.append(i)
                need[k] -= 1
        if len(squad) == 15 and fits(squad):
            starts.append(squad)
    if not starts:
        return squad_value(ids, weeks, pos), list(ids)
    return max(climb(x) for x in starts)


def plan_ahead(sq, players, weekly, weeks, pos, chips, move=((), ()), width=14):
    """Search over the coming gameweeks for the best sequence of transfers and chips.
    This week's transfer is fixed to `move`, from suggest_transfers: in replays of past
    seasons that beat letting the planner choose it. A Wildcard or Free Hit can replace it."""
    n = len(weekly)
    later = [{i: sum(LATER_WEEK_WEIGHT ** (k - w) * weekly[k][i] for k in range(w, n)) for i in weekly[0]}
             for w in range(n)]
    worth = sq["bank"] + sum(sq["selling"][i] for i in sq["ids"])
    open_ = [[j for j, c in enumerate(chips) if c["start_event"] <= gw <= c["stop_event"]] for gw in weeks]
    keep = [0 if c["stop_event"] <= weeks[-1] else CHIP_SAVE_VALUE.get(c["name"], 10) for c in chips]
    fresh, onceoff = {}, {}
    for w in range(n):
        for j in open_[w]:
            if chips[j]["name"] == "wildcard" and w not in fresh:
                fresh[w] = improve_squad(sq["ids"], worth, weekly, players, pos, w)[1]
            if chips[j]["name"] == "freehit" and w not in onceoff:
                onceoff[w] = improve_squad(sq["ids"], worth, weekly[:w + 1], players, pos, w)[1]
    memo = {}

    def week_score(ids, w):
        key = (ids, w)
        if key not in memo:
            s, xi, cap, bench = best_team(ids, weekly[w], pos)
            extra = sum(weekly[w][b] for b in bench)
            memo[key] = (s + weekly[w][cap[0]] + 0.1 * extra, 0.9 * extra, weekly[w][cap[0]])
        return memo[key]

    def ahead(ids, w):
        return sum(LATER_WEEK_WEIGHT ** k * week_score(ids, k)[0] for k in range(w, n))

    def moves(state, w):
        ids, bank, sell, ft = state["ids"], state["bank"], state["sell"], state["ft"]
        clubs, own = {}, set(ids)
        for i in ids:
            clubs[players[i]["team"]] = clubs.get(players[i]["team"], 0) + 1
        rough, up = later[w], []
        for o in ids:
            have = [i for i in pools[pos[o]] if i not in own]
            fit = [i for i in have if players[i]["now_cost"] <= bank + sell[o]][:6]
            save = [i for i in have if players[i]["now_cost"] <= sell[o] - 5][:3]
            up += [(rough[i] - rough[o], o, i) for i in dict.fromkeys(have[:5] + fit + save)]
        up.sort(reverse=True)

        def ok(outs, ins):
            c = dict(clubs)
            for o in outs:
                c[players[o]["team"]] -= 1
            for i in ins:
                c[players[i]["team"]] = c.get(players[i]["team"], 0) + 1
            return (all(c[players[i]["team"]] <= 3 for i in ins)
                    and bank + sum(sell[o] for o in outs) >= sum(players[i]["now_cost"] for i in ins))
        one = [((o,), (i,)) for g, o, i in up if ok((o,), (i,))][:14]
        two = []
        for (g1, a, b), (g2, c, d) in combinations(up[:70], 2):
            if a != c and b != d and g1 + g2 > 1 and ok((a, c), (b, d)):
                two.append((g1 + g2, (a, c), (b, d)))
        two.sort(reverse=True)
        return [((), ())] + one + [(x, y) for _, x, y in two[:22]]
    pools = {k: sorted((i for i in weekly[0] if pos[i] == k and later[0][i] > 0),
                       key=lambda i: -later[0][i])[:45] for k in POS}
    first = dict(ids=tuple(sorted(sq["ids"])), bank=sq["bank"], sell=dict(sq["selling"]), ft=sq["ft"],
                 left=frozenset(range(len(chips))), got=0.0, steps=[])
    beam = [first]
    for w in range(n):
        grown = {}
        weight = LATER_WEEK_WEIGHT ** w
        for st in beam:
            for outs, ins in (moves(st, w) if w else dict.fromkeys([((), ()), move])):
                paid = max(0, len(outs) - st["ft"])
                if paid > 1 and w:
                    continue
                ids = tuple(sorted([i for i in st["ids"] if i not in outs] + list(ins)))
                sell = {i: st["sell"].get(i, players[i]["now_cost"]) for i in ids}
                bank = st["bank"] + sum(st["sell"][o] for o in outs) - sum(players[i]["now_cost"] for i in ins)
                base, bench, cap = week_score(ids, w)
                options = [(None, base)]
                for j in st["left"]:
                    if j in open_[w]:
                        name = chips[j]["name"]
                        if name == "bboost":
                            options.append((j, base + bench))
                        elif name == "3xc":
                            options.append((j, base + cap))
                        elif name == "freehit" and not outs:
                            options.append((j, week_score(tuple(sorted(onceoff[w])), w)[0]))
                        elif name == "wildcard" and not outs:
                            options.append((j, None))
                if not w and (outs, ins) != move:
                    options = [x for x in options if x[0] is not None
                               and chips[x[0]]["name"] in ("wildcard", "freehit")]
                for j, score in options:
                    name = chips[j]["name"] if j is not None else None
                    i2, b2, s2 = ids, bank, sell
                    if name == "wildcard":
                        i2 = tuple(sorted(fresh[w]))
                        money = bank + sum(sell.values())
                        spent = sum(sell[i] if i in sell else players[i]["now_cost"] for i in i2)
                        if spent > money:
                            continue
                        b2 = money - spent
                        s2 = {i: sell.get(i, players[i]["now_cost"]) for i in i2}
                        score = week_score(i2, w)[0]
                    ft = st["ft"] if name in ("wildcard", "freehit") else min(5, max(0, st["ft"] - len(outs)) + 1)
                    got = st["got"] + weight * (score - paid * (4 + HIT_CAUTION))
                    left = st["left"] - {j}
                    guess = (got + ahead(i2, w + 1) + MIN_GAIN * 0.9 * ft
                             + sum(keep[k] for k in left))
                    step = dict(gw=weeks[w], outs=list(outs), ins=list(ins), hit=4 * paid, chip=name,
                                ids=onceoff[w] if name == "freehit" else list(i2), ft=st["ft"], bank=b2,
                                pts=score - 4 * paid)
                    if name == "wildcard":
                        step["outs"] = [i for i in st["ids"] if i not in i2]
                        step["ins"] = [i for i in i2 if i not in st["ids"]]
                    key = (i2, ft, left)
                    if key not in grown or guess > grown[key]["guess"]:
                        grown[key] = dict(ids=i2, bank=b2, sell=s2, ft=ft, left=left, got=got, guess=guess,
                                          steps=st["steps"] + [step])
        ranked = sorted(grown.values(), key=lambda x: -x["guess"])
        beam, seen = [], {}
        for x in ranked:       # keep some variety in the first move
            tag = str((x["steps"][0]["outs"], x["steps"][0]["ins"], x["steps"][0]["chip"]))
            if seen.get(tag, 0) < 5:
                seen[tag] = seen.get(tag, 0) + 1
                beam.append(x)
            if len(beam) == width:
                break
    plan = beam[0]
    still = sum(week_score(first["ids"], w)[0] for w in range(n))
    return dict(steps=plan["steps"], total=sum(x["pts"] for x in plan["steps"]), still=still,
                left=plan["left"], fresh=fresh, onceoff=onceoff)


CHIP_NAMES = {"wildcard": "Wildcard", "freehit": "Free Hit", "bboost": "Bench Boost",
              "3xc": "Triple Captain", "manager": "Assistant Manager"}


def open_chips(sq, data, gw):
    """Chips not used yet whose window has not closed."""
    return [c for c in data.get("chips", [])
            if c["stop_event"] >= gw and c["name"] in CHIP_SAVE_VALUE
            and not any(n == c["name"] and c["start_event"] <= g <= c["stop_event"]
                        for g, n in sq["used"].items())]


# Blank and double gameweeks experts expect but FPL has not confirmed. Once FPL moves a match,
# the site sees it for itself and shows the confirmed version instead.
EXPECTED_CHECKED = "27 December 2026"
EXPECTED_SEASON = 2026
EXPECTED = [
    dict(gws=[25, 26], kind="double", sure="Possible", why="Matches moved from gameweek 30 could be played early.",
         known="From early February"),
    dict(gws=[30], kind="blank", sure="Likely", why="It clashes with the Carabao Cup final, so two of these four matches should move.",
         known="After 2 February", risk=[("MCI", "MUN"), ("EVE", "TOT"), ("FUL", "LIV"), ("IPS", "CRY")]),
    dict(gws=[32], kind="double", sure="Likely", why="There is a free midweek for rearranged matches.", known="February or later"),
    dict(gws=[33], kind="blank", sure="Likely", why="It clashes with the FA Cup semi-finals.", known="After the quarter-finals in early April"),
    dict(gws=[35, 36], kind="double", sure="Likely", why="Free midweeks for matches moved from gameweek 33.", known="April"),
]


def blanks_and_doubles(data, fixtures, start, mine, names):
    """Confirmed blanks and doubles from FPL's own list, then the expected ones it does not show yet."""
    short, count = {t["id"]: t["short_name"] for t in data["teams"]}, {}
    for f in fixtures:
        if f["event"] and f["event"] >= start:
            week = count.setdefault(f["event"], {})
            for t in (f["team_h"], f["team_a"]):
                week[t] = week.get(t, 0) + 1
    owned = lambda clubs: [names[i] for i, t in mine if short[t] in clubs]
    out, seen = [], set()
    for gw, week in sorted(count.items()):
        if len(week) < 8:                     # not a real list of matches yet
            continue
        for kind, clubs in (("blank", [short[t] for t in short if t not in week]),
                            ("double", [short[t] for t, n in week.items() if n > 1])):
            if clubs:
                seen.add((gw, kind))
                out.append(dict(order=gw, gw=str(gw), kind=kind, status="Confirmed", teams=", ".join(sorted(clubs)),
                                why="", known="", mine=owned(clubs)))
    if int(data["events"][0]["deadline_time"][:4]) == EXPECTED_SEASON:
        pairs = {(f["event"], short[f["team_h"]], short[f["team_a"]]) for f in fixtures}
        for x in EXPECTED:
            if x["gws"][-1] < start or any((g, x["kind"]) in seen for g in x["gws"]):
                continue
            risk = [m for m in x.get("risk", []) if (x["gws"][0], *m) in pairs]
            clubs = [t for m in risk for t in m]
            out.append(dict(order=x["gws"][0], gw=" or ".join(map(str, x["gws"])), kind=x["kind"], status=x["sure"],
                            teams=", ".join(f"{a} v {b}" for a, b in risk) or "Not known yet", why=x["why"],
                            known=x["known"], mine=owned(clubs)))
    return sorted(out, key=lambda x: x["order"])


def chip_targets(calendar):
    """The kind of week each saved chip is waiting for."""
    weeks = lambda kind: [x["gw"] for x in calendar if x["kind"] == kind and x["status"] != "Possible"]
    blank, double = weeks("blank"), weeks("double")
    say = lambda kind, l: f"the {kind} gameweeks around {' and '.join(l[:2]) if len(l) < 3 else ', '.join(l[:-1]) + ' and ' + l[-1]}"
    out = {}
    if blank:
        out["freehit"] = say("blank", blank)
    if double:
        out["bboost"] = out["3xc"] = say("double", double)      # a Wildcard does well early too
    return out


def compare_chips(sq, players, weekly, weeks, pos, names, chips, plan, normal, hit, targets=None):
    """Each playable chip against your best week without it, player by player.
    `normal` is your squad after the suggested transfers and `hit` is what they cost."""
    out, planned = [], {}
    for k, x in enumerate(plan["steps"]):
        if x["chip"]:
            planned.setdefault(x["chip"], k)

    def total(ids, k):
        return best_team(ids, weekly[k], pos)[0] + weekly[k][best_team(ids, weekly[k], pos)[2][0]]

    def swaps(old, new, worth):
        """Players only in the old list beside players only in the new one."""
        side = [sorted((i for i in a if i not in b), key=lambda i: (pos[i], -worth[i])) for a, b in ((old, new), (new, old))]
        return [[names[a], round(worth[a], 1), names[b], round(worth[b], 1)] for a, b in zip(*side)]
    for c in chips:
        name = c["name"]
        open_ = [k for k, w in enumerate(weeks) if c["start_event"] <= w <= c["stop_event"]]
        if not open_ or open_[0]:
            continue
        last, now = c["stop_event"] <= weeks[-1], planned.get(name) == 0
        own = {k: normal for k in open_}
        if planned.get(name) and name in ("bboost", "3xc"):      # judge it on the team you would have by then
            own[planned[name]] = plan["steps"][planned[name]]["ids"]
        base = {k: total(own[k], k) - (hit if not k else 0) for k in open_}
        item = dict(name=CHIP_NAMES[name], now=now, rows=[], squad=[], notes=[], same=[], span=1)
        if name == "wildcard":
            new = plan["fresh"][0]
            worth = sq["bank"] + sum(sq["selling"][i] for i in sq["ids"])
            sell = {i: sq["selling"].get(i, players[i]["now_cost"]) for i in new}
            rebuilt = dict(ids=list(new), selling=sell, bank=max(0, worth - sum(sell.values())), ft=max(0, sq["ft"] - 1))
            move = (tuple(i for i in sq["ids"] if i not in normal), tuple(i for i in normal if i not in sq["ids"]))
            without = plan_ahead(sq, players, weekly, weeks, pos, [], move)["total"]
            with_ = plan_ahead(rebuilt, players, weekly, weeks, pos, [])["total"]
            times, focus, item["span"] = {0: with_ - without}, 0, len(weeks)
            points = {i: sum(w[i] for w in weekly) for i in weekly[0]}
            item["rows"] = swaps(sq["ids"], new, points)
            item["same"] = [names[i] for i in new if i in sq["ids"]]
        else:
            if name == "freehit":
                times = {k: total(plan["onceoff"][k], k) - base[k] for k in open_}
            elif name == "bboost":
                times = {k: sum(weekly[k][b] for b in best_team(own[k], weekly[k], pos)[3]) for k in open_}
            else:
                times = {k: weekly[k][best_team(own[k], weekly[k], pos)[2][0]] for k in open_}
            focus = planned.get(name, max(times, key=times.get))
            focus = focus if focus in times else max(times, key=times.get)
            without, with_ = base[focus], base[focus] + times[focus]
            _, xi, cap, bench = best_team(own[focus], weekly[focus], pos)
            if name == "freehit":
                new = plan["onceoff"][focus]
                _, xi2, cap2, _ = best_team(new, weekly[focus], pos)
                item["rows"] = swaps(xi, xi2, weekly[focus])
                item["same"] = [names[i] for i in xi2 if i in xi]
                was, new_in = ([i for i in x if i not in y] for x, y in ((sq["ids"], new), (new, sq["ids"])))
                was, new_in = (sorted(x, key=lambda i: (pos[i], -weekly[focus][i])) for x in (was, new_in))
                item["squad"] = [[names[a], round(weekly[focus][a], 1), names[b], round(weekly[focus][b], 1),
                                  "Starts" if b in xi2 else "Bench", b in normal] for a, b in zip(was, new_in)]
                a, b = cap[0], cap2[0]
                if a != b:
                    item["rows"].append([f"{names[a]} (captain bonus)", round(weekly[focus][a], 1),
                                         f"{names[b]} (captain bonus)", round(weekly[focus][b], 1)])
                if hit and not focus:
                    item["rows"].append([f"{hit}-point hit", -hit, "No hit", 0])
            elif name == "bboost":
                item["rows"] = [["", 0, names[b], round(weekly[focus][b], 1)] for b in bench]
            else:
                item["rows"] = [[f"{names[cap[0]]}, doubled", round(2 * weekly[focus][cap[0]], 1),
                                 f"{names[cap[0]]}, tripled", round(3 * weekly[focus][cap[0]], 1)]]
        gain = times[focus]
        if name in ("wildcard", "freehit"):
            n = sum(i not in sq["ids"] for i in new)
            cost = 4 * max(0, n - sq["ft"])
            text = f"{n} change{'' if n == 1 else 's'} to your squad of 15"
            text += f", {sum(i not in sq['ids'] for i in xi2)} of them in the starting line-up. " if name == "freehit" else ". "
            text += (f"With {sq['ft']} free transfer{'' if sq['ft'] == 1 else 's'}, making them all yourself this week would cost "
                     f"{cost} points in hits." if cost else "Your free transfers cover them all, so you could make them without a chip.")
            item["notes"].append(text)
            if name == "freehit" and sq["ft"] and not focus:
                a, b, m = suggest_transfers(sq, players, [weekly[0]], pos)
                free = max([x["gain"] for x in [a] + b + m if x and not x["hit"]], default=0)
                most = total(new, 0) - total(sq["ids"], 0)
                if most > 0.5:
                    item["notes"].append(
                        f"Free transfers aimed only at this week could gain about {max(0, free):.0f} of the {most:.0f} points "
                        "the Free Hit adds to your squad as it is now"
                        + (", so they do most of the job." if free >= 0.6 * most else "."))
        later = {k: v for k, v in times.items() if k != focus}
        rival = max(later, key=later.get) if later else None
        save = CHIP_SAVE_VALUE[name]
        good = f"about {save} points, the least the app would want before giving up a chance to use it later"
        if now:
            if rival is not None and later[rival] > gain - 0.5:
                item["verdict"] = "Close call on timing"
                item["reason"] = f"Gameweek {weeks[rival]} is worth about the same, so either week is fine."
            elif last and gain < 3:
                item["verdict"] = "Play it, for a small gain"
                item["reason"] = f"It expires after gameweek {c['stop_event']}, so a small gain beats none."
            elif last:
                item["verdict"] = "Worth playing this week"
                item["reason"] = f"It expires after gameweek {c['stop_event']}, " + (
                    "and this is the best week left for it." if later else "so there is little reason to save it.")
            elif gain < save:
                item["verdict"] = "Close call"
                item["reason"] = (f"This is under {good}. The plan as a whole still comes out slightly ahead by playing it now.")
            else:
                item["verdict"] = "Worth playing this week"
                item["reason"] = f"This beats {good}."
        elif name in planned:
            item["verdict"] = f"Wait for gameweek {weeks[planned[name]]}"
            other = plan["steps"][0]["chip"]
            item["reason"] = (f"You can only play one chip a week, and the {CHIP_NAMES[other]} is the better choice now."
                              if other else "The plan gains more by using it then.") + " Check again nearer the time."
        elif last:
            item["verdict"] = "Likely to go unused"
            item["reason"] = ("You can only play one chip a week, and your others are expected to gain more before this one expires."
                              if len(chips) > 1 else "It is not expected to beat your normal team before it expires.")
        else:
            item["verdict"] = "Save it"
            item["reason"] = (f"That is about level with {good.replace("about ", "the ", 1)}." if save - 0.5 <= gain < save else
                              f"That is under {good}." if gain < save else
                              "The gain is good, but another chip or your normal transfers come out ahead overall.")
        if not now and not last and targets and targets.get(name):
            item["notes"].append(f"What to save it for: {targets[name]}. Not all of these are confirmed.")
        item.update(gw=weeks[focus], without=round(without, 1), with_=round(with_, 1), gain=round(with_ - without, 1),
                    times=[[weeks[k], round(v, 1)] for k, v in times.items()] if len(times) > 1 and not (planned.get(name) and plan['steps'][0]['chip']) else [],
                    expires=c["stop_event"], left=c["stop_event"] - weeks[0] + 1)
        out.append(item)
    return sorted(out, key=lambda x: (not x["now"], x["left"]))


def price_nights(data, now, deadline):
    """[(night, position in FPL's list)] for the price updates left before the deadline."""
    listed = ((data.get("game_config") or {}).get("settings") or {}).get("price_change_deadlines") or []
    nights = [(datetime.fromisoformat(t.replace("Z", "+00:00")), k) for k, t in enumerate(listed)]
    return [(t, k) for t, k in nights if now < t < deadline]


def price_move(p, nights, now):
    """(+1 or -1, night, sure) if FPL's own predictor points to a price change in time, else None."""
    lock = p.get("price_change_locked_until")
    if p.get("price_change_percent") is None or not nights:
        return None
    current, rate = num(p["price_change_percent"]), num(p.get("price_change_hourly_rate"))
    ahead = {x.get("offset"): num(x.get("projected_percent")) for x in p.get("price_change_projections") or []}
    use = any(ahead.values())
    last = 0
    for night, k in nights:
        if lock and str(lock) > night.isoformat():
            continue
        last = ahead.get(k, 0) if use else current + rate * (night - now).total_seconds() / 3600
        if abs(last) >= 100:
            return (1 if last > 0 else -1, night, use or not p.get("price_change_calibrating"))
    return (1 if last > 0 else -1, nights[-1][0], False) if abs(last) >= 90 else None


def sale_loss(i, players, sq):
    """What you lose, in tenths of a million, if a player you are selling drops one step in price."""
    price, sell = players[i]["now_cost"], sq["selling"].get(i, players[i]["now_cost"])
    paid = 2 * sell - price if sell < price else None     # half of any profit is lost, so a fall may cost nothing
    new = price - 1
    return sell - (min(sell, new) if paid is None else paid + max(0, new - paid) // 2)


def money_warning(outs, ins, sq, players, names, moves, chip=None):
    """The last moment these changes are affordable, if price changes before the deadline would break them."""
    if not ins:
        return None
    spare = sq["bank"] + sum(sq["selling"][i] for i in outs) - sum(players[i]["now_cost"] for i in ins)
    steps = [(moves[i][1], 1, i, True, moves[i][2]) for i in ins if moves.get(i) and moves[i][0] > 0]
    steps += [(moves[i][1], k, i, False, moves[i][2]) for i in outs
              if moves.get(i) and moves[i][0] < 0 and (k := sale_loss(i, players, sq)) > 0]
    steps.sort(key=lambda x: (x[0], names[x[2]]))
    out = dict(spare=round(spare / 10, 1), chip=chip, when=None)
    for sure in (True, False):           # first the changes FPL expects, then the ones that are only close
        lost, seen = 0, []
        for k, (night, cost, i, up, certain) in enumerate(steps):
            if sure and not certain:
                continue
            lost += cost
            seen.append([names[i], "rise" if up else "fall"])
            last = all(x[0] != night or (sure and not x[4]) for x in steps[k + 1:])
            if lost > spare and last:
                return dict(out, when=night.isoformat(), sure=sure, moves=seen, short=round((lost - spare) / 10, 1))
    return out


def when_to_move(outs, ins, sq, players, names, moves, to_play, after):
    """Go now to beat a price change, or wait for team news?"""
    up = [i for i in ins if moves.get(i) and moves[i][0] > 0]
    down = [i for i in outs if moves.get(i) and moves[i][0] < 0]
    if not up and not down:
        return "No price change is expected to affect this, so wait for the team news before the deadline."
    lost = len(up)
    lost += sum(sale_loss(i, players, sq) for i in down)
    what = [f"{names[i]} is {'expected to' if moves[i][2] else 'close to a'} {'rise' if i in up else 'fall'} in price"
            for i in up + down]
    first = min(moves[i][1] for i in up + down)
    text = " and ".join(what) + f" at {{{{{first.isoformat()}}}}}. "
    waiting = [names[i] for i in list(outs) + list(ins) if i in to_play]
    if lost > after:
        text += "After that you could no longer afford this move, so go before then if you are set on it."
        if waiting:
            text += (f" {' and '.join(waiting)} still {'has' if len(waiting) == 1 else 'have'} a match to play this "
                     "gameweek, so there is a risk of an injury after you commit.")
    elif lost:
        text += (f"Going early saves £{lost / 10:.1f}m, but you can afford it either way. That is worth very little, so "
                 "wait for the team news unless you are certain.")
    else:
        text += "It would not cost you anything, so wait for the team news."
    return text


def explain(sq, plan, best, singles, chips, weekly, weeks, pos, players, names, ok, minutes, games,
            seen, danger, outlook, timing, normal, hit, compare):
    """Short plain-English reasons for this week's advice, as [title, text] pairs."""
    now, ids, n, out = plan["steps"][0], sq["ids"], len(weeks), []
    span = f"the next {n} gameweeks" if n > 1 else "this gameweek"

    def week(x, k):
        s, _, cap, bench = best_team(x, weekly[k], pos)
        return s + weekly[k][cap[0]], sum(weekly[k][b] for b in bench), weekly[k][cap[0]], cap[0]

    def count(k, one, many):
        return f"{k} {one if k == 1 else many}"

    def squad_trouble():
        eleven = best_team(ids, weekly[0], pos)[1]
        bits = []
        blank = sum(not games(i, weeks[0]) for i in ids)
        hurt = sum(ok[i] < 0.75 for i in ids)
        hard = sum(bool(g) and min(m[2] for m in g) >= 4 for g in (games(i, weeks[0]) for i in eleven))
        if blank:
            bits.append(f"{count(blank, 'player has', 'players have')} no match")
        if hurt:
            bits.append(f"{count(hurt, 'player is', 'players are')} injured, banned or doubtful")
        if hard >= 4:
            bits.append(f"{hard} of your best 11 have hard matches")
        return f"In your current squad, {' and '.join([', '.join(bits[:-1]), bits[-1]] if len(bits) > 1 else bits)}." if bits else ""

    chip = now["chip"]
    if chip:
        c = next(x for x in chips if x["name"] == chip and x["start_event"] <= weeks[0] <= x["stop_event"])
        open_ = [k for k, w in enumerate(weeks) if w <= c["stop_event"]]
        if chip == "wildcard":
            x = next(x for x in compare if x["now"])
            text = [f"Rebuilding changes {count(len(now['ins']), 'player', 'players')} and is worth about "
                    f"{x['gain']:.0f} points over {span}, compared with your best normal transfers.", squad_trouble()]
        else:
            if chip == "freehit":
                own = {k: week(normal, k)[0] - (0 if k else hit) for k in open_}
                gains = {k: week(plan["onceoff"][k], k)[0] - own[k] for k in open_ if k in plan["onceoff"]}
                text = [f"A one-week squad is estimated at {week(plan['onceoff'][0], 0)[0]:.0f} points, against "
                        f"{own[0]:.0f} for your own team{' after its best normal transfers' if set(normal) != set(ids) else ''}.",
                        squad_trouble()]
            elif chip == "bboost":
                gains = {k: week(now["ids"], k)[1] for k in open_}
                text = [f"Your bench is estimated at {gains[0]:.0f} points this week, which would normally not count."]
            else:
                gains = {k: week(now["ids"], k)[2] for k in open_}
                who = week(now["ids"], 0)[3]
                double = len(games(who, weeks[0])) > 1
                text = [f"{names[who]} is estimated at {gains[0]:.1f} points{', with two matches this week' if double else ''}, "
                        "and this chip counts them one extra time."]
            others = {k: v for k, v in gains.items() if k}
            if others:
                k = max(others, key=others.get)
                if abs(others[k] - gains[0]) < 0.5:
                    text.append(f"Gameweek {weeks[k]} looks about as good, so the timing is a close call.")
                elif others[k] <= gains[0]:
                    text.append(f"It is the best week for it in this plan: the next best is gameweek {weeks[k]}, "
                                f"where it would add about {others[k]:.0f} against {gains[0]:.0f} now.")
                elif plan["steps"][k]["chip"]:
                    text.append(f"Gameweek {weeks[k]} looks better for it, but the plan uses your "
                                f"{CHIP_NAMES[plan['steps'][k]['chip']]} then, and you can only play one a week.")
        left = c["stop_event"] - weeks[0]
        if left < n:
            text.append("This is the last week you can use it." if not left else
                        f"You lose it if it is not used by gameweek {c['stop_event']}, so there is little reason to save it.")
        else:
            text.append("That beats what the app expects from saving it for a double gameweek later.")
        out.append([CHIP_NAMES[chip], " ".join(x for x in text if x)])

    ahead = {i: sum(w[i] for w in weekly) for i in weekly[0]}

    def why_out(i):
        if ok[i] < 0.75:
            return (players[i].get("news") or "he may not play").rstrip(".")
        if minutes(i) < 50:
            return "he is not playing enough minutes"
        hard = sum(bool(g) and min(m[2] for m in g) >= 4 for g in (games(i, w) for w in weeks))
        return f"{hard} of his next {n} gameweeks are hard" if hard * 2 >= n and hard > 1 else ""

    def why_in(i):
        good = sum(any(m[2] <= 2 for m in games(i, w)) for w in weeks)
        bits = [f"{good} of his next {n} gameweeks are favourable" if good * 2 >= n and good > 1 else "",
                "he takes penalties" if players[i].get("penalties_order") == 1 else "",
                f"his eye test is {seen[i][0]} out of 100" if i in seen and seen[i][0] >= 80 else ""]
        return " and ".join([x for x in bits if x][:2])
    if chip in ("wildcard", "freehit"):
        if chip == "freehit":
            out.append(["No transfer", "Your own squad comes back next week, so your free transfers are kept for then."])
    elif now["ins"]:
        text = []
        order = lambda x: sorted(x, key=lambda i: (pos[i], -ahead[i]))
        for a, b in zip(order(now["outs"]), order(now["ins"])):
            if len(now["ins"]) > 3:
                text.append(f"{names[a]} to {names[b]}: {ahead[a]:.0f} to {ahead[b]:.0f} points over {span}.")
                continue
            line = f"{names[b]} is estimated at {ahead[b]:.0f} points over {span}, against {ahead[a]:.0f} for {names[a]}."
            for who, why in ((b, why_in(b)), (a, why_out(a))):
                if why:
                    line += f" {names[who]}: {why}."
            text.append(line)
        gain = squad_value(now["ids"], weekly, pos) - squad_value(ids, weekly, pos)
        if now["hit"]:
            text.append(f"It costs {now['hit']} points now, but should still leave you about {gain - now['hit']:.0f} better off. "
                        f"The app only suggests a hit when each extra move earns back its 4 points with at least "
                        f"{HIT_CAUTION:.0f} to spare.")
        elif gain < MIN_GAIN * len(now["ins"]) + 1:
            text.append("The gain is small, so this is a close call.")
        out.append(["Transfer" if len(now["ins"]) == 1 else "Transfers", " ".join(text)])
        out.append(["When to do it", timing(now["outs"], now["ins"], now["bank"])])
    else:
        top = singles[0] if singles else None
        if not top or top["gain"] < 0.2:
            text = "No move you can afford improves your team, so keep it for a later week."
        else:
            move = f"{names[top['outs'][0]]} to {names[top['ins'][0]]}"
            if top["hit"]:
                text = (f"You have no free transfer. The best move, {move}, adds about {max(0, top['gain']):.1f} points "
                        f"over {span}, which does not cover the 4-point cost.")
            else:
                text = (f"The best move, {move}, adds only about {max(0, top['gain']):.1f} points over {span}. "
                        + (f"The app looks for at least {MIN_GAIN:.0f}, because a saved transfer lets you make two good "
                           "moves in a later week." if sq["ft"] < 5 else "That is too little to be worth making."))
        out.append(["No transfer", text])

    cap = best_team(now["ids"], weekly[0], pos)[2]
    text = f"{names[cap[0]]} has the highest estimate in your team, {weekly[0][cap[0]]:.1f} points before doubling"
    gap = weekly[0][cap[0]] - weekly[0][cap[1]]
    text += f", ahead of {names[cap[1]]} on {weekly[0][cap[1]]:.1f}." + (" That is close, so either is fine." if gap < 0.3 else "")
    out.append(["Captain", f"{text} {outlook(cap[0])} He has a {100 * danger[cap[0]][0]:.0f}% chance of 10 or more points."
                + (" He also takes penalties." if players[cap[0]].get("penalties_order") == 1 else "")])
    return out


# -------------------------------- run ---------------------------------

PAST = {}                            # predictions for past gameweeks are the same for every visitor
REPORT_WEEKS = 6


def past_view(data, fixtures, live, last, gw):
    """What the app would have expected before the deadline of a past gameweek, using that week's
    injuries and prices. Bookmaker odds are not kept, so they are left out."""
    key = (gw, len(live), data["events"][0]["deadline_time"])
    if key in PAST:
        return PAST[key]
    year = int(data["events"][0]["deadline_time"][:4])
    saved = HERE / "fpl_cache" / f"{year}_status_gw{gw - 1}.json"
    try:
        snap = json.loads(saved.read_text())
    except (OSError, ValueError):
        text = fetch_text("https://raw.githubusercontent.com/olbauday/FPL-Core-Insights/main/data/"
                          f"{year}-{year + 1}/By%20Tournament/Premier%20League/GW{gw - 1}/playerstats.csv")
        snap = {str(int(num(x["id"]))): [x["status"], x["chance_of_playing_next_round"], x["news"], num(x["now_cost"])]
                for x in csv.DictReader(io.StringIO(text))}
        if len(snap) < 300:
            raise RuntimeError(f"No player status for gameweek {gw - 1}.")
        saved.parent.mkdir(exist_ok=True)
        saved.write_text(json.dumps(snap))
    elements = []
    for p in data["elements"]:
        if str(p["id"]) in snap:
            status, odds, news, cost = snap[str(p["id"])]
            elements.append(dict(p, status=status, news=news, now_cost=round(10 * cost),
                                 chance_of_playing_next_round=num(odds) if odds not in ("", None) else None))
    ends = {e["id"]: datetime.fromisoformat(e["deadline_time"].replace("Z", "+00:00")) for e in data["events"]}
    weeks = [w for w in range(gw, gw + WEEKS_AHEAD) if w in ends]
    model = Model(dict(data, elements=elements), fixtures, live, gw, last)
    weekly = [{} for _ in weeks]
    for i, p in model.players.items():
        ok = [0] * len(weeks) if p["status"] == "u" else chances(p, [ends[w] for w in weeks], ends[gw])
        for k, w in enumerate(weeks):
            weekly[k][i] = max(0, model.week_points(i, w) * ok[k])
    PAST[key] = model.players, weekly, {f["id"]: model.score(f) for f in fixtures if f["event"] == gw}
    return PAST[key]


def real_score(xi, bench, captains, week, pos):
    """Points a team really scored, with automatic substitutes: (total, {player: points counted})."""
    played = lambda i: week.get(i, {}).get("minutes", 0) > 0
    team, spare = list(xi), [b for b in bench if played(b)]
    for i in xi:
        if played(i):
            continue
        for b in spare:
            new = [b if x == i else x for x in team]
            shape = {k: sum(pos[x] == k for x in new) for k in POS}
            if shape[1] == 1 and shape[2] >= 3 and shape[3] >= 2 and shape[4] >= 1:
                team = new
                spare.remove(b)
                break
    got = {i: week.get(i, {}).get("total_points", 0) for i in team if played(i)}
    lead = next((c for c in captains if played(c)), None)
    if lead in got:
        got[lead] *= 2
    return sum(got.values()), got


def replay_advice(tid, history, transfers, data, fixtures, live, last, gw):
    """What the app would have told this team before a past deadline, or None if that cannot be worked out."""
    mine = {h["event"]: h for h in history["current"]}
    used = {c["event"]: c["name"] for c in history["chips"]}
    now = {p["id"]: p for p in data["elements"]}
    pos = {i: p["element_type"] for i, p in now.items()}
    source = gw - 1
    while used.get(source) == "freehit" and source > 1:      # free hit squads vanish
        source -= 1
    if source not in mine:
        return None
    players, weekly, _ = past_view(data, fixtures, live, last, gw)
    before = [x["element"] for x in download(f"entry/{tid}/event/{source}/picks/")["picks"]]
    if any(i not in players for i in before) or len(before) != 15:
        return None
    ft = 1
    for h in sorted(mine)[1:]:
        if h < gw and used.get(h) not in ("wildcard", "freehit"):
            ft = min(5, max(0, ft - mine[h]["event_transfers"]) + 1)
    paid = {t["element_in"]: t["element_in_cost"] for t in sorted(transfers, key=lambda t: t["time"])
            if t["event"] < gw and used.get(t["event"]) != "freehit"}

    def sell(i):
        price = players[i]["now_cost"]
        gain = price - paid.get(i, now[i]["now_cost"] - (now[i].get("cost_change_start") or 0))
        return price - gain + gain // 2 if gain > 0 else price
    sq = dict(ids=before, bank=mine[source]["bank"], selling={i: sell(i) for i in before}, ft=ft)
    best = suggest_transfers(sq, players, weekly, pos)[0] or dict(outs=[], ins=[], hit=0)
    return before, best, [i for i in before if i not in best["outs"]] + best["ins"], weekly


def report_card(tid, data, fixtures, live, last):
    """The app's advice for recent gameweeks replayed from the squad you had, against what you scored."""
    history, transfers = download(f"entry/{tid}/history/"), download(f"entry/{tid}/transfers/")
    mine = {h["event"]: h for h in history["current"]}
    used = {c["event"]: c["name"] for c in history["chips"]}
    average = {e["id"]: e.get("average_entry_score") for e in data["events"]}
    now = {p["id"]: p for p in data["elements"]}
    pos, names = {i: p["element_type"] for i, p in now.items()}, {i: p["web_name"] for i, p in now.items()}
    points = lambda i, w: live[w].get(i, {}).get("total_points", 0)
    ready = [g for g in sorted(live) if g >= 6 and g in mine and g - 1 in mine][-REPORT_WEEKS:]
    out, detail = [], None
    for gw in ready:
        try:
            past = replay_advice(tid, history, transfers, data, fixtures, live, last, gw)
        except (NotFound, RuntimeError, OSError):
            past = None
        if not past:
            continue
        before, best, ids, weekly = past
        guess, xi, caps, bench = best_team(ids, weekly[0], pos)
        site, got = real_score(xi, bench, caps, live[gw], pos)
        _, xi0, caps0, bench0 = best_team(before, weekly[0], pos)
        still = real_score(xi0, bench0, caps0, live[gw], pos)[0]
        you = mine[gw]["points"] - mine[gw]["event_transfers_cost"]
        out.append(dict(gw=gw, you=you, site=site - best["hit"], still=still, average=average.get(gw),
                        chip=CHIP_NAMES.get(used.get(gw), used.get(gw)), hit=best["hit"],
                        guess=round(guess + weekly[0][caps[0]] - best["hit"], 1),
                        outs=[names[i] for i in best["outs"]], ins=[names[i] for i in best["ins"]],
                        captain=names[caps[0]], captain_points=points(caps[0], gw),
                        since=sum(points(b, w) - points(a, w) for a, b in zip(sorted(best["outs"], key=pos.get),
                                                                             sorted(best["ins"], key=pos.get))
                                  for w in live if w >= gw) - best["hit"]))
        if gw == ready[-1]:
            try:
                week = download(f"entry/{tid}/event/{gw}/picks/")
            except (NotFound, RuntimeError):
                continue
            times = {x["element"]: x["multiplier"] for x in week["picks"]}
            if sum(m * points(i, gw) for i, m in times.items()) != mine[gw]["points"]:
                for x in week.get("automatic_subs", []):
                    times[x["element_out"]], times[x["element_in"]] = 0, 1
            own = {i: m * points(i, gw) for i, m in times.items() if m}
            if sum(own.values()) == mine[gw]["points"]:          # only explain a score that adds up
                rows = [[names[i], own.get(i), got.get(i)] for i in {*own, *got} if own.get(i, 0) != got.get(i, 0)]
                if best["hit"] != mine[gw]["event_transfers_cost"]:
                    rows.append(["Transfer hits", -mine[gw]["event_transfers_cost"], -best["hit"]])
                rows.sort(key=lambda x: -abs((x[2] or 0) - (x[1] or 0)))
                lead = next((x["element"] for x in week["picks"] if x["is_captain"]), None)
                detail = dict(gw=gw, rows=rows, captain=names.get(lead), captain_points=points(lead, gw) if lead else 0)
    return dict(weeks=out, detail=detail) if out else None


def live_setup(tid, data, fixtures, live, last):
    """The gameweek being played, or the last one until the next deadline: everything that no longer changes."""
    current = next((e for e in data["events"] if e["is_current"]), None)
    if not current:
        return None
    gw = current["id"]
    earlier = {g: w for g, w in live.items() if g < gw}
    if len(earlier) < 5:
        return None
    players, weekly, scores = past_view(data, fixtures, earlier, last, gw)
    pos = {i: p["element_type"] for i, p in players.items()}
    out = dict(gw=gw, scores=scores, expected={i: v for i, v in weekly[0].items() if v > 0}, team=None,
               info={p["id"]: (p["web_name"], p["team"], p["element_type"]) for p in data["elements"]},
               teams={t["id"]: t["short_name"] for t in data["teams"]})
    if not tid:
        return out
    history, week = download(f"entry/{tid}/history/"), download(f"entry/{tid}/event/{gw}/picks/")
    picks = sorted(week["picks"], key=lambda x: x["position"])
    for x in week.get("automatic_subs", []):                 # start from the line-up as it was picked
        a, b = (next(p for p in picks if p["element"] == x[k]) for k in ("element_in", "element_out"))
        i, j = picks.index(a), picks.index(b)
        picks[i], picks[j] = b, a
    chip = week.get("active_chip")
    lead = [next((x["element"] for x in picks if x[k]), None) for k in ("is_captain", "is_vice_captain")]
    ids = [x["element"] for x in picks]
    n = 15 if chip == "bboost" else 11
    you = dict(xi=ids[:n], bench=ids[n:], captains=lead, times=3 if chip == "3xc" else 2,
               hit=(week.get("entry_history") or {}).get("event_transfers_cost", 0))
    past = replay_advice(tid, history, download(f"entry/{tid}/transfers/"), data, fixtures, earlier, last, gw)
    site = None
    if past:
        _, best, squad, _ = past
        _, xi, caps, bench = best_team(squad, weekly[0], pos)
        name = lambda x: [out["info"][i][0] for i in x]
        site = dict(xi=xi, bench=bench, captains=caps, times=2, hit=best["hit"], outs=name(best["outs"]), ins=name(best["ins"]))
    out["team"] = dict(chip=CHIP_NAMES.get(chip, chip), you=you, site=site)
    return out


def live_week(gw):
    """Scores and points at this moment, the same for every visitor."""
    raw = download(f"event/{gw}/live/")["elements"]
    return dict(games=download(f"fixtures/?event={gw}"), at=datetime.now(timezone.utc).isoformat(),
                points={x["id"]: (x["stats"]["minutes"], x["stats"]["total_points"]) for x in raw
                        if x["stats"]["minutes"] or x["stats"]["total_points"]})


def live_now(setup, week):
    """Compare the predictions with what has happened so far."""
    if not setup or not week["games"] or not any(f["started"] for f in week["games"]):
        return None
    info, teams, expected, points = setup["info"], setup["teams"], setup["expected"], week["points"]
    over = lambda f: f["finished"] or f["finished_provisional"]
    mine = {}
    for f in week["games"]:
        for t in (f["team_h"], f["team_a"]):
            mine.setdefault(t, []).append(f)
    ended = all(over(f) for f in week["games"])

    def state(i):
        games = mine.get(info[i][1], [])
        if all(over(f) for f in games):
            return "done"
        return "playing" if any(f["started"] and not over(f) for f in games) else "waiting"

    def tally(t):
        """Points so far. Substitutes and the vice-captain only step in once every match is over, as in FPL."""
        team, lead, subs = list(t["xi"]), t["captains"][0], []
        if ended:
            stats = {i: dict(minutes=m, total_points=p) for i, (m, p) in points.items()}
            if len(team) == 11:
                got = real_score(team, t["bench"], [], stats, {i: x[2] for i, x in info.items()})[1]
                subs = [i for i in got if i not in team]
                team = [i for i in team if i in got] + subs + [i for i in team if i not in got][len(subs):]
            if not points.get(lead, (0, 0))[0] and points.get(t["captains"][1], (0, 0))[0]:
                lead = t["captains"][1]
        rows = []
        for i in team:
            times = t["times"] if i == lead else 1
            got, exp, now = times * points.get(i, (0, 0))[1], times * expected.get(i, 0), state(i)
            rows.append(dict(name=info[i][0], team=teams[info[i][1]], pos=info[i][2], got=got, exp=round(exp, 1), state=now,
                             minutes=points.get(i, (0, 0))[0], lead=times, sub=i in subs))
        done = [x for x in rows if x["state"] == "done"]
        rest = 0.0
        for i, x in zip(team, rows):
            if x["state"] == "waiting":
                games = mine.get(info[i][1], [])
                rest += x["exp"] * sum(not f["started"] for f in games) / max(1, len(games))
            elif x["state"] == "playing":
                games = mine[info[i][1]]
                rest += x["exp"] * sum(0 if over(f) else max(0, 90 - (f.get("minutes") or 0)) / 90 for f in games) / len(games)
        total = sum(x["got"] for x in rows) - t["hit"]
        return dict(rows=sorted(rows, key=lambda x: x["pos"]), total=total, hit=t["hit"], done=len(done), size=len(rows),
                    done_got=sum(x["got"] for x in done), done_exp=round(sum(x["exp"] for x in done), 1),
                    start=round(sum(x["exp"] for x in rows) - t["hit"], 1), course=round(total + rest, 1))
    games = []
    for f in sorted(week["games"], key=lambda f: f["kickoff_time"] or ""):
        h, a = setup["scores"].get(f["id"], (None, None))
        games.append(dict(home=teams[f["team_h"]], away=teams[f["team_a"]], hg=h and round(h, 2), ag=a and round(a, 2),
                          hs=f["team_h_score"], as_=f["team_a_score"], when=f["kickoff_time"], minutes=f.get("minutes") or 0,
                          state="done" if over(f) else "playing" if f["started"] else "waiting",
                          hcs=round(100 * math.exp(-a)) if a else None, acs=round(100 * math.exp(-h)) if h else None))
    done = [g for g in games if g["state"] == "done" and g["hg"]]
    summary = dict(games=len(done), of=len(games), goals=sum(g["hs"] + g["as_"] for g in done),
                   goals_exp=round(sum(g["hg"] + g["ag"] for g in done), 1),
                   sheets=sum((g["as_"] == 0) + (g["hs"] == 0) for g in done),
                   sheets_exp=round(sum(g["hcs"] + g["acs"] for g in done) / 100, 1))
    seen = {i: expected[i] for i in expected if i in info and state(i) == "done" and mine.get(info[i][1])}
    actual = lambda i: points.get(i, (0, 0))[1]
    best = sorted(seen, key=lambda i: -seen[i])[:20]
    # Points already scored count as a surprise at once, but a let-down has to wait for full time.
    active = {i: expected[i] for i in expected if i in info and state(i) != "waiting" and mine.get(info[i][1])}

    def card(i):
        note = "Playing now" if state(i) == "playing" else "" if points.get(i, (0, 0))[0] else "Did not play"
        return [info[i][0], teams[info[i][1]], actual(i), round(expected[i], 1), note]
    summary["top"] = [len(best), round(sum(map(actual, best)) / len(best), 1),
                      round(sum(seen[i] for i in best) / len(best), 1)] if len(best) >= 10 else None
    summary["over"] = [card(i) for i in sorted(active, key=lambda i: active[i] - actual(i))[:5] if actual(i) > active[i] + 2]
    summary["under"] = [card(i) for i in sorted(seen, key=lambda i: actual(i) - seen[i])[:5]] if done else []
    team = setup["team"]
    return dict(gw=setup["gw"], at=week["at"], ended=ended, final=all(f["finished"] for f in week["games"]), games=games, summary=summary, chip=team and team["chip"],
                you=team and tally(team["you"]), site=team and team["site"] and tally(team["site"]),
                outs=team and team["site"] and team["site"]["outs"], ins=team and team["site"] and team["site"]["ins"])


def check_sources(data, fixtures, live, last, eye, odds, gw):
    """Check every source on every visit. Returns [name, status, text]; status is ok, wait or bad."""
    out = []
    n, clubs = len(data["elements"]), len(data["teams"])
    fine = n >= 400 and clubs == 20 and len(fixtures) == 380
    out.append(["Players, prices, injuries and fixtures (FPL)", "ok" if fine else "bad",
                f"{n} players, {clubs} clubs, {len(fixtures)} matches."])
    done = [e["id"] for e in data["events"] if e["finished"]]
    missing = [g for g in done if g not in live]
    # Goals credited to players should match the final scores, apart from own goals.
    scored = sum(x["goals_scored"] for g in live.values() for x in g.values())
    total = sum((f["team_h_score"] or 0) + (f["team_a_score"] or 0) for f in fixtures if f["event"] in live)
    fair = total == 0 or 0.9 <= scored / total <= 1.001
    out.append(["Past gameweek scores (FPL)", "ok" if not missing and fair else "bad",
                f"All {len(live)} completed gameweeks loaded, and players' goals match the final scores."
                if not missing and fair else
                f"Missing gameweeks: {', '.join(map(str, missing))}." if missing else
                "Players' goals do not match the final scores."])
    same = seen = 0
    for g in set(eye) & set(live):
        for pid, x in live[g].items():
            if x["minutes"] > 0:
                seen += 1
                same += pid in eye[g] and abs(eye[g][pid][0] - x["minutes"]) <= 5
    agree = same / seen if seen else 0
    behind = len(live) - len(eye)
    out.append(["Eye test (FPL Core Insights)", "bad" if not seen or agree < 0.95 else "wait" if behind else "ok",
                f"{len(eye)} of {len(live)} gameweeks. " + (f"Minutes agree with FPL for {100 * agree:.0f}% of players."
                                                          if seen else "Not available, so it is left out.")])
    known = sum(p.get("code") in last for p in data["elements"])
    out.append(["Last season (vaastav FPL archive)", "ok" if known >= 200 else "bad",
                f"Matched to {known} current players." if known else "Not available, so it is left out."])
    games = sum(f["event"] == gw for f in fixtures)
    out.append(odds_report(odds, games))
    stamp = ((data.get("game_config") or {}).get("status") or {}).get("price_change_last_updated")
    if stamp:
        old = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).total_seconds() / 3600
        out.append(["Price predictor (FPL)", "ok" if old < 6 else "wait", f"Updated {{{{{stamp}}}}}."])
    return out


def check_team(sq, players, live_gw):
    """Check the visitor's own squad. Returns [name, status, text]."""
    count = {k: sum(players[i]["element_type"] == k for i in sq["ids"]) for k in POS}
    fine = list(count.values()) == [2, 5, 5, 3] and sq["bank"] >= 0
    ft = sq["ft"]
    text = (f"{len(sq['ids'])} players, £{sq['bank'] / 10:.1f}m in the bank and {ft} free transfer{'' if ft == 1 else 's'}. "
            + ("This is your squad from before your Free Hit, which comes back next. "
               if sq["used"].get(live_gw) == "freehit" else "")
            + "FPL hides transfers made since the last deadline, so add those in the box at the top.")
    return ["Your team (FPL)", "ok" if fine else "bad", text if fine else
            "Your squad does not add up to a legal team. Check the transfers you typed in the box at the top."]


def build(data, fixtures, live, tid, last, eye, odds=None, test=None, typed=None):
    today = datetime.now(timezone.utc)
    teams = {t["id"]: t["short_name"] for t in data["teams"]}
    upcoming = [e for e in data["events"] if not e["finished"] and not e["is_current"]][:WEEKS_AHEAD]
    if not upcoming:
        raise RuntimeError("There are no gameweeks left this season.")
    if not live:
        raise RuntimeError("No gameweek has finished yet, so there is nothing to learn from.")
    weeks = [e["id"] for e in upcoming]
    deadlines = [datetime.fromisoformat(e["deadline_time"].replace("Z", "+00:00")) for e in upcoming]
    if odds is None:
        odds = load_odds(data["teams"], fixtures, weeks[0])
    health = check_sources(data, fixtures, live, last, eye, odds, weeks[0])
    late = deadlines[0] <= today
    health.append(["Next deadline (FPL)", "wait" if late else "ok",
                   f"Gameweek {weeks[0]} has just started and FPL has not moved on yet. Try again in an hour." if late else
                   f"Gameweek {weeks[0]}, {{{{{upcoming[0]['deadline_time']}}}}}."])
    age = (today - datetime.strptime(EXPECTED_CHECKED, "%d %B %Y").replace(tzinfo=timezone.utc)).days
    health.append(["Blank and double gameweek forecast", "ok" if age <= 45 else "wait",
                   f"Last checked by hand on {EXPECTED_CHECKED}." + (" It may be out of date." if age > 45 else "")])
    if any(name.startswith("Eye test") and state == "bad" for name, state, _ in health):
        eye = {}                         # never use numbers that disagree with FPL
    odds = {k: v for k, v in odds.items() if all(0.2 < x < 6 for x in v)}
    model = Model(data, fixtures, live, weeks[0], last, odds)
    P = model.players
    chance, nudge, moves, problems = read_notes(P, weeks[0], typed)

    weekly, weekly_ok = [{} for _ in weeks], {}
    for pid, p in P.items():
        ok = chances(p, deadlines, today)
        if pid in chance:
            ok = [chance[pid]] + [max(x, chance[pid]) for x in ok[1:]]
        if p.get("status") == "u":
            ok = [0] * len(weeks)
        weekly_ok[pid] = ok[0]
        for i, w in enumerate(weeks):
            weekly[i][pid] = max(0, model.week_points(pid, w) * ok[i] * nudge.get(pid, 1))
    pos = {i: p["element_type"] for i, p in P.items()}
    seen = eye_test(P, eye, live)
    managers = sum(num(p["selected_by_percent"]) for p in P.values()) and (data.get("total_players") or 0)
    names = {i: p["web_name"] for i, p in P.items()}
    nights = price_nights(data, today, deadlines[0])
    prices = {i: x for i, p in P.items() if (x := price_move(p, nights, today))}

    def games(pid, w):
        t, out = P[pid]["team"], []
        for f in model.games.get((t, w), []):
            home = f["team_h"] == t
            opp = f["team_a"] if home else f["team_h"]
            g = model.home if home else 1 / model.home
            k = pos[pid]
            attack = model.dfn[opp] * g
            defend = g / model.att[opp]
            ease = defend if k <= 2 else attack
            level = 1 if ease > 1.25 else 2 if ease > 1.08 else 3 if ease > 0.92 else 4 if ease > 0.78 else 5
            out.append([teams[opp], "H" if home else "A", level])
        return out

    def card(pid, w=0):
        p = P[pid]
        return dict(name=p["web_name"], team=teams[p["team"]], pos=POS[pos[pid]],
                    pts=round(weekly[w][pid], 1), news=p.get("news") or "", games=games(pid, weeks[w]))

    mine, squad = set(), None
    if tid:
        sq = load_squad(tid, data, moves)
        health.insert(0, check_team(sq, P, next((e["id"] for e in data["events"] if e["is_current"]), 0)))
        mine = set(sq["ids"])
        print("Planning ahead (this can take up to a minute)...")
        best, singles, doubles = suggest_transfers(sq, P, weekly, pos)
        chips = open_chips(sq, data, weeks[0])
        plan = plan_ahead(sq, P, weekly, weeks, pos, chips,
                          (tuple(best["outs"]), tuple(best["ins"])) if best else ((), ()))
        now = plan["steps"][0]
        choice = None
        if now["ins"] and now["chip"] != "wildcard":
            choice = dict(outs=now["outs"], ins=now["ins"], hit=now["hit"],
                          gain=squad_value(now["ids"], weekly, pos) - squad_value(sq["ids"], weekly, pos))

        def move(x):
            return dict(outs=[names[i] for i in x["outs"]], ins=[names[i] for i in x["ins"]],
                        eye=[seen[i][0] if i in seen else None for i in x["ins"]],
                        gain=round(x["gain"], 1), hit=x["hit"],
                        left=(sq["bank"] + sum(sq["selling"][i] for i in x["outs"])
                              - sum(P[i]["now_cost"] for i in x["ins"])) / 10)

        def points(x, k):
            s, _, cap, bench = best_team(x["ids"], weekly[k], pos)
            extra = sum(weekly[k][b] for b in bench) if x["chip"] == "bboost" else 0
            return s + weekly[k][cap[0]] * (2 if x["chip"] == "3xc" else 1) + extra - x["hit"]

        def lineup(ids):
            s, xi, cap, bench = best_team(ids, weekly[0], pos)
            return dict(total=round(s + weekly[0][cap[0]], 1), xi=[card(i) for i in xi],
                        captain=names[cap[0]], vice=names[cap[1]], bench=[card(i) for i in bench],
                        captains=[dict(card(i), haul=round(100 * danger[i][0]), blank=round(100 * danger[i][1]),
                                       owned=num(P[i]["selected_by_percent"]))
                                  for i in sorted(xi, key=lambda i: -weekly[0][i])[:5]])
        after = now["ids"]
        danger = {i: model.risk(i, weeks[0], min(1, weekly_ok[i] * nudge.get(i, 1))) for i in after}

        def outlook(i):
            goals = shut = 0
            fs = model.games.get((P[i]["team"], weeks[0]), [])
            for f in fs:
                own, other = model.score(f) if f["team_h"] == P[i]["team"] else model.score(f)[::-1]
                goals, shut = goals + own, max(shut, math.exp(-other))
            if not fs:
                return ""
            if pos[i] <= 2:
                return f"His team has about a {100 * shut:.0f}% chance of a clean sheet."
            return f"His team is expected to score about {goals:.1f} goals{' over two matches' if len(fs) > 1 else ''}."
        unfinished = {t for f in fixtures if f["event"] and f["event"] < weeks[0]
                      and not (f["finished"] or f["finished_provisional"]) for t in (f["team_h"], f["team_a"])
                      if any(e["id"] == f["event"] and e["is_current"] for e in data["events"])}
        to_play = {i for i in P if P[i]["team"] in unfinished}

        def timing(outs, ins, after):
            return when_to_move(outs, ins, sq, P, names, prices, to_play, after)
        watch = [dict(name=names[i], up=prices[i][0] > 0, sure=prices[i][2], when=prices[i][1].isoformat(),
                      mine=i in mine)
                 for i in list(sq["ids"]) + [x for x in now["ins"] if x not in mine]
                 if prices.get(i) and (prices[i][0] < 0 or i not in mine)]
        swap = now["chip"] in ("wildcard", "freehit")
        new_in = [i for i in now["ids"] if i not in mine] if swap else list(now["ins"])
        new_out = [i for i in sq["ids"] if i not in now["ids"]] if swap else list(now["outs"])
        money = money_warning(new_out, new_in, sq, P, names, prices, CHIP_NAMES.get(now["chip"]) if swap else None)
        if swap:
            watch += [dict(name=names[i], up=True, sure=prices[i][2], when=prices[i][1].isoformat(), mine=False)
                      for i in new_in if prices.get(i) and prices[i][0] > 0 and names[i] not in {x["name"] for x in watch}]

        def bulletin(i):
            q = P[i]
            link = q.get("scout_news_link") or ""
            return dict(name=names[i], news=q["news"], when=q.get("news_added"), mine=i in mine,
                        link=link if link.startswith("https://") else "", chance=round(100 * weekly_ok[i]))
        bulletins = [bulletin(i) for i in dict.fromkeys(list(sq["ids"]) + list(now["ins"]))
                     if P[i].get("news") and weekly_ok[i] < 1]
        normal = [i for i in sq["ids"] if not best or i not in best["outs"]] + (list(best["ins"]) if best else [])
        hit = best["hit"] if best else 0
        ahead = blanks_and_doubles(data, fixtures, weeks[0], [(i, P[i]["team"]) for i in sq["ids"]], names)
        compare = compare_chips(sq, P, weekly, weeks, pos, names, chips, plan, normal, hit, chip_targets(ahead))
        why = explain(sq, plan, best, singles, chips, weekly, weeks, pos, P, names, weekly_ok,
                      lambda i: 90 * model.r[i]["share"], games, seen, danger, outlook, timing, normal, hit, compare)
        problems += [f"{w} (already made, or not a valid swap)" for w in sq["warnings"]]
        squad = dict(name=sq["name"], bank=sq["bank"] / 10, ft=sq["ft"],
                     choice=move(choice) if choice else None,
                     singles=[move(x) for x in singles], doubles=[move(x) for x in doubles],
                     lineup=lineup(after), chip=CHIP_NAMES.get(now["chip"]),
                     plan=[dict(gw=x["gw"], outs=[names[i] for i in x["outs"]], ins=[names[i] for i in x["ins"]],
                                hit=x["hit"], chip=CHIP_NAMES.get(x["chip"]), ft=x["ft"], bank=x["bank"] / 10,
                                captain=names[best_team(x["ids"], weekly[k], pos)[2][0]], pts=round(points(x, k), 1),
                                squad=[names[i] for i in x["ids"]] if x["chip"] in ("wildcard", "freehit") else [])
                           for k, x in enumerate(plan["steps"])],
                     plan_gain=round(plan["total"] - plan["still"], 1),
                     chips=compare, ahead=ahead, ahead_checked=EXPECTED_CHECKED, why=why, watch=watch, money=money, bulletins=bulletins)
        try:
            squad["report"] = report_card(tid, data, fixtures, live, last)
        except Exception as problem:     # looking back must never stop this week's advice
            print("  (No report card:", type(problem).__name__, f"{problem})")
            squad["report"] = None
    kinds = {2: "defenders", 3: "midfielders", 4: "forwards"}

    def soft_spots(team):
        return [[kinds[k], round((model.soft.get((team, k), 1) - 1) * 100)] for k in kinds]
    matches = []
    for f in fixtures:
        if f["event"] == weeks[0]:
            h, a = model.score(f)
            matches.append(dict(home=teams[f["team_h"]], away=teams[f["team_a"]], hg=round(h, 2),
                                ag=round(a, 2), hcs=round(100 * math.exp(-a)), acs=round(100 * math.exp(-h)),
                                hs=soft_spots(f["team_h"]), as_=soft_spots(f["team_a"])))
    matches.sort(key=lambda m: -max(m["hg"], m["ag"]))
    rank = lambda d, up: {t: i + 1 for i, t in enumerate(sorted(d, key=lambda t: -d[t] if up else d[t]))}
    ra, rd = rank(model.att, True), rank(model.dfn, False)
    table = [dict(team=teams[t], att=round((model.att[t] - 1) * 100), dfn=round((model.dfn[t] - 1) * 100),
                  ra=ra[t], rd=rd[t], soft=soft_spots(t)) for t in sorted(teams, key=lambda t: ra[t] + rd[t])]

    # Fixture ticker: what each team should score and keep out, and how kind each opponent is.
    # Ranking by forecast beat ranking by easy fixtures in each of the last three full seasons.
    ticker = []
    for t in teams:
        row = dict(team=teams[t], goals=0.0, clean=0.0, games=[])
        for w in weeks:
            cell = []
            for f in model.games.get((t, w), []):
                home = f["team_h"] == t
                scored, conceded = model.score(f) if home else model.score(f)[::-1]
                row["goals"] += scored
                row["clean"] += math.exp(-conceded)
                cell.append([teams[f["team_a"] if home else f["team_h"]], "H" if home else "A",
                             round(math.log(scored / (model.avg * model.att[t])), 3),
                             round(-math.log(conceded / (model.avg * model.dfn[t])), 3)])
            row["games"].append(cell)
        ticker.append(dict(row, goals=round(row["goals"], 2), clean=round(row["clean"], 2)))

    def signals(pid):
        out = [recent_trend(pid, live)]
        if seen:
            out = [x for x in out[0].split(", ") if not x.startswith("Chances")]
            if pid in seen and seen[pid][1]:
                out.append("Threat rising")
        if pid in prices:
            up, _, sure = prices[pid]
            out.append(f"Price {'expected to' if sure else 'close to a'} {'rise' if up > 0 else 'fall'} before the deadline")
        owners = managers * num(P[pid]["selected_by_percent"]) / 100
        net = num(P[pid].get("transfers_in_event")) - num(P[pid].get("transfers_out_event"))
        if num(P[pid]["selected_by_percent"]) >= 1 and owners and net / owners <= -0.08:
            out.append("Being sold heavily, check the news")
        for f in model.games.get((P[pid]["team"], weeks[0]), []):
            opp = f["team_a"] if f["team_h"] == P[pid]["team"] else f["team_h"]
            x = round((model.soft.get((opp, pos[pid]), 1) - 1) * 100)
            if pos[pid] in kinds and abs(x) >= 6:
                out.append(f"{teams[opp]} {'soft' if x > 0 else 'tough'} on {kinds[pos[pid]]}")
        return "; ".join(x for x in out if x)
    rows = []
    for pid, p in P.items():
        if p.get("status") == "u" or (num(p["minutes"]) <= 0 and pid not in mine):
            continue
        duties = [n for k, n in (("penalties_order", "Pens"),
                                 ("corners_and_indirect_freekicks_order", "Corners"),
                                 ("direct_freekicks_order", "Free kicks")) if p.get(k) == 1]
        r = model.r[pid]
        rows.append(dict(name=p["web_name"], team=teams[p["team"]], pos=POS[pos[pid]],
                         price=p["now_cost"] / 10, owned=num(p["selected_by_percent"]),
                         form=num(p["form"]), mins=round(r["share"] * 90), risk=[round(100 * x) for x in
                         model.risk(pid, weeks[0], min(1, weekly_ok[pid] * nudge.get(pid, 1)))],
                         xgi=round(r["p90"][0] + r["p90"][1], 2), duties=duties,
                         news=p.get("news") or "", eye=seen[pid][0] if pid in seen else -1, trend=signals(pid), mine=pid in mine,
                         noted=pid in chance or pid in nudge,
                         points=[round(w[pid], 2) for w in weekly], games=[games(pid, w) for w in weeks]))
    print("Testing it on past gameweeks...")
    return dict(weeks=weeks, deadline=upcoming[0]["deadline_time"],
                made=today.isoformat(), players=rows, squad=squad,
                problems=problems, health=health, matches=matches, ticker=ticker, table=table, odds=len(odds),
                playing=next((e["id"] for e in data["events"] if e["is_current"] and e["id"] not in live), None),
                test=test or backtest(data, fixtures, live, last))


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>The Backroom</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Figtree:wght@400;600;700;800&display=swap">
<style>
:root{--bg:#e2eeeb;--card:#fff;--ink:#0b2a2c;--soft:#48605f;--line:#c9dcd8;--accent:#0a5c63;--warn:#a5341b;--board:#0a4a50;--tab:#0a4a50;--tabt:#fff;--arm:#ffb054;--shirt:#48605f;
--d1:#187a4e;--d1t:#fff;--d2:#c4e6cf;--d3:#e1e4e4;--d4:#f8d5c8;--d5:#bf3426;--d5t:#fff}
:root[data-theme=dark]{--bg:#0c2224;--card:#143033;--ink:#f6f1e6;--soft:#b9c4bf;--line:#2f4d4f;--accent:#7cd3cf;--warn:#ffb59c;--board:#0a4a50;--tab:#ffb054;--tabt:#0b2a2c;--arm:#ffb054;--shirt:#93a5a1;
--d1:#1c7a52;--d1t:#fff;--d2:#24513f;--d3:#46545a;--d4:#6b3b30;--d5:#b53a2c;--d5t:#fff}
@media(prefers-color-scheme:dark){:root:not([data-theme]){--bg:#0c2224;--card:#143033;--ink:#f6f1e6;--soft:#b9c4bf;--line:#2f4d4f;--accent:#7cd3cf;--warn:#ffb59c;--board:#0a4a50;--tab:#ffb054;--tabt:#0b2a2c;--arm:#ffb054;--shirt:#93a5a1;
--d1:#1c7a52;--d1t:#fff;--d2:#24513f;--d3:#46545a;--d4:#6b3b30;--d5:#b53a2c;--d5t:#fff}}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);font:400 16px/1.5 Figtree,system-ui,sans-serif}
main{max-width:1180px;margin:auto;padding:24px 18px 60px}
:root[data-theme] body{background:transparent}:root[data-theme] main{padding:2px 2px 30px}
h2,.big{font-weight:800;letter-spacing:-.02em}
h1{margin:0 0 12px;font-size:34px;line-height:1.1;font-weight:800;letter-spacing:-.02em}h2{font-size:22px;line-height:1.2;margin:0 0 8px}
p{margin:0 0 9px;max-width:66ch}.soft{color:var(--soft)}small{display:block;font-size:13px;line-height:1.35;color:var(--soft)}
a{color:var(--accent)}.news,small.news{color:var(--warn)}.tag{color:var(--accent);font-weight:700}
.band{background:var(--card);border:1px solid var(--line);overflow:clip;border-radius:14px;margin-bottom:6px;display:grid;grid-template-columns:1.7fr 1fr 1fr}
.band>div{padding:16px 20px}.band>div+div{border-left:1px solid var(--line)}
.band span{display:block;font-size:14px;color:var(--soft)}.band .big{font-size:28px;line-height:1.2;margin:2px 0 3px}
.band .hl{display:inline;font-size:inherit;line-height:1.42;color:#0b2a2c;background:linear-gradient(100deg,#ffb05400 0,#ffb054 2.5%,#ffb054 97%,#ffb05477 100%);padding:.06em .32em .1em;margin-left:-.2em;border-radius:.42em .25em .5em .3em;-webkit-box-decoration-break:clone;box-decoration-break:clone}
.arm{display:inline-grid!important;place-items:center;width:22px;height:22px;border-radius:50%;background:var(--arm);color:#0b2a2c!important;font:800 13px/1 Figtree,sans-serif!important}
.tabs{display:flex;gap:4px;margin:16px 0 18px;padding:3px 0;overflow-x:auto;scrollbar-width:none}
.tabs button{all:unset;box-sizing:border-box;cursor:pointer;font:600 16px/1 Figtree,system-ui,sans-serif;color:var(--soft);padding:14px 18px;margin-right:8px;white-space:nowrap;border-radius:99px;background:var(--card);box-shadow:inset 0 0 0 1px var(--line)}
.tabs button:hover{color:var(--ink)}
.tabs button[aria-selected=true]{color:var(--tabt);background:var(--tab);box-shadow:none;font-weight:700}
button:focus-visible,summary:focus-visible,[tabindex]:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.home{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.05fr);gap:30px 36px;grid-template-areas:"why pitch" "cap pitch" "moves pitch";grid-template-rows:auto auto 1fr}
.pitch{background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='240' height='240'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.55' numOctaves='3' stitchTiles='stitch'/%3E%3CfeColorMatrix values='0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 0 0 0 1.6 -.62'/%3E%3C/filter%3E%3Crect width='240' height='240' filter='url(%23n)' opacity='.16'/%3E%3C/svg%3E"),radial-gradient(50% 24% at 24% 34%,#ffffff14,#0000),radial-gradient(55% 20% at 76% 70%,#ffffff14,#0000),var(--board);border-radius:14px;padding:20px 6px 8px;position:relative;overflow:hidden}
.pitch .mk{position:absolute;inset:0;width:100%;height:100%}
.pitch ul,.bench ul{list-style:none;margin:0;padding:0;display:flex;justify-content:center;position:relative;z-index:1}
.pitch ul{margin-bottom:14px}.pl{flex:0 1 112px;min-width:0;text-align:center;padding:0 2px;position:relative;display:flex;flex-direction:column}
.pl svg{display:block;width:44px;height:40px;margin:0 auto 3px}.pl svg g{stroke:var(--shirt)}.pitch .pl svg g{stroke:#fff}.plate{flex:1;background:#fff;color:#0b2a2c;border-radius:7px;padding:3px 2px 4px}.bench .plate{background:var(--bg);color:var(--ink)}
.pl b{display:block;font-size:13px;font-weight:700;letter-spacing:-.015em;line-height:1.35;overflow-wrap:break-word}
.pl i{display:block;font-style:normal;font-size:12px;line-height:1.4;color:#48605f}.bench .pl i{color:var(--soft)}.pl small{font-size:14px;font-weight:800;color:inherit}
.pl .arm,.pl .flag{position:absolute;top:-3px;left:calc(50% + 12px)}.pl .vice{background:#fff}.pl .flag{left:calc(50% - 34px);background:#bf3426;color:#fff!important}
.bench{border:1px solid var(--line);background:var(--card);border-radius:14px;padding:10px 4px 12px;margin-top:10px}.bench p{margin:0 10px 8px}
.box{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden}
table{border-collapse:collapse;width:100%}th,td{padding:9px 10px;text-align:right;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums;vertical-align:top}
tbody tr:last-child td{border-bottom:0}th{font-size:14px;line-height:1.25;color:var(--soft);font-weight:600;vertical-align:bottom}.l{text-align:left}
td .fx{margin-top:3px}.num{font-weight:700}
[data-tip]{cursor:help;text-decoration:underline dotted;text-decoration-color:var(--soft);text-underline-offset:4px}.pl [data-tip],.row [data-tip]{text-decoration:none}
th button{all:unset;cursor:pointer}th[aria-sort]{color:var(--ink);font-weight:600}
#tip{position:absolute;z-index:9;max-width:270px;padding:9px 12px;border-radius:10px;background:var(--ink);color:var(--bg);font-size:14px;line-height:1.4;pointer-events:none}
.fx{display:inline-block;min-width:56px;text-align:center;font-size:13px;font-weight:600;line-height:1.3;padding:3px 9px;margin:0 3px 3px 0;border-radius:99px;background:var(--d3);color:var(--ink)}
.d1{background:var(--d1);color:var(--d1t)}.d2{background:var(--d2)}.d4{background:var(--d4)}.d5{background:var(--d5);color:var(--d5t)}
.weeks{list-style:none;margin:14px 0 34px;padding:0}.weeks li{display:grid;grid-template-columns:62px minmax(0,1fr) auto;gap:4px 14px;padding:13px 16px}
.weeks li+li{border-top:1px solid var(--line)}.weeks .big{font-size:24px;line-height:1.1}.weeks li:first-child{box-shadow:inset 4px 0 var(--accent)}
.weeks .r{text-align:right}details summary{cursor:pointer;color:var(--accent);font-size:14px;font-weight:600}
.seg{display:flex;gap:8px;margin:12px 0}.seg button{all:unset;box-sizing:border-box;cursor:pointer;font:600 15px/1 Figtree,sans-serif;color:var(--soft);padding:13px 18px;border-radius:99px;background:var(--card);box-shadow:inset 0 0 0 1px var(--line)}.seg button:hover{color:var(--ink)}.seg button[aria-pressed=true]{color:var(--tabt);background:var(--tab);box-shadow:none;font-weight:700}
.tick th,.tick td{padding:7px 5px;text-align:center;vertical-align:middle}.tick :is(th,td):first-child{text-align:left;padding-left:14px}.tick :is(th,td):last-child{padding-right:14px}.tick .fx{display:block;min-width:0;margin:0;padding:6px 2px;border-radius:9px;line-height:1.2}.tick .fx+.fx{margin-top:3px}.tick .num{font-size:17px}.key{display:flex;flex-wrap:wrap;align-items:center;gap:6px;font-size:14px;color:var(--soft);margin:10px 0 0}.key .fx{margin:0;min-width:26px;height:16px}
.chips{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,440px),1fr));gap:18px 24px}.chips{align-items:start}.chip{padding:14px 16px}.chip p{margin:0 0 9px}.chip .top{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;font-size:18px;margin-bottom:4px}.chip .top span{font-size:16px}.vs{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:6px 0}.vs span{display:block;font-size:14px;color:var(--soft)}.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:26px 36px}.vs.live{grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px 18px}.vs.four{grid-template-columns:repeat(auto-fit,minmax(130px,1fr))}.vs .big{font-size:26px;line-height:1.15;color:var(--ink)}.chip table{margin:6px 0 8px}.chip td,.chip th{padding:6px 5px}.chip details{margin-top:4px}
.controls{display:flex;flex-wrap:wrap;gap:12px;margin:12px 0 14px}.controls label{flex:1 1 118px;min-width:0}.controls label:nth-child(2){flex:1.4 1 172px}.controls label:last-child{flex:1.3 1 150px}.controls ::placeholder{color:var(--soft);opacity:1}label{display:grid;gap:3px;font-size:14px;color:var(--soft)}
select,input{font:inherit;font-size:16px;color:var(--ink);background:var(--card);border:1px solid var(--line);border-radius:10px;padding:6px 11px;height:44px;width:100%;min-width:0}
.row{cursor:pointer}.row td:first-child{padding-right:0;color:var(--soft);width:34px}.row:hover td,.row[aria-expanded=true] td{background:color-mix(in srgb,var(--accent) 7%,transparent)}
.more td{text-align:left;padding:4px 14px 16px}.more dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(118px,1fr));gap:10px 16px;margin:8px 0 12px}
dt{font-size:14px;color:var(--soft)}dd{margin:0;font-weight:600}
.act{display:block;font:700 16px Figtree,sans-serif;margin:14px auto 0;padding:12px 22px;border-radius:99px;border:0;background:var(--tab);color:var(--tabt);cursor:pointer}
.games{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,350px),1fr));gap:0 36px;margin:0 0 34px}.game{border-top:1px solid var(--line);padding:12px 2px}
.game .s{display:grid;grid-template-columns:1fr auto 1fr;gap:12px;align-items:baseline}.game .s>:first-child{text-align:right}.game .big{font-size:26px;line-height:1.1}
.game small{text-align:center;margin-top:3px}section+section{margin-top:0}.gap{margin-top:34px}
@media(max-width:760px){.home{display:block}.home>*{margin-bottom:30px}.band{grid-template-columns:1fr 1fr}.band>div{padding:13px 15px}.band>div:first-child{grid-column:1/-1;border-bottom:1px solid var(--line)}.band>div:nth-child(2){border-left:0}.band .big{font-size:23px}
.tabs button{padding:14px 13px;margin-right:6px}.tick th,.tick td{padding:6px 2px}.tick :is(th,td):first-child{padding-left:9px}.tick :is(th,td):last-child{padding-right:9px}.tick th{font-size:12px}.tick .fx{font-size:12px;padding:5px 0}.tick .num{font-size:15px}.wide{display:none}th,td{padding:9px 7px}.weeks li{grid-template-columns:44px minmax(0,1fr) auto;padding:13px 11px;gap:4px 10px}
main{padding:14px 12px 40px}.pl svg{width:38px;height:35px}.pl{padding:0 1.5px}.pl b{font-size:12px;letter-spacing:-.03em}.pl i{font-size:11.5px}.pitch{padding:20px 4px 8px}.plate{padding:3px 1px 4px}.pl .long{font-size:11px;letter-spacing:-.045em;line-height:1.47}ul:has(li:nth-child(5)) .long{font-size:10px;line-height:1.62}}
</style></head><body><main><h1>The Backroom</h1>
<div id="notes"></div><div id="band"></div><div id="money"></div>
<div class="tabs" role="tablist" aria-label="Sections"></div>
<div id="t-team" role="tabpanel"></div><div id="t-plan" role="tabpanel"></div><div id="t-report" role="tabpanel"></div><div id="t-live" role="tabpanel"></div>
<div id="t-players" role="tabpanel"><h2>Player rankings</h2><p class="soft">Tap or click a player for more detail.</p><div class="controls">
<label>Position<select id="pos"><option value="">All</option><option value="GKP">Goalkeepers</option><option value="DEF">Defenders</option><option value="MID">Midfielders</option><option value="FWD">Forwards</option></select></label>
<label>Look ahead<select id="span"></select></label><label>Sort by<select id="sort"></select></label>
<label>Show<select id="who"><option value="">Everyone</option><option value="1">My squad</option><option value="0">Not in my squad</option></select></label>
<label>Max price (£m)<input id="price" type="number" step="0.5" placeholder="Any"></label>
<label>Max owned (%)<input id="owned" type="number" placeholder="Any"></label>
<label>Player or team<input id="find" placeholder="Name or e.g. LIV"></label></div>
<div class="box"><table><thead><tr id="head"></tr></thead><tbody id="body"></tbody></table></div><button class="act" id="morebtn">Show more players</button><p id="count" class="soft" style="margin-top:14px"></p></div>
<div id="t-games" role="tabpanel"></div><div id="check"></div></main><div id="tip" role="tooltip" hidden></div><script>
const NOW=/*LIVE*/null,D=__DATA__,$=i=>document.getElementById(i),esc=s=>String(s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const fx=g=>g.length?g.map(m=>`<span class="fx d${m[2]}">${esc(m[0])} (${m[1]})</span>`).join(""):'<span class="fx">Blank</span>';
const local=t=>new Date(t).toLocaleString([],Math.abs(new Date(t)-Date.now())<5184e5?{weekday:"long",hour:"numeric",minute:"2-digit"}:{day:"numeric",month:"short"}),say=s=>esc(s).replace(/\{\{(.+?)\}\}/g,(_,t)=>local(t)+" your time");
const and=a=>a.length>2?a.slice(0,-1).map(esc).join(", ")+" and "+esc(a[a.length-1]):a.map(esc).join(" and "),W=D.weeks,S=D.squad;
const TIPS={"Live points":"Points scored so far, with the captain doubled. Bonus points may be added after the match.","Live expected":"What the app expected from this player before the deadline, with the captain doubled.",

"Est. points":"How many points the app expects, over the gameweeks chosen in Look ahead or for that week of the plan.",
"Next week":"Expected points in the next gameweek only.",
"Goals":"Goals this team is expected to score over the gameweeks shown.","Clean sheets":"How many matches this team is expected to finish without conceding over the gameweeks shown.",
"10+ chance":"The chance of scoring 10 or more points next gameweek, before any captain doubling. A big score, often called a haul.",
"2 or less":"The chance of scoring 2 points or fewer next gameweek, including not playing at all. Often called a blank.",
"Points per £m":"Expected points divided by price. It flatters cheap players, so use it for bench and budget picks.",
"Form":"FPL's own figure: average points per match over the last 30 days.",
"xG+xA per 90":"Expected goals plus expected assists per 90 minutes: how good his chances are, not whether they went in. Adjusted for price and last season.",
"Exp. minutes":"Minutes he is likely to play next gameweek, judged from his recent pattern. Injury news is applied separately.",
"Owned %":"The share of all FPL managers who own him.","Owned":"The share of all FPL managers who own him.",
"Eye test":"A score out of 100 against players in his position, from touches in the box, chances created and shots over the last four gameweeks. It does not change the estimates: use it to choose between close options.",
"Signals":"Things worth knowing: minutes or threat changing, a next opponent who is soft or tough on his position, or managers selling him heavily.",
"Fixtures":"Coming opponents. H is home, A is away. Green is easier and red is harder.",
"Price":"His current price. Yours may sell for less if he has risen since you bought him.",
"As captain":"Expected points with the captain's doubling included.",
"Match":"His opponent in the next gameweek, or the two teams playing.",
"Points":"Expected points gained over the gameweeks ahead, before taking off any hit.",
"Cost":"Free uses your free transfers. -4 or more is the points hit you pay.",
"Team news":"FPL's own injury and ban reports, updated by the game after press conferences. Its percentages have proved too hopeful, so they are marked down here.",
"Price watch":"Players in your team who may drop in price before the deadline, and suggested signings who may rise. Prices change at midnight UK time.",
"Expected":"What the app expected its own team to score, before the matches were played.","Average manager":"The average score of every manager in the game that week.","Transfers since":"Points the players brought in have scored since then, minus those of the players sent out and any hit. Transfers are chosen to pay off over several weeks.",
"Bank after":"Money left once the move is made.",
"Move":"The player going out, then the player coming in.",
"Free transfers":"How many you would have at the start of that gameweek.",
"What to do":"The suggested transfer or chip. Only this week's line is meant to be followed now.",
"Expected goals":"Goals each side is likely to score, home team first. It includes bookmaker odds when they are out.",
"Clean sheet chance":"The chance that each team concedes no goals.",
"Weak and strong spots":"Positions a team gives more (soft) or fewer (tough) chances to than you would expect.",
"Chances created":"How good a team's chances are compared with an average team. The number in brackets is its rank, with 1 the best.",
"Chances conceded":"How much a team gives away compared with average. A minus figure is good. The number in brackets is its rank, with 1 the best.",
"Top pick's points":"Average points of the one player each method rated highest each week.",
"Average of its top 20":"Average points of the 20 players each method rated highest each week. The fairest single measure.",
"Ranking accuracy (max 1)":"How closely each method's order matched the real order of scores. 0 is guessing and 1 is perfect.",
"Captain options":"Your best captain choices for the next gameweek. Low ownership helps if you are chasing, high ownership is safer if you are ahead.",
"Chips you have left":"Special one-time plays: Wildcard rebuilds your squad for good, Free Hit changes it for one week, Bench Boost counts your bench, and Triple Captain gives your captain three times his points instead of two.",
"How it would have done":"A replay of past gameweeks, using only what was known before each one."};
function tips(root){root.querySelectorAll("th,h2,dt,.t").forEach(h=>{const t=TIPS[h.dataset.k||h.textContent.replace(/[↓↑]/g,"").trim()];if(!t)return;let e=h.querySelector("button,span")||h;
if(h.tagName==="H2"&&!h.firstElementChild){e=document.createElement("span");e.textContent=h.textContent;h.replaceChildren(e)}e.dataset.tip=t;if(e.tagName!=="BUTTON")e.tabIndex=0})}
const tipBox=$("tip"),hideTip=()=>{tipBox.hidden=true};
function showTip(e){const h=e.target.closest&&e.target.closest("[data-tip]");if(!h)return hideTip();tipBox.textContent=h.dataset.tip;tipBox.hidden=false;const q=h.getBoundingClientRect(),w=document.documentElement.clientWidth;
tipBox.style.left=Math.max(8,Math.min(q.left+scrollX,w-tipBox.offsetWidth-8))+"px";const up=q.top+scrollY-tipBox.offsetHeight-6;tipBox.style.top=(up>0?up:q.bottom+scrollY+6)+"px"}
["mouseover","focusin","click"].forEach(t=>document.addEventListener(t,showTip));document.addEventListener("focusout",hideTip);document.addEventListener("keydown",e=>{if(e.key==="Escape")hideTip()});
/* notices */
const note=t=>$("notes").insertAdjacentHTML("beforeend",`<p class="news">${t}</p>`);
if(D.playing)note(`Gameweek ${D.playing} is still being played. Its results are not included yet, so this advice may change. Check again once it finishes.${NOW?" Follow it on the Live tab.":""}`);
if(D.health.some(x=>x[1]==="bad"))note(`A data source has a problem: ${D.health.filter(x=>x[1]==="bad").map(x=>esc(x[0])).join("; ")}. See Data check at the bottom of the page.`);
if(D.problems.length)note(`Could not use these lines from your notes: ${D.problems.map(esc).join("; ")}`);
/* summary */
const end=new Date(D.deadline),when=end.toLocaleString([],{weekday:"short",day:"numeric",month:"short",hour:"numeric",minute:"2-digit"});
function left(){const m=Math.floor((end-Date.now())/6e4);return m<=0?"Passed":m<60?`${m} min`:m<1440?`${Math.floor(m/60)} hr ${m%60} min`:(d=>(d===1?"1 day":d+" days")+(m%1440>=60?` ${Math.floor(m%1440/60)} hr`:""))(Math.floor(m/1440))}
const dead=`<div><span>Gameweek ${W[0]} deadline</span><div class="big" id="left">${left()}</div><span>${when}, your time</span></div>`;
setInterval(()=>{$("left").textContent=left()},3e4);
if(S){const c=S.choice,C=S.lineup.captains[0],title=[S.chip?`Play your ${S.chip}`:"",c?(c.ins.length>2?`Make ${c.ins.length} transfers`:`${and(c.outs)} out, ${and(c.ins)} in`):S.chip?"":"Save your transfer"].filter(Boolean).join("<br>");
$("band").innerHTML=`<div class="band"><div><span>This week for ${esc(S.name)}</span><div class="big"><span class="hl">${title}</span></div><span>${S.ft} free transfer${S.ft===1?"":"s"}, £${S.bank.toFixed(1)}m in the bank${c&&c.hit?`, ${c.hit}-point hit`:""}</span></div>
<div><span>Captain</span><div class="big">${esc(S.lineup.captain)}</div><span>${(2*C.pts).toFixed(1)} points expected</span></div>${dead}</div>`}
if(S&&S.money&&S.money.when){const m=S.money;$("money").innerHTML=`<div class="box chip" role="status" style="margin-top:14px;border-left:5px solid var(--warn)"><b>${m.sure?"Price warning":"Possible price warning"}: ${m.sure?"make":"you may need to make"} ${m.chip?`your ${esc(m.chip)} changes`:"this move"} before ${local(m.when).replace(/\.$/,"")}</b><p style="margin:6px 0 0">${["rise","fall"].map(k=>[k,m.moves.filter(x=>x[1]===k).map(x=>x[0])]).filter(x=>x[1].length).map(([k,l])=>`${and(l)} ${l.length>1?"are":"is"} ${m.sure?"expected to":"close to a"} ${k} in price`).join(", and ")}. ${m.sure?"After that you would":"If so, you would"} be about £${m.short.toFixed(1)}m short. ${m.chip?`Going early means deciding before the final team news, and a ${esc(m.chip)} cannot be cancelled. If you would rather wait, swap one bench player for a cheaper one.`:"Going early means deciding before the final team news, so only do it if you are sure."}</p></div>`}
if(!S)$("band").innerHTML=`<div class="band"><div><span>Rankings for every player</span><div class="big"><span class="hl">Add your team ID for your own advice</span></div><span>Transfers, captain, line-up and chips</span></div><div><span>Top pick this week</span><div class="big">${esc(D.players.reduce((a,b)=>b.points[0]>a.points[0]?b:a).name)}</div><span>${Math.max(...D.players.map(p=>p.points[0])).toFixed(1)} points expected</span></div>${dead}</div>`;
const chipCard=(c,open)=>{const f=x=>x.toFixed(1),two=c.rows.some(x=>x[0]),long=c.span>1;return `<div class="chip box"><div class="top"><b>${esc(c.name)}</b><span class="${c.now?"tag":"soft"}">${esc(c.verdict)}</span></div>
<p>${esc(c.reason)}${c.now?"":` Use by gameweek ${c.expires}.`}</p>
<div class="vs"><div><span>Without it</span><span class="big">${f(c.without)}</span></div><div><span>With it</span><span class="big">${f(c.with_)}</span></div><div><span>Difference</span><span class="big">${c.gain>0?"+":""}${f(c.gain)}</span></div></div>
<small>Expected points ${long?`over the next ${c.span} gameweeks`:`in gameweek ${c.gw}`}. "Without it" ${long?"makes normal transfers every week":"includes the transfers the app would otherwise suggest"}.</small>
${c.notes.map(t=>`<p style="margin-top:9px">${esc(t)}</p>`).join("")}
${c.times.length?`<p style="margin-top:9px">Gain by gameweek: ${c.times.map(t=>`GW${t[0]} <b>${t[1]>0?"+":""}${f(t[1])}</b>`).join(", ")}</p>`:""}
${c.rows.length?`<details${open?" open":""}><summary>Player by player</summary>${c.squad.length?'<p style="margin:10px 0 0"><b>Where the points come from</b></p><small>Starting line-ups compared, without the chip and with it.</small>':""}<table><thead><tr>${two?'<th class="l">Without</th><th></th>':""}<th class="l">With</th><th></th><th>Change</th></tr></thead><tbody>${c.rows.map(x=>`<tr>${two?`<td class="l">${esc(x[0])}</td><td>${f(x[1])}</td>`:""}<td class="l">${esc(x[2])}</td><td>${f(x[3])}</td><td class="num">${x[3]-x[1]>0?"+":""}${f(x[3]-x[1])}</td></tr>`).join("")}</tbody></table>
${c.same.length?`<small>${long?"Kept":"Starting either way"}: ${c.same.map(esc).join(", ")}.${long?" Rows show each player's own total. They will not add up to the difference above, which also allows for the bench, captains and later transfers.":""}</small>`:""}
${c.squad.length?`<p style="margin:16px 0 0"><b>All ${c.squad.length} change${c.squad.length===1?"":"s"} to your squad</b></p><small>From the squad you own now. Bench players only score if a starter does not play.</small><table><thead><tr><th class="l">Out</th><th></th><th class="l">In</th><th></th><th>Role</th></tr></thead><tbody>${c.squad.map(x=>`<tr><td class="l">${esc(x[0])}</td><td>${f(x[1])}</td><td class="l">${esc(x[2])}${x[5]?"<small>Suggested without the chip too</small>":""}</td><td>${f(x[3])}</td><td>${x[4]}</td></tr>`).join("")}</tbody></table>`:""}</details>`:""}</div>`};
/* shirts: plain team colours, body then sleeves */
const KIT={ARS:["#d8202a","#fff"],AVL:["#7a1f3d","#9cc7ea"],BOU:["#c8202f","#111"],BRE:["#d9252b","#fff"],BHA:["#1f5fc4","#fff"],CHE:["#1c3f9e","#1c3f9e"],COV:["#7cc0ec","#7cc0ec"],CRY:["#1d4fa3","#c8202f"],EVE:["#24439c","#24439c"],FUL:["#fff","#111"],HUL:["#f0a020","#111"],IPS:["#2a55b5","#fff"],LEE:["#fff","#fff"],LIV:["#c4142b","#c4142b"],MCI:["#8cc6ec","#8cc6ec"],MUN:["#d3202c","#d3202c"],NEW:["#1a1a1a","#fff"],NFO:["#d61f2b","#d61f2b"],SUN:["#e0242f","#fff"],TOT:["#fff","#1b2a52"]};
const shirt=p=>{const[a,b]=p.pos==="GKP"?["#8b7bc4","#8b7bc4"]:KIT[p.team]||["#8a94a8","#8a94a8"];return `<svg viewBox="0 0 44 40" aria-hidden="true"><g stroke="#16223b" stroke-width="1.2" stroke-linejoin="round"><path fill="${b}" d="M12 3 2 11l5 9 6-4zM32 3l10 8-5 9-6-4z"/><path fill="${a}" d="M12 3h5c1 4 9 4 10 0h5l-1 34H13z"/></g></svg>`};
const pl=(p,b)=>`<li class="pl">${shirt(p)}${!b&&p.name===S.lineup.captain?'<span class="arm" title="Captain">C</span>':!b&&p.name===S.lineup.vice?'<span class="arm vice" title="Vice-captain">V</span>':""}${p.news?`<span class="arm flag" tabindex="0" data-tip="${esc(p.news)}">!</span>`:""}<div class="plate"><b${p.name.length>9?' class="long"':""}>${esc(p.name)}</b><i>${p.games.length?p.games.map(g=>`${esc(g[0])} (${g[1]})`).join(", "):"Blank"}</i><small>${p.pts.toFixed(1)}</small></div></li>`;
if(S){const c=S.choice,L=S.lineup,cap=L.captains,lead=cap.reduce((a,b)=>b.owned>=20&&b.pts>=cap[0].pts-1?(a&&a.pts>=b.pts?a:b):a,null)||cap[0],bold=cap.filter(p=>p.owned<20&&p.pts>=cap[0].pts-1.5).sort((a,b)=>b.haul-a.haul)[0];
$("t-team").innerHTML=`<div class="home"><section style="grid-area:why"><h2>Why</h2>${S.why.map(x=>`<p><b>${esc(x[0])}:</b> ${say(x[1])}</p>`).join("")}
${S.chip?`<p>${S.chip==="Wildcard"||S.chip==="Free Hit"?"The new squad is on the pitch here. ":""}A chip cannot be taken back once the deadline passes, so check the team news and that you agree first.${(S.chip==="Wildcard"||S.chip==="Free Hit")&&S.money?` All the changes together leave you <b>£${S.money.spare.toFixed(1)}m</b> spare${S.money.spare<.3?", so if you swap anyone, pick someone at the same price or cheaper":""}.`:""}</p>${S.chips.filter(c=>c.now).map(c=>chipCard(c,1)).join("")}`:""}
<h2 style="margin-top:22px">Team news</h2>${S.bulletins.length?`<ul style="margin:0;padding-left:20px">${S.bulletins.map(x=>`<li style="margin-bottom:7px"><b>${esc(x.name)}</b>${x.mine?"":" (suggested)"}: ${esc(x.news)}<small>${x.when?"Reported "+local(x.when).replace(/\.$/,"")+". ":""}${x.chance>0?`Treated as ${x.chance}% likely to play a normal match. `:""}${x.link?`<a href="${esc(x.link)}" target="_blank" rel="noopener">Read the source</a>`:""}</small></li>`).join("")}</ul>`:'<p class="soft">No injury, ban or fitness flags in your squad.</p>'}
${S.watch.length?`<h2 style="margin-top:22px">Price watch</h2><p class="soft">From FPL's own predictor. It is a guide, not a guarantee.</p><ul style="margin:0;padding-left:20px">${S.watch.map(x=>`<li><b>${esc(x.name)}</b> ${x.sure?"expected to":"close to a"} ${x.up?"rise":"fall"}, ${local(x.when)}</li>`).join("")}</ul>`:""}</section>
<section style="grid-area:pitch"><h2>Your line-up: about ${L.total.toFixed(0)} points</h2>${c||S.chip?'<p class="soft">This is your team after following the advice.</p>':""}
<div class="pitch"><svg class="mk" aria-hidden="true" fill="none" stroke="#fff8ec" stroke-opacity=".35" stroke-width="2"><rect x="2%" y="8" width="96%" height="97%"/><rect x="23%" y="8" width="54%" height="92"/><rect x="37%" y="8" width="26%" height="38"/><circle cx="50%" cy="99%" r="62"/></svg>${["GKP","DEF","MID","FWD"].map(k=>`<ul>${L.xi.filter(p=>p.pos===k).map(p=>pl(p)).join("")}</ul>`).join("")}</div>
<div class="bench"><p class="soft">Bench, in order</p><ul>${L.bench.map(p=>pl(p,1)).join("")}</ul></div></section>
<section style="grid-area:cap"><h2>Captain options</h2><div class="box"><table><thead><tr><th class="l">Player</th><th>As captain</th><th>10+ chance</th><th>2 or less</th><th>Owned</th></tr></thead><tbody>${cap.map(p=>`<tr><td class="l">${esc(p.name)}<br>${fx(p.games)}</td><td class="num">${(2*p.pts).toFixed(1)}</td><td>${p.haul}%</td><td>${p.blank}%</td><td>${p.owned.toFixed(0)}%</td></tr>`).join("")}</tbody></table></div>
<p class="soft" style="margin-top:9px">Protecting a lead: ${esc(lead.name)}. ${bold?`Chasing: ${esc(bold.name)}, owned by fewer managers.`:"Chasing: no low-owned captain in your team is close enough to be worth it."}</p></section>
<section style="grid-area:moves"><h2>Other moves to consider</h2><div class="box"><table><thead><tr><th class="l">Move</th><th>Points</th><th>Cost</th><th>Eye test</th></tr></thead><tbody>${S.singles.concat(S.doubles).map(x=>`<tr><td class="l">${and(x.outs)} to <b>${and(x.ins)}</b><small>£${x.left.toFixed(1)}m left</small></td><td class="num">+${x.gain.toFixed(1)}</td><td>${x.hit?"-"+x.hit:"Free"}</td><td>${x.eye.map(e=>e===null?"–":e).join(", ")}</td></tr>`).join("")}</tbody></table></div></section></div>`;
const act=x=>[x.chip?`<b>Play your ${x.chip}</b>`:"",x.ins.length&&x.chip!=="Wildcard"?`${and(x.outs)} out, <b>${and(x.ins)}</b> in${x.hit?` (${x.hit}-point hit)`:""}`:""].filter(Boolean).join("<br>")||"Save the transfer";
$("t-plan").innerHTML=`<h2>Your next ${W.length} gameweeks</h2><p>Following this is worth about ${S.plan_gain.toFixed(0)} points more than making no changes. Only act on this week's line: the rest will change with injuries and form.</p>
<ol class="weeks box">${S.plan.map(x=>`<li><div><small>GW</small><span class="big">${x.gw}</span></div><div>${act(x)}<small>Captain ${esc(x.captain)}. ${x.ft} free transfer${x.ft===1?"":"s"}, £${x.bank.toFixed(1)}m left after.</small>${x.squad.length?`<details><summary>See the full squad</summary><small>${x.squad.map(esc).join(", ")}</small></details>`:""}</div><div class="r"><small class="t">Est. points</small><span class="big">${x.pts.toFixed(0)}</span></div></li>`).join("")}</ol>
<h2>Chips you have left</h2><p>Each one is compared with your best team without it.</p><div class="chips">${S.chips.length?S.chips.map(c=>chipCard(c,c.now)).join(""):"<p>None available right now.</p>"}</div>
${S.ahead.length?`<h2 class="gap">Blanks and doubles ahead</h2><p>In a blank gameweek some teams do not play. In a double, some play twice. These are the best weeks for your second set of chips.</p><div class="box"><table><thead><tr><th class="l">Gameweek</th><th class="l">Status</th><th class="l">Teams</th><th class="l wide">Why</th><th class="l wide">When we will know</th></tr></thead><tbody>${S.ahead.map(x=>`<tr><td class="l"><b>${x.gw}</b><small>${x.kind==="blank"?"Blank":"Double"}</small></td><td class="l"><span class="${x.status==="Confirmed"?"tag":""}">${x.status}</span></td><td class="l" style="white-space:normal">${esc(x.teams)}${x.mine.length?`<small>Yours: ${x.mine.map(esc).join(", ")}</small>`:""}</td><td class="l wide" style="white-space:normal">${esc(x.why)||"FPL has moved the matches."}</td><td class="l wide" style="white-space:normal">${esc(x.known)||"Confirmed"}</td></tr>`).join("")}</tbody></table></div><p class="soft" style="margin-top:10px">Only confirmed ones count in the points above. The rest are expert forecasts, last checked on ${esc(S.ahead_checked)}, and they can change.</p>`:""}`}
/* report card */
if(S){const R=S.report,sg=x=>(x>0?"+":"")+x,gap=x=>x===0?"the same as you":`${Math.abs(x)} point${Math.abs(x)===1?"":"s"} ${x>0?"more":"fewer"} than you`;
if(!R)$("t-report").innerHTML="<h2>Report card</h2><p>There is not enough history to mark yet, or the data for past gameweeks could not be loaded.</p>";
else{const w=R.weeks[R.weeks.length-1],d=R.detail&&R.detail.gw===w.gw?R.detail:null,ok=R.weeks.filter(x=>!x.chip),n=ok.length,av=k=>ok.reduce((a,x)=>a+x[k],0)/n,mv=x=>x.ins.length?`${and(x.outs)} out, <b>${and(x.ins)}</b> in`:"No transfer",df=n?av("site")-av("you"):0,dn=n?av("site")-av("still"):0;
const csw=["Free Hit","Wildcard"].includes(w.chip);$("t-report").innerHTML=`<h2>Gameweek ${w.gw} report card</h2><p>${w.chip?`You played your ${esc(w.chip)}, so this week is not a fair comparison. `:""}${csw?`Your usual squad, with the site's normal transfers and no chip,`:"Following The Backroom"} would have scored <b>${w.site}</b>, ${gap(w.site-w.you)}. It expected about ${w.guess.toFixed(0)}.</p>
<div class="box chip"><div class="vs four"><div><span>You scored</span><span class="big">${w.you}</span></div><div><span>${csw?`Without your ${esc(w.chip)}`:"The Backroom's advice"}</span><span class="big">${w.site}</span></div><div><span>Its line-up, no transfers</span><span class="big">${w.still}</span></div>${w.average?`<div><span>Average manager</span><span class="big">${w.average}</span></div>`:""}</div></div>
<ul style="margin:14px 0 0;padding-left:20px"><li><b>Its transfers${w.chip?", leaving the chip out":""}:</b> ${mv(w)}${w.hit?` (${w.hit}-point hit)`:""}.${w.ins.length?` Worth ${sg(w.since)} points${w.hit?" after the hit":""} so far.`:""}</li><li><b>Its captain:</b> ${esc(w.captain)}, who scored ${w.captain_points} before doubling.${d&&d.captain?` ${d.captain===w.captain?"You picked him too.":`Yours was ${esc(d.captain)}, who scored ${d.captain_points}.`}`:""}</li></ul>
${d&&d.rows.length?`<h2 class="gap">Where the difference came from</h2><p class="soft">Points that counted, with captains doubled and substitutes included. Players who scored the same for both teams are left out.</p><div class="box"><table><thead><tr><th class="l">Player</th><th>Your team</th><th>The Backroom</th><th>Difference</th></tr></thead><tbody>${d.rows.map(x=>`<tr><td class="l">${esc(x[0])}</td><td>${x[1]===null?"-":x[1]}</td><td>${x[2]===null?"-":x[2]}</td><td class="num">${sg((x[2]||0)-(x[1]||0))}</td></tr>`).join("")}</tbody></table></div>`:""}
<h2 class="gap">Recent gameweeks</h2>${n?`<p>Over ${n} gameweek${n===1?"":"s"}${n<R.weeks.length?" without a chip":""}, you averaged <b>${av("you").toFixed(1)}</b> and the advice averaged <b>${av("site").toFixed(1)}</b>. ${Math.abs(df)<1?"There is nothing in it.":df>0?`The advice was ${df.toFixed(1)} a week better.`:`You did ${(-df).toFixed(1)} a week better by yourself.`} ${Math.abs(dn)<.5?"Its transfers made little difference to those scores.":`Its transfers ${dn>0?"added":"cost"} about ${Math.abs(dn).toFixed(1)} a week straight away.`} A few gameweeks is a small sample, and luck plays a big part.</p>`:""}
<div class="box"><table><thead><tr><th>GW</th><th>You</th><th>The Backroom</th><th>Expected</th><th class="wide">Average manager</th><th class="l wide">Its advice</th><th class="wide">Transfers since</th></tr></thead><tbody>${R.weeks.slice().reverse().map(x=>`<tr><td>${x.gw}</td><td>${x.you}${x.chip?`<small>${esc(x.chip)}</small>`:""}</td><td class="num">${x.site}</td><td>${x.guess.toFixed(0)}</td><td class="wide">${x.average||"-"}</td><td class="l wide">${mv(x)}<small>Captain ${esc(x.captain)} (${x.captain_points})</small></td><td class="wide">${x.ins.length?sg(x.since):"-"}</td></tr>`).join("")}</tbody></table></div>
<p class="soft" style="margin-top:12px">This is a replay using today's version of the app. Each week starts from the squad you really had, with only the injuries, prices and form known before that deadline. It leaves out bookmaker odds, your own hunches and chips, so it may differ from what you saw at the time.</p>`}}
/* live */
if(NOW){const N=NOW,swap=["Free Hit","Wildcard"].includes(N.chip),BN=swap?`Without your ${esc(N.chip)}`:"The Backroom's pick",Y=N.you,B=N.site,sg=x=>(x>0?"+":"")+x,word={done:"Finished",playing:"Playing",waiting:"To play"},vs=(a,e)=>Math.abs(a-e)<1?"about as expected":a>e?`${(a-e).toFixed(0)} above expected`:`${(e-a).toFixed(0)} below expected`,q=N.summary;
const side=(t,h,note)=>`<section><h2>${h}: ${t.total} points${N.ended?"":" so far"}</h2><p class="soft">${note}${t.hit?` Includes a ${t.hit}-point hit.`:""}</p><div class="box"><table><thead><tr><th class="l">Player</th><th data-k="Live points">Points</th><th data-k="Live expected">Expected</th><th class="l">Status</th></tr></thead><tbody>${t.rows.map(p=>`<tr><td class="l"><b>${esc(p.name)}</b>${p.lead>1?` <span class="tag">${p.lead>2?"Captain x3":"Captain"}</span>`:p.sub?' <span class="tag">Substitute</span>':""}</td><td class="num">${p.state==="waiting"?"-":p.got}</td><td>${p.exp.toFixed(1)}</td><td class="l ${p.state==="playing"?"tag":"soft"}">${p.state==="done"&&!p.minutes?"Did not play":word[p.state]}</td></tr>`).join("")}</tbody></table></div></section>`;
const box=(t,h)=>`<div><span>${h}</span><span class="big">${t.total}</span><small>${t.done?`${t.done_got} from ${t.done} finished player${t.done===1?"":"s"}, ${t.done_exp.toFixed(0)} expected`:"No player has finished yet"}</small>${N.ended?`<small>Expected ${t.start.toFixed(0)} beforehand</small>`:`<small>On course for about ${t.course.toFixed(0)}, expected ${t.start.toFixed(0)} beforehand</small>`}</div>`;
$("t-live").innerHTML=`<h2>Gameweek ${N.gw} ${N.final?"final scores":N.ended?"scores":"live"}</h2><p class="soft">Updated ${new Date(N.at).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"})}. ${N.final?"This stays here until the next deadline.":"Refresh the page for the latest. "+(N.ended?"Every match is over, but bonus points may still change.":"Bonus points and substitutes are only settled after the matches.")}</p>
${Y?`<div class="box chip"><div class="vs live">${box(Y,"Your team")}${B?box(B,BN):""}</div></div>${swap?(B?`<p style="margin-top:10px">You played your ${esc(N.chip)}. The second team is your usual squad ${N.ins.length?`after one normal round of transfers (${and(N.outs)} out, <b>${and(N.ins)}</b> in)`:"with no transfers"}, so the gap shows what the chip is gaining or costing you. It is not what the site told you to do.</p>`:""):`${N.chip?`<p style="margin-top:10px">You played your ${esc(N.chip)}, so the two teams are not a fair comparison this week.</p>`:""}${B?`<p style="margin-top:10px"><b>Its transfer advice, leaving chips out, was:</b> ${N.ins.length?`${and(N.outs)} out, <b>${and(N.ins)}</b> in`:"no transfer"}.</p>`:""}`}`:""}
<h2 class="gap">How the predictions are doing</h2>${q.games?`<div class="box chip"><div class="vs live"><div><span>Goals in ${q.games} finished match${q.games===1?"":"es"}</span><span class="big">${q.goals}</span><small>${q.goals_exp.toFixed(1)} expected</small></div><div><span>Clean sheets</span><span class="big">${q.sheets}</span><small>${q.sheets_exp.toFixed(1)} expected</small></div>${q.top?`<div><span>Average of its top ${q.top[0]} players</span><span class="big">${q.top[1].toFixed(1)}</span><small>${q.top[2].toFixed(1)} expected</small></div>`:""}</div></div>`:"<p>No match has finished yet.</p>"}
<h2 class="gap">Matches</h2><p class="soft">Expected goals are averages, so one match can easily differ. The totals above are the fairer test.</p><div class="games">${N.games.map(m=>`<div class="game"><div class="s"><b>${m.home}</b><span class="big">${m.state==="waiting"?"v":`${m.hs} – ${m.as_}`}</span><b>${m.away}</b></div><small class="${m.state==="playing"?"tag":""}">${m.state==="done"?"Full time":m.state==="playing"?`Playing, ${m.minutes} min`:local(m.when)}</small>${m.hg?`<small>Expected goals: ${m.hg.toFixed(1)} – ${m.ag.toFixed(1)}</small><small>Clean sheet chance: ${m.home} ${m.hcs}%${m.state!=="waiting"&&m.as_===0?m.state==="done"?" (kept)":" (still on)":""}, ${m.away} ${m.acs}%${m.state!=="waiting"&&m.hs===0?m.state==="done"?" (kept)":" (still on)":""}</small>`:""}</div>`).join("")}</div>
${Y?`<div class="pair">${side(Y,"Your team","The team you picked.")}${B?side(B,BN,swap?(N.ins.length?`Your usual squad after the transfer${N.ins.length>1?"s":""} the site would have made: ${and(N.outs)} out, ${and(N.ins)} in.`:"Your usual squad, with no transfers."):"The line-up it would have chosen from your squad."):""}</div>`:""}
${q.over.length||q.under.length?`<div class="pair gap">${[["Biggest surprises",q.over],["Biggest let-downs",q.under]].filter(x=>x[1].length).map(([h,l])=>`<section><h2>${h}</h2><div class="box"><table><thead><tr><th class="l">Player</th><th data-k="Live points">Points</th><th data-k="Live expected">Expected</th></tr></thead><tbody>${l.map(p=>`<tr><td class="l"><b>${esc(p[0])}</b><small>${p[1]}${p[4]?`, <span class="${p[4]==="Playing now"?"tag":""}">${p[4].toLowerCase()}</span>`:""}</small></td><td class="num">${p[2]}</td><td>${p[3].toFixed(1)}</td></tr>`).join("")}</tbody></table></div></section>`).join("")}</div>`:""}
<p class="soft" style="margin-top:14px">The predictions were worked out again using only the injuries, prices and form known before the deadline. They leave out bookmaker odds, chips and your own hunches, so they may differ from what you saw then.</p>`}
/* players */
W.forEach((w,i)=>$("span").add(new Option(i?`Next ${i+1} gameweeks`:`Gameweek ${w} only`,i+1)));$("span").value=W.length;
const cols=[["name","Player","l"],["price","Price"],["total","Est. points"],["next","Next week"],["haul","10+ chance","wide"],["eye","Eye test","wide"],["owned","Owned %","wide"],[null,"Fixtures","l wide"]];
const SORT={total:"Est. points",next:"Next week",haul:"10+ chance",value:"Points per £m",eye:"Eye test",form:"Form",xgi:"xG+xA per 90",mins:"Exp. minutes",owned:"Owned %",blank:"2 or less",price:"Price",name:"Player"};
Object.entries(SORT).forEach(([k,t])=>$("sort").add(new Option(t,k)));if(!S)$("who").parentElement.hidden=true;
let key="total",dir=-1,top_=25,list=[];
const eye=e=>e<0?"–":`<span class="${e>=80?"tag":e<=20?"news":""}">${e}</span>`;
function draw(keep){if(!keep)top_=25;const n=+$("span").value,q=$("find").value.trim().toLowerCase(),mp=+$("price").value||1e9,mo=$("owned").value===""?1e9:+$("owned").value,who=$("who").value;$("sort").value=key;
$("head").innerHTML="<th></th>"+cols.map(([k,t,l])=>`<th class="${l||""}" ${k===key?`aria-sort="${dir<0?"descending":"ascending"}"`:""}>${k?`<button data-k="${k}">${t}${k===key?(dir<0?" ↓":" ↑"):""}</button>`:t}</th>`).join("");
const r=list=D.players.map(p=>{const total=p.points.slice(0,n).reduce((a,b)=>a+b,0);return{...p,total,next:p.points[0],haul:p.risk[0],blank:p.risk[1],value:total/p.price}}).filter(p=>(!$("pos").value||p.pos===$("pos").value)&&p.price<=mp&&p.owned<=mo&&(who===""||p.mine===(who==="1"))&&(!q||(p.name+" "+p.team).toLowerCase().includes(q)));
r.sort((a,b)=>dir*(typeof a[key]==="string"?a[key].localeCompare(b[key]):a[key]-b[key]));$("morebtn").hidden=r.length<=top_;
$("count").textContent=`Showing ${Math.min(top_,r.length)} of ${r.length} players. Fixture colours are based on scoring for midfielders and forwards, and on clean sheets for defenders and goalkeepers.`;
$("body").innerHTML=r.slice(0,top_).map((p,i)=>`<tr class="row" tabindex="0" aria-expanded="false" data-i="${i}"><td>${i+1}</td><td class="l"><b>${esc(p.name)}</b>${p.mine?' <span class="tag">Mine</span>':""}<small>${p.team}, ${p.pos}${p.duties.length?", "+p.duties.join(", ").toLowerCase():""}</small>${p.news?`<small class="news">${esc(p.news)}</small>`:""}</td><td>£${p.price.toFixed(1)}</td><td class="num">${p.total.toFixed(1)}</td><td>${p.next.toFixed(1)}</td><td class="wide">${p.haul}%</td><td class="wide">${eye(p.eye)}</td><td class="wide">${p.owned.toFixed(1)}</td><td class="l wide">${p.games.slice(0,Math.min(n,4)).map(fx).join("")}</td></tr>`).join("")||'<tr><td colspan="9" class="l">No players match. Try loosening the filters.</td></tr>';tips($("head"))}
function open_(tr){const was=tr.getAttribute("aria-expanded")==="true";tr.setAttribute("aria-expanded",!was);if(was)return tr.nextElementSibling.remove();
const p=list[tr.dataset.i],n=+$("span").value,f=[["10+ chance",p.haul+"%"],["2 or less",p.blank+"%"],["Eye test",eye(p.eye)],["Form",p.form.toFixed(1)],["xG+xA per 90",p.xgi.toFixed(2)],["Exp. minutes",p.mins],["Owned %",p.owned.toFixed(1)],["Points per £m",p.value.toFixed(2)]];
tr.insertAdjacentHTML("afterend",`<tr class="more"><td colspan="9"><dl>${f.map(x=>`<div><dt><span>${x[0]}</span></dt><dd>${x[1]}</dd></div>`).join("")}</dl><div>${p.games.slice(0,n).map(fx).join("")}</div>${p.trend?`<p style="margin:8px 0 0">${esc(p.trend)}</p>`:""}${p.noted?'<p class="soft" style="margin:4px 0 0">Your team news is applied to him.</p>':""}</td></tr>`);tips(tr.nextElementSibling)}
$("body").onclick=e=>{const t=e.target.closest(".row");if(t)open_(t)};$("body").onkeydown=e=>{const t=e.target.closest(".row");if(t&&(e.key==="Enter"||e.key===" ")){e.preventDefault();open_(t)}};
$("head").onclick=e=>{const b=e.target.closest("button");if(!b)return;const k=b.dataset.k;if(k===key)dir*=-1;else{key=k;dir=k==="name"?1:-1}draw()};
$("sort").oninput=()=>{key=$("sort").value;dir=key==="name"||key==="blank"?1:-1;draw()};$("morebtn").onclick=()=>{top_+=25;draw(1)};
["pos","span","who","price","owned","find"].forEach(i=>$(i).addEventListener("input",()=>draw()));draw();
/* matches */
const sp=(a,n)=>{const w=a.filter(x=>Math.abs(x[1])>=6).map(x=>`${x[1]>0?"soft":"tough"} on ${x[0]}`);return w.length?`${n} ${w.join(", ")}`.trim():""},sg=x=>(x>0?"+":"")+x+"%",T=D.test;
$("t-games").innerHTML=`<h2>Gameweek ${W[0]} matches</h2><p class="soft">The big numbers are <span class="t">Expected goals</span>. ${D.odds?`Uses bookmaker odds for ${D.odds} of ${D.matches.length} matches.`:"Bookmaker odds are not out yet, so this uses the model alone. They usually appear on Friday afternoon UK time for weekend games and Tuesday for midweek ones."}</p>
<div class="games">${D.matches.map(m=>`<div class="game"><div class="s"><b>${m.home}</b><span class="big">${m.hg.toFixed(1)} – ${m.ag.toFixed(1)}</span><b>${m.away}</b></div><small>Clean sheet: ${m.home} ${m.hcs}%, ${m.away} ${m.acs}%</small>${[sp(m.hs,m.home),sp(m.as_,m.away)].filter(Boolean).map(x=>`<small>${x}</small>`).join("")}</div>`).join("")}</div>
<h2>Best runs of fixtures</h2><p class="soft">Teams ranked by what they should do over gameweeks ${W[0]} to ${W[W.length-1]}, not only by who they play. A weak team with easy games is still a weak team.</p><div class="seg" id="tkb" role="group" aria-label="Rank teams by"><button data-k="goals">Attack</button><button data-k="clean">Defence</button><button data-k="both">Both</button></div><div id="tk"></div>
<h2 class="gap">Team strengths and weaknesses</h2><p class="soft">Compared with an average team, adjusted for who they have played.</p><div class="box"><table><thead><tr><th class="l">Team</th><th>Chances created</th><th>Chances conceded</th><th class="l">Weak and strong spots</th></tr></thead><tbody>${D.table.map(t=>`<tr><td class="l"><b>${t.team}</b></td><td>${sg(t.att)} (${t.ra})</td><td>${sg(t.dfn)} (${t.rd})</td><td class="l">${sp(t.soft,"").replace(/^./,c=>c.toUpperCase())||"–"}</td></tr>`).join("")}</tbody></table></div>
<h2 class="gap">How it would have done</h2>${T?`<p>For each of ${T.weeks} past gameweeks it predicted the scores using only earlier weeks. Higher is better in every column.</p><div class="box" style="max-width:760px"><table><thead><tr><th class="l">Method</th><th>Top pick's points</th><th>Average of its top 20</th><th>Ranking accuracy (max 1)</th></tr></thead><tbody>${T.rows.map(r=>`<tr><td class="l">${r.name}</td><td>${r.captain.toFixed(1)}</td><td>${r.top.toFixed(2)}</td><td>${r.match.toFixed(3)}</td></tr>`).join("")}</tbody></table></div><p class="soft" style="margin-top:9px">Past injury news is not available, so every method is tested without it.</p>`:"<p>Not enough gameweeks yet to test it.</p>"}`;
/* fixture ticker */
let tkK="goals",tkAll=false;const tkZ=k=>{const v=D.ticker.map(t=>t[k]),m=v.reduce((a,b)=>a+b)/v.length,d=Math.sqrt(v.reduce((a,b)=>a+(b-m)**2,0)/v.length)||1;return t=>(t[k]-m)/d},tkG=tkZ("goals"),tkC=tkZ("clean");
const tkD=x=>x>=.18?1:x>=.06?2:x>-.06?3:x>-.18?4:5,tkW=["","very easy","easy","average","hard","very hard"];
function tick(){const by={goals:tkG,clean:tkC,both:t=>tkG(t)+tkC(t)}[tkK],rows=[...D.ticker].sort((a,b)=>by(b)-by(a)).slice(0,tkAll?99:6),ease=g=>tkK==="goals"?g[2]:tkK==="clean"?g[3]:(g[2]+g[3])/2;
document.querySelectorAll("#tkb button").forEach(b=>b.setAttribute("aria-pressed",b.dataset.k===tkK));
$("tk").innerHTML=`<div class="box"><table class="tick"><thead><tr><th>Team</th>${W.map(w=>`<th>GW${w}</th>`).join("")}${tkK==="clean"?"":"<th>Goals</th>"}${tkK==="goals"?"":'<th data-k="Clean sheets">Clean<br>sheets</th>'}</tr></thead><tbody>${rows.map(t=>`<tr><td><b>${esc(t.team)}</b></td>${t.games.map(c=>`<td>${c.length?c.map(g=>{const d=tkD(ease(g));return`<span class="fx d${d}" title="${tkW[d]}">${esc(g[0])}<br>${g[1]}</span>`}).join(""):'<span class="fx">–</span>'}</td>`).join("")}${tkK==="clean"?"":`<td class="num">${t.goals.toFixed(1)}</td>`}${tkK==="goals"?"":`<td class="num">${t.clean.toFixed(1)}</td>`}</tr>`).join("")}</tbody></table></div>
<p class="key">Easy ${[1,2,3,4,5].map(d=>`<span class="fx d${d}"></span>`).join("")} Hard <span style="margin-left:10px">H is home, A is away, – is no match.</span></p><button class="act" id="tkm">${tkAll?"Show the top six":"Show all "+D.ticker.length+" teams"}</button>
<p class="soft" style="margin-top:14px">Transfer advice already counts these fixtures, so use this to choose between close options. Later gameweeks are less certain${D.odds?`, because bookmaker odds only cover gameweek ${W[0]}`:""}.</p>`;
$("tkm").onclick=()=>{tkAll=!tkAll;tick();$("tkm").focus()};tips($("tk"))}
$("tkb").onclick=e=>{const b=e.target.closest("button");if(b){tkK=b.dataset.k;tick()}};
const H=D.health,faults=H.filter(x=>x[1]==="bad").length,later=H.filter(x=>x[1]==="wait").length;
$("check").innerHTML=`<details class="gap"${faults?" open":""}><summary>Data check: ${faults?`${faults} problem${faults>1?"s":""}`:later?`no problems, ${later} still waiting`:"all good"}</summary><p class="soft">Every source is checked each time the data refreshes. Nothing needs uploading.</p><div class="box" style="max-width:760px"><table><tbody>${H.map(x=>`<tr><td class="l"><b>${esc(x[0])}</b><small>${say(x[2])}</small></td><td class="${x[1]==="bad"?"news":x[1]==="ok"?"tag":"soft"}">${{ok:"Good",wait:"Waiting",bad:"Problem"}[x[1]]}</td></tr>`).join("")}</tbody></table></div></details>`;
/* tabs */
const tabs=[["team","My team"],["live",NOW&&NOW.final?"Last week":"Live"],["plan","Plan and chips"],["report","Report card"],["players","Players"],["games","Matches"]].filter(t=>t[0]==="live"?NOW:S||t[0]==="players"||t[0]==="games"),bar=document.querySelector(".tabs");
bar.innerHTML=tabs.map(([k,t])=>`<button role="tab" id="b-${k}" aria-controls="t-${k}">${t}</button>`).join("");
function go(k){["team","live","plan","report","players","games"].forEach(x=>{$("t-"+x).hidden=x!==k;const b=$("b-"+x);if(b){b.setAttribute("aria-selected",x===k);b.tabIndex=x===k?0:-1}});hideTip()}
bar.onclick=e=>{const b=e.target.closest("button");if(b)go(b.id.slice(2))};
bar.onkeydown=e=>{const d={ArrowRight:1,ArrowLeft:-1}[e.key];if(!d)return;const i=tabs.findIndex(t=>"b-"+t[0]===document.activeElement.id),t=tabs[(i+d+tabs.length)%tabs.length][0];go(t);$("b-"+t).focus()};
tabs.forEach(([k])=>$("t-"+k).setAttribute("aria-labelledby","b-"+k));go(tabs.find(t=>t[0]!=="live")[0]);tick();tips(document);
</script></body></html>"""


def page(result):
    return PAGE.replace("__DATA__", json.dumps(result).replace("<", "\\u003c"))


def with_live(html, now):
    """Add the gameweek being played to a finished page. Kept apart because it changes every few minutes."""
    return html.replace("/*LIVE*/null", json.dumps(now).replace("<", "\\u003c"), 1) if now else html


def main():
    print("Downloading the latest FPL data (the first run takes a little longer)...")
    data, fixtures = download("bootstrap-static/"), download("fixtures/")
    live = load_history(data["events"], fixtures)
    last = load_last_season(data["events"])
    eye = load_eye_stats(data["events"], fixtures, live)
    tid = team_id()
    if tid:
        try:
            result = build(data, fixtures, live, tid, last, eye)
            (HERE / "my_team_id.txt").write_text(str(tid))
        except NotFound:
            print(f"\nFPL has no team with ID {tid}, so this run only has the rankings.")
            (HERE / "my_team_id.txt").unlink(missing_ok=True)
            result = build(data, fixtures, live, None, last, eye)
    else:
        result = build(data, fixtures, live, None, last, eye)
    out = HERE / "fpl_assistant.html"
    try:
        setup = live_setup(tid if result["squad"] else None, data, fixtures, live, last)
        now = live_now(setup, live_week(setup["gw"])) if setup else None
    except Exception as problem:         # the live tab must never stop this week's advice
        print("  (No live tab:", type(problem).__name__, f"{problem})")
        now = None
    out.write_text(with_live(page(result), now), encoding="utf-8")
    s = result["squad"]
    if s:
        c = s["choice"]
        if s["chip"]:
            print(f"\nChip:     {s['chip']}")
        print("\nTransfer: " + (f"{' and '.join(c['outs'])} out, {' and '.join(c['ins'])} in "
                                f"(+{c['gain']} points{', costs a hit' if c['hit'] else ''})" if c else "save it"))
        print(f"Captain:  {s['lineup']['captain']} (vice {s['lineup']['vice']})")
    if result["test"]:
        print("\nTest on past gameweeks (average points of each method's top 20 picks):")
        for r in result["test"]["rows"]:
            print(f"  {r['name']:<22} {r['top']:.2f}")
    print(f"\nFull page saved to {out}")
    webbrowser.open(out.as_uri())


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        import traceback
        traceback.print_exc()
        print(f"\nSomething went wrong: {error}")
        sys.exit(1)
