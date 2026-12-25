"""Remove local identity and credentials before constructing public report text.

The browser requests a prefilled issue URL before anyone submits the issue.
Keep this boundary independent of Tk so every report serializer can use it.
"""
from __future__ import annotations

import os
import re
import ipaddress
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


_VERSION_LINE = re.compile(r"(?i)\.(?:dll|exe|asi|addon\d*)\b|\b(?:version|dlss|dlssg|dlssd|xess|xell|fsr|reshade|optiscaler)\b")
_VERSION_AFTER = re.compile(r"(?i)(?:\.(?:dll|exe|asi|addon\d*)|\bversion|\b(?:dlss|xess|xell|fsr|reshade|optiscaler)[^\n:/@]{0,40}"
                            r"|\d ->)[\s\"'(:=v]*$")


def public_text(value, paths=()) -> str:
    """Keep diagnostic messages while removing common private path/URL data."""
    text = str(value or "")
    roots = [str(p) for p in paths if p]
    roots += [os.environ.get(key, "") for key in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA")]
    roots.append(str(Path.home()))
    for root in sorted(set(filter(None, roots)), key=len, reverse=True):
        # Tracebacks may double their backslashes; normalize only for matching.
        pattern = re.escape(root.replace("\\", "/")).replace("/", r"[\\/]+")
        text = re.sub(pattern, "<local>", text, flags=re.IGNORECASE)

    # A report may quote paths from another account or a previous machine.
    text = re.sub(r'(?<![\w])(?:[A-Za-z]:[\\/]+|\\\\)[^\r\n\'"`<>|]+', "<path>", text)
    text = re.sub(r'(?<![:/\w])/(?:home|Users|mnt|media|Volumes)/[^\r\n\'"`<>|]+', "<path>", text)
    user = os.environ.get("USERNAME", "")
    if user:
        text = re.sub(r"(?<![\w])" + re.escape(user) + r"(?![\w])", "<user>", text, flags=re.IGNORECASE)

    def public_url(match):
        try:
            parsed = urlsplit(match.group())
            host = parsed.hostname or ""
            try:
                ipaddress.ip_address(host)
                host = "<ip>"
            except ValueError:
                pass
            # Query strings and fragments can carry signed links or account tokens.
            return urlunsplit((parsed.scheme, host, parsed.path, "", ""))
        except ValueError:
            return "<url>"

    text = re.sub(r'https?://[^\s<>`"\']+', public_url, text, flags=re.IGNORECASE)
    text = re.sub(r"\b[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", "<email>", text)
    def public_ipv4(match):
        # File versions have the same four parts: 310.8.0.0 is no address, and
        # neither is the 2.0.2.68 of "libxess.dll 2.0.2.68" or "1.3.0 -> 2.0.2.68".
        try:
            address = ipaddress.IPv4Address(match.group())
        except ValueError:
            return match.group()
        line = text[text.rfind("\n", 0, match.start()) + 1:match.start()][-60:]
        rest = text[match.end():match.end() + 5]
        if address.is_global and rest[:1] != ":" and (_VERSION_AFTER.search(line) or (
                re.match(r"\s*->\s", rest) and _VERSION_LINE.search(line))):
            return match.group()
        return "<ip>"
    text = re.sub(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])", public_ipv4, text)
    def public_ipv6(match):
        try:
            ipaddress.IPv6Address(match.group())
            return "<ip>"
        except ValueError:
            return match.group()
    text = re.sub(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,}[0-9A-Fa-f:.]*(?![\w:])", public_ipv6, text)
    # launch options: -password hunter2
    text = re.sub(r"(?i)(?<![\w-])(--?(?:password|passwd|pass|pwd|token|auth|login|username|user|account)[ =:]+)"
                  r"(?!-)[^\s'\"<>]+", r"\1<redacted>", text)
    text = re.sub(r"(?i)(authorization\s*:\s*bearer\s+|(?:api[_-]?key|(?:access[_-]?)?token|password|secret)\s*[=:]\s*)[^\s'\"<>]+", r"\1<redacted>", text)
    return text
