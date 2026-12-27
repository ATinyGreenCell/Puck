"""A whole Android app, of 1 KB, as the server looks at one (watchapp.read): a zip with a manifest in Android's binary XML
and some code in it, and a block with the signer's certificate before the zip's directory. The signature itself isn't one:
that is Android's to check, on the watch."""

import io
import struct
import zipfile

V2, V3 = 0x7109871A, 0xF05368C0
KEY, OTHER = b"the certificate of whoever signs Puck", b"somebody else's certificate"
_IDS = {"versionCode": 0x0101021B, "versionName": 0x0101021C, "targetSdkVersion": 0x01010270, "minSdkVersion": 0x0101020C,
        "name": 0x01010003, "value": 0x01010024}


def manifest(package="net.puck.watch", version="1.13.0", code=40, target=37, utf8=False, names=True, looks=()) -> bytes:
    """utf8: how the strings are kept (Android's tools do either). names: False as in an app that was made small, where the
    system's attributes are known by their numbers only. looks: where it looks for Puck, at home and from away."""
    system = list(_IDS)
    places = dict(zip(("net.puck.watch.HOME", "net.puck.watch.AWAY"), looks, strict=False))
    strings = [*(system if names else [""] * len(system)), "manifest", "package", "uses-sdk", "application", package, version, "meta-data",
               "com.google.android.wearable.standalone", *places, *places.values()]
    at = {s: n for n, s in enumerate(strings)} | {s: n for n, s in enumerate(system)}

    def attribute(name, value):
        raw, how, data = (at[value], 3, at[value]) if isinstance(value, str) else (-1, 0x10, value)
        return struct.pack("<IIiHBBI", 0xFFFFFFFF, at[name], raw, 8, 0, how, data)

    def element(called, /, **has):
        body = b"".join(attribute(k, v) for k, v in has.items())
        return struct.pack("<HHIIIIIHHHHHH", 0x0102, 16, 36 + len(body), 1, 0xFFFFFFFF, 0xFFFFFFFF, at[called], 20, 20, len(has), 0, 0, 0) + body

    def end(name):
        return struct.pack("<HHIIIII", 0x0103, 16, 24, 1, 0xFFFFFFFF, 0xFFFFFFFF, at[name])
    if utf8:
        kept = [bytes([len(s), len(s.encode())]) + s.encode() + b"\0" for s in strings]
    else:
        kept = [struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\0\0" for s in strings]
    offsets, pool = [], b""
    for s in kept:
        offsets.append(len(pool))
        pool += s
    pool += b"\0" * (-len(pool) % 4)
    begin = 28 + 4 * len(strings)
    pieces = [struct.pack("<HHIIIIII", 0x0001, 28, begin + len(pool), len(strings), 0, 0x100 if utf8 else 0, begin, 0)
              + struct.pack(f"<{len(offsets)}I", *offsets) + pool,
              struct.pack(f"<HHI{len(_IDS)}I", 0x0180, 8, 8 + 4 * len(_IDS), *_IDS.values()),
              element("manifest", versionCode=code, versionName=version, package=package),
              element("uses-sdk", minSdkVersion=33, targetSdkVersion=target), end("uses-sdk"),
              element("application"), element("meta-data", name="com.google.android.wearable.standalone", value=0xFFFFFFFF), end("meta-data"),
              *(x for name, value in places.items() for x in (element("meta-data", name=name, value=value), end("meta-data"))),
              end("application"), end("manifest")]
    body = b"".join(pieces)
    return struct.pack("<HHI", 0x0003, 8, 8 + len(body)) + body


def _long(piece: bytes) -> bytes:
    return struct.pack("<I", len(piece)) + piece


def signed(data: bytes, certificates=(KEY,), scheme=V2) -> bytes:
    """The zip with a signing block in front of its directory. Several certificates: several signers."""
    signers = b"".join(_long(_long(_long(b"digests") + _long(_long(c)) + _long(b"")) + _long(b"signatures") + _long(b"public key"))
                       for c in certificates)
    pairs = b"".join(struct.pack("<QI", 4 + len(v), k) + v for k, v in ((0x42726577, b"\0" * 20), (scheme, _long(signers))))
    size = struct.pack("<Q", len(pairs) + 24)
    block = size + pairs + size + b"APK Sig Block 42"
    end = data.rfind(b"PK\x05\x06")
    directory = struct.unpack_from("<I", data, end + 16)[0]
    return data[:directory] + block + data[directory:end + 16] + struct.pack("<I", directory + len(block)) + data[end + 20:]


def unsigned(code_in_it=b"dex\n039\0" + b"code" * 200, **what) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as apk:
        apk.writestr("AndroidManifest.xml", manifest(**what), zipfile.ZIP_DEFLATED)
        if code_in_it:
            apk.writestr("classes.dex", code_in_it)
    return out.getvalue()


def make(certificates=(KEY,), scheme=V2, **what) -> bytes:
    return signed(unsigned(**what), certificates, scheme)
