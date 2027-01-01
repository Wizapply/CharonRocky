import argparse
import sys

from . import __version__
from .config import ROOT, Settings
from .kernel import Kernel
from .sandbox import Sandbox, SandboxError
from .server import RockyServer
from .store import Store


def sandbox_command(sandbox, remove):
    if remove:
        sandbox.remove()
        print("隔離のための許可と写しを消しました")
        return 0
    try:
        for name in sandbox.verify():
            print(f"  できない  {name}")
    except SandboxError as e:
        print(e)
        return 1
    finally:
        sandbox.close()
    print("隔離は効いています")
    return 0


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="rocky", description="Charon Rocky")
    ap.add_argument("--port", type=int, help="画面のポート（既定 8100）")
    ap.add_argument("--core", help="Charon Core の住所（既定 http://127.0.0.1:8080）")
    ap.add_argument("--data", help="設計を保存するフォルダ（既定 data/）")
    ap.add_argument("--check-sandbox", action="store_true", help="AI のコードを動かす隔離が、この PC で効くか確かめて終わる")
    ap.add_argument("--remove-sandbox", action="store_true", help="隔離のためにこの PC へ付けた許可と写しを消して終わる")
    args = ap.parse_args()
    try:
        settings = Settings(args.data, args.port, args.core)
    except (ValueError, OSError) as e:
        sys.exit(f"config error: {e}")
    if settings.key_in_git:
        print("注意: config.json に API キーがあります。このファイルは Git に入るので、コミットしないでください。"
              "config.local.json に移せば Git に入りません", file=sys.stderr, flush=True)
    if args.check_sandbox or args.remove_sandbox:
        sys.exit(sandbox_command(Sandbox(ROOT / "data" / "sandbox"), args.remove_sandbox))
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
        server.close()
        kernel.close()


if __name__ == "__main__":
    main()
