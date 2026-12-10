"""PyInstaller entry point for openphonebackup-cli.exe (console)."""

import sys

from openphonebackup.cli import main

if __name__ == "__main__":
    sys.exit(main())
