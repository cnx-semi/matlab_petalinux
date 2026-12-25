#!/usr/bin/env python3
"""Record on a PC, without a board, what hw_interface.setup_rfdc (MATLAB R2021a) sends to rftool.

    python record_converters.py <log.txt> [address]        then in MATLAB: record_converters(4.65, address)

A stand-in for rftool: it accepts the data connection (8082), then the command connection (8081), stores each command line and
gives a plausible answer. The answers are invented; only the commands are of use."""
import socket
import sys


def answer(line):
    f = line.split()
    n = f[0]
    if n == "MultiConverter_Sync":
        return "%s 0 %s 1 2 3 4 160 160 160 160 0 " % (n, f[1])
    if n == "GetIPStatus":
        return n + " " + " ".join("%d 1 15 1 1" % t for t in list(range(4)) * 2)
    if n in ("RfdcVersion", "Version"):
        return n + " 1.7"
    if n.startswith("Get") or n in ("rfclkReadReg", "ClkBoardPresent"):
        return n + " " + " ".join(f[1:] + ["1"] * 12)
    return line


def main():
    path, host = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "127.0.0.1"
    s = []
    for p in (8081, 8082):
        x = socket.socket()
        x.bind((host, p))
        x.listen(2)
        s.append(x)
    print("ready", flush=True)
    with open(path, "w", newline="\n") as log:
        d, _ = s[1].accept()
        c, _ = s[0].accept()
        for b in c.makefile("rb"):
            line = b.decode("ascii", "replace").strip()
            if not line:
                continue
            a = answer(line)
            log.write("%s\t%s\n" % (line, a))
            log.flush()
            c.sendall(a.encode() + b"\r\n")
            if line == "disconnect":
                break
        c.close()
        d.close()


if __name__ == "__main__":
    main()
