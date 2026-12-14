"""Add a company from a file: python -m invoice_matching company.json"""

import json
import os
import sys
from pathlib import Path

from . import company
from .store import Store


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    store = Store(os.environ["DATABASE_URL"])
    store.prepare()
    with store.system() as db:
        _, passwords = company.add(db, json.loads(Path(sys.argv[1]).read_text("utf8")))
    store.pool.close()
    print("These passwords are shown once:")
    for email, password in passwords.items():
        print(f"  {email}  {password}")


if __name__ == "__main__":
    main()
