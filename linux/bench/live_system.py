"""
Live system test for the Linux port: runs real, reversible actions.

Touches only a throwaway folder in ~/Downloads, the volume and the clipboard
(both restored), and reads the web. Never locks, shuts down or launches apps.
NOVA's data/ folder is snapshotted and restored.

    python3 linux/bench/live_system.py
"""
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    """Run one check; fn returns (ok, detail)."""
    t0 = time.time()
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, f"EXC {type(e).__name__}: {e}"
    RESULTS.append((name, bool(ok), detail))
    print(f"{'✅' if ok else '❌'} {time.time() - t0:5.1f}s  {name:<38} {str(detail)[:110]}")


def files_checks(tag: str) -> None:
    from system_control import file_manager as fm
    base = Path.home() / "Downloads" / tag
    check("create folder", lambda: (fm.create_folder(str(base / "a")) and (base / "a").is_dir(), base / "a"))
    check("create file with content", lambda: (fm.create_file(str(base / "a" / "note.txt"), "hello nova")
                                              and (base / "a" / "note.txt").read_text() == "hello nova", "note.txt"))
    check("list files", lambda: ((r := fm.list_files(str(base / "a"))) and any("note.txt" in x for x in r), r))
    check("move file", lambda: (fm.move_file(str(base / "a" / "note.txt"), str(base))
                               and (base / "note.txt").exists(), base / "note.txt"))
    check("find file by bare name", lambda: ((f := fm.find_file("note.txt")) is not None, f))
    check("find folder by name", lambda: ((f := fm.find_folder("nova")) is not None, f))
    check("C: path maps to /mnt/windows", lambda: (fm.windows_to_linux("C:/projects") == "/mnt/windows/projects",
                                                   fm.windows_to_linux("C:/projects")))

    def refused(p):
        try:
            fm._validate_path(p)
            return False, f"{p} allowed!"
        except PermissionError:
            return True, f"{p} refused"
    check("refuse /etc", lambda: refused("/etc/hosts"))
    check("refuse ~/.ssh", lambda: refused("~/.ssh/id_ed25519"))
    check("refuse Windows system folder", lambda: refused("C:/Windows/System32"))
    check("refuse deleting Downloads root", lambda: (not fm.delete_file_or_folder("downloads")
                                                    and (Path.home() / "Downloads").is_dir(), "kept"))
    check("delete test folder", lambda: (fm.delete_file_or_folder(str(base)) and not base.exists(), base))


def system_checks() -> None:
    from system_control import windows_control as wc, clipboard as cb, apps
    orig_vol = wc.get_volume()

    def vol():
        wc.set_volume(33)
        got = wc.get_volume()
        wc.set_volume(orig_vol if orig_vol is not None else 50)
        return got == 33 and wc.get_volume() == orig_vol, f"set 33 → {got}, restored {orig_vol}"
    check("volume set + restore", vol)
    orig_clip = cb.read_clipboard()

    def clip():
        cb.write_clipboard("nova clipboard test")
        got = cb.read_clipboard()
        cb.write_clipboard(orig_clip) if orig_clip else cb.clear_clipboard()
        return got == "nova clipboard test", f"read back {got!r}"
    check("clipboard write/read + restore", clip)
    for name, want in [("chrome", "opera"), ("files", "nautilus"), ("terminal", "ptyxis"),
                       ("discord", "discord"), ("vs code", "code"), ("calculator", "calculator"),
                       ("steam", "steam"), ("notepad", "texteditor"), ("settings", "settings")]:
        check(f"resolve app '{name}'", lambda n=name, w=want: (w in str(apps.find_app_exe(n)).lower(),
                                                               apps.find_app_exe(n)))


def web_checks() -> None:
    from system_control import web_reader as wr
    check("web search (Bing)", lambda: ((r := wr.web_search("fedora 44 release")) and len(r) >= 3,
                                        [x.title for x in r[:2]]))
    check("news RSS (tech)", lambda: ((r := wr.news("tech")) and len(r) >= 3, [x.title for x in r[:2]]))
    check("read Wikipedia page", lambda: (len(t := wr.fetch_text("https://en.wikipedia.org/wiki/Transistor")) > 1000,
                                          f"{len(t)} chars"))


def brain_checks() -> None:
    import main as nova_main
    from system_control import windows_control as wc
    from system_control.screen_reader import to_jpeg
    c = nova_main.build(confirm=lambda p: True)
    tag = f"nova_live_{int(time.time())}"
    folder = Path.home() / "Downloads" / tag

    def say(text):
        r = c.process(text)
        return r.speech_text or r.message
    check("NOVA: create folder in downloads", lambda: ((m := say(f"create a folder called {tag} in downloads"))
                                                       and folder.is_dir(), m))
    check("NOVA: write file", lambda: ((m := say(f"write 'buy milk' to a file called {folder}/shop.txt"))
                                       and (folder / "shop.txt").exists()
                                       and "milk" in (folder / "shop.txt").read_text(), m))
    check("NOVA: delete folder (confirmed)", lambda: ((m := say(f"delete the folder {tag} in downloads"))
                                                      and m.startswith("Deleted") and not folder.exists(), m))
    v = wc.get_volume()
    check("NOVA: set volume", lambda: ((m := say("set the volume to 41")) and wc.get_volume() == 41, m))
    wc.set_volume(v)
    check("NOVA: answer a question", lambda: ("canberra" in (m := say("what is the capital of australia")).lower(), m))
    check("NOVA: news briefing", lambda: (len(m := say("what's the latest tech news")) > 40
                                          and "brain" not in m.lower(), m))
    img = ROOT / "bench" / "screen_test.png"
    check("NOVA: vision reads an image", lambda: ("29,999" in (m := c.llm.vision(
        [to_jpeg(str(img), 1024)], "What is the price of the RTX 5060? One sentence.") or ""), m))


def desktop_checks() -> None:
    from system_control import cul, windows_control as wc
    check("desktop: accessibility (doctor)", lambda: ((r := cul.try_call("doctor")) is not None,
                                                      "ok" if r else "no reply"))
    check("desktop: list windows", lambda: ((w := wc.list_windows()) != [], f"{len(w)} windows"))
    check("desktop: screenshot", lambda: ((p := wc.take_screenshot(
        str(Path(tempfile.gettempdir()) / "nova_shot.png"))) is not None, p))


def main() -> int:
    data = ROOT / "data"
    backup = Path(tempfile.mkdtemp(prefix="nova-data-")) / "data"
    shutil.copytree(data, backup)
    try:
        import logging
        logging.basicConfig(level=logging.CRITICAL)
        for group in (lambda: files_checks(f"nova_live_{int(time.time())}"), system_checks,
                      web_checks, brain_checks, desktop_checks):
            group()
    finally:
        shutil.rmtree(data)
        shutil.copytree(backup, data)
        shutil.rmtree(backup.parent)
    ok = sum(r[1] for r in RESULTS)
    print(f"\n{ok}/{len(RESULTS)} live checks passed")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
