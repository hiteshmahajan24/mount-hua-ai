"""Synthetic local player responsiveness and single-audio regression, no deployment/media access."""
import io, os, threading, wave
from pathlib import Path
from http.server import ThreadingHTTPServer
from playwright.sync_api import sync_playwright
import playback_browser_fixture as fixture
from playback_browser_fixture import Handler

# Longer silence avoids an unrelated end-of-chapter event during slow CI rotation.
buffer=io.BytesIO()
with wave.open(buffer,'wb') as w:
    w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(b'\0\0'*16000*120)
fixture.WAV=buffer.getvalue()
for row in fixture.ROWS:row['duration']=120

ROOT=Path(__file__).resolve().parents[1]
assert (ROOT/'dist'/'index.html').is_file(), "Build frontend with synthetic fixture assets first"
server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
threading.Thread(target=server.serve_forever,daemon=True).start()
URL=f"http://127.0.0.1:{server.server_port}/player?chapter=285"
VIEWS=[(360,780),(390,844),(412,915),(667,375),(844,390)]
try:
    with sync_playwright() as p:
        launch={"args":["--autoplay-policy=no-user-gesture-required","--disable-gpu","--disable-software-rasterizer","--renderer-process-limit=1","--disable-background-networking","--no-first-run"]}
        if os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
            launch["executable_path"]=os.environ["PLAYWRIGHT_CHROMIUM_EXECUTABLE"]
        browser=p.chromium.launch(**launch)
        context=browser.new_context(viewport={"width":360,"height":780})
        page=context.new_page()
        errors=[]
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.goto(URL)
        page.get_by_text("Synthetic chapter 285",exact=True).first.wait_for()
        page.get_by_role("button",name="Play chapter",exact=True).click()
        page.wait_for_function("document.documentElement.dataset.qaNarrators === '1'")
        audio=page.locator("audio").first
        assert audio.count()==1
        duration=audio.evaluate("(a)=>a.duration")
        assert duration>=24
        for width,height in VIEWS:
            page.set_viewport_size({"width":width,"height":height})
            page.wait_for_timeout(150)
            shell=page.locator(".player-shell")
            dock=page.locator(".player-dock")
            assert shell.is_visible()
            bounds=dock.bounding_box()
            assert bounds, "dock should be visible"
            assert bounds["x"]>=-1 and bounds["x"]+bounds["width"]<=width+1
            assert bounds["y"]>=0 and bounds["y"]+bounds["height"]<=height+1
            assert bounds["height"] <= (118 if width<500 else 102), (width,height,bounds)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.evaluate("document.documentElement.scrollHeight <= innerHeight+1")
            # Hide restores the view without replacing the media element or changing playback.
            before=audio.evaluate("(a)=>a.currentTime")
            page.get_by_role("button",name="Hide controls",exact=True).click()
            assert not dock.is_visible()
            restore=page.get_by_role("button",name="Show controls",exact=True)
            assert restore.is_visible()
            assert restore.bounding_box()["y"]>=0
            assert page.evaluate("document.activeElement.getAttribute('aria-label')")== "Show controls"
            assert audio.evaluate("(a)=>!a.paused && a.currentTime >= "+str(before))
            restore.click()
            assert dock.is_visible()
            assert audio.count()==1
            # Option overlay is bounded, scrollable and all existing controls remain available.
            page.get_by_role("button",name="Player options",exact=True).click()
            options=page.get_by_role("region",name="Player options")
            assert options.is_visible()
            b=options.bounding_box()
            assert b["x"]>=-1 and b["x"]+b["width"]<=width+1
            assert b["y"]>=0 and b["y"]+b["height"]<=height+1,(width,height,b)
            page.get_by_role("button",name="Story art",exact=True).click()
            assert page.get_by_role("button",name="Story art",exact=True).get_attribute("aria-pressed")=="true"
            page.get_by_role("button",name="Story art",exact=True).click()
            page.get_by_label("Playback speed").select_option("1.25")
            assert audio.evaluate("(a)=>a.playbackRate")==1.25
            page.get_by_role("button",name="Close player options",exact=True).click()
            assert not options.is_visible()
            # Mobile/short landscape drawer keeps its own scrolling and is dismissible.
            page.get_by_role("button",name="Chapters",exact=True).click()
            drawer=page.get_by_role("complementary",name="Chapter library")
            assert drawer.is_visible()
            assert page.evaluate("document.activeElement.getAttribute('aria-label')")=="Close chapters"
            b=drawer.bounding_box()
            assert b["x"]>=0 and b["x"]+b["width"]<=width+1 and b["y"]>=0 and b["y"]+b["height"]<=height+1
            page.get_by_role("button",name="Close chapters",exact=True).click()
            assert not drawer.is_visible()
            assert audio.evaluate("(a)=>!a.paused")
            page.wait_for_function("document.documentElement.dataset.qaNarrators === '1' && document.documentElement.dataset.qaDetached === '0'")
            print(f"{width}x{height}: dock={round(bounds['height'])}px; no overflow; hide/restore; options; drawer; audio intact")
        # Exercise a real pointer seek in the actual seek control; range fixture
        # must expose a genuinely seekable timeline before checking saved resume.
        seek=page.get_by_role('slider',name='Seek chapter')
        b=seek.bounding_box()
        page.wait_for_function("document.querySelector('audio').seekable.length>0 && document.querySelector('audio').seekable.end(0)>20")
        seek.click(position={"x":round(b['width']*.16),"y":round(b['height']/2)})
        page.wait_for_function("document.querySelector('audio').currentTime>10")
        # Explicit pause still saves a genuine current position.
        before_pause=audio.evaluate("(a)=>a.currentTime")
        page.get_by_role("button",name="Pause chapter",exact=True).click()
        page.wait_for_function("document.documentElement.dataset.qaNarrators === '0'")
        saved=page.evaluate("JSON.parse(localStorage.getItem('mount_hua_progress'))['285'].time")
        assert 0 < saved <= duration and abs(saved-before_pause)<2
        page.reload()
        page.get_by_text("Synthetic chapter 285",exact=True).first.wait_for()
        page.get_by_role("button",name="Play chapter",exact=True).click()
        page.wait_for_function("document.documentElement.dataset.qaNarrators === '1'")
        page.wait_for_function("(saved)=>document.querySelector('audio').currentTime>=saved-1",arg=saved,timeout=6000)
        print(f"Saved pause {saved:.2f}s; resumed {page.locator('audio').first.evaluate('(a)=>a.currentTime'):.2f}s")
        assert errors==[],errors
        browser.close()
finally:
    server.shutdown()
