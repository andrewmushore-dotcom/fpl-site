"""The Backroom website. The model itself lives in fpl_assistant.py."""

import base64
import io
import re
from datetime import datetime, timezone

import streamlit as st
from PIL import Image

import fpl_assistant as fpl

LOGO = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 607 524"><path fill="#FFF8EC" fill-rule="evenodd" d="M2 307V65H67.1Q93.4 65 105.3 77.9Q117.3 90.7 117.3 120.3V130.9Q117.3 147.9 111.2 158.5Q105.1 169.1 92.7 172.4Q108.9 176.5 114.5 191.7Q120 206.9 120 228.8Q120 252.3 115.6 269.9Q111.3 287.5 99.8 297.2Q88.3 307 67.1 307ZM49 156.2H58.8Q65.5 156.2 67.4 150.9Q69.3 145.7 69.3 138.4V114.1Q69.3 102.4 59.1 102.4H49ZM53.8 264.4Q72.5 264.4 72.5 246.5V216.2Q72.5 205.9 69.4 200Q66.3 194 57.9 194H49V264.1Q52 264.4 53.8 264.4ZM130 307 153.3 65H235.1L258 307H212.4L208.9 267.9H179.9L176.9 307ZM183.3 229.3H205.2L194.7 106.2H192.5ZM333.1 309.2Q306.9 309.2 291 292.8Q275 276.5 275 247.1V135.4Q275 100.2 288.9 81.5Q302.8 62.8 334.2 62.8Q351.4 62.8 364.7 69.1Q378.1 75.4 385.8 88Q393.5 100.6 393.5 119.7V161.5H345.5V125.8Q345.5 114.9 342.7 111.1Q340 107.3 334.2 107.3Q327.5 107.3 325.2 112.2Q322.8 117.1 322.8 125.2V246.4Q322.8 256.4 325.8 260.5Q328.7 264.6 334.2 264.6Q340.4 264.6 342.9 259.6Q345.5 254.5 345.5 246.4V202.8H394V248.6Q394 280.5 378 294.8Q361.9 309.2 333.1 309.2ZM411 64.5H465V166L550.5 307.5H493L465 249V307.5H411ZM0 523V333H57.8Q72.2 333 79.6 339.6Q87 346.3 89.5 358.2Q92 370.1 92 386.2Q92 401.8 88.1 411.1Q84.2 420.3 73.4 423.9Q82.3 425.7 85.8 432.8Q89.4 439.9 89.4 451.1V523H52.3V448.6Q52.3 440.3 48.9 438.3Q45.6 436.3 38.1 436.3V523ZM38.3 403.4H47.4Q55.2 403.4 55.2 386.2Q55.2 375.1 53.5 371.6Q51.8 368.2 47.1 368.2H38.3ZM167 322C205.1 322 235 358.1 235 404V441C235 486.9 205.1 523 167 523C128.9 523 99 486.9 99 441V404C99 358.1 128.9 322 167 322ZM167 361C183 361 195.5 373.8 195.5 390V455C195.5 471.2 183 484 167 484C151 484 138.5 471.2 138.5 455V390C138.5 373.8 151 361 167 361ZM306 322C344.1 322 374 358.1 374 404V441C374 486.9 344.1 523 306 523C267.9 523 238 486.9 238 441V404C238 358.1 267.9 322 306 322ZM306 361C322 361 334.5 373.8 334.5 390V455C334.5 471.2 322 484 306 484C290 484 277.5 471.2 277.5 455V390C277.5 373.8 290 361 306 361ZM395 523V333H452.8L468.8 448.8L484.6 333H543V523H508.3V386.1L486.5 523H452.4L429.3 386.1V523Z"/><path fill="#FFB054" d="M498 0H607V109H561V94L490.5 206.5 465 166V158.5L536 46H498Z"/></svg>'''
# The blackboard texture of the header.
GRAIN = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='240' height='240'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.55' numOctaves='3' stitchTiles='stitch'/%3E%3CfeColorMatrix values='0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 0 0 0 1.6 -.62'/%3E%3C/filter%3E%3Crect width='240' height='240' filter='url(%23n)' opacity='.16'/%3E%3C/svg%3E"
# The through ball in the header, for computers and phones. Drawn in code, so there is nothing to download.
PLAY = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 614 275' fill='none' stroke='%23FFF8EC' stroke-width='4'%3E%3Cg opacity='0.4' stroke-width='3'%3E%3Cpath d='M0 2H595V273H0M97 2V273M97 81A56 56 0 0 1 97 193M595 40H479V235H595M595 85H549V190H595M595 110H612V165H595M479 103C458 120 458 154 479 172'/%3E%3C/g%3E%3Ccircle cx='160' cy='149' r='14'/%3E%3Ccircle cx='299' cy='63' r='14'/%3E%3Ccircle cx='326' cy='164' r='14'/%3E%3Ccircle cx='208' cy='230' r='14'/%3E%3Cpath d='M222 74l20 20m0-20-20 20M382 16l20 20m0-20-20 20M382 116l20 20m0-20-20 20M243 182l20 20m0-20-20 20M382 187l20 20m0-20-20 20M376 237l20 20m0-20-20 20M559 127l20 20m0-20-20 20'/%3E%3Cpath d='M320 63C370 63 420 60 462 56M347 168C385 172 425 163 455 150' stroke-dasharray='10 7'/%3E%3Cpath d='M453 47 467 56 454 65M443 146 459 148 452 163'/%3E%3Cg stroke='%23FFB054' stroke-width='5.6'%3E%3Cpath d='M181 145 511 73M494 63 513 72.500 501 89'/%3E%3C/g%3E%3Ccircle cx='183' cy='166' r='8' fill='%23FFB054' stroke='none'/%3E%3C/svg%3E"
PLAY_PHONE = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='97 0 517 275' fill='none' stroke='%23FFF8EC' stroke-width='6.5'%3E%3Cg opacity='0.4' stroke-width='4.875'%3E%3Cpath d='M0 2H595V273H0M97 2V273M97 81A56 56 0 0 1 97 193M595 40H479V235H595M595 85H549V190H595M595 110H612V165H595M479 103C458 120 458 154 479 172'/%3E%3C/g%3E%3Ccircle cx='160' cy='149' r='16'/%3E%3Ccircle cx='299' cy='63' r='16'/%3E%3Ccircle cx='326' cy='164' r='16'/%3E%3Ccircle cx='208' cy='230' r='16'/%3E%3Cpath d='M222 74l20 20m0-20-20 20M382 16l20 20m0-20-20 20M382 116l20 20m0-20-20 20M243 182l20 20m0-20-20 20M382 187l20 20m0-20-20 20M376 237l20 20m0-20-20 20M559 127l20 20m0-20-20 20'/%3E%3Cpath d='M320 63C370 63 420 60 462 56M347 168C385 172 425 163 455 150' stroke-dasharray='10 7'/%3E%3Cpath d='M453 47 467 56 454 65M443 146 459 148 452 163'/%3E%3Cg stroke='%23FFB054' stroke-width='9.1'%3E%3Cpath d='M181 145 511 73M494 63 513 72.500 501 89'/%3E%3C/g%3E%3Ccircle cx='183' cy='166' r='8' fill='%23FFB054' stroke='none'/%3E%3C/svg%3E"
ICON = (
        "iVBORw0KGgoAAAANSUhEUgAAAIAAAACACAYAAADDPmHLAAAKy0lEQVR42u2da3AUVRbH/+fOIzMxIYEkzJAFFpCXIySEYRFQEWVB"
        "ArtAJIo8dH1QKCtauLCIKAIhppAVUVwLawE1S1yeFqKxCrQQxeXhlgkhQFYEKV5rMgMJeZJkeqbvfsB1g5Lw6g6Ze+//S5LpzO3u"
        "c3597rnd99wmmCGPJ8pmi0gDKAWcXAB3AeQCcReBEqDUqDjnfoB8APeB4Lvwu16gafWbUVRUbfT+yLCWunhjbFH6GAKN48C9RBSh"
        "3GkkGKgj8E858U1aFfsIx/IqWgQAdk+KB1a2EIR05aZm1UZwLSNQWHjwxgDg8Xa0WXkmgElExJQ/bkh3oQOUo7HQfBQUHG8eALp7"
        "420OzAP4k0RkV25oESAEAKzQLPxl7Nt3xjQArMneu4ljIxHilNlbZJ5Qygn3B/fn7bjS71iu2PlJ3llE+DsRblKmbpkiQiSAycyd"
        "WKP7ivcYEwE6dXLYYtq8R6DxysRhFA3A12sVZY/g+PG6awcgObm7DZYNBEpWJg1LCPZrGo1GUd7Jxv6nyezdDmumcn4YdwmgZJuN"
        "L7mmHMCe1HcBiP6ozBj2EPQid2K97iv+5xUDYElKSWfE3lLmE2Z4cI81od23IX/xocvmALZbU5JhZXsIcCrLiZQPoBZaaJBWVFBw"
        "0ejul+M9ypbH+Rz1C7uExZFO//gsVn5TdR1dAZzcZnkHQN9Gk0BLb+9YlfSJnA8gxdLbO7ZRABjjC5SZxBZjeOmSAKirX84owNTV"
        "L3cUuABAb29PdfXLFQXQ29vzJwCsDGOVWeSSjfiInwAgrgCQMAr8CECPHtEA769MIpc4cDe6dm1ltUdEjgIRKZNIFgGI7PbI6JGM"
        "gwYoc8hKAevDQHArS0jaDXC4GXHEKlPImghyN+MqAsgbAQhuBk4KAHkJcDOAqy5AXgJimarhk1p2VdIluayy58GZO841uvW2Dg4M"
        "6+pUAIisRV+UX/Jzh5Vw6Jlo4c9fdQGNaN6QWLSPsSoAZFS3OBuevT1G5QBmatbDD8BpN666/I11m1FZXWNIW6vS4mFhpAAwFYCH"
        "HkDrVsb1se/lfmoIAI97ozCgg0OaaKe6gAZq42TIGtZGqnNWADTQa6lxiHVaFAAyanAnByYkR0l33goAAHYL8Lex8VKeuwIAwHOD"
        "Y9G5tU0BIOuYf86dsdKev/QArEqLh9VCCgAZNbmPXGN+BUADxTgYltzbBrJLWgCW3NsacZEWBYCMJ31b+wg80reVGv7ICICFXUj8"
        "lCQFYNbtMeger9a4lhKATrFWZPy2+RK/N3aXG9YWVwBcv5rzdu+agios3VWpIkBLUXqvSNzVuXkmeG7/vhZTPzwLI28vkQLg2nWT"
        "nbB0RPO84uCgL4D0tT7oPDxsIwUAWcPawB1t/uSn/1QGkZpdjPMaDxvbCA9ASjs7nviN+dO7K+t0jMgugb9GDyv7CD/veVVaQrMs"
        "gDJurQ/fndUu+qykOoRh7xYb0v6R0oAC4Go1Y2AMernMH/NP2uDHzkZezLGz6Rd2qC7ALP2qlQULhsaavp9FO85h06GasLWTsAC8"
        "PSYeTpu5p7fxYDUyGyktUwDcQI3uGYnhXSNN3cdXx+vwyAdnwt5WwgHgsBKWjTR3zH/4TABp/yhBUIcCoKUpY6i5RZ2+6hBGZJeg"
        "qp4LYS+hAPC0tWH6APOKOmsCOlKzi/FDVUgYmwkFwOq0BNOKOkM6R/paHw75NaEipjAATO5lRd9E85Y7mvrhWXx+rA6iSRgA+rnN"
        "m9/3ys5y5OyvFnK4fMMA4NzYJGrR7hBKqoKGH+eWf9fgpe3nIKpuGABG359/ZeYMTNx4FrqBz2G/PlWHSRv9EFnCdAFD+iVj8qQn"
        "kLWz3JD2jpZqGJ3jgxaCAiBc9NiYVJTFD8auE9eXrJ2tCSE1uxjldTpEl3A3gl790zSsOOJGee21Xbq1mo5Ra0pwsiIEGSQcAIwx"
        "vJ0xH3O+vPqrV9c5xq/3o6A4AFkk5MOgqEgnnpv9Mlbnn7+q703PLcW2I7WQScI+Du6c6IZn5CwU+a/san5zTwVW51VBNgk9J3Bg"
        "nyR8nzAa5wNNdwdbvzuPP28rg4wSflLo71PHYmv5zY1u3/dDPcav94NzKABEVdpDs7HX/8vnBCfKgxi1pgR1QUm9LwsARITk+zLw"
        "Q4Pb+edqL4z1S8/rkFnSlIY5o2Jg6z8dQZ0jEOQYnePD92VByC6pikMTOvaCP/5uTNlShn+droeShOsDJPZ/EGMefFp5XlYAAGDc"
        "0MF4aerDyvuQeJGoFx6fhPvuuVMBIPPJv7dwNry3dFcAyKoIux1bli1C+7bxCgBZldA6FrnLs3CT06EAkFW3dP411i2e1yxl5AqA"
        "FqrhA/ph8TNTFAAya8bEdEwYcY8CQGatnDcTA5M8CgBZZbNasXlpBjq1cykAZFXrVtHIXZ6F6MhIBYCs6taxPTb9ZQEYYwoAWTWk"
        "XzLemvOMAiAc5C8zp37vsTGpeOqBsQoAo2V0cehTi5ebdqyvzZyGYbd5FQAtWfnfHkHmqhzT2l+3eB56duqoADBKRt92JSJkvfM+"
        "Dhw5ZsrxRkU6kbs8C7HRUQqAlqpQSMfEF15GQDNnGZcOrgRsXpoBq0Wcl00xzuETCYLvTpzG3L+uNq39Qcm3YuW8mYJYi/wMxEtE"
        "69feXLcZewqLTGt/YupQzP7DeAH8z0sYcQgHAAA89GIWKmvMW8M3Y9qjGHXngDD3Px1nHCQkAKd8Z/Ds0hWmJrHvZ85FUrcuYWsj"
        "TryEEYkZAQAg55PP8PGXu01r3+mIwEevZ8Id1yZMIwBKWEjHXgisKYuW4sy5ctPabxcfh49ez4QjIvzeRRjiVMBCtRWfc86FLZMp"
        "r6rGo/OXmLqP5O434/3MueEV/jkPhALV2xmOHq0k4AuRo8BnX+ch++Ntpu7jd4MHYn4YFZsQsAOHD1cxAODAVgiuGa++hZMl5q75"
        "NzeMik048Q+BH98ZpHHaaicsa84DeHXNBjjtxvWbFdVND/nO19XjwecXYeSg/qaeV9cOiWEBgEZ864+R4ILsSd5vQegBJfHFcThQ"
        "mNcTaPAsIMQxR1lGDungMxrkAv+XLcn7FRHuUCYS+OLn/EutMH/I//6+6GkgZyEVBcQH4PmGf18EQLCgYBc4tigzCdv3bwke2Len"
        "UQAAIKDXP8059ytrieZ7fiYAbfrPP//lhJCDB09xIJ0DmjKbKM6HxklPQ2Hh6Z9vu+TUFt1XfNLialdFRCOU+YTI+6cH9xdsvtSW"
        "Ruc26b7ivcyV2J0IvZUBwznpQ7ZWmP9iY9ubnBOolfmmcI58ZcawDf37tMrSJ5v6n6YnhZ4+XauV+e5QI4OwdH+uVlE6CMebfn/9"
        "5ae3VlYGQ77i9RZ3ogNQN4nCYJzPOdECbX/+NJSXX3Yp1KuanG/v7Z3IGVYSEKlM3SJDfq0ewv2hg3mfXOl3rmqCe8hffECPS8xh"
        "DK1ASCJVXNpSHB8Ex7taEPfzQ3nfXM13r708x9O3q82GBeCYQEQKhBsT7nWA1mlBPh9F+UevpY3rrs+ye1I8sLKFIKQrlzTrZb8J"
        "QX1+oGjfdRVAGFeg18UbY4vWRxOndA4aTgSH8pKhV3s9Ads4+AdaNduCY3kVRrRrzsJ4Hk+UzRaRBrA+AHeBwwWQC+AuImqr3NmU"
        "o+EDuA9EF35y8hH0bwLB+lwUFRn+Buv/AvxcZqqIhsvlAAAAAElFTkSuQmCC")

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
                                     ("#e2eeeb", "#ffffff", "#0b2a2c", "#48605f", "#c9dcd8", "#8aa5a1"))
INPUTS = ".stApp :is([data-testid=stTextInputRootElement],[data-testid=stTextAreaRootElement])"
BOXES = f""".stApp{{background:{page};color:{ink};color-scheme:{"dark" if dark else "light"}}}
.stApp :is(p,label,input,textarea,button){{font-family:Figtree,"Source Sans",sans-serif}}
.stApp :is([data-testid=stExpander],[data-testid=stWidgetLabel],[data-testid=stSpinner],[data-testid=stAlertContainer]) *{{color:{ink}}}
.stApp [data-testid=stTooltipIcon] svg{{stroke:{soft}}}
.stApp [data-testid=stExpander] *{{border-color:{line}}}.stApp [data-testid=stExpander] :is(details,summary){{border-color:{line}!important;background:{card}}}
{INPUTS},{INPUTS} *{{background-color:{page if dark else card}}}{INPUTS}{{border-color:{edge};overflow:hidden}}
{INPUTS}:focus-within{{border-color:{"#7cd3cf" if dark else "#0a5c63"}}}
.stApp :is(input,textarea){{caret-color:{ink};-webkit-text-fill-color:{ink}}}.stApp :is(input,textarea)::placeholder{{color:{soft};-webkit-text-fill-color:{soft}}}
.stApp [data-testid=stCaptionContainer],.stApp [data-testid=stCaptionContainer] *{{color:{soft};opacity:1}}
.stApp [data-testid=stAlertContainer]{{background:{card};border:1px solid {edge};border-left:5px solid {"#ffb59c" if dark else "#a5341b"}}}"""
st.html(f"""<style>
@import url("https://fonts.googleapis.com/css2?family=Figtree:wght@400;600;700&display=swap");
.block-container{{padding-top:0;padding-bottom:2rem;max-width:1240px}}
.stApp{{overflow-x:clip}}
{BOXES}
.st-key-dark{{position:fixed;top:18px;left:max(1rem,calc(50vw - 540px));z-index:999991;width:auto!important}}.st-key-dark [data-testid=stWidgetLabel] *{{color:#fff8ec!important;font-size:14px}}
.st-key-dark label>div:first-of-type{{box-shadow:0 0 0 1px #ffffff66}}.st-key-dark label:has(input:checked)>div:first-of-type{{background:#ffb054}}
[data-testid=stHeader]{{background:url("{GRAIN}"),#0a4a50}}[data-testid=stHeader] *{{color:#fff8ec}}
[data-testid=stExpander] details{{border-radius:14px;overflow:hidden}}
[data-testid=stFormSubmitButton] button{{background:{"#ffb054" if dark else "#0a4a50"};border:0;border-radius:99px;padding:.65rem 1.4rem}}
.stApp [data-testid=stFormSubmitButton] button[kind] *{{color:{"#0b2a2c" if dark else "#fff"};font-weight:700}}
.brand{{position:relative;isolation:isolate;margin-top:3.75rem;padding:0 0 22px}}
.brand::before{{content:"";position:absolute;z-index:-1;inset:-1px calc(50% - 50vw) 0;
background:url("{GRAIN}"),radial-gradient(50% 60% at 24% 66%,#ffffff14,#0000),radial-gradient(45% 60% at 78% 66%,#ffffff14,#0000),#0a4a50}}
.brand>div{{min-height:140px;background:url("{PLAY}") right center/auto 140px no-repeat}}
.brand img{{display:block;width:122px;height:auto}}
.brand span{{display:block;font:600 16px/1.3 Figtree,sans-serif;margin-top:12px;color:#fff8ec}}
@media(max-width:760px){{.brand{{padding:0 0 14px}}.brand>div{{min-height:0;background:url("{PLAY_PHONE}") right top/auto 90px no-repeat}}
.brand img{{width:104px}}.brand span{{font-size:15px;margin-top:12px}}}}
.mini{{position:fixed;top:9px;left:max(1rem,calc(50vw - 540px));height:42px;width:auto;z-index:999992;opacity:0;visibility:hidden;pointer-events:none}}
@supports (animation-timeline:scroll()){{[data-testid=stMain]{{scroll-timeline:--page block}}
.mini{{animation:mini-in linear both;animation-timeline:--page;animation-range:70px 105px}}.st-key-dark{{animation:mini-out linear both;animation-timeline:--page;animation-range:40px 70px}}}}
@keyframes mini-in{{from{{opacity:0;visibility:hidden}}to{{opacity:1;visibility:visible}}}}@keyframes mini-out{{from{{opacity:1;visibility:visible}}to{{opacity:0;visibility:hidden}}}}
</style><img class="mini" alt="" src="data:image/svg+xml;base64,{base64.b64encode(LOGO.encode()).decode()}"><div class="brand"><div><div role="heading" aria-level="1"><img alt="The Backroom" src="data:image/svg+xml;base64,{base64.b64encode(LOGO.encode()).decode()}"></div>
<span>We play the pass. You finish it.</span></div></div>""")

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
