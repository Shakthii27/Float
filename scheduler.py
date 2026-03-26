from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from datetime import datetime
import os
from twilio.rest import Client
from dotenv import load_dotenv

load_dotenv()

DEV_MODE = True

twilio_client = Client(
    os.getenv("TWILIO_ACCOUNT_SID"),
    os.getenv("TWILIO_AUTH_TOKEN")
)
TWILIO_WA = os.getenv("TWILIO_WHATSAPP_NUMBER")

scheduler = BackgroundScheduler()


def _send(phone: str, message: str):
    if DEV_MODE:
        print("\n" + "="*60)
        print(f"📤 SCHEDULED MSG TO: {phone}")
        print(message)
        print("="*60 + "\n")
        return
    try:
        twilio_client.messages.create(
            body=message,
            from_=TWILIO_WA,
            to=f"whatsapp:{phone}"
        )
    except Exception as e:
        print(f"Send error: {e}")


def _parse_reminder_time(time_str: str):
    """
    Convert user's reminder time string to (hour, minute).
    Handles: '6pm', '6:30pm', '18:00', '8am', '9:30am' etc.
    Returns (hour, minute) in 24hr format, defaults to (20, 0).
    """
    import re
    time_str = time_str.strip().lower().replace(" ", "")

    # Match patterns like 6pm / 6:30pm / 18:00 / 8am / 9:30am
    match = re.match(r'^(\d{1,2})(?::(\d{2}))?(am|pm)?$', time_str)
    if not match:
        return 20, 0  # default 8pm

    hour = int(match.group(1))
    minute = int(match.group(2)) if match.group(2) else 0
    period = match.group(3)

    if period == "pm" and hour != 12:
        hour += 12
    elif period == "am" and hour == 12:
        hour = 0

    # Clamp to valid range
    hour = max(0, min(23, hour))
    minute = max(0, min(59, minute))

    return hour, minute


def schedule_user_reminder(phone: str, time_str: str):
    """
    Schedule (or reschedule) a daily reminder for a specific user.
    Called during onboarding and when user changes their reminder time.
    """
    hour, minute = _parse_reminder_time(time_str)

    job_id = f"reminder_{phone}"

    # Remove existing job for this user if any
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)

    scheduler.add_job(
        _send_daily_reminder,
        trigger=CronTrigger(hour=hour, minute=minute),
        args=[phone],
        id=job_id,
        replace_existing=True,
    )

    print(f"✅ Reminder scheduled for {phone} at {hour:02d}:{minute:02d}")


def _send_daily_reminder(phone: str):
    """
    The actual reminder message sent to one user at their chosen time.
    Personalised based on their current financial state.
    """
    from state_manager import state_manager
    from decision_engine import decision_engine
    from security import masker

    try:
        name = state_manager.get_preference(phone, "name") or ""
        currency = state_manager.get_preference(phone, "currency") or "₹"
        greeting = f"Hey {name}!" if name else "Hey!"

        balance = state_manager.get_balance(phone)
        payables = state_manager.get_obligations(phone, "PAYABLE")
        receivables = state_manager.get_obligations(phone, "RECEIVABLE")

        # Check for overdue receivables
        today = datetime.today().strftime("%Y-%m-%d")
        overdue = [r for r in receivables if r["due_date"] <= today]

        # Get alert level
        alert = "HEALTHY"
        days_to_zero = 999
        if payables:
            try:
                state = decision_engine.compute_full_state(
                    balance, payables, receivables
                )
                alert = state["alert_level"]
                days_to_zero = state["days_to_zero"]
            except Exception:
                pass

        # Build a contextual reminder based on their situation
        if alert == "CRITICAL":
            msg = (
                f"🚨 {greeting}\n\n"
                f"Quick check-in — your runway is "
                f"{'only ' + str(days_to_zero) + ' days' if days_to_zero < 999 else 'tight'}.\n\n"
                f"Any transactions today?\n"
                f"Reply with what you spent or received,\n"
                f"or send a photo of any bill/receipt.\n\n"
                f"Reply STATUS for your full picture."
            )
        elif overdue:
            names = ", ".join(r["counterparty"] for r in overdue[:2])
            msg = (
                f"👋 {greeting}\n\n"
                f"Reminder: {names} "
                f"{'owe' if len(overdue) > 1 else 'owes'} you money — due today.\n\n"
                f"Any transactions to log?\n"
                f"Just type what happened or send a receipt."
            )
        else:
            msg = (
                f"👋 {greeting} Daily check-in!\n\n"
                f"Any transactions today?\n\n"
                f"You can:\n"
                f"• Type what you spent or received\n"
                f"• Send a photo of a bill or receipt\n"
                f"• Forward a bank statement\n"
                f"• Send a voice note\n\n"
                f"Reply SKIP if nothing happened today."
            )

        _send(phone, masker.mask_all(msg))

    except Exception as e:
        print(f"Reminder error for {phone}: {e}")
        # Send a simple fallback reminder
        _send(phone, "👋 Daily check-in! Any transactions today?")


def _restore_all_reminders():
    """
    On server restart, reload scheduled reminders for all existing users
    from their saved preferences in the DB.
    """
    from state_manager import state_manager

    try:
        phones = state_manager.get_all_phones()
        count = 0
        for phone in phones:
            reminder_time = state_manager.get_preference(phone, "reminder_time")
            if reminder_time:
                schedule_user_reminder(phone, reminder_time)
                count += 1
        print(f"✅ Restored {count} reminder(s) from DB")
    except Exception as e:
        print(f"Restore reminders error: {e}")


def start_scheduler():
    # Restore all user reminders from DB on startup
    _restore_all_reminders()

    # Keep the existing critical alert check (runs every 6 hours)
    scheduler.add_job(
        _check_critical_alerts,
        "interval",
        hours=6,
        id="critical_alerts",
        replace_existing=True,
    )

    scheduler.start()
    print("✅ Scheduler started")


def _check_critical_alerts():
    """
    Existing logic — unchanged. Sends emergency alerts if cash is critical.
    Runs every 6 hours independently of the daily reminder.
    """
    from state_manager import state_manager
    from decision_engine import decision_engine

    try:
        phones = state_manager.get_all_phones()
    except Exception as e:
        print(f"Alert check error: {e}")
        return

    for phone in phones:
        try:
            balance = state_manager.get_balance(phone)
            payables = state_manager.get_obligations(phone, "PAYABLE")
            receivables = state_manager.get_obligations(phone, "RECEIVABLE")
            currency = state_manager.get_preference(phone, "currency") or "₹"
            name = state_manager.get_preference(phone, "name") or ""

            if not payables:
                continue

            state = decision_engine.compute_full_state(balance, payables, receivables)

            if state["alert_level"] == "CRITICAL":
                dtv = state["days_to_zero"]
                gap = state["liquidity_gap"]
                greeting = f"Hey {name}!" if name else "Hey!"
                _send(
                    phone,
                    f"🚨 Float Alert — {greeting}\n\n"
                    f"Cash runs out in {dtv} days.\n"
                    f"Shortfall: {currency}{gap:,.2f}\n\n"
                    f"Reply STATUS for your action plan."
                )
        except Exception as e:
            print(f"Alert error for {phone}: {e}")