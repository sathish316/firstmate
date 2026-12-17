"""Start the Jacksparrow gateway: python3 -m jacksparrow [--mock] [--home DIR]."""

import argparse
import sys

from .config import Settings


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python3 -m jacksparrow",
        description="Voice and text front end for a firstmate home.")
    parser.add_argument("--mock", action="store_true",
                        help="run with no API keys: scripted front desk, browser speech")
    parser.add_argument("--home", help="firstmate home (default: FM_HOME or this repository)")
    parser.add_argument("--host", help="bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, help="port (default 8787)")
    parser.add_argument("--check", action="store_true",
                        help="print the resolved configuration and exit")
    args = parser.parse_args(argv)

    settings = Settings(home=args.home, mock=args.mock)
    if args.host:
        settings.host = args.host
    if args.port:
        settings.port = args.port

    if args.check:
        import json
        print(json.dumps(dict(settings.describe(), problems=settings.problems()), indent=2))
        return 0
    problems = settings.problems()
    if problems:
        for problem in problems:
            print("jacksparrow: " + problem, file=sys.stderr)
        return 2

    try:
        from aiohttp import web
    except ImportError:
        print("jacksparrow: aiohttp is missing; run "
              "python3 -m pip install -r jacksparrow/requirements.txt", file=sys.stderr)
        return 2
    from .server import build_app

    app = build_app(settings)
    gateway = app["gateway"]
    url = "http://{}:{}/".format(
        "localhost" if settings.host in ("127.0.0.1", "::1") else settings.host, settings.port)
    if gateway.token:
        url += "?token=" + gateway.token
    print("Jacksparrow is listening at " + url, flush=True)
    print("  firstmate home: {}".format(settings.home), flush=True)
    print("  engines: {}".format(", ".join(
        name for name, e in settings.engines().items() if e["available"])), flush=True)
    web.run_app(app, host=settings.host, port=settings.port, print=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
