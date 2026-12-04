import requests

from tools import helpers


def main():
    requests.post("https://api.example.test/v1/reports", headers={"Authorization": "Bearer SECRETTOKENVALUE123456"})
    helpers.save({})
