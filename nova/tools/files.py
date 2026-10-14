"""File management inside your personal folders.

Safety rules here (on top of the FileScope sandbox):
  * Nothing is ever permanently deleted: deletes AND overwritten files go to
    the Recycle Bin, so you can always get them back.
  * Deleting or overwriting is HIGH risk: you must click Yes.
  * Moving/copying/renaming without overwriting is LOW (and undoable with
    "undo that"). Moving more than 20 items at once asks first.
  * Nova never runs files. It can open documents/pictures/music, but refuses
    programs and scripts, and won't rename a file into a program (.exe etc).
"""
from __future__ import annotations
import datetime
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import time

from ..security.files import (EXECUTABLE_EXTS, ScopeError, extract_zip_safely, inspect_zip, unique_path)
from ..security.policy import Tier
from .base import ActionPlan, Context, Tool, ToolError, ToolResult
from ..proc import clean_launch

KINDS = {
    "zip": {".zip"}, "archive": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "pdf": {".pdf"}, "document": {".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".pages"},
    "spreadsheet": {".xls", ".xlsx", ".csv", ".ods"}, "presentation": {".ppt", ".pptx", ".odp", ".key"},
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".tiff"},
    "video": {".mp4", ".mov", ".mkv", ".avi", ".webm", ".wmv"},
    "audio": {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"},
}
BULK_CONFIRM = 20
MAX_SCAN = 50_000
MAX_DEPTH = 6


def recycle(path: str) -> None:
    from send2trash import send2trash
    send2trash(path)


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _when(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts).strftime("%b %d %H:%M")


def _resolve(ctx: Context, path: str, *, must_exist=False, allow_root=True) -> str:
    try:
        real = ctx.scope.resolve(path, allow_root=allow_root)
    except ScopeError as e:
        raise ToolError(str(e), security=True)
    if must_exist and not os.path.exists(real):
        raise ToolError(f"I can't find '{path}'.")
    return real


class UndoJournal:
    """Remembers recent file changes so 'undo that' can reverse them."""

    def __init__(self, path: str | None):
        self.path = path
        self.entries: list[dict] = []
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    self.entries = [e for e in data if isinstance(e, dict)][-50:]
            except (OSError, ValueError):
                pass

    def _save(self):
        if not self.path:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.entries[-50:], f)
        os.replace(tmp, self.path)

    def record(self, summary: str, moves=(), created=()):
        self.entries.append({"summary": summary, "moves": [list(m) for m in moves],
                             "created": list(created), "time": time.time()})
        self._save()

    def last(self) -> dict | None:
        return self.entries[-1] if self.entries else None

    def pop(self):
        if self.entries:
            self.entries.pop()
            self._save()


def _top_level(paths: list[str]) -> list[str]:
    s = set(paths)
    return [p for p in paths if os.path.dirname(p) not in s]


# ================================================================== reading
class FindFiles(Tool):
    name = "find_files"
    observes = True
    quick = True
    tier = Tier.LOW
    category = "Files"
    title = "Find files"
    description = ("Search the user's personal folders for files by name and/or kind "
                   f"({', '.join(KINDS)} or an extension like '.psd'). Newest first.")
    examples = ["find the zip I just downloaded", "find my history essay", "show my recent pdfs"]
    parameters = {"type": "object", "properties": {
        "name": {"type": "string", "description": "Part of the name, or a pattern like '*report*'. Optional."},
        "kind": {"type": "string", "description": "Optional: zip, pdf, document, image, video, audio, ... or '.ext'"},
        "folder": {"type": "string", "description": "Optional folder, e.g. 'Downloads'. Default: all personal folders."},
        "limit": {"type": "integer", "description": "Max results (default 15)"}}, "required": []}

    def prepare(self, args, ctx):
        name = (self.arg_str(args, "name", required=False, max_len=100) or "").lower()
        kind = (self.arg_str(args, "kind", required=False, max_len=20) or "").lower()
        folder = self.arg_str(args, "folder", required=False)
        try:
            limit = max(1, min(int(args.get("limit") or 15), 50))
        except (TypeError, ValueError):
            limit = 15
        exts = KINDS.get(kind.rstrip("s")) or KINDS.get(kind) or ({kind if kind.startswith(".") else "." + kind} if kind else None)
        roots = [_resolve(ctx, folder, must_exist=True)] if folder else list(ctx.scope._real_roots.values())

        def run():
            hits, scanned = [], 0
            for root in roots:
                base_depth = root.rstrip(os.sep).count(os.sep)
                for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                    dirnames[:] = [d for d in dirnames if not d.startswith((".", "$"))
                                   and dirpath.count(os.sep) - base_depth < MAX_DEPTH]
                    for fn in filenames:
                        scanned += 1
                        if scanned > MAX_SCAN:
                            break
                        low = fn.lower()
                        if exts and os.path.splitext(low)[1] not in exts:
                            continue
                        if name and not (fnmatch.fnmatch(low, name) if any(c in name for c in "*?") else name in low):
                            continue
                        p = os.path.join(dirpath, fn)
                        try:
                            st = os.stat(p)
                        except OSError:
                            continue
                        hits.append((st.st_mtime, st.st_size, p))
            if not hits:
                return ToolResult("No matching files found.", ok=False)
            hits.sort(reverse=True)
            lines = [f"Found {len(hits)} file(s), newest first:"]
            for mtime, size, p in hits[:limit]:
                lines.append(f"- {p}  ({_size(size)}, {_when(mtime)})")
            return ToolResult("\n".join(lines))
        where = folder or "your folders"
        return ActionPlan(f"Search {where} for {name or kind or 'files'}", run, signature=f"find|{name}|{kind}|{folder}")


class ListFolder(Tool):
    name = "list_folder"
    observes = True
    tier = Tier.LOW
    category = "Files"
    title = "Look inside a folder"
    description = "List what's in a folder (newest first)."
    examples = ["what's in my downloads folder"]
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}

    def prepare(self, args, ctx):
        path = _resolve(ctx, self.arg_str(args, "path"), must_exist=True)
        if not os.path.isdir(path):
            raise ToolError("That's a file, not a folder.")

        def run():
            items = []
            with os.scandir(path) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    items.append((st.st_mtime, e.is_dir(follow_symlinks=False), e.name, st.st_size))
            items.sort(reverse=True)
            lines = [f"{path} has {len(items)} item(s):"]
            for mtime, is_dir, nm, size in items[:100]:
                lines.append(f"- {'[folder] ' if is_dir else ''}{nm}" + ("" if is_dir else f"  ({_size(size)})") + f"  {_when(mtime)}")
            if len(items) > 100:
                lines.append(f"... and {len(items) - 100} more")
            return ToolResult("\n".join(lines))
        return ActionPlan(f"Look in {ctx.scope.alias_for(path)}", run, signature=f"ls|{path}")


class OpenFile(Tool):
    name = "open_file"
    tier = Tier.LOW
    category = "Files"
    title = "Open a document, picture or song"
    description = "Open a document/picture/media file with its normal app. Programs and scripts are refused."
    examples = ["open my history essay", "open the pdf I just downloaded"]
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}

    def prepare(self, args, ctx):
        path = _resolve(ctx, self.arg_str(args, "path"), must_exist=True)
        if os.path.isdir(path):
            raise ToolError("That's a folder - use open_folder.")
        ext = os.path.splitext(path.lower())[1]
        if ext in EXECUTABLE_EXTS or not ext:
            raise ToolError(f"I don't open {ext or 'extension-less'} files, because that could run a program.", security=True)

        def run():
            if ctx.platform == "win32":
                with clean_launch():
                    os.startfile(path)  # type: ignore[attr-defined]
            return ToolResult(f"Opened {os.path.basename(path)}.")
        return ActionPlan(f"Open {os.path.basename(path)}", run, signature=f"openfile|{path}")


class OpenFolder(Tool):
    name = "open_folder"
    quick = True
    tier = Tier.LOW
    category = "Files"
    title = "Show a folder in File Explorer"
    description = "Open a folder in File Explorer so the user can see it."
    examples = ["open my downloads folder", "show me where you put it"]
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}

    def prepare(self, args, ctx):
        path = _resolve(ctx, self.arg_str(args, "path"), must_exist=True)
        target = path if os.path.isdir(path) else os.path.dirname(path)

        def run():
            if ctx.platform == "win32":
                windir = os.environ.get("SystemRoot", r"C:\Windows")
                with clean_launch():
                    subprocess.Popen([os.path.join(windir, "explorer.exe"), target], close_fds=True)
            return ToolResult(f"Opened {ctx.scope.alias_for(target)} in File Explorer.")
        return ActionPlan(f"Show {ctx.scope.alias_for(target)}", run, signature=f"openfolder|{target}")


# ================================================================== changing
class CreateFolder(Tool):
    name = "create_folder"
    tier = Tier.LOW
    category = "Files"
    title = "Make a new folder"
    description = "Create a new folder (and any missing parent folders)."
    examples = ["make a folder called Science Project in documents"]
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}

    def prepare(self, args, ctx):
        path = _resolve(ctx, self.arg_str(args, "path"))
        if os.path.exists(path):
            raise ToolError(f"'{ctx.scope.alias_for(path)}' already exists.")

        def run():
            missing, p = [], path
            while not os.path.exists(p):
                missing.append(p)
                p = os.path.dirname(p)
            os.makedirs(path)
            ctx.journal.record(f"created folder {ctx.scope.alias_for(path)}", created=[missing[-1]])
            return ToolResult(f"Created {path}.")
        return ActionPlan(f"Create folder {ctx.scope.alias_for(path)}", run, signature=f"mkdir|{path}",
                          changes_files=True)


class ExtractZip(Tool):
    name = "extract_zip"
    quick = True
    tier = Tier.LOW
    category = "Files"
    title = "Extract a ZIP file"
    description = ("Safely extract a .zip into a new folder next to it (default) or into a destination folder. "
                   "Checks for zip bombs and dangerous paths. Never runs anything inside.")
    examples = ["extract the zip I just downloaded", "unzip project.zip into documents/school"]
    parameters = {"type": "object", "properties": {
        "zip_path": {"type": "string"},
        "destination": {"type": "string", "description": "Optional folder to extract into"}}, "required": ["zip_path"]}

    def prepare(self, args, ctx):
        zpath = _resolve(ctx, self.arg_str(args, "zip_path"), must_exist=True)
        if not zpath.lower().endswith(".zip") or not os.path.isfile(zpath):
            raise ToolError("That isn't a .zip file.")
        try:
            rep = inspect_zip(zpath)
        except ScopeError as e:
            raise ToolError(str(e), security=True)
        dest_arg = self.arg_str(args, "destination", required=False)
        if dest_arg:
            dest = _resolve(ctx, dest_arg)
        else:
            dest = unique_path(os.path.splitext(zpath)[0])
        conflicts = [n for n in rep.names if os.path.isfile(os.path.join(dest, *n.split("/")))]
        plan = ActionPlan(f"Extract {os.path.basename(zpath)} ({rep.entries} items, {_size(rep.total_size)}) "
                          f"into {ctx.scope.alias_for(dest)}", lambda: None, signature=f"unzip|{zpath}|{dest}",
                          changes_files=True)
        if rep.executables:
            plan.tier = Tier.MEDIUM
            plan.warnings.append(f"This ZIP contains {len(rep.executables)} program/script file(s) "
                                 f"(e.g. {rep.executables[0]}). I'll extract them but never run them - only open "
                                 "them yourself if you trust where the ZIP came from.")
        if conflicts:
            plan.tier = Tier.HIGH
            plan.warnings.append(f"{len(conflicts)} file(s) already exist there and would be replaced "
                                 "(the old versions go to the Recycle Bin).")
            plan.details = [f"Replace: {c}" for c in conflicts[:15]]

        def run():
            existed = os.path.exists(dest)
            for c in conflicts:
                recycle(os.path.join(dest, *c.split("/")))
            created = extract_zip_safely(zpath, dest, rep, overwrite=False, cancel=ctx.cancel)
            ctx.journal.record(f"extracted {os.path.basename(zpath)}",
                               created=[dest] if not existed else _top_level(created))
            tops = sorted(rep.top_level)
            return ToolResult(f"Extracted {rep.entries} item(s) into {dest}. Top-level contents: "
                              + ", ".join(tops[:15]) + (" ..." if len(tops) > 15 else ""))
        plan.run = run
        return plan


def _transfer_plan(tool: Tool, args, ctx: Context, mode: str) -> ActionPlan:
    sources = [_resolve(ctx, p, must_exist=True, allow_root=False) for p in tool.arg_list(args, "paths")]
    dest = _resolve(ctx, tool.arg_str(args, "destination"))
    if os.path.isfile(dest):
        raise ToolError("The destination must be a folder.")
    pairs, overwrite, seen = [], [], set()
    for src in sources:
        nd, ns = os.path.normcase(dest), os.path.normcase(src)
        if nd == ns or nd.startswith(ns.rstrip(os.sep) + os.sep):
            raise ToolError(f"I can't put '{os.path.basename(src)}' inside itself.")
        target = os.path.join(dest, os.path.basename(src))
        if target in seen:
            raise ToolError(f"Two items are both called '{os.path.basename(src)}'.")
        seen.add(target)
        if os.path.normcase(target) == os.path.normcase(src):
            continue
        if os.path.exists(target):
            overwrite.append(target)
        pairs.append((src, target))
    if not pairs:
        raise ToolError("Nothing to do - those are already there.")
    verb = "Move" if mode == "move" else "Copy"
    plan = ActionPlan(f"{verb} {len(pairs)} item(s) to {ctx.scope.alias_for(dest)}", lambda: None,
                      details=[f"{os.path.basename(s)}" for s, _ in pairs[:15]] + (["..."] if len(pairs) > 15 else []),
                      signature=f"{mode}|{'|'.join(sorted(sources))}|{dest}", changes_files=True)
    if len(pairs) > BULK_CONFIRM:
        plan.tier = Tier.MEDIUM
    if overwrite:
        plan.tier = Tier.HIGH
        plan.warnings.append(f"{len(overwrite)} item(s) with the same name already exist in the destination and "
                             "would be REPLACED (the old ones go to the Recycle Bin).")
        ow = set(overwrite)
        plan.details = ([f"Replace: {os.path.basename(t)}" for t in overwrite[:15]]
                        + [os.path.basename(s) for s, t in pairs if t not in ow][:15])

    def run():
        made_dest = not os.path.exists(dest)
        os.makedirs(dest, exist_ok=True)
        done = []
        for src, target in pairs:
            if ctx.cancel.is_set():
                break
            if os.path.exists(target):
                recycle(target)
            if mode == "move":
                shutil.move(src, target)
            elif os.path.isdir(src):
                shutil.copytree(src, target, symlinks=True)
            else:
                shutil.copy2(src, target)
            done.append((src, target))
        if mode == "move":
            ctx.journal.record(f"moved {len(done)} item(s) to {ctx.scope.alias_for(dest)}", moves=done,
                               created=[dest] if made_dest else [])
        else:
            ctx.journal.record(f"copied {len(done)} item(s) to {ctx.scope.alias_for(dest)}",
                               created=([dest] if made_dest else [t for _, t in done]))
        msg = f"{'Moved' if mode == 'move' else 'Copied'} {len(done)} item(s) to {dest}."
        if len(done) < len(pairs):
            msg += f" Stopped early; {len(pairs) - len(done)} not done."
        return ToolResult(msg)
    plan.run = run
    return plan


PATHS_PARAMS = {"type": "object", "properties": {
    "paths": {"type": "array", "items": {"type": "string"}, "description": "Files/folders (full paths)"},
    "destination": {"type": "string", "description": "Destination folder (created if missing)"}},
    "required": ["paths", "destination"]}


class MoveFiles(Tool):
    name = "move_files"
    tier = Tier.LOW
    category = "Files"
    title = "Move files or folders"
    description = "Move files/folders into a destination folder. Replacing existing items needs a click (HIGH). Undoable."
    examples = ["move the extracted files to documents/school", "put my screenshots in pictures"]
    parameters = PATHS_PARAMS

    def prepare(self, args, ctx):
        return _transfer_plan(self, args, ctx, "move")


class CopyFiles(Tool):
    name = "copy_files"
    tier = Tier.LOW
    category = "Files"
    title = "Copy files or folders"
    description = "Copy files/folders into a destination folder. Replacing existing items needs a click (HIGH)."
    examples = ["copy my essay to the desktop"]
    parameters = PATHS_PARAMS

    def prepare(self, args, ctx):
        return _transfer_plan(self, args, ctx, "copy")


class RenameItem(Tool):
    name = "rename_item"
    tier = Tier.LOW
    category = "Files"
    title = "Rename a file or folder"
    description = "Rename a file or folder (same folder). Won't replace an existing name or turn a file into a program."
    examples = ["rename essay.docx to history essay final.docx"]
    parameters = {"type": "object", "properties": {"path": {"type": "string"}, "new_name": {"type": "string"}},
                  "required": ["path", "new_name"]}

    def prepare(self, args, ctx):
        path = _resolve(ctx, self.arg_str(args, "path"), must_exist=True, allow_root=False)
        new = self.arg_str(args, "new_name", max_len=200)
        if any(c in new for c in '\\/:*?"<>|') or new in (".", ".."):
            raise ToolError("The new name can't contain \\ / : * ? \" < > |")
        old_ext, new_ext = os.path.splitext(path.lower())[1], os.path.splitext(new.lower())[1]
        if os.path.isfile(path) and new_ext != old_ext and new_ext in EXECUTABLE_EXTS:
            raise ToolError(f"I won't rename a file to {new_ext} - that's a common way to disguise programs.", security=True)
        target = _resolve(ctx, os.path.join(os.path.dirname(path), new))
        if os.path.exists(target) and os.path.normcase(target) != os.path.normcase(path):
            raise ToolError(f"Something called '{new}' already exists there.")

        def run():
            os.rename(path, target)
            ctx.journal.record(f"renamed {os.path.basename(path)} to {new}", moves=[(path, target)])
            return ToolResult(f"Renamed to {new}.")
        return ActionPlan(f"Rename '{os.path.basename(path)}' to '{new}'", run, signature=f"rename|{path}|{new}",
                          changes_files=True)


class DeleteFiles(Tool):
    name = "delete_files"
    tier = Tier.HIGH
    category = "Files"
    title = "Delete files (to the Recycle Bin)"
    description = "Send files/folders to the Recycle Bin. Never permanent. Always needs the user to click Yes."
    examples = ["delete the old zip", "clean up the installer files in downloads"]
    parameters = {"type": "object", "properties": {"paths": {"type": "array", "items": {"type": "string"}}},
                  "required": ["paths"]}

    def prepare(self, args, ctx):
        paths = [_resolve(ctx, p, must_exist=True, allow_root=False) for p in self.arg_list(args, "paths", max_items=50)]

        def run():
            for p in paths:
                if ctx.cancel.is_set():
                    break
                recycle(p)
            return ToolResult(f"Sent {len(paths)} item(s) to the Recycle Bin. You can restore them from there.")
        return ActionPlan(f"Send {len(paths)} item(s) to the Recycle Bin", run,
                          details=[ctx.scope.alias_for(p) for p in paths[:15]],
                          signature=f"delete|{'|'.join(sorted(paths))}", changes_files=True)


class UndoLastChange(Tool):
    name = "undo_last_change"
    quick = True
    tier = Tier.MEDIUM
    category = "Files"
    title = "Undo the last file change"
    description = "Reverse the most recent move/rename/copy/extract/new-folder Nova made."
    examples = ["undo that", "undo the last change"]
    parameters = {"type": "object", "properties": {}, "required": []}

    def prepare(self, args, ctx):
        entry = ctx.journal.last()
        if not entry:
            raise ToolError("There's nothing for me to undo.")
        moves = [(a, b) for a, b in entry.get("moves", [])]
        created = entry.get("created", [])
        for a, b in moves:                      # re-check: the journal file could have been tampered with
            _resolve(ctx, a)
            _resolve(ctx, b)
        for c in created:
            _resolve(ctx, c, allow_root=False)

        def run():
            for src, dst in reversed(moves):
                if os.path.exists(dst) and not os.path.exists(src):
                    os.makedirs(os.path.dirname(src), exist_ok=True)
                    shutil.move(dst, src)
            for c in created:
                if os.path.exists(c):
                    recycle(c)
            ctx.journal.pop()
            return ToolResult(f"Undid: {entry['summary']}." + (" New items went to the Recycle Bin." if created else ""))
        return ActionPlan(f"Undo: {entry['summary']}", run, signature="undo", changes_files=True,
                          details=[f"Put back: {os.path.basename(a)}" for a, _ in moves[:10]]
                          + [f"Recycle: {ctx.scope.alias_for(c)}" for c in created[:10]])
