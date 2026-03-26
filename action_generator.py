import anthropic
import os
import json
import re
from security import masker
from dotenv import load_dotenv

load_dotenv()

client = anthropic.Anthropic(
    api_key=os.getenv("ANTHROPIC_API_KEY")
)


class ActionGenerator:

    def generate_action_plan(
        self,
        state: dict,
        context: str = ""
    ) -> str:
        s = state["recommended_scenario"]
        obs = state["scored_obligations"]
        top3 = "\n".join([
            f"- {o['counterparty']}: "
            f"₹{o['amount']:,.2f} "
            f"due {o['due_date']}"
            for o in obs[:3]
        ])

        prompt = f"""
You are a financial advisor for someone 
managing their personal or business finances.
Given this data, give a clear action plan.

Cash: ₹{state['balance']:,.2f}
Bills due: ₹{state['total_payables']:,.2f}
Expected income: ₹{state['total_receivables']:,.2f}
Days until cash runs out: {state['days_to_zero']}
Alert level: {state['alert_level']}
Best scenario closing cash: ₹{s['closing_cash']:,.2f}
Penalties if deferred: ₹{s['penalty_exposure']:,.2f}

Top priority bills:
{top3}

Context: {context}

Give:
1. One sentence situation summary
2. Exactly 3 numbered actions for TODAY
3. One sentence on what happens if no action taken

Max 150 words. No jargon.
No full account numbers.
Use ₹ for currency.
"""
        try:
            resp = client.messages.create(
                model="claude-sonnet-4-20250514",
                max_tokens=400,
                messages=[{
                    "role": "user",
                    "content": prompt
                }]
            )
            return masker.mask_all(
                resp.content[0].text
            )
        except Exception as e:
            print(f"Action plan error: {e}")
            return (
                f"You have ₹{state['balance']:,.2f} "
                f"with ₹{state['total_payables']:,.2f} "
                f"in bills due. "
                f"Reply PRIORITY for ranked list."
            )

    def parse_message(
        self,
        message: str,
        image_b64: str = None
    ) -> dict:
        content = []

        if image_b64:
            content.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": image_b64
                }
            })

        content.append({
            "type": "text",
            "text": f"""
Extract financial data. Return JSON only.
Message: {message}

Return this exact structure:
{{
  "intent": "ADD_OBLIGATION | UPDATE_BALANCE | 
             QUERY_STATUS | ADD_RECEIVABLE | 
             UNKNOWN",
  "counterparty": "name or null",
  "amount": number or null,
  "due_date": "YYYY-MM-DD or null",
  "type": "PAYABLE or RECEIVABLE",
  "penalty": number or null,
  "flexibility": 1-10 or null,
  "balance_update": number or null,
  "raw_text": "what you understood"
}}

Use ₹ for Indian rupees.
Do not extract account numbers or signatures.
"""
        })

        try:
            resp = client.messages.create(
                model="claude-sonnet-4-20250514",
                max_tokens=300,
                messages=[{
                    "role": "user",
                    "content": content
                }]
            )
            raw = resp.content[0].text
            try:
                j = re.search(
                    r'\{.*\}', raw, re.DOTALL
                ).group()
                return json.loads(j)
            except Exception:
                return {
                    "intent": "UNKNOWN",
                    "raw_text": raw
                }
        except Exception as e:
            print(f"Parse error: {e}")
            return {
                "intent": "UNKNOWN",
                "raw_text": message
            }
    
    def generate_reschedule_plan(self, state: dict):
        obligations = state.get("scored_obligations", [])
        balance = state.get("balance", 0)

        remaining = balance
        plan_lines = []
        explanations = []

        for ob in obligations:
            name = ob["counterparty"]
            amount = ob["amount"]

            if remaining >= amount:
                plan_lines.append(f"✅ Pay {name}: ₹{amount:,.0f}")
                explanations.append(f"{name} fits within available balance.")
                remaining -= amount

            elif remaining > 0:
                plan_lines.append(
                    f"🟡 Partial pay {name}: ₹{remaining:,.0f}, delay rest"
                )
                explanations.append(
                    f"{name} exceeds remaining balance, so partial payment suggested."
                )
                remaining = 0

            else:
                plan_lines.append(f"🔴 Delay {name}: ₹{amount:,.0f}")
                explanations.append(
                    f"{name} is deferred due to insufficient funds."
                )

        summary = f"Start: ₹{balance:,.0f} → Left: ₹{remaining:,.0f}"

        return {
            "plan": "\n".join(plan_lines),
            "explanation": "\n".join(explanations),
            "summary": summary
        }
    


action_generator = ActionGenerator()