"""The Streamlit entry point. Thin on purpose.

Streamlit runs *this* file, so this file registers seven pages and runs them -- and
nothing else. Every number, table, string and refusal lives in
``src/airquality/app/``, where it can be imported and tested without a browser, a
network or a ``data/`` layer. A bug here should be a navigation bug, not an arithmetic
one.

Run it with ``python -m airquality app`` (which pins the bind address to loopback and
starts Streamlit for you) or directly with
``python -m streamlit run app/streamlit_app.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

# The project is a src-layout package. Importing it from the checkout rather than relying
# on the installed distribution means the app runs on a fresh clone that has only had
# ``pip install -r requirements.txt``.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from airquality.app import content, pages  # noqa: E402  (after the path insert)
from airquality.config import load_config  # noqa: E402


def main() -> None:
    config = load_config()
    st.set_page_config(
        page_title=config.app_title,
        page_icon="🌫️",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    st.sidebar.title("PM2.5 · Shadipur, Delhi")
    st.sidebar.caption(content.STALE_CAPTION)
    st.sidebar.caption(
        "One station, one pollutant, one frozen twelve-month evaluation. "
        "Data CC BY 4.0 (XKDR, Open-Meteo); code MIT."
    )

    navigation = st.navigation(
        [st.Page(pages.PAGE_FUNCTIONS[name], title=name) for name in content.PAGES],
        position="sidebar",
    )
    navigation.run()


main()
