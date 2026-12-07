/* Shared, pure status presentation; also exercised by the regression tests. */
(function (root) {
  "use strict";
  const names = { ecos: "ECOS 시장금리", cdcurve: "금투협 CD 단기물", krx: "KRX KOFR 선물", bok: "한은 홈페이지",
    news: "연합뉴스 RSS", naver: "네이버 뉴스", events: "경제지표 일정", ai: "AI 정성 판단", decision: "결정 예측 모형" };
  const failed = (v) => v && v.ok === false && !(v.last_success && v.last_attempt && v.last_success > v.last_attempt);
  const stamp = (v) => v ? v.slice(0, 16).replace("T", " ") : "기록 없음";
  const stepSources = { "시장금리(ECOS)": "ecos", "KOFR 선물(KRX)": "krx", "CD 단기물(금투협)": "cdcurve",
    "한은 홈페이지": "bok", "연합뉴스 RSS": "news", "네이버 뉴스": "naver", "지표 일정·실제치": "events",
    "결정 예측 모형(실험)": "decision", "AI 태깅·종합": "ai" };
  function summarize(sources, update, built) {
    const held = Object.entries(sources || {}).filter(([, v]) => failed(v));
    const overallFailed = failed(update);
    const alerts = [];
    if (overallFailed) alerts.push({ bad: true, text: `전체 갱신 실패 — 이전에 게시된 자료를 표시합니다. 마지막 완료 ${stamp(update.last_success || built)}` });
    // A failed publication cannot reach a static page. Keep overdue updates visible too.
    if (!overallFailed && built && Date.now() - Date.parse(update && update.last_success || built) > 50 * 3600e3)
      alerts.push({ bad: true, text: `정기 갱신 지연 — 마지막 완료 ${stamp(update && update.last_success || built)}. 표시된 자료의 기준일을 확인해 주세요.` });
    for (const [key, v] of held) {
      const reason = v.reason === "connection" ? "자료 제공처 연결이 원활하지 않아" : "자료 제공처의 최신 자료를 확인하지 못해";
      const asof = v.data_asof ? `${v.data_asof} 기준 ` : "";
      const values = v.retained_rows ? `기존 ${v.retained_rows}개 계약 값을` : "기존 값을";
      const retained = v.last_success || v.retained_rows ? `${asof}${values} 유지합니다.` : "표시할 자료가 없습니다.";
      alerts.push({ bad: false, text: `${names[key] || "일부 자료"} 갱신 보류 — ${reason} ${retained} 마지막 정상 갱신 ${stamp(v.last_success)}` });
    }
    const unresolvedSteps = ((update && update.failed_steps) || []).filter((step) => {
      if (step === "빌드") return false; // The final build supersedes the intermediate build.
      const v = sources && sources[stepSources[step]];
      return !(v && v.ok === true && v.last_success > update.last_attempt);
    });
    const partial = held.length || unresolvedSteps.length;
    if (partial && !held.length) alerts.push({ bad: false, text: "일부 자료 갱신 보류 — 확인되지 않은 자료는 기존 값을 유지합니다. 자료별 기준일을 확인해 주세요." });
    return { held, alerts, partial, failed: overallFailed, label: overallFailed ? "전체 갱신 실패" : partial ? "갱신 완료 · 일부 자료 보류" : "갱신 완료" };
  }
  const api = { names, failed, summarize };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.BokwatchStatus = api;
})(typeof window === "undefined" ? globalThis : window);
