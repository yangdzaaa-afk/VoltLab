"""Directory monitoring and optional local history. No access to a live device."""

from voltlab.desktop import dialogs
from voltlab.workflow import monitor


def watch(api, _cmd, request):
    request = request or {}
    mode = request.get("archive", "off")
    if mode not in ("off", "raw", "autopeak"):
        raise ValueError("请选择监测到新文件时的操作")
    profile = monitor.profile(request.get("options", {})) if mode != "off" else {}
    path = dialogs.folder()
    if path is None:
        return None
    api._watch = monitor.Monitor(path, mode, profile)
    return path.name or str(path)


def stop_watching(api, _cmd, _request):
    api._watch = None


def tick(api, _cmd, request):
    watcher = api._watch
    if watcher is None:
        return None
    if watcher.archive != "off" and request and "options" in request:
        watcher.profile = monitor.profile(request["options"])
    arrivals, errors = watcher.poll()
    if not arrivals and not errors:
        return None
    batches = []
    for arrival in arrivals:
        first = len(api._items)
        api._items.extend(arrival.items)
        saved = []
        if watcher.archive != "off":
            saved, issues = monitor.archive(arrival, watcher.archive, watcher.profile)
            errors.extend(issues)
        batches.append(dict(file=arrival.file, first=first, count=len(arrival.items), saved=saved))
    if not request or "options" not in request:
        # Existing clients request just the first curve id of each incoming file.
        return [api._list(), [row["first"] for row in batches], errors]
    return dict(files=api._list(), batches=batches, errors=errors)


COMMANDS = {"watch": watch, "stop": stop_watching, "tick": tick}
