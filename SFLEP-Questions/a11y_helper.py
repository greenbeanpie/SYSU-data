#!/usr/bin/env python3
"""AT-SPI helper for the welearn Qt GUI (survives /tmp wipes; lives in repo).
Usage:
  a11y_helper.py dump <pid> [substr] [depth]
  a11y_helper.py act <pid> <substr> <action>
  a11y_helper.py actrow <pid> <substr>
"""
import sys
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi

Atspi.init()


def app(pid):
    d = Atspi.get_desktop(0)
    for i in range(d.get_child_count()):
        a = d.get_child_at_index(i)
        if a.get_process_id() == pid and a.get_name() == "welearn_app.py":
            return a
    raise SystemExit(f"no welearn app for pid {pid}")


def walk(o, depth, maxd, substr, out):
    name = o.get_name() or ""
    if substr is None or substr in name or not name:
        acts = ""
        try:
            ai = o.get_action()
            acts = ",".join(ai.get_action_name(i) for i in range(ai.get_n_actions()))
        except Exception:
            pass
        states = ""
        try:
            ss = o.get_state_set()
            for s in (Atspi.StateType.CHECKED, Atspi.StateType.SELECTED,
                      Atspi.StateType.EXPANDED):
                if ss.contains(s):
                    states += s.value_nick + " "
        except Exception:
            pass
        out.append("  " * depth + f"{o.get_role_name()} {name!r} [{acts}] ({states.strip()})")
    if depth < maxd:
        for j in range(o.get_child_count()):
            walk(o.get_child_at_index(j), depth + 1, maxd, substr, out)


def find(o, substr, want_role=None):
    if (want_role is None or o.get_role_name() == want_role) and substr in (o.get_name() or ""):
        return o
    for j in range(o.get_child_count()):
        r = find(o.get_child_at_index(j), substr, want_role)
        if r is not None:
            return r
    return None


def _toggle(o, action="Toggle"):
    ai = o.get_action()
    for i in range(ai.get_n_actions()):
        if ai.get_action_name(i) == action:
            ai.do_action(i)
            return
    raise SystemExit(f"no action {action} on {o.get_role_name()} {o.get_name()!r}")


def main():
    cmd, pid = sys.argv[1], int(sys.argv[2])
    a = app(pid)
    if cmd == "dump":
        substr = sys.argv[3] if len(sys.argv) > 3 else None
        maxd = int(sys.argv[4]) if len(sys.argv) > 4 else 4
        out = []
        walk(a, 0, maxd, substr, out)
        print("\n".join(out))
    elif cmd == "act":
        _toggle(find(a, sys.argv[3]), sys.argv[4])
        print("ok:", sys.argv[3], sys.argv[4])
    elif cmd == "actrow":
        o = find(a, sys.argv[3])
        par = o.get_parent()
        _toggle(par.get_child_at_index(par.indexOfChild(o) + 1))
        print("ok: sibling toggle of", sys.argv[3])


if __name__ == "__main__":
    main()
