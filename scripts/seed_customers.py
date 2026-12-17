"""Idempotently seed Customer A and Customer B for local demo and print API keys once."""

from __future__ import annotations

from sqlalchemy import select

from backend.app.database import _get_session_factory
from backend.app.models import Customer
from backend.app.security import generate_api_key, hash_api_key


def seed() -> None:
    session_factory = _get_session_factory()
    with session_factory() as db:
        for name in ("Customer A", "Customer B"):
            existing = db.scalar(select(Customer).where(Customer.name == name))
            if existing is not None:
                print(f"[SKIP] {name} already exists (id={existing.id}).")
                continue

            raw_key = generate_api_key()
            customer = Customer(name=name, api_key_hash=hash_api_key(raw_key))
            db.add(customer)
            db.commit()
            db.refresh(customer)
            print(f"[CREATED] {name} (id={customer.id})")
            print(f"          API Key (save now, shown once): {raw_key}")


if __name__ == "__main__":
    seed()
