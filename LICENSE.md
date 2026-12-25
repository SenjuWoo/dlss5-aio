# Licensing

DLSS 5 AIO's original assembly, documentation and changes are MIT-licensed: [LICENSE](LICENSE). The adapted Autopilot source retains [its MIT notice](app/UPSTREAM-LICENSE.txt), with provenance in [app/UPSTREAM.md](app/UPSTREAM.md).

The portable application includes the Python/Tcl/Tk runtime needed to run it and Mozilla's CA certificate bundle as packaged by [certifi](https://github.com/certifi/python-certifi) (MPL-2.0); their license notices are included in the release. PyInstaller's bootloader exception permits distribution of the frozen application under its own license.

NVIDIA, AMD and Intel DLLs, ReShade add-ons, Feeder, OptiScaler, DXVK, motion-vector providers and other route components are **not bundled in the new portable release**. They are fetched from their recorded publishers or explicitly identified community sources when needed, and retain their respective licenses. AIO's MIT license does not relicense these components or their assets.

The in-game probe (`app/probe`) is this project's own ReShade add-on and is included in the release. It is compiled against the headers of [ReShade](https://github.com/crosire/reshade) (BSD-3-Clause) and [Dear ImGui](https://github.com/ocornut/imgui) (MIT) and with [stb_image_write](https://github.com/nothings/stb) (public domain or MIT); the notices are in the release's `licenses` folder.

Releases up to v1.4.8 were packs of third-party files. Their components keep their own licenses; those releases and the old folders remain in the Git history only.
