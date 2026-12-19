"""SmartGrocer 3.0 - "is there a newer version?" check (Phase 9).

Nothing is downloaded or installed automatically: a till that updates
itself mid-day could stop a sale. The check only reads a small text file
the shop chooses (Settings: update_url), for example a file in the shop's
own GitHub repository, containing one line such as:

    3.0.1 https://example.com/SmartGrocer-Setup-3.0.1.exe

and tells the Owner when that version is newer than the one running. The
installer is then run by hand, after a backup, on a quiet day.
"""

from __future__ import annotations

import urllib.request

from . import __version__


def parse_version(v: str) -> tuple[int, ...]:
    parts = []
    for p in (v or "0").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits or 0))
    return tuple(parts + [0] * (3 - len(parts)))[:3]


def is_newer(candidate: str, current: str = __version__) -> bool:
    return parse_version(candidate) > parse_version(current)


def parse_manifest(text: str) -> tuple[str, str]:
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip() and not ln.startswith("#")), "")
    version, _, link = line.partition(" ")
    if not version:
        raise ValueError("The update file is empty.")
    return version, link.strip()


def check(url: str, timeout: float = 5.0) -> dict:
    """{"current", "latest", "newer", "link"}; raises ValueError with a
    plain message when the file can't be read."""
    if not url or not url.lower().startswith(("https://", "http://")):
        raise ValueError("No update address is set. Updates are installed by hand from the installer file.")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:   # noqa: S310 - shop-chosen URL
            text = r.read(4096).decode("utf-8", "replace")
    except OSError as e:
        raise ValueError(f"Couldn't reach the update address: {e}") from None
    latest, link = parse_manifest(text)
    return {"current": __version__, "latest": latest, "newer": is_newer(latest), "link": link}
