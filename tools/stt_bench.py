"""Benchmark faster-whisper model x beam-size combinations on local WAV clips.

Run:
    .venv\\Scripts\\python.exe tools\\stt_bench.py path\\to\\clips
    .venv\\Scripts\\python.exe tools\\stt_bench.py clips --refs references\\
    .venv\\Scripts\\python.exe tools\\stt_bench.py clips --refs refs.txt

Defaults: models ``large-v3-turbo,distil-large-v3.5,small.en`` and beams
``1,2,5,10``.  Each model is loaded through ``core.whisper_cache.load_cached``
so a locally cached model does not touch the network; a missing model will be
downloaded by faster-whisper.

References are optional.  By default a clip ``clip_001.wav`` looks for
``clip_001.txt`` beside it.  ``--refs`` may point at a directory using the same
``<stem>.txt`` convention, or at one .txt file (JSON object/filename mapping,
``filename: text`` / ``filename<TAB>text`` lines, one transcript per line in
sorted clip order, or a single transcript when there is one clip).

Only the benchmark tool is provided; production Whisper defaults are unchanged.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    load_dotenv()
except Exception:
    pass

DEFAULT_MODELS = ("large-v3-turbo", "distil-large-v3.5", "small.en")
DEFAULT_BEAMS = (1, 2, 5, 10)

_WORD_RE = re.compile(r"[A-Za-z0-9']+")


def _normalize_words(text: str) -> List[str]:
    return _WORD_RE.findall(str(text or "").lower())


def _edit_distance(ref: Sequence[str], hyp: Sequence[str]) -> int:
    if not ref:
        return len(hyp)
    if not hyp:
        return len(ref)
    previous = list(range(len(hyp) + 1))
    for i, rword in enumerate(ref, start=1):
        current = [i]
        for j, hword in enumerate(hyp, start=1):
            cost = 0 if rword == hword else 1
            current.append(min(
                current[j - 1] + 1,        # insertion
                previous[j] + 1,           # deletion
                previous[j - 1] + cost,    # substitution
            ))
        previous = current
    return previous[-1]


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Word error rate (insertions + deletions + substitutions / ref words)."""
    ref = _normalize_words(reference)
    hyp = _normalize_words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return _edit_distance(ref, hyp) / float(len(ref))


def _resolve_device_compute(
    device: Optional[str], compute_type: Optional[str],
) -> Tuple[str, str]:
    dev = str(device or "auto").strip().lower()
    if dev in ("", "auto"):
        try:
            from core.config import _cuda_available
            dev = "cuda" if _cuda_available() else "cpu"
        except Exception:
            dev = "cpu"
    comp = str(compute_type or "auto").strip().lower()
    if comp in ("", "auto"):
        comp = "float16" if dev == "cuda" else "int8"
    return dev, comp


def _load_reference_map(refs_file: Path, clips: Sequence[Path]) -> Dict[str, str]:
    """Load a single .txt reference file into a clip-name -> transcript map."""
    raw = refs_file.read_text(encoding="utf-8-sig").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items()}
    except Exception:
        pass

    keyed: Dict[str, str] = {}
    lines = [line for line in raw.splitlines() if line.strip()]
    for line in lines:
        stripped = line.strip()
        if "\t" in stripped:
            key, text = stripped.split("\t", 1)
        else:
            match = re.match(r"^([^:]+?\.(?:wav|txt))\s*:\s*(.*)$", stripped, re.I)
            if not match:
                match = re.match(r"^([^:]+?)\s*:\s*(.*)$", stripped)
            if not match:
                continue
            key, text = match.group(1), match.group(2)
        key = key.strip().strip('"').strip("'")
        keyed[key] = text.strip()
    if keyed:
        return keyed

    if len(lines) == len(clips):
        return {clip.name: text.strip() for clip, text in zip(clips, lines)}
    if len(clips) == 1:
        return {clips[0].name: raw.strip()}
    return {}


def _reference_for_clip(
    clip: Path,
    refs: Optional[Path],
    ref_map: Optional[Dict[str, str]],
) -> str:
    candidates: List[Path] = [
        clip.with_suffix(".txt"),
        clip.with_name(clip.name + ".txt"),
    ]
    if refs is not None and refs.is_dir():
        candidates.extend([
            refs / clip.with_suffix(".txt").name,
            refs / (clip.name + ".txt"),
        ])
    for candidate in candidates:
        if candidate.is_file():
            try:
                text = candidate.read_text(encoding="utf-8-sig").strip()
                if text:
                    return text
            except OSError:
                pass
    if ref_map:
        for key in (clip.name, clip.stem):
            if key in ref_map:
                return ref_map[key]
    return ""


def load_clips(
    clips_dir: Path,
    *,
    refs: Optional[Path] = None,
    limit: Optional[int] = None,
    decode_fn: Optional[Callable[[str], Any]] = None,
) -> List[Dict[str, Any]]:
    """List WAV clips and decode each to 16 kHz mono float32 audio."""
    folder = Path(clips_dir)
    if not folder.is_dir():
        raise FileNotFoundError(f"clip folder not found: {folder}")
    paths = sorted(
        p for p in folder.rglob("*")
        if p.is_file() and p.suffix.lower() == ".wav"
    )
    if limit and limit > 0:
        paths = paths[:int(limit)]
    ref_map: Dict[str, str] = {}
    if refs is not None and Path(refs).is_file():
        ref_map = _load_reference_map(Path(refs), paths)
    if decode_fn is None:
        from faster_whisper import decode_audio
        decode_fn = decode_audio
    clips: List[Dict[str, Any]] = []
    for path in paths:
        clips.append({
            "path": path,
            "name": path.name,
            "audio": decode_fn(str(path)),
            "reference": _reference_for_clip(path, refs, ref_map),
        })
    return clips


def run_benchmark(
    clips_dir: Path,
    *,
    models: Sequence[str] = DEFAULT_MODELS,
    beams: Sequence[int] = DEFAULT_BEAMS,
    refs: Optional[Path] = None,
    limit: Optional[int] = None,
    device: Optional[str] = "auto",
    compute_type: Optional[str] = "auto",
    language: str = "en",
    vad_filter: bool = True,
    decode_fn: Optional[Callable[[str], Any]] = None,
    load_fn: Optional[Callable[..., Tuple[Any, bool]]] = None,
    model_factory: Any = None,
    clock: Callable[[], float] = time.perf_counter,
    printer: Callable[[str], None] = print,
) -> Dict[str, Any]:
    """Run every model x beam combination; return load/latency/WER results."""
    clips = load_clips(
        Path(clips_dir), refs=refs, limit=limit, decode_fn=decode_fn)
    if not clips:
        raise FileNotFoundError(f"no .wav clips found in {clips_dir}")
    dev, comp = _resolve_device_compute(device, compute_type)
    if load_fn is None:
        from core.whisper_cache import load_cached as load_fn
    if model_factory is None:
        from faster_whisper import WhisperModel as model_factory

    has_any_refs = any(clip["reference"] for clip in clips)
    printer(
        f"STT benchmark: {len(clips)} clip(s), device={dev}, "
        f"compute={comp}, language={language}, "
        f"references={'yes' if has_any_refs else 'no'}"
    )
    results: Dict[str, Any] = {
        "clips": [clip["name"] for clip in clips],
        "device": dev,
        "compute_type": comp,
        "language": language,
        "models": [],
    }

    for model_name in models:
        load_started = clock()
        model, used_cache = load_fn(
            model_factory, model_name, device=dev, compute_type=comp)
        load_s = clock() - load_started
        printer(
            f"Model {model_name}: loaded in {load_s:.2f}s "
            f"(cache={'yes' if used_cache else 'no'})"
        )
        model_result: Dict[str, Any] = {
            "model": model_name,
            "load_seconds": load_s,
            "used_cache": bool(used_cache),
            "beams": [],
        }
        for beam in beams:
            beam_size = int(beam)
            rows: List[Dict[str, Any]] = []
            latencies: List[float] = []
            wers: List[float] = []
            for clip in clips:
                started = clock()
                segments, _info = model.transcribe(
                    clip["audio"],
                    beam_size=beam_size,
                    language=language,
                    vad_filter=bool(vad_filter),
                )
                text = " ".join(
                    str(getattr(seg, "text", "")).strip()
                    for seg in segments
                ).strip()
                latency = clock() - started
                reference = clip["reference"]
                wer = (word_error_rate(reference, text)
                       if reference else None)
                latencies.append(latency)
                if wer is not None:
                    wers.append(wer)
                row = {
                    "clip": clip["name"],
                    "latency_seconds": latency,
                    "text": text,
                    "wer": wer,
                }
                rows.append(row)
                wer_part = f" wer={wer:.3f}" if wer is not None else ""
                printer(
                    f"  {model_name} beam={beam_size} clip={clip['name']} "
                    f"latency={latency:.3f}s{wer_part} text={text!r}"
                )
            avg_latency = sum(latencies) / len(latencies)
            avg_wer = (sum(wers) / len(wers)) if wers else None
            summary = (
                f"  {model_name} beam={beam_size}: "
                f"avg_latency={avg_latency:.3f}s"
            )
            if avg_wer is not None:
                summary += f" avg_wer={avg_wer:.3f}"
            printer(summary)
            beam_result = {
                "beam_size": beam_size,
                "avg_latency_seconds": avg_latency,
                "avg_wer": avg_wer,
                "clips": rows,
            }
            model_result["beams"].append(beam_result)
        results["models"].append(model_result)
    return results


def _parse_csv_list(raw: str) -> List[str]:
    return [item.strip() for item in str(raw or "").split(",") if item.strip()]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark faster-whisper models and beam sizes on WAV clips.")
    parser.add_argument("clips_dir", type=Path, help="folder containing .wav clips")
    parser.add_argument(
        "--refs", type=Path, default=None,
        help="optional reference directory, or one .txt file with transcripts")
    parser.add_argument(
        "--models", default=",".join(DEFAULT_MODELS),
        help=f"comma-separated model names (default: {','.join(DEFAULT_MODELS)})")
    parser.add_argument(
        "--beams", default=",".join(str(b) for b in DEFAULT_BEAMS),
        help=f"comma-separated beam sizes (default: {','.join(str(b) for b in DEFAULT_BEAMS)})")
    parser.add_argument("--device", default="auto", help="auto, cuda, or cpu")
    parser.add_argument(
        "--compute-type", default="auto",
        help="auto, int8, float16, float32, ...")
    parser.add_argument("--language", default="en")
    parser.add_argument(
        "--limit", type=int, default=None,
        help="maximum number of clips (sorted by filename)")
    parser.add_argument(
        "--no-vad", action="store_true", help="disable faster-whisper VAD filter")
    args = parser.parse_args(argv)

    models = _parse_csv_list(args.models) or list(DEFAULT_MODELS)
    try:
        beams = [int(x) for x in _parse_csv_list(args.beams)] or list(DEFAULT_BEAMS)
    except ValueError:
        parser.error("--beams must be comma-separated integers")
    try:
        run_benchmark(
            args.clips_dir,
            models=models,
            beams=beams,
            refs=args.refs,
            limit=args.limit,
            device=args.device,
            compute_type=args.compute_type,
            language=args.language,
            vad_filter=not args.no_vad,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"stt_bench: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
