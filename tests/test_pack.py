#!/usr/bin/env python3
"""Smoke test: synthesize a tiny video, inspect it, build a handoff pack."""

import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT / "scripts" / "pack.py"


def run(*cmd, cwd=None):
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        run("ffmpeg", "-nostdin", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10:duration=2",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-shortest", str(tmp / "source.mp4"), "-y")
        run("ffmpeg", "-nostdin", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=red:size=64x64:duration=0.1",
            "-frames:v", "1", str(tmp / "ref_face.jpg"), "-y")

        out = run(sys.executable, str(PACK), "inspect", str(tmp / "source.mp4"),
                  "--out", str(tmp / "inspect"))
        info = json.loads(out[: out.rindex("}") + 1])
        assert info["width"] == 320 and info["frames"] == 20, info
        assert (tmp / "inspect" / "contact_sheet.jpg").exists()

        plan = {
            "task": "swap face only",
            "video": "source.mp4",
            "preserve": "everything else",
            "cast": {"A": {"from": "original", "image": "ref_face.jpg", "to": "reference face"}},
            "shots": [{"start": 0, "end": 20, "main": ["A"], "action": "wave",
                       "risk": "drift", "qc": "face matches"}],
            "edges": [],
            "dialogue": [],
            "segments": [{"input": [0, 20], "keep": [0, 20],
                          "direction": "do not restore original face", "join": "single"}],
            "test": "G01",
            "reason": "only segment",
            "notes": "",
        }
        (tmp / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        run(sys.executable, str(PACK), "build", str(tmp / "plan.json"),
            "--out", str(tmp / "handoff.zip"))
        with zipfile.ZipFile(tmp / "handoff.zip") as zf:
            names = set(zf.namelist())
        for expected in ("00_START.txt", "AGENTS.md", "timeline.json",
                         "segments/G01.txt", "media/source.mp4",
                         "media/ref_face.jpg", "SHA256SUMS"):
            assert expected in names, f"missing {expected}: {sorted(names)}"
    print("OK")


if __name__ == "__main__":
    main()
