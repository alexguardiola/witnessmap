import json


def save(data):
    with open("/tmp/report.json", "w") as fh:
        json.dump(data, fh)
