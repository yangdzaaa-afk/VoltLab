"""Offline help, design summaries and independent calculations."""

from voltlab.analysis.equations import evaluate
from voltlab.desktop import guide
from voltlab.workflow import ui_language


def catalog(_api, _cmd, _request):
    return guide.catalog()


def summary(_api, _cmd, request):
    return guide.setting(request)


def estimate(_api, _cmd, request):
    return evaluate(request["rule"], request["values"])


def language(_api, cmd, request):
    return ui_language.read() if cmd == "readUiLanguage" else ui_language.confirm(request)


COMMANDS = {
    "guide": catalog,
    "guideSetting": summary,
    "estimate": estimate,
    "readUiLanguage": language,
    "setUiLanguage": language,
}
