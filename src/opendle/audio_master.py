"""Master a song recording with the FFmpeg profile `light-balanced-v2`.

The profile is an equalizer, a glue compressor, a loudness target, and an
oversampled true-peak limiter. `master` writes three files in a new folder:

- `master.wav`: 24-bit PCM with the decoded sample count, sample rate, and
  channel layout of the source.
- `original.wav`: a 32-bit float decode of the unchanged source with the same
  decoder and sample count, so that an A/B comparison has equal length.
- `processing.json`: the processing record (hashes, filters, measurements).

Silence stays silent. A quiet or dynamic source can stay under the loudness
target, because the gain and the peak reduction have limits of 6 dB. Keep the
settings and the order of the filters: a change makes a new profile.

The functions run the `ffmpeg` and `ffprobe` programs and raise `AudioError`
when a program fails or the audio is not valid.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

__all__ = [
    "ALGORITHM",
    "PROFILE",
    "SETTINGS",
    "AudioError",
    "AudioFormat",
    "Loudness",
    "encode_audio",
    "limiter_filters",
    "master",
    "measure_loudness",
    "num",
    "plan_gain",
    "probe_audio",
    "tone_filters",
]

PROFILE: Final = "light-balanced-v2"
"""The name of the mastering profile in each processing record."""

ALGORITHM: Final = "ffmpeg-eq-compressor-oversampled-limiter"
"""The name of the processing chain in each processing record."""

SETTINGS: Final[dict[str, float]] = {
    "target_lufs": -12,
    "true_peak_db": -2,
    "limiter_ceiling_db": -2.15,
    "max_peak_reduction_db": 6,
    "max_gain_db": 6,
    "highpass_frequency": 28,
    "bass_frequency": 90,
    "bass_gain_db": 3,
    "mud_frequency": 300,
    "mud_gain_db": -1.5,
    "air_frequency": 10000,
    "air_gain_db": 2,
    "stereo_width": 1.12,
    "compressor_threshold_db": -18,
    "compressor_ratio": 2,
    "compressor_knee_db": 6,
    "compressor_attack_ms": 20,
    "compressor_release_ms": 200,
    "oversampling": 4,
    "attack_ms": 5,
    "release_ms": 80,
}
"""The settings of the profile. Do not change them at run time."""

# The measurement pass only; it does not normalize the audio.
_MEASURE_FILTER = "loudnorm=I=-14:TP=-1.1:LRA=11:print_format=json"
_TARGET_TOLERANCE_LU = 0.2
_LOUDNORM_RE = re.compile(r"\{\s*\"input_i\"[\s\S]*?\}")
_FILES = ("master.wav", "original.wav", "processing.json")


class AudioError(RuntimeError):
    """FFmpeg failed, or the audio cannot be mastered."""


def num(value: float) -> str:
    """Write a number for a filter string: `3` for 3.0, else the shortest repr."""
    if math.isfinite(value) and value == int(value):
        return str(int(value))
    return repr(float(value))


@dataclass(frozen=True, slots=True)
class AudioFormat:
    """The format of the first audio stream of a file."""

    sample_rate: int
    channels: int
    channel_layout: str
    sample_count: int
    codec: str

    @property
    def duration_s(self) -> float:
        """Return the duration in seconds."""
        return self.sample_count / self.sample_rate


@dataclass(frozen=True, slots=True)
class Loudness:
    """EBU R128 integrated loudness and true peak. `None` means no signal."""

    integrated_lufs: float | None
    true_peak_db: float | None
    loudness_range_lu: float
    silent: bool


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(  # noqa: S603
            cmd, capture_output=True, text=True, check=False
        )
    except OSError as exc:
        msg = f"Cannot run {cmd[0]}: {exc}"
        raise AudioError(msg) from exc
    if result.returncode != 0:
        msg = f"{cmd[0]} failed ({result.returncode}): {result.stderr.strip()[-2000:]}"
        raise AudioError(msg)
    return result


def probe_audio(path: Path) -> AudioFormat:
    """Return the format of the first audio stream. Only mono and stereo pass.

    Raises:
        AudioError: If the file has no valid mono or stereo audio stream.

    """
    if not path.is_file():
        msg = f"{path} does not exist."
        raise AudioError(msg)
    out = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,sample_rate,channels,channel_layout,time_base,duration_ts",
            "-of",
            "json",
            str(path),
        ]
    ).stdout
    report: dict[str, list[dict[str, Any]]] = json.loads(out or "{}")
    streams = report.get("streams") or []
    if not streams:
        msg = f"{path} has no audio stream."
        raise AudioError(msg)
    stream = streams[0]
    rate = int(stream.get("sample_rate") or 0)
    channels = int(stream.get("channels") or 0)
    if not 8000 <= rate <= 192000 or channels not in {1, 2}:  # noqa: PLR2004
        msg = "Use mono or stereo audio with a sample rate from 8000 to 192000 Hz."
        raise AudioError(msg)
    numerator, _, denominator = str(stream.get("time_base", "")).partition("/")
    try:
        count = round(
            int(stream["duration_ts"]) * int(numerator) * rate / int(denominator)
        )
    except KeyError, ValueError, ZeroDivisionError:
        msg = f"{path}: ffprobe gave no sample count."
        raise AudioError(msg) from None
    layout = stream.get("channel_layout") or ("mono" if channels == 1 else "stereo")
    return AudioFormat(rate, channels, str(layout), count, str(stream["codec_name"]))


def _finite(value: object) -> float | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except TypeError, ValueError:
        return None
    return number if math.isfinite(number) else None


def measure_loudness(path: Path) -> Loudness:
    """Measure integrated loudness, true peak, and loudness range (FFmpeg loudnorm).

    Raises:
        AudioError: If FFmpeg fails or gives no valid measurements.

    """
    stderr = _run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-v",
            "info",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-vn",
            "-af",
            _MEASURE_FILTER,
            "-f",
            "null",
            "-",
        ]
    ).stderr
    match = _LOUDNORM_RE.search(stderr)
    if match is None:
        msg = "ffmpeg did not report the audio measurements."
        raise AudioError(msg)
    report = json.loads(match.group(0))
    lra = _finite(report.get("input_lra"))
    if lra is None:
        msg = "ffmpeg reported an invalid loudness range."
        raise AudioError(msg)
    peak = _finite(report.get("input_tp"))
    return Loudness(_finite(report.get("input_i")), peak, lra, peak is None)


def tone_filters(channels: int) -> list[str]:
    """Return the tone and glue filters of the profile, in order."""
    s = SETTINGS
    chain = [
        f"highpass=f={num(s['highpass_frequency'])}:poles=2",
        f"bass=g={num(s['bass_gain_db'])}:f={num(s['bass_frequency'])}:t=q:w=0.707:r=f64",
        f"equalizer=f={num(s['mud_frequency'])}:t=q:w=1:g={num(s['mud_gain_db'])}:r=f64",
        f"treble=g={num(s['air_gain_db'])}:f={num(s['air_frequency'])}:t=q:w=0.707:r=f64",
    ]
    if channels == 2:  # noqa: PLR2004
        chain.append(f"extrastereo=m={num(s['stereo_width'])}:c=false")
    chain.append(
        f"acompressor=threshold={num(s['compressor_threshold_db'])}dB"
        f":ratio={num(s['compressor_ratio'])}:attack={num(s['compressor_attack_ms'])}"
        f":release={num(s['compressor_release_ms'])}:knee={num(s['compressor_knee_db'])}"
        ":detection=rms:makeup=1"
    )
    return chain


def limiter_filters(
    gain_db: float,
    sample_rate: int,
    ceiling_db: float = SETTINGS["limiter_ceiling_db"],
) -> list[str]:
    """Return the gain, the oversampled limiter, and the resample to the source rate."""
    s = SETTINGS
    ceiling = 10 ** (ceiling_db / 20)
    return [
        f"volume={num(gain_db)}dB",
        f"aresample={num(sample_rate * s['oversampling'])}",
        (
            f"alimiter=limit={num(ceiling)}:attack={num(s['attack_ms'])}"
            f":release={num(s['release_ms'])}:level=false:latency=true"
        ),
        f"aresample={sample_rate}",
    ]


def plan_gain(equalized: Loudness) -> tuple[float, float]:
    """Return the gain (dB) and the estimated peak reduction (dB) for the limiter."""
    s = SETTINGS
    if equalized.silent:
        return 0.0, 0.0
    desired = (
        0.0
        if equalized.integrated_lufs is None
        else s["target_lufs"] - equalized.integrated_lufs
    )
    peak_gain = (
        0.0
        if equalized.true_peak_db is None
        else s["limiter_ceiling_db"]
        + s["max_peak_reduction_db"]
        - equalized.true_peak_db
    )
    gain = min(desired, s["max_gain_db"], peak_gain)
    reduction = (
        0.0
        if equalized.true_peak_db is None
        else max(0.0, equalized.true_peak_db + gain - s["limiter_ceiling_db"])
    )
    return gain, reduction


def encode_audio(
    source: Path, dest: Path, filters: list[str], codec: str, sample_rate: int
) -> None:
    """Decode the first audio stream, apply `filters`, and write `dest`.

    Raises:
        AudioError: If FFmpeg fails or `dest` exists.

    """
    cmd = ["ffmpeg", "-v", "error", "-xerror", "-n", "-i", str(source)]
    cmd += ["-map", "0:a:0", "-vn", "-map_metadata", "-1"]
    if filters:
        cmd += ["-af", ",".join(filters)]
    cmd += ["-c:a", codec, "-ar", str(sample_rate), str(dest)]
    _run(cmd)


def _same_format(expected: AudioFormat, actual: AudioFormat) -> None:
    if (
        actual.sample_rate != expected.sample_rate
        or actual.channels != expected.channels
        or actual.channel_layout != expected.channel_layout
        or actual.sample_count != expected.sample_count
    ):
        msg = "Mastering changed the audio sample count or channel layout."
        raise AudioError(msg)


def _fingerprint(path: Path) -> dict[str, Any]:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return {"sha256": digest.hexdigest(), "bytes": path.stat().st_size}


def _reusable(out_dir: Path, source_sha: str) -> dict[str, Any] | None:
    try:
        record: dict[str, Any] = json.loads(
            (out_dir / "processing.json").read_text("utf-8")
        )
    except FileNotFoundError, ValueError:
        return None
    if record.get("profile") != PROFILE or record["source"]["sha256"] != source_sha:
        return None
    for name, key in (("master.wav", "output"), ("original.wav", "original_pcm")):
        path = out_dir / name
        if not path.is_file() or _fingerprint(path)["sha256"] != record[key]["sha256"]:
            return None
    return record


def _limit(
    work: Path, fmt: AudioFormat, equalized_file: Path, equalized: Loudness
) -> tuple[Path, Loudness, float, float, list[str], float]:
    gain_db, reduction_db = plan_gain(equalized)
    limiter = limiter_filters(gain_db, fmt.sample_rate)
    final = work / "limited.wav"
    encode_audio(equalized_file, final, limiter, "pcm_s24le", fmt.sample_rate)
    _same_format(fmt, probe_audio(final))
    after = measure_loudness(final)
    post_gain_db = 0.0
    ceiling = SETTINGS["true_peak_db"]
    if after.true_peak_db is not None and after.true_peak_db > ceiling:
        post_gain_db = ceiling - 0.05 - after.true_peak_db
        corrected = work / "master.wav"
        encode_audio(
            final,
            corrected,
            [f"volume={num(post_gain_db)}dB"],
            "pcm_s24le",
            fmt.sample_rate,
        )
        final = corrected
        after = measure_loudness(final)
    if after.true_peak_db is not None and after.true_peak_db > ceiling:
        msg = "The master exceeds the true peak ceiling."
        raise AudioError(msg)
    return final, after, gain_db, reduction_db, limiter, post_gain_db


def master(source: Path, out_dir: Path) -> tuple[dict[str, Any], bool]:
    """Make `master.wav`, `original.wav`, and `processing.json` in `out_dir`.

    Return the processing record and True when an existing master was reused.
    A folder that holds a master of the same source and profile is reused.
    Another folder that is not empty is refused, never replaced.

    Raises:
        AudioError: If the folder holds other files, FFmpeg fails, the source
            changes during the work, or the result fails a check.

    """
    source_print = _fingerprint(source)
    reused = _reusable(out_dir, source_print["sha256"])
    if reused is not None:
        return reused, True
    if out_dir.exists() and any(out_dir.iterdir()):
        msg = f"{out_dir} is not empty. Use a new output folder."
        raise AudioError(msg)
    source_format = probe_audio(source)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".audio-master-", dir=out_dir.parent))
    try:
        decoded = work / "decoded.wav"
        encode_audio(source, decoded, [], "pcm_f64le", source_format.sample_rate)
        fmt = probe_audio(decoded)
        if fmt.sample_count <= 0:
            msg = "The source has no audio samples."
            raise AudioError(msg)
        before = measure_loudness(decoded)
        tone = [] if before.silent else tone_filters(fmt.channels)
        equalized_file = work / "equalized.wav"
        encode_audio(decoded, equalized_file, tone, "pcm_f64le", fmt.sample_rate)
        _same_format(fmt, probe_audio(equalized_file))
        equalized = measure_loudness(equalized_file) if tone else before
        final, after, gain_db, reduction_db, limiter, post_gain_db = _limit(
            work, fmt, equalized_file, equalized
        )
        _same_format(fmt, probe_audio(final))
        _run(["ffmpeg", "-v", "error", "-xerror", "-i", str(final), "-f", "null", "-"])

        original = work / "original.wav"
        encode_audio(source, original, [], "pcm_f32le", fmt.sample_rate)
        original_format = probe_audio(original)
        if (
            original_format.sample_count != fmt.sample_count
            or original_format.channels != fmt.channels
        ):
            msg = "Original PCM audio does not match the master sample count."
            raise AudioError(msg)
        if _fingerprint(source) != source_print:
            msg = "The source changed during mastering."
            raise AudioError(msg)

        target_reached = (
            after.integrated_lufs is not None
            and abs(after.integrated_lufs - SETTINGS["target_lufs"])
            <= _TARGET_TOLERANCE_LU
        )
        filters = [*tone, *limiter]
        if post_gain_db:
            filters.append(f"volume={num(post_gain_db)}dB")
        record: dict[str, Any] = {
            "version": 1,
            "profile": PROFILE,
            "algorithm": ALGORITHM,
            "settings": dict(SETTINGS),
            "source": {**source_print, "file": source.name},
            "output": {**_fingerprint(final), "file": _FILES[0]},
            "original_pcm": {
                **_fingerprint(original),
                "file": _FILES[1],
                "codec": "pcm_f32le",
            },
            "source_codec": source_format.codec,
            "output_codec": "pcm_s24le",
            "bits_per_sample": 24,
            "sample_rate": fmt.sample_rate,
            "channels": fmt.channels,
            "channel_layout": fmt.channel_layout,
            "sample_count": fmt.sample_count,
            "before": asdict(before),
            "equalized": asdict(equalized),
            "after": asdict(after),
            "filters": filters,
            "gain_db": gain_db,
            "post_gain_db": post_gain_db,
            "estimated_peak_reduction_db": reduction_db,
            "target_reached": target_reached,
            "normalization_limited": not equalized.silent and not target_reached,
        }
        final.replace(out_dir / _FILES[0])
        original.replace(out_dir / _FILES[1])
        tmp = out_dir / ".processing.json.partial"
        tmp.write_text(json.dumps(record, indent=2) + "\n", "utf-8")
        tmp.replace(out_dir / _FILES[2])
        return record, False
    finally:
        shutil.rmtree(work, ignore_errors=True)
