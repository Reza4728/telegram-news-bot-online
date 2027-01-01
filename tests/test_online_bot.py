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




def test_parse_rates():
    page = "".join(
        f'<tr data-market-nameslug="{slug}" data-price="{price}"></tr>'
        for slug, price in [("price_dollar_rl", "2,949,400"),
                            ("price_eur", "3,155,600"),
                            ("geram18", "253,308,000"),
                            ("sekee", "2,556,950,000")])
    rates = bot.parse_rates(page)
    assert rates["دلار آمریکا"] == 2949400
    assert len(rates) == 4


def test_parse_proxy_and_vpn():
    text = ("https://t.me/proxy?server=1.2.3.4&port=443&secret=abcd1234\n"
            "not a proxy\n")
    assert len(bot.parse_proxy_links(text)) == 1
    configs = "vless://uuid@host:443?security=tls#name\nvmess://abc\njunk\n"
    assert len(bot.parse_vpn_configs(configs)) == 2


def test_scheduled_jobs_once_per_day(monkeypatch=None):
    calls = []
    original = bot.rates_job
    bot.rates_job = lambda: calls.append(1)
    try:
        state = {"jobs": {}, "daily": {"summaries": []}}
        # Force a time after all slots by patching now_tehran.
        import datetime as _dt
        real = bot.now_tehran
        bot.now_tehran = lambda: _dt.datetime(2027, 1, 1, 20, 30,
                                              tzinfo=bot.TEHRAN)
        try:
            bot.scheduled_jobs(state)
            bot.scheduled_jobs(state)
        finally:
            bot.now_tehran = real
    finally:
        bot.rates_job = original
    assert len(calls) == 1  # 20:00 slot once; stale 09/14 slots skipped


def test_source_diversity_rotation():
    by_source = {s: [({"source": s, "title": f"{s}-{i}"}, f"{s}{i}")
                     for i in range(3)]
                 for s in ("خبرآنلاین", "ایلنا", "رادیو فردا")}
    first = bot.interleave_candidates(by_source, offset=0)
    # First Gemini slots go to different sources, not all Khabar Online.
    assert [a["source"] for a, _ in first[:3]] == ["خبرآنلاین", "ایلنا", "رادیو فردا"]
    # Next half-hour slot starts from the next source.
    second = bot.interleave_candidates(by_source, offset=1)
    assert second[0][0]["source"] == "ایلنا"
    assert len(first) == 9


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all tests passed")
