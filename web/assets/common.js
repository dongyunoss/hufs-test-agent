/* HUFS Test Agent — 모든 화면이 같이 쓰는 작은 도구 */
const HTA = (() => {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // 서버와 주고받기. 실패하면 { status, error, data } 를 던진다.
  async function api(path, body) {
    const headers = {};
    const key = sessionStorage.getItem("hta-proctor-key");
    if (key) headers["X-Proctor-Key"] = key;
    let res;
    try {
      res = await fetch(path, body === undefined
        ? { headers, cache: "no-store" }
        : { method: "POST", headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify(body) });
    } catch (e) {
      throw { status: 0, error: "서버에 연결할 수 없습니다.", data: {} };
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw { status: res.status, error: data.error || "요청을 처리하지 못했습니다.", data };
    return data;
  }

  // 학생 입장 정보 (이 탭에서만 유지)
  const session = {
    get() { try { return JSON.parse(sessionStorage.getItem("hta-session") || "null"); } catch (e) { return null; } },
    set(v) { sessionStorage.setItem("hta-session", JSON.stringify(v)); },
    clear() { sessionStorage.removeItem("hta-session"); },
  };
  // 도우미 프로그램이 시험 사이트를 열 때 주소에 붙여 준 번호 (?agent=...)
  const agentId = {
    capture() {
      const u = new URL(location.href), a = u.searchParams.get("agent");
      if (a) {
        localStorage.setItem("hta-agent", a);
        u.searchParams.delete("agent");
        history.replaceState(null, "", u.pathname + (u.search || "") + u.hash);
      }
      return a;
    },
    get() { return localStorage.getItem("hta-agent") || ""; },
  };

  function toast(text, kind = "", ms = 5000) {
    let box = $("#toasts");
    if (!box) { box = document.createElement("div"); box.id = "toasts"; box.setAttribute("aria-live", "polite"); document.body.appendChild(box); }
    const el = document.createElement("div");
    el.className = "toast " + kind;
    el.setAttribute("role", kind === "danger" ? "alert" : "status");   // 화면 읽기 프로그램에도 알림이 읽히게
    el.textContent = text;
    box.appendChild(el);
    setTimeout(() => el.remove(), ms);
  }

  const clock = ms => {
    const s = Math.max(0, Math.round(ms / 1000));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
    return (h ? h + ":" : "") + String(m).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
  };
  const timeOf = ms => new Date(ms).toLocaleTimeString("ko-KR", { hour12: false });
  const secs = s => s >= 60 ? `${Math.floor(s / 60)}분 ${s % 60}초` : `${s}초`;

  return { $, $$, esc, api, session, agentId, toast, clock, timeOf, secs };
})();
