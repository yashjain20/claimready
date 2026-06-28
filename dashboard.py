"""
dashboard.py — ClaimReady · Wound Care Billing Console

Biller-facing triage console for Medicare Part B wound care claims.
Reads data/results.json only. No network calls.

Run with:
    streamlit run dashboard.py
"""

import json
import os
from datetime import datetime

import pandas as pd
import streamlit as st

RESULTS_PATH = os.path.join("data", "results.json")

# -- Design tokens --

PALETTE = {
    "accept": "#34d399",   # green  — bill now
    "flag":   "#fbbf24",   # amber  — review
    "reject": "#f87171",   # red    — skip
    "accent": "#2dd4bf",   # teal   — brand
}

DECISION_META = {
    "auto_accept": {
        "label": "Auto-accept", "color": PALETTE["accept"],
        "icon": "✓", "blurb": "Ready to bill", "order": 0,
    },
    "flag_for_review": {
        "label": "Flag for review", "color": PALETTE["flag"],
        "icon": "❗", "blurb": "Needs a human", "order": 1,
    },
    "reject": {
        "label": "Rejected", "color": PALETTE["reject"],
        "icon": "✕", "blurb": "Not billable", "order": 2,
    },
}

TABLE_COLUMNS = [
    "patient_id", "name", "facility_id", "payer", "decision", "reason",
    "wound_type", "stage", "location", "length_cm", "width_cm",
    "depth_cm", "area_cm2", "drainage",
]


# -- Data --

@st.cache_data
def load_results(path):
    if not os.path.exists(path):
        return None, None
    mtime = datetime.fromtimestamp(os.path.getmtime(path))
    with open(path, "r", encoding="utf-8") as fh:
        df = pd.DataFrame(json.load(fh))
    if "length_cm" in df.columns and "width_cm" in df.columns:
        df["area_cm2"] = (
            pd.to_numeric(df["length_cm"], errors="coerce")
            * pd.to_numeric(df["width_cm"], errors="coerce")
        ).round(1)
    return df, mtime


def fmt_wound_type(value):
    if not value or pd.isna(value):
        return "—"
    return str(value).replace("_", " ").title()


# -- Styling --

def inject_css():
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

        :root {
            --bg: #0b0f17;
            --panel: #141b27;
            --panel-2: #0f1623;
            --border: #232c3d;
            --text: #e6edf3;
            --muted: #8b97a7;
            --accent: #2dd4bf;
        }

        html, body, [class*="css"], .stApp {
            font-family: 'Inter', -apple-system, sans-serif;
        }
        .stApp { background: var(--bg); color: var(--text); }
        .block-container { padding-top: 1.4rem; padding-bottom: 3rem; max-width: 1500px; }

        /* hide streamlit chrome */
        #MainMenu, footer, header [data-testid="stToolbar"] { visibility: hidden; }

        /* ---- hero ---- */
        .hero {
            background: radial-gradient(1200px 200px at 0% 0%, rgba(45,212,191,0.18), transparent 60%),
                        linear-gradient(135deg, #0d9488 0%, #0e7490 55%, #1e3a8a 100%);
            border: 1px solid var(--border);
            border-radius: 18px;
            padding: 22px 26px;
            margin-bottom: 18px;
            box-shadow: 0 20px 50px -25px rgba(13,148,136,0.6);
        }
        .hero h1 {
            margin: 0; font-size: 1.6rem; font-weight: 800;
            letter-spacing: -0.02em; color: #f0fdfa;
        }
        .hero p { margin: 6px 0 0; color: rgba(240,253,250,0.82); font-size: 0.92rem; }
        .hero .pill {
            display: inline-flex; align-items: center; gap: 6px;
            background: rgba(0,0,0,0.25); border: 1px solid rgba(255,255,255,0.18);
            color: #ecfeff; font-size: 0.72rem; font-weight: 600;
            padding: 4px 10px; border-radius: 999px; margin-top: 12px;
        }

        /* ---- KPI cards ---- */
        .kpi {
            background: linear-gradient(180deg, var(--panel) 0%, var(--panel-2) 100%);
            border: 1px solid var(--border);
            border-left: 4px solid var(--accent);
            border-radius: 14px;
            padding: 16px 18px;
            height: 100%;
            transition: transform .15s ease, box-shadow .15s ease;
        }
        .kpi:hover { transform: translateY(-2px); box-shadow: 0 14px 30px -18px rgba(0,0,0,0.8); }
        .kpi .k-label {
            font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.08em;
            color: var(--muted); font-weight: 600; display:flex; gap:8px; align-items:center;
        }
        .kpi .k-value { font-size: 2.0rem; font-weight: 800; line-height: 1.1; margin-top: 6px; }
        .kpi .k-sub { font-size: 0.78rem; color: var(--muted); margin-top: 2px; }
        .k-dot { width: 9px; height: 9px; border-radius: 50%; display:inline-block; }

        /* ---- distribution bar ---- */
        .distro {
            display: flex; width: 100%; height: 16px; border-radius: 999px;
            overflow: hidden; border: 1px solid var(--border); margin: 4px 0 6px;
        }
        .distro span { height: 100%; }
        .legend { display:flex; gap:18px; flex-wrap:wrap; color: var(--muted); font-size: 0.78rem; }
        .legend b { color: var(--text); }

        /* ---- section labels ---- */
        .sect { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.1em;
                color: var(--muted); font-weight: 700; margin: 16px 0 6px; }

        /* ---- detail card ---- */
        .card {
            background: linear-gradient(180deg, var(--panel) 0%, var(--panel-2) 100%);
            border: 1px solid var(--border); border-radius: 16px;
            padding: 20px 22px; margin-top: 6px;
        }
        .field { margin-bottom: 12px; }
        .field .f-label { font-size: 0.7rem; text-transform: uppercase; letter-spacing:0.08em;
                          color: var(--muted); font-weight:600; }
        .field .f-value { font-size: 1.0rem; font-weight: 600; color: var(--text); margin-top:2px; }

        .badge {
            display:inline-flex; align-items:center; gap:7px;
            padding: 5px 12px; border-radius: 999px; font-weight: 700; font-size: 0.82rem;
        }
        .chip {
            display:inline-block; background: rgba(45,212,191,0.10);
            border: 1px solid rgba(45,212,191,0.35); color: #99f6e4;
            padding: 4px 10px; border-radius: 8px; font-size: 0.76rem; margin: 3px 6px 3px 0;
        }
        .measure {
            display:flex; gap:10px; align-items:baseline;
            background: var(--panel-2); border:1px solid var(--border);
            border-radius: 12px; padding: 12px 16px;
        }
        .measure .m-num { font-size: 1.5rem; font-weight: 800; color: var(--accent); }
        .measure .m-unit { color: var(--muted); font-size: 0.8rem; }

        /* sidebar */
        section[data-testid="stSidebar"] { background: var(--panel-2); border-right: 1px solid var(--border); }
        section[data-testid="stSidebar"] .sect { margin-top: 8px; }

        [data-testid="stDataFrame"] { border: 1px solid var(--border); border-radius: 14px; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def kpi_card(label, value, sub, color, dot=True):
    dot_html = f'<span class="k-dot" style="background:{color}"></span>' if dot else ""
    return f"""
    <div class="kpi" style="border-left-color:{color}">
        <div class="k-label">{dot_html}{label}</div>
        <div class="k-value" style="color:{color}">{value}</div>
        <div class="k-sub">{sub}</div>
    </div>
    """


# -- Components --

def render_hero(mtime):
    stamp = mtime.strftime("%b %d, %Y · %H:%M") if mtime else "unknown"
    st.markdown(
        f"""
        <div class="hero">
            <h1>🩹 ClaimReady · Wound Care Billing Console</h1>
            <p>Medicare Part B triage — extracted wound data and deterministic
            routing across three skilled-nursing facilities.</p>
            <span class="pill">◉ Offline · reads results.json · last refreshed {stamp}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kpis(df):
    total = len(df)
    counts = df["decision"].value_counts().to_dict()
    acc = counts.get("auto_accept", 0)
    flag = counts.get("flag_for_review", 0)
    rej = counts.get("reject", 0)

    def pct(n):
        return f"{(n / total * 100):.0f}%" if total else "0%"

    cards = [
        kpi_card("Total claims", f"{total}", "patients in pipeline",
                 PALETTE["accent"]),
        kpi_card("Auto-accept", f"{acc}", f"{pct(acc)} · ready to bill",
                 PALETTE["accept"]),
        kpi_card("Flag for review", f"{flag}", f"{pct(flag)} · needs a human",
                 PALETTE["flag"]),
        kpi_card("Rejected", f"{rej}", f"{pct(rej)} · not billable",
                 PALETTE["reject"]),
    ]
    cols = st.columns(4, gap="medium")
    for col, html in zip(cols, cards):
        col.markdown(html, unsafe_allow_html=True)

    if total:
        seg = "".join(
            f'<span style="width:{(counts.get(k,0)/total*100):.3f}%;'
            f'background:{DECISION_META[k]["color"]}"></span>'
            for k in ("auto_accept", "flag_for_review", "reject")
        )
        legend = "  ".join(
            f'<span><span class="k-dot" style="background:{DECISION_META[k]["color"]}">'
            f'</span> {DECISION_META[k]["label"]} <b>{counts.get(k,0)}</b></span>'
            for k in ("auto_accept", "flag_for_review", "reject")
        )
        st.markdown(
            f'<div class="sect">Decision distribution</div>'
            f'<div class="distro">{seg}</div>'
            f'<div class="legend">{legend}</div>',
            unsafe_allow_html=True,
        )


def render_filters(df):
    st.sidebar.markdown('<div class="sect">Filters</div>', unsafe_allow_html=True)

    decision_labels = {DECISION_META[k]["label"]: k for k in DECISION_META}
    chosen = st.sidebar.pills(
        "Decision",
        list(decision_labels.keys()),
        selection_mode="multi",
        default=list(decision_labels.keys()),
    )
    decisions = [decision_labels[c] for c in chosen] or list(DECISION_META.keys())

    facilities = sorted(x for x in df["facility_id"].dropna().unique().tolist())
    fac_sel = st.sidebar.multiselect("Facility", facilities, default=facilities)

    wt_opts = sorted(
        fmt_wound_type(x) for x in df["wound_type"].dropna().unique().tolist()
    )
    wt_sel = st.sidebar.multiselect("Wound type", wt_opts, default=[])

    search = st.sidebar.text_input("Search", placeholder="Patient ID or name…")

    st.sidebar.markdown('<div class="sect">Sort table by</div>', unsafe_allow_html=True)
    sort_by = st.sidebar.selectbox(
        "Sort", ["Decision priority", "Wound area (largest)", "Patient ID"],
        label_visibility="collapsed",
    )
    return decisions, fac_sel, wt_sel, search, sort_by


def apply_filters(df, decisions, facilities, wound_types, search, sort_by):
    view = df.copy()
    view = view[view["decision"].isin(decisions)]
    if facilities:
        view = view[view["facility_id"].isin(facilities)]
    if wound_types:
        view = view[view["wound_type"].apply(fmt_wound_type).isin(wound_types)]
    if search:
        s = search.strip().lower()
        view = view[
            view["patient_id"].astype(str).str.lower().str.contains(s, na=False)
            | view["name"].astype(str).str.lower().str.contains(s, na=False)
        ]

    if sort_by == "Decision priority":
        view = view.assign(
            _o=view["decision"].map(lambda d: DECISION_META.get(d, {}).get("order", 9))
        ).sort_values(["_o", "patient_id"]).drop(columns="_o")
    elif sort_by == "Wound area (largest)":
        view = view.sort_values("area_cm2", ascending=False, na_position="last")
    else:
        view = view.sort_values("patient_id")
    return view


def render_table(view):
    st.markdown(
        f'<div class="sect">Worklist · {len(view)} patient(s)</div>',
        unsafe_allow_html=True,
    )
    if view.empty:
        st.info("No patients match the current filters.")
        return

    disp = view[TABLE_COLUMNS].copy()
    disp["decision"] = disp["decision"].map(
        lambda d: f'{DECISION_META.get(d, {}).get("icon", "")}  '
                  f'{DECISION_META.get(d, {}).get("label", d)}'
    )
    disp["wound_type"] = disp["wound_type"].map(fmt_wound_type)

    tints = {
        "auto_accept": "rgba(52,211,153,0.08)",
        "flag_for_review": "rgba(251,191,36,0.08)",
        "reject": "rgba(248,113,113,0.07)",
    }
    text_colors = {
        "auto_accept": PALETTE["accept"],
        "flag_for_review": PALETTE["flag"],
        "reject": PALETTE["reject"],
    }

    disp = disp.reset_index(drop=True)
    dlist = view["decision"].tolist()
    decision_col = list(disp.columns).index("decision")

    def tint(row):
        d = dlist[row.name]
        bg = tints.get(d, "transparent")
        styles = [f"background-color: {bg}"] * len(row)
        styles[decision_col] = (
            f"background-color: {bg}; color: {text_colors.get(d)}; font-weight:700"
        )
        return styles

    styler = disp.style.apply(tint, axis=1)

    max_area = float(pd.to_numeric(disp["area_cm2"], errors="coerce").max() or 1)
    st.dataframe(
        styler,
        width="stretch",
        hide_index=True,
        height=460,
        column_config={
            "patient_id": st.column_config.TextColumn("Patient", width="small"),
            "name": st.column_config.TextColumn("Name"),
            "facility_id": st.column_config.NumberColumn("Facility", format="%d"),
            "payer": st.column_config.TextColumn("Payer", width="small"),
            "decision": st.column_config.TextColumn("Decision", width="medium"),
            "reason": st.column_config.TextColumn("Reason", width="large"),
            "wound_type": st.column_config.TextColumn("Wound type"),
            "stage": st.column_config.TextColumn("Stage", width="small"),
            "location": st.column_config.TextColumn("Location"),
            "length_cm": st.column_config.NumberColumn("L", format="%.1f"),
            "width_cm": st.column_config.NumberColumn("W", format="%.1f"),
            "depth_cm": st.column_config.NumberColumn("D", format="%.1f"),
            "area_cm2": st.column_config.ProgressColumn(
                "Area (cm²)", format="%.1f", min_value=0, max_value=max_area,
            ),
            "drainage": st.column_config.TextColumn("Drainage", width="small"),
        },
    )


def render_detail(view):
    st.markdown('<div class="sect">Patient detail</div>', unsafe_allow_html=True)
    if view.empty:
        return

    ids = view["patient_id"].astype(str).tolist()
    names = dict(zip(view["patient_id"].astype(str), view["name"].astype(str)))
    selected = st.selectbox(
        "Select a patient", ids,
        format_func=lambda i: f"{i} · {names.get(i, '')}",
        label_visibility="collapsed",
    )
    rec = view[view["patient_id"].astype(str) == selected]
    if rec.empty:
        return
    r = rec.iloc[0].to_dict()
    d = r.get("decision")
    meta = DECISION_META.get(d, {"label": d, "color": PALETTE["accent"],
                                 "icon": "", "blurb": ""})

    left, right = st.columns([1, 1.25], gap="large")

    with left:
        badge = (
            f'<span class="badge" style="background:{meta["color"]}22;'
            f'color:{meta["color"]};border:1px solid {meta["color"]}55">'
            f'{meta["icon"]} {meta["label"]}</span>'
        )
        st.markdown(
            f"""
            <div class="card">
                <div class="field"><div class="f-label">Patient</div>
                    <div class="f-value">{r.get('patient_id')} · {r.get('name')}</div></div>
                <div style="display:grid;grid-template-columns:1fr 1fr;gap:4px 18px">
                    <div class="field"><div class="f-label">Facility</div>
                        <div class="f-value">{r.get('facility_id')}</div></div>
                    <div class="field"><div class="f-label">Payer</div>
                        <div class="f-value">{r.get('payer')}</div></div>
                </div>
                <div class="field"><div class="f-label">Billing decision</div>
                    <div style="margin-top:6px">{badge}</div>
                    <div class="f-value" style="font-size:0.86rem;font-weight:500;color:var(--muted);margin-top:8px">
                        {r.get('reason')}</div></div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with right:
        def g(k):
            v = r.get(k)
            return "—" if v is None or (isinstance(v, float) and pd.isna(v)) else v

        flags = r.get("confidence_flags")
        chips = ""
        if isinstance(flags, list) and flags:
            chips = "".join(f'<span class="chip">{f}</span>' for f in flags)
        else:
            chips = '<span class="f-value" style="color:var(--muted)">No flags</span>'

        st.markdown(
            f"""
            <div class="card">
                <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:4px 18px">
                    <div class="field"><div class="f-label">Wound type</div>
                        <div class="f-value">{fmt_wound_type(r.get('wound_type'))}</div></div>
                    <div class="field"><div class="f-label">Stage</div>
                        <div class="f-value">{g('stage')}</div></div>
                    <div class="field"><div class="f-label">Source</div>
                        <div class="f-value">{g('source_format')}</div></div>
                </div>
                <div class="field"><div class="f-label">Location</div>
                    <div class="f-value">{g('location')}</div></div>
                <div class="f-label" style="margin-bottom:6px">Measurements</div>
                <div style="display:flex;gap:12px;flex-wrap:wrap">
                    <div class="measure"><span class="m-num">{g('length_cm')}</span><span class="m-unit">L cm</span></div>
                    <div class="measure"><span class="m-num">{g('width_cm')}</span><span class="m-unit">W cm</span></div>
                    <div class="measure"><span class="m-num">{g('depth_cm')}</span><span class="m-unit">D cm</span></div>
                    <div class="measure"><span class="m-num" style="color:#fbbf24">{g('drainage')}</span><span class="m-unit">drainage</span></div>
                </div>
                <div class="f-label" style="margin:16px 0 6px">Confidence flags</div>
                <div>{chips}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )


# -- Main --


def main():
    st.set_page_config(
        page_title="ClaimReady · Wound Care Billing Console",
        page_icon="🩹",
        layout="wide",
    )
    inject_css()

    df, mtime = load_results(RESULTS_PATH)
    render_hero(mtime)

    if df is None:
        st.error(f"No results found at {RESULTS_PATH}. Run `python pipeline.py` first.")
        return
    if df.empty:
        st.warning("results.json is empty.")
        return

    render_kpis(df)
    decisions, facilities, wound_types, search, sort_by = render_filters(df)
    view = apply_filters(df, decisions, facilities, wound_types, search, sort_by)
    render_table(view)
    render_detail(view)


if __name__ == "__main__":
    main()
