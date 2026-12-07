"""Bounded Mistral audio transcription for a pinned audio or video source."""

from hashlib import sha256
import json
from math import isfinite
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener
from uuid import uuid4

from .ocr import MAX_DOCUMENT, NoRedirects, OcrError
from . import providers
from . import telemetry


MAX_MEDIA = 25 * 1024 * 1024
# An audio file added in the browser: its name, its declared type and its first bytes must agree. The limit is the
# upload limit (12 MiB, the /api/ocr request bound), smaller than the provider limit of 25 MiB.
def _mp3(b):
    """An ID3v2 tag (version 2-4, sync-safe size) or an MPEG audio Layer III frame header. This refuses UTF-16 text
    (FF FE), AAC ADTS (layer 00) and text after "ID3"."""
    if b[:3] == b"ID3":
        return len(b) >= 10 and b[3] in (2, 3, 4) and all(x < 0x80 for x in b[6:10])
    return (len(b) >= 3 and b[0] == 0xFF and b[1] & 0xE0 == 0xE0 and (b[1] >> 3) & 3 != 1 and (b[1] >> 1) & 3 == 1
            and b[2] >> 4 not in (0, 15) and (b[2] >> 2) & 3 != 3)


# The ftyp major brands an audio-only .m4a carries: Apple audio (M4A, M4B) and the generic ISO base media brands that
# phone call recorders write (mp41, mp42, isom, iso2-iso6, dash). QuickTime (qt), HEIF/HEIC images (heic, heix, mif1,
# msf1 ...) and 3GPP (3gp4 ..., not a type the transcription path takes) name none of them.
M4A_BRANDS = {b"M4A ", b"M4B ", b"mp41", b"mp42", b"isom", b"iso2", b"iso3", b"iso4", b"iso5", b"iso6", b"dash"}


def _m4a(b):
    """An ISO media file whose ftyp box names an audio container brand. ponytail: a generic brand does not tell audio
    from video, so an MP4 video renamed .m4a passes; it is stored under its digest, served as audio, and the provider
    transcribes its audio track or refuses it ("could not transcribe this audio"). Telling them apart would need
    reading the track types in the moov box."""
    return b[4:8] == b"ftyp" and int.from_bytes(b[:4], "big") >= 16 and b[8:12] in M4A_BRANDS


UPLOAD_AUDIO = {   # suffix: (type sent to the provider, declared types accepted, content check)
    ".mp3": ("audio/mpeg", {"audio/mpeg", "audio/mp3"}, _mp3),
    ".m4a": ("audio/mp4", {"audio/mp4", "audio/x-m4a", "audio/m4a"}, _m4a),
    ".wav": ("audio/wav", {"audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"},
             lambda b: b[:4] == b"RIFF" and b[8:12] == b"WAVE"),
    ".ogg": ("audio/ogg", {"audio/ogg"}, lambda b: b[:4] == b"OggS"),
}


def is_media_upload(filename, mime):
    return mime.startswith(("audio/", "video/")) or os.path.splitext(filename)[1].lower() in UPLOAD_AUDIO


def checked_upload_audio(filename, mime, payload):
    """The type to send for an audio file added in the browser, or a refusal before any provider call."""
    known = UPLOAD_AUDIO.get(os.path.splitext(filename)[1].lower())
    if known is None or mime.split(";", 1)[0] not in known[1] | {""}:
        raise OcrError(415, "A file added here can be transcribed only as MP3, M4A, WAV or OGG audio.")
    if len(payload) > MAX_DOCUMENT:
        raise OcrError(413, "Audio files added here are limited to 12 MiB.")
    if not known[2](payload):
        raise OcrError(415, "The file content is not MP3, M4A, WAV or OGG audio.")
    return known[0]
MAX_RESPONSE = 8 * 1024 * 1024
MAX_SEGMENTS = 1500       # mapped evidence accepts 1600 lines per source
URL = "https://api.mistral.ai/v1/audio/transcriptions"
AUDIO = {"audio/mpeg", "audio/mp4", "audio/wav", "audio/ogg", "audio/flac", "audio/x-m4a", "audio/webm"}
VIDEO = {"video/mp4", "video/webm", "video/quicktime", "video/x-matroska"}


def configuration():
    key = os.environ.get("MISTRAL_API_KEY", "").strip()
    return MistralTranscribe(key, os.environ.get("MISTRAL_AUDIO_MODEL", "voxtral-mini-latest"))


class MistralTranscribe:
    def __init__(self, key, model="voxtral-mini-latest", *, opener=None):
        self._key = key if key and not any(c.isspace() for c in key) else ""
        self.model = model
        self._opener = opener if opener is not None else build_opener(NoRedirects())

    @property
    def available(self):
        return bool(self._key)

    def process(self, filename, mime, payload, *, source_id=None):
        mime = mime.split(";", 1)[0]
        if len(payload) > MAX_MEDIA:
            raise OcrError(413, "Transcription files are limited to 25 MiB")
        if mime not in AUDIO | VIDEO:
            raise OcrError(415, "Transcription accepts audio or video files")
        if not self.available:
            raise OcrError(503, "Mistral transcription is unavailable. Configure MISTRAL_API_KEY on the server.")
        sent_name, sent_mime, sent = filename, mime, payload
        if mime in VIDEO:
            sent_name, sent_mime, sent = "audio.wav", "audio/wav", self._audio_track(payload)
        result = self._post(sent_name, sent_mime, sent)
        text, segments = validated_segments(result)
        source = {"filename": filename, "mimeType": mime, "sha256": sha256(payload).hexdigest()}
        if source_id is not None:
            source["id"] = source_id
        return {"status": "completed", "provider": "mistral", "model": result["model"], "source": source,
                "pages": [{"index": 0, "markdown": text, "segments": segments}]}

    @staticmethod
    def _audio_track(payload):
        # ponytail: video needs ffmpeg on the server; without it video stays refused.
        if not shutil.which("ffmpeg"):
            raise OcrError(415, "Video transcription needs ffmpeg on the server. Use an audio file.")
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder, "in"), Path(folder, "out.wav")
            source.write_bytes(payload)
            try:
                done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-i",
                                       str(source), "-vn", "-ac", "1", "-ar", "16000", "-y", str(target)],
                                      capture_output=True, timeout=120)
            except (OSError, subprocess.TimeoutExpired):
                raise OcrError(422, "The audio track could not be extracted from this video.") from None
            if done.returncode or not target.is_file():
                raise OcrError(422, "The audio track could not be extracted from this video.")
            audio = target.read_bytes()
        if len(audio) > MAX_MEDIA:
            raise OcrError(413, "The extracted audio track exceeds 25 MiB. Use a shorter video.")
        return audio

    @telemetry.traced("provider.transcribe", "TOOL")
    def _post(self, name, mime, data):
        boundary = uuid4().hex
        fields = {"model": self.model, "diarize": "true", "timestamp_granularities": "segment"}
        body = b"".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
            for key, value in fields.items())
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{_ascii(name)}"\r\n'
                 f"Content-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
        request = Request(providers.url("transcribe"), method="POST", data=body, headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}", "Authorization": "Bearer " + self._key})
        try:
            with self._opener.open(request, timeout=300) as response:
                raw = response.read(MAX_RESPONSE + 1)
        except HTTPError as error:
            raise OcrError(502, {
                401: "Mistral rejected the server credential.", 403: "Mistral denied the transcription request.",
                413: "Mistral rejected the audio size.", 429: "Mistral transcription rate limit reached.",
            }.get(error.code, "Mistral transcription had a temporary problem. Try again." if error.code >= 500
                  else "Mistral could not transcribe this audio.")) from None   # a 4xx fails again on retry (review I1)
        except (URLError, TimeoutError, OSError):
            raise OcrError(502, "Mistral transcription connection failed or timed out.") from None
        if len(raw) > MAX_RESPONSE:
            raise OcrError(502, "Mistral transcription response exceeded the local size limit.")
        try:
            return json.loads(raw)
        except (ValueError, UnicodeError):
            raise OcrError(502, "Mistral returned unreadable transcription output.") from None


def _ascii(name):
    return "".join(c if c.isascii() and c.isprintable() and c not in '"\\' else "_" for c in name)


def validated_segments(result):
    """One line of text per segment plus aligned time, speaker and language."""
    invalid = OcrError(502, "Mistral returned invalid transcription data.")
    if not isinstance(result, dict) or not isinstance(result.get("model"), str) or not result["model"]:
        raise invalid
    raw = result.get("segments")
    if not isinstance(raw, list) or not 0 < len(raw) <= MAX_SEGMENTS:
        raise invalid
    lines, segments = [], []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            raise invalid
        start, end = item.get("start"), item.get("end")
        if (type(start) not in (int, float) or type(end) not in (int, float)
                or not (isfinite(start) and isfinite(end)) or not 0 <= start <= end):
            raise invalid
        speaker, language = item.get("speaker_id"), item.get("language") or result.get("language")
        if not (speaker is None or isinstance(speaker, str)) or not (language is None or isinstance(language, str)):
            raise invalid
        text = " ".join(item["text"].split())
        if not text:
            continue
        lines.append(text)
        segments.append({"startSeconds": float(start), "endSeconds": float(end),
                         "speaker": speaker, "language": language})
    if not lines:
        raise invalid
    return "\n".join(lines), segments
