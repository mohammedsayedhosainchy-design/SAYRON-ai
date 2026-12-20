"""Strict, root-confined File Management module for Stage 8 Computer Operator Engine."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from app.modules.computer_operator.types import ValidationError

# System directories that must never be added as allowed automation roots.
_BLOCKED_WINDOWS_ROOT_NAMES = (
    "windows",
    "system32",
    "syswow64",
    "program files",
    "program files (x86)",
    "programdata",
    "recovery",
    "$recycle.bin",
)

_TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".csv",
    ".tsv",
    ".json",
    ".yaml",
    ".yml",
    ".log",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".css",
    ".html",
    ".xml",
    ".ini",
    ".toml",
    ".sql",
}

MAX_READ_BYTES = 512_000  # 512 KB cap for safe document reading


def _is_system_directory(path: Path) -> bool:
    parts = [p.lower() for p in path.parts]
    if any(name in parts[:3] for name in _BLOCKED_WINDOWS_ROOT_NAMES):
        return True
    if sys.platform != "win32" and str(path) in {"/", "/etc", "/bin", "/sbin", "/usr", "/boot", "/proc", "/sys"}:
        return True
    return False


class ControlledFileManager:
    """Confines every file operation strictly inside user-authorized root directories."""

    def __init__(self, allowed_roots: list[Path] | None = None) -> None:
        self._lock = threading.Lock()
        self._allowed_roots: list[Path] = []
        for root in allowed_roots or []:
            self.add_allowed_root(root)

    def get_allowed_roots(self) -> list[str]:
        with self._lock:
            return [str(r) for r in self._allowed_roots]

    def set_allowed_roots(self, paths: list[str | Path]) -> list[str]:
        resolved: list[Path] = []
        for raw in paths:
            candidate = Path(str(raw)).expanduser().resolve()
            if not candidate.exists() or not candidate.is_dir():
                raise ValidationError(f"Allowed directory does not exist: {candidate}")
            if _is_system_directory(candidate):
                raise ValidationError(f"Refused to grant access to system directory: {candidate}")
            if candidate not in resolved:
                resolved.append(candidate)
        with self._lock:
            self._allowed_roots = resolved
            return [str(r) for r in self._allowed_roots]

    def add_allowed_root(self, path: str | Path) -> Path:
        candidate = Path(str(path)).expanduser().resolve()
        if not candidate.exists() or not candidate.is_dir():
            raise ValidationError(f"Allowed directory does not exist: {candidate}")
        if _is_system_directory(candidate):
            raise ValidationError(f"Refused to grant access to system directory: {candidate}")
        with self._lock:
            if candidate not in self._allowed_roots:
                self._allowed_roots.append(candidate)
        return candidate

    def resolve_safe_path(self, raw_path: str | Path, *, allow_nonexistent: bool = True) -> Path:
        if not raw_path or not str(raw_path).strip():
            raise ValidationError("File path cannot be empty.")
        raw_str = str(raw_path).strip()
        if "\x00" in raw_str:
            raise ValidationError("Invalid file path.")

        target = Path(raw_str).expanduser().resolve()
        with self._lock:
            roots = list(self._allowed_roots)
        if not roots:
            raise ValidationError(
                "No authorized folders are configured for File Access yet. Add an allowed folder in Computer Control."
            )

        inside = False
        for root in roots:
            try:
                target.relative_to(root)
                inside = True
                break
            except ValueError:
                continue

        if not inside:
            raise ValidationError(
                f"Access denied: '{target}' is outside authorized Computer Control folders."
            )
        if _is_system_directory(target):
            raise ValidationError(f"Refused access to protected system path: '{target}'.")
        if not allow_nonexistent and not target.exists():
            raise ValidationError(f"Path does not exist: '{target}'.")
        return target

    def destination_exists(self, raw_path: str | Path) -> bool:
        try:
            target = self.resolve_safe_path(raw_path, allow_nonexistent=True)
            return target.exists()
        except ValidationError:
            return False

    def search(self, query: str, *, root: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        clean_query = query.strip().lower()
        max_items = max(1, min(int(limit), 200))
        with self._lock:
            roots = [self.resolve_safe_path(root, allow_nonexistent=False)] if root else list(self._allowed_roots)
        if not roots:
            raise ValidationError("No authorized folders are configured for File Access yet.")

        matches: list[dict[str, Any]] = []
        for base in roots:
            for dirpath, dirnames, filenames in os.walk(base):
                # Skip hidden dot-dirs and heavy build/dependency folders.
                dirnames[:] = [
                    d for d in dirnames if not d.startswith(".") and d not in {"node_modules", "__pycache__", ".git"}
                ]
                for name in [*dirnames, *filenames]:
                    if clean_query and clean_query not in name.lower():
                        continue
                    full = Path(dirpath) / name
                    try:
                        resolved = full.resolve()
                        resolved.relative_to(base)
                        stat = resolved.stat()
                    except (OSError, ValueError):
                        continue
                    matches.append(
                        {
                            "name": name,
                            "path": str(resolved),
                            "is_dir": resolved.is_dir(),
                            "size_bytes": 0 if resolved.is_dir() else stat.st_size,
                        }
                    )
                    if len(matches) >= max_items:
                        return matches
        return matches

    def create_folder(self, folder_path: str) -> dict[str, Any]:
        target = self.resolve_safe_path(folder_path, allow_nonexistent=True)
        target.mkdir(parents=True, exist_ok=True)
        return {"path": str(target), "created": True}

    def copy_item(self, source_path: str, destination_path: str, *, overwrite: bool = False) -> dict[str, Any]:
        src = self.resolve_safe_path(source_path, allow_nonexistent=False)
        dst = self.resolve_safe_path(destination_path, allow_nonexistent=True)
        if dst.exists() and not overwrite:
            raise ValidationError(f"Destination already exists: '{dst}'. Explicit overwrite confirmation is required.")
        if src == dst:
            raise ValidationError("Source and destination paths are identical.")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        return {"source": str(src), "destination": str(dst), "copied": True}

    def move_item(self, source_path: str, destination_path: str, *, overwrite: bool = False) -> dict[str, Any]:
        src = self.resolve_safe_path(source_path, allow_nonexistent=False)
        dst = self.resolve_safe_path(destination_path, allow_nonexistent=True)
        if dst.exists() and not overwrite:
            raise ValidationError(f"Destination already exists: '{dst}'. Explicit overwrite confirmation is required.")
        if src == dst:
            raise ValidationError("Source and destination paths are identical.")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            if dst.is_dir():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        shutil.move(str(src), str(dst))
        return {"source": str(src), "destination": str(dst), "moved": True}

    def rename_item(self, source_path: str, new_name: str, *, overwrite: bool = False) -> dict[str, Any]:
        src = self.resolve_safe_path(source_path, allow_nonexistent=False)
        clean_name = new_name.strip()
        if not clean_name or "/" in clean_name or "\\" in clean_name or clean_name in {".", ".."}:
            raise ValidationError("New filename must be a simple name without path separators.")
        dst = self.resolve_safe_path(src.parent / clean_name, allow_nonexistent=True)
        if dst.exists() and not overwrite:
            raise ValidationError(f"Target name already exists: '{dst}'. Explicit overwrite confirmation is required.")
        if dst.exists():
            if dst.is_dir():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        src.rename(dst)
        return {"source": str(src), "destination": str(dst), "renamed": True}

    def delete_item(self, target_path: str) -> dict[str, Any]:
        target = self.resolve_safe_path(target_path, allow_nonexistent=False)
        with self._lock:
            if target in self._allowed_roots:
                raise ValidationError("Refused to delete an authorized root folder itself.")
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return {"path": str(target), "deleted": True}

    def open_file(self, target_path: str) -> dict[str, Any]:
        target = self.resolve_safe_path(target_path, allow_nonexistent=False)
        if sys.platform == "win32" and hasattr(os, "startfile"):
            os.startfile(str(target))  # type: ignore[attr-defined]  # noqa: S606
            return {"path": str(target), "opened": True}
        opener = shutil.which("xdg-open") if sys.platform.startswith("linux") else shutil.which("open")
        if not opener:
            raise ValidationError("No OS file opener is available in this environment.")
        subprocess.Popen([opener, str(target)], shell=False)  # noqa: S603
        return {"path": str(target), "opened": True}

    def read_document(self, target_path: str, *, max_chars: int = 12_000) -> dict[str, Any]:
        target = self.resolve_safe_path(target_path, allow_nonexistent=False)
        if not target.is_file():
            raise ValidationError(f"Not a readable file: '{target}'.")
        ext = target.suffix.lower()
        cap = max(200, min(int(max_chars), 50_000))

        if ext in _TEXT_EXTENSIONS:
            raw = target.read_bytes()[:MAX_READ_BYTES]
            text = raw.decode("utf-8", errors="replace")
            truncated = len(text) > cap or target.stat().st_size > MAX_READ_BYTES
            return {
                "path": str(target),
                "format": ext.lstrip(".") or "text",
                "content": text[:cap],
                "truncated": truncated,
            }

        if ext == ".pdf":
            try:
                from pypdf import PdfReader  # type: ignore[import-not-found]
            except ImportError as exc:
                raise ValidationError(
                    "PDF text extraction requires optional package 'pypdf' on Windows."
                ) from exc
            reader = PdfReader(str(target))
            pages = [page.extract_text() or "" for page in reader.pages[:40]]
            text = "\n\n".join(pages).strip()
            return {
                "path": str(target),
                "format": "pdf",
                "content": text[:cap],
                "truncated": len(text) > cap,
                "pages": len(reader.pages),
            }

        if ext == ".docx":
            try:
                import docx  # type: ignore[import-not-found]
            except ImportError as exc:
                raise ValidationError(
                    "DOCX text extraction requires optional package 'python-docx' on Windows."
                ) from exc
            document = docx.Document(str(target))
            text = "\n".join(p.text for p in document.paragraphs).strip()
            return {
                "path": str(target),
                "format": "docx",
                "content": text[:cap],
                "truncated": len(text) > cap,
            }

        raise ValidationError(
            f"Unsupported document format '{ext or '(none)'}'. Supported: text/code/CSV/JSON/MD, PDF (with pypdf), DOCX (with python-docx)."
        )
