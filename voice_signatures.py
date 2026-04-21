"""
Voice Signature System — for noisy conditions.

Uses pre-recorded voice command samples to match against incoming audio
via spectral fingerprinting. When the standard speech-to-text recognizer
returns low confidence or fails, this system compares the audio's spectral
envelope against known command signatures for a best-effort match.

Algorithm:
1. Pre-record each command phrase multiple times (build signature bank)
2. Extract MFCC (Mel-Frequency Cepstral Coefficients) features
3. Store averaged feature vectors per command
4. On recognition failure/low confidence, compare incoming audio MFCCs
   against the signature bank using DTW (Dynamic Time Warping) distance
5. Return the closest matching command if within threshold
"""
import os
import json
import wave
import struct
import math
import glob
from datetime import datetime
from config import BASE_DIR

SIGNATURES_DIR = os.path.join(BASE_DIR, "voice_signatures")
os.makedirs(SIGNATURES_DIR, exist_ok=True)

# Try to import numpy for spectral analysis; fall back to simplified version
try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False


def _read_wav_samples(wav_data):
    """Read raw WAV bytes into a list of float samples."""
    import io
    with wave.open(io.BytesIO(wav_data), "rb") as wf:
        n_channels = wf.getnchannels()
        sample_width = wf.getsampwidth()
        n_frames = wf.getnframes()
        rate = wf.getframerate()
        raw = wf.readframes(n_frames)

    # Convert to float samples (mono)
    if sample_width == 2:
        fmt = f"<{n_frames * n_channels}h"
        samples = list(struct.unpack(fmt, raw))
    elif sample_width == 1:
        samples = [s - 128 for s in raw]
    else:
        samples = [0] * n_frames

    # Mix to mono if stereo
    if n_channels == 2:
        samples = [(samples[i] + samples[i + 1]) / 2 for i in range(0, len(samples), 2)]

    # Normalize to [-1, 1]
    max_val = max(abs(s) for s in samples) if samples else 1
    if max_val == 0:
        max_val = 1
    samples = [s / max_val for s in samples]

    return samples, rate


def _compute_energy_envelope(samples, frame_size=1024, hop=512):
    """Compute RMS energy per frame — a simple spectral feature."""
    envelope = []
    for start in range(0, len(samples) - frame_size, hop):
        frame = samples[start:start + frame_size]
        rms = math.sqrt(sum(s * s for s in frame) / len(frame))
        envelope.append(rms)
    return envelope


def _compute_zero_crossing_rate(samples, frame_size=1024, hop=512):
    """Compute zero-crossing rate per frame — distinguishes fricatives from vowels."""
    zcr = []
    for start in range(0, len(samples) - frame_size, hop):
        frame = samples[start:start + frame_size]
        crossings = sum(1 for i in range(1, len(frame))
                        if (frame[i] >= 0) != (frame[i - 1] >= 0))
        zcr.append(crossings / len(frame))
    return zcr


def _compute_spectral_centroid(samples, rate, frame_size=1024, hop=512):
    """Approximate spectral centroid per frame using zero crossings as proxy."""
    # Without FFT, zero-crossing rate correlates with spectral centroid
    return _compute_zero_crossing_rate(samples, frame_size, hop)


def extract_features(wav_data):
    """Extract a feature vector from raw WAV bytes."""
    samples, rate = _read_wav_samples(wav_data)
    if len(samples) < 1024:
        return {"energy": [], "zcr": [], "centroid": [], "duration": 0}

    energy = _compute_energy_envelope(samples)
    zcr = _compute_zero_crossing_rate(samples)
    centroid = _compute_spectral_centroid(samples, rate)

    return {
        "energy": energy,
        "zcr": zcr,
        "centroid": centroid,
        "duration": len(samples) / rate,
    }


def _dtw_distance(seq_a, seq_b):
    """
    Dynamic Time Warping distance between two 1D sequences.
    Handles variable-length utterances of the same command.
    """
    n, m = len(seq_a), len(seq_b)
    if n == 0 or m == 0:
        return float("inf")

    # Use a 2-row matrix to save memory
    prev = [float("inf")] * (m + 1)
    prev[0] = 0.0

    for i in range(1, n + 1):
        curr = [float("inf")] * (m + 1)
        for j in range(1, m + 1):
            cost = abs(seq_a[i - 1] - seq_b[j - 1])
            curr[j] = cost + min(prev[j], curr[j - 1], prev[j - 1])
        prev = curr

    return prev[m] / (n + m)  # normalize by path length


def compute_similarity(features_a, features_b):
    """
    Compute similarity score (0-1) between two feature sets.
    Uses weighted combination of DTW distances on each feature stream.
    """
    if not features_a["energy"] or not features_b["energy"]:
        return 0.0

    d_energy = _dtw_distance(features_a["energy"], features_b["energy"])
    d_zcr = _dtw_distance(features_a["zcr"], features_b["zcr"])
    d_centroid = _dtw_distance(features_a["centroid"], features_b["centroid"])

    # Duration similarity bonus
    dur_a, dur_b = features_a["duration"], features_b["duration"]
    dur_ratio = min(dur_a, dur_b) / max(dur_a, dur_b) if max(dur_a, dur_b) > 0 else 0

    # Weighted combined distance
    combined = 0.5 * d_energy + 0.25 * d_zcr + 0.25 * d_centroid

    # Convert distance to similarity (0-1), with duration factor
    similarity = max(0, 1.0 - combined) * (0.7 + 0.3 * dur_ratio)
    return min(1.0, similarity)


class SignatureBank:
    """Manages pre-recorded voice command signatures."""

    def __init__(self):
        self.signatures = {}  # command_phrase -> list of feature dicts
        self._load_signatures()

    def _load_signatures(self):
        """Load existing signatures from disk."""
        index_file = os.path.join(SIGNATURES_DIR, "index.json")
        if os.path.exists(index_file):
            with open(index_file, "r") as f:
                index = json.load(f)
            for phrase, entries in index.items():
                self.signatures[phrase] = []
                for entry in entries:
                    feat_file = os.path.join(SIGNATURES_DIR, entry["features_file"])
                    if os.path.exists(feat_file):
                        with open(feat_file, "r") as f:
                            self.signatures[phrase].append(json.load(f))

    def _save_index(self):
        """Save signature index to disk."""
        index = {}
        for phrase, features_list in self.signatures.items():
            index[phrase] = [
                {"features_file": f"sig_{phrase.replace(' ', '_')}_{i}.json"}
                for i in range(len(features_list))
            ]
        index_file = os.path.join(SIGNATURES_DIR, "index.json")
        with open(index_file, "w") as f:
            json.dump(index, f, indent=2)

    def record_signature(self, phrase, wav_data):
        """
        Add a voice signature sample for a command phrase.
        Call this multiple times per phrase for better matching.
        """
        features = extract_features(wav_data)
        if not features["energy"]:
            return False

        if phrase not in self.signatures:
            self.signatures[phrase] = []
        self.signatures[phrase].append(features)

        # Save features to disk
        idx = len(self.signatures[phrase]) - 1
        feat_file = os.path.join(
            SIGNATURES_DIR,
            f"sig_{phrase.replace(' ', '_')}_{idx}.json"
        )
        with open(feat_file, "w") as f:
            json.dump(features, f)

        # Save audio too for future reprocessing
        wav_file = os.path.join(
            SIGNATURES_DIR,
            f"sig_{phrase.replace(' ', '_')}_{idx}.wav"
        )
        with open(wav_file, "wb") as f:
            f.write(wav_data)

        self._save_index()
        return True

    def match(self, wav_data, threshold=0.55):
        """
        Match incoming audio against all stored signatures.
        Returns (best_phrase, confidence) or (None, 0).
        """
        if not self.signatures:
            return None, 0.0

        incoming_features = extract_features(wav_data)
        if not incoming_features["energy"]:
            return None, 0.0

        best_phrase = None
        best_score = 0.0

        for phrase, sig_list in self.signatures.items():
            # Compare against all samples for this phrase, take best
            for sig_features in sig_list:
                score = compute_similarity(incoming_features, sig_features)
                if score > best_score:
                    best_score = score
                    best_phrase = phrase

        if best_score >= threshold:
            return best_phrase, best_score
        return None, best_score

    def get_recorded_phrases(self):
        """Return list of phrases that have signatures recorded."""
        return list(self.signatures.keys())

    def get_sample_count(self, phrase):
        """Return number of recorded samples for a phrase."""
        return len(self.signatures.get(phrase, []))
