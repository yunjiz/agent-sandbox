// The admin page. Text from jobs is untrusted, so everything goes in as text: no innerHTML anywhere, and links only to https.

const $ = (id) => document.getElementById(id);
const REFRESH_MS = 3000;
const DIFF_LINES = 3000;
const RECENT = 12;
const drafts = {};          // what you are typing, by field, so that a refresh never loses it
const opened = new Set();   // details that are open
const loaded = {};          // diffs, logs and steps that were fetched
let shown = "", filters = { repo: "", status: "" }, composing = null, timer = null, showing = 0;

// ---- helpers ----

function h(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...children.flat(9).filter((c) => c !== null && c !== undefined && c !== false && c !== ""));
  return e;
}

const link = (url, text) => /^https:\/\//.test(url || "") ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text) : h("span", {}, text);

async function call(path, body) {
  const post = body !== undefined;
  const answer = await fetch("/admin/" + path, {
    method: post ? "POST" : "GET", headers: post ? { "Content-Type": "application/json" } : {}, body: post ? JSON.stringify(body) : undefined });
  const isJson = (answer.headers.get("content-type") || "").startsWith("application/json");
  const data = isJson ? await answer.json() : await answer.text();
  if (answer.ok) return data;
  const why = typeof data.detail === "string" ? data.detail : "The dispatcher did not accept that.";
  throw Object.assign(new Error(why), { code: answer.status });
}

let pressing = false;
addEventListener("pointerdown", () => { pressing = true; });
for (const end of ["pointerup", "pointercancel", "blur"]) addEventListener(end, () => { setTimeout(() => { pressing = false; }); });

let noticeTimer;
function notice(text) {
  $("notice").textContent = text;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { $("notice").textContent = ""; }, 6000);
}

// A button that does one thing once, and then shows the result.
function action(label, run, options = {}) {
  return h("button", { class: options.main && "main", type: "button", onclick: async (event) => {
    if (options.confirm && !confirm(options.confirm)) return;
    const button = event.currentTarget;
    button.disabled = true;
    try { await run(); } catch (e) { notice(e.message); }
    button.disabled = false;
    shown = "";
    refresh();
  } }, label);
}

const clock = (s) => s === null || s === undefined ? "" : s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
const ago = (t) => { const s = Date.now() / 1000 - t; return s < 60 ? "just now" : s < 86400 ? `${clock(s)} ago` : new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" }); };
const short = (n) => n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e4 ? `${Math.round(n / 1000)}K` : n.toLocaleString();
const STATES = {
  queued: ["○", "waiting to start", "quiet"], running: ["●", "working", "busy"], verifying: ["●", "checking the result", "busy"], publishing: ["●", "sending to GitHub", "busy"],
  succeeded: ["✓", "succeeded", "good"], tests_failed: ["✗", "tests failed", "critical"], no_changes: ["–", "answered, nothing changed", "quiet"], needs_input: ["?", "asked you a question", "busy"],
  failed: ["✗", "failed", "critical"], timed_out: ["✗", "ran out of time", "critical"], stuck: ["✗", "got stuck", "critical"], cancelled: ["–", "cancelled", "quiet"],
};
const state = (s) => STATES[s] || ["·", s, "quiet"];
const icon = (s) => h("span", { class: `icon ${state(s)[2]}`, "aria-hidden": "true" }, state(s)[0]);
const changes = (j) => j.files_changed ? `+${j.lines_added} −${j.lines_removed}` : "";

// Headings, lists, `code`, **bold** and code blocks. Links stay text, because an agent wrote them.
function markdown(text) {
  const out = h("div", { class: "text" });
  const inline = (line) => line.split(/(`[^`]+`|\*\*[^*]+\*\*)/).map((p) =>
    /^`[^`]+`$/.test(p) ? h("code", {}, p.slice(1, -1)) : /^\*\*[^*]+\*\*$/.test(p) ? h("strong", {}, p.slice(2, -2)) : p);
  let block = null, lines = [];
  const flush = () => { if (lines.length) out.append(h("p", {}, lines.flatMap((l, i) => i ? ["\n", ...inline(l)] : inline(l)))); lines = []; };
  for (const line of (text || "").split("\n")) {
    const fence = /^\s*```/.test(line);
    if (block !== null) {
      if (fence) { out.append(h("pre", {}, block.join("\n"))); block = null; } else block.push(line);
    } else if (fence) { flush(); block = []; }
    else if (!line.trim()) flush();
    else if (/^#{1,6} /.test(line)) { flush(); out.append(h("h4", {}, inline(line.replace(/^#+ /, "")))); }
    else if (/^\s*([-*]|\d+\.) /.test(line)) { flush(); out.append(h("div", { class: "item" }, inline(line.trim().replace(/^[-*] /, "• ")))); }
    else if (/^\s*\|.*\|\s*$/.test(line)) { flush(); if (out.lastChild?.dataset.table) out.lastChild.append("\n" + line); else { const t = h("pre", {}, line); t.dataset.table = "1"; out.append(t); } }
    else lines.push(line);
  }
  if (block !== null) out.append(h("pre", {}, block.join("\n")));
  flush();
  return out;
}

function diff(text) {
  const lines = text.split("\n"), pre = h("pre", {});
  for (const line of lines.slice(0, DIFF_LINES)) {
    const kind = /^(\+\+\+|---|diff |index |@@)/.test(line) ? "at" : line[0] === "+" ? "add" : line[0] === "-" ? "del" : "";
    pre.append(h("span", { class: kind }, line));
  }
  if (lines.length > DIFF_LINES) pre.append(h("span", { class: "at" }, `${lines.length - DIFF_LINES} more lines. To see all: ./agentctl diff ID`));
  return pre;
}

function field(key, props) {
  const e = h("textarea", { ...props, "data-key": key, value: drafts[key] || "" });
  e.addEventListener("input", () => { drafts[key] = e.value; });
  return e;
}

// Something that is fetched when you open it.
function section(key, title, path, draw) {
  const box = h("div", {});
  const fill = async () => {
    if (!(key in loaded)) {
      box.replaceChildren(h("span", { class: "small" }, "Loading…"));
      try { loaded[key] = await call(path); } catch (e) { return box.replaceChildren(h("span", { class: "small" }, e.message)); }
    }
    box.replaceChildren(draw(loaded[key]));
  };
  const e = h("details", { open: opened.has(key) }, h("summary", {}, title), box);
  e.addEventListener("toggle", () => { if (e.open) { opened.add(key); fill(); } else { opened.delete(key); delete loaded[key]; } });
  return e;
}

// ---- top ----

let topShown = "";
function top(o) {
  const now = JSON.stringify([o.model, o.paused, o.running, Math.round(o.free_memory_gb)]);
  if (now === topShown) return;
  topShown = now;
  const model = !o.model ? "model: no answer" : `model: ${o.model.running ?? 0} busy` + (o.model.waiting ? `, ${o.model.waiting} waiting` : "");
  $("top").replaceChildren(
    h("h1", {}, h("a", { href: "#/" }, "Agent sandbox")),
    h("div", { class: "facts" },
      h("span", {}, h("span", { class: o.paused ? "quiet" : "good" }, o.paused ? "❚❚ " : "● "), o.paused ? "paused" : "ready"),
      h("span", {}, `${o.running} of ${o.max_running} running`), h("span", {}, model), h("span", {}, `memory: ${Math.round(o.free_memory_gb)} GB free`)),
    action(o.paused ? "Resume" : "Pause", () => call(`api/${o.paused ? "resume" : "pause"}`, {})),
    h("button", { type: "button", class: "main", onclick: () => compose({ repo: o.default_repo || o.repos[0], task: "", plan: false }) }, "New job"),
    h("button", { type: "button", onclick: async () => { await call("logout", {}).catch(() => {}); login(); } }, "Sign out"));
}

function warnings(o) {
  const say = [];
  const down = Object.entries(o.proxies || {}).filter(([, up]) => !up).map(([n]) => n);
  if (down.length) say.push(`Not running: ${down.join(", ")}. Run ./setup.sh.`);
  if (!o.model) say.push("The model server does not answer, so no job can start.");
  if (o.waiting_reason && !o.paused) say.push(`Jobs are waiting: ${o.waiting_reason}`);
  const t = o.github_token;
  if (t?.problem) say.push(`GitHub: ${t.problem}`);
  if (t?.warn) say.push((t.days < 0 ? "The GitHub token has expired" : `The GitHub token expires in ${t.days} day${t.days === 1 ? "" : "s"}, on ${t.expires}`) + ". Save a new one with ./agentctl github-token.");
  return say.map((text) => h("div", { class: "card pad warn" }, "⚠ ", text));
}

// ---- overview ----

function compose(what) {
  composing = { ...what, key: crypto.randomUUID ? crypto.randomUUID() : String(Math.random()) };
  drafts.task = what.task;
  if (location.hash === "#/" || !location.hash) { shown = ""; refresh(); } else location.hash = "#/";
  scrollTo(0, 0);
}

function composer(o) {
  if (!composing) return null;
  const repo = h("select", { "aria-label": "Repo", onchange: (e) => { composing.repo = e.target.value; e.target.blur(); } }, o.repos.map((r) => h("option", { value: r, selected: r === composing.repo }, r)));
  const plan = h("input", { type: "checkbox", id: "plan", onchange: (e) => { composing.plan = e.target.checked; } });
  plan.checked = composing.plan;
  return [h("h2", {}, "New job"), h("div", { class: "card pad" },
    field("task", { "aria-label": "Task", placeholder: "Describe a change, or ask a question" }),
    h("div", { class: "bar" }, repo, h("label", {}, plan, " Only write a plan first"), h("span", { class: "push" }),
      h("button", { type: "button", onclick: () => { composing = null; shown = ""; refresh(); } }, "Close"),
      action("Start", async () => {
        if (!(drafts.task || "").trim()) throw new Error("Describe the job first.");
        // The key makes a second click return the same job.
        const job = await call("api/jobs", { repo: composing.repo, task: drafts.task.trim(), plan: composing.plan, idempotency_key: composing.key });
        composing = null; drafts.task = "";
        location.hash = `#/job/${job.id}`;
      }, { main: true })))];
}

function stop(job) {
  return action(job.cancel_requested ? "Stopping…" : "Stop", () => call(`api/jobs/${job.id}/cancel`, {}), { confirm: "Stop this job? You can go on from its last saved work with a reply." });
}

function chart(stats) {
  const days = [], now = new Date();
  for (let i = 29; i >= 0; i--) {
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() - i);
    const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    const s = stats.by_day[key];
    days.push({ key, label: d.toLocaleDateString(undefined, { month: "short", day: "numeric" }), parts: [s?.request_results.succeeded || 0, s?.request_results.failed || 0, s?.request_results.other || 0],
      tokens: s ? s.input_tokens + s.output_tokens : 0 });
  }
  const sum = (d) => d.parts.reduce((a, b) => a + b, 0);
  const most = Math.max(2, ...days.map(sum)), step = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].find((s) => most / s <= 4) || most, top = Math.ceil(most / step) * step;
  const names = ["Succeeded", "Did not succeed", "Answers, questions and cancelled"];
  const plot = h("div", { class: "chart", role: "group", "aria-label": "Requests per day" });
  for (let n = 0; n <= top; n += step) {
    const line = h("div", { class: "grid" }), tick = h("span", { class: "tick" }, String(n));
    line.style.bottom = `${n / top * 100}%`; tick.style.top = `${100 - n / top * 100}%`;
    if (n) plot.append(line);
    plot.append(tick);
  }
  days.forEach((d, i) => {
    const bars = [2, 1, 0].filter((k) => d.parts[k]).map((k) => { const b = h("i", { class: `s${k + 1}` }); b.style.height = `calc(${d.parts[k] / top * 100}% - 2px)`; return b; });
    const text = `${d.label}\n` + names.map((n, k) => `${n}: ${d.parts[k]}`).join("\n") + `\nTokens: ${short(d.tokens)}`;
    plot.append(h("div", { class: `day ${i < 15 ? "left" : "right"}`, tabindex: sum(d) ? "0" : null, "aria-label": sum(d) ? text : null }, bars, h("span", { class: "tip" }, text), i % 7 === 1 && h("span", { class: "when" }, d.label)));
  });
  return [h("div", { class: "small gap" }, "Requests per day"), plot,
    h("div", { class: "legend" }, names.map((n, k) => h("span", {}, h("span", { class: `key s${k + 1}` }), n)))];
}

function numbers(stats) {
  const percent = (x) => x === null ? "–" : `${Math.round(x * 100)}%`;
  const tile = (label, value) => h("div", { class: "tile" }, h("div", { class: "label" }, label), h("div", { class: "value" }, value));
  const table = (first, groups) => h("table", {}, h("tr", {}, [first, "Requests", "Succeeded", "Repaired", "Typical time", "Tokens"].map((t) => h("th", {}, t))),
    Object.entries(groups).map(([name, s]) => h("tr", {}, [name, s.requests, percent(s.request_success_rate), s.requests_repaired, clock(s.median_agent_seconds) || "–", short(s.input_tokens + s.output_tokens)].map((t) => h("td", {}, String(t))))));
  const details = h("details", { open: opened.has("numbers") }, h("summary", {}, "As a table"), table("Repo", stats.by_repo), table("Day", stats.by_day),
    h("table", {}, h("tr", {}, h("th", {}, "How jobs ended"), h("th", {}, "Jobs")), Object.entries(stats.by_status).sort((a, b) => b[1] - a[1]).map(([s, n]) => h("tr", {}, h("td", {}, state(s)[1]), h("td", {}, String(n))))));
  details.addEventListener("toggle", () => details.open ? opened.add("numbers") : opened.delete("numbers"));
  return h("div", { class: "card pad" }, h("div", { class: "tiles" }, tile("Requests", String(stats.requests)), tile("Succeeded", percent(stats.request_success_rate)), tile("After a repair", String(stats.requests_repaired)),
    tile("Typical time", clock(stats.median_agent_seconds) || "–"), tile("Tokens", short(stats.input_tokens + stats.output_tokens))), chart(stats), details);
}

function overview(o) {
  const needs = o.threads.filter((t) => t.needs), name = (t) => h("a", { class: "name", href: `#/job/${t.id}` }, t.name);
  const recent = o.threads.filter((t) => !t.busy && (!filters.repo || t.repo === filters.repo) && (!filters.status || t.status === filters.status));
  const choose = (key, all, options, label = (x) => x) => h("select", { "aria-label": all, onchange: (e) => { filters[key] = e.target.value; e.target.blur(); shown = ""; refresh(); } },
    h("option", { value: "" }, all), options.map((x) => h("option", { value: x, selected: filters[key] === x }, label(x))));
  const unique = (key) => [...new Set(o.threads.map((t) => t[key]))].sort();
  return [warnings(o), composer(o),
    needs.length > 0 && [h("h2", {}, "Needs you ", h("span", { class: "count" }, String(needs.length))), h("div", { class: "card" }, needs.map((t) => h("div", { class: "row" }, icon(t.status),
      h("div", { class: "what" }, name(t), h("span", { class: "more" }, `${t.repo} · ${t.needs} · ${ago(t.created_at)}`)),
      h("a", { href: `#/job/${t.id}` }, "Open"), action("Dismiss", () => call(`api/jobs/${t.id}/dismiss`, {})))))],
    h("h2", {}, "Running ", h("span", { class: "count" }, String(o.working.length))),
    h("div", { class: "card" }, o.working.length ? o.working.map((j) => h("div", { class: "row" }, icon(j.status),
      h("div", { class: "what" }, name(j), h("span", { class: "more" }, [j.user, j.repo, j.kind === "review" ? `review of #${j.pr_number}` : j.repair ? `attempt ${j.repair + 1}` : "", state(j.status)[1], j.doing].filter(Boolean).join(" · "))),
      h("span", { class: "side", "data-since": String(j.started_at || j.created_at) }, clock(Date.now() / 1000 - (j.started_at || j.created_at))), stop(j))) : h("div", { class: "pad small" }, "Nothing is running.")),
    h("div", { class: "bar title" }, h("h2", {}, "Recent"), h("span", { class: "push" }), choose("repo", "All repos", unique("repo")), choose("status", "All results", unique("status"), (s) => state(s)[1])),
    h("div", { class: "card" }, recent.length ? recent.slice(0, opened.has("recent") ? recent.length : RECENT).map((t) => h("div", { class: "row" }, icon(t.status),
      h("div", { class: "what" }, name(t), h("span", { class: "more" }, `${t.user ? t.user + " · " : ""}${t.repo} · ${t.kind === "plan" ? "plan, " : t.kind === "review" ? "review, " : ""}${state(t.status)[1]} · ${ago(t.created_at)}`)),
      h("span", { class: "side" }, [clock(t.agent_seconds), changes(t)].filter(Boolean).join(" · ")), t.pr_url && link(t.pr_url, `PR #${t.pr_number}`))) : h("div", { class: "pad small" }, "No jobs here yet.")),
    recent.length > RECENT && !opened.has("recent") && h("div", { class: "bar" }, h("button", { type: "button", onclick: () => { opened.add("recent"); shown = ""; refresh(); } }, `Show all ${recent.length}`)),
    h("h2", {}, "Last 30 days"), numbers(o.stats)];
}

// ---- one conversation ----

// The choices of a question, which the dispatcher writes as "1. Red" or, for several questions, "- 2b: Red".
function question(text, key) {
  const out = [], picked = {};
  for (const line of text.split("\n")) {
    const m = /^(?:- )?(\d+)([a-h]?)[.:] (.+)$/.exec(line);
    if (!m) { out.push(markdown(line)); continue; }
    const group = m[2] ? m[1] : "", value = m[1] + m[2];
    const button = h("button", { type: "button", class: "choice", "aria-pressed": "false", onclick: () => {
      picked[group] = value;
      for (const b of document.querySelectorAll(".choice")) if (b.dataset.group === group) b.setAttribute("aria-pressed", String(b === button));
      drafts[key] = Object.keys(picked).sort((a, b) => a - b).map((g) => picked[g]).join(", ");
      const box = document.querySelector(`textarea[data-key="${key}"]`);
      if (box) { box.value = drafts[key]; box.focus(); }
    } }, `${value}. ${m[3]}`);
    button.dataset.group = group;
    out.push(button);
  }
  return out;
}

function findings(job) {
  const f = job.findings;
  if (!f) return null;
  return f.items.length ? f.items.map((i) => h("div", { class: "text" }, h("p", {}, h("strong", {}, `${i.n}. ${i.severity[0].toUpperCase()}${i.severity.slice(1)}`), i.checked === false && " (not double-checked)", " ", h("code", {}, i.file + (i.line ? `:${i.line}` : "")), "\n", i.problem, "\n", h("span", { class: "small" }, "Example: " + i.failure_example)))) : h("div", { class: "text" }, "No problems found.");
}

function message(job, t, latest) {
  const [, words, colour] = state(job.status), done = Boolean(job.finished_at), key = `reply-${t.jobs[0].thread_id}`;
  const asked = h("div", { class: "said mine" }, h("div", { class: "who" }, job.repair ? `Automatic repair, attempt ${job.repair + 1}` : job.kind === "review" ? "Review" : t.user || "You", h("span", {}, ago(job.created_at)), h("span", {}, job.id)),
    job.kind !== "review" && (job.repair ? h("details", {}, h("summary", {}, "What the agent was told"), h("pre", {}, job.task)) : h("div", { class: "card pad text" }, h("p", {}, job.task))));
  const facts = [clock(job.agent_seconds), job.steps && `${job.steps} steps`, job.output_tokens && `${short(job.input_tokens + job.output_tokens)} tokens`, job.files_changed && `${job.files_changed} file${job.files_changed === 1 ? "" : "s"} ${changes(job)}`];
  const live = h("div", { class: "small", "data-progress": done ? null : job.id });
  const notes = [job.start_note, job.tests_note, ...job.warnings].filter(Boolean);
  const body = h("div", { class: "card pad" },
    job.pr_url && h("p", {}, link(job.pr_url, `Pull request #${job.pr_number}`), job.review_url && [" · ", link(job.review_url, "review on GitHub")]),
    notes.map((n) => h("p", { class: "small" }, "⚠ ", n)),
    job.pr_error && h("p", {}, `${job.kind === "review" ? "The review was not posted" : "No pull request"}: ${job.pr_error}`),
    job.detail && done && job.status !== "no_changes" && h("pre", {}, job.detail),
    job.kind === "review" ? findings(job) : job.summary && (job.status === "needs_input" && latest ? question(job.summary, key) : markdown(job.summary)),
    live,
    section(`steps-${job.id}-${job.status}`, "Steps", `api/jobs/${job.id}/progress`, (d) => h("pre", {}, d.progress.join("\n") || "Nothing yet, or no longer kept.")),
    job.files_changed && section(`diff-${job.id}`, "Changes", `api/jobs/${job.id}/diff`, (d) => d ? diff(d) : h("span", { class: "small" }, "No longer kept.")),
    section(`log-${job.id}-${job.status}`, "Errors and test output", `api/jobs/${job.id}/log`, (d) => h("pre", {}, d)),
    job.kind !== "review" && section(`sites-${job.id}-${job.status}`, "Websites", `api/jobs/${job.id}/sites`, (d) => h("pre", {}, ["allowed", "blocked", "failed"].flatMap((k) => Object.entries(d[k]).map(([s, n]) => `${k}  ${s}  ${n}×`)).join("\n") || "None.")));
  return [asked, h("div", { class: "said" }, h("div", { class: "who" }, h("span", { class: colour }, state(job.status)[0]), words, h("span", {}, facts.filter(Boolean).join(" · ")), !done && stop(job)), body)];
}

function thread(t) {
  const key = `reply-${t.jobs[0].thread_id}`, can = t.can, last = t.jobs[t.jobs.length - 1], main = t.jobs.find((j) => j.id === t.main);
  const send = (text) => async () => {
    if (!text()) throw new Error("Write a reply first.");
    await call(`api/jobs/${t.main}/reply`, { text: text() });
    drafts[key] = "";
  };
  const many = t.review && t.jobs.find((j) => j.id === t.review).findings?.items.length;
  const extra = [
    can.fix && action(many > 1 ? `Fix all ${many} findings` : "Fix the finding", () => call(`api/jobs/${t.review}/fix`, { findings: "all" })),
    can.post && action("Post the review", () => call(`api/jobs/${t.review}/post`, {})),
    can.pr && action(main.pr_branch ? "Update the pull request" : "Open a pull request", () => call(`api/jobs/${t.main}/pr`, {}), { confirm: main.status === "tests_failed" ? "The tests failed. Send it to GitHub as a draft anyway?" : null }),
    can.review && action("Review again", () => call("api/reviews", { target: t.main || last.id })),
    t.again && h("button", { type: "button", onclick: () => compose(t.again) }, "Start over"),
    t.needs && action("Dismiss", () => call(`api/jobs/${last.id}/dismiss`, {}))].filter(Boolean);
  return [h("p", {}, h("a", { href: "#/" }, "← All jobs")), h("h2", {}, t.name, " ", h("span", { class: "count" }, last.repo)), t.user && h("p", { class: "small" }, `This belongs to ${t.user}. You can look at it and stop it, but only they can go on with it.`), t.jobs.map((j) => message(j, t, j.id === t.main)),
    (can.reply || extra.length > 0) && h("div", { class: "card pad" },
      can.reply && field(key, { "aria-label": "Reply", placeholder: main.status === "needs_input" ? "Your answer" : main.kind === "plan" ? "What to change in the plan" : "What to change or do next" }),
      h("div", { class: "bar" }, extra, h("span", { class: "push" }), can.go && action(main.kind === "plan" && main.status !== "needs_input" ? "Build it" : "You decide", send(() => "go")),
        can.reply && action("Send", send(() => (drafts[key] || "").trim()), { main: true })))];
}

// ---- signing in and refreshing ----

function login() {
  clearTimeout(timer);
  shown = topShown = ""; showing++;
  $("top").replaceChildren(h("h1", {}, "Agent sandbox"));
  const token = h("input", { type: "password", autocomplete: "current-password", "aria-label": "Token", required: true });
  $("page").replaceChildren(h("form", { class: "card pad login", onsubmit: async (e) => {
    e.preventDefault();
    try { await call("login", { token: token.value }); refresh(); } catch (error) { notice(error.message); }
  } }, h("div", {}, "To sign in, paste the token that ", h("code", {}, "./agentctl admin"), " shows."),
  h("input", { type: "text", autocomplete: "username", value: "admin", hidden: true }), token, h("button", { class: "main" }, "Sign in")));
  token.focus();
}

// Draws only when something changed, and keeps your cursor where it was.
function draw(data, make) {
  const now = location.hash + JSON.stringify(data, (k, v) => k === "free_memory_gb" ? undefined : v);
  if (now === shown || pressing || document.activeElement?.tagName === "SELECT") return;  // not under your hands
  shown = now;
  const old = document.activeElement, key = old?.dataset?.key, at = key && [old.selectionStart, old.selectionEnd];
  $("page").replaceChildren(...[make()].flat(9).filter(Boolean));
  const box = key && document.querySelector(`textarea[data-key="${key}"]`);
  if (box) { box.focus(); box.setSelectionRange(...at); }
}

async function refresh() {
  clearTimeout(timer);
  const mine = ++showing, id = /^#\/job\/([\w-]+)$/.exec(location.hash)?.[1];
  try {
    const [o, t] = await Promise.all([call("api/overview"), id && call(`api/threads/${id}`)]);
    if (mine !== showing) return;  // you went somewhere else meanwhile
    top(o);
    draw(t || o, () => t ? thread(t) : overview(o));
    document.title = (o.threads.some((x) => x.needs) ? `(${o.threads.filter((x) => x.needs).length}) ` : "") + "Agent sandbox";
    for (const e of document.querySelectorAll("[data-since]")) e.textContent = clock(Date.now() / 1000 - Number(e.dataset.since));
    for (const e of document.querySelectorAll("[data-progress]")) e.textContent = o.working.find((j) => j.id === e.dataset.progress)?.doing || "";
  } catch (e) {
    if (mine !== showing) return;
    if (e.code === 401) return login();
    notice(e.code ? e.message : "The dispatcher does not answer.");
    if (e.code === 404 && id) location.hash = "#/";
  }
  timer = setTimeout(refresh, document.hidden ? 30000 : REFRESH_MS);
}

addEventListener("hashchange", () => { shown = ""; scrollTo(0, 0); refresh(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
refresh();
