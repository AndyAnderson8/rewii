"""The loader's USB driver patched for d2x cIOS (see forwarder.fix_usb_reads)."""

import struct

import pytest

from rewii.core import forwarder as F

CNTLZW = 0x7C000034  # cntlzw rA,rS with rA = rS = 0
SRWI_R3_5 = (21 << 26) | (3 << 21) | (3 << 16) | (27 << 11) | (5 << 6) | (31 << 1)


def _rw_functions(dol: bytes) -> list[int]:
    i = dol.find(struct.pack(">II", F._WUSB, 0x203))
    assert i >= 0 and i % 4 == 0
    _st, _ins, read, write = struct.unpack_from(">4I", dol, i + 8)
    return [F._dol_file_offset(dol, read), F._dol_file_offset(dol, write)]


@pytest.mark.parametrize("name", ["ConfUsbLoaderFat.dol", "ConfUsbLoader.dol"])
def test_reads_count_as_done_when_the_cios_returns_zero(name):
    dol = F.asset(name)
    funcs = _rw_functions(dol)
    assert all(F._ret_gt_zero(dol, at) for at in funcs)  # "ret > 0" before
    fixed = bytearray(dol)
    F.fix_usb_reads(fixed)
    assert len(fixed) == len(dol)
    for at in funcs:
        assert F._ret_gt_zero(fixed, at) is None
        words = [struct.unpack_from(">I", fixed, at + 4 * k)[0] for k in range(40)]
        c = next(k for k, w in enumerate(words) if w & 0xFC1FFFFF == CNTLZW | (3 << 16))
        assert SRWI_R3_5 in words[c + 1 : c + 3]  # "ret == 0"
    changed = sum(a != b for a, b in zip(dol, fixed))
    assert 0 < changed <= 2 * 12


def test_unknown_loader_refused():
    with pytest.raises(F.ForwarderError):
        F.fix_usb_reads(bytearray(b"\0" * 0x1000))


def test_every_channel_loader_is_fixed():
    dol = F.build_loader_dol("RSBE01", style="original")
    assert all(F._ret_gt_zero(dol, at) is None for at in _rw_functions(dol))
