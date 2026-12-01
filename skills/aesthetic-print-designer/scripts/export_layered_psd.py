#!/usr/bin/env python3
"""Export exact visible-pixel layers from a flat RGB master and named masks."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from struct import pack
from typing import BinaryIO

import numpy as np
from PIL import Image


@dataclass
class Layer:
    name: str
    bounds: tuple[int, int, int, int]  # top, left, bottom, right
    mask: np.ndarray  # cropped binary mask

    @property
    def channel_length(self) -> int:
        # Keep raw layer channels word-aligned for readers that skip odd padding.
        return 2 + self.mask.size + self.mask.size % 2

    @property
    def region(self) -> tuple[slice, slice]:
        top, left, bottom, right = self.bounds
        return slice(top, bottom), slice(left, right)


def load_master(path: Path) -> tuple[np.ndarray, bytes | None]:
    with Image.open(path) as source:
        if source.format != "PNG" or source.mode != "RGB" or source.n_frames != 1:
            raise ValueError("The master must be a single-frame 8-bit RGB PNG.")
        with path.open("rb") as file:
            header = file.read(26)
        if header[24:26] != b"\x08\x02" or "transparency" in source.info:
            raise ValueError("The master must be an opaque 8-bit RGB PNG.")
        if max(source.size) > 30000:
            raise ValueError("PSD supports up to 30,000 pixels per side.")
        return np.array(source), source.info.get("icc_profile")


def edge_locked(pixels: np.ndarray) -> bool:
    return np.array_equal(pixels[0], pixels[-1]) and np.array_equal(pixels[:, 0], pixels[:, -1])


def load_layers(
    entries: list[list[str]], size: tuple[int, int], require_edge_lock: bool
) -> list[Layer]:
    width, height = size
    occupied = np.zeros((height, width), dtype=bool)
    names: set[str] = set()
    layers: list[Layer] = []
    for name, filename in entries:
        name = name.strip()
        if not name or not name.isprintable() or len(name.encode("utf-16-be")) > 510 or name in names:
            raise ValueError("Layer names must be nonempty, unique and at most 255 UTF-16 units.")
        names.add(name)
        with Image.open(filename) as source:
            if source.format != "PNG" or source.mode not in ("1", "L") or source.size != size or source.n_frames != 1:
                raise ValueError(f"{name}: use a single grayscale PNG mask the same size as the master.")
            mask_values = np.asarray(source.convert("L"))
        visible = mask_values == 255
        if np.any((mask_values != 0) & ~visible):
            raise ValueError(f"{name}: the mask must contain only 0 and 255.")
        if not np.any(visible):
            raise ValueError(f"{name}: the mask has no visible pixels.")
        if np.any(occupied & visible):
            raise ValueError(f"{name}: the mask overlaps an earlier layer.")
        if require_edge_lock and not edge_locked(visible):
            raise ValueError(f"{name}: the mask's opposite edges are different.")
        occupied |= visible
        left, top, right, bottom = Image.fromarray(mask_values).getbbox()
        layers.append(Layer(name, (top, left, bottom, right), visible[top:bottom, left:right].copy()))
    if not np.all(occupied):
        raise ValueError("The masks leave pixels uncovered. Cover the whole master.")
    return layers


def length_block(data: bytes) -> bytes:
    return pack(">I", len(data)) + data


def even(data: bytes) -> bytes:
    return data + (b"\0" if len(data) % 2 else b"")


def image_resource(identifier: int, data: bytes) -> bytes:
    # Empty Pascal name with even padding. The payload count excludes its padding.
    return pack(">4sH2xI", b"8BIM", identifier, len(data)) + even(data)


def layer_record(layer: Layer, index: int) -> bytes:
    fallback = layer.name.encode("ascii") if layer.name.isascii() else f"Layer {index}".encode()
    pascal = bytes((len(fallback),)) + fallback
    pascal += b"\0" * (-len(pascal) % 4)
    utf16 = layer.name.encode("utf-16-be")
    unicode_name = pack(">I", len(utf16) // 2) + utf16
    extra = b"\0" * 8 + pascal + b"8BIMluni" + length_block(unicode_name)
    channels = b"".join(pack(">hI", channel, layer.channel_length) for channel in (0, 1, 2, -1))
    return (
        pack(">iiiiH", *layer.bounds, 4)
        + channels
        + pack(">8sBBBB", b"8BIMnorm", 255, 0, 0, 0)
        + length_block(extra)
    )


def read_plane(file: BinaryIO, shape: tuple[int, int]) -> np.ndarray:
    sample_count = shape[0] * shape[1]
    length = 2 + sample_count + sample_count % 2
    data = file.read(length)
    if len(data) != length or data[:2] != b"\0\0":
        raise ValueError("PSD layer readback failed: invalid raw channel.")
    return np.frombuffer(data, dtype=np.uint8, count=sample_count, offset=2).reshape(shape)


def verify_saved(
    output: Path, pixels: np.ndarray, layers: list[Layer], prefix: bytes, profile: bytes | None
) -> None:
    with Image.open(output) as merged:
        if merged.format != "PSD" or merged.mode != "RGB" or not np.array_equal(np.asarray(merged), pixels):
            raise ValueError("PSD composite readback does not match the master.")
        if merged.info.get("icc_profile") != profile:
            raise ValueError("PSD colour profile readback differs from the export profile.")
    with output.open("rb") as file:
        # This includes the document resolution, layer bounds and Unicode names.
        if file.read(len(prefix)) != prefix:
            raise ValueError("PSD metadata readback differs from the export settings.")
        for layer in layers:
            shape = layer.mask.shape
            original = pixels[layer.region]
            for channel in range(3):
                actual = read_plane(file, shape)
                if not np.array_equal(actual[layer.mask], original[:, :, channel][layer.mask]):
                    raise ValueError(f"{layer.name}: PSD RGB layer readback differs from the master.")
            if not np.array_equal(read_plane(file, shape), layer.mask.astype(np.uint8) * 255):
                raise ValueError(f"{layer.name}: PSD transparency readback differs from the mask.")


def write_psd(
    output: Path, pixels: np.ndarray, layers: list[Layer], dpi: int, profile: bytes | None
) -> None:
    height, width = pixels.shape[:2]
    header = pack(">4sH6xHIIHH", b"8BPS", 1, 3, height, width, 8, 3)
    resolution = pack(">IHHIHH", dpi << 16, 1, 1, dpi << 16, 1, 1)
    resources = image_resource(1005, resolution)
    if profile:
        resources += image_resource(1039, profile)
    records = pack(">h", len(layers)) + b"".join(
        layer_record(layer, index) for index, layer in enumerate(layers, start=1)
    )
    layer_length = len(records) + sum(4 * layer.channel_length for layer in layers)
    padded_length = layer_length + layer_length % 2
    if len(header) + len(resources) + padded_length + pixels.size + 22 >= 2**31:
        raise ValueError("Export would exceed the PSD size limit. Use a PSB-capable editor.")
    prefix = header + pack(">I", 0) + length_block(resources)
    prefix += pack(">II", padded_length + 8, padded_length) + records
    output.parent.mkdir(parents=True, exist_ok=True)
    file = output.open("xb")
    try:
        with file:
            file.write(prefix)
            for layer in layers:
                original = pixels[layer.region]
                for channel in range(3):
                    plane = np.where(layer.mask, original[:, :, channel], 0)
                    file.write(b"\0\0" + even(plane.tobytes()))
                file.write(b"\0\0" + even((layer.mask.astype(np.uint8) * 255).tobytes()))
            file.write(b"\0" * (layer_length % 2))
            file.write(b"\0" * 4)  # no global layer mask
            file.write(b"\0\0")  # raw merged RGB planes
            for channel in range(3):
                file.write(pixels[:, :, channel].tobytes())
        verify_saved(output, pixels, layers, prefix, profile)
    except BaseException:
        output.unlink(missing_ok=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("master", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--layer", nargs=2, action="append", required=True, metavar=("NAME", "MASK"))
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--icc-profile", type=Path, help="Assign an RGB ICC profile to an untagged master.")
    parser.add_argument("--require-edge-lock", action="store_true")
    args = parser.parse_args()
    try:
        if not 2 <= len(args.layer) <= 32767:
            raise ValueError("Provide at least two nonempty layers.")
        if not 1 <= args.dpi <= 65535 or args.output.suffix.lower() != ".psd":
            raise ValueError("Use a .psd output and an integer DPI between 1 and 65,535.")
        pixels, profile = load_master(args.master)
        profile_status = "embedded_source" if profile else "untagged"
        if args.icc_profile:
            assigned = args.icc_profile.read_bytes()
            if profile is not None and assigned != profile:
                raise ValueError("The master already has a different embedded profile.")
            if profile is None:
                profile = assigned
                profile_status = "assigned"
        if profile is not None and (profile[16:20] != b"RGB " or profile[36:40] != b"acsp"):
            raise ValueError("The supplied profile is not an RGB ICC profile.")
        locked = edge_locked(pixels)
        if args.require_edge_lock and not locked:
            raise ValueError("The master does not have exactly locked opposite edges.")
        height, width = pixels.shape[:2]
        layers = load_layers(args.layer, (width, height), args.require_edge_lock)
        write_psd(args.output, pixels, layers, args.dpi, profile)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps({
        "output": str(args.output),
        "layers_top_to_bottom": [layer.name for layer in layers],
        "colour_mode": "RGB/8",
        "dpi": args.dpi,
        "dimensions_px": [width, height],
        "file_scale_cm": [round(side * 2.54 / args.dpi, 4) for side in (width, height)],
        "icc_profile": profile_status,
        "composite_pixel_exact": True,
        "source_edge_lock": locked,
        "layer_edge_lock_checked": args.require_edge_lock,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
