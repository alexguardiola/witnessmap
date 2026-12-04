"""Every 15 minutes: is the notes API answering? If not, tell the owner."""
import urllib.request

from tools.notify import send


def main():
    try:
        with urllib.request.urlopen("http://notes-api:8000/health", timeout=5) as response:
            ok = response.status == 200
    except OSError:
        ok = False
    if not ok:
        send("notes-api is not answering")


if __name__ == "__main__":
    main()
