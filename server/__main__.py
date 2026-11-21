"""Launch the local WalkMap receiver."""

import argparse

import uvicorn

from .app import create_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="Set explicitly to expose the receiver on a trusted LAN")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    uvicorn.run(create_app(), host=args.host, port=args.port, limit_concurrency=24, proxy_headers=False)


if __name__ == "__main__":
    main()
