"""Start the Santa's Workshop server:  python -m lightshow [--port 8000] [--host 0.0.0.0]"""
import argparse
import logging
import socket

import uvicorn


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # no traffic is sent; just picks the LAN interface
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def load_env_file():
    """Load KEY=value lines from the project's .env (no extra dependency)."""
    import os
    from pathlib import Path
    f = Path(__file__).resolve().parents[2] / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split(" #")[0].strip().strip('"').strip("'")
        if v and k.strip() not in os.environ:
            os.environ[k.strip()] = v


def main():
    load_env_file()
    ap = argparse.ArgumentParser(description="Santa's Workshop server")
    ap.add_argument("--host", default="0.0.0.0", help="0.0.0.0 lets phones on your Wi-Fi connect")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--visitor-port", type=int, default=8001,
                    help="song-request page for visitors (0 = off); share only this port on the internet")
    args = ap.parse_args()
    import os
    os.environ["LIGHTSHOW_VISITOR_PORT"] = str(args.visitor_port)
    os.environ["LIGHTSHOW_VISITOR_HOST"] = args.host
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    print(f"\n  Santa's Workshop is running.\n  On this computer: http://localhost:{args.port}\n"
          f"  On your phone (same Wi-Fi): http://{lan_ip()}:{args.port}\n"
          + (f"  Song requests for visitors: http://{lan_ip()}:{args.visitor_port}\n" if args.visitor_port else ""))
    uvicorn.run("lightshow.api:app", host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
