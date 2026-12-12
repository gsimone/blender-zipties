# Blender Zip Ties

**Ordered Bundles** is a Blender 5.0+ extension for the Shader and Geometry Nodes editors. Sweep across wires to tie them together, or route a selection into parallel lanes. Each wire keeps its own editable Blender reroutes, so the layout works even without the extension installed.

[Download the latest release](https://github.com/gsimone/blender-zipties/releases/latest) · [Demo video (blender-zipties.mp4)](https://github.com/gsimone/blender-zipties/releases/latest/download/blender-zipties.mp4)

## Install

1. Download `ordered_bundles-1.3.0.zip` from the release assets. Leave it zipped.
2. In Blender, open **Edit → Preferences → Add-ons → ▾ → Install from Disk**, choose the ZIP and enable **Ordered Bundles**.
3. Hover over the node editor and press **N** to open the sidebar. Choose **Cables**.

## Tie and route wires

- **Sweep to Tie Cables:** Drag across at least two direct, left-to-right wires in a clear gap. Release and press **G** to move the tie. To move it again, click one of its reroutes and choose **Select Cable Tie**.
- **Do the Magic for Me:** Box-select nodes with **B**, then run this command from **Cables** or **F3**. It routes wires between selected nodes and adds ties to shared runs. Turn on overlays to see the mint bands.
- **Route Automatically:** Route the whole node tree without adding ties, or enable **Between selected nodes** to limit the operation. If short wires stay direct, lower **Minimum span**.
- **Clear Selected** restores direct links for selected generated reroutes. **Clear All** restores all intact generated chains in the current tree. Both leave branched chains alone.

## Adjust the bends

Set **Elbow Roundness** before routing, or click **Update Elbows** to reshape existing automatic routes while keeping ties in place. At **0** the corners are square, **0.5** is the default and **1** gives the widest bends that fit.

![The same SDF Mixer wires at roundness 0, 0.5 and 1, with the tie fixed in place](docs/sdf-elbows.png)

*Comparison and demo: [SDF Mixer](https://download.blender.org/demo/geometry-nodes/SDF_mixer_kitbukoros.blend) by Nikita Bukoros (@kitbukoros), CC BY. The comparison shows three routed views of the original node graph.*

## Build and test

Run from the repository root with Blender on your `PATH` (tested on Blender 5.3.0). The build writes the installable ZIP here.

```sh
blender --factory-startup -b --command extension build --source-dir ordered_bundles
blender --factory-startup -b --command extension validate ordered_bundles-1.3.0.zip
blender --factory-startup -b --python-exit-code 1 -P tests/verify.py
```

## Credits and license

Ordered Bundles by Gianmarco Simone. Code licensed under [GPL-3.0-or-later](LICENSE).

The router adapts ideas from [Edge Routing with Ordered Bundles](https://arxiv.org/abs/1209.4227) and [Using β-proximity to Reduce Distortion in Bundled Graph Drawings](https://diglib.eg.org/server/api/core/bitstreams/46203f84-5b22-4cef-8334-234792d0c750/content).

The demo also shows routing on [Tarte Generator](https://download.blender.org/demo/geometry-nodes/fields/tarte_generator.blend) by @sakura_rtd ([CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)) and *Repeat Zone Flower* by [MiRA](https://sequensizer.org/).
