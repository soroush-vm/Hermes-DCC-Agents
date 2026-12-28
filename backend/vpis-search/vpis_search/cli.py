"""Command line, for testing on the server:
    vpis-search test                              connection and the Excel
    vpis-search search [WORDS] [--state with_psm] [--status "CODE 3"] [--min-days 31] ...
    vpis-search check [--rule date] [--limit 50]
"""

from __future__ import annotations

import argparse
import sys

from . import check as checker
from . import search as searcher
from .config import get_settings
from .register import STATES
from .service import VpisFile


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="vpis-search")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("test")
    ps = sub.add_parser("search")
    ps.add_argument("query", nargs="*")
    ps.add_argument("--state", default="", choices=["", *STATES])
    for name in ("status", "discipline", "responsible", "doc-class"):
        ps.add_argument(f"--{name}", default="")
    for name in ("min-days", "sent-from", "sent-to"):
        ps.add_argument(f"--{name}", type=int, default=0)
    ps.add_argument("--late", action="store_true")
    ps.add_argument("--limit", type=int, default=30)
    pc = sub.add_parser("check")
    pc.add_argument("--rule", default="", choices=["", *checker.RULES])
    pc.add_argument("--limit", type=int, default=10)
    args = vars(p.parse_args(argv))

    cmd, limit = args.pop("cmd"), args.pop("limit", 0)
    f = VpisFile(get_settings())
    try:
        reg = f.load()
    except Exception as exc:
        print(f"فایل خوانده نشد: {f.reader.describe()} / {f.s.vpis_master}\n{type(exc).__name__}: {exc}")
        return 1
    if cmd == "test":
        print(f"OK  {f.reader.describe()}\nOK  {len(reg.documents)} مدرک، {reg.trip_blocks} ستون رفت‌وبرگشت")
    elif cmd == "search":
        args["query"] = " ".join(args["query"])
        docs = searcher.search(reg, f.today(), **args)
        print(searcher.empty_columns_fa(reg, args["late"], args["responsible"])
              or searcher.summary_fa(docs, f.today(), limit, args["late"]))
    else:
        issues = [i for i in checker.check(reg, f.today()) if args["rule"] in ("", i.rule)]
        print(checker.summary_fa(reg, issues, limit))
    print(f.source_fa())
    return 0


if __name__ == "__main__":
    sys.exit(main())
