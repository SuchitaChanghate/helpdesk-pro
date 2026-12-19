"""Start HelpDesk Pro locally without competing for a busy port."""
import argparse
import errno
import socket
import webbrowser
from threading import Thread

import uvicorn

HOST = "127.0.0.1"


def reserve_port(preferred=8000):
    """Keep the socket bound until Uvicorn takes ownership of it."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind((HOST, preferred))
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, errno.EACCES):
                raise
            print(f"Port {preferred} unavailable. Selecting a free port.", flush=True)
            sock.bind((HOST, 0))
        return sock
    except BaseException:
        sock.close()
        raise


class LocalServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            url = f"http://{HOST}:{self.config.port}/"
            print(f"HelpDesk Pro: {url}  (keep this window open, Ctrl+C to stop)", flush=True)
            if self.open_browser:
                Thread(target=webbrowser.open, args=(url,), daemon=True).start()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true", help="Only print the dashboard URL")
    args = parser.parse_args()
    with reserve_port() as sock:
        port = sock.getsockname()[1]
        server = LocalServer(uvicorn.Config("app.main:app", host=HOST, port=port))
        server.open_browser = not args.no_browser
        server.run(sockets=[sock])
        if not server.started:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
