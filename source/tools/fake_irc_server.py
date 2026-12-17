"""Fake IRC server + XDCC bot to try VELA on the emulator (development tool, not shipped in the app).

Listens on 127.0.0.1 only: the emulator reaches it as 10.0.2.2. The "TestBot" bot
announces packs in #vela-test and answers "xdcc send #N" with a DCC SEND offer
towards 10.0.2.2 (served from 127.0.0.1), with DCC RESUME/ACCEPT and ACK support.
Generates three deterministic files (pseudo-random content, SHA-256 printed at startup).
DCC speed is adjustable with the FAKE_RATE variable (bytes/s, default 400 KiB/s).
FAKE_DCC_IP=127.0.0.1 makes the DCC offer use loopback (trying VELA Windows on the same PC).
Usage: python -I tools/fake_irc_server.py <empty-folder-for-the-files>
See the README, "Emulator verification".
"""
import hashlib
import os
import socket
import struct
import sys
import threading
import time

HOST = "127.0.0.1"
PORT = 6667
CHAN = "#vela-test"
BOT = "TestBot"
EMU_IP = os.environ.get("FAKE_DCC_IP", "10.0.2.2")  # 127.0.0.1 to try VELA Windows on the same machine
RATE = int(os.environ.get("FAKE_RATE", 400 * 1024))  # bytes/s

files_dir = sys.argv[1]
os.makedirs(files_dir, exist_ok=True)
PACKS = {
    1: ("Sample.Video.2026.1080p.mkv", 6 * 1024 * 1024),
    2: ("Demo Track 01.flac", 1536 * 1024),
    3: ("Documentary.Sample.720p.mp4", 3 * 1024 * 1024),
}
for n, (name, size) in PACKS.items():
    p = os.path.join(files_dir, name)
    if not os.path.exists(p) or os.path.getsize(p) != size:
        with open(p, "wb") as f:
            seed = hashlib.sha256(name.encode()).digest()
            block = (seed * (65536 // len(seed)))
            written = 0
            i = 0
            while written < size:
                chunk = hashlib.sha256(seed + i.to_bytes(4, "big")).digest() + block[: 65536 - 32]
                chunk = chunk[: size - written]
                f.write(chunk)
                written += len(chunk)
                i += 1
    with open(p, "rb") as f:
        print(f"pack #{n} {name} {size} sha256={hashlib.sha256(f.read()).hexdigest()}", flush=True)

log_lock = threading.Lock()


def log(*a):
    with log_lock:
        print(time.strftime("%H:%M:%S"), *a, flush=True)


def ip_int(ip):
    a, b, c, d = map(int, ip.split("."))
    return (a << 24) | (b << 16) | (c << 8) | d


def serve_dcc(srv, path, offset_holder, size):
    srv.settimeout(120)
    try:
        conn, _ = srv.accept()
    except socket.timeout:
        log("DCC: no connection")
        return
    finally:
        srv.close()
    off = offset_holder[0]
    log(f"DCC: connected, sending from {off}")
    conn.settimeout(30)
    last_ack = [0]
    acks = threading.Thread(target=drain, args=(conn, last_ack), daemon=True)
    acks.start()
    with open(path, "rb") as f:
        f.seek(off)
        sent = off
        t0 = time.time()
        try:
            while sent < size:
                chunk = f.read(16384)
                conn.sendall(chunk)
                sent += len(chunk)
                expected = (sent - off) / RATE
                lag = expected - (time.time() - t0)
                if lag > 0:
                    time.sleep(lag)
        except OSError as e:
            log(f"DCC: interrupted at {sent} ({e})")
            return
    log(f"DCC: sent {sent} bytes")
    # Like a real bot: waits for the final ACK (or receiver close) before closing,
    # to avoid causing an RST with data still in flight.
    deadline = time.time() + 120
    while acks.is_alive() and last_ack[0] != size & 0xFFFFFFFF and time.time() < deadline:
        time.sleep(0.2)
    log(f"DCC: last ACK {last_ack[0]}")
    conn.close()


def drain(conn, last_ack):
    buf = b""
    try:
        while True:
            data = conn.recv(4096)
            if not data:
                return
            buf += data
            while len(buf) >= 4:
                last_ack[0] = int.from_bytes(buf[:4], "big")
                buf = buf[4:]
    except OSError:
        pass


class Client(threading.Thread):
    def __init__(self, sock):
        super().__init__(daemon=True)
        self.s = sock
        self.nick = "*"
        self.pending = {}  # file name -> (server socket, offset holder, size, path)

    def send(self, line):
        log(">>", line)
        self.s.sendall((line + "\r\n").encode("utf-8"))

    def run(self):
        buf = b""
        threading.Thread(target=self.pinger, daemon=True).start()
        try:
            while True:
                data = self.s.recv(4096)
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    self.handle(raw.decode("utf-8", "replace").rstrip("\r"))
        except OSError:
            pass
        log("client disconnected")

    def pinger(self):
        while True:
            time.sleep(25)
            try:
                self.send("PING :fake.irc.test")
            except OSError:
                return

    def handle(self, line):
        log("<<", line)
        parts = line.split(" ")
        cmd = parts[0].upper()
        if cmd == "CAP" and len(parts) > 1 and parts[1] == "LS":
            self.send(":fake.irc.test CAP * LS :")
        elif cmd == "NICK":
            self.nick = parts[1].lstrip(":")
        elif cmd == "USER":
            n = self.nick
            self.send(f":fake.irc.test NOTICE * :*** Looking up your hostname")
            self.send(f":fake.irc.test 001 {n} :Welcome to the fake test network {n}")
            self.send(f":fake.irc.test 002 {n} :Your host is fake.irc.test")
            self.send(f":fake.irc.test 003 {n} :This server was created today")
            self.send(f":fake.irc.test 004 {n} fake.irc.test fake-1.0 iw nt")
            self.send(f":fake.irc.test 376 {n} :End of /MOTD command.")
            self.send(f":{BOT}!bot@fake.irc.test PRIVMSG {n} :\x01VERSION\x01")
        elif cmd == "PING":
            self.send(f":fake.irc.test PONG fake.irc.test :{parts[-1].lstrip(':')}")
        elif cmd == "MODE":
            self.send(f":{self.nick} MODE {self.nick} :+i")
        elif cmd == "JOIN":
            ch = parts[1].lstrip(":")
            self.send(f":{self.nick}!u@10.0.2.15 JOIN {ch}")
            self.send(f":fake.irc.test 353 {self.nick} = {ch} :{self.nick} @{BOT}")
            self.send(f":fake.irc.test 366 {self.nick} {ch} :End of /NAMES list.")
            if ch.lower() == CHAN:
                threading.Thread(target=self.announce, args=(ch,), daemon=True).start()
        elif cmd == "PRIVMSG" and len(parts) >= 3:
            target = parts[1]
            text = line.split(" :", 1)[1] if " :" in line else ""
            if target.lower() == BOT.lower():
                self.bot(text)
        elif cmd == "LIST":
            # RFC 2812 §3.2.6 / §5.1: 321 (optional), 322 per channel, 323 at end of list.
            self.send(f":fake.irc.test 321 {self.nick} Channel :Users  Name")
            for ch, users, topic in (("#demo", 3, "Demo XDCC channel"), ("#music", 12, "Music only"),
                                     ("#chat", 41, "Talk")):
                self.send(f":fake.irc.test 322 {self.nick} {ch} {users} :{topic}")
            self.send(f":fake.irc.test 323 {self.nick} :End of /LIST")
        elif cmd == "QUIT":
            self.s.close()

    def announce(self, ch):
        time.sleep(1)
        for n, (name, size) in PACKS.items():
            mb = size / (1024 * 1024)
            self.send(f":{BOT}!bot@fake.irc.test PRIVMSG {ch} :#{n}  {n * 3}x [{mb:.1f}M] {name}")

    def bot(self, text):
        t = text.strip()
        low = t.lower()
        if low.startswith("xdcc send"):
            num = int(low.split("#")[-1].split()[-1].lstrip("#"))
            if num not in PACKS:
                self.send(f":{BOT}!bot@fake.irc.test NOTICE {self.nick} :** Invalid Pack Number, Try Again")
                return
            name, size = PACKS[num]
            srv = socket.socket()
            srv.bind((HOST, 0))
            srv.listen(1)
            port = srv.getsockname()[1]
            holder = [0]
            self.pending[name] = (srv, holder, size)
            self.send(f":{BOT}!bot@fake.irc.test NOTICE {self.nick} :** Sending you pack #{num} (\"{name}\")")
            q = f"\"{name}\"" if " " in name else name
            self.send(f":{BOT}!bot@fake.irc.test PRIVMSG {self.nick} :\x01DCC SEND {q} {ip_int(EMU_IP)} {port} {size}\x01")
            threading.Thread(target=self.start_when_ready, args=(name,), daemon=True).start()
        elif t.startswith("\x01DCC RESUME"):
            body = t.strip("\x01").split(" ", 2)[2]
            if body.startswith('"'):
                name = body[1:body.index('"', 1)]
                rest = body[body.index('"', 1) + 2:].split()
            else:
                name, *rest = body.split()
            port, pos = rest[0], int(rest[1])
            if name in self.pending:
                self.pending[name][1][0] = pos
                q = f"\"{name}\"" if " " in name else name
                self.send(f":{BOT}!bot@fake.irc.test PRIVMSG {self.nick} :\x01DCC ACCEPT {q} {port} {pos}\x01")

    def start_when_ready(self, name):
        srv, holder, size = self.pending[name]
        serve_dcc(srv, os.path.join(files_dir, name), holder, size)
        self.pending.pop(name, None)


def main():
    ls = socket.socket()
    ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ls.bind((HOST, PORT))
    ls.listen(5)
    log(f"listening on {HOST}:{PORT}")
    while True:
        s, addr = ls.accept()
        log("connection from", addr)
        Client(s).start()


main()
