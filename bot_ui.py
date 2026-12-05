"""Telegram-native text and inline buttons, without HTML widgets or Mini Apps."""
from html import escape

HELP_TEXT = (
    "🧰 Не буди міміка\n\n"
    "Відкривай замки та збирай золото. Перший замок безпечний. "
    "Далі ризик пробудити міміка: 12%, 22%, 35%, 50%, 65%.\n\n"
    "💰 «Забрати й піти» зберігає здобич у сховищі. "
    "Мімік забирає лише золото поточної спроби. "
    "Усі 6 замків — 405 золота, які зберігаються автоматично.\n\n"
    "«Наступна скриня» продовжує гру в тій самій картці. "
    "/play створює окрему картку з новим сховищем. "
    "/start відкриває гру, /help — правила.\n\n"
    "Золото лише ігрове."
)
SHORT_RULES = (
    "Відкривай замки або забирай здобич. Перший замок безпечний; далі ризик зростає. "
    "Мімік забирає лише поточну здобич. Усі 6 замків — автоматична перемога. Повні правила: /help."
)


def button(text, action):
    return {"text": text, "callback_data": "m:" + action}


def render(state):
    active = state["status"] == "playing"
    title = {
        "playing": "🧰 Не буди міміка",
        "lost": "🦷 Мімік прокинувся!",
        "banked": "💰 Здобич урятовано!",
        "cleared": "🏆 Скриню підкорено!",
    }[state["status"]]
    number = state["rounds"] + (1 if active else 0)
    locks = " ".join("🔓" if i < state["step"] else "🔒" for i in range(6))
    label = "У руках" if active or state["status"] == "lost" else "Збережено"
    text = (
        f"<b>{title}</b>\n\n"
        f"Скриня <b>{number}</b> · замки <b>{state['step']}/6</b>\n{locks}\n\n"
        f"💰 {label}: <b>{state['gold']}</b> золота\n"
        f"🏦 Сховище: <b>{state['bank']}</b>\n"
        f"🏅 Рекорд: <b>{state['best']}</b>\n\n"
        f"{escape(state['note'])}"
    )
    if active:
        text += (f"\n\n🎲 Наступний замок: <b>+{state['reward']}</b> золота"
                 f"\nРизик пробудження: <b>{state['risk']}%</b>")
        rows = [[button(f"🔓 Відкрити · +{state['reward']}", f"o:{state['v']}")]]
        if state["gold"]:
            rows.append([button(f"💰 Забрати й піти · {state['gold']}", f"b:{state['v']}")])
    else:
        rows = [[button("🧰 Наступна скриня", f"n:{state['v']}")]]
    rows.append([button("📜 Правила", "h"), button("🔄 Оновити", "s")])
    return dict(text=text, parse_mode="HTML", reply_markup={"inline_keyboard": rows})
