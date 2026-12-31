"""One-shot SSH transport to a preconfigured Windows lab station.

Only a local profile can select a destination. No credentials, remote paths,
commands or SSH options are taken from a UI request or a recording.
"""

import hashlib
import ipaddress
import json
import os
import re
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from voltlab import __version__

from . import dummy, noise_input, remote_stream, we1_check, we1_stream
from .calibration import checked_record
from .checks import converters, offsets, sensitivity
from .ocpt_run import plan
from .spot import reading

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _address(value):
    if type(value) is not str:
        raise ValueError
    address = ipaddress.IPv4Address(value)
    if address.is_multicast or address.is_loopback or address.is_unspecified or address.is_reserved:
        raise ValueError
    return str(address)


def _file(value):
    p = Path(value)
    if not p.is_absolute() or not p.is_file() or any(c in str(p) for c in '\n\r"%'):
        raise ValueError
    return p.resolve(strict=True)


def configured():
    config = os.environ.get("VOLTLAB_STATION")
    if not config:
        return None
    try:
        profile = json.loads(_file(config).read_text(encoding="utf-8-sig"))
        if profile.pop("profile") != "voltlab-usb-v1":
            raise ValueError
        return Station(**profile)
    except (AttributeError, KeyError, ValueError, TypeError, OSError, RecursionError):
        raise ValueError("实验电脑配置不完整，请检查专用启动入口和采集程序的版本") from None


def _ssh_issue(result):
    """Classify the transport failure without exposing stderr, host, user or key paths."""
    if result.returncode == 255:
        err = (result.stderr or b"").lower()
        for marker, why in (
            (b"host key verification failed", "实验电脑身份核验失败。请先核实目标电脑和主机密钥"),
            (b"remote host identification has changed", "实验电脑身份已变化。请先核实目标电脑和主机密钥"),
            (b"permission denied", "实验电脑拒绝了 SSH 身份验证，请核对专用入口和登录授权"),
            (
                b"connection timed out",
                "实验电脑 SSH 连接超时。请检查实验电脑是否在线、校园网连接和 SSH 服务",
            ),
            (b"connection refused", "实验电脑拒绝连接。请检查 SSH 服务和端口设置"),
            (b"bind ", "本机无法使用已配置的网络地址，请核对当前有线网卡"),
            (b"network is unreachable", "当前网络无法访问实验电脑，请检查校园网连接"),
            (b"no route to host", "当前网络无法访问实验电脑，请检查校园网连接"),
        ):
            if marker in err:
                return why
    return "实验电脑连接或校验未通过，请检查网络、SSH 服务及采集程序"


def _run(command, *, data=b"", cwd=None, timeout=20):
    try:
        return subprocess.run(
            command,
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            cwd=cwd,
            creationflags=HIDDEN,
        )
    except subprocess.TimeoutExpired:
        raise TimeoutError("等待实验电脑响应超时，请检查网络和 SSH 服务") from None
    except OSError:
        raise IOError("无法启动 Windows OpenSSH 客户端") from None


@dataclass(frozen=True, repr=False)
class Station:
    host: str
    client: str
    user: str
    port: str
    identity: str
    known_hosts: str
    helper: str
    sha256: str

    def __post_init__(self):
        if (
            _address(self.host) == _address(self.client)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,30}", self.user)
            or not re.fullmatch(r"COM[1-9][0-9]{0,2}", self.port)
            or not re.fullmatch(r"[A-Fa-f0-9]{64}", self.sha256)
        ):
            raise ValueError("实验电脑配置无效")
        _file(self.identity)
        pin = _file(self.known_hosts)
        if not pin.read_text(encoding="utf-8").strip().startswith(self.host + " ssh-ed25519 "):
            raise ValueError("未登记对应的实验电脑主机密钥")
        if _file(self.helper).name != f"VoltLab-LinkCheck-{__version__}.exe":
            raise ValueError("采集程序与桌面版本不匹配")

    def _options(self, sftp=False):
        tools = Path(os.environ["SystemRoot"]) / "System32" / "OpenSSH"
        args = [str(tools / ("sftp.exe" if sftp else "ssh.exe")), "-F", "none"]
        if sftp:
            args.extend(["-q", "-b", "-"])
        else:
            args.append("-T")
        args.extend(["-i", str(_file(self.identity))])
        for option in (
            f"BindAddress={self.client}",
            "ForwardAgent=no",
            "ForwardX11=no",
            "BatchMode=yes",
            "NumberOfPasswordPrompts=0",
            "IdentitiesOnly=yes",
            "IdentityAgent=none",
            "PreferredAuthentications=publickey",
            "PasswordAuthentication=no",
            "ClearAllForwardings=yes",
            "StrictHostKeyChecking=yes",
            "VerifyHostKeyDNS=no",
            "UpdateHostKeys=no",
            "HostKeyAlgorithms=ssh-ed25519",
            f'UserKnownHostsFile="{_file(self.known_hosts).as_posix()}"',
            "ServerAliveInterval=5",
            "ServerAliveCountMax=2",
            "ConnectTimeout=6",
        ):
            args.extend(["-o", option])
        args.append(self.user + "@" + self.host)
        return args

    def _ps(self, body):
        command = (
            'powershell.exe -NoLogo -NoProfile -NonInteractive -Command "'
            "$ErrorActionPreference='Stop'; " + body + '"'
        )
        r = _run(self._options() + [command])
        result = r.stdout.strip()
        if r.returncode or result != b"OK":
            if result == b"BUSY":
                raise IOError("实验电脑正在运行辰华软件，请先结束该程序")
            if result == b"PORT":
                raise IOError("实验电脑未找到可用的 CP210x 端口，请检查 USB 连接")
            if result == b"CAPTURE":
                raise IOError("实验电脑已有 VoltLab 采集进程，请等它退出后重新检测")
            raise IOError(_ssh_issue(r))

    @property
    def _temp(self):
        return f"C:/Users/{self.user}/AppData/Local/Temp/"

    def _probe(self):
        return (
            "if(Get-Process -Name 'chi660*' -ErrorAction SilentlyContinue){'BUSY';exit 1}; "
            "if(Get-Process -Name 'VoltLab-*' -ErrorAction SilentlyContinue){'CAPTURE';exit 1}; "
            "$d=@(Get-CimInstance Win32_PnPEntity -Filter 'PNPClass=''Ports'' AND Present=TRUE' | "
            f"Where-Object {{$_.Name -like '*({self.port})*'}});"
            "if($d.Count -ne 1 -or $d[0].Name -notmatch 'CP210' -or "
            "$d[0].PNPDeviceID.Split('\\')[1] -ne 'VID_10C4&PID_EA60' -or "
            "$d[0].ConfigManagerErrorCode -ne 0 -or $d[0].Status -ne 'OK' -or "
            "$d[0].Service -ne 'silabser'){'PORT';exit 1}; "
        )

    def check(self):
        self._ps(self._probe() + "'OK'")

    @contextmanager
    def _worker(self, port, confirmed, *, we1=False):
        if confirmed is not True or port != self.port:
            raise ValueError("请核实实验电脑端口、仪器空闲及当前接线")
        exe = _file(self.helper)
        with exe.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest().upper() != self.sha256.upper():
                raise ValueError("实验电脑采集程序的本地校验值不符")
        remote = self._temp + "VoltLab-" + uuid4().hex + ".exe"
        var = f"$f='{remote}'; "
        check = (
            "if((Get-Item -LiteralPath $f).Attributes -band [IO.FileAttributes]::ReparsePoint "
            f"-or (Get-FileHash -LiteralPath $f).Hash -ne '{self.sha256}'){{exit 1}}; "
        )
        self._ps(
            var + f"if([IO.Path]::GetTempPath().Replace('\\','/') -ne '{self._temp}' "
            "-or (Test-Path -LiteralPath $f)){exit 1}; " + self._probe() + "'OK'"
        )
        failure = None
        try:
            command = f'put "{exe.name}" "/{remote}"\nbye\n'.encode("ascii")
            sent = _run(self._options(sftp=True), data=command, cwd=exe.parent, timeout=40)
            if sent.returncode:
                raise IOError("未能发送实验电脑采集程序")
            self._ps(var + check + self._probe() + "'OK'")
            wiring = "--we1-connected" if we1 else "--isolated"
            yield self._options() + [remote, "--port", self.port, "--baud", "115200", wiring]
        except BaseException as exc:
            failure = exc
            raise
        finally:
            try:
                self._ps(
                    var
                    + "if(Test-Path -LiteralPath $f){"
                    + check
                    + "Remove-Item -LiteralPath $f -Force}; if(Test-Path -LiteralPath $f){exit 1}; 'OK'"
                )
            except OSError as exc:
                failed = f"{failure}。" if failure else ""
                raise IOError(
                    failed + "未确认清理实验电脑临时文件，请检查 %TEMP%\\" + remote.split("/")[-1]
                ) from exc

    def inspect_calibration(self, port, *, confirmed):
        """Bound the two reads to one verified helper, closing USB after each."""
        with self._worker(port, confirmed) as command:

            def read(phase):
                flag = {"firmware": "--firmware", "adc": "--adc"}[phase]
                result = _run(command + [flag])
                if result.returncode:
                    raise IOError("实验电脑读取标定失败，请检查端口和仪器状态")
                try:
                    return json.loads(result.stdout)
                except (ValueError, TypeError, RecursionError):
                    raise ValueError("实验电脑的标定记录不完整") from None

            return converters.inspect(port, confirmed=confirmed, read=read)

    def check_offsets(self, port, *, confirmed, trace, low_pair=False):
        """Recompute each calibrated voltage and limit decision locally."""
        if type(low_pair) is not bool:
            raise ValueError("灵敏度检查选项无效")
        with self._worker(port, confirmed) as command:
            trace["exit_sequence"] = "pending"
            result = _run(command + ["--sensitivity" if low_pair else "--offsets"])
            try:
                reply = json.loads(result.stdout)
                if type(reply) is not dict or reply["port"] != port or reply["version"] != __version__:
                    raise ValueError
                trace["closed"] = reply.get("closed") is True
                if reply.get("exit_sequence") == "sent" and trace["closed"]:
                    trace["exit_sequence"] = "sent"
                if result.returncode != 0 or reply.get("ok") is not True:
                    raise IOError(str(reply.get("error") or "实验电脑零偏检查中断")[:300])
                fw = reply["firmware"]
                if (
                    trace["exit_sequence"] != "sent"
                    or fw["version"] != "22.02"
                    or fw["revision"] != "2022-10-11"
                    or reply["offset_firmware"] != dict(version=fw["version"], revision=fw["revision"])
                ):
                    raise ValueError
                info = reply["offsets"]
                rows = info["readings"]
                local = offsets.summarize([s["raw"] for s in rows], info["coefficient"])
                if (
                    info != local
                    or type(info["profile"]) is not int
                    or type(info["passed"]) is not bool
                    or any(
                        type(s["passed"]) is not bool
                        or type(s["offset_V"]) not in (float, int)
                        or (s["range"] is not None and type(s["range"]) is not int)
                        for s in rows
                    )
                ):
                    raise ValueError
                if low_pair:
                    if reply.get("baud") != 115200:
                        raise ValueError
                    record = checked_record(reply["converters"])
                    first = reply["sensitivity"]
                    numbers = [s["raw"] for s in first["samples"]]
                    verified = sensitivity.summarize(numbers, record, local)
                    if json.dumps(first, sort_keys=True) != json.dumps(verified, sort_keys=True):
                        raise ValueError
                    steps = reply["steps"]
                    sensitivity.verify_steps(steps, len(numbers))
                    trace.update(sensitivity=verified, converters=record, steps=steps)
                elif "sensitivity" in reply:
                    raise ValueError
                trace.update(firmware=reply["offset_firmware"], offsets=local)
                return local
            except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
                name = "灵敏度" if low_pair else "零偏"
                raise ValueError(f"实验电脑{name}记录校验失败") from None

    def spot(self, port, *, confirmed, trace):
        with self._worker(port, confirmed) as command:
            result = _run(command + ["--ocp"])
            try:
                reply = json.loads(result.stdout)
                if not isinstance(reply, dict):
                    raise ValueError
                if reply.get("exit_sequence") == "pending":
                    trace["exit_sequence"] = "pending"
                if result.returncode != 0 or reply.get("ok") is not True:
                    raise IOError(str(reply.get("error") or "实验电脑读取失败")[:300])
                info = reply["spot"]
                if (
                    reply["port"] != port
                    or reply["version"] != __version__
                    or reply["firmware"]["version"] != "22.02"
                    or reply["firmware"]["revision"] != "2022-10-11"
                    or reply["closed"] is not True
                    or reply["exit_sequence"] != "sent"
                    or info["isolated"] is not True
                    or type(info["raw"]) is not int
                ):
                    raise ValueError
                checked = reading(
                    info["raw"].to_bytes(4, "little"),
                    dict(
                        channel=1,
                        span=10.0,
                        zero=info["zero"],
                        gain=info["gain"],
                    ),
                )
                if any(checked[k] != info[k] for k in checked):
                    raise ValueError
            except (OverflowError, TypeError, KeyError, ValueError):
                raise ValueError("实验电脑单次读数校验失败") from None
            trace.update(reply)
            return checked

    def acquire_we1(self, port, *, confirmed, config, trace, on_ready, received, cancel):
        config = we1_check.selection(**config)
        if "profile" in config:
            raise ValueError("请在工作站所在电脑通过本机 USB 运行该计划")
        if confirmed is not True or port != self.port:
            raise ValueError("请确认实验电脑端口、仪器空闲且只接 WE1 模拟电解池")
        if not cancel():
            with self._worker(port, confirmed, we1=True) as command:
                if not cancel():
                    args = command + ["--stream", "--we1", config["method"]]
                    if config["reverse"]:
                        args.append("--reverse")
                    if config["cp_segments"] != 2:
                        args.extend(["--cp-segments", str(config["cp_segments"])])
                    if config["rde_disconnected"]:
                        args.append("--rde-disconnected")
                    with subprocess.Popen(
                        args,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        creationflags=HIDDEN,
                    ) as process:
                        we1_stream.receive(
                            process,
                            port,
                            config,
                            trace=trace,
                            on_ready=on_ready,
                            received=received,
                            cancel=cancel,
                        )
                    return
        trace.update(opened=False, closed=True, operator_stop=True)

    def acquire(
        self,
        port,
        *,
        confirmed,
        interval,
        points,
        trace,
        ready,
        received,
        cancel,
        internal=None,
        noise_current=False,
    ):
        if noise_input.resolve(noise_current, internal, interval, points):
            selection = ["--ecn-current"]
        elif internal is None:
            plan(interval, points)
            selection = ["--ocpt"]
        else:
            trial = dummy.resolve(internal, interval, points)
            # The remote helper only carries width/direction and legacy timing.
            # Never compress an asymmetric or nonzero-start plan into those flags.
            if "start_mv" in internal and trial.method in (
                *dummy.STEPS,
                "STEP",
                *dummy.alternating.WAVE_COUNTS,
            ):
                raise ValueError("可调阶跃和交流程序仅支持实验电脑本机 USB")
            if trial.method in ("IPAD", "SSF") and trial.variable:
                raise ValueError("可调 IPAD 和 SSF 程序仅支持实验电脑本机 USB")
            if isinstance(trial, dummy.linear_steps.Scan):
                raise ValueError("可调 SCV 和 Tafel 程序仅支持实验电脑本机 USB")
            if isinstance(trial, (dummy.pulse_scan.Scan, dummy.amperometric.Sequence)):
                raise ValueError("可调脉冲程序仅支持实验电脑本机 USB")
            selection = ["--internal", trial.method]
            if isinstance(trial, dummy.frequency.Sweep):
                selection.extend(["--band", str(trial.low), str(trial.high), str(trial.density)])
            elif isinstance(trial, dummy.spectral.Check):
                selection.extend(["--frequency", str(trial.frequency)])
                if trial.method == "IMPE":
                    selection.extend(
                        ["--step-mv", str(trial.step_mv), "--direction", "up" if trial.up else "down"]
                    )
            elif isinstance(trial, dummy.hmv_resistor.Program):
                selection.extend(["--rde-disconnected", "--direction", "up" if trial.up else "down"])
            elif isinstance(trial, dummy.ft_resistor.Program):
                selection.extend(
                    [
                        "--ft",
                        str(trial.frequency),
                        str(trial.native.points),
                        str(trial.segments),
                        str(trial.width if trial.up else -trial.width),
                    ]
                )
            elif isinstance(trial, dummy.sweep_step.Program):
                selection.extend(["--ssf", str(trial.sample_ms), str(trial.increment)])
                for pair in trial.pairs:
                    selection.extend(map(str, pair))
            elif isinstance(trial, dummy.integrated.Program):
                selection.extend(["--ipad", str(trial.count)])
                for mv, ms in zip(trial.levels, trial.durations, strict=True):
                    selection.extend([str(mv), str(ms)])
            elif isinstance(trial, dummy.multistep.Program):
                selection.extend(["--steps", str(trial.sample_ms), str(trial.cycles)])
                for mv, count in zip(trial.levels, trial.samples, strict=True):
                    selection.extend([str(mv), str(count * trial.sample_ms)])
            elif trial.method == "i-t":
                selection.extend(["--millivolts", str(trial.mv)])
            else:
                selection.extend(
                    [
                        "--width",
                        str(trial.width),
                        "--direction",
                        "up" if trial.up else "down",
                    ]
                )
                if trial.method in dummy.amperometric.MEASURED:
                    selection.extend(["--phase-ms", str(trial.hold_ms)])
                elif trial.method in dummy.alternating.WAVE_COUNTS:
                    selection.extend(["--frequency", str(trial.frequency)])
                elif trial.method in dummy.pulses.PERIODS:
                    selection.extend(["--period-ms", str(trial.period_ms)])
                elif trial.method in dummy.STEPS:
                    selection.extend(["--hold-ms", str(trial.hold_ms), "--segments", str(trial.segments)])
                else:
                    selection.extend(["--rate", str(trial.rate)])
        if cancel():
            trace.update(closed=True, series=dict(state="cancelled"))
            return
        with self._worker(port, confirmed) as command:
            if cancel():
                trace.update(closed=True, series=dict(state="cancelled"))
                return
            args = (
                command
                + selection
                + [
                    "--stream",
                    "--points",
                    str(points),
                    "--interval",
                    repr(interval) if internal and trial.method == "FTACV" else f"{interval:g}",
                ]
            )
            with subprocess.Popen(
                args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=HIDDEN,
            ) as process:
                remote_stream.receive(
                    process,
                    port,
                    interval=interval,
                    points=points,
                    trace=trace,
                    ready=ready,
                    received=received,
                    cancel=cancel,
                    internal=internal,
                    **(dict(noise_current=True) if noise_current else {}),
                )
