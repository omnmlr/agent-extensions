"""Run detached wheel fixtures and summarize actual optional-media coverage."""

import argparse
import json
import shutil
import sys
import unittest

_MEDIA_PREFIX = ("test_perception.RealMediaTests.", "test_perception_regions.ScreenshotTests.")


class Result(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = set()

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.add(test.id())


def test_ids(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from test_ids(item)
        else:
            yield item.id()


def run(suite, *, require_media=False):
    # unittest clears suite contents while running it. Record selection first.
    selected = list(test_ids(suite))
    media_ids = {name for name in selected if name.startswith(_MEDIA_PREFIX)}
    result = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(suite)
    media_passed = len(media_ids & result.passed)
    media_ok = bool(media_ids) and media_passed == len(media_ids)
    print(json.dumps({
        "tests_selected": len(selected),
        "tests_run": result.testsRun,
        "passed": len(result.passed),
        "skipped": len(result.skipped),
        "errors": len(result.errors),
        "failures": len(result.failures),
        "expected_failures": len(result.expectedFailures),
        "unexpected_successes": len(result.unexpectedSuccesses),
        "real_media_required": require_media,
        "real_media_selected": len(media_ids),
        "real_media_passed": media_passed,
    }), flush=True)
    if require_media and not media_ok:
        print("Required media coverage incomplete: every real-media fixture must pass.",
              file=sys.stderr)
    return 0 if result.wasSuccessful() and (not require_media or media_ok) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-media", action="store_true")
    options = parser.parse_args(argv)
    if options.require_media:
        missing = [name for name in ("ffmpeg", "ffprobe") if not shutil.which(name)]
        if missing:
            print("Required media executables are missing from PATH: " + ", ".join(missing),
                  file=sys.stderr)
            return 2
    return run(unittest.defaultTestLoader.discover("tests"), require_media=options.require_media)


if __name__ == "__main__":
    raise SystemExit(main())
