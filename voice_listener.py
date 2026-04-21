"""
Voice Listener — low-level PyAudio stream capture with Voice Activity Detection.
Uses Win32 audio at the stream level (paInt16/paFloat32 direct reads).
No speech_recognition wrapper — raw frames → VAD → WAV → STT engine.
All params driven by crab_settings.ini via settings_manager.
"""
import pyaudio
import wave
import struct
import math
import threading
import json
import os
import io
import time
from datetime import datetime
from collections import deque

from settings_manager import settings
from config import BASE_DIR

TRAINING_DIR = os.path.join(BASE_DIR, "training_data")
os.makedirs(TRAINING_DIR, exist_ok=True)

# PyAudio format mapping
_PA_FORMATS = {
    16: pyaudio.paInt16,
    32: pyaudio.paFloat32,
}


def _rms(frame_data, sample_width):
    """Compute RMS energy of a raw audio frame."""
    if sample_width == 2:
        count = len(frame_data) // 2
        if count == 0:
            return 0.0
        shorts = struct.unpack(f"<{count}h", frame_data)
        return math.sqrt(sum(s * s for s in shorts) / count)
    elif sample_width == 4:
        count = len(frame_data) // 4
        if count == 0:
            return 0.0
        floats = struct.unpack(f"<{count}f", frame_data)
        return math.sqrt(sum(s * s for s in floats) / count) * 32768
    return 0.0


def _frames_to_wav(frames, sample_rate, channels, sample_width):
    """Convert raw audio frames to WAV bytes."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(b"".join(frames))
    return buf.getvalue()


class VoiceListener:
    """
    Low-level voice listener using direct PyAudio streams.
    Reads crab_settings.ini on every listen_once() call for hot-reload.

    Flow:
    1. Open PyAudio stream at configured sample rate / chunk size
    2. Optional ambient noise calibration (auto energy threshold)
    3. Pre-speech ring buffer catches utterance starts
    4. VAD detects speech onset via RMS energy threshold
    5. Records until silence_timeout or max_listen_seconds
    6. Packs WAV → sends to STT engine → returns text
    """

    def __init__(self, on_result=None, on_error=None, on_status=None):
        self.on_result = on_result or (lambda *a: None)
        self.on_error = on_error or (lambda *a: None)
        self.on_status = on_status or (lambda *a: None)
        self._listening = False
        self._thread = None
        self._pa = None
        self._last_sample_file = None

    def listen_once(self):
        """Listen for a single utterance. Non-blocking — runs in background thread."""
        if self._listening:
            return
        self._listening = True
        self._thread = threading.Thread(target=self._do_listen, daemon=True)
        self._thread.start()

    def _log(self, msg):
        if settings.verbose:
            print(f"  [listener] {msg}", flush=True)

    def _do_listen(self):
        """Core listen loop — raw PyAudio stream → VAD → WAV → STT."""
        stream = None
        try:
            # Hot-reload settings
            settings.reload()

            sample_rate = settings.sample_rate
            chunk_size = settings.chunk_size
            channels = settings.channels
            bit_depth = settings.bit_depth
            pa_format = _PA_FORMATS.get(bit_depth, pyaudio.paInt16)
            sample_width = bit_depth // 8

            energy_threshold = settings.energy_threshold
            silence_timeout_s = settings.silence_timeout_ms / 1000.0
            max_listen_s = settings.max_listen_seconds
            pre_speech_ms = settings.pre_speech_buffer_ms
            min_speech_ms = settings.min_speech_ms
            calibration_ms = settings.ambient_calibration_ms
            stream_delay_ms = settings.stream_start_delay_ms

            self._log(f"rate={sample_rate} chunk={chunk_size} fmt={bit_depth}bit "
                      f"threshold={energy_threshold} silence={silence_timeout_s}s")

            self.on_status("listening")

            # ── Open stream ──
            if self._pa is None:
                self._pa = pyaudio.PyAudio()

            device_index = settings.device_index

            stream = self._pa.open(
                format=pa_format,
                channels=channels,
                rate=sample_rate,
                input=True,
                input_device_index=device_index,
                frames_per_buffer=chunk_size,
            )

            # Hardware settle time
            if stream_delay_ms > 0:
                time.sleep(stream_delay_ms / 1000.0)

            # ── Ambient calibration ──
            if calibration_ms > 0 and energy_threshold == 0:
                self._log("calibrating ambient noise...")
                cal_chunks = max(1, int((calibration_ms / 1000.0) * sample_rate / chunk_size))
                rms_values = []
                for _ in range(cal_chunks):
                    data = stream.read(chunk_size, exception_on_overflow=False)
                    rms_values.append(_rms(data, sample_width))
                if rms_values:
                    avg_rms = sum(rms_values) / len(rms_values)
                    energy_threshold = int(avg_rms * 2.5 + 50)
                    self._log(f"calibrated threshold: {energy_threshold} (avg ambient RMS: {avg_rms:.0f})")
                else:
                    energy_threshold = 300

            elif energy_threshold == 0:
                energy_threshold = 300

            self.on_status("speak_now")

            # ── Pre-speech ring buffer ──
            pre_speech_chunks = max(1, int((pre_speech_ms / 1000.0) * sample_rate / chunk_size))
            ring = deque(maxlen=pre_speech_chunks)

            # ── Wait for speech onset ──
            max_wait_chunks = int(max_listen_s * sample_rate / chunk_size)
            speech_detected = False
            chunks_waited = 0

            for _ in range(max_wait_chunks):
                data = stream.read(chunk_size, exception_on_overflow=False)
                rms = _rms(data, sample_width)
                ring.append(data)
                chunks_waited += 1

                if settings.log_audio_levels:
                    bar = "#" * min(50, int(rms / 100))
                    marker = " <<< SPEECH" if rms > energy_threshold else ""
                    print(f"  RMS: {rms:6.0f} |{bar}{marker}", flush=True)

                if rms > energy_threshold:
                    speech_detected = True
                    self._log(f"speech onset at chunk {chunks_waited}, RMS={rms:.0f}")
                    break

            if not speech_detected:
                self.on_error("timeout", "No speech detected \u2014 try again.")
                return

            # ── Record speech ──
            self.on_status("processing")
            recorded_frames = list(ring)  # include pre-speech buffer

            silence_chunks_needed = int(silence_timeout_s * sample_rate / chunk_size)
            max_record_chunks = int(max_listen_s * sample_rate / chunk_size)
            consecutive_silence = 0

            for _ in range(max_record_chunks):
                data = stream.read(chunk_size, exception_on_overflow=False)
                rms = _rms(data, sample_width)
                recorded_frames.append(data)

                if settings.log_audio_levels:
                    bar = "#" * min(50, int(rms / 100))
                    print(f"  REC: {rms:6.0f} |{bar}", flush=True)

                if rms < energy_threshold:
                    consecutive_silence += 1
                    if consecutive_silence >= silence_chunks_needed:
                        self._log(f"silence detected after {len(recorded_frames)} chunks")
                        break
                else:
                    consecutive_silence = 0

            # ── Check minimum speech duration ──
            speech_duration_ms = (len(recorded_frames) * chunk_size / sample_rate) * 1000
            if speech_duration_ms < min_speech_ms:
                self._log(f"speech too short: {speech_duration_ms:.0f}ms < {min_speech_ms}ms")
                self.on_error("too_short", "Speech too short \u2014 try again.")
                return

            self._log(f"captured {len(recorded_frames)} chunks, ~{speech_duration_ms:.0f}ms")

            # ── Pack to WAV ──
            wav_data = _frames_to_wav(recorded_frames, sample_rate, channels, sample_width)
            self._log(f"WAV: {len(wav_data)} bytes")

            # ── Send to STT engine ──
            text, confidence = self._transcribe(wav_data, sample_rate)
            self._log(f"STT result: \"{text}\" (confidence={confidence})")

            # ── Save training data ──
            if settings.get("training", "save_audio", True) or settings.get("training", "save_metadata", True):
                self._save_training_sample(text, confidence, wav_data)

            self.on_result(text, confidence, wav_data)

        except OSError as e:
            self.on_error("microphone", f"Microphone error: {e}")
        except Exception as e:
            self.on_error("unknown", str(e))
        finally:
            if stream:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            self._listening = False

    def _transcribe(self, wav_data, sample_rate):
        """Send WAV to the configured STT engine. Returns (text, confidence)."""
        import speech_recognition as sr

        engine = settings.engine
        language = settings.language

        recognizer = sr.Recognizer()
        audio = sr.AudioData(wav_data, sample_rate, 2)  # sample_width=2 for paInt16

        if engine == "google":
            try:
                text = recognizer.recognize_google(audio, language=language)
                return text, 0.85
            except sr.UnknownValueError:
                return "", 0.0
            except sr.RequestError as e:
                self.on_error("network", f"Google STT error: {e}")
                return "", 0.0

        elif engine == "whisper":
            try:
                text = recognizer.recognize_whisper(
                    audio,
                    model=settings.get("recognition", "whisper_model", "base"),
                    language=language.split("-")[0],
                )
                return text, 0.90
            except Exception as e:
                self.on_error("whisper", f"Whisper error: {e}")
                return "", 0.0

        else:
            self.on_error("config", f"Unknown STT engine: {engine}")
            return "", 0.0

    def _save_training_sample(self, text, confidence, wav_data):
        """Save audio + metadata for training data collection."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        sample = {
            "timestamp": datetime.now().isoformat(),
            "raw_text": text,
            "confidence": confidence,
            "confirmed_text": None,
            "confirmed_command": None,
            "was_correct": None,
            "audio_file": f"sample_{timestamp}.wav",
            "settings_snapshot": {
                "sample_rate": settings.sample_rate,
                "chunk_size": settings.chunk_size,
                "energy_threshold": settings.energy_threshold,
                "engine": settings.engine,
            },
        }

        if settings.get("training", "save_metadata", True):
            meta_file = os.path.join(TRAINING_DIR, f"sample_{timestamp}.json")
            with open(meta_file, "w") as f:
                json.dump(sample, f, indent=2)
            self._last_sample_file = meta_file

        if settings.get("training", "save_audio", True):
            wav_file = os.path.join(TRAINING_DIR, f"sample_{timestamp}.wav")
            with open(wav_file, "wb") as f:
                f.write(wav_data)

    def update_training_sample(self, confirmed_text, confirmed_command, was_correct):
        """Update the last training sample with human confirmation data."""
        if not self._last_sample_file or not os.path.exists(self._last_sample_file):
            return
        try:
            with open(self._last_sample_file, "r") as f:
                sample = json.load(f)
            sample["confirmed_text"] = confirmed_text
            sample["confirmed_command"] = confirmed_command
            sample["was_correct"] = was_correct
            with open(self._last_sample_file, "w") as f:
                json.dump(sample, f, indent=2)
        except Exception:
            pass

    @property
    def is_listening(self):
        return self._listening

    def cleanup(self):
        """Release PyAudio resources."""
        if self._pa:
            self._pa.terminate()
            self._pa = None
