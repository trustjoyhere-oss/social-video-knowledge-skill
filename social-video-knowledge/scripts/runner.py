#!/usr/bin/env python3
"""Stable skill entry point, analogous to the reference ZIP's runner.py."""
import sys
sys.dont_write_bytecode = True
from video_skill import main

if __name__ == "__main__":
    raise SystemExit(main())
