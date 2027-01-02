"""Draws the diagrams for deep-dive.md and features.md. Run: python3 docs/diagrams.py"""
from html import escape as e
C = {"plain": ("#ffffff", "#5b6776"), "core": ("#e3edfb", "#2b62b5"), "box": ("#fdf0dc", "#b36b00"),
     "check": ("#e2f4e8", "#22794a"), "proxy": ("#eee8fa", "#6b48b8"), "ext": ("#f0f2f5", "#7b8794"), "bad": ("#fbe6e4", "#b23b30")}
def box(x, y, w, h, title, *subs, k="plain", fs=11.5):
    f, s = C[k]; n = len(subs); cy = y + h / 2 - n * 6.5 + 4
    out = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{f}" stroke="{s}" stroke-width="1.3"/>'
    out += f'<text x="{x+w/2}" y="{cy}" text-anchor="middle" font-size="{fs}" font-weight="600">{e(title)}</text>'
    for i, t in enumerate(subs):
        out += f'<text x="{x+w/2}" y="{cy+13.5*(i+1)}" text-anchor="middle" font-size="9.5" fill="#46515e">{e(t)}</text>'
    return out
def line(*p, dash=False, label=None, at=None, anchor="start", color="#46515e", head=True):
    d = "M" + " L".join(f"{x},{y}" for x, y in p)
    out = f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.4" {"stroke-dasharray=\"5 4\"" if dash else ""} {"marker-end=\"url(#a)\"" if head else ""}/>'
    if label:
        out += f'<text x="{at[0]}" y="{at[1]}" font-size="9.5" text-anchor="{anchor}" fill="#29323c">{e(label)}</text>'
    return out
def text(x, y, t, size=9.5, anchor="middle", weight=400, fill="#46515e"):
    return f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" font-weight="{weight}" fill="{fill}">{e(t)}</text>'
def svg(w, h, *parts, label):
    return (f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{e(label)}" xmlns="http://www.w3.org/2000/svg" font-family="Ubuntu Sans,Ubuntu,Segoe UI,Helvetica,Arial,sans-serif"><defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" '
            f'markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#46515e"/></marker></defs><rect width="{w}" height="{h}" fill="#fff"/>{"".join(parts)}</svg>')

architecture = svg(700, 665,
    '<rect x="125" y="14" width="440" height="560" rx="10" fill="#fafbfc" stroke="#aab4bf" stroke-dasharray="6 4"/>',
    text(553, 30, "DGX Spark", 10.5, "end", 600),
    box(8, 44, 92, 44, "Browser", k="ext"), box(140, 44, 98, 44, "Cloudflare", "Tunnel"), box(268, 44, 104, 44, "Open WebUI", "port 3000"),
    box(436, 44, 114, 44, "agentctl", "and admin page"),
    line((100, 66), (139, 66)), line((238, 66), (267, 66)),
    line((320, 88), (320, 129), label="chat key and signed user,", at=(313, 106), anchor="end"), text(313, 119, "port 8091", anchor="end", fill="#29323c"), line((493, 88), (493, 129), label="token, port 8090", at=(486, 112), anchor="end"),
    '<rect x="140" y="130" width="410" height="104" rx="8" fill="#e3edfb" stroke="#2b62b5" stroke-width="1.5"/>', text(152, 148, "Dispatcher", 12, "start", 700, "#1d3f73"),
    box(152, 158, 118, 62, "Queue", "SQLite", "jobs and their owners"), box(286, 158, 118, 62, "Engine", "runs, watches", "and checks jobs"), box(420, 158, 118, 62, "GitHub clients", "one per user, each", "with its own token"),
    box(596, 163, 96, 52, "GitHub", "repos and PRs", k="ext"), line((538, 189), (595, 189)).replace("marker-end", 'marker-start="url(#a)" marker-end'),
    line((310, 220), (310, 262), (237, 262), (237, 289), label="1. work", at=(243, 279)), line((380, 220), (380, 262), (452, 262), (452, 289), label="2. re-test", at=(458, 279)),
    box(140, 290, 195, 78, "Agent sandbox", "OpenCode and a copy of the repo", "new for each job", k="box"), box(355, 290, 195, 78, "Check sandbox", "original tests, no model", "new for each check", k="check"),
    box(140, 430, 125, 52, "Internet proxy", "per-job password", k="proxy"), box(283, 430, 125, 52, "Model proxy", "/v1 only", k="proxy"), box(426, 430, 125, 52, "Package proxy", "download only", k="proxy"),
    line((196, 368), (196, 429), dash=True, label="optional", at=(190, 402), anchor="end"), line((300, 368), (335, 429)), line((325, 368), (446, 429)), line((490, 368), (490, 429)),
    box(283, 512, 125, 48, "vLLM", "Qwen4 35B, port 8000", k="core"), line((345, 482), (345, 511)),
    line((202, 482), (202, 607), dash=True), line((488, 482), (488, 607)),
    box(140, 608, 125, 44, "Public websites", k="ext"), box(426, 608, 125, 44, "npm and PyPI", k="ext"),
    label="Architecture: chat and command line lead to the dispatcher, which runs an agent sandbox and a check sandbox; proxies are the only way out of them.")

cols = [("You", 48, "ext"), ("Dispatcher", 172, "core"), ("Agent sandbox", 300, "box"), ("Qwen4", 415, "core"), ("Check sandbox", 530, "check"), ("GitHub", 652, "ext")]
X = {n: x for n, x, _ in cols}
msgs = [("You", "Dispatcher", "task"), ("Dispatcher", "Dispatcher", "save to queue; wait for a free slot, memory and the model"), ("GitHub", "Dispatcher", "newest code"),
    ("Dispatcher", "Agent sandbox", "start: code + task"), ("Agent sandbox", "Agent sandbox", "install packages"), ("Agent sandbox", "Qwen4", "what next?"), ("Qwen4", "Agent sandbox", "read, edit, run tests"),
    ("Agent sandbox", "Dispatcher", "progress, then commits"), ("Dispatcher", "Dispatcher", "delete the agent sandbox"), ("Dispatcher", "Check sandbox", "original tests on the new code"), ("Check sandbox", "Dispatcher", "pass or fail"),
    ("Dispatcher", "Check sandbox", "again, with the agent's own tests"), ("Check sandbox", "Dispatcher", "pass or fail"), ("Dispatcher", "GitHub", "new branch and pull request"), ("Dispatcher", "You", "result and link"), ("You", "GitHub", "review and merge")]
parts = []; top = 52; step = 33; H = top + step * len(msgs) + 22
for n, x, k in cols:
    parts += [f'<path d="M{x},40 V{H-6}" stroke="#c3cbd4" stroke-width="1.2"/>', box(x - 47, 8, 94, 32, n, k=k, fs=10.5)]
y = top + step * 5 + 4
parts.append(f'<rect x="{X["Agent sandbox"]-14}" y="{y}" width="{X["Qwen4"]-X["Agent sandbox"]+28}" height="{step*2+2}" rx="5" fill="none" stroke="#b36b00" stroke-dasharray="4 3"/>' + text(X["Qwen4"] + 18, y + 14, "repeats until", 9, "start") + text(X["Qwen4"] + 18, y + 26, "done", 9, "start"))
for i, (a, b, t) in enumerate(msgs):
    y = top + step * (i + 1) - 6; x1, x2 = X[a], X[b]
    if a == b:
        parts.append(line((x1, y - 9), (x1 + 16, y - 9), (x1 + 16, y + 3), (x1 + 2, y + 3)))
        w = len(t) * 4.75
        parts.append(f'<rect x="{x1+20}" y="{y-13}" width="{w+6}" height="14" fill="#fff"/>' + text(x1 + 23, y - 2, t, 9.5, "start", fill="#29323c"))
    else:
        s = 1 if x2 > x1 else -1; mid = (x1 + x2) / 2; w = len(t) * 4.75
        parts.append(line((x1 + 2 * s, y), (x2 - 2 * s, y)))
        parts.append(f'<rect x="{mid-w/2-3}" y="{y-15}" width="{w+6}" height="12" fill="#fff"/>' + text(mid, y - 5, t, 9.5, fill="#29323c"))
workflow = svg(700, H, *parts, label="Sequence of one job, from the task to the merged pull request")

states = svg(700, 262,
    box(10, 40, 100, 44, "queued"), box(160, 40, 100, 44, "running", k="box"), box(310, 40, 100, 44, "verifying", k="check"), box(460, 40, 100, 44, "publishing", k="core"), box(600, 40, 92, 44, "succeeded", k="check"),
    line((110, 62), (159, 62)), line((260, 62), (309, 62)), line((410, 62), (459, 62), label="tests pass", at=(434, 55), anchor="middle"), line((560, 62), (599, 62)),
    line((210, 40), (210, 18), (60, 18), (60, 39), label="sandbox lost: try once more", at=(135, 13), anchor="middle"),
    line((360, 40), (360, 18), (646, 18), (646, 39), label="tests pass, repo is a local folder", at=(503, 13), anchor="middle"),
    line((360, 84), (360, 149), label="tests fail", at=(367, 120)), box(308, 150, 104, 38, "tests_failed", k="bad"),
    line((210, 84), (210, 118), (48, 118), (48, 149)), line((210, 118), (131, 118), (131, 149)), line((210, 84), (210, 149)),
    box(8, 150, 78, 38, "failed", k="bad"), box(93, 150, 78, 38, "timed_out", k="bad"), box(178, 150, 68, 38, "stuck", k="bad"),
    line((210, 118), (276, 118), (276, 211)), box(222, 212, 108, 38, "no_changes", k="ext"),
    box(460, 150, 100, 38, "cancelled", k="ext"), text(570, 166, "from any step before", 9.5, "start"), text(570, 179, "publishing", 9.5, "start"),
    label="Job states and the moves between them")

checking = svg(700, 232,
    box(8, 74, 104, 58, "Agent's commits", "one bundle file", k="box"),
    box(150, 62, 150, 82, "1. Read", "list changed files", "flag edited tests", "no agent code runs", k="check"),
    box(338, 62, 150, 82, "2. Original tests", "put the old tests back,", "remove new ones,", "then run", k="check"),
    box(526, 62, 160, 82, "3. Agent's tests", "run its own version", "if it touched tests, or if", "they are required", k="check"),
    line((112, 103), (149, 103)), line((300, 103), (337, 103)), line((488, 103), (525, 103), label="pass*", at=(506, 97), anchor="middle"),
    line((225, 62), (225, 32), label="nothing changed", at=(225, 26), anchor="middle"), line((413, 144), (413, 183), label="fail", at=(420, 166)), line((606, 144), (606, 183)),
    box(360, 184, 106, 36, "tests_failed", k="bad"), box(526, 184, 160, 36, "Verdict", k="core"),
    text(8, 166, "Each numbered step is a new", 9.5, "start"), text(8, 179, "container with no model and no", 9.5, "start"), text(8, 192, "way to change the commits.", 9.5, "start"),
    text(8, 214, "* or fail, if it changed", 9.5, "start"), text(8, 226, "old tests: you are told", 9.5, "start"),
    label="How a result is checked in three clean containers")

loop = svg(700, 262,
    box(8, 92, 92, 54, "You ask", "chat or agentctl", k="ext"), box(134, 92, 104, 54, "Agent works", "new sandbox", k="box"), box(272, 92, 104, 54, "Check", "original tests", k="check"),
    box(410, 92, 104, 54, "Pull request", "one commit", k="core"), box(548, 92, 140, 54, "Review", "find, then disprove", k="box"),
    line((100, 119), (133, 119)), line((238, 119), (271, 119)), line((376, 119), (409, 119), label="pass", at=(392, 112), anchor="middle"), line((514, 119), (547, 119)),
    line((324, 92), (324, 52), (205, 52), (205, 91), label="tests fail: repair, at most twice", at=(264, 45), anchor="middle"),
    line((160, 92), (160, 28), (54, 28), (54, 91), label="only a question: answer", at=(107, 21), anchor="middle"),
    box(548, 196, 140, 48, "You decide", "nothing is automatic here", k="ext"), line((618, 146), (618, 195)),
    line((547, 210), (170, 210), (170, 147), label="fix 1 3, or any reply: same conversation, same pull request", at=(312, 203), anchor="middle"),
    line((547, 232), (462, 232), (462, 147), label="merge", at=(505, 246), anchor="middle"),
    label="The whole loop: a request, work, check, repairs, pull request, review, and your decision to fix or merge")

follow = svg(700, 236,
    text(20, 64, "main", 11, "start", 700, "#1d3f73"), text(20, 154, "pull request", 11, "start", 700, "#1d3f73"),
    line((110, 60), (680, 60), color="#aab4bf"), line((190, 60), (240, 150), (610, 150), color="#aab4bf", head=False),
    *(f'<circle cx="{x}" cy="{y}" r="9" fill="{f}" stroke="{c}" stroke-width="1.6"/>' for x, y, f, c in
      [(190, 60, "#e2f4e8", "#22794a"), (290, 150, "#fdf0dc", "#b36b00"), (420, 150, "#f0f2f5", "#7b8794"), (580, 150, "#fdf0dc", "#b36b00")]),
    text(190, 40, "original code", 10, weight=600), text(290, 178, "job 1", 10, weight=600), text(420, 178, "your own commit", 10, weight=600), text(580, 178, "job 2", 10, weight=600),
    line((420, 212), (420, 186), label="the follow-up starts here", at=(420, 226), anchor="middle"),
    line((580, 140), (580, 96), (200, 96), (196, 70), dash=True, label="the check compares job 2 with the original, not with job 1", at=(400, 89), anchor="middle"),
    label="A follow-up starts from the newest commit in the pull request, but is checked against the original code")

reviewing = svg(700, 250,
    box(8, 88, 122, 92, "Dispatcher prepares", "the code", "the list of changes", "what you asked for", k="core", fs=11),
    '<rect x="158" y="56" width="330" height="142" rx="8" fill="#fafbfc" stroke="#aab4bf" stroke-dasharray="6 4"/>', text(323, 74, "Review sandbox: no websites, no secrets", 10, weight=600),
    box(172, 92, 138, 84, "1. Find", "read the change, run it", "with difficult input", k="box"), box(336, 92, 138, 84, "2. Disprove", "a new conversation", "tries every example", k="box"),
    box(516, 88, 92, 92, "Dispatcher", "checks files,", "lines and text,", "keeps 10", k="core"),
    line((130, 134), (171, 134)), line((310, 134), (335, 134)), line((474, 134), (515, 134)),
    box(626, 62, 68, 46, "Chat", k="ext"), box(626, 160, 68, 46, "GitHub", k="ext"), line((608, 110), (617, 110), (617, 85), (625, 85)), line((608, 158), (617, 158), (617, 183), (625, 183)),
    text(8, 28, "The coding agent's own summary", 9.5, "start"), text(8, 41, "is left out on purpose", 9.5, "start"), line((69, 47), (69, 87), dash=True, head=False),
    text(405, 222, "Findings that do not survive are dropped and only counted.", 9.5),
    label="A review: the dispatcher prepares the material, one pass finds problems, a second tries to disprove them, and the dispatcher checks what is left")

who = svg(700, 300,
    box(8, 36, 104, 50, "You", "in the chat", k="ext"), box(8, 116, 104, 50, "A guest", "in the chat", k="ext"), box(8, 222, 104, 50, "You", "on this machine", k="ext"),
    box(150, 62, 116, 78, "Open WebUI", "password, then signs", "each message with", "the user's id"),
    line((112, 61), (130, 61), (130, 88), (149, 88)), line((112, 141), (130, 141), (130, 114), (149, 114)),
    box(304, 62, 116, 78, "Signature check", "users.py", "no valid signature:", "refused", k="core"), line((266, 101), (303, 101)),
    box(458, 26, 234, 62, "The owner", "your jobs, all your repos,", "your GitHub token", k="check"), box(458, 116, 234, 62, "A guest", "their own jobs and repos,", "their own GitHub account", k="box"),
    line((420, 88), (438, 88), (438, 57), (457, 57)), line((420, 114), (438, 114), (438, 147), (457, 147)),
    line((112, 247), (457, 247), label="agentctl or the admin page, with the API token", at=(284, 240), anchor="middle"), box(458, 226, 234, 44, "See and stop everything", "go on only with your own jobs", k="check"),
    text(8, 292, "Somebody else's job gets the same answer as a job that does not exist.", 9.5, "start"),
    label="Who may do what: Open WebUI signs each message with its user, the dispatcher checks that, and then shows each user only their own jobs")

steps = [("A guest", 70, "ext"), ("Dispatcher", 290, "core"), ("GitHub", 600, "ext")]
at = {n: x for n, x, _ in steps}
talk = [("A guest", "Dispatcher", "/connect"), ("Dispatcher", "GitHub", "a code for the app, please (public client id)"), ("Dispatcher", "A guest", "enter WDJB-MJHT"), ("A guest", "GitHub", "signs in, enters the code, allows the app"),
    ("A guest", "GitHub", "chooses the repos the app may use"), ("GitHub", "Dispatcher", "token for 8 hours, and one to renew it"), ("Dispatcher", "GitHub", "which repos? then fetch, push and open pull requests"), ("Dispatcher", "GitHub", "before the 8 hours end: renew, save, then use")]
rows = []; tall = 52 + 33 * len(talk) + 14
for n, x, k in steps:
    rows += [f'<path d="M{x},40 V{tall-4}" stroke="#c3cbd4" stroke-width="1.2"/>', box(x - 56, 8, 112, 32, n, k=k, fs=10.5)]
for i, (a, b, t) in enumerate(talk):
    y = 52 + 33 * (i + 1) - 6; x1, x2 = at[a], at[b]; s = 1 if x2 > x1 else -1; mid = (x1 + x2) / 2 if abs(x1 - x2) < 400 else 445; w = len(t) * 4.75
    rows += [line((x1 + 2 * s, y), (x2 - 2 * s, y)), f'<rect x="{mid-w/2-3}" y="{y-15}" width="{w+6}" height="12" fill="#fff"/>' + text(mid, y - 5, t, 9.5, fill="#29323c")]
connecting = svg(700, tall, *rows, label="Connecting an account: the guest asks for a code, enters it on GitHub and chooses repos; the dispatcher gets a token, which it renews")

if __name__ == "__main__":
    from pathlib import Path
    for name, image in {"architecture": architecture, "workflow": workflow, "states": states, "checking": checking,
                        "loop": loop, "follow-up": follow, "review": reviewing, "users": who, "connect": connecting}.items():
        (Path(__file__).parent / "images" / f"{name}.svg").write_text(image + "\n")
