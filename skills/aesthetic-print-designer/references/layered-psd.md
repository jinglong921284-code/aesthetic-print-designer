# Layered PSD delivery

Use this for a requested editable PSD of an existing print. Continue from its exact source version. If editable originals exist, preserve their layers and document settings. For a flat source, plan layers around the requested edits and the artwork's visible motifs, backgrounds or colour roles. Preserve the scale, brush texture and seam placement. Describe the result as layers reconstructed from visible areas of a flat image. Hidden content behind motifs can only be reconstructed with a separate art edit.

## Choose and inspect layers

- Ask about layer structure only when it materially changes the deliverable, such as colour roles versus separately movable motifs. Otherwise use a small set of named layers grounded in the design.
- Derive masks from the artwork. Colour selection works for distinct palette regions; use spatial selection and local cleanup where motifs share colours. Inspect isolated layers on transparency for stray fragments, lost brush detail and unintended edge assignments. For a locked repeat, treat opposite edges together when building masks.
- To preserve every visible source pixel, assign each pixel to exactly one layer and copy its original RGB value. Use the helper below for this workflow. For overlapping artwork, transparent transitions or restored backgrounds that need independent editing, author those layers in an editor and verify the resulting composite against the original or agreed visual changes.
- Write the requested DPI/PPI and RGB mode. For a “200 DPI or higher” request with no physical size, 300 DPI at native pixels is a practical default. Report the implied file print size (`px / PPI × 2.54` cm for each side). Changing PPI metadata alone leaves image detail unchanged. If a physical size is specified, check available pixels against the required PPI before resampling. Preserve any embedded RGB profile and disclose an explicitly assigned profile.

## Exact export

Prepare one full-size binary grayscale PNG mask per named layer. White is visible and black is transparent. All masks must be nonempty, disjoint and together cover the full master. Export from a lossless 8-bit RGB PNG. Specify layers from top to bottom.

```sh
python3 scripts/run_print_tool.py layered-psd master.png print-300dpi.psd \
  --dpi 300 --layer "Motifs" motifs-mask.png --layer "Ground" ground-mask.png
```

Add `--require-edge-lock` when the source has exactly matching opposite edges and that lock must hold on every layer. The helper checks the mask assignments, writes actual RGB raster layers with transparency and names, and reads back the saved PSD and its separate pixel planes. Keep the edited master and delivered PSD as versioned files.

For an unchanged source that already passed repeat review, a pixel-identical composite retains that pass. If the composite changes or the source has no verified repeat status, check Offset and 3 × 3 using the repeat workflow in [print-systems.md](print-systems.md) before claiming a pass. Report any visible layer limitations separately from composite fidelity and keep screen editing, physical repeat size approval and production ink separations distinct.
