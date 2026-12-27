#!/usr/bin/env python3
"""Original handoff-pack tool for the video-replica-four-options skill.

Two commands, standard library + ffmpeg/ffprobe only:

  inspect <video> [--out DIR]
      Probe the source (size, fps, frames, duration, audio) and extract
      a contact sheet plus scene-cut candidates, so a plan can be written
      from measured facts instead of guesses.

  build <plan.json> [--out FILE.zip]
      Validate a plan and bundle a handoff ZIP: start note, agent rules,
      source + reference media, per-segment prompts, timeline/dialogue/
      edges JSON, representative frames, and SHA256 checksums.

Written from scratch for this repository (MIT). The workflow idea --
segment, test the hardest part first, approve, then finish -- was
inspired by the muse-swap project; no code is taken from it.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

MAX_PACK_BYTES = 25_000_000
PROMPT_TARGET_CHARS = 1_000
PROMPT_HARD_CHARS = 4_000

AGENT_RULES = """# Handoff rules

1. Read 00_START.txt, then timeline.json. Segment prompts live in segments/.
2. Identity comes from the face-swapped keyframe and the reference portrait,
   never from the original video person. Do not restore the original face.
3. The original segment is motion/beat/cut reference only.
4. Render the test segment first. Wait for human approval before the rest.
5. Keep every preserve item unchanged; keepers (hands, bystanders, screens)
   are never recast.
6. Reuse the approved test clip when splicing; do not regenerate it.
7. If generation is blocked, stop and report. Do not retry unchanged.
"""


def run(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"command failed: {' '.join(cmd)}\n{proc.stderr[-800:]}")
    return proc.stdout


def probe(video: Path) -> dict:
    raw = run([
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_streams", "-show_format", str(video),
    ])
    data = json.loads(raw)
    v = next(s for s in data["streams"] if s["codec_type"] == "video")
    a = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    num, den = (int(x) for x in v["avg_frame_rate"].split("/"))
    fps = num / den if den else 0
    duration = float(data["format"]["duration"])
    frames = int(v.get("nb_frames") or round(duration * fps))
    return {
        "file": video.name,
        "width": v["width"],
        "height": v["height"],
        "fps": round(fps, 3),
        "frames": frames,
        "duration_s": round(duration, 3),
        "video_codec": v["codec_name"],
        "audio_codec": a["codec_name"] if a else None,
    }


def scene_cuts(video: Path, fps: float) -> list:
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-i", str(video),
         "-filter:v", "select='gt(scene,0.25)',showinfo",
         "-f", "null", "-"],
        capture_output=True, text=True,
    )
    cuts = []
    for line in proc.stderr.splitlines():
        if "showinfo" in line and "pts_time:" in line:
            t = float(line.split("pts_time:")[1].split()[0])
            cuts.append({"time_s": round(t, 3), "frame": round(t * fps)})
    return cuts


def cmd_inspect(args) -> int:
    video = Path(args.video)
    if not video.exists():
        raise SystemExit(f"not found: {video}")
    out = Path(args.out or (video.stem + "_inspect"))
    out.mkdir(parents=True, exist_ok=True)
    info = probe(video)
    info["cut_candidates"] = scene_cuts(video, info["fps"])
    # Contact sheet: one frame every second, tiled.
    run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(video),
         "-vf", "fps=1,scale=320:-1,tile=6x6:margin=4:padding=4",
         "-frames:v", "1", str(out / "contact_sheet.jpg"), "-y"])
    (out / "inspect.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False, indent=2))
    print(f"contact sheet: {out / 'contact_sheet.jpg'}")
    return 0


def segment_prompt(plan: dict, idx: int, seg: dict) -> str:
    cast_lines = []
    for key, person in plan.get("cast", {}).items():
        cast_lines.append(f"- {key}: {person.get('to', '')} (reference: {person.get('image', '')})")
    shots = [s for s in plan.get("shots", [])
             if s["start"] >= seg["input"][0] and s["end"] <= seg["input"][1]]
    shot_lines = [f"- frames {s['start']}-{s['end']}: {s['action']}" for s in shots]
    edge_lines = [f"- frames {e['start']}-{e['end']} KEEP: {e.get('visible', '')}; {e.get('instruction', '')}"
                  for e in plan.get("edges", [])
                  if e["start"] < seg["input"][1] and e["end"] > seg["input"][0]]
    parts = [
        f"Task: {plan.get('task', '')}",
        f"Segment G{idx:02d}, source frames {seg['input'][0]}-{seg['input'][1]}.",
        "Identity: use the face-swapped keyframe and reference portrait as the "
        "only identity standard. The original video person must not reappear.",
        "Cast:", *cast_lines,
        f"Preserve: {plan.get('preserve', '')}",
        f"Direction: {seg.get('direction', '')}",
        "Shots:", *shot_lines,
    ]
    if edge_lines:
        parts += ["Keepers:", *edge_lines]
    if plan.get("notes"):
        parts.append(f"Notes: {plan['notes']}")
    return "\n".join(parts) + "\n"


def extract_frame(video: Path, frame: int, fps: float, dest: Path):
    run(["ffmpeg", "-nostdin", "-loglevel", "error",
         "-ss", str(frame / fps), "-i", str(video),
         "-frames:v", "1", "-q:v", "3", str(dest), "-y"])


def cmd_build(args) -> int:
    plan_path = Path(args.plan)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    base = plan_path.parent
    video = base / plan["video"]
    if not video.exists():
        raise SystemExit(f"source video not found: {video}")
    info = probe(video)
    segments = plan.get("segments", [])
    if not segments:
        raise SystemExit("plan has no segments")
    for i, seg in enumerate(segments, 1):
        if not (0 <= seg["input"][0] < seg["input"][1] <= info["frames"]):
            raise SystemExit(f"segment G{i:02d} frame range out of bounds: {seg['input']}")

    stage = base / "_pack_stage"
    if stage.exists():
        shutil.rmtree(stage)
    (stage / "segments").mkdir(parents=True)
    (stage / "media").mkdir()
    (stage / "frames").mkdir()
    (stage / "jobs").mkdir()

    shutil.copy2(video, stage / "media" / video.name)
    for person in plan.get("cast", {}).values():
        img = base / person.get("image", "")
        if img.exists():
            shutil.copy2(img, stage / "media" / img.name)
        else:
            print(f"warning: reference image missing: {img}", file=sys.stderr)

    prompts = {}
    for i, seg in enumerate(segments, 1):
        text = segment_prompt(plan, i, seg)
        prompts[f"G{i:02d}"] = len(text)
        if len(text) > PROMPT_HARD_CHARS:
            raise SystemExit(f"G{i:02d} prompt {len(text)} chars exceeds hard limit {PROMPT_HARD_CHARS}")
        if len(text) > PROMPT_TARGET_CHARS:
            print(f"warning: G{i:02d} prompt {len(text)} chars > target {PROMPT_TARGET_CHARS}",
                  file=sys.stderr)
        (stage / "segments" / f"G{i:02d}.txt").write_text(text, encoding="utf-8")
        mid = (seg["input"][0] + seg["input"][1]) // 2
        extract_frame(video, mid, info["fps"], stage / "frames" / f"G{i:02d}_mid.jpg")

    timeline = {"source": info, "shots": plan.get("shots", []),
                "segments": segments, "test": plan.get("test")}
    (stage / "timeline.json").write_text(
        json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    (stage / "dialogue.json").write_text(
        json.dumps(plan.get("dialogue", []), ensure_ascii=False, indent=2), encoding="utf-8")
    (stage / "edges.json").write_text(
        json.dumps(plan.get("edges", []), ensure_ascii=False, indent=2), encoding="utf-8")
    (stage / "plan.json").write_text(
        json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    (stage / "AGENTS.md").write_text(AGENT_RULES, encoding="utf-8")
    start = (
        f"Task: {plan.get('task', '')}\n"
        f"Source: {info['width']}x{info['height']} {info['fps']}fps "
        f"{info['frames']} frames {info['duration_s']}s\n"
        f"Segments: {len(segments)}; test first: {plan.get('test', 'G01')}"
        f" ({plan.get('reason', 'hardest segment')})\n"
        "Keyframe first: swap the face on a representative frame before "
        "generating, lock identity there, then render the test segment.\n"
    )
    (stage / "00_START.txt").write_text(start, encoding="utf-8")

    sums = []
    for path in sorted(stage.rglob("*")):
        if path.is_file():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            sums.append(f"{digest}  {path.relative_to(stage)}")
    (stage / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")

    out = Path(args.out or (plan_path.stem + "_handoff.zip"))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(stage))
    shutil.rmtree(stage)
    size = out.stat().st_size
    print(f"built {out} ({size} bytes, {len(sums) + 1} files)")
    print(f"prompt chars: {prompts}")
    if size > MAX_PACK_BYTES:
        print(f"warning: pack exceeds {MAX_PACK_BYTES} bytes", file=sys.stderr)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_inspect = sub.add_parser("inspect", help="probe video + contact sheet + cut candidates")
    p_inspect.add_argument("video")
    p_inspect.add_argument("--out")
    p_inspect.set_defaults(func=cmd_inspect)
    p_build = sub.add_parser("build", help="validate plan.json and bundle handoff ZIP")
    p_build.add_argument("plan")
    p_build.add_argument("--out")
    p_build.set_defaults(func=cmd_build)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
