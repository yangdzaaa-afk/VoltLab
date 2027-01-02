"""Bounded exchanges for the CHI660E 21.02 protocol on verified 22.02 hardware.

No serial port is opened at import. Operations are explicit, synchronous and
exclusive. A byte echo is not a command acknowledgement or an output monitor.
"""

import gc
from contextlib import contextmanager
from time import perf_counter, sleep

import serial
from serial.tools import list_ports

from . import device_gate
from .calibration import check_prefix, converter_fields
from .decoders.adc import single
from .link660 import ADC_PREFIX_QUERY, ADC_RECORD_QUERY, TIMEOUT, _firmware, exchange, require_idle

RATIO_QUERY = bytes((112, 0, 2, 0, 136, 0, 4, 0))
PROFILE_QUERY = bytes((63, 0, 0, 0))


def ratio_value(reply):
    if len(reply) != 4:
        raise ValueError("参考系数长度不符")
    value = single(int.from_bytes(reply, "little")) / (1 << 31)
    if not 0.98 <= value <= 1.02:
        raise ValueError("参考系数超出检查范围，未用默认值代替")
    return value


def _phase_reply(port, step, size, timeout, abort_pending=None):
    """Read one finite reply with the Windows port configuration held fixed.

    The original host checks the queue and yields while integrating.
    Changing pySerial's timeout on Windows also calls SetCommState, including
    when assigned the same value. Keep that out of the packet/response gap.
    Neither a quiet line nor a partial record authorizes a repeat or new echo.
    """
    start = perf_counter()
    data = bytearray()
    step.update(bytes=0, chunks=0)
    while len(data) < size and perf_counter() - start < timeout:
        waiting = port.in_waiting
        if not waiting:
            # 21.02 7C9E40: cancel only while the first byte is still pending.
            # A started reply must drain normally, including timeout diagnostics.
            if not data and abort_pending is not None and abort_pending():
                return None
            sleep(0.002)
            continue
        if not data:
            step["first_ms"] = round(1000 * (perf_counter() - start), 3)
        part = port.read(min(size - len(data), waiting))
        if not part:
            raise IOError("队列有数据但读取为空")
        data.extend(part)
        step.update(bytes=len(data), chunks=step["chunks"] + 1)
    return bytes(data)


class Link:
    def __init__(self, port, trace):
        self.port = port
        self.trace = trace
        self.steps = trace["steps"] = []
        self.aligned = True
        self.calibration = None
        self.window_status = None
        self.stop_reply = b""

    def _exchange(self, step, *, record_echo=False, psa_monitor=False):
        # The native 0x7CA290 allows another 55/AA after waiting 200 ms.
        # Permit a single fresh attempt for internal IMP only, only when no
        # reply to the first 55 was seen and no command has been transmitted.
        series = self.trace.get("series", {})
        if record_echo:
            step["echo"] = []
            if psa_monitor:
                return exchange(self.port, frames=step["echo"], psa_monitor=True)
            return exchange(self.port, frames=step["echo"])
        if not (
            series.get("isolated")
            and series.get("internal")
            and series.get("spec", {}).get("method") == "IMP"
        ):
            return exchange(self.port)
        frames = []
        try:
            exchange(self.port, frames=frames)
        except OSError:
            if len(frames) != 1 or frames[0]["tx"] != "55" or frames[0]["rx"]:
                raise
            step["first_echo"] = frames
            sleep(0.2)
            # exchange checks the queue before writing even the first token.
            exchange(self.port, frames=frames)

    def check_paused_link(self, *, after):
        """A silent single ESC must be bracketed by independent version reads around idle."""
        from . import trailer

        stop = self.trace["stop"]
        receipt = trailer.inspect_sample(self.trace, before_finish=True)
        key = "pause_recheck" if after else "pause_probe"
        if (
            not self.aligned
            or self.stop_reply
            or key in stop
            or ("pause_probe" in stop) != after
            or not trailer.silent_pause(self.trace, receipt)
        ):
            raise IOError("暂停中止的独立核对条件不符")
        probe = stop[key] = {}
        self.aligned = False
        try:
            self._exchange(probe, record_echo=True)
            fw = probe["firmware"] = _firmware(self.port)
            if any(fw[k] != self.trace["firmware"][k] for k in ("version", "revision")):
                raise ValueError("固件不一致")
        except (ValueError, OSError, RuntimeError) as exc:
            raise IOError(f"暂停中止后独立核对失败，未确认退出。{exc}") from exc
        self.aligned = True

    def verify_idle(self, port_name):
        """No measurement, cell enable, restart or parameter download.

        Re-establish a protocol boundary both before and after the fixed
        21.02 idle sequence. This does not measure the external terminals.
        """
        from .checks import galvanostatic

        if self.steps or self.stop_reply or not self.aligned or "firmware" not in self.trace:
            raise ValueError("空闲核验须使用独立的新连接")
        self.trace["idle_verified"] = False
        self.trace["exit_sequence"] = "pending"
        for packet, delay in galvanostatic.finish():
            self.request(packet, wait_ms=delay)
            step = self.steps[-1]
            if (
                not step["complete"]
                or not self.aligned
                or [(e["tx"], e["rx"]) for e in step["echo"]] != [("55", "55"), ("AA", "AA")]
            ):
                raise IOError("没有收到完整空闲交互，未解除保护")
        self.trace["idle_recheck"] = after = {"verifying_idle": True}
        _identify_firmware(self.port, port_name, after)
        if any(after["firmware"][k] != self.trace["firmware"][k] for k in ("version", "revision")):
            raise IOError("退出后固件核对不一致")
        self.trace.update(idle_verified=True, exit_sequence="sent")

    def _deposit_request(self, step, packet):
        # A cyclic collection in the plot thread can suspend every Python
        # thread between 55, AA and the slot body. Defer automatic collections
        # only across these three bounded writes. Restore the caller's policy
        # before ADC integration, cancellation, or any subsequent command.
        active = gc.isenabled()
        start = perf_counter()
        try:
            if active:
                gc.disable()
            self._exchange(step, record_echo=True, psa_monitor=True)
            step["body_started"] = True
            if self.port.write(packet) != len(packet):
                raise IOError("沉积监测请求只写入了部分字节")
        finally:
            if active:
                gc.enable()
            step["send_ms"] = round((perf_counter() - start) * 1000, 3)

    def _resume(self):
        """First handshake after ESC only. Never match against stored sample bytes.

        Bound the native 0x431D90 wait loop to the pattern observed after ESC,
        and allow one new handshake only if no command body has been written.
        """
        p = self.port
        if p.in_waiting or self.stop_reply != b"\x55" + b"\xe0" * 10:
            raise IOError("停止后的通信边界异常")
        self.stop_reply = b""
        info = self.trace["stop"]
        replies = info["replies"] = []
        for attempt in range(2):
            if attempt:
                sleep(0.2)
                if p.in_waiting:
                    raise IOError("退出回显未结束")
            for request in (b"\x55", b"\xaa"):
                if p.write(request) != 1:
                    raise IOError("退出回显请求未完整写入")
                replies.append("")
                start = perf_counter()
                for _ in range(32):
                    token = p.read(1)
                    replies[-1] += token.hex()
                    if not token or perf_counter() - start > TIMEOUT:
                        token = b""
                        break
                    if token == request:
                        if request == b"\xaa":
                            if p.in_waiting:
                                raise IOError("退出回显后仍有数据")
                            return
                        break
                    if token not in (b"\x55", b"\xe0"):
                        raise IOError("退出回显有意外字节")
                else:
                    raise IOError("退出回显过长")
                if token != request:
                    break
        raise TimeoutError("退出回显超时")

    def request(
        self,
        packet,
        *,
        size=0,
        wait_ms=0,
        timeout=TIMEOUT,
        stream=False,
        table=None,
        tafel_turn=None,
        abort_pending=None,
    ):
        """Perform one internally selected transaction. Never infer a missing echo."""
        if not self.aligned:
            raise IOError("通信边界未确认，已停止")
        p = self.port
        slot = int.from_bytes(packet[:2], "little")
        if slot == 50 or (table is not None and slot != 23):
            from .requests import RDE_ZERO_HEADER as UPLOAD
            from .requests import RDE_ZERO_WORDS as IDLE

            series = self.trace.get("series", {})
            sample = series.get("load") == "sample"
            if sample:
                limits = self.trace.get("envelope", {})
                reading = self.trace.get("connection_check", {}).get("potential_V")
                if (
                    series.get("external") is not True
                    or self.trace.get("sample_profile", {}).get("rde_disconnected") is not True
                    or type(reading) not in (float, int)
                    or not limits.get("minPotentialV", 1) <= reading <= limits.get("maxPotentialV", -1)
                ):
                    raise ValueError("HMV 的 RDE 接线或实测启动电位未通过样品核对")
            if series.get("external") is True and (
                series.get("internal") is not False
                or series.get("rde_disconnected") is not True
                or not isinstance(series.get("startup_check"), dict)
                or series.get("startup_check") != self.trace.get("connection_check")
                or not sample
                and abs(series["startup_check"].get("potential_V", 1)) > 0.05
            ):
                raise ValueError("外接 HMV 需要确认 RDE 空置和启动电位")
            if (
                packet != UPLOAD
                or type(table) is not bytes
                or table != IDLE
                or size != 1
                or stream
                or self.trace.get("series", {}).get("spec", {}).get("method") != "HMV"
                or self.trace.get("connection_check", {}).get("passed") is not True
            ):
                raise ValueError("HMV 只允许连接检查后的零转速表")
        self.aligned = False
        step = {"slot": slot, "complete": False}
        self.steps.append(step)
        start = perf_counter()
        current_monitor = (
            slot == 7
            and packet == bytes.fromhex("0700020000000f27")
            and size == 4
            and self.trace.get("series", {}).get("external") is True
            and (
                self.trace["series"].get("spec", {}).get("method") == "PSA"
                or (
                    "quiet" in self.trace
                    and self.trace["series"].get("spec", {}).get("method")
                    in (
                        "i-t",
                        "CV",
                        "LSV",
                        "SCV",
                        "TAFEL",
                        "ACV",
                        "SHACV",
                        "FTACV",
                        "IPAD",
                        "IMP",
                        "IMPE",
                        "IMPT",
                        "SSF",
                        "HMV",
                        "CA",
                        "CC",
                        "STEP",
                        "DPV",
                        "SWV",
                        "DNPV",
                        "NPV",
                        "DPA",
                        "DDPA",
                        "TPA",
                    )
                )
            )
        )
        series = self.trace.get("series", {})
        if slot == 7 and size == 4 and series.get("state") == "turning" and "vertex" in self.trace:
            from .checks.common import VERTEX_CURRENT

            current_monitor = (
                packet == VERTEX_CURRENT
                and series.get("load") == "sample"
                and series.get("external") is True
                and series.get("spec", {}).get("method") == "TAFEL"
            )
        impedance = series.get("external") is True and series.get("spec", {}).get("method") in (
            "IMP",
            "IMPE",
            "IMPT",
        )
        checking_idle = self.trace.get("idle_verified") is False
        if (
            checking_idle
            or series.get("load") == "sample"
            and (impedance or series.get("input_only") or series.get("external"))
        ):
            step["request_hex"] = packet.hex()
        # Preserve the failing exchange after a passive sweep. A full
        # sample count alone cannot establish that the exit packet was sent.
        after_passive = "stop" in self.trace and (
            series.get("internal") is False
            and series.get("external_route", {}).get("slot") == 2
            or series.get("load") == "sample"
            and series.get("input_only") is True
            and series.get("spec", {}).get("method") == "OCPT"
            and series["spec"].get("mode") in (0, 1)
            and self.trace["stop"].get("sent") == 0
            or series.get("load") == "sample"
            and series.get("external") is True
            and not impedance
        )
        psa_monitor = (
            current_monitor
            and series.get("load") == "sample"
            and series.get("state") == "depositing"
            and series.get("spec", {}).get("method") == "PSA"
        )
        phase_input = impedance and (
            series["spec"]["method"] == "IMP"
            or isinstance(series["spec"].get("phase"), dict)
            and series["spec"]["phase"].get("hz") == series["spec"].get("frequency")
            and series["spec"]["phase"].get("hz") is not None
        )
        if abort_pending is not None and not (
            slot == 53
            and size == 50
            and not stream
            and not wait_ms
            and series.get("load") == "sample"
            and phase_input
        ):
            raise ValueError("只允许在普通阻抗相位窗等待首字节时中止")
        if (
            impedance
            and series.get("load") == "sample"
            and series.get("state") == "receiving"
            and slot == 7
            and size == 4
        ):
            from .checks.impedance_bias import measure_request

            current_monitor = packet in (measure_request(50), measure_request(60))
        finite_reply = current_monitor or (slot == 53 and size == 50)
        try:
            # Re-arm the Windows port before each normal command. Finite
            # replies keep the existing DCB throughout, including the handshake.
            if not finite_reply or p.timeout != TIMEOUT:
                p.timeout = TIMEOUT
            if tafel_turn is not None:
                # Regenerate the voltage pair from the selected physical path.
                # No implicit conversion between a diagnostic and a sample.
                from .checks import linear_adc, linear_steps
                from .trailer import tafel_boundary, tafel_segment

                sample_turn = type(tafel_turn) is linear_adc.Parameters
                if sample_turn:
                    plan = linear_adc.encode(tafel_turn)
                    valid = (
                        series.get("load") == "sample"
                        and series.get("external") is True
                        and series.get("spec", {}).get("method") == "TAFEL"
                        and series.get("conversions") == plan.timing.count // 2
                    )
                    count = plan.timing.count
                elif isinstance(tafel_turn, linear_steps.Scan):
                    plan = tafel_turn
                    valid = series.get("internal") is False and plan == linear_steps.resolve(
                        plan.settings(), external=True
                    )
                    count = plan.count
                else:
                    raise IOError("Tafel 转折参数类型不符")

                def check_turn(echo):
                    if sample_turn:
                        return tafel_segment(self.trace, plan, live=True, check_echo=echo)
                    return tafel_boundary(self.trace.get("stop", {}), check_echo=echo)

                if (
                    not valid
                    or not plan.turnaround
                    or (packet, wait_ms) != plan.turnaround[0]
                    or size
                    or stream
                    or table is not None
                    or series.get("request_hex") != plan.request.hex()
                    or series.get("received") != count // 2
                    or series.get("state") != "turning"
                    or not check_turn(False)
                ):
                    raise IOError("Tafel 转折条件与首段接收状态不符")
                self._resume()
                if not check_turn(True):
                    raise IOError("Tafel 段间退出回显异常，未重新设定电位")
            elif self.stop_reply and len(self.steps) >= 2 and self.steps[-2].get("phase_interrupted"):
                from .trailer import check_phase_stop

                if (
                    not phase_input
                    or series.get("load") != "sample"
                    or self.steps[-2]["slot"] != 53
                    or self.steps[-2]["bytes"] != 0
                    or packet != bytes((11, 0, 1, 0, 0, 128))
                    or wait_ms != 2
                    or size
                    or stream
                ):
                    raise IOError("中止积分后必须先将交流幅值归零")
                self._resume()
                check_phase_stop(self.trace["stop"])
            elif self.stop_reply:
                # The 21.02 ECN voltage path leaves its input selector
                # before slot 1. Never permit this as a generic post-ESC command.
                spec = series.get("spec", {})
                voltage_noise = (
                    series.get("load") == "sample"
                    and series.get("input_only") is True
                    and series.get("launched") is True
                    and spec.get("method") == "ECN"
                    and spec.get("channel") in ("U", "IU")
                )
                if voltage_noise and (
                    packet != bytes((47, 0, 0, 0))
                    or size
                    or stream
                    or wait_ms != (3 if spec["channel"] == "IU" else 0)
                ):
                    raise IOError("ECN 电压输入退出顺序不符")
                if (
                    not voltage_noise
                    and packet != bytes((1, 0, 0, 0))
                    and not (
                        packet == bytes((11, 0, 1, 0, 0, 128))
                        and self.trace.get("series", {}).get("spec", {}).get("method") in ("ACV", "SHACV")
                    )
                ):
                    raise IOError("需先发送退出请求")
                self._resume()
            elif psa_monitor:
                self._deposit_request(step, packet)
            else:
                ft_exit = (
                    slot == 1
                    and "stop" in self.trace
                    and series.get("spec", {}).get("method") == "FTACV"
                    and series.get("internal") is False
                )
                self._exchange(
                    step,
                    record_echo=checking_idle or current_monitor or impedance or ft_exit or after_passive,
                )
            if impedance:
                step["body_started"] = True
            if (
                table is not None
                and slot == 23
                and (
                    len(packet) != 10
                    or size != 1
                    or len(table) != 2 * int.from_bytes(packet[4:6], "little")
                )
            ):
                raise ValueError("交流波形表长度异常")
            if after_passive or checking_idle:
                step["body_started"] = True
            if not psa_monitor and p.write(packet) != len(packet):
                raise IOError("请求只写入了部分字节")
            if table is not None:
                # At 115200 baud a full 61,440-word table takes at least
                # 10.67 seconds. Never retry a short or unacknowledged write.
                previous = p.write_timeout
                try:
                    p.write_timeout = 1.0 if len(table) <= 2200 else 0.8 + 1.4 * len(table) / 11520
                    if p.write(table) != len(table):
                        raise IOError("交流波形表只写入了部分字节")
                finally:
                    p.write_timeout = previous
                step["table_bytes"] = len(table)
            if size:
                if not finite_reply and p.timeout != timeout:
                    p.timeout = timeout
                if current_monitor and wait_ms:
                    sleep(wait_ms / 1000)
                # A finite acquisition window is the only time between
                # transactions when a slow preview can start without competing
                # with the 55/AA exchange. A pilot is not a full window.
                notify = self.window_status if impedance and slot in (53, 99, 100) and size > 8 else None
                began = perf_counter()
                try:
                    if notify:
                        notify(True)
                    data = (
                        _phase_reply(p, step, size, timeout, abort_pending)
                        if finite_reply
                        else p.read(size)
                    )
                finally:
                    if notify:
                        notify(False)
                if data is None and abort_pending is not None:
                    if not self.stop_reply or p.in_waiting:
                        raise IOError("未确认阻抗积分中止边界")
                    step.update(phase_interrupted=True, complete=True)
                    self.aligned = True
                    return None
                step["bytes"] = len(data)
                if (
                    current_monitor
                    or series.get("state") == "lsv_center"
                    or (
                        series.get("load") == "sample"
                        and series.get("spec", {}).get("method") in ("ACV", "SHACV", "FTACV", "HMV")
                    )
                ):
                    step["reply_hex"] = data.hex()
                if len(data) != size or perf_counter() - began > timeout:
                    if impedance and slot in (53, 99, 100):
                        # The external impedance decoder cannot publish an
                        # incomplete accumulation as a point, but the wire prefix
                        # is useful on an interrupted run. Keep it diagnostic-only.
                        step["partial_hex"] = data.hex()
                    raise TimeoutError(f"读数超时，收到 {len(data)} / {size} 字节")
            else:
                data = b""
            if wait_ms and not current_monitor:
                sleep(wait_ms / 1000)
            if not stream and (queued := p.in_waiting):
                if current_monitor or impedance or after_passive:
                    step["extra_bytes"] = queued
                    step["extra_prefix_hex"] = p.read(min(queued, 32)).hex()
                    if impedance and slot in (53, 99, 100):
                        step["partial_hex"] = data.hex()
                raise IOError("发现额外数据，无法确定下一条记录的起点")
            self.aligned = True
            step["complete"] = True
            return data
        except (RuntimeError, OSError) as exc:
            raise IOError(f"第 {len(self.steps)} 步通信失败（{slot}），{exc}") from exc
        finally:
            step["ms"] = round(1000 * (perf_counter() - start), 3)
            if (impedance or after_passive or psa_monitor) and not step["complete"]:
                # Keep a bounded trace even when the failure preceded the
                # command body. Never use this evidence to resume a handshake.
                series["failed_transaction"] = dict(
                    step=len(self.steps),
                    slot=slot,
                    echo=step.get("echo", []),
                    body_started=step.get("body_started", False),
                    ms=step["ms"],
                    previous_slot=self.steps[-2]["slot"] if len(self.steps) > 1 else None,
                )
                if "extra_bytes" in step:
                    series["failed_transaction"].update(
                        extra_bytes=step["extra_bytes"], extra_prefix_hex=step.get("extra_prefix_hex", "")
                    )

    def read_calibration(self):
        self.calibration = None
        ratio = ratio_value(self.request(RATIO_QUERY, size=4))
        prefix = self.request(ADC_PREFIX_QUERY, size=4)
        check_prefix(prefix)
        data = self.request(ADC_RECORD_QUERY, size=72)
        self.calibration = converter_fields(prefix, data)
        return ratio, self.calibration["rows"]

    def profile(self):
        code = self.request(PROFILE_QUERY, size=1)[0]
        if code not in (0, 1, 2, 3):
            raise ValueError(f"未识别设备配置码 {code}，已取消测量")
        return code


@contextmanager
def isolated(port_name, *, confirmed, trace, recover=False):
    """Restrict the first hardware path to a single matching lab setup."""
    if (
        confirmed is not True
        or not isinstance(port_name, str)
        or not (port_name.startswith("COM") and port_name[3:].isascii() and port_name[3:].isdigit())
    ):
        raise ValueError("需确认电极夹已脱离电解池且仪器空闲，再选择串口")
    with _local_link(port_name, trace=trace, recover=recover) as link:
        yield link


def _identify_firmware(port, port_name, trace):
    """Record only the opening exchange on failure, never the raw firmware block."""
    frames = []
    stage = "handshake"
    try:
        exchange(port, frames=frames)
        stage = "firmware"
        fw = _firmware(port)
        trace["firmware"] = fw
        if (fw["version"], fw["revision"]) != ("22.02", "2022-10-11"):
            raise ValueError("固件版本或日期与已核查工作站不一致")
        if trace.get("verifying_idle"):
            trace["opening_echo"] = frames
    except (OSError, ValueError, RuntimeError) as exc:
        trace["connection_failure"] = dict(stage=stage, echo=frames)
        label = "握手失败" if stage == "handshake" else "固件核对失败"
        message = f"{port_name} 已打开，{label}，本次未启动测量。{exc}"
        if isinstance(exc, ValueError):
            raise ValueError(message) from exc
        if isinstance(exc, TimeoutError):
            raise TimeoutError(message) from exc
        if isinstance(exc, OSError):
            raise OSError(message) from exc
        raise RuntimeError(message) from exc


@contextmanager
def _local_link(port_name, *, trace, recover=False, expected_usb_serial=None):
    """Common leased transport; callers establish their own load conditions."""
    if (
        not isinstance(port_name, str)
        or not port_name.startswith("COM")
        or not port_name[3:].isascii()
        or not port_name[3:].isdigit()
    ):
        raise ValueError("请核对本机串口")
    def identify():
        devices = [p for p in list_ports.comports() if (p.vid, p.pid) == (0x10C4, 0xEA60)]
        match = [p for p in devices if p.device == port_name]
        if len(match) != 1:
            raise ValueError("未找到唯一匹配的 CP210x 端口")
        if expected_usb_serial is not None:
            # Port numbers may be reassigned. Refuse unplugged, replaced,
            # duplicated or unidentifiable USB bridges before opening.
            identified = [
                p for p in devices if getattr(p, "serial_number", None) == expected_usb_serial
            ]
            if len(identified) != 1 or identified[0].device != port_name:
                raise ValueError("样品配置中的 USB 序列号与本机设备不一致")
    identify()
    require_idle()
    port = serial.Serial(port=None, baudrate=115200, timeout=TIMEOUT, write_timeout=TIMEOUT)
    port.dtr = port.rts = False
    port.port = port_name
    with device_gate.hold(port_name, trace, recover=recover):
        opening = False
        try:
            if expected_usb_serial is not None:
                identify()  # recheck under the device lease before opening
            opening = True
            with port:
                opening = False
                trace["opened"] = True
                sleep(0.030)
                _identify_firmware(port, port_name, trace)
                yield Link(port, trace)
                if type(recover) is device_gate.Reconnect:
                    try:
                        identify()
                        require_idle()
                    except (OSError, ValueError, RuntimeError):
                        trace.update(idle_verified=False, exit_sequence="pending")
                        raise
        except OSError as exc:
            # A bridge can remain in Device Manager after its USB handle is gone.
            # Never call a later handshake, stream or shutdown error an open failure.
            if not opening:
                raise
            trace.update(
                opened=False, open_failure=str(exc), connection_failure=dict(stage="open", echo=[])
            )
            raise IOError(
                f"{port_name} 打开失败，本次未发送工作站指令。请检查 USB 连接及端口占用。原始错误 {exc}"
            ) from exc
        finally:
            trace["closed"] = not port.is_open
    if not trace["closed"]:
        raise IOError("串口未正常关闭")
