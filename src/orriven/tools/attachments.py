"""Session attachment ingestion, multimodal image formatting, and embedding chunk retrieval."""

from __future__ import annotations

import base64
import binascii
import importlib
import importlib.util
import io
import logging
import mimetypes
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from orriven.core.models import ChatAttachment, new_id
from orriven.llm.router import LLMRouter
from orriven.memory.engine import cosine_similarity, embed_text_with_router

logger = logging.getLogger(__name__)

MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024
MAX_ATTACHMENTS_PER_MESSAGE = 8
MAX_IMAGES_PER_PROMPT = 4
ATTACHMENTS_REL_DIR = ".orriven/attachments"

IMAGE_MIME_MAP: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".csv",
    ".tsv",
    ".html",
    ".htm",
    ".css",
    ".scss",
    ".sql",
    ".xml",
    ".svg",
    ".log",
    ".sh",
    ".ps1",
    ".rs",
    ".go",
    ".java",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".ini",
    ".cfg",
    ".env",
}
_SAFE_ATTACHMENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class AttachmentUploadInput(BaseModel):
    """Attachment uploaded inline via base64/data-URL or referenced via local path."""

    name: str
    mime_type: str | None = None
    data_url: str | None = None
    data_base64: str | None = None
    local_path: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)


def sanitize_attachment_name(name: str) -> str:
    """Normalize an uploaded filename to a safe workspace leaf name."""
    leaf = Path(name.strip() or "attachment").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", leaf).strip("._")
    if not cleaned:
        return "attachment.bin"
    if len(cleaned) <= 80:
        return cleaned
    stem = Path(cleaned).stem[:60]
    suffix = Path(cleaned).suffix[:18]
    return f"{stem}{suffix}"


def decode_base64_payload(payload: str) -> tuple[str | None, bytes]:
    """Decode a data URL or raw base64 string into (optional_mime, raw_bytes)."""
    raw_str = payload.strip()
    detected_mime: str | None = None
    if raw_str.startswith("data:") and "," in raw_str:
        header, b64_part = raw_str.split(",", 1)
        mime_seg = header[5:].split(";", 1)[0].strip().lower()
        if mime_seg:
            detected_mime = mime_seg
        raw_str = b64_part.strip()
    try:
        decoded = base64.b64decode(raw_str, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 attachment payload.") from exc
    if len(decoded) > MAX_ATTACHMENT_BYTES:
        raise ValueError(
            f"Attachment exceeds maximum size ({MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB)."
        )
    return detected_mime, decoded


def _extract_pdf_text(raw: bytes) -> str:
    """Extract text from PDF bytes using pypdf when installed or a basic literal fallback."""
    if importlib.util.find_spec("pypdf") is not None:
        try:
            pypdf_mod = importlib.import_module("pypdf")
            reader = pypdf_mod.PdfReader(io.BytesIO(raw))
            pages = [(page.extract_text() or "").strip() for page in reader.pages[:40]]
            joined = "\n\n".join(p for p in pages if p)
            if joined.strip():
                return joined
        except Exception as exc:
            logger.debug("pypdf PDF extraction fallback triggered: %s", exc)
    # Lightweight fallback for uncompressed text literals inside simple PDFs
    matches = re.findall(rb"\(([^()\\]{3,300})\)", raw[:512_000])
    pieces = [m.decode("latin-1", errors="ignore").strip() for m in matches[:400]]
    cleaned = " ".join(p for p in pieces if any(ch.isalpha() for ch in p))
    return cleaned.strip()


def _extract_text_if_supported(
    raw: bytes,
    *,
    mime_type: str,
    suffix: str,
) -> tuple[Literal["image", "text", "binary"], str]:
    """Classify an attachment as image/text/binary and return extracted text when applicable."""
    norm_mime = "image/jpeg" if mime_type == "image/jpg" else mime_type.lower().strip()
    if norm_mime in IMAGE_MIME_MAP or (
        suffix.lower() in IMAGE_EXTENSIONS and norm_mime != "image/svg+xml"
    ):
        return "image", ""

    if suffix.lower() == ".pdf" or norm_mime == "application/pdf":
        pdf_text = _extract_pdf_text(raw)
        return ("text", pdf_text) if pdf_text else ("binary", "")

    looks_textual = (
        suffix.lower() in TEXT_EXTENSIONS
        or norm_mime.startswith("text/")
        or norm_mime
        in {
            "application/json",
            "application/xml",
            "application/javascript",
            "application/x-yaml",
            "image/svg+xml",
        }
    )
    if b"\x00" not in raw[:8192]:
        try:
            decoded = raw.decode("utf-8")
            return "text", decoded
        except UnicodeDecodeError:
            if looks_textual:
                return "text", raw.decode("utf-8", errors="replace")
    return "binary", ""


def _store_attachment_bytes(
    *,
    raw: bytes,
    name: str,
    mime_hint: str | None,
    session_id: str,
    project_root: Path,
) -> ChatAttachment:
    """Validate and save raw attachment bytes into `.orriven/attachments/`."""
    if len(raw) > MAX_ATTACHMENT_BYTES:
        raise ValueError(
            f"Attachment '{name}' exceeds maximum size "
            f"({MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB)."
        )
    safe_name = sanitize_attachment_name(name)
    suffix = Path(safe_name).suffix.lower()
    guessed_mime, _ = mimetypes.guess_type(safe_name)
    mime_type = (mime_hint or guessed_mime or "application/octet-stream").lower().strip()
    if mime_type == "image/jpg":
        mime_type = "image/jpeg"
    if not suffix and mime_type in IMAGE_MIME_MAP:
        suffix = IMAGE_MIME_MAP[mime_type]
        safe_name = f"{safe_name}{suffix}"

    kind, text_body = _extract_text_if_supported(raw, mime_type=mime_type, suffix=suffix)
    if kind == "image" and not mime_type.startswith("image/"):
        ext_mime, _ = mimetypes.guess_type(safe_name)
        mime_type = ext_mime or "image/png"

    att_id = new_id("att")
    dest_dir = project_root.resolve() / ATTACHMENTS_REL_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    disk_name = f"{att_id}_{safe_name}"
    dest_path = dest_dir / disk_name
    dest_path.write_bytes(raw)

    rel_path = f"{ATTACHMENTS_REL_DIR}/{disk_name}"
    preview = ""
    if kind == "text" and text_body.strip():
        preview = text_body.strip()[:600]
        sidecar = dest_dir / f"{att_id}.extracted.txt"
        sidecar.write_text(text_body, encoding="utf-8")

    return ChatAttachment(
        attachment_id=att_id,
        name=safe_name,
        mime_type=mime_type,
        kind=kind,
        size_bytes=len(raw),
        rel_path=rel_path,
        url=f"/api/sessions/{session_id}/attachments/{att_id}",
        extracted_preview=preview,
    )


def ingest_session_attachments(
    uploads: list[AttachmentUploadInput],
    *,
    session_id: str,
    project_root: Path,
) -> list[ChatAttachment]:
    """Persist uploaded/local attachments for a SessionMessage and return normalized metadata."""
    if len(uploads) > MAX_ATTACHMENTS_PER_MESSAGE:
        raise ValueError(
            f"Too many attachments ({len(uploads)}); max {MAX_ATTACHMENTS_PER_MESSAGE} per message."
        )
    stored: list[ChatAttachment] = []
    for item in uploads:
        mime_hint = item.mime_type
        if item.data_url or item.data_base64:
            detected_mime, raw = decode_base64_payload(item.data_url or item.data_base64 or "")
            mime_hint = detected_mime or mime_hint
            stored.append(
                _store_attachment_bytes(
                    raw=raw,
                    name=item.name,
                    mime_hint=mime_hint,
                    session_id=session_id,
                    project_root=project_root,
                )
            )
        elif item.local_path:
            src = Path(item.local_path).expanduser().resolve()
            if not src.exists() or not src.is_file():
                raise ValueError(f"Attached file not found: {item.local_path}")
            raw = src.read_bytes()
            stored.append(
                _store_attachment_bytes(
                    raw=raw,
                    name=item.name or src.name,
                    mime_hint=mime_hint,
                    session_id=session_id,
                    project_root=project_root,
                )
            )
        else:
            raise ValueError(f"Attachment '{item.name}' is missing data or local_path.")
    return stored


def resolve_session_attachment_file(
    project_root: Path, attachment_id: str
) -> tuple[Path, str] | None:
    """Resolve an attachment_id cleanly inside `{project_root}/.orriven/attachments`."""
    if not _SAFE_ATTACHMENT_ID_RE.match(attachment_id):
        return None
    att_dir = (project_root.resolve() / ATTACHMENTS_REL_DIR).resolve()
    if not att_dir.exists():
        return None
    for candidate in sorted(att_dir.glob(f"{attachment_id}_*")):
        resolved = candidate.resolve()
        if resolved.is_file() and att_dir in resolved.parents:
            guessed_mime, _ = mimetypes.guess_type(resolved.name)
            return resolved, guessed_mime or "application/octet-stream"
    return None


def load_attachment_text(project_root: Path, attachment: ChatAttachment) -> str:
    """Read full extracted text for a stored attachment if available."""
    att_dir = project_root.resolve() / ATTACHMENTS_REL_DIR
    sidecar = att_dir / f"{attachment.attachment_id}.extracted.txt"
    if sidecar.exists() and sidecar.is_file():
        return sidecar.read_text(encoding="utf-8", errors="replace")
    raw_file = project_root.resolve() / attachment.rel_path
    if raw_file.exists() and raw_file.is_file() and attachment.kind == "text":
        return raw_file.read_text(encoding="utf-8", errors="replace")
    return attachment.extracted_preview


def chunk_text(text: str, *, chunk_size: int = 1000, overlap: int = 150) -> list[str]:
    """Split text into overlapping character windows for embedding retrieval."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]
    step = max(120, chunk_size - overlap)
    chunks: list[str] = []
    start = 0
    while start < len(cleaned):
        piece = cleaned[start : start + chunk_size].strip()
        if piece:
            chunks.append(piece)
        if start + chunk_size >= len(cleaned):
            break
        start += step
    return chunks


def _lexical_overlap_score(query: str, text: str) -> float:
    q_tokens = set(re.findall(r"[a-z0-9_]{2,}", query.lower()))
    if not q_tokens:
        return 0.0
    t_tokens = set(re.findall(r"[a-z0-9_]{2,}", text.lower()))
    if not t_tokens:
        return 0.0
    return len(q_tokens & t_tokens) / max(1, len(q_tokens))


async def retrieve_relevant_attachment_context(
    *,
    query: str,
    attachments: list[ChatAttachment],
    project_root: Path,
    llm: LLMRouter,
    top_k: int = 6,
    inline_char_limit: int = 3200,
) -> tuple[str, list[ChatAttachment]]:
    """Build concise prompt context from attached images & semantically ranked text chunks."""
    if not attachments:
        return "", []

    lines: list[str] = ["Attached user context (saved inside workspace):"]
    image_atts: list[ChatAttachment] = []
    chunk_records: list[tuple[ChatAttachment, int, int, str]] = []
    text_blobs: list[tuple[ChatAttachment, str]] = []

    for att in attachments:
        kb = max(1, (att.size_bytes + 1023) // 1024)
        if att.kind == "image":
            image_atts.append(att)
            lines.append(
                f"- [Image] `{att.name}` ({att.mime_type}, ~{kb} KB) saved at `{att.rel_path}` "
                "(attached visually below)"
            )
        elif att.kind == "text":
            full_text = load_attachment_text(project_root, att)
            text_blobs.append((att, full_text))
            lines.append(
                f"- [File] `{att.name}` ({att.mime_type}, ~{kb} KB, {len(full_text)} chars) "
                f"saved at `{att.rel_path}`"
            )
        else:
            lines.append(
                f"- [Binary] `{att.name}` ({att.mime_type}, ~{kb} KB) saved at `{att.rel_path}`"
            )

    total_text_chars = sum(len(body) for _, body in text_blobs)
    if total_text_chars > 0:
        if total_text_chars <= inline_char_limit:
            lines.append("\nFull attached file contents:")
            for att, body in text_blobs:
                lines.append(f"--- {att.name} ({att.rel_path}) ---\n{body.strip()}")
        else:
            for att, body in text_blobs:
                chunks = chunk_text(body)
                for idx, chunk in enumerate(chunks, start=1):
                    chunk_records.append((att, idx, len(chunks), chunk))

            q_text = query.strip() or " ".join(att.name for att, _ in text_blobs)
            q_vec = await embed_text_with_router(llm, q_text)
            scored: list[tuple[float, ChatAttachment, int, int, str]] = []
            for att, idx, total_chunks, chunk in chunk_records:
                c_vec = await embed_text_with_router(llm, chunk)
                sem = cosine_similarity(q_vec, c_vec)
                lex = _lexical_overlap_score(q_text, chunk)
                scored.append((sem + 0.35 * lex, att, idx, total_chunks, chunk))
            scored.sort(key=lambda item: item[0], reverse=True)

            emb_model = llm.settings.embedding_model or "local-projection"
            lines.append(
                f"\nTop semantic attachment excerpts (embedding model: `{emb_model}`):"
            )
            for _, att, idx, total_chunks, chunk in scored[:top_k]:
                lines.append(
                    f"--- {att.name} chunk {idx}/{total_chunks} ({att.rel_path}) ---\n{chunk}"
                )

    return "\n".join(lines), image_atts


def build_multimodal_user_content(
    text: str,
    *,
    project_root: Path,
    attachments: list[ChatAttachment],
    include_images: bool = True,
    max_images: int = MAX_IMAGES_PER_PROMPT,
) -> str | list[dict[str, Any]]:
    """Build plain string or OpenAI/LiteLLM multimodal parts array when images are present."""
    if not include_images or not attachments:
        return text

    image_parts: list[dict[str, Any]] = []
    root = project_root.resolve()
    for att in attachments:
        if att.kind != "image":
            continue
        file_path = (root / att.rel_path).resolve()
        if not file_path.exists() or not file_path.is_file():
            continue
        if len(image_parts) >= max_images:
            break
        raw = file_path.read_bytes()
        b64 = base64.b64encode(raw).decode("ascii")
        image_parts.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:{att.mime_type};base64,{b64}"},
            }
        )

    if not image_parts:
        return text
    return [{"type": "text", "text": text}, *image_parts]
