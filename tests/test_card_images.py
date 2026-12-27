import hashlib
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
    """A PNG, left half red and right half blue, so the tests need no image library."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    left = width // 2
    rows = (b"\0" + b"\xff\0\0" * left + b"\0\0\xff" * (width - left)) * height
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


def with_orientation(jpeg, value):
    """The JPEG with an EXIF tag that says how to turn it, as phones write."""
    tiff = b"MM\0*" + struct.pack(">IHHHIHHI", 8, 1, 0x0112, 3, 1, value, 0, 0)
    exif = b"Exif\0\0" + tiff
    return jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + jpeg[2:]


def unused_originals(root):
    """Pictures in assets/news/ that no post names, in any front matter format."""
    posts = "".join(path.read_text(encoding="utf-8") for path in (root / "content" / "posts").glob("*.md"))
    return [path.name for path in (root / "assets" / "news").iterdir() if f"news/{path.name}" not in posts]


class CardImageTest(unittest.TestCase):
    """layouts/_partials/card-image.html makes one 480x320 picture per post."""

    def build_site(self, params, originals=None):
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
        for name, data in (originals or {}).items():
            (site / "assets" / "news" / name).write_bytes(data)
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

    def test_sideways_phone_photos_are_turned_upright(self):
        def card_picture(photo=None):
            # On a background, so the first picture keeps both colours.
            card = {"image": "news/photo.jpg"} if photo else {"image": "news/wide.png", "background": "#ffffff"}
            public, result = self.build_site({"card": card}, {"photo.jpg": photo} if photo else {})
            self.assertEqual(result.returncode, 0, result.stderr)
            html = (public / "post" / "index.html").read_text(encoding="utf-8")
            return (public / re.search(r'src="/([^"]+)"', html).group(1)).read_bytes()

        photo = card_picture()  # a JPEG, made from a PNG by Hugo
        normal = card_picture(with_orientation(photo, 1))
        self.assertEqual(normal, card_picture(photo))
        for value in (3, 6, 8):
            with self.subTest(orientation=value):
                self.assertNotEqual(normal, card_picture(with_orientation(photo, value)))

    def test_missing_image_stops_the_build(self):
        _, result = self.build_site({"card": {"image": "news/typo.png"}})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("news/typo.png", result.stdout + result.stderr)

    def test_without_card_uses_featured_image(self):
        public, _ = self.build_site({"featured_image": "/photo.jpg"})
        self.assertIn('src="/photo.jpg"', (public / "post" / "index.html").read_text(encoding="utf-8"))

    def test_every_news_original_is_used(self):
        self.assertEqual(unused_originals(ROOT), [])

    def test_originals_named_in_yaml_posts_count_as_used(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "assets" / "news").mkdir(parents=True)
            (root / "content" / "posts").mkdir(parents=True)
            (root / "assets" / "news" / "my-post.jpg").touch()
            (root / "assets" / "news" / "forgotten.jpg").touch()
            (root / "content" / "posts" / "my-post.md").write_text(
                "---\ntitle: My post\ncard:\n  image: news/my-post.jpg\n---\nText.\n", encoding="utf-8")
            self.assertEqual(unused_originals(root), ["forgotten.jpg"])

    def test_article_cards_use_the_card_picture(self):
        """The league pages' article lists and the single article card."""
        with tempfile.TemporaryDirectory() as temporary:
            site = Path(temporary)
            for folder in ("assets/news", "content/posts", "data", "layouts/_partials", "layouts/_shortcodes"):
                (site / folder).mkdir(parents=True)
            (site / "hugo.toml").write_text('baseURL = "https://example.test/"\n', encoding="utf-8")
            (site / "layouts" / "page.html").write_text("{{ .Content }}", encoding="utf-8")
            for path in ("_partials/card-image.html", "_shortcodes/latest-posts.html", "_shortcodes/gs-article.html"):
                shutil.copy(ROOT / "layouts" / path, site / "layouts" / path)
            (site / "assets" / "news" / "wide.png").write_bytes(png(1001, 253))
            for name in ("saved", "new"):
                (site / "content" / "posts" / f"{name}.md").write_text(
                    f"---\ntitle: {name}\ndate: 2026-01-01T12:00:00\ncategories: [soccer]\n"
                    "card:\n  image: news/wide.png\n---\nText.\n", encoding="utf-8")
            saved = {"content_hash": hashlib.md5(b"Text.\n").hexdigest(), "title": "saved",
                     "date": "2026-01-01T12:00:00", "image": "", "author": "",
                     "html": '<li><div class="wp-block-latest-posts__featured-image alignright">'
                             '<img src="/old-300x75.png"></div><b>Saved card</b></li>'}
            (site / "data" / "latest-posts.json").write_text(json.dumps({"soccer": {
                "limit": 5, "excerpt_words": 5, "classes": "", "items": {"/posts/saved/": saved}}}), encoding="utf-8")
            (site / "data" / "wordpress-posts.json").write_text("{}", encoding="utf-8")
            (site / "content" / "soccer.md").write_text('---\ntitle: Soccer\n---\n{{< latest-posts category="soccer" >}}', encoding="utf-8")
            (site / "content" / "teach.md").write_text('---\ntitle: Teach\n---\n{{< gs-article path="/posts/new" >}}', encoding="utf-8")
            result = subprocess.run(["hugo", "--source", str(site)], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            soccer = (site / "public" / "soccer" / "index.html").read_text(encoding="utf-8")
            self.assertIn("Saved card", soccer)
            self.assertNotIn("old-300x75", soccer)
            self.assertEqual(soccer.count('width="480" height="320"'), 2)
            teach = (site / "public" / "teach" / "index.html").read_text(encoding="utf-8")
            self.assertEqual(teach.count('width="480" height="320"'), 1)


if __name__ == "__main__":
    unittest.main()
