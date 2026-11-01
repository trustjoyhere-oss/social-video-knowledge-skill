#!/usr/bin/env python3
"""Single-video entry point. Supports Douyin/other URLs or a local file.

Produces a pending transcript record, not a fabricated AI summary. Full commands
are available in runner.py. The workspace must already have been initialized.
"""
import argparse
import sys
sys.dont_write_bytecode = True
from video_skill import main

if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="导入单个视频/转写，等待宿主 AI 整理")
    parser.add_argument("source")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--asr-model", default="small")
    parser.add_argument("--language", default="zh")
    args = parser.parse_args()
    raise SystemExit(main(["--workspace", args.workspace, "ingest", args.source,
                          "--asr-model", args.asr_model, "--language", args.language]))
