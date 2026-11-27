from __future__ import annotations

import argparse


def main() -> None:
    p = argparse.ArgumentParser(prog="balancegraph")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="PR 토론과 버전별 게임 JSON을 raw/에 받는다")
    f.add_argument("--limit", type=int, default=None)
    f.add_argument("--only", choices=["prs", "versions"], default=None)
    args = p.parse_args()

    if args.cmd == "fetch":
        from . import fetch

        if args.only in (None, "versions"):
            fetch.fetch_versions()
        if args.only in (None, "prs"):
            fetch.fetch_prs(args.limit)


if __name__ == "__main__":
    main()
