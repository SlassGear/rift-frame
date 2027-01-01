# SG-01 Rift Frame Desktop Manual

> 🌐 **English** | [简体中文](../desktop.md)

On Windows x64, download the NSIS installer `Rift-Frame-*-win-x64.exe`. On Linux x64, download `Rift-Frame-*-linux-x64.AppImage`, make it executable, and launch it; on environments without FUSE, extract the `.tar.gz` archive to your own folder and run `rift-frame-desktop`. See the next section if you are upgrading from H3 Character Studio. Each installer bundles the desktop UI and a local CPU processing environment—opening a case library example requires no account, separate Python installation, or model download.

## Upgrading from H3 Character Studio

Rift Frame adopted its new name in `0.9.0`; version `0.8.0` and earlier were released as **H3 Character Studio**.

- **User data**: On first launch, if no `Rift Frame` folder exists in the OS data directory (`%APPDATA%` on Windows, `~/.config` on Linux), Rift Frame renames the existing `H3 Character Studio` folder in place. Preferences, model directory configuration (~50 GB of weights), and tela are preserved without re-downloading. Only a rename is performed (no copy or deletion); paths pointing inside the old folder in recent projects, manually selected runtimes, and ComfyUI records are rewritten automatically. A migration record is saved to `user-data-move.log` inside the new folder.
- **GPU runtime packs**: A runtime installed by `0.14.1` stays in use. For an older one, download the current runtime under **Settings → H3 Generation** or import an offline bundle. Runtime packs and download caches that older versions left under `workshop/runtimes/` and `workshop/downloads/` are no longer used (except a complete set of runtime parts downloaded by `0.14.1`, which the install uses) and can be deleted by hand (`%APPDATA%\Rift Frame\workshop\` on Windows, `~/.config/Rift Frame/workshop/` on Linux). The one still in use is listed under **Space**; keep it.
- **If the old app is still running**: Close H3 Character Studio before launching Rift Frame. A ComfyUI process started by the old version can occasionally linger after exit and block migration; if detected, Rift Frame explains why and exits without touching either folder. End that Python process (or reboot) and relaunch, or move the folder manually if renaming keeps failing.
- **If both folders exist**: Rift Frame uses `Rift Frame` and leaves the old folder untouched. Before deleting the old folder, verify that `workshop/runtimes`, `workshop/engines`, and `workshop/tools` in the new folder are not symlinks/junctions pointing into the old one; if they are, move the real directories over first.
- **Windows installer**: Because the application ID changed with the rename, the Rift Frame installer installs alongside H3 Character Studio without removing it. Once you confirm Rift Frame opens cleanly, uninstall H3 Character Studio via **Settings → Apps** (uninstalling does not delete your data folder) and replace any pinned taskbar shortcut.
- **Linux**: The tarball binary is now `rift-frame-desktop` and the desktop entry is `io.github.slassgear.rift-frame.desktop`. Update any custom launchers and delete old AppImage files.
- **Offline bundles**: `rift-frame-offline-*` bundles made since `0.9.0` can still be imported. Files that match this version are used and the rest is downloaded.
- **ComfyUI nodes**: Bundled custom nodes are renamed to `RiftFrameReference`, `RiftFrameRawFrames`, and `RiftFrameMotion…` under the **Rift Frame** category. Custom workflows saved with legacy `H3Character…` / `H3Motion…` nodes must swap in the new nodes. Starting in `0.12.0`, `RiftFrameMotionTimeline` reads sampled frames (`timeline` and `timeline_sha256`). **Retry with original settings** regenerates workflows using the new nodes automatically.
- **Unfinished jobs from before upgrade**: Any H3 job submitted to ComfyUI whose outcome was still pending or unknown appears as **Outcome Unknown** after upgrading. Click **Void**, then **Retry with original settings**; queued jobs that were never submitted are unaffected.
- **CLI & environment variables**: The CLI binary is `rift-frame` and the Python package is `rift-frame` (`rift_frame`). Environment variables use the `RIFT_FRAME_` prefix (`RIFT_FRAME_PYTHON`, `RIFT_FRAME_DEV_RUNTIME`, `RIFT_FRAME_TELA_ENGINE`); legacy `H3_STUDIO_…` variables are ignored. For environments prepared via `rift-frame prepare-runtime`, install the new wheel into its `venv` and re-run `rift-frame prepare-runtime --runtime <dir>` to write `data/custom_nodes/RiftFrame`.

## Interface Settings

Under **Settings → General**, switch themes (System, Light, Dark, and the optional **SlassGear** industrial dark theme), language (`English` / `简体中文`), and preview background, or check for updates to Null Matte and Beat Cel. Click the `[SG-01]` badge in the top bar to open the **About** unit nameplate card. Preview background defaults to checkerboard, with gray, black, and white options available in animation previews, the reference viewer, import inspection, and palette post-processing—changing it anywhere updates all transparent previews immediately and persists across restarts without resetting canvas state or unsaved edits. Runtime environments and model weights live under the **H3 Generation** tab.

### Updating Inside the App

On launch, Studio reads `https://slassgear.com/downloads/rift-frame/release.json` (the address in `desktop/update.json`) and reuses the answer for 6 hours. No user, device, or project data is sent. A new version is only announced; nothing is downloaded or installed until you click.

- **Windows installer and Linux AppImage**: the download is checked against the SHA-512 in the release record and installed when you click restart. Unsaved edits are asked about first, and cancelling means no installation; running tasks and downloads are waited for, and you can cancel the wait. Projects, model weights, and files you keep in the program folder stay.
- **Linux tarball and source checkouts** cannot replace themselves and only offer **Open the download page**.

Turn the startup check off, or check by hand, in **Settings → General → Updates**. Versions up to `0.15.1` cannot update themselves: use the SlassGear launcher, or install a newer version from the download page once.

Tests point `RIFT_FRAME_UPDATE_CONFIG` at another `update.json`. An installed app takes no addresses from it and only turns updating off, so testing an installer neither goes online nor installs another version.

### Update Notifications

With an empty `records` list in `desktop/update.json`, updating inside the app is off and Studio only tells you about new versions. On launch, it sends a single `GET` request (8-second timeout) to `https://slassgear.com/downloads/h3-character-studio/latest.json` to check the latest release version and short summary. Successful results are cached in `update-check.json` for 6 hours; failures are never cached. The request sends only a generic User-Agent and no user, device, or project data. When a newer version is available, a banner appears with **Open Download Page** (`https://slassgear.com/downloads/#h3-character-studio`), **Skip This Version**, and a session-only dismiss button. Toggle automatic checks or run **Check Now** in **Settings → General → Updates**.

## Creating, Saving & Opening Projects

Both the Home screen and **New Project** display the **Case Library**. The top row, **New Project (Your Own Character)**, initializes a project in a folder you choose; the **Motion Template** next to it decides which motions new projects get. The default **Recommended Character Setup** and **Original Project Setup** keep a case's own motions, while **Walk, run + breathing idle** swaps any case's motions for those three. The search box filters by name and summary.

The library has two tabs. **Official Cases** holds the cases of the SlassGear online catalog, with two rows of filters, **Theme** and **Motion**; each row takes one choice, and each button shows how many cases it would leave. Without a filter or search the cases stand on one shelf per theme, and the ones the catalog has not placed go to **Other**. The site keeps these filters, so regrouping needs no Studio update; offline, the last fetched grouping is used. **My Cases** holds templates kept on this computer: only you see them, and nothing is uploaded.

Every card offers **Use as Template** (copies character design, directional references, prompts, and settings without downloading finished clips) or **Open Example** (includes finished pixel clips ready for preview and export without H3 installed).

The library checks the online SlassGear catalog in the background and also supports manual **Refresh Online Projects**. First-time online selections download and SHA-256-verify required files, which remain available offline thereafter. If the catalog has never been reached, **Official Cases** only says that the online case library is unavailable; New Project and **My Cases** still work. Selecting newer revisions from a card's version dropdown never overwrites previously opened examples or your own projects. Examples carry their finished clips and processing inputs, so nothing is regenerated when they open.

To reuse one of your projects, choose **Share → Save to My Cases** and give it a name and summary. Only the template is kept unless you tick **Include the finished versions**, which lets the case open with its clips but takes more disk space. Saving the same project again can update its earlier case or add a new one. Cases live in `<data-dir>/project-library/mine/`; projects made from your own case treat your pictures as your character, so no template hint appears; pictures your project took from another case's template still count as template pictures and show the hint. Use a card's **⋯** menu to rename or delete a case; projects already made from it stay.

A `.h3share.zip` someone sent you can be added with **My Cases → Import share…**. Every file's size and SHA-256 is checked against the package's list, only data is imported and no workflow runs; the same package is not imported twice. Projects made from an imported case remember where it came from, so exporting again proposes the next revision.

To share your own work, choose **Share → Export share package…**, enter a public name, ID, revision, author, and license, and choose either **Editable Template Only** or **Template + Current Adopted Outputs** (includes each action's active output, inputs, and frozen generation recipes, excluding queued jobs or unused history). Packages write to a local folder and are never uploaded automatically.

The infinite production canvas displays the entire pipeline from the start: **Reference → Action → Processing → Post-Processing (Optional) → Export**. Every card header shows its live state (Waiting for Upstream, Pending, Generating/Processing with running job count, Queued, Outcome Unknown, Failed, Completed; disabled optional steps read "Off · Optional"). Actively running cards highlight with a bold accent border, subtle glow, and progress banner; queued cards show a dashed accent border. Cards whose upstream step is incomplete stay dimmed with a **Locate** jump button while still letting you configure downstream recipes ahead of time. The next actionable card is highlighted with a **Next** badge and mirrored in the top guidance bar.

**New Project (Your Own Character)** starts with walk, run, and breathing idle (or walk only under Original Project Setup). Click the South cell on the Character Reference card to import a PNG; importing a global character sheet automatically switches prompts into dual-reference mode. All source images, `studio.sqlite`, `assets/`, and `runs/` live inside the project folder. Use **Save Project** (`Ctrl+S`) to commit drafts and **Open** to revisit recent or external folders.

## Inputs, Generation, and Export

1. **Character Reference Card**: Click any cell in the 3×3 grid (8 directions + center character sheet) to open the unified reference viewer with fit/100%–800% zoom, `Ctrl+Wheel` zoom, pan, **Fill Window**, keyboard `←`/`→` cell switching, and an **Imported Images** list for reusing or removing unused assets. Replacing or deleting an image surfaces any action or queued job still referencing the old file so you can update them together. Projects created from a template track template-origin images and traits and offer one-click **Replace with My Character**.
   - **Pre-import inspection**: Studio validates every reference before import and opens **Inspect Reference Image** whenever fixable issues are detected (uniform solid background removal, stray specks, excessive transparent margins), displaying before/after previews and recording hashes/operations without modifying the original file. Requirements: transparent PNG, complete character with clear margins, at least 512 px tall.
   - **Height matching**: H3 draws at the character's pixel height on frame 0 (typically 600 px on a 768 canvas). Taller images scale down automatically; noticeably shorter images show side-by-side first-frame previews letting you pick **Fit to Canvas** (nearest-neighbor scale without inventing detail) or **Keep Original Size**. Every direction in a project shares one target height.
2. **Action Cards**: **Walk** generates the selected direction or all checked directions; **Add Action → Run** adds generic 8-direction running; **Add Action** also adds single-direction idles, dances, signature actions, or custom actions, even in a project without directional images. Duplicate a Walk card via **Parameters** for an extra multi-direction set. **Generate** produces raw clips only; **Generate & Process** freezes the current processing recipe alongside generation.
   - **Start, middle and end pictures**: Cards of single-direction actions (not Walk or Run) show a keyframe strip; click **Use own start, middle or end…** to edit it. With nothing added, the directional image is the first frame, as before.
     - The **start** can be any picture with a transparent background. It is required when the direction has no image, and then also supplies the matting colors. Changing only the start changes nothing else.
     - Up to 8 **middle** pictures make the character pass through those poses. **Moment** is a percentage of the clip, so it survives a change of length; empty ones are spread evenly.
     - The **end** picture sets the final pose and takes precedence over **Reuse the direction image at the end**. Adding it for the first time turns looping off; you can turn it on again.
     - Pictures on the same canvas size as the start keep their relative size and height above the floor, which is how to draw a crouch or a jump; others are aligned by figure height and floor. The editor names the rule used for each picture and the character's height in the first frame.
     - The automatic background color avoids the colors of all these pictures. Skeleton control and reference video cannot be combined with middle or end pictures; for hosted engines see [External H3 API](#external-h3-api).
3. **Shared Ground Line**: All configured transparent directional references jointly constrain standing height and foot baseline. Studio never rescales or re-centers individual frames after generation.
4. **Processing Cards**: Configure default processing recipes before raw clips arrive. **Raw Version** defaults to **Auto · Latest Raw**; choosing an older version pins it until you click **Switch to Latest**. **Compare versions** plays 2–4 raw clips or finished versions of one action and direction side by side, also across different generations: every column shows the same moment, only the settings that differ are listed, and **Use this version** selects one. **Pixel Output Sizes** default to `128` and `256`, with optional `64` sampled directly from the full-resolution pre-pixelized canvas (never downscaled from 128). Under **Advanced**, **Reduce Flicker in Still Areas** (off by default) suppresses brief pixel/color flickers in static areas (within 4 frames, or 2 frames for clips shorter than 12 frames) and single-frame jitter in slowly moving areas while preserving moving thin lines, fast motion, VFX, and detached particles; compare side-by-side when enabled, as very fast blinks, single-frame glints, or rapidly whipping thin hair strands may be altered (unaffected on **Original Size** exports). The trash icon next to **Raw Version** or **Processed Version** hides that version (reversible via **Removed · N** at the top bar, or permanently purged via **Delete Permanently…**).
   - **Matting Method** (for opaque raw clips): Choose **Built-in ToonOut** (fully automatic, NVIDIA GPU + H3 runtime, dark-edge protection/recovery) or **Null Matte / External Tool** (zero GPU, ideal for solid backgrounds and semi-transparent VFX). Click **Open Null Matte** to launch the embedded host window, pick colors or presets, and click **Send Back to Studio** to create a derived transparent version. Alternatively, expand **Use Another Tool** to export/import PNG-sequence ZIPs (`frames/*.png` + `animation.json` + `h3studio.json`).
5. **Project Export Card**: Click **Export N Outputs** and pick a target folder. Each walk/run direction, standalone action, and external raw branch exports the exact processed version currently displayed on its Processing card. Expand **Export Contents** to uncheck items individually. Output sizes default to following processed outputs, or you can pick `64×64`, `128×128`, `256×256`, and/or **Original Size (Cropped Region)** (`original/`, exporting pre-pixelized transparent HD 2D frames with sprite sheet and `animation.json`, without palette post-processing). Under **Parameters**, toggle PNG sequences, sprite sheet PNGs, lossless transparent animated WebP, **Metadata** (default on), and **Also Package ZIP**. Exports are organized under `<action>-<direction>/<size>/` with `animation.json`, top-level `character.json`, `SHA256SUMS.txt`, and per-clip `metadata.json`.
   - **Native ComfyUI** can be opened either from an action card's **Parameters → Sampler, Tiling & Native Workflow → Open Native ComfyUI** or from a completed job's **View Actual Parameters → Open Native ComfyUI**.

## Palette Post-Processing

**04 · Post-Processing** sits between Processing and Export and recolors all finished sprites using a single unified character palette. It is stored per project and defaults to **Off · Optional**. Toggle it directly on the card or click **Settings…** to open the full color workbench.

- **Non-destructive**: Underlying processed outputs remain untouched. Previews render from `post-cache/` and exports regenerate frames, sprite sheets, WebPs, and `animation.json`; turning it off restores original colors immediately.
- **Palette extraction**: Defaults to extracting colors from the current directional masters (falling back to frame 0 of each raw clip), with optional custom sample frames. Auto-extraction reserves slots for **accent colors** (small-area, high-contrast hues or brightest highlights, excluding border spill and dark outlines) and respects **Accent Absorption Range**. Locked colors stay across palette sizes; manual edits, deletions, or drag-to-merge switch to a fixed palette.
- **Color rules**: Click any pixel with the eyedropper to create a rule that runs before palette quantization—preserving or merging colors within a configurable ΔE similarity threshold with a live **Changes** diff view.
- **Mapping**: Inspect every final palette color alongside grouped source colors mapped to it, adjust **Absorption Range**, merge colors, or reassign a source cluster by clicking/dragging. Priority order: remapping → absorption range & explicit rules (in rule order) → nearest color.
- **Accent protection**: Checks each sprite cell against the exact pre-pixelized source frame sampled during processing and restores small accent colors whose coverage exceeds the threshold (without overwriting outlines).
- **Profiles**: Save, overwrite, export JSON, import JSON, or delete reusable profiles stored globally under `postprocess-profiles/`. Sharing a project bundles its active post-processing settings.
- **Export artifacts**: Adds top-level `palette.gpl` (GIMP/Aseprite), `palette.hex`, and `postprocess-profile.json` (all recorded in `SHA256SUMS.txt`), plus `palette_rgb` and `postprocess` metadata in each `animation.json`.
- **CLI**: `rift-frame postprocess FRAMES... --output DIR [--profile P.json] [--samples PNG...] [--originals PNG... --crop X0,Y0,X1,Y1]` applies any exported profile outside Studio.

## Frame Thinning (Cadence)

**05 · Cadence** sits between Palette Post-Processing and Export and defaults to off. It gives smooth AI animations the snappy hold and weight of traditional pixel art while cutting frame count and sprite-sheet size—strictly non-destructively, using only existing frames without synthesizing new in-betweens.

- **Global parameters**: **Sample Rate** (`1–60`, default `12 FPS`) controls how many frames per second are kept; **Playback Speed** (`0.1–4×`, default `1×`) scales playback speed afterward without changing frame count. For example, a 73-frame 24 fps idle becomes 37 frames / 3 s at `12 FPS · 1×`, or 37 frames / 6 s (double hold per frame) at `12 FPS · 0.5×`.
- **Per-animation overrides**: Below each Processing card preview, click **Adjust** in the **Cadence** row to override toggle, sample rate, or speed for that export row (or apply across all directions on Walk/Run cards). Overrides persist when reprocessing a new version and can even be enabled per clip while global cadence is off.
- **Custom frames (SG-06 Beat Cel)**: Click **Custom Frames…** to open the embedded **SG-06 Beat Cel** timing editor. Delete, duplicate, reorder, re-insert original frames, drag frame durations, or touch up pixels, then click **Use in Rift Frame** to send the timing back. Frame order and durations apply to all sizes; pixel touch-ups apply only to the edited resolution (selectable under **Adjust → Edit Size**). You can also exchange `.beatcel` files with the web version or set explicit indices and durations via `rift-frame cadence frames`.
- **Preview & export**: Thumbnails and enlarged previews play the thinned cadence (with a toggle back to all raw frames). Duplicate frames occupy only a single slot in exported sprite sheets, and `cadence` parameters are recorded in `animation.json` and `character.json`. Exported PNGs are losslessly compressed; internal project PNGs stay uncompressed for cross-platform hash determinism.

## Reference Motion

Drive an action card from a real-world or reference video clip without changing projects that do not use video.

- **Import**: Choose **Add Action → Create from Reference Video…** and pick an MP4, MOV, WebM, MKV, or M4V file (up to 4 GB; max 16 clips per project). Studio copies the video into `assets/`, builds a VP9 preview, and attaches a **Reference Motion** card under Character Reference. Uses the pinned FFmpeg bundle (auto-downloaded on first use, or included in offline bundles).
- **Clip & source speed**: Set start/end timestamps and **Source Speed** (e.g., `0.3` for slow-motion footage); Studio converts to real-time speed, picks the largest valid H3 frame count (`17k+5`, `22–260`), and shows unused trailing seconds. Mark which side of the actor the camera sees (front, back, left, right) to guide skeleton-control direction matching.
- **Box actor & extract skeleton**: Drag a bounding box on frame 0 (or pick **Whole Frame**), choose **Tracked Region** (full body, upper body, right arm, left arm), and run **Extract Skeleton** (GPU task using RT-DETR + SDPose; requires the optional **Reference Motion Models** group). Changing clip bounds, speed, box, or tracking invalidates existing skeletons.
- **Review & confirm**: Watch the real-time loop alongside skeleton and overlay animations, inspect flagged out-of-bounds/jumpy frames, and click **Confirm Ready**.
- **Motion source**: On standalone action cards, open **Parameters → Motion Source** to choose **Prompt** (default), **Skeleton Control**, or **Reference Video** (not available on Walk/Run cards). Lowering frame count saves VRAM (e.g., 175 frames fits 12 GB VRAM at 768×768 whereas 260 frames can OOM).
  - **Skeleton Control**: Reads the character's own skeleton on the reference canvas, retargets the reference pose by body proportions and tracked region, and drives FunControlNet frame by frame (default strength `1`, no face keypoints on back views `N/NE/NW`, first-frame anchor by default). Enable **De-Smear** (half-speed generation + stride-2 sampling) to eliminate motion blur on fast swings at the cost of half the clip duration.
  - **Reference Video**: Feeds the full real-time clip into Singularity Ref2VA (12 steps, `euler`/`beta`, turbo LoRA; requires a character sheet, 2–15 s clip, and the optional **Reference Video Models** group).
- **Optional models & sharing**: Both model groups are optional and do not block H3 readiness (install them or choose existing files under **Settings → H3 Generation → Components and models**; tela does not support reference motion). Share packages always include extracted skeletons and preview animations, while the source video is omitted unless **Include Source Reference Video** is checked.

## Editing H3 Prompts

Prompts compile along a three-tier inheritance chain: **Character Traits** (shared across all actions) → **Action Description** (shared across all directions of an action) → **Direction Supplement** (single direction only). Built-in generic walk/run prompts describe pure body motion with zero outfit or hair nouns.

- Enter invariant visual traits once under **Character Reference → Character Traits** so every action inherits them.
- Click **Prompts** on an action card to inspect each layer's effective text and source (Built-in Default, Character, Action, or Direction), click **Override** to customize, or **Reset to Default** to revert.
- Walk and Run cards provide 8 directional chips; selecting a chip chooses which direction's **Direction Supplement**, **Seed**, and preview are active. Leaving seeds blank uses built-in recommended seeds per direction; an action-level seed applies to all directions, and a per-direction seed takes highest priority.
- Expand **Actual Prompt Sent to H3** to inspect the exact text compiled for the active reference layout, frame anchors, and composited background color. Preview and queued jobs share the same compiler.
- **Advanced: Edit by H3 Sections (RAW)** allows direct editing of section names and bodies with **Restore Last Valid Edit** safety fallback. Legacy clips reopen with their archived verbatim prompt and can switch to structured layers at any time.

The compiler follows the [MiniMax H3 Ref2VA Guide](https://github.com/MiniMax-AI/MiniMax-H3/blob/main/.agents/skills/h3-prompt-writing/references/ref-en.txt) structure: English protocol section keys with structured descriptions (`Ref2VA` 6-section layout when a global character sheet is present; aligned frame header + `integrated_multimodal_description` with directional reference only).

## CUDA & Models

The top bar displays live H3 readiness. An **H3 Runtime Environment** bundles Python, CUDA PyTorch, ComfyUI, and BiRefNet; model weights are referenced separately. Once both runtime and weights are ready, Studio launches the local H3 service in the background and enables generation buttons.

Click the top bar's H3 status indicator to open **Settings → H3 Generation**. You can close Settings while downloads or imports run in the background.

- **Download online**: Installs everything the chosen engine lacks in one go, with progress, cancel, and resume. Only an up-to-date NVIDIA driver is required (no CUDA Toolkit needed).
- **Components and models**: Install the H3 runtime, weights, tela, FFmpeg, and the two optional Reference Motion model groups one by one, or use **Check and repair** for missing and damaged files. Every weight can also be an existing file, used where it is.
- **Locations**: Models, runtimes, and update installers each have a folder that you can change to another disk, either only for new files or by moving what is there; originals are deleted only after their copies are verified. The default model folder is `~/Models/shared`, containing `diffusion_models/`, `text_encoders/`, `vae/`, and `toonout/toonout.pth` (~51.8 GB for the four weights).
- **Download sources**: Automatic by default. Models try ModelScope, `hf-mirror`, and Hugging Face in turn; runtimes, tela, and FFmpeg come from ModelScope first (FFmpeg and the tela library for RTX 20 cards then from slassgear.com), then from the public mirror `gh-proxy.com` and GitHub itself. Third parties run the mirrors and can see your IP address and the file names. An address you enter is the only one used; a model mirror must be compatible with Hugging Face.
- **Space** deletes only what SG tools installed and no tool needs any more. **Check-up** looks at the GPU, disks, components, and network without changing anything.

[kakunouko](https://github.com/SlassGear/kakunouko) keeps these files for all SG tools: weights and runtimes that another tool installed are not downloaded again, and storage locations and download sources are shared settings. The size and SHA-256 of every file are pinned in `src/rift_frame/data/components.json`, whatever its source. Weights you placed yourself are used when name and size match; their content is checked when you install or repair. The model folder, single files, and download source chosen in `0.14.1` or earlier are taken over at the first start; no file is moved, renamed, or deleted. While an old model folder is missing or, on Linux, empty, as when its disk is not connected, the page names it and neither H3 weights nor optional reference models are downloaded. A single file you chose holds up only its own model. The same applies while another SG tool is moving folders. It is taken over as soon as it can be used, without a restart, unless no weights are missing by then. If you deleted the old folder, choose another model folder to end the wait; for a single file, choose another one or click **Forget the file I chose**. If another SG tool already has a model folder, the old one comes after it and is only read. A read-only old folder is only read, too. When the disk with a model folder or a chosen file is not connected, the page says so and nothing is downloaded again. To stop using a file you chose, open the details of its entry and click **Forget the file I chose**.

The optional launcher [Kakunouko](https://slassgear.com/en/downloads/#kakunouko) can download, check, and repair the same files, and either side uses at once what the other downloaded. Generating on this computer with ComfyUI needs **H3 runtime** and **H3 model weights**; tela also needs the tela engine for your card; the rest is optional. On a computer that had `0.14.1` or earlier, open Rift Frame once after the upgrade before you download in the launcher: Rift Frame takes over the old model folder, runtime, and tela, and until then the launcher does not see them and would download them again. The tela that `0.14.1` installed for RTX 20-series cards is not taken over; only Rift Frame itself goes on using it. The launcher still lists it as not installed, and you need not download it again.

While Studio generates, processes, or starts H3, it refuses repairs, clean-up, folder moves, and using models inside a bundle; try again when it is idle.

### Offline Bundle Format

An offline bundle is a folder with the archives of the runtime, tela, and FFmpeg at its top, weights below `models/` laid out like a model folder, optional `matting/` and `cadence/` folders, and one `rift-frame-offline-<version>-<platform>.json`. Click **Import a bundle** and pick the folder. Large archives are split so that they fit on FAT32 disks. Any part may be left out; the page lists what is still missing. Bundles of other SG tools work too when they hold files both tools use. To get one, click **Get Offline Bundle** on a computer with a network and copy the whole folder.

- Nothing in a bundle is trusted: size and SHA-256 of every file must match `components.json`.
- **Copy to the model folder** verifies while copying and never overwrites files. **Use the models inside the bundle** verifies them in place and adds `models/` as a model folder, so the bundle must stay where it is. Neither changes the bundle.
- **Create a bundle** lets you choose its contents: weights on this computer are copied and the rest is downloaded into it. Run it again on the same folder to continue.
- `LICENSE`, `THIRD_PARTY.md`, `MiniMax-H3-LICENSE.txt`, and `NOTICE` ship in the bundle root and must be kept when copying bundles.
- If Windows security software blocks a freshly unpacked file (e.g., `vcruntime140.dll`), allow it in the quarantine log, add the runtime folder shown under **Locations** to the exclusions, and retry. Finished downloads are kept.

### H3 Engines

Under **Settings → H3 Generation → H3 Engine**, choose **ComfyUI** (default), **tela** (experimental native CUDA), or **External H3 API** (below). ComfyUI and tela share the exact same local weights, prompts, seeds, and sampling schedule, while ToonOut continues to run via the H3 runtime pack.

- **tela** is the native CUDA engine from [sfumato-ai/tela](https://github.com/sfumato-ai/tela), pinned in `src/rift_frame/data/components.json`. Install it on the same page or import a bundle that contains it. A tela installed by `0.14.1` or earlier stays in use. Developers can point to a local build via `RIFT_FRAME_TELA_ENGINE`.
- **GPU support**: tela supports **RTX 20-series and newer** NVIDIA GPUs. **RTX 20-series is Beta** (including TITAN RTX, Quadro RTX, T4, CMP 40HX/50HX) and installs one more tela library, built from the same source, that runs with the CUDA libraries of the untouched official package; if a generation fails, switch back to ComfyUI and share `tela.log` from the job folder. GTX 16-series/older and A100 are not supported by tela.
- **Pinned FFmpeg & UTF-8 paths**: Studio installs a pinned LGPL FFmpeg alongside tela and switches the C runtime to UTF-8 on Windows before loading `tela.dll`, so Chinese/Unicode project and model paths work cleanly.
- **VRAM / RAM limits**: Each tela render runs in an isolated subprocess that releases VRAM immediately before ToonOut. Automatic mode adapts down to 6 GB VRAM GPUs; manual caps (3–24 GB VRAM, 8/16 GB RAM) stream DiT blocks without altering output pixels. **Fast Sampling** enables sparse attention (off by default).
- **Capabilities**: tela supports the `simple` scheduler, `denoise=1`, and compatible samplers; incompatible settings are flagged clearly on action cards. Job folders store `tela-request.json`, `tela.log`, and an equivalent `workflow.api.json` so **Open Native ComfyUI** still works.

### External H3 API

Generate in the cloud using your own API key with no local GPU or 50 GB weights required. Under **Settings → H3 Generation → H3 Engine**, pick **External H3 API**, select a provider, and enter your key (first use downloads the pinned FFmpeg component to extract PNG frames from returned video).

| | MiniMax Official (China / Global) | ModelScope | Custom (MiniMax V2 compatible) |
| --- | --- | --- | --- |
| Endpoint | `/v2/video_generation`, `MiniMax-H3` | `/v1/videos/generations`, `MiniMax/MiniMax-H3` | Same as MiniMax Official |
| Reference images | Sent directly with request (private) | Must be read from a public `modelscope.cn` URL | Sent with the request to the local address |
| Anchored frames | First & last frame | First frame only | First & last frame |
| Duration | 4–15 seconds | 3, 5, or 10 seconds | 3–15 seconds |
| Resolution | 768P | Action card canvas size | Decided by the service; the first frame is sent at canvas size |

- **Duration & compression**: APIs generate whole-second H.264 videos; Studio picks the shortest duration covering the requested frames and keeps all returned frames (lossy video has slightly lower fidelity than lossless local frames).
- **Custom service**: A program on this computer that speaks the MiniMax V2 API. Enter its address (default `http://127.0.0.1:8289`) and put its token in the API key field. Only `127.0.0.1`, `localhost`, and `[::1]` are accepted, because the key and reference pictures are sent there; local addresses bypass the system proxy. The address is recorded in the task's `job.json`, so tasks already sent keep asking their original address after you change it, using the currently saved token. If the service is not running, nothing is sent and the task fails; retry it once the service is up.
- **ModelScope temporary public uploads**: Each run creates a temporary public repo `rift-frame-ref-…` under your account for frame 0 and deletes it upon completion, failure, or cancellation. Explicit opt-in is required in Settings; any cleanup failure is logged under `cleanup_error` in `job.json`.
- **Unsupported features**: Global character sheet, middle pictures, reference motion, and (on ModelScope) last-frame anchoring and end pictures are flagged explicitly on action cards rather than silently ignored.
- **Matting**: Without a local GPU runtime for ToonOut, raw clips are generated and can be matted offline using **SG-02 Null Matte**.
- **Billing safety & key storage**: Each job is submitted at most once (unconfirmed submissions mark as Outcome Unknown and query instead of re-submitting). Canceling stops waiting locally, though the remote provider may still bill. Keys are stored locally in `api-keys.json` (user-readable only on Linux) and never written into projects, job receipts, or logs.


## Command-Line Tool

Install the `rift-frame` command from **Settings → General → Command-Line Tool** for terminal and AI agent workflows; it shares projects, weights, and settings with the desktop app (see [CLI Reference](cli.md)).

- **Linux**: Installs to `~/.local/bin/rift-frame` (warns if not on `PATH`).
- **Windows**: Installs to `%LOCALAPPDATA%\Rift Frame\bin` and adds it to your user `PATH` (open a new terminal afterward). Cleaned up automatically on uninstall and preserved across upgrades.
- **AppImage**: Because each AppImage mount path is ephemeral, the bundled Python and code copy to `cli/` beside the data directory and refresh automatically on upgrade.

Existing files not created by Rift Frame are never overwritten or deleted.

## Startup Failures & Data Directory Lock

Only one background service (either the desktop app or one CLI invocation) may hold a given data directory at a time. If locked, Studio waits 3 seconds and then shows a dialog identifying the holder, PID, and start time; click **Retry** once the other process exits. Locking uses the OS file lock `<data-dir>/studio.lock`, which releases automatically even on crash or kill (`studio-owner.json` is informational only). If startup fails, the dialog displays the error and the path to `worker.log`.

## Closing Studio

When idle, closing the window exits immediately and cancels any background H3 startup. If generation, processing, download, import, or export is active, Studio asks whether to **Keep Working** or **Stop & Quit**. Confirming stops dispatching and shuts down services started by this session while preserving finished outputs, queued jobs, and resumable downloads. External browsers and independently launched ComfyUI instances are never closed.

## Building & Verification

Development requires **Python 3.12**, **Node.js 24**, and **uv 0.9.28**. Run `make bootstrap` once, then `make dev` to build the UI and launch Electron from source. Run Python tests with `make test` and desktop E2E tests with `npm --prefix desktop test` (automatically runs headless under Xvfb/X11 on Linux).

Development builds locate H3 runtimes via Settings first, then `RIFT_FRAME_DEV_RUNTIME`, the installed runtime pack, `workshop/dev-runtime.json`, and `.runtime/` in the repository root. You can also select a custom runtime directory or JSON config (`python`, `comfy`, `birefnet`) under **Settings → H3 Generation → Local runtime for development** without restarting. Installers do not have this and use only the pinned pack.

To package installers, run `python desktop/package.py desktop --output desktop/resources --cache BUILD_CACHE` (optionally with `--matting-tool DIR` and `--cadence-tool DIR`), followed by `npm --prefix desktop run pack`. The GPU runtime is released on its own. See [Releasing](../releasing.md) *(zh-CN)* for both.

### Null Matte & Beat Cel Host Protocol

Both **SG-02 Null Matte** (`chroma-key-workbench-web`) and **SG-06 Beat Cel** (`beat-cel`) release independently from Studio and are cached locally with strict SHA-256 verification instead of being loaded live from the internet.

- **Exchange format**: Null Matte exchanges PNG-sequence ZIPs (`frames/*.png` + `animation.json`, plus `h3studio.json` from Studio). Beat Cel exchanges `.beatcel` project files carrying the `source` version identifier.
- **Embedded protocols**: Null Matte uses `h3studio.matting/1` under `#host=h3studio` (`hello` → `load{job_id,label,zip}` → `result{job_id,zip,recipe,tool}` / `cancel`); Beat Cel uses `h3studio.cadence/1` with an additional preview `rate`. Desktop windows communicate over preload-injected `window.h3studioHost`.
- **Distribution & isolation**: Studio checks `studio-manifest.json` at most every 6 hours, validates protocol compatibility and SHA-256, and unpacks into `<home>/tools/<tool>/<version>/`. Each tool runs inside an isolated sandboxed Electron window and session partition served over `h3tool://<tool>/`, with external links sent to the OS browser, all permissions denied, and zero access to `window.studio`.

### Windows Hardware Verification Checklist

Automated Windows CI covers unit tests, CPU runtime startup, NSIS installation, and desktop E2E flows. Before declaring Windows GPU verified on physical NVIDIA hardware:

- Import the matching CUDA runtime pack via offline manifest and point to an existing local weights directory in place.
- Generate and process 8-direction walks, two idles, and a short dance end-to-end (H3 → ToonOut → pixel export) and inspect lossless WebPs frame by frame.
- Close Studio while idle, during active H3 inference, and with native ComfyUI open to verify only session-owned processes exit and queued/finished work persists across restarts.
