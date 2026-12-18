"""Mastering profile `light-balanced-v2`: golden records, reuse, and refusals."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from opendle import audio_master
from opendle.audio_master import AudioError, AudioFormat, Loudness

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

GOLDEN: dict[str, Any] = json.loads(
    (Path(__file__).parent / "audio_master_golden.json").read_text("utf-8")
)
_EXACT = (
    "version",
    "profile",
    "algorithm",
    "settings",
    "source_codec",
    "output_codec",
    "bits_per_sample",
    "sample_rate",
    "channels",
    "channel_layout",
    "sample_count",
    "filters",
    "target_reached",
    "normalization_limited",
)


def _ffmpeg(*args: str) -> None:
    subprocess.run(  # noqa: S603
        ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "error", *args],  # noqa: S607
        check=True,
    )


def _source(fixture: dict[str, Any], folder: Path) -> Path:
    path = folder / "source.wav"
    expression = fixture["expression"]
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"aevalsrc={expression}:s={fixture['rate']}:d={fixture['duration']}",
        "-ac",
        str(fixture["channels"]),
        "-c:a",
        "pcm_s24le",
        str(path),
    )
    return path


def _tone(folder: Path, name: str = "tone.wav", channels: int = 1) -> Path:
    path = folder / name
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "aevalsrc=0.1*sin(2*PI*220*t):s=48000:d=0.3",
        "-ac",
        str(channels),
        "-c:a",
        "pcm_s16le",
        str(path),
    )
    return path


def _same_ffmpeg() -> bool:
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-version"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    return bool(out.stdout.splitlines()[0] == GOLDEN["ffmpeg"])


@pytest.mark.parametrize("fixture", GOLDEN["fixtures"], ids=lambda f: f["name"])
def test_master_matches_the_golden_record(
    fixture: dict[str, Any], tmp_path: Path
) -> None:
    """The record matches the legacy enhancer for each synthetic source."""
    want = fixture["record"]
    out = tmp_path / "out"
    record, reused = audio_master.master(_source(fixture, tmp_path), out)
    assert not reused
    for key in _EXACT:
        assert record[key] == want[key], key
    for key in ("gain_db", "post_gain_db", "estimated_peak_reduction_db"):
        assert record[key] == pytest.approx(want[key], abs=0.05), key
    for stage in ("before", "equalized", "after"):
        assert record[stage]["silent"] == want[stage]["silent"], stage
        for key in ("integrated_lufs", "true_peak_db", "loudness_range_lu"):
            got, expected = record[stage][key], want[stage][key]
            assert (got is None) == (expected is None), (stage, key)
            if expected is not None:
                assert got == pytest.approx(expected, abs=0.05), (stage, key)
    assert record["source"]["sha256"] == want["source"]["sha256"]
    if _same_ffmpeg():
        assert record["output"]["sha256"] == want["output"]["sha256"]
    assert sorted(p.name for p in out.iterdir()) == [
        "master.wav",
        "original.wav",
        "processing.json",
    ]
    original = audio_master.probe_audio(out / "original.wav")
    assert original.sample_count == want["sample_count"]
    assert original.duration_s == pytest.approx(fixture["duration"])
    assert json.loads((out / "processing.json").read_text("utf-8")) == record


def test_master_reuses_the_same_source_and_refuses_another(tmp_path: Path) -> None:
    """A second run reuses the master; another source needs a new folder."""
    source = _source(GOLDEN["fixtures"][2], tmp_path)
    out = tmp_path / "out"
    first, _ = audio_master.master(source, out)
    again, reused = audio_master.master(source, out)
    assert reused
    assert again == first
    with pytest.raises(AudioError, match="not empty"):
        audio_master.master(_tone(tmp_path), out)


@pytest.mark.parametrize("damage", ["json", "profile", "missing", "changed"])
def test_master_refuses_a_folder_with_a_damaged_master(
    damage: str, tmp_path: Path
) -> None:
    """A damaged master is never reused or replaced."""
    source = _tone(tmp_path)
    out = tmp_path / "out"
    audio_master.master(source, out)
    record_path = out / "processing.json"
    if damage == "json":
        record_path.write_text("{", "utf-8")
    elif damage == "profile":
        record = json.loads(record_path.read_text("utf-8"))
        record_path.write_text(json.dumps({**record, "profile": "other"}), "utf-8")
    elif damage == "missing":
        (out / "original.wav").unlink()
    else:
        (out / "master.wav").write_bytes(b"RIFF")
    with pytest.raises(AudioError, match="not empty"):
        audio_master.master(source, out)


def test_probe_refuses_files_without_valid_audio(tmp_path: Path) -> None:
    """Only an existing mono or stereo audio stream passes."""
    with pytest.raises(AudioError, match="does not exist"):
        audio_master.probe_audio(tmp_path / "missing.wav")
    text = tmp_path / "text.wav"
    text.write_text("not audio", "utf-8")
    with pytest.raises(AudioError, match="ffprobe failed"):
        audio_master.probe_audio(text)
    image = tmp_path / "image.png"
    _ffmpeg("-f", "lavfi", "-i", "color=c=red:s=8x8", "-frames:v", "1", str(image))
    with pytest.raises(AudioError, match="no audio stream"):
        audio_master.probe_audio(image)
    surround = _tone(tmp_path, "surround.wav", channels=3)
    with pytest.raises(AudioError, match="mono or stereo"):
        audio_master.probe_audio(surround)


def _fake_run(
    monkeypatch: pytest.MonkeyPatch, *, stdout: str = "", stderr: str = ""
) -> None:
    def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout, stderr)

    monkeypatch.setattr(audio_master, "_run", run)


def test_probe_needs_a_sample_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A stream without a duration in samples is refused."""
    stream = {"codec_name": "pcm_s16le", "sample_rate": "48000", "channels": 1}
    _fake_run(monkeypatch, stdout=json.dumps({"streams": [stream]}))
    with pytest.raises(AudioError, match="no sample count"):
        audio_master.probe_audio(_tone(tmp_path))


def test_a_missing_program_is_an_audio_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A missing FFmpeg program gives an AudioError."""

    def missing(*_args: object, **_kwargs: object) -> None:
        msg = "ffprobe"
        raise FileNotFoundError(msg)

    source = _tone(tmp_path)
    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(AudioError, match="Cannot run ffprobe"):
        audio_master.probe_audio(source)


@pytest.mark.parametrize(
    ("stderr", "message"),
    [
        ("no report", "did not report"),
        ('{"input_i": null, "input_tp": "1", "input_lra": "nan"}', "loudness range"),
    ],
)
def test_measure_refuses_a_bad_report(
    stderr: str, message: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A missing or invalid loudnorm report is refused."""
    _fake_run(monkeypatch, stderr=stderr)
    with pytest.raises(AudioError, match=message):
        audio_master.measure_loudness(tmp_path / "any.wav")


def test_measure_reads_a_report_without_signal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Infinite and missing values mean silence."""
    report = '{"input_i": "-inf", "input_tp": null, "input_lra": "0.0"}'
    _fake_run(monkeypatch, stderr=f"[Parsed_loudnorm_0] \n{report}\n")
    assert audio_master.measure_loudness(tmp_path / "any.wav") == Loudness(
        None, None, 0.0, silent=True
    )


def test_num_writes_filter_numbers() -> None:
    """Whole numbers have no decimal point."""
    assert audio_master.num(3.0) == "3"
    assert audio_master.num(0.707) == "0.707"
    assert audio_master.num(math.inf) == "inf"


def _patch_measure(
    monkeypatch: pytest.MonkeyPatch, peak_for: Callable[[Path], float | None]
) -> None:
    measure = audio_master.measure_loudness

    def patched(path: Path) -> Loudness:
        loudness = measure(path)
        peak = peak_for(path)
        return loudness if peak is None else replace(loudness, true_peak_db=peak)

    monkeypatch.setattr(audio_master, "measure_loudness", patched)


def test_master_lowers_a_peak_over_the_ceiling(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A peak over the ceiling after the limiter gets a second gain pass."""
    _patch_measure(monkeypatch, lambda p: -1.0 if p.name == "limited.wav" else None)
    record, _ = audio_master.master(_tone(tmp_path), tmp_path / "out")
    assert record["post_gain_db"] == pytest.approx(-1.05)
    assert (
        record["filters"][-1] == f"volume={audio_master.num(record['post_gain_db'])}dB"
    )


def test_master_refuses_a_peak_that_stays_over_the_ceiling(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A peak that stays over the ceiling stops the master."""
    _patch_measure(
        monkeypatch, lambda p: -1.0 if p.name in {"limited.wav", "master.wav"} else None
    )
    with pytest.raises(AudioError, match="true peak ceiling"):
        audio_master.master(_tone(tmp_path), tmp_path / "out")


def _patch_probe(
    monkeypatch: pytest.MonkeyPatch, name: str, change: dict[str, Any]
) -> None:
    probe = audio_master.probe_audio

    def patched(path: Path) -> AudioFormat:
        fmt = probe(path)
        return replace(fmt, **change) if path.name == name else fmt

    monkeypatch.setattr(audio_master, "probe_audio", patched)


@pytest.mark.parametrize(
    ("name", "change", "message"),
    [
        ("decoded.wav", {"sample_count": 0}, "no audio samples"),
        ("equalized.wav", {"sample_rate": 44100}, "sample count or channel layout"),
        ("original.wav", {"sample_count": 1}, "Original PCM audio"),
    ],
)
def test_master_checks_each_decode(
    name: str,
    change: dict[str, Any],
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Each decode keeps the sample count and leaves no work folder."""
    _patch_probe(monkeypatch, name, change)
    out = tmp_path / "out"
    with pytest.raises(AudioError, match=message):
        audio_master.master(_tone(tmp_path), out)
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []


def test_master_refuses_a_source_that_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A source that changes during the work stops the master."""
    source = _tone(tmp_path)
    encode = audio_master.encode_audio

    def encode_and_touch(
        src: Path, dest: Path, filters: list[str], codec: str, rate: int
    ) -> None:
        encode(src, dest, filters, codec, rate)
        if dest.name == "original.wav":
            with source.open("ab") as handle:
                handle.write(b"\0")

    monkeypatch.setattr(audio_master, "encode_audio", encode_and_touch)
    with pytest.raises(AudioError, match="source changed"):
        audio_master.master(source, tmp_path / "out")
