#!/usr/bin/env python3
"""Record what MATLAB's soc.RFDataConverter says to the board's rftool, to replay it from Python.

    python rftool_proxy.py <board ip> [log file]       (default log: runs/rftool_<time>.jsonl)

Listens on 127.0.0.1:8082 (data) and 127.0.0.1:8081 (commands) and forwards each connection to the board, in the
order MATLAB opens them (rftool takes the data connection first). Then in MATLAB, give setup_rfdc the proxy as the
rftool address, e.g.  loopback_latency_run('RftoolIP','127.0.0.1', ...)  (registers and DMA still go straight to
the board). Every byte both ways is logged as JSON lines: {"t", "port", "dir": "to_board"|"from_board", "text"|"b64"}.
Stop with Ctrl+C. Replay: loopback_latency_run.py --rfdc-setup <log>.
"""
import base64
import json
import os
import socket
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))


class Recorder:
    def __init__(self, path):
        self.f = open(path, "a", encoding="utf-8")
        self.lock = threading.Lock()
        self.t0 = time.time()

    def write(self, port, direction, data):
        rec = {"t": round(time.time() - self.t0, 4), "port": port, "dir": direction}
        try:
            rec["text"] = data.decode("ascii")
        except UnicodeDecodeError:
            rec["b64"] = base64.b64encode(data).decode("ascii")
        with self.lock:
            self.f.write(json.dumps(rec) + "\n")
            self.f.flush()


def pump(src, dst, rec, port, direction, quiet):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            rec.write(port, direction, data)
            if not quiet and port == 8081:
                for line in data.decode("ascii", "replace").splitlines():
                    if line.strip():
                        print(f"{'>' if direction == 'to_board' else '<'} {line.strip()[:160]}", flush=True)
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def serve(board_ip, port, rec, quiet, listen_ip="127.0.0.1"):
    ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ls.bind((listen_ip, port))
    ls.listen(4)
    while True:
        client, addr = ls.accept()
        try:
            board = socket.create_connection((board_ip, port), timeout=30)
            board.settimeout(None)
        except OSError as e:
            print(f"port {port}: cannot reach the board: {e}", flush=True)
            client.close()
            continue
        rec.write(port, "event", f"connected {addr[0]}:{addr[1]} -> {board_ip}:{port}".encode())
        print(f"port {port}: {addr[0]}:{addr[1]} connected, forwarded to {board_ip}:{port}", flush=True)
        threading.Thread(target=pump, args=(client, board, rec, port, "to_board", quiet), daemon=True).start()
        threading.Thread(target=pump, args=(board, client, rec, port, "from_board", quiet), daemon=True).start()


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    board_ip = argv[1]
    os.makedirs(os.path.join(HERE, "runs"), exist_ok=True)
    path = argv[2] if len(argv) > 2 else os.path.join(HERE, "runs", time.strftime("rftool_%Y%m%d_%H%M%S.jsonl"))
    quiet = os.environ.get("RFTOOL_PROXY_QUIET") == "1"
    rec = Recorder(path)
    print(f"recording to {path}; listening on 127.0.0.1:8082 and :8081 for {board_ip}", flush=True)
    for port in (8082, 8081):
        threading.Thread(target=serve, args=(board_ip, port, rec, quiet), daemon=True).start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("stopped")
    return 0


def commands_from_log(path):
    """The command lines MATLAB sent (port 8081, to_board), in order, with the replies rftool gave."""
    sent, got = "", ""
    for line in open(path, encoding="utf-8"):
        r = json.loads(line)
        if r["port"] != 8081 or "text" not in r:
            continue
        if r["dir"] == "to_board":
            sent += r["text"]
        elif r["dir"] == "from_board":
            got += r["text"]
    cmds = [c.strip() for c in sent.replace("\r", "").split("\n") if c.strip()]
    replies = [c.strip() for c in got.split("\r\n") if c.strip()]
    return cmds, replies


def data_port_bytes(path):
    n = 0
    for line in open(path, encoding="utf-8"):
        r = json.loads(line)
        if r["port"] == 8082 and r["dir"] in ("to_board", "from_board"):
            n += len(r.get("text", "")) + len(base64.b64decode(r.get("b64", "")))
    return n


if __name__ == "__main__":
    sys.exit(main(sys.argv))
