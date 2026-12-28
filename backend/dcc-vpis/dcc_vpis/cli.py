"""Command line:
    dcc-vpis check                         connection, folders and the master Excel
    dcc-vpis plan [all|sent|received] [--tr TR]
    dcc-vpis apply PLAN_ID [--yes]
    dcc-vpis fit                           widen the columns of the present Excel (values stay)
    dcc-vpis doc DOCNO                     status of one document in the Excel
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys

from . import executor, planner
from .config import get_settings
from .master import Master
from .storage import make_storage


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="dcc-vpis")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    pp = sub.add_parser("plan")
    pp.add_argument("source", nargs="?", default="all", choices=["all", "sent", "received"])
    pp.add_argument("--tr")
    pa = sub.add_parser("apply"); pa.add_argument("plan_id")
    pa.add_argument("--yes", action="store_true", help="بدون پرسش")
    sub.add_parser("fit")
    pd = sub.add_parser("doc"); pd.add_argument("doc_no")
    args = p.parse_args(argv)

    s = get_settings()
    st = make_storage(s)

    if args.cmd == "check":
        print("root:", st.describe())
        for name in (s.folder_basics, s.folder_outgoing, s.folder_received):
            print(f"  {'OK ' if st.isdir(name) else '-- '} {name}")
        tpl = planner.find_template(st, s)
        print(f"  {'OK ' if tpl else '-- '} قالب: {tpl or 'در 00-BASICS پیدا نشد'}")
        path = planner.find_master(st, s)
        if planner.in_basics(s.vpis_master, s):
            print(f"  --  VPIS_MASTER داخل {s.folder_basics} است؛ آن را به ریشه ببر، مثلاً 921- VPIS.xlsx")
            return 1
        if not path:
            print(f"  ..  فایل VPIS ({s.vpis_master}) هنوز نیست؛ با اولین plan و apply از روی قالب ساخته می‌شود.")
            if not tpl:
                return 1
            path = tpl
        m = Master(st.read_bytes(path), s.vpis_sheet)
        print(f"  OK  {path}: {len(m.doc_rows)} مدرک، {len(m.layout.cycles)} ستون رفت‌وبرگشت، "
              f"{len(m.recorded_trs())} ترنسمیتال ثبت‌شده")
        missing = m.missing_columns()
        if missing:
            print(f"      این ستون‌ها در شیت نیست و در اولین اجرا بعد از آخرین سرستون اضافه می‌شوند: {'، '.join(missing)}")
        return 0

    if args.cmd == "plan":
        plan = planner.plan_update(st, s, args.source, args.tr)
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

    if args.cmd == "fit":
        try:
            backup = executor.refit(st, s)
        except executor.PlanError as exc:
            print(exc)
            return 2
        print(f"عرض ستون‌های {s.vpis_master} درست شد. نسخه پشتیبان: {backup}" if backup
              else "عرض ستون‌ها از قبل درست بود؛ چیزی عوض نشد.")
        return 0

    if args.cmd == "doc":
        path = planner.find_master(st, s)
        if not path:
            print("فایل VPIS هنوز ساخته نشده است.")
            return 1
        m = Master(st.read_bytes(path), s.vpis_sheet)
        row = m.find_row(args.doc_no)
        if row is None:
            print("این مدرک در اکسل جامع نیست.")
            return 1
        print(json.dumps(m.row_summary(row), ensure_ascii=False, indent=2, default=str))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
