import argparse
import sys
from pathlib import Path

import polars as pl

from pipeline.ingestion import read_dataset


def preview(argv):
    parser = argparse.ArgumentParser(description="Preview a Bronze dataset with Polars.")
    parser.add_argument("source", type=Path, help="Path to the input file")
    parser.add_argument("--sheet", help="Excel sheet name (default: first sheet)")
    args = parser.parse_args(argv)
    try:
        dataset = read_dataset(args.source, sheet_name=args.sheet)
        print(dataset.head(5).collect())
    except (OSError, ValueError, pl.exceptions.PolarsError) as exc:
        print(f"{args.source}: {exc}", file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in {"process", "serve"}:
        return preview(argv)
    command, *arguments = argv
    parser = argparse.ArgumentParser(prog=f"main.py {command}")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--root", type=Path, help="Override the workspace used for processing artifacts")
    if command == "serve":
        from dashboard import serve
        from pipeline.storage import ROOT

        parser.add_argument("--port", type=int, default=8765)
        parser.add_argument("--host", default="127.0.0.1", help="Interface to bind (default: 127.0.0.1)")
        args = parser.parse_args(arguments)
        serve(args.port, args.root or ROOT, args.config, args.host)
        return 0
    from pipeline.orchestrator import process_dataset
    from scoring.policy_loader import DOMAIN_NAMES
    from pipeline.storage import canonical

    parser.add_argument("sources", type=Path, nargs="+")
    parser.add_argument("--domain", choices=("auto", *DOMAIN_NAMES), default="auto", help="DTS scoring domain")
    args = parser.parse_args(arguments)
    try:
        result = process_dataset(args.sources, args.config, root=args.root, scoring_domain=args.domain)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(canonical(result))
    return 1 if result["status"] == "FAILED" else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())

