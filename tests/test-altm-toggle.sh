#!/usr/bin/env bash
# Host test for magi-status-show's simple tmux toggle. No Hyprland, no focus calls.
set -euo pipefail
repo=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin"
cat > "$tmp/bin/tmux" <<'SH'
#!/usr/bin/env python3
import os, sys
state = os.environ["FAKE_TMUX_STATE"]
vals = {}
if os.path.exists(state):
    for line in open(state):
        k, v = line.rstrip("\n").split("=", 1)
        vals[k] = v
wins = vals.setdefault("wins", "main:$1:work:1,main:$2:other:0").split(",")
a = sys.argv[1:]
with open(state + ".log", "a") as lf: lf.write(repr(a) + "\n")
def save():
    vals["wins"] = ",".join(wins)
    with open(state, "w") as f:
        for k, v in vals.items(): f.write(f"{k}={v}\n")
def parsed(ref):
    ref = ref.replace("=", "")
    sess, wid = ref.split(":", 1)
    return sess, wid
if a[0] == "list-windows":
    fmt = a[-1].replace("\\t", "\t")
    for w in wins:
        sess, wid, name, active = w.split(":")
        print(fmt.replace("#{session_name}", sess).replace("#{window_id}", wid)
                  .replace("#{window_name}", name).replace("#{window_active}", active))
elif a[0] == "show-options":
    print(vals.get("prev", ""))
elif a[0] == "set-option":
    if a[1] == "-g" and a[2] == "@magi_status_prev":
        vals["prev"] = a[3]; save()
elif a[0] == "select-window":
    target = a[-1]
    ts, tw = parsed(target)
    wins = [":".join((x[0], x[1], x[2], "1" if (x[0], x[1]) == (ts, tw) else "0")) for x in (w.split(":") for w in wins)]
    save()
elif a[0] == "new-window":
    name = a[a.index("-n") + 1]
    sess = a[a.index("-t") + 1].replace("=", "").rstrip(":")
    wid = f"$3"
    wins.append(f"{sess}:{wid}:{name}:0")
    save()
SH
chmod +x "$tmp/bin/tmux"
export FAKE_TMUX_STATE="$tmp/state"
export MAGI_TMUX_BIN="$tmp/bin/tmux"
: > "$FAKE_TMUX_STATE"
show() { cut -d: -f3- <<<"$(grep '^wins=' "$FAKE_TMUX_STATE" | cut -d= -f2- | tr ',' '\n' | grep ':1$')"; }
tool="$repo/packages/hypr/.local/bin/magi-status-show"

PATH="$tmp/bin:$PATH" "$tool"
first=$(show)
PATH="$tmp/bin:$PATH" "$tool"
second=$(show)
PATH="$tmp/bin:$PATH" "$tool"
third=$(show)

[ "$first" = "magi-status:1" ] || { echo "FAIL first press: $first"; exit 1; }
[ "$second" = "work:1" ] || { echo "FAIL second press: $second"; exit 1; }
[ "$third" = "magi-status:1" ] || { echo "FAIL third press: $third"; exit 1; }
echo "PASS: magi-status-show toggles current window <-> magi-status without focus calls"
