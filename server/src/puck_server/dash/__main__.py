"""The dashboard's token, on the machine Puck runs on (tools/puck dash runs this over ssh, and keeps what it prints in
~/.config/puck/dashboard-token on the laptop):

    python -m puck_server.dash token        the token (made the first time)
    python -m puck_server.dash new-token    a new one: every browser signed in with the old one is signed out
"""

import sys

from ..config import DATA_DIR
from .auth import Keys


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    keys = Keys(DATA_DIR)
    if args == ["token"]:
        print(keys.token())
        return 0
    if args == ["new-token"]:
        keys.new_token()
        print(keys.token())
        return 0
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
