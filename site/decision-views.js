// Match the existing dashboard session and counting contract.
async function showViews() {
    const el = document.querySelector("#visits");
    if (!el || location.protocol === "file:") return;
    let counted = false;
    try { counted = sessionStorage.getItem("bokwatch.counted") === "1"; } catch (e) { /* 사생활 보호 모드 등 */ }
    try {
      const r = await fetch("api/views", { method: counted ? "GET" : "POST", cache: "no-store" });
      if (!r.ok) return;
      const v = await r.json();
      if (typeof v.total !== "number") return;
      try { sessionStorage.setItem("bokwatch.counted", "1"); } catch (e) { /* 무시 */ }
      el.textContent = `조회수 오늘 ${v.today.toLocaleString("ko-KR")} · 누적 ${v.total.toLocaleString("ko-KR")}`;
      el.hidden = false;
    } catch (e) { /* 표시 안 함 */ }
  }
showViews()
