#!/usr/bin/env python3
"""Find the ZCU216 (MathWorks R2021a image with the CNX SD card files) on the local network.

    python find_zcu216.py [subnet]        subnet default: the one of this PC's default route, e.g. 192.168.1.0/24

1. Asks the DNS (usually the router) for the DHCP host name zcu216-radar.
2. Looks for hosts that accept TCP connections on port 22 (SSH, dropbear) and port 30431 (iiod, the IIO daemon
   the image starts at boot). rftool's ports 8081/8082 are never touched: rftool serves one client, and a stray
   connection could be taken in place of MATLAB's. Prints address, MAC (from this PC's ARP table; Xilinx boards
   use the prefix 00:0a:35) and the SSH banner.
Standard library only (the future Python remote app can reuse it).
"""
import concurrent.futures
import ipaddress
import re
import socket
import subprocess
import sys

HOSTNAME = "zcu216-radar"
PORT_SSH, PORT_IIOD = 22, 30431
XILINX_OUI = "00:0a:35"


def default_subnet():
    """/24 of the address this PC uses to reach the internet (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    finally:
        s.close()
    return ipaddress.ip_network(ip + "/24", strict=False)


def port_open(ip, port, timeout=0.4):
    try:
        with socket.create_connection((str(ip), port), timeout=timeout):
            return True
    except OSError:
        return False


def ssh_banner(ip, timeout=1.0):
    try:
        with socket.create_connection((str(ip), PORT_SSH), timeout=timeout) as c:
            c.settimeout(timeout)
            return c.recv(64).decode(errors="replace").strip()
    except OSError:
        return ""


def mac_of(ip):
    try:
        out = subprocess.run(["arp", "-a", str(ip)], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return "?"
    m = re.search(r"([0-9a-fA-F]{2}[-:]){5}[0-9a-fA-F]{2}", out)
    return m.group(0).replace("-", ":").lower() if m else "?"


def main():
    subnet = ipaddress.ip_network(sys.argv[1], strict=False) if len(sys.argv) > 1 else default_subnet()
    try:
        names = sorted({a[4][0] for a in socket.getaddrinfo(HOSTNAME, None, socket.AF_INET)})
        print(f"DNS: {HOSTNAME} -> {', '.join(names)}")
    except socket.gaierror:
        print(f"DNS: {HOSTNAME} not known (the router may not publish DHCP names); scanning {subnet}")
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as pool:
        hosts = list(subnet.hosts())
        ssh = [ip for ip, ok in zip(hosts, pool.map(lambda h: port_open(h, PORT_SSH), hosts)) if ok]
        iio = dict(zip(ssh, pool.map(lambda h: port_open(h, PORT_IIOD), ssh)))
    found = False
    for ip in ssh:
        mac = mac_of(ip)
        if iio[ip] or mac.startswith(XILINX_OUI):
            found = True
            print(f"ZCU216 candidate: {ip}  mac {mac}  iiod port {PORT_IIOD} {'open' if iio[ip] else 'closed'}"
                  f"  ssh '{ssh_banner(ip)}'")
    if not found:
        print(f"No host with ports {PORT_SSH} and {PORT_IIOD} open (or a Xilinx MAC) in {subnet}"
              f" ({len(ssh)} host(s) with SSH: {', '.join(map(str, ssh)) or 'none'}).")
        print("Is the board booted (about 1 min) and its cable in the router? Is this PC on the same network?")
    return 0 if found else 1


if __name__ == "__main__":
    sys.exit(main())
