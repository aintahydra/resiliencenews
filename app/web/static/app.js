(function () {
  "use strict";

  const MOBILE_BREAKPOINT = 900;
  const layoutEl = document.getElementById("app-layout");
  const sidePane = document.getElementById("side-pane");
  const drawerToggle = document.getElementById("drawer-toggle");
  const drawerBackdrop = document.getElementById("drawer-backdrop");
  const themeToggle = document.getElementById("theme-toggle");
  const searchInput = document.getElementById("search-input");
  const searchClear = document.getElementById("search-clear");
  const activeCategory = (layoutEl && layoutEl.dataset.activeCategory) || "all";

  // ------------------------------------------------------------------
  // 1. Light / Dark Theme Toggle
  // ------------------------------------------------------------------
  if (themeToggle) {
    themeToggle.addEventListener("click", function () {
      const current = document.documentElement.getAttribute("data-theme") || "light";
      const next = current === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try {
        localStorage.setItem("theme", next);
      } catch (e) {}
    });
  }

  // ------------------------------------------------------------------
  // 2. Responsive Side Pane / Drawer Toggle
  // ------------------------------------------------------------------
  function isMobile() {
    return window.innerWidth < MOBILE_BREAKPOINT;
  }

  function closeMobileDrawer() {
    if (!sidePane) return;
    sidePane.classList.remove("drawer-open");
    if (drawerBackdrop) drawerBackdrop.classList.add("hidden");
    if (drawerToggle) drawerToggle.setAttribute("aria-expanded", "false");
  }

  function initSidebarState() {
    if (!layoutEl || !drawerToggle) return;
    if (!isMobile()) {
      try {
        const collapsed = localStorage.getItem("sidebar_collapsed") === "1";
        layoutEl.classList.toggle("sidebar-collapsed", collapsed);
        drawerToggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
      } catch (e) {}
    } else {
      drawerToggle.setAttribute("aria-expanded", "false");
    }
  }

  if (drawerToggle && layoutEl && sidePane) {
    drawerToggle.addEventListener("click", function () {
      if (isMobile()) {
        const opening = !sidePane.classList.contains("drawer-open");
        sidePane.classList.toggle("drawer-open", opening);
        if (drawerBackdrop) drawerBackdrop.classList.toggle("hidden", !opening);
        drawerToggle.setAttribute("aria-expanded", opening ? "true" : "false");
      } else {
        const collapsed = layoutEl.classList.toggle("sidebar-collapsed");
        drawerToggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
        try {
          localStorage.setItem("sidebar_collapsed", collapsed ? "1" : "0");
        } catch (e) {}
      }
    });
  }

  if (drawerBackdrop) {
    drawerBackdrop.addEventListener("click", closeMobileDrawer);
  }

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && isMobile()) {
      closeMobileDrawer();
    }
  });

  window.addEventListener("resize", function () {
    if (!isMobile()) {
      if (drawerBackdrop) drawerBackdrop.classList.add("hidden");
      if (sidePane) sidePane.classList.remove("drawer-open");
    }
  });

  initSidebarState();

  // ------------------------------------------------------------------
  // 3. Search Clear (×) Button
  // ------------------------------------------------------------------
  if (searchInput && searchClear) {
    searchInput.addEventListener("input", function () {
      searchClear.classList.toggle("hidden", !searchInput.value.trim());
    });
    searchClear.addEventListener("click", function () {
      searchInput.value = "";
      searchClear.classList.add("hidden");
      if (window.location.search.indexOf("q=") !== -1) {
        const params = new URLSearchParams(window.location.search);
        params.delete("q");
        params.delete("page");
        const qs = params.toString();
        window.location.href = qs ? "/?" + qs : "/";
      } else {
        searchInput.focus();
      }
    });
  }

  // ------------------------------------------------------------------
  // 4. Tag Cloud Widget
  // ------------------------------------------------------------------
  let currentTagPeriod = "week";
  const tagCloudBody = document.getElementById("tag-cloud-body");
  const tagPeriodBtns = document.querySelectorAll("[data-tag-period]");

  async function loadTagCloud(period) {
    if (!tagCloudBody) return;
    currentTagPeriod = period;
    try {
      const qs = new URLSearchParams({ period: period, category: activeCategory });
      const resp = await fetch("/api/tags?" + qs.toString(), { headers: { Accept: "application/json" } });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      renderTagCloud(data.tags || []);
    } catch (e) {
      tagCloudBody.innerHTML = '<p class="muted-msg">태그를 불러오지 못했습니다.</p>';
    }
  }

  function renderTagCloud(tags) {
    if (!tagCloudBody) return;
    tagCloudBody.innerHTML = "";
    if (!tags.length) {
      tagCloudBody.innerHTML = '<p class="muted-msg">표시할 태그가 없습니다.</p>';
      return;
    }
    const frag = document.createDocumentFragment();
    tags.forEach(function (t) {
      const a = document.createElement("a");
      a.className = "cloud-tag";
      a.href = "/?tag=" + encodeURIComponent(t.name);
      const sizeRem = (0.78 + (t.weight || 0) * 0.42).toFixed(2);
      a.style.fontSize = sizeRem + "rem";
      a.textContent = "#" + t.name;

      const cnt = document.createElement("span");
      cnt.className = "cloud-tag-count";
      cnt.textContent = String(t.count);
      a.appendChild(cnt);
      frag.appendChild(a);
    });
    tagCloudBody.appendChild(frag);
  }

  tagPeriodBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      tagPeriodBtns.forEach(function (b) { b.classList.remove("active"); });
      btn.classList.add("active");
      loadTagCloud(btn.dataset.tagPeriod || "week");
    });
  });

  // ------------------------------------------------------------------
  // 5. Volume Trend SVG Chart & Accessible Table
  // ------------------------------------------------------------------
  let currentTrendUnit = "day";
  const trendChartBody = document.getElementById("trend-chart-body");
  const trendTableWrap = document.getElementById("trend-table-wrap");
  const trendUnitBtns = document.querySelectorAll("[data-trend-unit]");

  async function loadTrends(unit) {
    if (!trendChartBody) return;
    currentTrendUnit = unit;
    try {
      const qs = new URLSearchParams({ unit: unit, category: activeCategory });
      const resp = await fetch("/api/trends?" + qs.toString(), { headers: { Accept: "application/json" } });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      renderTrends(data.series || [], unit);
    } catch (e) {
      trendChartBody.innerHTML = '<p class="muted-msg">통계를 불러오지 못했습니다.</p>';
    }
  }

  function renderTrends(series, unit) {
    if (!trendChartBody) return;
    if (!series.length) {
      trendChartBody.innerHTML = '<p class="muted-msg">집계된 기사가 없습니다.</p>';
      if (trendTableWrap) trendTableWrap.innerHTML = "";
      return;
    }

    const w = 276;
    const h = 132;
    const padL = 24;
    const padR = 8;
    const padT = 12;
    const padB = 24;
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;
    const maxVal = Math.max(1, ...series.map(function (d) { return d.count; }));
    const barGap = 2;
    const barW = Math.max(2, plotW / series.length - barGap);

    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", "0 0 " + w + " " + h);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "수집 기사 수 추이 차트");

    // Horizontal guide lines (0, mid, max)
    [0, 0.5, 1].forEach(function (frac) {
      const y = padT + plotH * (1 - frac);
      const line = document.createElementNS(svgNS, "line");
      line.setAttribute("x1", String(padL));
      line.setAttribute("x2", String(w - padR));
      line.setAttribute("y1", y.toFixed(1));
      line.setAttribute("y2", y.toFixed(1));
      line.setAttribute("class", "trend-grid-line");
      svg.appendChild(line);

      const lbl = document.createElementNS(svgNS, "text");
      lbl.setAttribute("x", String(padL - 4));
      lbl.setAttribute("y", (y + 3).toFixed(1));
      lbl.setAttribute("text-anchor", "end");
      lbl.setAttribute("class", "trend-axis-text");
      lbl.textContent = String(Math.round(maxVal * frac));
      svg.appendChild(lbl);
    });

    series.forEach(function (pt, idx) {
      const barH = (pt.count / maxVal) * plotH;
      const x = padL + idx * (plotW / series.length) + barGap / 2;
      const y = padT + plotH - barH;
      const rect = document.createElementNS(svgNS, "rect");
      rect.setAttribute("x", x.toFixed(1));
      rect.setAttribute("y", y.toFixed(1));
      rect.setAttribute("width", barW.toFixed(1));
      rect.setAttribute("height", Math.max(1, barH).toFixed(1));
      rect.setAttribute("rx", "1.5");
      rect.setAttribute("class", "trend-bar");

      const title = document.createElementNS(svgNS, "title");
      title.textContent = pt.label + ": " + pt.count + "건";
      rect.appendChild(title);
      svg.appendChild(rect);
    });

    // First and last x-axis labels
    const firstLbl = series[0].label;
    const lastLbl = series[series.length - 1].label;
    const shortFmt = function (s) { return unit === "day" && s.length === 10 ? s.slice(5) : s; };

    const tStart = document.createElementNS(svgNS, "text");
    tStart.setAttribute("x", String(padL));
    tStart.setAttribute("y", String(h - 6));
    tStart.setAttribute("class", "trend-axis-text");
    tStart.textContent = shortFmt(firstLbl);
    svg.appendChild(tStart);

    if (series.length > 1) {
      const tEnd = document.createElementNS(svgNS, "text");
      tEnd.setAttribute("x", String(w - padR));
      tEnd.setAttribute("y", String(h - 6));
      tEnd.setAttribute("text-anchor", "end");
      tEnd.setAttribute("class", "trend-axis-text");
      tEnd.textContent = shortFmt(lastLbl);
      svg.appendChild(tEnd);
    }

    trendChartBody.innerHTML = "";
    trendChartBody.appendChild(svg);

    // Accessible table (newest first)
    if (trendTableWrap) {
      const table = document.createElement("table");
      table.className = "trend-table";
      table.innerHTML = "<thead><tr><th>기간</th><th>기사 수</th></tr></thead><tbody></tbody>";
      const tbody = table.querySelector("tbody");
      series.slice().reverse().forEach(function (pt) {
        const tr = document.createElement("tr");
        const td1 = document.createElement("td");
        td1.textContent = pt.label;
        const td2 = document.createElement("td");
        td2.textContent = pt.count + "건";
        tr.appendChild(td1);
        tr.appendChild(td2);
        tbody.appendChild(tr);
      });
      trendTableWrap.innerHTML = "";
      trendTableWrap.appendChild(table);
    }
  }

  trendUnitBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      trendUnitBtns.forEach(function (b) { b.classList.remove("active"); });
      btn.classList.add("active");
      loadTrends(btn.dataset.trendUnit || "day");
    });
  });

  // Initial widget loads
  loadTagCloud(currentTagPeriod);
  loadTrends(currentTrendUnit);

  // ------------------------------------------------------------------
  // 6. Reload-Free Auto-Refresh ([server].refresh_seconds)
  // ------------------------------------------------------------------
  const liveEl = document.getElementById("live");
  const liveBanner = document.getElementById("live-banner");
  const feedContainer = document.getElementById("feed-container");

  if (liveEl && feedContainer) {
    let refreshSeconds = parseInt(liveEl.dataset.refresh || "0", 10);
    const currentPage = parseInt(liveEl.dataset.page || "1", 10);

    if (refreshSeconds > 0 && currentPage === 1) {
      if (refreshSeconds < 5) refreshSeconds = 5;
      let latestId = parseInt(liveEl.dataset.latestId || "0", 10);

      async function pollUpdates() {
        try {
          const qs = new URLSearchParams({
            after_id: String(latestId),
            category: liveEl.dataset.category || "all",
            q: liveEl.dataset.q || "",
            tag: liveEl.dataset.tag || "",
          });
          const resp = await fetch("/api/updates?" + qs.toString(), {
            headers: { Accept: "application/json" },
          });
          if (!resp.ok) return;
          const data = await resp.json();

          if (typeof data.latest_id === "number" && data.latest_id > latestId) {
            latestId = data.latest_id;
            liveEl.dataset.latestId = String(latestId);
          }

          if (data.category_counts) {
            Object.keys(data.category_counts).forEach(function (key) {
              const span = document.querySelector('[data-count-for="' + key + '"]');
              if (span) span.textContent = String(data.category_counts[key]);
            });
          }

          if (data.cards && data.cards.length > 0) {
            const emptyState = document.getElementById("empty-state");
            if (emptyState) emptyState.remove();

            let insertedCount = 0;
            // Insert oldest-to-newest of the new batch so newest ends up on top
            data.cards.slice().reverse().forEach(function (card) {
              if (feedContainer.querySelector('[data-article-id="' + card.id + '"]')) {
                return;
              }
              let section = feedContainer.querySelector('section.day[data-date="' + card.published_date + '"]');
              if (!section) {
                section = document.createElement("section");
                section.className = "day";
                section.dataset.date = card.published_date;
                const heading = document.createElement("h2");
                heading.className = "day-heading";
                heading.textContent = card.day_label;
                const cardsWrap = document.createElement("div");
                cardsWrap.className = "day-cards";
                section.appendChild(heading);
                section.appendChild(cardsWrap);

                // Insert section in chronological descending order
                const existingSections = Array.from(feedContainer.querySelectorAll("section.day"));
                const before = existingSections.find(function (s) {
                  return (s.dataset.date || "") < card.published_date;
                });
                if (before) {
                  feedContainer.insertBefore(section, before);
                } else {
                  feedContainer.appendChild(section);
                }
              }

              const cardsWrap = section.querySelector(".day-cards");
              const temp = document.createElement("div");
              temp.innerHTML = card.html;
              const node = temp.firstElementChild;
              if (node && cardsWrap) {
                cardsWrap.insertBefore(node, cardsWrap.firstChild);
                insertedCount += 1;
              }
            });

            if (insertedCount > 0 && liveBanner) {
              liveBanner.textContent = "새 기사 " + insertedCount + "건이 추가되었습니다.";
              liveBanner.classList.remove("hidden");
              loadTagCloud(currentTagPeriod);
              loadTrends(currentTrendUnit);
            }
          }
        } catch (e) {
          // Silently retry on next interval
        }
      }

      setInterval(pollUpdates, refreshSeconds * 1000);
    }
  }
})();
