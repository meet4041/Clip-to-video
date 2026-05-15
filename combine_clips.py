from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
VIDEOS_DIR = ROOT / "videos"
OUTPUT_FILE = ROOT / "combined_video.mp4"
TARGET_FPS = 30
TARGET_AUDIO_RATE = 48_000
SUPPORTED_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".m4v",
    ".avi",
    ".mkv",
    ".webm",
}


def natural_key(path: Path) -> list[object]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", path.name)]


def collect_video_files() -> list[Path]:
    if not VIDEOS_DIR.exists():
        raise FileNotFoundError(f"Missing folder: {VIDEOS_DIR}")

    files = [
        path
        for path in VIDEOS_DIR.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
    ]
    if not files:
        raise FileNotFoundError(f"No video clips found in: {VIDEOS_DIR}")

    return sorted(files, key=natural_key)


def make_even(value: int) -> int:
    return value if value % 2 == 0 else value + 1


def probe_clip(path: Path) -> dict[str, object]:
    command = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(path),
    ]
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    data = json.loads(result.stdout)

    video_stream = next((stream for stream in data["streams"] if stream["codec_type"] == "video"), None)
    if video_stream is None:
        raise RuntimeError(f"No video stream found in: {path}")

    audio_stream = next((stream for stream in data["streams"] if stream["codec_type"] == "audio"), None)
    duration = float(data["format"].get("duration") or video_stream.get("duration") or 0)
    if duration <= 0:
        raise RuntimeError(f"Could not read duration for: {path}")

    return {
        "path": path,
        "width": int(video_stream["width"]),
        "height": int(video_stream["height"]),
        "duration": duration,
        "has_audio": audio_stream is not None,
    }


def get_target_size(clips: list[dict[str, object]]) -> tuple[int, int]:
    width = max(int(clip["width"]) for clip in clips)
    height = max(int(clip["height"]) for clip in clips)
    return make_even(width), make_even(height)


def build_filter(clips: list[dict[str, object]], target_width: int, target_height: int) -> str:
    parts: list[str] = []
    concat_inputs: list[str] = []
    next_input_index = len(clips)

    for index, clip in enumerate(clips):
        video_label = f"v{index}"
        audio_label = f"a{index}"
        concat_inputs.extend([f"[{video_label}]", f"[{audio_label}]"])

        parts.append(
            f"[{index}:v]"
            f"fps={TARGET_FPS},"
            f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease,"
            f"pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2,"
            f"setsar=1,"
            f"format=yuv420p,"
            f"settb=AVTB,"
            f"setpts=PTS-STARTPTS"
            f"[{video_label}]"
        )

        if clip["has_audio"]:
            parts.append(
                f"[{index}:a]"
                f"aresample={TARGET_AUDIO_RATE}:async=1,"
                f"aformat=sample_fmts=fltp:sample_rates={TARGET_AUDIO_RATE}:channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS"
                f"[{audio_label}]"
            )
        else:
            parts.append(
                f"[{next_input_index}:a]"
                f"aresample={TARGET_AUDIO_RATE},"
                f"aformat=sample_fmts=fltp:sample_rates={TARGET_AUDIO_RATE}:channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS"
                f"[{audio_label}]"
            )
            next_input_index += 1

    parts.append(
        "".join(concat_inputs)
        + f"concat=n={len(clips)}:v=1:a=1[outv][outa]"
    )
    return ";".join(parts)


def combine_videos(files: list[Path]) -> None:
    clips = [probe_clip(file) for file in files]
    target_width, target_height = get_target_size(clips)
    filter_complex = build_filter(clips, target_width, target_height)

    command = ["ffmpeg", "-y"]
    for clip in clips:
        command.extend(["-i", str(clip["path"])])

    for clip in clips:
        if not clip["has_audio"]:
            command.extend(
                [
                    "-f",
                    "lavfi",
                    "-t",
                    f"{clip['duration']:.6f}",
                    "-i",
                    f"anullsrc=channel_layout=stereo:sample_rate={TARGET_AUDIO_RATE}",
                ]
            )

    command.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[outv]",
            "-map",
            "[outa]",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(OUTPUT_FILE),
        ]
    )
    subprocess.run(command, check=True)


def main() -> int:
    try:
        files = collect_video_files()
        print("Clips found:")
        for file in files:
            print(f"- {file.name}")

        combine_videos(files)
        print(f"\nCreated: {OUTPUT_FILE}")
        return 0
    except FileNotFoundError as error:
        print(error, file=sys.stderr)
        return 1
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1
    except subprocess.CalledProcessError:
        print("ffmpeg failed while combining the clips.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
