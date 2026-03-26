from datetime import datetime, date
from typing import List, Dict


class DecisionEngine:

    URGENCY_W = 0.40
    PENALTY_W = 0.35
    FLEX_W = 0.25

    def compute_full_state(
        self,
        balance: float,
        payables: List[Dict],
        receivables: List[Dict]
    ) -> Dict:
        total_pay = sum(
            p["amount"] for p in payables
        )
        total_rec = sum(
            r["amount"] for r in receivables
        )
        gap = total_pay - balance
        dtv = self._days_to_zero(
            balance, payables, receivables
        )
        scored = self._score(payables)
        scenarios = self._scenarios(
            balance, scored, receivables
        )
        best = min(
            scenarios,
            key=lambda s: s["risk_score"]
        )
        return {
            "balance": balance,
            "total_payables": total_pay,
            "total_receivables": total_rec,
            "liquidity_gap": gap,
            "days_to_zero": dtv,
            "scored_obligations": scored,
            "scenarios": scenarios,
            "recommended_scenario": best,
            "alert_level": self._alert(dtv, gap)
        }

    def _score(
        self, payables: List[Dict]
    ) -> List[Dict]:
        today = date.today()
        scored = []
        for ob in payables:
            try:
                due = datetime.strptime(
                    ob["due_date"], "%Y-%m-%d"
                ).date()
                days = (due - today).days
            except Exception:
                days = 30

            if days <= 0:
                urgency = 10
            elif days <= 3:
                urgency = 9
            elif days <= 7:
                urgency = 7
            elif days <= 14:
                urgency = 5
            else:
                urgency = 3

            urgency = max(
                urgency, ob.get("urgency", 0)
            )

            p = ob.get("penalty", 0)
            if p == 0:
                pr = 1
            elif p < 100:
                pr = 3
            elif p < 500:
                pr = 6
            else:
                pr = 9

            fi = 10 - ob.get("flexibility", 5)

            score = (
                urgency * self.URGENCY_W
                + pr * self.PENALTY_W
                + fi * self.FLEX_W
            )
            scored.append({
                **ob,
                "urgency_score": urgency,
                "penalty_risk": pr,
                "flex_score": fi,
                "priority_score": round(score, 2),
                "days_until_due": days
            })

        return sorted(
            scored,
            key=lambda x: x["priority_score"],
            reverse=True
        )

    def _days_to_zero(
        self,
        balance: float,
        payables: List[Dict],
        receivables: List[Dict]
    ) -> int:
        today = date.today()
        events = []
        for p in payables:
            try:
                d = datetime.strptime(
                    p["due_date"], "%Y-%m-%d"
                ).date()
                events.append({
                    "date": d,
                    "amount": -p["amount"]
                })
            except Exception:
                pass
        for r in receivables:
            try:
                d = datetime.strptime(
                    r["due_date"], "%Y-%m-%d"
                ).date()
                events.append({
                    "date": d,
                    "amount": r["amount"]
                })
            except Exception:
                pass

        events.sort(key=lambda x: x["date"])
        running = balance
        for e in events:
            running += e["amount"]
            if running <= 0:
                return max(
                    0,
                    (e["date"] - today).days
                )
        return 999

    def _scenarios(
        self,
        balance: float,
        scored: List[Dict],
        receivables: List[Dict]
    ) -> List[Dict]:
        inflows = sum(
            r["amount"] for r in receivables
        )
        return [
            self._run(
                "Pay critical, defer flexible",
                balance, scored, inflows, 4.0
            ),
            self._run(
                "Pay all obligations",
                balance, scored, inflows, 0.0
            ),
            self._run(
                "Defer all non-critical",
                balance, scored, inflows, 7.0
            )
        ]

    def _run(
        self,
        name: str,
        balance: float,
        scored: List[Dict],
        inflows: float,
        threshold: float
    ) -> Dict:
        cash = balance + inflows
        paid, deferred = [], []
        penalties = 0
        for ob in scored:
            if ob["priority_score"] >= threshold:
                if cash >= ob["amount"]:
                    cash -= ob["amount"]
                    paid.append(ob)
                else:
                    deferred.append(ob)
                    penalties += ob.get(
                        "penalty", 0
                    )
            else:
                deferred.append(ob)
                penalties += ob.get("penalty", 0)

        risk = (
            len(deferred) * 10
            + penalties
            + max(0, -cash) * 0.1
        )
        return {
            "name": name,
            "closing_cash": round(cash, 2),
            "paid_count": len(paid),
            "deferred_count": len(deferred),
            "penalty_exposure": round(
                penalties, 2
            ),
            "risk_score": round(risk, 2),
            "paid": paid,
            "deferred": deferred
        }

    def _alert(
        self, dtv: int, gap: float
    ) -> str:
        if dtv <= 7 or gap > 0:
            return "CRITICAL"
        elif dtv <= 14:
            return "WARNING"
        return "HEALTHY"


decision_engine = DecisionEngine()