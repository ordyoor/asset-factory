# Free 3D Asset Factory — Prototype 01

A fully free, cloud-based 3D asset pipeline. Blender is downloaded as an official
portable build, driven by a Python script in background mode on a GitHub-hosted CPU
runner, exported to GLB, structurally validated, uploaded as a workflow artifact and
viewable in any WebGL2 browser — including mobile Safari.

Nothing here uses a GPU runner, a paid API, a paid model, Meshy or Layer.

```
blender/create_character.py   procedural body + 17-bone rig + animation -> GLB
tools/validate_glb.py         binary glTF container + content validation
.github/workflows/asset-factory.yml   download, verify, build, validate, upload
index.html, main.js            three.js r187 viewer (WebGL2, touch controls)
vendor/                        vendored three.js (no CDN, no build step)
assets/                        build output (GLB, sidecar metadata, validation report)
```

## Dependencies

| Component | Version | Why |
|---|---|---|
| Blender | **4.5.18 LTS**, `linux-x64` portable tarball | Free, GPL, runs headless |
| Python (inside Blender) | bundled with Blender | `create_character.py` |
| Python (runner) | 3.x preinstalled on `ubuntu-latest` | `tools/validate_glb.py` (stdlib only) |
| three.js | **0.187.0**, vendored in `vendor/` | Viewer; MIT |
| GitHub Actions | `ubuntu-latest`, 2-core CPU | Free on public repositories |
| GPU | **not used anywhere** | Blender runs in `--background` |

Pinned action versions: `actions/checkout@v7`, `actions/cache@v6`,
`actions/upload-artifact@v7`, `actions/download-artifact@v8`,
`actions/configure-pages@v6`, `actions/upload-pages-artifact@v5`,
`actions/deploy-pages@v5`.

Blender archive checksum is pinned in the workflow (`BLENDER_SHA256_LINUX_X64`),
taken from <https://download.blender.org/release/Blender4.5/blender-4.5.18.sha256>:

```
1109ac2261edee8d1074283ddefc6f150a7590e1d6c73ac00144ce64cc81ffad
```

## How to run the workflow

1. Push this repository to GitHub (public is cheapest — Actions is free there).
2. **Actions** → **asset-factory** → **Run workflow**.
   - `blender_version` defaults to `4.5.18`.
   - `publish_preview` defaults to `false`.
3. The `build` job runs in about 2–4 minutes: download (~378 MB, cached after the
   first run), checksum verify, extract, `blender --background`, validate, upload.

It also runs automatically on push to `main` when `blender/**`, `tools/**`,
`index.html`, `main.js` or `vendor/**` change.

## How to get the GLB

**Actions → the run → Artifacts → `character-glb`** — contains
`character.glb`, `character.meta.json` and `validation.json`. Artifacts are kept for
30 days. `character.meta.json` records vertex/triangle counts, bone names, clip
length and the GLB's own SHA-256.

To commit the model into the repository instead, copy the artifact over
`assets/character.glb` and commit it.

## What has been verified

The `asset-factory` workflow has been run on a free GitHub-hosted `ubuntu-latest`
runner (run 50198043408) and passed:

```
Blender 4.5.18 LTS, Khronos glTF Blender I/O v4.5.51
[validate] OK character.glb (113700 bytes)
  geometry : 1296 verts, 2444 tris, 5 primitives
  skin     : 1 skin(s), 17 joints
  animation: 1 clip(s) ['IdleWave'], 2.0s, 51 channels
  materials: 5 ['Skin', 'Shirt', 'Pants', 'Boots', 'Eyes']
```

The archive's sha256 matched the pinned value, the Blender binary ran headless,
the validator and `node --check` passed, and both artifacts uploaded. The Blender
archive is now in the Actions cache (keyed on its sha256), so later runs skip the
378 MB download.

**Not verified from here:** the viewer in a real browser (no browser on the build
machine) and the `deploy-pages.yml` workflow, which needs GitHub Pages enabled
once in repository settings.

## How to open the result on an iPhone

Three options:

1. **FreeMilk Run (no computer, no extra setup).** The repository root is the site
   root: `index.html`, `main.js`, `vendor/` sit at the top level, which is where the
   publisher looks for the entry point. Tap **Run** in the chat once a build has put
   `assets/character.glb` in place (commit the artifact there, see above). The viewer
   loads `./assets/character.glb` from the same origin, so nothing external is
   fetched.
2. **GitHub Pages.** Run the workflow with `publish_preview: true`. In the repository
   go to **Settings → Pages** and set the source to **GitHub Actions** once. The run's
   `preview` job publishes `https://<user>.github.io/<repo>/`, which opens directly
   in Safari on the iPhone.
3. **Locally, after committing the GLB.** Serve the repository root:
   ```bash
   python3 -m http.server 8000      # from the repository root
   # then open http://<your-machine>:8000/
   ```
   `?model=<path>` overrides the model path.

In every case single-finger drag orbits, pinch zooms, and the buttons pause the
animation and show the skeleton.

WebGL2 requires iOS 15 or newer. The viewer explicitly requests a WebGL2 context and
reports a clear error if Safari refuses it.

## Quality checks

`tools/validate_glb.py` parses the GLB container by hand and asserts:

- GLB exists, is ≥ 2 KB, magic `glTF`, version 2, declared length matches the file
- exactly one JSON chunk first, then a BIN chunk, no trailing bytes
- meshes/`POSITION` accessors are non-empty, bounded and non-degenerate
- every primitive is indexed `TRIANGLES` with a material assigned
- `skins` exist with joints, `inverseBindMatrices`, and `JOINTS_0`/`WEIGHTS_0`
- at least one animation with rotation channels and a non-trivial duration
- `pbrMetallicRoughness` materials are present

The workflow additionally asserts the GLB's `glTF` magic and size, and runs
`node --check` on `main.js` so a syntax error in the viewer fails the build
instead of silently producing a blank page. The Three.js load check happens at
run time in the browser; the viewer reports the loaded vertex, joint and clip
counts on screen and in `window.__ASSET_FACTORY_READY__`.

## What the character actually is

- **Body**: bmesh primitives — capped cones for limbs and torso segments, UV spheres
  for head, shoulders, hands and eyes, a box for each boot. One mesh, five material
  slots (Skin, Shirt, Pants, Boots, Eyes), smooth shading except the boots.
- **Rig**: 17 bones — `root`, `hips`, `spine`, `neck`, `head`, and
  `upper_arm/forearm/hand` + `thigh/shin/foot` per side.
- **Skinning**: per-part candidate bones, weights from normalised inverse
  point-to-segment distance, top 3 influences pruned below 5%. Deterministic; no
  automatic bone-heat weighting (which needs a GPU-free but much slower solve).
- **Animation**: one 2-second looping action, `IdleWave` — the right arm raised and
  waving, left arm relaxed, torso sway, head turn, and a small vertical bob.

## Known limitations

- **No GPU, so no rendering in CI.** The workflow proves the GLB is structurally
  valid; it cannot prove it *looks* right. Visual confirmation needs the viewer.
- **`ubuntu-latest` (linux-x64) only.** The checksum table has one entry. macOS and
  Windows runners are supported by the same mechanism but need their own hash and
  archive name, and Windows would need the extracted `blender.exe` path.
- **Blender is ~378 MB per cold run.** `actions/cache@v6` keeps it after the first
  run; the cache is evicted after 7 days of no use.
- **Action major versions move.** `checkout@v7`, `upload-artifact@v7` etc. were
  current at the time of writing; a future deprecation makes the workflow fail fast
  rather than silently, and the fix is a version bump.
- **Cylindrical limbs, not a sculpted body.** This is a rig/skinning pipeline
  prototype, not a final character. The weights are analytic, so joints bend
  acceptably but there is no correct deformation at the armpit or hip.
- **iOS cannot run Blender.** That is precisely why the build lives in CI; the
  phone only ever downloads the finished GLB.
- **The Pages job needs a one-time manual enable** in Settings → Pages.
- `assets/character.glb` is **not** committed: every build leaves it in the
  `character-glb` artifact. Copy it over `assets/character.glb` if you want it in
  the repository (which the Pages deploy does for you).
