"""Host-side links to the ZCU216 (MathWorks R2021a image + CNX SD card files) over 1GbE, without MATLAB.

    IIO      registers and AXI4-Stream DMA of the HDL Coder IP core through iiod (TCP 30431), with libiio 0.21:
             the libiio.dll and iio.py that MATLAB's own support package ships (the same library MATLAB's fpga
             object uses), or a libiio found on the system.
    Rftool   the RF data converter: rftool's text protocol (TCP 8082 data, then 8081 commands; one line per reply).
    SSH      OpenSSH ssh/scp with the key that /mnt/init.d/S30cnx_sshkey.sh installs for root at every boot.

rftool serves one client at a time: close MATLAB's soc.RFDataConverter (release) before Rftool connects, and
Rftool.close() (sends "disconnect") before MATLAB connects again. Nothing here connects to 8081/8082 unless asked.
"""
import glob
import os
import socket
import subprocess
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MATLAB_SPKG = os.environ.get("MATLAB_SPKG", r"C:\ProgramData\MATLAB\SupportPackages\R2021a")   # MATLAB support package root
SSH_KEY = os.path.join(os.path.expanduser("~"), ".ssh", "zcu216_cnx_ecdsa")
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "HostKeyAlgorithms=+ssh-rsa", "-o", "IdentitiesOnly=yes",
            "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=5"]
# The board's dropbear makes new host keys at every boot (root file system in RAM), so host keys are not checked:
# use this on the lab network only. It starts with an RSA host key only, and dropbear 2019.78 signs it with ssh-rsa
# (SHA-1), which OpenSSH 8.8 and newer refuse unless allowed: without +ssh-rsa, "no matching host key type found".
# /dev/null, not os.devnull ("nul"): Windows OpenSSH takes both, but Git for Windows' ssh (first on PATH in Git
# Bash) writes "nul" as a real file in the current folder.


# ----------------------------------------------------------------------------------------------------------- IIO
def load_iio():
    """Import libiio's Python binding: system one if present, else MATLAB's libiio 0.21 (dll + iio.py)."""
    try:
        import iio  # noqa: F401
        return sys.modules["iio"]
    except (ImportError, OSError):
        pass
    dll_dirs = glob.glob(os.path.join(MATLAB_SPKG, "3P.instrset", "libiio*.instrset", "win64", "MS64"))
    if not dll_dirs:
        raise RuntimeError("no libiio: install pylibiio, or MATLAB R2021a's SoC support package")
    d = dll_dirs[0]
    os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(d)
    vendor = os.path.join(HERE, "vendor_libiio", "libiio-0.21")
    if not os.path.isfile(os.path.join(vendor, "iio.py")):
        import tarfile
        os.makedirs(os.path.dirname(vendor), exist_ok=True)
        with tarfile.open(os.path.join(d, "libiio-py37-amd64.tar.gz")) as t:
            t.extract("libiio-0.21/iio.py", os.path.dirname(vendor))
    sys.path.insert(0, vendor)
    import iio
    return iio


class FpgaIIO:
    """AXI4 registers and AXI4-Stream DMA of the MathWorks IP core (mwipcore IIO devices).

    Device names are found by their names in the board's IIO context (e.g. mwipcore0:mmwr0 / mmrd0 / mm2s0 / s2mm0);
    pass them to override. Register addresses are offsets in the IP core (reg_offset_base = 0), as the fpga object's
    "IOInterfaceMapping" values; describe() lists what the board offers, to confirm on first contact.
    """

    def __init__(self, ip, timeout_ms=10000, names=None, reg_offset_base=0):
        self.iio = load_iio()
        self.ip = ip
        self.ctx = self.iio.NetworkContext(ip)
        self.ctx.set_timeout(timeout_ms)
        self.reg_offset_base = reg_offset_base
        devs = {d.name or d.id: d for d in self.ctx.devices}
        self.devs = devs
        names = dict(names or {})

        def find(key, must=True):
            if key in names:
                return devs[names[key]]
            hits = [d for n, d in devs.items() if key in (n or "")]
            if not hits and must:
                raise RuntimeError(f"no IIO device with '{key}' in its name; devices: {sorted(devs)}")
            return hits[0] if hits else None

        self.reg_wr = find("mmwr")
        self.reg_rd = find("mmrd", must=False) or self.reg_wr
        self.mm2s = find("mm2s")
        self.s2mm = find("s2mm")
        for dev in (self.mm2s, self.s2mm):
            for ch in dev.channels:
                if ch.scan_element:
                    ch.enabled = True

    def describe(self):
        lines = [f"IIO context {self.ip}: {self.ctx.name} {self.ctx.description}"]
        for n, d in self.devs.items():
            chans = ", ".join(f"{c.id}{'(out)' if c.output else ''}{'[scan]' if c.scan_element else ''}" for c in d.channels)
            lines.append(f"  {n}: channels {chans or '-'}; attrs {sorted(d.attrs)}; debug {sorted(d.debug_attrs)}")
        return "\n".join(lines)

    def write_reg(self, offset, value):
        self.reg_wr.reg_write(self.reg_offset_base + offset, int(value) & 0xFFFFFFFF)

    def read_reg(self, offset):
        return self.reg_rd.reg_read(self.reg_offset_base + offset)

    def write_stream(self, words, frame_len):
        """Send 64-bit words to MM2S, frame_len words per DMA transfer (as writePort "MM2S_Data" per frame).
        Returns the buffer: keep it until the PL has taken all data (its Wr_Idle), then drop it."""
        words = np.ascontiguousarray(words, dtype="<u8")
        assert words.size % frame_len == 0, "length must be whole frames"
        buf = self.iio.Buffer(self.mm2s, frame_len)
        for i in range(words.size // frame_len):
            buf.write(bytearray(words[i * frame_len:(i + 1) * frame_len].tobytes()))
            buf.push()
        return buf

    def read_stream(self, n_words, frame_len, progress=None):
        """Read n_words 64-bit words from S2MM, frame_len per DMA transfer (as readPort "S2MM_Data" per frame)."""
        assert n_words % frame_len == 0, "length must be whole frames"
        buf = self.iio.Buffer(self.s2mm, frame_len)
        out = np.empty(n_words, dtype="<u8")
        try:
            for i in range(n_words // frame_len):
                buf.refill()
                out[i * frame_len:(i + 1) * frame_len] = np.frombuffer(bytes(buf.read()), dtype="<u8")
                if progress:
                    progress(i + 1, n_words // frame_len)
        finally:
            del buf
        return out


# -------------------------------------------------------------------------------------------------------- rftool
class RftoolError(RuntimeError):
    pass


class Rftool:
    """Client for the board's rftool (the server behind MATLAB's soc.RFDataConverter)."""

    def __init__(self, ip, cmd_port=8081, data_port=8082, timeout=60.0, log=None):
        self.log = log
        self.data = socket.create_connection((ip, data_port), timeout=timeout)   # rftool accepts data first
        self.cmd_sock = socket.create_connection((ip, cmd_port), timeout=timeout)
        self.cmd_sock.settimeout(timeout)
        self._rx = b""

    def cmd(self, line, check=True):
        """Send one command line, return the reply line (rftool puts '|' where the reply had line breaks)."""
        t0 = time.time()
        self.cmd_sock.sendall(line.strip().encode("ascii") + b"\r\n")
        while b"\r\n" not in self._rx:
            chunk = self.cmd_sock.recv(65536)
            if not chunk:
                raise RftoolError(f"rftool closed the connection after '{line}'")
            self._rx += chunk
        reply, self._rx = self._rx.split(b"\r\n", 1)
        reply = reply.decode("ascii", "replace").strip()
        if self.log:
            self.log(f"{time.time() - t0:7.3f}s  > {line.strip()}\n          < {reply}")
        if check and reply.upper().startswith("ERROR"):
            raise RftoolError(f"'{line}' -> {reply}")
        return reply

    def mts_sync(self, conv_type, target=-1, tiles=15):
        """MultiConverter_Sync: conv_type 0 = ADC, 1 = DAC. target -1: the CNX rftool uses /mnt/mts_target.txt if it
        names one, else the largest latency of this sync (MathWorks behaviour). Returns the parsed reply."""
        r = self.cmd(f"MultiConverter_Sync {conv_type} {target} {tiles}")
        return parse_mts_reply(r)

    def close(self):
        try:
            self.cmd_sock.sendall(b"disconnect\r\n")
            time.sleep(0.2)
        except OSError:
            pass
        for s in (self.cmd_sock, self.data):
            try:
                s.close()
            except OSError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def parse_mts_reply(reply):
    """'MultiConverter_Sync <status> <target> <offset x4> <latency x4> ...' (the fields mts_enable.m reads)."""
    f = reply.split()
    if len(f) < 11 or f[0] != "MultiConverter_Sync":
        raise RftoolError(f"unexpected MTS reply: {reply}")
    v = [int(x) for x in f[1:11]]
    return {"status": v[0], "target": v[1], "offset": v[2:6], "latency": v[6:10], "reply": reply}


# ----------------------------------------------------------------------------------------------------------- SSH
class Ssh:
    """OpenSSH ssh/scp to root@board with the CNX key (no password)."""

    def __init__(self, ip, key=SSH_KEY, user="root", port=22):
        self.ip, self.key, self.user, self.port = ip, key, user, port
        if not os.path.isfile(key):
            raise RuntimeError(f"no SSH key {key}: see the experiment plan (cnx/authorized_keys on the SD card)")

    def run(self, command, timeout=60, check=True):
        p = subprocess.run(["ssh", "-i", self.key, "-p", str(self.port)] + SSH_OPTS + [f"{self.user}@{self.ip}", command],
                           capture_output=True, text=True, timeout=timeout)
        if check and p.returncode != 0:
            raise RuntimeError(f"ssh '{command}' -> exit {p.returncode}: {p.stderr.strip()}")
        return p.stdout

    def put(self, local_paths, remote_dir, timeout=600):
        if isinstance(local_paths, str):
            local_paths = [local_paths]
        p = subprocess.run(["scp", "-r", "-i", self.key, "-P", str(self.port)] + SSH_OPTS + list(local_paths)
                           + [f"{self.user}@{self.ip}:{remote_dir}"], capture_output=True, text=True, timeout=timeout)
        if p.returncode != 0:
            raise RuntimeError(f"scp to {remote_dir} -> exit {p.returncode}: {p.stderr.strip()}")

    def get(self, remote_path, local_path, timeout=600):
        p = subprocess.run(["scp", "-i", self.key, "-P", str(self.port)] + SSH_OPTS
                           + [f"{self.user}@{self.ip}:{remote_path}", local_path],
                           capture_output=True, text=True, timeout=timeout)
        if p.returncode != 0:
            raise RuntimeError(f"scp from {remote_path} -> exit {p.returncode}: {p.stderr.strip()}")


def port_open(ip, port, timeout=1.0):
    """TCP connect test. Never use it on 8081/8082 (rftool serves one client: a stray connection is taken as one)."""
    assert port not in (8081, 8082), "do not probe rftool's ports"
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_for(ip, port, up=True, timeout=300, step=2.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if port_open(ip, port) == up:
            return time.time() - t0
        time.sleep(step)
    raise TimeoutError(f"{ip}:{port} not {'up' if up else 'down'} after {timeout} s")
