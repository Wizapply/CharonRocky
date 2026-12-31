import argparse
import sys

from . import __version__
from .config import Settings
from .kernel import Kernel
from .server import RockyServer
from .store import Store


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="rocky", description="Charon Rocky")
    ap.add_argument("--port", type=int, help="画面のポート（既定 8100）")
    ap.add_argument("--core", help="Charon Core の住所（既定 http://127.0.0.1:8080）")
    ap.add_argument("--data", help="設計を保存するフォルダ（既定 data/）")
    args = ap.parse_args()
    try:
        settings = Settings(args.data, args.port, args.core)
    except (ValueError, OSError) as e:
        sys.exit(f"config error: {e}")
    kernel = Kernel(settings.data / "cache")
    try:
        server = RockyServer(settings, kernel, Store(settings.data / "designs"))
    except OSError as e:
        sys.exit(f"port {settings.port} is not available ({e}). Use --port to choose another one.")
    kernel.warm_up()
    print(f"Charon Rocky {__version__}  http://127.0.0.1:{settings.port}/  (core: {settings.core_url})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        kernel.close()


if __name__ == "__main__":
    main()
