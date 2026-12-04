#!/usr/bin/env python3
"""统一 CLI 入口：python entry.py health | init-project | list-projects | put | get | export | audit"""
import sys

from app.cli import main

if __name__ == "__main__":
    sys.exit(main())
