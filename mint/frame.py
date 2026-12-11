"""The card frame: Scryfall record in, HTML out.

Layout is HTML/CSS (template.html) rendered by headless Chromium, so text
wrapping, italic reminder text and inline mana symbols come for free and the
frame is vector down to the last pixel. Everything here is pure: no browser,
no card file, and no network except the mana and expansion symbols and the
set lists behind the collector line, fetched into symbols/ once (Symbols, Sets)
and inlined as data URIs.

Fonts: drop Wizards' faces into fonts/ (Beleren-Bold.ttf, Mplantin.ttf,
Matrix-Bold.ttf ...) and the "wizards" theme picks them up by filename. The
closest open faces -- Almendra Bold for titles, Liberation Serif for rules
text, both OFL -- ship in the package (mint/fonts/), so the "wizards" theme
renders the same everywhere, offline, with no Google Fonts request. The other
themes still link Google Fonts.
"""
import base64
import json
import math
import re
import string
from pathlib import Path

from . import PKG, scryfall

# Font stacks: (title, body). Local families first, then Google Fonts fallbacks.
# The "wizards" stack is Beleren (M15 title face) -> Matrix Bold (the 2003-2014
# title face) -> Almendra (packaged); MPlantin (rules text) -> Liberation Serif
# (packaged; Times, which descends from Plantin). Every face in it is local.
THEMES = {
    "wizards":   (["Beleren", "Matrix Bold", "Almendra"], ["MPlantin", "Liberation Serif"]),
    "cinzel":    (["Cinzel"], ["EB Garamond"]),
    "cormorant": (["Cormorant SC"], ["Crimson Pro"]),
    "alegreya":  (["Alegreya SC"], ["Alegreya"]),
    "fell":      (["IM Fell English SC"], ["IM Fell English"]),
    "marcellus": (["Marcellus"], ["Libre Baskerville"]),
    "spectral":  (["Spectral SC"], ["Spectral"]),
}
# the open fallbacks that ship with the package (mint/fonts/), by family
FONTS = PKG / "fonts"
# the collector line's face: the real cards use a proprietary geometric sans (Relay); Montserrat is the open stand-in
PACKAGED_FAMILIES = {"Almendra": "title fallback", "Liberation Serif": "rules text fallback", "Montserrat": "collector line"}
LOCAL_FAMILIES = {"Beleren", "Beleren Small Caps", "JaceBeleren", "Matrix Bold", "MPlantin",
                  *PACKAGED_FAMILIES}  # never ask Google for these

# M15 frame palette: (frame, frame-dark, bar, bar-edge, text box, pinline). Red and land sit a little off
# their scans' medians so that under their textures the band's median lands on the scan's. The frame, bar, text box and
# pinline -- the flat band of colour inside the textured frame that outlines every element and fills the
# gaps between them -- are medians sampled off Scryfall scans of recent printings (one per kind), the
# dark edge derived from the frame.
FRAMES = {
    "W": ("#d9d1ac", "#938e74", "#f1f1e8", "#8b8160", "#f2f3ea", "#f3f1eb"),
    "U": ("#3ca5da", "#287094", "#b2d4e6", "#34527a", "#dbeaf3", "#0077b0"),
    "B": ("#1d231c", "#13170f", "#b0a9a9", "#3a3637", "#e6e5ea", "#32322d"),
    "R": ("#a63a27", "#70271a", "#edc9c0", "#7b3d2c", "#f5e2e4", "#cc432b"),
    "G": ("#578265", "#3b5844", "#b8cdc3", "#2f5a3b", "#d3e5da", "#0f724a"),
    "gold": ("#c7b56d", "#877b4a", "#d0bf84", "#7d6530", "#f2ecd5", "#e9d37c"),
    "artifact": ("#91afbc", "#62777f", "#cedadf", "#5d6a70", "#cfdbdf", "#d8e1de"),
    # a plain land's bars and box the stone grey off Field of Ruin (MOC), Reliquary Tower (SOC) and Wastes (EOC)
    "land": ("#bd9f86", "#806c5b", "#cdc7c4", "#6b5a42", "#cdc9c5", "#e4d575"),
    "C": ("#e2dad6", "#9a9591", "#bcb3ae", "#767b71", "#b3afad", "#cfd0ce"),
}

# The two-colour frame (frame_pair): the pinline and text box run the left colour into the right, the bars
# a flat neutral grey whatever the pair. A dual land keeps the land band and takes these text-box tints, deeper
# than a mono land's grey (land_tint) -- medians off the RVR shocks and MH2 fetches, each colour from two or
# three scans; a hybrid spell's text box is the colour's own. The bar is the median of ten scans (#d1cac5 on
# RVR, #dbcfd3 on MH2, #d9d4d2 on UMA).
PAIR_BAR = "#d3cbc7"

# The back face of a double-faced card prints its bars in a deep version of its colour, lettered in white, and a
# greyer text box -- the one tell of a back in hand. Medians off Insectile Aberration (INR 60), Lavaglide Pathway
# (ZNR 264), Harnfel (KHM 123), Embrose (STX 158), Tovolar's Packleader (MID 204), Architect of Restoration
# (NEO 34), Ormendahl (INR 287), Agadeem, the Undercrypt (ZNR 90), Explore the Vastlands (STX 6) and The Broken
# Sky (MOM 241), by kind: (bar, box, ink). Magic Origins' backs (originpwdfc) keep the light bars.
BACK = {
    "W": ("#baada8", "#d9cfca", "#fff"), "U": ("#1188b0", "#aac5d8", "#fff"), "B": ("#6a6669", "#b8b3ba", "#fff"),
    "R": ("#c34d35", "#e4c6c2", "#fff"), "G": ("#42533e", "#a4a9a9", "#fff"), "gold": ("#b39e4e", "#d1cec6", "#000"),
    "artifact": ("#999296", "#a9a7b1", "#fff"), "land": ("#6c6970", "#bebbc2", "#fff"), "C": ("#999296", "#a9a7b1", "#fff"),
}


def dark_back(card):
    """Whether a face prints the back's dark bars: the second face of a transform or modal card, except
    Magic Origins' planeswalker backs."""
    fam = dfc_family(card)
    return bool(fam) and card.get("face_index", 0) == 1 and fam[0] != "spark"
DUAL_BOX = {"W": "#f5e4ba", "U": "#b2cde8", "B": "#aba2a3", "R": "#eb9f83", "G": "#bdd6c2"}
BASIC_TYPES = {"Plains": "W", "Island": "U", "Swamp": "B", "Mountain": "R", "Forest": "G"}

# set symbol fill by rarity: (edge colour, highlight colour)
RARITY = {
    "common": ("#000000", "#000000"),
    "uncommon": ("#6e7a82", "#dfe6ea"),
    "rare": ("#8a6a1c", "#f2dc8c"),
    "mythic": ("#9c2a10", "#f7a23c"),
}

# paper grain: a tiled fractal-noise SVG as grey around mid, overlaid (mix-blend-mode) on the flat fills so it
# textures without darkening them -- a black-only grain cost the bars and text box 6% of their brightness
NOISE = base64.b64encode(
    b"<svg xmlns='http://www.w3.org/2000/svg' width='160' height='160'>"
    b"<filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.35' numOctaves='3' stitchTiles='stitch'/>"
    b"<feColorMatrix values='.33 .33 .33 0 0  .33 .33 .33 0 0  .33 .33 .33 0 0  0 0 0 0 .34'/></filter>"
    b"<rect width='100%' height='100%' filter='url(#n)'/></svg>"
).decode()
NOISE_URI = "data:image/svg+xml;base64," + NOISE

# The frame's texture: on a real M15 card the coloured band between the border and the boxes is a
# painted tile, one per colour and the same on every card of that colour -- marbled parchment on
# white, wet glass on blue, fissured stone on black, crackle on red, a cell network on green,
# brushed metal on artifacts and gold, sand on lands, grain on colorless. Ours are fractal noise
# shaped per kind into a tile of white highlights and black shadows (each with its own alpha), laid
# over the flat colour, so the palette above still sets the hue and the --frame-texture knob fades
# it. A fixed seed per kind keeps the same crack in the same place on every card, as the real tiles
# do. The tile is 256 SVG px drawn at 128 CSS px: a base frequency of 0.1 makes features about
# 5/100 in wide, the scale of the real veins and cells.
#   kind: (base frequency "x y", octaves, seed, shaping, highlight colour, shadow colour)
#   shaping (mode, width, gain, slope): "veins" = contour lines of the noise, `width` wide, light
#   (gain > 0) or dark (gain < 0), over a mottle of contrast `slope`; "tone" = the noise itself.
#   One octave gives smooth closed contours (cells, pebbles); more give the wandering veins of
#   marble and fissured stone. The colours are the medians of the lightest and darkest tenth of
#   each scan's band, so the tile keeps the frame's saturation instead of greying it.
TEXTURES = {
    "W":        ("0.09", 3, 3, ("veins", 0.07, 0.5, 0.5), "#e9e4c2", "#c9c099"),
    "U":        ("0.3 0.03", 2, 5, ("tone", 0, 0, 1.2), "#83d3f2", "#1679b9"),
    "B":        ("0.11", 2, 7, ("veins", 0.04, 0.7, 0.5), "#869591", "#040603"),
    "R":        ("0.25", 1, 11, ("veins", 0.06, 0.6, 0.5), "#e7a998", "#94271a"),
    "G":        ("0.22", 2, 13, ("veins", 0.04, 0.3, 0.9), "#98bda3", "#3b6748"),
    "gold":     ("0.25", 2, 17, ("tone", 0, 0, 0.7), "#f2e89d", "#7a6a42"),
    "artifact": ("0.22", 2, 19, ("tone", 0, 0, 1.2), "#c1dde8", "#4e6c78"),
    "land":     ("0.12", 2, 23, ("tone", 0, 0, 0.9), "#f9ecd4", "#46372a"),
    "C":        ("0.05", 1, 29, ("veins", 0.06, -0.45, 0.25), "#f5efe8", "#433446"),
}


def _shape(mode, width, gain, slope, steps=64):
    """feComponentTransfer table values: the noise (0-1, centred on .5) to the tile's tone,
    .5 = the flat colour untouched, 1 = full highlight, 0 = full shadow."""
    out = []
    for i in range(steps):
        x = i / (steps - 1)
        v = 0.5 + slope * (x - 0.5)
        if mode == "veins":  # the vein sits above the noise's median, so most of the band keeps the flat colour
            v += gain * math.exp(-((x - 0.62) / width) ** 2)
        out.append(f"{min(1, max(0, v)):.3f}")
    return " ".join(out)


def texture_uri(kind):
    """The frame texture tile for a frame kind, as an SVG data URI: a white layer whose alpha is
    the tone above .5 and a black layer whose alpha is the tone below it."""
    freq, octaves, seed, shaping, hi, lo = TEXTURES[kind]
    table = _shape(*shaping)
    def rgb(hexcol):
        return tuple(f"{int(hexcol[i:i + 2], 16) / 255:.3f}" for i in (1, 3, 5))
    def layer(name, rgb, alpha_row):
        return (f"<filter id='{name}' x='0' y='0' width='100%' height='100%' color-interpolation-filters='sRGB'>"
                f"<feTurbulence type='fractalNoise' baseFrequency='{freq}' numOctaves='{octaves}' seed='{seed}'"
                f" stitchTiles='stitch'/>"
                f"<feColorMatrix type='matrix' values='.33 .33 .33 0 0  .33 .33 .33 0 0  .33 .33 .33 0 0  0 0 0 0 1'/>"
                # fractalNoise only spans about .38-.61: stretch it to 0-1 about .5 before shaping
                f"<feComponentTransfer><feFuncR type='linear' slope='5' intercept='-2'/></feComponentTransfer>"
                f"<feComponentTransfer><feFuncR type='table' tableValues='{table}'/></feComponentTransfer>"
                f"<feColorMatrix type='matrix' values='0 0 0 0 {rgb[0]}  0 0 0 0 {rgb[1]}  0 0 0 0 {rgb[2]}  {alpha_row}'/>"
                f"</filter>")
    svg = ("<svg xmlns='http://www.w3.org/2000/svg' width='256' height='256'>"
           + layer("hi", rgb(hi), "2 0 0 0 -1") + layer("lo", rgb(lo), "-2 0 0 0 1")
           + "<rect width='100%' height='100%' filter='url(#lo)'/><rect width='100%' height='100%' filter='url(#hi)'/></svg>")
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


# rules text starts at 12.6px and fit() shrinks it; below this it is hard to read in print
TEXT_FLOOR = 8.0


# --- mana symbols ---------------------------------------------------------
class Symbols:
    """Scryfall's symbol SVGs, cached in symbols/ and inlined as data URIs."""

    def __init__(self, directory):
        self.dir = Path(directory)
        self._table = None

    def table(self):
        if self._table is None:
            self.dir.mkdir(parents=True, exist_ok=True)
            idx = self.dir / "symbology.json"
            if not idx.exists():
                scryfall.fetch(scryfall.API + "/symbology", idx)
            self._table = {s["symbol"]: s["svg_uri"] for s in json.loads(idx.read_text())["data"]}
        return self._table

    def path(self, sym):
        fn = self.dir / (re.sub(r"[^A-Za-z0-9]", "_", sym) + ".svg")
        if not fn.exists():
            scryfall.fetch(self.table()[sym], fn)
        return fn

    # the fetched SVGs fill the red and blue discs duller than the printed cards; the scans say #F4A98C / #B4DEF7
    DISC = {b"#E49977": b"#F4A98C", b"#C1D7E9": b"#B4DEF7"}

    def data_uri(self, sym):
        svg = self.path(sym).read_bytes()
        for a, b in self.DISC.items():
            svg = re.sub(re.escape(a), b, svg, flags=re.I)
        return "data:image/svg+xml;base64," + base64.b64encode(svg).decode()


# --- sets ------------------------------------------------------------------
class Sets:
    """Scryfall's set list and expansion symbols, cached beside the mana symbols: symbols/sets.json
    is the whole list in one request, symbols/sets/<code>.svg each icon as it is first needed.
    Offline, what is not cached comes back None (the footer prints '?', the typebar the burst)
    rather than failing a render whose art is already on disk.

    The size a card prints after the slash is the main set's, not the count with every variant
    sheet; Scryfall's `printed_size` has it for a few sets, MTGJSON's `baseSetSize` (one more list,
    symbols/setlist.json) for nearly all, and `card_count` is the last resort."""

    MTGJSON = "https://mtgjson.com/api/v5/SetList.json"

    def __init__(self, directory):
        self.dir = Path(directory)
        self._table = None
        self._base = None
        self.offline = False

    def _fetch(self, url, dest):
        if self.offline:
            return False
        try:
            scryfall.fetch(url, dest)
        except OSError:
            self.offline = True
        return not self.offline

    def table(self):
        if self._table is None:
            self.dir.mkdir(parents=True, exist_ok=True)
            idx = self.dir / "sets.json"
            if not idx.exists() and not self._fetch(scryfall.API + "/sets", idx):
                return {}
            self._table = {s["code"]: s for s in json.loads(idx.read_text())["data"]}
        return self._table

    def base_sizes(self):
        """MTGJSON's baseSetSize by lower-case set code; empty when the list is not to be had."""
        if self._base is None:
            self.dir.mkdir(parents=True, exist_ok=True)
            fn = self.dir / "setlist.json"
            if not fn.exists() and not self._fetch(self.MTGJSON, fn):
                return {}
            self._base = {s["code"].lower(): s.get("baseSetSize") or 0 for s in json.loads(fn.read_text())["data"]}
        return self._base

    def size(self, code):
        """What the card prints after the slash, or None for a set nobody lists."""
        s = self.table().get(code) or {}
        return s.get("printed_size") or self.base_sizes().get(code) or s.get("card_count") or None

    def icon(self, code):
        """The set's expansion symbol as SVG text, or None for a set without one."""
        s = self.table().get(code)
        if not s or not s.get("icon_svg_uri"):
            return None
        fn = self.dir / "sets" / f"{code}.svg"
        if not fn.exists() and not self._fetch(s["icon_svg_uri"], fn):
            return None
        return fn.read_text()


# --- fonts ----------------------------------------------------------------
FAMILIES = {"beleren": "Beleren", "belerensmallcaps": "Beleren Small Caps", "jacebeleren": "JaceBeleren",
            "matrix": "Matrix Bold", "mplantin": "MPlantin",
            "almendra": "Almendra", "liberationserif": "Liberation Serif", "tinos": "Tinos", "montserrat": "Montserrat"}
# trailing filename words that name a weight or a slope, not the family: Mplantin-Italic is the
# MPlantin family, and "Beleren Small Caps" is a family of its own -- splitting on the first word
# would file it as plain Beleren and let a small-caps face stand in for the title face.
FACE_WORDS = {"regular", "book", "roman", "normal", "italic", "oblique", "bold", "bolditalic",
              "semibold", "semibolditalic", "demibold", "medium", "light", "black"}
# families published as a single bold cut, whose filename need not say so
BOLD_FAMILIES = {"Matrix Bold", "Beleren Small Caps"}


def font_files(fonts_dir):
    """(family, weight, style, path) for every font file in fonts/, keyed off
    the filename: Beleren-Bold.ttf -> Beleren 700; Mplantin-Italic.ttf -> MPlantin italic."""
    out = []
    fonts_dir = Path(fonts_dir)
    if not fonts_dir.is_dir():
        return out
    for fn in sorted(fonts_dir.iterdir()):
        if fn.suffix.lower() not in (".ttf", ".otf", ".woff", ".woff2"):
            continue
        stem = fn.stem
        parts = [p for p in re.split(r"[-_ ]+", stem) if p]
        while len(parts) > 1 and parts[-1].lower() in FACE_WORDS:  # keep at least the first word
            parts.pop()
        family = FAMILIES.get("".join(parts).lower(), stem.split("-")[0])
        weight = 700 if re.search(r"bold", stem, re.I) or family in BOLD_FAMILIES else 400
        style = "italic" if re.search(r"italic", stem, re.I) else "normal"
        out.append((family, weight, style, fn))
    return out


def local_fonts(fonts_dir):
    """@font-face rules for whatever is in fonts/, then for the packaged fallbacks.
    A family the workspace provides is not repeated from the package, so your
    copy of a face always wins over ours."""
    fmt = {".ttf": "truetype", ".otf": "opentype", ".woff": "woff", ".woff2": "woff2"}
    faces = font_files(fonts_dir)
    mine = {family for family, _, _, _ in faces}
    faces += [f for f in font_files(FONTS) if f[0] not in mine]
    return "\n".join(
        f"@font-face {{ font-family: '{family}'; src: url('file://{fn}') format('{fmt[fn.suffix.lower()]}'); "
        f"font-weight: {weight}; font-style: {style}; }}"
        for family, weight, style, fn in faces)


def font_link(families):
    web = [f for f in families if f not in LOCAL_FAMILIES]
    fams = "&".join("family=" + f.replace(" ", "+") + ":ital,wght@0,300;0,400;0,700;1,400" for f in dict.fromkeys(web))
    # no stylesheet at all when every face is local: the render then makes no network request
    return f'<link rel="stylesheet" href="https://fonts.googleapis.com/css2?{fams}&display=swap">' if fams else ""


def stack(families):
    return ", ".join(f"'{f}'" for f in families) + ", serif"


# --- designs ---------------------------------------------------------------
# The frame designs: the M15 frame as it is, and the modern variants of it that move its pieces (todo/
# frame-designs.md). Each is a class on .card and a css file, mint/designs/<name>.css, injected after the base
# rules and before the set's css; the base template is never forked. The art rectangle is what a picture
# must cover in card units (1/100 in), bleed included where the design reaches it: the generation size of
# a restyle or a clip follows its aspect (generation_size), and `check` warns of a crop too far from it.
#   name: (art width, art height, css file or None for the base frame alone)
DESIGNS = {
    "m15": (210.6, 154, None),                     # the art window
    "extended": (272, 179.4, "extended.css"),      # the page's width, from under the title bar to the text box's plate
    "borderless": (272, 206, "borderless.css"),    # the page's width, from its top edge to the type bar
    "fullart": (272, 372, "fullart.css"),          # the whole page
    "textless": (210.6, 303.6, "textless.css"),    # the M15 window's width, from under the title bar's glass to the foot
    "modern": (208, 153, "modern.css"),            # the 2003 frame's window (8th Edition to M14)
    "retro": (192.5, 153.7, "retro.css"),          # the 1997 frame's window, inside its black line (Mirage to Scourge)
}
DESIGN_CHOICES = ("auto", *DESIGNS)  # what a set or card entry may say; auto follows the printing
# Where each design's art rectangle sits: the (x, y) DESIGNS' size hangs from, in card units from the card's
# top-left corner with the bleed outside it -- so a design whose picture runs off the card's sides starts at
# -11, the bleed's width. DESIGNS says how big a picture has to be; this says where it lands, which is what
# cutting one out of a printing's own scan needs (art.cut). Each pair is that design's own .art rule.
ART_ORIGIN = {
    "m15": (19.6, 39.7),
    "extended": (-11, 37),
    "borderless": (-11, -11),
    "fullart": (-11, -11),
    "textless": (19.6, 17),
    "modern": (21, 41),
    "retro": (28.75, 35.05),
}
# The rectangle of a *printing* of a design that is picture and nothing else: what art.cut takes out of
# Scryfall's full-card scan when the printing's own frame is the design we are rendering. Scryfall's art_crop
# is usually the M15 window whatever the card is -- 626 x 457 of landscape -- so for a design whose picture
# runs past that window the crop is a fraction of the art the card shows, and `cover` throws the rest away.
# Each rectangle is that design's own css header, measured off its printings; a design with no entry keeps
# the crop, and the comment on each says why the ones that are missing are missing.
SCAN_CUT = {
    # textless.css, twelve promos: the M15 window's width, from under the art's line beneath the glass title
    # bar (the picture from 39.6) to the flat foot at 320.6, the sides 19.6-230.2. The P/T plate, the stamp's
    # bite and the foot's sweep fall inside it and stay -- the print puts all three at M15's coordinates,
    # which is where our own opaque pieces land back on top of them.
    "textless": (19.6, 39.6, 210.6, 281.0),
    # extended.css, sixteen scans: "the art reaches x 0 and x 250, the cut edges, on every scan", from under
    # the title bar (image from 39.7) to the type bar's own outline at 196.3. 250 units of picture against
    # the crop's 210.6 -- the extension itself, which the crop has never carried.
    "extended": (0, 39.7, 250, 156.6),
    # No cut, and each for a reason that was measured before it was written down:
    #   m15             Scryfall's art_crop *is* this window.
    #   modern, retro   their printings' art is a window too, and near the crop's shape (1.36 and 1.25
    #                   against 1.37): the crop is the whole of what those cards show.
    #   borderless      the crop fits it well (1.37 against the design's 1.32), and the only picture the scan
    #                   carries beyond the crop is under the printed bars and text box.
    #   fullart         the one that looks like it should have a cut and does not. Its printings come in
    #                   three kinds and the crop wins or ties on all three: for a full-art basic Scryfall
    #                   crops tall by itself -- 626 x 747, 0.838:1, measured on six, always that -- which is
    #                   closer to the 0.731 window than the 230 x 255 of clean picture between the title bar
    #                   and the type bar (0.902:1); the MagicFest promos' window is the M15 one opened to the
    #                   P/T, 211 x 160, which is the crop; and on the edge-to-edge kind (SLD, MH3, LTR, whose
    #                   crop *is* the plain window) everything past the crop is under printed text.
    #   Registration is the other half of it: borderless's and fullart's rectangles reach into the bleed, so
    #   a cut of the card face is scaled by `cover` over the whole page and the print's own title bar lands
    #   11-14 units off ours instead of under it. A design can only carry the print's pieces inside its cut
    #   where its rectangle stays on the card, as textless's does.
}
ART_FIT = 0.15  # an aspect further than this from the design's is cut hard by `cover` (check.art_fit)
# the layouts whose art is not the window the designs move (a saga's and a class's beside the text, a split's and
# a battle's sideways): they render M15 whatever the design, and `check` says so
M15_LAYOUTS = ("saga", "class", "split", "battle", "hint")
DESIGNS_DIR = PKG / "designs"


def printed_design(card):
    """The design the printed card has, by Scryfall's markers: textless, else full art, else borderless, else
    extended art, else by the frame's era (1993 and 1997 retro, 2003 modern), else the M15 frame. What `auto`
    resolves to."""
    if card.get("textless"):
        return "textless"
    if card.get("full_art"):
        return "fullart"
    if card.get("border_color") == "borderless":
        return "borderless"
    if "extendedart" in (card.get("frame_effects") or []):
        return "extended"
    era = card.get("frame")
    if era in ("1993", "1997"):
        return "retro"
    if era == "2003":
        return "modern"
    return "m15"


def design_css(design):
    """The design's css, "" for the base frame."""
    fn = DESIGNS[design][2]
    return (DESIGNS_DIR / fn).read_text() if fn else ""


def art_aspect(design):
    w, h, _ = DESIGNS[design]
    return w / h


def art_rect(design):
    """(x, y, width, height) of the design's art rectangle, in card units from the card's top-left."""
    w, h, _ = DESIGNS[design]
    x, y = ART_ORIGIN[design]
    return x, y, w, h


def fits(design, aspect):
    """Whether a picture of this aspect fills the design's rectangle without `cover` cutting it hard."""
    return abs(aspect / art_aspect(design) - 1) <= ART_FIT


def scan_cut(design):
    """The picture rectangle of a printing of this design -- (x, y, w, h) in card units, for art.cut --
    or None when the crop already serves it (SCAN_CUT says which, and why, design by design)."""
    return SCAN_CUT.get(design) if design else None


def cut_design(card, design):
    """The design this card's picture should be cut out of its scan for (art.cut), or None. Two things
    have to hold: the design carries more art than Scryfall's crop and its rectangle has been measured
    (scan_cut), and this *printing* is of that design -- a plain printing's scan has no more picture in
    it than the crop does, so there would be nothing to cut."""
    if not scan_cut(design) or printed_design(card) != design:
        return None
    return design


def generation_size(design, pixels):
    """The (width, height), multiples of 32, nearest the design's art aspect at about `pixels` in all.
    For a design other than M15: the M15 sizes are the blocks' own defaults (1248 x 912 for a restyle,
    832 x 576 for a clip), so a set that never chose a design keeps every recipe hash it had."""
    aspect = art_aspect(design)
    w = max(32, round(math.sqrt(pixels * aspect) / 32) * 32)
    h = max(32, round(w / aspect / 32) * 32)
    return w, h


# --- pieces ---------------------------------------------------------------
def frame_kind(card):
    """Which frame a card gets: its colour, gold, artifact, land or C (colorless), the keys of FRAMES."""
    t = card["type_line"]
    cols = card.get("colors") or []
    if "Land" in t and not cols:
        return "land"
    if len(cols) > 1:
        return "gold"
    if not cols:
        return "artifact" if "Artifact" in t else "C"
    return cols[0]


def frame_for(card):
    return FRAMES[frame_kind(card)]


def land_tint(card):
    """A land that makes one colour of mana (a basic, Boseiju, Shizo) keeps the land band but takes that
    colour's pinline and crown and a greyed tint of its bar and box: the colour, else None."""
    if frame_kind(card) != "land":
        return None
    made = [c for c in (card.get("produced_mana") or []) if c in "WUBRG"]
    return made[0] if len(made) == 1 else None


def frame_pair(card):
    """The two colours of a card that takes the two-colour frame, left then right, else None: a land that makes
    exactly two colours (a dual), a fetch land that finds two basic types, or a spell whose every coloured pip
    is hybrid. Left to right runs the short way round the colour wheel, as the guilds are named (WU, UB ... GW
    allied; WB, UR, BG, RW, GU enemy): Breeding Pool is green into blue, Watery Grave blue into black."""
    kind = frame_kind(card)
    if kind == "land":
        made = {c for c in (card.get("produced_mana") or []) if c in "WUBRG"}
        if len(made) != 2:
            m = re.search(r"search your library for an? (\w+) or (\w+) card", card.get("oracle_text") or "", re.I)
            if not m or any(w not in BASIC_TYPES for w in m.groups()):
                return None
            made = {BASIC_TYPES[w] for w in m.groups()}
            if len(made) != 2:
                return None
    elif kind == "gold":
        made = set(card["colors"])
        pips = re.findall(r"\{([^}]*)\}", card.get("mana_cost") or "")
        coloured = [p for p in pips if any(c in p for c in "WUBRG")]
        if len(made) != 2 or not coloured or any("/" not in p for p in coloured):
            return None
    else:
        return None
    a, b = sorted(made, key="WUBRG".index)
    return (a, b) if ("WUBRG".index(b) - "WUBRG".index(a)) % 5 <= 2 else (b, a)


def mix(a, b, t):
    """The hex colour t of the way from a to b."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


# The legendary crown's top edge, traced off a scan (Kykar, CMM) at 1/100 in steps from x = 9: the tips curl
# down at the ends, the side peaks rise to 9, the centre to 7, and the valleys sit on the bar's top edge (15).
CROWN_X0 = 9
CROWN = [
    18.5, 16.3, 14.5, 13.1, 11.8, 10.9, 10.7, 11.0, 11.5, 12.1, 12.7, 13.1, 13.4, 13.8, 14.1, 14.3, 14.5, 14.7, 14.9,
    15.0, 15.1, 15.1, 15.1, 15.2, 15.3, 15.4, 15.4, 15.4, 15.4, 15.4, 15.3, 14.6, 13.5, 12.2, 11.1, 10.2, 9.4, 9.2,
    9.4, 10.0, 10.5, 10.9, 11.3, 11.6, 12.1, 12.4, 12.8, 13.1, 13.3, 13.5, 13.8, 14.0, 14.2, 14.3, 14.5, 14.7, 14.8,
    14.9, 15.0, 15.1, 15.1, 15.1, 15.2, 15.2, 15.2, 15.1, 15.1, 15.1, 15.1, 15.0, 14.9, 14.7, 14.5, 14.3, 14.2, 14.0,
    13.8, 13.5, 13.3, 13.1, 12.9, 12.7, 12.4, 12.1, 11.7, 11.5, 11.3, 11.1, 10.7, 10.4, 10.1, 10.0, 10.3, 11.0, 11.5,
    11.6, 11.3, 10.8, 10.4, 10.1, 9.7, 9.4, 9.1, 8.8, 8.6, 8.4, 8.2, 8.0, 7.8, 7.6, 7.5, 7.4, 7.3, 7.1, 7.0, 7.0, 7.0,
    7.0, 7.1, 7.3, 7.4, 7.4, 7.5, 7.6, 7.8, 8.0, 8.2, 8.4, 8.6, 8.8, 9.1, 9.4, 9.7, 10.1, 10.4, 10.7, 11.2, 11.6,
    11.5, 10.7, 9.9, 9.7, 10.1, 10.4, 10.6, 10.8, 11.1, 11.4, 11.7, 12.1, 12.3, 12.5, 12.8, 13.0, 13.2, 13.4, 13.7,
    13.9, 14.0, 14.2, 14.3, 14.5, 14.7, 14.8, 14.9, 15.0, 15.1, 15.1, 15.1, 15.1, 15.1, 15.1, 15.1, 15.1, 15.1, 15.0,
    14.9, 14.8, 14.7, 14.5, 14.3, 14.2, 14.0, 13.8, 13.4, 13.1, 12.8, 12.4, 12.1, 11.7, 11.3, 10.8, 10.4, 10.0, 9.4,
    9.3, 9.6, 10.5, 11.5, 12.8, 14.1, 15.0, 15.4, 15.4, 15.4, 15.4, 15.4, 15.4, 15.3, 15.2, 15.1, 15.1, 15.0, 14.9,
    14.8, 14.7, 14.4, 14.2, 14.0, 13.7, 13.2, 12.8, 12.3, 11.8, 11.3, 10.7, 10.6, 11.2, 12.4, 13.8, 15.2, 17.0, 19.1,
]


# ... and its left side, (y, x) down from where the top edge meets it: the tip bulges out to 8 beside the bar's
# top, notches in to 10 at the bar's middle, flares to 7 below the bar and tucks back in under the bar's foot,
# where the tail's outer edge ends (the two traced points after 41 had followed the tongue's shadow, not the
# tail). The right side mirrors it about the card's centre (125).
CROWN_SIDE = [
    (10.5, 14.1), (11.0, 13.8), (11.5, 13.1), (12.0, 12.8), (12.5, 12.4), (13.0, 12.1), (13.5, 11.4), (14.0, 11.4),
    (14.5, 10.7), (15.0, 10.7), (15.5, 10.4), (16.0, 10.1), (16.5, 9.7), (17.0, 9.4), (17.5, 9.1), (18.0, 9.1),
    (18.5, 8.7), (19.0, 8.7), (19.5, 8.4), (20.0, 8.4), (20.5, 8.1), (21.0, 8.1), (21.5, 8.1), (22.0, 8.1), (22.5,
    8.1), (23.0, 8.1), (23.5, 8.4), (24.0, 8.4), (24.5, 8.7), (25.0, 8.7), (25.5, 9.1), (26.0, 9.4), (26.5, 9.4),
    (27.0, 9.7), (27.5, 10.1), (28.0, 10.1), (28.5, 9.7), (29.0, 9.7), (29.5, 9.4), (30.0, 8.1), (30.5, 7.7), (31.0,
    7.4), (31.5, 7.0), (32.0, 7.4), (32.5, 7.4), (33.0, 7.7), (33.5, 7.7), (34.0, 8.1), (34.5, 8.1), (35.0, 8.1),
    (35.5, 8.4), (36.0, 8.7), (36.5, 8.7), (37.0, 9.1), (37.5, 9.1), (38.0, 9.4), (38.5, 9.4), (39.0, 9.7), (39.5,
    10.1), (40.0, 10.4), (40.5, 10.4), (41.0, 11.1),
]


# The crown's foot, (x, y) from the tail's tip in to the card's middle, traced off Scryfall's own renders of
# Talrand (OTC), Rishkar (J25) and Gonti (OTC), which sit exactly on the template's geometry, and checked
# against scans of Jaxis (SNC) and Thalia (VOW), which lie a unit higher and blur; the two sides mirror
# within 0.3. Below the bar the badge is not the tongue beside the art: that is the pinline plate's
# (template.html .pl-crown), and the badge ends 1.6 under the bar with its bottom edge at 38.8, the outline
# under it a 0.5 line to 39.3, thinner than the 1.3 round the top and grey, not black: over the rail it reads
# 25-45% of the pinline on the renders (Talrand 11-14 of 31, Rishkar 7-12 of 26, Gonti 5-9 of 20) where the
# bar's outline reads 2-5, and the true black under the badge from x 18.6 is the art window's own line. The
# tongue's dark upper edge starts right under it. At each side the tail comes to a point at 41.8, its inside
# running back up to the bottom edge.
CROWN_FOOT = [(11.4, 41.8), (12.0, 41.0), (12.5, 40.0), (13.2, 39.4), (14.3, 38.9), (16.6, 38.8)]
# ... and the outline's, from the tail's tip: the line rounds the tail's inside (1.3 thick, the renders cut it
# 2.2-3.5 wide on the slant) to reach the tongue's edge at (12.2, 44). Below the tip the two sides differ, the
# light being from the upper right. On the left the line runs on down the tongue's edge to 54 as a wedge over the
# band out to the border, fading with depth (.crown-o's gradient): the renders show the band beside the tail at
# ~10% of its brightness at 43-44, ~25% at 48, ~35% at 52 and clear by 54, half of which is the plate's own
# shadow. On the right the band is clear -- 60-90% at 44 and clear by 45.5 on Talrand, Rishkar, Etali (FDN) and
# Jaxis -- with only a soft grey smudge under the tip, so the wedge there ends at 45.5, where the gradient is 0.
CROWN_HOOK = [(12.2, 44.0), (12.6, 43.0), (13.2, 42.0), (13.9, 41.0), (14.9, 40.0), (16.3, 39.5), (17.5, 39.3)]
CROWN_FOOT_O = [(10.0, 42.0), (9.5, 43.0), (9.5, 54.0), (12.2, 54.0)] + CROWN_HOOK
CROWN_FOOT_O_R = [(10.0, 42.0), (9.5, 43.0), (9.5, 45.5), (12.2, 45.5)] + CROWN_HOOK


def crown_paths():
    """(fill, outline) CSS path() strings for the crown badge, in card units from the card's top-left: from
    the bottom edge out along the left foot, up the left side, along the traced top edge, down the mirrored
    right side and foot, closed along the bottom edge; the outline is the same shape pushed out 1.3 around
    the top and sides, with its own traced feet (CROWN_FOOT_O on the left, CROWN_FOOT_O_R on the right)."""
    def path(o, foot, foot_r):
        top = [(CROWN_X0 + i, y - o) for i, y in enumerate(CROWN) if 14 <= CROWN_X0 + i <= 236]
        side = [(x - o, y) for y, x in CROWN_SIDE]
        left = list(reversed(foot)) + list(reversed(side))
        right = [(250 - x, y) for x, y in side] + [(250 - x, y) for x, y in foot_r]
        return "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in left + top + right) + " Z"
    return path(0, CROWN_FOOT, CROWN_FOOT), path(1.3, CROWN_FOOT_O, CROWN_FOOT_O_R)


# The P/T plate, traced off twenty-two M15 printings' scans (2017-2024, at 2.98 px per unit, each registered
# to our frame by its band edges; the parts' edges are the half-way crossings of the brightness profiles across
# them, their shades the medians): a raised pill, its top at 309.5 and its right end at 235.7, lit from the right.
#   - a lip all round, the face's colour pulled 40% toward white (1.02-1.28 times the face's brightness, by the
#     face's colour): 2.3 at the left end, 1.8 along the top, 2.4 at the right end, 1.7 along the foot; the ends
#     bow out as half-ellipses 5.5 deep (the lower-left corner traces 194.4 at 324, 195.5 at 326.5, 196.5 at
#     328.5, from the end's 194.0 at mid-height); the face is that silhouette inset by the lip, so the lip keeps
#     its width round the ends
#   - inside it the face, the title bar's colour, recessed: a dark wall 2.0 deep along its top at 0.38 of the
#     face and 1.3 down its right at 0.5, one band that wraps the top-right corner and tapers away at the other
#     two (a line too faint to measure down the left, 0.97; nothing along the foot); its edges are soft, the wall
#     climbing back to the lip over a unit (85, 90, 103, 128, 163, 190 across the right end)
#   - the lip is lit as a bevel: 1.15-1.2 of the face along the top and the foot, 1.03 down the ends
#   - under the foot's lip a dark bevel 1.7 deep, the lip's colour falling from 0.9 to 0.3 of itself (329.0-330.7:
#     207, 127, 88, 61 on the grey plate), the outer silhouette 21.2 tall with it
#   - a soft shadow cast left over the text box, 4 wide and 0.45-0.55 dark at the plate's edge, none above it
#   - the digits Beleren Bold with caps 9.4 tall (314.9-324.5), centred on the plate (their ink's centre 0.3
#     above the plate's), a 10/10 or 11/11 set on the same plate
# The 2003 frame's plate (design modern) is the same object without the top lip, 45 wide, and under its lip no
# bevel but a shadow cast on the band, 3 deep, darkest at the lip (Grizzly Bears: 60, 38 on a band of 64) and
# gone by its end; 22 tall with it (modern.css places it).
PT_GEOMETRY = {   # w, h: the silhouette with its foot; rx: how deep its ends bow; lip: left, top, right, foot;
                  # shade: the foot's depth, its black's opacity at the lip and at its end, and whether it is a
                  # bevel of the lip's colour (True) or a shadow on whatever lies under it
    "m15":    dict(w=41.7, h=21.2, rx=5.5, lip=(2.3, 1.8, 2.4, 1.7), shade=(1.7, .1, .72, True)),
    "modern": dict(w=45.0, h=22.0, rx=5.5, lip=(2.4, 0.0, 2.4, 1.7), shade=(3.0, .62, .0, False)),
}
PT_SHADOW = 5.0   # the margin left of the plate the cast shadow is drawn in, inside the SVG


def pt_plate(text, design="m15"):
    """The P/T plate for `text` in `design`'s geometry (PT_GEOMETRY; the base plate for any other design): an
    inline SVG under the number, the shadow it casts in a margin to its left. Wider than printed only for a text
    longer than 10/10; the CSS sizes the box to match. Each digit is wrapped so a design whose title face has
    old-style figures can set them lining (osf-x: the x-height forms 0 1 2; osf-d: the descending 3 4 5 7 9)."""
    g = PT_GEOMETRY.get(design, PT_GEOMETRY["m15"])
    w, h, rx, (sd, s0, s1, bevel) = g["w"], g["h"], g["rx"], g["shade"]
    if len(text) > 5:
        w = max(w, 6.6 * len(text) + 9)
    l, t, r, b = g["lip"]

    def shape(x0, y0, x1, y1, rl, rr):
        """A box with half-ellipse ends, bowed rl deep at the left and rr at the right."""
        ry = (y1 - y0) / 2
        return (f"M{x0 + rl:.1f} {y0:.1f} L{x1 - rr:.1f} {y0:.1f} A{rr:.1f} {ry:.1f} 0 0 1 {x1 - rr:.1f} {y1:.1f} "
                f"L{x0 + rl:.1f} {y1:.1f} A{rl:.1f} {ry:.1f} 0 0 1 {x0 + rl:.1f} {y0:.1f} Z")
    lipb = h - sd                       # the lip's foot, where the bevel or the shadow begins
    outer = shape(0, 0, w, h, rx, rx)
    plate = shape(0, 0, w, lipb, rx, rx)   # the lip's silhouette, the foot below it
    # the face: the plate inset by the lip (its ends' bow shrinks by the lip's width there, so the lip keeps
    # one width round the ends); the wall: the band between the face and the face inset again 2.0 along the top
    # and 1.3 at the right, so it wraps the top-right corner and thins to nothing at the top-left and the foot
    fx1 = w - r                         # the face's right edge
    face = shape(l, t, fx1, lipb - b, rx - l, rx - r)
    inner = shape(l, t + 2.0, fx1 - 1.3, lipb - b, rx - l, rx - r - 1.3)
    m = PT_SHADOW
    svg = (f'<svg class="plate" viewBox="{-m:.1f} 0 {w + m:.1f} {h:.1f}" width="{w + m:.1f}" height="{h:.1f}">'
           f'<defs><clipPath id="ptf"><path d="{face}"/></clipPath><clipPath id="pto"><path d="{outer}"/></clipPath>'
           f'<filter id="ptb" x="-30%" y="-20%" width="160%" height="140%"><feGaussianBlur stdDeviation="1.4"/></filter>'
           f'<filter id="ptw" x="-10%" y="-10%" width="120%" height="120%"><feGaussianBlur stdDeviation=".32"/></filter>'
           f'<linearGradient id="ptl" x1="0" y1="0" x2="1" y2="0">'
           f'<stop offset="0" stop-color="#000" stop-opacity=".13"/><stop offset="{(l + 2.5) / w:.3f}" stop-color="#000" stop-opacity="0"/>'
           f'<stop offset="{1 - (r + 2.5) / w:.3f}" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".11"/>'
           f'</linearGradient>'
           f'<linearGradient id="pts" x1="0" y1="0" x2="0" y2="1">'
           f'<stop offset="0" stop-color="#000" stop-opacity="{s0}"/><stop offset="1" stop-color="#000" stop-opacity="{s1}"/>'
           f'</linearGradient></defs>'
           f'<path d="{plate}" transform="translate(-1.6 0)" fill="#000" fill-opacity=".6" filter="url(#ptb)"/>'
           f'<path d="{outer if bevel else plate}" fill="var(--lip)"/>'
           f'<path d="{plate}" fill="url(#ptl)"/>'
           f'<rect x="0" y="{lipb:.1f}" width="{w:.1f}" height="{sd:.1f}" fill="url(#pts)" clip-path="url(#pto)"/>'
           f'<path d="{face}" fill="var(--face)"/>'
           f'<g clip-path="url(#ptf)" filter="url(#ptw)">'
           f'<path d="{face} {inner}" fill-rule="evenodd" fill="#000" fill-opacity=".5"/>'
           f'<rect x="{l:.1f}" y="{t:.1f}" width="{fx1 - l:.1f}" height="2" fill="#000" fill-opacity=".22"/></g>'
           f'</svg>')
    digits = "".join(
        f'<span class="{"osf-x" if c in "012" else "osf-d" if c in "34579" else "osf"}">{c}</span>' if c.isdigit() else esc(c)
        for c in text)
    return f'<div class="pt" style="width:{w:.1f}px">{svg}<span>{digits}</span></div>'


# The planeswalker's silver: one gradient shared by every badge and the loyalty shield on the page, lit from above
# and a little to the right, as the rest of the frame is (measured off the scans: the rim's outer slope reads 238
# along the top, 219 down the right, 143-161 down the left and along the bottom; the inner slope a flat 191-219)
LOYALTY_DEFS = ('<svg class="lodefs" width="0" height="0" aria-hidden="true"><defs>'
                '<linearGradient id="lorim" x1=".7" y1="0" x2=".3" y2="1">'
                '<stop offset="0" stop-color="#f2f2f2"/><stop offset=".5" stop-color="#d0d0d0"/>'
                '<stop offset="1" stop-color="#8a8a8a"/></linearGradient>'
                # the rows' torn edges (template.html .planeswalker .textbox p::before): noise pushes the shaded band's
                # top and bottom edges up to 1.2 units up and down, a wavelength of about 4 units as on the printed
                # sheets; the red channel is held at the map's neutral 0.5 so nothing moves sideways
                '<filter id="lotear" x="-2%" y="-10%" width="104%" height="120%">'
                '<feTurbulence type="fractalNoise" baseFrequency=".25 .5" numOctaves="2" seed="3"/>'
                '<feColorMatrix values="0 0 0 0 .5  0 1 0 0 0  0 0 1 0 0  0 0 0 1 0"/>'
                '<feDisplacementMap in="SourceGraphic" scale="2.4" xChannelSelector="R" yChannelSelector="G"/>'
                '</filter></defs></svg>')


def _quad_side(a, w, b):
    """A quadratic Bezier from a through w (its midpoint) to b: the concave side of a badge, its control point
    pulled in so the curve passes through the measured waist."""
    cx, cy = 2 * w[0] - (a[0] + b[0]) / 2, 2 * w[1] - (a[1] + b[1]) / 2
    return f"Q{cx:.2f} {cy:.2f} {b[0]:.2f} {b[1]:.2f}"


def _badge_path(cx, apex, shoulder, waist, corner, middle, pointed, flip=None):
    """One ring of a loyalty badge, symmetric about x=cx, as an SVG path: for a pointed badge a roof from the apex
    to the shoulders, else a flat top bowed up to the apex; concave sides through the waist to the bottom corners;
    the bottom edge bowed down to `middle`. Each argument is (half-width or 0, y); `flip` is the box height to
    mirror the shape in, for a badge pointed at the bottom."""
    y = (lambda v: flip - v) if flip else (lambda v: v)
    sx, sy = shoulder[0], y(shoulder[1])
    wx, wy = waist[0], y(waist[1])
    bx, by = corner[0], y(corner[1])
    # clockwise from the top: down the right side, along the bottom, up the left side
    right_side = _quad_side((cx + sx, sy), (cx + wx, wy), (cx + bx, by))
    bottom = f"Q{cx:.2f} {2 * y(middle[1]) - by:.2f} {cx - bx:.2f} {by:.2f}"
    left_side = _quad_side((cx - bx, by), (cx - wx, wy), (cx - sx, sy))
    if pointed:
        top = f"M{cx:.2f} {y(apex[1]):.2f} L{cx + sx:.2f} {sy:.2f}"
        close = f"L{cx - sx:.2f} {sy:.2f} Z"
    else:  # the flat end mirrors the bowed bottom
        top = f"M{cx - sx:.2f} {sy:.2f} Q{cx:.2f} {2 * y(apex[1]) - sy:.2f} {cx + sx:.2f} {sy:.2f}"
        close = "Z"
    return f"{top} {right_side} {bottom} {left_side} {close}"


def loyalty_rows(card):
    """How many rows a planeswalker's text box holds: one per paragraph, loyalty ability or static."""
    return len((card.get("oracle_text") or "").split("\n"))


def loyalty_badge(cost):
    """The badge beside a loyalty ability, an inline SVG under the number: a black face in a silver rim, pointed at
    the top for a "+" ability, at the bottom for a "-", flat both ends for "0". Traced off Chandra, Flameshaper
    (FDN 81), Jace, the Mind Sculptor (A25 62), Karn, Scion of Urza (DOM 1), Teferi, Hero of Dominaria (DOM 207),
    Vivien Reid (M19 208) and Ajani, Strength of the Pride (M20 2): the face 12.5 tall from its point to the flat
    end (11.8 flat to flat), 19.7 wide at the shoulders below the point, 18.4 at the waist and 20.7 at the flat
    end's corners, the sides concave through the waist, the flat end bowed out 0.4; the point's roof drops 2.6 to
    the shoulders. The rim is 2.3 all round but rises to a 3.8 peak over the point, its roof steeper than the
    face's (24 against 15 degrees): the silver is thickest at the tip. The rim is two slopes, the outer one lit
    from the upper right (LOYALTY_DEFS), the inner a flat grey. The box is 26 wide, the shape centred in it."""
    kind = "up" if cost.startswith("+") else "down" if cost.startswith("−") else "zero"
    cx = 13.0
    if kind == "zero":
        h = 16.4  # rim 2.3, face 11.8, rim 2.3
        rings = [((0, 0), (12.7, 0.2), (11.5, 8.2), (12.7, 16.2), (0, 16.4)),
                 ((0, 1.15), (11.5, 1.45), (10.35, 8.2), (11.5, 14.95), (0, 15.25)),
                 ((0, 2.3), (10.35, 2.7), (9.2, 8.2), (10.35, 13.7), (0, 14.1))]
        num_y = h / 2
    else:
        h = 18.6  # rim peak 3.8, face 12.5, rim 2.3, the point up; a "-" badge is the same shape upside down
        rings = [((0, 0), (12.2, 5.7), (11.5, 11.4), (12.7, 16.4), (0, 18.6)),
                 ((0, 1.9), (11.0, 6.05), (10.35, 11.4), (11.5, 16.15), (0, 17.45)),
                 ((0, 3.8), (9.85, 6.4), (9.2, 11.4), (10.35, 15.9), (0, 16.3))]
        num_y = (3.8 + 16.3) / 2 + 0.8  # the number sits 0.8 toward the flat end from the face's centre
        if kind == "down":
            num_y = h - num_y
    # the body's centre (the face without its point: shoulders to flat end), which the row centres (template .lcost)
    body = (rings[2][1][1] + rings[2][3][1]) / 2
    if kind == "down":
        body = h - body
    flip = h if kind == "down" else None
    rim, mid, face = (_badge_path(cx, *ring, pointed=kind != "zero", flip=flip) for ring in rings)
    svg = (f'<svg class="shield" viewBox="0 0 26 {h}" width="26" height="{h}">'
           f'<path d="{rim}" fill="url(#lorim)"/><path d="{mid}" fill="#c4c4c4"/><path d="{face}" fill="#000"/></svg>')
    # the colon the printed card keeps after the badge goes with it (template.html .lcost .colon), level with the number
    return (f'<span class="lcost {kind}" style="height:{h}px;--body:{body:.2f}px">{svg}'
            f'<b style="top:{num_y:.2f}px">{esc(cost)}</b><span class="colon" style="top:{num_y:.2f}px">:</span></span>')


def loyalty_box(text):
    """The loyalty shield at the bottom right, an inline SVG under the number: two horns either side of a
    scoop, concave sides, a point at the bottom, a 2-unit silver rim of the badges' two slopes. Traced off the six
    scans of loyalty_badge, all within half a unit of each other: 31.3 wide at the top corners, 18.3 from the horn
    tips to the point; the horns 13.5 apart at the tips, the scoop 3.1 deep between them, the top corners 3.1 below
    the tips, the waist 27.1 wide at 11 down, the bottom corners 26.7 wide at 13.5 down. The rim is a stroke on
    the face's path, mitred, so it thickens into the same points the printed rim does. The box is 36 x 23, the
    tips at y 2.2 and the centre at x 18."""
    cx, top = 18.0, 2.2
    # the scoop is a V at 35 degrees from the horizontal with a rounded bottom (its opening 11.7 wide 0.2 below the
    # tips, 5.1 at 2.5 down, 2.3 at 2.9 down on Chandra): not an arc, which would be 13 wide near the tips
    face = (f"M{cx - 6.75} {top} L{cx - 1.6} {top + 2.6} Q{cx} {top + 3.6} {cx + 1.6} {top + 2.6} L{cx + 6.75} {top} "
            f"L{cx + 15.65} {top + 3.1} "
            f"Q{cx + 13.55} {top + 5.5} {cx + 13.35} {top + 13.5} L{cx} {top + 18.3} L{cx - 13.35} {top + 13.5} "
            f"Q{cx - 13.55} {top + 5.5} {cx - 15.65} {top + 3.1} Z")
    svg = (f'<svg class="shield" viewBox="0 0 36 23" width="36" height="23">'
           f'<path d="{face}" fill="none" stroke="url(#lorim)" stroke-width="4" stroke-linejoin="miter" stroke-miterlimit="4"/>'
           f'<path d="{face}" fill="none" stroke="#cfcfcf" stroke-width="2" stroke-linejoin="miter" stroke-miterlimit="4"/>'
           f'<path d="{face}" fill="#000"/></svg>')
    return f'<div class="loyalty">{svg}<span>{esc(text)}</span></div>'


def crown_html():
    """The crown's two layers: the black outline under the gold fill, each clipped to its traced path."""
    fill, outline = crown_paths()
    return (f'<div class="crown-o" style="clip-path: path(\'{outline}\')"></div>'
            f'<div class="crown" style="clip-path: path(\'{fill}\')"></div>')


def _burst():
    """The set symbol's outline: an eight-point burst -- 'blasted' -- as SVG polygon points."""
    pts = []
    for i in range(16):
        r = 11 if i % 2 == 0 else 5.2
        a = math.pi * i / 8 - math.pi / 2
        pts.append(f"{12 + r * math.cos(a):.2f},{12 + r * math.sin(a):.2f}")
    return " ".join(pts)


def _icon_parts(icon_svg):
    """(viewBox, inner markup) of a Scryfall set icon: black paths, in whatever box the icon was drawn in."""
    m = re.search(r'viewBox="([^"]+)"', icon_svg)
    inner = re.sub(r"^.*?<svg[^>]*>|</svg>\s*$", "", icon_svg, flags=re.S)
    return (m.group(1) if m else "0 0 800 800"), inner


# the symbol's black edge as a fraction of its rendered size (14 units on an 800-unit icon)
EDGE = 14 / 800


def _edge_width(box):
    """The stroke that draws a thin edge on an icon in this viewBox, in the icon's own units.

    Scryfall's icons are drawn in boxes from 17 units across (MH2) to 1600 (BLC); the symbol is fit
    to a square (meet), so one unit is 1/max(w, h) of the rendered symbol. A fixed 14-unit stroke
    was a hairline on the 800-unit icons and, on MH2's, wider than the glyph -- the whole symbol
    came out black."""
    try:
        _, _, w, h = (float(v) for v in box.replace(",", " ").split())
    except ValueError:
        w = h = 800
    return round(EDGE * max(w, h), 4)


def set_symbol(rarity, icon_svg=None):
    """The expansion symbol filled by rarity: the set's own icon when we have it (Sets.icon),
    the burst -- 'blasted' -- when we don't."""
    edge, hi = RARITY.get(rarity, RARITY["common"])
    grad = (f'<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{edge}"/>'
            f'<stop offset=".5" stop-color="{hi}"/><stop offset="1" stop-color="{edge}"/></linearGradient></defs>')
    if icon_svg:  # the icon's paths take the gradient and a thin black edge, as the printed symbol has
        box, inner = _icon_parts(icon_svg)
        inner = re.sub(r'\s(?:fill|stroke|stroke-width|paint-order)="[^"]*"', "", inner)  # the icon's own black goes
        inner = re.sub(r"<(path|polygon|rect|circle|ellipse)\b",
                       rf'<\1 fill="url(#g)" stroke="#000" stroke-width="{_edge_width(box):g}" paint-order="stroke"', inner)
        return f'<svg class="setsym" viewBox="{box}">{grad}{inner}</svg>'
    return (f'<svg class="setsym" viewBox="0 0 24 24">{grad}'
            f'<polygon points="{_burst()}" fill="url(#g)" stroke="#000" stroke-width="1"/></svg>')


def watermark_uri(icon_svg=None):
    """The symbol in flat black, as a data URI: the text box's watermark, faded by the knob."""
    if icon_svg:
        box, inner = _icon_parts(icon_svg)
    else:
        box, inner = "0 0 24 24", f'<polygon points="{_burst()}" fill="#000"/>'
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}">{inner}</svg>'
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def frame_css(knobs=None):
    """The frame's dressing knobs (a sets.Frame, a dict of some of them, or None for the defaults)
    as CSS custom properties on :root, ahead of the set's css so that can still override any."""
    import dataclasses

    from . import sets
    d = dataclasses.asdict(knobs) if dataclasses.is_dataclass(knobs) else {**dataclasses.asdict(sets.Frame()), **(knobs or {})}
    return ":root { " + " ".join(f"--{k.replace('_', '-')}: {v};" for k, v in d.items()) + " }"


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def smart(s):
    """Scryfall's straight quotes as the cards print them: ' -> ’, and " -> “ opening after a space, a bracket
    or a dash (or at the start), ” otherwise."""
    s = s.replace("'", "\u2019")
    opening = lambda m: (m.group(1) or "") + ("\u201c" if m.group(1) is not None else "\u201d")  # noqa: E731
    return re.sub(r'(^|[\s(\u2014\u2013-])"|"', opening, s)


# ability words: italic on the printed card, followed by an em dash (CR 207.2c)
ABILITY_WORDS = {
    "adamant", "addendum", "alliance", "battalion", "bloodrush", "celebration", "channel", "chroma", "cohort",
    "constellation", "converge", "corrupted", "council's dilemma", "coven", "delirium", "descend 4", "descend 8",
    "domain", "eerie", "eminence", "enrage", "fateful hour", "fathomless descent", "ferocious", "flurry", "formidable",
    "grandeur", "hellbent", "heroic", "imprint", "inspired", "join forces", "kinship", "landfall", "lieutenant",
    "magecraft", "max speed", "metalcraft", "morbid", "pack tactics", "paradox", "parley", "radiance", "raid", "rally",
    "renew", "revolt", "secret council", "spell mastery", "strive", "survival", "sweep", "tempting offer", "threshold",
    "undergrowth", "valiant", "void", "will of the council", "will of the planeswalkers",
}
ABILITY_WORD_RE = re.compile(r"^([A-Z][A-Za-z' 0-9]{2,30}?) — ")


def ability_word(p):
    """Wrap a leading ability word ("Landfall — ...") in an italic span."""
    m = ABILITY_WORD_RE.match(p)
    if m and m.group(1).lower() in ABILITY_WORDS:
        return f'<span class="ability">{m.group(1)}</span> — ' + p[m.end():]
    return p


ROMAN = r"(?:I|II|III|IV|V|VI|VII|VIII)"
CHAPTER_RE = re.compile(rf"^({ROMAN}(?:, {ROMAN})*) — ")
LOYALTY_RE = re.compile(r"^([+−\-](?:\d+|X)|0): ")  # +1, −3, −X (Chandra, Awakened Inferno), 0
LEVEL_RE = re.compile(r"^(\{[^}]+\})+: Level (\d+)$")


def layout_of(card):
    """Which frame a record wants: planeswalker, saga, class, adventure, split, battle, or normal.
    Transform and modal faces come through as normal (the back face is its own record), wearing their
    badges and what they say of the other face; a battle is a transform front that is a Battle."""
    t = card.get("type_line") or ""
    layout = card.get("layout") or "normal"
    if layout in ("split", "hint"):  # a hint is no Scryfall layout: render.render_hint makes its record
        return layout
    if layout == "split":
        return "split"
    if layout == "adventure" and card.get("card_faces"):
        return "adventure"
    if "Planeswalker" in t and card.get("loyalty") is not None:
        return "planeswalker"
    if "Battle" in t and card.get("defense") is not None:
        return "battle"
    if "Saga" in t:
        return "saga"
    if "Class" in t and "Level" in (card.get("oracle_text") or ""):
        return "class"
    return "normal"


def basic_symbol(card):
    """A basic land's one mana symbol ("{G}") from its "({T}: Add {G}.)" line, shown big in place of the text;
    None for any other card."""
    m = re.fullmatch(r"\(\{T\}: Add (\{[WUBRGC]\})\.\)", (card.get("oracle_text") or "").strip())
    return m.group(1) if card["type_line"].startswith("Basic") and m else None


def glyph_uri(uri):
    """A mana symbol's data URI with the disc dropped: the first shape under Scryfall's root group is the disc,
    the glyph's paths follow it. A design that prints the symbol bare, in the frame's colour (fullart's medallion),
    masks with this; the M15 frame never reads it. A URI that is not base64 SVG (a test's stand-in) passes as it is."""
    head, _, body = uri.partition(",")
    if head != "data:image/svg+xml;base64":
        return uri
    svg = re.sub(rb"<(circle|path)\b[^>]*/>", b"", base64.b64decode(body), count=1)
    return head + "," + base64.b64encode(svg).decode()


# a saga's chapter badge: a hexagon 14 x 17 on the spine down the column's left, light with a dark edge, the
# numeral black on it (The Restoration of Eiganjo, NEO 34)
HEXAGON = ('<svg viewBox="0 0 14 17"><path d="M7 .6 L13.4 4.6 V12.4 L7 16.4 L.6 12.4 V4.6 Z" fill="var(--bar)" '
           'stroke="#000" stroke-width=".8"/><path d="M7 2 L12.2 5.3 V11.7 L7 15 L1.8 11.7 V5.3 Z" fill="none" '
           'stroke="rgba(255,255,255,.7)" stroke-width=".7"/></svg>')


def defense_html(text):
    """A battle's defense: a twelve-point black starburst with a white edge, the number white on it, 23 across
    (Invasion of Tolvada, MOM 241)."""
    pts = " ".join(f"{11.5 + (11 if i % 2 == 0 else 8.6) * math.cos(a):.2f},{11.5 + (11 if i % 2 == 0 else 8.6) * math.sin(a):.2f}"
                   for i, a in ((i, math.pi * i / 12) for i in range(24)))
    return (f'<div class="defense"><svg viewBox="0 0 23 23"><polygon points="{pts}" fill="#141414" stroke="#fff" '
            f'stroke-width=".9" stroke-linejoin="round"/></svg><span>{esc(text)}</span></div>')


def render_text(card, symbols, flavor=None, layout="normal"):
    def syms(s):
        return re.sub(r"\{[^}]+\}", lambda m: f'<img class="sym" src="{symbols.data_uri(m.group(0))}">', esc(s))
    text = card.get("oracle_text") or ""
    # a basic land shows one big mana symbol instead of its "({T}: Add {G}.)" line
    sym = basic_symbol(card)
    if sym:
        return f'<p class="big-sym"><span class="pip"><img src="{symbols.data_uri(sym)}"></span></p>'
    paras = []
    if layout == "planeswalker":  # each loyalty ability a row: its cost in a badge (with the colon), the text; static ones plain
        for p in text.split("\n") if text else []:  # each row's text is one span, so a mana pip in it stays inline
            m = LOYALTY_RE.match(p)
            if m:
                badge = loyalty_badge(m.group(1).replace("-", "−"))
                paras.append(f'<p class="loyal">{badge}<span>{syms(smart(p[m.end():]))}</span></p>')
            else:
                paras.append(f'<p class="static"><span>{syms(ability_word(smart(p)))}</span></p>')
        return "".join(paras)
    if layout == "saga":  # the reminder line, then a row per chapter with its numerals in a badge
        for p in text.split("\n") if text else []:
            m = CHAPTER_RE.match(p)
            if m:
                nums = "".join(f"<b>{HEXAGON}<i>{n}</i></b>" for n in m.group(1).split(", "))
                paras.append(f'<p class="chapter"><span class="numeral">{nums}</span><span>{syms(p[m.end():])}</span></p>')
            elif p.startswith("("):
                paras.append(f'<p class="reminder">{syms(p)}</p>')
            else:
                paras.append(f"<p>{syms(p)}</p>")
        return "".join(paras)
    if layout == "class":  # a band per level header, its cost as symbols; the abilities under each
        for p in text.split("\n") if text else []:
            m = LEVEL_RE.match(p)
            if m:
                cost = p[:p.index(":")]
                paras.append(f'<p class="level"><span>{syms(cost)}</span><b>Level {m.group(2)}</b></p>')
            elif p.startswith("("):
                paras.append(f'<p class="reminder">{syms(p)}</p>')
            else:
                paras.append(f"<p>{syms(ability_word(p))}</p>")
        return "".join(paras)
    for p in text.split("\n") if text else []:  # a vanilla card has no rules paragraph, only its flavor
        p = ability_word(syms(smart(p)))
        p = re.sub(r"\(([^)]*)\)", r'<span class="reminder">(\1)</span>', p)
        # a run of symbols plus any trailing punctuation wraps as one unit
        p = re.sub(r'((?:<img class="sym"[^>]*>)+[.,;:]?)', r'<span class="nowrap">\1</span>', p)
        # a number closing a clause stays with its word ("amass Orcs 1.", "surveil 2."), never a line to itself
        p = re.sub(r" (\d+)(?=[.,;:)]|$)", " \\1", p)
        paras.append(f"<p>{p}</p>")
    flavor = card.get("flavor_text") if flavor is None else flavor
    if flavor:
        # Scryfall marks the non-italic spans of flavor text (card names, emphasis) with *...*
        f = re.sub(r"\*([^*]+)\*", r'<span class="upright">\1</span>', esc(smart(flavor)))
        paras.append(f'<p class="flavor">{f.replace(chr(10), "<br>")}</p>')
    return "\n".join(paras)


# the paintbrush before the artist's name: a tip and a handle, in the line's colour
BRUSH = ('<svg class="brush" viewBox="0 0 20 12">'
         '<path d="M0 4.6 L5.5 4.6 L5.5 7.4 L0 7.4 Z M5.5 6 C8 1.2 14 0.2 20 2.2 C16 6.2 12 10 5.5 6 Z"'
         ' fill="currentColor"/></svg>')


def mana(symbols, cost):
    return "".join(f'<span class="pip"><img src="{symbols.data_uri(m)}"></span>' for m in re.findall(r"\{[^}]+\}", cost or ""))


# The double-faced badge: a black tab fused to the title bar's end, a white-ringed disc in it carrying the
# face's icon. Measured off Delver of Secrets (INR 60), Tovolar's Huntmaster (MID 204) and Agadeem's Awakening
# (ZNR 90): the tab 11-38.5 x 15-40.5, the disc 19.5 across centred on (25.2, 27), the name starting at 42.3.
# Which icons a card wears is its printing's frame effect; a transform card with none takes the plain
# triangles, and its back face carries the badge at the bar's right end, where the cost would be, as every
# such printing since Eldraine does. The older families keep both badges on the left. A modal card's badge
# is a white teardrop pointing off the bar's end, its icon drawn in black on it.
DFC_FAMILIES = {  # frame effect -> (front icon, back icon, the back's badge on the right)
    "sunmoondfc": ("sun", "moon", False),
    "waxingandwaningmoondfc": ("waxing", "waning", False),
    "mooneldrazidfc": ("moon", "eldrazi", False),
    "compasslanddfc": ("compass", "land", False),
    "originpwdfc": ("spark", "planeswalker", False),
    "fandfc": ("fan", "shell", False),
}
GENERIC_DFC = ("up", "down", True)
MODAL_DFC = ("modal-front", "modal-back", False)

# the icons, white in a 20 x 20 box whose disc is centred on (10, 10); the modal pair black in the teardrop's
# 21 x 15 box, its disc centred on (12.5, 7.5)
DFC_ICONS = {
    "up": '<path d="M10 5.5 L15.1 13.5 H4.9 Z"/>',
    "down": '<path d="M10 14.5 L15.1 6.5 H4.9 Z"/>',
    # the sun: a disc inside a ring whose twelve teeth point in at it
    "sun": ('<circle cx="10" cy="10" r="4.2"/><circle cx="10" cy="10" r="6.7" fill="none" stroke="#fff" stroke-width="1.2"/>'
            + "".join(f'<path d="M{10 + 6.4 * math.cos(a - .14):.2f} {10 + 6.4 * math.sin(a - .14):.2f} '
                      f'L{10 + 4.9 * math.cos(a):.2f} {10 + 4.9 * math.sin(a):.2f} '
                      f'L{10 + 6.4 * math.cos(a + .14):.2f} {10 + 6.4 * math.sin(a + .14):.2f} Z"/>'
                      for a in (math.pi * i / 6 for i in range(12)))),
    "moon": '<path d="M12.2 3.3 A6.9 6.9 0 1 0 12.2 16.7 A5.4 5.4 0 1 1 12.2 3.3 Z"/>',
    "waxing": '<path d="M7.8 3.3 A6.9 6.9 0 1 1 7.8 16.7 A5.4 5.4 0 1 0 7.8 3.3 Z"/>',
    "waning": '<path d="M12.2 3.3 A6.9 6.9 0 1 0 12.2 16.7 A5.4 5.4 0 1 1 12.2 3.3 Z"/>',
    "eldrazi": ('<circle cx="10" cy="10" r="6.6" fill="none" stroke="#fff" stroke-width="1.3"/>'
                '<circle cx="10" cy="10" r="1.6"/>'
                + "".join(f'<path d="M10 10 L{10 + 6.6 * math.cos(a):.2f} {10 + 6.6 * math.sin(a):.2f}"'
                          f' stroke="#fff" stroke-width="1.3"/>' for a in (-math.pi / 2, math.pi / 6, 5 * math.pi / 6))),
    "compass": '<path d="M10 2.6 L11.7 8.3 L17.4 10 L11.7 11.7 L10 17.4 L8.3 11.7 L2.6 10 L8.3 8.3 Z"/>',
    "land": '<path d="M3 15 L8 7.4 L11 11.4 L13.4 8.6 L17 15 Z"/>',
    # Origins' spark: a dome over a drop
    "spark": '<path d="M3.6 9.2 A6.4 6.4 0 0 1 16.4 9.2 L10 16.4 Z"/>',
    "planeswalker": '<path d="M3.4 15.6 L4 9.4 L5.9 12.2 L7 6.4 L8.6 10.6 L10 2.8 L11.4 10.6 L13 6.4 L14.1 12.2 L16 9.4 L16.6 15.6 Z"/>',
    "fan": ('<path d="M10 16.2 L4.6 5.4 A6.9 6.9 0 0 1 15.4 5.4 Z"/>'
            '<path d="M10 16.2 L7.2 4.4 M10 16.2 L10 3.1 M10 16.2 L12.8 4.4" stroke="#000" stroke-width=".8"/>'),
    "shell": ('<path d="M10 16.4 L3.2 8.6 A7.6 7.6 0 0 1 16.8 8.6 Z"/>'
              '<path d="M10 16.4 L5 6 M10 16.4 L10 2.6 M10 16.4 L15 6" stroke="#000" stroke-width=".8"/>'),
    "modal-front": '<path d="M12.5 4.1 L16.4 10.9 H8.6 Z"/>',
    "modal-back": '<path d="M7 10.3 H12.2 L9.6 5.2 Z M12.8 4.7 H18 L15.4 9.8 Z"/>',
}
TEARDROP = "M0 7.5 L8 1.5 A7.5 7.5 0 1 1 8 13.5 Z"


def dfc_family(card):
    """(front icon, back icon, back badge on the right) for a double-faced card, None for any other."""
    layout = card.get("layout")
    if layout == "modal_dfc":
        return MODAL_DFC
    if layout != "transform":
        return None
    for effect in card.get("frame_effects") or []:
        if effect in DFC_FAMILIES:
            return DFC_FAMILIES[effect]
    return GENERIC_DFC


def badge_side(card):
    """Which end of the title bar a face's badge sits at: "left", "right", or None for a single-faced card."""
    fam = dfc_family(card)
    if not fam:
        return None
    return "right" if card.get("face_index", 0) == 1 and fam[2] else "left"


def badge_html(card):
    """The double-faced badge for a face, "" for a single-faced card (template.html .badge)."""
    fam = dfc_family(card)
    if not fam:
        return ""
    icon = fam[card.get("face_index", 0)]
    if icon.startswith("modal"):
        svg = (f'<svg viewBox="0 0 21 15"><path d="{TEARDROP}" fill="#fff" stroke="#000" stroke-width=".7"/>'
               f'<g fill="#000">{DFC_ICONS[icon]}</g></svg>')
        return f'<div class="badge modal {badge_side(card)}">{svg}</div>'
    svg = (f'<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="9.3" fill="#000" stroke="#fff" stroke-width="1"/>'
           f'<g fill="#fff">{DFC_ICONS[icon]}</g></svg>')
    return f'<div class="badge {badge_side(card)}">{svg}</div>'


# the colour indicator: the disc before a back face's type line that says what colour a card with no mana cost
# is, 7 across at x 16.5-23.5 (Delver's back, INR 60), each colour its pinline's hue, a pie of them for more
def indicator_html(card):
    cols = [c for c in (card.get("color_indicator") or []) if c in FRAMES]
    if not cols:
        return ""
    if len(cols) == 1:
        fill = FRAMES[cols[0]][5]
    else:
        step = 100 / len(cols)
        fill = "conic-gradient(from -90deg, " + ", ".join(
            f"{FRAMES[c][5]} {i * step:.1f}% {(i + 1) * step:.1f}%" for i, c in enumerate(cols)) + ")"
    return f'<span class="ci" style="background: {fill}"></span>'


def type_word(type_line):
    """What a modal card's foot strip calls the other face: the last word of its type line (Land, Artifact,
    the Warlock of "Legendary Creature — Human Warlock")."""
    return (type_line or "").split()[-1] if type_line else ""


def mana_line(face):
    """The one line of a land's text that makes mana ("{T}: Add {B}."), None for any other face."""
    for line in (face.get("oracle_text") or "").split("\n"):
        if re.match(r"\{T\}: Add ", line):
            return line
    return None


def strip_colours(face):
    """The modal foot strip's colours for the face it names: (fill, ink). The front's strip takes the back's
    frame colour and letters in white; the back's takes the front's text-box tint and letters in black
    (Agadeem's Awakening and Birgi, ZNR 90 and KHM 123, and the Pathways). A land or colourless back
    gives a dark grey strip."""
    kind = land_tint(face) or frame_kind(face)
    if face.get("face_index", 0) == 1:
        return ("#4c4a46", "#fff") if kind in ("land", "C", "artifact") else (FRAMES[kind][0], "#000" if kind == "W" else "#fff")
    return (FRAMES[kind][4], "#000")


def strip_html(card, other, symbols):
    """The foot strip of a modal double-faced card: the other face's type word and its mana cost, or a land's
    mana line, in a bar pointed at both ends at the text box's foot (template.html .strip). Measured off ZNR 90
    and KHM 123: 16.5-116.5 x 310-322.5, a solid triangle inside its left point."""
    fill, ink = strip_colours(other)
    line = mana_line(other) if "Land" in (other.get("type_line") or "") else None
    if line:
        body = re.sub(r"\{[^}]+\}", lambda m: f'<img class="sym" src="{symbols.data_uri(m.group(0))}">', esc(line))
        right = f'<span class="line">{body}</span>'
    else:
        right = f'<span class="cost">{mana(symbols, other.get("mana_cost"))}</span>'
    shade = "light" if ink == "#000" else "dark"
    return (f'<div class="strip {shade}" style="--strip: {fill}; --strip-ink: {ink}"><div class="fill"></div>'
            f'<span class="notch"></span><b>{esc(type_word(other.get("type_line")))}</b>{right}</div>')


def ghost_html(card, other):
    """A transform front's small grey note of its back's power and toughness, at the text box's foot beside
    the P/T plate, the box's edge pointing out around it (Delver of Secrets, INR 60; a saga's at its column's
    foot, in the plain column): "" for any other face."""
    if (card.get("layout") != "transform" or card.get("face_index", 0) != 0 or not other
            or other.get("power") is None):
        return ""
    return f'<div class="ghost-tab"></div><div class="ghost-pt">{esc(other["power"])}/{esc(other["toughness"])}</div>'


# the pinline plate: the normal frame's four elements' pinlines, painted before them (template.html .pinlines),
# and first of all the legendary crown's tongues (shown only under a crown), so their halo lies under the rest
PINLINES = "".join(f'<div class="pinlines {layer}">'
                   + "".join(f'<div class="pinline pl-{e}"></div>' for e in ("crown", "title", "art", "type", "text"))
                   + "</div>" for layer in ("shade", "light"))
# ... and with the point the text box's edge makes around a ghost P/T (template.html .pl-tab)
PINLINES_TAB = PINLINES.replace('<div class="pinline pl-text"></div>', '<div class="pinline pl-text"></div>'
                                '<div class="pinline pl-tab"></div>')


def body_html(card, symbols, layout, flavor, pt_html, other_face=None, crown="", set_icon=None):
    """The markup inside .card for a layout: the bars, the art window, the text box and its
    companions. Split builds two half cards; battle and split lie sideways (the .turn box). A
    double-faced card's face carries its badge, a back face its colour indicator, and what it says of
    the other face: a modal card's foot strip, a transform front's ghost of its back's P/T."""
    badge = badge_html(card)
    def title(c):
        return (f'<div class="bar titlebar"><span class="name">{esc(smart(c["name"]))}</span>'
                f'<span class="cost">{mana(symbols, c.get("mana_cost"))}</span></div>')

    def typebar(c):
        symbol = set_symbol(card["rarity"], set_icon)
        return (f'<div class="bar typebar">{indicator_html(c)}<span class="type">{esc(c["type_line"])}</span>'
                f'{symbol}</div>')

    other = ""
    if other_face and card.get("layout") == "modal_dfc":
        other = strip_html(card, other_face, symbols)
    ghost = ghost_html(card, other_face)
    if layout == "split":
        halves = []
        for f in card["card_faces"][:2]:
            halves.append(f'<div class="half"><div class="frame"></div>{title(f)}<div class="art"></div>{typebar(f)}'
                          f'<div class="textbox">{render_text(f, symbols)}</div></div>')
        return f'<div class="turn">{"".join(halves)}</div>'
    if layout == "battle":  # the landscape card: the bars and the art the full width, stacked, the shield bottom right
        return (f'<div class="turn"><div class="frame"></div>{badge}{title(card)}<div class="art"></div>{typebar(card)}'
                f'<div class="textbox" id="text">{render_text(card, symbols, flavor)}</div>'
                f'{defense_html(str(card.get("defense")))}</div>')
    if layout == "adventure":
        main, adv = card["card_faces"][0], card["card_faces"][1]
        box = (f'<div class="textbox adventure" id="text"><div class="adv">'
               f'<div class="adv-title"><span>{esc(adv["name"])}</span>'
               f'<span class="cost">{mana(symbols, adv.get("mana_cost"))}</span></div>'
               f'<div class="adv-type">{esc(adv["type_line"])}</div>'
               f'<div class="adv-text">{render_text(adv, symbols)}</div></div>'
               f'<div class="main">{render_text(main, symbols, flavor)}</div></div>')
        return f'{title(main)}<div class="art"></div>{typebar(main)}{box}{pt_html}'
    text = render_text(card, symbols, flavor, layout)
    if layout == "planeswalker":  # the box's black outline is a plate of its own under it (template.html .pw-line)
        return (f'{PINLINES}{crown}{badge}{title(card)}<div class="art"></div>{typebar(card)}{LOYALTY_DEFS}'
                f'<div class="pw-line"></div><div class="textbox rows{loyalty_rows(card)}" id="text">{text}</div>'
                f'{loyalty_box(str(card.get("loyalty")))}')
    if layout == "hint":  # card["hint"]: {"columns": [(heading, note, names)], "note": a line under them}
        h = card["hint"]
        cols = "".join(f'<div><h4>{esc(head)}<small>{esc(note)}</small></h4><ul>'
                       + "".join(f"<li>{esc(smart(n))}</li>" for n in names) + "</ul></div>"
                       for head, note, names in h["columns"])
        foot = f'<p class="foot">{esc(smart(h["note"]))}</p>' if h.get("note") else ""
        return (f'{PINLINES}{title(card)}<div class="art"></div>{typebar(card)}'
                f'<div class="textbox" id="text"><div class="swap">{cols}</div>{foot}</div>')
    if layout in ("saga", "class"):
        return (f'{badge}{title(card)}<div class="art"></div><div class="textbox" id="text">{text}</div>'
                f'{typebar(card)}{ghost}')
    cls = "has-pt" if pt_html else ""
    # a basic's text box carries its symbol's glyph alone as a css variable (glyph_uri), for a design's use
    sym = basic_symbol(card)
    glyph = f' style="--glyph: url({glyph_uri(symbols.data_uri(sym))})"' if sym else ""
    return (f'{PINLINES_TAB if ghost else PINLINES}{crown}{badge}{title(card)}<div class="art"></div>{typebar(card)}'
            f'<div class="textbox {cls}" id="text"{glyph}>{text}</div>{other}{ghost}{pt_html}')


# The security stamp at the foot of the text box, by Scryfall's security_stamp: the holofoil oval of every rare and
# mythic since M15 (oval), Universes Beyond's triangle at every rarity, the Un-sets' acorn in the oval's bite, the
# Signature Spellbooks' circle; a heart stamp takes the oval's place. Arena's stamp is a digital marking and a paper
# card has none. A rare or mythic whose printing predates the stamp (no field) still takes the oval: the card is
# drawn in the M15 frame, where a rare has one.
STAMPS = {"oval": "oval", "triangle": "triangle", "acorn": "acorn", "circle": "circle", "heart": "oval", "arena": None}


def stamp_kind(card):
    """Which security stamp a card's foot carries: a key of STAMPS' values, or None."""
    s = card.get("security_stamp")
    if s in STAMPS:
        return STAMPS[s]
    return "oval" if card.get("rarity") in ("rare", "mythic") else None


# the acorn, drawn in a 12 x 12 box: a domed cap over a rounded nut, the stalk on top
ACORN = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
         '<path d="M6 .4 Q6.9 1.2 6.3 2.2" fill="none" stroke="#dcdcdc" stroke-width=".8" stroke-linecap="round"/>'
         '<path d="M1.6 5.6 Q6 1.2 10.4 5.6 Q6 6.8 1.6 5.6 Z" fill="#e6e6e6"/>'
         '<path d="M2.4 5.9 Q6 7 9.6 5.9 Q9.2 10 6 11.6 Q2.8 10 2.4 5.9 Z" fill="#bdbdbd"/></svg>')


def stamp_html(kind):
    """The stamp element for a kind, "" for none."""
    if not kind:
        return ""
    inner = f'<img src="data:image/svg+xml;base64,{base64.b64encode(ACORN.encode()).decode()}" alt="">' if kind == "acorn" else ""
    return f'<div class="stamp {kind}">{inner}</div>'


def collector_number(card):
    """The number as the card prints it: three digits for a plain number, as-is for A1 or 12★."""
    n = card["collector_number"]
    return f"{int(n):03d}" if n.isdigit() else esc(n)


def build_html(card, *, symbols, art_url, theme="wizards", fonts_css="", set_size=None, set_icon=None,
               flavor=None, art_filter=None, set_css="", frame_vars=None, maker="", year="", other_face=None,
               design="m15"):
    """The whole page for one card. `art_url` is the file:// URL of the image to show;
    `fonts_css` the @font-face rules for local faces (frame.local_fonts); `set_size` and `set_icon`
    the card's own set's printed size and expansion symbol SVG (frame.Sets), unknown when None;
    `frame_vars` the frame knobs as css (frame_css), the defaults when None; `other_face` the
    record of a double-faced card's other side, named at the foot of the text box; `design` a key
    of DESIGNS (resolved already: sets.SetFile.design_of)."""
    title, body = THEMES[theme]
    if design not in DESIGNS:
        raise ValueError(f"no frame design {design!r}; one of {', '.join(DESIGNS)}")
    if layout_of(card) in M15_LAYOUTS:
        design = "m15"
    kind = frame_kind(card)
    frame, frame_dark, bar, bar_edge, box, pinline = FRAMES[kind]
    tint = land_tint(card)
    if tint:  # measured off Boseiju (NEO): bar #c2cacc and box #bececa against green's #b8cdc3 / #d3e5da
        _, _, tbar, bar_edge, tbox, pinline = FRAMES[tint]
        bar, box = mix(tbar, "#ccc9c9", 0.5), mix(tbox, "#adb4b4", 0.5)
    pair = frame_pair(card)
    frame_b, box_b, pinline_b, kind_b = frame, box, pinline, kind  # the right-hand colour: the left's, off a pair
    if pair:
        a, b = pair
        bar, bar_edge, pinline, pinline_b = PAIR_BAR, mix(FRAMES[a][3], FRAMES[b][3], 0.5), FRAMES[a][5], FRAMES[b][5]
        if kind == "land":
            box, box_b = DUAL_BOX[a], DUAL_BOX[b]
        else:  # a hybrid spell: the band itself blends, its two textures cross-fading
            kind, kind_b = a, b
            frame, frame_b, box, box_b = FRAMES[a][0], FRAMES[b][0], FRAMES[a][4], FRAMES[b][4]
            frame_dark = mix(FRAMES[a][1], FRAMES[b][1], 0.5)
    ink = "#000"
    if dark_back(card) and not pair:
        bar, box, ink = BACK[tint or kind]
    rarity = card["rarity"]
    rarity_hi = RARITY[rarity][1] if rarity in ("uncommon", "rare", "mythic") else "transparent"
    layout = layout_of(card)
    # a planeswalker with four rows or more gets the tall text box, the type bar and the box 23.5 higher and the
    # art that much shorter (measured on Jace, the Mind Sculptor A25 62, Gideon Blackblade WAR 13 and Chandra,
    # Awakened Inferno M20 127, against the three-row Chandra, Flameshaper, Karn and Teferi)
    tall = layout == "planeswalker" and loyalty_rows(card) >= 4
    pt = pt_plate(f'{card["power"]}/{card["toughness"]}', design) if card.get("power") is not None else ""
    legendary = "legendary" in (card.get("frame_effects") or []) or card["type_line"].startswith("Legendary")
    # the collector line carried through from the printed card: its number and set in a wide sans, the
    # artist in the title face as small caps after a brush; the studio's credit on the right, in the rules
    # serif, where the real cards put the year and the publisher
    # the credit line drops to the bottom line beside a P/T box, and beside a planeswalker's loyalty shield
    footer_cls = " has-pt" if pt or layout == "planeswalker" else ""
    footer = (f'<div class="footer{footer_cls}"><span class="collector">'
              f'<b>{collector_number(card)}/{f"{set_size:03d}" if isinstance(set_size, int) else "?"} '
              f'{card["rarity"][0].upper()}</b><br>'
              f'{esc(card["set"].upper())} • {esc(card.get("lang", "en").upper())} '
              f'{BRUSH}<span class="artist">{esc(card["artist"])}</span></span>'
              f'<span class="credit">{year} · {esc(maker)}</span></div>')
    turned = layout in ("split", "battle")  # sideways: no crown; the stamp and the footer sit in the portrait foot
    stamp = stamp_kind(card)
    side = badge_side(card)
    tpl = string.Template((PKG / "template.html").read_text())
    return tpl.substitute(
        font_link=font_link(title + body), local_fonts=fonts_css,
        title_font=stack(title), body_font=stack(body),
        frame=frame, frame_dark=frame_dark, bar=bar, bar_edge=bar_edge, box=box, pinline=pinline, bar_ink=ink,
        frame_b=frame_b, box_b=box_b, pinline_b=pinline_b,
        noise=NOISE_URI, texture=texture_uri(kind), texture_b=texture_uri(kind_b), set_css=set_css,
        legendary=" legendary" if legendary and not turned else "",
        pair=(" pair hybrid" if kind_b != kind else " pair") if pair else "",
        frame_vars=frame_vars or frame_css(),
        design=f" design-{design} rarity-{rarity} kind-{frame_kind(card)}", design_css=design_css(design),
        watermark=watermark_uri(set_icon), rarity_hi=rarity_hi,
        layout=layout + (" tall" if tall else "") + (f" badge-{side}" if side else "")
        + (" modal" if card.get("layout") == "modal_dfc" and other_face else "")
        + (" ghosted" if ghost_html(card, other_face) else "") + (" back" if dark_back(card) else ""),
        stamp=stamp_html(stamp), stamped=f" stamped stamp-{stamp}" if stamp else "",
        body=body_html(card, symbols, layout, flavor, pt, other_face,
                       crown=crown_html() if legendary and not turned else "", set_icon=set_icon),
        footer=footer,
        art=art_url, art_filter=art_filter or "none",
    )
