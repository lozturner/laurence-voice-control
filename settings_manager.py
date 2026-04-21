"""
Settings Manager — reads/writes crab_settings.ini.
Provides live-reloading dict access to all settings.
The INI file is the single source of truth.
"""
import configparser
import os

_INI_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "crab_settings.ini")

# Type coercion map: section.key -> type
_TYPES = {
    "audio.device_index": int,
    "audio.sample_rate": int,
    "audio.chunk_size": int,
    "audio.channels": int,
    "audio.bit_depth": int,
    "detection.energy_threshold": int,
    "detection.silence_timeout_ms": int,
    "detection.max_listen_seconds": int,
    "detection.pre_speech_buffer_ms": int,
    "detection.min_speech_ms": int,
    "latency.ambient_calibration_ms": int,
    "latency.stream_start_delay_ms": int,
    "latency.result_timeout_ms": int,
    "confirmation.auto_execute_above": float,
    "confirmation.popup_timeout_seconds": int,
    "confirmation.require_confirmation": bool,
    "signatures.enabled": bool,
    "signatures.fallback_threshold": float,
    "signatures.match_threshold": float,
    "signatures.dtw_window": int,
    "training.save_audio": bool,
    "training.save_metadata": bool,
    "training.max_samples": int,
    "ui.icon_size": int,
    "ui.notification_duration_ms": int,
    "debug.verbose": bool,
    "debug.log_audio_levels": bool,
    "debug.dry_run": bool,
}


def _coerce(section, key, raw_value):
    """Convert string value from INI to the correct Python type."""
    lookup = f"{section}.{key}"
    target_type = _TYPES.get(lookup, str)
    if target_type is bool:
        return raw_value.lower() in ("true", "1", "yes", "on")
    return target_type(raw_value)


class Settings:
    """Live-reloading settings backed by crab_settings.ini."""

    def __init__(self, ini_path=None):
        self._path = ini_path or _INI_PATH
        self._parser = configparser.ConfigParser()
        self._cache = {}
        self.reload()

    def reload(self):
        """Re-read the INI file from disk."""
        self._parser.read(self._path, encoding="utf-8")
        self._cache = {}
        for section in self._parser.sections():
            self._cache[section] = {}
            for key, val in self._parser.items(section):
                self._cache[section][key] = _coerce(section, key, val)

    def get(self, section, key, default=None):
        """Get a setting value. Returns typed Python value."""
        try:
            return self._cache[section][key]
        except KeyError:
            return default

    def set(self, section, key, value):
        """Set a value and write to disk immediately."""
        if not self._parser.has_section(section):
            self._parser.add_section(section)
        self._parser.set(section, key, str(value).lower() if isinstance(value, bool) else str(value))
        self._cache.setdefault(section, {})[key] = value
        self._save()

    def _save(self):
        """Write current state to INI file."""
        with open(self._path, "w", encoding="utf-8") as f:
            self._parser.write(f)

    def all_sections(self):
        """Return all section names."""
        return list(self._cache.keys())

    def all_in_section(self, section):
        """Return dict of all key-value pairs in a section."""
        return dict(self._cache.get(section, {}))

    def ini_path(self):
        """Return the path to the INI file for display/editing."""
        return self._path

    # ─── Convenience accessors for hot paths ───

    @property
    def device_index(self):
        v = self.get("audio", "device_index", -1)
        return None if v == -1 else v

    @property
    def sample_rate(self):
        return self.get("audio", "sample_rate", 16000)

    @property
    def chunk_size(self):
        return self.get("audio", "chunk_size", 512)

    @property
    def channels(self):
        return self.get("audio", "channels", 1)

    @property
    def bit_depth(self):
        return self.get("audio", "bit_depth", 16)

    @property
    def energy_threshold(self):
        return self.get("detection", "energy_threshold", 0)

    @property
    def silence_timeout_ms(self):
        return self.get("detection", "silence_timeout_ms", 1500)

    @property
    def max_listen_seconds(self):
        return self.get("detection", "max_listen_seconds", 8)

    @property
    def pre_speech_buffer_ms(self):
        return self.get("detection", "pre_speech_buffer_ms", 300)

    @property
    def min_speech_ms(self):
        return self.get("detection", "min_speech_ms", 200)

    @property
    def ambient_calibration_ms(self):
        return self.get("latency", "ambient_calibration_ms", 300)

    @property
    def stream_start_delay_ms(self):
        return self.get("latency", "stream_start_delay_ms", 50)

    @property
    def engine(self):
        return self.get("recognition", "engine", "google")

    @property
    def language(self):
        return self.get("recognition", "language", "en-GB")

    @property
    def verbose(self):
        return self.get("debug", "verbose", False)

    @property
    def log_audio_levels(self):
        return self.get("debug", "log_audio_levels", False)

    @property
    def dry_run(self):
        return self.get("debug", "dry_run", False)


# Module-level singleton — import and use directly
settings = Settings()
