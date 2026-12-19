
import os
import json
import urllib.request
from urllib.parse import urlencode

TOKEN = os.getenv("BOT_TOKEN")

AVIA_LINK = (
    "https://tp.media/r?campaign_id=100&marker=825746"
    "&p=4114&sub_id=boburaviakassa&trs=620738"
    "&u=https%3A%2F%2Faviasales.com"
)

def send_message(chat_id, text, keyboard=None):
    data = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML"
    }
    if keyboard:
        data["reply_markup"] = json.dumps(keyboard)

    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    request = urllib.request.Request(
        url,
        data=urlencode(data).encode(),
        method="POST"
    )
    urllib.request.urlopen(request)

def main():
    offset = 0
    while True:
        url = f"https://api.telegram.org/bot{TOKEN}/getUpdates?offset={offset}&timeout=30"
        with urllib.request.urlopen(url, timeout=40) as response:
            updates = json.loads(response.read())

        for update in updates.get("result", []):
            offset = update["update_id"] + 1
            message = update.get("message", {})
            chat = message.get("chat", {})
            if not chat:
                continue

            if message.get("text", "").startswith("/start"):
                keyboard = {
                    "inline_keyboard": [
                        [{"text": "✈️ Chipta qidirish", "url": AVIA_LINK}],
                        [{"text": "📞 Admin bilan bog‘lanish",
                          "url": "https://t.me/boburaviakassa"}]
                    ]
                }
                send_message(
                    chat["id"],
                    "✈️ <b>BoburAviakassa</b>\n\n"
                    "Xush kelibsiz!\n"
                    "Aviachiptalarni qidiring va qulay takliflarni toping.",
                    keyboard
                )

if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN sozlanmagan")
    main()
