from fastapi import FastAPI, Form
from fastapi.responses import Response
import base64, os, gc
import requests as req
from twilio.rest import Client
from dotenv import load_dotenv
import anthropic

from security import (
    pin_manager, session_manager, masker
)
from state_manager import state_manager
from decision_engine import decision_engine
from action_generator import action_generator
from scheduler import start_scheduler

load_dotenv()

app = FastAPI(title="Float")

twilio_client = Client(
    os.getenv("TWILIO_ACCOUNT_SID"),
    os.getenv("TWILIO_AUTH_TOKEN")
)
TWILIO_WA = os.getenv("TWILIO_WHATSAPP_NUMBER")

claude_client = anthropic.Anthropic(
    api_key=os.getenv("ANTHROPIC_API_KEY")
)

XML = Response(
    content="<Response></Response>",
    media_type="application/xml"
)


# ── SMART COMMAND CLASSIFIER ──────────────────────
def classify_command(msg: str) -> str:
    if not msg.strip():
        return "UNKNOWN"

    msg_clean = msg.strip().lower()

    # PIN entry — never send to Claude
    if len(msg_clean) == 4 and msg_clean.isdigit():
        return msg_clean

    # Balance update — structural, handle instantly
    for prefix in ["bal ", "balance "]:
        if msg_clean.startswith(prefix):
            rest = msg_clean[len(prefix):].strip()
            number = rest.replace(
                ",", ""
            ).replace(".", "")
            if number.isdigit():
                return f"BAL {rest}"

    # Ask Claude to classify everything else
    try:
        response = claude_client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=30,
            messages=[{
                "role": "user",
                "content": f"""You are a command classifier for a WhatsApp finance app called Float.

User message: "{msg}"

Classify into exactly ONE command. Reply with ONLY the command, nothing else.

STATUS — financial overview, runway, how am I doing, days left
BALANCE — see current bank balance or cash amount
VISUAL — charts, graphs, spending breakdown, monthly summary, wrapped style
STRATEGY — plan a purchase, can I afford something, buy decision
SUBSCRIPTIONS — recurring charges, monthly payments, auto debits, subs
OWES_ME — who owes me money, pending receivables, overdue from others
HISTORY — transaction history, what I spent or received, money in and out
PRIORITY — which bills to pay first, upcoming payments ranked by urgency
HELP — what can this app do, list of commands
LOCK — lock or secure account
SWITCH — switch between personal and business account
RECEIVED <name> — someone paid them money, extract the payer name too. Reply: RECEIVED John
ADD_EXPENSE — adding a new bill, expense, invoice, or obligation
UNKNOWN — does not match any command

If RECEIVED, reply: RECEIVED John
Otherwise reply just the single command word."""
            }]
        )

        result = response.content[0].text.strip()

        valid = {
            "STATUS", "BALANCE", "VISUAL",
            "STRATEGY", "SUBSCRIPTIONS",
            "OWES_ME", "HISTORY", "PRIORITY",
            "HELP", "LOCK", "SWITCH",
            "ADD_EXPENSE", "UNKNOWN"
        }

        if result.upper().startswith("RECEIVED"):
            return result.upper()

        if result.upper() in valid:
            return result.upper()

        return "UNKNOWN"

    except Exception as e:
        print(f"Classifier error: {e}")
        m = msg_clean
        if "status" in m or "overview" in m:
            return "STATUS"
        if "balance" in m or "bank" in m:
            return "BALANCE"
        if "sub" in m or "recurring" in m:
            return "SUBSCRIPTIONS"
        if "owe" in m:
            return "OWES_ME"
        if "histor" in m or "spent" in m:
            return "HISTORY"
        if "priorit" in m:
            return "PRIORITY"
        if "visual" in m or "chart" in m:
            return "VISUAL"
        if "afford" in m or "buy" in m:
            return "STRATEGY"
        if "help" in m:
            return "HELP"
        if "lock" in m:
            return "LOCK"
        if "receiv" in m or "paid me" in m:
            return "RECEIVED"
        return "UNKNOWN"


# ── SEND MESSAGE ──────────────────────────────────
def send(phone: str, message: str):
    # 🚀 REAL TWILIO SEND
    try:
        client = Client(
            os.getenv("TWILIO_ACCOUNT_SID"),
            os.getenv("TWILIO_AUTH_TOKEN")
        )

        msg = client.messages.create(
            from_=f"whatsapp:{os.getenv('TWILIO_WHATSAPP_NUMBER')}",
            body=message,
            to=f"whatsapp:{phone}"
        )
        print(f"✅ Sent via Twilio: {msg.sid}")
    except Exception as e:
        print(f"Send error: {e}")


# ── STARTUP ───────────────────────────────────────
@app.on_event("startup")
def startup():
    start_scheduler()
    print("🚀 Float is running!")


@app.get("/")
def root():
    return {"status": "Float is running"}


# ── MAIN WEBHOOK ──────────────────────────────────
@app.post("/webhook/whatsapp")
async def webhook(
    From: str = Form(...),
    Body: str = Form(default=""),
    MediaUrl0: str = Form(default=None),
    MediaContentType0: str = Form(default=None)
):
    phone = From.replace("whatsapp:", "")
    msg = Body.strip() if Body else ""

    print(f"📩 {phone}: {msg}")

    user = state_manager.get_user(phone)

    # ── NEW USER ONBOARDING ───────────────────────
    if not user:
        onboard_state = session_manager\
            .get_onboard_state(phone)

        if not onboard_state:
            session_manager.set_onboard_state(
                phone, "AWAITING_PIN"
            )
            send(
                phone,
                "👋 Welcome to Float!\n\n"
                "Float watches your money and "
                "tells you what to do before "
                "a crisis hits.\n\n"
                "Set a 4-digit PIN to secure "
                "your account:"
            )
            return XML

        if onboard_state == "AWAITING_PIN":
            if len(msg) == 4 and msg.isdigit():
                session_manager.set_onboard_data(
                    phone, "pin", msg
                )
                session_manager.set_onboard_state(
                    phone, "AWAITING_NAME"
                )
                send(
                    phone,
                    "✅ PIN saved!\n\n"
                    "What's your name?"
                )
            else:
                send(
                    phone,
                    "Please enter a 4-digit PIN.\n"
                    "Example: 1234"
                )
            return XML

        if onboard_state == "AWAITING_NAME":
            session_manager.set_onboard_data(
                phone, "name", msg
            )
            session_manager.set_onboard_state(
                phone, "AWAITING_ACCOUNT_TYPE"
            )
            send(
                phone,
                f"Hi {msg}! 👋\n\n"
                "Setting up for:\n"
                "1. Personal use\n"
                "2. A business"
            )
            return XML

        if onboard_state == "AWAITING_ACCOUNT_TYPE":
            if msg.strip() == "1" or \
                    "personal" in msg.lower():
                session_manager.set_onboard_data(
                    phone, "account_type", "personal"
                )
                session_manager.set_onboard_state(
                    phone, "AWAITING_CURRENCY"
                )
                send(
                    phone,
                    "Which currency?\n\n"
                    "1. ₹ Indian Rupees\n"
                    "2. $ US Dollars\n"
                    "3. Other — type the symbol"
                )
            elif msg.strip() == "2" or \
                    "business" in msg.lower():
                session_manager.set_onboard_data(
                    phone, "account_type", "business"
                )
                session_manager.set_onboard_state(
                    phone, "AWAITING_BUSINESS_NAME"
                )
                send(
                    phone,
                    "What's your business name?"
                )
            else:
                send(
                    phone,
                    "Reply 1 for Personal "
                    "or 2 for Business."
                )
            return XML

        if onboard_state == "AWAITING_BUSINESS_NAME":
            session_manager.set_onboard_data(
                phone, "business_name", msg
            )
            session_manager.set_onboard_state(
                phone, "AWAITING_CURRENCY"
            )
            send(
                phone,
                "Which currency?\n\n"
                "1. ₹ Indian Rupees\n"
                "2. $ US Dollars\n"
                "3. Other — type the symbol"
            )
            return XML

        if onboard_state == "AWAITING_CURRENCY":
            if msg.strip() == "1" or \
                    "rupee" in msg.lower() or \
                    "inr" in msg.lower():
                currency = "₹"
            elif msg.strip() == "2" or \
                    "dollar" in msg.lower():
                currency = "$"
            else:
                currency = msg.strip().split()[0] \
                    if msg.strip() else "₹"

            session_manager.set_onboard_data(
                phone, "currency", currency
            )
            session_manager.set_onboard_state(
                phone, "AWAITING_BANK_BALANCE"
            )
            send(
                phone,
                f"Got it — {currency}\n\n"
                "What's your current bank balance?\n"
                "Just type the number.\n"
                "Example: 45000"
            )
            return XML

        if onboard_state == "AWAITING_BANK_BALANCE":
            try:
                amt = float(
                    msg.replace(",", "").replace(
                        " ", ""
                    )
                )
                session_manager.set_onboard_data(
                    phone, "bank_balance", amt
                )
                session_manager.set_onboard_state(
                    phone, "AWAITING_CASH_IN_HAND"
                )
                send(
                    phone,
                    "Any cash in hand?\n"
                    "Type 0 if not."
                )
            except Exception:
                send(
                    phone,
                    "Just type the number.\n"
                    "Example: 45000"
                )
            return XML

        if onboard_state == "AWAITING_CASH_IN_HAND":
            try:
                cash = float(
                    msg.replace(",", "").replace(
                        " ", ""
                    )
                )
                session_manager.set_onboard_data(
                    phone, "cash_in_hand", cash
                )
                session_manager.set_onboard_state(
                    phone, "AWAITING_EXPENSES"
                )
                send(
                    phone,
                    "Add your monthly expenses "
                    "one by one:\n\n"
                    "Just type your expenses naturally.\nExample: rent 15000"
                    "Type DONE when finished."
                )
            except Exception:
                send(
                    phone,
                    "Type a number. Example: 5000 or 0"
                )
            return XML

        if onboard_state == "AWAITING_EXPENSES":

            if msg.upper().strip() == "DONE":
                session_manager.set_onboard_state(
                    phone, "AWAITING_INCOME"
                )
                send(
                    phone,
                    "Any money expected this month?\n\n"
                    "Type naturally.\nExample:\nSalary 50000\n\nType DONE if nothing."
                )
                return XML

            parsed = action_generator.parse_message(msg)

            if parsed.get("amount"):
                session_manager.add_onboard_expense(
                    phone,
                    {
                        "name": parsed.get("counterparty", "Expense"),
                        "amount": parsed["amount"],
                        "due": parsed.get("due_date", "end")
                    }
                )

                send(
                    phone,
                    f"✅ Added: {parsed.get('counterparty')} ₹{parsed['amount']:,.0f}\n\nAdd more or type DONE."
                )
            else:
                send(phone, "Try like: rent 15000")

            return XML

        if onboard_state == "AWAITING_INCOME":

            if msg.upper().strip() == "DONE":
                session_manager.set_onboard_state(
                    phone, "AWAITING_REMINDER_TIME"
                )
                send(phone, "What time should Float check in? (Example: 8pm)")
                return XML

            parsed = action_generator.parse_message(msg)

            if parsed.get("amount"):
                session_manager.add_onboard_income(
                    phone,
                    {
                        "name": parsed.get("counterparty", "Income"),
                        "amount": parsed["amount"],
                        "due": parsed.get("due_date", "end")
                    }
                )

                send(
                    phone,
                    f"✅ Added: {parsed.get('counterparty')} ₹{parsed['amount']:,.0f}\n\nAdd more or type DONE."
                )
            else:
                send(phone, "Try like: salary 50000")

            return XML

        if onboard_state == "AWAITING_REMINDER_TIME":
            session_manager.set_onboard_data(
                phone, "reminder_time", msg
            )
            session_manager.set_onboard_state(
                phone, "AWAITING_EMERGENCY_CONTACT"
            )
            send(
                phone,
                "If Float detects a cash emergency "
                "and can't reach you, alert anyone?\n\n"
                "Reply with their WhatsApp number\n"
                "or type SKIP."
            )
            return XML

        if onboard_state == \
                "AWAITING_EMERGENCY_CONTACT":
            if msg.upper().strip() != "SKIP":
                session_manager.set_onboard_data(
                    phone, "emergency_contact", msg
                )

            # ── COMPLETE ONBOARDING ───────────────
            data = session_manager\
                .get_onboard_data(phone)

            pin = data.get("pin", "0000")
            h = pin_manager.hash_pin(pin)
            state_manager.create_user(phone, h)

            bank = float(
                data.get("bank_balance", 0)
            )
            cash_hand = float(
                data.get("cash_in_hand", 0)
            )
            total = bank + cash_hand
            state_manager.update_balance(
                phone, total
            )

            currency = data.get("currency", "₹")

            state_manager.set_preference(
                phone, "currency", currency
            )
            state_manager.set_preference(
                phone, "name",
                data.get("name", "")
            )
            state_manager.set_preference(
                phone, "reminder_time",
                data.get("reminder_time", "8pm")
            )
            if data.get("emergency_contact"):
                state_manager.set_preference(
                    phone, "emergency_contact",
                    data["emergency_contact"]
                )

            expenses = session_manager\
                .get_onboard_expenses(phone)
            for exp in expenses:
                state_manager.add_obligation(
                    phone, {
                        "counterparty": exp["name"],
                        "amount": exp["amount"],
                        "due_date": "2025-12-31",
                        "type": "PAYABLE",
                        "penalty": 0,
                        "flexibility": 5,
                        "source": "ONBOARDING"
                    }
                )

            incomes = session_manager\
                .get_onboard_income(phone)
            for inc in incomes:
                state_manager.add_obligation(
                    phone, {
                        "counterparty": inc["name"],
                        "amount": inc["amount"],
                        "due_date": "2025-12-31",
                        "type": "RECEIVABLE",
                        "penalty": 0,
                        "flexibility": 10,
                        "source": "ONBOARDING"
                    }
                )

            from datetime import datetime
            session_manager.sessions[phone] = \
                datetime.now()
            session_manager.clear_onboard(phone)

            name = data.get("name", "")
            payables = state_manager\
                .get_obligations(phone, "PAYABLE")
            total_due = sum(
                p["amount"] for p in payables
            )
            receivables = state_manager\
                .get_obligations(phone, "RECEIVABLE")
            total_in = sum(
                r["amount"] for r in receivables
            )

            try:
                state = decision_engine\
                    .compute_full_state(
                    total, payables, receivables
                )
                dtv = state["days_to_zero"]
            except Exception:
                dtv = 999

            send(
                phone,
                f"✅ All set, {name}!\n\n"
                f"Your snapshot:\n"
                f"💰 Cash: {currency}{total:,.0f}\n"
                f"📤 Monthly bills: "
                f"{currency}{total_due:,.0f}\n"
                f"📥 Expected income: "
                f"{currency}{total_in:,.0f}\n"
                f"⏱ Runway: "
                f"{'Safe ✅' if dtv == 999 else str(dtv) + ' days ⚠️'}\n\n"
                f"Reply STATUS any time.\n"
                f"Reply HELP for all commands."
            )
            return XML

    # ── AUTH CHECK ────────────────────────────────
    if not session_manager.is_authenticated(phone):

        if session_manager._is_locked(phone):
            send(
                phone,
                "🚫 Too many wrong attempts.\n"
                "Account locked."
            )
            return XML

        if len(msg) == 4 and msg.isdigit():
            ok = session_manager.authenticate(
                phone, msg, user.pin_hash
            )
            if ok:
                name = state_manager.get_preference(
                    phone, "name"
                ) or ""
                send(
                    phone,
                    f"✅ Verified"
                    f"{', ' + name if name else ''}!"
                    f"\n\nReply STATUS for overview\n"
                    f"or HELP for all commands."
                )
            else:
                rem = 5 - session_manager\
                    .failed_attempts.get(phone, 0)
                send(
                    phone,
                    f"❌ Wrong PIN. "
                    f"{rem} attempts left."
                )
        else:
            send(phone, "🔐 Enter your PIN:")

        return XML

    # ─────────────────────────────────────────
    # 🔥 REMOVE EXPENSE / SUBSCRIPTION (FINAL PLACE)
    # ─────────────────────────────────────────
    if msg.lower().startswith("remove") or msg.lower().startswith("delete"):

        import re

        raw = msg.lower()

        numbers = re.findall(r'\d[\d,]*', raw)
        amount = float(numbers[0].replace(",", "")) if numbers else None

        words = raw.replace("remove", "").replace("delete", "").split()

        ignore = ["subscription", "expense", "bill"]
        name = None

        for w in words:
            if w not in ignore and not any(c.isdigit() for c in w):
                name = w
                break

        obligations = state_manager.get_obligations(phone, "PAYABLE")

        deleted = False

        for ob in obligations:
            ob_name = ob["counterparty"].lower()

            if (name and name in ob_name) or (amount and ob["amount"] == amount):
                state_manager.delete_obligation(phone, ob["counterparty"])
                deleted = True
                break

        if deleted:
            send(phone, "🗑 Removed successfully.")
        else:
            send(phone, "Couldn't find that.")

        return XML

    # ── IMAGE HANDLING ────────────────────────────
    if MediaUrl0 and MediaUrl0.strip() != "" and MediaUrl0 != "string":
        send(phone, "📄 Reading your document...")
        try:
            r = req.get(
                MediaUrl0,
                auth=(
                    os.getenv("TWILIO_ACCOUNT_SID"),
                    os.getenv("TWILIO_AUTH_TOKEN")
                )
            )
            image_bytes = r.content
            img_b64 = base64.b64encode(
                image_bytes
            ).decode()

            parsed = action_generator.parse_message(
                "Extract only: amount, date, "
                "payee name, bank name. "
                "Do not extract account numbers, "
                "IFSC codes or signatures.",
                image_b64=img_b64
            )

            del image_bytes
            del img_b64
            del r
            gc.collect()

            await handle_intent(phone, parsed, msg)

        except Exception as e:
            print("Image error:", e)
            send(
                phone,
                "Couldn't read that image.\n"
                "Try a clearer photo."
            )
        return XML

    # ── CLASSIFY COMMAND ─────────────────────────
    command = classify_command(msg)
    currency = state_manager.get_preference(
        phone, "currency"
    ) or "₹"

    print(f"Command classified: {command}")

    # Balance update
    if command.startswith("BAL "):
        try:
            amt = float(
                command.split()[1].replace(",", "")
            )
            state_manager.update_balance(phone, amt)
            send(
                phone,
                f"✅ Balance updated: "
                f"{currency}{amt:,.2f}\n"
                f"Reply STATUS for overview."
            )
        except Exception:
            send(phone, "Format: bal 45000")
        return XML

    if command == "STATUS":
        await send_status(phone)
        return XML

    if command == "BALANCE":
        balance = state_manager.get_balance(phone)
        send(
            phone,
            f"💰 Your balance\n\n"
            f"🏦 Total: {currency}{balance:,.2f}\n\n"
            f"Reply STATUS for full overview."
        )
        return XML

    if command == "VISUAL":
        await send_visual(phone)
        return XML

    if command == "STRATEGY":
        await handle_purchase_check(phone, msg)
        return XML

    # 🔥 allow adding subscriptions naturally
    if command == "SUBSCRIPTIONS" and not any(c.isdigit() for c in msg):
        await send_subscriptions(phone)
        return XML

    if command == "OWES_ME":
        await send_owes_me(phone)
        return XML

    if command == "HISTORY":
        await send_history(phone)
        return XML

    if command == "PRIORITY":
        await send_priority(phone)
        return XML

    if command.startswith("RECEIVED"):
        import re

        numbers = re.findall(r'\d[\d,]*', msg)

        # 🔥 smarter name extraction
        parts = command.split(" ", 1)
        name = parts[1].strip() if len(parts) > 1 else None

        if not name:
            words = msg.lower().split()
            if "from" in words:
                idx = words.index("from")
                if idx + 1 < len(words):
                    name = words[idx + 1]

        if not name:
            name = "Someone"

        name = name.capitalize()

        if numbers:
            amount = float(numbers[-1].replace(",", ""))

            current_balance = state_manager.get_balance(phone)
            new_balance = current_balance + amount
            state_manager.update_balance(phone, new_balance)

            send(
                phone,
                f"💰 Received ₹{amount:,.0f} from {name}\n\n"
                f"New balance: ₹{new_balance:,.0f}"
            )

        else:
            ok = state_manager.mark_received(phone, name)
            if ok:
                send(phone, f"✅ Marked {name} as paid.")
            else:
                send(phone, f"Couldn't find {name}.")

        return XML

    if command == "LOCK":
        session_manager.lock_session(phone)
        send(phone, "🔒 Account locked.")
        return XML

    if command == "SWITCH":
        send(
            phone,
            "Switch to:\n"
            "1. Personal account\n"
            "2. Business workspace\n\n"
            "Reply 1 or 2."
        )
        return XML

    if command == "HELP":
        name = state_manager.get_preference(
            phone, "name"
        ) or ""
        send(
            phone,
            f"📋 Float commands"
            f"{', ' + name if name else ''}\n\n"
            f"💰 BALANCE — your current balance\n\n"
            f"📊 STATUS — full overview + plan\n\n"
            f"📈 VISUAL — spending breakdown\n\n"
            f"🛒 STRATEGY — can I afford this?\n\n"
            f"🔁 SUBSCRIPTIONS — recurring charges\n\n"
            f"👥 OWES ME — who hasn't paid you\n\n"
            f"✅ RECEIVED <name>\n"
            f"   Mark someone's payment as done\n\n"
            f"📜 HISTORY — money in and out\n\n"
            f"📌 PRIORITY — bills by urgency\n\n"
            f"🔒 LOCK — secure your account\n"
            f"🔄 SWITCH — swap accounts\n\n"
            f"─────────────────────\n"
            f"Just describe what you need "
            f"in plain words — Float gets it 👍"
        )
        return XML

    # Context — waiting for follow-up
    ctx = session_manager.get_context(phone)
    if ctx == "AWAITING_PURCHASE":
        await handle_purchase_check(phone, msg)
        session_manager.clear_context(phone)
        return XML

    # AI fallback
    parsed = action_generator.parse_message(msg)
    await handle_intent(phone, parsed, msg)
    return XML


# ── INTENT HANDLER ────────────────────────────────
async def handle_intent(
    phone: str, parsed: dict, raw: str
):
    currency = state_manager.get_preference(
        phone, "currency"
    ) or "₹"
    intent = parsed.get("intent", "UNKNOWN")

    # 🔥 SMART FALLBACK FOR EXPENSES
    import re

    numbers = re.findall(r'\d[\d,]*', raw)

    if numbers:
        amount = float(numbers[-1].replace(",", ""))

        raw_lower = raw.lower()

        # 💸 EXPENSE DETECTION
        if any(word in raw_lower for word in [
            "emi", "rent", "bill", "subscription",
            "spent", "expense", "paid", "bought"
        ]):
            intent = "ADD_OBLIGATION"
            parsed["amount"] = amount

            # extract name
            words = raw.split()
            name = None
            for i, w in enumerate(words):
                if w.lower() in ["for", "on", "subscription"]:
                    if i + 1 < len(words):
                        name = words[i - 1] if i > 0 else words[i + 1]
                        break

            if not name:
                # prefer known subscription keywords first
                for w in words:
                    if w.lower() in [
                        "netflix", "spotify", "prime", "hotstar",
                        "youtube", "gym", "wifi", "internet"
                    ]:
                        name = w
                        break

                # fallback
                if not name:
                    for w in words:
                        if w.lower() not in ["new", "expense", "paid", "spent", "subscription"]:
                            name = w
                            break

            parsed["counterparty"] = name.capitalize()
            parsed["type"] = "PAYABLE"

        # 💰 INCOME DETECTION
        elif any(word in raw_lower for word in [
            "got", "received", "income", "credited"
        ]):
            intent = "ADD_RECEIVABLE"
            parsed["amount"] = amount

            words = raw.split()
            name = "Someone"

            for i, w in enumerate(words):
                if w.lower() == "from" and i + 1 < len(words):
                    name = words[i + 1]
                    break

            parsed["counterparty"] = name.capitalize()
            parsed["type"] = "RECEIVABLE"
    # 🔥 force flexible expense detection
    if parsed.get("amount") and intent == "UNKNOWN":
        intent = "ADD_OBLIGATION"

    import re

    if "owes me" in raw.lower():
        words = raw.lower().split()

        # extract name (first word)
        name = words[0].capitalize()

        # extract amount
        numbers = re.findall(r'\d+', raw)
        amount = float(numbers[0]) if numbers else None

        if amount:
            state_manager.add_obligation(
                phone,
                {
                    "counterparty": name,
                    "amount": amount,
                    "due_date": "2025-12-31",
                    "type": "RECEIVABLE",
                    "penalty": 0,
                    "flexibility": 8,
                    "source": "WHATSAPP"
                }
            )

            send(
                phone,
                f"✅ Noted — {name} owes you {currency}{amount:,.0f}\n\n"
                f"I'll remind you if it gets delayed."
            )
            return

    if intent == "UPDATE_BALANCE" and \
            parsed.get("balance_update"):
        amt = parsed["balance_update"]
        state_manager.update_balance(phone, amt)
        send(
            phone,
            f"✅ Balance set to "
            f"{currency}{amt:,.2f}"
        )
 

    elif intent in [
        "ADD_OBLIGATION", "ADD_RECEIVABLE"
    ] and parsed.get("amount"):
        # 🔥 classify category
        name_lower = (parsed.get("counterparty") or "").lower()

        essential_keywords = [
            "rent", "emi", "loan", "electricity",
            "water", "insurance", "school", "fees"
        ]

        category = "ESSENTIAL" if any(
            kw in name_lower for kw in essential_keywords
        ) else "DISCRETIONARY"

        added = state_manager.add_obligation(
            phone, {
                "counterparty": parsed.get(
                    "counterparty", "Unknown"
                ),
                "amount": parsed["amount"],
                "due_date": parsed.get(
                    "due_date", "2025-12-31"
                ),
                "type": parsed.get(
                    "type", "PAYABLE"
                ),
                "penalty": parsed.get(
                    "penalty", 0
                ) or 0,
                "flexibility": parsed.get(
                    "flexibility", 5
                ) or 5,
                "category": category,
                "source": "WHATSAPP"
            }
        )
        if added:
            send(
                phone,
                f"✅ Added: "
                f"{parsed.get('counterparty')} "
                f"{currency}{parsed['amount']:,.2f}\n"
                f"Due: {parsed.get('due_date')}\n"
                f"Reply STATUS for updated plan."
            )
        else:
            send(
                phone,
                "⚠️ Duplicate detected.\n"
                "Already in your register."
            )
    
    elif "received" in raw.lower() or "got" in raw.lower():
        import re

        numbers = re.findall(r'\d[\d,]*', raw)
        if numbers:
            amount = float(numbers[-1].replace(",", ""))

            # extract name (very basic)
            words = raw.lower().split()
            name = "Someone"

            for i, w in enumerate(words):
                if w in ["from", "received", "got"]:
                    if i + 1 < len(words):
                        name = words[i + 1].capitalize()
                        break

            current_balance = state_manager.get_balance(phone)
            new_balance = current_balance + amount
            state_manager.update_balance(phone, new_balance)

            state_manager.add_obligation(
                phone,
                {
                    "counterparty": name,
                    "amount": amount,
                    "due_date": "2025-12-31",
                    "type": "RECEIVABLE",
                    "penalty": 0,
                    "flexibility": 10,
                    "source": "MANUAL"
                }
            )

            send(
                phone,
                f"💰 Received {amount:,.0f} from {name}\n\n"
                f"New balance: ₹{new_balance:,.0f}"
            )
        else:
            send(phone, "How much did you receive?")
    elif any(word in raw.lower() for word in ["sent", "paid", "gave"]):

        import re

        numbers = re.findall(r'\d[\d,]*', raw)

        if numbers:
            amount = float(numbers[-1].replace(",", ""))

            words = raw.lower().split()
            name = "Expense"

            for i, w in enumerate(words):
                if w in ["to", "for"]:
                    if i + 1 < len(words):
                        name = words[i + 1].capitalize()
                        break

            # ✅ subtract from balance
            current_balance = state_manager.get_balance(phone)
            new_balance = current_balance - amount

            state_manager.update_balance(phone, new_balance)

            # ✅ add as payable (expense)
            state_manager.add_obligation(
                phone,
                {
                    "counterparty": name,
                    "amount": amount,
                    "due_date": "2025-12-31",
                    "type": "PAYABLE",
                    "penalty": 0,
                    "flexibility": 5,
                    "source": "MANUAL"
                }
            )

            send(
                phone,
                f"💸 Spent {amount:,.0f} on {name}\n\n"
                f"New balance: ₹{new_balance:,.0f}"
            )

        else:
            send(phone, "How much did you spend?")

        return
    
    elif intent == "QUERY_STATUS":
        await send_status(phone)

    else:
        send(
            phone,
            f"I got: "
            f"{parsed.get('raw_text', raw)}\n\n"
            f"Reply HELP to see what I can do."
        )


# ── STATUS ────────────────────────────────────────
async def send_status(phone: str):
    currency = state_manager.get_preference(
        phone, "currency"
    ) or "₹"
    name = state_manager.get_preference(
        phone, "name"
    ) or ""

    try:
        balance = state_manager.get_balance(phone)
    except Exception as e:
        print(f"Balance error: {e}")
        balance = 0.0

    try:
        payables = state_manager.get_obligations(
            phone, "PAYABLE"
        )
    except Exception as e:
        print(f"Payables error: {e}")
        payables = []

    try:
        receivables = state_manager.get_obligations(
            phone, "RECEIVABLE"
        )
    except Exception as e:
        print(f"Receivables error: {e}")
        receivables = []

    if not payables and balance == 0:
        send(
            phone,
            "No data yet!\n\n"
            "Start: bal 45000\n"
            "Then forward an invoice."
        )
        return

    try:
        state = decision_engine.compute_full_state(
            balance, payables, receivables
        )
    except Exception as e:
        print(f"Decision engine error: {e}")
        send(
            phone,
            f"💰 Balance: "
            f"{currency}{balance:,.2f}\n"
            f"📤 Bills: {len(payables)}\n"
            f"📥 Expected: {len(receivables)}\n\n"
            f"Reply PRIORITY for ranked list."
        )
        return

    try:
        plan = action_generator\
            .generate_action_plan(state)
        reschedule = action_generator.generate_reschedule_plan(state)
    except Exception as e:
        print(f"Action plan error: {e}")
        plan = "Reply PRIORITY to see your bills."

    dtv = state.get("days_to_zero", 999)
    alert = state.get("alert_level", "HEALTHY")
    total_pay = state.get("total_payables", 0)
    total_rec = state.get("total_receivables", 0)

    emoji = {
        "CRITICAL": "🚨",
        "WARNING": "⚠️",
        "HEALTHY": "✅"
    }.get(alert, "ℹ️")

    # 🔥 detailed upcoming payments
    upcoming_lines = []
    for p in payables[:5]:
        upcoming_lines.append(
            f"• {p['counterparty']} — {currency}{p['amount']:,.0f} by {p.get('due_date','?')}"
        )

    upcoming_text = "\n".join(upcoming_lines) if upcoming_lines else "None"

    # 🔥 survival days calculation
    monthly_burn = total_pay if total_pay > 0 else 1
    daily_burn = monthly_burn / 30
    days_left = int(balance / daily_burn)

    send(
        phone,
        f"{emoji} Float Status{' — ' + name if name else ''}\n\n"
        f"💰 Balance: {currency}{balance:,.2f}\n"
        f"📤 Bills: {currency}{total_pay:,.2f}\n"
        f"📥 Expected: {currency}{total_rec:,.2f}\n\n"

        f"⏳ You can comfortably spend for: {days_left} days\n\n"

        f"📅 Upcoming payments:\n{upcoming_text}\n\n"

        f"📋 Plan:\n{reschedule['plan']}\n\n"
        f"🧠 Why:\n{reschedule['explanation']}"
    )

# ── VISUAL ────────────────────────────────────────
async def send_visual(phone: str):
    currency = state_manager.get_preference(
        phone, "currency"
    ) or "₹"

    payables = state_manager.get_obligations(
        phone, "PAYABLE"
    )

    if not payables:
        send(
            phone,
            "No expenses logged yet.\n"
            "Add some bills first."
        )
        return

    total = sum(p["amount"] for p in payables)
    grouped = {}
    for p in payables:
        name = p["counterparty"]
        grouped[name] = grouped.get(
            name, 0
        ) + p["amount"]

    sorted_items = sorted(
        grouped.items(),
        key=lambda x: x[1],
        reverse=True
    )

    lines = []
    for name, amount in sorted_items[:6]:
        pct = (amount / total * 100) if total else 0
        bar_len = int(pct / 10)
        bar = "█" * bar_len + "░" * (10 - bar_len)
        lines.append(
            f"{name[:12]:<12} "
            f"{bar} {pct:.0f}%\n"
            f"             "
            f"{currency}{amount:,.0f}"
        )

    try:
        insight_resp = claude_client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=60,
            messages=[{
                "role": "user",
                "content": f"Monthly expenses: "
                f"{grouped}. One short insight, "
                f"plain language, max 20 words."
            }]
        )
        insight = insight_resp.content[0]\
            .text.strip()
    except Exception:
        insight = (
            f"Total outflow: "
            f"{currency}{total:,.0f}"
        )

    send(
        phone,
        f"📊 Spending breakdown\n\n"
        f"{chr(10).join(lines)}\n\n"
        f"─────────────────────\n"
        f"Total: {currency}{total:,.2f}\n\n"
        f"💡 {insight}"
    )


# ── SUBSCRIPTIONS ─────────────────────────────────
async def send_subscriptions(phone: str):
    currency = state_manager.get_preference(
        phone, "currency"
    ) or "₹"

    payables = state_manager.get_obligations(
        phone, "PAYABLE"
    )

    recurring_keywords = [
        "netflix", "spotify", "amazon prime",
        "youtube", "gym", "internet", "wifi",
        "phone", "mobile",
        "subscription", "monthly", "annual",
        "hotstar", "zee", "sony", "swiggy",
        "zomato"
    ]

    from collections import Counter
    name_counts = Counter(
        p["counterparty"] for p in payables
    )

    subs = []
    seen = set()
    for p in payables:
        name_lower = p["counterparty"].lower()
        is_recurring = any(
            kw in name_lower
            for kw in recurring_keywords
        )
        is_dup = name_counts[p["counterparty"]] > 1
        if (is_recurring or "subscription" in name_lower) and \
                p["counterparty"] not in seen:
            subs.append(p)
            seen.add(p["counterparty"])

    if not subs:
        send(
            phone,
            "No recurring charges detected yet.\n\n"
            "As you add more bills Float will "
            "automatically spot your subscriptions."
        )
        return

    total = sum(s["amount"] for s in subs)
    annual = total * 12

    lines = [
        f"• {s['counterparty']}: "
        f"{currency}{s['amount']:,.0f}/mo"
        for s in subs
    ]

    send(
        phone,
        f"🔁 Recurring charges\n\n"
        f"{chr(10).join(lines)}\n\n"
        f"─────────────────────\n"
        f"Monthly: {currency}{total:,.0f}\n"
        f"Annual: {currency}{annual:,.0f}\n\n"
        f"Reply STRATEGY to plan cuts."
    )


# ── OWES ME ───────────────────────────────────────
async def send_owes_me(phone: str):
    currency = state_manager.get_preference(
        phone, "currency"
    ) or "₹"

    receivables = state_manager.get_obligations(
        phone, "RECEIVABLE"
    )

    if not receivables:
        send(
            phone,
            "Nobody owes you money right now.\n\n"
            "To add someone who owes you:\n"
            "Ramesh owes me 5000 by 15th"
        )
        return

    from datetime import datetime
    today = datetime.today().strftime("%Y-%m-%d")

    overdue = [
        r for r in receivables
        if r["due_date"] <= today
    ]
    upcoming = [
        r for r in receivables
        if r["due_date"] > today
    ]

    lines = []
    if overdue:
        lines.append("🔴 Overdue — follow up now:")
        for r in overdue:
            lines.append(
                f"  • {r['counterparty']}: "
                f"{currency}{r['amount']:,.0f}"
            )
    if upcoming:
        lines.append("\n🟡 Coming up:")
        for r in upcoming:
            lines.append(
                f"  • {r['counterparty']}: "
                f"{currency}{r['amount']:,.0f} "
                f"by {r['due_date']}"
            )

    total = sum(r["amount"] for r in receivables)

    send(
        phone,
        f"👥 People who owe you\n\n"
        f"{chr(10).join(lines)}\n\n"
        f"─────────────────────\n"
        f"Total: {currency}{total:,.0f}\n\n"
        f"When paid, text:\n"
        f"received <their name>"
    )


# ── HISTORY ───────────────────────────────────────
async def send_history(phone: str):
    currency = state_manager.get_preference(
        phone, "currency"
    ) or "₹"

    payables = state_manager.get_obligations(
        phone, "PAYABLE"
    )
    receivables = state_manager.get_obligations(
        phone, "RECEIVABLE"
    )

    total_out = sum(
        p["amount"] for p in payables
    )
    total_in = sum(
        r["amount"] for r in receivables
    )
    net = total_in - total_out

    out_lines = [
        f"  • {p['counterparty']}: "
        f"{currency}{p['amount']:,.0f}"
        for p in payables[:5]
    ]
    in_lines = [
        f"  • {r['counterparty']}: "
        f"{currency}{r['amount']:,.0f}"
        for r in receivables[:5]
    ]

    out_text = "\n".join(out_lines) \
        if out_lines else "  None logged"
    in_text = "\n".join(in_lines) \
        if in_lines else "  None logged"

    send(
        phone,
        f"📜 This month\n\n"
        f"📤 Going out:\n{out_text}\n"
        f"Total: {currency}{total_out:,.0f}\n\n"
        f"📥 Coming in:\n{in_text}\n"
        f"Total: {currency}{total_in:,.0f}\n\n"
        f"─────────────────────\n"
        f"Net: {currency}{net:,.0f} "
        f"{'✅' if net >= 0 else '⚠️'}"
    )


# ── PRIORITY ──────────────────────────────────────
async def send_priority(phone: str):
    currency = state_manager.get_preference(
        phone, "currency"
    ) or "₹"

    payables = state_manager.get_obligations(
        phone, "PAYABLE"
    )

    if not payables:
        send(
            phone,
            "No bills logged yet.\n\n"
            "Add one: EXPENSE Rent 15000 1st"
        )
        return

    balance = state_manager.get_balance(phone)
    receivables = state_manager.get_obligations(
        phone, "RECEIVABLE"
    )

    try:
        state = decision_engine.compute_full_state(
            balance, payables, receivables
        )
        scored = state.get(
            "scored_obligations", payables
        )
    except Exception:
        scored = payables

    labels = {
        0: "🔴", 1: "🔴",
        2: "🟡", 3: "🟡",
        4: "🟢", 5: "🟢", 6: "🟢"
    }

    lines = []
    for i, ob in enumerate(scored[:7]):
        emoji = labels.get(i, "🟢")
        lines.append(
            f"{i+1}. {emoji} "
            f"{ob['counterparty']}\n"
            f"   {currency}{ob.get('amount', 0):,.0f}"
        )

    send(
        phone,
        f"📌 Bills — priority order\n\n"
        f"{chr(10).join(lines)}\n\n"
        f"─────────────────────\n"
        f"🔴 Pay immediately\n"
        f"🟡 Pay this week\n"
        f"🟢 Can wait\n\n"
        f"Reply STATUS for full analysis."
    )


# ── PURCHASE STRATEGY ─────────────────────────────
async def handle_purchase_check(phone: str, msg: str):
    currency = state_manager.get_preference(phone, "currency") or "₹"

    import re
    numbers = re.findall(r'\d[\d,]*', msg)

    if not numbers:
        send(phone, "Tell me the amount. Example: Can I buy shoes for 2000?")
        return

    purchase_amt = float(numbers[-1].replace(",", ""))

    balance = state_manager.get_balance(phone)
    payables = state_manager.get_obligations(phone, "PAYABLE")

    total_committed = sum(p["amount"] for p in payables)
    free_cash = balance - total_committed

    # 🔥 calculate days survival
    monthly_burn = total_committed if total_committed > 0 else 1
    daily_burn = monthly_burn / 30
    days_left = int(balance / daily_burn)

    if free_cash >= purchase_amt:
        send(
            phone,
            f"✅ You can afford it\n\n"
            f"Cost: {currency}{purchase_amt:,.0f}\n"
            f"Free cash: {currency}{free_cash:,.0f}\n"
            f"After purchase: {currency}{free_cash - purchase_amt:,.0f}\n\n"
            f"🧠 You’re safe for ~{days_left} days"
        )
    else:
        send(
            phone,
            f"⚠️ Not recommended\n\n"
            f"Cost: {currency}{purchase_amt:,.0f}\n"
            f"Free cash: {currency}{free_cash:,.0f}\n"
            f"Short by: {currency}{purchase_amt - free_cash:,.0f}\n\n"
            f"🧠 You’ll run tight in ~{days_left} days"
        )

# ── RUN ───────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)