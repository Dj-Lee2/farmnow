import xml.etree.ElementTree as ET

from farmnow.build import write_seo_files


def test_sitemap_and_robots(tmp_path):
    (tmp_path / "index.html").write_text("<html><head><title>x</title></head></html>", encoding="utf-8")
    (tmp_path / "news.html").write_text("<html><head></head></html>", encoding="utf-8")
    (tmp_path / "n-abc123.html").write_text("<html><head></head></html>", encoding="utf-8")
    (tmp_path / "n-old999.html").write_text('<html><head><meta name="robots" content="noindex"></head></html>', encoding="utf-8")
    (tmp_path / "alerts.html").write_text('<!doctype html><meta name="robots" content="noindex"><meta http-equiv="refresh" content="0;url=./news">', encoding="utf-8")
    (tmp_path / "404.html").write_text("<html></html>", encoding="utf-8")
    n = write_seo_files(tmp_path, "https://farmnow.tech")
    locs = [e.text for e in ET.parse(tmp_path / "sitemap.xml").getroot().iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert n == 3
    assert locs == ["https://farmnow.tech/", "https://farmnow.tech/news", "https://farmnow.tech/n-abc123"]
    robots = (tmp_path / "robots.txt").read_text(encoding="utf-8")
    assert "Sitemap: https://farmnow.tech/sitemap.xml" in robots and "Disallow: /\n" not in robots


def test_no_base_url_writes_nothing(tmp_path):
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    assert write_seo_files(tmp_path, "") == 0
    assert not (tmp_path / "sitemap.xml").exists()
