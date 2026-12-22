"""Command line entry point for an ordinary DTS processing run."""

import argparse
import sys
from pathlib import Path

from .orchestrator import process_dataset
from .collection import folder_inputs
from .storage import canonical, read_config


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", nargs="+", type=Path)
    source.add_argument("--folder", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--root", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.folder:
            config = read_config(args.config)
            files = folder_inputs(args.folder, config.get("import", {}).get("allowed_folders", []),
                                  config["limits"]["archive_members"])
        else:
            files = args.input
        result = process_dataset(files, args.config, root=args.root)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(canonical(result))
    return int(result["status"] == "FAILED")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())

