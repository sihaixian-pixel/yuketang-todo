from __future__ import annotations

import struct
from pathlib import Path

from playwright.sync_api import sync_playwright

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256">
  <defs>
    <linearGradient id="bg" x1="20" y1="16" x2="236" y2="244" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#2563EB"/>
      <stop offset="100%" stop-color="#1E3A8A"/>
    </linearGradient>
    <linearGradient id="jade" x1="148" y1="146" x2="232" y2="232" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#14B8A6"/>
      <stop offset="100%" stop-color="#0F766E"/>
    </linearGradient>
    <filter id="cardShadow" x="-10%" y="-10%" width="125%" height="125%">
      <feDropShadow dx="0" dy="8" stdDeviation="8" flood-color="#0F172A" flood-opacity="0.22"/>
    </filter>
    <filter id="badgeShadow" x="-15%" y="-15%" width="135%" height="135%">
      <feDropShadow dx="0" dy="6" stdDeviation="6" flood-color="#042F2E" flood-opacity="0.30"/>
    </filter>
  </defs>

  <!-- Rounded squircle app tile -->
  <rect x="14" y="14" width="228" height="228" rx="54" fill="url(#bg)"/>
  <rect x="16" y="16" width="224" height="224" rx="52" fill="none" stroke="#FFFFFF" stroke-opacity="0.18" stroke-width="3"/>

  <!-- White checklist sheet -->
  <g filter="url(#cardShadow)">
    <rect x="52" y="46" width="134" height="162" rx="22" fill="#FFFFFF"/>
  </g>

  <!-- Sheet header accent bar -->
  <rect x="74" y="72" width="56" height="12" rx="6" fill="#1E4ED8" fill-opacity="0.22"/>

  <!-- Checklist Row 1 (checked) -->
  <rect x="74" y="102" width="22" height="22" rx="6" fill="#0F766E"/>
  <path d="M80 113.5 L83.8 117.2 L91 109.5" fill="none" stroke="#FFFFFF" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>
  <rect x="106" y="108" width="58" height="10" rx="5" fill="#1E293B" fill-opacity="0.82"/>

  <!-- Checklist Row 2 (pending) -->
  <rect x="74" y="138" width="22" height="22" rx="6" fill="none" stroke="#94A3B8" stroke-width="3.2"/>
  <rect x="106" y="144" width="48" height="10" rx="5" fill="#64748B" fill-opacity="0.65"/>

  <!-- Checklist Row 3 (short) -->
  <rect x="74" y="174" width="22" height="22" rx="6" fill="none" stroke="#CBD5E1" stroke-width="3.2"/>
  <rect x="106" y="180" width="34" height="10" rx="5" fill="#94A3B8" fill-opacity="0.55"/>

  <!-- Prominent Jade Checkmark Badge -->
  <g filter="url(#badgeShadow)">
    <circle cx="186" cy="186" r="44" fill="url(#jade)"/>
    <circle cx="186" cy="186" r="44" fill="none" stroke="#FFFFFF" stroke-width="6"/>
  </g>
  <path d="M167 187 L180 200 L207 172" fill="none" stroke="#FFFFFF" stroke-width="11" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
"""


def pack_ico(images: list[tuple[int, bytes]]) -> bytes:
    """Pack PNG buffers into a standard Windows multi-resolution ICO file."""
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries: list[bytes] = []
    payloads: list[bytes] = []
    for size, png_bytes in images:
        w = 0 if size >= 256 else size
        h = 0 if size >= 256 else size
        entry = struct.pack(
            "<BBBBHHII",
            w,
            h,
            0,  # color palette
            0,  # reserved
            1,  # color planes
            32,  # bits per pixel
            len(png_bytes),
            offset,
        )
        entries.append(entry)
        payloads.append(png_bytes)
        offset += len(png_bytes)
    return header + b"".join(entries) + b"".join(payloads)


def render_pngs(sizes: list[int]) -> list[tuple[int, bytes]]:
    rendered: list[tuple[int, bytes]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        try:
            for sz in sizes:
                page = browser.new_page(viewport={"width": sz, "height": sz}, device_scale_factor=1)
                page.set_content(
                    f"<html><body style='margin:0;padding:0;background:transparent;overflow:hidden;'>"
                    f"<div style='width:{sz}px;height:{sz}px;display:flex;'>{ICON_SVG}</div>"
                    f"</body></html>"
                )
                page.evaluate(
                    f"() => {{ const s = document.querySelector('svg'); s.setAttribute('width', '{sz}'); s.setAttribute('height', '{sz}'); }}"
                )
                png = page.screenshot(omit_background=True)
                rendered.append((sz, png))
                page.close()
        finally:
            browser.close()
    return rendered


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    assets_dir = root / "assets"
    static_dir = root / "src" / "yuketang_todo" / "static"
    assets_dir.mkdir(parents=True, exist_ok=True)
    static_dir.mkdir(parents=True, exist_ok=True)

    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = render_pngs(sizes)
    ico_bytes = pack_ico(images)

    ico_path = assets_dir / "app.ico"
    ico_path.write_bytes(ico_bytes)
    (assets_dir / "app.svg").write_text(ICON_SVG.strip() + "\n", encoding="utf-8")
    (assets_dir / "icon-256.png").write_bytes(dict(images)[256])

    # Also place web favicons in static/
    (static_dir / "favicon.svg").write_text(ICON_SVG.strip() + "\n", encoding="utf-8")
    (static_dir / "favicon.ico").write_bytes(pack_ico([(s, b) for s, b in images if s in {16, 32, 48}]))

    print(f"Generated {ico_path} ({len(ico_bytes)} bytes) + static favicons.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
