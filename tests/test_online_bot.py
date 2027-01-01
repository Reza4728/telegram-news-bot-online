import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location(
    "online_bot", pathlib.Path(__file__).parent.parent / "online_bot.py")
bot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bot)

SAMPLE_FEED = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item><title>\xd9\x85\xd8\xb0\xd8\xa7\xda\xa9\xd8\xb1\xd8\xa7\xd8\xaa \xd8\xa7\xdb\x8c\xd8\xb1\xd8\xa7\xd9\x86</title>
<link>https://example.com/1</link>
<description>\xd8\xaa\xd9\x88\xd8\xb6\xdb\x8c\xd8\xad \xd8\xae\xd8\xa8\xd8\xb1</description>
<pubDate>Thu, 01 Jan 2027 08:00:00 +0330</pubDate></item>
</channel></rss>"""


def test_parse_feed():
    items = bot.parse_feed(SAMPLE_FEED, "تست")
    assert len(items) == 1
    assert items[0]["link"] == "https://example.com/1"
    assert items[0]["source"] == "تست"


def test_prefilter():
    assert bot.passes_prefilter({"title": "مذاکرات ایران و آمریکا", "description": ""})
    assert not bot.passes_prefilter({"title": "پیروزی تیم فوتبال", "description": ""})


def test_near_duplicate():
    assert bot.titles_similar("توافق آتش‌بس میان ایران و آمریکا امضا شد",
                              "توافق آتش‌بس میان ایران و آمریکا امضا گردید")


def test_publishing_enabled_by_default():
    assert bot.DRY_RUN is False


def test_parse_model_json_gate():
    publish, importance, *_ = bot.parse_model_json(
        '{"publish": true, "importance": 3, "category": "x",'
        ' "title_fa": "t", "summary": "s"}')
    assert publish is False


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all tests passed")
