#!/usr/bin/env python3
"""Serve `site/` on port 7293 with live reload and no caching.

It uses livereload because browser-sync's script injection corrupts multi-byte UTF-8 characters that straddle a 64 KB chunk boundary. livereload serves files byte for byte.

The pages ask for each font as WOFF2 first and take the OTF where there is none. Only `make woff2` writes the WOFF2 files, so one that is older than its OTF is of an earlier build, and the server answers that there is none.
"""

from pathlib import Path

from livereload import Server
from tornado.web import HTTPError, StaticFileHandler

ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = ROOT / "site"
PORT = 7293


def of_an_earlier_build(path: Path) -> bool:
    """Whether the file is a WOFF2 older than the OTF beside it."""
    otf = path.with_suffix(".otf")
    return (
        path.suffix == ".woff2"
        and path.is_file()
        and otf.is_file()
        and path.stat().st_mtime < otf.stat().st_mtime
    )


class NoCacheStaticHandler(StaticFileHandler):
    def validate_absolute_path(self, root: str, absolute_path: str) -> str | None:
        if of_an_earlier_build(Path(absolute_path)):
            raise HTTPError(404)
        return super().validate_absolute_path(root, absolute_path)

    def set_extra_headers(self, path: str) -> None:
        self.set_header("Cache-Control", "no-store")


def main() -> None:
    server = Server()
    server.SFH = NoCacheStaticHandler  # pyright: ignore[reportAttributeAccessIssue]
    server.watch(str(SITE_DIR / "**/*.html"))
    server.watch(str(SITE_DIR / "**/*.css"))
    server.watch(str(SITE_DIR / "**/*.otf"))
    server.watch(str(SITE_DIR / "**/*.js"))
    server.serve(
        root=str(SITE_DIR),
        port=PORT,
        open_url_delay=None,
        live_css=False,
    )


if __name__ == "__main__":
    main()
