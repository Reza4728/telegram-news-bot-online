import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location(
    "online_bot", pathlib.Path(__file__).parent.parent / "online_bot.py")
bot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bot)

SAMPLE_SITE = """<html><body>
<a href="/news/123/title">مذاکرات ایران و آمریکا در تهران آغاز شد</a>
<a href="/about">درباره ما</a>
</body></html>"""


def test_parse_site():
    items = bot.parse_site(SAMPLE_SITE, "تست", "https://example.com/", r"/news/\d+/")
    assert len(items) == 1
    assert items[0]["link"] == "https://example.com/news/123/title"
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
