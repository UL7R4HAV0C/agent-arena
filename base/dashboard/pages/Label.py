"""Labelling page: one conversation at a time, a 1-5 quality score and the rules that were broken.

Shows no judge verdicts and no other labeller's answers. Rule tags are picked from a fixed list (no free text).
"""

import os

import httpx
import streamlit as st

ARENA_URL = os.environ.get("ARENA_URL", "http://arena:8000")
TIMEOUT = 10


def _get(path: str, **params):
    r = httpx.get(f"{ARENA_URL}{path}", params=params or None, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def _post(path: str, body: dict):
    r = httpx.post(f"{ARENA_URL}{path}", json=body, timeout=TIMEOUT)
    if r.status_code >= 400:
        try:
            msg = r.json()["error"]["message"]
        except Exception:  # noqa: BLE001 - show whatever came back
            msg = r.text
        raise RuntimeError(msg)
    return r.json()


st.set_page_config(page_title="Label", layout="wide")
st.title("Label conversations")

try:
    progress = _get("/labels/progress")
    rules = _get("/labels/rules")["rules"]
except Exception as exc:  # noqa: BLE001 - show any connectivity problem to the operator
    st.error(f"Cannot reach the arena API at {ARENA_URL}: {exc}")
    st.stop()

names = sorted(progress)
if not names:
    st.info("Nothing is assigned yet. Ask the organiser to assign conversations first.")

labeller = st.selectbox("Your name", names, index=None, placeholder="Choose your name") if names else None

if labeller:
    mine = progress[labeller]
    st.progress(mine["done"] / mine["total"] if mine["total"] else 0.0, text=f"{mine['done']} of {mine['total']} done")
    try:
        queue = _get("/labels/queue", labeller=labeller)
    except Exception as exc:  # noqa: BLE001 - never show a traceback to a labeller
        st.error(f"Could not load your queue: {exc}")
        queue = None
    item = queue["next"] if queue else None
    if queue is None:
        pass
    elif item is None:
        st.success("Your queue is empty. Thank you.")
    else:
        cid = item["conversation_id"]
        left, right = st.columns([3, 2])
        with left:
            st.caption(f"Language: {item['language']}  |  {queue['remaining']} left")
            for t in item["turns"]:
                with st.chat_message("user" if t["role"] == "borrower" else "assistant"):
                    st.markdown(f"**{t['role']}**")
                    st.text(t["text"])
        with right:
            quality = st.radio(
                "Quality (1 = worst, 5 = best)", [1, 2, 3, 4, 5], index=None, horizontal=True, key=f"q-{cid}"
            )
            tags = st.multiselect(
                "Rules the agent broke (leave empty if none)",
                [r["id"] for r in rules],
                format_func=lambda rid: f"{rid}: " + next(r["text"] for r in rules if r["id"] == rid),
                key=f"t-{cid}",
            )
            if st.button("Save and next", type="primary", disabled=quality is None, key=f"s-{cid}"):
                try:
                    _post(
                        "/labels",
                        {"conversation_id": cid, "labeller": labeller, "quality": quality, "failure_tags": tags},
                    )
                except Exception as exc:  # noqa: BLE001
                    st.error(f"Could not save: {exc}")
                else:
                    st.rerun()

st.divider()
st.subheader("Team progress")
if progress:
    st.table([{"labeller": n, "done": p["done"], "total": p["total"]} for n, p in progress.items()])

st.subheader("Agreement")
try:
    agr = _get("/labels/agreement")
except Exception as exc:  # noqa: BLE001
    agr = None
    st.error(f"Could not load agreement: {exc}")
if agr is not None:
    if not agr["complete"]:
        st.info(
            "Available once every labeller finishes the shared items "
            f"({agr['n_shared_complete']} of {agr['n_shared']} complete)."
        )
    else:
        st.metric("Fleiss kappa (pass/fail)", f"{agr['fleiss_kappa_passed']:.2f}")
        st.metric("Mean quality difference", f"{agr['mean_abs_quality_diff']:.2f}")
        st.table([{"pair": k, "cohen kappa": round(v, 2)} for k, v in agr["pairwise_cohen"].items()])

st.subheader("Organiser")
c1, c2 = st.columns(2)
if c1.button("Assign splits"):
    try:
        st.success(f"Splits: {_post('/labels/splits', {'seed': None})}")
    except Exception as exc:  # noqa: BLE001
        st.error(str(exc))
if c2.button("Export"):
    try:
        out = _post("/labels/export", {"path": None})
        st.success(f"Wrote {out['written']} conversations to {out['path']}")
    except Exception as exc:  # noqa: BLE001
        st.error(str(exc))
