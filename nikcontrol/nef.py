"""Small readers for NEF files: is the file complete, what's in it, and its full-size preview picture."""
import struct

SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}


class BadFile(ValueError):
    pass


def inspect(path):
    """Checks that every picture the file lists is really in it. Returns width, height, bits and size of the raw picture."""
    with open(path, "rb") as f:
        b = f.read()
    if b[:4] not in (b"II*\0", b"MM\0*"):
        raise BadFile(f"{path} is not a NEF file")
    e = "<" if b[:2] == b"II" else ">"
    u = lambda f, at: struct.unpack_from(e + f, b, at)

    def ifd(at):
        d = {}
        for i in range(u("H", at)[0]):
            tag, kind, n = u("HHI", at + 2 + 12 * i)
            if kind in (3, 4):
                p = at + 2 + 12 * i + 8
                if SIZES[kind] * n > 4:
                    p = u("I", p)[0]
                d[tag] = u(f"{n}{'H' if kind == 3 else 'I'}", p)
        return d

    try:
        first = ifd(u("I", 4)[0])
        parts = [first] + [ifd(o) for o in first.get(0x14A, ())]
        raw = None
        for d in parts:
            for where, length in ((273, 279), (513, 514)):
                for o, n in zip(d.get(where, ()), d.get(length, ())):
                    if o + n > len(b):
                        raise BadFile(f"{path} is cut off")
            if d.get(262) == (32803,):
                raw = d
    except struct.error as x:
        raise BadFile(f"{path} is damaged or cut off") from x
    if raw is None:
        raise BadFile(f"{path} has no raw picture in it")
    return {"width": raw[256][0], "height": raw[257][0], "bits": raw[258][0], "bytes": len(b)}


def _jpeg_end(b, i):
    """Just past the JPEG that starts at i, or None."""
    i += 2
    while i + 4 <= len(b):
        if b[i] != 0xFF:
            return None
        m = b[i + 1]
        if m == 0xD9:
            return i + 2
        if m == 0x01 or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        i += 2 + int.from_bytes(b[i + 2:i + 4], "big")
        if m == 0xDA:
            while True:                                 # picture data runs until a marker that isn't FF00 or a restart
                i = b.find(b"\xff", i)
                if i < 0 or i + 1 >= len(b):
                    return None
                if b[i + 1] != 0 and not 0xD0 <= b[i + 1] <= 0xD7:
                    break
                i += 2
    return None


def preview(path):
    """The largest JPEG inside the NEF (full size), as bytes."""
    with open(path, "rb") as f:
        b = f.read()
    best, i = b"", b.find(b"\xff\xd8\xff")
    while i >= 0:
        end = _jpeg_end(b, i)
        if end and end - i > len(best):
            best = b[i:end]
        i = b.find(b"\xff\xd8\xff", end or i + 3)
    if not best:
        raise BadFile(f"{path} has no preview in it")
    return best
