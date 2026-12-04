"""Sends one Telegram message to the owner. The token and chat id come from the environment."""
import json
import os
import sys
import urllib.request


def send(text):
    token, chat = os.environ["TELEGRAM_TOKEN"], os.environ["TELEGRAM_CHAT"]
    body = json.dumps({"chat_id": chat, "text": text}).encode()
    request = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body,
                                     headers={"Content-Type": "application/json"})
    urllib.request.urlopen(request, timeout=10)


if __name__ == "__main__":
    send(" ".join(sys.argv[1:]))
