"""A project should open in its own window without replacing active experiments."""

import json
import time
from unittest.mock import patch

from voltlab.desktop import dialogs
from voltlab.workflow import confirmed_conditions as conditions


def wait_for(test, step):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if test():
            return
        time.sleep(0.06)
    raise TimeoutError(f"项目窗口没有完成{step}")


def check_project(host, path, ui, controls, peaks, loaded):
    first = ui._window
    evaluate, until, click = controls(first)
    click("#project")
    evaluate("document.dispatchEvent(new KeyboardEvent('keydown',{key:'F1',bubbles:true}));true")
    until("$('helpWindow').open && $('helpArticle').dataset.topic==='projects'", "项目菜单帮助")
    click("#helpClose")
    click("#wave")
    click("#enqueue")
    until("queue.length===1", "实验加入序列")
    evaluate("pick('eis');true")
    click("#enqueue")
    until("queue.length===2", "阻抗加入序列")
    click("#queue td button")
    evaluate("$('field_v').value='3.5e-';true")
    click("#curve")
    until(loaded + " && $('mode').value==='autopeak' && axes?.markBoxes?.length===1", "回到带标注的 CV")
    evaluate("""
        api('receiveTest','imp').then(([rows])=>drawFiles(rows,[0,1,2],[],true))
        true
    """)
    until(loaded + " && files.length===4 && files[3][1]==='Z'", "合成阻抗加入项目")
    evaluate("selectFiles([0]);mode('raw');commitRecipe([{op:'reverse'}]);true")
    until(loaded + " && activeSteps().length===1", "单条曲线处理")
    evaluate("selectFiles([0,1,2]);mode('autopeak');switchView('curve');true")
    until(loaded + " && axes?.metrics?.length===6 && axes?.markBoxes?.length===1", "恢复叠加图")
    wait_for(lambda: ui._dirty, "更改提醒")
    snapshot = evaluate("JSON.stringify(projectState.snapshot())")
    with (
        patch.object(dialogs, "select_destination", return_value=path),
        patch.object(dialogs, "open_file", return_value=path),
    ):
        evaluate("document.dispatchEvent(new KeyboardEvent('keydown',{ctrlKey:true,key:'s'}));true")
        until("$('status').textContent.includes('项目已保存')", "Ctrl+S 保存")
        wait_for(lambda: path.exists() and not ui._dirty, "项目写入")
        # Deliberately change only the global test preference before opening
        # an older saved project. The older draft must win within its window.
        previous_conditions = conditions.read()
        alternative = conditions.confirm(
            dict(basis="raw", ref=dict(kind="total", offset="0.12"), area="1.25")
        )
        click("#project")
        click("#projectOpen")
        wait_for(lambda: len(host.listing(ui)) == 2, "打开独立窗口")
    other = next(a for a in host._windows.values() if a is not ui)
    second = other._window
    read, wait, press = controls(second)
    wait(loaded + " && files.length===4 && checked().join()==='0,1,2'", "混合项目载入")
    wait("axes?.metrics?.length===6 && axes?.markBoxes?.length===1", "项目恢复寻峰和标注")
    if read("JSON.stringify(axes.metrics)") != peaks:
        raise RuntimeError("项目重开后六个峰的数值不一致")
    expected = json.loads(snapshot)
    actual = json.loads(read("JSON.stringify(projectState.snapshot())"))
    if actual != expected:
        raise RuntimeError(
            "窗口恢复后有变化的设置 " + str([key for key in expected if expected[key] != actual.get(key)])
        )
    assert conditions.read() == alternative  # opening is not confirmation
    if previous_conditions:
        conditions.confirm({k: previous_conditions[k] for k in ("basis", "ref", "area")})
    press("#project")
    wait("$('projectList').querySelectorAll('button').length===2", "两个窗口的列表")
    press("#projectList button:enabled")
    press("#wave")
    wait("queue.length===2 && edit===0 && $('field_v').value==='3.5e-'", "未完成的草稿")
    read("selectFiles([3]);mode('bode');switchView('curve');true")
    wait(loaded + " && $('mode').value==='bode'", "阻抗 Bode 视图")
    read("selectFiles([0]);true")
    wait(loaded + " && activeSteps()[0]?.op==='reverse' && !$('undoStep').disabled", "取回单条处理记录")
    press("#undoStep")
    wait(loaded + " && !activeSteps().length && !$('redoStep').disabled", "撤销已保存的处理")
    read("""
        selectFiles([1])
        mode('manual')
        $('manualData').value=JSON.stringify([{
            trace:0,segment:1,shape:'gaussian',lines:[[0.1,0,0.47,0]],order:1
        }])
        switchView('curve')
        true
    """)
    wait(loaded + " && $('manualData').value", "添加手动基线")
    read("importFiles(false,null,'imp');true")
    wait(loaded + " && files.length===5 && !$('manualData').value", "新增通道不继承基线")
    read("selectFiles([1]);true")
    wait(loaded + " && JSON.parse($('manualData').value||'[]').length===1", "重新选择保留手动基线")
    press("#clear")
    wait("files.length===0", "清空第二份")
    if evaluate("JSON.stringify(projectState.snapshot())") != snapshot or ui._dirty:
        raise RuntimeError("第二个窗口修改了第一个项目")
    second.destroy()
    wait_for(lambda: len(host.listing(ui)) == 1, "关闭一个窗口")
    until(loaded + " && files.length===4 && axes?.metrics?.length===6", "原窗口仍可用")
