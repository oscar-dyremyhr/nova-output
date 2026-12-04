"""A tiny read-only SFTP server over a local folder (paramiko), for the demo and CI.

Password login (user `mock`, password from the caller), a fresh host key per start.
It answers only what a reader needs: list, stat, open for reading. Not for real use.

    python mock_sftp.py --port 2222 --folder <folder>     # sftp -P 2222 mock@127.0.0.1
"""

from __future__ import annotations

import os
import socket
import threading
from pathlib import Path

import paramiko
from paramiko import SFTPAttributes, SFTPHandle, SFTPServer, SFTPServerInterface
from paramiko.sftp import SFTP_NO_SUCH_FILE, SFTP_OK, SFTP_PERMISSION_DENIED


class _Server(paramiko.ServerInterface):
    def __init__(self, password: str) -> None:
        self.password = password

    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if (username, password) == ("mock", self.password) else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED


class _Handle(SFTPHandle):
    def stat(self):
        return SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))


def _sftp_interface(root: Path):
    class ReadOnly(SFTPServerInterface):
        def _local(self, path: str) -> Path:
            p = (root / path.lstrip("/")).resolve()
            if root not in (p, *p.parents):
                raise PermissionError(path)
            return p

        def canonicalize(self, path):
            return "/" + str(Path("/" + path).resolve()).lstrip("/") if path not in ("", ".") else "/"

        def list_folder(self, path):
            try:
                folder = self._local(path)
                out = []
                for f in sorted(folder.iterdir()):
                    attr = SFTPAttributes.from_stat(f.stat())
                    attr.filename = f.name
                    out.append(attr)
                return out
            except FileNotFoundError:
                return SFTP_NO_SUCH_FILE

        def stat(self, path):
            try:
                return SFTPAttributes.from_stat(self._local(path).stat())
            except FileNotFoundError:
                return SFTP_NO_SUCH_FILE

        lstat = stat

        def open(self, path, flags, attr):
            if flags & (os.O_WRONLY | os.O_RDWR):
                return SFTP_PERMISSION_DENIED
            try:
                h = _Handle(flags)
                h.readfile = open(self._local(path), "rb")  # noqa: SIM115
                h.filename = path
                return h
            except FileNotFoundError:
                return SFTP_NO_SUCH_FILE

        def session_ended(self):
            return SFTP_OK

    return ReadOnly


def serve(port: int, folder: str, password: str) -> tuple[socket.socket, paramiko.PKey]:
    """Start in a background thread. Returns (listening socket, host key)."""
    root = Path(folder).resolve()
    host_key = paramiko.Ed25519Key.generate() if hasattr(paramiko.Ed25519Key, "generate") else paramiko.RSAKey.generate(2048)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    sock.listen(8)

    def client(conn):
        t = paramiko.Transport(conn)
        t.add_server_key(host_key)
        t.set_subsystem_handler("sftp", SFTPServer, _sftp_interface(root))
        t.start_server(server=_Server(password))

    def accept():
        while True:
            try:
                conn, _ = sock.accept()
            except OSError:
                return
            threading.Thread(target=client, args=(conn,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    return sock, host_key


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=2222)
    p.add_argument("--folder", required=True)
    p.add_argument("--password", default="mock-only")
    a = p.parse_args()
    _, key = serve(a.port, a.folder, a.password)
    print(f"Mock SFTP on 127.0.0.1:{a.port}, user mock, host key {key.get_name()} {key.get_base64()} (Ctrl-C to stop)")
    threading.Event().wait()
