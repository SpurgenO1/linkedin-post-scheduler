"""Command-line interface. Run `linkedin-scheduler --help` (or `python -m linkedin_scheduler --help`)."""

from __future__ import annotations

import argparse
import logging
import sys
import textwrap
from pathlib import Path

from . import auth
from .api import APIError, LinkedInClient, LinkedInError
from .config import ALLOWED_IMAGE_SUFFIXES, MAX_ATTEMPTS, MAX_IMAGES, Config, ConfigError, load_config
from .little_text import PostValidationError, linkedin_length, validate_post_text
from .storage import STATUSES, PostImage, Store
from .timeutil import format_local, parse_when, utc_now
from .worker import run_due, worker_loop

EXIT_OK, EXIT_USER_ERROR, EXIT_AUTH = 0, 1, 2


class UsageError(Exception):
    pass


# --- commands ---------------------------------------------------------------

def cmd_login(args: argparse.Namespace, cfg: Config, store: Store) -> int:
    cfg.require_credentials()
    print("Opening LinkedIn in your browser. If it doesn't open, visit this URL:\n", flush=True)
    rec = auth.login(cfg, store, on_url=lambda url: print(f"  {url}\n"), open_browser=not args.no_browser)
    print(f"Logged in as {rec.name or '(no name returned)'}  [{rec.author_urn}]")
    print(f"Access token expires {format_local(rec.expires_at)}.")
    if rec.refresh_token:
        print(f"Refresh token stored (expires {format_local(rec.refresh_token_expires_at)}); renewal is automatic.")
    else:
        print("No refresh token (normal without Marketing Developer Platform access): "
              "run `login` again before the expiry date.")
    return EXIT_OK


def _validate_image(path_str: str) -> Path:
    path = Path(path_str).expanduser().resolve()
    if not path.is_file():
        raise UsageError(f"Image not found: {path}")
    if path.suffix.lower() not in ALLOWED_IMAGE_SUFFIXES:
        raise UsageError(f"Image must be one of {', '.join(ALLOWED_IMAGE_SUFFIXES)}; got {path.name}")
    if path.stat().st_size == 0:
        raise UsageError(f"Image is empty: {path}")
    return path


def read_post_file(path_str: str) -> str:
    """Read post text from a file. utf-8-sig accepts files saved with or without a BOM."""
    path = Path(path_str).expanduser()
    if not path.is_file():
        raise UsageError(f"Text file not found: {path.resolve()}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise UsageError(
            f"{path.name} isn't UTF-8. In Notepad: File > Save as > Encoding: UTF-8, then try again."
        ) from None
    return text.replace("\r\n", "\n").strip()


def _post_text(args: argparse.Namespace) -> str:
    if args.file and args.text:
        raise UsageError("Give the post text OR --file, not both.")
    if args.file:
        return read_post_file(args.file)
    if args.text:
        return args.text
    raise UsageError('Give the post text in quotes, or --file post.txt')


def cmd_add(args: argparse.Namespace, cfg: Config, store: Store) -> int:
    text = _post_text(args)
    validate_post_text(text)               # 3000-char limit enforced here, before queueing
    publish_at = parse_when(args.at)
    image_args = args.image or []
    alt_args = args.alt or []
    if len(alt_args) > len(image_args):
        raise UsageError("Give one --alt per --image (in the same order).")
    if len(image_args) > MAX_IMAGES:
        raise UsageError(f"At most {MAX_IMAGES} images per post.")
    images = [PostImage(str(_validate_image(path)), alt_args[i] if i < len(alt_args) else None)
              for i, path in enumerate(image_args)]
    visibility = "CONNECTIONS" if args.connections_only else "PUBLIC"

    post_id = store.add_post(text, publish_at, visibility, images=images)
    names = ", ".join(Path(i.path).name for i in images)
    print(
        f"Queued post #{post_id} for {format_local(publish_at)} local "
        f"({visibility.lower()}, {linkedin_length(text)} chars"
        f"{f', images: {names}' if images else ''})."
    )
    # Echo exactly what was stored so mangled shell quoting is caught before it goes live.
    print("  ----- will be posted as -----")
    for line in text.split("\n"):
        print(f"  | {line}")
    print("  -----------------------------")
    if images and any(not i.alt for i in images):
        print("  Tip: add one --alt \"...\" per image so screen-reader users get a description.")

    rec = store.load_token()
    if rec is None:
        print("  Note: you're not logged in yet. Run `login` before this is due.")
    elif not rec.refresh_token and rec.expires_at <= publish_at:
        print(f"  Warning: your access token expires {format_local(rec.expires_at)}, before this "
              "post is due, and can't be refreshed. Run `login` again before then.")
    return EXIT_OK


def _one_line(text: str, width: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= width else flat[: width - 3] + "..."


def cmd_list(args: argparse.Namespace, cfg: Config, store: Store) -> int:
    posts = store.list_posts(args.status)
    if not posts:
        print("No posts" + (f" with status '{args.status}'." if args.status else "."))
        return EXIT_OK
    print(f"{'ID':>4}  {'STATUS':<10} {'PUBLISH AT (local)':<18} {'VIS':<5} {'TRIES':<5} TEXT")
    for p in posts:
        vis = "PUB" if p.visibility == "PUBLIC" else "CONN"
        img = f"[{len(p.images)} img] " if len(p.images) > 1 else "[img] " if p.images else ""
        tries = f"{p.attempts}/{MAX_ATTEMPTS}"
        print(f"{p.id:>4}  {p.status:<10} {format_local(p.publish_at):<18} {vis:<5} "
              f"{tries:<5} {img}{_one_line(p.text, 50)}")
        if p.status == "published" and p.post_urn:
            print(f"{'':>6}-> {p.post_urn} at {format_local(p.published_at)}")
        if p.status == "queued" and p.next_attempt_at:
            print(f"{'':>6}-> retrying at {format_local(p.next_attempt_at)}")
        if p.last_error and p.status in ("queued", "failed"):
            print(f"{'':>6}-> last error: {_one_line(p.last_error, 110)}")
    return EXIT_OK


def cmd_cancel(args: argparse.Namespace, cfg: Config, store: Store) -> int:
    if store.cancel(args.id):
        print(f"Cancelled post #{args.id}.")
        return EXIT_OK
    post = store.get_post(args.id)
    if post is None:
        raise UsageError(f"No post #{args.id}.")
    raise UsageError(f"Post #{args.id} is '{post.status}'; only queued posts can be cancelled.")


def _print_summary(summary) -> None:
    for post_id, urn in summary.published:
        print(f"Published #{post_id}: {urn}")
    for post_id, attempt, next_at, err in summary.retrying:
        print(f"Retrying #{post_id} at {format_local(next_at)} (attempt {attempt}/{MAX_ATTEMPTS} failed: {err})")
    for post_id, err in summary.failed:
        print(f"FAILED   #{post_id}: {err}")
    for post_id in summary.interrupted:
        print(f"FAILED   #{post_id}: interrupted mid-publish earlier; check your feed")


def cmd_run(args: argparse.Namespace, cfg: Config, store: Store) -> int:
    warning = auth.expiry_warning(store)
    if warning:
        print(f"Warning: {warning}", file=sys.stderr)
    summary = run_due(cfg, store)
    if summary.nothing_happened:
        print("Nothing due.")
    _print_summary(summary)
    if cfg.portfolio_dir:
        from . import portfolio
        try:
            result = portfolio.sync(cfg, store)
            if result and (result.added or result.removed or result.pushed or result.unpushed):
                print(f"Portfolio: +{len(result.added)} / -{len(result.removed)} update(s)"
                      + (", pushed to GitHub" if result.pushed else "")
                      + (f", {result.unpushed} commit(s) not pushed yet" if result.unpushed else ""))
        except portfolio.PortfolioError as exc:
            print(f"Portfolio not updated: {exc}", file=sys.stderr)
    return EXIT_USER_ERROR if (summary.failed or summary.interrupted) else EXIT_OK


def cmd_worker(args: argparse.Namespace, cfg: Config, store: Store) -> int:
    if args.interval < 5:
        raise UsageError("--interval must be at least 5 seconds")
    warning = auth.expiry_warning(store)
    if warning:
        logging.getLogger("linkedin_scheduler").warning(warning)
    try:
        worker_loop(cfg, store, args.interval)
    except KeyboardInterrupt:
        print("\nWorker stopped.")
    return EXIT_OK


def cmd_web(args: argparse.Namespace, cfg: Config, store: Store) -> int:
    try:
        from .web import serve  # imported lazily so the CLI works without Flask installed
    except ImportError as exc:
        raise UsageError(f"The web app needs Flask ({exc}). Run:  pip install -e .") from None
    from urllib.parse import urlparse
    if args.port == (urlparse(cfg.redirect_uri).port or 80):
        raise UsageError(f"Port {args.port} is reserved for the LinkedIn login redirect; pick another.")
    store.close()  # the web app opens its own connections per thread
    try:
        serve(cfg, port=args.port, open_browser=not args.no_browser,
              start_publisher=not args.no_publisher, interval=args.interval)
    except KeyboardInterrupt:
        print("\nStopped.")
    except OSError as exc:
        raise UsageError(f"Couldn't start on port {args.port} ({exc}). Try --port 8766.") from None
    return EXIT_OK


def cmd_whoami(args: argparse.Namespace, cfg: Config, store: Store) -> int:
    rec = auth.get_valid_token(cfg, store)
    info = LinkedInClient(rec.access_token, cfg.api_version).userinfo()
    live_urn = f"urn:li:person:{info.get('sub')}"
    print(f"Name:          {info.get('name', '-')}")
    print(f"Author URN:    {live_urn}")
    if live_urn != rec.author_urn:
        print(f"  Warning: stored author URN is {rec.author_urn}; run `login` to update it.")
    print(f"Token expires: {format_local(rec.expires_at)} local")
    print(f"Refresh token: {'yes, expires ' + format_local(rec.refresh_token_expires_at) if rec.refresh_token else 'no (re-run login before expiry)'}")
    print(f"Scopes:        {rec.scope or '-'}")
    print(f"Database:      {cfg.db_path}")
    return EXIT_OK


# --- parser & entry point ---------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linkedin-scheduler",
        description="Schedule posts to your own LinkedIn profile via the official Posts API.",
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    p = sub.add_parser("login", help="authorize this tool with LinkedIn (opens a browser)")
    p.add_argument("--no-browser", action="store_true", help="print the URL instead of opening it")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser(
        "add",
        help="queue a post",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            examples:
              add "Shipping v2 today." --at +2h
              add --file posts\\cert.txt --at "2026-11-27 09:30" --image posts\\cert.png --alt "My certificate"

            Use --file for anything with line breaks or double quotes: Windows
            PowerShell 5.1 silently cuts text at embedded double quotes."""),
    )
    p.add_argument("text", nargs="?", help="post text (max 3000 characters, emoji count as 2)")
    p.add_argument("--file", metavar="PATH", help="read the post text from a UTF-8 .txt file instead")
    p.add_argument("--at", required=True, metavar="WHEN",
                   help="+2h / +30m / +1d2h30m, or local time 'YYYY-MM-DD HH:MM'")
    p.add_argument("--image", metavar="PATH", action="append",
                   help="attach a .jpg/.png/.gif; repeat for several images (up to 9)")
    p.add_argument("--alt", metavar="TEXT", action="append",
                   help="description for each image, in the same order as --image")
    p.add_argument("--connections-only", action="store_true", help="visible to connections only (default: public)")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("list", help="show queued and past posts")
    p.add_argument("--status", choices=STATUSES)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("cancel", help="cancel a queued post")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_cancel)

    p = sub.add_parser("run", help="publish everything that's due, then exit (for cron/Task Scheduler)")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("worker", help="poll and publish until stopped")
    p.add_argument("--interval", type=float, default=30, metavar="SECONDS", help="poll interval (default 30)")
    p.set_defaults(func=cmd_worker)

    p = sub.add_parser("whoami", help="show the logged-in profile and token expiry")
    p.set_defaults(func=cmd_whoami)

    p = sub.add_parser("web", help="open the scheduler in your browser (also publishes while running)")
    p.add_argument("--port", type=int, default=8765, help="local port (default 8765)")
    p.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    p.add_argument("--no-publisher", action="store_true", help="UI only; don't publish from this process")
    p.add_argument("--interval", type=float, default=30, metavar="SECONDS", help="publish check interval (default 30)")
    p.set_defaults(func=cmd_web)
    return parser


def main(argv: list[str] | None = None) -> int:
    # Post text can contain emoji; don't crash on a console that can't show them.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S")
    cfg = load_config()
    store = Store(cfg.db_path)
    try:
        return args.func(args, cfg, store)
    except auth.AuthError as exc:
        print(f"\n*** AUTH ERROR ***\n{exc}\n", file=sys.stderr)
        return EXIT_AUTH
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return EXIT_AUTH
    except (UsageError, PostValidationError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_USER_ERROR
    except APIError as exc:
        if exc.status == 401:
            print(f"\n*** AUTH ERROR ***\nLinkedIn rejected the token (HTTP 401). {auth.RELOGIN_HINT}\n",
                  file=sys.stderr)
            return EXIT_AUTH
        print(f"LinkedIn API error: {exc}", file=sys.stderr)
        return EXIT_USER_ERROR
    except LinkedInError as exc:
        print(f"LinkedIn error: {exc}", file=sys.stderr)
        return EXIT_USER_ERROR
    finally:
        try:
            store.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
