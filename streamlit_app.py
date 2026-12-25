"""FPL Assistant website. The model itself lives in fpl_assistant.py."""

import re

import streamlit as st

import fpl_assistant as fpl

st.set_page_config(page_title="FPL Assistant", page_icon="⚽", layout="wide")


@st.cache_data(ttl=1800, show_spinner=False)
def shared_data():
    """The same for every visitor, so it is downloaded at most every 30 minutes."""
    data, fixtures = fpl.download("bootstrap-static/"), fpl.download("fixtures/")
    live = fpl.load_history(data["events"], fixtures)
    coming = [e["id"] for e in data["events"] if not e["finished"] and not e["is_current"]]
    odds = fpl.load_odds(data["teams"], fixtures, coming[0]) if coming else {}
    return dict(data=data, fixtures=fixtures, live=live, odds=odds,
                last=fpl.load_last_season(data["events"]),
                eye=fpl.load_eye_stats(data["events"], fixtures, live))


@st.cache_data(ttl=43200, show_spinner=False)
def past_test(gameweeks):
    s = shared_data()
    return fpl.backtest(s["data"], s["fixtures"], s["live"], s["last"])


@st.cache_data(ttl=900, max_entries=60, show_spinner=False)
def advice(team, notes):
    s = shared_data()
    return fpl.page(fpl.build(s["data"], s["fixtures"], s["live"], team, s["last"], s["eye"],
                              odds=s["odds"], test=past_test(max(s["live"], default=0)), typed=notes))


st.title("FPL Assistant")
st.write("Transfer, captain and chip advice for your Fantasy Premier League team.")

if "team_text" not in st.session_state:          # a bookmarked link carries the team ID
    st.session_state.team_text = st.query_params.get("team", "")

with st.form("team"):
    text = st.text_input("Your FPL team ID, or the address of your Points page",
                         key="team_text", placeholder="1234567")
    with st.expander("Where do I find my team ID?"):
        st.write("Sign in on the FPL website and open your Points page. The address looks like "
                 "`.../entry/1234567/event/...`. Your ID is the number after `entry`. "
                 "You can also paste the whole address.")
    with st.expander("Already made a transfer this week, or have your own team news?"):
        st.write("FPL hides this week's transfers until the deadline, so add any you have made. "
                 "You can also set a player's chance of playing, or nudge him up or down by up to 30%.")
        notes = st.text_area("One per line", placeholder="Saka > Wirtz\nHaaland = 50\nPalmer +10%",
                             max_chars=1500)
    st.form_submit_button("Get my advice", type="primary")

found = re.search(r"entry/(\d+)", text) or re.fullmatch(r"\s*(\d{1,9})\s*", text)
if text.strip() and not found:
    st.warning("That doesn't look like a team ID. It should be just a number, such as 1234567.")
team = int(found[1]) if found else None
if team:
    st.query_params["team"] = str(team)
    st.caption("Bookmark this page now and it will remember your team.")

try:
    with st.spinner("Working it out. This can take up to a minute..." if team
                    else "Loading the player rankings..."):
        html = advice(team, notes)
    st.iframe(html.replace("<h1>FPL Assistant</h1>", ""), height="content")
except fpl.NotFound:
    st.error("FPL has no team with that ID. Please check the number.")
except RuntimeError as problem:
    st.error(str(problem).split("\n")[0])
except Exception as problem:
    print("ERROR", type(problem).__name__, problem)
    st.error("Something went wrong. Please try again in a few minutes. "
             f"If it keeps happening, tell the person who shared this ({type(problem).__name__}).")

st.caption("A guide, not a promise of points. Made by a fan and not connected to the Premier League or FPL. "
           "Data: FPL, FPL Core Insights, the vaastav FPL archive and football-data.co.uk.")
