"""The Backroom website. The model itself lives in fpl_assistant.py."""

import base64
import io
import re
from datetime import datetime, timezone

import streamlit as st
from PIL import Image

import fpl_assistant as fpl

LOGO = '''<svg viewBox="0 0 96 96" xmlns="http://www.w3.org/2000/svg"><rect width="96" height="96" rx="21" fill="#0A4A50"/><rect x="17" y="15" width="62" height="70" rx="10" fill="#fff"/><g fill="none" stroke="#0A4A50" stroke-linecap="round" stroke-linejoin="round"><g stroke="#9DB8B7" stroke-width="2.7" stroke-linecap="butt"><path d="M25 15V48H71V15"/><path d="M38 48C40 58 56 58 58 48"/></g><path d="M31 60C31 45 36 35.8 56 35.8" stroke="#fff" stroke-width="9.5" stroke-linecap="butt"/><path d="M31 59.5C31 44 37 35.8 56 35.8M51 30.3 57.5 35.8 51 41.3" stroke-width="5"/><circle cx="31" cy="72.5" r="7.6" fill="#D8372F" stroke="none"/><circle cx="61" cy="62" r="7.6" fill="#2563C9" stroke="none"/></g><rect x="30" y="7" width="36" height="20" rx="8" fill="#0A4A50"/><rect x="34" y="10" width="28" height="13" rx="5" fill="#FFB054"/></svg>'''
# The chalk texture and the chalk move in the header. Drawn in code, so there is nothing to download.
GRAIN = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='240' height='240'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.55' numOctaves='3' stitchTiles='stitch'/%3E%3CfeColorMatrix values='0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 0 0 0 1.6 -.62'/%3E%3C/filter%3E%3Crect width='240' height='240' filter='url(%23n)' opacity='.16'/%3E%3C/svg%3E"
PLAY = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 620 176'%3E%3Cdefs%3E%3Cfilter id='ck' x='-5%25' y='-5%25' width='110%25' height='110%25'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.55' numOctaves='2' result='n'/%3E%3CfeDisplacementMap in='SourceGraphic' in2='n' scale='3' result='d'/%3E%3CfeColorMatrix in='n' values='0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 0 0 0 -5 3.5' result='m'/%3E%3CfeComposite in='d' in2='m' operator='in'/%3E%3C/filter%3E%3C/defs%3E%3Cg fill='none' stroke-linecap='round' stroke-linejoin='round' filter='url(%23ck)' stroke='%23FFF8EC' stroke-width='5.5'%3E%3Cpath opacity='.5' stroke-width='4' d='M618 22H500V154H618M618 56H572V120H618M500 62C470 70 470 106 500 114'/%3E%3Ccircle cx='42' cy='126' r='18'/%3E%3Ccircle cx='206' cy='48' r='18'/%3E%3Ccircle cx='548' cy='88' r='18'/%3E%3Cpath d='M106 42 134 70M134 42 106 70M300 104 328 132M328 104 300 132M416 24 444 52M444 24 416 52'/%3E%3Cpath d='M66 114C98 100 120 126 146 118 170 110 172 90 188 72' stroke-dasharray='13 12'/%3E%3C/g%3E%3Cg fill='none' stroke-linecap='round' stroke-linejoin='round' filter='url(%23ck)' stroke='%23FFB054' stroke-width='6.5'%3E%3Cpath d='M230 40C292 4 352 38 376 72 398 102 440 104 514 92M496 76 517 91 500 109'/%3E%3C/g%3E%3C/svg%3E"
ICON = (
        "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")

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


if "dark" not in st.session_state:               # everyone starts in light mode; a bookmarked link remembers dark
    st.session_state.dark = st.query_params.get("theme") == "dark"
dark = st.toggle("Dark mode", key="dark")
if dark:
    st.query_params["theme"] = "dark"
elif "theme" in st.query_params:
    del st.query_params["theme"]
# Streamlit's own boxes, coloured here so they match in both modes whatever the visitor's device is set to.
page, card, ink, soft, line, edge = (("#0c2224", "#143033", "#f6f1e6", "#b9c4bf", "#2f4d4f", "#4d6b6c") if dark else
                                     ("#faf6ee", "#ffffff", "#10302f", "#5c6460", "#e4dccd", "#cfc5b2"))
INPUTS = ".stApp :is([data-testid=stTextInputRootElement],[data-testid=stTextAreaRootElement])"
BOXES = f""".stApp{{background:{page};color:{ink};color-scheme:{"dark" if dark else "light"}}}
.stApp :is(p,label,input,textarea,button){{font-family:Figtree,"Source Sans",sans-serif}}
.stApp :is([data-testid=stExpander],[data-testid=stWidgetLabel],[data-testid=stSpinner],[data-testid=stAlertContainer]) *{{color:{ink}}}
.stApp [data-testid=stTooltipIcon] svg{{stroke:{soft}}}
.stApp [data-testid=stExpander] *{{border-color:{line}}}.stApp [data-testid=stExpander] :is(details,summary){{border-color:{line}!important;background:{card}}}
{INPUTS},{INPUTS} *{{background-color:{page if dark else card}}}{INPUTS}{{border-color:{edge};overflow:hidden}}
{INPUTS}:focus-within{{border-color:{"#ffb054" if dark else "#0a5c63"}}}
.stApp :is(input,textarea){{caret-color:{ink};-webkit-text-fill-color:{ink}}}.stApp :is(input,textarea)::placeholder{{color:{soft};-webkit-text-fill-color:{soft}}}
.stApp [data-testid=stCaptionContainer],.stApp [data-testid=stCaptionContainer] *{{color:{soft};opacity:1}}
.stApp [data-testid=stAlertContainer]{{background:{card};border:1px solid {edge};border-left:5px solid #ffb054}}"""
st.html(f"""<style>
@import url("https://fonts.googleapis.com/css2?family=Figtree:wght@400;600;700&family=Patua+One&display=swap");
.block-container{{padding-top:0;padding-bottom:2rem;max-width:1240px}}
.stApp{{overflow-x:clip}}
{BOXES}
.st-key-dark{{position:fixed;top:18px;left:max(1rem,calc(50vw - 540px));z-index:999991;width:auto!important}}.st-key-dark [data-testid=stWidgetLabel] *{{color:#fff8ec!important;font-size:14px}}
.st-key-dark label>div:first-of-type{{box-shadow:0 0 0 1px #ffffff66}}.st-key-dark label:has(input:checked)>div:first-of-type{{background:#ffb054}}
[data-testid=stHeader]{{background:url("{GRAIN}"),#0a4a50}}[data-testid=stHeader] *{{color:#fff8ec}}
[data-testid=stExpander] details{{border-radius:14px;overflow:hidden}}
[data-testid=stFormSubmitButton] button{{background:{"#ffb054" if dark else "#0a4a50"};border:0;border-radius:99px;padding:.65rem 1.4rem}}
.stApp [data-testid=stFormSubmitButton] button[kind] *{{color:{"#10302f" if dark else "#fff"};font-weight:700}}
.brand{{position:relative;isolation:isolate;margin-top:3.75rem;padding:2px 0 24px}}
.brand::before{{content:"";position:absolute;z-index:-1;inset:-1px calc(50% - 50vw) 0;border-bottom:5px solid #ffb054;
background:url("{GRAIN}"),radial-gradient(50% 60% at 24% 66%,#ffffff14,#0000),radial-gradient(45% 60% at 78% 66%,#ffffff14,#0000),#0a4a50}}
.brand>div{{display:flex;align-items:center;gap:15px;min-height:104px;background:url("{PLAY}") right center/auto 116px no-repeat;color:#fff}}
.brand img{{width:64px;height:64px;border-radius:15px;box-shadow:0 0 0 1px #ffffff3d}}
.brand b{{display:block;font:400 40px/1.05 "Patua One",Georgia,serif;color:#fff8ec}}
.brand span{{display:block;font:400 16px/1.3 Figtree,sans-serif;margin-top:3px}}
@media(max-width:760px){{.brand{{padding:6px 0 16px}}.brand>div{{align-items:flex-start;min-height:176px;background-position:center bottom;background-size:min(100%,360px) auto}}
.brand img{{width:52px;height:52px;border-radius:12px}}.brand b{{font-size:31px}}.brand span{{font-size:14px}}}}
</style><div class="brand"><div><img alt="" src="data:image/svg+xml;base64,{base64.b64encode(LOGO.encode()).decode()}">
<div><b role="heading" aria-level="1">The Backroom</b><span>Your Fantasy Premier League support staff</span></div></div></div>""")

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
