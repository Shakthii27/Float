from sqlalchemy import create_engine, Column, String
from sqlalchemy.orm import sessionmaker, declarative_base
from datetime import datetime
import os
from dotenv import load_dotenv
import uuid

from security import encryptor

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./snuhacks1.db")

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False}
)

SessionLocal = sessionmaker(bind=engine)
Base = declarative_base()


# ── MODELS ──────────────────────────────────────

class User(Base):
    __tablename__ = "users"
    phone = Column(String, primary_key=True)
    pin_hash = Column(String)


class CashBalance(Base):
    __tablename__ = "cash_balance"
    phone = Column(String, primary_key=True)
    balance_encrypted = Column(String)
    updated_at = Column(String)


class Obligation(Base):
    __tablename__ = "obligations"
    id = Column(String, primary_key=True)
    phone = Column(String)
    counterparty = Column(String)
    amount = Column(String)
    due_date = Column(String)
    type = Column(String)
    penalty = Column(String)
    flexibility = Column(String)
    source = Column(String)


# ── STATE MANAGER ───────────────────────────────

class StateManager:

    # ── USER ────────────────────────────────────
    def create_user(self, phone: str, pin_hash: str):
        db = SessionLocal()
        try:
            db.add(User(phone=phone, pin_hash=pin_hash))
            db.commit()
        except Exception as e:
            db.rollback()
            print("create_user error:", e)
        finally:
            db.close()

    def get_user(self, phone: str):
        db = SessionLocal()
        try:
            return db.query(User).filter(User.phone == phone).first()
        finally:
            db.close()

    # ── PREFERENCES ─────────────────────────────
    def set_preference(self, phone: str, key: str, value: str):
        db = SessionLocal()
        try:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS preferences (
                    phone TEXT,
                    key TEXT,
                    value TEXT
                )
                """
            )

            db.execute(
                "DELETE FROM preferences WHERE phone = :p AND key = :k",
                {"p": phone, "k": key}
            )

            db.execute(
                "INSERT INTO preferences (phone, key, value) VALUES (:p, :k, :v)",
                {"p": phone, "k": key, "v": value}
            )

            db.commit()

        except Exception as e:
            db.rollback()
            print("set_preference error:", e)

        finally:
            db.close()

    def get_preference(self, phone: str, key: str):
        db = SessionLocal()
        try:
            result = db.execute(
                "SELECT value FROM preferences WHERE phone = :p AND key = :k",
                {"p": phone, "k": key}
            ).fetchone()

            return result[0] if result else None

        except Exception as e:
            print("get_preference error:", e)
            return None

        finally:
            db.close()

    # ── BALANCE ────────────────────────────────
    def update_balance(self, phone: str, amount: float):
        db = SessionLocal()
        try:
            encrypted = encryptor.encrypt(str(amount))

            bal = db.query(CashBalance).filter(
                CashBalance.phone == phone
            ).first()

            if bal:
                bal.balance_encrypted = encrypted
                bal.updated_at = str(datetime.now())
            else:
                db.add(CashBalance(
                    phone=phone,
                    balance_encrypted=encrypted,
                    updated_at=str(datetime.now())
                ))

            db.commit()

        except Exception as e:
            db.rollback()
            print("update_balance error:", e)

        finally:
            db.close()

    def get_balance(self, phone: str) -> float:
        db = SessionLocal()
        try:
            bal = db.query(CashBalance).filter(
                CashBalance.phone == phone
            ).first()

            if not bal:
                return 0.0

            decrypted = encryptor.decrypt(bal.balance_encrypted)
            return float(decrypted)

        except Exception as e:
            print("get_balance error:", e)
            return 0.0

        finally:
            db.close()

    # ── OBLIGATIONS ─────────────────────────────
    def add_obligation(self, phone: str, data: dict):
        db = SessionLocal()
        try:
            db.add(Obligation(
                id=str(uuid.uuid4()),
                phone=phone,
                counterparty=data["counterparty"],
                amount=str(data["amount"]),
                due_date=data["due_date"],
                type=data["type"],
                penalty=str(data.get("penalty", 0)),
                flexibility=str(data.get("flexibility", 5)),
                source=data.get("source", "APP")
            ))

            db.commit()
            return True

        except Exception as e:
            db.rollback()
            print("add_obligation error:", e)
            return False

        finally:
            db.close()

    def get_obligations(self, phone: str, type_: str):
        db = SessionLocal()
        try:
            rows = db.query(Obligation).filter(
                Obligation.phone == phone,
                Obligation.type == type_
            ).all()

            return [
                {
                    "counterparty": r.counterparty,
                    "amount": float(r.amount),
                    "due_date": r.due_date,
                    "type": r.type,
                    "penalty": float(r.penalty or 0),
                    "flexibility": float(r.flexibility or 5),
                    "source": r.source
                }
                for r in rows
            ]

        finally:
            db.close()

    def mark_received(self, phone: str, name: str):
        db = SessionLocal()
        try:
            rec = db.query(Obligation).filter(
                Obligation.phone == phone,
                Obligation.counterparty.ilike(f"%{name}%"),
                Obligation.type == "RECEIVABLE"
            ).first()

            if not rec:
                return False

            db.delete(rec)
            db.commit()
            return True

        except Exception as e:
            db.rollback()
            print("mark_received error:", e)
            return False

        finally:
            db.close()
            
    def delete_obligation(self, phone: str, counterparty: str):
        db = SessionLocal()
        try:
            obj = db.query(Obligation).filter(
                Obligation.phone == phone,
                Obligation.counterparty.ilike(f"%{counterparty}%")
            ).first()

            if obj:
                db.delete(obj)
                db.commit()
                return True
            return False

        finally:
            db.close()


# ── SINGLETON ───────────────────────────────────
state_manager = StateManager()
Base.metadata.create_all(bind=engine)