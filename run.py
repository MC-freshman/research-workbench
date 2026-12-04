#!/usr/bin/env python3
"""科研研究工作台启动器：python run.py [--check] [--port 8765] [--data-dir ./projects]"""
import sys

from app.server import main

if __name__ == "__main__":
    sys.exit(main())
