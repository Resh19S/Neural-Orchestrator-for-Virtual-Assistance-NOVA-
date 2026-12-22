from nova_linux.closeguard import find_unsaved, safe_to_close


def n(role, name="", *children):
    return {"role": role, "name": name, "children": list(children)}


def test_detects_save_dialog():
    tree = n("application", "gedit", n("dialog", "Save changes to document before closing?",
             n("push button", "Close without Saving"), n("push button", "Cancel"), n("push button", "Save")))
    f = find_unsaved(tree)
    assert f and f[0].kind == "save_prompt"
    assert "Cancel" in f[0].buttons and not safe_to_close(tree)


def test_detects_unsaved_title_marker():
    assert not safe_to_close(n("application", "code", n("frame", "*notes.txt - Editor")))


def test_clean_tree_is_safe():
    assert safe_to_close(n("application", "firefox", n("frame", "Mozilla Firefox"), n("dialog", "About")))
