#!/usr/bin/env python
"""사용법: work/venv/bin/python pipeline/bit.py [analyze|ocr|reparse|cluster|review|build|all] """
import argparse, sys
sys.path.insert(0, __file__.rsplit("/", 1)[0])

ap = argparse.ArgumentParser()
ap.add_argument("step", choices=["analyze", "refine", "ocr", "tagfind", "reparse", "cluster", "review", "build", "all"])
ap.add_argument("--asset-base", default="", help="사진을 별도 저장소에 올릴 때의 주소")
ap.add_argument("--no-browser", action="store_true")
ap.add_argument("--port", type=int, default=8765)
a = ap.parse_args()

if a.step in ("analyze", "all"):
    import analyze; analyze.run()
if a.step in ("refine", "all"):
    import refine; refine.run()
if a.step in ("ocr", "all"):
    import tags; tags.run()
if a.step in ("tagfind", "all"):
    import tagfind; tagfind.run()
if a.step in ("reparse", "tagfind", "all"):
    import tags; tags.reparse()
if a.step in ("cluster", "all", "reparse", "tagfind"):
    import cluster; cluster.run()
if a.step == "review":
    import review; review.run(a.port, not a.no_browser)
if a.step == "build":
    import build; build.run(a.asset_base)
