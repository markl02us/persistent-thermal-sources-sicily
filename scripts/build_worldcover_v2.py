#!/usr/bin/env python3
"""Build the v2 Sicily land-cover lookup that phoenix_landcover.py reads.

2026-12-04. The box (phoenix-edge) carried only the 220-cell Palermo seed file as
worldcover_sicily_cells.json and no worldcover_sicily_cells_v2.json at all, so
phoenix_landcover.classify() returned land_class='unknown', wildfire_likely=0 for every
point outside Palermo. firms_wildfire_publish.py therefore mapped and alerted NOTHING after
the 2026-11-09 move to the box (7 strict multi-sensor clusters 11-20..11-24 dropped).

v2 contract (what phoenix_landcover.classify reads): key "LAT:LON" (2 dp, cell centre),
value = integer PERCENT of each class inside the 0.01 deg cell: tree, shrub, grass, crop,
built, bare, water. True fractions (not presence flags), grass and bare kept distinct.

Source: ESA WorldCover 2021 v200 (10 m) from Microsoft Planetary Computer, read once per tile
at 1/12 decimation (~0.001 deg, ~100 samples per cell, nearest resampling of class codes).
Writes atomically; refuses to write a file with fewer than MIN_CELLS cells.
"""
import json, sys, urllib.request
from pathlib import Path
from datetime import datetime, timezone

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.windows import from_bounds
import planetary_computer as pc

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else
           "/media/mark/AI_DGX/eumetsat_data/worldcover_sicily_cells_v2.json")
BBOX = (11.85, 35.45, 15.75, 38.85)  # W S E N: Sicily + Egadi, Pantelleria, Pelagie, Aeolian
STEP = 0.01
SUB = 10           # samples per cell edge (0.001 deg)
MIN_CELLS = 20000  # Sicily mainland alone is ~26k land cells at 0.01 deg

CODE = {10: "tree", 20: "shrub", 30: "grass", 40: "crop", 50: "built", 60: "bare",
        70: "bare", 80: "water", 90: "water", 95: "tree", 100: "grass"}
KEYS = ("tree", "shrub", "grass", "crop", "built", "bare", "water")


def tiles():
    body = {"collections": ["esa-worldcover"], "bbox": list(BBOX), "limit": 50}
    req = urllib.request.Request("https://planetarycomputer.microsoft.com/api/stac/v1/search",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "phoenix-worldcover-v2/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        feats = json.loads(r.read())["features"]
    v200 = [f for f in feats if "2021" in str(f["properties"].get("datetime", "")) + f["id"]
            or f["properties"].get("esa_worldcover:product_version") == "2.0.0"]
    return v200 or feats


def main():
    w, s, e, n = BBOX
    nlat = int(round((n - s) / STEP)) + 1
    nlon = int(round((e - w) / STEP)) + 1
    # counts[class_index, lat_i, lon_i]
    counts = np.zeros((len(KEYS), nlat, nlon), dtype=np.int32)
    ts = tiles()
    print(f"tiles: {[t['id'] for t in ts]}", flush=True)
    for t in ts:
        href = pc.sign(t["assets"]["map"]["href"])
        with rasterio.open(href) as src:
            tw, tsb, te, tn = src.bounds
            ow, os_, oe, on = max(w - STEP / 2, tw), max(s - STEP / 2, tsb), min(e + STEP / 2, te), min(n + STEP / 2, tn)
            if ow >= oe or os_ >= on:
                continue
            ny = int(round((on - os_) / (STEP / SUB)))
            nx = int(round((oe - ow) / (STEP / SUB)))
            win = from_bounds(ow, os_, oe, on, src.transform)
            arr = src.read(1, window=win, out_shape=(ny, nx), resampling=Resampling.nearest)
            # sample centres
            lats = on - (np.arange(ny) + 0.5) * (on - os_) / ny
            lons = ow + (np.arange(nx) + 0.5) * (oe - ow) / nx
            li = np.rint((lats - s) / STEP).astype(int)
            lo = np.rint((lons - w) / STEP).astype(int)
            LI, LO = np.meshgrid(li, lo, indexing="ij")
            ok = (LI >= 0) & (LI < nlat) & (LO >= 0) & (LO < nlon)
            for code, name in CODE.items():
                m = (arr == code) & ok
                if m.any():
                    np.add.at(counts[KEYS.index(name)], (LI[m], LO[m]), 1)
            print(f"  {t['id']}: {ny}x{nx} samples", flush=True)
    tot = counts.sum(axis=0)
    cells = {}
    for i, j in zip(*np.nonzero(tot)):
        pct = {k: int(round(100 * counts[c, i, j] / tot[i, j])) for c, k in enumerate(KEYS)}
        pct = {k: v for k, v in pct.items() if v}
        cells[f"{s + i * STEP:.2f}:{w + j * STEP:.2f}"] = pct
    # keep only cells that are not 100 % open water far offshore? No: water cells are evidence
    # (reject_water) and cost nothing. Pure-sea cells with no WorldCover data are simply absent.
    print(f"cells: {len(cells)}", flush=True)
    if len(cells) < MIN_CELLS:
        raise SystemExit(f"REFUSING to write: only {len(cells)} cells (< {MIN_CELLS})")
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(cells, separators=(",", ":")))
    tmp.replace(OUT)
    meta = {"built_at": datetime.now(timezone.utc).isoformat(), "cells": len(cells),
            "source": "ESA WorldCover 2021 v200 via MPC", "bbox": BBOX, "step": STEP,
            "samples_per_cell_edge": SUB, "tiles": [t["id"] for t in ts]}
    OUT.with_suffix(".meta.json").write_text(json.dumps(meta, indent=1))
    print(f"wrote {OUT}", flush=True)


if __name__ == "__main__":
    main()
