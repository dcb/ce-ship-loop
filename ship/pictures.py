"""Compare the owner's shortlisted pictures, with a small tolerance for raster noise."""

import ctypes
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import quote

from checkout import BROKEN, Refused, result
from record import state_dir


@lru_cache(maxsize=1)
def decoder():
    # shortcut: use the host's raster decoder when present, fail closed for other formats or machines.
    pixbuf = ctypes.CDLL("libgdk_pixbuf-2.0.so.0")
    objects = ctypes.CDLL("libgobject-2.0.so.0")
    integer, pointer, path = ctypes.c_int, ctypes.c_void_p, ctypes.c_char_p
    for lib, name, args, returns in [
        (pixbuf, "gdk_pixbuf_get_file_info", [path, ctypes.POINTER(integer), ctypes.POINTER(integer)], pointer),
        (pixbuf, "gdk_pixbuf_new_from_file", [path, pointer], pointer),
        (pixbuf, "gdk_pixbuf_get_pixels", [pointer], pointer),
        (pixbuf, "gdk_pixbuf_get_rowstride", [pointer], integer),
        (pixbuf, "gdk_pixbuf_get_n_channels", [pointer], integer),
        (objects, "g_object_unref", [pointer], None),
    ]:
        call = getattr(lib, name)
        call.argtypes, call.restype = args, returns
    return pixbuf, objects


@lru_cache(maxsize=10)
def raster(file):
    with file.open("rb") as stream:
        header = stream.read(12)
    if not (header.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")) or header[:4] == b"RIFF" and header[8:] == b"WEBP"):
        return None
    pixbuf, objects = decoder()
    path = bytes(file)
    width, height = ctypes.c_int(), ctypes.c_int()
    if not pixbuf.gdk_pixbuf_get_file_info(path, ctypes.byref(width), ctypes.byref(height)):
        return None
    if not 0 < width.value * height.value <= 8_000_000:
        return None
    image = pixbuf.gdk_pixbuf_new_from_file(path, None)
    if not image:
        return None
    try:
        channels = pixbuf.gdk_pixbuf_get_n_channels(image)
        stride = pixbuf.gdk_pixbuf_get_rowstride(image)
        start = pixbuf.gdk_pixbuf_get_pixels(image)
        rows = (ctypes.string_at(start + y * stride, width.value * channels) for y in range(height.value))
        return (width.value, height.value, channels), b"".join(rows)
    finally:
        objects.g_object_unref(image)


def alike(old, new):
    try:
        if old.read_bytes() == new.read_bytes():
            return True
        before, after = raster(old), raster(new)
        return bool(before and after and before[0] == after[0] and all(abs(a - b) <= 3 for a, b in zip(before[1], after[1])))
    except (OSError, AttributeError):
        return False


def picture_root(run, writer):
    if not writer or writer in (".", ".."):
        raise Refused("The picture selection needs its workflow writer.", code=BROKEN)
    return state_dir() / "workflow-files" / quote(run.id, safe="!~*'()") / quote(writer, safe="!~*'()")


def picture_files(root, folder, entries, required):
    directory = Path(folder)
    if directory.is_symlink() or directory.resolve().parent != root.resolve() or not directory.name.startswith("pictures-"):
        raise Refused("Use a picture folder belonging to this workflow.", code=BROKEN)
    selected = {}
    for entry in entries:
        name = entry["file"]
        path = directory / name
        if Path(name).name != name or path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".svg"):
            raise Refused("Select images by file name within the picture folder.")
        if name in selected or path.is_symlink() or not path.is_file():
            if required:
                raise Refused("Select distinct image files present in the picture folder.")
            continue
        selected[name] = path
    return selected


def changed(args, run):
    run.require_writer(args.unit, args.writer)
    given = json.loads(Path(args.pictures).read_text(encoding="utf-8"))
    show = given["show"]
    if not 1 <= len(show) <= 5:
        raise Refused("Select one to five pictures to show.")
    current = picture_files(picture_root(run, args.writer), given["folder"], show, True)
    last = next((e for e in reversed(run.of("owner_answer", unit=args.unit))
                 if e.get("pictures") and e["choice"] in ("Answer", "Approve")), None)
    previous, digests = {}, {}
    if last:
        stored = last["pictures"]
        digests = stored["digests"]
        try:
            previous = picture_files(picture_root(run, last["writer"]), stored["folder"], stored["show"], False)
        except Refused:
            pass  # The old selection cannot be read safely, so ask for the new pictures.
    removed = digests.keys() - current.keys()
    previous = {name: path for name, path in previous.items() if sha256(path.read_bytes()).hexdigest() == digests.get(name)}
    different, unchanged = [], []
    for entry in show:
        name = entry["file"]
        candidates = [name] if name in previous else previous.keys() - current.keys()
        prior = next((p for p in sorted(candidates) if alike(previous[p], current[name])), None)
        if prior is None:
            different.append(entry)
        else:
            del previous[prior]
            removed.discard(prior)
            unchanged.append(name)
    answer = {"choice": last["choice"], "reason": last.get("reason", "")} if last else None
    return result("Compared the selected pictures.", changed=different, unchanged=unchanged, removed=sorted(removed), prior=answer,
                  digests={name: sha256(path.read_bytes()).hexdigest() for name, path in current.items()})
