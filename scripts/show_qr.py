#!/usr/bin/env python3
"""Print reachable URL(s) and a scannable terminal QR code for phone setup.

Used by ``./start.sh --lan`` / ``--qr`` so a phone can open the studio
without typing an IP address.

QR rendering prefers the system ``qrencode`` binary; when it is missing the
script falls back to a compact, dependency-free QR encoder (byte mode,
EC level M, versions 1-10, UTF-8 half-block output) implemented below.

Usage:
  scripts/show_qr.py --url http://192.168.1.50:8000
  scripts/show_qr.py --port 8000 --scheme http
  scripts/show_qr.py --port 8000 --all
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import socket
import subprocess
import sys

# --------------------------------------------------------------------------- #
# Network discovery
# --------------------------------------------------------------------------- #
def detect_lan_ip() -> str | None:
    """Best-effort primary LAN IPv4 (no packets are actually sent)."""
    # UDP "connect" only selects a route + source address; nothing is sent.
    for target in (("10.255.255.255", 1), ("192.0.2.1", 80)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect(target)
                ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            continue
    # Fallbacks: `ip route`-less environments and containers.
    for cmd in (["ip", "-4", "-o", "addr", "show", "scope", "global"], ["hostname", "-I"]):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if out.returncode != 0:
            continue
        for token in re.findall(r"\d+\.\d+\.\d+\.\d+", out.stdout):
            if not token.startswith("127."):
                return token
    return None


def tailscale_info() -> dict:
    """Return {hostname, ips, serve} for the local Tailscale node (best effort)."""
    info = {"hostname": None, "ips": [], "serve": False}
    if not shutil.which("tailscale"):
        return info
    try:
        out = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True, text=True, timeout=4,
        )
        if out.returncode == 0:
            data = json.loads(out.stdout)
            self_node = data.get("Self") or {}
            dns = (self_node.get("DNSName") or "").rstrip(".")
            if dns:
                info["hostname"] = dns
            info["ips"] = list(self_node.get("TailscaleIPs") or [])
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, ValueError):
        return info
    try:
        serve = subprocess.run(
            ["tailscale", "serve", "status"],
            capture_output=True, text=True, timeout=4,
        )
        info["serve"] = serve.returncode == 0 and bool(serve.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        pass
    return info


def collect_urls(port: int, scheme: str) -> list[str]:
    urls: list[str] = []
    lan = detect_lan_ip()
    if lan:
        urls.append(f"{scheme}://{lan}:{port}")
    ts = tailscale_info()
    if ts["hostname"]:
        urls.append(f"https://{ts['hostname']}")
    for ip in ts["ips"]:
        if ip.startswith("100."):
            urls.append(f"http://{ip}:{port}")
    if not urls:
        urls.append(f"http://localhost:{port}")
    return urls


# --------------------------------------------------------------------------- #
# Pure-Python QR encoder (byte mode, EC level M, versions 1-10)
# --------------------------------------------------------------------------- #
def _gf_mul(a: int, b: int) -> int:
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        b >>= 1
        a <<= 1
        if a & 0x100:
            a ^= 0x11D
    return r


def _rs_generator(n: int) -> list[int]:
    """Generator polynomial coefficients, lowest degree first."""
    g = [1]
    root = 1  # alpha^0; advanced with _gf_mul so it stays reduced in GF(256)
    for _ in range(n):
        ng = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            ng[j + 1] ^= c
            ng[j] ^= _gf_mul(c, root)
        g = ng
        root = _gf_mul(root, 2)
    return g


def _rs_remainder(msg: list[int], ec_len: int) -> list[int]:
    # gen is lowest-degree-first with leading coefficient 1 at the end;
    # the synthetic division below expects highest-degree-first.
    gen = _rs_generator(ec_len)[::-1]
    work = list(msg) + [0] * ec_len
    for i in range(len(msg)):
        coef = work[i]
        if coef:
            for j in range(1, len(gen)):
                work[i + j] ^= _gf_mul(gen[j], coef)
    return work[len(msg):]


# (ec codewords per block, [(block count, data codewords per block), ...])
_BLOCKS_M = {
    1: (10, [(1, 16)]),
    2: (16, [(1, 28)]),
    3: (26, [(1, 44)]),
    4: (18, [(2, 32)]),
    5: (24, [(2, 43)]),
    6: (16, [(4, 27)]),
    7: (18, [(4, 31)]),
    8: (22, [(2, 38), (2, 39)]),
    9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]),
}
_ALIGNMENT = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
}


def _data_capacity_bytes(version: int) -> int:
    ec_len, groups = _BLOCKS_M[version]
    total = sum(count * per for count, per in groups)
    header_bits = 4 + (8 if version <= 9 else 16)
    return (total * 8 - header_bits) // 8


def _pick_version(payload_len: int) -> int:
    for version in range(1, 11):
        if _data_capacity_bytes(version) >= payload_len:
            return version
    raise ValueError(f"URL too long for the built-in QR fallback ({payload_len} bytes)")


def _build_codewords(payload: bytes, version: int) -> list[int]:
    ec_len, groups = _BLOCKS_M[version]
    total_data = sum(count * per for count, per in groups)
    bits: list[int] = []

    def put(value: int, width: int) -> None:
        for i in range(width - 1, -1, -1):
            bits.append((value >> i) & 1)

    put(0b0100, 4)  # byte mode
    put(len(payload), 8 if version <= 9 else 16)
    for byte in payload:
        put(byte, 8)
    # Terminator (up to 4 zero bits), then pad to a byte boundary.
    for _ in range(min(4, total_data * 8 - len(bits))):
        bits.append(0)
    while len(bits) % 8:
        bits.append(0)
    data = [int("".join(str(b) for b in bits[i:i + 8]), 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    while len(data) < total_data:
        data.append(pad[(len(data) - len(bits) // 8) % 2])
    data = data[:total_data]

    # Split into blocks, compute RS per block, interleave.
    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    offset = 0
    for count, per in groups:
        for _ in range(count):
            block = data[offset:offset + per]
            offset += per
            blocks.append(block)
            ec_blocks.append(_rs_remainder(block, ec_len))
    out: list[int] = []
    max_len = max(len(b) for b in blocks)
    for i in range(max_len):
        for block in blocks:
            if i < len(block):
                out.append(block[i])
    for i in range(ec_len):
        for block in ec_blocks:
            out.append(block[i])
    return out


def _mask_bit(mask: int, row: int, col: int) -> bool:
    if mask == 0:
        return (row + col) % 2 == 0
    if mask == 1:
        return row % 2 == 0
    if mask == 2:
        return col % 3 == 0
    if mask == 3:
        return (row + col) % 3 == 0
    if mask == 4:
        return (row // 2 + col // 3) % 2 == 0
    if mask == 5:
        return (row * col) % 2 + (row * col) % 3 == 0
    if mask == 6:
        return ((row * col) % 2 + (row * col) % 3) % 2 == 0
    return ((row + col) % 2 + (row * col) % 3) % 2 == 0


def _format_bits(mask: int) -> int:
    # EC level M -> 0b00
    data = (0b00 << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def _bit(value: int, i: int) -> bool:
    return ((value >> i) & 1) == 1


class _Matrix:
    def __init__(self, version: int):
        self.version = version
        self.size = 17 + 4 * version
        self.modules = [[False] * self.size for _ in range(self.size)]
        self.function = [[False] * self.size for _ in range(self.size)]

    def set(self, row: int, col: int, dark: bool, function: bool = True) -> None:
        if 0 <= row < self.size and 0 <= col < self.size:
            self.modules[row][col] = dark
            if function:
                self.function[row][col] = True

    def draw_patterns(self) -> None:
        size = self.size
        # Timing patterns first: the finder patterns below overwrite their
        # ends (per spec the finders win where they overlap).
        for i in range(size):
            self.set(6, i, i % 2 == 0)
            self.set(i, 6, i % 2 == 0)
        # Finder patterns (with separators).
        for cx, cy in ((3, 3), (3, size - 4), (size - 4, 3)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    dist = max(abs(dx), abs(dy))
                    self.set(cy + dy, cx + dx, dist not in (2, 4))
        # Alignment patterns.
        centers = _ALIGNMENT[self.version]
        for i, row_c in enumerate(centers):
            for j, col_c in enumerate(centers):
                # Skip the three that collide with finder patterns.
                if (i == 0 and j == 0) or (i == 0 and j == len(centers) - 1) or (
                    i == len(centers) - 1 and j == 0
                ):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set(row_c + dy, col_c + dx, max(abs(dx), abs(dy)) != 1)
        # Dark module + reserve format areas.
        self.set(size - 8, 8, True)
        for i in range(9):
            self.set(8, i, self.modules[8][i])
            self.set(i, 8, self.modules[i][8])
        for i in range(8):
            self.set(8, size - 1 - i, self.modules[8][size - 1 - i])
            self.set(size - 1 - i, 8, self.modules[size - 1 - i][8])
        # Version info (v7+).
        if self.version >= 7:
            rem = self.version
            for _ in range(12):
                rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
            bits = (self.version << 12) | rem
            for i in range(18):
                dark = _bit(bits, i)
                a = size - 11 + i % 3
                b = i // 3
                self.set(b, a, dark)
                self.set(a, b, dark)

    def place_data(self, codewords: list[int]) -> None:
        bits = []
        for byte in codewords:
            for i in range(7, -1, -1):
                bits.append((byte >> i) & 1)
        size = self.size
        index = 0
        right = size - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(size):
                for j in range(2):
                    col = right - j
                    upward = ((right + 1) & 2) == 0
                    row = (size - 1 - vert) if upward else vert
                    if not self.function[row][col]:
                        self.modules[row][col] = index < len(bits) and bits[index] == 1
                        index += 1
            right -= 2

    def apply_mask(self, mask: int) -> None:
        for row in range(self.size):
            for col in range(self.size):
                if not self.function[row][col] and _mask_bit(mask, row, col):
                    self.modules[row][col] = not self.modules[row][col]

    def draw_format(self, mask: int) -> None:
        bits = _format_bits(mask)
        size = self.size
        for i in range(6):
            self.set(i, 8, _bit(bits, i))
        self.set(7, 8, _bit(bits, 6))
        self.set(8, 8, _bit(bits, 7))
        self.set(8, 7, _bit(bits, 8))
        for i in range(9, 15):
            self.set(8, 14 - i, _bit(bits, i))
        for i in range(8):
            self.set(8, size - 1 - i, _bit(bits, i))
        for i in range(8, 15):
            self.set(size - 15 + i, 8, _bit(bits, i))
        self.set(size - 8, 8, True)

    def penalty(self) -> int:
        size = self.size
        mods = self.modules
        score = 0
        # Rule 1: runs of >= 5 identical modules.
        lines = [list(row) for row in mods]
        for col in range(size):
            lines.append([mods[row][col] for row in range(size)])
        for line in lines:
            run = 1
            for i in range(1, size):
                if line[i] == line[i - 1]:
                    run += 1
                else:
                    if run >= 5:
                        score += 3 + (run - 5)
                    run = 1
            if run >= 5:
                score += 3 + (run - 5)
        # Rule 2: 2x2 blocks of the same colour.
        for row in range(size - 1):
            for col in range(size - 1):
                if mods[row][col] == mods[row][col + 1] == mods[row + 1][col] == mods[row + 1][col + 1]:
                    score += 3
        # Rule 3: finder-like 1011101 0000 patterns.
        pattern_a = [True, False, True, True, True, False, True, False, False, False, False]
        pattern_b = pattern_a[::-1]

        def count_patterns(line: list[bool]) -> int:
            found = 0
            for i in range(len(line) - 10):
                window = line[i:i + 11]
                if window == pattern_a or window == pattern_b:
                    found += 1
            return found

        for line in lines:
            score += 40 * count_patterns(line)
        # Rule 4: dark-module balance (floor of |percent - 50| / 5, computed
        # from raw counts to avoid double-flooring the percentage).
        dark = sum(1 for row in mods for cell in row if cell)
        total = size * size
        score += (abs(dark * 100 - 50 * total) // (5 * total)) * 10
        return score

    def finalize(self, mask: int) -> None:
        self.apply_mask(mask)
        self.draw_format(mask)


def qr_matrix(text: str) -> list[list[bool]]:
    """Encode ``text`` as a QR matrix (byte mode, EC level M)."""
    payload = text.encode("utf-8")
    version = _pick_version(len(payload))
    matrix = _Matrix(version)
    matrix.draw_patterns()
    matrix.place_data(_build_codewords(payload, version))

    best: tuple[int, int, list[list[bool]]] | None = None
    for mask in range(8):
        matrix.apply_mask(mask)
        matrix.draw_format(mask)
        score = matrix.penalty()
        snapshot = [row[:] for row in matrix.modules]
        # Undo the mask for the next candidate.
        matrix.apply_mask(mask)
        if best is None or score < best[0]:
            best = (score, mask, snapshot)
    assert best is not None
    _, _, modules = best
    return modules


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def render_utf8(modules: list[list[bool]], margin: int = 2) -> str:
    size = len(modules)
    width = size + margin * 2
    grid = [[False] * width for _ in range(margin)]
    for row in modules:
        grid.append([False] * margin + list(row) + [False] * margin)
    grid.extend([[False] * width for _ in range(margin)])
    lines = []
    y = 0
    while y < len(grid):
        top = grid[y]
        bottom = grid[y + 1] if y + 1 < len(grid) else [False] * width
        chars = []
        for x in range(width):
            t, b = top[x], bottom[x]
            chars.append("█" if t and b else "▀" if t else "▄" if b else " ")
        lines.append("".join(chars))
        y += 2
    return "\n".join(lines)


def render_qr(text: str) -> str:
    """Render ``text`` as a terminal QR code (qrencode if available)."""
    qrencode = shutil.which("qrencode")
    if qrencode:
        try:
            out = subprocess.run(
                [qrencode, "-t", "UTF8", "-m", "2", text],
                capture_output=True, text=True, timeout=10,
            )
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.rstrip("\n")
        except (OSError, subprocess.TimeoutExpired):
            pass
    return render_utf8(qr_matrix(text))


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(description="Print reachable URL(s) + a terminal QR code.")
    parser.add_argument("--url", help="Full URL to encode (overrides --port/--scheme).")
    parser.add_argument("--port", type=int, default=8000, help="Server port (default 8000).")
    parser.add_argument("--scheme", default="http", choices=["http", "https"], help="URL scheme.")
    parser.add_argument("--all", action="store_true", help="List every detected LAN + Tailscale URL.")
    parser.add_argument("--no-qr", action="store_true", help="Only print URLs.")
    args = parser.parse_args()

    urls = [args.url] if args.url else collect_urls(args.port, args.scheme)
    primary = urls[0]

    print()
    print("  Open on your phone (same Wi-Fi or Tailscale network):")
    for url in urls:
        marker = "  ->" if url == primary else "    "
        print(f"{marker} {url}")

    if not args.no_qr:
        print()
        print(f"  Scan to open {primary}")
        print(render_qr(primary))
        print()

    ts = tailscale_info()
    if ts["serve"]:
        print("  Tailscale serve is active: use the https:// URL above.")
    elif ts["hostname"]:
        print("  Tip: trusted HTTPS (1-tap install + microphone) via:")
        print(f"        tailscale serve --bg {args.port}")
        print(f"        then open https://{ts['hostname']} on your phone.")
    elif not args.url:
        print("  Tip: for trusted HTTPS (PWA install + mic recording) run:")
        print(f"        tailscale serve --bg {args.port}   # or ./start.sh --https")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
