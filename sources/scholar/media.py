"""Images, sound and video attached to questions.

Files are checked by their content (not their name or the browser's claim), limited in size and
kept in the database. Only plain raster images, audio and video are accepted: no SVG or HTML,
which a browser could run as a page. They are served with their real type, ``nosniff`` and a
download-proof Content-Security-Policy, to staff who can see the question and to students whose
current test contains it.
"""
from flask import Response

MAX_BYTES = 15 * 1024 * 1024
MAX_PER_QUESTION = 6


class MediaProblem(Exception):
    """The upload can't be used; the message is meant for the teacher."""


def sniff(data):
    """(kind, mimetype) from the file's first bytes, or None for anything not allowed."""
    head = data[:16]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image", "image/jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image", "image/gif"
    if head[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image", "image/webp"
    if head[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio", "audio/wav"
    if head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0 and (head[1] & 0x06) != 0):
        return "audio", "audio/mpeg"
    if head.startswith(b"OggS"):
        return ("video", "video/ogg") if b"theora" in data[:200] else ("audio", "audio/ogg")
    if head.startswith(b"fLaC"):
        return "audio", "audio/flac"
    if data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand in (b"M4A ", b"M4B "):
            return "audio", "audio/mp4"
        return "video", "video/mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video", "video/webm"
    return None


def read_upload(storage):
    """(kind, mimetype, filename, bytes) for an uploaded file, or raises MediaProblem."""
    data = storage.read(MAX_BYTES + 1)
    name = (storage.filename or "file")[:255]
    if not data:
        raise MediaProblem(f"“{name}” is empty.")
    if len(data) > MAX_BYTES:
        raise MediaProblem(f"“{name}” is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    found = sniff(data)
    if found is None:
        raise MediaProblem(f"“{name}” is not a supported file. Use PNG, JPEG, GIF or WebP images, MP3, M4A, WAV or OGG sound, or MP4 or WebM video.")
    return found[0], found[1], name, data


def media_response(media):
    return Response(
        bytes(media.data),
        mimetype=media.mimetype,
        headers={
            "Cache-Control": "private, max-age=600",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Content-Disposition": "inline",
        },
    )
