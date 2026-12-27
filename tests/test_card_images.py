import json
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def png(width, height):
    """A plain red PNG, so the tests need no image library."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = (b"\0" + b"\xff\0\0" * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def jpeg_size(path):
    data = path.read_bytes()
    position = 2
    while True:
        marker, length = struct.unpack(">HH", data[position:position + 4])
        if marker in (0xFFC0, 0xFFC2):
            height, width = struct.unpack(">HH", data[position + 5:position + 9])
            return width, height
        position += 2 + length


class CardImageTest(unittest.TestCase):
    """layouts/_partials/card-image.html makes one 480x320 picture per post."""

    def build_site(self, params):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        site = Path(temporary.name)
        (site / "assets" / "news").mkdir(parents=True)
        (site / "content").mkdir()
        (site / "layouts" / "_partials").mkdir(parents=True)
        (site / "hugo.toml").write_text('baseURL = "https://example.test/"\n', encoding="utf-8")
        (site / "layouts" / "page.html").write_text('{{ partial "card-image.html" . }}', encoding="utf-8")
        shutil.copy(ROOT / "layouts" / "_partials" / "card-image.html", site / "layouts" / "_partials")
        for name, size in {"wide": (1001, 253), "tall": (640, 801), "small": (301, 95)}.items():
            (site / "assets" / "news" / f"{name}.png").write_bytes(png(*size))
        (site / "content" / "post.md").write_text(json.dumps({"title": "Post", **params}), encoding="utf-8")
        result = subprocess.run(["hugo", "--source", str(site)], capture_output=True, text=True, timeout=60)
        return site / "public", result

    def test_every_shape_becomes_the_same_size(self):
        for card in ({"image": "news/wide.png"},
                     {"image": "news/tall.png"},
                     {"image": "news/wide.png", "background": "#ffffff"},
                     {"image": "news/tall.png", "background": "#b01e1f"},
                     {"image": "news/small.png", "background": "#ffffff"},
                     {"image": "news/tall.png", "crop": "600x400 Top"}):
            with self.subTest(card=card):
                public, result = self.build_site({"card": card})
                self.assertEqual(result.returncode, 0, result.stderr)
                html = (public / "post" / "index.html").read_text(encoding="utf-8")
                source = re.search(r'src="([^"]+)" width="480" height="320" alt=""', html).group(1)
                self.assertEqual(jpeg_size(public / source.lstrip("/")), (480, 320))

    def test_missing_image_stops_the_build(self):
        _, result = self.build_site({"card": {"image": "news/typo.png"}})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("news/typo.png", result.stdout + result.stderr)

    def test_without_card_uses_featured_image(self):
        public, _ = self.build_site({"featured_image": "/photo.jpg"})
        self.assertIn('src="/photo.jpg"', (public / "post" / "index.html").read_text(encoding="utf-8"))

    def test_every_news_original_is_used(self):
        fronts = [json.JSONDecoder().raw_decode(text)[0] for text in
                  (path.read_text(encoding="utf-8") for path in (ROOT / "content" / "posts").glob("*.md"))
                  if text.startswith("{")]
        used = {front["card"]["image"] for front in fronts if "card" in front}
        stored = {f"news/{path.name}" for path in (ROOT / "assets" / "news").iterdir()}
        self.assertEqual(stored - used, set())


if __name__ == "__main__":
    unittest.main()
