"""Explicit application-wide retention setting and scoped close/discard offer."""

from uuid import uuid4

from voltlab.workflow import sessions
from voltlab.workflow.storage import retention


def profile(_api, cmd, p):
    if cmd == "recordRetention":
        return retention.profile(sessions.home())
    if not isinstance(p, dict) or set(p) != {"autoKeep"} or type(p["autoKeep"]) is not bool:
        raise ValueError("请选择开启或关闭自动保留")
    return retention.set_profile(sessions.home(), p["autoKeep"])


def _plan(api):
    with api._lifecycle:
        run = api._session
        active = api._device_action or (run is not None and run.thread.is_alive())
        if getattr(run, "temporary_id", None) and not run.thread.is_alive():
            api._temporary_outcomes[run.temporary_id] = (
                run.state in ("complete", "stopped") and not run.error
            )
        owned = dict(api._temporary_runs)
        outcomes = dict(api._temporary_outcomes)
    protected = api._host.protected_records(api) if api._host else set()
    candidates = {}
    if not active:
        for key, path in owned.items():
            if outcomes.get(key) is True and path.absolute() not in protected:
                identity = retention.candidate(path, sessions.home(), key)
                if identity is not None:
                    # Full data must reopen normally too; corrupt records with
                    # apparently terminal metadata remain available to recover.
                    try:
                        sessions.load(path, single_input=True)
                        sessions.timeline(path)
                    except Exception:
                        continue
                    if retention.candidate(path, sessions.home(), key) == identity:
                        candidates[key] = (path, identity)
    return active, owned, candidates


def overview(api, _cmd, _p):
    active, owned, candidates = _plan(api)
    nonce = uuid4().hex
    api._temporary_offer = (nonce, candidates)
    return dict(
        active=active,
        records=[dict(id=key, file=path.name) for key, (path, _) in candidates.items()],
        retained=sum(path.exists() for key, path in owned.items() if key not in candidates),
        nonce=nonce,
    )


def close_discard(api, _cmd, p):
    offered, api._temporary_offer = api._temporary_offer, None
    if (
        not isinstance(p, dict)
        or set(p) != {"nonce", "confirmed"}
        or p["confirmed"] is not True
        or not offered
        or p["nonce"] != offered[0]
        or not offered[1]
    ):
        raise ValueError("请重新确认要放弃的临时记录")
    if api._host is None:
        raise ValueError("请从拥有该记录的桌面窗口操作")
    active, _, candidates = _plan(api)
    if active:
        raise ValueError("请先结束当前采集，已接收的数据保留")
    if candidates != offered[1]:
        raise ValueError("临时记录已变更，请重新查看并确认")
    return api._host.close_discard(api, candidates)


COMMANDS = {
    "recordRetention": profile,
    "setRecordRetention": profile,
    "temporaryRecords": overview,
    "closeDiscardTemporary": close_discard,
}
