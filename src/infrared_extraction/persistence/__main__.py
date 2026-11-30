from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from infrared_extraction.paths import resource_root

import mysql.connector

from .staging import import_candidate_run, initialize_staging


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize and load the permissive MySQL candidate store.")
    parser.add_argument("command", choices=["init", "import"])
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--host", default=os.getenv("INFRARED_MYSQL_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("INFRARED_MYSQL_PORT", "3306")))
    parser.add_argument("--user", default=os.getenv("INFRARED_MYSQL_USER", "root"))
    args = parser.parse_args()
    password = os.getenv("INFRARED_MYSQL_PASSWORD")
    if password is None:
        raise SystemExit("Set INFRARED_MYSQL_PASSWORD in the environment")
    connection = mysql.connector.connect(host=args.host, port=args.port, user=args.user, password=password)
    try:
        if args.command == "init":
            root = resource_root()
            initialize_staging(connection, root / "infrastructure" / "mysql" / "staging_schema_mysql.sql")
            print("infrared_staging initialized")
        else:
            if args.run_dir is None:
                raise SystemExit("--run-dir is required for import")
            print(json.dumps(import_candidate_run(connection, args.run_dir), ensure_ascii=False))
    finally:
        connection.close()


if __name__ == "__main__":
    main()
