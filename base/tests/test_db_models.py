from datetime import date

from agentbase.db.models import Account, Payment
from agentbase.db.session import get_session


def test_account_payment_roundtrip():
    with get_session() as session:
        try:
            account = Account(account_id="TEST-001", borrower_name="Test Borrower")
            session.add(account)
            session.flush()

            payment = Payment(account_fk=account.id, amount=1500.50, paid_on=date(2026, 8, 1))
            session.add(payment)
            session.flush()

            fetched = session.get(Account, account.id)
            assert fetched.borrower_name == "Test Borrower"
            assert fetched.payments[0].amount == 1500.50
        finally:
            session.rollback()
