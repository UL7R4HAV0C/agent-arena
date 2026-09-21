"""Demo-day readiness check: confirms Postgres/Chroma/MLflow are all reachable,
and optionally wipes + re-seeds the toy demo data for a known-clean state.

Run from inside the app container (or locally with DATABASE_URL etc. set):
    python scripts/demo_check.py            # health check only
    python scripts/demo_check.py --reset    # wipe + re-seed toy demo data, then health check

The --reset step is tied to demo/toy_graph.py's toy data — update it to match
whatever replaces the toy demo on hackathon day.
"""

import sys
import urllib.error
import urllib.request

from sqlalchemy import text

from agentbase.config import settings
from agentbase.db.models import Account
from agentbase.db.session import get_session
from agentbase.rag.ingest import get_vectorstore


def check_postgres() -> tuple[bool, str]:
    try:
        with get_session() as session:
            session.execute(text("SELECT 1"))
        return True, "reachable"
    except Exception as exc:
        return False, str(exc)


def check_chroma(collection_name: str) -> tuple[bool, str]:
    try:
        count = get_vectorstore(collection_name)._collection.count()
        return True, f"reachable, {count} chunk(s) in '{collection_name}'"
    except Exception as exc:
        return False, str(exc)


def check_mlflow() -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(settings.mlflow_tracking_uri, timeout=5) as response:
            return response.status == 200, f"HTTP {response.status}"
    except urllib.error.URLError as exc:
        return False, str(exc)


def reset_toy_demo() -> None:
    from agentbase.demo.toy_graph import TOY_ACCOUNT_ID, TOY_COLLECTION, _seed

    get_vectorstore(TOY_COLLECTION).delete_collection()
    with get_session() as session:
        session.query(Account).filter_by(account_id=TOY_ACCOUNT_ID).delete()
        session.commit()
    _seed()


def main() -> int:
    if "--reset" in sys.argv[1:]:
        print("Resetting toy demo data...")
        try:
            reset_toy_demo()
        except Exception as exc:
            print(f"FAIL  Reset: {exc}")
            return 1
        print("Reset done.\n")

    from agentbase.demo.toy_graph import TOY_COLLECTION

    checks = [
        ("Postgres", check_postgres()),
        ("Chroma", check_chroma(TOY_COLLECTION)),
        ("MLflow", check_mlflow()),
    ]

    ok = True
    for name, (passed, detail) in checks:
        print(f"{'PASS' if passed else 'FAIL'}  {name}: {detail}")
        ok = ok and passed

    print("\nAll checks passed." if ok else "\nSome checks failed — see above.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
