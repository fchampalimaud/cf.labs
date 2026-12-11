"""
Batch video merger.

For each session folder found under a root directory, aligns the top and front
camera videos using per-frame camera timestamps (ms) and writes a merged MP4
side-by-side vertically, plus a CSV mapping output frames to source frames.

Session folder detection: a subfolder that contains both a *timestampstop.csv
and a *timestampsfront.csv file.
"""

import glob
import sys
import tkinter as tk
from tkinter import filedialog
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
from tqdm import tqdm


TARGET_FPS = 30.0


def find_session_folders(root: Path) -> list[Path]:
    sessions = []
    for d in sorted(root.rglob("*")):
        if not d.is_dir():
            continue
        has_top = bool(glob.glob(str(d / "*timestampstop.csv")))
        has_front = bool(glob.glob(str(d / "*timestampsfront.csv")))
        if has_top and has_front:
            sessions.append(d)
    return sessions


def load_timestamps(path: str) -> np.ndarray:
    raw = np.loadtxt(path)
    return (raw - raw[0]) / 1000.0  # ms → seconds, zero-based


def latest_idx(time_s: np.ndarray, t: float) -> int:
    idx = np.searchsorted(time_s, t, side="right") - 1
    return int(np.clip(idx, 0, len(time_s) - 1))


def read_up_to(cap, current_idx: int, target_idx: int, last_frame: np.ndarray):
    frame = last_frame
    while current_idx < target_idx:
        ret, new_frame = cap.read()
        if not ret:
            break
        frame = new_frame
        current_idx += 1
    return current_idx, frame


def merge_session(session_dir: Path, session_bar: tqdm) -> None:
    top_ts_path = glob.glob(str(session_dir / "*timestampstop.csv"))
    front_ts_path = glob.glob(str(session_dir / "*timestampsfront.csv"))
    top_vid_path = glob.glob(str(session_dir / "*top*.avi"))
    front_vid_path = glob.glob(str(session_dir / "*front*.avi"))

    missing = []
    if not top_ts_path:    missing.append("*timestampstop.csv")
    if not front_ts_path:  missing.append("*timestampsfront.csv")
    if not top_vid_path:   missing.append("*top*.avi")
    if not front_vid_path: missing.append("*front*.avi")
    if missing:
        print(f"  [SKIP] {session_dir.name}: missing {', '.join(missing)}")
        return

    top_time_s = load_timestamps(top_ts_path[0])
    front_time_s = load_timestamps(front_ts_path[0])
    n_top, n_front = len(top_time_s), len(front_time_s)
    max_t = max(top_time_s[-1], front_time_s[-1])
    n_steps = int(max_t * TARGET_FPS) + 1

    cap_top = cv2.VideoCapture(top_vid_path[0])
    cap_front = cv2.VideoCapture(front_vid_path[0])

    w_top   = int(cap_top.get(cv2.CAP_PROP_FRAME_WIDTH))
    h_top   = int(cap_top.get(cv2.CAP_PROP_FRAME_HEIGHT))
    w_front = int(cap_front.get(cv2.CAP_PROP_FRAME_WIDTH))
    h_front = int(cap_front.get(cv2.CAP_PROP_FRAME_HEIGHT))

    max_w     = max(w_top, w_front)
    merged_h  = h_top + h_front
    off_x_top   = (max_w - w_top)   // 2
    off_x_front = (max_w - w_front) // 2

    out_video_path = str(session_dir / "merged_video.mp4")
    out_csv_path   = str(session_dir / "merged_frameindex.csv")

    fourcc    = cv2.VideoWriter_fourcc(*"mp4v")
    out_video = cv2.VideoWriter(out_video_path, fourcc, TARGET_FPS, (max_w, merged_h))

    curr_idx_top   = -1
    curr_idx_front = -1
    frame_top   = np.zeros((h_top,   w_top,   3), dtype=np.uint8)
    frame_front = np.zeros((h_front, w_front, 3), dtype=np.uint8)

    records = []
    session_bar.reset(total=n_steps)
    session_bar.set_description(f"  {session_dir.name}")

    for step in range(n_steps):
        t = step / TARGET_FPS
        idx_top   = latest_idx(top_time_s,   t)
        idx_front = latest_idx(front_time_s, t)

        curr_idx_top,   frame_top   = read_up_to(cap_top,   curr_idx_top,   idx_top,   frame_top)
        curr_idx_front, frame_front = read_up_to(cap_front, curr_idx_front, idx_front, frame_front)

        merged = np.zeros((merged_h, max_w, 3), dtype=np.uint8)
        merged[0:h_top,          off_x_top:off_x_top   + w_top]   = frame_top
        merged[h_top:merged_h,   off_x_front:off_x_front + w_front] = frame_front
        out_video.write(merged)

        records.append({
            "OutputFrame":  step,
            "TargetTime_s": t,
            "TopFrameIdx":  idx_top,
            "FrontFrameIdx": idx_front,
            "TopTime_s":    top_time_s[idx_top],
            "FrontTime_s":  front_time_s[idx_front],
        })
        session_bar.update(1)

    cap_top.release()
    cap_front.release()
    out_video.release()

    pd.DataFrame(records).to_csv(out_csv_path, index=False)
    print(f"  [OK]   {session_dir.name} → {out_video_path}")


def main() -> None:
    if len(sys.argv) > 1:
        root = Path(sys.argv[1])
    else:
        tk_root = tk.Tk()
        tk_root.withdraw()
        tk_root.attributes("-topmost", True)
        folder = filedialog.askdirectory(title="Select root data folder")
        tk_root.destroy()
        if not folder:
            print("No folder selected.")
            sys.exit(0)
        root = Path(folder)

    if not root.is_dir():
        print(f"Error: {root} is not a directory.")
        sys.exit(1)

    sessions = find_session_folders(root)
    if not sessions:
        print("No session folders found (need *timestampstop.csv + *timestampsfront.csv).")
        sys.exit(1)

    print(f"Found {len(sessions)} session(s) under {root}\n")

    overall_bar = tqdm(total=len(sessions), desc="Sessions", position=0, unit="session")
    session_bar = tqdm(total=0, desc="", position=1, unit="frame", leave=False)

    for session in sessions:
        merge_session(session, session_bar)
        overall_bar.update(1)

    session_bar.close()
    overall_bar.close()
    print("\nDone.")


if __name__ == "__main__":
    main()
