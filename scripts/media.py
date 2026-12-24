"""Resolve public links with the chosen site or prepare a local recording."""
import argparse
import os
import json
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit


def run(*args):
    return subprocess.check_output(list(map(str, args)), text=True).strip()


def probe(path):
    return json.loads(run("ffprobe", "-v", "error", "-show_entries",
                          "format=duration:stream=codec_type,duration", "-of", "json", path))


def prepare(path, out, expected=None):
    data = probe(path)
    seconds = float(data["format"]["duration"])
    audio = next(s for s in data["streams"] if s["codec_type"] == "audio")
    if expected and abs(seconds - expected) > max(3, expected * .005):
        raise ValueError("Duration mismatch")
    if float(audio.get("duration", seconds)) < seconds - 3:
        raise ValueError("Short audio")
    run("ffmpeg", "-v", "error", "-xerror", "-nostdin", "-n", "-i", path,
        "-map", "0:a:0", "-ar", 16000, "-ac", 1, "-b:a", "48k", out)
    if abs(float(probe(out)["format"]["duration"]) - seconds) > 3:
        raise ValueError("Incomplete audio")
    return seconds


def resolve(url, site):
    from playwright.sync_api import sync_playwright
    ig = site == "SaveInTa"
    page = "https://saveinta.com/zh-cn" if ig else "https://parsedock.kitt.tools/youtube"
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="msedge")
        except Exception:
            browser = p.chromium.launch()
        tab = browser.new_page()
        results = []

        def response(r):
            if r.url.startswith("https://api.parsedock.kitt.tools/v1/jobs/") and r.ok:
                try:
                    item = r.json().get("result")
                    if item:
                        results.append(item)
                except Exception:
                    pass

        tab.on("response", response)
        tab.goto(page, wait_until="domcontentloaded")
        tab.wait_for_timeout(1500)
        field = tab.locator("form input:visible" if ig else "#youtube-media-url").first
        field.fill(url)
        field.press("Enter")
        for _ in range(60):
            tab.wait_for_timeout(500)
            if ig:
                links = tab.eval_on_selector_all("a[href]", """els => els.filter(
                  e=>/download|下载/i.test(e.innerText)&&e.href.length>90).map(e=>e.href)""")
                if links:
                    return links[:2], None
            elif results:
                item = results[-1]
                if item["external_id"] not in url:
                    raise ValueError("Wrong video")
                links = re.findall(r'https://[^" ]+videoplayback[^" ]+', json.dumps(item))
                links = list(dict.fromkeys(u for u in links if "dubbed" not in u))
                mux = [u for u in links if "itag=18&" in u]
                voice = [u for u in links if "mime=audio" in u and "original" in u]
                return (mux + voice + [u for u in links if "mime=audio" in u and u not in voice])[:4], item.get("duration_seconds")
        raise RuntimeError("No result")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("source")
    p.add_argument("key")
    a = p.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,90}", a.key):
        p.error("Use a safe media ID")
    base = Path(a.key)
    out = base.with_suffix(".mp3")
    if out.exists():
        p.error("Output already exists. Check it first.")
    with tempfile.TemporaryDirectory(dir=".") as td:
        tmp = Path(td) / "audio.mp3"
        if Path(a.source).is_file():
            seconds = prepare(Path(a.source).resolve(), tmp)
            tmp.rename(out)
            print(seconds, out)
            return
        parsed = urlsplit(a.source)
        domain = (parsed.hostname or "").removeprefix("www.")
        if parsed.scheme != "https" or domain not in ("instagram.com", "youtube.com", "youtu.be"):
            p.error("Use a canonical Instagram or YouTube URL, or a local file")
        site = "SaveInTa" if domain == "instagram.com" else "ParseDock"
        print(site, flush=True)
        links, expected = resolve(a.source, site)
        for link in links:
            if urlsplit(link).scheme != "https":
                continue
            src = Path(td) / "source"
            try:
                run("curl.exe" if os.name == "nt" else "curl",
                    "--proto", "=https", "-fsL", "--max-time", 120, "-o", src, link)
                seconds = prepare(src, tmp, float(expected or 0))
                if any(s["codec_type"] == "video" for s in probe(src)["streams"]):
                    video = base.with_suffix(".mp4")
                    if not video.exists():
                        src.rename(video)
                tmp.rename(out)
                print(seconds, out)
                return
            except Exception as exc:
                print(type(exc).__name__, flush=True)
                tmp.unlink(missing_ok=True)
        raise SystemExit("No validated audio. Try the site in a browser.")


if __name__ == "__main__":
    main()
