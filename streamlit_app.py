"""The Backroom website. The model itself lives in fpl_assistant.py."""

import base64
import io
import re
from datetime import datetime, timezone

import streamlit as st
from PIL import Image

import fpl_assistant as fpl

LOGO = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="13" fill="#16223b"/><path d="M36 51h11l8 13H36z" fill="#ffc93c" opacity=".35"/><path d="M18 11h29v40H18z" fill="#ffc93c"/><path d="M18 11l18 7v41l-18-8z" fill="#fff"/><circle cx="31.5" cy="38" r="2.6" fill="#16223b"/></svg>'''
ICON = (
        "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAAFEElEQVR4AexZbUybVRR+zm1pGYMxkVbI2Gw7mMMsG5joKCU6ExPn"
        "9mewzR/yy6hhJgwTgyYugvwQY+YPMzGZi3EsCyqSuA9NJMa4EZWCiXMk22IiCTKdhg9dYkCYjPZ6bj/ISxuEruXt55t77vc95zzP"
        "Pe+BtgLLPJYSZ6nF7jpicbguWBzVwxaHa8rqcMlEFOWbxVH9s9Xu+spqdzbfbXNuXQYeliSg0O66j4H3kkkME6GdgEcJVEpA7nJK"
        "47WufCNQGQiPgcRbBiF+UhgUlqV8CiNgXYmzgA91EOEqy+6lDibLvMLActVirz6msIX6vYiAgg07S8wmcZ4PNBJgDN2crGOFhYia"
        "zFl0xmrfeY8Wh1gY2HZlG02GHt5cszCXYh0m4RFJxk/BWIPQFgiw0FwXiJzBhVRt+YJdFrp9OojPRwBny33Mzv7gZKq3RDioMCuc"
        "PgIEiTY1SCcRRK0KryiwuaqYkR1qkE5CRJUKuzAIuS+dgGuxGoXcLSBRgTR9pESVAKgIMXjGr5zE+Nd1GO/JxfjHpItE7zYVCZC0"
        "Ra+INeRsAWwvApXnAcerQF4SBBZjFwTKZ/djV4QZKHwcKO8Atn8EFNcDxvWx0x9DTQq7iKG+cFXZG4GNhzgqzgFl7cB6J+8xsCRO"
        "WV0CgjiJQd/1MLDlKJNxxk+KeUNwVdc21Jg+BGitZhX4X4sd3f7XRL0uZNLu0LWvPwFaeCpRqoT5ACdOlUBzSrWruvTjS0AQoiEX"
        "sNYC2zqDM7q1iUGAbnDDDWUICOckvWYyEZBe9x2ONhMB4Zyk10wmAtLrvsPRZiIgnJP0mslEQKrf93L4MhGwHEOpvp6JgHjdcP/g"
        "jzj+QTfc31+Olws+u3GJgFfa3kZdfRPa3ngXtU8dhhr7vIlDpTsBMzOz6Ozib4Y1YE99eBYej0czo19XdwJuz89D8o9yoRBnZm6F"
        "Tuky1p2A/HV5qHpw8a/xapyXt1YXwKFGdCdAOdD1/lG0vPw8mpue9rWnT7yppuMicSFA3XZjQz1eeuEZqFaN44KejcaFALabMCVD"
        "QMJcRZwcyURAnIhPGLMpFwGRMpshIFLGUm1/JgL4Rv9librs2d+Az764EPWnukMdEiuV4gIZld8S8m/BH83GotISOHxp6BqeO9yK"
        "h3Y9ifdOfoKpqX8CK6vXbLcTDNHEsKQxPk4xIQCB58Yf43itvQMVNbVoff0d/PZ7TNUHrPibHDNw/6ZookCOCUly0K8utvX09AxO"
        "dPb4IuLZxhb8cPlabA0EtDmKgbXZgUGkDWFIeLzUHem5SPZ7vV583nsRew80YE+M8oTWviBC5eY7jAIvTombo/2DfPw7rdLV6l9a"
        "pTxhySdssjCKiByX7slR9xDnAEB6PS0RnY1y82rkiW02gsm4chLmPWhWMISq/hwd7OM/CcdUX0+JZZ4wZwGKhJX4r7DevO4eUHt9"
        "BKjO5Iipmb+s/Eb19RavJk9EY/teK1CY//9RoDAqrEE7CwQAffOzs4YD/EJMBBeTsa1wKK+XJOFXP8a+ebVLiYYAYHrs28mJOWnj"
        "471qMRklbw1hcxGFuc43/+XEnHerwqhdXESAb+HGwOzkSP9ej9dby9Hg9s0lWVXO/xytMfE1+vyWbni8dZO/uJ8AY/NNaapwAvyL"
        "8q/RgXMTI24XE1HOqo6wXJSQw9xO+7ckRq31QhBucTIcs+aLKwdrcFzOecsUhonrA2d5H7vOdUj5DwAA//9VvCH/AAAABklEQVQD"
        "AJeA0wzUY3MEAAAAAElFTkSuQmCC")

st.set_page_config(page_title="The Backroom", layout="wide",
                   page_icon=Image.open(io.BytesIO(base64.b64decode(ICON))))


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
    result = fpl.build(s["data"], s["fixtures"], s["live"], team, s["last"], s["eye"],
                       odds=s["odds"], test=past_test(max(s["live"], default=0)), typed=notes)
    return fpl.page(result)


@st.cache_data(ttl=1800, max_entries=60, show_spinner=False)
def live_setup(team, gameweek):
    s = shared_data()
    return fpl.live_setup(team, s["data"], s["fixtures"], s["live"], s["last"])


@st.cache_data(ttl=120, show_spinner=False)
def live_week(gameweek):
    """Scores at this moment, downloaded at most every two minutes for all visitors together."""
    return fpl.live_week(gameweek)


def add_live(html, team):
    """The gameweek being played, or the last one until the next deadline. If anything goes wrong the rest of the page is still shown."""
    try:
        gameweek = next((e["id"] for e in shared_data()["data"]["events"] if e["is_current"]), None)
        if not gameweek:
            return html
        try:
            setup = live_setup(team, gameweek)
        except Exception as problem:         # for example, a team that skipped this gameweek
            print("LIVE", type(problem).__name__, problem)
            setup = live_setup(None, gameweek)
        return fpl.with_live(html, fpl.live_now(setup, live_week(gameweek))) if setup else html
    except Exception as problem:
        print("LIVE", type(problem).__name__, problem)
        return html


@st.cache_resource(show_spinner=False)
def last_good():
    """The latest working page for each team, kept in case a source goes down."""
    return {}


def team_number(text):
    found = re.search(r"entry/(\d+)", text) or re.fullmatch(r"\s*(\d{1,9})\s*", text)
    return int(found[1]) if found else None


dark = st.context.theme.type == "dark"
st.html(f"""<style>
@import url("https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@700&family=Barlow&display=swap");
.block-container{{padding-top:4.6rem;padding-bottom:2rem;max-width:1240px}}
{"" if dark else ".stApp,[data-testid=stHeader]{background:#f3f5f9}[data-testid=stExpander] details{background:#fff}"}
[data-testid=stFormSubmitButton] button{{background:#2456b8;border-color:#2456b8;color:#fff}}
.brand{{display:flex;align-items:center;gap:14px;color:{"#fff" if dark else "#16223b"}}}
.brand img{{width:54px;height:54px}}
.brand b{{display:block;font:700 38px/1 "Barlow Condensed","Arial Narrow",sans-serif}}
.brand span{{font:400 15px/1.3 Barlow,sans-serif;opacity:.75}}
</style><div class="brand"><img alt="" src="data:image/svg+xml;base64,{base64.b64encode(LOGO.encode()).decode()}">
<div><b role="heading" aria-level="1">The Backroom</b><span>Your Fantasy Premier League support staff</span></div></div>""")

if "team_text" not in st.session_state:          # a bookmarked link carries the team ID
    st.session_state.team_text = st.query_params.get("team", "")
team = team_number(st.session_state.team_text)

with st.expander("Change team or add your own hunches" if team else "Enter your FPL team", expanded=not team):
    with st.form("team", border=False):
        text = st.text_input("Your FPL team ID, or the address of your Points page",
                             key="team_text", placeholder="1234567",
                             help="Sign in on the FPL website and open your Points page. The address looks like "
                                  ".../entry/1234567/event/... and your ID is the number after 'entry'. "
                                  "You can also paste the whole address.")
        notes = st.text_area("Transfers already made this week, or your own hunches (optional)",
                             placeholder="Saka > Wirtz\nHaaland = 50\nPalmer +10%", max_chars=1500, height=100,
                             help="One per line. FPL hides this week's transfers until the deadline, so add yours as "
                                  "Out > In. 'Haaland = 50' sets his chance of playing. 'Palmer +10%' nudges him up.")
        st.form_submit_button("Get my advice", type="primary")
    if team:
        st.caption("Bookmark this page and it will remember your team.")

if text.strip() and not team:
    st.warning("That doesn't look like a team ID. It should be just a number, such as 1234567.")
if team:
    st.query_params["team"] = str(team)

try:
    with st.spinner("Working it out. This can take up to a minute..." if team
                    else "Loading the player rankings..."):
        saved, key = last_good(), (team, notes)
        try:
            html = advice(team, notes)
            saved.pop(key, None)
            saved[key] = (html, datetime.now(timezone.utc))
            while len(saved) > 100:
                saved.pop(next(iter(saved)))
        except RuntimeError as problem:
            if key not in saved:
                raise
            html, when = saved[key]
            hours = (datetime.now(timezone.utc) - when).total_seconds() / 3600
            st.info(f"FPL is not answering right now, which is normal around a deadline. This is your advice "
                    f"from {'less than an hour' if hours < 1 else f'about {hours:.0f} hours'} ago.")
        html = add_live(html, team)
    theme = "dark" if dark else "light"
    st.iframe(html.replace("<h1>The Backroom</h1>", "")
              .replace('<html lang="en">', f'<html lang="en" data-theme="{theme}">'), height="content")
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
