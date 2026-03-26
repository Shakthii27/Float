import re
import bcrypt
import os
from cryptography.fernet import Fernet
from datetime import datetime, timedelta
from dotenv import load_dotenv

load_dotenv()

fernet = Fernet(os.getenv("ENCRYPTION_KEY").encode())


class Encryptor:
    def encrypt(self, value: str) -> str:
        if not value:
            return value
        return fernet.encrypt(
            value.encode()
        ).decode()

    def decrypt(self, value: str) -> str:
        if not value:
            return value
        return fernet.decrypt(
            value.encode()
        ).decode()


class PINManager:
    def hash_pin(self, pin: str) -> str:
        return bcrypt.hashpw(
            pin.encode(),
            bcrypt.gensalt()
        ).decode()

    def verify_pin(
        self, pin: str, hashed: str
    ) -> bool:
        return bcrypt.checkpw(
            pin.encode(),
            hashed.encode()
        )


class DataMasker:
    def mask_all(self, text: str) -> str:
        text = self._mask_account_numbers(text)
        text = self._mask_card_numbers(text)
        text = self._mask_phone_numbers(text)
        text = self._mask_emails(text)
        return text

    def _mask_account_numbers(
        self, text: str
    ) -> str:
        return re.sub(
            r'\b(\d{2})\d+(\d{4})\b',
            r'\1xxxxxxxx\2',
            text
        )

    def _mask_card_numbers(
        self, text: str
    ) -> str:
        return re.sub(
            r'\b(\d{4})[- ]?\d{4}'
            r'[- ]?\d{4}[- ]?(\d{4})\b',
            r'\1 xxxx xxxx \2',
            text
        )

    def _mask_phone_numbers(
        self, text: str
    ) -> str:
        return re.sub(
            r'(\+?\d{2})\d{5}(\d{4})',
            r'\1xxxxx\2',
            text
        )

    def _mask_emails(self, text: str) -> str:
        def _mask(match):
            parts = match.group(0).split('@')
            masked = parts[0][:2] + '***'
            return f"{masked}@{parts[1]}"
        return re.sub(
            r'\b[A-Za-z0-9._%+-]+'
            r'@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b',
            _mask,
            text
        )


class SessionManager:
    def __init__(self):
        self.sessions = {}
        self.failed_attempts = {}
        self.MAX_ATTEMPTS = 5
        self.TIMEOUT_MINUTES = 30
        self._onboard_states = {}
        self._onboard_data = {}
        self._onboard_expenses = {}
        self._onboard_income = {}
        self._contexts = {}

    def authenticate(
        self,
        phone: str,
        pin: str,
        stored_hash: str
    ) -> bool:
        if self._is_locked(phone):
            return False
        pm = PINManager()
        if pm.verify_pin(pin, stored_hash):
            self.sessions[phone] = datetime.now()
            self.failed_attempts[phone] = 0
            return True
        self.failed_attempts[phone] = (
            self.failed_attempts.get(phone, 0) + 1
        )
        return False

    def is_authenticated(
        self, phone: str
    ) -> bool:
        if phone not in self.sessions:
            return False
        elapsed = (
            datetime.now() - self.sessions[phone]
        )
        if elapsed > timedelta(
            minutes=self.TIMEOUT_MINUTES
        ):
            del self.sessions[phone]
            return False
        self.sessions[phone] = datetime.now()
        return True

    def lock_session(self, phone: str):
        self.sessions.pop(phone, None)

    def _is_locked(self, phone: str) -> bool:
        return (
            self.failed_attempts.get(phone, 0)
            >= self.MAX_ATTEMPTS
        )

    # ── ONBOARDING ────────────────────────────────
    def get_onboard_state(self, phone: str):
        return self._onboard_states.get(phone)

    def set_onboard_state(
        self, phone: str, state: str
    ):
        self._onboard_states[phone] = state

    def set_onboard_data(
        self, phone: str, key: str, value
    ):
        if phone not in self._onboard_data:
            self._onboard_data[phone] = {}
        self._onboard_data[phone][key] = value

    def get_onboard_data(
        self, phone: str
    ) -> dict:
        return self._onboard_data.get(phone, {})

    def add_onboard_expense(
        self, phone: str, expense: dict
    ):
        if phone not in self._onboard_expenses:
            self._onboard_expenses[phone] = []
        self._onboard_expenses[phone].append(
            expense
        )

    def get_onboard_expenses(
        self, phone: str
    ) -> list:
        return self._onboard_expenses.get(
            phone, []
        )

    def add_onboard_income(
        self, phone: str, income: dict
    ):
        if phone not in self._onboard_income:
            self._onboard_income[phone] = []
        self._onboard_income[phone].append(income)

    def get_onboard_income(
        self, phone: str
    ) -> list:
        return self._onboard_income.get(phone, [])

    def clear_onboard(self, phone: str):
        self._onboard_states.pop(phone, None)
        self._onboard_data.pop(phone, None)
        self._onboard_expenses.pop(phone, None)
        self._onboard_income.pop(phone, None)

    # ── CONTEXT ───────────────────────────────────
    def set_context(
        self, phone: str, ctx: str
    ):
        self._contexts[phone] = ctx

    def get_context(self, phone: str):
        return self._contexts.get(phone)

    def clear_context(self, phone: str):
        self._contexts.pop(phone, None)


encryptor = Encryptor()
pin_manager = PINManager()
masker = DataMasker()
session_manager = SessionManager()