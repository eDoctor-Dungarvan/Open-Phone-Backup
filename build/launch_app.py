"""PyInstaller entry point for OpenPhoneBackup.exe (windowed)."""

import sys

from openphonebackup.app import main

if __name__ == "__main__":
    sys.exit(main())
