"use strict";
const $app = document.getElementById("app"), $toast = document.getElementById("toast");
const h = (tag, a = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(a || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "style") e.style.cssText = v;
    else if (k in e && typeof v !== "string") e[k] = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  if (tag === "textarea" && a.value != null) e.value = a.value;                 // textarea의 value 속성은 화면에 나오지 않는다
  e.append(...kids.flat(9).filter(x => x != null && x !== false)); return e;
};
const mount = (...x) => $app.replaceChildren(...x);
let tt; const toast = (s, bad) => { $toast.textContent = s; $toast.className = "on" + (bad ? " bad" : ""); clearTimeout(tt); tt = setTimeout(() => $toast.className = "", bad ? 6000 : 3200); };
const api = async (path, method = "GET", body) => {
  const o = { method, headers: { "X-Bookframe": "1" } };
  if (body instanceof FormData) o.body = body; else if (body !== undefined) { o.body = JSON.stringify(body); o.headers["Content-Type"] = "application/json"; }
  let r; try { r = await fetch("/api/" + path, o); } catch { throw new Error("서버에 닿지 못했어요. 잠시 뒤 다시 해 주세요"); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { if (r.status === 401 && path !== "login") { M.user = null; route(); } throw new Error(typeof j.error === "string" ? j.error : r.status === 422 ? "입력한 값을 확인해 주세요 (비밀번호는 8자 이상)" : `요청이 실패했어요 (${r.status})`); }
  return j;
};
const guard = f => async (...a) => { try { return await f(...a); } catch (e) { toast(e.message, true); } };
const enc = p => p.split("/").map(encodeURIComponent).join("/");
const size = b => b > 1e6 ? (b / 1e6).toFixed(1) + "MB" : Math.max(1, Math.round(b / 1e3)) + "KB";
let M = {}, S = null;                                  // M: 계정·틀 목록, S: 열려 있는 책

// ── 올리기 ──
const EXT = /\.(md|markdown|txt|docx|zip|jpe?g|png|webp|gif|svg|heic|tiff?|bmp|ttf|otf)$/i, JUNK = /(^|\/)(\.|~\$|node_modules\/|__MACOSX\/)/;
const usable = L => L.filter(([f, p]) => (EXT.test(p) || /(^|\/)book\.json$/.test(p)) && !JUNK.test(p));
async function dropped(dt) {
  const out = [], walk = async (en, base) => {
    if (en.isFile) out.push([await new Promise((a, b) => en.file(a, b)), base + en.name]);
    else { const rd = en.createReader(); for (;;) { const L = await new Promise((a, b) => rd.readEntries(a, b)); if (!L.length) break; for (const x of L) if (!JUNK.test(x.name + (x.isDirectory ? "/" : ""))) await walk(x, base + en.name + "/"); } }
  };
  const es = [...dt.items].map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  for (const e of es) await walk(e, "");
  return usable(es.length ? out : [...dt.files].map(f => [f, f.name]));
}
const pick = (folder, cb) => { const i = h("input", { type: "file", multiple: true }); if (folder) i.webkitdirectory = true; else i.accept = ".md,.markdown,.txt,.docx,.zip,.ttf,.otf,.json,image/*"; i.hidden = true; i.onchange = () => { i.remove(); cb(usable([...i.files].map(f => [f, f.webkitRelativePath || f.name]))); }; i.oncancel = () => i.remove(); document.body.append(i); i.click(); };
async function upload(id, L) {
  const fd = new FormData(); L.forEach(([f, p]) => fd.append("files", f, p)); const r = await api(`books/${id}/files`, "POST", fd);
  if (r.note) toast(r.note); else if (r.skipped.length) toast(`쓸 수 없는 파일 ${r.skipped.length}개는 뺐어요: ${r.skipped.slice(0, 3).join(", ")}`); return r;
}
function dropzone(el, cb) {
  let n = 0; const on = v => el.classList.toggle("over", v);
  el.addEventListener("dragenter", e => { e.preventDefault(); n++; on(true); }); el.addEventListener("dragover", e => e.preventDefault());
  el.addEventListener("dragleave", () => { if (!--n) on(false); }); el.addEventListener("drop", async e => { e.preventDefault(); n = 0; on(false); cb(await dropped(e.dataTransfer)); }); return el;
}

// ── 로그인 ──
function auth(join = false) {
  const f = k => form.elements[k].value;
  const form = h("form", { onsubmit: guard(async e => { e.preventDefault(); await api(join ? "signup" : "login", "POST", { email: f("email"), password: f("password"), ...(join && { name: f("name") }) }); M = await api("me"); route(); }) },
    h("h2", {}, join ? "새 계정 만들기" : "로그인"),
    join && h("label", {}, "이름 또는 출판사", h("input", { name: "name", required: true, autocomplete: "organization" })),
    h("label", {}, "이메일", h("input", { name: "email", type: "email", required: true, autocomplete: "username" })),
    h("label", {}, join ? "비밀번호 (8자 이상)" : "비밀번호", h("input", { name: "password", type: "password", required: true, minLength: join ? 8 : 1, autocomplete: join ? "new-password" : "current-password" })),
    h("button", { class: "primary", type: "submit" }, join ? "시작하기" : "로그인"),
    M.signup && h("button", { class: "link", type: "button", onclick: () => auth(!join) }, join ? "이미 계정이 있어요" : "계정 만들기"));
  mount(h("div", { class: "auth" }, h("div", { class: "pitch" }, h("div", { class: "logo" }, "bookframe"), h("h1", {}, "원고를 놓으면", h("br"), "책이 됩니다"),
    h("p", {}, "Word나 마크다운 원고와 그림을 올리면 디자인을 고르고, 차례와 쪽 번호를 매기고, 어색한 빈칸을 줄여 인쇄소에 보낼 PDF까지 만들어요.")), form));
}

// ── 책장 ──
async function library() {
  const L = await api("books");
  const make = guard(async files => {
    if (!files.length) return toast("원고 파일(.md .txt .docx)이 보이지 않아요", true);
    const first = files.find(([, p]) => /\.(docx|md|txt|markdown|zip)$/i.test(p)); if (!first) return toast("그림만 있어요. 원고 파일도 함께 올려 주세요", true);
    const name = (first[1].includes("/") ? first[1].split("/")[0] : first[1].replace(/\.\w+$/, "")).normalize("NFC");
    zone.replaceChildren(h("h2", {}, "올리는 중이에요"), h("p", {}, `${name} · 파일 ${files.length}개`), h("div", { class: "prog", style: "margin:auto" }));
    let id; try { id = (await api("books", "POST", { name })).id; await upload(id, files); } catch (e) { if (id) await api(`books/${id}`, "DELETE").catch(() => {}); library(); throw e; }
    try { const r = await api(`books/${id}/auto`, "POST"); await api(`books/${id}/renders`, "POST", { kind: "web" }); toast(r.why.join(". ")); } catch (e) { toast(e.message, true); }
    location.hash = `#/book/${id}`;
  });
  const zone = dropzone(h("div", { class: "drop" }, h("h2", {}, "원고를 여기에 놓으세요"), h("p", {}, "Word, 마크다운, 텍스트와 그림. 폴더나 zip째 놓아도 돼요."),
    h("div", { class: "row" }, h("button", { class: "primary", onclick: () => pick(false, make) }, "파일 고르기"), h("button", { onclick: () => pick(true, make) }, "폴더 고르기"))), make);
  mount(h("header", { class: "top" }, h("span", { class: "logo grow" }, "bookframe"), h("span", { class: "hint" }, M.user.name), h("button", { class: "link", onclick: guard(async () => { await api("logout", "POST"); M = await api("me"); route(); }) }, "로그아웃")),
    h("main", { class: "lib" }, zone, h("div", { class: "shelf" }, L.map(b => h("button", { class: "bk", onclick: () => location.hash = `#/book/${b.id}` },
      h("div", { class: "cv" }, b.render ? h("img", { src: `/api/renders/${b.render}/book/1.png?w=400`, alt: "", loading: "lazy" }) : h("span", {}, "아직 조판 전")), h("b", {}, b.name), h("small", {}, new Date(b.updated * 1000).toLocaleDateString("ko-KR")))))));
}

// ── 편집 화면 ──
const TABS = [["src", "원고"], ["design", "디자인"], ["info", "책 정보"], ["figs", "그림"], ["out", "내보내기"]];
async function editor(id) {
  const b = await api(`books/${id}`); S = { id, b, tab: b.renders.length ? "design" : "src", page: 1, grid: false, show: null, o: null, dirty: false };
  const me = S, name = h("input", { class: "name", value: b.name, "aria-label": "책 이름", onchange: guard(async e => { S.b = await api(`books/${id}`, "PATCH", { name: e.target.value || b.name }); }) });
  S.$side = h("div", { class: "side" }); S.$view = h("div", { class: "view" }); S.$go = h("button", { class: "primary", onclick: () => run("web") }, "전체 조판");
  mount(h("div", { class: "ed" }, h("header", { class: "top" }, h("button", { class: "link", onclick: () => location.hash = "#/", "aria-label": "책장으로" }, "← 책장"), name, h("span", { class: "grow" }), S.$go), h("div", { class: "work" }, S.$side, S.$view)));
  side(); view(); await reoutline(); if (S === me) poll();
}
const reoutline = async () => { const me = S; try { const o = await api(`books/${me.id}/outline`); me.o = o; me.oerr = null; } catch (e) { me.o = null; me.oerr = e.message; } if (S === me) side(); };
const active = () => S.b.renders.filter(r => r.status === "queued" || r.status === "running");
const shown = () => S.b.renders.find(r => r.id === S.show && r.status === "done") || S.b.renders.find(r => r.status === "done");
let pt; async function poll() {
  clearTimeout(pt); const me = S; if (!me) return;
  if (active().length) {
    const was = new Set(active().map(r => r.id)); let b; try { b = await api(`books/${me.id}`); } catch { pt = setTimeout(poll, 3000); return; } if (S !== me) return; me.b = b;
    for (const r of b.renders) if (was.has(r.id) && r.status !== "queued" && r.status !== "running") {
      if (r.status === "done") { const prev = me.kind; me.show = r.id; me.kind = r.kind; if (prev !== r.kind || r.kind === "sample") me.page = r.kind === "sample" ? Math.min(me.page, r.report.pages) : 1; else me.page = Math.min(me.page, r.report.pages); if (r.kind !== "sample") { toast(`${r.report.pages}쪽 책이 됐어요`); if (me.tab === "out") side(); } }
      else if (r.status === "failed") toast(r.error, true);
    }
    view(); pt = setTimeout(poll, 700);
  }
}
const run = guard(async kind => { await flush(); const { id } = await api(`books/${S.id}/renders`, "POST", { kind }); S.want = id; S.b = await api(`books/${S.id}`); view(); if (S.tab === "out") side(); poll(); });

// 설정 바꾸기: 잠깐 모았다가 저장하고, 디자인이면 견본을 다시 뽑는다
let st, todo = null; const flush = async () => { clearTimeout(st); if (!todo) return; const t = todo; todo = null; const old = t.me.b; try { t.me.b = await api(`books/${t.me.id}`, "PATCH", { settings: t.me.b.settings }); } catch (e) { t.me.b = await api(`books/${t.me.id}`); if (S === t.me) side(); throw e; } if (S !== t.me) return; if (t.outline) await reoutline(); if (t.side) side(); view(); if (t.sample) { await api(`books/${t.me.id}/renders`, "POST", { kind: "sample" }); t.me.b = await api(`books/${t.me.id}`); view(); poll(); } };
const set = (fn, o = {}) => { fn(S.b.settings); todo = { me: S, sample: o.sample || todo?.sample, outline: o.outline || todo?.outline, side: o.side || todo?.side }; clearTimeout(st); st = setTimeout(guard(flush), o.now ? 0 : 500); };
const theme = (k, v, o = {}) => set(s => { s.theme = { ...(s.theme || {}), [k]: v }; }, { sample: true, ...o });

function side() {
  const p = S.$side.querySelector(".pane"), top = p && p.dataset.tab === S.tab ? p.scrollTop : 0;
  const pane = h("div", { class: "pane", "data-tab": S.tab }, S.b.problem && h("div", { class: "warn bad" }, S.b.problem), PANES[S.tab]());
  S.$side.replaceChildren(h("div", { class: "tabs", role: "tablist" }, TABS.map(([k, n]) => h("button", { role: "tab", "aria-selected": String(S.tab === k), onclick: () => { S.tab = k; side(); } }, n))), pane); pane.scrollTop = top;
}
const sec = (t, extra, ...k) => h("section", { class: "sec" }, h("h3", {}, t, extra), k);
const warns = L => L.length ? h("div", { class: "warn" }, h("ul", {}, L.slice(0, 40).map(w => h("li", {}, w)))) : null;

const PANES = {
  src() {
    const o = S.o, texts = S.b.files.filter(f => f.kind === "text" || f.kind === "docx"), order = o ? o.manuscript : [], rest = texts.filter(f => !order.includes(f.path));
    const add = guard(async L => { if (!L.length) return toast("쓸 수 있는 파일이 없어요", true); toast("올리는 중이에요"); await upload(S.id, L); S.b = await api(`books/${S.id}`); await reoutline(); view(); });
    const use = L => set(s => { s.manuscript = L; }, { outline: true, now: true });
    const move = (i, d) => { const L = [...order]; [L[i], L[i + d]] = [L[i + d], L[i]]; use(L); };
    const line = (p, i) => { const f = texts.find(x => x.path === p); return h("div", {}, h("input", { type: "checkbox", checked: i >= 0, "aria-label": `${p} 책에 넣기`, onchange: () => use(i >= 0 ? order.filter(x => x !== p) : [...order, p]) }),
      f && f.kind === "text" ? h("button", { class: "link n", style: "text-align:left", title: "눌러서 고치기", onclick: () => edit(p) }, p) : h("span", { class: "n", title: p }, p),
      i > 0 && h("button", { class: "link", "aria-label": "위로", onclick: () => move(i, -1) }, "↑"), i >= 0 && i < order.length - 1 && h("button", { class: "link", "aria-label": "아래로", onclick: () => move(i, 1) }, "↓"),
      i < 0 && h("button", { class: "link", "aria-label": `${p} 지우기`, onclick: guard(async () => { if (!confirm(`${p} 파일을 지울까요?`)) return; await api(`books/${S.id}/files/${enc(p)}`, "DELETE"); S.b = await api(`books/${S.id}`); side(); }) }, "지우기")); };
    const imgs = S.b.files.filter(f => f.kind === "image").length;
    return [
      sec("원고 파일", h("span", { class: "row" }, h("button", { class: "small", onclick: () => pick(false, add) }, "파일 추가"), h("button", { class: "small", onclick: () => pick(true, add) }, "폴더")),
        S.oerr && h("div", { class: "warn bad" }, S.oerr), texts.length ? h("div", { class: "list" }, order.map((p, i) => line(p, i)), rest.map(f => line(f.path, -1))) : dropzone(h("div", { class: "drop" }, "원고를 여기에 놓으세요"), add),
        h("p", { class: "hint" }, `그림 ${imgs}장이 함께 있어요. 같은 이름으로 다시 올리면 바뀝니다.`)),
      o && sec("읽어낸 구조", null, h("div", { class: "list" }, o.sections.map(c => h("div", { class: c.kind === "part" ? "part" : "" }, h("small", {}, c.label), h("span", { class: "n", title: c.title }, c.title), c.kind === "chapter" && h("small", {}, `${c.chars.toLocaleString()}자`)))), warns(o.warnings)),
      sec("원고 다듬기", null, ...[["join_broken_lines", "문장 중간에서 끊긴 문단 잇기"], ["renumber_sections", "“1) 제목” 절 번호 다시 매기기"], ["opening_images_full_page", "여는 글의 첫 그림을 전면으로"]].map(([k, t]) => h("label", { class: "chk" }, h("input", { type: "checkbox", checked: !!S.b.effective?.[k], onchange: e => set(s => { s[k] = e.target.checked; }, { outline: true }) }), t)),
        h("label", { class: "chk" }, h("input", { type: "checkbox", checked: S.b.effective?.soft_breaks === "break", onchange: e => set(s => { s.soft_breaks = e.target.checked ? "break" : "space"; }, { outline: true }) }), "문단 안 줄바꿈 살리기"),
        h("label", {}, "장으로 볼 제목 단계", h("select", { onchange: e => set(s => { s.chapter_level = +e.target.value || "auto"; }, { outline: true }) }, [["auto", "알아서"], [1, "큰 제목 (#, 제목 1)"], [2, "중간 제목 (##, 제목 2)"], [3, "작은 제목 (###, 제목 3)"]].map(([v, t]) => h("option", { value: String(v), selected: String(S.b.effective?.chapter_level) === String(v) }, t))))),
      sec("책 지우기", null, h("button", { onclick: guard(async () => { if (!confirm(`‘${S.b.name}’의 원고와 PDF를 모두 지울까요? 되돌릴 수 없어요.`)) return; await api(`books/${S.id}`, "DELETE"); location.hash = "#/"; }) }, "이 책 지우기")),
    ];
  },
  design() {
    const e = S.b.effective; if (!e) return [h("p", { class: "hint" }, "설정을 먼저 바로잡아 주세요.")]; const t = e.theme, fonts = S.b.files.filter(f => f.kind === "font");
    const slide = (k, n, a, z, step, u = "") => { const out = h("output", {}, t[k] + u); return h("label", { class: "slide" }, n, h("input", { type: "range", min: String(a), max: String(z), step: String(step), value: String(t[k]), oninput: x => { out.textContent = x.target.value + u; }, onchange: x => theme(k, +x.target.value) }), out); };
    const color = (k, n) => h("label", {}, h("input", { type: "color", value: t[k], onchange: x => theme(k, x.target.value.toUpperCase()) }), n);
    const colors = p => set(s => { const c = { ...(s.theme || {}) }; for (const k of ["navy", "accent", "paper", "line"]) { if (p) c[k] = p[k]; else delete c[k]; } s.theme = c; }, { sample: true, side: true, now: true });
    const page = typeof t.page === "string" ? t.page : "custom", custom = t.size;
    const bold = p => fonts.find(f => /bold|700/i.test(f.path) && f.path.split("/").pop().slice(0, 4) === p.split("/").pop().slice(0, 4))?.path || p;
    return [
      h("button", { class: "dark", onclick: guard(async () => { await flush(); const r = await api(`books/${S.id}/auto`, "POST"); S.b = r.book; toast(r.why.join(". ")); side(); await api(`books/${S.id}/renders`, "POST", { kind: "sample" }); S.b = await api(`books/${S.id}`); view(); poll(); }) }, "원고에 맞춰 알아서 디자인"),
      sec("디자인 틀", null, h("div", { class: "tpls" }, M.templates.map(x => { const c = { ...M.defaults, ...x.theme }; return h("button", { class: "tpl", "aria-pressed": String(t.template === x.id), onclick: () => set(s => { const o = s.theme || {}; s.theme = { template: x.id, ...(o.page && { page: o.page }), ...(o.serif && { serif: o.serif }) }; }, { sample: true, side: true, now: true }) },
        h("div", { class: `mini ${x.id}`, style: `--n:${c.navy};--a:${c.accent}` }, h("div", { class: "h" }, h("i", { class: "k" }), h("i", { class: "t" })), h("i"), h("i"), h("i"), h("i")), h("b", {}, x.name), h("small", {}, x.desc)); }))),
      sec("판형과 여백", null, h("label", {}, "판형", h("select", { onchange: x => theme("page", x.target.value === "custom" ? [...custom] : x.target.value, { side: true }) }, Object.entries(M.pages).map(([k, v]) => h("option", { value: k, selected: k === page }, `${k} (${v[0]}×${v[1]}mm)`)), h("option", { value: "custom", selected: page === "custom" }, "직접 입력"))),
        page === "custom" && h("div", { class: "two" }, ["가로 mm", "세로 mm"].map((n, i) => h("label", {}, n, h("input", { type: "number", min: "80", max: "400", value: String(custom[i]), onchange: x => { const c = [...S.b.effective.theme.size]; c[i] = +x.target.value; theme("page", c); } })))),
        h("div", { class: "four" }, [["위", 0], ["아래", 2], ["왼쪽", 3], ["오른쪽", 1]].map(([n, i]) => h("label", {}, n, h("input", { type: "number", min: "5", max: "60", step: "0.5", value: String(t.margin[i]), onchange: x => { const m = [...S.b.effective.theme.margin]; m[i] = +x.target.value; S.b.effective.theme.margin = m; theme("margin", m); } }))))),
      sec("본문 글자", null, h("label", {}, "글꼴", h("select", { onchange: x => { const v = x.target.value; set(s => { const c = { ...(s.theme || {}) }; if (v.startsWith("file:")) c.serif = { 400: v.slice(5), 700: bold(v.slice(5)) }; else { c.body_font = v; delete c.serif; } s.theme = c; }, { sample: true }); } },
        Object.entries(M.fonts).map(([k, n]) => h("option", { value: k, selected: !t.serif["400"] && t.body_font === k }, n)), fonts.map(f => h("option", { value: "file:" + f.path, selected: t.serif["400"] === f.path }, `올린 글꼴: ${f.path.split("/").pop()}`)))),
        slide("font_size", "크기", 7.5, 13, .1, "pt"), slide("line_height", "줄 간격", 1.4, 2.2, .02),
        h("label", { class: "chk" }, h("input", { type: "checkbox", checked: t.line_break === "char", onchange: x => theme("line_break", x.target.checked ? "char" : "word") }), "글자 단위로 줄바꿈 (줄 끝과 낱말 사이가 고르게)"),
        h("label", { class: "chk" }, h("input", { type: "checkbox", checked: t.header, onchange: x => theme("header", x.target.checked) }), "쪽 위에 책·장 제목 넣기"),
        h("p", { class: "hint" }, "쓰고 싶은 글꼴이 없으면 원고 탭에서 ttf·otf 파일을 올려 주세요.")),
      sec("색", h("span", { class: "row" }, S.o?.palette && h("button", { class: "small", onclick: () => colors(S.o.palette) }, "표지에서 고르기"), h("button", { class: "small", onclick: () => colors(null) }, "기본색")), h("div", { class: "cols" }, color("navy", "제목"), color("accent", "강조"), color("paper", "바탕"), color("line", "선"))),
    ];
  },
  info() {
    const e = S.b.effective; if (!e) return []; const imgs = S.b.files.filter(f => f.kind === "image");
    const f = (k, n, a = {}) => h("label", {}, n, h("input", { value: e[k], ...a, onchange: x => set(s => { s[k] = x.target.value.trim(); }, { outline: true }) }));
    const cover = (k, n) => { const cur = e[k] || S.o?.[k] || ""; return h("label", {}, n, h("select", { onchange: x => set(s => { s[k] = x.target.value; }, { outline: true, side: true }) }, h("option", { value: "" }, "없음 (이름이 cover·표지면 자동)"), imgs.map(i => h("option", { value: i.path, selected: i.path === cur }, i.path))), cur && imgs.some(i => i.path === cur) && h("img", { src: `/api/books/${S.id}/thumb/${enc(cur)}`, alt: n, style: "margin-top:8px;height:130px;border-radius:3px;box-shadow:0 1px 5px #0003" })); };
    const co = e.colophon.length ? e.colophon : [], put = L => set(s => { s.colophon = L; }, { side: true, now: true });
    return [
      sec("제목과 저자", null, f("title", "제목"), h("label", {}, "속표지 줄 나눔 (비우면 한 줄)", h("textarea", { rows: 3, value: e.title_lines.join("\n"), onchange: x => set(s => { s.title_lines = x.target.value.split("\n").map(y => y.trim()).filter(Boolean); }) })), f("subtitle", "부제"), f("author", "지은이"), f("edition", "판 표시", { placeholder: "예: 개정판" })),
      sec("표지", null, h("div", { class: "two" }, cover("cover", "앞표지"), cover("back_cover", "뒤표지"))),
      sec("판권지", h("button", { class: "small", onclick: () => put(co.length ? [...co, ["", ""]] : ["발행일", "지은이", "펴낸이", "펴낸곳", "출판등록", "주소", "전자우편", "ISBN", "값"].map(k => [k, k === "지은이" ? e.author : ""])) }, co.length ? "줄 추가" : "판권지 넣기"),
        co.map((r, i) => h("div", { class: "kv" }, ...[0, 1].map(j => h("input", { value: r[j], "aria-label": j ? `${r[0]} 내용` : "항목", onchange: x => { const L = S.b.effective.colophon.map(y => [...y]); L[i][j] = x.target.value; S.b.effective.colophon = L; set(s => { s.colophon = L; }); } })), h("button", { "aria-label": "줄 지우기", onclick: () => put(co.filter((_, x) => x !== i)) }, "✕"))),
        co.length > 0 && h("p", { class: "hint" }, "내용이 빈 줄도 그대로 실려요. 필요 없는 줄은 지워 주세요."),
        h("label", {}, "저작권 문구", h("textarea", { rows: 3, value: e.copyright, onchange: x => set(s => { s.copyright = x.target.value; }) }))),
      sec("언어", null, h("select", { "aria-label": "언어", onchange: x => set(s => { s.lang = x.target.value; }) }, [["ko", "한국어"], ["en", "English"]].map(([v, n]) => h("option", { value: v, selected: e.lang === v }, n)))),
    ];
  },
  figs() {
    const L = (S.o?.figures || []).filter(p => p !== S.o.cover && p !== S.o.back_cover), cur = S.b.effective?.figures || {};
    return [h("p", { class: "hint" }, L.length ? "그림마다 가장 크게 쓸 크기를 정해요. 쪽이 어색하게 비면 조판하면서 조금 줄이거나 뒤로 옮겨요." : "원고에 그림이 없어요."), h("div", { class: "figs" }, L.map(p => h("div", { class: "fig" }, h("img", { src: `/api/books/${S.id}/thumb/${enc(p)}`, alt: p, loading: "lazy" }), h("small", { title: p }, p.split("/").pop()),
      h("select", { "aria-label": `${p} 크기`, onchange: x => set(s => { const f = { ...(s.figures || {}) }; if (x.target.value === "medium") delete f[p]; else f[p] = x.target.value; s.figures = f; }) }, [["small", "작게"], ["medium", "보통"], ["large", "크게"], ["page", "한 쪽 가득"]].map(([v, n]) => h("option", { value: v, selected: (cur[p] || cur[p.split("/").pop()] || "medium") === v }, n))))))];
  },
  out() {
    const e = S.b.effective; if (!e) return []; const last = k => S.b.renders.find(r => r.kind === k && r.status === "done"), busy = k => active().some(r => r.kind === k), W = last("web"), P = last("print"), pr = e.print;
    const dl = (r, w, t) => h("button", { onclick: () => { location.href = `/api/renders/${r.id}/${w}.pdf`; } }, t);
    const num = (k, n, a, z, step) => h("label", {}, n, h("input", { type: "number", min: String(a), max: String(z), step: String(step), value: String(pr[k]), onchange: x => set(s => { s.print = { ...(s.print || {}), [k]: +x.target.value }; }) }));
    const chk = (n, on, f) => h("label", { class: "chk" }, h("input", { type: "checkbox", checked: on, onchange: x => set(s => { s.print = { ...(s.print || {}), ...f(x.target.checked) }; }) }), n);
    const old = r => r.stale && h("div", {}, h("span", { class: "tag old" }, "바뀐 내용이 아직 안 들어갔어요"));
    return [
      h("div", { class: "out" }, h("h3", {}, "화면용 PDF"), h("p", { class: "hint" }, "표지, 책갈피, 눌리는 차례가 들어가요. 웹 배포나 교정용으로 쓰세요."), W && old(W),
        h("div", { class: "row" }, h("button", { class: W && !W.stale ? "" : "primary", disabled: busy("web"), onclick: () => run("web") }, busy("web") ? "조판 중" : W ? "다시 조판" : "조판하기"), W && dl(W, "book", `받기 (${W.report.pages}쪽, ${size(W.report.bytes)})`))),
      h("div", { class: "out" }, h("h3", {}, "인쇄용 PDF"), h("p", { class: "hint" }, "본문과 표지 펼침면을 따로 만들어요. 도련과 재단선이 들어가고, 책등 너비는 쪽수로 계산해요."), P && old(P),
        h("div", { class: "two" }, num("bleed", "도련 (mm)", 0, 10, .5), num("sheet_mm", "종이 한 장 두께 (mm)", .03, .5, .005)),
        h("label", {}, "쪽수 맞춤", h("select", { onchange: x => set(s => { s.print = { ...(s.print || {}), pad: +x.target.value }; }) }, [1, 2, 4, 8, 16].map(v => h("option", { value: String(v), selected: pr.pad === v }, v === 1 ? "맞추지 않음" : `${v}의 배수로 빈 쪽 채우기`)))),
        chk("장을 오른쪽(홀수) 쪽에서 시작", pr.chapter_start === "right", v => ({ chapter_start: v ? "right" : "any" })), chk("재단선 넣기", pr.marks, v => ({ marks: v })),
        h("div", { class: "row" }, h("button", { class: P && !P.stale ? "" : "primary", disabled: busy("print"), onclick: () => run("print") }, busy("print") ? "조판 중" : P ? "다시 만들기" : "만들기"), P && dl(P, "book", `본문 (${P.report.pages}쪽)`), P && dl(P, "cover", "표지")),
        P && h("p", { class: "hint" }, `책등 ${P.report.spine_mm}mm. 종이 두께는 인쇄소에 물어본 값으로 넣어 주세요.`), h("p", { class: "hint" }, "색은 RGB로 나가요. 인쇄소가 CMYK 파일을 원하면 변환을 맡겨 주세요.")),
      (P || W) && sec("점검 결과", null, warns([...new Set([...(W?.report.warnings || []), ...(P?.report.warnings || [])])]) || h("p", { class: "hint" }, "걸리는 곳이 없어요.")),
    ];
  },
};

const edit = guard(async path => {
  const { text } = await api(`books/${S.id}/text/${enc(path)}`), ta = h("textarea", { value: text, spellcheck: false, "aria-label": path }); let same = text;
  const save = guard(async () => { await api(`books/${S.id}/text/${enc(path)}`, "PUT", { text: ta.value }); same = ta.value; S.b = await api(`books/${S.id}`); toast("저장했어요. 다시 조판하면 책에 들어가요"); await reoutline(); view(); });
  const d = h("dialog", { oncancel: e => { if (ta.value !== same && !confirm("저장하지 않고 닫을까요?")) e.preventDefault(); }, onclose: () => d.remove() }, h("div", { class: "in" }, h("div", { class: "row" }, h("b", { class: "grow" }, path), h("button", { onclick: () => { if (ta.value === same || confirm("저장하지 않고 닫을까요?")) d.close(); } }, "닫기"), h("button", { class: "primary", onclick: save }, "저장")), ta));
  ta.onkeydown = e => { if ((e.metaKey || e.ctrlKey) && e.key === "s") { e.preventDefault(); save(); } }; document.body.append(d); d.showModal();
});

// ── 미리보기 ──
const spreadOf = (n, total) => n <= 1 ? [1] : [n - n % 2, n - n % 2 + 1].filter(x => x <= total);
const goto = n => { const r = shown(); if (!r) return; S.page = Math.max(1, Math.min(r.report.pages, n)); view(); };
const flip = d => { const r = shown(), s = spreadOf(S.page, r.report.pages); goto(d > 0 ? s.at(-1) + 1 : s[0] - 1); };
let vkey = "";
function view() {
  const r = shown(), run1 = active()[0], v = S.$view; S.$go.disabled = active().some(x => x.kind === "web");
  const busy = run1 && h("div", { class: "busy" }, run1.status === "queued" ? "차례를 기다리는 중" : { sample: "견본을 뽑는 중", web: "조판 중", print: "인쇄용을 만드는 중" }[run1.kind] + (run1.log.length ? ` · ${run1.log.at(-1)}` : ""));
  if (!r) { vkey = ""; const bad = S.b.renders[0]?.status === "failed" && S.b.renders[0]; v.replaceChildren(h("div", { class: "bar" }), h("div", { class: "stage" }, run1 ? h("div", { class: "empty" }, h("h2", {}, "책을 짜고 있어요"), h("div", { class: "prog" }), h("p", { class: "hint" }, run1.log.at(-1) || "원고를 읽는 중")) : h("div", { class: "empty" }, h("h2", {}, bad ? "조판하지 못했어요" : "아직 조판 전이에요"), h("p", {}, bad ? bad.error : "전체 조판을 누르면 책 모양을 볼 수 있어요."), h("button", { class: "primary", onclick: () => run("web") }, "전체 조판")))); return; }
  const total = r.report.pages, pages = spreadOf(S.page, total), stage = v.querySelector(".stage, .grid");
  const done = S.b.renders.filter(x => x.status === "done"), kinds = { sample: "견본", web: "화면용", print: "인쇄용" }, label = r.kind === "sample" && "앞부분만 뽑은 견본";
  const bar = h("div", { class: "bar" }, done.length > 1 && h("select", { "aria-label": "조판본", onchange: e => { S.show = e.target.value; const x = shown(); S.kind = x.kind; S.page = Math.min(S.page, x.report.pages); view(); } }, done.map(x => h("option", { value: x.id, selected: x === r }, `${kinds[x.kind]} ${x.report.pages}쪽 · ${new Date(x.finished * 1000).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" })}`))),
    label && h("span", { class: "tag hide-s" }, label), r.stale && r.kind !== "sample" && !run1 && h("span", { class: "tag old", title: "전체 조판을 다시 눌러 주세요" }, "바뀐 내용 있음"), h("span", { class: "grow" }),
    r.kind === "print" && h("button", { class: "small", onclick: () => { S.wrap = !S.wrap; S.grid = false; view(); } }, S.wrap ? "본문 보기" : "표지 보기"),
    h("select", { class: "hide-s", "aria-label": "차례로 가기", onchange: e => { S.grid = false; goto(+e.target.value); } }, h("option", { value: String(S.page) }, "차례로 가기"), r.report.outline.map(o => h("option", { value: String(o.page) }, `${o.part ? "" : "  "}${o.title} · ${o.page}`))),
    h("button", { class: "small", onclick: () => { S.grid = !S.grid; view(); } }, S.grid ? "펼쳐 보기" : "한눈에 보기"));
  const wrap = S.wrap && r.kind === "print" && !S.grid, nav = h("div", { class: "bar nav" }, wrap ? h("span", {}, `표지 펼침면 · 책등 ${r.report.spine_mm}mm`) : !S.grid && [h("button", { class: "small", "aria-label": "이전 쪽", disabled: pages[0] === 1, onclick: () => flip(-1) }, "←"), h("input", { type: "number", min: "1", max: String(total), value: String(S.page), "aria-label": "쪽 번호", onchange: e => goto(+e.target.value || 1) }), h("span", {}, `/ ${total}쪽`), h("button", { class: "small", "aria-label": "다음 쪽", disabled: pages.at(-1) === total, onclick: () => flip(1) }, "→")]);
  const box = v.getBoundingClientRect(), key = [r.id, wrap, S.grid, S.grid ? "" : pages, Math.round(box.width), Math.round(box.height)].join();
  if (stage && key === vkey) { stage.querySelector(".busy")?.remove(); if (busy && !S.grid) stage.prepend(busy); v.children[0].replaceWith(bar); if (document.activeElement?.closest?.(".nav")) return; v.children[2]?.replaceWith(nav); return; }
  vkey = key; let mid;
  if (S.grid) mid = h("div", { class: "grid" }, Array.from({ length: total }, (_, i) => h("button", { "aria-label": `${i + 1}쪽`, onclick: () => { S.grid = false; goto(i + 1); } }, h("img", { src: `/api/renders/${r.id}/book/${i + 1}.png?w=260`, alt: "", loading: "lazy", style: `aspect-ratio:${ratio(r)}` }), i + 1)));
  else if (wrap) mid = h("div", { class: "stage" }, busy, h("div", { class: "spread" }, h("img", { src: `/api/renders/${r.id}/cover/1.png?w=1600`, alt: "표지 펼침면", style: `max-width:${Math.round(box.width - 56)}px;max-height:${Math.round(box.height - 108)}px` })));
  else {
    const H = box.height - 108, W = box.width - 56, k = ratio(r), ph = Math.min(H, W / k / (pages.length > 1 ? 2 : 1)), pw = Math.floor(ph * k), px = Math.min(1800, Math.ceil(pw * Math.min(2, devicePixelRatio || 1) / 100) * 100), url = n => `/api/renders/${r.id}/book/${n}.png?w=${px}`;
    mid = h("div", { class: "stage" }, busy, h("div", { class: "spread" }, pages.map(n => h("img", { src: url(n), alt: `${n}쪽`, width: pw, height: Math.floor(ph) })))); for (const n of spreadOf(pages.at(-1) + 1, total)) if (n > pages.at(-1)) new Image().src = url(n);
  }
  v.replaceChildren(bar, mid, nav);
}
const ratio = r => { const t = r.report.size || [148, 210]; return t[0] / t[1]; };
addEventListener("keydown", e => { if (!S || S.grid || !shown() || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || document.querySelector("dialog[open]")) return; if (e.key === "ArrowRight") flip(1); else if (e.key === "ArrowLeft") flip(-1); });
let rt; addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => S && view(), 120); });
addEventListener("dragover", e => e.preventDefault()); addEventListener("drop", e => e.preventDefault());

// ── 길 찾기 ──
const route = guard(async () => { clearTimeout(pt); if (todo) await flush().catch(() => {}); S = null; vkey = ""; if (!M.user) return auth(); const m = location.hash.match(/^#\/book\/(\w+)$/); try { await (m ? editor(m[1]) : library()); } catch (e) { if (m && M.user) location.hash = "#/"; throw e; } });
addEventListener("hashchange", route);
guard(async () => { M = await api("me"); route(); })();
