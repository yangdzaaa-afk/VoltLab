"""Direct USB recording. The device finishes before a run can be marked complete."""

from datetime import datetime
from types import SimpleNamespace

import numpy as np

from voltlab.acquisition import ocpt_run
from voltlab.acquisition.decoders.adc import single
from voltlab.data import TraceName
from voltlab.workflow.sessions import Recorder, describe_items
from voltlab.workflow.streaming import Stream

ARRIVAL = "主机收到时间 / s"


class InstrumentStream(Stream):
    """Own the device on the recording thread. Never wait for the GUI or chart."""

    def __init__(
        self, *, port, confirmed, interval, points, settings, folder=None, driver=None, remote=False
    ):
        if (
            confirmed is not True
            or type(port) is not str
            or not (port.startswith("COM") and port[3:].isascii() and port[3:].isdigit())
        ):
            raise ValueError("请核实仪器空闲、端口正确且电极夹已断开")
        timing = ocpt_run.plan(interval, points)
        self.port = port
        self.interval = interval
        self.driver = driver or ocpt_run.acquire
        self.trace = {}
        self.recorder = None
        self.spec = None
        self.created = datetime.now().astimezone().isoformat(timespec="milliseconds")
        self.title = "OCPT · 空载检查 " + self.created[11:19].replace(":", "-")
        self.matrix = np.empty((points, 5), dtype=float)
        self.count = 0
        self.raw_key = f"原码字节 1–{timing.mode} / LE"
        self.info = {
            "格式": "VoltLab USB",
            "来源": "CHI660E · 电极夹断开",
            "方法": "OCPT",
            "端口": port,
            "连接位置": "实验电脑 USB" if remote else "本机 USB",
            "接收时钟": "按工作站所连电脑的单调时钟，单位为秒，不含网络传送时间",
            "开始时间": self.created,
            "计划点数": points,
            "采样间隔 / s": interval,
            "坐标来源": "按原厂结束时的点号 × 间隔。另存主机收到时间。",
            "电位说明": "空载输入，非样品电位。RHE 换算仅供显示检查。",
        }
        src = SimpleNamespace(
            items=self._items("等待连接"),
            method="OCPT",
            planned=points,
            origin="isolated",
            sample_bytes=timing.mode,
            path=None,
        )
        super().__init__(src, settings, folder=folder)
        self.waiting = "正在连接实验电脑并核对端口" if remote else "正在核对固件和标定"
        self.thread.daemon = False

    def _items(self, state):
        name = TraceName(self.title)
        name.technique = "OCPT"
        name.scan = None
        name.metadata = dict(self.info, 接收状态=state, 有效点数=self.count)
        a = self.matrix[: self.count].T.view()
        a.flags.writeable = False
        name.source = {self.raw_key: a[2], ARRIVAL: a[3], "ADC 校正电压 / V": a[4]}
        return [(name, ("V", a[0], a[1], None))]

    def _ready(self, spec):
        if (
            self.spec is not None
            or spec.method != "OCPT"
            or spec.length != self.total
            or spec.interval != single(self.interval)
            or spec.size != self.source.sample_bytes
        ):
            raise ValueError("仪器采样设置与已选计划不符")
        self.spec = spec
        self.info.update(
            {
                "固件": self.trace["firmware"]["version"],
                "采样模式": spec.mode,
                "ADC 满标度 / V": spec.full_scale,
                "ADC 零点 / V": spec.adc_zero,
                "ADC 增益": spec.adc_gain,
                "累积除数": spec.divider,
                "每点字节数": spec.size,
            }
        )
        self.recorder = Recorder(
            self.path,
            describe_items(self._items("准备采集"), planned=self.total),
            self.initial,
            "instrument",
        )
        with self.lock:
            self.waiting = "初始化通道，等待首点"

    def _sample(self, raw, elapsed):
        i = self.count
        if (
            self.spec is None
            or i >= self.total
            or not 0 <= elapsed < 3600
            or (i and elapsed < self.matrix[i - 1, 3])
        ):
            raise ValueError("采样点号或接收时间异常")
        p = self.spec.sample(raw, i, 0)
        self.matrix[i] = (
            single((i + 1) * self.spec.interval),
            p.value,
            int.from_bytes(raw, "little"),
            elapsed,
            p.adc,
        )
        self.count += 1
        self._save("采集中")
        with self.lock:
            self.waiting = "正在完成退出检查" if self.count == self.total else ""

    def _save(self, description, state=None):
        items = self._items(description)
        self._commit(
            self.recorder,
            [self.count],
            state,
            items=items,
            meta=describe_items(items, planned=self.total),
        )

    def _work(self):
        problem = ""
        try:
            try:
                self.driver(
                    self.port,
                    confirmed=True,
                    interval=self.interval,
                    points=self.total,
                    trace=self.trace,
                    ready=self._ready,
                    received=self._sample,
                    cancel=self.stop.is_set,
                )
            except Exception as exc:
                problem = str(exc) or type(exc).__name__
            closed = self.trace.get("closed") is True
            sent = self.trace.get("exit_sequence") == "sent"
            state = self.trace.get("series", {}).get("state")
            if self.trace.get("exit_sequence") == "pending" or self.trace.get("closed") is False:
                problem = (
                    problem + "。 " if problem else ""
                ) + "退出未确认，请保持断开并现场核实仪器状态"
            done = state == "complete" and self.count == self.total and closed and sent and not problem
            if not done and not problem and state != "cancelled":
                problem = "收数或退出未完成，请核对仪器状态"
            self.info.update(退出序列="已发送" if sent else "未确认", 端口关闭=closed)
            if problem:
                self.info["恢复提示"] = problem
            with self.lock:
                self.message = problem
                self.waiting = ""
            if self.recorder and self.count:
                self._save(
                    "已收齐" if done else "异常中断" if problem else "手动停止",
                    "complete" if done else "stopped",
                )
            else:
                with self.lock:
                    self.accepting = False
                    self.state = "stopped"
        except Exception as exc:
            with self.lock:
                self.accepting = False
                self.state = "error"
                self.error = str(exc) or type(exc).__name__
        finally:
            if self.recorder:
                self.recorder.close()
                if not self.count:
                    # No sample or revision was committed. Only this run's fresh empty file.
                    self.path.unlink(missing_ok=True)
            self.recorder = None
