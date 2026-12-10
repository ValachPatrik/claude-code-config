"""Print scheme, host, port and path of each URL value in env files. Fail closed: a value that
does not parse as a URL with a scheme and a host prints nothing of itself."""

import re
import sys
from urllib.parse import urlsplit

LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def describe(value):
    value = value.strip().strip("'\"")
    try:
        parts = urlsplit(value)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9.+-]*", parts.scheme or ""):
        return None
    if not host or not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        return None
    path = parts.path if re.fullmatch(r"[A-Za-z0-9_./-]*", parts.path) else "<path hidden>"
    return f"{parts.scheme} {host} {port or ''} {path}".rstrip()


def main(paths):
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = LINE.match(line)
                if not m or "://" not in m.group(2):
                    continue
                shown = describe(m.group(2))
                print(f"{m.group(1)} {shown}" if shown else f"{m.group(1)} <not a URL>")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
