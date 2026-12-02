"""Synthetic disc images for the tests. The builders live in the package
(``rewii.core.synthdisc``) because ``rewii selftest`` uses them too."""

from rewii.core.synthdisc import DATA_REL, PART_OFF, imet_banner, make_ciso, make_gc_iso, make_wii_iso

__all__ = ["DATA_REL", "PART_OFF", "imet_banner", "make_ciso", "make_gc_iso", "make_wii_iso"]
