"""Run an evidence command directly, without modifying the local runtime."""

import argparse
import json

from . import register


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        self.exit(2, '{"error":"Invalid arguments.","exit_code":2}\n')


def main():
    parser = Parser(prog="python -m agent_extensions.evidence")
    register(parser.add_subparsers(required=True))
    args = parser.parse_args()
    try:
        result = args.handler(args)
    except ValueError as exc:
        result = {"error": str(exc), "exit_code": 2}
    print(json.dumps(result, allow_nan=False, sort_keys=True))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
