"""Offline help, design summaries and independent calculations."""

from voltlab.analysis.equations import evaluate
from voltlab.desktop import guide


def catalog(_api, _cmd, _request):
    return guide.catalog()


def summary(_api, _cmd, request):
    return guide.setting(request)


def estimate(_api, _cmd, request):
    return evaluate(request["rule"], request["values"])


COMMANDS = {"guide": catalog, "guideSetting": summary, "estimate": estimate}
