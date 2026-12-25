"""FPL site test: can this host reach the data the full site needs?"""

import csv
import io
import json
import time
import urllib.error
import urllib.request

import streamlit as st

FPL = "https://fantasy.premierleague.com/api/"
BACKUP = "https://raw.githubusercontent.com/olbauday/FPL-Core-Insights/main/data/2026-2027/"
ODDS = "https://www.football-data.co.uk/fixtures.csv"


def get(url):
    """Return (text, problem, seconds). One honest request, no retries."""
    start = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read().decode("utf-8", "replace"), "", time.time() - start
    except urllib.error.HTTPError as e:
        return "", f"refused with code {e.code}", time.time() - start
    except Exception as e:
        return "", f"{type(e).__name__}: {e}"[:120], time.time() - start


def check(name, url, read):
    text, problem, seconds = get(url)
    detail = problem
    if not problem:
        try:
            detail = read(text)
        except Exception:
            problem = detail = "answered, but not with the data expected"
    return dict(ok=not problem, name=name, detail=detail, seconds=seconds)


def rows(text):
    return list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))


def read_backup(text):
    data = rows(text)
    latest = max(int(float(r["gw"])) for r in data)
    now = [r for r in data if int(float(r["gw"])) == latest]
    if not {"now_cost", "status", "news", "web_name"} <= set(now[0]):
        raise ValueError
    return f"{len(now)} players, up to gameweek {latest}"


@st.cache_data(ttl=600, show_spinner=False)
def shared_checks():
    return [
        check("FPL: players and prices", FPL + "bootstrap-static/",
              lambda t: f"{len(json.loads(t)['elements'])} players"),
        check("FPL: fixtures", FPL + "fixtures/", lambda t: f"{len(json.loads(t))} matches"),
        check("FPL: past gameweek scores", FPL + "event/1/live/",
              lambda t: f"{len(json.loads(t)['elements'])} players"),
        check("Backup: players and prices", BACKUP + "playerstats.csv", read_backup),
        check("Backup: gameweeks and deadlines", BACKUP + "gameweek_summaries.csv",
              lambda t: f"{sum(bool(r['deadline_time']) for r in rows(t))} gameweeks"),
        check("Bookmaker odds", ODDS, lambda t: f"{len(rows(t))} matches"
              if "HomeTeam" in t[:400] else 1 / 0),
    ]


def show(result):
    mark = "✅" if result["ok"] else "❌"
    st.write(f"{mark} **{result['name']}**: {result['detail']} ({result['seconds']:.1f}s)")


st.set_page_config(page_title="FPL site test", page_icon="⚽")
st.title("FPL site test")
st.write("This checks whether a website hosted here can get the data it needs.")

with st.spinner("Checking..."):
    results = shared_checks()
fpl_ok = all(r["ok"] for r in results[:3])
backup_ok = all(r["ok"] for r in results[3:5])

if fpl_ok:
    st.success("FPL lets this site through. Now try your team ID below.")
elif backup_ok:
    st.warning("FPL is not letting this site through, but the backup data works. "
               "The full site can run on that, with friends picking their 15 players from a list.")
else:
    st.error("Neither FPL nor the backup data could be reached. Copy this page into the chat with Claude.")

for r in results:
    show(r)

st.subheader("Try a team")
st.write("On the FPL website, open your Points page. Your ID is the number after "
         "'entry' in the address.")
team = st.text_input("FPL team ID", placeholder="1234567").strip()
if team:
    if not team.isdigit():
        st.info("Please type just the number.")
    else:
        show(check("FPL: your team", f"{FPL}entry/{team}/", lambda t: json.loads(t)["name"]))
