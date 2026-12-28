"""Command line:
    dcc-filing check                  test the connection to the file share
    dcc-filing list ours|vendor
    dcc-filing plan ours                 the numbered list, to pick from
    dcc-filing plan ours 1 3 | all [--separate | --together] [--allow-duplicate]
    dcc-filing plan vendor
    dcc-filing apply PLAN_ID
"""

from __future__ import annotations

import argparse
import getpass
import sys

from . import executor, planner
from .config import get_settings
from .storage import make_storage, walk_files


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="dcc-filing")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    pl = sub.add_parser("list"); pl.add_argument("source", choices=["ours", "vendor"])
    pp = sub.add_parser("plan"); pp.add_argument("source", choices=["ours", "vendor"])
    pp.add_argument("select", nargs="*", help="شماره‌ها از فهرست، شماره مدرک، یا all")
    how = pp.add_mutually_exclusive_group()
    how.add_argument("--separate", dest="together", action="store_false", default=None,
                     help="هر مدرک یک ترنسمیتال جدا")
    how.add_argument("--together", dest="together", action="store_true", default=None,
                     help="همه در یک ترنسمیتال")
    pp.add_argument("--allow-duplicate", action="store_true")
    pa = sub.add_parser("apply"); pa.add_argument("plan_id")
    pa.add_argument("--yes", action="store_true", help="بدون پرسش")
    args = p.parse_args(argv)

    s = get_settings()
    st = make_storage(s)

    if args.cmd == "check":
        print("root:", st.describe())
        for name in (s.folder_basics, s.folder_ours_inputs, s.folder_vendor_inputs,
                     s.folder_outgoing, s.folder_received, s.folder_log):
            print(f"  {'OK ' if st.isdir(name) else '-- '} {name}")
        return 0

    if args.cmd == "list":
        if args.source == "ours":
            print(planner.list_ours(st, s)["summary"])
            return 0
        for e in walk_files(st, s.folder_vendor_inputs):
            print(f"{e.size:>12}  {e.path}")
        return 0

    if args.cmd == "plan" and args.source == "ours" and not args.select:
        print(planner.list_ours(st, s)["summary"])
        print("\nمثال: dcc-filing plan ours 1 3")
        return 0

    if args.cmd == "plan":
        plan = (planner.plan_ours(st, s, args.select, args.allow_duplicate, args.together)
                if args.source == "ours" else planner.plan_vendor(st, s))
        planner.save_plan(plan, s)
        print(plan.summary_fa())
        return 0

    if args.cmd == "apply":
        plan = planner.load_plan(args.plan_id, s)
        print(plan.summary_fa())
        if not args.yes and input("اجرا شود؟ (y/n) ").strip().lower() != "y":
            print("لغو شد.")
            return 1
        try:
            plan = executor.apply(plan, st, s, user=getpass.getuser())
        except executor.PlanError as exc:
            print(exc)
            return 2
        print(executor.result_fa(plan))
        return 0 if plan.status == "applied" else 3
    return 1


if __name__ == "__main__":
    sys.exit(main())
