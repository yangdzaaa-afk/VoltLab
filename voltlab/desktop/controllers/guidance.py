"""Offline help, design summaries and independent calculations."""

from voltlab.analysis.equations import evaluate
from voltlab.desktop import guide
from voltlab.workflow import ui_language


def catalog(_api, _cmd, request):
    if request is None or request == {}:
        return guide.catalog()
    if (
        not isinstance(request, dict)
        or set(request) != {"language"}
        or request["language"] not in ui_language.MODES
    ):
        raise ValueError("请选择支持的帮助语言 / Choose a supported help language")
    return guide.catalog(request["language"])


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
